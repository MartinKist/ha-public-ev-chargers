"""Shared fixtures."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.public_ev_chargers.const import (
    API_BASE_URL,
    CONF_LOCATION_ID,
    CONF_SCAN_INTERVAL,
    CONF_STALE_AFTER_HOURS,
    DOMAIN,
    SUBENTRY_TYPE_LOCATION,
)

FIXTURES = Path(__file__).parent / "fixtures"
NOW = "2026-12-01T15:30:00+00:00"
LOCATION_ID = "361596"


def load_fixture(name: str) -> Any:
    """Load a JSON fixture (a fresh copy every time)."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable loading custom integrations in all tests."""


@pytest.fixture(autouse=True)
def frozen_time(freezer) -> None:
    """All tests run at a fixed time shortly after the fixtures were recorded."""
    freezer.move_to(NOW)


@pytest.fixture
def location_payload() -> dict[str, Any]:
    """Recorded answer for location 361596 (SWM, Gronsdorfer Straße 2)."""
    return load_fixture("location_361596.json")


@pytest.fixture
def mock_api(
    aioclient_mock: AiohttpClientMocker, location_payload: dict[str, Any]
) -> AiohttpClientMocker:
    """Mock the OCPDB API with recorded answers."""
    aioclient_mock.get(
        f"{API_BASE_URL}/locations/{LOCATION_ID}", json=copy.deepcopy(location_payload)
    )
    aioclient_mock.get(f"{API_BASE_URL}/sources", json=load_fixture("sources.json"))
    return aioclient_mock


def make_entry(
    location_ids: tuple[str, ...] = (LOCATION_ID,), stale_after_hours: int = 72
) -> MockConfigEntry:
    """Config entry with one subentry per location id."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Public EV Chargers",
        data={},
        options={CONF_SCAN_INTERVAL: 120, CONF_STALE_AFTER_HOURS: stale_after_hours},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_LOCATION_ID: location_id},
                subentry_type=SUBENTRY_TYPE_LOCATION,
                title=f"Location {location_id}",
                unique_id=location_id,
            )
            for location_id in location_ids
        ],
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Add and set up an entry."""
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
