"""Migration 172: fuel blending tables and columns, additive only (C05, C23).

Starts from a pre-172 schema WITHOUT the new tables and columns (create_all of
today's models would make the migration a no-op; see tests/migrations/_baseline.py).
Parameterised over SQLite and PostgreSQL via `engine_for_migration`.
"""

from __future__ import annotations

import importlib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Connection, Engine, MetaData, inspect, text

import app.models as models_pkg
from tests.migrations._loader import load_migration
from tests.migrations.test_schema_parity import _reset, _schema_snapshot

pytestmark = pytest.mark.migrations

_STEM = "172_add_fuel_blending"
_VIN = "1HGCM82633A004352"
_NEW_TABLES = ("fuel_record_components", "station_ethanol_readings")
_NEW_COLUMNS = (
    ("vehicles", "fuel_tank_capacity_liters"),
    ("fuel_records", "tank_level_before_pct"),
    ("fuel_records", "tank_ethanol_confirmed_pct"),
)


def _new_in(table: str) -> set[str]:
    """The columns 172 adds to `table`."""
    return {column for t, column in _NEW_COLUMNS if t == table}


_OLD_TABLES = ("users", "address_book", "vehicles", "fuel_records")


def _metadata() -> MetaData:
    for py in sorted(Path(models_pkg.__file__).parent.glob("*.py")):
        if py.stem != "__init__":
            importlib.import_module(f"app.models.{py.stem}")
    from app.database import Base

    return Base.metadata


@contextmanager
def _fk_conn(engine: Engine) -> Generator[Connection]:
    """A connection that enforces FKs (SQLite has them off per connection)."""
    with engine.connect() as conn:
        if engine.dialect.name == "sqlite":
            conn.exec_driver_sql("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()


def _make_171(engine: Engine) -> None:
    """The four parent tables as 171 leaves them (the columns that matter), one row each."""
    pg = engine.dialect.name == "postgresql"
    pk = "SERIAL PRIMARY KEY" if pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    with engine.begin() as conn:
        conn.execute(text(f"CREATE TABLE users (id {pk}, username VARCHAR(50) NOT NULL)"))
        conn.execute(
            text(
                f"CREATE TABLE address_book (id {pk}, business_name VARCHAR(150) NOT NULL, "
                "category VARCHAR(50))"
            )
        )
        conn.execute(
            text(
                "CREATE TABLE vehicles (vin VARCHAR(17) PRIMARY KEY, nickname VARCHAR(100) NOT NULL, "
                "def_tank_capacity_liters NUMERIC(6, 2))"
            )
        )
        conn.execute(
            text(
                f"CREATE TABLE fuel_records (id {pk}, "
                "vin VARCHAR(17) NOT NULL REFERENCES vehicles (vin) ON DELETE CASCADE, "
                "date DATE NOT NULL, liters NUMERIC(9, 3), cost NUMERIC(12, 2), "
                "is_full_tank BOOLEAN, "
                "station_address_book_id INTEGER REFERENCES address_book (id) ON DELETE SET NULL)"
            )
        )
        conn.execute(text("CREATE INDEX idx_fuel_records_vin ON fuel_records (vin)"))
        conn.execute(text("INSERT INTO users (username) VALUES ('owner')"))
        conn.execute(
            text(
                "INSERT INTO address_book (business_name, category) VALUES ('Pump', 'Gas Station')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO vehicles (vin, nickname, def_tank_capacity_liters) "
                "VALUES (:vin, 'Flex', 18.90)"
            ),
            {"vin": _VIN},
        )
        conn.execute(
            text(
                "INSERT INTO fuel_records (vin, date, liters, cost, is_full_tank, "
                "station_address_book_id) VALUES (:vin, '2026-06-01', 41.234, 40.10, :t, 1)"
            ),
            {"vin": _VIN, "t": True},
        )


def _rows(engine: Engine) -> dict[str, list[tuple[Any, ...]]]:
    """Every pre-172 column of every seeded row, by table."""
    out: dict[str, list[tuple[Any, ...]]] = {}
    insp = inspect(engine)
    with engine.connect() as conn:
        for table in _OLD_TABLES:
            columns = [
                c["name"] for c in insp.get_columns(table) if c["name"] not in _new_in(table)
            ]
            order = "vin" if table == "vehicles" else "id"
            rows = conn.execute(text(f"SELECT {', '.join(columns)} FROM {table} ORDER BY {order}"))
            out[table] = [tuple(r) for r in rows]
    return out


def _old_shape(engine: Engine) -> dict[str, Any]:
    """Columns (type, nullability, default), FKs and indexes of the pre-172 tables."""
    insp = inspect(engine)
    shape: dict[str, Any] = {}
    for table in _OLD_TABLES:
        shape[table] = {
            "columns": {
                c["name"]: (str(c["type"]), c["nullable"], c.get("default"))
                for c in insp.get_columns(table)
                if c["name"] not in _new_in(table)
            },
            "fks": sorted(str(fk) for fk in insp.get_foreign_keys(table)),
            "indexes": sorted(str(ix) for ix in insp.get_indexes(table)),
        }
    return shape


def test_172_adds_the_tables_and_columns(engine_for_migration: tuple[str, Engine, str]) -> None:
    _dialect, engine, _url = engine_for_migration
    _make_171(engine)
    load_migration(_STEM).upgrade(engine)
    insp = inspect(engine)
    for table in _NEW_TABLES:
        assert insp.has_table(table), table
    for table, column in _NEW_COLUMNS:
        cols = {c["name"]: c for c in insp.get_columns(table)}
        assert cols[column]["nullable"] is True
        assert cols[column].get("default") is None
    with engine.connect() as conn:
        assert conn.execute(text("SELECT tank_level_before_pct FROM fuel_records")).all() == [
            (None,)
        ]
        assert conn.execute(text("SELECT tank_ethanol_confirmed_pct FROM fuel_records")).all() == [
            (None,)
        ]
        assert conn.execute(text("SELECT fuel_tank_capacity_liters FROM vehicles")).all() == [
            (None,)
        ]
    index_names = {i["name"] for i in insp.get_indexes("fuel_record_components")}
    assert "idx_fuel_record_components_record" in index_names
    reading_indexes = {i["name"]: i for i in insp.get_indexes("station_ethanol_readings")}
    assert reading_indexes["idx_station_ethanol_readings_lookup"]["column_names"] == [
        "address_book_id",
        "pump_label",
        "read_on",
    ]


def test_172_changes_no_existing_column_index_or_row(
    engine_for_migration: tuple[str, Engine, str],
) -> None:
    _dialect, engine, _url = engine_for_migration
    _make_171(engine)
    shape_before = _old_shape(engine)
    rows_before = _rows(engine)
    mod = load_migration(_STEM)
    mod.upgrade(engine)
    assert _old_shape(engine) == shape_before
    assert _rows(engine) == rows_before
    mod.upgrade(engine)  # idempotent: a rerun is a no-op
    assert _old_shape(engine) == shape_before
    assert _rows(engine) == rows_before


def test_172_is_idempotent(engine_for_migration: tuple[str, Engine, str]) -> None:
    _dialect, engine, _url = engine_for_migration
    _make_171(engine)
    mod = load_migration(_STEM)
    mod.upgrade(engine)
    snap = _schema_snapshot(engine)
    mod.upgrade(engine)
    assert _schema_snapshot(engine) == snap
    insp = inspect(engine)
    for table, column in _NEW_COLUMNS:
        assert [c["name"] for c in insp.get_columns(table)].count(column) == 1


def test_172_adds_the_sensor_column_to_an_earlier_172_shape(
    engine_for_migration: tuple[str, Engine, str],
) -> None:
    """A database migrated by the r2 shape of 172 (no sensor column) gets it on a rerun."""
    _dialect, engine, _url = engine_for_migration
    _make_171(engine)
    mod = load_migration(_STEM)
    mod.upgrade(engine)
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE fuel_records DROP COLUMN tank_ethanol_confirmed_pct"))
    shape_before = _old_shape(engine)
    rows_before = _rows(engine)
    mod.upgrade(engine)
    cols = {c["name"]: c for c in inspect(engine).get_columns("fuel_records")}
    assert cols["tank_ethanol_confirmed_pct"]["nullable"] is True
    assert cols["tank_ethanol_confirmed_pct"].get("default") is None
    assert _old_shape(engine) == shape_before
    assert _rows(engine) == rows_before


def test_172_cascades_with_the_fill_up_and_the_station(
    engine_for_migration: tuple[str, Engine, str],
) -> None:
    _dialect, engine, _url = engine_for_migration
    _make_171(engine)
    load_migration(_STEM).upgrade(engine)
    with _fk_conn(engine) as conn:
        record_id = conn.execute(text("SELECT id FROM fuel_records")).scalar_one()
        station_id = conn.execute(text("SELECT id FROM address_book")).scalar_one()
        user_id = conn.execute(text("SELECT id FROM users")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO fuel_record_components (fuel_record_id, position, liters, "
                "pump_label, ethanol_pct, ethanol_source) VALUES "
                "(:r, 0, 30.000, 'E85', 70, 'tester'), (:r, 1, 11.234, 'E10', 10, 'label')"
            ),
            {"r": record_id},
        )
        conn.execute(
            text(
                "INSERT INTO station_ethanol_readings (address_book_id, pump_label, read_on, "
                "ethanol_pct, source, created_by_user_id, created_at) "
                "VALUES (:s, 'E85', '2026-06-01', 72.5, 'tester', :u, '2026-06-01 12:00:00')"
            ),
            {"s": station_id, "u": user_id},
        )
    with _fk_conn(engine) as conn:
        conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
        assert (
            conn.execute(
                text("SELECT created_by_user_id FROM station_ethanol_readings")
            ).scalar_one()
            is None
        )
        conn.execute(text("DELETE FROM fuel_records WHERE id = :r"), {"r": record_id})
        assert conn.execute(text("SELECT COUNT(*) FROM fuel_record_components")).scalar_one() == 0
        conn.execute(text("DELETE FROM address_book WHERE id = :s"), {"s": station_id})
        assert conn.execute(text("SELECT COUNT(*) FROM station_ethanol_readings")).scalar_one() == 0


def test_172_skips_missing_parents(engine_for_migration: tuple[str, Engine, str]) -> None:
    _dialect, engine, _url = engine_for_migration
    load_migration(_STEM).upgrade(engine)
    insp = inspect(engine)
    for table in _NEW_TABLES:
        assert not insp.has_table(table)


def test_create_all_matches_the_migration(engine_for_migration: tuple[str, Engine, str]) -> None:
    """Today's models minus 172's objects, then 172, equals create_all of today's models.

    Parity can't see this: its migrated DB runs create_all first, so 172 is a no-op there.
    """
    dialect, engine, _url = engine_for_migration
    metadata = _metadata()
    metadata.create_all(engine)
    expected = _schema_snapshot(engine)

    _reset(dialect, engine)
    metadata.create_all(
        engine, tables=[t for t in metadata.sorted_tables if t.name not in _NEW_TABLES]
    )
    with engine.begin() as conn:
        for table, column in _NEW_COLUMNS:
            conn.execute(text(f"ALTER TABLE {table} DROP COLUMN {column}"))
    load_migration(_STEM).upgrade(engine)
    migrated = _schema_snapshot(engine)

    diffs = [
        f"{t}: create_all={expected.get(t)!r} migrated={migrated.get(t)!r}"
        for t in sorted(set(expected) | set(migrated))
        if expected.get(t) != migrated.get(t)
    ]
    assert not diffs, "\n".join(diffs)


def test_172_is_fatal() -> None:
    assert load_migration(_STEM).FATAL is True
