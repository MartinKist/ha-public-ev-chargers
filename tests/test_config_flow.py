"""Config flow, options flow and location subentry flow."""

from __future__ import annotations

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.public_ev_chargers.const import (
    API_BASE_URL,
    CONF_LOCATION_ID,
    CONF_SCAN_INTERVAL,
    CONF_STALE_AFTER_HOURS,
    DOMAIN,
    SUBENTRY_TYPE_LOCATION,
)

from .conftest import LOCATION_ID, load_fixture, make_entry, setup_entry


async def test_user_flow_creates_entry(hass: HomeAssistant) -> None:
    """The main entry only stores the polling options."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 90, CONF_STALE_AFTER_HOURS: 48}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {}
    assert result["options"] == {CONF_SCAN_INTERVAL: 90, CONF_STALE_AFTER_HOURS: 48}


async def test_single_instance(hass: HomeAssistant, mock_api) -> None:
    """Only one entry is allowed; locations are subentries."""
    await setup_entry(hass, make_entry())
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "single_instance_allowed"


async def test_options_flow(hass: HomeAssistant, mock_api) -> None:
    """Options can be changed and are applied by a reload."""
    entry = make_entry()
    await setup_entry(hass, entry)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_SCAN_INTERVAL: 300, CONF_STALE_AFTER_HOURS: 0}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options == {CONF_SCAN_INTERVAL: 300, CONF_STALE_AFTER_HOURS: 0}
    assert entry.runtime_data.stale_after is None


async def _start_subentry_flow(hass: HomeAssistant, entry_id: str) -> dict:
    return await hass.config_entries.subentries.async_init(
        (entry_id, SUBENTRY_TYPE_LOCATION), context={"source": SOURCE_USER}
    )


async def test_add_location_by_id(hass: HomeAssistant, mock_api) -> None:
    """A location can be added directly by its id."""
    entry = make_entry(location_ids=())
    await setup_entry(hass, entry)

    result = await _start_subentry_flow(hass, entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "by_id"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: f" {LOCATION_ID} "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Gronsdorfer Straße 2, München"
    assert result["data"] == {CONF_LOCATION_ID: LOCATION_ID}
    await hass.async_block_till_done()

    # The reload after adding the subentry creates the entities.
    assert hass.states.get("binary_sensor.gronsdorfer_strasse_2_munchen_available")


async def test_add_location_by_id_errors(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    """Unknown ids and API errors are shown in the form."""
    entry = make_entry(location_ids=())
    await setup_entry(hass, entry)
    aioclient_mock.get(f"{API_BASE_URL}/locations/404", status=404)
    aioclient_mock.get(f"{API_BASE_URL}/locations/500", status=500)

    result = await _start_subentry_flow(hass, entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "by_id"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: "404"}
    )
    assert result["errors"] == {"base": "location_not_found"}
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: "500"}
    )
    assert result["errors"] == {"base": "cannot_connect"}


async def test_add_location_twice(hass: HomeAssistant, mock_api) -> None:
    """The same location cannot be added twice."""
    entry = make_entry()
    await setup_entry(hass, entry)
    result = await _start_subentry_flow(hass, entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "by_id"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: LOCATION_ID}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_search_address_and_select(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api
) -> None:
    """Address search lists only live locations, sorted, and adds the pick."""
    entry = make_entry(location_ids=())
    await setup_entry(hass, entry)
    aioclient_mock.get(
        f"{API_BASE_URL}/locations", json=load_fixture("search_results.json")
    )

    result = await _start_subentry_flow(hass, entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "search_address"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"include_static": False}
    )
    assert result["errors"] == {"base": "missing_search_term"}

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"address": "Gronsdorfer", "include_static": False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "select"
    options = result["data_schema"].schema[CONF_LOCATION_ID].config["options"]
    # Static-only (bnetza) and all-REMOVED locations are hidden.
    assert [o["value"] for o in options] == [LOCATION_ID]
    assert "live" in options[0]["label"]
    assert result["description_placeholders"] == {"count": "1", "total": "1"}

    query = aioclient_mock.mock_calls[-1][1].query
    assert query["address"] == "Gronsdorfer"
    assert "city" not in query
    # Sources without active realtime feed (e.g. the BNetzA register) are excluded.
    assert "bnetza_api" in query["exclude_source_uids"].split(",")
    assert "datex2_e_clearing_net" not in query["exclude_source_uids"]

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {CONF_LOCATION_ID: LOCATION_ID}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["unique_id"] == LOCATION_ID


async def test_search_map_including_static(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api
) -> None:
    """Map search can include static-only locations, sorted by distance."""
    entry = make_entry(location_ids=())
    await setup_entry(hass, entry)
    aioclient_mock.get(
        f"{API_BASE_URL}/locations", json=load_fixture("search_results.json")
    )
    result = await _start_subentry_flow(hass, entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "search_map"}
    )
    assert result["step_id"] == "search_map"
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "location": {"latitude": 48.123986, "longitude": 11.644533, "radius": 300},
            "include_static": True,
        },
    )
    assert result["step_id"] == "select"
    options = result["data_schema"].schema[CONF_LOCATION_ID].config["options"]
    values = [o["value"] for o in options]
    assert values[0] == LOCATION_ID
    assert len(values) == 2
    assert "no live status" in options[1]["label"]
    query = aioclient_mock.mock_calls[-1][1].query
    assert query["radius"] == "300"
    assert "exclude_source_uids" not in query
    assert int(query["limit"]) > 50


async def test_search_no_results(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, mock_api
) -> None:
    """An empty result shows an error and keeps the form."""
    entry = make_entry(location_ids=())
    await setup_entry(hass, entry)
    aioclient_mock.get(
        f"{API_BASE_URL}/locations", json={"items": [], "total_count": 0}
    )
    result = await _start_subentry_flow(hass, entry.entry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"next_step_id": "search_map"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {
            "location": {"latitude": 1.0, "longitude": 1.0, "radius": 100},
            "include_static": False,
        },
    )
    assert result["step_id"] == "search_map"
    assert result["errors"] == {"base": "no_results"}


async def test_remove_location_removes_device(hass: HomeAssistant, mock_api) -> None:
    """Deleting a location subentry removes its device and entities."""
    from homeassistant.helpers import device_registry as dr

    entry = make_entry()
    await setup_entry(hass, entry)
    device_registry = dr.async_get(hass)
    assert device_registry.async_get_device_by_identifier(
        (DOMAIN, LOCATION_ID), entry.entry_id
    )

    subentry_id = next(iter(entry.subentries))
    hass.config_entries.async_remove_subentry(entry, subentry_id)
    await hass.async_block_till_done()
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, LOCATION_ID), entry.entry_id
        )
        is None
    )
    assert hass.states.get("sensor.location_361596_available_charge_points") is None
