"""Binary sensors: location available, realtime data outdated."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SUBENTRY_TYPE_LOCATION
from .coordinator import PublicEvChargersConfigEntry, PublicEvChargersCoordinator
from .entity import LocationEntity, location_attributes

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PublicEvChargersConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the binary sensors of all configured locations."""
    coordinator = entry.runtime_data
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_LOCATION:
            continue
        async_add_entities(
            [
                LocationAvailableBinarySensor(coordinator, subentry),
                RealtimeOutdatedBinarySensor(coordinator, subentry),
            ],
            config_subentry_id=subentry.subentry_id,
        )


class LocationAvailableBinarySensor(LocationEntity, BinarySensorEntity):
    """On while at least one charge point is available (fresh realtime data)."""

    _attr_translation_key = "available"

    def __init__(
        self, coordinator: PublicEvChargersCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, subentry, "available")

    @property
    def is_on(self) -> bool | None:
        """On if available, off if known busy, unknown if nothing is known."""
        status = self.location_status
        if status is None or status.available_count is None:
            return None
        return status.available_count > 0

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Location details (also used by the blueprint)."""
        status = self.location_status
        return location_attributes(status) if status else None


class RealtimeOutdatedBinarySensor(LocationEntity, BinarySensorEntity):
    """On if at least one charge point has no fresh realtime status."""

    _attr_translation_key = "realtime_data_outdated"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: PublicEvChargersCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the binary sensor."""
        super().__init__(coordinator, subentry, "realtime_data_outdated")

    @property
    def is_on(self) -> bool | None:
        """True if realtime data is missing or too old."""
        status = self.location_status
        return status.realtime_data_outdated if status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Which part is outdated."""
        status = self.location_status
        if status is None:
            return None
        return {
            "outdated_charge_points": status.outdated_count,
            "total_charge_points": status.total_count,
            "source_realtime_outdated": status.source_outdated,
            "stale_after_hours": (
                int(self.coordinator.stale_after.total_seconds() // 3600)
                if self.coordinator.stale_after
                else None
            ),
        }
