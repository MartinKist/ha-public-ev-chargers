"""Constants for the Public EV Chargers integration."""

from __future__ import annotations

from datetime import timedelta
from enum import StrEnum
from typing import Final

DOMAIN: Final = "public_ev_chargers"

API_BASE_URL: Final = "https://api.mobidata-bw.de/ocpdb/api/public/v1"
ATTRIBUTION: Final = (
    "Data: MobiData BW Open ChargePoint DataBase (OCPDB) and its sources, "
    "Datenlizenz Deutschland - Namensnennung - Version 2.0"
)

SUBENTRY_TYPE_LOCATION: Final = "location"

CONF_LOCATION_ID: Final = "location_id"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_STALE_AFTER_HOURS: Final = "stale_after_hours"

DEFAULT_SCAN_INTERVAL: Final = 120  # seconds
MIN_SCAN_INTERVAL: Final = 60
MAX_SCAN_INTERVAL: Final = 3600
DEFAULT_STALE_AFTER_HOURS: Final = 72  # 0 disables the per-charge-point age check
MAX_STALE_AFTER_HOURS: Final = 24 * 30

REQUEST_TIMEOUT: Final = 20  # seconds
MAX_PARALLEL_REQUESTS: Final = 4
SEARCH_LIMIT: Final = 50  # results shown in the config flow
SEARCH_REQUEST_LIMIT: Final = 500  # results fetched (API sorts by name only)
DEFAULT_SEARCH_RADIUS: Final = 500  # meters
MAX_SEARCH_RADIUS: Final = 20_000

# The source list changes rarely; fetching it every few cycles is enough.
SOURCES_REFRESH_INTERVAL: Final = timedelta(minutes=15)


class ChargePointState(StrEnum):
    """Normalized state of a single charge point (EVSE)."""

    AVAILABLE = "available"
    CHARGING = "charging"
    BLOCKED = "blocked"
    RESERVED = "reserved"
    OUT_OF_ORDER = "out_of_order"
    UNKNOWN = "unknown"


# Raw OCPDB / OCPI EVSE status -> normalized state.
# REMOVED is not listed: such charge points are hidden entirely.
# STATIC means the source has no realtime data at all, PLANNED means not built yet.
RAW_STATUS_MAP: Final[dict[str, ChargePointState]] = {
    "AVAILABLE": ChargePointState.AVAILABLE,
    "CHARGING": ChargePointState.CHARGING,
    "BLOCKED": ChargePointState.BLOCKED,
    "RESERVED": ChargePointState.RESERVED,
    "OUTOFORDER": ChargePointState.OUT_OF_ORDER,
    "INOPERATIVE": ChargePointState.OUT_OF_ORDER,
    "UNKNOWN": ChargePointState.UNKNOWN,
    "STATIC": ChargePointState.UNKNOWN,
    "PLANNED": ChargePointState.UNKNOWN,
}

RAW_STATUS_REMOVED: Final = "REMOVED"
RAW_STATUS_STATIC: Final = "STATIC"
SOURCE_STATUS_ACTIVE: Final = "ACTIVE"
