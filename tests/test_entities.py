"""Entities created for a location and their behaviour on errors."""

from __future__ import annotations

import copy
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.public_ev_chargers.const import API_BASE_URL

from .conftest import LOCATION_ID, load_fixture, make_entry, setup_entry

COUNT = "sensor.location_361596_available_charge_points"
AVAILABLE = "binary_sensor.location_361596_available"
OUTDATED = "binary_sensor.location_361596_realtime_data_outdated"
LAST_UPDATED = "sensor.location_361596_status_last_updated"
CP1 = "sensor.location_361596_charge_point_deliseco5857"
CP2 = "sensor.location_361596_charge_point_deliseco5858"


def _remock(aioclient_mock: AiohttpClientMocker, **kwargs: Any) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(f"{API_BASE_URL}/locations/{LOCATION_ID}", **kwargs)
    aioclient_mock.get(f"{API_BASE_URL}/sources", json=load_fixture("sources.json"))


async def _tick(hass: HomeAssistant, freezer) -> None:
    freezer.tick(timedelta(seconds=121))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_entities_from_recorded_data(hass: HomeAssistant, mock_api) -> None:
    """One device with count, availability, per charge point and diagnostics."""
    entry = make_entry()
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    count = hass.states.get(COUNT)
    assert count.state == "1"
    assert count.attributes["address"] == "Gronsdorfer Straße 2, 81825 München"
    assert count.attributes["operator"] == "SWM Versorgungs GmbH"
    assert count.attributes["latitude"] == 48.123986
    assert count.attributes["total_charge_points"] == 2
    assert count.attributes["blocked_count"] == 1
    assert count.attributes["connector_standards"] == ["IEC_62196_T2"]
    assert count.attributes["realtime_data_outdated"] is False
    assert count.attributes["navigation_url"].endswith("48.123986,11.644533")
    assert "MobiData BW" in count.attributes["attribution"]

    assert hass.states.get(AVAILABLE).state == STATE_ON
    assert hass.states.get(AVAILABLE).attributes["available_charge_points"] == 1
    assert hass.states.get(OUTDATED).state == STATE_OFF
    assert hass.states.get(LAST_UPDATED).state == "2026-12-01T14:40:27+00:00"

    cp1 = hass.states.get(CP1)
    assert cp1.state == "available"
    assert cp1.attributes["evse_id"] == "DELISECO5857"
    assert cp1.attributes["max_power_kw"] == 22.1
    assert cp1.attributes["options"] == [
        "available",
        "charging",
        "blocked",
        "reserved",
        "out_of_order",
        "unknown",
    ]
    assert hass.states.get(CP2).state == "blocked"

    registry = er.async_get(hass)
    assert registry.async_get(CP1).unique_id == "361596_evse_CO_5857"


async def test_api_down_is_unavailable_not_zero(
    hass: HomeAssistant, mock_api, freezer
) -> None:
    """When the API fails, entities become unavailable, and recover later."""
    await setup_entry(hass, make_entry())
    _remock(mock_api, exc=TimeoutError())
    await _tick(hass, freezer)
    for entity_id in (COUNT, AVAILABLE, CP1, OUTDATED):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE

    _remock(mock_api, json=load_fixture("location_361596.json"))
    await _tick(hass, freezer)
    assert hass.states.get(COUNT).state == "1"


async def test_setup_retries_when_api_down(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """The first refresh failing defers setup."""
    aioclient_mock.get(f"{API_BASE_URL}/locations/{LOCATION_ID}", status=503)
    entry = make_entry()
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_unknown_is_never_available(
    hass: HomeAssistant, mock_api, location_payload
) -> None:
    """All UNKNOWN: count and availability are unknown, not 0 / off."""
    payload = copy.deepcopy(location_payload)
    for evse in payload["evses"]:
        evse["status"] = "UNKNOWN"
    _remock(mock_api, json=payload)
    await setup_entry(hass, make_entry())
    assert hass.states.get(COUNT).state == STATE_UNKNOWN
    assert hass.states.get(AVAILABLE).state == STATE_UNKNOWN
    assert hass.states.get(CP1).state == "unknown"


async def test_outdated_available_is_unknown(
    hass: HomeAssistant, mock_api, location_payload
) -> None:
    """An AVAILABLE status older than the threshold is shown as unknown."""
    payload = copy.deepcopy(location_payload)
    payload["evses"][0]["status_last_updated"] = "2026-11-01T00:00:00Z"
    _remock(mock_api, json=payload)
    await setup_entry(hass, make_entry(stale_after_hours=72))
    assert hass.states.get(CP1).state == "unknown"
    assert hass.states.get(CP1).attributes["realtime_data_outdated"] is True
    assert hass.states.get(COUNT).state == "0"
    assert hass.states.get(AVAILABLE).state == STATE_OFF
    assert hass.states.get(OUTDATED).state == STATE_ON


async def test_removed_charge_point_is_hidden(
    hass: HomeAssistant, mock_api, location_payload, freezer
) -> None:
    """REMOVED charge points get no entity; existing ones are removed."""
    await setup_entry(hass, make_entry())
    assert hass.states.get(CP2) is not None

    payload = copy.deepcopy(location_payload)
    payload["evses"][1]["status"] = "REMOVED"
    _remock(mock_api, json=payload)
    await _tick(hass, freezer)

    assert hass.states.get(CP2) is None
    assert er.async_get(hass).async_get(CP2) is None
    assert hass.states.get(COUNT).attributes["total_charge_points"] == 1


async def test_new_charge_point_is_added(
    hass: HomeAssistant, mock_api, location_payload, freezer
) -> None:
    """A charge point that appears later gets an entity without reload."""
    await setup_entry(hass, make_entry())
    payload = copy.deepcopy(location_payload)
    extra = copy.deepcopy(payload["evses"][0])
    extra |= {"uid": "1", "original_uid": "CO_9999", "evse_id": "DELISECO9999"}
    payload["evses"].append(extra)
    _remock(mock_api, json=payload)
    await _tick(hass, freezer)
    assert hass.states.get(
        "sensor.location_361596_charge_point_deliseco9999"
    ).state == ("available")


async def test_one_failing_location_keeps_others(hass: HomeAssistant, mock_api) -> None:
    """A location that fails is unavailable, the other one keeps working."""
    mock_api.get(f"{API_BASE_URL}/locations/42", status=404)
    await setup_entry(hass, make_entry(location_ids=(LOCATION_ID, "42")))
    assert hass.states.get(COUNT).state == "1"
    assert hass.states.get("binary_sensor.location_42_available").state == (
        STATE_UNAVAILABLE
    )


async def test_sources_failure_is_not_fatal(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, location_payload
) -> None:
    """Without the source list, per charge point checks still work."""
    aioclient_mock.get(f"{API_BASE_URL}/locations/{LOCATION_ID}", json=location_payload)
    aioclient_mock.get(f"{API_BASE_URL}/sources", status=500)
    await setup_entry(hass, make_entry())
    assert hass.states.get(COUNT).state == "1"


async def test_failed_source_feed_is_unknown(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, location_payload
) -> None:
    """If the source's realtime feed is not ACTIVE, nothing is available."""
    sources = load_fixture("sources.json")
    for source in sources["items"]:
        if source["uid"] == "datex2_e_clearing_net":
            source["realtime_status"] = "FAILED"
    aioclient_mock.get(f"{API_BASE_URL}/locations/{LOCATION_ID}", json=location_payload)
    aioclient_mock.get(f"{API_BASE_URL}/sources", json=sources)
    await setup_entry(hass, make_entry())
    assert hass.states.get(AVAILABLE).state == STATE_UNKNOWN
    assert hass.states.get(OUTDATED).attributes["source_realtime_outdated"] is True
