"""Evaluator r2 adversarial tests for fuel blending (build r1).

Each test names the contract ID it attacks. A failing test here is a finding in
.planning/fuel-blending/eval-r2.md; the generator may adopt the file as is.
"""

import csv
import io
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AddressBookEntry
from app.models.fuel_component import FuelRecordComponent
from app.models.vehicle import Vehicle
from app.schemas._money import MONEY_MAX

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

E85 = {
    "liters": "30.000",
    "price_per_unit": "0.7900",
    "pump_label": "E85",
    "ethanol_pct": "70",
    "ethanol_source": "tester",
}
E10 = {
    "liters": "20.000",
    "price_per_unit": "0.9500",
    "pump_label": "E10",
    "ethanol_pct": "10",
    "ethanol_source": "label",
}


def _d(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def _url(vin: str, record_id: int | None = None) -> str:
    base = f"/api/vehicles/{vin}/fuel"
    return base if record_id is None else f"{base}/{record_id}"


async def _create(
    client: AsyncClient, headers: dict[str, str], vin: str, **fields: Any
) -> Response:
    payload: dict[str, Any] = {
        "vin": vin,
        "date": "2026-06-01",
        "odometer_km": 10000,
        "is_full_tank": True,
        **fields,
    }
    return await client.post(_url(vin), headers=headers, json=payload)


async def _rows(db: AsyncSession, record_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(FuelRecordComponent)
        .where(FuelRecordComponent.fuel_record_id == record_id)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def make_vehicle(
    db_session: AsyncSession, test_user: dict[str, Any]
) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    vins: list[str] = []

    async def _make() -> str:
        vin = "EVL" + uuid.uuid4().hex[:14].upper()
        db_session.add(Vehicle(vin=vin, user_id=test_user["id"], nickname=vin, vehicle_type="Car"))
        await db_session.commit()
        vins.append(vin)
        return vin

    yield _make
    await db_session.rollback()
    for vin in vins:
        stored = await db_session.get(Vehicle, vin)
        if stored is not None:
            await db_session.delete(stored)
    await db_session.commit()


# --------------------------------------------------------------------------- C01/C21 bounds


async def test_c01_component_costs_summing_past_money_max_are_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """Two components at MONEY_MAX each: the computed parent cost passes MONEY_MAX and the
    NUMERIC(12,2) column. A typed parent cost that large is a 422; the computed one must
    be too (a 500 on PG, or a stored out-of-bounds cost on SQLite, is a bug)."""
    big = {"liters": "10.000", "cost": str(MONEY_MAX)}
    r = await _create(client, auth_headers, own_vehicle.vin, components=[big, big])
    assert r.status_code == 422, r.text


async def test_c01_component_litres_summing_past_the_parent_cap_are_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """A typed parent `liters` is capped at 9999.999; the sum of components must not
    bypass that cap (the JSON import re-checks the parent against FuelRecordCreate, so
    such a row cannot round-trip, C13)."""
    part = {"liters": "6000.000"}
    r = await _create(client, auth_headers, own_vehicle.vin, components=[part, part], cost="10.00")
    assert r.status_code == 422, r.text


async def test_c13_whatever_create_accepts_round_trips(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[[], Awaitable[str]]
) -> None:
    """If the API stores a 12,000 L blend, its own JSON export must import back (C13)."""
    source = await make_vehicle()
    part = {"liters": "6000.000"}
    r = await _create(client, auth_headers, source, components=[part, part], cost="10.00")
    if r.status_code == 422:
        return  # rejected at the door: consistent
    assert r.status_code == 201, r.text
    exported = (
        await client.get(f"/api/export/vehicles/{source}/json", headers=auth_headers)
    ).json()
    target = await make_vehicle()
    r = await client.post(
        f"/api/import/vehicles/{target}/json",
        headers=auth_headers,
        files={"file": ("v.json", json.dumps(exported).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_records"]["success_count"] == 1, r.json()


async def test_c01_ethanol_pct_with_three_places_is_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    r = await _create(
        client,
        auth_headers,
        own_vehicle.vin,
        components=[{**E85, "ethanol_pct": "70.005"}],
    )
    assert r.status_code == 422, r.text


async def test_c01_components_alone_need_no_parent_liters(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """The fuel-amount rule must see the summed litres, and an explicit null parent
    liters is overwritten, not a 422."""
    r = await _create(client, auth_headers, own_vehicle.vin, liters=None, components=[E85, E10])
    assert r.status_code == 201, r.text
    assert _d(r.json()["liters"]) == Decimal("50.000")


# --------------------------------------------------------------------------- C02


async def test_c02_priced_blend_forces_per_volume_basis(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    r = await _create(
        client,
        auth_headers,
        own_vehicle.vin,
        components=[E85, E10],
        price_basis="per_tank",
        price_per_unit="99.0000",
        cost="1.00",
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["price_basis"] == "per_volume"
    assert _d(body["price_per_unit"]) == Decimal("0.8540")
    assert _d(body["cost"]) == Decimal("42.70")


async def test_c02_cost_and_price_components_mix_as_priced(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """One component priced by unit price, one by cost only: both priced, no 422."""
    r = await _create(
        client,
        auth_headers,
        own_vehicle.vin,
        components=[E85, {"liters": "20.000", "cost": "19.01"}],
    )
    assert r.status_code == 201, r.text
    # 23.70 + 19.01 = 42.71; 42.71 / 50 = 0.8542
    assert _d(r.json()["cost"]) == Decimal("42.71")
    assert _d(r.json()["price_per_unit"]) == Decimal("0.8542")


async def test_c02_uniform_label_sets_grade_mixed_clears_it(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    r = await _create(
        client,
        auth_headers,
        own_vehicle.vin,
        fuel_grade="E5",
        components=[E10, {**E10, "liters": "5.000"}],
    )
    assert r.status_code == 201, r.text
    assert r.json()["fuel_grade"] == "E10"
    r = await client.put(
        _url(own_vehicle.vin, r.json()["id"]),
        headers=auth_headers,
        json={"components": [E85, E10]},
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] is None


# --------------------------------------------------------------------------- C17 edits


async def test_c17_replace_with_rebate_over_new_gross_is_422_and_atomic(
    client: AsyncClient,
    auth_headers: dict[str, str],
    own_vehicle: Vehicle,
    db_session: AsyncSession,
) -> None:
    vin = own_vehicle.vin
    r = await _create(client, auth_headers, vin, components=[E85, E10], rebate="5.00")
    assert r.status_code == 201, r.text
    record = r.json()
    small = {**E10, "liters": "1.000"}  # gross 0.95 < rebate 5.00
    r = await client.put(
        _url(vin, record["id"]), headers=auth_headers, json={"components": [small]}
    )
    assert r.status_code == 422, r.text
    got = (await client.get(_url(vin, record["id"]), headers=auth_headers)).json()
    assert got["components"] == record["components"]
    assert _d(got["cost"]) == Decimal("37.70")
    assert await _rows(db_session, record["id"]) == 2


async def test_c17_unpriced_blend_rebate_edit_keeps_the_typed_cost(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    vin = own_vehicle.vin
    bare = [{"liters": "30.000", "pump_label": "E85"}, {"liters": "20.000", "pump_label": "E10"}]
    r = await _create(client, auth_headers, vin, components=bare, cost="40.00")
    assert r.status_code == 201, r.text
    record = r.json()
    r = await client.put(_url(vin, record["id"]), headers=auth_headers, json={"rebate": "1.00"})
    assert r.status_code == 200, r.text
    assert _d(r.json()["cost"]) == Decimal("40.00")
    assert _d(r.json()["liters"]) == Decimal("50.000")


async def test_c17_switching_a_blend_to_kwh_or_propane_is_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    vin = own_vehicle.vin
    r = await _create(client, auth_headers, vin, components=[E85, E10])
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"kwh": "5.000"})
    assert r.status_code == 422, r.text
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"propane_liters": "5.000"})
    assert r.status_code == 422, r.text


async def test_c17_replace_keeps_the_sent_order(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    vin = own_vehicle.vin
    r = await _create(client, auth_headers, vin, components=[E85, E10])
    rid = r.json()["id"]
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"components": [E10, E85]})
    assert r.status_code == 200, r.text
    assert [c["pump_label"] for c in r.json()["components"]] == ["E10", "E85"]
    assert [c["position"] for c in r.json()["components"]] == [0, 1]


async def test_c04_single_fuel_edit_keeps_grade_and_totals(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """A single-fuel fill's fuel_grade, liters and cost are untouched by an edit (no blend
    recompute leaks into the ordinary path)."""
    vin = own_vehicle.vin
    r = await _create(
        client,
        auth_headers,
        vin,
        liters="40.000",
        cost="60.00",
        price_per_unit="1.5000",
        fuel_type_used="gasoline",
        fuel_grade="E10",
    )
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"rebate": "2.00"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fuel_grade"] == "E10"
    assert _d(body["liters"]) == Decimal("40.000")
    assert body["components"] == []
    assert body["blend_ethanol_pct"] is None


# --------------------------------------------------------------------------- C22


async def test_c22_reader_cannot_delete_a_blend_or_strip_its_components(
    client: AsyncClient,
    owned_vehicle: Vehicle,
    owner_headers: dict[str, str],
    reader_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    vin = owned_vehicle.vin
    r = await _create(client, owner_headers, vin, components=[E85, E10])
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    try:
        r = await client.put(_url(vin, rid), headers=reader_headers, json={"components": []})
        assert r.status_code == 403, r.text
        r = await client.put(_url(vin, rid), headers=reader_headers, json={"rebate": "1.00"})
        assert r.status_code == 403, r.text
        r = await client.delete(_url(vin, rid), headers=reader_headers)
        assert r.status_code == 403, r.text
        assert await _rows(db_session, rid) == 2
        listed = await client.get(_url(vin), headers=reader_headers)
        assert listed.status_code == 200
        mine = [x for x in listed.json()["records"] if x["id"] == rid]
        assert len(mine[0]["components"]) == 2
    finally:
        await client.delete(_url(vin, rid), headers=owner_headers)


async def test_c22_reader_can_export_components_but_not_import(
    client: AsyncClient,
    owned_vehicle: Vehicle,
    owner_headers: dict[str, str],
    reader_headers: dict[str, str],
) -> None:
    vin = owned_vehicle.vin
    r = await _create(client, owner_headers, vin, components=[E85, E10])
    rid = r.json()["id"]
    try:
        exported = await client.get(f"/api/export/vehicles/{vin}/json", headers=reader_headers)
        assert exported.status_code == 200, exported.text
        rows = [x for x in exported.json()["fuel_records"] if len(x["components"]) == 2]
        assert rows
        r = await client.post(
            f"/api/import/vehicles/{vin}/json",
            headers=reader_headers,
            files={"file": ("v.json", json.dumps(exported.json()).encode(), "application/json")},
            data={"skip_duplicates": "false"},
        )
        assert r.status_code in (403, 404), r.text
    finally:
        await client.delete(_url(vin, rid), headers=owner_headers)


# --------------------------------------------------------------------------- C13


async def test_c13_csv_row_carries_totals_and_blend_pct(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[[], Awaitable[str]]
) -> None:
    vin = await make_vehicle()
    r = await _create(client, auth_headers, vin, components=[E85, E10], rebate="2.50")
    assert r.status_code == 201, r.text
    r = await client.get(f"/api/export/vehicles/{vin}/fuel/csv?units=metric", headers=auth_headers)
    assert r.status_code == 200, r.text
    (row,) = list(csv.DictReader(io.StringIO(r.text)))
    assert row["units_version"] == "10"
    assert row["Volume (L)"] == "50.000"
    assert row["Total Cost"] == "40.20"
    assert row["Rebate"] == "2.50"
    assert row["Blend Ethanol (%)"] == "46.00"
    assert row["Tank Level Before (%)"] == ""


async def test_c13_reimport_into_the_same_vehicle_duplicates_no_components(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
    db_session: AsyncSession,
) -> None:
    vin = await make_vehicle()
    r = await _create(client, auth_headers, vin, components=[E85, E10], rebate="2.50")
    rid = r.json()["id"]
    exported = (await client.get(f"/api/export/vehicles/{vin}/json", headers=auth_headers)).json()
    r = await client.post(
        f"/api/import/vehicles/{vin}/json",
        headers=auth_headers,
        files={"file": ("v.json", json.dumps(exported).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_records"]["skipped_count"] == 1, r.json()
    total = await db_session.execute(select(func.count()).select_from(FuelRecordComponent))
    assert await _rows(db_session, rid) == 2
    assert total.scalar_one() >= 2


async def test_c13_unpriced_blend_with_rebate_round_trips(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[[], Awaitable[str]]
) -> None:
    source = await make_vehicle()
    bare = [
        {
            "liters": "30.000",
            "pump_label": "E85",
            "ethanol_pct": "65.5",
            "ethanol_source": "tester",
        },
        {"liters": "20.125", "pump_label": "E0", "ethanol_pct": "0", "ethanol_source": "label"},
    ]
    r = await _create(client, auth_headers, source, components=bare, cost="45.67", rebate="1.23")
    assert r.status_code == 201, r.text
    original = r.json()
    exported = (
        await client.get(f"/api/export/vehicles/{source}/json", headers=auth_headers)
    ).json()
    target = await make_vehicle()
    r = await client.post(
        f"/api/import/vehicles/{target}/json",
        headers=auth_headers,
        files={"file": ("v.json", json.dumps(exported).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_records"]["success_count"] == 1, r.json()
    (copy,) = (await client.get(_url(target), headers=auth_headers)).json()["records"]
    for field in ("liters", "cost", "rebate", "price_per_unit", "blend_ethanol_pct"):
        assert _d(copy[field]) == _d(original[field]), field
    assert copy["price_basis"] == original["price_basis"]
    assert copy["fuel_grade"] == original["fuel_grade"]
    assert [c["pump_label"] for c in copy["components"]] == ["E85", "E0"]
    assert _d(copy["components"][1]["liters"]) == Decimal("20.125")


async def test_c13_precise_component_values_survive_json_floats(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[[], Awaitable[str]]
) -> None:
    """Values that are not exact binary fractions (x.xx1, 0.1234) through float JSON."""
    source = await make_vehicle()
    comps = [
        {
            "liters": "33.333",
            "price_per_unit": "1.2345",
            "ethanol_pct": "51.01",
            "ethanol_source": "tester",
        },
        {"liters": "0.001", "cost": "0.01", "ethanol_pct": "99.99", "ethanol_source": "assumed"},
    ]
    r = await _create(client, auth_headers, source, components=comps)
    assert r.status_code == 201, r.text
    original = r.json()
    exported = (
        await client.get(f"/api/export/vehicles/{source}/json", headers=auth_headers)
    ).json()
    target = await make_vehicle()
    r = await client.post(
        f"/api/import/vehicles/{target}/json",
        headers=auth_headers,
        files={"file": ("v.json", json.dumps(exported).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_records"]["success_count"] == 1, r.json()
    (copy,) = (await client.get(_url(target), headers=auth_headers)).json()["records"]
    for field in ("liters", "cost", "price_per_unit", "blend_ethanol_pct"):
        assert _d(copy[field]) == _d(original[field]), field
    for a, b in zip(original["components"], copy["components"], strict=True):
        for field in ("liters", "price_per_unit", "cost", "ethanol_pct"):
            assert _d(a[field]) == _d(b[field]), field


# --------------------------------------------------------------------------- C11


@pytest_asyncio.fixture
async def station(db_session: AsyncSession) -> AsyncIterator[int]:
    entry = AddressBookEntry(
        business_name=f"Eval pump {uuid.uuid4().hex[:8]}", category="Gas Station", source="manual"
    )
    db_session.add(entry)
    await db_session.commit()
    entry_id = entry.id
    yield entry_id
    await db_session.rollback()
    await db_session.execute(delete(AddressBookEntry).where(AddressBookEntry.id == entry_id))
    await db_session.commit()


async def test_c11_bad_pump_label_filter_is_422(
    client: AsyncClient, auth_headers: dict[str, str], station: int
) -> None:
    r = await client.get(
        f"/api/address-book/{station}/ethanol-readings?pump_label=E99", headers=auth_headers
    )
    assert r.status_code == 422, r.text


async def test_c11_any_signed_in_user_shares_the_station_log(
    client: AsyncClient,
    owner_headers: dict[str, str],
    unrelated_headers: dict[str, str],
    station: int,
) -> None:
    """Household-global like the address book: another user sees and may delete it."""
    body = {"pump_label": "e85", "read_on": "2026-06-01", "ethanol_pct": "72.5", "source": "TESTER"}
    r = await client.post(
        f"/api/address-book/{station}/ethanol-readings", headers=owner_headers, json=body
    )
    assert r.status_code == 201, r.text
    assert r.json()["pump_label"] == "E85" and r.json()["source"] == "tester"
    rid = r.json()["id"]
    r = await client.get(f"/api/address-book/{station}/ethanol-readings", headers=unrelated_headers)
    assert r.status_code == 200 and r.json()["total"] == 1
    r = await client.delete(
        f"/api/address-book/{station}/ethanol-readings/{rid}", headers=unrelated_headers
    )
    assert r.status_code == 204, r.text


async def test_c11_pct_bounds_and_places(
    client: AsyncClient, auth_headers: dict[str, str], station: int
) -> None:
    url = f"/api/address-book/{station}/ethanol-readings"
    base = {"pump_label": "E85", "read_on": "2026-06-01", "source": "tester"}
    for bad in ("-0.01", "100.01", "50.005"):
        r = await client.post(url, headers=auth_headers, json={**base, "ethanol_pct": bad})
        assert r.status_code == 422, f"{bad}: {r.text}"
    for ok in ("0", "100"):
        r = await client.post(url, headers=auth_headers, json={**base, "ethanol_pct": ok})
        assert r.status_code == 201, f"{ok}: {r.text}"
