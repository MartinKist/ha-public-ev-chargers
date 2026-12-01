"""Turn raw OCPDB data into trustworthy charge point states.

Rule of thumb: a charge point is only ever reported as available when the source
delivers a realtime status that is fresh enough. Everything else (STATIC sources,
UNKNOWN, missing or old timestamps, sources whose realtime feed is down) becomes
``unknown``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .api import ChargePoint, Location, Source
from .const import (
    RAW_STATUS_MAP,
    RAW_STATUS_STATIC,
    SOURCE_STATUS_ACTIVE,
    ChargePointState,
)


@dataclass(frozen=True, slots=True)
class ChargePointStatus:
    """Evaluated state of one charge point."""

    charge_point: ChargePoint
    state: ChargePointState
    realtime_data_outdated: bool


@dataclass(frozen=True, slots=True)
class LocationStatus:
    """Evaluated state of one location."""

    location: Location
    charge_points: dict[str, ChargePointStatus]
    source_outdated: bool
    counts: Counter[ChargePointState] = field(default_factory=Counter)

    @property
    def total_count(self) -> int:
        """Number of charge points (REMOVED ones excluded)."""
        return len(self.charge_points)

    @property
    def known_count(self) -> int:
        """Number of charge points with a trustworthy state."""
        return self.total_count - self.counts[ChargePointState.UNKNOWN]

    @property
    def available_count(self) -> int | None:
        """Number of available charge points, None if no state is known at all."""
        if self.known_count == 0:
            return None
        return self.counts[ChargePointState.AVAILABLE]

    @property
    def outdated_count(self) -> int:
        """Number of charge points without fresh realtime data."""
        return sum(cp.realtime_data_outdated for cp in self.charge_points.values())

    @property
    def realtime_data_outdated(self) -> bool:
        """True if any charge point of the location lacks fresh realtime data."""
        return self.source_outdated or self.outdated_count > 0

    @property
    def status_last_updated(self) -> datetime | None:
        """Most recent status change of any charge point."""
        stamps = [
            cp.charge_point.status_last_updated
            for cp in self.charge_points.values()
            if cp.charge_point.status_last_updated is not None
        ]
        return max(stamps) if stamps else None


def is_source_outdated(
    source: Source | None, now: datetime, stale_after: timedelta | None
) -> bool:
    """Decide whether the realtime feed of a whole source is unusable.

    An unknown source (e.g. the source list could not be fetched) is not
    treated as outdated; the per charge point checks still apply.
    """
    if source is None:
        return False
    if source.realtime_status != SOURCE_STATUS_ACTIVE:
        return True
    if source.realtime_data_updated_at is None:
        return True
    return (
        stale_after is not None and now - source.realtime_data_updated_at > stale_after
    )


def evaluate_charge_point(
    charge_point: ChargePoint,
    now: datetime,
    stale_after: timedelta | None,
    source_outdated: bool,
) -> ChargePointStatus:
    """Evaluate one charge point."""
    stamp = charge_point.status_last_updated
    outdated = (
        source_outdated
        or charge_point.raw_status == RAW_STATUS_STATIC
        or stamp is None
        or (stale_after is not None and now - stamp > stale_after)
    )
    state = RAW_STATUS_MAP.get(charge_point.raw_status, ChargePointState.UNKNOWN)
    if outdated:
        state = ChargePointState.UNKNOWN
    return ChargePointStatus(
        charge_point=charge_point, state=state, realtime_data_outdated=outdated
    )


def evaluate_location(
    location: Location,
    sources: dict[str, Source],
    now: datetime,
    stale_after: timedelta | None,
) -> LocationStatus:
    """Evaluate all charge points of a location."""
    source_outdated = is_source_outdated(
        sources.get(location.source or ""), now, stale_after
    )
    charge_points = {
        cp.key: evaluate_charge_point(cp, now, stale_after, source_outdated)
        for cp in location.charge_points
    }
    return LocationStatus(
        location=location,
        charge_points=charge_points,
        source_outdated=source_outdated,
        counts=Counter(cp.state for cp in charge_points.values()),
    )
