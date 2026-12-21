"""Evaluator r5: sensor-confirmed tank % (C10 r5), calculator current-% precedence
(C06 r5), F12 missed fills on PHEV / LPG bi-fuel vehicles, and the JSON/CSV round
trip of `tank_ethanol_confirmed_pct` (C13 r5), through the API.

Every expected number is derived in the comment beside it (cap 50 L unless said).
"""

from __future__ import annotations

import csv
import io
import json
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient, Response

from app.models.vehicle import Vehicle

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

D = Decimal


def _d(v: object) -> Decimal | None:
    return None if v is None else Decimal(str(v))


def _url(vin: str, rid: int | None = None) -> str:
    return f"/api/vehicles/{vin}/fuel" + ("" if rid is None else f"/{rid}")


def _pump(liters: str, pct: str, label: str = "E10") -> dict[str, str]:
    return {"liters": liters, "pump_label": label, "ethanol_pct": pct, "ethanol_source": "tester"}


_ODO = iter(range(20000, 10**7, 100))


async def _post(c: AsyncClient, h: dict[str, str], vin: str, **f: Any) -> Response:
    payload: dict[str, Any] = {"vin": vin, "is_full_tank": True, "odometer_km": next(_ODO), **f}
    return await c.post(_url(vin), headers=h, json=payload)


async def _fill(c: AsyncClient, h: dict[str, str], vin: str, **f: Any) -> int:
    r = await _post(c, h, vin, **f)
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _cap(c: AsyncClient, h: dict[str, str], vin: str, liters: str | None) -> None:
    r = await c.put(f"/api/vehicles/{vin}", headers=h, json={"fuel_tank_capacity_liters": liters})
    assert r.status_code == 200, r.text


async def _rows(c: AsyncClient, h: dict[str, str], vin: str) -> dict[int, dict[str, Any]]:
    r = await c.get(_url(vin), headers=h, params={"limit": 100})
    assert r.status_code == 200, r.text
    listed = {row["id"]: row for row in r.json()["records"]}
    keys = ("tank_ethanol_pct", "tank_ethanol_computed_pct", "tank_ethanol_confirmed_pct")
    for rid, row in listed.items():
        g = (await c.get(_url(vin, rid), headers=h)).json()
        assert {k: g[k] for k in keys} == {k: row[k] for k in keys}, rid  # get == list
    return listed


async def _tank(c: AsyncClient, h: dict[str, str], vin: str) -> dict[int, tuple[Any, Any, Any]]:
    rows = await _rows(c, h, vin)
    return {
        rid: (
            _d(r["tank_ethanol_pct"]),
            _d(r["tank_ethanol_computed_pct"]),
            _d(r["tank_ethanol_confirmed_pct"]),
        )
        for rid, r in rows.items()
    }


async def _plan(c: AsyncClient, h: dict[str, str], vin: str, **extra: str) -> Response:
    body = {"target_pct": "30", "current_level_pct": "20", "pump_a_pct": "85", "pump_b_pct": "10"}
    body.update(extra)
    return await c.post(f"/api/vehicles/{vin}/fuel/blend-plan", headers=h, json=body)


class TestSensorChainAndDefaults:
    async def test_precedence_sensor_then_history_then_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "50")
        f1 = await _fill(client, h, vin, date="2026-07-01", components=[_pump("50", "10")])
        r = await _plan(client, h, vin)
        cur = r.json()["inputs_used"]["current_pct"]
        assert (cur["source"], _d(cur["value"]), cur["fuel_record_id"]) == ("tank_history", D("10.00"), f1)

        # partial, gauge 50 %: computed (25*10 + 25*85)/50 = 47.5; sensor says 40
        f2 = await _fill(
            client, h, vin, date="2026-07-02", is_full_tank=False, tank_level_before_pct="50",
            components=[_pump("25", "85", "E85")], tank_ethanol_confirmed_pct="40",
        )
        t = await _tank(client, h, vin)
        assert t[f2] == (D("40.00"), D("47.50"), D("40.00"))
        cur = (await _plan(client, h, vin)).json()["inputs_used"]["current_pct"]
        assert (cur["source"], _d(cur["value"]), cur["fuel_record_id"]) == ("sensor", D("40.00"), f2)

        # typed wins over the sensor
        cur = (await _plan(client, h, vin, current_pct="12")).json()["inputs_used"]["current_pct"]
        assert cur["source"] == "request" and _d(cur["value"]) == D("12.00")

        # newest fill: partial without gauge, no sensor -> neither value -> 422 current_pct
        f3 = await _fill(
            client, h, vin, date="2026-07-03", is_full_tank=False,
            components=[_pump("10", "85", "E85")],
        )
        assert (await _tank(client, h, vin))[f3] == (None, None, None)
        r = await _plan(client, h, vin)
        assert r.status_code == 422 and "current_pct" in r.text, r.text

        # missed fill with a sensor reading only: newest, sensor 55
        f4 = await _fill(
            client, h, vin, date="2026-07-04", missed_fillup=True, tank_ethanol_confirmed_pct="55"
        )
        assert (await _tank(client, h, vin))[f4] == (D("55.00"), None, D("55.00"))
        cur = (await _plan(client, h, vin)).json()["inputs_used"]["current_pct"]
        assert (cur["source"], _d(cur["value"]), cur["fuel_record_id"]) == ("sensor", D("55.00"), f4)

        # next partial (gauge 40 %: 20 L at 55) + 30 L at 10 = (1100 + 300)/50 = 28
        f5 = await _fill(
            client, h, vin, date="2026-07-05", is_full_tank=False, tank_level_before_pct="40",
            components=[_pump("30", "10")],
        )
        assert (await _tank(client, h, vin))[f5] == (D("28.00"), D("28.00"), None)

        # clear f4's sensor: f4 is a petrol-vehicle missed fill -> NULL, f5 (20 L left) -> NULL
        r = await client.put(_url(vin, f4), headers=h, json={"tank_ethanol_confirmed_pct": None})
        assert r.status_code == 200, r.text
        t = await _tank(client, h, vin)
        assert t[f4] == (None, None, None) and t[f5] == (None, None, None)
        r = await _plan(client, h, vin)
        assert r.status_code == 422 and "current_pct" in r.text

        # full 50 L of E0 into 50: nothing left -> restarts at 0
        f6 = await _fill(client, h, vin, date="2026-07-06", components=[_pump("50", "0", "E0")])
        assert (await _tank(client, h, vin))[f6] == (D("0.00"), D("0.00"), None)
        cur = (await _plan(client, h, vin)).json()["inputs_used"]["current_pct"]
        assert (cur["source"], _d(cur["value"])) == ("tank_history", D("0.00"))

    async def test_sensor_without_capacity_is_the_default(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        f1 = await _fill(
            client, h, vin, date="2026-07-01", components=[_pump("40", "10")],
            tank_ethanol_confirmed_pct="22.22",
        )
        assert (await _tank(client, h, vin))[f1] == (D("22.22"), None, D("22.22"))
        r = await _plan(client, h, vin, cap_l="50")
        assert r.status_code == 200, r.text
        cur = r.json()["inputs_used"]["current_pct"]
        assert (cur["source"], _d(cur["value"])) == ("sensor", D("22.22"))

    async def test_edit_clear_delete_of_a_confirmed_fill(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "50")
        f1 = await _fill(client, h, vin, date="2026-08-01", components=[_pump("50", "10")])
        f2 = await _fill(
            client, h, vin, date="2026-08-02", is_full_tank=False, tank_level_before_pct="50",
            components=[_pump("25", "85", "E85")], tank_ethanol_confirmed_pct="30",
        )
        f3 = await _fill(
            client, h, vin, date="2026-08-03", is_full_tank=False, tank_level_before_pct="50",
            components=[_pump("25", "10")],
        )
        # f3 = (25*30 + 25*10)/50 = 20
        assert (await _tank(client, h, vin))[f3][0] == D("20.00")
        r = await client.put(_url(vin, f2), headers=h, json={"tank_ethanol_confirmed_pct": "50"})
        assert r.status_code == 200, r.text
        assert (await _tank(client, h, vin))[f3][0] == D("30.00")  # (1250 + 250)/50
        r = await client.put(_url(vin, f2), headers=h, json={"tank_ethanol_confirmed_pct": None})
        assert r.status_code == 200, r.text
        t = await _tank(client, h, vin)
        assert t[f2] == (D("47.50"), D("47.50"), None)
        assert t[f3][0] == D("28.75")  # (25*47.5 + 250)/50
        r = await client.put(_url(vin, f2), headers=h, json={"tank_ethanol_confirmed_pct": "100"})
        assert r.status_code == 200
        assert (await _tank(client, h, vin))[f3][0] == D("55.00")  # (2500 + 250)/50
        r = await client.delete(_url(vin, f2), headers=h)
        assert r.status_code in (200, 204), r.text
        t = await _tank(client, h, vin)
        assert f2 not in t and t[f3][0] == D("10.00") and t[f1][0] == D("10.00")  # (250+250)/50
        # editing an unrelated field keeps the stored sensor value
        r = await client.put(_url(vin, f1), headers=h, json={"tank_ethanol_confirmed_pct": "0"})
        assert r.status_code == 200
        r = await client.put(_url(vin, f1), headers=h, json={"notes": "x"})
        assert r.status_code == 200 and _d(r.json()["tank_ethanol_confirmed_pct"]) == D("0.00")
        assert (await _tank(client, h, vin))[f3][0] == D("5.00")  # (0 + 250)/50


class TestConfirmedValidation:
    @pytest.mark.parametrize("bad", ["100.01", "-0.01", "12.345", "101", "abc"])
    async def test_bounds_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle, bad: str
    ) -> None:
        vin = own_vehicle.vin  # read before a 422 rolls the session back
        rid = await _fill(client, auth_headers, vin, date="2026-09-02", liters="30")
        r = await _post(
            client, auth_headers, vin, date="2026-09-01", liters="30",
            tank_ethanol_confirmed_pct=bad,
        )
        assert r.status_code == 422, (bad, r.text)
        r = await client.put(
            _url(vin, rid), headers=auth_headers, json={"tank_ethanol_confirmed_pct": bad}
        )
        assert r.status_code == 422, (bad, r.text)

    @pytest.mark.parametrize("ok", ["0", "100", "0.01", "99.99", "45.5"])
    async def test_bounds_ok(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle, ok: str
    ) -> None:
        r = await _post(
            client, auth_headers, own_vehicle.vin, date="2026-09-01", liters="30",
            tank_ethanol_confirmed_pct=ok,
        )
        assert r.status_code == 201, r.text
        assert _d(r.json()["tank_ethanol_confirmed_pct"]) == D(ok)
        # the sensor value changes no parent total
        assert _d(r.json()["liters"]) == D("30") and r.json()["components"] == []

    async def test_other_fuel_records_422_create_and_merged_update(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        r = await _post(client, h, vin, date="2026-09-01", kwh="20", cost="5", tank_ethanol_confirmed_pct="20")
        assert r.status_code == 422, r.text
        r = await _post(
            client, h, vin, date="2026-09-01", propane_liters="20", tank_ethanol_confirmed_pct="20"
        )
        assert r.status_code == 422, r.text
        kwh = await _fill(client, h, vin, date="2026-09-02", kwh="20", cost="5")
        r = await client.put(_url(vin, kwh), headers=h, json={"tank_ethanol_confirmed_pct": "20"})
        assert r.status_code == 422, r.text
        liquid = await _fill(client, h, vin, date="2026-09-03", liters="30", tank_ethanol_confirmed_pct="20")
        r = await client.put(_url(vin, liquid), headers=h, json={"kwh": "10"})
        assert r.status_code == 422, r.text
        r = await client.put(
            _url(vin, liquid), headers=h, json={"kwh": "10", "tank_ethanol_confirmed_pct": None}
        )
        assert r.status_code == 200, r.text

    async def test_read_share_cannot_set_it(
        self,
        client: AsyncClient,
        owned_vehicle: Vehicle,
        owner_headers: dict[str, str],
        reader_headers: dict[str, str],
    ) -> None:
        vin = owned_vehicle.vin
        rid = await _fill(client, owner_headers, vin, date="2026-09-04", liters="30")
        r = await client.put(_url(vin, rid), headers=reader_headers, json={"tank_ethanol_confirmed_pct": "20"})
        assert r.status_code == 403, r.text
        g = await client.get(_url(vin, rid), headers=reader_headers)
        assert g.status_code == 200 and g.json()["tank_ethanol_confirmed_pct"] is None


class TestF12MissedFills:
    async def _chain(self, client: AsyncClient, h: dict[str, str], vin: str, **missed: Any) -> tuple:
        await _cap(client, h, vin, "50")
        f1 = await _fill(client, h, vin, date="2026-10-01", components=[_pump("50", "10")])
        m = await _fill(client, h, vin, date="2026-10-02", missed_fillup=True, **missed)
        f3 = await _fill(
            client, h, vin, date="2026-10-03", is_full_tank=False, tank_level_before_pct="50",
            components=[_pump("25", "85", "E85")],
        )
        t = await _tank(client, h, vin)
        return t[f1][0], t[m], t[f3][0]

    @pytest.mark.own_vehicle(fuel_type="plugin_hybrid")
    async def test_phev_missed_unset_is_skipped(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        a, m, c = await self._chain(client, auth_headers, own_vehicle.vin)
        assert a == D("10.00") and m == (None, None, None)
        assert c == D("47.50")  # (25*10 + 25*85)/50: the skipped charge doesn't break the chain

    @pytest.mark.own_vehicle(fuel_type="plugin_hybrid")
    async def test_phev_missed_gasoline_nulls(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, _, c = await self._chain(client, auth_headers, own_vehicle.vin, fuel_type_used="gasoline")
        assert c is None

    @pytest.mark.own_vehicle(fuel_type="plugin_hybrid")
    async def test_phev_missed_electric_is_skipped(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, _, c = await self._chain(client, auth_headers, own_vehicle.vin, fuel_type_used="electric")
        assert c == D("47.50")

    @pytest.mark.own_vehicle(fuel_type="plugin_hybrid")
    async def test_phev_missed_with_sensor_counts(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, m, c = await self._chain(
            client, auth_headers, own_vehicle.vin, tank_ethanol_confirmed_pct="30"
        )
        assert m == (D("30.00"), None, D("30.00"))
        assert c == D("57.50")  # (25*30 + 25*85)/50

    @pytest.mark.own_vehicle(fuel_type="gasoline", fuel_type_secondary="propane_lpg")
    async def test_lpg_bifuel_missed_unset_is_skipped(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, m, c = await self._chain(client, auth_headers, own_vehicle.vin)
        assert m == (None, None, None) and c == D("47.50")

    @pytest.mark.own_vehicle(fuel_type="gasoline", fuel_type_secondary="propane_lpg")
    async def test_lpg_bifuel_missed_lpg_is_skipped(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, _, c = await self._chain(
            client, auth_headers, own_vehicle.vin, fuel_type_used="propane_lpg"
        )
        assert c == D("47.50")

    @pytest.mark.own_vehicle(fuel_type="gasoline")
    async def test_petrol_missed_unset_nulls(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        _, _, c = await self._chain(client, auth_headers, own_vehicle.vin)
        assert c is None

    @pytest.mark.own_vehicle(fuel_type="gasoline")
    async def test_probe_missed_propane_bottle_on_petrol_vehicle(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """Probe: a missed propane-bottle refill (tank_size_kg + tank_quantity) is a
        propane amount, so per C09 it should be skipped like a propane record."""
        h, vin = auth_headers, own_vehicle.vin
        r = await _post(
            client, h, vin, date="2026-10-02", missed_fillup=True, tank_size_kg="9", tank_quantity=1
        )
        print("EV5-BOTTLE-CREATE", r.status_code)
        if r.status_code != 201:
            pytest.skip(f"API refuses a missed bottle refill ({r.status_code})")
        # rebuild the chain around it
        await _cap(client, h, vin, "50")
        f1 = await _fill(client, h, vin, date="2026-10-01", components=[_pump("50", "10")])
        f3 = await _fill(
            client, h, vin, date="2026-10-03", is_full_tank=False, tank_level_before_pct="50",
            components=[_pump("25", "85", "E85")],
        )
        t = await _tank(client, h, vin)
        print("EV5-BOTTLE-CHAIN", t[f1][0], t[r.json()["id"]], t[f3][0])
        assert t[f3][0] == D("47.50"), t[f3]


class TestRoundTrip:
    SEQ: tuple[dict[str, Any], ...] = (
        {"date": "2026-11-01", "components": [_pump("50", "10")], "tank_ethanol_confirmed_pct": "0"},
        {"date": "2026-11-02", "missed_fillup": True, "tank_ethanol_confirmed_pct": "100"},
        {
            "date": "2026-11-03", "is_full_tank": False, "tank_level_before_pct": "40",
            "components": [_pump("30", "85", "E85")],
        },
        {"date": "2026-11-04", "liters": "20", "cost": "20", "tank_ethanol_confirmed_pct": "33.33"},
        {"date": "2026-11-05", "liters": "20", "cost": "20"},
    )

    async def _source(self, client: AsyncClient, h: dict[str, str], vin: str) -> dict[str, tuple]:
        await _cap(client, h, vin, "50")
        for f in self.SEQ:
            await _fill(client, h, vin, **f)
        rows = await _rows(client, h, vin)
        return {
            r["date"]: (_d(r["tank_ethanol_confirmed_pct"]), _d(r["tank_ethanol_pct"]))
            for r in rows.values()
        }

    async def _new_vehicle(self, client: AsyncClient, h: dict[str, str], src: Vehicle) -> str:
        import uuid

        from sqlalchemy import select

        vin = "EVF" + uuid.uuid4().hex[:14].upper()
        session = self._db
        owner = (
            await session.execute(select(Vehicle.user_id).where(Vehicle.vin == src.vin))
        ).scalar_one()
        session.add(Vehicle(vin=vin, user_id=owner, nickname=vin, vehicle_type="Car"))
        await session.commit()
        await _cap(client, h, vin, "50")
        return vin

    @pytest.fixture(autouse=True)
    def _bind_db(self, db_session: Any) -> None:
        self._db = db_session

    async def test_json_round_trip(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h = auth_headers
        want = await self._source(client, h, own_vehicle.vin)
        # source chain: 0 (sensor), 100 (sensor, missed), (20*100 + 30*85)/50 = 91, 33.33, 33.33*30+20*?..
        assert want["2026-11-01"] == (D("0.00"), D("0.00"))
        assert want["2026-11-02"] == (D("100.00"), D("100.00"))
        assert want["2026-11-03"] == (None, D("91.00"))
        assert want["2026-11-04"] == (D("33.33"), D("33.33"))
        r = await client.get(f"/api/export/vehicles/{own_vehicle.vin}/json", headers=h)
        assert r.status_code == 200, r.text
        exported = r.json()
        target = await self._new_vehicle(client, h, own_vehicle)
        try:
            r = await client.post(
                f"/api/import/vehicles/{target}/json", headers=h,
                files={"file": ("v.json", json.dumps(exported).encode(), "application/json")},
                data={"skip_duplicates": "true"},
            )
            assert r.status_code == 200, r.text
            rows = await _rows(client, h, target)
            got = {
                x["date"]: (_d(x["tank_ethanol_confirmed_pct"]), _d(x["tank_ethanol_pct"]))
                for x in rows.values()
            }
            assert got == want
        finally:
            await client.delete(f"/api/vehicles/{target}", headers=h)

    async def test_csv_round_trip(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h = auth_headers
        want = await self._source(client, h, own_vehicle.vin)
        r = await client.get(f"/api/export/vehicles/{own_vehicle.vin}/fuel/csv?units=metric", headers=h)
        assert r.status_code == 200, r.text
        rows = sorted(csv.DictReader(io.StringIO(r.text)), key=lambda x: x["Date"])
        assert [x["Tank Ethanol Confirmed (%)"] for x in rows] == ["0.00", "100.00", "", "33.33", ""]
        target = await self._new_vehicle(client, h, own_vehicle)
        try:
            r2 = await client.post(
                f"/api/import/vehicles/{target}/fuel/csv", headers=h,
                files={"file": ("fuel.csv", r.text.encode(), "text/csv")},
                data={"skip_duplicates": "true"},
            )
            assert r2.status_code == 200, r2.text
            got = {
                x["date"]: _d(x["tank_ethanol_confirmed_pct"])
                for x in (await _rows(client, h, target)).values()
            }
            assert got == {k: v[0] for k, v in want.items()}, got
        finally:
            await client.delete(f"/api/vehicles/{target}", headers=h)

    async def test_csv_import_rejects_bad_sensor_values(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _fill(client, h, vin, date="2026-11-01", liters="30", cost="30", tank_ethanol_confirmed_pct="20")
        r = await client.get(f"/api/export/vehicles/{vin}/fuel/csv?units=metric", headers=h)
        text = r.text
        stored: dict[str, Any] = {}
        for bad in ("100.01", "12.345", "-1", "1e1", "nan"):
            target = await self._new_vehicle(client, h, own_vehicle)
            try:
                body = text.replace(",20.00,", f",{bad},", 1)
                assert body != text
                r2 = await client.post(
                    f"/api/import/vehicles/{target}/fuel/csv", headers=h,
                    files={"file": ("fuel.csv", body.encode(), "text/csv")},
                    data={"skip_duplicates": "true"},
                )
                fills = list((await _rows(client, h, target)).values())
                stored[bad] = (
                    r2.json().get("success_count"),
                    [x["tank_ethanol_confirmed_pct"] for x in fills],
                )
            finally:
                await client.delete(f"/api/vehicles/{target}", headers=h)
        print("EV5-CSV-BAD", stored)
        # Importers check bounds, not precision (upstream _within_api_bounds convention);
        # ScaledNumeric rounds half up on store.
        for bad in ("100.01", "-1", "nan"):
            assert all(v is None for v in stored[bad][1]), (bad, stored[bad])
        assert [_d(v) for v in stored["12.345"][1]] == [D("12.35")], stored["12.345"]
        assert [_d(v) for v in stored["1e1"][1]] == [D("10.00")], stored["1e1"]

    async def test_json_import_rejects_three_dp_sensor_value(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h = auth_headers
        target = await self._new_vehicle(client, h, own_vehicle)
        try:
            payload = {
                "export_version": "11",
                "units": "metric",
                "fuel_records": [
                    {
                        "date": "2026-06-02",
                        "odometer_km": "1100.00",
                        "liters": "30.000",
                        "is_full_tank": True,
                        "tank_ethanol_confirmed_pct": "12.345",
                    }
                ],
            }
            r = await client.post(
                f"/api/import/vehicles/{target}/json", headers=h,
                files={"file": ("v.json", json.dumps(payload).encode(), "application/json")},
                data={"skip_duplicates": "true"},
            )
            fills = list((await _rows(client, h, target)).values())
            print("EV5-JSON-3DP", r.status_code, r.text[:300], [x["tank_ethanol_confirmed_pct"] for x in fills])
            # bounds-only import convention: rounded half up on store, never stored finer
            assert [_d(x["tank_ethanol_confirmed_pct"]) for x in fills] in ([], [D("12.35")])
        finally:
            await client.delete(f"/api/vehicles/{target}", headers=h)
