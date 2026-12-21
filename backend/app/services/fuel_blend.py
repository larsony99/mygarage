"""Fuel blending math: a blended fill-up's totals, its ethanol percent, the
tank's ethanol percent fill to fill, and the fill-to-full pump split.

Pure functions, Decimal in and out (no float). Every computed value is
quantized ROUND_HALF_UP to its column's grain before it is stored or returned:
litres 0.001, money 0.01, price per litre 0.0001, percents 0.01.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal

from app.constants.fuel import (
    GRADES_FOR_FUEL_TYPE,
    PUMP_LABEL_FUEL_GRADES,
    FuelTypeEnum,
    normalize_fuel_type,
)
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


def blend_ethanol_pct_exact(components: Sequence[Part]) -> Decimal | None:
    """Volume-weighted ethanol percent, unrounded; None without components or any unknown E%."""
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
    return ethanol_liters / total_liters


def blend_ethanol_pct(components: Sequence[Part]) -> Decimal | None:
    """Volume-weighted ethanol percent to 0.01; None without components or any unknown E%."""
    exact = blend_ethanol_pct_exact(components)
    return q(exact, PCT_STEP) if exact is not None else None


# ---------------------------------------------------------------------------
# Tank ethanol percent (C09, C10)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TankFill:
    """What the tank chain reads off one liquid fill-up.

    `added_pct` is the E% the user entered on the fill's components (their
    unrounded blend %), None when nothing was entered. Its source (tester,
    label, assumed) never matters to the math. `confirmed_pct` is the tank %
    the car's flex-fuel sensor showed after the fill, None when not read.
    """

    id: int
    date: date
    liters: Decimal | None
    is_full_tank: bool
    added_pct: Decimal | None
    filled_at: datetime | None = None
    odometer_km: Decimal | None = None
    missed_fillup: bool = False
    tank_level_before_pct: Decimal | None = None
    confirmed_pct: Decimal | None = None


@dataclass(frozen=True)
class TankValue:
    """One fill's tank ethanol %, to 0.01.

    `effective` is the confirmed value when there is one, else `computed`;
    it is what the next fill's computation starts from (C10).
    """

    effective: Decimal | None
    computed: Decimal | None


#: Fuel types whose fill goes into the liquid tank the chain tracks (C09).
TANK_FUEL_TYPES: frozenset[FuelTypeEnum] = frozenset(
    {
        FuelTypeEnum.GASOLINE,
        FuelTypeEnum.HYBRID,
        FuelTypeEnum.PLUGIN_HYBRID,
        FuelTypeEnum.E85,
        FuelTypeEnum.DIESEL,
    }
)

#: A vehicle fuel that isn't the liquid tank: a missed fill-up on a vehicle
#: that also takes one of these may have been that fuel (C09 r5, F12).
_OTHER_FUELS: frozenset[FuelTypeEnum] = frozenset(
    {
        FuelTypeEnum.ELECTRIC,
        FuelTypeEnum.PROPANE_LPG,
        FuelTypeEnum.CNG,
        FuelTypeEnum.HYDROGEN,
    }
)


def _canonical(fuel_type: str | None) -> FuelTypeEnum | None:
    if fuel_type is None or not fuel_type.strip():
        return None
    return normalize_fuel_type(fuel_type)


def vehicle_has_other_fuel(fuel_type: str | None, fuel_type_secondary: str | None) -> bool:
    """Whether the vehicle also takes a fuel that isn't the liquid tank (PHEV, LPG bi-fuel...)."""
    primary = _canonical(fuel_type)
    secondary = _canonical(fuel_type_secondary)
    return (
        primary == FuelTypeEnum.PLUGIN_HYBRID
        or primary in _OTHER_FUELS
        or secondary in _OTHER_FUELS
    )


def is_tank_fill(
    *,
    liters: Decimal | None,
    kwh: Decimal | None,
    propane_liters: Decimal | None,
    missed_fillup: bool,
    fuel_type_used: str | None,
    confirmed_pct: Decimal | None,
    vehicle_takes_other_fuel: bool,
) -> bool:
    """Whether a record is a liquid fill the tank chain walks (C09).

    Litres make it one. A kWh or propane record never is. A missed fill-up
    with no amounts is one when its fuel type says the liquid tank: a sensor
    reading on it, a tank `fuel_type_used`, or (type unset) a vehicle with no
    second, non-liquid fuel. A skipped charge or LPG fill on a PHEV or
    bi-fuel vehicle is left out, so it doesn't break the petrol chain (F12).
    """
    if liters is not None and liters > 0:
        return True
    if not missed_fillup or kwh is not None or propane_liters is not None:
        return False
    if confirmed_pct is not None:
        return True
    if fuel_type_used is not None and fuel_type_used.strip():
        return _canonical(fuel_type_used) in TANK_FUEL_TYPES
    return not vehicle_takes_other_fuel


def tank_order_key(fill: TankFill) -> tuple[date, datetime, bool, Decimal, int]:
    """(date, time filled or start of day, odometer with none last, id)."""
    when = fill.filled_at if fill.filled_at is not None else datetime.combine(fill.date, time.min)
    when = when.replace(tzinfo=None)
    return (
        fill.date,
        when,
        fill.odometer_km is None,
        fill.odometer_km if fill.odometer_km is not None else Decimal(0),
        fill.id,
    )


def _tank_computed(fill: TankFill, capacity: Decimal, before: Decimal | None) -> Decimal | None:
    """The tank's E% right after `fill` from the entered figures, unrounded; None when unknown.

    `before` is the previous fill's effective tank E%, None when it has none
    or there is no previous fill. Fuel left in the tank is never assumed to
    be any E% (C10): with some left and no `before`, the value is unknown.
    Only a fill with nothing left (remaining == 0) starts the chain afresh.
    """
    if fill.missed_fillup:
        return None  # fuel of unknown amount and E% went in
    if fill.liters is None or fill.liters <= 0 or fill.added_pct is None:
        return None
    liters = Decimal(fill.liters)
    if fill.is_full_tank:
        remaining = max(Decimal(0), capacity - liters)
    elif fill.tank_level_before_pct is not None:
        remaining = Decimal(fill.tank_level_before_pct) / 100 * capacity
    else:
        return None  # a partial fill with no gauge: the fuel already in is unknown
    if remaining <= 0:
        return fill.added_pct
    if before is None:
        return None  # fuel of unknown E% is still in the tank
    return (remaining * before + liters * fill.added_pct) / (remaining + liters)


def tank_ethanol_chain(fills: Sequence[TankFill], capacity: Decimal | None) -> dict[int, TankValue]:
    """Each liquid fill's effective and computed tank E% after filling, keyed by fill id.

    Walked in (date, time, odometer, id) order. A fill's effective value is
    its sensor-confirmed one when set, else the computed one; the effective
    value is carried to the next fill at full precision (a confirmed value
    is carried as entered) and every value is rounded only at output.
    Without a tank capacity nothing can be computed, so the computed values
    are all None and only confirmed values show.
    """
    cap = Decimal(capacity) if capacity is not None and capacity > 0 else None
    out: dict[int, TankValue] = {}
    before: Decimal | None = None
    for fill in sorted(fills, key=tank_order_key):
        computed = _tank_computed(fill, cap, before) if cap is not None else None
        effective = Decimal(fill.confirmed_pct) if fill.confirmed_pct is not None else computed
        out[fill.id] = TankValue(
            effective=q(effective, PCT_STEP) if effective is not None else None,
            computed=q(computed, PCT_STEP) if computed is not None else None,
        )
        before = effective
    return out


def tank_ethanol_pcts(
    fills: Sequence[TankFill], capacity: Decimal | None
) -> dict[int, Decimal | None]:
    """Each liquid fill's effective tank E% after filling, to 0.01, keyed by fill id (C10)."""
    return {fid: value.effective for fid, value in tank_ethanol_chain(fills, capacity).items()}


def newest_tank_fill(fills: Sequence[TankFill]) -> TankFill | None:
    """The last liquid fill in tank order, or None."""
    return max(fills, key=tank_order_key) if fills else None


# ---------------------------------------------------------------------------
# Fill-to-full blend calculator (C06, C07, C21)
# ---------------------------------------------------------------------------

#: How close a result has to be to the target to count as reaching it (C07).
REACH_TOLERANCE_PP = Decimal("0.01")

#: Decimal division noise allowed when testing 0 <= A <= Fill before rounding:
#: far below the 0.001 L grain, so it never turns a real miss into a hit.
_LITRE_NOISE = Decimal("1e-12")


@dataclass(frozen=True)
class FillPlan:
    """How much of each pump fills the tank to full.

    `pump_a_l + pump_b_l == fill_l` exactly. `result_pct` is the tank % those
    volumes give; `closest_pct` is the same number (the nearest the pumps can
    get when `reachable` is False).
    """

    reachable: bool
    fill_l: Decimal
    pump_a_l: Decimal
    pump_b_l: Decimal
    result_pct: Decimal
    closest_pct: Decimal


def plan_fill_to_full(
    cap_l: Decimal,
    current_l: Decimal,
    current_pct: Decimal,
    pump_a_pct: Decimal,
    pump_b_pct: Decimal,
    target_pct: Decimal,
) -> FillPlan:
    """Split the fuel that fills the tank between pump A and pump B to hit `target_pct`.

    Fill = cap - current; A = (cap*T - current*current% - Fill*B%) / (A% - B%);
    B = Fill - A. Never a negative volume (C07): a full or over-full tank gets
    no fuel; equal pumps put it all on A; a target past what the pumps can
    give fills with the one pump that gets closest. Volumes round half up to
    0.001 L and B is Fill minus rounded A, so the parts sum to Fill exactly.
    Raises ValueError for a capacity <= 0, a negative current volume or a
    percent outside 0-100.
    """
    cap = Decimal(cap_l)
    current = Decimal(current_l)
    cur_pct = Decimal(current_pct)
    a_pct = Decimal(pump_a_pct)
    b_pct = Decimal(pump_b_pct)
    target = Decimal(target_pct)
    if cap <= 0:
        raise ValueError("The tank capacity must be more than 0")
    if current < 0:
        raise ValueError("The fuel already in the tank can't be negative")
    for pct in (cur_pct, a_pct, b_pct, target):
        if not Decimal(0) <= pct <= Decimal(100):
            raise ValueError("Ethanol percents are 0-100")

    fill = cap - current
    if fill <= 0:
        result = q(cur_pct, PCT_STEP)
        zero = q(Decimal(0), LITERS_STEP)
        return FillPlan(_reaches(result, target), zero, zero, zero, result, result)

    fill_l = q(fill, LITERS_STEP)

    def mix(a_l: Decimal, b_l: Decimal) -> Decimal:
        total = current + a_l + b_l
        if total <= 0:
            return cur_pct
        return (current * cur_pct + a_l * a_pct + b_l * b_pct) / total

    if a_pct == b_pct:
        result = q(mix(fill_l, Decimal(0)), PCT_STEP)
        return FillPlan(
            _reaches(result, target), fill_l, fill_l, q(Decimal(0), LITERS_STEP), result, result
        )

    a_exact = (cap * target - current * cur_pct - fill * b_pct) / (a_pct - b_pct)
    if a_exact < -_LITRE_NOISE:
        a_l = q(Decimal(0), LITERS_STEP)  # past what pump B alone gives: all B
    elif a_exact > fill + _LITRE_NOISE:
        a_l = fill_l  # past what pump A alone gives: all A
    else:
        a_l = min(q(max(a_exact, Decimal(0)), LITERS_STEP), fill_l)
    b_l = fill_l - a_l
    result = q(mix(a_l, b_l), PCT_STEP)
    return FillPlan(_reaches(result, target), fill_l, a_l, b_l, result, result)


def _reaches(result_pct: Decimal, target_pct: Decimal) -> bool:
    """Whether the rounded result is within REACH_TOLERANCE_PP of the target (C07 r5).

    The same test in every branch, on the figure the response shows: an
    all-A or all-B endpoint that lands within 0.01 pp counts as reached (F10),
    and a tiny tank whose 0.001 L volumes miss by more does not (F11).
    """
    return abs(result_pct - target_pct) <= REACH_TOLERANCE_PP
