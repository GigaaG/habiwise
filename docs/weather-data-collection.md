# Weather data collection

This guide explains how Habiwise collects KNMI weather station observations,
from a provider notification to an archived measurement. It is the
authoritative reference for the collection defaults. Read it in three layers:

1. [What happens, in plain language](#what-happens-in-plain-language)
2. [How it works](#how-it-works) and [design decisions](#design-decisions)
3. [Operational runbook](#operational-runbook), [scenarios](#scenarios),
   [glossary](#glossary) and [configuration reference](#configuration-reference)

Recovery after interruptions has its own guide:
[weather data recovery and reconciliation](weather-data-recovery.md).
Provider details stay in the integration guides:
[KNMI notifications](integrations/knmi-notifications.md),
[KNMI EDR observations](integrations/knmi-edr.md) and the
[observation archive](observation-archive.md).

**Status.** Task 023B implements event-driven collection as explicit, bounded
commands. The maintainer validated it live on Windows (three genuine
notifications, one EDR request, four observations). Task 023C adds bounded
reconnection, gap recovery, reconciliation and persistent fairness, described
in the [recovery guide](weather-data-recovery.md). Automated tests cover both
offline with fake clocks, a fake broker and a fake EDR provider. Live
validation of recovery is pending. Nothing runs in the background: there is no
service and no scheduler
([#44](https://github.com/GigaaG/habiwise/issues/44)).

## What happens, in plain language

### Why collect observations

Habiwise wants to know what the weather actually did near your home. A
weather station measures temperature, wind and other values every ten
minutes. Habiwise keeps a local copy of selected stations so later features
can compare forecasts with reality, explain what happened yesterday or work
while the internet is unavailable.

There are three kinds of weather data:

- **Current observations** are recent station measurements, for example the
  temperature in Berkhout measured at 15:00 today.
- **Historical observations** are the same kind of measurements for an
  earlier period, for example a week in July 2022, imported once in bulk.
- **Forecasts** are model predictions of the future. They are a different
  product. See the [forecast guide](integrations/open-meteo.md).

### Why listen for notifications

KNMI publishes a new file with all station measurements every ten minutes.
Habiwise could ask "is there anything new?" every few minutes, but most of
those questions would be wasted. Instead, KNMI's notification service sends a
short message when a file is published (`created`) or changed (`updated`).
Habiwise listens for those messages and asks for data only when there is
something new to fetch.

A notification is a doorbell, not a parcel. It says "file 15:00 is ready" and
names the file. It does not contain the measurements. Habiwise then asks KNMI's
data service (EDR) for just the stations and values you selected, rather than
downloading the national file.

### How Habiwise avoids unnecessary requests

- It writes each notification to the local archive first and recognizes the
  same notification when it arrives again.
- It waits one minute before fetching. In the maintainer's live sample, an
  update followed the original about 30 seconds later. Both can then be served
  by one request.
- It combines adjacent ten-minute windows for one station into one request.
- The managed commands `refresh-knmi`, `process-knmi` and `import-knmi` share
  one request gate per archive. It spaces requests and delays the next request
  when KNMI is unavailable or asks the app to slow down.

### Updated measurements

KNMI can update a file for up to seven days, for example when a station
reports late. An update says that something in the file changed, not which
station or value. Habiwise therefore fetches the selected stations again for
that window, even when it already has a value. If the value is unchanged,
the archive records that it was confirmed again. If it changed, the archive
keeps the old value and adds the new one as a revision.

### Missing and delayed information

Habiwise never invents values. When KNMI responds successfully and the archive
records the response, a missing window counts as one data-availability attempt.
Five such responses mark the window **incomplete**. A reported window with a
null or omitted parameter is **partial**. Processing completes for that window
and Habiwise keeps the response coverage for later inspection.

### When a provider fails

If KNMI times out or asks Habiwise to slow down, the work stays queued and the
shared gate records when KNMI can be contacted again. When a response cannot
be saved, the work waits for a separate local retry. Neither situation uses an
attempt to determine whether measurements are missing. Rejected credentials
or access require intervention. A permanently rejected station query ends
with an `invalid` status so it does not keep sending requests.

### Automatic and manual parts

| Automatic within a command | Still manual |
| --- | --- |
| Saving notifications before confirming them to KNMI | Starting each receive session with `receive-knmi --live`, or one bounded `collect-knmi` session |
| Recognizing repeated notifications | Starting each processing cycle with `process-knmi --execute` |
| Grouping work and choosing what to fetch first | Importing history older than the seven-day recovery horizon |
| Request spacing, backoff and retry timing | Fixing credentials after a permanent failure |
| Removing old notification records | Running Habiwise as a background service |
| Within `collect-knmi`: reconnecting, finding missing ticks and revisiting partial ones ([recovery guide](weather-data-recovery.md)) | Starting each `collect-knmi` session |

## How it works

### Components

```mermaid
flowchart TD
    knmi["KNMI publishes a ten-minute file"] --> broker["KNMI MQTT broker"]
    broker -->|"file event, QoS 1"| receiver["receive-knmi --live"]
    receiver -->|"one short transaction"| events[("notification_events and notification_work")]
    receiver -->|"acknowledge after commit"| broker
    events --> processor["process-knmi --execute"]
    processor -->|"claim"| gate[("shared request gate in refresh_sources")]
    processor -->|"one location query per group"| edr["KNMI EDR API"]
    edr --> processor
    processor -->|"one short transaction"| archive[("observations, provenance and work outcome")]
```

| Module | Responsibility |
| --- | --- |
| `knmi_notifications` | MQTT adapter: authentication, the two exact topics, session settings, payload validation, event fingerprint and manual acknowledgement. Also the separate diagnostic receiver. |
| `event_collection` | Provider-neutral application logic: event and work types, coalescing, priority, fairness, tick assessment and the bounded processing cycle. It has no SQL or network code. |
| `knmi_refresh` | KNMI composition: selection limits, parameters, the shared gate key, failure classification, collection defaults and the closed-tick EDR acquisition. |
| `knmi_edr` | EDR HTTP adapter, including `fetch_ticks` for an aligned closed range of ten-minute ticks. |
| `provider_refresh` | Shared source gate rules: spacing, `Retry-After`, backoff and reservations, also used by refresh and historical imports. |
| `observation_archive` | SQLite persistence for events, work, the gate, observations and provenance, with every transaction boundary. |
| `_event_cli` | The `receive-knmi`, `process-knmi` and `event-status` archive subcommands. |
| `recovery`, `collection_session`, `_recovery_cli` | Gap recovery, reconnect supervision and the `recover-knmi` and `collect-knmi` subcommands. See the [recovery guide](weather-data-recovery.md#components). |

### Notification transport

`receive-knmi --live` opens one MQTT 5 connection over secure WebSockets to
`mqtt.dataplatform.knmi.nl:443/mqtt` and subscribes to the `created` and
`updated` topics of the ten-minute in-situ dataset version 1.0 at QoS 1. The
production session is separate from the diagnostic:

- Its client ID is a UUID4 created once per archive and stored in
  `notification_sessions`. It never equals the diagnostic ID, so a diagnostic
  run cannot displace or consume the production session.
- It connects with clean start off and a session expiry of 86,400 seconds,
  KNMI's documented maximum. While the session lives, the broker keeps the
  subscription and unacknowledged QoS 1 deliveries for that client ID.
- It reports whether the broker had a session. It subscribes when the broker
  has no session or the archive has no recorded subscription. Otherwise it
  reports `Resumed` and does not subscribe again.
- It allows one unacknowledged QoS 1 delivery at a time (`ReceiveMaximum` 1)
  and a 9 KiB packet. Payloads above 8 KiB are rejected.
- A session ends at the time or delivery limit, on Ctrl+C or on an error. There
  is no automatic reconnect.

When the limit is reached, later QoS 1 deliveries are left unacknowledged.
MQTT 5 requires a resumed session to redeliver unacknowledged QoS 1 messages.
Their redelivery by KNMI
after a reconnect has not been observed yet.

### Durable acknowledgement boundary

For each delivery the receiver parses and validates the payload, then commits
the normalized event and its work in one short `BEGIN IMMEDIATE` transaction.
Only after the commit does it call Paho's manual acknowledgement for QoS 1.
QoS 0 deliveries are counted separately and have no PUBACK or replay
guarantee. Persistence runs in the receive loop, outside the network callback.

| Situation | Archive | QoS 1 PUBACK | Effect |
| --- | --- | --- | --- |
| New valid event | Event and work committed | Yes | Work becomes eligible after coalescing |
| Same identity, same content | Delivery count increased | Yes | No new work |
| Same identity, different content | Original kept, conflict count increased | Yes | No new work |
| Malformed or unsupported payload | Rejected counter increased, payload not stored | Yes | No work, fixed reason shown |
| Archive write fails, archive busy, or admission limit reached | Nothing committed for this delivery | No | Session stops with an error. A resumed broker session can redeliver the QoS 1 message |
| Process stops before commit | Nothing committed | No | Same as above |
| Process stops after commit, before acknowledgement | Event committed | No | Redelivery is recognized as a duplicate and acknowledged |

This is at-least-once receipt with local deduplication, not exactly-once
delivery. A delivery lost by the broker, for example after the session expired,
is not recovered by Task 023B.

The archive stores the event type, filename, interval start, validity, event
time, receipt time, delivery and conflict counts, and a SHA-256 fingerprint.
It never stores the raw payload, the signed download URL, the raw CloudEvents
`source` and `id`, MQTT packet IDs, broker error text or credentials.

### Event identity

The event identity is the SHA-256 fingerprint of the CloudEvents `source` and
`id` pair, unique per notification source. CloudEvents defines that pair as
the identity of an event. The filename, validity time, MQTT packet ID, DUP
flag and event time are not identities. The live sample showed a `created` and
an `updated` event for one file with distinct IDs, so filename deduplication
would drop a real update. Whether KNMI keeps the same `id` when it redelivers an
event is still unverified.

### Work identity and capture scope

One event creates work for every station in the selection of the receiving
command. A work item is identified by:

- the EDR source, including the dataset version
- the exact station ID
- the sorted parameter set
- the validity time

The selection is captured on each work item at receipt time. Running a later
command with different stations or parameters creates separate work and never
reinterprets earlier work. There is no expansion to all stations or all
parameters. One work item can link to several events. A `created` event and an
`updated` event for the same file share one work item.

A new event for existing work:

| Existing work | Result | Effect |
| --- | --- | --- |
| None | `new` | Pending, due after the coalescing window |
| Pending without a claim | `merged` | Generation increases. A waiting retry can become due sooner, with a reset data-availability count |
| First event received after a claim | `merged` | Starts a new 60-second deadline for the follow-up, and advances the generation |
| More events after that claim | `merged` | Advance the generation and preserve the follow-up deadline |
| Completed or incomplete | `reactivated` | Pending again with a new deadline and a reset data-availability count |
| Invalid | `invalid work` | Event is linked to the settled item without starting another request for that identity |

A `created` event gives work the `publication` motivation and an `updated`
event gives it `correction`. A merged `created` event changes it to
`publication`.

### Coalescing

New work is due 60 seconds after its first event. A burst during a claim
likewise uses the deadline set by the first receipt after that claim.
Neither burst can postpone its deadline by continuing to arrive. When work
becomes eligible, the planner combines adjacent
ten-minute ticks with the same source, station and parameters into one group of
up to 72 ticks (12 hours). Each group is one EDR location query for a closed
range of ticks. Different stations or parameter sets are never combined.

### Prioritization and fairness

| Priority | Rule |
| --- | --- |
| `current` | A publication valid within the last hour |
| `recent` | Any work valid within the last 24 hours |
| `older` | Everything else |

A group takes the best priority of its ticks. Groups are ordered by priority,
then by how long they have waited, then by station and time, so the order is
deterministic. Fairness is persistent: after four consecutive priority claims
the next claim serves the group that has waited longest. The count lives in the
archive (`collection_state`), advances only when a claim is reserved and
survives restarts, so it works with a budget of one. If a cycle with a budget
above one reaches its last configured slot, that slot also serves the
longest-waiting group. Rate limits, backoff, an invalid scope or the gate can
defer requests, so this is not an unconditional progress guarantee. Groups
never mix provider events with local recovery work. See the
[recovery guide](weather-data-recovery.md#persistent-fairness).

### Acquisition and tick outcomes

`process-knmi --execute` runs one cycle:

1. In one write transaction, read pending work, plan groups, choose one and
   claim both the shared source gate and the group's work rows.
2. Outside any transaction, send one EDR location query for the group's
   station, parameters and closed tick range.
3. In one write transaction, check that the claim is still current, store the
   observations and their provenance, record each tick's outcome and release
   the gate.

The cycle repeats up to the request budget. It waits at most one source
spacing (10 seconds) between its own requests. It never waits for backoff,
`Retry-After` or another process's request.

| Tick outcome | Meaning | Next state |
| --- | --- | --- |
| `complete` | The tick is in the response with a value for every selected parameter | Completed |
| `partial` | The tick is in the response, but a parameter is null or omitted | Completed, not retried |
| `not-yet-available` | A successful response does not contain the tick | Retry |
| `rate-limited`, `timeout` or other source-wide failure | No usable response | Pending behind the shared gate |
| `credentials-rejected`, `access-denied`, `configuration-required` | Key or access needs attention | Pending behind the shared gate |
| Temporary scope failure, such as `http-error` without `Retry-After` | This query failed | Retry in 10 minutes |
| `archive-error` | The response could not be stored | Retry in 5 minutes |
| `invalid-scope` | KNMI rejected the query with HTTP 400 without `Retry-After`, or its local scope is invalid | Terminal `invalid` for this work identity |
| `updated` | A newer event arrived during the request | Pending until the deadline established by the first such event |

A response with no ticks at all is successful but empty. Its ticks are
`not-yet-available`.

### Retry and terminal states

A data-availability retry is due 10, 20, 40 and then 60 minutes after each
durably recorded response that omits the tick. The fifth such response marks
the work **incomplete**, at least 130 minutes after the first one. A successful
response that reports the tick completes processing even if its coverage is
partial. These delays are engineering defaults. Gate deferrals, provider
failures, invalid requests and archive failures leave the data count unchanged.

Incomplete work is terminal for that generation. A later distinct event can
reactivate it. Invalid work stays terminal for the same identity while its row
is retained. Correct the station or parameters in the receiver to create work
for the corrected scope on subsequent deliveries. A pending item established
by an older selection keeps that scope.
Task 023B does not search for missing windows by itself.

### Corrections

Correction work does not consult freshness. Fresh observations from
`refresh-knmi` and completed historical import chunks do not suppress it. The
processor writes the response as a new provider snapshot through the same
import path as historical imports. An unchanged value receives a new receipt
in its existing revision. A changed value starts a new revision, and the
previous value stays queryable with `--history`. Habiwise does not infer which
station changed, because the update event does not say.

### Shared request coordination

```mermaid
flowchart TD
    refresh["refresh-knmi --execute"] --> gate
    events["process-knmi --execute"] --> gate
    imports["import-knmi --execute"] --> gate
    gate{"shared KNMI request gate"} -->|"eligible: reserve"| edr["KNMI EDR"]
    gate -->|"in-progress, spacing, rate-limited or backoff"| defer["defer and report the next allowed time"]
    edr -->|"result in the same transaction"| release["release the gate, record health and backoff"]
    outside["ingest-knmi, the standalone EDR probe, other archives and other applications"] -.->|"not coordinated"| edr
```

One row in `refresh_sources`, keyed by the KNMI EDR source and dataset version,
coordinates every participating request from one archive file:

| Gate decision | Meaning |
| --- | --- |
| `eligible` | A request may be reserved now |
| `in-progress` | Another request holds an unexpired reservation |
| `spacing` | Less than 10 seconds have passed since the last request |
| `rate-limited` | The provider limited requests. The gate uses the later of backoff and any `Retry-After` |
| `backoff` | Earlier source-wide failures delay the next request |

Each managed command samples its reservation time after taking the SQLite
write lock. Reserving the gate and claiming the work happen in the same transaction. A
reservation lasts two minutes. If a process stops, the next process can claim
after that time. The completion of a superseded reservation is rejected, so it
cannot publish a stale result. Source-wide failures (rate limiting, server
and network errors, timeouts and credential or access errors) apply a backoff
of 10 minutes, doubling to at most one hour, or a later `Retry-After`. The
source health names credential, access and configuration failures. After
fixing the key or access privately, rerun an explicit cycle after the gate
opens. A successful response clears the source backoff.

| Command | Participates | Its own limits |
| --- | --- | --- |
| `refresh-knmi --execute` | Yes | 3 requests per cycle, 10 minutes per station |
| `process-knmi --execute` | Yes | 3 requests per cycle by default, at most 10 |
| `import-knmi --execute` | Yes | 25 requests per run by default, at most 100 |
| `ingest-knmi` | No | One explicit request |
| Standalone EDR probe in the notification guide | No | Apply limits manually |
| Other archive files and other applications using the same key | No | Not visible to this archive |

The gate therefore cannot account for total key usage. Event work does not use
the refresh's ten-minute station interval. It requests a station only for new,
updated or retried ticks, and the source spacing still applies. Refresh reuses
observations stored by event work and so sends fewer requests.

### Transactions and interruption

Every boundary is one SQLite transaction on one file. There are no distributed
transactions between the broker, EDR and SQLite.

| Interrupted | Durable state | Recovery |
| --- | --- | --- |
| Before receipt commit | Nothing | A resumed session can redeliver QoS 1 |
| After receipt commit, before acknowledgement | Event and work | Redelivery counts as a duplicate |
| After claim, before or during the request | Gate and work reserved for two minutes | Work shows `in-progress`, then `interrupted`, and becomes eligible again |
| After the response, before storage | As above; no observations | The request is repeated after the reservation expires |
| During storage | Rolled back | Recorded as `archive-error` with a retry, or recovered after expiry if that also fails |
| After storage | Observations, provenance, outcome and gate release together | Done |

A process that outlives its reservation can overlap a later request. Its
results are then discarded as `superseded`. Concurrent processes use SQLite
write locks with a five-second busy timeout. A busy archive fails the command
safely and, for receipt, leaves the delivery unacknowledged.

### Storage, indexes and retention

The development schema stays at version 1. Earlier layouts, including the
initial Task 023B event archive, are rejected unchanged. Use a fresh path.
Four tables hold the notification state. The existing receipt and chunk tables
record managed acquisition timestamps and event snapshot provenance.

| Table | Content |
| --- | --- |
| `notification_sessions` | Client ID, last connection, broker session flag, subscription time and rejected-delivery count |
| `notification_events` | One row per event identity with routing fields and counts |
| `notification_work` | One row per work identity with state, motivation, generations, due time, attempts, last result and claim |
| `notification_event_work` | Links between events and the work they created or updated |

| Index | Used by |
| --- | --- |
| Unique `(source, fingerprint)` on events | Duplicate detection at receipt |
| Unique `(source, station, parameters, valid_at)` on work | Merging events into work |
| Partial index on pending `due_at` | Backlog check, planning and claims without scanning finished work |
| Work-to-event link index | Settlement and pruning checks |

Each processing cycle deletes up to 1,000 events and 1,000 finished work items. Settled events received
more than eight days ago are pruned, together with their links. Finished work
without links is pruned eight days after it finished. The 10,000-event target
triggers pruning of the oldest settled events. At the hard admission limit
of 12,000 identities, the receiver first tries one bounded prune batch. If
still full, it stops without acknowledging the new QoS 1 event. Existing
identities can still be counted as duplicates or conflicts. Pending work and
events with unsettled generations are preserved. Eight days covers KNMI's seven-day
correction period and its 24-hour session horizon. A redelivery of a pruned
identity counts as a new event and can trigger one extra request for its
window.

At 5,000 pending work items, an event that would create or reactivate any
additional pending work is refused atomically. Merges still work when identity
admission allows them. Processing must catch up before the blocked receiver
can resume. Planning reads at most 5,000 pending items.

The hard event limit leaves two prune batches of headroom above the target.
At four stations per event it caps retained links at 48,000. The synthetic
measurement below gives an order of magnitude of about 29 MB for receipt
data at that rate with four newly created work rows per event. This is not a
database size limit. Observations, finished work and reusable SQLite pages
also occupy space.

### Timestamps

All times are UTC. For this dataset version the filename timestamp is the
interval end and the measurement validity. `KMDS__OPER_P___10M_OBS_L2_202612151500.nc`
covers 14:50 to 15:00 with validity 15:00. The receiver accepts validities from
the EDR collection's start, 2012-01-01 UTC, through one reporting interval
(10 minutes) ahead of local receipt to allow clock skew. Future work waits
for validity and coalescing. Past dates within the collection have no age
cutoff, so delayed corrections and broker replay remain admissible.

Receipt time is sampled locally when the receiver handles the delivery.
Retrieval time is when the EDR response arrived. The local availability timestamp
is sampled inside the successful publish transaction after SQLite grants the
write lock. As-of queries use that timestamp, recorded to microseconds. The
sample precedes commit, and rows become visible only after commit. KNMI's
`time` field is stored separately as the provider event time. The delay between an event and EDR
availability is unknown. See the
[notification guide](integrations/knmi-notifications.md#payload-and-time).

### Observation provenance

Observations from event work reuse the chunk receipt format. Each event snapshot
has an acquisition kind, KNMI collection and version, station, requested
parameters and range, reported tick axis, retrieval time and unknown publication
time. `query` shows the provenance of each returned value. Unchanged repeats
add receipts. An explicit null creates a missing-value receipt. An omitted
parameter creates no receipt for the snapshot, so a previously archived value
may still appear in a general query with its earlier acquisition time. The
snapshot and its own receipts distinguish partial coverage from successful
processing. Event snapshots never establish historical import resume checkpoints.

### Privacy and security

Keys stay in the environment: `HABIWISE_KNMI_NOTIFICATION_API_KEY` for MQTT and
`HABIWISE_KNMI_EDR_API_KEY` for EDR. Output escapes provider text. Preview
and status commands never connect.

Both configured KNMI keys are protected in every Habiwise command. A station
or parameter option that contains either configured key is rejected before the
archive or a provider is opened, with a diagnostic that does not repeat the
value. Terminal output, diagnostics, stored provider text and error messages
redact both keys, and an unexpected exception is reported by type only.
Habiwise cannot protect what it does not control: a key typed on a command line
is still visible to the operating system's process list and shell history, and
a key placed in any other file, tool or log is outside the application. Keep
keys in the environment only.

The supported output contract is narrow. Only the two configured key values are
protected, and only in output that passes through standard output and standard
error while a command runs. Overlapping protected contexts (several threads, or
nested ones) share one pair of redacting streams: the first installs it, the last
restores the streams it replaced, in any order of ending and on any exception, and
a stream that something else replaced meanwhile is left alone. A key split across
several writes or `print` calls is held back per thread until it completes and is
then redacted; a fragment that never completes a key is released unchanged when
that thread leaves its outermost context. A `flush` does not release a held
fragment. Output written by another process, to a file, or through a stream the
application does not own is outside the contract.

Station IDs
and timestamps are public provider data. The archive contains no Home Profile
or household data, but keep it private like any local archive.

## Known limitations

- Durable commands refuse to write time-dependent state unless the system clock
  is positively known to be synchronized, or you attest to it for one invocation
  with `--trust-clock` (exit status 3 otherwise). Automatic retention needs a
  trusted clock and is skipped under attestation. See
  [Time integrity](time-integrity.md).
- Collection runs only while an explicit command runs. There is no service or
  scheduler. `collect-knmi` reconnects within explicit bounds only.
- Missed events are recovered by comparing the archive with the ten-minute grid
  for up to seven days. Older gaps are reported as unresolved ranges and need a
  managed historical import. See the
  [recovery limitations](weather-data-recovery.md#known-limitations).
- Source outages leave work pending behind the shared gate. If receipt reaches
  either admission limit during an outage, it stops. Broker replay depends on
  the resumed session and its delivery limits.
- KNMI's event ID stability across redeliveries and the delay between an event
  and EDR availability are unverified. Retry delays are defaults, not
  measurements.
- The request gate coordinates one archive file. `ingest-knmi`, other archives
  and other applications using the same key are not coordinated.
- One receiver run selects up to four stations and one parameter set.
- An update that arrives after a cycle has passed its window costs an extra
  request in a later cycle.
- The workflow was validated live on Windows with one station
  ([evidence](weather-data-recovery.md#live-validation-evidence)). Broker
  redelivery, expired-session recovery and Raspberry Pi execution remain
  unverified.

## Design decisions

| Decision | Rejected alternative | Reason |
| --- | --- | --- |
| Store the event in the existing SQLite archive before acknowledging | An in-memory or external queue | One file, one transaction and no new runtime dependency |
| Identity from CloudEvents source and ID | Filename, validity or MQTT packet ID | Distinct updates for one file would be dropped |
| Separate event identity from work identity | One request per event | Repeated and rapid events collapse into one request |
| Fixed coalescing deadline from the first event | Sliding window | A stream of updates cannot postpone work forever |
| Generation counters on work | Delete and re-create work | An update during a request stays pending |
| Same gate row for refresh, events and imports | Separate gates per command | Commands on one archive share KNMI spacing and backoff |
| Explicit bounded commands | A background service | Live validation comes first; services are out of scope |
| Classify ticks only from the response | Diff the national file | No NetCDF downloads; partial ticks are not retried |
| Five archived omissions then `incomplete` | Treat operational failure as missing data | Terminal state based on recorded responses |
| Recovery as work with its own motivations and snapshot kind | A second queue or fabricated provider events | One planner and gate; local provenance stays distinguishable. More in the [recovery guide](weather-data-recovery.md#design-decisions) |

## Operational runbook

Run from the repository root with `--database PATH` before the subcommand.
Station IDs below are public KNMI IDs; times are illustrative.

### Start a bounded receiver

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db receive-knmi --station 0-20000-0-06249 --parameters "ta,ff"
uv run --locked python -m habiwise.observation_archive_cli --database $db receive-knmi --station 0-20000-0-06249 --parameters "ta,ff" --live --seconds 1800 --max-messages 3
```

Without `--live` the command prints the endpoint, topics, session settings and
limits. It creates no file and connects nowhere.

```text
KNMI stations 0-20000-0-06249  Parameters ff,ta
Endpoint wss://mqtt.dataplatform.knmi.nl:443/mqtt  MQTT 5  QoS 1
Topic dataplatform/file/v1/10-minute-in-situ-meteorological-observations/1.0/created
Topic dataplatform/file/v1/10-minute-in-situ-meteorological-observations/1.0/updated
Session clean start off  expiry 86400 s  acknowledgement after archive commit
Limits 1800 s  3 deliveries  Coalescing 60 s
Production client ID unknown  Provider requests 0  MQTT connections 0
Preview only. Use --live to receive notifications into the archive.
```

With `--live` it prints one line per connection, subscription and delivery,
then totals. A run should look like this:

```text
Connected  broker session present no
Subscribed  granted QoS created 1, updated 1  durable yes
Notification new  updated  valid 2026-12-15T14:50:00Z  new work 1  merged 0  reactivated 0
Notification new  created  valid 2026-12-15T15:00:00Z  new work 1  merged 0  reactivated 0
Notification new  updated  valid 2026-12-15T15:00:00Z  new work 0  merged 1  reactivated 0
Stopped  message limit  deliveries 3
Received 3  New events 3  Duplicates 0  Conflicts 0  Rejected 0
New work 2  Merged work 1  Reactivated work 0  Acknowledged 3  Provider requests 0  QoS 0 deliveries 0
```

`broker session present yes` and `Resumed the existing subscription.` mean the
broker kept the session. `durable no` means the broker granted QoS 0 on at
least one topic. `Acknowledged` counts QoS 1 deliveries submitted to Paho
for PUBACK after commit. QoS 0 deliveries have their own count.

### Inspect events and work

This example follows a second receive run that got one duplicate delivery.

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db event-status
```

```text
Receiver  last connected 2026-12-15T15:03:38Z  broker session present no  subscription recorded 2026-12-15T15:03:38Z
Events 3  Pending 3  Settled 0  Deliveries 4  Duplicates 1  Conflicts 0  Rejected 0
Shared KNMI request gate eligible  Source health unknown  Next request allowed none
Work pending 2  eligible 0  coalescing 2  retry-wait 0  in-progress 0  interrupted 0  future 0  completed 0  incomplete 0  invalid 0
Next work due 2026-12-15T15:04:39Z
Retention 8 days  Prunable events 0  Event target 10000  Admission limit 12000
coalescing   0-20000-0-06249  ff,ta  valid 2026-12-15T14:50:00Z  correction  priority recent  attempts 0  last result none  due 2026-12-15T15:04:39Z
coalescing   0-20000-0-06249  ff,ta  valid 2026-12-15T15:00:00Z  publication  priority current  attempts 0  last result none  due 2026-12-15T15:04:41Z
```

- **Events** counts stored identities. **Pending** events still have unsettled
  work. **Deliveries** includes duplicates.
- **Work pending** splits into conditions. `coalescing` waits for its first
  deadline, `retry-wait` for its next retry, `in-progress` is claimed,
  `interrupted` had a claim that expired and is eligible again, and `future` is
  valid later than the local clock.
- **attempts** counts durable responses that omit this tick. **last result**
  reports the latest tick outcome or failure for this pending or settled
  generation. A work item can show `completed` with `partial`.
- **Next work due** is the earliest time waiting work becomes eligible.

### Preview a cycle

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db process-knmi
```

```text
Provider requests 0  Preview only. Use --execute to run one cycle.
Shared KNMI request gate eligible  Source health unknown  Next request allowed none
Planned request 1 (priority)  0-20000-0-06249  ff,ta  2026-12-15T14:50:00Z to 2026-12-15T15:00:00Z  ticks 2  priority current  waiting since 2026-12-15T15:03:39Z
Eligible groups 1  Budget 3
Work pending 2  eligible 2  coalescing 0  retry-wait 0  in-progress 0  interrupted 0  future 0  completed 0  incomplete 0  invalid 0
Next work due none
```

The preview opens the archive read-only and shows planned groups alongside the
gate state. `fairness slot` marks the planned longest-waiting group if the
cycle reaches that slot. Work receipts, other processes and the gate can
change the plan.

### Confirm the group before executing

Each planned line ends with its `origin` (`event` or `recovery`) and a `group`
identifier: 16 hexadecimal digits derived from the planned ticks and their
generations. To make a request only for the group you reviewed, pass it back:

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db process-knmi --execute --max-requests 1 --expect-group <group>
```

`--expect-group` requires `--execute` and `--max-requests 1`. The confirmation
is checked in the same transaction that reserves the work. If the next group
changed since the preview, for example because a new event arrived or another
process claimed the work, the command prints `Confirmation refused`, makes no
request, reserves nothing and exits with status 1. Run the preview again and
confirm the new group. Without `--expect-group` the cycle serves whatever is
next, as before.

A refused confirmation is read-only. It makes no request, reserves no allowance,
claims no work, changes no fairness counter or generation, and skips the cycle's
retention step, so unrelated expired rows stay exactly as they were.

The group identifier is deliberately specific to the KNMI collection. It is the
first 16 hexadecimal digits of a SHA-256 digest over a versioned (`group1`)
canonical string of the source, origin, station, sorted parameter IDs and every
tick with its work generation. It assumes the source namespace, the ten-minute
reporting grid and the planner's grouping rules; it is not a general-purpose
fingerprint and is not guaranteed stable across planner changes. It contains no
credential.

### Execute a cycle

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db process-knmi --execute
```

```text
Provider requests 1
Request  0-20000-0-06249  2026-12-15T14:50:00Z to 2026-12-15T15:00:00Z  priority current  result stored  ticks complete 1, retry 1
No eligible work.  Next work due 2026-12-15T15:15:30Z
Pruned records 0
Work pending 1  eligible 0  coalescing 0  retry-wait 1  in-progress 0  interrupted 0  future 0  completed 1  incomplete 0  invalid 0
Next work due 2026-12-15T15:15:30Z
```

`result stored` means the response was archived. The tick counts say what
happened per window: here 14:50 was complete, and 15:00 was not in the
response yet and waits for a retry. With budget left, the cycle reports why it
stopped. `--max-requests 1` stops after one request without that line. The command exits with status 1 when a
request failed or could not be stored. In this example the only pending
work is waiting for its retry, so an immediate repeat sends nothing:

```text
Provider requests 0
No eligible work.  Next work due 2026-12-15T15:15:30Z
```

If another eligible group remains, an immediate repeat can wait out source
spacing and send another request within its own budget.

### Deferred work and rate limiting

A request that EDR answers with HTTP 429 and a `Retry-After` of 30 minutes:

```text
Provider requests 1
Request  0-20000-0-06249  2026-12-15T15:00:00Z  priority current  result rate-limited  ticks retry 1
Deferred by the shared KNMI request gate (rate-limited).  Source health rate-limited  Next request allowed 2026-12-15T15:35:00Z
```

`event-status` then shows the gate:

```text
Shared KNMI request gate rate-limited  Source health rate-limited  Next request allowed 2026-12-15T15:35:00Z
eligible     0-20000-0-06249  ff,ta  valid 2026-12-15T15:00:00Z  publication  priority current  attempts 0  last result rate-limited  due 2026-12-15T15:05:00Z
```

The failed request left the data-availability count at zero. The work is
locally eligible, while the shared gate remains closed until 15:35. A cycle
started earlier prints the same gate deferral and sends nothing:

```text
Deferred by the shared KNMI request gate (rate-limited).  Source health rate-limited  Next request allowed 2026-12-15T15:35:00Z
```

The decision names the gate rule from the
[coordination table](#shared-request-coordination). A deferral does not count
as an attempt. Requests from `refresh-knmi` and `import-knmi` on the same
archive see the same gate.

For `credentials-rejected`, `access-denied` or `configuration-required`,
verify the local EDR key and collection access privately. After correcting the
configuration, wait for `Next request allowed` and rerun `process-knmi --execute`.
If the key is missing or malformed at startup, the command exits before
claiming work or sending any request. For `invalid-scope`, correct the receiver
selection for future deliveries. Existing invalid work remains visible until
retention removes it. To request an earlier tick with a corrected selection,
use the bounded historical importer.

### Stale or unavailable observations

`refresh-status` shows freshness per parameter
([KNMI refresh guide](integrations/knmi-edr.md#refresh-selected-observations)).
`event-status` shows waiting and terminal windows. An `incomplete` window had
five archived responses that omitted its tick. For `completed` with
`partial`, inspect each value's receipt and acquisition time.

### Empty EDR response

An empty or sparse response is accepted and stored. Missing ticks become
`retry` and wait in `retry-wait`. That is normal shortly after publication.
Five durably recorded omissions make the work `incomplete`.

### Interrupted receiver or processor

Ctrl+C stops either command. The receiver disconnects. Deliveries not yet
committed are not acknowledged. The processor exits with status 130. Its
claimed work shows `in-progress` for up to two minutes, then `interrupted`, and
the next cycle requests it again. No manual repair is needed.

### Archive errors

`The archive is busy` means the write lock could not be acquired within the
five-second timeout. Wait and rerun. `The pending work limit is reached` means
the delivery would take the pending queue over 5,000. `The event admission
limit is reached` means the archive could not make space for the new event
with one bounded prune pass. Run `event-status` and process pending work before
receiving again. These receipt failures stop without a PUBACK for the
uncommitted delivery.

A storage failure during processing is recorded as `archive-error` when the
archive can write its recovery state. Work retries after five minutes, with
its data-availability count intact. If recording recovery also fails, inspect
the archive and allow the reservation to expire. Repeated failures warrant
checking disk space, access and file integrity.

### Restart safely

Every command can be repeated. A new receiver run reuses the stored client ID
and resumes the broker session if it still exists. A new processing cycle
starts from the stored work and gate. Keep at most one receiver per archive,
because a second connection with the same client ID displaces the first.

### When to intervene

- The gate reports `backoff` or `rate-limited` repeatedly over hours.
- Work becomes `incomplete` for windows that should exist.
- `Conflicts` or `Rejected` keep growing.
- The broker session is no longer present after a pause of less than 24 hours.

Keep the status output and do not raise budgets to force progress.

### Windows maintainer validation

Run in PowerShell from the Task 023B checkout with both existing keys set
privately in the environment. The procedure uses a fresh archive, Berkhout and
`ta,ff`. It makes one MQTT connection and at most two EDR requests. Do not
provoke broker failures, rate limiting or extra requests. The offline tests
cover those cases.

```powershell
uv sync --locked
foreach ($name in "HABIWISE_KNMI_NOTIFICATION_API_KEY", "HABIWISE_KNMI_EDR_API_KEY") {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        throw "Set $name privately before the live steps."
    }
}
$db = Join-Path $env:LOCALAPPDATA ("Habiwise\event-validation-{0}.sqlite3" -f [guid]::NewGuid())
$cli = @("run", "--locked", "python", "-m", "habiwise.observation_archive_cli", "--database", $db)
$selection = @("--station", "0-20000-0-06249", "--parameters", "ta,ff")

# 1. Offline preview: no file, no connection.
uv @cli receive-knmi @selection
Test-Path $db

# 2-4. Bounded reception: durable receipt and work, zero EDR requests.
uv @cli init
uv @cli receive-knmi @selection --live --seconds 1800 --max-messages 3

# 5. Pending work in a separate process.
uv @cli event-status

# 6. Offline plan. Rerun after "Next work due" if everything is still coalescing.
uv @cli process-knmi

# 7. One explicit request, after the "Next work due" time from step 5 or 6.
uv @cli process-knmi --execute --max-requests 1

# 8. Observation validity and provenance.
$start = [DateTime]::UtcNow.AddHours(-3).ToString("o")
$end = [DateTime]::UtcNow.AddMinutes(1).ToString("o")
uv @cli query --provider KNMI --station 0-20000-0-06249 --start "$start" --end "$end" --limit 12

# 9-11. Inspect and preview. Run the optional second request only once.
uv @cli event-status
uv @cli process-knmi
# If there is a second eligible group, or the first missing tick is due:
# uv @cli process-knmi --execute --max-requests 1
uv @cli event-status

# 12. SQLite integrity, foreign keys and stored columns.
@'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

uri = Path(sys.argv[1]).absolute().as_uri() + "?mode=ro"
with closing(sqlite3.connect(uri, uri=True)) as db:
    assert db.execute("PRAGMA user_version").fetchone() == (1,)
    assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    columns = {
        row[1]
        for table in ("notification_sessions", "notification_events", "notification_work")
        for row in db.execute(f"PRAGMA table_info({table})")
    }
    assert not any("payload" in name or "url" in name for name in columns)
    assert db.execute(
        "SELECT COUNT(*) FROM historical_imports WHERE acquisition_kind = 'event'"
        " AND reported_ticks IS NULL"
    ).fetchone() == (0,)
    for table in ("notification_events", "notification_work", "notification_event_work"):
        print(table, db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    for state, count in db.execute(
        "SELECT state, COUNT(*) FROM notification_work GROUP BY state ORDER BY state"
    ):
        print("work", state, count)
print("Schema 1, SQLite integrity, foreign keys and stored columns verified.")
'@ | uv run --locked python - "$db"
```

What to check:

- The preview prints `Provider requests 0  MQTT connections 0` and
  `Test-Path` prints `False`.
- The live run prints `Connected`, `Subscribed` with QoS 1 for both topics and
  `durable yes`, one line per delivery, and ends with `Provider requests 0`.
  With QoS 1 on every delivery, `Acknowledged` equals `Received` and QoS 0 is
  zero. If any delivery has QoS 0, report the degraded sample separately.
- `event-status` in the new process shows the same events and work, the
  receiver session and the gate `eligible` with health `unknown`.
- The plan names Berkhout, `ff,ta` and the tick range of the received events.
  If it shows only `coalescing` work, wait until `Next work due` has passed,
  then preview again before executing.
- The execution prints `Provider requests 1` and a `Request` line with
  `result stored`. The query shows rows valid on the ten-minute grid matching
  the event validity, with the KNMI collection as source and the retrieval time
  as acquisition, plus `acquisition event-driven`.
- The second preview sends zero requests. The optional second execution can
  send one request after source spacing if more work is eligible or a retry
  has become due. Both executions together can send at most two requests.

A valid live sample can be incomplete:

- Only `created` or only `updated` events, or fewer than three deliveries
  before the time limit.
- A `retry 1` tick and `retry-wait` work after a stored response means EDR
  omitted that window. Use the optional second request after the due time
  and gate opening, or stop and keep the archive.
- An `updated` event for an earlier file that creates `correction` work.
- `partial` when a station omits a parameter.

Optionally, within 24 hours, run the receive step once more with
`--max-messages 1`. It should report `broker session present yes` and
`Resumed the existing subscription.` Keep all output for review. It contains
no keys or signed URLs.

## Scenarios

**A. Normal publication.** At 15:03:41 a `created` event for the 15:00 file
arrives. The receiver commits one event and one pending work item for Berkhout,
then acknowledges. The work is due at 15:04:41. The next cycle claims the
gate, requests 15:00, stores both parameters, marks the work `completed` and
releases the gate.

**B. Rapid update.** An `updated` event for the same file arrives 30 seconds
later. It has a different identity, so it is a new event, but it merges into
the existing work. The deadline stays at 15:04:41, so one request serves both
events. If the cycle had already started, see scenario G.

**C. Later correction.** Two days later an `updated` event for the 15:00 file
arrives. The completed work is reactivated as a `correction` with `recent` or
`older` priority. Archived and fresh observations do not prevent the request,
because KNMI may have changed any station. Unchanged values get a new receipt.
Changed values get a new revision.

**D. Provider rate limiting.** EDR answers HTTP 429 with `Retry-After`. The
gate records `rate-limited` and uses the later of backoff and `Retry-After`.
The data-availability count is unchanged. Later cycles, refreshes and imports
on this archive defer while the gate is closed. Work can continue when the
gate reopens even after repeated rate limits.

**E. Process interruption.** If the receiver stops before its commit, nothing
is stored and the delivery is not acknowledged. If it stops after the commit,
the event is stored and a redelivery is a duplicate. If the processor stops
during a request, the claim expires after two minutes and the work is
requested again. Observations are only stored together with the work outcome.

**F. Partial station coverage.** One event creates work for Berkhout and De
Kooy. Each station is its own group and request. If De Kooy fails, Berkhout can
still be `completed` while De Kooy waits after a temporary scope failure.
A reported tick missing a parameter is `completed` with result `partial`.
Status lists each station's work separately.

**G. Update during acquisition.** The cycle claims the 15:00 work at generation
1 and sends its request. An update arrives, raising the generation to 2 with a
new 60-second deadline. Later updates during that claim keep the same deadline.
The cycle reports `updated` whether the older request succeeds or fails. The
newer work stays pending until its deadline and the shared gate permit a request.

```mermaid
sequenceDiagram
    participant B as KNMI broker
    participant R as receive-knmi
    participant A as SQLite archive
    participant P as process-knmi
    participant E as KNMI EDR
    B->>R: created 15:00
    R->>A: commit event 1 and new work (generation 1)
    R->>B: acknowledge
    B->>R: updated 15:00, 30 s later
    R->>A: commit event 2, merge (generation 2)
    R->>B: acknowledge
    Note over A: deadline unchanged, one request serves both
    P->>A: claim work at generation 2
    P->>E: ticks 15:00
    E-->>P: values
    P->>A: store observations, completed
    B->>R: updated 15:00, two days later
    R->>A: commit event 3, reactivated (generation 3)
    R->>B: acknowledge
    P->>A: claim
    P->>E: ticks 15:00
    E-->>P: values, one changed
    P->>A: new receipts and a new revision, completed
```

### Work states

`pending`, `completed`, `incomplete` and `invalid` are stored. The other conditions are
derived from pending work and the clock.

```mermaid
stateDiagram-v2
    state "coalescing" as coalescing
    state "eligible" as eligible
    state "in-progress" as in_progress
    state "interrupted" as interrupted
    state "retry-wait" as retry_wait
    state "future" as future
    state "completed" as completed
    state "incomplete" as incomplete
    state "invalid" as invalid
    [*] --> coalescing: new event
    [*] --> future: valid after the local clock
    future --> coalescing: validity reached before deadline
    future --> eligible: validity and deadline reached
    coalescing --> eligible: deadline reached
    eligible --> in_progress: claim
    interrupted --> in_progress: claim
    in_progress --> interrupted: reservation expired
    in_progress --> completed: complete or partial
    in_progress --> retry_wait: omitted tick, local error or temporary scope failure
    in_progress --> eligible: source failure, shared gate defers
    in_progress --> incomplete: fifth durably recorded omission
    in_progress --> invalid: permanent scope rejection
    in_progress --> coalescing: newer update and deadline ahead
    in_progress --> eligible: newer update and deadline passed
    retry_wait --> eligible: retry due
    retry_wait --> coalescing: new event resets attempts
    completed --> coalescing: later event reactivates
    incomplete --> coalescing: later event reactivates
    completed --> [*]: pruned after retention
    incomplete --> [*]: pruned after retention
    invalid --> [*]: pruned after retention
```

A late result from an expired claim that another process has taken over is
discarded as `superseded` and changes nothing.

### Receipt and acquisition sequence

```mermaid
sequenceDiagram
    participant B as KNMI broker
    participant R as receive-knmi
    participant A as SQLite archive
    participant P as process-knmi
    participant E as KNMI EDR
    R->>B: connect (clean start off, expiry 24 h)
    B-->>R: CONNACK with session present flag
    R->>B: subscribe at QoS 1 when needed
    B->>R: file event
    R->>A: BEGIN IMMEDIATE, event and work, COMMIT
    R->>B: PUBACK for QoS 1 only
    Note over P: later, explicitly
    P->>A: take write lock, timestamp and claim gate and work
    P->>E: location query for a closed tick range
    E-->>P: CoverageJSON
    P->>A: write lock, local timestamp, observations, provenance, outcome, gate release
```

## Glossary

| Term | Meaning |
| --- | --- |
| Observation | One measured value, such as Berkhout temperature valid at 15:00 |
| Reporting interval | The ten minutes a measurement summarizes, 14:50 to 15:00 for the 15:00 file |
| Measurement validity | The time a value applies to, here the interval end |
| Retrieval time | When Habiwise received the provider response |
| Local availability | Archive publish transaction timestamp used for as-of queries |
| Provider event | A KNMI notification that a file was created or updated |
| CloudEvents | The standard envelope of KNMI events; `source` and `id` identify an event |
| MQTT | The publish-subscribe protocol of KNMI's notification service |
| QoS | MQTT delivery level; QoS 1 delivers at least once until acknowledged |
| Acknowledgement | The receiver's confirmation that a QoS 1 delivery needs no redelivery |
| EDR | OGC Environmental Data Retrieval, KNMI's API for selected stations and parameters |
| Durable receipt | An event committed to the archive before acknowledgement |
| Deduplication | Recognizing a repeated event identity and creating no new work |
| Coalescing | Waiting briefly and combining events and adjacent windows into fewer requests |
| Request reservation | A time-limited claim on the gate before a provider request |
| Rate limiting | A provider limit on request frequency, signaled by HTTP 429 |
| Backoff | A growing pause after failures before the next request |
| Revision | A run of identical values for one observation; a changed value starts a new one |
| Provenance | Where, when and how a value was obtained |
| Freshness | How recent the newest usable value is, as reported by `refresh-status` |
| Gap recovery | Finding and fetching windows missed while not listening, planned for Task 023C |

## Configuration reference

These values are in code, not user configuration. Change them only with a
reviewed code change. Provider requirements are KNMI's documented terms.
Everything else is a Habiwise engineering default, not a measurement.

**Provider requirements**

| Item | KNMI requirement |
| --- | --- |
| EDR quota | 1,000 requests per hour and 200 per second per key |
| EDR fair use | Poll no more often than data updates; back off exponentially on HTTP 429 and 5xx |
| MQTT client ID | Stable, unique and self-generated per client; one connection per ID |
| MQTT session | Expiry up to 24 hours; QoS 0 or 1 |
| Corrections | Files can be updated for up to seven days |

**Habiwise defaults**

| Setting | Value | Rationale |
| --- | --- | --- |
| Coalescing window | 60 s from the first event | Covers the update seen about 30 s after creation in one live sample |
| Reporting grid | 10 min | Dataset interval |
| Ticks per request | Up to 72 (12 h) | Existing historical request size |
| Source request spacing | 10 s | Well below the hourly quota |
| Refresh station interval | 10 min | One request per station per publication |
| Refresh freshness | Fresh within 15 min, stale after 30 min, 5 min publication allowance | Freshness reporting |
| Refresh budget | 3 requests per cycle | Small explicit cycles |
| Event budget | 3 requests per cycle, at most 10 | Small explicit cycles |
| Import budget | 25 requests per run, at most 100 | Existing import default |
| Reservation expiry | 2 min | Longer than one request with its timeouts |
| Source backoff | 10 min doubling to 1 h, or a later `Retry-After` | Fair-use backoff |
| Work retry delays | 10, 20, 40, 60 min | Gives late publication time; not measured latency |
| Data-availability attempts | 5 durably recorded omissions | Then `incomplete` |
| Temporary scope retry | 10 min | Per-work wait for an unusable response without source-wide backoff |
| Local persistence retry | 5 min | Per-work wait before retrying an archive error |
| Notification validity | From 2012-01-01 UTC through receipt + 10 min | Limit to the EDR collection and tolerate one reporting interval of clock skew |
| Priority horizons | Current 1 h, recent 24 h | Serve new publications first |
| Retention | 8 days | Seven-day correction window plus the 24 h session horizon |
| Retained event target | 10,000 | Prune settled event identities toward this target |
| Event admission limit | 12,000 | Hard identity count with room above the target for two prune batches |
| Pending work | 5,000 | Bounded planning and backpressure |
| Prune batch | 1,000 events and 1,000 finished work items per cycle | Short transactions |
| MQTT session | Clean start off, 86,400 s expiry, QoS 1, manual acknowledgement | Durable receipt |
| MQTT flow | 1 unacknowledged QoS 1 delivery, 9 KiB packet, 8 KiB payload | Bounded memory |
| Receive session | 1–1,800 s, 1–100 deliveries; default 1,800 s and 3 | Explicit sampling |
| Selection | Up to 4 stations; parameters from `ta,dd,ff,gff` | Small explicit scope |
| Priority streak | 4 consecutive priority claims, then the longest-waiting group | Persistent fairness; ratio of at least 1 in 5 when the gate admits requests |
| Recovery horizon | 7 days; older ranges stay unresolved | Matches the documented correction window |
| Publication allowance | 5 min after the tick | Tick is due at validity plus 5 min; reuses the refresh allowance |
| Gap and sweep batches | 1,008 ticks per window per scope, 500 total admissions, 20 reported missing ranges | Forward and sweep windows share the admission budget |
| Recovery pending headroom | 1,000 slots kept free for notifications | Recovery admits only below 4,000 pending items |
| Incomplete revisit | After 6 h, at most 3 times | Cooldown for ticks KNMI never answered |
| Partial revisit | After 24 h, at most 3 times, within the horizon | Cooldown for stations that omit a parameter |
| Lost-session sweep | From 24 h before the interruption through due ticks, within seven days | Persisted for all established scopes before the loss marker is cleared |
| Explicit sweep | `--sweep-hours` 1–168 | Operator-initiated reconciliation |
| Recovery start | First scan time, or `--since` within the horizon | A new installation never reaches back to 2012 |
| Reconnect | Initial 5 s, doubling to 5 min, ±20 % jitter, 5 attempts by default | Resets after useful durable reception or 60 s connected |
| Failure holds | Permanent 1 h, local 5 min, transient by backoff | A restarted command does not hammer a broken endpoint |
| Collection session | Reception 1–3,600 s (default 600), 1–100 deliveries (100), 1–10 connections (5). Acquisition 1–10 requests (3), idle wait 0–600 s (120) | Separate phases and budgets, with no hard end-to-end deadline |

## Measurements

`scripts/benchmark_event_collection.py` measures the offline cost with four
fictional station IDs and `ta,ff`. The table records the initial Task 023B
run on Windows 11 with Python 3.12.3 and SQLite 3.45.1. These measurements
describe that desktop.

| Measurement | Result |
| --- | --- |
| Streaming day, late update of the previous file arriving 1 s before the next created event, as in the live sample | 576 requests for 311 events: one per tick and station, against 1,244 for one per event and station |
| Same day, late update arriving 40 s after the created event | 668 requests: the 23 late updates are not yet due at the cycle and cost one extra request per station in the next cycle |
| Receipt of a new event | Median 10.1 ms, p95 12.8 ms, mostly the commit to disk |
| Duplicate receipt | Median 9.4 ms |
| Storage of event and work rows | About 2.4 KB per event with four stations |
| Backlog replay of a whole day | 8 requests for 576 work items, limited by the 72-tick request size |
| Planning 4,608 pending items | 60 ms, peak Python allocations 3.6 MB |
| Claim with 4,608 pending items | 51 ms holding the write lock |
| Status with 4,608 pending items | 38 ms |
| Pruning | 735 records in one batch after retention |

SQLite uses the unique event index for duplicate checks and the unique work
index for merges. The backlog check at receipt and claims scan the partial
pending index, which the 5,000 limit bounds. Status scans retained events and
work. The admission limit bounds event identities. Pruning removes eligible
event and work rows in batches. Archive ingestion and query
benchmarks at 10,000 and 100,000 observations showed no difference beyond
run-to-run noise compared with the starting commit. The new tables and indexes
add a constant 36,864 bytes to the archive file.

The Task 023B.2 rerun reproduced 576 and 668 requests for the two streaming
cases and eight requests for the one-day backlog. In a separate same-host
comparison, median new receipt time was 16.25 ms before and 16.46 ms after
the corrections. At 10,000 logical observations, latest, history and as-of
result hashes matched the review baseline. These are short offline samples.
