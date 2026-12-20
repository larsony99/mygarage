"""Ethanol readings at address-book gas stations (C11)."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AddressBookEntry, StationEthanolReading

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def make_entry(db_session: AsyncSession) -> AsyncIterator[Callable[..., Awaitable[int]]]:
    """Make an address-book entry (a gas station unless told otherwise); dropped afterwards."""
    ids: list[int] = []

    async def _make(category: str = "Gas Station", poi_category: str | None = None) -> int:
        entry = AddressBookEntry(
            business_name=f"Pump {uuid.uuid4().hex[:8]}",
            category=category,
            poi_category=poi_category,
            source="manual",
        )
        db_session.add(entry)
        await db_session.commit()
        ids.append(entry.id)
        return entry.id

    yield _make
    await db_session.rollback()
    await db_session.execute(delete(AddressBookEntry).where(AddressBookEntry.id.in_(ids)))
    await db_session.commit()


def _url(entry_id: int, reading_id: int | None = None) -> str:
    base = f"/api/address-book/{entry_id}/ethanol-readings"
    return base if reading_id is None else f"{base}/{reading_id}"


def _reading(**fields: Any) -> dict[str, Any]:
    return {
        "pump_label": "E85",
        "read_on": "2026-06-01",
        "ethanol_pct": "72.5",
        "source": "tester",
        **fields,
    }


async def test_crud(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
    test_user: dict[str, Any],
) -> None:
    station = await make_entry()
    r = await client.post(_url(station), headers=auth_headers, json=_reading(notes="pump 4"))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["address_book_id"] == station
    assert body["pump_label"] == "E85"
    assert body["read_on"] == "2026-06-01"
    assert body["ethanol_pct"] == "72.50"
    assert body["source"] == "tester"
    assert body["notes"] == "pump 4"
    assert body["created_by_user_id"] == test_user["id"]

    listed = await client.get(_url(station), headers=auth_headers)
    assert listed.status_code == 200, listed.text
    assert [x["id"] for x in listed.json()["readings"]] == [body["id"]]
    assert listed.json()["total"] == 1

    r = await client.delete(_url(station, body["id"]), headers=auth_headers)
    assert r.status_code == 204, r.text
    listed = await client.get(_url(station), headers=auth_headers)
    assert listed.json()["readings"] == []


async def test_newest_first_with_a_same_day_tie_and_label_filter(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
) -> None:
    station = await make_entry()
    ids: dict[str, int] = {}
    for name, fields in {
        "old": {"read_on": "2026-05-01"},
        "tie_first": {"read_on": "2026-06-01"},
        "tie_second": {"read_on": "2026-06-01", "ethanol_pct": "69"},
        "e10": {"read_on": "2026-07-01", "pump_label": "e10", "ethanol_pct": "9.8"},
    }.items():
        r = await client.post(_url(station), headers=auth_headers, json=_reading(**fields))
        assert r.status_code == 201, r.text
        ids[name] = r.json()["id"]

    listed = (await client.get(_url(station), headers=auth_headers)).json()["readings"]
    assert [x["id"] for x in listed] == [
        ids["e10"],
        ids["tie_second"],
        ids["tie_first"],
        ids["old"],
    ]

    e85 = await client.get(_url(station), headers=auth_headers, params={"pump_label": "E85"})
    assert [x["id"] for x in e85.json()["readings"]] == [
        ids["tie_second"],
        ids["tie_first"],
        ids["old"],
    ]

    newest = await client.get(
        _url(station), headers=auth_headers, params={"pump_label": "E85", "newest": "true"}
    )
    assert [x["id"] for x in newest.json()["readings"]] == [ids["tie_second"]]
    assert newest.json()["readings"][0]["ethanol_pct"] == "69.00"

    per_label = await client.get(_url(station), headers=auth_headers, params={"newest": "true"})
    assert [x["id"] for x in per_label.json()["readings"]] == [ids["e10"], ids["tie_second"]]

    none_yet = await client.get(
        _url(station), headers=auth_headers, params={"pump_label": "E15", "newest": "true"}
    )
    assert none_yet.json()["readings"] == []

    bad = await client.get(_url(station), headers=auth_headers, params={"pump_label": "E50"})
    assert bad.status_code == 422, bad.text


async def test_404s(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
) -> None:
    station = await make_entry()
    other = await make_entry()
    r = await client.post(_url(station), headers=auth_headers, json=_reading())
    reading_id = r.json()["id"]

    # A reading that belongs to another entry.
    r = await client.delete(_url(other, reading_id), headers=auth_headers)
    assert r.status_code == 404, r.text
    # Still there.
    listed = await client.get(_url(station), headers=auth_headers)
    assert [x["id"] for x in listed.json()["readings"]] == [reading_id]

    missing = 2_000_000_000
    assert (await client.get(_url(missing), headers=auth_headers)).status_code == 404
    assert (
        await client.post(_url(missing), headers=auth_headers, json=_reading())
    ).status_code == 404
    assert (await client.delete(_url(station, missing), headers=auth_headers)).status_code == 404


async def test_poi_gas_station_counts(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
) -> None:
    station = await make_entry(category=None, poi_category="gas_station")
    r = await client.post(_url(station), headers=auth_headers, json=_reading())
    assert r.status_code == 201, r.text


async def test_not_a_station_is_422(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
) -> None:
    shop = await make_entry(category="service")
    r = await client.post(_url(shop), headers=auth_headers, json=_reading())
    assert r.status_code == 422, r.text
    assert (await client.get(_url(shop), headers=auth_headers)).status_code == 422


@pytest.mark.parametrize(
    "bad",
    [
        {"ethanol_pct": "100.5"},
        {"ethanol_pct": "-1"},
        {"ethanol_pct": "10.123"},
        {"pump_label": "E50"},
        {"pump_label": ""},
        {"source": "guess"},
        {"read_on": "not a date"},
    ],
)
async def test_invalid_fields_are_422(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
    bad: dict[str, Any],
) -> None:
    station = await make_entry()
    r = await client.post(_url(station), headers=auth_headers, json=_reading(**bad))
    assert r.status_code == 422, f"{bad}: {r.text}"


async def test_deleting_the_station_deletes_its_readings(
    client: AsyncClient,
    auth_headers: dict[str, str],
    make_entry: Callable[..., Awaitable[int]],
    db_session: AsyncSession,
) -> None:
    station = await make_entry()
    for day in ("2026-06-01", "2026-06-02"):
        r = await client.post(_url(station), headers=auth_headers, json=_reading(read_on=day))
        assert r.status_code == 201, r.text
    r = await client.delete(f"/api/address-book/{station}", headers=auth_headers)
    assert r.status_code == 204, r.text
    count = await db_session.execute(
        select(func.count())
        .select_from(StationEthanolReading)
        .where(StationEthanolReading.address_book_id == station)
    )
    assert count.scalar_one() == 0


async def test_auth_off_stores_no_creator(
    client: AsyncClient,
    make_entry: Callable[..., Awaitable[int]],
    set_auth_mode: Callable[[str], Awaitable[None]],
) -> None:
    station = await make_entry()
    await set_auth_mode("none")
    r = await client.post(_url(station), json=_reading())
    assert r.status_code == 201, r.text
    assert r.json()["created_by_user_id"] is None


async def test_signed_out_is_401_when_auth_is_on(
    client: AsyncClient,
    make_entry: Callable[..., Awaitable[int]],
) -> None:
    station = await make_entry()
    assert (await client.get(_url(station))).status_code == 401
    assert (await client.post(_url(station), json=_reading())).status_code == 401
