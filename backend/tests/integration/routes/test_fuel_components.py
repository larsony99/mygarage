"""Blended fill-ups: fuel_record_components on create, edit and read, tank ethanol %
and the blend calculator (C01-C04, C06, C07, C09, C10, C12, C14, C17, C20-C22, C24).

The parent fuel_records row keeps the fill-up totals, computed by the service
from the components (C02), so every economy reader stays unchanged (C14).
"""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.fuel import ETHANOL_PUMP_LABELS
from app.models import AddressBookEntry
from app.models.fuel import FuelRecord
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


async def _component_rows(db: AsyncSession, record_id: int) -> int:
    result = await db.execute(
        select(func.count())
        .select_from(FuelRecordComponent)
        .where(FuelRecordComponent.fuel_record_id == record_id)
    )
    return result.scalar_one()


def _d(value: object) -> Decimal | None:
    return None if value is None else Decimal(str(value))


class TestCreateAndRead:
    async def test_two_components_priced_without_rebate(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        r = await _create(client, auth_headers, vin, components=[E85, E10])
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("50.000")
        assert _d(body["cost"]) == Decimal("42.70")
        assert _d(body["price_per_unit"]) == Decimal("0.8540")
        assert body["price_basis"] == "per_volume"
        assert body["rebate"] is None
        assert body["fuel_grade"] is None
        assert _d(body["blend_ethanol_pct"]) == Decimal("46.00")
        assert [c["position"] for c in body["components"]] == [0, 1]
        first = body["components"][0]
        assert first["pump_label"] == "E85"
        assert _d(first["liters"]) == Decimal("30.000")
        assert _d(first["price_per_unit"]) == Decimal("0.7900")
        assert first["cost"] is None  # stored as sent; the gross is computed
        assert _d(first["ethanol_pct"]) == Decimal("70.00")
        assert first["ethanol_source"] == "tester"

        got = await client.get(_url(vin, body["id"]), headers=auth_headers)
        assert got.status_code == 200, got.text
        assert got.json()["components"] == body["components"]
        assert got.json()["blend_ethanol_pct"] == body["blend_ethanol_pct"]

        listed = await client.get(_url(vin), headers=auth_headers)
        mine = [x for x in listed.json()["records"] if x["id"] == body["id"]]
        assert mine and mine[0]["components"] == body["components"]
        assert mine[0]["blend_ethanol_pct"] == body["blend_ethanol_pct"]

    async def test_priced_with_rebate(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client, auth_headers, own_vehicle.vin, components=[E85, E10], rebate="2.50"
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["cost"]) == Decimal("40.20")
        assert _d(body["rebate"]) == Decimal("2.50")
        assert _d(body["price_per_unit"]) == Decimal("0.8540")

    async def test_rebate_over_gross_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client, auth_headers, own_vehicle.vin, components=[E85, E10], rebate="42.71"
        )
        assert r.status_code == 422, r.text

    async def test_unpriced_keeps_the_typed_total(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        bare = [
            {
                "liters": "30.000",
                "pump_label": "E85",
                "ethanol_pct": "70",
                "ethanol_source": "tester",
            },
            {
                "liters": "20.000",
                "pump_label": "E10",
                "ethanol_pct": "10",
                "ethanol_source": "label",
            },
        ]
        r = await _create(
            client,
            auth_headers,
            own_vehicle.vin,
            components=bare,
            cost="41.00",
            price_per_unit="0.8200",
            price_basis="per_volume",
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("50.000")
        assert _d(body["cost"]) == Decimal("41.00")
        assert _d(body["price_per_unit"]) == Decimal("0.8200")
        assert _d(body["blend_ethanol_pct"]) == Decimal("46.00")

    async def test_sent_parent_values_are_overwritten(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client,
            auth_headers,
            own_vehicle.vin,
            components=[E85, E10],
            liters="99.000",
            cost="1.00",
            price_per_unit="9.0000",
            fuel_grade="E5",
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("50.000")
        assert _d(body["cost"]) == Decimal("42.70")
        assert _d(body["price_per_unit"]) == Decimal("0.8540")
        assert body["fuel_grade"] is None

    async def test_one_component_records_a_measured_pct(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        one = {**E10, "liters": "40.000", "ethanol_pct": "9.40"}
        r = await _create(client, auth_headers, own_vehicle.vin, components=[one])
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("40.000")
        assert _d(body["cost"]) == Decimal("38.00")
        assert body["fuel_grade"] == "E10"
        assert _d(body["blend_ethanol_pct"]) == Decimal("9.40")

    async def test_three_components(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        third = {
            "liters": "10.000",
            "cost": "8.00",
            "pump_label": "E0",
            "ethanol_pct": "0",
            "ethanol_source": "assumed",
        }
        r = await _create(client, auth_headers, own_vehicle.vin, components=[E85, E10, third])
        assert r.status_code == 201, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("60.000")
        # 23.70 + 19.00 + 8.00 = 50.70; 50.70 / 60 = 0.845
        assert _d(body["cost"]) == Decimal("50.70")
        assert _d(body["price_per_unit"]) == Decimal("0.8450")
        # (2100 + 200 + 0) / 60 = 38.333.. -> 38.33
        assert _d(body["blend_ethanol_pct"]) == Decimal("38.33")
        assert len(body["components"]) == 3

    async def test_unknown_pct_means_no_blend_pct(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        unknown = {"liters": "20.000", "price_per_unit": "0.9500", "pump_label": "E10"}
        r = await _create(client, auth_headers, own_vehicle.vin, components=[E85, unknown])
        assert r.status_code == 201, r.text
        assert r.json()["blend_ethanol_pct"] is None


SINGLE_FUEL = {
    "date": "2026-06-01",
    "odometer_km": 10000,
    "liters": "40.000",
    "cost": "45.00",
    "price_per_unit": "1.1250",
    "price_basis": "per_volume",
    "is_full_tank": True,
}


async def test_single_fuel_payload_unchanged(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    """A fill-up without components reads exactly as upstream, plus the additive keys (C04)."""
    vin = own_vehicle.vin
    r = await client.post(_url(vin), headers=auth_headers, json={"vin": vin, **SINGLE_FUEL})
    assert r.status_code == 201, r.text
    body = r.json()
    got = (await client.get(_url(vin, body["id"]), headers=auth_headers)).json()
    for payload in (body, got):
        stable = {k: v for k, v in payload.items() if k not in {"id", "created_at", "vin"}}
        assert stable == EXPECTED_SINGLE_FUEL


#: The response for SINGLE_FUEL on a vehicle with no other fill-ups. Every key
#: but the last three is what upstream v3.12.1 returns.
EXPECTED_SINGLE_FUEL: dict[str, Any] = {
    "date": "2026-06-01",
    "filled_at": None,
    "odometer_km": "10000.00",
    "engine_hours": None,
    "liters": "40.000",
    "propane_liters": None,
    "tank_size_kg": None,
    "tank_quantity": None,
    "kwh": None,
    "soc_start_pct": None,
    "soc_end_pct": None,
    "charge_level": None,
    "charge_location": None,
    "battery_soh_pct": None,
    "cost": "45.00",
    "rebate": None,
    "price_per_unit": "1.1250",
    "price_basis": "per_volume",
    "fuel_type_used": None,
    "octane": None,
    "octane_scale": None,
    "diesel_grade": None,
    "fuel_grade": None,
    "is_full_tank": True,
    "missed_fillup": False,
    "is_hauling": False,
    "notes": None,
    "station_address_book_id": None,
    "station_name_freetext": None,
    "driver_user_id": None,
    "driver_name_freetext": None,
    "payment_method": None,
    "trip_type": None,
    "outside_temp_c": None,
    "obc_l_per_100km": None,
    "obc_avg_speed_kmh": None,
    "obc_trip_duration_s": None,
    "l_per_100km": None,
    "l_per_hr": None,
    "station_name": None,
    "attachment_count": 0,
    # Additive (C04).
    "tank_level_before_pct": None,
    "components": [],
    "blend_ethanol_pct": None,
    "tank_ethanol_pct": None,
    # Additive, r5 (C10 sensor-confirmed tank %).
    "tank_ethanol_confirmed_pct": None,
    "tank_ethanol_computed_pct": None,
}


def _many(n: int) -> list[dict[str, str]]:
    return [{"liters": "1.000"} for _ in range(n)]


@pytest.mark.parametrize(
    ("label", "extra"),
    [
        ("pct over 100", {"components": [{**E85, "ethanol_pct": "100.01"}]}),
        ("pct below 0", {"components": [{**E85, "ethanol_pct": "-1"}]}),
        ("zero liters", {"components": [{**E85, "liters": "0"}]}),
        ("negative liters", {"components": [{**E85, "liters": "-5"}]}),
        ("eleven components", {"components": _many(11)}),
        ("unknown source", {"components": [{**E85, "ethanol_source": "guess"}]}),
        ("unknown pump label", {"components": [{**E85, "pump_label": "E50"}]}),
        (
            "source without pct",
            {"components": [{"liters": "10", "ethanol_source": "tester"}]},
        ),
        ("pct without source", {"components": [{"liters": "10", "ethanol_pct": "10"}]}),
        ("on a missed fill-up", {"components": [E85], "missed_fillup": True}),
        ("with kwh", {"components": [E85], "kwh": "10"}),
        ("with propane", {"components": [E85], "propane_liters": "10"}),
        ("mixed priced and unpriced", {"components": [E85, {"liters": "5"}]}),
    ],
)
async def test_component_422(
    client: AsyncClient,
    auth_headers: dict[str, str],
    own_vehicle: Vehicle,
    label: str,
    extra: dict[str, Any],
) -> None:
    r = await _create(client, auth_headers, own_vehicle.vin, **extra)
    assert r.status_code == 422, f"{label}: {r.status_code} {r.text}"


async def test_ten_components_is_the_cap(
    client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
) -> None:
    r = await _create(client, auth_headers, own_vehicle.vin, components=_many(10))
    assert r.status_code == 201, r.text
    assert _d(r.json()["liters"]) == Decimal("10.000")


class TestPumpLabels:
    @pytest.mark.parametrize("label", ETHANOL_PUMP_LABELS)
    async def test_each_label_accepted(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        label: str,
    ) -> None:
        r = await _create(
            client, auth_headers, own_vehicle.vin, components=[{"liters": "5", "pump_label": label}]
        )
        assert r.status_code == 201, r.text
        expected_grade = label if label in {"E5", "E10", "E85"} else None
        assert r.json()["fuel_grade"] == expected_grade
        assert r.json()["components"][0]["pump_label"] == label

    async def test_lower_case_label_is_normalised(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client, auth_headers, own_vehicle.vin, components=[{"liters": "5", "pump_label": "e85"}]
        )
        assert r.status_code == 201, r.text
        assert r.json()["components"][0]["pump_label"] == "E85"


class TestEdit:
    async def _blend(
        self, client: AsyncClient, headers: dict[str, str], vin: str, **extra: Any
    ) -> dict[str, Any]:
        r = await _create(client, headers, vin, components=[E85, E10], **extra)
        assert r.status_code == 201, r.text
        return r.json()

    async def test_omitting_components_keeps_them(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(_url(vin, record["id"]), headers=auth_headers, json={"notes": "hi"})
        assert r.status_code == 200, r.text
        assert r.json()["components"] == record["components"]
        assert r.json()["notes"] == "hi"
        assert _d(r.json()["cost"]) == Decimal("42.70")

    async def test_a_new_list_replaces_and_recomputes(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        new = [{**E85, "liters": "10.000"}, {**E10, "liters": "30.000"}, {**E10, "liters": "5.000"}]
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"components": new}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert _d(body["liters"]) == Decimal("45.000")
        # 7.90 + 28.50 + 4.75 = 41.15; 41.15 / 45 = 0.91444 -> 0.9144
        assert _d(body["cost"]) == Decimal("41.15")
        assert _d(body["price_per_unit"]) == Decimal("0.9144")
        assert [c["position"] for c in body["components"]] == [0, 1, 2]
        assert {c["id"] for c in body["components"]}.isdisjoint(
            {c["id"] for c in record["components"]}
        )
        assert await _component_rows(db_session, record["id"]) == 3

    async def test_empty_list_drops_them_and_keeps_the_totals(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(_url(vin, record["id"]), headers=auth_headers, json={"components": []})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["components"] == []
        assert body["blend_ethanol_pct"] is None
        assert _d(body["liters"]) == Decimal("50.000")
        assert _d(body["cost"]) == Decimal("42.70")
        assert await _component_rows(db_session, record["id"]) == 0
        # Now an ordinary fill-up: its totals take edits again.
        r = await client.put(
            _url(vin, record["id"]),
            headers=auth_headers,
            json={"liters": "48.000", "cost": "40.00"},
        )
        assert r.status_code == 200, r.text
        assert _d(r.json()["liters"]) == Decimal("48.000")
        assert _d(r.json()["cost"]) == Decimal("40.00")

    async def test_null_components_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"components": None}
        )
        assert r.status_code == 422, r.text

    async def test_rebate_only_edit_recomputes_the_cost(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(_url(vin, record["id"]), headers=auth_headers, json={"rebate": "3.00"})
        assert r.status_code == 200, r.text
        assert _d(r.json()["cost"]) == Decimal("39.70")
        assert _d(r.json()["price_per_unit"]) == Decimal("0.8540")
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"rebate": "50.00"}
        )
        assert r.status_code == 422, r.text

    async def test_parent_totals_sent_on_a_blend_are_overwritten(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"liters": "1.000", "cost": "1.00"}
        )
        assert r.status_code == 200, r.text
        assert _d(r.json()["liters"]) == Decimal("50.000")
        assert _d(r.json()["cost"]) == Decimal("42.70")

    async def test_marking_a_blend_missed_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"missed_fillup": True}
        )
        assert r.status_code == 422, r.text

    async def test_components_added_to_a_single_fuel_fill(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        r = await client.post(_url(vin), headers=auth_headers, json={"vin": vin, **SINGLE_FUEL})
        record = r.json()
        r = await client.put(
            _url(vin, record["id"]), headers=auth_headers, json={"components": [E85, E10]}
        )
        assert r.status_code == 200, r.text
        assert _d(r.json()["liters"]) == Decimal("50.000")
        assert _d(r.json()["cost"]) == Decimal("42.70")
        assert _d(r.json()["blend_ethanol_pct"]) == Decimal("46.00")

    async def test_deleting_the_fill_deletes_its_components(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        assert await _component_rows(db_session, record["id"]) == 2
        r = await client.delete(_url(vin, record["id"]), headers=auth_headers)
        assert r.status_code == 204, r.text
        assert await _component_rows(db_session, record["id"]) == 0

    async def test_deleting_the_vehicle_deletes_its_components(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        r = await client.delete(f"/api/vehicles/{vin}", headers=auth_headers)
        assert r.status_code in (200, 204), r.text
        assert await _component_rows(db_session, record["id"]) == 0

    async def test_replacing_past_the_parent_bounds_is_422_and_atomic(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        """The edit path holds the computed totals to the typed parent's bounds (C02 r2)."""
        vin = own_vehicle.vin
        record = await self._blend(client, auth_headers, vin)
        too_much_fuel = [{"liters": "6000.000", "cost": "1.00"}] * 2
        too_much_money = [{"liters": "10.000", "cost": str(MONEY_MAX)}] * 2
        too_dear = [{"liters": "0.001", "cost": "1000000000.00"}]
        for components in (too_much_fuel, too_much_money, too_dear):
            r = await client.put(
                _url(vin, record["id"]), headers=auth_headers, json={"components": components}
            )
            assert r.status_code == 422, r.text
        got = (await client.get(_url(vin, record["id"]), headers=auth_headers)).json()
        assert got["components"] == record["components"]
        assert _d(got["liters"]) == Decimal("50.000")
        assert _d(got["cost"]) == Decimal("42.70")
        assert await _component_rows(db_session, record["id"]) == 2


class TestGradeOnOtherFuels:
    """A pump label's petrol grade never lands on another fuel_type_used (C02)."""

    async def test_diesel_fill_with_e10_labels_keeps_no_grade(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client,
            auth_headers,
            own_vehicle.vin,
            components=[E10, {**E10, "liters": "5.000"}],
            fuel_type_used="diesel",
            fuel_grade="B7",
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["fuel_type_used"] == "diesel"
        assert body["fuel_grade"] is None

    async def test_gasoline_fill_with_e10_labels_keeps_the_grade(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await _create(
            client,
            auth_headers,
            own_vehicle.vin,
            components=[E10, {**E10, "liters": "5.000"}],
            fuel_type_used="gasoline",
        )
        assert r.status_code == 201, r.text
        assert r.json()["fuel_grade"] == "E10"

    async def test_editing_to_diesel_clears_the_label_grade(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        r = await _create(client, auth_headers, vin, components=[E10, {**E10, "liters": "5.000"}])
        assert r.status_code == 201, r.text
        assert r.json()["fuel_grade"] == "E10"
        r = await client.put(
            _url(vin, r.json()["id"]), headers=auth_headers, json={"fuel_type_used": "diesel"}
        )
        assert r.status_code == 200, r.text
        assert r.json()["fuel_type_used"] == "diesel"
        assert r.json()["fuel_grade"] is None


async def _second_vehicle(db: AsyncSession, owner_id: int) -> Vehicle:
    vehicle = Vehicle(
        vin="BLD" + uuid.uuid4().hex[:14].upper(),
        user_id=owner_id,
        nickname="Blend twin",
        vehicle_type="Car",
    )
    db.add(vehicle)
    await db.commit()
    return vehicle


async def test_economy_uses_the_totals(
    client: AsyncClient,
    auth_headers: dict[str, str],
    own_vehicle: Vehicle,
    db_session: AsyncSession,
    test_user: dict[str, Any],
) -> None:
    """A blended fill's L/100km equals the same fill logged single-fuel (C14)."""
    twin = await _second_vehicle(db_session, int(test_user["id"]))
    twin_vin = twin.vin
    try:
        fills: list[tuple[str, int, dict[str, Any]]] = [
            ("2026-06-01", 10000, {"liters": "40.000"}),
            ("2026-06-10", 10500, {"components": [E85, E10]}),
            ("2026-06-20", 11000, {"liters": "35.000"}),
        ]
        for date, odo, amount in fills:
            r = await _create(
                client, auth_headers, own_vehicle.vin, date=date, odometer_km=odo, **amount
            )
            assert r.status_code == 201, r.text
            single = {"liters": "50.000"} if "components" in amount else amount
            r = await _create(client, auth_headers, twin_vin, date=date, odometer_km=odo, **single)
            assert r.status_code == 201, r.text

        blended = (await client.get(_url(own_vehicle.vin), headers=auth_headers)).json()
        plain = (await client.get(_url(twin_vin), headers=auth_headers)).json()
        by_date_blended = {x["date"]: x["l_per_100km"] for x in blended["records"]}
        by_date_plain = {x["date"]: x["l_per_100km"] for x in plain["records"]}
        assert by_date_blended == by_date_plain
        assert _d(by_date_blended["2026-06-10"]) == Decimal("10.0000")  # 50 L / 500 km
        assert blended["average_l_per_100km"] == plain["average_l_per_100km"]
    finally:
        await db_session.rollback()
        stored = await db_session.get(Vehicle, twin_vin)
        if stored is not None:
            await db_session.delete(stored)
            await db_session.commit()


class TestPermissions:
    """Component writes ride on the fill-up's write gate (C22)."""

    async def test_read_share_sees_but_cannot_change(
        self,
        client: AsyncClient,
        owned_vehicle: Vehicle,
        owner_headers: dict[str, str],
        reader_headers: dict[str, str],
        unrelated_headers: dict[str, str],
        writer_headers: dict[str, str],
    ) -> None:
        vin = owned_vehicle.vin
        r = await _create(client, owner_headers, vin, components=[E85, E10])
        assert r.status_code == 201, r.text
        record = r.json()
        try:
            got = await client.get(_url(vin, record["id"]), headers=reader_headers)
            assert got.status_code == 200, got.text
            assert len(got.json()["components"]) == 2

            r = await client.put(
                _url(vin, record["id"]), headers=reader_headers, json={"components": [E10]}
            )
            assert r.status_code == 403, r.text
            r = await _create(client, reader_headers, vin, components=[E85])
            assert r.status_code == 403, r.text

            r = await client.get(_url(vin, record["id"]), headers=unrelated_headers)
            assert r.status_code in (403, 404), r.text
            r = await client.put(
                _url(vin, record["id"]), headers=unrelated_headers, json={"components": [E10]}
            )
            assert r.status_code in (403, 404), r.text

            r = await client.put(
                _url(vin, record["id"]), headers=writer_headers, json={"components": [E10]}
            )
            assert r.status_code == 200, r.text
            assert len(r.json()["components"]) == 1
        finally:
            await client.delete(_url(vin, record["id"]), headers=owner_headers)


class TestTankCapacity:
    """vehicles.fuel_tank_capacity_liters on the vehicle routes (C24)."""

    async def test_set_clear_and_bounds(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        url = f"/api/vehicles/{own_vehicle.vin}"
        r = await client.put(url, headers=auth_headers, json={"fuel_tank_capacity_liters": "56.78"})
        assert r.status_code == 200, r.text
        assert _d(r.json()["fuel_tank_capacity_liters"]) == Decimal("56.78")
        got = await client.get(url, headers=auth_headers)
        assert _d(got.json()["fuel_tank_capacity_liters"]) == Decimal("56.78")

        r = await client.put(url, headers=auth_headers, json={"fuel_tank_capacity_liters": None})
        assert r.status_code == 200, r.text
        assert r.json()["fuel_tank_capacity_liters"] is None

        for bad in ("0", "-5", "2000.01"):
            r = await client.put(url, headers=auth_headers, json={"fuel_tank_capacity_liters": bad})
            assert r.status_code == 422, f"{bad}: {r.text}"
        r = await client.put(url, headers=auth_headers, json={"fuel_tank_capacity_liters": "2000"})
        assert r.status_code == 200, r.text

    async def test_tank_level_before_pct_round_trips(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        r = await _create(
            client,
            auth_headers,
            vin,
            liters="20.000",
            is_full_tank=False,
            tank_level_before_pct="25.5",
        )
        assert r.status_code == 201, r.text
        assert _d(r.json()["tank_level_before_pct"]) == Decimal("25.50")
        r = await _create(client, auth_headers, vin, liters="20.000", tank_level_before_pct="101")
        assert r.status_code == 422, r.text


def _pump(liters: str, pct: str, label: str = "E10", source: str = "label") -> dict[str, str]:
    """An unpriced component with an entered E%."""
    return {"liters": liters, "pump_label": label, "ethanol_pct": pct, "ethanol_source": source}


async def _set_capacity(
    client: AsyncClient, headers: dict[str, str], vin: str, liters: str | None
) -> None:
    r = await client.put(
        f"/api/vehicles/{vin}", headers=headers, json={"fuel_tank_capacity_liters": liters}
    )
    assert r.status_code == 200, r.text


class TestTankEthanol:
    """tank_ethanol_pct on get and list (C09, C10, C17, C04 read key)."""

    async def _two_fills(
        self, client: AsyncClient, headers: dict[str, str], vin: str
    ) -> tuple[int, int]:
        # 60 L at 10 % into a 60 L tank, then 30 L of a 50 % blend (20 L at 70 +
        # 10 L at 10): (30 x 10 + 30 x 50) / 60 = 30.
        r1 = await _create(
            client,
            headers,
            vin,
            date="2026-06-01",
            odometer_km=10000,
            components=[_pump("60", "10")],
        )
        assert r1.status_code == 201, r1.text
        r2 = await _create(
            client,
            headers,
            vin,
            date="2026-06-05",
            odometer_km=10400,
            components=[_pump("20", "70", "E85", "tester"), _pump("10", "10")],
        )
        assert r2.status_code == 201, r2.text
        return r1.json()["id"], r2.json()["id"]

    async def test_get_list_create_and_edit_carry_it(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        first, second = await self._two_fills(client, auth_headers, vin)
        got = await client.get(_url(vin, second), headers=auth_headers)
        assert _d(got.json()["tank_ethanol_pct"]) == Decimal("30.00")
        assert _d(got.json()["blend_ethanol_pct"]) == Decimal("50.00")
        listed = (await client.get(_url(vin), headers=auth_headers)).json()["records"]
        by_id = {row["id"]: _d(row["tank_ethanol_pct"]) for row in listed}
        assert by_id == {first: Decimal("10.00"), second: Decimal("30.00")}
        # The edit response carries it too: a partial top-up, gauge 50 %, 10 L at 85:
        # (30 x 30 + 10 x 85) / 40 = 43.75.
        r = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-08",
            odometer_km=10500,
            is_full_tank=False,
            tank_level_before_pct="50",
            components=[_pump("10", "85", "E85", "tester")],
        )
        assert r.status_code == 201, r.text
        assert _d(r.json()["tank_ethanol_pct"]) == Decimal("43.75")

    async def test_editing_an_earlier_fill_moves_a_later_one(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """C17: the owner's sensor says fill 1 was really 20 %, he edits it; fill 2 moves."""
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        first, second = await self._two_fills(client, auth_headers, vin)
        r = await client.put(
            _url(vin, first), headers=auth_headers, json={"components": [_pump("60", "20")]}
        )
        assert r.status_code == 200, r.text
        assert _d(r.json()["tank_ethanol_pct"]) == Decimal("20.00")
        got = await client.get(_url(vin, second), headers=auth_headers)
        # (30 x 20 + 30 x 50) / 60 = 35
        assert _d(got.json()["tank_ethanol_pct"]) == Decimal("35.00")
        # Deleting fill 1 leaves fill 2 first with 30 L of unknown fuel in: NULL, no
        # guess (C10 r5; r4 restarted it at its own 50 %).
        assert (await client.delete(_url(vin, first), headers=auth_headers)).status_code == 204
        got = await client.get(_url(vin, second), headers=auth_headers)
        assert got.json()["tank_ethanol_pct"] is None

    async def test_no_capacity_is_null(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        _, second = await self._two_fills(client, auth_headers, vin)
        got = await client.get(_url(vin, second), headers=auth_headers)
        assert got.json()["tank_ethanol_pct"] is None
        assert _d(got.json()["blend_ethanol_pct"]) == Decimal("50.00")

    async def test_fill_without_entered_pct_is_null_and_the_next_stays_null(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        await _create(client, auth_headers, vin, date="2026-06-01", components=[_pump("60", "10")])
        plain = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            liters="30.000",
            cost="30.00",
        )
        assert plain.status_code == 201, plain.text
        assert plain.json()["tank_ethanol_pct"] is None
        missed = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-04",
            odometer_km=10600,
            liters="20.000",
            cost="20.00",
            missed_fillup=True,
        )
        assert missed.status_code == 201, missed.text
        assert missed.json()["tank_ethanol_pct"] is None
        nxt = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-06",
            odometer_km=10900,
            components=[_pump("30", "70", "E85", "assumed")],
        )
        assert nxt.status_code == 201, nxt.text
        # 30 L of unknown fuel still in: NULL until a sensor reading (C10 r5; r4 said 70).
        assert nxt.json()["tank_ethanol_pct"] is None


class TestTankEthanolSensorConfirmed:
    """tank_ethanol_confirmed_pct: the flex-fuel sensor's tank % after a fill (C10 r5)."""

    async def test_null_then_confirmed_then_computed_from_it(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        # First fill with 30 L of unknown fuel left: computed NULL.
        first = await _create(client, auth_headers, vin, components=[_pump("30", "50")])
        assert first.status_code == 201, first.text
        assert first.json()["tank_ethanol_pct"] is None
        assert first.json()["tank_ethanol_computed_pct"] is None
        # NULL then an unconfirmed fill: still NULL.
        second = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            components=[_pump("30", "10")],
        )
        assert second.json()["tank_ethanol_pct"] is None
        # The owner reads the sensor after fill 2: 27.5.
        r = await client.put(
            _url(vin, second.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": "27.5"},
        )
        assert r.status_code == 200, r.text
        assert _d(r.json()["tank_ethanol_confirmed_pct"]) == Decimal("27.50")
        assert _d(r.json()["tank_ethanol_pct"]) == Decimal("27.50")
        assert r.json()["tank_ethanol_computed_pct"] is None
        # Next fill computes from it: 30 L at 85 onto 30 L at 27.5 -> 56.25.
        third = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-05",
            odometer_km=10600,
            components=[_pump("30", "85", "E85")],
        )
        assert _d(third.json()["tank_ethanol_pct"]) == Decimal("56.25")
        assert _d(third.json()["tank_ethanol_computed_pct"]) == Decimal("56.25")
        # Clearing the reading reverts: fill 2 and 3 NULL again (get and list agree).
        r = await client.put(
            _url(vin, second.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": None},
        )
        assert r.status_code == 200, r.text
        assert r.json()["tank_ethanol_confirmed_pct"] is None
        listed = (await client.get(_url(vin), headers=auth_headers)).json()["records"]
        assert {row["id"]: row["tank_ethanol_pct"] for row in listed} == {
            first.json()["id"]: None,
            second.json()["id"]: None,
            third.json()["id"]: None,
        }

    async def test_confirmed_overrides_computed_and_seeds_the_next(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        await _create(client, auth_headers, vin, components=[_pump("60", "10")])
        # Computed (300 + 1500) / 60 = 30; the sensor says 33.
        mid = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            components=[_pump("30", "50", "OTHER")],
            tank_ethanol_confirmed_pct="33",
        )
        assert mid.status_code == 201, mid.text
        assert _d(mid.json()["tank_ethanol_pct"]) == Decimal("33.00")
        assert _d(mid.json()["tank_ethanol_computed_pct"]) == Decimal("30.00")
        # 30 L at 10 onto 30 L at 33: (990 + 300) / 60 = 21.5
        last = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-05",
            odometer_km=10600,
            components=[_pump("30", "10")],
        )
        assert _d(last.json()["tank_ethanol_pct"]) == Decimal("21.50")
        got = await client.get(_url(vin, mid.json()["id"]), headers=auth_headers)
        assert _d(got.json()["tank_ethanol_confirmed_pct"]) == Decimal("33.00")

    async def test_confirmed_on_a_missed_fill_seeds_the_next(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        await _create(client, auth_headers, vin, components=[_pump("60", "10")])
        missed = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            missed_fillup=True,
            tank_ethanol_confirmed_pct="40",
        )
        assert missed.status_code == 201, missed.text
        assert _d(missed.json()["tank_ethanol_pct"]) == Decimal("40.00")
        assert missed.json()["tank_ethanol_computed_pct"] is None
        # 30 L at 70 onto 30 L at 40: 55
        nxt = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-05",
            odometer_km=10600,
            components=[_pump("30", "70", "E85")],
        )
        assert _d(nxt.json()["tank_ethanol_pct"]) == Decimal("55.00")

    async def test_empty_tank_fill_restarts_the_chain(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        await _create(client, auth_headers, vin, liters="30.000", cost="30.00")
        empty = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            is_full_tank=False,
            tank_level_before_pct="0",
            components=[_pump("20", "85", "E85")],
        )
        assert _d(empty.json()["tank_ethanol_pct"]) == Decimal("85.00")

    @pytest.mark.parametrize("bad", ["-0.01", "100.01", "33.333"])
    async def test_out_of_range_or_too_fine_is_422(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle, bad: str
    ) -> None:
        vin = own_vehicle.vin
        r = await _create(
            client, auth_headers, vin, liters="30.000", tank_ethanol_confirmed_pct=bad
        )
        assert r.status_code == 422, r.text
        ok = await _create(client, auth_headers, vin, liters="30.000")
        r = await client.put(
            _url(vin, ok.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": bad},
        )
        assert r.status_code == 422, r.text

    @pytest.mark.parametrize("bound", ["0", "100"])
    async def test_bounds_are_inclusive(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle, bound: str
    ) -> None:
        r = await _create(
            client,
            auth_headers,
            own_vehicle.vin,
            liters="30.000",
            tank_ethanol_confirmed_pct=bound,
        )
        assert r.status_code == 201, r.text
        assert _d(r.json()["tank_ethanol_confirmed_pct"]) == Decimal(bound)

    @pytest.mark.own_vehicle(fuel_type="Plug-in Hybrid")
    async def test_not_on_a_kwh_or_propane_record(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        r = await _create(
            client, auth_headers, vin, kwh="30.000", cost="5.00", tank_ethanol_confirmed_pct="20"
        )
        assert r.status_code == 422, r.text
        r = await _create(
            client, auth_headers, vin, propane_liters="20.000", tank_ethanol_confirmed_pct="20"
        )
        assert r.status_code == 422, r.text
        # Edit: the merged record is checked.
        charge = await _create(client, auth_headers, vin, kwh="30.000", cost="5.00")
        assert charge.status_code == 201, charge.text
        r = await client.put(
            _url(vin, charge.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": "20"},
        )
        assert r.status_code == 422, r.text

    async def test_read_share_cannot_set_it(
        self,
        client: AsyncClient,
        owned_vehicle: Vehicle,
        owner_headers: dict[str, str],
        reader_headers: dict[str, str],
    ) -> None:
        vin = owned_vehicle.vin
        r = await _create(client, owner_headers, vin, liters="30.000")
        assert r.status_code == 201, r.text
        record_id = r.json()["id"]
        try:
            r = await client.put(
                _url(vin, record_id),
                headers=reader_headers,
                json={"tank_ethanol_confirmed_pct": "30"},
            )
            assert r.status_code == 403, r.text
            got = await client.get(_url(vin, record_id), headers=reader_headers)
            assert got.status_code == 200 and got.json()["tank_ethanol_confirmed_pct"] is None
            r = await _create(
                client, reader_headers, vin, liters="30.000", tank_ethanol_confirmed_pct="30"
            )
            assert r.status_code == 403, r.text
        finally:
            await client.delete(_url(vin, record_id), headers=owner_headers)

    @pytest.mark.own_vehicle(fuel_type="Plug-in Hybrid")
    async def test_missed_fill_without_amounts_on_a_phev_is_skipped(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """F12: a skipped charge (no amounts, no fuel type) doesn't null the petrol chain."""
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "40")
        await _create(client, auth_headers, vin, components=[_pump("40", "20")])
        skipped = await _create(
            client, auth_headers, vin, date="2026-06-02", odometer_km=10100, missed_fillup=True
        )
        assert skipped.status_code == 201, skipped.text
        assert skipped.json()["tank_ethanol_pct"] is None
        # 20 L at 20 + 20 L at 80 = 50: the chain went on past the skipped record.
        nxt = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10200,
            is_full_tank=False,
            tank_level_before_pct="50",
            components=[_pump("20", "80", "E85")],
        )
        assert _d(nxt.json()["tank_ethanol_pct"]) == Decimal("50.00")
        # Typed as petrol, the same missed record is a tank fill and nulls the chain.
        r = await client.put(
            _url(vin, skipped.json()["id"]),
            headers=auth_headers,
            json={"fuel_type_used": "gasoline"},
        )
        assert r.status_code == 200, r.text
        got = await client.get(_url(vin, nxt.json()["id"]), headers=auth_headers)
        assert got.json()["tank_ethanol_pct"] is None

    async def test_missed_fill_without_amounts_on_a_petrol_car_nulls_the_chain(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "40")
        await _create(client, auth_headers, vin, components=[_pump("40", "20")])
        await _create(
            client, auth_headers, vin, date="2026-06-02", odometer_km=10100, missed_fillup=True
        )
        nxt = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10200,
            is_full_tank=False,
            tank_level_before_pct="50",
            components=[_pump("20", "80", "E85")],
        )
        assert nxt.json()["tank_ethanol_pct"] is None


@pytest_asyncio.fixture
async def gas_station(db_session: AsyncSession) -> AsyncIterator[Callable[..., Awaitable[int]]]:
    """Make an address-book entry (a gas station unless told otherwise); dropped afterwards."""
    ids: list[int] = []

    async def _make(category: str = "Gas Station") -> int:
        entry = AddressBookEntry(
            business_name=f"Pump {uuid.uuid4().hex[:8]}", category=category, source="manual"
        )
        db_session.add(entry)
        await db_session.commit()
        ids.append(entry.id)
        return entry.id

    yield _make
    await db_session.rollback()
    await db_session.execute(delete(AddressBookEntry).where(AddressBookEntry.id.in_(ids)))
    await db_session.commit()


async def _reading(
    client: AsyncClient, headers: dict[str, str], station: int, label: str, pct: str, read_on: str
) -> int:
    r = await client.post(
        f"/api/address-book/{station}/ethanol-readings",
        headers=headers,
        json={"pump_label": label, "read_on": read_on, "ethanol_pct": pct, "source": "tester"},
    )
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _plan_url(vin: str) -> str:
    return f"/api/vehicles/{vin}/fuel/blend-plan"


#: Everything typed: 60 L tank, 30 L at 10 %, pumps 85 / 10, target 40.
#: A = (60 x 40 - 30 x 10 - 30 x 10) / 75 = 24, B = 6.
TYPED_PLAN: dict[str, str] = {
    "target_pct": "40",
    "cap_l": "60",
    "current_l": "30",
    "current_pct": "10",
    "pump_a_pct": "85",
    "pump_b_pct": "10",
}


class TestBlendPlan:
    """POST /api/vehicles/{vin}/fuel/blend-plan (C06, C07, C12, C21, C22)."""

    async def test_typed_inputs(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await client.post(_plan_url(own_vehicle.vin), headers=auth_headers, json=TYPED_PLAN)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reachable"] is True
        assert (_d(body["fill_l"]), _d(body["pump_a_l"]), _d(body["pump_b_l"])) == (
            Decimal("30.000"),
            Decimal("24.000"),
            Decimal("6.000"),
        )
        assert _d(body["result_pct"]) == Decimal("40.00")
        assert {k: v["source"] for k, v in body["inputs_used"].items()} == {
            "target_pct": "request",
            "cap_l": "request",
            "current_l": "request",
            "current_pct": "request",
            "pump_a_pct": "request",
            "pump_b_pct": "request",
        }

    async def test_defaults_from_vehicle_tank_and_station(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        gas_station: Callable[..., Awaitable[int]],
    ) -> None:
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        fill = await _create(client, auth_headers, vin, components=[_pump("60", "10")])
        assert fill.status_code == 201, fill.text
        station = await gas_station()
        await _reading(client, auth_headers, station, "E85", "80", "2026-05-01")
        newest_e85 = await _reading(client, auth_headers, station, "E85", "70", "2026-06-01")
        e10 = await _reading(client, auth_headers, station, "E10", "10", "2026-04-01")
        r = await client.post(
            _plan_url(vin),
            headers=auth_headers,
            json={
                "target_pct": "35",
                "current_level_pct": "50",
                "station_id": station,
                "pump_a_label": "e85",
                "pump_b_label": "E10",
            },
        )
        assert r.status_code == 200, r.text
        body = r.json()
        # cap 60, 30 L at the tank's 10 %, pumps 70 / 10:
        # A = (2100 - 300 - 300) / 60 = 25, B = 5.
        assert (_d(body["pump_a_l"]), _d(body["pump_b_l"])) == (Decimal("25.000"), Decimal("5.000"))
        assert body["reachable"] is True
        used = body["inputs_used"]
        assert used["cap_l"]["source"] == "vehicle" and _d(used["cap_l"]["value"]) == 60
        assert used["current_l"]["source"] == "gauge"
        assert _d(used["current_l"]["value"]) == Decimal("30.000")
        assert used["current_pct"]["source"] == "tank_history"
        assert used["current_pct"]["fuel_record_id"] == fill.json()["id"]
        assert _d(used["current_pct"]["value"]) == Decimal("10.00")
        assert used["pump_a_pct"] == {
            "value": "70.00",
            "source": "station_reading",
            "fuel_record_id": None,
            "reading_id": newest_e85,
            "read_on": "2026-06-01",
        }
        assert used["pump_b_pct"]["reading_id"] == e10
        # A typed pump % wins over the reading.
        r = await client.post(
            _plan_url(vin),
            headers=auth_headers,
            json={
                "target_pct": "35",
                "current_level_pct": "50",
                "station_id": station,
                "pump_a_label": "E85",
                "pump_a_pct": "85",
                "pump_b_label": "E10",
            },
        )
        assert r.status_code == 200, r.text
        assert r.json()["inputs_used"]["pump_a_pct"]["source"] == "request"

    async def test_unreachable_target_fills_with_the_closer_pump(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        r = await client.post(
            _plan_url(own_vehicle.vin),
            headers=auth_headers,
            json={**TYPED_PLAN, "current_l": "0", "current_pct": "0", "target_pct": "90"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["reachable"] is False
        assert (_d(body["pump_a_l"]), _d(body["pump_b_l"])) == (Decimal("60.000"), Decimal("0.000"))
        assert _d(body["closest_pct"]) == Decimal("85.00") == _d(body["result_pct"])

    async def test_writes_nothing(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        db_session: AsyncSession,
    ) -> None:
        r = await client.post(_plan_url(own_vehicle.vin), headers=auth_headers, json=TYPED_PLAN)
        assert r.status_code == 200, r.text
        count = await db_session.execute(
            select(func.count()).select_from(FuelRecord).where(FuelRecord.vin == own_vehicle.vin)
        )
        assert count.scalar_one() == 0

    @pytest.mark.parametrize(
        ("label", "change", "named"),
        [
            ("no capacity anywhere", {"cap_l": None}, "cap_l"),
            ("no current level", {"current_l": None}, "current_level_pct or current_l"),
            ("no tank % and no history", {"current_pct": None}, "current_pct"),
            ("no pump A %", {"pump_a_pct": None}, "pump_a_pct"),
            ("no pump B %", {"pump_b_pct": None}, "pump_b_pct"),
        ],
    )
    async def test_missing_input_is_named(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        label: str,
        change: dict[str, None],
        named: str,
    ) -> None:
        body = {k: v for k, v in {**TYPED_PLAN, **change}.items() if v is not None}
        r = await client.post(_plan_url(own_vehicle.vin), headers=auth_headers, json=body)
        assert r.status_code == 422, f"{label}: {r.text}"
        assert named in r.json()["detail"], f"{label}: {r.text}"

    async def test_null_tank_history_is_missing_current_pct(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        # The newest fill has no entered E%, so its tank % is null (C10).
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        r = await _create(client, auth_headers, vin, liters="40.000", cost="40.00")
        assert r.status_code == 201, r.text
        body = {k: v for k, v in TYPED_PLAN.items() if k != "current_pct"}
        r = await client.post(_plan_url(vin), headers=auth_headers, json=body)
        assert r.status_code == 422, r.text
        assert "current_pct" in r.json()["detail"]

    async def test_current_pct_default_prefers_the_sensor_reading(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """C06 r5: confirmed (source sensor) first, then computed (tank_history), else 422."""
        vin = own_vehicle.vin
        await _set_capacity(client, auth_headers, vin, "60")
        body = {k: v for k, v in TYPED_PLAN.items() if k != "current_pct"}
        # First fill with fuel left: nothing computed, nothing confirmed -> 422.
        fill = await _create(client, auth_headers, vin, components=[_pump("30", "10")])
        r = await client.post(_plan_url(vin), headers=auth_headers, json=body)
        assert r.status_code == 422 and "current_pct" in r.json()["detail"], r.text
        # A sensor reading on it: the default, source sensor.
        r = await client.put(
            _url(vin, fill.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": "10"},
        )
        assert r.status_code == 200, r.text
        r = await client.post(_plan_url(vin), headers=auth_headers, json=body)
        assert r.status_code == 200, r.text
        used = r.json()["inputs_used"]["current_pct"]
        assert used["source"] == "sensor" and used["fuel_record_id"] == fill.json()["id"]
        assert _d(used["value"]) == Decimal("10.00")
        # 30 L at 10 typed in the body: A = 24, B = 6 as with everything typed.
        assert (_d(r.json()["pump_a_l"]), _d(r.json()["pump_b_l"])) == (
            Decimal("24.000"),
            Decimal("6.000"),
        )
        # A newer fill computed from it: source tank_history, its computed value.
        # 30 L at 50 onto 30 L at 10 -> 30.
        newer = await _create(
            client,
            auth_headers,
            vin,
            date="2026-06-03",
            odometer_km=10300,
            components=[_pump("30", "50", "OTHER")],
        )
        r = await client.post(_plan_url(vin), headers=auth_headers, json=body)
        used = r.json()["inputs_used"]["current_pct"]
        assert used["source"] == "tank_history" and used["fuel_record_id"] == newer.json()["id"]
        assert _d(used["value"]) == Decimal("30.00")
        # The sensor on the newest fill wins over its computed value.
        await client.put(
            _url(vin, newer.json()["id"]),
            headers=auth_headers,
            json={"tank_ethanol_confirmed_pct": "31.5"},
        )
        r = await client.post(_plan_url(vin), headers=auth_headers, json=body)
        used = r.json()["inputs_used"]["current_pct"]
        assert used["source"] == "sensor" and _d(used["value"]) == Decimal("31.50")
        # A typed current % still wins.
        r = await client.post(_plan_url(vin), headers=auth_headers, json=TYPED_PLAN)
        assert r.json()["inputs_used"]["current_pct"]["source"] == "request"

    async def test_reachable_within_the_tolerance_at_an_endpoint(
        self, client: AsyncClient, auth_headers: dict[str, str], own_vehicle: Vehicle
    ) -> None:
        """C07 r5 (F10): all-A gives 47.50 for a 47.51 target: reachable, like equal pumps."""
        r = await client.post(
            _plan_url(own_vehicle.vin),
            headers=auth_headers,
            json={**TYPED_PLAN, "target_pct": "47.51"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert (body["reachable"], _d(body["result_pct"])) == (True, Decimal("47.50"))
        assert _d(body["pump_a_l"]) == Decimal("30.000")

    async def test_station_without_a_reading_for_the_label_is_missing(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        gas_station: Callable[..., Awaitable[int]],
    ) -> None:
        station = await gas_station()
        await _reading(client, auth_headers, station, "E85", "70", "2026-06-01")
        body = {k: v for k, v in TYPED_PLAN.items() if k not in {"pump_a_pct", "pump_b_pct"}}
        r = await client.post(
            _plan_url(own_vehicle.vin),
            headers=auth_headers,
            json={**body, "station_id": station, "pump_a_label": "E85", "pump_b_label": "E15"},
        )
        assert r.status_code == 422, r.text
        assert r.json()["detail"] == "Missing: pump_b_pct"

    @pytest.mark.parametrize(
        ("label", "change"),
        [
            ("target over 100", {"target_pct": "100.01"}),
            ("target below 0", {"target_pct": "-1"}),
            ("pump % over 100", {"pump_a_pct": "101"}),
            ("current % below 0", {"current_pct": "-0.5"}),
            ("gauge over 100", {"current_l": None, "current_level_pct": "101"}),
            ("capacity 0", {"cap_l": "0"}),
            ("capacity negative", {"cap_l": "-60"}),
            ("current over capacity", {"current_l": "60.001"}),
            ("level and litres both", {"current_level_pct": "50"}),
            ("unknown pump label", {"pump_a_label": "E50"}),
        ],
    )
    async def test_bad_input_is_422(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        label: str,
        change: dict[str, str | None],
    ) -> None:
        body = {k: v for k, v in {**TYPED_PLAN, **change}.items() if v is not None}
        r = await client.post(_plan_url(own_vehicle.vin), headers=auth_headers, json=body)
        assert r.status_code == 422, f"{label}: {r.status_code} {r.text}"

    async def test_station_errors(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        own_vehicle: Vehicle,
        gas_station: Callable[..., Awaitable[int]],
    ) -> None:
        vin = own_vehicle.vin  # read before a 422 rolls the session back
        not_station = await gas_station(category="Mechanic")
        r = await client.post(
            _plan_url(vin),
            headers=auth_headers,
            json={**TYPED_PLAN, "station_id": not_station},
        )
        assert r.status_code == 422, r.text
        r = await client.post(
            _plan_url(vin),
            headers=auth_headers,
            json={**TYPED_PLAN, "station_id": 987654321},
        )
        assert r.status_code == 404, r.text

    async def test_read_share_may_plan(
        self,
        client: AsyncClient,
        owned_vehicle: Vehicle,
        reader_headers: dict[str, str],
        unrelated_headers: dict[str, str],
    ) -> None:
        """C22: no write, so read access is enough; a stranger is refused."""
        url = _plan_url(owned_vehicle.vin)
        r = await client.post(url, headers=reader_headers, json=TYPED_PLAN)
        assert r.status_code == 200, r.text
        r = await client.post(url, headers=unrelated_headers, json=TYPED_PLAN)
        assert r.status_code in (403, 404), r.text
