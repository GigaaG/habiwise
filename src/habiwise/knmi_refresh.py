"""Refresh selection, acquisition and policy for the KNMI ten-minute collection."""

import os
from collections.abc import Sequence
from datetime import timedelta

from habiwise import knmi_edr
from habiwise.provider_refresh import (
    Acquisition,
    AcquisitionFailure,
    RefreshPolicy,
    RefreshScope,
)
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import StationIdentity, WeatherStation

SOURCE = f"KNMI EDR v1/{knmi_edr.COLLECTION}/{knmi_edr.DATASET_VERSION}"
PARAMETERS = {
    "ta": WeatherVariable.TEMPERATURE,
    "dd": WeatherVariable.WIND_DIRECTION,
    "ff": WeatherVariable.WIND_SPEED,
    "gff": WeatherVariable.WIND_GUST,
}
MAX_STATIONS = 4
RECENT_HOURS = 1
POLICY = RefreshPolicy(
    station_interval=knmi_edr.HISTORY_STEP,
    request_spacing=timedelta(seconds=10),
    fresh_for=timedelta(minutes=15),
    stale_after=timedelta(minutes=30),
    request_budget=3,
    initial_backoff=timedelta(minutes=10),
    maximum_backoff=timedelta(hours=1),
    reservation_time=timedelta(minutes=2),
)


def scopes(
    stations: Sequence[str], parameters: Sequence[str]
) -> tuple[RefreshScope, ...]:
    station_ids = sorted(set(stations))
    if not 1 <= len(station_ids) <= MAX_STATIONS:
        raise knmi_edr.KnmiConfigurationError("Choose one to four KNMI stations.")
    if any(name not in PARAMETERS for name in parameters):
        raise knmi_edr.KnmiConfigurationError(
            "Choose verified KNMI refresh parameters."
        )
    names = tuple(sorted(parameters))
    for station in station_ids:
        knmi_edr.validate_selection(station, names)
    return tuple(
        RefreshScope(
            SOURCE,
            StationIdentity(knmi_edr.PROVIDER, station),
            names,
            tuple(PARAMETERS[name] for name in names),
        )
        for station in station_ids
    )


def enabled(selection: Sequence[RefreshScope] = ()) -> bool:
    """Check local enablement without contacting KNMI."""
    if not os.environ.get(knmi_edr.API_KEY_ENV):
        return False
    key = knmi_edr.configured_api_key()
    if any(key in scope.station.station_id for scope in selection):
        raise knmi_edr.KnmiConfigurationError(
            "Provide station IDs separately from the API key."
        )
    return True


_SOURCE_WIDE = (
    "rate-limited",
    "server-error",
    "network-error",
    "timeout",
    "credentials-rejected",
    "access-denied",
)


def provider_failure(error: knmi_edr.KnmiProviderError) -> AcquisitionFailure:
    """Classify an EDR failure for the shared source gate."""
    return AcquisitionFailure(
        error.reason,
        source_wide=error.retry_delay is not None or error.reason in _SOURCE_WIDE,
        retry_after=error.retry_delay,
    )


def acquire(scope: RefreshScope) -> Acquisition:
    """Use one location request and minimal metadata from its public station position."""
    try:
        result = knmi_edr.fetch_observations(
            scope.station.station_id,
            hours=RECENT_HOURS,
            parameters=scope.parameters,
            require_complete=True,
        )
    except knmi_edr.KnmiProviderError as error:
        raise provider_failure(error) from None
    station = (
        WeatherStation(result.station, result.station.station_id, result.coordinates)
        if result.coordinates is not None
        else None
    )
    return Acquisition(result.retrieved_at, station, result.observations)
