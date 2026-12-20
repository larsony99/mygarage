"""Evaluator r2: migration 172 against the REAL v3.12.1 schema + old-code-on-migrated-DB.

Run three phases, each in its own interpreter, with PYTHONPATH pointing at the code
version named:

  phase old-create  (v3.12.1 backend)  create_all of the v3.12.1 models, seed rows,
                                        snapshot schema + rows to SNAP
  phase migrate     (feature backend)  run 172 twice, assert every v3.12.1 table/column/
                                        index unchanged, rows byte-identical, write a
                                        component + station reading via the feature ORM
  phase old-use     (v3.12.1 backend)  v3.12.1 ORM lists, creates, deletes a fill-up that
                                        has components, deletes the station; children gone

DB URL from EVAL_DB_URL (sync: sqlite:///... or postgresql+psycopg2://...).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("MYGARAGE_TEST_MODE", "true")
os.environ.setdefault("MYGARAGE_SECRET_KEY", "test-secret-key")
os.environ.setdefault("MYGARAGE_SETTINGS_KEY", "bXlnYXJhZ2UgdGVzdCBzZXR0aW5ncyBrZXkgMDAwMSE")

from sqlalchemy import create_engine, event, inspect, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

URL = os.environ["EVAL_DB_URL"]
SNAP = Path(os.environ.get("EVAL_SNAP", "/tmp/eval172_snap.json"))
VIN = "EVAL172OLDSCHEMA1"


def engine():
    if URL.startswith("sqlite"):
        eng = create_engine(URL)

        @event.listens_for(eng, "connect")
        def _fk(dbapi_conn, _rec):  # the app turns FK enforcement on per connection
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return eng
    from app.utils.pg_session import create_utc_engine

    return create_utc_engine(URL)


def shape(eng) -> dict:
    insp = inspect(eng)
    out = {}
    for t in sorted(insp.get_table_names()):
        cols = [(c["name"], str(c["type"]), c["nullable"], str(c.get("default"))) for c in insp.get_columns(t)]
        idx = sorted((i["name"], tuple(i["column_names"]), bool(i["unique"])) for i in insp.get_indexes(t))
        fks = sorted(
            (tuple(f["constrained_columns"]), f["referred_table"], str(f.get("options", {})))
            for f in insp.get_foreign_keys(t)
        )
        out[t] = {"cols": cols, "idx": [list(map(str, i)) for i in idx], "fks": [list(map(str, f)) for f in fks]}
    return out


def rows(eng, tables, shape_of=None) -> dict:
    out = {}
    with eng.connect() as c:
        for t in tables:
            cols = "*" if shape_of is None else ", ".join(col[0] for col in shape_of[t]["cols"])
            res = c.execute(text(f"SELECT {cols} FROM {t} ORDER BY 1"))
            out[t] = [[repr(v) for v in r] for r in res]
    return out


SEEDED = ["vehicles", "fuel_records", "address_book"]


def old_create() -> None:
    from app.database import Base
    import app.models  # noqa: F401
    from app.models import AddressBookEntry
    from app.models.fuel import FuelRecord
    from app.models.vehicle import Vehicle

    eng = engine()
    if not URL.startswith("sqlite"):
        with eng.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE"))
            c.execute(text("CREATE SCHEMA public"))
    Base.metadata.create_all(eng)
    with Session(eng) as s:
        s.add(Vehicle(vin=VIN, nickname="Flex", vehicle_type="Car", def_tank_capacity_liters=Decimal("18.90")))
        entry = AddressBookEntry(business_name="Eval Pump", category="Gas Station", source="manual")
        s.add(entry)
        s.flush()
        for i in range(2):
            s.add(
                FuelRecord(
                    vin=VIN,
                    date=date(2026, 6, 1 + i),
                    odometer_km=Decimal(1000 + i * 300),
                    liters=Decimal("41.234"),
                    cost=Decimal("40.10"),
                    price_per_unit=Decimal("0.9725"),
                    is_full_tank=True,
                    station_address_book_id=entry.id,
                )
            )
        s.commit()
    SNAP.write_text(json.dumps({"shape": shape(eng), "rows": rows(eng, SEEDED)}))
    print("old-create OK: tables", len(inspect(eng).get_table_names()))


def migrate() -> None:
    path = Path("/app/app/migrations/172_add_fuel_blending.py")
    spec = importlib.util.spec_from_file_location("m172", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    eng = engine()
    snap = json.loads(SNAP.read_text())
    mod.upgrade(eng)
    after_first = shape(eng)
    mod.upgrade(eng)  # idempotent
    after = shape(eng)
    assert after == after_first, "second run changed the schema"
    new_tables = {"fuel_record_components", "station_ethanol_readings"}
    assert new_tables <= set(after), set(after) - set(snap["shape"])
    assert set(after) - set(snap["shape"]) == new_tables, set(after) - set(snap["shape"])
    problems = []
    for t, old in snap["shape"].items():
        new = after[t]
        old_cols = [tuple(c) for c in old["cols"]]
        new_cols = [tuple(c) for c in new["cols"]]
        added = [c for c in new_cols if c not in old_cols]
        removed = [c for c in old_cols if c not in new_cols]
        if removed:
            problems.append((t, "changed/removed", removed))
        expected_added = {"vehicles": "fuel_tank_capacity_liters", "fuel_records": "tank_level_before_pct"}
        if added and not (t in expected_added and [c[0] for c in added] == [expected_added[t]] and added[0][2] is True and added[0][3] == "None"):
            problems.append((t, "unexpected added", added))
        if old["idx"] != new["idx"]:
            problems.append((t, "indexes", old["idx"], new["idx"]))
        if old["fks"] != new["fks"]:
            problems.append((t, "fks", old["fks"], new["fks"]))
    assert not problems, problems
    assert rows(eng, SEEDED, snap["shape"]) == snap["rows"], "seeded rows changed"
    # Feature ORM writes on the migrated DB.
    from app.models import AddressBookEntry, StationEthanolReading
    from app.models.fuel import FuelRecord
    from app.models.fuel_component import FuelRecordComponent
    from app.models.vehicle import Vehicle

    with Session(eng) as s:
        fr = s.query(FuelRecord).order_by(FuelRecord.id).first()
        s.add(FuelRecordComponent(fuel_record_id=fr.id, position=0, liters=Decimal("30"), pump_label="E85", ethanol_pct=Decimal("70"), ethanol_source="tester"))
        s.add(FuelRecordComponent(fuel_record_id=fr.id, position=1, liters=Decimal("11.234"), pump_label="E10"))
        entry = s.query(AddressBookEntry).first()
        s.add(StationEthanolReading(address_book_id=entry.id, pump_label="E85", read_on=date(2026, 6, 1), ethanol_pct=Decimal("72.5"), source="tester"))
        v = s.get(Vehicle, VIN)
        v.fuel_tank_capacity_liters = Decimal("56.78")
        s.commit()
        loaded = s.get(FuelRecord, fr.id)
        assert [c.position for c in loaded.components] == [0, 1]
    print("migrate OK: 172 x2 on the real v3.12.1 schema; old tables/cols/indexes/FKs/rows unchanged")


def old_use() -> None:
    import app.models  # noqa: F401
    from app.models import AddressBookEntry
    from app.models.fuel import FuelRecord
    from app.models.vehicle import Vehicle

    eng = engine()
    with Session(eng) as s:
        fills = s.query(FuelRecord).filter(FuelRecord.vin == VIN).order_by(FuelRecord.id).all()
        assert len(fills) == 2, len(fills)
        v = s.get(Vehicle, VIN)
        assert v is not None and v.nickname == "Flex"
        s.add(FuelRecord(vin=VIN, date=date(2026, 6, 9), odometer_km=Decimal(2000), liters=Decimal("10"), is_full_tank=True))
        s.commit()
        blended = fills[0]
        s.delete(blended)
        s.commit()
        entry = s.query(AddressBookEntry).first()
        s.delete(entry)
        s.commit()
    with eng.connect() as c:
        comps = c.execute(text("SELECT count(*) FROM fuel_record_components")).scalar_one()
        reads = c.execute(text("SELECT count(*) FROM station_ethanol_readings")).scalar_one()
        n = c.execute(text("SELECT count(*) FROM fuel_records")).scalar_one()
        cap = c.execute(text("SELECT fuel_tank_capacity_liters FROM vehicles")).scalar_one()
    assert comps == 0, f"orphan components left: {comps}"
    assert reads == 0, f"orphan readings left: {reads}"
    assert n == 2, n
    print(f"old-use OK: v3.12.1 ORM listed/created/deleted on migrated DB; components={comps} readings={reads} fills={n} capacity kept={cap}")


{"old-create": old_create, "migrate": migrate, "old-use": old_use}[sys.argv[1]]()
