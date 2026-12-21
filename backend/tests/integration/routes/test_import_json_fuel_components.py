"""Vehicle JSON v11: a blended fill-up's components round-trip (C13).

The export nests `components` in each fuel row; the import rebuilds them and
recomputes the parent through the same totals code the API uses (C02), so the
parent lands with the values it was exported with. A v10 file (no components)
imports as before.
"""

import csv
import io
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Vehicle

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

#: Parent fields compared field by field after the round trip.
_PARENT_FIELDS = (
    "date",
    "odometer_km",
    "liters",
    "cost",
    "rebate",
    "price_per_unit",
    "price_basis",
    "fuel_grade",
    "is_full_tank",
    "tank_level_before_pct",
    "tank_ethanol_confirmed_pct",
    "blend_ethanol_pct",
    "notes",
)
_COMPONENT_FIELDS = (
    "position",
    "liters",
    "price_per_unit",
    "cost",
    "pump_label",
    "ethanol_pct",
    "ethanol_source",
)


@pytest_asyncio.fixture
async def make_vehicle(
    db_session: AsyncSession, test_user: dict[str, Any]
) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    vins: list[str] = []

    async def _make() -> str:
        vin = "MIX" + uuid.uuid4().hex[:14].upper()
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


def _same(a: Any, b: Any) -> bool:
    """Equal values; numbers by value, since a freshly imported row can read 1300.0
    for a stored 1300.00 from the same session."""
    if isinstance(a, str) and isinstance(b, str):
        try:
            return Decimal(a) == Decimal(b)
        except InvalidOperation:
            return a == b
    return a == b


async def _export(client: AsyncClient, headers: dict[str, str], vin: str) -> dict[str, Any]:
    r = await client.get(f"/api/export/vehicles/{vin}/json", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _import(
    client: AsyncClient, headers: dict[str, str], vin: str, payload: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(
        f"/api/import/vehicles/{vin}/json",
        headers=headers,
        files={"file": ("vehicle.json", json.dumps(payload).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    return r.json()


async def _fills(client: AsyncClient, headers: dict[str, str], vin: str) -> list[dict[str, Any]]:
    r = await client.get(f"/api/vehicles/{vin}/fuel", headers=headers)
    assert r.status_code == 200, r.text
    return sorted(r.json()["records"], key=lambda x: x["date"])


async def test_v11_round_trip_keeps_parent_and_components(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    source = await make_vehicle()
    r = await client.put(
        f"/api/vehicles/{source}", headers=auth_headers, json={"fuel_tank_capacity_liters": "60"}
    )
    assert r.status_code == 200, r.text
    for payload in (
        {"date": "2026-06-01", "odometer_km": 1000, "components": [E85, E10], "rebate": "2.50"},
        {
            "date": "2026-06-05",
            "odometer_km": 1300,
            "is_full_tank": False,
            "tank_level_before_pct": "40",
            "tank_ethanol_confirmed_pct": "41.5",
            "components": [{**E85, "liters": "12.000"}],
        },
        {"date": "2026-06-09", "odometer_km": 1600, "liters": "35.000", "cost": "40.00"},
    ):
        r = await client.post(
            f"/api/vehicles/{source}/fuel",
            headers=auth_headers,
            json={"vin": source, "is_full_tank": True, **payload},
        )
        assert r.status_code == 201, r.text

    exported = await _export(client, auth_headers, source)
    assert exported["export_version"] == "11"
    assert exported["vehicle"]["fuel_tank_capacity_liters"] == 60.0
    rows = sorted(exported["fuel_records"], key=lambda x: x["date"])
    assert [len(x["components"]) for x in rows] == [2, 1, 0]
    assert rows[0]["components"][0] == {
        "position": 0,
        "liters": 30.0,
        "price_per_unit": 0.79,
        "cost": None,
        "pump_label": "E85",
        "ethanol_pct": 70.0,
        "ethanol_source": "tester",
    }
    assert rows[1]["tank_level_before_pct"] == 40.0
    assert rows[1]["tank_ethanol_confirmed_pct"] == 41.5
    assert rows[0]["tank_ethanol_confirmed_pct"] is None

    target = await make_vehicle()
    result = await _import(client, auth_headers, target, exported)
    assert result["fuel_records"]["success_count"] == 3, result

    before = await _fills(client, auth_headers, source)
    after = await _fills(client, auth_headers, target)
    assert len(after) == 3
    for old, new in zip(before, after, strict=True):
        for field in _PARENT_FIELDS:
            assert _same(new[field], old[field]), f"{old['date']}.{field}"
        assert len(new["components"]) == len(old["components"])
        for old_c, new_c in zip(old["components"], new["components"], strict=True):
            for field in _COMPONENT_FIELDS:
                assert _same(new_c[field], old_c[field]), f"{old['date']}.components.{field}"

    # A second import of the same file is all duplicates.
    again = await _import(client, auth_headers, target, exported)
    assert again["fuel_records"]["skipped_count"] == 3, again


async def test_v11_import_recomputes_the_totals(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    """A hand-edited parent total is overwritten by the components, as on the API."""
    target = await make_vehicle()
    payload = {
        "export_version": "11",
        "units": "metric",
        "fuel_records": [
            {
                "date": "2026-06-01",
                "odometer_km": "1000.00",
                "liters": "99.000",
                "cost": "1.00",
                "rebate": "2.50",
                "is_full_tank": True,
                "components": [{**E10, "position": 1}, {**E85, "position": 0}],
            }
        ],
    }
    result = await _import(client, auth_headers, target, payload)
    assert result["fuel_records"]["success_count"] == 1, result
    (fill,) = await _fills(client, auth_headers, target)
    assert fill["liters"] == "50.000"
    assert fill["cost"] == "40.20"
    assert fill["price_per_unit"] == "0.8540"
    assert fill["blend_ethanol_pct"] == "46.00"
    # Stored in the file's position order.
    assert [c["pump_label"] for c in fill["components"]] == ["E85", "E10"]


@pytest.mark.parametrize(
    "bad",
    [
        [{"liters": "0"}],
        [{"liters": "5", "ethanol_pct": "120", "ethanol_source": "tester"}],
        [{"liters": "5", "pump_label": "E50"}],
        [{**E85}, {"liters": "5"}],
        "not a list",
        # Computed totals past the typed parent's bounds (C02 r2).
        [{"liters": "6000.000"}, {"liters": "6000.000"}],
        [{"liters": "10", "cost": "9999999999.99"}, {"liters": "10", "cost": "9999999999.99"}],
        [{"liters": "0.001", "cost": "1000000000.00"}],
    ],
)
async def test_v11_bad_components_fail_the_row(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
    bad: Any,
) -> None:
    target = await make_vehicle()
    payload = {
        "export_version": "11",
        "units": "metric",
        "fuel_records": [
            {
                "date": "2026-06-01",
                "odometer_km": "1000.00",
                "liters": "5.000",
                "is_full_tank": True,
                "components": bad,
            }
        ],
    }
    result = await _import(client, auth_headers, target, payload)
    assert result["fuel_records"]["error_count"] == 1, result
    assert await _fills(client, auth_headers, target) == []


async def test_a_v10_file_imports_as_before(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    target = await make_vehicle()
    payload = {
        "export_version": "10",
        "units": "metric",
        "fuel_records": [
            {
                "date": "2026-06-01",
                "odometer_km": "1000.00",
                "liters": "41.250",
                "cost": "45.10",
                "price_per_unit": "1.0933",
                "price_basis": "per_volume",
                "is_full_tank": True,
            }
        ],
    }
    result = await _import(client, auth_headers, target, payload)
    assert result["fuel_records"]["success_count"] == 1, result
    (fill,) = await _fills(client, auth_headers, target)
    assert fill["liters"] == "41.250"
    assert fill["cost"] == "45.10"
    assert fill["price_per_unit"] == "1.0933"
    assert fill["components"] == []
    assert fill["blend_ethanol_pct"] is None
    assert fill["tank_level_before_pct"] is None
    assert fill["tank_ethanol_confirmed_pct"] is None


async def test_v11_sensor_reading_on_a_kwh_row_is_a_row_error(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    """C10 r5: the import refuses what the API refuses (a sensor % on a charge)."""
    target = await make_vehicle()
    payload = {
        "export_version": "11",
        "units": "metric",
        "fuel_records": [
            {
                "date": "2026-06-01",
                "odometer_km": "1000.00",
                "kwh": "30.000",
                "cost": "5.00",
                "is_full_tank": True,
                "tank_ethanol_confirmed_pct": "20",
            },
            {
                "date": "2026-06-02",
                "odometer_km": "1100.00",
                "liters": "30.000",
                "is_full_tank": True,
                "tank_ethanol_confirmed_pct": "120",
            },
            {
                "date": "2026-06-03",
                "odometer_km": "1200.00",
                "missed_fillup": True,
                "is_full_tank": True,
                "tank_ethanol_confirmed_pct": "35.25",
            },
        ],
    }
    result = await _import(client, auth_headers, target, payload)
    assert result["fuel_records"]["success_count"] == 1, result
    (fill,) = await _fills(client, auth_headers, target)
    assert fill["missed_fillup"] is True
    assert Decimal(fill["tank_ethanol_confirmed_pct"]) == Decimal("35.25")
    assert Decimal(fill["tank_ethanol_pct"]) == Decimal("35.25")


async def test_csv_round_trip_keeps_the_sensor_reading(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    """C13 r5: `Tank Ethanol Confirmed (%)` goes out in the v10 fuel CSV and imports back."""
    source = await make_vehicle()
    for payload in (
        {"date": "2026-06-01", "odometer_km": 1000, "liters": "30.000", "cost": "30.00"},
        {
            "date": "2026-06-05",
            "odometer_km": 1300,
            "components": [E85],
            "tank_ethanol_confirmed_pct": "62.75",
        },
    ):
        r = await client.post(
            f"/api/vehicles/{source}/fuel",
            headers=auth_headers,
            json={"vin": source, "is_full_tank": True, **payload},
        )
        assert r.status_code == 201, r.text
    r = await client.get(
        f"/api/export/vehicles/{source}/fuel/csv?units=metric", headers=auth_headers
    )
    assert r.status_code == 200, r.text
    rows = sorted(csv.DictReader(io.StringIO(r.text)), key=lambda x: x["Date"])
    assert [row["Tank Ethanol Confirmed (%)"] for row in rows] == ["", "62.75"]
    assert rows[0]["units_version"] == "10"

    target = await make_vehicle()
    r = await client.post(
        f"/api/import/vehicles/{target}/fuel/csv",
        headers=auth_headers,
        files={"file": ("fuel.csv", r.text.encode(), "text/csv")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    fills = await _fills(client, auth_headers, target)
    assert [f["tank_ethanol_confirmed_pct"] for f in fills] == [None, "62.75"]


#: Sensor values on both sides of the API's two-decimal-place rule (F14).
_PRECISION_CASES = ["12.345", "0.001", "99.999", "12.340", "12.3", "1e1", "99.99", "0"]


async def _api_accepts(client: AsyncClient, headers: dict[str, str], vin: str, value: str) -> bool:
    r = await client.post(
        f"/api/vehicles/{vin}/fuel",
        headers=headers,
        json={
            "vin": vin,
            "date": "2026-06-01",
            "odometer_km": 1000,
            "liters": "30.000",
            "is_full_tank": True,
            "tank_ethanol_confirmed_pct": value,
        },
    )
    assert r.status_code in (201, 422), r.text
    return r.status_code == 201


@pytest.mark.parametrize("value", _PRECISION_CASES)
async def test_json_import_refuses_a_sensor_value_the_api_refuses_for_precision(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
    value: str,
) -> None:
    """F14: a JSON sensor % past two decimal places is a row error, never rounded."""
    api_ok = await _api_accepts(client, auth_headers, await make_vehicle(), value)
    target = await make_vehicle()
    payload = {
        "export_version": "11",
        "units": "metric",
        "fuel_records": [
            {
                "date": "2026-06-01",
                "odometer_km": "1000.00",
                "liters": "30.000",
                "is_full_tank": True,
                "tank_ethanol_confirmed_pct": value,
            }
        ],
    }
    result = await _import(client, auth_headers, target, payload)
    fills = await _fills(client, auth_headers, target)
    if api_ok:
        assert result["fuel_records"]["success_count"] == 1, result
        assert Decimal(fills[0]["tank_ethanol_confirmed_pct"]) == Decimal(value)
    else:
        assert result["fuel_records"]["success_count"] == 0, result
        assert fills == []
        assert "decimal places" in json.dumps(result), result


async def test_csv_import_refuses_a_sensor_value_the_api_refuses_for_precision(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[[], Awaitable[str]],
) -> None:
    """F14: the CSV importer holds `Tank Ethanol Confirmed (%)` to the API's two places."""
    source = await make_vehicle()
    r = await client.post(
        f"/api/vehicles/{source}/fuel",
        headers=auth_headers,
        json={
            "vin": source,
            "date": "2026-06-01",
            "odometer_km": 1000,
            "liters": "30.000",
            "cost": "30.00",
            "is_full_tank": True,
            "tank_ethanol_confirmed_pct": "20",
        },
    )
    assert r.status_code == 201, r.text
    r = await client.get(
        f"/api/export/vehicles/{source}/fuel/csv?units=metric", headers=auth_headers
    )
    assert r.status_code == 200, r.text
    exported = r.text
    for value in _PRECISION_CASES:
        api_ok = await _api_accepts(client, auth_headers, await make_vehicle(), value)
        body = exported.replace(",20.00,", f",{value},", 1)
        assert body != exported
        target = await make_vehicle()
        r = await client.post(
            f"/api/import/vehicles/{target}/fuel/csv",
            headers=auth_headers,
            files={"file": ("fuel.csv", body.encode(), "text/csv")},
            data={"skip_duplicates": "true"},
        )
        assert r.status_code == 200, r.text
        fills = await _fills(client, auth_headers, target)
        if api_ok:
            assert r.json()["success_count"] == 1, (value, r.text)
            assert Decimal(fills[0]["tank_ethanol_confirmed_pct"]) == Decimal(value)
        else:
            assert r.json()["success_count"] == 0, (value, r.text)
            assert fills == []
            assert "Tank Ethanol Confirmed (%) takes at most 2 decimal places" in r.text, r.text
