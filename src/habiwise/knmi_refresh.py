"""Selection, acquisition and policy for the KNMI ten-minute collection.

The regular refresh, event-driven work and managed historical imports share
`SOURCE` as their request gate key and `POLICY` for source spacing, Retry-After,
backoff and reservation timing.
"""

import os
from collections.abc import Sequence
from datetime import timedelta

from habiwise import knmi_edr
from habiwise.event_collection import Claim, CollectionPolicy, TickAcquisition
from habiwise.provider_refresh import (
    Acquisition,
    AcquisitionFailure,
    RefreshPolicy,
    RefreshScope,
)
from habiwise.recovery import ReconnectPolicy, RecoveryPolicy
from habiwise.weather import WeatherVariable
from habiwise.weather_observations import (
    ObservedVariable,
    StationIdentity,
    WeatherStation,
)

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
# Engineering defaults for event-driven work. The 60-second coalescing window
# follows the update observed about 30 seconds after creation. Retry delays are
# not measured EDR publication latencies.
EVENT_POLICY = CollectionPolicy(
    coalesce=timedelta(seconds=60),
    reporting_step=knmi_edr.HISTORY_STEP,
    max_ticks=knmi_edr.HISTORY_WINDOW // knmi_edr.HISTORY_STEP,
    request_budget=3,
    initial_retry=timedelta(minutes=10),
    maximum_retry=timedelta(hours=1),
    max_attempts=5,
    persistence_retry=timedelta(minutes=5),
    current_horizon=timedelta(hours=1),
    recent_horizon=timedelta(hours=24),
    retention=timedelta(days=8),
    max_retained_events=10_000,
    event_admission_limit=12_000,
    max_pending_work=5_000,
    prune_batch=1_000,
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
    "configuration-required",
)


def provider_failure(error: knmi_edr.KnmiProviderError) -> AcquisitionFailure:
    """Classify an EDR failure for the shared source gate."""
    return AcquisitionFailure(
        error.reason,
        source_wide=error.retry_delay is not None or error.reason in _SOURCE_WIDE,
        retry_after=error.retry_delay,
        permanent_scope=error.reason == "invalid-scope" and error.retry_delay is None,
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


def variables(parameters: Sequence[str]) -> tuple[ObservedVariable, ...]:
    return tuple(PARAMETERS[name] for name in parameters)


def acquire_ticks(claim: Claim) -> TickAcquisition:
    """Request the claimed adjacent ticks for one station in one location query."""
    group = claim.group
    try:
        result = knmi_edr.fetch_ticks(
            group.station_id, group.first, group.last, parameters=group.parameters
        )
    except knmi_edr.KnmiProviderError as error:
        raise provider_failure(error) from None
    except knmi_edr.KnmiCredentialError:
        raise AcquisitionFailure("configuration-required", source_wide=True) from None
    except knmi_edr.KnmiConfigurationError:
        raise AcquisitionFailure("invalid-scope", permanent_scope=True) from None
    return TickAcquisition(
        result.station,
        knmi_edr.COLLECTION,
        knmi_edr.DATASET_VERSION,
        result.retrieved_at,
        result.observations,
        frozenset(result.reported),
    )


# Engineering defaults for gap recovery. KNMI documents that observation files may
# be updated for up to seven days, which bounds the automatic horizon. The
# five-minute allowance reuses the observed publication delay of the event
# policy. Cooldowns, caps and batch sizes are Habiwise choices, not provider rules.
RECOVERY_POLICY = RecoveryPolicy(
    step=knmi_edr.HISTORY_STEP,
    allowance=timedelta(minutes=5),
    horizon=timedelta(days=7),
    scan_ticks=7 * 24 * 6,
    admit_limit=500,
    pending_headroom=1_000,
    incomplete_cooldown=timedelta(hours=6),
    partial_cooldown=timedelta(hours=24),
    max_revisits=3,
    sweep_lookback=timedelta(hours=24),
)
# Provisional reconnect defaults, not provider requirements.
RECONNECT_POLICY = ReconnectPolicy(
    initial=timedelta(seconds=5),
    maximum=timedelta(minutes=5),
    jitter=0.2,
    max_attempts=5,
    permanent_hold=timedelta(hours=1),
    local_hold=timedelta(minutes=5),
)
