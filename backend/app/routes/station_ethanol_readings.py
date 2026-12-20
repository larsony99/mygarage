"""Ethanol readings at an address-book gas station (fuel blending, C11).

Routes under ``/api/address-book/{entry_id}/ethanol-readings``. Access is the
address book's own: any signed-in user (anyone when auth mode is none) may
read, add and delete, so there is no new permission model. 404 for a missing
entry or a reading that belongs to another entry; 422 for an entry that is not
a gas station.
"""

from __future__ import annotations

import logging
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import AddressBookEntry, StationEthanolReading
from app.models.user import User
from app.schemas.fuel import validate_pump_label
from app.schemas.station_ethanol import (
    StationEthanolReadingCreate,
    StationEthanolReadingListResponse,
    StationEthanolReadingResponse,
)
from app.services.auth import require_auth
from app.utils.gas_station import is_gas_station

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/address-book", tags=["Ethanol readings"])

NOT_A_STATION = "Ethanol readings are only kept for gas stations"


async def _station(db: AsyncSession, entry_id: int) -> AddressBookEntry:
    """The entry, 404 when missing, 422 when it isn't a gas station."""
    entry = await db.get(AddressBookEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Address book entry not found")
    if not is_gas_station(entry):
        raise HTTPException(status_code=422, detail=NOT_A_STATION)
    return entry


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


@router.get(
    "/{entry_id}/ethanol-readings",
    response_model=StationEthanolReadingListResponse,
)
async def list_ethanol_readings(
    entry_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    pump_label: str | None = Query(None, max_length=10),
    newest: bool = Query(False, description="Only the newest reading (per pump_label)"),
    current_user: User | None = Depends(require_auth),
) -> StationEthanolReadingListResponse:
    """A station's readings, newest first (read_on, then id); `?pump_label=` filters."""
    await _station(db, entry_id)
    label: str | None = None
    if pump_label is not None:
        try:
            label = validate_pump_label(pump_label)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e))
    if newest and label is not None:
        reading = await newest_reading(db, entry_id, label)
        rows = [reading] if reading is not None else []
    else:
        query = select(StationEthanolReading).where(
            StationEthanolReading.address_book_id == entry_id
        )
        if label is not None:
            query = query.where(StationEthanolReading.pump_label == label)
        result = await db.execute(
            query.order_by(StationEthanolReading.read_on.desc(), StationEthanolReading.id.desc())
        )
        rows = list(result.scalars().all())
        if newest:
            # Newest per pump label, in the same order.
            seen: set[str] = set()
            kept: list[StationEthanolReading] = []
            for row in rows:
                if row.pump_label not in seen:
                    seen.add(row.pump_label)
                    kept.append(row)
            rows = kept
    return StationEthanolReadingListResponse(
        readings=[StationEthanolReadingResponse.model_validate(r) for r in rows],
        total=len(rows),
    )


@router.post(
    "/{entry_id}/ethanol-readings",
    response_model=StationEthanolReadingResponse,
    status_code=201,
)
async def create_ethanol_reading(
    entry_id: int,
    reading_in: StationEthanolReadingCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: User | None = Depends(require_auth),
) -> StationEthanolReadingResponse:
    """Log what one of the station's pumps gave."""
    await _station(db, entry_id)
    reading = StationEthanolReading(
        address_book_id=entry_id,
        created_by_user_id=current_user.id if current_user is not None else None,
        **reading_in.model_dump(),
    )
    db.add(reading)
    await db.commit()
    await db.refresh(reading)
    return StationEthanolReadingResponse.model_validate(reading)


@router.delete("/{entry_id}/ethanol-readings/{reading_id}", status_code=204)
async def delete_ethanol_reading(
    entry_id: int,
    reading_id: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: User | None = Depends(require_auth),
) -> None:
    """Delete a reading; 404 when it isn't this station's."""
    entry = await db.get(AddressBookEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Address book entry not found")
    reading = await db.get(StationEthanolReading, reading_id)
    if reading is None or reading.address_book_id != entry_id:
        raise HTTPException(status_code=404, detail="Ethanol reading not found")
    await db.delete(reading)
    await db.commit()
