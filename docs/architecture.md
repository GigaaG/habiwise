# Architecture charter

Status: agreed direction; implementation details evolve through small tested use cases.

## Boundaries

Use a modular monolith with hexagonal architecture. Domain logic expresses rules and values; application logic coordinates use cases through ports. Inbound adapters (API, CLI, scheduled jobs, clients) invoke use cases. Outbound adapters translate persistence, external services and physical devices. A composition root owns wiring and configuration. Domain/application code must not import concrete adapters or delivery frameworks.

```mermaid
flowchart LR
  Client[Clients and schedulers] --> In[Inbound adapters]
  In --> App[Application use cases]
  App --> Domain[Domain rules]
  App --> Port[Outbound ports]
  Adapter[Outbound adapters] -. implements .-> Port
  Adapter --> Ext[Devices, providers, storage]
```

Arrows from application to ports express dependencies on abstractions, not concrete implementations. Choose concrete packages and interfaces only when needed. Prefer Python standard library and small typed contracts; a shared base class or plugin SDK is not required by default.

## Capabilities and integration contracts

An adapter translates external data and exposes supported capabilities. Configuration/registration determines enabled integrations. Distinguish supported, configured, available and authorized states; capability discovery is not authorization. Consumers query capabilities rather than vendor names. Missing optional capabilities must not break unrelated features. A configured but offline device remains visible with an honest availability state; unconfigured features are omitted from normal dashboards.

Define contracts around actual use cases; specify units, timestamps, validity and error semantics. Normalize measurements at boundaries (SI where appropriate, explicit units and ISO currency codes). Use timezone-aware UTC instants internally and local time zones for display and calendar schedules. Preserve forecast issuance and target times. Keep source metadata and freshness where relevant. Never substitute zero for missing data.

New adapters should be addable without changing unrelated domain logic. Reuse contract tests for equivalent providers. Use fakes for deterministic tests; live integration tests are opt-in and must not require private credentials in public CI.

### Read-only capability discovery

`discover_capabilities` takes integration configuration and an injected
`CapabilityPort`. The port returns a snapshot keyed by capability identity
for one integration. The use case reads enabled integrations with at least
one enabled capability and returns those configured capabilities in
configuration order. Readings outside that configuration are ignored.

- Identity consists of an integration instance name, a device-local ID scoped
  to that integration and a capability-local ID scoped to that device. A device
  can have several independently identified probes of one type. Each configured
  capability carries its own logical location, so probes on the same device
  can measure different rooms or areas.
- Temperature uses degrees Celsius and relative humidity uses percent. An
  observation carries a source capability identity and an aware timestamp
  normalized to UTC. Values must be finite, temperatures must be at or above
  absolute zero and humidity must be between 0 and 100 percent inclusive.
- A snapshot can report available, unavailable or unknown. An omitted
  configured capability has unknown availability. A reading can carry an
  observation only when available, and a missing observation is represented
  by `None`.
- If a port read raises or an observation conflicts with its configured
  source or type, discovery reports the affected integration and exception type.
  Its enabled capabilities remain visible with unknown availability, and
  discovery continues with the remaining integrations.

### Startup configuration

The composition root loads [local TOML configuration](configuration.md) with
Python's `tomllib` and validates the whole file before constructing adapters.

An explicit factory registry resolves adapter names at startup. The
composition root routes each integration ID through the existing
`CapabilityPort` and creates a separate adapter instance when discovery
reads that integration. Disabled integrations and integrations without
enabled capabilities never reach a factory. Initialization exceptions follow
the discovery failure contract above.

### Home profile

`load_home_profile` exposes one typed local profile with an IANA timezone,
optional structured address and optional coordinates. Consumers can inspect
whether the effective coordinates were manually configured or resolved.
The PDOK adapter translates BAG-derived results into the shared
`ResolvedAddress` contract. The explicit resolution command writes a local
snapshot bound to the normalized input address. Loading a profile reuses a
matching snapshot without contacting the provider. See the
[configuration guide](configuration.md#home-profile).

### Solar geometry

`SolarGeometry` uses coordinates and an IANA timezone from the Home Profile or
directly from its caller. The calculation boundary returns position, events
and intervals backed by an offline ephemeris. These values have their own
contract independent of observations and `CapabilityPort`.
[Solar geometry guide](solar-geometry.md)

### Solar production forecast

`solar_installation` parses a local, provider-neutral PV description with value
provenance; `solar_model` holds pure formulas; `solar_forecast` combines them
with `SolarGeometry` and stored weather into a presentation-neutral
`SolarForecast`. The engine performs no I/O and receives the weather and clock;
only the command line reads the Morning Studio snapshot. Installation inputs
and forecast outputs have no vendor, country or imagery-provider dependency.
[Solar forecast guide](solar-forecast.md)

The [setup wizard](solar-wizard.md) is an on-demand local process, not a service:
`solar_setup` validates a draft with the same parser and writes the same file,
`solar_roof` holds provider-neutral roof geometry, and `pdok_aerial`, `pdok_parcel`
and `bag3d` are the only Dutch-specific adapters. The page talks only to that process.

### Waste collection dates

`WasteCollection` represents a local date, waste type, source and optional
provider stream identifier. The HVC adapter translates provider responses
into these values. The CLI uses the shared Home Profile for the address and
local reference date. Collection dates use their own contract alongside
measurement observations and capability discovery. [HVC guide](integrations/hvc.md)

### Weather forecasts

The Open-Meteo adapter returns a `WeatherForecast` with model-derived current
conditions and hourly predictions (including hourly irradiance, which the solar
forecast consumes). The forecast contract lives alongside the
other domain values and carries UTC validity, retrieval time, model provenance,
requested and grid coordinates, units and aggregation semantics. The CLI
loads the Home Profile, uses its effective coordinates for one explicit fetch
and converts times to the home timezone for display. Weather estimates use
their own contract independent of device observations and `CapabilityPort`.
[Open-Meteo integration guide](integrations/open-meteo.md)

### Weather observations

The `habiwise.weather_observations` domain models measurements from official,
community and personal stations. `StationIdentity` pairs a provider with its
opaque station ID. `WeatherStation` carries a display name, WGS84 coordinates
and a classification that can be unknown. Classification is independent of
measurement quality. Optional elevation in metres, country, region, supported
variables and reporting cadence use `StationMetadata`. It distinguishes
reported and inferred facts, confirmed absence and unknown metadata. A known
empty set of supported variables is different from an unknown set.

`WeatherObservation` represents one variable at one station. The validity
timestamp labels the measurement according to the source. Retrieval time
records when the response or source was acquired, when known. Both are
normalized to UTC, as are known `MeasurementInterval` boundaries. Live
ingestion requires a retrieval time at or after validity. Historical import
allows unknown acquisition time and requires validity at or before the
known acquisition or local import time. Observation age has no limit.

An interval can carry a start, an end or a duration, depending on the
evidence. When both boundaries are known, the end must be after the start
and any declared duration must equal their difference. A declared duration
is positive. The provider mapping establishes whether validity falls inside
an interval or coincides with a boundary. A KNMI preceding interval ends at
validity, and a WOW nominal reporting bucket starts at validity. A nominal
bucket can extend beyond retrieval. Station reporting cadence alone cannot
establish measurement boundaries. Instantaneous observations can use the
reported time alone. Missing values retain their timestamp and any known
interval. Unknown durations and boundaries remain unspecified. Observation aggregation
covers instantaneous values, interval means, minima, maxima and sums, rates,
cumulative totals and unknown semantics. Compatible quantities reuse
`WeatherVariable` and its canonical unit. Observations use their own
aggregation and interval fields. Forecast aggregation defaults, current
conditions and CLI behavior remain specific to the forecast contract.

Precipitation amount uses `WeatherVariable.PRECIPITATION` in mm. Precipitation
intensity uses `ObservationVariable.PRECIPITATION_INTENSITY` in mm/h.
`ObservationVariable.CUMULATIVE_PRECIPITATION` carries a running total in mm,
such as a daily counter when its meaning is established. Counter reset times
and rate integration windows require source evidence. The contracts perform
no conversion between these quantities.

An unavailable value is `None`, and zero is a valid measurement. Normalized
quality may be verified, provisional, suspect, invalid, missing or unknown.
Provider flags are retained as immutable name and scalar value pairs, including
unmapped codes. A suspect or invalid flag can accompany a retained numeric
value. An unestablished quality mapping stays unknown.

The KNMI EDR adapter maps the GeoJSON catalogue to `WeatherStation` and a
single selected station's CoverageJSON series to `WeatherObservation` records.
The inspection CLI uses configured credentials and one explicitly requested
EDR operation without a Home Profile. The domain contracts are shared without
adapter-specific fields. [KNMI EDR guide](integrations/knmi-edr.md)

The WOW adapter returns one immutable GeoJSON snapshot with shared station
and observation records plus adapter-specific parsing counts. It preserves
each station's upstream bucket timestamp and keeps classification separate
from measurement quality. Generic solar irradiance has its own observation
quantity in W/m² for sources that leave sensor orientation unspecified.
The CLI makes one bundled request without household data and uses the same
snapshot for optional station inspection. [WOW guide](integrations/wow.md)

Provider access follows the [external data rules](../AGENTS.md#external-data-access).
Future KNMI configuration reserves `HABIWISE_KNMI_EDR_API_KEY`,
`HABIWISE_KNMI_OPEN_DATA_API_KEY` and `HABIWISE_KNMI_NOTIFICATION_API_KEY` for
the corresponding services.

### Geographic station discovery

`habiwise.weather_stations` takes the coordinates from the Home Profile and
works with immutable station and observation records. Discovery derives
distance, bearing, sector and per-variable availability without making
provider requests. Selection builds a local core, reserves an official
reference where eligible and adds stations to fill geographic gaps within
the configured radius and count limits. The result presents geographic
coverage separately from sectors with recent numeric observations. Both
operations preserve provider-scoped identity.

The CLI obtains one KNMI EDR catalogue and one WOW snapshot per combined
run at most. It supplies the UTC reference time, WOW bucket-start convention
and preferred official catalogue to the provider-independent functions. A
provider failure leaves records from the other provider available. The
Home Profile and coordinates stay local. Fixed diagnostics keep configuration
and provider exceptions out of the discovery output. Provider labels and
IDs pass through the shared terminal formatter for redaction and escaping.
[Station discovery guide](integrations/weather-stations.md)

### Local observation archive

`habiwise.observation_archive` is a SQLite persistence adapter for the shared
`WeatherStation` and `WeatherObservation` contracts. It stores provider-scoped
identities, versioned station metadata and measurement retrieval events in
atomic batches. The same SQLite transaction records a completed historical
chunk and its observations. Shared provenance includes source scope, version,
acquisition, optional publication, optional artifact fingerprint and local
import time. For archive queries, live receipts are available at retrieval and
historical receipts at local import. Stable receipt ordering uses availability
and a tie-breaker, and revisions group consecutive equal content among
eligible receipts. Each receipt preserves its pinned station context, which
can be unknown for an identity-only historical station. Raw WOW source UUIDs
distinguish coavailable records. Their upstream receipt and update times and
row-level locations remain part of source provenance.

`habiwise.observation_archive_cli` composes the archive and the existing
KNMI EDR and WOW adapters. Inspection and KNMI historical scope preview run
offline. The historical import issues bounded, explicitly requested KNMI
location queries. Archive data has no Home Profile dependency. The evolved
pre-release schema remains v1 and rejects earlier layouts without changing
their files. `habiwise.wow_history` streams local monthly gzip artifacts with
bounded batches. SQLite stages receipt keys in the same transaction that
publishes availability and completion after the artifact passes its final
integrity checks. [Observation archive guide](observation-archive.md)

### Observation refresh

`habiwise.provider_refresh` assesses per-parameter freshness and plans and runs
one explicit cycle. It uses a clock, an acquisition callable and a storage port.
`habiwise.knmi_refresh` supplies the collection-specific policy and canonical
scopes and calls the existing EDR location adapter. The CLI composes these
parts and reports current archive coverage separately from source health.
The same cycle can serve another caller or trigger without a permanent runtime.

SQLite is the shared source of observations and refresh coordination. A short
write transaction rechecks local data and claims the source and station scope
before the request. Provider I/O runs outside the transaction. A second
transaction commits normalized observation receipts and successful persistence
together. Source gates and attempt records survive restarts. A timed reservation
lets another process recover after interruption and prevents a superseded
attempt from committing. `refresh-knmi`, `process-knmi` and `import-knmi`
share the source gate on the same archive file. Each samples the reservation
time under the write lock. Local observation availability uses the transaction
timestamp, with provider retrieval recorded separately. Other archives and
applications are not coordinated.
[KNMI refresh guide](integrations/knmi-edr.md#refresh-selected-observations)

### KNMI notifications and event-driven collection

The KNMI MQTT adapter owns broker authentication, the scoped subscription,
session settings, payload validation, event fingerprints and manual
acknowledgement. For the supported KNMI ten-minute dataset v1.0, the file
timestamp is the reporting interval end and EDR validity. The diagnostic CLI
prints events without archive access.

`habiwise.event_collection` holds the provider-neutral application logic:
events, work items, coalescing, priority, fairness, tick assessment and a
bounded processing cycle behind storage and acquisition ports.
`habiwise.knmi_refresh` composes it with the EDR adapter and the shared source
gate. The archive adapter commits each event and its work before the MQTT
adapter acknowledges it. Event identity (CloudEvents source and ID) is
separate from work identity (source, station, parameters and validity).
Network I/O runs outside SQLite write transactions. Observations, provenance,
the work outcome and the gate release commit together. Event snapshot provenance
records the response time axis without satisfying historical resume checkpoints.
Only durably recorded absent ticks consume the availability budget. Generation
counters keep updates that arrive during a request. Commands run explicitly and
boundedly; there is no service. Bounded MQTT sessions reconnect with limited
backoff, and gap recovery plans persistent, bounded recovery work in the archive
without contacting the provider, then reuses the same acquisition work and gate.
[Weather data collection](weather-data-collection.md)
· [Gap recovery](weather-data-recovery.md)
· [KNMI notification guide](integrations/knmi-notifications.md)

### Time integrity

Durable stamps come from one immutable anchored clock per command rather than
from the raw wall clock. `habiwise.time_integrity` is a pure policy module: a
`TimeGuard` anchors the wall time once, advances it with the monotonic clock and
classifies the clock as trusted, attested, unverified or anomalous from
read-only evidence (times the archive already recorded, provider observation
times and the kernel's own clock state where the platform offers it). A fixed
fail-closed matrix says which operations each class permits. The guard lives in
a context variable, so each command, thread and task has its own. The command
boundary in `_time_cli` assesses the clock before the command starts and refuses
with exit status 3 before any write or provider contact, and the archive's
single write choke point authorizes every durable transaction again with
evidence read inside that transaction and rechecks it at commit. A fresh
decision is also taken immediately before each provider dispatch, and settlement
under an untrusted clock is limited to records the invocation itself created.
Reading and previewing always work.
Domain and planning functions stay clock-free and take an injected `now`; only
adapters and the command boundary read time. Nothing sets the clock, contacts a
time service or runs a subprocess, and the archive schema is unchanged.
Protection covers the archive command line, not library use.
[Time integrity](time-integrity.md)

Provider acquisition adds one more boundary: `process-knmi --expect-group`
confirms the previewed work group inside the reservation transaction, so a
request is made only for the group the operator reviewed.

### Morning briefing prototype

The [Morning Studio](morning-studio.md) is a static browser prototype with its
own unstable briefing contract. Scenario inputs, a DOM-free briefing model and
the presentation stay separate, so the model can later move into the Python
application layer and serve native clients. Its only Habiwise input is an
optional local snapshot of solar times written by `habiwise.morning_studio`
from the Home Profile, without coordinates or provider requests.

## Runtime and data

Target a locally hosted Linux/Raspberry Pi deployment initially. A single process or modest container composition is preferred until measured needs justify alternatives. Home Assistant may provide device connectivity; Habiwise owns its own application decisions, not a duplicate device ecosystem. Choose storage, transport, API framework and scheduling mechanisms in the first relevant use case rather than now.

Keep household configuration, secrets, detailed telemetry, logs and backups outside version control. External network access is integration-specific and explicit. Use established authentication and cryptographic libraries, least privilege and secure defaults; never build a custom OAuth or encryption protocol. No inbound internet exposure or public self-hosted CI runner on the home network. Public research sharing is opt-in and separately governed; coarse metadata is not automatically anonymous.

## Physical control

Separate observations, recommendations and commands. Before a command can execute, check explicit user authorization, current availability, supported capability, data freshness and safety constraints. Default to advisory/simulation mode; provide manual override, bounded retries and clear failure reporting. Do not blindly retry non-idempotent commands. No unsafe remote starts or power cycling to bypass appliance safeguards.

## Evolution

Start with one vertical slice and defer databases, web frameworks, message brokers, ML infrastructure, public research ingestion and SDKs until requirements justify them. Follow the [versioning and compatibility policy](../CONTRIBUTING.md#versioning-and-backwards-compatibility) for public APIs and data schemas.

Future research should retain provenance, compare simple baselines and use time-aware evaluation without future leakage. Public results require privacy and licensing review before publication.

See [principles](principles.md) and [vision](vision.md).
