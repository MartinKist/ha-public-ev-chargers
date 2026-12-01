"""Minimal async client and data model for the MobiData BW OCPDB public API.

API documentation: https://api.mobidata-bw.de/ocpdb/documentation/public.html
OpenAPI spec:      https://api.mobidata-bw.de/ocpdb/documentation/public.json

This module has no Home Assistant dependency so it can be tested on its own.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime
import logging
from typing import Any
from urllib.parse import quote

import aiohttp

from .const import (
    API_BASE_URL,
    RAW_STATUS_REMOVED,
    RAW_STATUS_STATIC,
    REQUEST_TIMEOUT,
    SEARCH_REQUEST_LIMIT,
)

_LOGGER = logging.getLogger(__name__)


class OcpdbError(Exception):
    """Base error of the OCPDB client."""


class OcpdbConnectionError(OcpdbError):
    """The API could not be reached or answered with a server error."""


class OcpdbNotFoundError(OcpdbError):
    """The requested object does not exist."""


class OcpdbResponseError(OcpdbError):
    """The API answered with something we cannot parse."""


@dataclass(frozen=True, slots=True)
class Connector:
    """A plug of a charge point."""

    standard: str | None
    format: str | None
    power_type: str | None
    max_power_w: int | None

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-friendly representation for state attributes."""
        return {
            "standard": self.standard,
            "format": self.format,
            "power_type": self.power_type,
            "max_power_kw": _w_to_kw(self.max_power_w),
        }


@dataclass(frozen=True, slots=True)
class ChargePoint:
    """A charge point (OCPI: EVSE). Only one car can charge at it at a time."""

    key: str
    uid: str
    evse_id: str | None
    raw_status: str
    status_last_updated: datetime | None
    connectors: tuple[Connector, ...]

    @property
    def max_power_w(self) -> int | None:
        """Highest power of all connectors."""
        powers = [c.max_power_w for c in self.connectors if c.max_power_w]
        return max(powers) if powers else None

    @property
    def max_power_kw(self) -> float | None:
        """Highest power of all connectors in kW."""
        return _w_to_kw(self.max_power_w)

    @property
    def label(self) -> str:
        """Short human readable identifier."""
        return self.evse_id or self.key


@dataclass(frozen=True, slots=True)
class Location:
    """A charging location (OCPI: Location) with its charge points."""

    id: str
    name: str | None
    address: str | None
    postal_code: str | None
    city: str | None
    country: str | None
    latitude: float | None
    longitude: float | None
    operator: str | None
    source: str | None
    last_updated: datetime | None
    charge_points: tuple[ChargePoint, ...]
    """All charge points except those with status REMOVED."""
    removed_keys: frozenset[str] = frozenset()
    """Keys of charge points the source reports as REMOVED."""

    @property
    def title(self) -> str:
        """Title used for the device and the config subentry."""
        street = self.address or self.name or f"Location {self.id}"
        return f"{street}, {self.city}" if self.city else street

    @property
    def full_address(self) -> str | None:
        """Address in one line."""
        parts = [self.address, " ".join(p for p in (self.postal_code, self.city) if p)]
        joined = ", ".join(p for p in parts if p)
        return joined or None

    @property
    def has_realtime(self) -> bool:
        """True if at least one charge point delivers a realtime status."""
        return any(cp.raw_status != RAW_STATUS_STATIC for cp in self.charge_points)

    @property
    def max_power_kw(self) -> float | None:
        """Highest power of all charge points in kW."""
        powers = [cp.max_power_w for cp in self.charge_points if cp.max_power_w]
        return _w_to_kw(max(powers)) if powers else None


@dataclass(frozen=True, slots=True)
class Source:
    """A data source of the OCPDB (an operator feed, a roaming hub, ...)."""

    uid: str
    name: str | None
    realtime_status: str | None
    realtime_data_updated_at: datetime | None


def _w_to_kw(value: int | None) -> float | None:
    if value is None:
        return None
    return round(value / 1000, 1)


def parse_datetime(value: Any) -> datetime | None:
    """Parse an ISO 8601 timestamp as delivered by the API."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def _str_or_none(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _float_or_none(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_connector(data: dict[str, Any]) -> Connector:
    """Parse one connector object."""
    return Connector(
        standard=_str_or_none(data.get("standard")),
        format=_str_or_none(data.get("format")),
        power_type=_str_or_none(data.get("power_type")),
        max_power_w=_int_or_none(data.get("max_electric_power")),
    )


def charge_point_key(data: dict[str, Any]) -> str | None:
    """Stable key of an EVSE object.

    original_uid comes from the operator and survives re-imports in the OCPDB,
    uid is the OCPDB internal id. Prefer the former.
    """
    return _str_or_none(data.get("original_uid")) or _str_or_none(data.get("uid"))


def parse_charge_point(data: dict[str, Any]) -> ChargePoint | None:
    """Parse one EVSE object; returns None for REMOVED or unusable entries."""
    raw_status = (_str_or_none(data.get("status")) or "UNKNOWN").upper()
    if raw_status == RAW_STATUS_REMOVED:
        return None
    uid = _str_or_none(data.get("uid"))
    key = charge_point_key(data)
    if key is None:
        return None
    connectors = tuple(
        parse_connector(c) for c in data.get("connectors") or [] if isinstance(c, dict)
    )
    return ChargePoint(
        key=key,
        uid=uid or key,
        evse_id=_str_or_none(data.get("evse_id")),
        raw_status=raw_status,
        status_last_updated=parse_datetime(data.get("status_last_updated")),
        connectors=connectors,
    )


def parse_location(data: dict[str, Any]) -> Location:
    """Parse one location object of the public v1 API."""
    if not isinstance(data, dict) or data.get("id") is None:
        raise OcpdbResponseError("Location without id")
    coordinates = data.get("coordinates") or {}
    operator = data.get("operator") or {}
    charge_points: list[ChargePoint] = []
    removed: set[str] = set()
    seen: set[str] = set()
    for raw in data.get("evses") or []:
        if not isinstance(raw, dict):
            continue
        charge_point = parse_charge_point(raw)
        if charge_point is None:
            key = charge_point_key(raw)
            if (
                key is not None
                and str(raw.get("status", "")).upper() == RAW_STATUS_REMOVED
            ):
                removed.add(key)
            continue
        if charge_point.key in seen:
            continue
        seen.add(charge_point.key)
        charge_points.append(charge_point)
    return Location(
        id=str(data["id"]),
        name=_str_or_none(data.get("name")),
        address=_str_or_none(data.get("address")),
        postal_code=_str_or_none(data.get("postal_code")),
        city=_str_or_none(data.get("city")),
        country=_str_or_none(data.get("country")),
        latitude=_float_or_none(coordinates.get("lat", coordinates.get("latitude"))),
        longitude=_float_or_none(coordinates.get("lon", coordinates.get("longitude"))),
        operator=_str_or_none(operator.get("name"))
        if isinstance(operator, dict)
        else None,
        source=_str_or_none(data.get("source")),
        last_updated=parse_datetime(data.get("last_updated")),
        charge_points=tuple(charge_points),
        removed_keys=frozenset(removed - seen),
    )


def parse_source(data: dict[str, Any]) -> Source | None:
    """Parse one source object."""
    uid = _str_or_none(data.get("uid")) if isinstance(data, dict) else None
    if uid is None:
        return None
    return Source(
        uid=uid,
        name=_str_or_none(data.get("name")),
        realtime_status=_str_or_none(data.get("realtime_status")),
        realtime_data_updated_at=parse_datetime(data.get("realtime_data_updated_at")),
    )


def _items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("items"), list):
        return [item for item in payload["items"] if isinstance(item, dict)]
    raise OcpdbResponseError("Response has no item list")


class OcpdbClient:
    """Client for the public OCPDB API (no authentication needed)."""

    def __init__(
        self, session: aiohttp.ClientSession, base_url: str = API_BASE_URL
    ) -> None:
        """Initialize the client."""
        self._session = session
        self._base_url = base_url.rstrip("/")

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._base_url}/{path}"
        clean = {k: str(v) for k, v in (params or {}).items() if v not in (None, "")}
        try:
            async with self._session.get(
                url,
                params=clean,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
                headers={"Accept": "application/json"},
            ) as response:
                if response.status == 404:
                    raise OcpdbNotFoundError(f"{path} not found")
                if response.status >= 400:
                    raise OcpdbConnectionError(
                        f"{path} answered with HTTP {response.status}"
                    )
                try:
                    return await response.json(content_type=None)
                except ValueError as err:
                    raise OcpdbResponseError(f"{path}: invalid JSON") from err
        except (TimeoutError, aiohttp.ClientError) as err:
            raise OcpdbConnectionError(f"{path}: {err!r}") from err

    async def get_location(self, location_id: str) -> Location:
        """Fetch one location by its OCPDB id."""
        payload = await self._get(f"locations/{quote(str(location_id), safe='')}")
        return parse_location(payload)

    async def get_locations(
        self, location_ids: list[str], max_parallel: int
    ) -> dict[str, Location | OcpdbError]:
        """Fetch several locations in parallel; errors are returned per id."""
        semaphore = asyncio.Semaphore(max_parallel)

        async def fetch(location_id: str) -> Location | OcpdbError:
            async with semaphore:
                try:
                    return await self.get_location(location_id)
                except OcpdbError as err:
                    return err

        results = await asyncio.gather(*(fetch(i) for i in location_ids))
        return dict(zip(location_ids, results, strict=True))

    async def search_locations(
        self,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        radius: int | None = None,
        address: str | None = None,
        postal_code: str | None = None,
        city: str | None = None,
        operator_name: str | None = None,
        exclude_sources: list[str] | None = None,
        limit: int = SEARCH_REQUEST_LIMIT,
    ) -> list[Location]:
        """Search locations by circle and/or address fields.

        The API sorts by name only, so callers that want the nearest results
        should fetch generously and sort themselves.
        """
        params: dict[str, Any] = {
            "address": address,
            "postal_code": postal_code,
            "city": city,
            "operator_name": operator_name,
            "exclude_source_uids": ",".join(exclude_sources or []),
            "limit": limit,
        }
        if latitude is not None and longitude is not None and radius:
            params |= {"lat": latitude, "lon": longitude, "radius": int(radius)}
        payload = await self._get("locations", params)
        locations: list[Location] = []
        for item in _items(payload):
            try:
                locations.append(parse_location(item))
            except OcpdbResponseError:
                _LOGGER.debug("Skipping unparsable location: %s", item.get("id"))
        return locations

    async def get_sources(self) -> dict[str, Source]:
        """Fetch all data sources with their realtime health."""
        payload = await self._get("sources")
        sources = (parse_source(item) for item in _items(payload))
        return {source.uid: source for source in sources if source is not None}
