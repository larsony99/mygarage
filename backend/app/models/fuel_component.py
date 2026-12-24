from __future__ import annotations

"""Fuel record component model: one pump's share of a blended fill-up."""

from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.models._types import ScaledNumeric

if TYPE_CHECKING:
    from app.models.fuel import FuelRecord


class FuelRecordComponent(Base):
    """One pump's fuel in a fill-up that mixed several (migration 176).

    The parent `fuel_records` row keeps the fill-up totals (litres, net cost,
    average price), computed from these by the fuel service, so every economy
    and analytics reader of `fuel_records` stays unchanged.
    """

    __tablename__ = "fuel_record_components"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fuel_record_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("fuel_records.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    liters: Mapped[Decimal] = mapped_column(ScaledNumeric(9, 3), nullable=False)
    # Per litre, like a single-fuel fill-up's per_volume price.
    price_per_unit: Mapped[Decimal | None] = mapped_column(ScaledNumeric(13, 4))
    # Gross: before the parent's rebate.
    cost: Mapped[Decimal | None] = mapped_column(ScaledNumeric(12, 2))
    # An ETHANOL_PUMP_LABELS value, validated by Pydantic.
    pump_label: Mapped[str | None] = mapped_column(String(10))
    ethanol_pct: Mapped[Decimal | None] = mapped_column(ScaledNumeric(5, 2))
    # tester | label | assumed; set whenever ethanol_pct is.
    ethanol_source: Mapped[str | None] = mapped_column(String(10))

    fuel_record: Mapped[FuelRecord] = relationship("FuelRecord", back_populates="components")

    __table_args__ = (Index("idx_fuel_record_components_record", "fuel_record_id"),)
