# KNMI file notification diagnostics

Task 023A can preview or explicitly listen for file events for KNMI's
ten-minute in-situ meteorological observations, version 1.0. The receiver
reports what arrives on MQTT. Automatic EDR collection, corrections and gap
recovery are tracked in [issue #44](https://github.com/GigaaG/habiwise/issues/44).
The diagnostic has offline coverage. Maintainer MQTT and paired EDR evidence
are pending.

## Provider contract

| Item | Documentation and diagnostic behavior |
| --- | --- |
| Broker | KNMI specifies `mqtt.dataplatform.knmi.nl:443` over WebSockets and recommends MQTT 5.0. It also supports MQTT 3.1.1. The published Paho example uses Paho's default `/mqtt` path implicitly. Habiwise configures it explicitly and uses the system trust store, hostname verification, and TLS 1.2 or newer. The exact TLS versions offered by the broker and live interoperability remain untested here. |
| Authentication | KNMI authenticates using the Notification API key as the MQTT password. The username is unused, and the diagnostic sends the example's `token` placeholder. Set `HABIWISE_KNMI_NOTIFICATION_API_KEY` privately. EDR uses its own key. |
| Client identity | KNMI calls for a stable, unique, self-generated ID per client. The diagnostic takes a locally generated UUID4 to reuse across runs. Reuse it for sequential diagnostics only. A second connection with the same ID displaces the first. Keep diagnostic and future production IDs distinct. |
| Topics | KNMI documents a scoped wildcard ending in `/1.0/#`. The diagnostic subscribes to the two exact documented topics below in one request. |
| Delivery | KNMI supports QoS 0 and QoS 1. The AsyncAPI binding describes file events as QoS 1 and non-retained. The diagnostic requests QoS 1 and reports both granted and actual delivery QoS, along with duplicate and retain flags. Delivery may be duplicated and can arrive out of order. |
| Sessions and replay | MQTT 5 clean start discards prior state for the ID. A session configured with clean start off and positive expiry can resume with the same ID and recover eligible queued QoS 1 deliveries. KNMI increased the maximum storage time for sessions and undelivered messages from one hour to 24 hours on 2026-04-30. Its example requests 86,400 seconds. The diagnostic uses clean start and expiry zero and connects once. It leaves no subscription queue for a later run. KNMI documents no arbitrary historical replay. |
| Limits and fair use | KNMI calls for one stable ID per client, few parallel connections, backoff on reconnect, and a recognizable client. This diagnostic identifies itself as Habiwise, uses one connection and has no automatic reconnect. The references give no numeric session-count, connection-rate, broker packet-size or offline queue-depth limits. The EDR request quota is a separate policy. |

```text
dataplatform/file/v1/10-minute-in-situ-meteorological-observations/1.0/created
dataplatform/file/v1/10-minute-in-situ-meteorological-observations/1.0/updated
```

[KNMI Notification Service](https://developer.dataplatform.knmi.nl/notification-service)
· [AsyncAPI and generated examples](https://tyk-cdn.dataplatform.knmi.nl/notification/index.html)
· [Rendered schema data](https://tyk-cdn.dataplatform.knmi.nl/notification/js/app.js)
· [KNMI service announcements](https://developer.dataplatform.knmi.nl/news)
· [KNMI fair use](https://developer.dataplatform.knmi.nl/fair-use)
· [MQTT 5 standard](https://docs.oasis-open.org/mqtt/mqtt/v5.0/mqtt-v5.0.html)

### Payload and time

The file event is a UTF-8 JSON object with a CloudEvents envelope. Its
`type` identifies `nl.knmi.dataplatform.file.created.v1` or
`nl.knmi.dataplatform.file.updated.v1` and must match the topic. The parser
accepts standard CloudEvents `specversion` `1.0` and KNMI's documented
`1.0.0` example. The embedded `data` object identifies `datasetName`,
`datasetVersion` and `filename`. The schema and generated examples also
show `datacontenttype` and `data.url`. The diagnostic ignores the URL and
other fields it does not need. Both generated examples use a previous dataset
and show the creation type. The update operation and the shared schema
explicitly define the update type. Live evidence for either target topic
is still needed.

The documented `source` and `id` identify an event. In CloudEvents a
duplicate can share the same source and ID. The CLI shows a fingerprint of
that pair and omits the raw values. IDs are documented as unique strings.
Their stability across actual KNMI redeliveries and regenerated events
remains unverified. The MQTT packet ID and DUP flag are transport details.
The schema has no separate file revision, checksum, per-file modification
timestamp or EDR publication timestamp. `datasetVersion` is the dataset's
version. The documented `time`, when supplied, is the occurrence time of
the event. The diagnostic accepts UTC `Z` and `+00:00` and emits UTC.
`received_at` is the local UTC callback time. Future processing should track
its own completion time independently.

For version 1.0 of this dataset, KNMI identifies the reporting interval start
in the filename and uses the interval end for NetCDF and EDR validity.
For example, the file suffix `202501022350.nc` represents the interval
starting at `2025-01-02T23:50:00Z`, with EDR validity
`2025-01-03T00:00:00Z`. The receiver reports both times and validates the
calendar date and ten-minute grid. The reporting interval is independent
of each parameter's aggregation period. KNMI describes file publication
a few minutes after the interval and allows updates for missing readings
up to seven days later. The sources give no bound relating an MQTT event
to availability of the matching reading or correction in EDR.
[KNMI dataset](https://dataplatform.knmi.nl/dataset/10-minute-in-situ-meteorological-observations-1-0)
· [KNMI dataset technical guide](https://dataplatform.knmi.nl/dataset/docs/10-minute-in-situ-meteorological-observations-1-0)
· [CloudEvents 1.0 specification](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md)

### Client implementation

The lock selects Eclipse Paho MQTT 2.2.0, the current stable release at
verification. Eclipse provides security updates for the latest release,
and 2.2.0 includes malformed packet handling improvements. Its Python 3.9+
requirement supports Habiwise's Python 3.12.
The platform-independent wheel supports Windows and Linux with Python's
TLS support. The same wheel is expected to work on a Raspberry Pi with a
supported Python and trust store. Native Pi execution remains unverified.
The permissive BSD-3-Clause option is compatible with Habiwise's licence
when Paho's distribution notices are preserved. Paho provides MQTT 5,
WebSockets, callback API v2 and optional manual acknowledgement. Here it
acknowledges QoS 1 automatically after the callback returns.
[PyPI release and licensing](https://pypi.org/project/paho-mqtt/2.2.0/)
· [Paho client documentation](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html)
· [Paho release notes](https://eclipse.dev/paho/files/paho.mqtt.python/html/changelog.html)
· [Paho security policy](https://github.com/eclipse-paho/paho.mqtt.python/security)

The session accepts 1–1,800 seconds and 1–100 deliveries. It sets a socket
setup timeout of up to five seconds per blocking operation and waits up to
15 seconds each for CONNACK and SUBACK, within the overall monotonic session
budget. OS name resolution and the library's synchronous, multi-operation
WebSocket setup can overrun the application budget before the MQTT loop
begins. In the receive loop, waits are limited to one second and remaining
session time. MQTT 5 requests at most one unacknowledged QoS 1/2 delivery and
a 9 KiB maximum MQTT packet. The parser rejects payloads above 8 KiB and
the delivery budget also caps pending summaries. Invalid data produces a
fixed rejection reason. Provider-supplied URLs, raw payloads, and broker
error strings stay out of output. There is no MQTT client logging, EDR I/O,
file download, household information in the request, or archive access.

## Windows maintainer MQTT validation

Run in PowerShell from the Task 023A checkout. Keep the existing Notification
Service API key in the local environment. Generate a dedicated UUID once
and reuse it on this installation, including after opening a new shell.
The UUID is a client identifier and can be saved privately for later reuse.

```powershell
uv sync --locked
if ([string]::IsNullOrWhiteSpace($env:HABIWISE_KNMI_NOTIFICATION_API_KEY)) {
    throw "Set HABIWISE_KNMI_NOTIFICATION_API_KEY privately before the live step."
}
"KNMI Notification key is present."
if (-not $env:HABIWISE_KNMI_NOTIFICATION_DIAGNOSTIC_ID) {
    $env:HABIWISE_KNMI_NOTIFICATION_DIAGNOSTIC_ID = [guid]::NewGuid().ToString()
}
uv run --locked python -m habiwise.knmi_notification_cli --seconds 1800 --max-messages 3
uv run --locked python -m habiwise.knmi_notification_cli --live --client-id $env:HABIWISE_KNMI_NOTIFICATION_DIAGNOSTIC_ID --seconds 1800 --max-messages 3
```

The preview needs no key and shows the endpoint, topics and bounds. The
live command prints one JSON record per connection or subscription status,
delivery and stop reason. Use Ctrl+C to stop early and disconnect. Keep
the structured records for review, including granted QoS, any rejections and
whether the run reached its limit or timed out. Three deliveries are a target
sample. The broker may send fewer and the sample may contain one event type
only. Rejected and duplicate deliveries count toward the limit. On an error,
keep the safe diagnostic and leave time before intentionally connecting again.

## Separate EDR availability probe

After MQTT validation, choose one successfully parsed event. Prefer a recent
`created` event when investigating initial availability. Select Berkhout
(`0-20000-0-06249`) and `ta,ff` only. The command below authorizes one
historical location query for the exact validity tick using the existing
adapter and its timeouts. Avoid overlapping other KNMI EDR requests,
leave at least the existing provider spacing of 10 seconds, and honor any
outstanding backoff or `Retry-After` from other uses of the same key. This
standalone probe uses no archive, so apply the shared-use limits manually.

```powershell
if ([string]::IsNullOrWhiteSpace($env:HABIWISE_KNMI_EDR_API_KEY)) {
    throw "Set HABIWISE_KNMI_EDR_API_KEY privately before the EDR probe."
}
$received = Read-Host "Paste received_at from one notification record"
$valid = Read-Host "Paste valid_at from the same notification record"
$probe = "initial"
@'
import json
import sys
from datetime import UTC, datetime, timedelta

from habiwise import knmi_edr
from habiwise.knmi_refresh import PARAMETERS, POLICY

received, requested = map(datetime.fromisoformat, sys.argv[1:3])
if any(value.utcoffset() != timedelta(0) for value in (received, requested)):
    raise SystemExit("Use the UTC timestamps from the same notification.")
end = requested + knmi_edr.HISTORY_STEP
names = ("ta", "ff")
knmi_edr.historical_period(requested, end)
knmi_edr.configured_api_key()
started = datetime.now(UTC)
timing = {
    "probe": sys.argv[3],
    "notification_received_at": received.isoformat(),
    "request_started_at": started.isoformat(),
    "requested_valid_at": requested.isoformat(),
}
try:
    result = knmi_edr.fetch_history("0-20000-0-06249", requested, end, parameters=names)
except knmi_edr.KnmiProviderError as error:
    failed_at = datetime.now(UTC)
    retry_at = failed_at + POLICY.initial_backoff
    if isinstance(error.retry_delay, timedelta):
        retry_at = max(retry_at, failed_at + error.retry_delay)
    elif isinstance(error.retry_delay, datetime):
        retry_at = max(retry_at, error.retry_delay)
    print(json.dumps({**timing, "error": error.reason, "retry_at": retry_at.isoformat()}))
    raise SystemExit(1) from None
print(json.dumps({
    **timing,
    "retrieved_at": result.retrieved_at.isoformat(),
    "returned_valid_at": sorted({row.valid_at.isoformat() for row in result.observations}),
    "parameters": {
        name: {
            "present_at_requested_validity": any(
                row.variable == PARAMETERS[name] and row.valid_at == requested
                for row in result.observations
            ),
            "has_value_at_requested_validity": any(
                row.variable == PARAMETERS[name]
                and row.valid_at == requested
                and row.value is not None
                for row in result.observations
            ),
        }
        for name in names
    },
}))
'@ | uv run --locked python - "$received" "$valid" "$probe"
```

Consider one later, explicitly authorized probe for the same tick only if
the first result was empty, had missing readings, or had a retryable failure.
Wait at least ten minutes after the initial probe and until any later retry
time from the provider or current refresh state. Run the same command block
with `$probe = "follow-up"` and the same two timestamps. Stop after that
probe. Preserve the initial output so its request and retrieval times remain
visible. A successful response establishes availability at retrieval time.
The earliest EDR publication time and synchronization guarantees remain
unknown. An updated file event gives no station-level diff. The probe can
observe the current EDR value, and evaluating a correction would require a
prior snapshot for comparison.
[KNMI EDR API](https://developer.dataplatform.knmi.nl/edr-api)
· [Existing archive refresh policy](knmi-edr.md#refresh-selected-observations)

## Decisions for Tasks 023B and 023C

- **Durable receipt and session.** Use a short SQLite transaction in the
  same archive to persist the normalized event and receipt time. Use one
  stable per-installation production ID, clean start off, and a bounded
  expiry of at most 24 hours. Confirm `session_present` and subscribe when
  session state is absent. Use Paho manual acknowledgement for QoS 1 after
  durable receipt, including when a duplicate already exists. Keep callback
  work short and verify broker behavior on process interruption before
  relying on resume. Reconnect with bounded backoff and jitter.
- **Event identity and corrections.** Start with a unique source and ID
  constraint once live evidence confirms their suitability. Keep filename
  and validity for routing. Different IDs for one filename may represent
  separate updates. QoS flags and packet IDs cannot establish uniqueness.
  Treat an update as a targeted revisit of the affected window for selected
  stations, eligible even when ordinary freshness would suppress a fetch.
  The resulting fetch still observes provider gates.
- **Request coordination and coalescing.** Share the existing archive
  source reservation and gate across refresh, notification work and KNMI
  historical imports. Reuse the ten-minute grid and group adjacent eligible
  ticks per station and selected parameter set into bounded EDR queries.
  Give current windows first claim when the gate opens. Keep deferred station
  and correction work eligible for later runs, since today's refresh cycle
  returns immediately when the gate defers a station. Bound the total work
  and reserve a small budget for older work when current requests allow it.
- **Publication lag and completion.** Treat a notification as a signal to
  check EDR. An empty or sparse response may still be missing late data.
  Give these windows bounded retry eligibility using observed timing and the
  existing backoff and provider policy. Historical import completion records
  a successful processing attempt and should remain eligible for targeted
  revisits. Perform network I/O outside the write transaction, then atomically
  commit normalized observations, receipts, and event result using the
  existing attempt fencing pattern.
- **Recovery and retention.** Resume eligible broker deliveries when possible.
  Reconcile a bounded recent range through EDR if the MQTT session is lost
  or expired, using separate limits for gaps and corrections. Retain
  completed event identities across at least the broker replay horizon and
  the agreed correction window. KNMI's documented seven-day period for late
  readings informs that window. Prune terminal event records under explicit
  age and size limits and preserve actionable pending work.

Confirm the live envelope, granted and delivered QoS, identity behavior,
and plausible EDR delay before choosing retry and retention values. Task
023A leaves the archive schema at version 1.
