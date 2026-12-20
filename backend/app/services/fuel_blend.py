"""Fuel blending math: a blended fill-up's totals and its ethanol percent.

Pure functions, Decimal in and out (no float). Every computed value is
quantized ROUND_HALF_UP to its column's grain before it is stored or returned:
litres 0.001, money 0.01, price per litre 0.0001, percents 0.01.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.constants.fuel import GRADES_FOR_FUEL_TYPE, PUMP_LABEL_FUEL_GRADES, normalize_fuel_type
from app.schemas._money import MONEY_MAX, UNIT_PRICE_MAX

LITERS_STEP = Decimal("0.001")
MONEY_STEP = Decimal("0.01")
PRICE_STEP = Decimal("0.0001")
PCT_STEP = Decimal("0.01")

REBATE_OVER_GROSS = "The rebate can't be more than what the pumps charged"
MIXED_PRICING = "Give every component a price or cost, or none of them"
LITERS_OVER_CAP = "The components add up to more fuel than one fill-up can hold"
COST_OVER_CAP = "The components add up to more money than one fill-up can cost"
PRICE_OVER_CAP = "The components work out to a price per litre past what a fill-up can store"

#: The typed parent's `liters` bound (FuelRecordCreate). A computed total past
#: it, or past MONEY_MAX / UNIT_PRICE_MAX, couldn't be typed, stored on every
#: database or imported back from the app's own export (C02, C13).
PARENT_LITERS_MAX = Decimal("9999.999")

#: The fuel types a pump label's grade belongs to: those whose grades include
#: one the labels map to (petrol, the hybrids, flex E85). On any other
#: `fuel_type_used`, e.g. diesel, the labels name no grade of that fuel.
LABEL_GRADE_FUEL_TYPES: frozenset[str] = frozenset(
    fuel_type.value
    for fuel_type, grades in GRADES_FOR_FUEL_TYPE.items()
    if set(grades) & set(PUMP_LABEL_FUEL_GRADES.values())
)


def q(value: Decimal, step: Decimal) -> Decimal:
    """`value` rounded half up to `step`."""
    return value.quantize(step, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Part:
    """What the math reads off a component, ORM row or request alike."""

    liters: Decimal
    price_per_unit: Decimal | None = None
    cost: Decimal | None = None
    pump_label: str | None = None
    ethanol_pct: Decimal | None = None


def is_priced(component: Part) -> bool:
    """A component with a price or a cost."""
    return component.price_per_unit is not None or component.cost is not None


def component_cost(component: Part) -> Decimal | None:
    """The component's gross cost: as sent, else litres x price to the cent."""
    if component.cost is not None:
        return q(Decimal(component.cost), MONEY_STEP)
    if component.price_per_unit is not None:
        return q(Decimal(component.liters) * Decimal(component.price_per_unit), MONEY_STEP)
    return None


@dataclass(frozen=True)
class BlendTotals:
    """The parent fill-up's figures, from its components.

    `priced` False means no component carries a price: the parent's cost,
    rebate and price stay what the user typed, and only `liters` and
    `fuel_grade` come from here.
    """

    liters: Decimal
    priced: bool
    cost: Decimal | None
    price_per_unit: Decimal | None
    fuel_grade: str | None


def shared_fuel_grade(components: Sequence[Part]) -> str | None:
    """The EN 16942 grade every component's pump label names, else None."""
    labels = {c.pump_label for c in components}
    if len(labels) != 1:
        return None
    label = next(iter(labels))
    grade = PUMP_LABEL_FUEL_GRADES.get(label) if label is not None else None
    return grade.value if grade is not None else None


def blend_fuel_grade(components: Sequence[Part], fuel_type_used: str | None) -> str | None:
    """The parent grade: the shared label grade, unless the fill is another fuel.

    A `fuel_type_used` outside LABEL_GRADE_FUEL_TYPES (diesel, LPG, ...) gets
    no petrol grade, so a diesel fill with E10-labelled components stores NULL
    and its `fuel_type_used` stays as sent (C02). The stored type is compared
    in canonical form, so a legacy `Gasoline` row counts as gasoline; a type
    that names no known fuel gets no petrol grade either.
    """
    if fuel_type_used is not None and fuel_type_used.strip():
        canonical = normalize_fuel_type(fuel_type_used)
        if canonical is None or canonical.value not in LABEL_GRADE_FUEL_TYPES:
            return None
    return shared_fuel_grade(components)


def blend_totals(
    components: Sequence[Part],
    rebate: Decimal | None,
    fuel_type_used: str | None = None,
) -> BlendTotals:
    """The parent totals for a non-empty component list.

    Raises ValueError when the rebate is more than the gross of a priced
    blend, when some components are priced and some aren't, or when a
    computed total passes a typed parent's bound (litres, MONEY_MAX,
    UNIT_PRICE_MAX).
    """
    if not components:
        raise ValueError("A blend needs at least one component")
    liters = q(sum((Decimal(c.liters) for c in components), Decimal(0)), LITERS_STEP)
    if liters > PARENT_LITERS_MAX:
        raise ValueError(LITERS_OVER_CAP)
    grade = blend_fuel_grade(components, fuel_type_used)
    priced = [is_priced(c) for c in components]
    if not any(priced):
        return BlendTotals(liters, False, None, None, grade)
    if not all(priced):
        raise ValueError(MIXED_PRICING)
    costs = [component_cost(c) for c in components]
    gross = sum((cost for cost in costs if cost is not None), Decimal(0))
    if gross > MONEY_MAX:
        raise ValueError(COST_OVER_CAP)
    rebate_value = Decimal(rebate) if rebate is not None else Decimal(0)
    if rebate_value > gross:
        raise ValueError(REBATE_OVER_GROSS)
    cost = q(gross - rebate_value, MONEY_STEP)
    price = q(gross / liters, PRICE_STEP) if liters > 0 else None
    if price is not None and price > UNIT_PRICE_MAX:
        raise ValueError(PRICE_OVER_CAP)
    return BlendTotals(liters, True, cost, price, grade)


def blend_ethanol_pct(components: Sequence[Part]) -> Decimal | None:
    """Volume-weighted ethanol percent; None without components or any unknown E%."""
    if not components:
        return None
    total_liters = Decimal(0)
    ethanol_liters = Decimal(0)
    for c in components:
        if c.ethanol_pct is None:
            return None
        total_liters += Decimal(c.liters)
        ethanol_liters += Decimal(c.liters) * Decimal(c.ethanol_pct)
    if total_liters <= 0:
        return None
    return q(ethanol_liters / total_liters, PCT_STEP)
