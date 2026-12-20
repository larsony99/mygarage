"""Blended fill-ups: fuel_record_components on create, edit and read (C01-C04, C14, C17, C20, C22, C24).

The parent fuel_records row keeps the fill-up totals, computed by the service
from the components (C02), so every economy reader stays unchanged (C14).
"""

import uuid
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.fuel import ETHANOL_PUMP_LABELS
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
