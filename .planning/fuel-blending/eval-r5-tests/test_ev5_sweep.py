"""Evaluator r5: independent references for the C10 r5 tank chain, the F12 classifier
and the C06/C07 r5 calculator, swept over random inputs.

The references are written from contract.md (Review r5) text only, in exact rational
maths with their own half-up rounding; nothing is imported from the app except the
functions under test and the TankFill record they read.
"""

from __future__ import annotations

import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from fractions import Fraction as F

import pytest

from app.services.fuel_blend import (
    TankFill,
    is_tank_fill,
    plan_fill_to_full,
    tank_ethanol_chain,
    vehicle_has_other_fuel,
)

D = Decimal
P01 = F(1, 100)
L001 = F(1, 1000)


def fr(x: Decimal | None) -> F | None:
    return None if x is None else F(str(x))


def half_up(x: F, step: F) -> F:
    """x rounded half up (away from zero for the positive values used here) to step."""
    n = x / step
    fl = n.numerator // n.denominator
    return (fl + (1 if n - fl >= F(1, 2) else 0)) * step


def near_tie(x: F, step: F) -> bool:
    n = x / step
    frac = n - (n.numerator // n.denominator)
    return abs(frac - F(1, 2)) < F(1, 10**15)


# ---------------------------------------------------------------------------
# C09/C10 r5 reference, from the contract text
# ---------------------------------------------------------------------------


def order_key(f: TankFill) -> tuple:
    when = f.filled_at.replace(tzinfo=None) if f.filled_at else datetime.combine(f.date, time.min)
    return (f.date, when, f.odometer_km is None, f.odometer_km or D(0), f.id)


def ref_chain(fills: list[TankFill], cap: Decimal | None) -> dict[int, tuple[F | None, F | None]]:
    """id -> (effective, computed), exact (unrounded)."""
    capf = fr(cap) if cap is not None and cap > 0 else None
    out: dict[int, tuple[F | None, F | None]] = {}
    prev: F | None = None  # previous fill's effective value
    for f in sorted(fills, key=order_key):
        computed: F | None = None
        liters = fr(f.liters)
        added = fr(f.added_pct)
        if capf is not None and not f.missed_fillup and liters and liters > 0 and added is not None:
            remaining: F | None
            if f.is_full_tank:
                remaining = max(F(0), capf - liters)
            elif f.tank_level_before_pct is not None:
                remaining = fr(f.tank_level_before_pct) / 100 * capf
            else:
                remaining = None  # partial without gauge: unknown
            if remaining is not None:
                if remaining == 0:
                    computed = added  # nothing left: starts afresh
                elif prev is not None:
                    computed = (remaining * prev + liters * added) / (remaining + liters)
                # else: fuel left and no effective previous value -> NULL, never guessed
        effective = fr(f.confirmed_pct) if f.confirmed_pct is not None else computed
        out[f.id] = (effective, computed)
        prev = effective
    return out


def _pct(rng: random.Random) -> Decimal:
    r = rng.random()
    if r < 0.1:
        return D("0")
    if r < 0.2:
        return D("100")
    return D(rng.randint(0, 10000)) / 100


def random_sequence(seed: int) -> tuple[list[TankFill], Decimal]:
    rng = random.Random(seed)
    cap = D(rng.randint(500, 15000)) / 100
    n = rng.randint(1, 14)
    ids = rng.sample(range(1, 1000), n)
    day0 = date(2026, 1, 1)
    fills = []
    d = day0
    odo = D(10000)
    for i in range(n):
        if rng.random() > 0.3:
            d = d + timedelta(days=rng.randint(1, 9))
        odo += D(rng.randint(0, 600))
        kind = rng.random()
        full = rng.random() < 0.55
        gauge: Decimal | None = None
        if not full and rng.random() < 0.75:
            g = rng.random()
            gauge = D("0") if g < 0.15 else (D("0.01") if g < 0.2 else D(rng.randint(0, 10000)) / 100)
        liters: Decimal | None
        lk = rng.random()
        if full and lk < 0.12:
            liters = cap  # remaining == 0 exactly
        elif full and lk < 0.2:
            liters = cap + D(rng.randint(1, 2000)) / 1000  # more than capacity
        elif full and lk < 0.28:
            liters = cap - D("0.001")  # 1 mL short: no restart
        else:
            liters = D(rng.randint(1, int(cap * 1000))) / 1000
        missed = kind < 0.1
        if missed and rng.random() < 0.5:
            liters = None
        added = None if (missed or rng.random() < 0.15) else _pct(rng)
        confirmed = _pct(rng) if rng.random() < 0.3 else None
        filled_at = (
            datetime.combine(d, time(rng.randint(0, 23), rng.randint(0, 59)))
            if rng.random() < 0.5
            else None
        )
        fills.append(
            TankFill(
                id=ids[i],
                date=d,
                liters=liters,
                is_full_tank=full,
                added_pct=added,
                filled_at=filled_at,
                odometer_km=None if rng.random() < 0.1 else odo,
                missed_fillup=missed,
                tank_level_before_pct=gauge,
                confirmed_pct=confirmed,
            )
        )
    rng.shuffle(fills)
    return fills, cap


def assert_chain(fills: list[TankFill], cap: Decimal | None, tag: object) -> None:
    got = tank_ethanol_chain(fills, cap)
    ref = ref_chain(fills, cap)
    assert set(got) == set(ref), tag
    for fid, (eff, comp) in ref.items():
        for name, g, want in (
            ("effective", got[fid].effective, eff),
            ("computed", got[fid].computed, comp),
        ):
            if want is None:
                assert g is None, (tag, fid, name, g)
                continue
            assert g is not None, (tag, fid, name)
            assert g.as_tuple().exponent == -2, (tag, fid, name, g)
            if near_tie(want, P01):
                assert abs(fr(g) - want) <= P01, (tag, fid, name)
            else:
                assert fr(g) == half_up(want, P01), (tag, fid, name, g, float(want))


SEEDS = list(range(500100, 501100))  # 1000 sequences


@pytest.mark.parametrize("seed", SEEDS)
def test_ev5_chain_matches_reference(seed: int) -> None:
    fills, cap = random_sequence(seed)
    assert_chain(fills, cap, (seed, "cap"))
    assert_chain(fills, None, (seed, "nocap"))


@pytest.mark.parametrize("seed", SEEDS[:700])
def test_ev5_chain_after_editing_or_deleting_a_confirmed_fill(seed: int) -> None:
    """Edit, clear and delete of a confirmed fill: every value equals the reference again."""
    fills, cap = random_sequence(seed)
    confirmed = [f for f in fills if f.confirmed_pct is not None]
    if not confirmed:
        return
    rng = random.Random(seed * 7)
    target = rng.choice(confirmed)
    edited = [replace(f, confirmed_pct=_pct(rng)) if f.id == target.id else f for f in fills]
    cleared = [replace(f, confirmed_pct=None) if f.id == target.id else f for f in fills]
    deleted = [f for f in fills if f.id != target.id]
    for tag, seq in (("edit", edited), ("clear", cleared), ("delete", deleted)):
        assert_chain(seq, cap, (seed, tag))


def test_ev5_sweep_coverage() -> None:
    """The sweep reaches the cases the task names, often enough to mean something."""
    c = dict.fromkeys(
        (
            "restart_full",
            "restart_gauge0",
            "short_1ml_null",
            "confirmed_partial_nogauge",
            "confirmed_missed",
            "confirmed_0",
            "confirmed_100",
            "seeded_from_confirmed",
            "null_after_null",
        ),
        0,
    )
    for seed in SEEDS:
        fills, cap = random_sequence(seed)
        ref = ref_chain(fills, cap)
        ordered = sorted(fills, key=order_key)
        prev = None
        for f in ordered:
            eff, comp = ref[f.id]
            has_pct = not f.missed_fillup and f.liters and f.added_pct is not None
            if has_pct and f.is_full_tank and f.liters >= cap:
                c["restart_full"] += 1
            if has_pct and not f.is_full_tank and f.tank_level_before_pct == 0:
                c["restart_gauge0"] += 1
            if has_pct and f.is_full_tank and f.liters == cap - D("0.001") and (
                prev is None or ref[prev.id][0] is None
            ):
                c["short_1ml_null"] += 1
                assert comp is None
            if f.confirmed_pct is not None and not f.is_full_tank and f.tank_level_before_pct is None:
                c["confirmed_partial_nogauge"] += 1
            if f.confirmed_pct is not None and f.missed_fillup:
                c["confirmed_missed"] += 1
            if f.confirmed_pct == 0:
                c["confirmed_0"] += 1
            if f.confirmed_pct == 100:
                c["confirmed_100"] += 1
            if prev is not None and prev.confirmed_pct is not None and comp is not None and (
                ref[prev.id][1] is None
            ):
                c["seeded_from_confirmed"] += 1
            if prev is not None and ref[prev.id][0] is None and comp is None and has_pct:
                c["null_after_null"] += 1
            prev = f
    print("EV5-CHAIN-COVERAGE", c)
    assert all(v >= 20 for v in c.values()), c


class TestChainHand:
    """Hand cases (cap 50 L) for the exact r5 boundaries."""

    CAP = D("50")

    def _f(self, i: int, day: int, liters: str | None, pct: str | None, **kw: object) -> TankFill:
        return TankFill(
            id=i,
            date=date(2026, 3, day),
            liters=None if liters is None else D(liters),
            is_full_tank=bool(kw.pop("full", True)),
            added_pct=None if pct is None else D(pct),
            **kw,  # type: ignore[arg-type]
        )

    def test_confirmed_zero_seeds_a_zero(self) -> None:
        fills = [
            self._f(1, 1, "20", "85", confirmed_pct=D("0")),  # computed NULL (30 L unknown)
            self._f(2, 2, "25", "100"),  # (25*0 + 25*100)/50 = 50
        ]
        got = tank_ethanol_chain(fills, self.CAP)
        assert (got[1].effective, got[1].computed) == (D("0.00"), None)
        assert got[2].effective == D("50.00")

    def test_confirmed_hundred_on_a_missed_fill_seeds_the_next(self) -> None:
        fills = [
            self._f(1, 1, "50", "10"),
            self._f(2, 2, None, None, missed_fillup=True, confirmed_pct=D("100")),
            self._f(3, 3, "10", "0", full=False, tank_level_before_pct=D("80")),  # 40*100/50 = 80
        ]
        got = tank_ethanol_chain(fills, self.CAP)
        assert got[2].effective == D("100.00") and got[2].computed is None
        assert got[3].effective == D("80.00")

    def test_confirmed_on_partial_without_gauge_seeds(self) -> None:
        fills = [
            self._f(1, 1, "10", "85", full=False, confirmed_pct=D("33.33")),
            self._f(2, 2, "25", "10"),  # 25 L left at 33.33 + 25 at 10 = 21.665 -> 21.67
        ]
        got = tank_ethanol_chain(fills, self.CAP)
        assert got[1].computed is None and got[1].effective == D("33.33")
        assert got[2].effective == D("21.67")

    def test_exact_restart_and_one_ml_short(self) -> None:
        null_head = self._f(1, 1, "10", None)
        assert tank_ethanol_chain([null_head, self._f(2, 2, "50", "30")], self.CAP)[2].computed == D(
            "30.00"
        )
        assert tank_ethanol_chain([null_head, self._f(2, 2, "50.5", "30")], self.CAP)[2].computed == D(
            "30.00"
        )
        assert tank_ethanol_chain([null_head, self._f(2, 2, "49.999", "30")], self.CAP)[2].computed is None
        g0 = self._f(2, 2, "5", "30", full=False, tank_level_before_pct=D("0"))
        assert tank_ethanol_chain([null_head, g0], self.CAP)[2].computed == D("30.00")
        g001 = self._f(2, 2, "5", "30", full=False, tank_level_before_pct=D("0.01"))
        assert tank_ethanol_chain([null_head, g001], self.CAP)[2].computed is None

    def test_no_capacity_keeps_confirmed_only(self) -> None:
        fills = [self._f(1, 1, "50", "10"), self._f(2, 2, "50", "20", confirmed_pct=D("12.5"))]
        got = tank_ethanol_chain(fills, None)
        assert got[1].effective is None and got[1].computed is None
        assert got[2].effective == D("12.50") and got[2].computed is None


# ---------------------------------------------------------------------------
# F12 classifier (C09 r5), table from the contract text
# ---------------------------------------------------------------------------

TANK_TYPES = {"gasoline", "hybrid", "plugin_hybrid", "e85", "diesel"}
OTHER_PRIMARY = {"plugin_hybrid", "electric", "propane_lpg", "cng", "hydrogen"}
OTHER_SECONDARY = {"electric", "propane_lpg", "cng", "hydrogen"}
ALL_TYPES = [
    None,
    "gasoline",
    "hybrid",
    "plugin_hybrid",
    "e85",
    "diesel",
    "electric",
    "propane_lpg",
    "cng",
    "hydrogen",
    "other",
]


def ref_is_tank(liters, kwh, propane, missed, ftu, confirmed, vtype, vsec) -> bool:
    if liters is not None and liters > 0:
        return True
    if not missed:
        return False
    if kwh is not None or propane is not None:
        return False
    if confirmed is not None:
        return True
    if ftu is not None:
        return ftu in TANK_TYPES
    return not (vtype in OTHER_PRIMARY or vsec in OTHER_SECONDARY)


def test_ev5_f12_classifier_table() -> None:
    n = 0
    for vtype in ALL_TYPES:
        for vsec in ALL_TYPES:
            other = vehicle_has_other_fuel(vtype, vsec)
            for ftu in ALL_TYPES:
                for missed in (True, False):
                    for liters, kwh, propane in (
                        (None, None, None),
                        (D("20"), None, None),
                        (None, D("10"), None),
                        (None, None, D("10")),
                        (D("0"), None, None),
                    ):
                        for confirmed in (None, D("30")):
                            got = is_tank_fill(
                                liters=liters,
                                kwh=kwh,
                                propane_liters=propane,
                                missed_fillup=missed,
                                fuel_type_used=ftu,
                                confirmed_pct=confirmed,
                                vehicle_takes_other_fuel=other,
                            )
                            want = ref_is_tank(
                                liters, kwh, propane, missed, ftu, confirmed, vtype, vsec
                            )
                            assert got == want, (vtype, vsec, ftu, missed, liters, kwh, propane)
                            n += 1
    print("EV5-F12-CASES", n)


def test_ev5_f12_legacy_case_spellings() -> None:
    """Stored legacy spellings count in canonical form (C02 r3 precedent)."""
    for spelled in ("Gasoline", "GASOLINE", "Diesel"):
        assert is_tank_fill(
            liters=None,
            kwh=None,
            propane_liters=None,
            missed_fillup=True,
            fuel_type_used=spelled,
            confirmed_pct=None,
            vehicle_takes_other_fuel=True,
        ), spelled
    assert vehicle_has_other_fuel("Plug-in Hybrid", None) or vehicle_has_other_fuel(
        "plugin_hybrid", None
    )


# ---------------------------------------------------------------------------
# C06/C07 r5 calculator reference
# ---------------------------------------------------------------------------


def ref_plan(cap: F, cur: F, cp: F, pa: F, pb: F, t: F) -> tuple[bool, F, F, F, F]:
    fill = cap - cur
    if fill <= 0:
        res = half_up(cp, P01)
        return abs(res - t) <= P01, F(0), F(0), F(0), res
    fill_l = half_up(fill, L001)
    if pa == pb:
        a_l = fill_l
    else:
        a_exact = (cap * t - cur * cp - fill * pb) / (pa - pb)
        if a_exact < 0:
            a_l = F(0)
        elif a_exact > fill:
            a_l = fill_l
        else:
            a_l = min(half_up(a_exact, L001), fill_l)
    b_l = fill_l - a_l
    total = cur + a_l + b_l
    res_exact = cp if total == 0 else (cur * cp + a_l * pa + b_l * pb) / total
    res = half_up(res_exact, P01)
    return abs(res - t) <= P01, fill_l, a_l, b_l, res


def _pct2(rng: random.Random) -> Decimal:
    r = rng.random()
    if r < 0.08:
        return D("0")
    if r < 0.16:
        return D("100")
    return D(rng.randint(0, 10000)) / 100


def random_plan(seed: int) -> tuple[Decimal, ...]:
    rng = random.Random(seed)
    tiny = rng.random() < 0.15
    cap = D(rng.randint(1, 300)) / 100 if tiny else D(rng.randint(500, 20000)) / 100
    k = rng.random()
    if k < 0.1:
        cur = D(0)
    elif k < 0.2:
        cur = cap
    elif k < 0.27:
        cur = cap - D("0.001")
    else:
        cur = D(rng.randint(0, int(cap * 1000))) / 1000
    cp, pa = _pct2(rng), _pct2(rng)
    pb = pa if rng.random() < 0.1 else _pct2(rng)
    t = cp if rng.random() < 0.08 else _pct2(rng)
    if rng.random() < 0.25 and cap > cur:
        # F10 probe: target within 0.01 pp outside an endpoint
        capf, curf, cpf = F(str(cap)), F(str(cur)), F(str(cp))
        fill_l = half_up(capf - curf, L001)
        end = (curf * cpf + fill_l * F(str(rng.choice([pa, pb])))) / (curf + fill_l)
        endr = half_up(end, P01)
        t = D(str(float(endr + rng.choice([-1, 1, 0]) * P01))).quantize(D("0.01"))
        t = min(max(t, D(0)), D(100))
    return cap, cur, cp, pa, pb, t


PLAN_SEEDS = list(range(900000, 902000))  # 2000 cases


def test_ev5_calculator_matches_reference() -> None:
    stats = {"reach": 0, "unreach": 0, "full": 0, "equal": 0, "f10_endpoint_reach": 0, "tiny": 0}
    for s in PLAN_SEEDS:
        cap, cur, cp, pa, pb, t = random_plan(s)
        got = plan_fill_to_full(cap, cur, cp, pa, pb, t)
        want = ref_plan(*(F(str(x)) for x in (cap, cur, cp, pa, pb, t)))
        tag = (s, cap, cur, cp, pa, pb, t)
        assert got.reachable == want[0], (tag, got)
        assert fr(got.fill_l) == want[1], tag
        assert fr(got.pump_a_l) == want[2], tag
        assert fr(got.pump_b_l) == want[3], tag
        assert fr(got.result_pct) == want[4], tag
        assert got.closest_pct == got.result_pct
        assert got.pump_a_l >= 0 and got.pump_b_l >= 0
        assert got.pump_a_l + got.pump_b_l == got.fill_l
        # the one rule, in every branch (C07 r5)
        assert got.reachable == (abs(got.result_pct - t) <= D("0.01")), tag
        stats["reach" if got.reachable else "unreach"] += 1
        if cap <= cur:
            stats["full"] += 1
        elif pa == pb:
            stats["equal"] += 1
        elif got.reachable and got.pump_b_l == 0 or got.reachable and got.pump_a_l == 0:
            stats["f10_endpoint_reach"] += 1
        if cap < 3:
            stats["tiny"] += 1
    print("EV5-CALC", stats)
    assert all(v >= 30 for v in stats.values()), stats


def test_ev5_f10_same_result_same_flag_across_branches() -> None:
    """Equal pumps, distinct pumps (all-A endpoint) and a full tank with the same
    rounded result give the same `reachable` for the same target (F10)."""
    # 30 L at 10 % + 30 L at 85 % = 47.50 %
    for t in (D("47.49"), D("47.50"), D("47.51"), D("47.52"), D("47.48")):
        eq = plan_fill_to_full(D(60), D(30), D(10), D(85), D(85), t)
        distinct = plan_fill_to_full(D(60), D(30), D(10), D(85), D(0), t)
        full = plan_fill_to_full(D(60), D(60), D("47.5"), D(85), D(0), t)
        assert eq.result_pct == full.result_pct == D("47.50")
        if distinct.result_pct == D("47.50"):
            assert eq.reachable == distinct.reachable == full.reachable, t
        assert eq.reachable == (abs(D("47.50") - t) <= D("0.01"))


def test_ev5_f11_tiny_tank_never_claims_a_miss() -> None:
    worst = D(0)
    for s in range(3000):
        rng = random.Random(s)
        cap = D(rng.randint(1, 50)) / 1000 + D("0.01")
        cur = D(rng.randint(0, int(cap * 1000))) / 1000
        cp, pa, pb, t = (D(rng.randint(0, 10000)) / 100 for _ in range(4))
        p = plan_fill_to_full(cap, cur, cp, pa, pb, t)
        if p.reachable:
            worst = max(worst, abs(p.result_pct - t))
    assert worst <= D("0.01")
