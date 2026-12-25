from __future__ import annotations

"""Station ethanol reading model: a measured or labelled E% at a station's pump."""

import datetime as dt
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base
from app.models._types import ScaledNumeric
from app.utils.datetime_utils import utc_now


class StationEthanolReading(Base):
    """The ethanol percent one pump at an address-book station gave (migration 178).

    Household-global like the address book itself. Deleting the station deletes
    its readings (ON DELETE CASCADE).
    """

    __tablename__ = "station_ethanol_readings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    address_book_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("address_book.id", ondelete="CASCADE"), nullable=False
    )
    # An ETHANOL_PUMP_LABELS value, validated by Pydantic.
    pump_label: Mapped[str] = mapped_column(String(10), nullable=False)
    read_on: Mapped[dt.date] = mapped_column(Date, nullable=False)
    ethanol_pct: Mapped[Decimal] = mapped_column(ScaledNumeric(5, 2), nullable=False)
    # tester | label | assumed
    source: Mapped[str] = mapped_column(String(10), nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    created_by_user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL")
    )
    # Written by the app in UTC, no server default: a func.now() default lands
    # in the session's zone on an unpinned PG connection (migration 134).
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utc_now)

    __table_args__ = (
        Index(
            "idx_station_ethanol_readings_lookup",
            "address_book_id",
            "pump_label",
            "read_on",
        ),
    )
