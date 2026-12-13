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

The composition root loads a local TOML file once using Python's
`tomllib`. A blank file or an empty `integrations` array is valid.
For a populated file, the schema uses these fields.

| Table | Field | Accepted values |
| --- | --- | --- |
| `[[integrations]]` | `id` | Required integration ID, unique within the file. |
| | `adapter` | Required adapter name. The registry currently supports `simulated`. |
| | `enabled` | Optional boolean, defaults to `true`. |
| | `capabilities` | Required array of capability tables. Use `capabilities = []` for an integration with no capabilities. |
| `[[integrations.capabilities]]` | `device`, `id` | Required local IDs. A capability ID must be unique within its device and integration. |
| | `type` | Required capability type, either `temperature` or `relative humidity`. |
| | `location` | Required logical location name. |
| | `enabled` | Optional boolean, defaults to `true`. |
| | `value` | Optional simulated measurement in degrees Celsius or percent. It must satisfy the domain's measurement bounds. |
| | `availability` | Optional simulated status, one of `available`, `unavailable` or `unknown`. Defaults to `available` when a value is present and `unknown` otherwise. Only `available` accepts a value. |

IDs and locations are nonempty strings without surrounding whitespace.
The simulator uses a fixed UTC observation time. The loader rejects unknown
fields and validates all entries, including disabled ones, before creating
any adapters. Errors identify the field using zero-based array positions
or report the parser's position for malformed TOML when available. They omit
input values. The example CLI reports a configuration error on stderr and
exits with status 2.

An explicit factory registry resolves adapter names at startup. The
composition root routes each integration ID through the existing
`CapabilityPort` and creates a separate adapter instance when discovery
reads that integration. Disabled integrations and integrations without
enabled capabilities never reach a factory. Initialization and read
exceptions follow discovery's failure handling, so affected capabilities
stay visible with unknown availability and discovery proceeds with the
remaining integrations. [Fictional example](../integrations.example.toml)

## Runtime and data

Target a locally hosted Linux/Raspberry Pi deployment initially. A single process or modest container composition is preferred until measured needs justify alternatives. Home Assistant may provide device connectivity; Habiwise owns its own application decisions, not a duplicate device ecosystem. Choose storage, transport, API framework and scheduling mechanisms in the first relevant use case rather than now.

Keep household configuration, secrets, detailed telemetry, logs and backups outside version control. External network access is integration-specific and explicit. Use established authentication and cryptographic libraries, least privilege and secure defaults; never build a custom OAuth or encryption protocol. No inbound internet exposure or public self-hosted CI runner on the home network. Public research sharing is opt-in and separately governed; coarse metadata is not automatically anonymous.

## Physical control

Separate observations, recommendations and commands. Before a command can execute, check explicit user authorization, current availability, supported capability, data freshness and safety constraints. Default to advisory/simulation mode; provide manual override, bounded retries and clear failure reporting. Do not blindly retry non-idempotent commands. No unsafe remote starts or power cycling to bypass appliance safeguards.

## Evolution

Prefer additive versioned public APIs and data schemas; do not silently change meaning or remove fields. Test compatibility and migrations before release, document deprecation and breaking changes. SemVer applies to the documented public contract; keep schema/model versions independent where useful. Start with one vertical slice and defer databases, web frameworks, message brokers, ML infrastructure, public research ingestion and SDKs until requirements justify them.

Future research should retain provenance, compare simple baselines and use time-aware evaluation without future leakage. Public results require privacy and licensing review before publication.

See [principles](principles.md) and [vision](vision.md).
