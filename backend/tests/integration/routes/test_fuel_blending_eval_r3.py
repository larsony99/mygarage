"""Evaluator r3 adversarial tests: the generator r2 fixes (F1 litres, F2 money, F5 grade).

Each test names the finding it attacks. Boundaries are hit exactly, one step past, and
through every write path (create, edit, JSON import) on whichever database the run uses.
"""

import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.fuel import FuelRecord
from app.models.fuel_component import FuelRecordComponent
from app.models.vehicle import Vehicle
from app.schemas._money import MONEY_MAX, UNIT_PRICE_MAX
from app.services.fuel_blend import COST_OVER_CAP, LITERS_OVER_CAP, PRICE_OVER_CAP

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

E10 = {
    "liters": "20.000",
    "price_per_unit": "0.9500",
    "pump_label": "E10",
    "ethanol_pct": "10",
    "ethanol_source": "label",
}
E10_SMALL = {**E10, "liters": "5.000"}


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


async def _fill_count(db: AsyncSession, vin: str) -> int:
    result = await db.execute(
        select(func.count()).select_from(FuelRecord).where(FuelRecord.vin == vin)
    )
    return result.scalar_one()


@pytest_asyncio.fixture
async def make_vehicle(
    db_session: AsyncSession, test_user: dict[str, Any]
) -> AsyncIterator[Callable[..., Awaitable[str]]]:
    vins: list[str] = []

    async def _make(fuel_type: str | None = None) -> str:
        vin = "EV3" + uuid.uuid4().hex[:14].upper()
        db_session.add(
            Vehicle(
                vin=vin,
                user_id=test_user["id"],
                nickname=vin,
                vehicle_type="Car",
                fuel_type=fuel_type,
            )
        )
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


async def _export(client: AsyncClient, headers: dict[str, str], vin: str) -> dict[str, Any]:
    r = await client.get(f"/api/export/vehicles/{vin}/json", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


async def _import(
    client: AsyncClient, headers: dict[str, str], vin: str, doc: dict[str, Any]
) -> dict[str, Any]:
    r = await client.post(
        f"/api/import/vehicles/{vin}/json",
        headers=headers,
        files={"file": ("v.json", json.dumps(doc).encode(), "application/json")},
        data={"skip_duplicates": "true"},
    )
    assert r.status_code == 200, r.text
    return r.json()["fuel_records"]


# --------------------------------------------------------------------------- F1 litres


async def test_f1_litres_exactly_at_the_cap_store_and_round_trip(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[..., Awaitable[str]]
) -> None:
    source = await make_vehicle()
    parts = [{"liters": "5000.000", "cost": "1.00"}, {"liters": "4999.999", "cost": "1.00"}]
    r = await _create(client, auth_headers, source, components=parts)
    assert r.status_code == 201, r.text
    assert _d(r.json()["liters"]) == Decimal("9999.999")
    target = await make_vehicle()
    result = await _import(
        client, auth_headers, target, await _export(client, auth_headers, source)
    )
    assert result["success_count"] == 1, result
    assert result.get("error_count", 0) == 0, result


async def test_f1_one_millilitre_past_the_cap_is_422_with_the_app_message(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    parts = [{"liters": "5000.000"}, {"liters": "5000.000"}]
    r = await _create(client, auth_headers, own_vehicle.vin, components=parts, cost="1.00")
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == LITERS_OVER_CAP


async def test_f1_component_with_four_places_is_422_not_rounded_into_range(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """9999.9995 must not be accepted (and then half-up rounded to 10000.000 or down)."""
    vin = own_vehicle.vin
    for litres in ("9999.9995", "9999.9994", "0.0005"):
        r = await _create(client, auth_headers, vin, components=[{"liters": litres}])
        assert r.status_code == 422, r.text


async def test_f1_edit_past_the_cap_leaves_the_record_unchanged(
    client: AsyncClient,
    auth_headers: dict[str, str],
    own_vehicle: Vehicle,
    db_session: AsyncSession,
) -> None:
    vin = own_vehicle.vin
    r = await _create(client, auth_headers, vin, components=[E10, E10_SMALL], rebate="1.00")
    assert r.status_code == 201, r.text
    before = r.json()
    over = [{"liters": "9999.999", "cost": "1.00"}, {"liters": "0.001", "cost": "1.00"}]
    r = await client.put(_url(vin, before["id"]), headers=auth_headers, json={"components": over})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == LITERS_OVER_CAP
    after = (await client.get(_url(vin, before["id"]), headers=auth_headers)).json()
    for key in (
        "liters",
        "cost",
        "price_per_unit",
        "rebate",
        "fuel_grade",
        "components",
        "blend_ethanol_pct",
    ):
        assert after[key] == before[key], key
    assert await _rows(db_session, before["id"]) == 2


async def test_f1_tampered_export_row_is_a_row_error_and_leaves_nothing(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_vehicle: Callable[..., Awaitable[str]],
    db_session: AsyncSession,
) -> None:
    source = await make_vehicle()
    r = await _create(client, auth_headers, source, components=[E10, E10_SMALL])
    assert r.status_code == 201, r.text
    doc = await _export(client, auth_headers, source)
    rows = doc["fuel_records"]
    assert len(rows) == 1 and rows[0]["components"], rows
    for comp in rows[0]["components"]:
        comp["liters"] = 6000.0
    target = await make_vehicle()
    result = await _import(client, auth_headers, target, doc)
    assert result["success_count"] == 0, result
    assert result["error_count"] == 1, result
    assert await _fill_count(db_session, target) == 0
    orphans = await db_session.execute(
        select(func.count())
        .select_from(FuelRecordComponent)
        .where(~FuelRecordComponent.fuel_record_id.in_(select(FuelRecord.id)))
    )
    assert orphans.scalar_one() == 0


# --------------------------------------------------------------------------- F2 money


async def test_f2_gross_exactly_money_max_stores(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[..., Awaitable[str]]
) -> None:
    source = await make_vehicle()
    parts = [
        {"liters": "10.000", "cost": str(MONEY_MAX - Decimal("1.00"))},
        {"liters": "10.000", "cost": "1.00"},
    ]
    r = await _create(client, auth_headers, source, components=parts)
    assert r.status_code == 201, r.text
    assert _d(r.json()["cost"]) == MONEY_MAX
    target = await make_vehicle()
    result = await _import(
        client, auth_headers, target, await _export(client, auth_headers, source)
    )
    assert result["success_count"] == 1, result


async def test_f2_one_cent_past_money_max_is_the_apps_own_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    parts = [{"liters": "10.000", "cost": str(MONEY_MAX)}, {"liters": "10.000", "cost": "0.01"}]
    r = await _create(client, auth_headers, own_vehicle.vin, components=parts)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == COST_OVER_CAP  # not the PG "Numeric overflow" handler


async def test_f2_gross_is_checked_before_the_rebate(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """A rebate that would net the gross back under MONEY_MAX doesn't rescue it."""
    parts = [{"liters": "10.000", "cost": str(MONEY_MAX)}, {"liters": "10.000", "cost": "0.01"}]
    r = await _create(client, auth_headers, own_vehicle.vin, components=parts, rebate="0.01")
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == COST_OVER_CAP


async def test_f2_price_times_litres_past_money_max_is_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    part = {"liters": "9999.999", "price_per_unit": str(UNIT_PRICE_MAX)}
    r = await _create(client, auth_headers, own_vehicle.vin, components=[part])
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == COST_OVER_CAP


async def test_f2_price_per_litre_past_unit_price_max_is_the_apps_own_422(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    part = {"liters": "0.001", "cost": "1000000.00"}  # 1e9 a litre > 999999999.9999
    r = await _create(client, auth_headers, own_vehicle.vin, components=[part])
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == PRICE_OVER_CAP


async def test_f2_price_per_litre_just_under_unit_price_max_stores(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    part = {"liters": "1.000", "cost": "999999999.99"}
    r = await _create(client, auth_headers, own_vehicle.vin, components=[part])
    assert r.status_code == 201, r.text
    assert _d(r.json()["price_per_unit"]) == Decimal("999999999.9900")


async def test_f2_rebate_equal_to_gross_nets_zero(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    r = await _create(
        client, auth_headers, own_vehicle.vin, components=[E10, E10_SMALL], rebate="23.75"
    )
    assert r.status_code == 201, r.text
    assert _d(r.json()["cost"]) == Decimal("0.00")
    parts = [{"liters": "10.000", "cost": str(MONEY_MAX)}]
    r = await _create(
        client,
        auth_headers,
        own_vehicle.vin,
        components=parts,
        rebate=str(MONEY_MAX),
        odometer_km=10100,
    )
    assert r.status_code == 201, r.text
    assert _d(r.json()["cost"]) == Decimal("0.00")
    assert _d(r.json()["rebate"]) == MONEY_MAX


async def test_f2_edit_past_money_max_is_422_and_unchanged(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    vin = own_vehicle.vin
    r = await _create(client, auth_headers, vin, components=[E10, E10_SMALL])
    assert r.status_code == 201, r.text
    before = r.json()
    over = [{"liters": "10.000", "cost": str(MONEY_MAX)}, {"liters": "1.000", "cost": "0.01"}]
    r = await client.put(_url(vin, before["id"]), headers=auth_headers, json={"components": over})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == COST_OVER_CAP
    after = (await client.get(_url(vin, before["id"]), headers=auth_headers)).json()
    assert after["cost"] == before["cost"] and after["components"] == before["components"]


# --------------------------------------------------------------------------- F5 grade


@pytest.mark.parametrize("fuel_type", ["diesel", "propane_lpg", "cng", "hydrogen", "other"])
async def test_f5_non_petrol_fuel_type_gets_no_label_grade(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle, fuel_type: str
) -> None:
    vin = own_vehicle.vin
    r = await _create(
        client, auth_headers, vin, components=[E10, E10_SMALL], fuel_type_used=fuel_type
    )
    assert r.status_code == 201, r.text
    assert r.json()["fuel_grade"] is None
    assert r.json()["fuel_type_used"] == fuel_type


async def test_f5_e85_fuel_type_keeps_the_e85_grade(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    e85 = {**E10, "pump_label": "E85", "ethanol_pct": "70"}
    r = await _create(client, auth_headers, own_vehicle.vin, components=[e85], fuel_type_used="e85")
    assert r.status_code == 201, r.text
    assert r.json()["fuel_grade"] == "E85"


async def test_f5_editing_back_from_diesel_restores_the_grade(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    vin = own_vehicle.vin
    r = await _create(
        client, auth_headers, vin, components=[E10, E10_SMALL], fuel_type_used="diesel"
    )
    assert r.status_code == 201 and r.json()["fuel_grade"] is None, r.text
    rid = r.json()["id"]
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"fuel_type_used": "gasoline"})
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] == "E10"
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"fuel_type_used": "diesel"})
    assert r.json()["fuel_grade"] is None
    r = await client.put(_url(vin, rid), headers=auth_headers, json={"fuel_type_used": None})
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] == "E10"


async def test_f5_diesel_rebate_edit_keeps_grade_null(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """An edit that doesn't send fuel_type_used must use the stored one."""
    vin = own_vehicle.vin
    r = await _create(
        client, auth_headers, vin, components=[E10, E10_SMALL], fuel_type_used="diesel"
    )
    assert r.status_code == 201, r.text
    r = await client.put(_url(vin, r.json()["id"]), headers=auth_headers, json={"rebate": "1.00"})
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] is None


async def test_f5_import_applies_the_grade_rule(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[..., Awaitable[str]]
) -> None:
    source = await make_vehicle()
    r = await _create(client, auth_headers, source, components=[E10, E10_SMALL])
    assert r.status_code == 201 and r.json()["fuel_grade"] == "E10", r.text
    doc = await _export(client, auth_headers, source)
    doc["fuel_records"][0]["fuel_type_used"] = "diesel"
    doc["fuel_records"][0]["fuel_grade"] = "E10"
    target = await make_vehicle()
    result = await _import(client, auth_headers, target, doc)
    assert result["success_count"] == 1, result
    rows = (await client.get(_url(target), headers=auth_headers)).json()
    records = rows["records"] if isinstance(rows, dict) else rows
    assert records[0]["fuel_type_used"] == "diesel"
    assert records[0]["fuel_grade"] is None


async def test_f5_single_fuel_typed_fill_is_not_touched(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """No components: the rule must not reach ordinary fills (C04 no drift)."""
    vin = own_vehicle.vin
    r = await _create(
        client,
        auth_headers,
        vin,
        liters="40.000",
        cost="40.00",
        fuel_type_used="diesel",
        fuel_grade="B7",
    )
    assert r.status_code == 201, r.text
    assert r.json()["fuel_grade"] == "B7"
    r = await client.put(_url(vin, r.json()["id"]), headers=auth_headers, json={"rebate": "1.00"})
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] == "B7"


async def test_f5_legacy_capitalised_fuel_type_in_db(
    client: AsyncClient,
    auth_headers: dict[str, str],
    own_vehicle: Vehicle,
    db_session: AsyncSession,
) -> None:
    """A pre-T-16 row can hold 'Gasoline' (the importer canonicalises it when comparing).
    Adding components to it by edit should still treat it as petrol."""
    vin = own_vehicle.vin
    r = await _create(
        client, auth_headers, vin, liters="40.000", cost="40.00", fuel_type_used="gasoline"
    )
    assert r.status_code == 201, r.text
    rid = r.json()["id"]
    stored = await db_session.get(FuelRecord, rid)
    assert stored is not None
    stored.fuel_type_used = "Gasoline"
    await db_session.commit()
    r = await client.put(
        _url(vin, rid), headers=auth_headers, json={"components": [E10, E10_SMALL]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["fuel_grade"] == "E10", r.json()["fuel_type_used"]


async def test_f5_gap_diesel_vehicle_with_unset_fuel_type_used_gets_label_grade(
    client: AsyncClient, auth_headers: dict[str, str], make_vehicle: Callable[..., Awaitable[str]]
) -> None:
    """Documents the generator's noted gap (ruled acceptable for v1 in eval-r3.md): the
    vehicle's fuel_type isn't consulted, so this stores the label grade."""
    vin = await make_vehicle(fuel_type="diesel")
    r = await _create(client, auth_headers, vin, components=[E10, E10_SMALL])
    assert r.status_code == 201, r.text
    assert r.json()["fuel_type_used"] is None
    assert r.json()["fuel_grade"] == "E10"
