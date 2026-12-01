"""Public EV Chargers: live availability of public charging stations in Germany."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import OcpdbClient
from .coordinator import PublicEvChargersConfigEntry, PublicEvChargersCoordinator

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(
    hass: HomeAssistant, entry: PublicEvChargersConfigEntry
) -> bool:
    """Set up the integration from a config entry."""
    client = OcpdbClient(async_get_clientsession(hass))
    coordinator = PublicEvChargersCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # Adding or removing a location (subentry) or changing the options
    # triggers the update listener; a reload rebuilds entities and coordinator.
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: PublicEvChargersConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def _async_update_listener(
    hass: HomeAssistant, entry: PublicEvChargersConfigEntry
) -> None:
    """Reload the entry when its options or subentries change."""
    await hass.config_entries.async_reload(entry.entry_id)
