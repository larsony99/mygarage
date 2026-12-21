"""Fuel blending math (fuel_blend): C02 totals, C03 blend %, C06/C07 calculator,
C09/C10 tank %, C20 grade map, C21 rounding."""

import ast
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

import app.services.fuel_blend as fuel_blend
from app.schemas._money import MONEY_MAX, UNIT_PRICE_MAX
from app.services.fuel_blend import (
    LITERS_STEP,
    Part,
    TankFill,
    TankValue,
    blend_ethanol_pct,
    blend_fuel_grade,
    blend_totals,
    component_cost,
    is_tank_fill,
    newest_tank_fill,
    plan_fill_to_full,
    q,
    shared_fuel_grade,
    tank_ethanol_chain,
    tank_ethanol_pcts,
    vehicle_has_other_fuel,
)

D = Decimal

E85 = Part(liters=D("30.000"), price_per_unit=D("0.7900"), pump_label="E85", ethanol_pct=D("70"))
E10 = Part(liters=D("20.000"), price_per_unit=D("0.9500"), pump_label="E10", ethanol_pct=D("10"))


class TestBlendPct:
    def test_volume_weighted(self) -> None:
        # (30 x 70 + 20 x 10) / 50 = 46
        assert blend_ethanol_pct([E85, E10]) == D("46.00")

    def test_one_component_is_its_own_pct(self) -> None:
        assert blend_ethanol_pct([E85]) == D("70.00")

    def test_no_components_is_none(self) -> None:
        assert blend_ethanol_pct([]) is None

    def test_any_unknown_pct_is_none(self) -> None:
        assert blend_ethanol_pct([E85, Part(liters=D("5"))]) is None

    def test_three_components(self) -> None:
        parts = [
            Part(liters=D("10"), ethanol_pct=D("0")),
            Part(liters=D("10"), ethanol_pct=D("15")),
            Part(liters=D("20"), ethanol_pct=D("83")),
        ]
        # (0 + 150 + 1660) / 40 = 45.25
        assert blend_ethanol_pct(parts) == D("45.25")

    def test_rounds_half_up(self) -> None:
        # (10.00 + 10.01) / 2 = 10.005: half up is 10.01 (banker's would be 10.00).
        parts = [
            Part(liters=D("1"), ethanol_pct=D("10.00")),
            Part(liters=D("1"), ethanol_pct=D("10.01")),
        ]
        assert blend_ethanol_pct(parts) == D("10.01")


class TestTotals:
    def test_priced_without_rebate(self) -> None:
        totals = blend_totals([E85, E10], None)
        assert totals.priced
        assert totals.liters == D("50.000")
        # 23.70 + 19.00 = 42.70 gross, 42.70 / 50 = 0.8540 a litre
        assert totals.cost == D("42.70")
        assert totals.price_per_unit == D("0.8540")
        assert totals.fuel_grade is None  # two labels

    def test_priced_with_rebate_nets_the_cost_not_the_price(self) -> None:
        totals = blend_totals([E85, E10], D("2.50"))
        assert totals.cost == D("40.20")
        assert totals.price_per_unit == D("0.8540")

    def test_rebate_over_gross_raises(self) -> None:
        with pytest.raises(ValueError, match="rebate"):
            blend_totals([E85, E10], D("42.71"))

    def test_rebate_equal_to_gross_is_free(self) -> None:
        assert blend_totals([E85, E10], D("42.70")).cost == D("0.00")

    def test_unpriced_keeps_only_volume_and_grade(self) -> None:
        parts = [Part(liters=D("30"), pump_label="E85"), Part(liters=D("20"), pump_label="E85")]
        totals = blend_totals(parts, D("1.00"))
        assert not totals.priced
        assert totals.liters == D("50.000")
        assert totals.cost is None and totals.price_per_unit is None
        assert totals.fuel_grade == "E85"

    def test_mixed_priced_raises(self) -> None:
        with pytest.raises(ValueError, match="every component"):
            blend_totals([E85, Part(liters=D("5"))], None)

    def test_empty_raises(self) -> None:
        with pytest.raises(ValueError):
            blend_totals([], None)

    def test_sent_cost_wins_over_price(self) -> None:
        part = Part(liters=D("10"), price_per_unit=D("1.0000"), cost=D("9.50"))
        assert component_cost(part) == D("9.50")

    def test_cost_only_component(self) -> None:
        totals = blend_totals([Part(liters=D("8"), cost=D("10.00"))], None)
        assert totals.cost == D("10.00")
        assert totals.price_per_unit == D("1.2500")

    def test_three_costs_that_need_rounding(self) -> None:
        # Each 1.000 L x 1.005 = 1.005, half up to 1.01 (banker's: 1.00).
        parts = [Part(liters=D("1.000"), price_per_unit=D("1.005"))] * 3
        assert component_cost(parts[0]) == D("1.01")
        totals = blend_totals(parts, None)
        assert totals.cost == D("3.03")
        assert totals.price_per_unit == D("1.0100")

    def test_price_rounds_half_up_to_four_places(self) -> None:
        # 1.00 / 3 L = 0.33333... a litre, rounded to 0.3333
        totals = blend_totals([Part(liters=D("3.000"), cost=D("1.00"))], None)
        assert totals.price_per_unit == D("0.3333")


class TestParentBounds:
    """Computed parent values obey the typed parent's bounds (C02 r2, C13)."""

    def test_litres_at_the_cap_pass(self) -> None:
        parts = [Part(liters=D("5000.000")), Part(liters=D("4999.999"))]
        assert blend_totals(parts, None).liters == D("9999.999")

    def test_litres_past_the_cap_raise(self) -> None:
        parts = [Part(liters=D("5000.000")), Part(liters=D("5000.000"))]
        with pytest.raises(ValueError, match="more fuel"):
            blend_totals(parts, None)

    def test_gross_at_money_max_passes(self) -> None:
        parts = [
            Part(liters=D("10"), cost=MONEY_MAX - D("1.00")),
            Part(liters=D("10"), cost=D("1.00")),
        ]
        assert blend_totals(parts, None).cost == MONEY_MAX

    def test_gross_past_money_max_raises(self) -> None:
        big = Part(liters=D("10"), cost=MONEY_MAX)
        with pytest.raises(ValueError, match="more money"):
            blend_totals([big, big], None)

    def test_gross_past_money_max_raises_even_when_a_rebate_nets_it_under(self) -> None:
        big = Part(liters=D("10"), cost=MONEY_MAX)
        with pytest.raises(ValueError, match="more money"):
            blend_totals([big, big], MONEY_MAX)

    def test_computed_gross_from_price_past_money_max_raises(self) -> None:
        part = Part(liters=D("9999.999"), price_per_unit=UNIT_PRICE_MAX)
        with pytest.raises(ValueError, match="more money"):
            blend_totals([part], None)

    def test_price_past_unit_price_max_raises(self) -> None:
        # 1,000,000,000.00 / 0.001 L is far past UNIT_PRICE_MAX a litre.
        part = Part(liters=D("0.001"), cost=D("1000000000.00"))
        with pytest.raises(ValueError, match="price per litre"):
            blend_totals([part], None)


class TestGradeAndFuelType:
    """The label grade only lands on a petrol-family `fuel_type_used` (C02)."""

    PARTS = [Part(liters=D("10"), pump_label="E10"), Part(liters=D("5"), pump_label="E10")]

    @pytest.mark.parametrize("fuel_type", [None, "gasoline", "hybrid", "plugin_hybrid", "e85"])
    def test_petrol_family_keeps_the_grade(self, fuel_type: str | None) -> None:
        assert blend_totals(self.PARTS, None, fuel_type).fuel_grade == "E10"

    @pytest.mark.parametrize("fuel_type", ["diesel", "propane_lpg", "cng", "hydrogen", "electric"])
    def test_other_fuels_get_no_petrol_grade(self, fuel_type: str) -> None:
        assert blend_totals(self.PARTS, None, fuel_type).fuel_grade is None
        assert blend_fuel_grade(self.PARTS, fuel_type) is None

    @pytest.mark.parametrize("fuel_type", ["Gasoline", " GASOLINE ", "E85", "Hybrid", "petrol"])
    def test_legacy_spelling_of_a_petrol_type_keeps_the_grade(self, fuel_type: str) -> None:
        # F8: rows from before the canonical fuel types can hold any case.
        assert blend_fuel_grade(self.PARTS, fuel_type) == "E10"

    @pytest.mark.parametrize("fuel_type", ["Diesel", "LPG", "no such fuel"])
    def test_legacy_spelling_of_another_fuel_gets_none(self, fuel_type: str) -> None:
        assert blend_fuel_grade(self.PARTS, fuel_type) is None

    def test_blank_type_counts_as_unset(self) -> None:
        assert blend_fuel_grade(self.PARTS, "  ") == "E10"


class TestGrade:
    @pytest.mark.parametrize(
        ("label", "grade"),
        [
            ("E5", "E5"),
            ("E10", "E10"),
            ("E85", "E85"),
            ("E0", None),
            ("E15", None),
            ("OTHER", None),
        ],
    )
    def test_uniform_label_maps(self, label: str, grade: str | None) -> None:
        parts = [Part(liters=D("1"), pump_label=label), Part(liters=D("2"), pump_label=label)]
        assert shared_fuel_grade(parts) == grade

    def test_no_label_is_none(self) -> None:
        assert shared_fuel_grade([Part(liters=D("1"))]) is None


class TestPrecision:
    def test_litres_half_up(self) -> None:
        assert q(D("1.0005"), LITERS_STEP) == D("1.001")
        assert q(D("1.0015"), LITERS_STEP) == D("1.002")

    def test_module_does_no_float_math(self) -> None:
        source = Path(fuel_blend.__file__).read_text()
        tree = ast.parse(source)
        imported = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in node.names
        } | {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        assert "math" not in imported
        assert "float(" not in source


# ---------------------------------------------------------------------------
# C06/C07 fill-to-full calculator. Expected litres are hand-computed from
# A = (cap*T - cur*cur% - Fill*B%) / (A% - B%), B = Fill - A.
# ---------------------------------------------------------------------------

#: (id, cap, current_l, current%, A%, B%, target, reachable, pump_a_l, pump_b_l, result%)
PLAN_CASES = [
    # empty tank: (60x40 - 60x10) / 75 = 24
    ("empty", "60", "0", "0", "85", "10", "40", True, "24.000", "36.000", "40.00"),
    # half tank at E10: (2400 - 300 - 300) / 75 = 24
    ("half", "60", "30", "10", "85", "10", "40", True, "24.000", "6.000", "40.00"),
    # near full: (2040 - 1650 - 50) / 75 = 4.5333 -> 4.533; B = 5 - 4.533
    # result (1650 + 4.533x85 + 0.467x10) / 60 = 33.9996 -> 34.00
    ("near_full", "60", "55", "30", "85", "10", "34", True, "4.533", "0.467", "34.00"),
    # target equal to the current %: (2400 - 1200 - 300) / 75 = 12
    ("target_is_current", "60", "30", "40", "85", "10", "40", True, "12.000", "18.000", "40.00"),
    # pumps passed the other way round (A% < B%): (2400 - 5100) / -75 = 36
    ("pumps_swapped", "60", "0", "0", "10", "85", "40", True, "36.000", "24.000", "40.00"),
    # exactly all-A: (5100 - 600) / 75 = 60 = Fill
    ("all_a_exact", "60", "0", "0", "85", "10", "85", True, "60.000", "0.000", "85.00"),
    # exactly all-B: (600 - 600) / 75 = 0
    ("all_b_exact", "60", "0", "0", "85", "10", "10", True, "0.000", "60.000", "10.00"),
    # half tank, all-A boundary: (300 + 30x85) / 60 = 47.5; A = 2250 / 75 = 30 = Fill
    ("half_all_a_exact", "60", "30", "10", "85", "10", "47.5", True, "30.000", "0.000", "47.50"),
    # richer tank diluted with E0: (3000 - 2800) / 85 = 2.35294 -> 2.353
    # result (2800 + 2.353x85) / 60 = 50.0001 -> 50.00
    ("dilute_with_e0", "60", "40", "70", "85", "0", "50", True, "2.353", "17.647", "50.00"),
    # 15 US gal = 56.781 L: 56.781 x 20 / 75 = 15.1416 -> 15.142
    ("us_gallons", "56.781", "0", "0", "85", "10", "30", True, "15.142", "41.639", "30.00"),
    # half up at the litre grain (C21): 1000.05 / 100 = 10.0005 -> 10.001 (not 10.000)
    ("half_up_litres", "50", "0", "0", "100", "0", "20.001", True, "10.001", "39.999", "20.00"),
    # C07 target above both pumps: A = (5400 - 600) / 75 = 64 > 60 -> all A, 85 %
    ("above_both", "60", "0", "0", "85", "10", "90", False, "60.000", "0.000", "85.00"),
    # C07 target below both pumps: A = (300 - 600) / 75 = -4 -> all B, 10 %
    ("below_both", "60", "0", "0", "85", "10", "5", False, "0.000", "60.000", "10.00"),
    # C07 tank already too rich: A = (1800 - 4000 - 100) / 75 < 0 -> all B
    # result (4000 + 10x10) / 60 = 68.333 -> 68.33
    ("tank_too_rich", "60", "50", "80", "85", "10", "30", False, "0.000", "10.000", "68.33"),
    # C07 equal pumps reachable: (300 + 30x30) / 60 = 20, all on A
    ("equal_pumps_reachable", "60", "30", "10", "30", "30", "20", True, "30.000", "0.000", "20.00"),
    # C07 equal pumps unreachable: still 20 %, all on A
    (
        "equal_pumps_unreachable",
        "60",
        "30",
        "10",
        "30",
        "30",
        "25",
        False,
        "30.000",
        "0.000",
        "20.00",
    ),
    # C07 already full, target = current
    ("full_reachable", "60", "60", "30", "85", "10", "30", True, "0.000", "0.000", "30.00"),
    # C07 already full, other target
    ("full_unreachable", "60", "60", "30", "85", "10", "40", False, "0.000", "0.000", "30.00"),
    # C07 over-full input: no fuel, judged on the current %
    ("over_full", "60", "61", "30", "85", "10", "30.005", True, "0.000", "0.000", "30.00"),
]


class TestFillToFull:
    @pytest.mark.parametrize(
        ("cap", "cur", "cur_pct", "a_pct", "b_pct", "target", "reachable", "a_l", "b_l", "result"),
        [case[1:] for case in PLAN_CASES],
        ids=[case[0] for case in PLAN_CASES],
    )
    def test_case(
        self,
        cap: str,
        cur: str,
        cur_pct: str,
        a_pct: str,
        b_pct: str,
        target: str,
        reachable: bool,
        a_l: str,
        b_l: str,
        result: str,
    ) -> None:
        plan = plan_fill_to_full(D(cap), D(cur), D(cur_pct), D(a_pct), D(b_pct), D(target))
        assert plan.reachable is reachable
        assert abs(plan.pump_a_l - D(a_l)) <= D("0.001")
        assert abs(plan.pump_b_l - D(b_l)) <= D("0.001")
        assert abs(plan.result_pct - D(result)) <= D("0.01")
        assert plan.closest_pct == plan.result_pct
        assert plan.pump_a_l >= 0 and plan.pump_b_l >= 0
        assert plan.pump_a_l + plan.pump_b_l == plan.fill_l

    def test_exact_values_and_grain(self) -> None:
        plan = plan_fill_to_full(D("60"), D("55"), D("30"), D("85"), D("10"), D("34"))
        assert (plan.fill_l, plan.pump_a_l, plan.pump_b_l) == (D("5.000"), D("4.533"), D("0.467"))
        assert plan.result_pct == D("34.00")

    def test_parts_sum_exactly_on_an_awkward_fill(self) -> None:
        # Fill 37.8541 rounds to 37.854; A rounds on its own; B = Fill - A.
        plan = plan_fill_to_full(D("45.4249"), D("7.5708"), D("10"), D("83"), D("9"), D("51"))
        assert plan.fill_l == D("37.854")
        assert plan.pump_a_l + plan.pump_b_l == plan.fill_l

    @pytest.mark.parametrize(
        "args",
        [
            ("0", "0", "0", "85", "10", "40"),
            ("-1", "0", "0", "85", "10", "40"),
            ("60", "-1", "0", "85", "10", "40"),
            ("60", "0", "101", "85", "10", "40"),
            ("60", "0", "0", "-1", "10", "40"),
            ("60", "0", "0", "85", "100.01", "40"),
            ("60", "0", "0", "85", "10", "-0.01"),
        ],
    )
    def test_bad_input_raises(self, args: tuple[str, ...]) -> None:
        with pytest.raises(ValueError):
            plan_fill_to_full(*(D(a) for a in args))


# ---------------------------------------------------------------------------
# C09/C10 tank ethanol %. Capacity 60 L unless said; hand-computed.
# ---------------------------------------------------------------------------

CAP = D("60")


def _fill(
    fid: int,
    day: int,
    liters: str | None,
    added: str | None,
    *,
    full: bool = True,
    level: str | None = None,
    missed: bool = False,
    at: datetime | None = None,
    odo: str | None = None,
    confirmed: str | None = None,
) -> TankFill:
    return TankFill(
        id=fid,
        date=date(2026, 6, day),
        liters=D(liters) if liters is not None else None,
        is_full_tank=full,
        added_pct=D(added) if added is not None else None,
        filled_at=at,
        odometer_km=D(odo) if odo is not None else None,
        missed_fillup=missed,
        tank_level_before_pct=D(level) if level is not None else None,
        confirmed_pct=D(confirmed) if confirmed is not None else None,
    )


class TestTankChain:
    def test_four_fill_sequence(self) -> None:
        fills = [
            # 60 L E10 into an empty tank: 10
            _fill(1, 1, "60", "10", odo="1000"),
            # 30 L of a 50 % blend onto 30 L at 10: (300 + 1500) / 60 = 30
            _fill(2, 5, "30", "50", odo="1400"),
            # partial, gauge 50 % (30 L at 30) + 10 L E85 at 85: (900 + 850) / 40 = 43.75
            _fill(3, 8, "10", "85", full=False, level="50", odo="1500"),
            # full, 45 L E10 onto 15 L at 43.75: (656.25 + 450) / 60 = 18.4375 -> 18.44
            _fill(4, 12, "45", "10", odo="2000"),
        ]
        assert tank_ethanol_pcts(fills, CAP) == {
            1: D("10.00"),
            2: D("30.00"),
            3: D("43.75"),
            4: D("18.44"),
        }

    def test_input_order_does_not_matter(self) -> None:
        fills = [_fill(2, 5, "30", "50"), _fill(1, 1, "60", "10")]
        assert tank_ethanol_pcts(fills, CAP) == {1: D("10.00"), 2: D("30.00")}

    def test_fill_larger_than_capacity_clamps_remaining_at_zero(self) -> None:
        # 65 L into a nominal 60 L tank: nothing of the old fuel counted.
        fills = [_fill(1, 1, "30", "85"), _fill(2, 2, "65", "10")]
        assert tank_ethanol_pcts(fills, CAP)[2] == D("10.00")

    def test_readingless_fill_after_the_last_full_tank_counts(self) -> None:
        # Fill 3 has no odometer (economy_sequence would drop it); tank % still moves:
        # 30 L at 30 + 30 L at 70 = 50.
        fills = [
            _fill(1, 1, "60", "10", odo="1000"),
            _fill(2, 5, "30", "50", odo="1400"),
            _fill(3, 9, "30", "70"),
        ]
        assert tank_ethanol_pcts(fills, CAP)[3] == D("50.00")

    def test_same_date_ordered_by_time_not_id(self) -> None:
        # id 1 at 18:00, id 2 at 08:00 the same day. 08:00 first: 10; then
        # 30 L at 70 onto 30 L at 10 = 40. By id it would be 70 then 10.
        fills = [
            _fill(1, 3, "30", "70", at=datetime(2026, 6, 3, 18, 0)),
            _fill(2, 3, "60", "10", at=datetime(2026, 6, 3, 8, 0)),
        ]
        assert tank_ethanol_pcts(fills, CAP) == {1: D("40.00"), 2: D("10.00")}

    def test_precision_carried_and_rounded_only_at_output(self) -> None:
        # 20 L at 85 onto 40 L at 10: 35; then 20 L at 0 onto 40 L at 35: 23.333..
        # then 20 L at 0 onto 40 L at 23.333..: 15.555.. -> 15.56 (rounding the
        # middle step to 23.33 would give 15.55).
        fills = [
            _fill(1, 1, "60", "10"),
            _fill(2, 2, "20", "85"),
            _fill(3, 3, "20", "0"),
            _fill(4, 4, "20", "0"),
        ]
        out = tank_ethanol_pcts(fills, CAP)
        assert out[3] == D("23.33")
        assert out[4] == D("15.56")

    def test_source_is_not_an_input(self) -> None:
        # The chain takes only the entered E%; an "assumed" 10 counts like a tester 10.
        assert "source" not in TankFill.__dataclass_fields__


class TestTankChainNullAndRestart:
    """C10 r5: after a NULL the chain stays NULL until a sensor reading or an empty tank."""

    def test_no_capacity_nulls_every_fill(self) -> None:
        fills = [_fill(1, 1, "60", "10"), _fill(2, 2, "30", "50")]
        assert tank_ethanol_pcts(fills, None) == {1: None, 2: None}
        assert tank_ethanol_pcts(fills, D("0")) == {1: None, 2: None}

    def test_missed_fillup_is_null_and_the_chain_stays_null(self) -> None:
        fills = [
            _fill(1, 1, "60", "10"),
            _fill(2, 4, "20", None, missed=True),
            # 30 L left of unknown E%: not guessed (r5), NULL
            _fill(3, 8, "30", "50"),
            # still 30 L of unknown E% left: NULL
            _fill(4, 12, "30", "10"),
        ]
        assert tank_ethanol_pcts(fills, CAP) == {1: D("10.00"), 2: None, 3: None, 4: None}

    def test_no_entered_pct_is_null_and_the_next_stays_null(self) -> None:
        fills = [_fill(1, 1, "60", "10"), _fill(2, 4, "30", None), _fill(3, 8, "30", "70")]
        assert tank_ethanol_pcts(fills, CAP) == {1: D("10.00"), 2: None, 3: None}

    def test_partial_without_gauge_is_null_and_the_next_stays_null(self) -> None:
        fills = [
            _fill(1, 1, "60", "10"),
            _fill(2, 4, "10", "85", full=False),
            _fill(3, 8, "30", "30"),
        ]
        assert tank_ethanol_pcts(fills, CAP) == {1: D("10.00"), 2: None, 3: None}

    def test_first_fill_with_fuel_already_in_is_null(self) -> None:
        assert tank_ethanol_pcts([_fill(1, 1, "30", "50")], CAP) == {1: None}

    def test_partial_with_a_gauge_after_a_null_stays_null(self) -> None:
        # 15 L of unknown E% left (gauge 25 % of 60): no guess.
        fills = [_fill(1, 1, "20", None), _fill(2, 2, "10", "85", full=False, level="25")]
        assert tank_ethanol_pcts(fills, CAP) == {1: None, 2: None}

    def test_sensor_correction_by_editing_an_earlier_fill(self) -> None:
        # Owner's sensor says fill 1 was really 20 %, not 10: later values move.
        before = [_fill(1, 1, "60", "10"), _fill(2, 4, "30", "85")]
        after = [_fill(1, 1, "60", "20"), _fill(2, 4, "30", "85")]
        assert tank_ethanol_pcts(before, CAP)[2] == D("47.50")  # (300 + 2550) / 60
        assert tank_ethanol_pcts(after, CAP)[2] == D("52.50")  # (600 + 2550) / 60

    def test_newest_fill(self) -> None:
        fills = [_fill(3, 2, "1", "1"), _fill(1, 9, "1", "1"), _fill(2, 9, "1", "1")]
        newest = newest_tank_fill(fills)
        assert newest is not None and newest.id == 2
        assert newest_tank_fill([]) is None


class TestTankChainSensorConfirmed:
    """C10 r5: a sensor-confirmed tank % overrides the fill's value and seeds the next."""

    def test_null_then_a_confirmed_fill_then_computed_from_it(self) -> None:
        fills = [
            _fill(1, 1, "30", "50"),  # 30 L of unknown left: NULL
            _fill(2, 4, "30", "10", confirmed="27.5"),  # sensor: 27.5
            # 30 L at 85 onto 30 L at 27.5: (825 + 2550) / 60 = 56.25
            _fill(3, 8, "30", "85"),
        ]
        chain = tank_ethanol_chain(fills, CAP)
        assert chain[1] == TankValue(effective=None, computed=None)
        assert chain[2] == TankValue(effective=D("27.50"), computed=None)
        assert chain[3] == TankValue(effective=D("56.25"), computed=D("56.25"))

    def test_confirmed_overrides_a_computed_value_and_both_show(self) -> None:
        fills = [
            _fill(1, 1, "60", "10"),
            # computed (300 + 1500) / 60 = 30; the sensor says 33
            _fill(2, 4, "30", "50", confirmed="33"),
            # 30 L at 10 onto 30 L at 33 (not 30): (990 + 300) / 60 = 21.5
            _fill(3, 8, "30", "10"),
        ]
        chain = tank_ethanol_chain(fills, CAP)
        assert chain[2] == TankValue(effective=D("33.00"), computed=D("30.00"))
        assert chain[3] == TankValue(effective=D("21.50"), computed=D("21.50"))
        assert tank_ethanol_pcts(fills, CAP) == {1: D("10.00"), 2: D("33.00"), 3: D("21.50")}

    def test_confirmed_on_a_missed_fill_seeds_the_next(self) -> None:
        fills = [
            _fill(1, 1, "60", "10"),
            _fill(2, 4, None, None, missed=True, confirmed="40"),
            # 30 L at 70 onto 30 L at 40: (1200 + 2100) / 60 = 55
            _fill(3, 8, "30", "70"),
        ]
        chain = tank_ethanol_chain(fills, CAP)
        assert chain[2] == TankValue(effective=D("40.00"), computed=None)
        assert chain[3].effective == D("55.00")

    def test_clearing_the_confirmed_value_reverts(self) -> None:
        with_sensor = [_fill(1, 1, "60", "10"), _fill(2, 4, "30", "50", confirmed="33")]
        without = [_fill(1, 1, "60", "10"), _fill(2, 4, "30", "50")]
        assert tank_ethanol_pcts(with_sensor, CAP)[2] == D("33.00")
        assert tank_ethanol_pcts(without, CAP)[2] == D("30.00")

    def test_confirmed_shows_without_a_tank_capacity(self) -> None:
        fills = [_fill(1, 1, "60", "10", confirmed="12"), _fill(2, 4, "30", "50")]
        chain = tank_ethanol_chain(fills, None)
        assert chain[1] == TankValue(effective=D("12.00"), computed=None)
        assert chain[2] == TankValue(effective=None, computed=None)

    def test_confirmed_is_carried_as_entered(self) -> None:
        # 30 L at 0 onto 30 L at 33.33: 16.665 -> 16.67 (half up)
        fills = [_fill(1, 1, "30", "10", confirmed="33.33"), _fill(2, 2, "30", "0")]
        assert tank_ethanol_pcts(fills, CAP)[2] == D("16.67")


class TestTankChainEmptyTankRestart:
    """C10 r5: remaining == 0 exactly starts the chain at the fill's own blend %."""

    def test_full_fill_reaching_capacity_restarts_after_a_null(self) -> None:
        fills = [
            _fill(1, 1, "30", None),
            _fill(2, 4, "60", "15"),  # 60 L into 60 L: nothing left, 15
            _fill(3, 8, "30", "85"),  # (450 + 2550) / 60 = 50
        ]
        assert tank_ethanol_pcts(fills, CAP) == {1: None, 2: D("15.00"), 3: D("50.00")}

    def test_gauge_reading_of_zero_restarts(self) -> None:
        fills = [
            _fill(1, 1, "30", None),
            _fill(2, 4, "20", "85", full=False, level="0"),  # empty: 85
            _fill(3, 8, "10", "10", full=False, level="50"),  # 30 L at 85 + 10 at 10 = 66.25
        ]
        assert tank_ethanol_pcts(fills, CAP) == {1: None, 2: D("85.00"), 3: D("66.25")}

    def test_one_millilitre_short_of_capacity_is_not_a_restart(self) -> None:
        fills = [_fill(1, 1, "30", None), _fill(2, 4, "59.999", "15")]
        assert tank_ethanol_pcts(fills, CAP) == {1: None, 2: None}


class TestReachableFromTheRoundedResult:
    """C07 r5 (F10, F11): reachable iff |result_pct - target| <= 0.01 in every branch."""

    def test_all_a_endpoint_within_the_tolerance_is_reachable(self) -> None:
        # 60 L, 30 L at 10, pumps 85/10, target 47.51: all A gives 47.50 (F10).
        distinct = plan_fill_to_full(D("60"), D("30"), D("10"), D("85"), D("10"), D("47.51"))
        equal = plan_fill_to_full(D("60"), D("30"), D("10"), D("85"), D("85"), D("47.51"))
        full = plan_fill_to_full(D("60"), D("60"), D("47.50"), D("85"), D("10"), D("47.51"))
        assert distinct.result_pct == equal.result_pct == full.result_pct == D("47.50")
        assert distinct.reachable is equal.reachable is full.reachable is True
        assert (distinct.pump_a_l, distinct.pump_b_l) == (D("30.000"), D("0.000"))

    def test_all_a_endpoint_past_the_tolerance_is_not(self) -> None:
        plan = plan_fill_to_full(D("60"), D("30"), D("10"), D("85"), D("10"), D("47.52"))
        assert plan.result_pct == D("47.50") and plan.reachable is False

    def test_all_b_endpoint_within_the_tolerance_is_reachable(self) -> None:
        # empty 60 L, pumps 85/10, target 9.99: all B gives 10.00
        plan = plan_fill_to_full(D("60"), D("0"), D("0"), D("85"), D("10"), D("9.99"))
        assert (plan.pump_a_l, plan.result_pct, plan.reachable) == (D("0.000"), D("10.00"), True)

    def test_tiny_tank_whose_rounded_volumes_miss_is_not_reachable(self) -> None:
        # cap 0.107 L, pumps 100/0, target 33.33: A = 0.03566 -> 0.036 L gives 33.64 % (F11)
        plan = plan_fill_to_full(D("0.107"), D("0"), D("0"), D("100"), D("0"), D("33.33"))
        assert plan.pump_a_l == D("0.036") and plan.result_pct == D("33.64")
        assert plan.reachable is False

    def test_no_reachable_plan_misses_by_more_than_the_tolerance(self) -> None:
        for cap_milli in range(100, 6000, 7):
            cap = D(cap_milli) / 1000
            for target in (D("33.33"), D("50.01"), D("66.67"), D("12.34")):
                plan = plan_fill_to_full(cap, D("0"), D("0"), D("100"), D("0"), target)
                assert plan.reachable is (abs(plan.result_pct - target) <= D("0.01")), (cap, target)


class TestTankFillClassification:
    """C09 r5 (F12): which no-amount missed fill-ups count as liquid fills."""

    @staticmethod
    def _missed(
        fuel_type_used: str | None = None,
        *,
        other: bool = False,
        confirmed: str | None = None,
        liters: str | None = None,
        kwh: str | None = None,
    ) -> bool:
        return is_tank_fill(
            liters=D(liters) if liters is not None else None,
            kwh=D(kwh) if kwh is not None else None,
            propane_liters=None,
            missed_fillup=True,
            fuel_type_used=fuel_type_used,
            confirmed_pct=D(confirmed) if confirmed is not None else None,
            vehicle_takes_other_fuel=other,
        )

    def test_single_fuel_vehicle_type_unset_is_a_tank_fill(self) -> None:
        assert self._missed() is True

    def test_phev_or_bi_fuel_type_unset_is_skipped(self) -> None:
        assert self._missed(other=True) is False

    @pytest.mark.parametrize("used", ["gasoline", "Gasoline", "e85", "diesel", "plugin_hybrid"])
    def test_a_tank_fuel_type_counts_even_on_a_phev(self, used: str) -> None:
        assert self._missed(used, other=True) is True

    @pytest.mark.parametrize("used", ["electric", "propane_lpg", "cng", "hydrogen", "other"])
    def test_a_non_tank_fuel_type_is_skipped(self, used: str) -> None:
        assert self._missed(used) is False

    def test_a_sensor_reading_makes_it_a_tank_fill(self) -> None:
        assert self._missed("electric", other=True, confirmed="30") is True

    def test_litres_always_count_and_kwh_never(self) -> None:
        assert self._missed("electric", other=True, liters="5") is True
        assert self._missed(kwh="10") is False

    @pytest.mark.parametrize(
        ("primary", "secondary", "other"),
        [
            ("Plug-in Hybrid", None, True),
            ("plugin_hybrid", None, True),
            ("gasoline", "propane_lpg", True),
            ("gasoline", "cng", True),
            ("e85", None, False),
            ("gasoline", None, False),
            (None, None, False),
            ("diesel", "gasoline", False),
        ],
    )
    def test_vehicle_has_other_fuel(
        self, primary: str | None, secondary: str | None, other: bool
    ) -> None:
        assert vehicle_has_other_fuel(primary, secondary) is other
