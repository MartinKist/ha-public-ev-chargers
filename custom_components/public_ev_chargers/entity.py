"""Base entity for a charging location."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ATTRIBUTION, CONF_LOCATION_ID, DOMAIN, ChargePointState
from .coordinator import PublicEvChargersCoordinator
from .status import LocationStatus


def location_attributes(status: LocationStatus) -> dict[str, Any]:
    """State attributes shared by the location level entities."""
    location = status.location
    attributes: dict[str, Any] = {
        "location_id": location.id,
        "address": location.full_address,
        "latitude": location.latitude,
        "longitude": location.longitude,
        "operator": location.operator,
        "source": location.source,
        "total_charge_points": status.total_count,
        "available_charge_points": status.available_count,
    }
    for state in ChargePointState:
        attributes[f"{state.value}_count"] = status.counts[state]
    attributes |= {
        "max_power_kw": location.max_power_kw,
        "connector_standards": sorted(
            {
                connector.standard
                for cp in location.charge_points
                for connector in cp.connectors
                if connector.standard
            }
        ),
        "status_last_updated": (
            status.status_last_updated.isoformat()
            if status.status_last_updated
            else None
        ),
        "realtime_data_outdated": status.realtime_data_outdated,
        "outdated_charge_points": status.outdated_count,
        "source_realtime_outdated": status.source_outdated,
    }
    if location.latitude is not None and location.longitude is not None:
        attributes["navigation_url"] = (
            "https://www.google.com/maps/dir/?api=1&destination="
            f"{location.latitude},{location.longitude}"
        )
    return attributes


class LocationEntity(CoordinatorEntity[PublicEvChargersCoordinator]):
    """An entity that belongs to one charging location (one device)."""

    _attr_has_entity_name = True
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        coordinator: PublicEvChargersCoordinator,
        subentry: ConfigSubentry,
        key: str,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.location_id = str(subentry.data[CONF_LOCATION_ID])
        self._attr_unique_id = f"{self.location_id}_{key}"
        location = coordinator.last_locations.get(self.location_id)
        configuration_url = None
        if (
            location
            and location.latitude is not None
            and location.longitude is not None
        ):
            configuration_url = (
                "https://www.openstreetmap.org/"
                f"?mlat={location.latitude}&mlon={location.longitude}"
                f"#map=19/{location.latitude}/{location.longitude}"
            )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, self.location_id)},
            name=subentry.title,
            manufacturer=(location.operator if location else None),
            model="Public charging location",
            model_id=(location.source if location else None),
            serial_number=self.location_id,
            entry_type=DeviceEntryType.SERVICE,
            configuration_url=configuration_url,
        )

    @property
    def location_status(self) -> LocationStatus | None:
        """Evaluated status of this entity's location, None if unavailable."""
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.locations.get(self.location_id)

    @property
    def available(self) -> bool:
        """Unavailable while the API or this location cannot be fetched."""
        return super().available and self.location_status is not None
