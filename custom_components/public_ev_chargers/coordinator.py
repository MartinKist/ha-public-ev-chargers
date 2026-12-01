"""Data update coordinator: one bundled fetch cycle for all configured locations."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import Location, OcpdbClient, OcpdbConnectionError, OcpdbError, Source
from .const import (
    CONF_LOCATION_ID,
    CONF_SCAN_INTERVAL,
    CONF_STALE_AFTER_HOURS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_STALE_AFTER_HOURS,
    DOMAIN,
    MAX_PARALLEL_REQUESTS,
    SOURCES_REFRESH_INTERVAL,
    SUBENTRY_TYPE_LOCATION,
)
from .status import LocationStatus, evaluate_location

_LOGGER = logging.getLogger(__name__)

type PublicEvChargersConfigEntry = ConfigEntry[PublicEvChargersCoordinator]


@dataclass(frozen=True, slots=True)
class CoordinatorData:
    """Result of one update cycle."""

    locations: dict[str, LocationStatus | None]
    """Evaluated status per location id; None if that location failed this cycle."""
    fetched_at: datetime


class PublicEvChargersCoordinator(DataUpdateCoordinator[CoordinatorData]):
    """Fetch all configured locations of one config entry in one cycle."""

    config_entry: PublicEvChargersConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: PublicEvChargersConfigEntry,
        client: OcpdbClient,
    ) -> None:
        """Initialize the coordinator."""
        interval = int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self.client = client
        stale_hours = int(
            entry.options.get(CONF_STALE_AFTER_HOURS, DEFAULT_STALE_AFTER_HOURS)
        )
        self.stale_after: timedelta | None = (
            timedelta(hours=stale_hours) if stale_hours > 0 else None
        )
        self._sources: dict[str, Source] = {}
        self._sources_fetched_at: datetime | None = None
        self.last_locations: dict[str, Location] = {}

    @property
    def location_ids(self) -> list[str]:
        """Location ids of all location subentries."""
        return [
            str(subentry.data[CONF_LOCATION_ID])
            for subentry in self.config_entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_LOCATION
        ]

    async def _async_refresh_sources(self, now: datetime) -> None:
        if (
            self._sources_fetched_at is not None
            and now - self._sources_fetched_at < SOURCES_REFRESH_INTERVAL
        ):
            return
        try:
            self._sources = await self.client.get_sources()
        except OcpdbError as err:
            # Not fatal: the per charge point age check still applies.
            _LOGGER.debug("Could not fetch OCPDB sources: %s", err)
            self._sources = {}
            self._sources_fetched_at = None
        else:
            self._sources_fetched_at = now

    async def _async_update_data(self) -> CoordinatorData:
        """Fetch all locations and evaluate them."""
        now = dt_util.utcnow()
        location_ids = self.location_ids
        if not location_ids:
            return CoordinatorData(locations={}, fetched_at=now)

        results = await self.client.get_locations(location_ids, MAX_PARALLEL_REQUESTS)
        errors = {i: r for i, r in results.items() if isinstance(r, OcpdbError)}
        if len(errors) == len(location_ids):
            first = next(iter(errors.values()))
            if all(isinstance(e, OcpdbConnectionError) for e in errors.values()):
                raise UpdateFailed(f"OCPDB API not reachable: {first}") from first
            raise UpdateFailed(f"OCPDB API returned no usable data: {first}") from first

        await self._async_refresh_sources(now)

        locations: dict[str, LocationStatus | None] = {}
        for location_id, result in results.items():
            if isinstance(result, OcpdbError):
                _LOGGER.debug("Location %s failed: %s", location_id, result)
                locations[location_id] = None
                continue
            self.last_locations[location_id] = result
            locations[location_id] = evaluate_location(
                result, self._sources, now, self.stale_after
            )
        return CoordinatorData(locations=locations, fetched_at=now)
