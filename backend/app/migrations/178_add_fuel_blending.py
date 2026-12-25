"""Fuel blending: fill-up components, station ethanol readings, tank capacity, gauge, sensor %.

Creates two tables:

- fuel_record_components: one row per pump in a blended fill-up, FK
  fuel_records ON DELETE CASCADE. The parent fuel_records row keeps the totals.
- station_ethanol_readings: an ethanol percent read at an address-book
  station's pump, FK address_book ON DELETE CASCADE, created_by FK users ON
  DELETE SET NULL.

Adds three nullable columns with no default: vehicles.fuel_tank_capacity_liters
NUMERIC(6,2), fuel_records.tank_level_before_pct NUMERIC(5,2) and
fuel_records.tank_ethanol_confirmed_pct NUMERIC(5,2) (the tank's ethanol percent
the flex-fuel sensor showed after the fill).

Additive only: no existing column, index or row changes, so the pre-feature
image still runs on a migrated database, and the rollback is the pre-upgrade
backup.

FATAL: the models map the new columns, so every fuel and vehicle SELECT would
fail without them. Idempotent: each table and column is created only when
absent and the indexes use IF NOT EXISTS, so a rerun changes nothing.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from sqlalchemy import Connection, Engine, create_engine, inspect, text

logger = logging.getLogger(__name__)

FATAL = True

_COMPONENTS = "fuel_record_components"
_READINGS = "station_ethanol_readings"
_COMPONENTS_INDEX = "idx_fuel_record_components_record"
_READINGS_INDEX = "idx_station_ethanol_readings_lookup"

#: (table, column, DDL type) added when the table lacks the column.
_NEW_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("vehicles", "fuel_tank_capacity_liters", "NUMERIC(6, 2)"),
    ("fuel_records", "tank_level_before_pct", "NUMERIC(5, 2)"),
    ("fuel_records", "tank_ethanol_confirmed_pct", "NUMERIC(5, 2)"),
)


def _get_fallback_engine() -> Engine:
    """Build a SQLite engine from environment for standalone execution."""
    # hide_parameters: a failed statement's message leaves out its bound values.
    db_path = os.environ.get("DATABASE_PATH")
    if db_path:
        return create_engine(f"sqlite:///{db_path}", hide_parameters=True)
    data_dir = Path(os.getenv("DATA_DIR", "/data"))
    return create_engine(f"sqlite:///{data_dir / 'mygarage.db'}", hide_parameters=True)


def _create_components(conn: Connection, pk: str) -> None:
    conn.execute(
        text(
            f"""
            CREATE TABLE {_COMPONENTS} (
                id {pk},
                fuel_record_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                liters NUMERIC(9, 3) NOT NULL,
                price_per_unit NUMERIC(13, 4),
                cost NUMERIC(12, 2),
                pump_label VARCHAR(10),
                ethanol_pct NUMERIC(5, 2),
                ethanol_source VARCHAR(10),
                FOREIGN KEY(fuel_record_id) REFERENCES fuel_records (id) ON DELETE CASCADE
            )
            """
        )
    )
    logger.info("178: created %s", _COMPONENTS)


def _create_readings(conn: Connection, pk: str, ts: str) -> None:
    conn.execute(
        text(
            f"""
            CREATE TABLE {_READINGS} (
                id {pk},
                address_book_id INTEGER NOT NULL,
                pump_label VARCHAR(10) NOT NULL,
                read_on DATE NOT NULL,
                ethanol_pct NUMERIC(5, 2) NOT NULL,
                source VARCHAR(10) NOT NULL,
                notes TEXT,
                created_by_user_id INTEGER,
                created_at {ts} NOT NULL,
                FOREIGN KEY(address_book_id) REFERENCES address_book (id) ON DELETE CASCADE,
                FOREIGN KEY(created_by_user_id) REFERENCES users (id) ON DELETE SET NULL
            )
            """
        )
    )
    logger.info("178: created %s", _READINGS)


def upgrade(engine: Engine | None = None) -> None:
    """Create the fuel blending tables and add the three nullable columns."""
    if engine is None:
        # Run standalone: it builds its own engine, so it closes it too.
        engine = _get_fallback_engine()
        try:
            return upgrade(engine)
        finally:
            engine.dispose()
    is_pg = engine.dialect.name == "postgresql"
    pk = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts = "TIMESTAMP" if is_pg else "DATETIME"

    inspector = inspect(engine)
    missing_columns = [
        (table, column, ddl_type)
        for table, column, ddl_type in _NEW_COLUMNS
        if inspector.has_table(table)
        and column not in {c["name"] for c in inspector.get_columns(table)}
    ]
    make_components = inspector.has_table("fuel_records") and not inspector.has_table(_COMPONENTS)
    make_readings = (
        inspector.has_table("address_book")
        and inspector.has_table("users")
        and not inspector.has_table(_READINGS)
    )

    with engine.begin() as conn:
        for table, column, ddl_type in missing_columns:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"))
            logger.info("178: added %s.%s", table, column)
        if make_components:
            _create_components(conn, pk)
        if make_readings:
            _create_readings(conn, pk, ts)
        if make_components or inspector.has_table(_COMPONENTS):
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {_COMPONENTS_INDEX} "
                    f"ON {_COMPONENTS} (fuel_record_id)"
                )
            )
        if make_readings or inspector.has_table(_READINGS):
            conn.execute(
                text(
                    f"CREATE INDEX IF NOT EXISTS {_READINGS_INDEX} "
                    f"ON {_READINGS} (address_book_id, pump_label, read_on)"
                )
            )


def downgrade() -> None:  # pragma: no cover
    raise NotImplementedError("Migration 178 is forward-only.")


if __name__ == "__main__":
    upgrade()
