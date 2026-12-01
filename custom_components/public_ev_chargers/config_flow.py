"""Config flow, options flow and the "add charging location" subentry flow."""

from __future__ import annotations

import logging
import math
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    LocationSelector,
    LocationSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)
import voluptuous as vol

from .api import (
    Location,
    OcpdbClient,
    OcpdbConnectionError,
    OcpdbError,
    OcpdbNotFoundError,
)
from .const import (
    CONF_LOCATION_ID,
    CONF_SCAN_INTERVAL,
    CONF_STALE_AFTER_HOURS,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_SEARCH_RADIUS,
    DEFAULT_STALE_AFTER_HOURS,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MAX_SEARCH_RADIUS,
    MAX_STALE_AFTER_HOURS,
    MIN_SCAN_INTERVAL,
    SEARCH_LIMIT,
    SOURCE_STATUS_ACTIVE,
    SUBENTRY_TYPE_LOCATION,
)

_LOGGER = logging.getLogger(__name__)

CONF_LOCATION = "location"
CONF_ADDRESS = "address"
CONF_POSTAL_CODE = "postal_code"
CONF_CITY = "city"
CONF_OPERATOR = "operator_name"
CONF_INCLUDE_STATIC = "include_static"

ADDRESS_FIELDS = (CONF_ADDRESS, CONF_POSTAL_CODE, CONF_CITY, CONF_OPERATOR)


def _options_schema(options: dict[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(
                CONF_SCAN_INTERVAL,
                default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=MIN_SCAN_INTERVAL,
                    max=MAX_SCAN_INTERVAL,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            vol.Required(
                CONF_STALE_AFTER_HOURS,
                default=options.get(CONF_STALE_AFTER_HOURS, DEFAULT_STALE_AFTER_HOURS),
            ): NumberSelector(
                NumberSelectorConfig(
                    min=0,
                    max=MAX_STALE_AFTER_HOURS,
                    step=1,
                    unit_of_measurement="h",
                    mode=NumberSelectorMode.BOX,
                )
            ),
        }
    )


def _normalize_options(user_input: dict[str, Any]) -> dict[str, Any]:
    return {
        CONF_SCAN_INTERVAL: int(user_input[CONF_SCAN_INTERVAL]),
        CONF_STALE_AFTER_HOURS: int(user_input[CONF_STALE_AFTER_HOURS]),
    }


class PublicEvChargersConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create the (single) integration entry; locations are subentries."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the polling settings and create the entry."""
        if user_input is not None:
            return self.async_create_entry(
                title="Public EV Chargers",
                data={},
                options=_normalize_options(user_input),
            )
        return self.async_show_form(step_id="user", data_schema=_options_schema({}))

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return PublicEvChargersOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Each charging location is a subentry."""
        return {SUBENTRY_TYPE_LOCATION: LocationSubentryFlow}


class PublicEvChargersOptionsFlow(OptionsFlow):
    """Change polling interval and stale threshold."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(data=_normalize_options(user_input))
        return self.async_show_form(
            step_id="init",
            data_schema=_options_schema(dict(self.config_entry.options)),
        )


def _distance_m(
    lat1: float, lon1: float, lat2: float | None, lon2: float | None
) -> float:
    if lat2 is None or lon2 is None:
        return math.inf
    # Equirectangular approximation, plenty for sorting a few kilometers.
    x = math.radians(lon2 - lon1) * math.cos(math.radians((lat1 + lat2) / 2))
    y = math.radians(lat2 - lat1)
    return math.hypot(x, y) * 6_371_000


def _result_label(location: Location, distance: float | None) -> str:
    parts = [location.title]
    if location.operator:
        parts.append(location.operator)
    details = [f"{len(location.charge_points)} charge points"]
    if location.max_power_kw:
        details.append(f"max {location.max_power_kw:g} kW")
    details.append("live" if location.has_realtime else "no live status")
    if distance is not None and math.isfinite(distance):
        details.append(f"{distance:.0f} m")
    return f"{' - '.join(parts)} ({', '.join(details)}) [ID {location.id}]"


class LocationSubentryFlow(ConfigSubentryFlow):
    """Add a charging location: search by map or address, or enter its id."""

    def __init__(self) -> None:
        """Initialize the flow."""
        self._results: dict[str, Location] = {}
        self._labels: dict[str, str] = {}
        self._total_found = 0

    @property
    def _client(self) -> OcpdbClient:
        return OcpdbClient(async_get_clientsession(self.hass))

    def _configured_ids(self) -> set[str]:
        return {
            str(subentry.data.get(CONF_LOCATION_ID))
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_TYPE_LOCATION
        }

    async def _search(self, include_static: bool, **terms: Any) -> list[Location]:
        """Search; without static data, sources lacking live data are excluded."""
        client = self._client
        exclude: list[str] = []
        if not include_static:
            try:
                sources = await client.get_sources()
            except OcpdbError as err:
                _LOGGER.debug("Could not fetch sources, not excluding any: %s", err)
            else:
                exclude = sorted(
                    uid
                    for uid, source in sources.items()
                    if source.realtime_status != SOURCE_STATUS_ACTIVE
                )
        return await client.search_locations(exclude_sources=exclude, **terms)

    def _create(self, location: Location) -> SubentryFlowResult:
        if location.id in self._configured_ids():
            return self.async_abort(reason="already_configured")
        return self.async_create_entry(
            title=location.title,
            data={CONF_LOCATION_ID: location.id},
            unique_id=location.id,
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Choose how to find the location."""
        return self.async_show_menu(
            step_id="user",
            menu_options=["search_map", "search_address", "by_id"],
        )

    def _store_results(
        self,
        locations: list[Location],
        include_static: bool,
        center: tuple[float, float] | None,
    ) -> None:
        configured = self._configured_ids()
        filtered = [
            location
            for location in locations
            if location.charge_points
            and (include_static or location.has_realtime)
            and location.id not in configured
        ]

        def distance(location: Location) -> float | None:
            if center is None:
                return None
            return _distance_m(*center, location.latitude, location.longitude)

        filtered.sort(
            key=lambda loc: (
                d if (d := distance(loc)) is not None else math.inf,
                loc.title,
            )
        )
        self._total_found = len(filtered)
        filtered = filtered[:SEARCH_LIMIT]
        self._results = {location.id: location for location in filtered}
        self._labels = {
            location.id: _result_label(location, distance(location))
            for location in filtered
        }

    async def async_step_search_map(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Search in a circle picked on the map."""
        errors: dict[str, str] = {}
        if user_input is not None:
            point = user_input[CONF_LOCATION]
            latitude = float(point["latitude"])
            longitude = float(point["longitude"])
            radius = int(
                min(
                    max(point.get("radius") or DEFAULT_SEARCH_RADIUS, 50),
                    MAX_SEARCH_RADIUS,
                )
            )
            try:
                locations = await self._search(
                    user_input[CONF_INCLUDE_STATIC],
                    latitude=latitude,
                    longitude=longitude,
                    radius=radius,
                )
            except OcpdbConnectionError:
                errors["base"] = "cannot_connect"
            except OcpdbError:
                _LOGGER.exception("Unexpected answer of the OCPDB API")
                errors["base"] = "unknown"
            else:
                self._store_results(
                    locations, user_input[CONF_INCLUDE_STATIC], (latitude, longitude)
                )
                if self._results:
                    return await self.async_step_select()
                errors["base"] = "no_results"

        default_location = {
            "latitude": self.hass.config.latitude,
            "longitude": self.hass.config.longitude,
            "radius": DEFAULT_SEARCH_RADIUS,
        }
        schema = vol.Schema(
            {
                vol.Required(CONF_LOCATION): LocationSelector(
                    LocationSelectorConfig(radius=True, icon="mdi:ev-station")
                ),
                vol.Required(CONF_INCLUDE_STATIC, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="search_map",
            data_schema=self.add_suggested_values_to_schema(
                schema, user_input or {CONF_LOCATION: default_location}
            ),
            errors=errors,
            description_placeholders={"limit": str(SEARCH_LIMIT)},
        )

    async def async_step_search_address(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Search by street, postal code, city and/or operator."""
        errors: dict[str, str] = {}
        if user_input is not None:
            terms = {
                key: str(user_input.get(key) or "").strip() or None
                for key in ADDRESS_FIELDS
            }
            if not any(terms.values()):
                errors["base"] = "missing_search_term"
            else:
                try:
                    locations = await self._search(
                        user_input[CONF_INCLUDE_STATIC], **terms
                    )
                except OcpdbConnectionError:
                    errors["base"] = "cannot_connect"
                except OcpdbError:
                    _LOGGER.exception("Unexpected answer of the OCPDB API")
                    errors["base"] = "unknown"
                else:
                    self._store_results(
                        locations, user_input[CONF_INCLUDE_STATIC], None
                    )
                    if self._results:
                        return await self.async_step_select()
                    errors["base"] = "no_results"

        schema = vol.Schema(
            {
                vol.Optional(CONF_ADDRESS): TextSelector(),
                vol.Optional(CONF_POSTAL_CODE): TextSelector(),
                vol.Optional(CONF_CITY): TextSelector(),
                vol.Optional(CONF_OPERATOR): TextSelector(),
                vol.Required(CONF_INCLUDE_STATIC, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id="search_address",
            data_schema=self.add_suggested_values_to_schema(schema, user_input or {}),
            errors=errors,
            description_placeholders={"limit": str(SEARCH_LIMIT)},
        )

    async def async_step_select(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Pick one location from the search results."""
        if user_input is not None and CONF_LOCATION_ID in user_input:
            location = self._results.get(user_input[CONF_LOCATION_ID])
            if location is not None:
                return self._create(location)

        options = [
            SelectOptionDict(value=location_id, label=label)
            for location_id, label in self._labels.items()
        ]
        return self.async_show_form(
            step_id="select",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_LOCATION_ID): SelectSelector(
                        SelectSelectorConfig(
                            options=options, mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
            description_placeholders={
                "count": str(len(options)),
                "total": str(self._total_found),
            },
        )

    async def async_step_by_id(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Add a location directly by its OCPDB id."""
        errors: dict[str, str] = {}
        if user_input is not None:
            location_id = str(user_input[CONF_LOCATION_ID]).strip()
            try:
                location = await self._client.get_location(location_id)
            except OcpdbNotFoundError:
                errors["base"] = "location_not_found"
            except OcpdbConnectionError:
                errors["base"] = "cannot_connect"
            except OcpdbError:
                _LOGGER.exception("Unexpected answer of the OCPDB API")
                errors["base"] = "unknown"
            else:
                return self._create(location)

        return self.async_show_form(
            step_id="by_id",
            data_schema=self.add_suggested_values_to_schema(
                vol.Schema({vol.Required(CONF_LOCATION_ID): TextSelector()}),
                user_input or {},
            ),
            errors=errors,
        )
