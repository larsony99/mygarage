"""Fuel blending math (fuel_blend): C02 totals, C03 blend %, C20 grade map, C21 rounding."""

import ast
from decimal import Decimal
from pathlib import Path

import pytest

import app.services.fuel_blend as fuel_blend
from app.services.fuel_blend import (
    LITERS_STEP,
    Part,
    blend_ethanol_pct,
    blend_totals,
    component_cost,
    q,
    shared_fuel_grade,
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
