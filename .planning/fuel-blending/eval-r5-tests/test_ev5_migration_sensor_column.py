"""Evaluator r5: the folded sensor column in the fuel-blending migration (C05 r5).

Reuses test_172's 171-shape builder. The stem is read from the file name next to this
test's target so the same file runs before and after a renumber (172 -> 174).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import Engine, inspect, text

from tests.migrations._loader import load_migration

pytestmark = pytest.mark.migrations

_MIG_DIR = Path(__file__).resolve().parents[2] / "app" / "migrations"
_STEM = next(p.stem for p in _MIG_DIR.glob("*_add_fuel_blending.py"))


def _make_171(engine: Engine) -> None:
    import importlib

    for name in ("test_172_add_fuel_blending", "test_174_add_fuel_blending"):
        try:
            mod = importlib.import_module(f"tests.migrations.{name}")
        except ModuleNotFoundError:
            continue
        mod._make_171(engine)
        return
    raise AssertionError("no fuel-blending migration test module found")


def test_ev5_sensor_column_type_and_rerun_keeps_values(
    engine_for_migration: tuple[str, Engine, str],
) -> None:
    dialect, engine, _url = engine_for_migration
    _make_171(engine)
    mod = load_migration(_STEM)
    assert getattr(mod, "FATAL", False) is True
    mod.upgrade(engine)
    col = {c["name"]: c for c in inspect(engine).get_columns("fuel_records")}[
        "tank_ethanol_confirmed_pct"
    ]
    assert col["nullable"] is True and col.get("default") is None
    if dialect == "postgresql":
        assert (col["type"].precision, col["type"].scale) == (5, 2), col["type"]
    else:
        assert "NUMERIC" in str(col["type"]).upper(), col["type"]
    with engine.begin() as conn:
        conn.execute(text("UPDATE fuel_records SET tank_ethanol_confirmed_pct = 37.25"))
    mod.upgrade(engine)  # idempotent rerun
    mod.upgrade(engine)
    with engine.connect() as conn:
        assert str(conn.execute(text("SELECT tank_ethanol_confirmed_pct FROM fuel_records")).scalar_one()) in (
            "37.25",
            "37.2500",
        )
    names = [c["name"] for c in inspect(engine).get_columns("fuel_records")]
    assert names.count("tank_ethanol_confirmed_pct") == 1
    print(f"EV5-MIG {dialect} {_STEM}")
