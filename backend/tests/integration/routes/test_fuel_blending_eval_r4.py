"""Evaluator r4: tank ethanol % chain and the blend-plan endpoint through the API.

Hand-computed expectations, every number derived in the comment beside it.

Adopted by the generator in build r3. Contract-driven edits (contract.md Review r5,
listed in log.md): the two F9 restart expectations now follow C10 r5 (fuel of unknown
E% left in the tank -> NULL, no restart guess).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AddressBookEntry, StationEthanolReading
from app.models.fuel import FuelRecord
from app.models.vehicle import Vehicle

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _d(v: object) -> Decimal | None:
    return None if v is None else Decimal(str(v))


def _url(vin: str, rid: int | None = None) -> str:
    return f"/api/vehicles/{vin}/fuel" + ("" if rid is None else f"/{rid}")


def _plan(vin: str) -> str:
    return f"/api/vehicles/{vin}/fuel/blend-plan"


def _pump(liters: str, pct: str, label: str = "E10") -> dict[str, str]:
    return {"liters": liters, "pump_label": label, "ethanol_pct": pct, "ethanol_source": "label"}


async def _fill(c: AsyncClient, h: dict[str, str], vin: str, **f: Any) -> Response:
    payload: dict[str, Any] = {"vin": vin, "is_full_tank": True, "odometer_km": 10000, **f}
    r = await c.post(_url(vin), headers=h, json=payload)
    assert r.status_code == 201, r.text
    return r


async def _cap(c: AsyncClient, h: dict[str, str], vin: str, liters: str | None) -> None:
    r = await c.put(f"/api/vehicles/{vin}", headers=h, json={"fuel_tank_capacity_liters": liters})
    assert r.status_code == 200, r.text


async def _tanks(c: AsyncClient, h: dict[str, str], vin: str) -> dict[int, Decimal | None]:
    r = await c.get(_url(vin), headers=h, params={"limit": 100})
    assert r.status_code == 200, r.text
    listed = {row["id"]: _d(row["tank_ethanol_pct"]) for row in r.json()["records"]}
    for rid, val in listed.items():  # get and list agree
        g = await c.get(_url(vin, rid), headers=h)
        assert _d(g.json()["tank_ethanol_pct"]) == val, (rid, g.json()["tank_ethanol_pct"], val)
    return listed


D = Decimal


class TestChain:
    async def test_edit_delete_insert_out_of_order(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "50")
        f1 = (
            await _fill(client, h, vin, date="2026-01-01", components=[_pump("50", "10")])
        ).json()["id"]
        # partial, gauge 50 %: 25 L at 10 + 25 L at 70 -> 40
        f2 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-01-02",
                odometer_km=10100,
                is_full_tank=False,
                tank_level_before_pct="50",
                components=[_pump("25", "70", "E85")],
            )
        ).json()["id"]
        # full, 30 L of E0: remaining 20 at 40 -> (800 + 0) / 50 = 16
        f3 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-01-03",
                odometer_km=10200,
                components=[_pump("30", "0", "E0")],
            )
        ).json()["id"]
        assert await _tanks(client, h, vin) == {f1: D("10.00"), f2: D("40.00"), f3: D("16.00")}
        # Sensor says fill 1 was E20: f2 = (25*20 + 25*70)/50 = 45; f3 = 20*45/50 = 18
        r = await client.put(_url(vin, f1), headers=h, json={"components": [_pump("50", "20")]})
        assert r.status_code == 200, r.text
        assert await _tanks(client, h, vin) == {f1: D("20.00"), f2: D("45.00"), f3: D("18.00")}
        # Delete f2: f3 = (20*20 + 30*0)/50 = 8
        assert (await client.delete(_url(vin, f2), headers=h)).status_code == 204
        assert await _tanks(client, h, vin) == {f1: D("20.00"), f3: D("8.00")}
        # Insert, created last but dated between: full 10 L at 70 -> (40*20 + 700)/50 = 30;
        # f3 then = 20*30/50 = 12
        f4 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-01-02",
                odometer_km=10100,
                components=[_pump("10", "70", "E85")],
            )
        ).json()["id"]
        assert await _tanks(client, h, vin) == {f1: D("20.00"), f4: D("30.00"), f3: D("12.00")}
        # Move f1's date after f3: order f4, f3, f1. f4 is first with 40 L of unknown fuel
        # left -> NULL (C10 r5, no restart guess); f3 has 20 L left after a NULL -> NULL;
        # f1 = 50 L into 50 L, nothing left -> 20.
        r = await client.put(
            _url(vin, f1), headers=h, json={"date": "2026-01-04", "odometer_km": 10300}
        )
        assert r.status_code == 200, r.text
        assert await _tanks(client, h, vin) == {f4: None, f3: None, f1: D("20.00")}
        # Clear the capacity: every value null; set it again: values return.
        await _cap(client, h, vin, None)
        assert set((await _tanks(client, h, vin)).values()) == {None}
        await _cap(client, h, vin, "50")
        assert await _tanks(client, h, vin) == {f4: None, f3: None, f1: D("20.00")}

    async def test_same_date_ordered_by_time_then_odometer(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "40")
        base = (
            await _fill(
                client,
                h,
                vin,
                date="2026-02-01",
                odometer_km=9000,
                components=[_pump("40", "0", "E0")],
            )
        ).json()["id"]
        # Created in reverse: the 18:00 fill first, then the 08:00 one.
        late = (
            await _fill(
                client,
                h,
                vin,
                date="2026-02-02",
                filled_at="2026-02-02T18:00:00",
                odometer_km=9200,
                is_full_tank=False,
                tank_level_before_pct="50",
                components=[_pump("10", "100", "OTHER")],
            )
        ).json()["id"]
        early = (
            await _fill(
                client,
                h,
                vin,
                date="2026-02-02",
                filled_at="2026-02-02T08:00:00",
                odometer_km=9100,
                is_full_tank=False,
                tank_level_before_pct="75",
                components=[_pump("10", "50", "OTHER")],
            )
        ).json()["id"]
        # early: 30 L at 0 + 10 at 50 -> 12.5; late: 20 L at 12.5 + 10 at 100 -> 41.67
        t = await _tanks(client, h, vin)
        assert (t[base], t[early], t[late]) == (D("0.00"), D("12.50"), D("41.67"))
        # Same date, no times: odometer decides. Two more on 02-03, created odo-desc.
        b = (
            await _fill(
                client,
                h,
                vin,
                date="2026-02-03",
                odometer_km=9400,
                is_full_tank=False,
                tank_level_before_pct="50",
                components=[_pump("10", "0", "E0")],
            )
        ).json()["id"]
        a = (
            await _fill(
                client,
                h,
                vin,
                date="2026-02-03",
                odometer_km=9300,
                is_full_tank=False,
                tank_level_before_pct="50",
                components=[_pump("10", "100", "OTHER")],
            )
        ).json()["id"]
        # a first: 20 L at 41.6667 + 10 at 100 -> 61.11; b: 20 at 61.111 + 10 at 0 -> 40.74
        t = await _tanks(client, h, vin)
        assert (t[a], t[b]) == (D("61.11"), D("40.74"))

    async def test_null_triggers_and_restarts(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "60")
        f1 = (
            await _fill(client, h, vin, date="2026-03-01", components=[_pump("60", "10")])
        ).json()["id"]
        nogauge = (
            await _fill(
                client,
                h,
                vin,
                date="2026-03-02",
                odometer_km=10100,
                is_full_tank=False,
                components=[_pump("20", "70", "E85")],
            )
        ).json()["id"]
        f3 = (
            await _fill(
                client, h, vin, date="2026-03-03", odometer_km=10200, components=[_pump("30", "10")]
            )
        ).json()["id"]
        nopct = (
            await _fill(
                client,
                h,
                vin,
                date="2026-03-04",
                odometer_km=10300,
                components=[{"liters": "30", "pump_label": "E85"}],
            )
        ).json()["id"]
        f5 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-03-05",
                odometer_km=10400,
                components=[_pump("30", "50", "E85")],
            )
        ).json()["id"]
        missed = (
            await _fill(
                client,
                h,
                vin,
                date="2026-03-06",
                odometer_km=10500,
                liters="30",
                missed_fillup=True,
            )
        ).json()["id"]
        f7 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-03-07",
                odometer_km=10600,
                components=[_pump("60", "30", "E85")],
            )
        ).json()["id"]
        t = await _tanks(client, h, vin)
        # C10 r5: after a NULL the 30 L left in is unknown, so f3 and f5 stay NULL;
        # f7 (60 L into 60: nothing left) starts the chain again at its own 30.
        assert t == {
            f1: D("10.00"),
            nogauge: None,
            f3: None,
            nopct: None,
            f5: None,
            missed: None,
            f7: D("30.00"),
        }
        # Giving the no-gauge fill a gauge (50 %) after the fact recomputes it and f3:
        # 30 L at 10 + 20 at 70 -> 34; f3 full 30 L: 30 at 34 + 30 at 10 -> 22
        r = await client.put(_url(vin, nogauge), headers=h, json={"tank_level_before_pct": "50"})
        assert r.status_code == 200, r.text
        t = await _tanks(client, h, vin)
        assert (t[nogauge], t[f3]) == (D("34.00"), D("22.00"))

    @pytest.mark.own_vehicle(fuel_type="Plug-in Hybrid")
    async def test_kwh_and_propane_records_do_not_break_the_chain(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "40")
        f1 = (
            await _fill(client, h, vin, date="2026-04-01", components=[_pump("40", "20")])
        ).json()["id"]
        charge = await client.post(
            _url(vin),
            headers=h,
            json={
                "vin": vin,
                "date": "2026-04-02",
                "odometer_km": 10100,
                "is_full_tank": True,
                "kwh": "30.000",
                "cost": "5.00",
            },
        )
        assert charge.status_code == 201, charge.text
        f3 = (
            await _fill(
                client,
                h,
                vin,
                date="2026-04-03",
                odometer_km=10200,
                is_full_tank=False,
                tank_level_before_pct="50",
                components=[_pump("20", "80", "E85")],
            )
        ).json()["id"]
        t = await _tanks(client, h, vin)
        # 20 L at 20 + 20 at 80 -> 50, the charge in between is skipped and null
        assert t[f1] == D("20.00") and t[f3] == D("50.00")
        assert t[charge.json()["id"]] is None


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------

TYPED = {
    "target_pct": "40",
    "cap_l": "60",
    "current_l": "30",
    "current_pct": "10",
    "pump_a_pct": "85",
    "pump_b_pct": "10",
}


@pytest_asyncio.fixture
async def station(db_session: AsyncSession) -> AsyncIterator[Callable[..., Awaitable[int]]]:
    ids: list[int] = []

    async def _make(category: str = "Gas Station") -> int:
        e = AddressBookEntry(
            business_name=f"EV4 {uuid.uuid4().hex[:8]}", category=category, source="manual"
        )
        db_session.add(e)
        await db_session.commit()
        ids.append(e.id)
        return e.id

    yield _make
    await db_session.rollback()
    await db_session.execute(delete(AddressBookEntry).where(AddressBookEntry.id.in_(ids)))
    await db_session.commit()


async def _reading(
    c: AsyncClient, h: dict[str, str], st: int, label: str, pct: str, on: str
) -> int:
    r = await c.post(
        f"/api/address-book/{st}/ethanol-readings",
        headers=h,
        json={"pump_label": label, "read_on": on, "ethanol_pct": pct, "source": "tester"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


class TestEndpoint:
    async def test_permissions(
        self,
        client: AsyncClient,
        owned_vehicle: Vehicle,
        owner_headers: dict[str, str],
        reader_headers: dict[str, str],
        writer_headers: dict[str, str],
        unrelated_headers: dict[str, str],
        db_session: AsyncSession,
    ) -> None:
        vin = owned_vehicle.vin
        before = (
            await db_session.execute(
                select(func.count()).select_from(FuelRecord).where(FuelRecord.vin == vin)
            )
        ).scalar_one()
        for name, hh in (
            ("owner", owner_headers),
            ("reader", reader_headers),
            ("writer", writer_headers),
        ):
            r = await client.post(_plan(vin), headers=hh, json=TYPED)
            assert r.status_code == 200, (name, r.text)
            assert (_d(r.json()["pump_a_l"]), _d(r.json()["pump_b_l"])) == (D("24.000"), D("6.000"))
        r = await client.post(_plan(vin.lower()), headers=reader_headers, json=TYPED)
        assert r.status_code == 200, r.text
        r = await client.post(_plan(vin), headers=unrelated_headers, json=TYPED)
        assert r.status_code in (403, 404), r.text
        r = await client.post(_plan(vin), json=TYPED)
        assert r.status_code == 401, r.text
        # The reader can plan but cannot write a fill.
        w = await client.post(
            _url(vin),
            headers=reader_headers,
            json={
                "vin": vin,
                "date": "2026-06-01",
                "odometer_km": 1,
                "is_full_tank": True,
                "components": [_pump("10", "10")],
            },
        )
        assert w.status_code == 403, w.text
        # The reader's plan reads the owner's tank history (read access is enough).
        after = (
            await db_session.execute(
                select(func.count()).select_from(FuelRecord).where(FuelRecord.vin == vin)
            )
        ).scalar_one()
        assert after == before
        # A nonexistent vehicle: same status family as other fuel routes.
        r = await client.post(_plan("ZZZZZZZZZZZZZZZZZ"), headers=owner_headers, json=TYPED)
        assert r.status_code in (403, 404), r.text

    async def test_newest_reading_per_label(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        station: Callable[..., Awaitable[int]],
        db_session: AsyncSession,
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        s1, s2 = await station(), await station()
        await _reading(client, h, s1, "E85", "80", "2026-05-01")
        tie_a = await _reading(client, h, s1, "E85", "70", "2026-06-01")
        tie_b = await _reading(client, h, s1, "E85", "72", "2026-06-01")  # same day, later id
        await _reading(client, h, s1, "E10", "9", "2026-03-01")
        e10_new = await _reading(client, h, s1, "E10", "10", "2026-04-01")
        await _reading(client, h, s1, "E15", "99", "2026-12-01")  # other label, newest
        await _reading(client, h, s2, "E85", "51", "2026-12-15")  # other station, newest
        body = {k: v for k, v in TYPED.items() if k not in ("pump_a_pct", "pump_b_pct")}
        body |= {"station_id": s1, "pump_a_label": "E85", "pump_b_label": "e10"}
        r = await client.post(_plan(vin), headers=h, json=body)
        assert r.status_code == 200, r.text
        used = r.json()["inputs_used"]
        assert used["pump_a_pct"]["reading_id"] == tie_b and _d(used["pump_a_pct"]["value"]) == D(
            "72.00"
        )
        assert used["pump_a_pct"]["read_on"] == "2026-06-01"
        assert used["pump_b_pct"]["reading_id"] == e10_new and _d(used["pump_b_pct"]["value"]) == D(
            "10.00"
        )
        # A = (60*40 - 30*10 - 30*10)/(72-10) = 1800/62 = 29.0322.. -> 29.032; B = 0.968
        assert (_d(r.json()["pump_a_l"]), _d(r.json()["pump_b_l"])) == (D("29.032"), D("0.968"))
        # Deleting the newest E85 falls back to the same-day earlier one.
        d = await client.delete(f"/api/address-book/{s1}/ethanol-readings/{tie_b}", headers=h)
        assert d.status_code in (200, 204), d.text
        r = await client.post(_plan(vin), headers=h, json=body)
        assert r.json()["inputs_used"]["pump_a_pct"]["reading_id"] == tie_a
        # The plan still writes nothing in either table.
        n = (
            await db_session.execute(
                select(func.count())
                .select_from(StationEthanolReading)
                .where(StationEthanolReading.address_book_id == s1)
            )
        ).scalar_one()
        assert n == 5

    async def test_units_gauge_and_vehicle_capacity(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "45.43")  # 12.00 US gal is 45.42 L; any 2 dp value
        await _fill(client, h, vin, date="2026-05-01", components=[_pump("45.43", "10")])
        body = {
            "target_pct": "30",
            "current_level_pct": "33.33",
            "pump_a_pct": "85",
            "pump_b_pct": "10",
        }
        r = await client.post(_plan(vin), headers=h, json=body)
        assert r.status_code == 200, r.text
        j = r.json()
        # current = 0.3333 * 45.43 = 15.141819 -> 15.142 L; fill = 30.288
        assert _d(j["inputs_used"]["current_l"]["value"]) == D("15.142")
        assert j["inputs_used"]["current_l"]["source"] == "gauge"
        assert _d(j["fill_l"]) == D("30.288")
        # A = (45.43*30 - 15.142*10 - 30.288*10)/75 = (1362.9 - 454.3)/75 = 12.11466.. -> 12.115
        assert (_d(j["pump_a_l"]), _d(j["pump_b_l"])) == (D("12.115"), D("18.173"))
        assert _d(j["result_pct"]) == D("30.00") and j["reachable"] is True
        # every litre string carries 3 dp, every percent 2 dp
        assert all(len(str(j[k]).split(".")[1]) == 3 for k in ("fill_l", "pump_a_l", "pump_b_l"))
        assert len(str(j["result_pct"]).split(".")[1]) == 2

    @pytest.mark.parametrize(
        ("label", "body", "needle"),
        [
            ("empty body", {}, None),
            ("target 3 dp", {**TYPED, "target_pct": "40.001"}, None),
            ("current_l 4 dp", {**TYPED, "current_l": "30.0001"}, None),
            ("cap over 2000", {**TYPED, "cap_l": "2000.001"}, None),
            ("station not int", {**TYPED, "station_id": "abc"}, None),
            ("pump label lower unknown", {**TYPED, "pump_b_label": "e20"}, None),
            (
                "gauge without any capacity",
                {k: v for k, v in TYPED.items() if k not in ("cap_l", "current_l")}
                | {"current_level_pct": "50"},
                "cap_l",
            ),
            (
                "everything missing but target",
                {"target_pct": "40"},
                "cap_l, current_level_pct or current_l, current_pct, pump_a_pct, pump_b_pct",
            ),
        ],
    )
    async def test_422s(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        label: str,
        body: dict[str, Any],
        needle: str | None,
    ) -> None:
        r = await client.post(_plan(own_vehicle.vin), headers=auth_headers, json=body)
        assert r.status_code == 422, (label, r.status_code, r.text)
        if needle is not None:
            assert needle in str(r.json()["detail"]), (label, r.text)

    async def test_typed_cap_without_vehicle_capacity_cannot_default_tank_pct(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """Probe: history exists, cap typed, vehicle has no capacity -> current_pct missing."""
        h, vin = auth_headers, own_vehicle.vin
        await _fill(client, h, vin, date="2026-05-01", components=[_pump("40", "10")])
        body = {k: v for k, v in TYPED.items() if k != "current_pct"}
        r = await client.post(_plan(vin), headers=h, json=body)
        print("EV4-TYPEDCAP", r.status_code, r.text)
        assert r.status_code == 422 and "current_pct" in r.json()["detail"]

    async def test_newest_fill_null_blocks_default_even_if_older_known(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        h, vin = auth_headers, own_vehicle.vin
        await _cap(client, h, vin, "60")
        await _fill(client, h, vin, date="2026-05-01", components=[_pump("60", "10")])
        await _fill(
            client, h, vin, date="2026-05-02", odometer_km=10100, liters="30", missed_fillup=True
        )
        body = {k: v for k, v in TYPED.items() if k != "current_pct"}
        r = await client.post(_plan(vin), headers=h, json=body)
        assert r.status_code == 422 and "current_pct" in r.json()["detail"], r.text
        # typing the flex-fuel sensor value works
        r = await client.post(_plan(vin), headers=h, json={**body, "current_pct": "27"})
        assert r.status_code == 200, r.text
        assert r.json()["inputs_used"]["current_pct"]["source"] == "request"
