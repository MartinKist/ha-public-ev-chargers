"""Sensors: available charge point count, per charge point state, last update."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_LOCATION_ID, DOMAIN, SUBENTRY_TYPE_LOCATION, ChargePointState
from .coordinator import PublicEvChargersConfigEntry, PublicEvChargersCoordinator
from .entity import LocationEntity, location_attributes
from .status import ChargePointStatus

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PublicEvChargersConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors of all configured locations."""
    coordinator = entry.runtime_data
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_LOCATION:
            continue
        async_add_entities(
            [
                AvailableCountSensor(coordinator, subentry),
                StatusLastUpdatedSensor(coordinator, subentry),
            ],
            config_subentry_id=subentry.subentry_id,
        )
        _setup_charge_point_sensors(
            hass, entry, coordinator, subentry, async_add_entities
        )


def _setup_charge_point_sensors(
    hass: HomeAssistant,
    entry: PublicEvChargersConfigEntry,
    coordinator: PublicEvChargersCoordinator,
    subentry: ConfigSubentry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a sensor per charge point, also for charge points that appear later.

    Charge points the source reports as REMOVED get no entity, and an entity
    created earlier is removed from the entity registry.
    """
    location_id = str(subentry.data[CONF_LOCATION_ID])
    known: set[str] = set()

    @callback
    def _async_sync_entities() -> None:
        if coordinator.data is None:
            return
        status = coordinator.data.locations.get(location_id)
        if status is None:
            return
        new = [key for key in status.charge_points if key not in known]
        if new:
            known.update(new)
            async_add_entities(
                [ChargePointSensor(coordinator, subentry, key) for key in new],
                config_subentry_id=subentry.subentry_id,
            )
        registry = er.async_get(hass)
        for key in status.location.removed_keys:
            known.discard(key)
            entity_id = registry.async_get_entity_id(
                Platform.SENSOR,
                DOMAIN,
                ChargePointSensor.unique_id_for(location_id, key),
            )
            if entity_id is not None:
                registry.async_remove(entity_id)

    _async_sync_entities()
    entry.async_on_unload(coordinator.async_add_listener(_async_sync_entities))


class AvailableCountSensor(LocationEntity, SensorEntity):
    """Number of charge points that are available right now."""

    _attr_translation_key = "available_charge_points"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self, coordinator: PublicEvChargersCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, subentry, "available_charge_points")

    @property
    def native_value(self) -> int | None:
        """Available count; unknown if no charge point has a trustworthy state."""
        status = self.location_status
        return status.available_count if status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Location details."""
        status = self.location_status
        return location_attributes(status) if status else None


class StatusLastUpdatedSensor(LocationEntity, SensorEntity):
    """Most recent status change of any charge point of the location."""

    _attr_translation_key = "status_last_updated"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self, coordinator: PublicEvChargersCoordinator, subentry: ConfigSubentry
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, subentry, "status_last_updated")

    @property
    def native_value(self) -> datetime | None:
        """Timestamp of the latest status change."""
        status = self.location_status
        return status.status_last_updated if status else None


class ChargePointSensor(LocationEntity, SensorEntity):
    """State of one charge point (EVSE)."""

    _attr_translation_key = "charge_point"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [state.value for state in ChargePointState]

    def __init__(
        self,
        coordinator: PublicEvChargersCoordinator,
        subentry: ConfigSubentry,
        key: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, subentry, f"evse_{key}")
        self._key = key
        status = self.location_status
        charge_point = status.charge_points.get(key) if status else None
        label = charge_point.charge_point.label if charge_point else key
        self._attr_translation_placeholders = {"charge_point": label}

    @staticmethod
    def unique_id_for(location_id: str, key: str) -> str:
        """Unique id of a charge point sensor."""
        return f"{location_id}_evse_{key}"

    @property
    def charge_point_status(self) -> ChargePointStatus | None:
        """Evaluated status of this charge point."""
        status = self.location_status
        return status.charge_points.get(self._key) if status else None

    @property
    def available(self) -> bool:
        """Unavailable if the charge point vanished from the data."""
        return super().available and self.charge_point_status is not None

    @property
    def native_value(self) -> str | None:
        """Normalized state."""
        status = self.charge_point_status
        return status.state.value if status else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Charge point details."""
        status = self.charge_point_status
        if status is None:
            return None
        charge_point = status.charge_point
        return {
            "evse_id": charge_point.evse_id,
            "uid": charge_point.uid,
            "raw_status": charge_point.raw_status,
            "status_last_updated": (
                charge_point.status_last_updated.isoformat()
                if charge_point.status_last_updated
                else None
            ),
            "realtime_data_outdated": status.realtime_data_outdated,
            "max_power_kw": charge_point.max_power_kw,
            "connectors": [
                connector.as_dict() for connector in charge_point.connectors
            ],
        }
