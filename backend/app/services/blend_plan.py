"""The fill-to-full blend calculator behind POST /api/vehicles/{vin}/fuel/blend-plan (C06, C12).

Fills in what the request leaves out (tank capacity from the vehicle, the
current tank ethanol % from the fill history, pump percents from the
station's newest readings), runs `fuel_blend.plan_fill_to_full`, and echoes
every input it used. Writes nothing.
"""

from __future__ import annotations

from decimal import Decimal

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AddressBookEntry, StationEthanolReading
from app.schemas.fuel import (
    BlendPlanInputsUsed,
    BlendPlanInputUsed,
    BlendPlanRequest,
    BlendPlanResponse,
)
from app.services.fuel_blend import (
    LITERS_STEP,
    PCT_STEP,
    newest_tank_fill,
    plan_fill_to_full,
    q,
    tank_ethanol_chain,
)
from app.services.fuel_service import vehicle_tank_fills
from app.utils.gas_station import is_gas_station

NOT_A_STATION = "Ethanol readings are only kept for gas stations"
CURRENT_OVER_CAP = "There's more fuel in the tank than its capacity"


async def newest_reading(
    db: AsyncSession, entry_id: int, pump_label: str
) -> StationEthanolReading | None:
    """The newest reading for (station, pump label), by read_on then id, or None."""
    result = await db.execute(
        select(StationEthanolReading)
        .where(StationEthanolReading.address_book_id == entry_id)
        .where(StationEthanolReading.pump_label == pump_label)
        .order_by(StationEthanolReading.read_on.desc(), StationEthanolReading.id.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def _typed(value: Decimal) -> BlendPlanInputUsed:
    return BlendPlanInputUsed(value=value, source="request")


async def _pump_pct(
    db: AsyncSession,
    typed: Decimal | None,
    station: AddressBookEntry | None,
    label: str | None,
) -> BlendPlanInputUsed | None:
    """A pump's percent: typed, else the station's newest reading for its label (C12)."""
    if typed is not None:
        return _typed(typed)
    if station is None or label is None:
        return None
    reading = await newest_reading(db, station.id, label)
    if reading is None:
        return None
    return BlendPlanInputUsed(
        value=reading.ethanol_pct,
        source="station_reading",
        reading_id=reading.id,
        read_on=reading.read_on,
    )


async def plan_blend(db: AsyncSession, vin: str, body: BlendPlanRequest) -> BlendPlanResponse:
    """Answer a blend-plan request for `vin` (access already checked by the route).

    422 names every input still missing after the defaults, and refuses more
    fuel in the tank than its capacity; 404 for a station id that names no
    address-book entry, 422 for one that isn't a gas station.
    """
    capacity, fills = await vehicle_tank_fills(db, vin)
    missing: list[str] = []

    cap: BlendPlanInputUsed | None = None
    if body.cap_l is not None:
        cap = _typed(body.cap_l)
    elif capacity is not None and capacity > 0:
        cap = BlendPlanInputUsed(value=Decimal(capacity), source="vehicle")
    else:
        missing.append("cap_l")

    current: BlendPlanInputUsed | None = None
    if body.current_l is not None:
        current = _typed(body.current_l)
    elif body.current_level_pct is not None:
        if cap is not None:
            current = BlendPlanInputUsed(
                value=q(body.current_level_pct / 100 * cap.value, LITERS_STEP), source="gauge"
            )
    else:
        missing.append("current_level_pct or current_l")

    current_pct: BlendPlanInputUsed | None = None
    if body.current_pct is not None:
        current_pct = _typed(body.current_pct)
    else:
        # The newest liquid fill's effective tank % (C06 r5): its flex-fuel
        # sensor reading when set, else its computed value.
        newest = newest_tank_fill(fills)
        tank = tank_ethanol_chain(fills, capacity).get(newest.id) if newest is not None else None
        if newest is not None and newest.confirmed_pct is not None:
            current_pct = BlendPlanInputUsed(
                value=q(Decimal(newest.confirmed_pct), PCT_STEP),
                source="sensor",
                fuel_record_id=newest.id,
            )
        elif newest is not None and tank is not None and tank.computed is not None:
            current_pct = BlendPlanInputUsed(
                value=tank.computed, source="tank_history", fuel_record_id=newest.id
            )
        else:
            missing.append("current_pct")

    station: AddressBookEntry | None = None
    if body.station_id is not None:
        station = await db.get(AddressBookEntry, body.station_id)
        if station is None:
            raise HTTPException(status_code=404, detail="Address book entry not found")
        if not is_gas_station(station):
            raise HTTPException(status_code=422, detail=NOT_A_STATION)
    pump_a = await _pump_pct(db, body.pump_a_pct, station, body.pump_a_label)
    if pump_a is None:
        missing.append("pump_a_pct")
    pump_b = await _pump_pct(db, body.pump_b_pct, station, body.pump_b_label)
    if pump_b is None:
        missing.append("pump_b_pct")

    if (
        missing
        or cap is None
        or current is None
        or current_pct is None
        or pump_a is None
        or pump_b is None
    ):
        raise HTTPException(status_code=422, detail=f"Missing: {', '.join(missing)}")
    if current.value > cap.value:
        raise HTTPException(status_code=422, detail=CURRENT_OVER_CAP)

    try:
        plan = plan_fill_to_full(
            cap.value, current.value, current_pct.value, pump_a.value, pump_b.value, body.target_pct
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))

    return BlendPlanResponse(
        reachable=plan.reachable,
        fill_l=plan.fill_l,
        pump_a_l=plan.pump_a_l,
        pump_b_l=plan.pump_b_l,
        result_pct=plan.result_pct,
        closest_pct=plan.closest_pct,
        inputs_used=BlendPlanInputsUsed(
            target_pct=_typed(body.target_pct),
            cap_l=cap,
            current_l=current,
            current_pct=current_pct,
            pump_a_pct=pump_a,
            pump_b_pct=pump_b,
        ),
    )
