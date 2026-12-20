"""Pydantic schemas for station ethanol readings (fuel blending, C11)."""

from datetime import date as date_type
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator

from app.constants.fuel import ETHANOL_PUMP_LABELS, ETHANOL_SOURCES
from app.schemas.fuel import validate_ethanol_source, validate_pump_label


class StationEthanolReadingCreate(BaseModel):
    """A new reading: what one pump at the station gave on a day."""

    pump_label: str = Field(
        ..., description=f"The pump's label, one of {ETHANOL_PUMP_LABELS}", max_length=10
    )
    read_on: date_type = Field(..., description="The day it was read")
    ethanol_pct: Decimal = Field(
        ..., description="Ethanol percent by volume, 0-100", ge=0, le=100, decimal_places=2
    )
    source: str = Field(
        ..., description=f"Where the percent came from, one of {ETHANOL_SOURCES}", max_length=10
    )
    notes: str | None = Field(default=None, description="Notes", max_length=1000)

    @field_validator("pump_label")
    @classmethod
    def _check_pump_label(cls, v: str) -> str:
        cleaned = validate_pump_label(v)
        if cleaned is None:
            raise ValueError("Give the pump's label")
        return cleaned

    @field_validator("source")
    @classmethod
    def _check_source(cls, v: str) -> str:
        cleaned = validate_ethanol_source(v)
        if cleaned is None:
            raise ValueError("Say where the ethanol percent came from: tester, label or assumed")
        return cleaned


class StationEthanolReadingResponse(BaseModel):
    """A stored reading."""

    id: int
    address_book_id: int
    pump_label: str = Field(description="The pump's label")
    read_on: date_type = Field(description="The day it was read")
    ethanol_pct: Decimal = Field(description="Ethanol percent by volume, 0-100")
    source: str = Field(description="Where the percent came from: tester, label or assumed")
    notes: str | None = Field(default=None, description="Notes")
    created_by_user_id: int | None = Field(
        default=None, description="Who added it; null when auth is off"
    )
    created_at: datetime

    model_config = {"from_attributes": True}


class StationEthanolReadingListResponse(BaseModel):
    """A station's readings, newest first (by read_on, then id)."""

    readings: list[StationEthanolReadingResponse]
    total: int
