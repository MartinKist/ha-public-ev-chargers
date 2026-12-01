"""Parser, client and status evaluation (no Home Assistant instance needed)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.public_ev_chargers.api import (
    OcpdbClient,
    OcpdbConnectionError,
    OcpdbNotFoundError,
    OcpdbResponseError,
    Source,
    parse_location,
)
from custom_components.public_ev_chargers.const import API_BASE_URL, ChargePointState
from custom_components.public_ev_chargers.status import (
    evaluate_location,
    is_source_outdated,
)

from .conftest import load_fixture

NOW = datetime.fromisoformat("2026-12-01T15:30:00+00:00")
STALE = timedelta(hours=72)
ACTIVE_SOURCE = {
    "datex2_e_clearing_net": Source(
        uid="datex2_e_clearing_net",
        name="e-clearing.net",
        realtime_status="ACTIVE",
        realtime_data_updated_at=NOW - timedelta(minutes=5),
    )
}


def test_parse_recorded_location() -> None:
    """The recorded SWM location parses into two charge points."""
    location = parse_location(load_fixture("location_361596.json"))
    assert location.id == "361596"
    assert location.title == "Gronsdorfer Straße 2, München"
    assert location.full_address == "Gronsdorfer Straße 2, 81825 München"
    assert location.operator == "SWM Versorgungs GmbH"
    assert location.latitude == pytest.approx(48.123986)
    assert [cp.key for cp in location.charge_points] == ["CO_5857", "CO_5858"]
    assert [cp.evse_id for cp in location.charge_points] == [
        "DELISECO5857",
        "DELISECO5858",
    ]
    assert location.charge_points[0].max_power_kw == 22.1
    assert location.charge_points[0].connectors[0].standard == "IEC_62196_T2"
    assert location.has_realtime


def test_removed_charge_points_are_dropped() -> None:
    """REMOVED charge points are not part of the location but remembered."""
    payload = load_fixture("location_361596.json")
    payload["evses"][1]["status"] = "REMOVED"
    location = parse_location(payload)
    assert [cp.key for cp in location.charge_points] == ["CO_5857"]
    assert location.removed_keys == {"CO_5858"}


def test_uid_is_used_without_original_uid() -> None:
    """Fall back to the OCPDB uid as key."""
    payload = load_fixture("location_361596.json")
    del payload["evses"][0]["original_uid"]
    location = parse_location(payload)
    assert location.charge_points[0].key == "262881373"


def test_location_without_id_is_rejected() -> None:
    """A location without id cannot be used."""
    with pytest.raises(OcpdbResponseError):
        parse_location({"evses": []})


def test_fresh_live_data() -> None:
    """Fresh AVAILABLE / BLOCKED map straight through."""
    status = evaluate_location(
        parse_location(load_fixture("location_361596.json")), ACTIVE_SOURCE, NOW, STALE
    )
    states = {key: cp.state for key, cp in status.charge_points.items()}
    assert states == {
        "CO_5857": ChargePointState.AVAILABLE,
        "CO_5858": ChargePointState.BLOCKED,
    }
    assert status.available_count == 1
    assert not status.realtime_data_outdated
    assert status.status_last_updated == datetime.fromisoformat(
        "2026-12-01T14:40:27+00:00"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CHARGING", ChargePointState.CHARGING),
        ("RESERVED", ChargePointState.RESERVED),
        ("OUTOFORDER", ChargePointState.OUT_OF_ORDER),
        ("INOPERATIVE", ChargePointState.OUT_OF_ORDER),
        ("UNKNOWN", ChargePointState.UNKNOWN),
        ("PLANNED", ChargePointState.UNKNOWN),
        ("SOMETHING_NEW", ChargePointState.UNKNOWN),
    ],
)
def test_status_mapping(raw: str, expected: ChargePointState) -> None:
    """Raw statuses map to the normalized enum."""
    payload = load_fixture("location_361596.json")
    payload["evses"][0]["status"] = raw
    status = evaluate_location(parse_location(payload), ACTIVE_SOURCE, NOW, STALE)
    assert status.charge_points["CO_5857"].state == expected


def test_all_unknown_is_never_zero() -> None:
    """If no charge point has a known state, the count is unknown, not 0."""
    payload = load_fixture("location_361596.json")
    for evse in payload["evses"]:
        evse["status"] = "UNKNOWN"
    status = evaluate_location(parse_location(payload), ACTIVE_SOURCE, NOW, STALE)
    assert status.available_count is None


def test_old_status_becomes_unknown() -> None:
    """An AVAILABLE status older than the threshold is not trusted."""
    payload = load_fixture("location_361596.json")
    payload["evses"][0]["status_last_updated"] = "2026-11-20T10:00:00Z"
    status = evaluate_location(parse_location(payload), ACTIVE_SOURCE, NOW, STALE)
    cp = status.charge_points["CO_5857"]
    assert cp.state == ChargePointState.UNKNOWN
    assert cp.realtime_data_outdated
    assert status.realtime_data_outdated
    assert status.outdated_count == 1
    # The other charge point is still known (BLOCKED), so the count is 0, not None.
    assert status.available_count == 0


def test_stale_check_can_be_disabled() -> None:
    """With threshold 0 (None) an old status is trusted."""
    payload = load_fixture("location_361596.json")
    payload["evses"][0]["status_last_updated"] = "2026-11-20T10:00:00Z"
    status = evaluate_location(parse_location(payload), ACTIVE_SOURCE, NOW, None)
    assert status.charge_points["CO_5857"].state == ChargePointState.AVAILABLE


def test_missing_timestamp_is_outdated() -> None:
    """A live status without timestamp cannot be verified."""
    payload = load_fixture("location_361596.json")
    del payload["evses"][0]["status_last_updated"]
    status = evaluate_location(parse_location(payload), ACTIVE_SOURCE, NOW, STALE)
    assert status.charge_points["CO_5857"].state == ChargePointState.UNKNOWN


def test_static_source_is_unknown() -> None:
    """STATIC (register data without realtime) is unknown and outdated."""
    payload = load_fixture("location_361596.json")
    for evse in payload["evses"]:
        evse["status"] = "STATIC"
    location = parse_location(payload)
    assert not location.has_realtime
    status = evaluate_location(location, ACTIVE_SOURCE, NOW, STALE)
    assert status.available_count is None
    assert status.realtime_data_outdated


@pytest.mark.parametrize(
    ("source", "outdated"),
    [
        (None, False),
        (Source("s", None, "ACTIVE", NOW - timedelta(hours=1)), False),
        (Source("s", None, "FAILED", NOW - timedelta(hours=1)), True),
        (Source("s", None, "PROVISIONED", None), True),
        (Source("s", None, "ACTIVE", None), True),
        (Source("s", None, "ACTIVE", NOW - timedelta(days=4)), True),
    ],
)
def test_source_outdated(source: Source | None, outdated: bool) -> None:
    """A source whose realtime feed is down makes all its data unknown."""
    assert is_source_outdated(source, NOW, STALE) is outdated


def test_failed_source_hides_available() -> None:
    """Fresh AVAILABLE from a failed source feed is still unknown."""
    sources = {
        "datex2_e_clearing_net": Source(
            "datex2_e_clearing_net", None, "FAILED", NOW - timedelta(minutes=5)
        )
    }
    status = evaluate_location(
        parse_location(load_fixture("location_361596.json")), sources, NOW, STALE
    )
    assert status.source_outdated
    assert status.available_count is None


async def test_client_get_location(aioclient_mock, hass) -> None:
    """Client fetches and parses a location."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    aioclient_mock.get(
        f"{API_BASE_URL}/locations/361596", json=load_fixture("location_361596.json")
    )
    client = OcpdbClient(async_get_clientsession(hass))
    location = await client.get_location("361596")
    assert location.id == "361596"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 404}, OcpdbNotFoundError),
        ({"status": 503}, OcpdbConnectionError),
        ({"exc": TimeoutError()}, OcpdbConnectionError),
        ({"text": "not json"}, OcpdbResponseError),
    ],
)
async def test_client_errors(aioclient_mock, hass, kwargs, error) -> None:
    """HTTP and network errors map to client exceptions."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    aioclient_mock.get(f"{API_BASE_URL}/locations/1", **kwargs)
    client = OcpdbClient(async_get_clientsession(hass))
    with pytest.raises(error):
        await client.get_location("1")


async def test_client_search_params(aioclient_mock, hass) -> None:
    """Search passes only the given parameters."""
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    aioclient_mock.get(
        f"{API_BASE_URL}/locations", json=load_fixture("search_results.json")
    )
    client = OcpdbClient(async_get_clientsession(hass))
    locations = await client.search_locations(
        latitude=48.12, longitude=11.64, radius=500
    )
    assert len(locations) == 3
    url = aioclient_mock.mock_calls[0][1]
    assert url.query["lat"] == "48.12"
    assert url.query["radius"] == "500"
    assert "address" not in url.query
