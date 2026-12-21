"""Pydantic schemas for Fuel Record operations.

Canonical units (since v2.26.2): SI metric.
- odometer_km, liters, propane_liters, tank_size_kg
- price_per_unit denominator depends on price_basis (per_volume = per liter,
  per_weight = per kilogram, per_kwh = per kWh, per_tank = per tank)
- l_per_100km is computed on the fly from liters + odometer_km deltas

Issue #69 extended fuel tracking adds (all optional):
- filled_at: optional fill-up timestamp; required for OBC auto-suggest
- station: address_book FK + freetext fallback ("one-time visit")
- driver: user FK + freetext fallback
- payment_method, trip_type: validated against the constants/fuel.py enums
- outside_temp_c: canonical Celsius
- obc_l_per_100km / obc_avg_speed_kmh / obc_trip_duration_s
- fuel_type_used: actual fuel dispensed (multi-fuel vehicles only)

The legacy free-text `fuel_type` alias was retired by migration 089;
`fuel_type_used` is the only fuel-type field on a record, and it is
validated against `FuelTypeEnum`.
"""

from collections.abc import Sequence
from datetime import date as date_type
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    Field,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.constants.fuel import (
    ETHANOL_PUMP_LABELS,
    ETHANOL_SOURCES,
    FUEL_GRADE_VALUES,
    FUEL_TYPE_VALUES,
    MAX_FUEL_COMPONENTS,
    PAYMENT_METHOD_VALUES,
    TRIP_TYPE_VALUES,
    UNKNOWN_ETHANOL_SOURCE,
    UNKNOWN_FUEL_TYPE,
    UNKNOWN_PAYMENT_METHOD,
    UNKNOWN_PUMP_LABEL,
    UNKNOWN_TRIP_TYPE,
)
from app.schemas._figures import to_stored_tenth
from app.schemas._money import OptionalMoney, OptionalUnitPrice
from app.schemas._nullability import reject_null

PRICE_BASIS_VALUES = ("per_volume", "per_weight", "per_tank", "per_kwh")
CHARGE_LEVEL_VALUES = ("L1", "L2", "DCFC")
CHARGE_LOCATION_VALUES = ("home", "public")


def _validate_payment_method(v: str | None) -> str | None:
    if v is not None and v not in PAYMENT_METHOD_VALUES:
        raise ValueError(UNKNOWN_PAYMENT_METHOD)
    return v


def _validate_trip_type(v: str | None) -> str | None:
    if v is not None and v not in TRIP_TYPE_VALUES:
        raise ValueError(UNKNOWN_TRIP_TYPE)
    return v


def _validate_fuel_type_enum(v: str | None) -> str | None:
    if v is not None and v not in FUEL_TYPE_VALUES:
        raise ValueError(UNKNOWN_FUEL_TYPE)
    return v


def _validate_price_basis(v: str | None) -> str | None:
    if v is not None and v not in PRICE_BASIS_VALUES:
        raise ValueError("That way of pricing a fill isn't one the app knows")
    return v


def _validate_charge_level(v: str | None) -> str | None:
    if v is not None and v not in CHARGE_LEVEL_VALUES:
        raise ValueError("The charging level has to be L1, L2 or DCFC")
    return v


def _validate_charge_location(v: str | None) -> str | None:
    if v is not None and v not in CHARGE_LOCATION_VALUES:
        raise ValueError("That charging location isn't one the app knows")
    return v


DIESEL_GRADE_VALUES = ("onroad", "offroad")
#: The two octane scales: Research Octane Number, printed on European
#: pumps, and the (R+M)/2 Anti-Knock Index of North American ones.
OCTANE_SCALE_VALUES = ("RON", "AKI")


def _validate_octane(v: int | None) -> int | None:
    """50-150 covers AKI and RON ranges plus race fuel; rejects fat-fingers.

    Module-level (not inline on a schema) because the CSV/JSON importers
    construct ORM rows directly and must run the same check per-row.
    """
    if v is not None and not (50 <= v <= 150):
        raise ValueError("The octane rating has to be between 50 and 150")
    return v


def _validate_octane_scale(v: str | None) -> str | None:
    """'RON' | 'AKI', case-insensitive; blank clears.

    Module-level like its siblings: the CSV/JSON importers construct rows
    outside Pydantic and run the same check per row.
    """
    if v is None:
        return None
    cleaned = v.strip().upper()
    if not cleaned:
        return None
    if cleaned not in OCTANE_SCALE_VALUES:
        raise ValueError("The octane scale has to be RON or AKI")
    return cleaned


def _validate_diesel_grade(v: str | None) -> str | None:
    """'onroad' | 'offroad': the US clear-vs-dyed (farm) distinction."""
    if v is not None and v not in DIESEL_GRADE_VALUES:
        raise ValueError("The diesel grade has to be onroad or offroad")
    return v


def _validate_fuel_grade(v: str | None) -> str | None:
    """An EN 16942 label (E10, B7, XTL…), case-insensitive; blank clears (#211).

    Module-level like its two siblings: the CSV/JSON importers and the ingest
    payload construct rows outside Pydantic and run the same check per row.
    """
    if v is None:
        return None
    cleaned = v.strip().upper()
    if not cleaned:
        return None
    if cleaned not in FUEL_GRADE_VALUES:
        raise ValueError("That fuel grade isn't one the app knows")
    return cleaned


def validate_pump_label(v: str | None) -> str | None:
    """An ETHANOL_PUMP_LABELS value (E0, E10, E85…), case-insensitive; blank clears.

    Module-level so the station-reading schema and the importers run the same check.
    """
    if v is None:
        return None
    cleaned = v.strip().upper()
    if not cleaned:
        return None
    if cleaned not in ETHANOL_PUMP_LABELS:
        raise ValueError(UNKNOWN_PUMP_LABEL)
    return cleaned


def validate_ethanol_source(v: str | None) -> str | None:
    """'tester' | 'label' | 'assumed', case-insensitive; blank clears."""
    if v is None:
        return None
    cleaned = v.strip().lower()
    if not cleaned:
        return None
    if cleaned not in ETHANOL_SOURCES:
        raise ValueError(UNKNOWN_ETHANOL_SOURCE)
    return cleaned


COMPONENTS_NOT_ON_MISSED = "A missed fill-up can't be split into pumps"
COMPONENTS_NOT_WITH_OTHER_FUELS = (
    "Only a liquid fill-up can be split into pumps, not kWh or propane"
)
SOURCE_NEEDS_PCT = "Give the ethanol percent the source is for"
PCT_NEEDS_SOURCE = "Say where the ethanol percent came from: tester, label or assumed"


class FuelRecordComponentInput(BaseModel):
    """One pump's fuel in a blended fill-up (metric canonical: litres, per litre)."""

    liters: Decimal = Field(
        ..., description="Fuel from this pump in liters", gt=0, le=9999.999, decimal_places=3
    )
    price_per_unit: OptionalUnitPrice = Field(
        default=None, description="This pump's price per liter"
    )
    cost: OptionalMoney = Field(
        default=None, description="What this pump charged, before the fill-up's rebate"
    )
    pump_label: str | None = Field(
        default=None,
        description=f"The pump's label, one of {ETHANOL_PUMP_LABELS}",
        max_length=10,
    )
    ethanol_pct: Decimal | None = Field(
        default=None, description="Ethanol percent by volume, 0-100", ge=0, le=100, decimal_places=2
    )
    ethanol_source: str | None = Field(
        default=None,
        description=f"Where ethanol_pct came from, one of {ETHANOL_SOURCES}",
        max_length=10,
    )

    @field_validator("pump_label")
    @classmethod
    def _check_pump_label(cls, v: str | None) -> str | None:
        return validate_pump_label(v)

    @field_validator("ethanol_source")
    @classmethod
    def _check_ethanol_source(cls, v: str | None) -> str | None:
        return validate_ethanol_source(v)

    @model_validator(mode="after")
    def _source_goes_with_pct(self) -> FuelRecordComponentInput:
        if self.ethanol_source is not None and self.ethanol_pct is None:
            raise ValueError(SOURCE_NEEDS_PCT)
        if self.ethanol_pct is not None and self.ethanol_source is None:
            raise ValueError(PCT_NEEDS_SOURCE)
        return self


class FuelRecordComponentResponse(BaseModel):
    """One pump's fuel in a blended fill-up, as stored."""

    id: int
    position: int
    liters: Decimal = Field(description="Fuel from this pump in liters")
    price_per_unit: Decimal | None = Field(default=None, description="This pump's price per liter")
    cost: Decimal | None = Field(
        default=None, description="What this pump charged, before the fill-up's rebate"
    )
    pump_label: str | None = Field(default=None, description="The pump's label")
    ethanol_pct: Decimal | None = Field(
        default=None, description="Ethanol percent by volume, 0-100"
    )
    ethanol_source: str | None = Field(
        default=None, description="Where ethanol_pct came from: tester, label or assumed"
    )

    model_config = {"from_attributes": True}


def check_components(
    components: Sequence[object],
    *,
    missed_fillup: bool,
    kwh: object,
    propane_liters: object,
    tank_size_kg: object,
) -> None:
    """Raise ValueError when a fill-up can't carry these components.

    Shared by create and update (which checks the merged record). The count,
    each component's own fields and the priced-or-not rule are checked
    elsewhere: the first two by the schema, the last by `fuel_blend.blend_totals`.
    """
    if not components:
        return
    if len(components) > MAX_FUEL_COMPONENTS:
        raise ValueError("A fill-up takes at most ten components")
    if missed_fillup:
        raise ValueError(COMPONENTS_NOT_ON_MISSED)
    if kwh is not None or propane_liters is not None or tank_size_kg is not None:
        raise ValueError(COMPONENTS_NOT_WITH_OTHER_FUELS)


#: What a sensor-confirmed tank percent on a charge or propane record gets told.
CONFIRMED_PCT_NOT_ON_OTHER_FUELS = (
    "A flex-fuel sensor reading belongs on a liquid fill-up, not a kWh or propane record"
)


def check_confirmed_pct(
    confirmed_pct: object, *, kwh: object, propane_liters: object, tank_size_kg: object
) -> None:
    """Raise ValueError when a sensor-confirmed tank % sits on a non-liquid record (C10).

    Shared by create, update (merged record) and both importers. A missed
    fill-up may carry one: the sensor still reads the tank.
    """
    if confirmed_pct is None:
        return
    if kwh is not None or propane_liters is not None or tank_size_kg is not None:
        raise ValueError(CONFIRMED_PCT_NOT_ON_OTHER_FUELS)


#: The decimal places a sensor-confirmed tank % takes, on the API and in imports.
CONFIRMED_PCT_DECIMAL_PLACES = 2

#: The same precision rule the API's Field(decimal_places=...) applies, so an
#: import refuses exactly what a create or update 422s.
_CONFIRMED_PCT_PRECISION = TypeAdapter(
    Annotated[Decimal, Field(decimal_places=CONFIRMED_PCT_DECIMAL_PLACES)]
)


def check_confirmed_pct_precision(confirmed_pct: Decimal | None, *, name: str) -> None:
    """Raise ValueError when an imported sensor % is finer than the API takes (C10, F14).

    The importers' bounds check (`_within_api_bounds`) leaves precision alone
    because converted figures run past their columns' places. This value is
    never converted, so a 12.345 in a file is a typo or a foreign tool, and
    rounding it to 12.35 would store a reading the sensor never showed.
    """
    if confirmed_pct is None:
        return
    try:
        _CONFIRMED_PCT_PRECISION.validate_python(confirmed_pct)
    except ValidationError:
        raise ValueError(
            f"{name} takes at most {CONFIRMED_PCT_DECIMAL_PLACES} decimal places, "
            f"not {format(confirmed_pct, 'f')}"
        ) from None


#: 10,000 hours, past any trip timer an OBC shows and well inside the int4 column
#: (2,147,483,647), which PostgreSQL's driver answered with a 500 past its top.
OBC_TRIP_DURATION_MAX_S = 36_000_000

#: What a trip duration the parser can't read gets told.
OBC_DURATION_FORMAT = "Enter the trip duration as seconds, HH:MM or HH:MM:SS"


def _parse_obc_trip_duration(v: object) -> int | None:
    """Accept OBC trip duration as ``int`` seconds OR an ``HH:MM`` /
    ``HH:MM:SS`` string and store canonical seconds.

    Surfaced by issue #69: many onboard computers display trip
    duration as ``HH:MM`` (e.g. the reporter's reads ``02:15``).
    Forcing users to convert to seconds before submitting was
    friction; accepting the raw OBC string and converting
    server-side keeps canonical-seconds storage while improving UX.
    The frontend can keep sending integer seconds for the
    auto-suggest path. Create and update both run it: the edit form
    sends the same raw text.
    """
    if v is None or v == "":
        return None
    if isinstance(v, int) and not isinstance(v, bool):
        return v
    if isinstance(v, str):
        s = v.strip()
        if not s:
            return None
        parts = s.split(":")
        if len(parts) not in (1, 2, 3) or not all(p.isdigit() for p in parts):
            raise ValueError(OBC_DURATION_FORMAT)
        try:
            numbers = [int(p) for p in parts]
        except ValueError:
            # A superscript passes isdigit() but int() refuses it, in its own words.
            raise ValueError(OBC_DURATION_FORMAT) from None
        if len(numbers) == 1:
            return numbers[0]
        # Indexed, not unpacked: the body sweep can't prove an unpacking's length.
        hours = numbers[0]
        minutes = numbers[1]
        seconds = numbers[2] if len(numbers) == 3 else 0
        if minutes >= 60 or seconds >= 60:
            raise ValueError("The trip duration's minutes and seconds have to be under 60")
        return hours * 3600 + minutes * 60 + seconds
    raise ValueError(OBC_DURATION_FORMAT)


# The fields `check_reading_and_amount` reads, which an update must hold to
# the rule when it sends any of them.
READING_AND_AMOUNT_FIELDS = frozenset(
    {
        "odometer_km",
        "engine_hours",
        "liters",
        "propane_liters",
        "kwh",
        "tank_size_kg",
        "tank_quantity",
        "missed_fillup",
        "is_full_tank",
    }
)


# The fill-up rule's words. The form's banner shows them as is, so plain words
# only; an update's merged record gets the same ones from fuel_service.
FILL_UP_NEEDS_READING = (
    "A full tank needs an odometer reading, or engine hours on a vehicle tracked by hours"
)
FILL_UP_NEEDS_AMOUNT = "A fill-up needs an amount, unless it's marked as missed"


def check_reading_and_amount(
    *,
    odometer_km: object,
    engine_hours: object,
    liters: object,
    propane_liters: object,
    kwh: object,
    tank_size_kg: object,
    tank_quantity: object,
    missed_fillup: bool,
    is_full_tank: bool,
) -> None:
    """Raise ValueError for a full tank with no reading or a fill-up with no amount.

    Create's rule, shared so an update can hold the merged record to it
    (see `FuelRecordCreate._require_odometer_and_fuel_amount` for the why).
    """
    has_propane_amount = propane_liters is not None or (
        tank_size_kg is not None and tank_quantity is not None
    )
    is_tank_refill = has_propane_amount and liters is None and kwh is None and not missed_fillup

    has_reading = odometer_km is not None or engine_hours is not None
    # A partial can go without one: economy folds it into the next full tank by date (#337).
    if not has_reading and not is_tank_refill and is_full_tank:
        raise ValueError(FILL_UP_NEEDS_READING)

    if missed_fillup:
        return

    has_amount = liters is not None or kwh is not None or has_propane_amount
    if not has_amount:
        raise ValueError(FILL_UP_NEEDS_AMOUNT)


class FuelRecordBase(BaseModel):
    """Base fuel record schema with common fields (metric canonical)."""

    date: date_type = Field(..., description="Fill-up date")
    filled_at: datetime | None = Field(
        default=None,
        description=(
            "Optional fill-up timestamp (naive local). Required for OBC "
            "auto-suggest from a matching DriveSession."
        ),
    )
    odometer_km: Decimal | None = Field(
        default=None, description="Odometer reading in kilometers", ge=0, le=99999999.99
    )
    engine_hours: Annotated[Decimal | None, AfterValidator(to_stored_tenth)] = Field(
        default=None,
        description=(
            "Engine-hours reading at this fill-up (hour-metered vehicles). "
            "Dimensionless, no unit conversion. Auto-syncs to hours history."
        ),
        ge=0,
        le=9999999.9,
    )
    liters: Decimal | None = Field(
        default=None, description="Fuel amount in liters", ge=0, le=9999.999, decimal_places=3
    )
    propane_liters: Decimal | None = Field(
        default=None,
        description="Propane amount in liters",
        ge=0,
        le=9999.999,
        decimal_places=3,
    )
    tank_size_kg: Decimal | None = Field(
        default=None, description="Propane tank size in kilograms", ge=0, le=Decimal("9999.999")
    )
    tank_quantity: int | None = Field(default=None, description="Number of propane tanks", ge=1)
    kwh: Decimal | None = Field(
        default=None,
        description="Energy amount in kilowatt-hours",
        ge=0,
        le=99999.999,
        decimal_places=3,
    )
    soc_start_pct: Decimal | None = Field(
        default=None, description="Battery SOC at session start (%)", ge=0, le=100
    )
    soc_end_pct: Decimal | None = Field(
        default=None, description="Battery SOC at session end (%)", ge=0, le=100
    )
    charge_level: str | None = Field(
        default=None, description="Charger level: L1 / L2 / DCFC", max_length=10
    )
    charge_location: str | None = Field(
        default=None, description="Charge location: home / public", max_length=20
    )
    battery_soh_pct: Decimal | None = Field(
        default=None, description="Optional battery state-of-health (%)", ge=0, le=100
    )
    cost: OptionalMoney = Field(default=None, description="Total cost, net of any rebate")
    rebate: OptionalMoney = Field(
        default=None, description="Rebate/discount/points redeemed; already deducted from cost"
    )
    price_per_unit: OptionalUnitPrice = Field(
        default=None,
        description=(
            "Price per unit; denominator depends on price_basis "
            "(per_volume=per liter, per_weight=per kg, per_kwh=per kWh, per_tank=per tank)"
        ),
    )
    price_basis: str | None = Field(
        default=None,
        description="Price denominator: per_volume / per_weight / per_tank / per_kwh",
        max_length=12,
    )
    fuel_type_used: str | None = Field(
        default=None,
        description=(
            "Actual fuel dispensed for this fill-up (canonical enum). Only "
            "surfaced in UI when the vehicle has a secondary fuel capability."
        ),
        max_length=20,
    )
    # #164: no rules here, per the note at the bottom of this class. The
    # response inherits these and must read whatever the DB holds, so the inputs
    # wire _validate_octane/_validate_diesel_grade, like price_basis,
    # charge_level and charge_location above.
    octane: int | None = Field(
        default=None, description="Octane rating for gasoline/E85 fill-ups (AKI or RON)"
    )
    octane_scale: str | None = Field(
        default=None,
        description="The scale `octane` was read on: 'RON' or 'AKI'; null when unknown",
        max_length=3,
    )
    diesel_grade: str | None = Field(
        default=None,
        description="Diesel grade: 'onroad' (clear) or 'offroad' (dyed/farm)",
        max_length=10,
    )
    fuel_grade: str | None = Field(
        default=None,
        description="EN 16942 pump label of the fuel dispensed (E5, E10, E85, B7, B10, XTL, LPG, CNG…)",
        max_length=10,
    )
    is_full_tank: bool = Field(default=True, description="Full tank fill-up")
    tank_level_before_pct: Decimal | None = Field(
        default=None,
        description="Fuel gauge before filling, 0-100 %; only a partial fill-up needs it",
        ge=0,
        le=100,
        decimal_places=2,
    )
    tank_ethanol_confirmed_pct: Decimal | None = Field(
        default=None,
        description=(
            "The tank's ethanol percent, 0-100, the car's flex-fuel sensor showed after "
            "this fill-up. Optional; overrides the computed tank percent for this fill-up "
            "and seeds the next one. Not allowed on a kWh or propane record"
        ),
        ge=0,
        le=100,
        decimal_places=2,
    )
    missed_fillup: bool = Field(default=False, description="Skipped recording a fill-up")
    is_hauling: bool = Field(
        default=False, description="Vehicle was towing/hauling during this fuel cycle"
    )
    notes: str | None = Field(default=None, description="Additional notes")

    # Issue #69: extended fuel tracking
    station_address_book_id: int | None = Field(
        default=None,
        description=(
            "FK to a gas station address_book entry "
            "(poi_category 'gas_station' or category 'Gas Station')"
        ),
        ge=1,
    )
    station_name_freetext: str | None = Field(
        default=None,
        description="Freetext station name (one-time visit, no address-book entry created)",
        max_length=150,
    )
    driver_user_id: int | None = Field(
        default=None,
        description="FK to users.id when driver is a known household user",
        ge=1,
    )
    driver_name_freetext: str | None = Field(
        default=None,
        description="Freetext driver name (non-account household member)",
        max_length=100,
    )
    payment_method: str | None = Field(
        default=None,
        description=f"Payment method, one of {PAYMENT_METHOD_VALUES}",
        max_length=20,
    )
    trip_type: str | None = Field(
        default=None,
        description=f"Trip type for this fuel cycle, one of {TRIP_TYPE_VALUES}",
        max_length=20,
    )
    outside_temp_c: Decimal | None = Field(
        default=None,
        description="Outside temperature in Celsius (canonical)",
        ge=Decimal("-60.0"),
        le=Decimal("70.0"),
    )
    obc_l_per_100km: Decimal | None = Field(
        default=None,
        description="OBC reported fuel consumption (L/100 km)",
        ge=0,
        le=Decimal("999.9999"),
    )
    obc_avg_speed_kmh: Decimal | None = Field(
        default=None,
        description="OBC reported average speed (km/h)",
        ge=0,
        le=9999.9,
    )
    obc_trip_duration_s: int | None = Field(
        default=None,
        description="OBC reported trip duration in seconds",
        ge=0,
        le=OBC_TRIP_DURATION_MAX_S,
    )

    @field_validator("obc_trip_duration_s", mode="before")
    @classmethod
    def _parse_obc_trip_duration_create(cls, v: object) -> int | None:
        return _parse_obc_trip_duration(v)

    # Note: the enum validators (fuel_type_used, payment_method, trip_type,
    # price_basis, charge_level, charge_location) live on FuelRecordCreate and
    # FuelRecordUpdate only. FuelRecordResponse inherits this base and has to
    # read whatever the DB holds: legacy rows carry pre-migration fuel types,
    # and imports and the webhook used to store some of the others unchecked.


class FuelRecordCreate(FuelRecordBase):
    """Schema for creating a new fuel record."""

    vin: str = Field(..., description="Vehicle VIN", min_length=17, max_length=17)
    def_fill_level: Decimal | None = Field(
        default=None,
        description="DEF tank level (0.00=empty, 1.00=full); auto-creates a DEF observation",
        ge=Decimal("0.00"),
        le=Decimal("1.00"),
    )
    one_time_visit: bool = Field(
        default=False,
        description=(
            "When True, station_name_freetext is stored as-is and no "
            "address_book entry is created. Ignored if station_address_book_id is set."
        ),
    )
    components: list[FuelRecordComponentInput] | None = Field(
        default=None,
        description=(
            "A blended fill-up's pumps, 1 to 10. When given, the server computes "
            "liters, and cost/price_per_unit when every pump is priced, from them; "
            "the parent values sent are overwritten."
        ),
        max_length=MAX_FUEL_COMPONENTS,
    )

    @field_validator("fuel_type_used")
    @classmethod
    def _check_fuel_type_used_create(cls, v: str | None) -> str | None:
        return _validate_fuel_type_enum(v)

    @field_validator("charge_level")
    @classmethod
    def _check_charge_level_create(cls, v: str | None) -> str | None:
        return _validate_charge_level(v)

    @field_validator("charge_location")
    @classmethod
    def _check_charge_location_create(cls, v: str | None) -> str | None:
        return _validate_charge_location(v)

    @field_validator("price_basis")
    @classmethod
    def _check_price_basis_create(cls, v: str | None) -> str | None:
        return _validate_price_basis(v)

    @field_validator("octane")
    @classmethod
    def _check_octane_create(cls, v: int | None) -> int | None:
        return _validate_octane(v)

    @field_validator("octane_scale")
    @classmethod
    def _check_octane_scale_create(cls, v: str | None) -> str | None:
        return _validate_octane_scale(v)

    @field_validator("diesel_grade")
    @classmethod
    def _check_diesel_grade_create(cls, v: str | None) -> str | None:
        return _validate_diesel_grade(v)

    @field_validator("fuel_grade")
    @classmethod
    def _check_fuel_grade_create(cls, v: str | None) -> str | None:
        return _validate_fuel_grade(v)

    @field_validator("payment_method")
    @classmethod
    def _check_payment_method_create(cls, v: str | None) -> str | None:
        return _validate_payment_method(v)

    @field_validator("trip_type")
    @classmethod
    def _check_trip_type_create(cls, v: str | None) -> str | None:
        return _validate_trip_type(v)

    @field_validator("tank_quantity")
    @classmethod
    def validate_tank_data_complete(cls, v: int | None, info: ValidationInfo) -> int | None:
        """Ensure both tank_size_kg and tank_quantity are provided together."""
        tank_size = info.data.get("tank_size_kg")
        has_size = tank_size is not None
        has_qty = v is not None

        if has_size != has_qty:
            raise ValueError("Give both the tank size and the number of tanks, or neither")

        return v

    @model_validator(mode="after")
    def _no_scale_without_an_octane(self) -> FuelRecordCreate:
        """A scale only means something next to the number it qualifies."""
        if self.octane is None:
            self.octane_scale = None
        return self

    @model_validator(mode="after")
    def _components_fit_the_fill(self) -> FuelRecordCreate:
        """Components only on a liquid, non-missed fill; their sum is the volume."""
        if self.components:
            check_components(
                self.components,
                missed_fillup=self.missed_fillup,
                kwh=self.kwh,
                propane_liters=self.propane_liters,
                tank_size_kg=self.tank_size_kg,
            )
            # The service computes the stored total the same way (C02).
            self.liters = sum((c.liters for c in self.components), Decimal(0))
        return self

    @model_validator(mode="after")
    def _confirmed_pct_on_a_liquid_fill(self) -> FuelRecordCreate:
        """A flex-fuel sensor reading only on a liquid (or missed) fill-up (C10)."""
        check_confirmed_pct(
            self.tank_ethanol_confirmed_pct,
            kwh=self.kwh,
            propane_liters=self.propane_liters,
            tank_size_kg=self.tank_size_kg,
        )
        return self

    @model_validator(mode="after")
    def _require_odometer_and_fuel_amount(self) -> FuelRecordCreate:
        """Reject fill-ups with no odometer or no fuel-amount data.

        Surfaced by issue #69: rc1 accepted records with neither odometer
        nor any fuel-amount field. The form's "you need to fill these in"
        rule lived only in frontend code, so any non-browser client
        (curl, mobile app, importer) could write empty records.

        Rule:
          - A full tank needs a reading: ``odometer_km``, or ``engine_hours``
            for a vehicle tracked by hours (the fuel form hides Mileage for
            one, so every save it made was a 422). EXCEPT on a propane tank
            refill (see ``is_tank_refill`` below). A partial can go without
            one (#337): economy counts it toward the next full tank by date,
            and a CSV of receipts often has no odometer for a top-up.
          - At least one of ``liters``, ``propane_liters``, ``kwh``, or
            the propane ``tank_size_kg`` + ``tank_quantity`` pair is
            required, EXCEPT when ``missed_fillup=True``; that's the
            explicit "I noticed the odometer but I don't have the
            fuel amount" escape hatch.

        The propane exemption: the propane tab writes bottled-tank refills
        for RVs and trailers into this same table, and there is no odometer
        reading to give for one. A travel trailer has no odometer at all,
        and a motorhome's says nothing about the bottle that was filled, so
        the form posts ``odometer_km`` unset by design and the blanket
        requirement 422'd every record it could produce. Such a record
        yields no distance figure either (economy math needs ``liters``).
        Propane alongside ``liters`` or ``kwh`` is a propane-powered
        vehicle's fill-up, not a tank refill, and still needs the reading.
        """
        check_reading_and_amount(
            odometer_km=self.odometer_km,
            engine_hours=self.engine_hours,
            liters=self.liters,
            propane_liters=self.propane_liters,
            kwh=self.kwh,
            tank_size_kg=self.tank_size_kg,
            tank_quantity=self.tank_quantity,
            missed_fillup=self.missed_fillup,
            is_full_tank=self.is_full_tank,
        )
        return self

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "vin": "ML32A5HJ9KH009478",
                    "date": "2025-01-15",
                    "odometer_km": 72420.33,
                    "liters": 39.747,
                    "cost": 35.70,
                    "price_per_unit": 0.898,
                    "price_basis": "per_volume",
                    "is_full_tank": True,
                    "missed_fillup": False,
                }
            ]
        }
    }


class FuelRecordUpdate(BaseModel):
    """Schema for updating an existing fuel record (metric canonical)."""

    date: date_type | None = Field(default=None, description="Fill-up date")
    filled_at: datetime | None = Field(default=None, description="Optional fill-up timestamp")
    odometer_km: Decimal | None = Field(
        default=None, description="Odometer reading in kilometers", ge=0, le=99999999.99
    )
    engine_hours: Annotated[Decimal | None, AfterValidator(to_stored_tenth)] = Field(
        default=None,
        description="Engine-hours reading at this fill-up (hour-metered vehicles)",
        ge=0,
        le=9999999.9,
    )
    liters: Decimal | None = Field(
        default=None, description="Fuel amount in liters", ge=0, le=9999.999, decimal_places=3
    )
    propane_liters: Decimal | None = Field(
        default=None,
        description="Propane amount in liters",
        ge=0,
        le=9999.999,
        decimal_places=3,
    )
    tank_size_kg: Decimal | None = Field(
        default=None, description="Propane tank size in kilograms", ge=0, le=Decimal("9999.999")
    )
    tank_quantity: int | None = Field(default=None, description="Number of propane tanks", ge=1)
    kwh: Decimal | None = Field(
        default=None,
        description="Energy amount in kilowatt-hours",
        ge=0,
        le=99999.999,
        decimal_places=3,
    )
    soc_start_pct: Decimal | None = Field(default=None, ge=0, le=100)
    soc_end_pct: Decimal | None = Field(default=None, ge=0, le=100)
    charge_level: str | None = Field(default=None, max_length=10)
    charge_location: str | None = Field(default=None, max_length=20)
    battery_soh_pct: Decimal | None = Field(default=None, ge=0, le=100)
    cost: OptionalMoney = Field(default=None, description="Total cost, net of any rebate")
    rebate: OptionalMoney = Field(
        default=None, description="Rebate/discount/points redeemed; already deducted from cost"
    )
    price_per_unit: OptionalUnitPrice = Field(
        default=None, description="Price per unit (see price_basis for denominator)"
    )
    price_basis: str | None = Field(default=None, max_length=12)
    fuel_type_used: str | None = Field(
        default=None,
        description="Actual fuel dispensed (canonical enum)",
        max_length=20,
    )
    # #164: same shape as on FuelRecordBase; validators wired below.
    octane: int | None = Field(
        default=None, description="Octane rating for gasoline/E85 fill-ups (AKI or RON)"
    )
    octane_scale: str | None = Field(
        default=None,
        description="The scale `octane` was read on: 'RON' or 'AKI'; null when unknown",
        max_length=3,
    )
    diesel_grade: str | None = Field(
        default=None,
        description="Diesel grade: 'onroad' (clear) or 'offroad' (dyed/farm)",
        max_length=10,
    )
    fuel_grade: str | None = Field(
        default=None,
        description="EN 16942 pump label of the fuel dispensed (E5, E10, E85, B7, B10, XTL, LPG, CNG…)",
        max_length=10,
    )
    is_full_tank: bool | None = Field(default=None, description="Full tank fill-up")
    tank_level_before_pct: Decimal | None = Field(
        default=None,
        description="Fuel gauge before filling, 0-100 %; only a partial fill-up needs it",
        ge=0,
        le=100,
        decimal_places=2,
    )
    tank_ethanol_confirmed_pct: Decimal | None = Field(
        default=None,
        description=(
            "The tank's ethanol percent, 0-100, the car's flex-fuel sensor showed after "
            "this fill-up. Optional; overrides the computed tank percent for this fill-up "
            "and seeds the next one. Not allowed on a kWh or propane record"
        ),
        ge=0,
        le=100,
        decimal_places=2,
    )
    components: list[FuelRecordComponentInput] | None = Field(
        default=None,
        description=(
            "Omit to keep the stored pumps; a non-empty list replaces them and "
            "recomputes the totals; [] removes them and keeps the totals."
        ),
        max_length=MAX_FUEL_COMPONENTS,
    )
    missed_fillup: bool | None = Field(default=None, description="Skipped recording a fill-up")
    is_hauling: bool | None = Field(
        default=None, description="Vehicle was towing/hauling during this fuel cycle"
    )
    notes: str | None = Field(default=None, description="Additional notes")
    def_fill_level: Decimal | None = Field(
        default=None,
        description="DEF tank level (0.00=empty, 1.00=full); auto-creates a DEF observation",
        ge=Decimal("0.00"),
        le=Decimal("1.00"),
    )

    # Issue #69: extended fuel tracking
    station_address_book_id: int | None = Field(default=None, ge=1)
    station_name_freetext: str | None = Field(default=None, max_length=150)
    one_time_visit: bool | None = Field(
        default=None,
        description=(
            "Form-only flag, same meaning as on create: when True the typed "
            "station stays freetext instead of being promoted to the address book."
        ),
    )
    driver_user_id: int | None = Field(default=None, ge=1)
    driver_name_freetext: str | None = Field(default=None, max_length=100)
    payment_method: str | None = Field(default=None, max_length=20)
    trip_type: str | None = Field(default=None, max_length=20)
    outside_temp_c: Decimal | None = Field(default=None, ge=Decimal("-60.0"), le=Decimal("70.0"))
    obc_l_per_100km: Decimal | None = Field(default=None, ge=0, le=Decimal("999.9999"))
    obc_avg_speed_kmh: Decimal | None = Field(default=None, ge=0, le=9999.9)
    obc_trip_duration_s: int | None = Field(default=None, ge=0, le=OBC_TRIP_DURATION_MAX_S)

    # NOT NULL columns: omitted keeps the stored value, null is a 422.
    _no_null = reject_null("date", "is_full_tank", "is_hauling", "missed_fillup", "components")

    @field_validator("obc_trip_duration_s", mode="before")
    @classmethod
    def _parse_obc_trip_duration_update(cls, v: object) -> int | None:
        return _parse_obc_trip_duration(v)

    @field_validator("charge_level")
    @classmethod
    def _check_charge_level_update(cls, v: str | None) -> str | None:
        return _validate_charge_level(v)

    @field_validator("charge_location")
    @classmethod
    def _check_charge_location_update(cls, v: str | None) -> str | None:
        return _validate_charge_location(v)

    @field_validator("price_basis")
    @classmethod
    def _check_price_basis(cls, v: str | None) -> str | None:
        return _validate_price_basis(v)

    @field_validator("fuel_type_used")
    @classmethod
    def _check_fuel_type_used(cls, v: str | None) -> str | None:
        return _validate_fuel_type_enum(v)

    @field_validator("octane")
    @classmethod
    def _check_octane_update(cls, v: int | None) -> int | None:
        return _validate_octane(v)

    @field_validator("octane_scale")
    @classmethod
    def _check_octane_scale_update(cls, v: str | None) -> str | None:
        return _validate_octane_scale(v)

    @field_validator("diesel_grade")
    @classmethod
    def _check_diesel_grade_update(cls, v: str | None) -> str | None:
        return _validate_diesel_grade(v)

    @field_validator("fuel_grade")
    @classmethod
    def _check_fuel_grade_update(cls, v: str | None) -> str | None:
        return _validate_fuel_grade(v)

    @field_validator("payment_method")
    @classmethod
    def _check_payment_method(cls, v: str | None) -> str | None:
        return _validate_payment_method(v)

    @field_validator("trip_type")
    @classmethod
    def _check_trip_type(cls, v: str | None) -> str | None:
        return _validate_trip_type(v)

    @field_validator("tank_quantity")
    @classmethod
    def validate_tank_data_complete(cls, v: int | None, info: ValidationInfo) -> int | None:
        """Ensure both tank_size_kg and tank_quantity are provided together."""
        tank_size = info.data.get("tank_size_kg")
        has_size = tank_size is not None
        has_qty = v is not None

        if has_size != has_qty:
            raise ValueError("Give both the tank size and the number of tanks, or neither")

        return v

    @model_validator(mode="after")
    def _clearing_the_octane_clears_its_scale(self) -> FuelRecordUpdate:
        """An explicit ``octane: null`` takes its scale with it; an update
        that leaves the octane alone leaves the stored pair alone."""
        if "octane" in self.model_fields_set and self.octane is None:
            self.octane_scale = None
        return self

    model_config = {"json_schema_extra": {"examples": [{"cost": 38.50, "notes": "Premium fuel"}]}}


class FuelRecordResponse(FuelRecordBase):
    """Schema for fuel record response (metric canonical)."""

    # Numbers without the input bounds, so a stored value past today's rules
    # still reads instead of 500ing (test_response_contract).
    odometer_km: Decimal | None = Field(default=None, description="Odometer reading in kilometers")
    engine_hours: Decimal | None = Field(
        default=None,
        description=(
            "Engine-hours reading at this fill-up (hour-metered vehicles). "
            "Dimensionless, no unit conversion. Auto-syncs to hours history."
        ),
    )
    liters: Decimal | None = Field(default=None, description="Fuel amount in liters")
    propane_liters: Decimal | None = Field(default=None, description="Propane amount in liters")
    tank_size_kg: Decimal | None = Field(default=None, description="Propane tank size in kilograms")
    tank_quantity: int | None = Field(default=None, description="Number of propane tanks")
    kwh: Decimal | None = Field(default=None, description="Energy amount in kilowatt-hours")
    soc_start_pct: Decimal | None = Field(
        default=None, description="Battery SOC at session start (%)"
    )
    soc_end_pct: Decimal | None = Field(default=None, description="Battery SOC at session end (%)")
    battery_soh_pct: Decimal | None = Field(
        default=None, description="Optional battery state-of-health (%)"
    )
    cost: Decimal | None = Field(default=None, description="Total cost, net of any rebate")
    rebate: Decimal | None = Field(
        default=None, description="Rebate/discount/points redeemed; already deducted from cost"
    )
    price_per_unit: Decimal | None = Field(
        default=None,
        description=(
            "Price per unit; denominator depends on price_basis "
            "(per_volume=per liter, per_weight=per kg, per_kwh=per kWh, per_tank=per tank)"
        ),
    )
    station_address_book_id: int | None = Field(
        default=None,
        description=(
            "FK to a gas station address_book entry "
            "(poi_category 'gas_station' or category 'Gas Station')"
        ),
    )
    driver_user_id: int | None = Field(
        default=None, description="FK to users.id when driver is a known household user"
    )
    outside_temp_c: Decimal | None = Field(
        default=None, description="Outside temperature in Celsius (canonical)"
    )
    obc_l_per_100km: Decimal | None = Field(
        default=None, description="OBC reported fuel consumption (L/100 km)"
    )
    obc_avg_speed_kmh: Decimal | None = Field(
        default=None, description="OBC reported average speed (km/h)"
    )
    obc_trip_duration_s: int | None = Field(
        default=None, description="OBC reported trip duration in seconds"
    )
    # Text without the input rules, so a stored string past today's limits
    # still reads instead of 500ing (test_response_contract).
    charge_level: str | None = Field(default=None, description="Charger level: L1 / L2 / DCFC")
    charge_location: str | None = Field(default=None, description="Charge location: home / public")
    price_basis: str | None = Field(
        default=None, description="Price denominator: per_volume / per_weight / per_tank / per_kwh"
    )
    fuel_type_used: str | None = Field(
        default=None,
        description=(
            "Actual fuel dispensed for this fill-up (canonical enum). Only "
            "surfaced in UI when the vehicle has a secondary fuel capability."
        ),
    )
    octane_scale: str | None = Field(
        default=None,
        description="The scale `octane` was read on: 'RON' or 'AKI'; null when unknown",
    )
    diesel_grade: str | None = Field(
        default=None, description="Diesel grade: 'onroad' (clear) or 'offroad' (dyed/farm)"
    )
    fuel_grade: str | None = Field(
        default=None,
        description="EN 16942 pump label of the fuel dispensed (E5, E10, E85, B7, B10, XTL, LPG, CNG…)",
    )
    station_name_freetext: str | None = Field(
        default=None,
        description="Freetext station name (one-time visit, no address-book entry created)",
    )
    driver_name_freetext: str | None = Field(
        default=None, description="Freetext driver name (non-account household member)"
    )
    payment_method: str | None = Field(
        default=None, description=f"Payment method, one of {PAYMENT_METHOD_VALUES}"
    )
    trip_type: str | None = Field(
        default=None, description=f"Trip type for this fuel cycle, one of {TRIP_TYPE_VALUES}"
    )
    id: int
    vin: str
    created_at: datetime
    l_per_100km: Decimal | None = Field(
        default=None, description="Calculated fuel economy (L/100 km)"
    )
    l_per_hr: Decimal | None = Field(
        default=None,
        description=(
            "Calculated fuel rate (L/hr) over the full-tank interval's engine-hours "
            "delta; null for pure-distance vehicles or un-anchorable records"
        ),
    )
    station_name: str | None = Field(
        default=None,
        description=(
            "Resolved station name for display: the linked address-book entry's "
            "business_name, else station_name_freetext. Read-only; write via "
            "station_address_book_id / station_name_freetext (issue #108)."
        ),
    )
    attachment_count: int = Field(
        default=0, description="How many receipts or other files are attached to this fill-up"
    )
    tank_level_before_pct: Decimal | None = Field(
        default=None,
        description="Fuel gauge before filling, 0-100 %; only a partial fill-up needs it",
    )
    tank_ethanol_confirmed_pct: Decimal | None = Field(
        default=None,
        description=(
            "The tank's ethanol percent, 0-100, the car's flex-fuel sensor showed after "
            "this fill-up. Optional; overrides the computed tank percent for this fill-up "
            "and seeds the next one. Not allowed on a kWh or propane record"
        ),
    )
    components: list[FuelRecordComponentResponse] = Field(
        default_factory=list,
        description="A blended fill-up's pumps in order; empty for a single-fuel fill-up",
    )
    blend_ethanol_pct: Decimal | None = Field(
        default=None,
        description=(
            "Volume-weighted ethanol percent of the fill-up's pumps; null without "
            "components or when any pump's percent is unknown"
        ),
    )
    tank_ethanol_pct: Decimal | None = Field(
        default=None,
        description=(
            "The tank's ethanol percent right after this fill-up: "
            "tank_ethanol_confirmed_pct when set, else tank_ethanol_computed_pct. The "
            "value the next fill-up's computation starts from"
        ),
    )
    tank_ethanol_computed_pct: Decimal | None = Field(
        default=None,
        description=(
            "The tank's ethanol percent right after this fill-up as computed from the "
            "previous fill-up's tank percent and the percents entered on this fill's pumps, "
            "recomputed on every read. Null without a vehicle tank capacity, on a missed "
            "fill-up, a fill-up with no ethanol percent entered, a partial fill-up without "
            "a gauge reading, or when fuel was left in the tank and the previous fill-up "
            "has no tank percent (the app never assumes the leftover fuel's percent)"
        ),
    )

    model_config = {
        "from_attributes": True,
        "json_schema_extra": {
            "examples": [
                {
                    "id": 1,
                    "vin": "ML32A5HJ9KH009478",
                    "date": "2025-01-15",
                    "odometer_km": 72420.33,
                    "liters": "39.747",
                    "cost": "35.70",
                    "price_per_unit": "0.898",
                    "price_basis": "per_volume",
                    "is_full_tank": True,
                    "missed_fillup": False,
                    "is_hauling": False,
                    "notes": None,
                    "created_at": "2025-01-15T14:30:00",
                    "l_per_100km": "7.24",
                }
            ]
        },
    }


class FuelRecordListResponse(BaseModel):
    """Schema for fuel record list response."""

    records: list[FuelRecordResponse]
    total: int
    average_l_per_100km: Decimal | None = Field(
        default=None, description="Average fuel consumption (L/100 km) across all records"
    )
    average_l_per_hr: Decimal | None = Field(
        default=None,
        description="Average fuel rate (L/hr) across all records; null for pure-distance",
    )
    average_cost_per_hr: Decimal | None = Field(
        default=None,
        description="Average fuel cost per engine-hour across all records; null for pure-distance",
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "records": [
                        {
                            "id": 1,
                            "vin": "ML32A5HJ9KH009478",
                            "date": "2025-01-15",
                            "odometer_km": 72420.33,
                            "liters": "39.747",
                            "cost": "35.70",
                            "is_full_tank": True,
                            "l_per_100km": "7.24",
                            "created_at": "2025-01-15T14:30:00",
                        }
                    ],
                    "total": 1,
                    "average_l_per_100km": "7.24",
                }
            ]
        }
    }


BLEND_LEVEL_TWICE = "Give the fuel already in the tank as a gauge percent or in litres, not both"


class BlendPlanRequest(BaseModel):
    """A fill-to-full blend question (C06). Litres and percents; the UI converts units.

    Anything left out is defaulted: `cap_l` from the vehicle's tank capacity,
    `current_pct` from the newest fill's tank ethanol %, and a pump's percent
    from the station's newest reading for its label (needs `station_id`).
    """

    target_pct: Decimal = Field(
        ..., description="Ethanol percent wanted in the full tank", ge=0, le=100, decimal_places=2
    )
    current_level_pct: Decimal | None = Field(
        default=None,
        description="Fuel gauge now, 0-100 % (or give current_l)",
        ge=0,
        le=100,
        decimal_places=2,
    )
    current_l: Decimal | None = Field(
        default=None,
        description="Fuel in the tank now, in liters (or give current_level_pct)",
        ge=0,
        le=2000,
        decimal_places=3,
    )
    current_pct: Decimal | None = Field(
        default=None,
        description="Ethanol percent of the fuel in the tank now; default the newest tank %",
        ge=0,
        le=100,
        decimal_places=2,
    )
    cap_l: Decimal | None = Field(
        default=None,
        description="Tank capacity in liters; default the vehicle's",
        gt=0,
        le=2000,
        decimal_places=3,
    )
    station_id: int | None = Field(
        default=None, description="Address-book gas station whose readings fill in pump percents"
    )
    pump_a_label: str | None = Field(
        default=None, description=f"Pump A's label, one of {ETHANOL_PUMP_LABELS}", max_length=10
    )
    pump_b_label: str | None = Field(
        default=None, description=f"Pump B's label, one of {ETHANOL_PUMP_LABELS}", max_length=10
    )
    pump_a_pct: Decimal | None = Field(
        default=None, description="Pump A's ethanol percent", ge=0, le=100, decimal_places=2
    )
    pump_b_pct: Decimal | None = Field(
        default=None, description="Pump B's ethanol percent", ge=0, le=100, decimal_places=2
    )

    @field_validator("pump_a_label", "pump_b_label")
    @classmethod
    def _check_pump_label(cls, v: str | None) -> str | None:
        return validate_pump_label(v)

    @model_validator(mode="after")
    def _one_current_level(self) -> BlendPlanRequest:
        if self.current_level_pct is not None and self.current_l is not None:
            raise ValueError(BLEND_LEVEL_TWICE)
        return self


BlendInputSource = Literal[
    "request", "gauge", "vehicle", "sensor", "tank_history", "station_reading"
]


class BlendPlanInputUsed(BaseModel):
    """One input the plan used and where it came from."""

    value: Decimal
    source: BlendInputSource = Field(
        description=(
            "request = typed; gauge = current_level_pct x capacity; vehicle = its tank "
            "capacity; sensor = the newest fill's flex-fuel sensor reading; tank_history = "
            "the newest fill's computed tank %; station_reading = the station's newest "
            "reading for the pump's label"
        )
    )
    fuel_record_id: int | None = Field(
        default=None, description="The fill-up a sensor or tank_history value came from"
    )
    reading_id: int | None = Field(
        default=None, description="The station reading a station_reading value came from"
    )
    read_on: date_type | None = Field(default=None, description="That reading's date")


class BlendPlanInputsUsed(BaseModel):
    """Every input of the plan, typed or defaulted."""

    target_pct: BlendPlanInputUsed
    cap_l: BlendPlanInputUsed
    current_l: BlendPlanInputUsed
    current_pct: BlendPlanInputUsed
    pump_a_pct: BlendPlanInputUsed
    pump_b_pct: BlendPlanInputUsed


class BlendPlanResponse(BaseModel):
    """How much of each pump fills the tank to full (C06, C07)."""

    reachable: bool = Field(description="Whether result_pct is within 0.01 points of the target")
    fill_l: Decimal = Field(description="Fuel that fills the tank, liters")
    pump_a_l: Decimal = Field(description="From pump A, liters")
    pump_b_l: Decimal = Field(description="From pump B, liters; pump_a_l + pump_b_l == fill_l")
    result_pct: Decimal = Field(description="Tank ethanol percent those volumes give")
    closest_pct: Decimal = Field(
        description="Same as result_pct: the nearest the pumps get when not reachable"
    )
    inputs_used: BlendPlanInputsUsed


class ObcSuggestionResponse(BaseModel):
    """OBC auto-suggest payload, returned for `GET /api/vehicles/{vin}/fuel/obc-suggestion`."""

    session_id: int = Field(..., description="DriveSession.id used for the suggestion")
    ended_at: datetime = Field(..., description="When the matched DriveSession ended")
    distance_km: Decimal | None = Field(
        default=None, description="Distance covered during the session"
    )
    obc_l_per_100km: Decimal | None = Field(
        default=None, description="Suggested consumption (L/100 km)"
    )
    obc_avg_speed_kmh: Decimal | None = Field(
        default=None, description="Suggested average speed (km/h)"
    )
    obc_trip_duration_s: int | None = Field(
        default=None, description="Suggested trip duration (seconds)"
    )


class FuelReceiptDraft(BaseModel):
    """Draft fuel fields extracted from a receipt (never persisted automatically)."""

    date: str | None = None
    odometer_km: float | None = None
    liters: float | None = None
    kwh: float | None = None
    cost: float | None = None
    price_per_unit: float | None = None
    price_basis: str | None = Field(
        default=None,
        description=(
            "What price_per_unit is per: per_kwh on a charge receipt (kWh, no litres), "
            "else per_volume"
        ),
    )
    fuel_type_used: str | None = None
    octane: int | None = None
    notes: str | None = None
    station_name: str | None = None


class FuelReceiptParseResponse(BaseModel):
    """Response for opt-in LLM receipt parse (a draft only)."""

    draft: FuelReceiptDraft
    source: str = "llm"
    attachable: bool = Field(
        default=False,
        description="Whether the file sent would pass the attachment upload's checks, so the form only offers what it takes",
    )
