"""Evaluator r4: independent reference for the fill-to-full calculator and the tank chain.

The reference uses exact rational arithmetic (fractions.Fraction) and is written from
contract.md C06/C07/C09/C10/C21 only, not from fuel_blend.py. A seeded sweep compares it
with app.services.fuel_blend over >= 500 calculator cases and >= 500 tank sequences.

Adopted by the generator in build r3. Contract-driven edits (contract.md Review r5, listed
in log.md): `reachable` follows C07 r5 (|rounded result - target| <= 0.01 in every branch,
F10/F11), the F10/F11 probes assert the fixed behaviour, the chain reference follows C10 r5
(no restart guess; sensor-confirmed values override and seed) and a confirmed-value sweep
is added.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from math import floor

import pytest

from app.services.fuel_blend import (
    TankFill,
    plan_fill_to_full,
    tank_ethanol_chain,
    tank_ethanol_pcts,
)

F = Fraction  # exact rationals throughout

TOL = F(1, 100)


def half_up(x: F, step: F) -> F:
    """Round a non-negative rational half up to `step`, exactly."""
    assert x >= 0
    return F(floor(x / step + F(1, 2))) * step


def fr(d: Decimal | str | int) -> F:
    return F(str(d))


@dataclass
class Ref:
    reachable: bool
    fill: F
    a: F
    b: F
    result: F  # rounded to 0.01
    lo: F  # exact % with all fuel from the lower-% pump (or current % when full)
    hi: F


def ref_plan(cap: F, cur: F, cp: F, pa: F, pb: F, t: F) -> Ref:
    fill = cap - cur
    if fill <= 0:
        r = half_up(cp, TOL)
        return Ref(abs(t - r) <= TOL, F(0), F(0), F(0), r, cp, cp)

    # The tank % as a function of litres from A (rest from B) is monotone in A,
    # so the reachable set is the closed interval between its endpoints.
    def mix(a_l: F) -> F:
        return (cur * cp + a_l * pa + (fill - a_l) * pb) / cap

    end_b, end_a = mix(F(0)), mix(fill)
    lo, hi = min(end_a, end_b), max(end_a, end_b)
    if pa == pb:
        a_l = half_up(fill, F(1, 1000))
        res_eq = half_up((cur * cp + a_l * pa) / (cur + a_l), TOL)
        return Ref(abs(res_eq - t) <= TOL, a_l, a_l, F(0), res_eq, lo, hi)
    if lo <= t <= hi:
        # Solve mix(a) = t by bisection-free algebra written differently from C06:
        # t*cap = cur*cp + fill*pb + a*(pa - pb)
        a_exact = (t * cap - cur * cp - fill * pb) / (pa - pb)
        a_l = min(half_up(a_exact, F(1, 1000)), half_up(fill, F(1, 1000)))
    else:
        # Nearest endpoint to the target.
        nearest_is_a = abs(end_a - t) < abs(end_b - t)
        a_l = half_up(fill, F(1, 1000)) if nearest_is_a else F(0)
    fill_l = half_up(fill, F(1, 1000))
    b_l = fill_l - a_l
    res = half_up((cur * cp + a_l * pa + b_l * pb) / (cur + a_l + b_l), TOL)
    # C07 r5: reachable is judged on the rounded result in every branch.
    return Ref(abs(res - t) <= TOL, fill_l, a_l, b_l, res, lo, hi)


def _pct(rng: random.Random) -> Decimal:
    pick = rng.random()
    if pick < 0.1:
        return Decimal("0.00")
    if pick < 0.2:
        return Decimal("100.00")
    if pick < 0.3:
        return Decimal(rng.choice(["10.00", "85.00", "51.00", "15.00", "5.00"]))
    return Decimal(rng.randint(0, 10000)) / 100


def _cases(n: int, seed: int) -> list[tuple[Decimal, ...]]:
    rng = random.Random(seed)
    out: list[tuple[Decimal, ...]] = []
    for i in range(n):
        cap = Decimal(rng.randint(500, 200000)) / Decimal(rng.choice([100, 1000]))
        kind = i % 8
        if kind == 0:
            cur = Decimal(0)  # empty
        elif kind == 1:
            cur = cap  # full
        elif kind == 2:
            cur = cap - Decimal("0.001")  # near-full
        elif kind == 3:
            cur = (cap / 2).quantize(Decimal("0.001"))
        else:
            cur = (cap * Decimal(rng.randint(0, 1000)) / 1000).quantize(Decimal("0.001"))
            cur = min(cur, cap)
        cp, pa, pb = _pct(rng), _pct(rng), _pct(rng)
        if i % 11 == 0:
            pb = pa  # equal pumps
        t_kind = i % 7
        if t_kind == 0:
            t = cp  # target equal current
        elif t_kind == 1:
            t = max(pa, pb) + Decimal(rng.randint(1, 500)) / 100  # above both
        elif t_kind == 2:
            t = min(pa, pb) - Decimal(rng.randint(1, 500)) / 100  # below both
        else:
            t = _pct(rng)
        t = min(max(t, Decimal(0)), Decimal(100))
        out.append((cap, cur, cp, pa, pb, t))
    return out


CASES = _cases(1200, 20261220)


def test_sweep_size() -> None:
    assert len(CASES) >= 500
    kinds = {
        "empty": sum(1 for c in CASES if c[1] == 0),
        "full": sum(1 for c in CASES if c[1] == c[0]),
        "equal_pumps": sum(1 for c in CASES if c[3] == c[4]),
        "target_eq_current": sum(1 for c in CASES if c[5] == c[2]),
    }
    print("EV4-SWEEP", len(CASES), kinds)
    assert all(v >= 20 for v in kinds.values()), kinds


@pytest.mark.parametrize("case", CASES, ids=[str(i) for i in range(len(CASES))])
def test_calculator_matches_reference(case: tuple[Decimal, ...]) -> None:
    cap, cur, cp, pa, pb, t = case
    got = plan_fill_to_full(cap, cur, cp, pa, pb, t)
    ref = ref_plan(fr(cap), fr(cur), fr(cp), fr(pa), fr(pb), fr(t))
    # Shape: Decimals, 3 dp litres, 2 dp percents, no negatives, parts sum exactly.
    for v in (got.fill_l, got.pump_a_l, got.pump_b_l):
        assert isinstance(v, Decimal) and v.as_tuple().exponent == -3, v
        assert v >= 0, case
    assert got.result_pct.as_tuple().exponent == -2
    assert got.pump_a_l + got.pump_b_l == got.fill_l, case
    assert got.closest_pct == got.result_pct, case
    # Against the reference.
    assert fr(got.fill_l) == ref.fill, case
    assert fr(got.pump_a_l) == ref.a, (case, got, ref)
    assert fr(got.pump_b_l) == ref.b, (case, got, ref)
    assert fr(got.result_pct) == ref.result, (case, got, ref)
    assert got.reachable == ref.reachable, (case, got, ref)
    # Physical bound: the result is inside what the pumps can give.
    assert half_up(ref.lo, TOL) - TOL <= fr(got.result_pct) <= half_up(ref.hi, TOL) + TOL


# ---------------------------------------------------------------------------
# Findings probes (eval-r4.md F10/F11). r4 asserted the finding; since C07 r5
# they assert the fix.
# ---------------------------------------------------------------------------


def test_probe_tolerance_asymmetry() -> None:
    """Target 0.01 pp past the all-A mix: distinct pumps, equal pumps and a full tank agree."""
    d = Decimal
    distinct = plan_fill_to_full(d("60"), d("30"), d("10"), d("85"), d("10"), d("47.51"))
    equal = plan_fill_to_full(d("60"), d("30"), d("10"), d("85"), d("85"), d("47.51"))
    full = plan_fill_to_full(d("60"), d("60"), d("47.50"), d("85"), d("10"), d("47.51"))
    print("EV4-TOL", distinct, equal, full)
    assert distinct.result_pct == equal.result_pct == full.result_pct == d("47.50")
    assert equal.reachable is True and full.reachable is True
    assert distinct.reachable is True  # same tank result, same flag (F10 fixed)


def test_probe_small_tank_reachable_but_off() -> None:
    """No reachable plan misses the target by more than 0.01 pp, even on a tiny tank (F11)."""
    d = Decimal
    worst = d(0)
    worst_case = None
    for cap_milli in range(100, 6000, 7):
        cap = d(cap_milli) / 1000
        for t in (d("33.33"), d("50.01"), d("66.67"), d("12.34")):
            p = plan_fill_to_full(cap, d("0"), d("0"), d("100"), d("0"), t)
            if p.reachable:
                off = abs(p.result_pct - t)
                if off > worst:
                    worst, worst_case = off, (cap, t, p)
    print("EV4-SMALLTANK worst", worst, worst_case)
    assert worst <= d("0.01")


# ---------------------------------------------------------------------------
# Tank chain: independent reference over random sequences (C09, C10)
# ---------------------------------------------------------------------------


def ref_chain(
    fills: list[TankFill], cap: F | None, strict: bool = True, computed_only: bool = False
) -> dict[int, F | None]:
    """Effective tank % per fill (C10 r5); `computed_only` gives the computed value.

    `strict=False` is the r4 restart rule, kept only to count what it guessed.
    """
    no_cap = cap is None or cap <= 0

    def key(f: TankFill) -> tuple[object, ...]:
        when = f.filled_at or datetime(f.date.year, f.date.month, f.date.day)
        return (f.date, when, f.odometer_km is None, f.odometer_km or 0, f.id)

    out: dict[int, F | None] = {}
    prev: F | None = None
    for f in sorted(fills, key=key):
        val: F | None = None
        if (
            not no_cap
            and cap is not None
            and not f.missed_fillup
            and f.liters
            and f.liters > 0
            and f.added_pct is not None
        ):
            lit, add = fr(f.liters), fr(f.added_pct)
            rem: F | None
            if f.is_full_tank:
                rem = max(F(0), cap - lit)
            elif f.tank_level_before_pct is not None:
                rem = fr(f.tank_level_before_pct) / 100 * cap
            else:
                rem = None
            if rem is not None:
                if rem == 0:
                    val = add
                elif prev is None:
                    val = None if strict else add
                else:
                    val = (rem * prev + lit * add) / (rem + lit)
        eff = fr(f.confirmed_pct) if f.confirmed_pct is not None else val
        out[f.id] = val if computed_only else eff
        prev = eff
    return out


def _sequence(rng: random.Random, n: int) -> list[TankFill]:
    base = date(2026, 1, 1)
    fills = []
    ids = list(range(1, n + 1))
    rng.shuffle(ids)  # ids not in date order (out-of-order entry)
    for i in range(n):
        day = base + timedelta(days=rng.randint(0, n // 2))  # many same-date fills
        filled_at = (
            datetime(day.year, day.month, day.day, rng.randint(0, 23), rng.randint(0, 59))
            if rng.random() < 0.5
            else None
        )
        kind = rng.random()
        missed = kind < 0.07
        full = rng.random() < 0.6
        gauge = Decimal(rng.randint(0, 10000)) / 100 if (not full and rng.random() < 0.8) else None
        added = Decimal(rng.randint(0, 10000)) / 100 if rng.random() < 0.85 else None
        liters = Decimal(rng.randint(1, 90000)) / 1000
        fills.append(
            TankFill(
                id=ids[i],
                date=day,
                liters=None if (missed and rng.random() < 0.5) else liters,
                is_full_tank=full,
                added_pct=None if missed else added,
                filled_at=filled_at,
                odometer_km=Decimal(rng.randint(0, 99999)) if rng.random() < 0.8 else None,
                missed_fillup=missed,
                tank_level_before_pct=gauge,
            )
        )
    return fills


SEQS = [(_sequence(random.Random(1000 + s), random.randint(1, 12)), s) for s in range(600)]


@pytest.mark.parametrize("seq", SEQS, ids=[str(s) for _, s in SEQS])
def test_chain_matches_reference(seq: tuple[list[TankFill], int]) -> None:
    fills, s = seq
    cap = Decimal(random.Random(s).randint(500, 15000)) / 100
    got = tank_ethanol_pcts(fills, cap)
    ref = ref_chain(fills, fr(cap))
    assert set(got) == set(ref)
    for fid, val in ref.items():
        g = got[fid]
        if val is None:
            assert g is None, (s, fid)
        else:
            assert g is not None, (s, fid)
            assert g.as_tuple().exponent == -2
            assert abs(fr(g) - val) <= F(1, 200) + F(1, 10**20), (s, fid, g, float(val))
            assert 0 <= g <= 100


def test_chain_restart_is_a_guess_count() -> None:
    """The r4 restart rule guessed values; the app (C10 r5) shows none of them."""
    guessed = total = shown = 0
    for fills, s in SEQS:
        cap_d = Decimal(random.Random(s).randint(500, 15000)) / 100
        cap = fr(cap_d)
        lax, strict = ref_chain(fills, cap, strict=False), ref_chain(fills, cap)
        got = tank_ethanol_pcts(fills, cap_d)
        total += sum(1 for v in lax.values() if v is not None)
        guessed_ids = {k for k, v in lax.items() if v is not None and strict[k] is None}
        guessed += len(guessed_ids)
        shown += sum(1 for k in guessed_ids if got[k] is not None)
    print("EV4-RESTART r4 guessed", guessed, "of", total, "non-null values; app shows", shown)
    assert guessed > 0
    assert shown == 0


def test_chain_no_capacity_all_null() -> None:
    fills, _ = SEQS[0]
    assert set(tank_ethanol_pcts(fills, None).values()) <= {None}
    assert set(tank_ethanol_pcts(fills, Decimal(0)).values()) <= {None}


# ---------------------------------------------------------------------------
# C10 r5: sensor-confirmed values over the same random sequences (generator r3)
# ---------------------------------------------------------------------------


def _with_confirmed(fills: list[TankFill], seed: int) -> list[TankFill]:
    """About one fill in four carries a flex-fuel sensor reading (2 dp, 0-100)."""
    rng = random.Random(70000 + seed)
    return [
        replace(f, confirmed_pct=Decimal(rng.randint(0, 10000)) / 100) if rng.random() < 0.25 else f
        for f in fills
    ]


SEQS_CONFIRMED = [(_with_confirmed(fills, s), s) for fills, s in SEQS]


@pytest.mark.parametrize("seq", SEQS_CONFIRMED, ids=[str(s) for _, s in SEQS_CONFIRMED])
def test_chain_with_confirmed_matches_reference(seq: tuple[list[TankFill], int]) -> None:
    fills, s = seq
    cap = Decimal(random.Random(s).randint(500, 15000)) / 100
    for capacity in (cap, None):
        got = tank_ethanol_chain(fills, capacity)
        ref_cap = fr(capacity) if capacity is not None else None
        eff = ref_chain(fills, ref_cap)
        comp = ref_chain(fills, ref_cap, computed_only=True)
        assert set(got) == set(eff)
        for fid in eff:
            for g, want in ((got[fid].effective, eff[fid]), (got[fid].computed, comp[fid])):
                if want is None:
                    assert g is None, (s, fid, capacity)
                else:
                    assert g is not None, (s, fid, capacity)
                    assert g.as_tuple().exponent == -2
                    assert abs(fr(g) - want) <= F(1, 200) + F(1, 10**20), (s, fid, g, float(want))
        for f in fills:
            if f.confirmed_pct is not None:
                assert got[f.id].effective == f.confirmed_pct.quantize(Decimal("0.01"))


def test_confirmed_sweep_exercises_seeding() -> None:
    """Enough confirmed values seed a following computed value to make the sweep mean something."""
    seeded = 0
    for fills, s in SEQS_CONFIRMED:
        cap = Decimal(random.Random(s).randint(500, 15000)) / 100
        chain = tank_ethanol_chain(fills, cap)
        plain = tank_ethanol_chain([replace(f, confirmed_pct=None) for f in fills], cap)
        seeded += sum(
            1
            for f in fills
            if f.confirmed_pct is None
            and chain[f.id].computed is not None
            and plain[f.id].computed is None
        )
    print("EV4-SEEDED", seeded)
    assert seeded >= 50
