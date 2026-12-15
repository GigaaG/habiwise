# Weather data recovery and reconciliation

This guide explains how Habiwise notices interruptions in KNMI observation
collection, reconnects, finds missing or incomplete measurements and restores
them without flooding the provider. It extends the
[weather data collection guide](weather-data-collection.md), which stays the
authoritative reference for event receipt, work identity, request coordination
and the [configuration reference](weather-data-collection.md#configuration-reference).
Read it in three layers:

1. [What happens, in plain language](#what-happens-in-plain-language)
2. [How it works](#how-it-works) and [design decisions](#design-decisions)
3. [Operational runbook](#operational-runbook), [scenarios](#scenarios) and
   [maintainer validation](#windows-maintainer-validation)

**Status.** Task 023C implements bounded recovery as explicit commands. Offline
tests cover it with fake clocks, a fake broker and a fake EDR provider. Live
validation of the recovery workflow is pending. Nothing runs in the background:
there is no service and no scheduler. A future installation package can invoke
`collect-knmi` repeatedly.

## What happens, in plain language

### Why recovery exists

KNMI tells Habiwise that a file was published or corrected. If Habiwise is not
listening, or a notification is lost, the measurement is not fetched. A weather
history with holes is hard to trust. Recovery closes the holes without asking
KNMI for more than it needs.

Recovery is an additional reason to fetch measurements. It is not a second
fetching engine. The same work records, the same request gate and the same
priority rules serve notifications and recovery.

### How Habiwise notices an interruption

Habiwise never relies on a single signal.

- **The connection drops.** A bounded session reconnects after a short, growing
  pause. The first pause is about five seconds and later pauses grow to at most
  five minutes, each slightly randomized.
- **The broker remembers us.** When the same client reconnects within 24 hours,
  KNMI usually keeps the subscription and the notifications that were not
  confirmed. Habiwise resumes and receives them again. Seeing a notification
  twice is harmless.
- **The broker forgot us.** After a longer outage the session has expired.
  Habiwise subscribes again and notes that notifications may have been missed.
  That schedules a recent check, described below.
- **The archive is the final judge.** Whatever the broker says, Habiwise
  compares the ten-minute grid with its own archive. A resumed session does not
  prove that every measurement arrived, so this check runs every time.

### How Habiwise recognizes missing measurements

For each selected station and parameter set, Habiwise remembers where its
checking stopped. On the next run it looks at the ticks since then that are
already due, meaning ten minutes of reporting time plus a five-minute allowance
for publication have passed. A tick is present when the archive holds a value
for it, including an explicit missing value, or recorded that KNMI answered for
that tick. Everything else is missing and becomes a fetch task marked as
`recovery`. No provider notification is invented for it.

A new installation starts at the moment it first checks. It never tries to
reach back to 2012. You can declare an earlier start with `--since`, at most
seven days back.

### How partial measurements are treated

A response can include a tick but omit a parameter, or report a gap. Habiwise
accepts that answer and stores what is there. It is not a hole, and it is not
fetched again immediately, because some stations never supply some parameters.

Habiwise revisits a partial tick at most three times, at least 24 hours apart
and only while KNMI may still correct the file. A tick for which KNMI never
answered, after five recorded attempts, is revisited at most three times, at
least six hours apart. A genuine update notification always works at any time.

### How historical corrections are revisited

KNMI may update a file for up to seven days. When Habiwise knows that it could
have missed notifications because the broker session expired, it re-requests
the completed ticks of the last 24 hours before the interruption and everything
since. An operator can also request a sweep of the last hours with
`--sweep-hours`. An unchanged answer adds a receipt but no new revision. A
changed answer adds a revision and keeps the old one.

### How Habiwise decides what to fetch first

New publications come first, then work from the last 24 hours, then older work.
After every four of these priority requests, the next request goes to whatever
has waited longest. The count is stored in the archive. It survives restarts
and works when each invocation sends a single request. A large backlog cannot
monopolize collection, and current data cannot starve the backlog.

### Why recovery does not flood KNMI

- Recovery work goes through the same request gate as everything else:
  at least ten seconds between requests, stored backoff and `Retry-After`.
- Up to 72 adjacent ticks share one request.
- Recovery admits at most 500 work items per run and leaves 1,000 pending slots
  free for notifications.
- Recovery planning itself never contacts KNMI.

### What happens when recovery is incomplete

Habiwise only claims what it checked. When an outage is older than seven days,
the older range is stored as an **unresolved range** and shown by
`event-status` and `recover-knmi`. Habiwise does not fill it automatically. Use
a managed historical import, then clear the note. When the pending queue is
full, recovery stops at the first tick it could not admit, reports the rest as
deferred and continues from there on the next run.

### Restored measurements keep their true time

Recovered values are stored under the time they were measured. Habiwise does
not pretend they were available earlier, and the provenance records that they
came from a recovery request.

```mermaid
timeline
    title Missing measurements restored without backdating availability
    12:00 : Measurement tick 12:00 is due
    12:10 : Connection lost, tick 12:10 never announced
    12:30 : Connection restored, later ticks arrive
    13:05 : Recovery scan finds tick 12:10 missing
    13:06 : Recovery request fetches it from EDR
    13:06 : Stored at 12:10 with acquisition kind recovery and retrieval time 13:06
```

### Automatic and manual parts

| Automatic within `collect-knmi` | Still manual |
| --- | --- |
| Reconnecting after a transient failure, within limits | Starting each session |
| Resuming or recreating the broker subscription | Installing a service or scheduler |
| Saving notifications before confirming them | Fixing credentials after an authentication failure |
| Finding missing ticks and admitting recovery work | Importing history older than seven days |
| Revisiting partial and incomplete ticks after cooldowns | Clearing an unresolved range |
| Sweeping recent ticks after a lost broker session | Choosing stations and parameters |
| Waiting for provider spacing and backoff | Archive backup and storage care |

## How it works

### Components

```mermaid
flowchart TD
    cli["collect-knmi"] --> reception["receive_with_reconnect"]
    reception -->|"collect: one MQTT connection"| broker["KNMI MQTT broker"]
    reception -->|"short transactions"| archive[("SQLite archive")]
    cli --> plan["ObservationArchive.plan_recovery"]
    plan -->|"one write transaction"| archive
    cli --> acquire["acquire_within_budget"]
    acquire -->|"run_cycle: claim_work"| archive
    acquire -->|"one location query per group"| edr["KNMI EDR"]
    recover["recover-knmi"] --> plan
```

| Module | Responsibility |
| --- | --- |
| `recovery` | Pure policy and arithmetic: `RecoveryPolicy`, `ReconnectPolicy`, tick grid helpers and result types. No SQL or network. |
| `observation_archive` | `plan_recovery`, `recovery_progress`, session continuity, the fairness streak and every transaction. |
| `knmi_notifications` | One resumable MQTT connection in `collect`, now with failure kinds: `TransientError`, `NotificationError` (permanent) and `ReceiptError` (local). |
| `collection_session` | `SessionBudget`, `receive_with_reconnect` and `acquire_within_budget`. |
| `_recovery_cli` | The `recover-knmi` and `collect-knmi` subcommands. |
| `knmi_refresh` | `RECOVERY_POLICY` and `RECONNECT_POLICY` defaults. |

### Startup and reconnect decision flow

```mermaid
flowchart TD
    start(["collect-knmi --live"]) --> hold{"Connections held by an earlier failure?"}
    hold -->|"yes, no --ignore-hold"| skip["Skip reception, still plan and acquire"]
    hold -->|"no"| connect["Connect, clean start off"]
    connect --> ok{"Connected?"}
    ok -->|"yes"| session{"Broker session present?"}
    session -->|"yes"| resume["Resume the subscription"]
    session -->|"no"| subscribe["Subscribe, note the continuity gap"]
    resume --> receive["Save, then acknowledge each delivery"]
    subscribe --> receive
    receive --> over{"Limit reached or connection lost?"}
    over -->|"limit or time"| plan["Plan recovery, acquire"]
    over -->|"connection lost"| classify
    ok -->|"no"| classify{"Failure kind"}
    classify -->|"transient"| budget{"Attempts and runtime left?"}
    budget -->|"yes"| wait["Wait with backoff and jitter"]
    wait --> connect
    budget -->|"no"| stop["Stop, store hold, report"]
    classify -->|"permanent: authentication, certificate, client ID taken"| stop
    classify -->|"local: archive busy, full or failing"| stop
```

### Resumed versus expired session

```mermaid
sequenceDiagram
    participant H as Habiwise
    participant B as KNMI broker
    participant A as Archive
    Note over H,B: Brief interruption within 24 hours
    H->>B: CONNECT, same client ID, clean start off
    B-->>H: CONNACK, session present yes
    B-->>H: unacknowledged notifications again
    H->>A: save, then acknowledge (duplicates are counted)
    Note over H,B: Interruption longer than the session expiry
    H->>B: CONNECT, same client ID, clean start off
    B-->>H: CONNACK, session present no
    H->>A: record gap_since, clear the subscription mark
    H->>B: SUBSCRIBE both topics, QoS 1
    H->>A: plan recovery: gap scan and a recent sweep
```

`connected(session_present)` records the broker answer. A missing session
after an earlier connection stores `gap_since`, the earlier connection time. The
planner consumes it in the same transaction that stores the sweep range.

### Failure classification

| Kind | Examples | Behavior |
| --- | --- | --- |
| Transient | DNS or network error, timeout, connection lost, broker busy or unavailable (reason codes 128, 131, 136, 137, 151, 159), acknowledgement could not be sent | Reconnect with backoff, within the attempt and runtime budgets |
| Permanent | Authentication or authorization rejected (134, 135, 140), invalid certificate, session taken over by another client (142), rejected subscription, unexpected protocol state | Stop at once. The next session waits one hour unless `--ignore-hold` |
| Local | Archive busy, locked, full or failing; pending or event admission limit reached | Stop at once. The next session waits five minutes. Nothing was acknowledged |

Provider text and local detail never appear in these diagnostics. Delays are
`min(300 s, 5 s × 2^(failures−1))` with ±20 % jitter from an injectable
generator. The count resets after a successful connection. A held session
reports it and still plans and acquires. The hold is stored in
`notification_sessions` (`failures`, `failure_kind`, `failed_at`, `hold_until`).

### Recovery scope and coverage

`recovery_scopes` holds one row per source, station and parameter set, so a
changed selection is a new scope with its own start:

| Column | Meaning |
| --- | --- |
| `coverage_start` | First tick Habiwise claims to be collecting for this scope |
| `scan_cursor` | Next tick to examine. Advances only after its work is durably admitted |
| `unresolved_from`, `unresolved_to` | Ticks older than the horizon that were never examined |
| `sweep_cursor`, `sweep_end` | A pending reconciliation range, consumed in batches |
| `scanned_at` | Last write. Idle calls write nothing |

The first scan sets the start to the first not-yet-due tick, or to `--since`
when given (at most seven days back). The cursor never moves backwards except
when `--since` lowers the start.

### Gap detection and admission

```mermaid
flowchart TD
    scan["plan_recovery, one write transaction"] --> cursor["Read scope: cursor, start"]
    cursor --> horizon{"Cursor older than 7 days?"}
    horizon -->|"yes"| unresolved["Store unresolved range, move cursor to the horizon"]
    horizon -->|"no"| window
    unresolved --> window["Ticks from cursor to the last due tick, at most 1,008"]
    window --> covered["Remove ticks with an observation row or a recorded response"]
    covered --> each{"For each missing tick"}
    each -->|"no work row"| room{"Admission room?"}
    room -->|"yes"| insert["Insert work, motivation recovery"]
    room -->|"no"| defer["Stop. Cursor stays at this tick"]
    each -->|"pending, finished, incomplete, invalid"| skip["Count it. Never touch it"]
    insert --> sweep["Sweep and revisit passes share the room"]
    skip --> sweep
    defer --> save
    sweep --> save["Write cursor and sweep range, commit"]
```

A tick is **covered** when an `observations` row exists for any requested
variable at that time, or a recovery or event snapshot of the same parameter
set lists it among its reported ticks. An explicit null value is an observation
row. A response that listed the tick but omitted every parameter is covered by
its reported ticks. Historical import checkpoints are ignored, so a completed
import cannot hide a recent gap, and recovery never writes one.

Preview runs the identical planning inside a transaction that it rolls back, so
what a preview reports is what `--admit` does.

### Sharing one acquisition planner

```mermaid
flowchart LR
    event["Provider event: publication or correction"] --> work[("notification_work")]
    gap["Gap scan: recovery"] --> work
    sweep["Sweep and revisits: reconciliation"] --> work
    work --> groups["plan_groups: adjacent ticks of one origin, up to 72"]
    groups --> choose["claim_work: priority, or longest-waiting after 4 priority claims"]
    choose --> gate{"Shared source gate"}
    gate -->|"reserved"| edr["One EDR location query"]
    edr --> finish["finish_work: observations, provenance and outcome together"]
```

| Work property | Event work | Recovery work |
| --- | --- | --- |
| Motivation | `publication` or `correction` | `recovery` or `reconciliation` |
| Link to a provider event | `notification_event_work` | None |
| Snapshot `acquisition_kind` | `event` | `recovery` |
| Priority | `current` only for publications within one hour | `recent` within 24 hours, else `older` |

A group never mixes origins, so each snapshot carries one honest label. When a
genuine event merges into pending local work, the provider motivation replaces
the local one and the event link keeps its generation. The event settles only
when its own generation is acquired.

**Admission rules.** Recovery inserts a row only when none exists for the tick.

| Existing row | Gap scan | Sweep | Revisit |
| --- | --- | --- | --- |
| None | Insert `recovery` | Insert `reconciliation` if the tick is archived | n/a |
| Pending or claimed | Count, never touch | Skip | n/a |
| Completed | Count | Reactivate until the revisit limit | Partial ticks after 24 h |
| Incomplete | Count | Skip | After 6 h |
| Invalid | Count | Skip | Never |

Reactivation increments `generation` and `recovery_count`. Because only an
existing finished row is reactivated and only inside one transaction with the
claim logic, a concurrent receipt keeps its own newer generation, and a claim
in flight remains fenced. Work rows live eight days, longer than the seven-day
horizon, so a finished row exists for every tick the horizon can examine.

### Work and progress state transitions

```mermaid
stateDiagram-v2
    [*] --> pending: event, gap scan or sweep inserts
    pending --> completed: tick processed, complete or partial
    pending --> incomplete: five recorded omissions
    pending --> invalid: permanent scope error
    pending --> pending: provider failure, retry
    completed --> pending: event, sweep, or partial revisit (max 3)
    incomplete --> pending: event, or revisit after 6 h (max 3)
    invalid --> pending: event only
    completed --> [*]: pruned after 8 days
    incomplete --> [*]: pruned after 8 days
    invalid --> [*]: pruned after 8 days
```

Scope progress moves independently: `coverage_start` is fixed, `scan_cursor`
advances in batches, and a sweep range appears, shrinks and disappears.

### Persistent fairness

`collection_state(source, priority_streak)` counts consecutive claims that
served the priority choice instead of the longest-waiting group. It is read and
written inside `claim_work`'s write transaction, and only when a claim is
reserved. Once it reaches four, the next claim serves the longest-waiting
eligible group and resets it.

**Guarantee.** Whenever the gate admits a request, at least one of every five
consecutive reservations on one archive serves the longest-waiting eligible
group. That holds with a budget of one, across restarts and when cycles stop
early. It is not a progress guarantee. A provider outage, backoff, an invalid
scope or the gate defers requests, and a deferred claim changes nothing. The
existing last-slot rule of a multi-request cycle also stays.

### Reconciliation and request cost

| Trigger | Window | Cost per station |
| --- | --- | --- |
| Lost broker session | 24 h before the interruption until now | 2 to 3 requests plus the missing outage window |
| `--sweep-hours N` | The last N hours, at most 168 | Ticks ÷ 72, rounded up |
| Partial tick | Revisit after 24 h, at most 3 times | Worst case about 6 requests per day for a station that never reports a requested parameter |
| Incomplete tick | Revisit after 6 h, at most 3 times | Only for ticks KNMI never answered |
| Outage of H hours | Missing ticks | ⌈6 × H ÷ 72⌉ requests, for example 1 for 12 h and 14 for seven days |

An unchanged response adds a receipt and no revision. Normal uninterrupted
operation adds no requests.

### Transaction boundaries

| Operation | Single transaction contains |
| --- | --- |
| `plan_recovery` | Scope read, tick queries, work inserts and reactivations, scope progress, consumption of `gap_since` |
| `record_event` | Event, work and links (unchanged) |
| `claim_work` | Selection, gate reservation, fencing and the fairness streak |
| `finish_work` | Observations, `recovery` or `event` snapshot, gate release and work outcome (unchanged) |
| `record_connection_failure` | Failure count, kind and hold |

No transaction spans network I/O or a wait. Recovery progress is written in the
same transaction as the work it admitted, so a crash leaves both or neither.

### Timestamps and availability

A recovered observation keeps its measurement time as `valid_at`. Its
`available_at` is the archive transaction time of `finish_work`, never the
original measurement time. As-of queries therefore do not show it before that
moment. The retrieval time stays the provider response time. Recovery planning
time is stored only as `scanned_at` and `pending_since`. Habiwise infers no
publication time from recovery time.

### Storage and resource bounds

| Item | Bound |
| --- | --- |
| Recovery scopes | One row per scope, at most four stations and one parameter set per command |
| Work per planning call | 500, and never above `5,000 − 1,000 − pending` |
| Ticks examined per scope and call | 1,008 (seven days) |
| Reported missing ranges | 20 |
| Reception | 1–3,600 s, 1–1,000 deliveries, 1–10 connection attempts, each attempt at most 1,800 s |
| Acquisition | 1–10 provider requests and at most 600 s idle wait |
| Added storage | About 1.8 MB for 4,000 recovery work rows (desktop measurement) |
| Retention | Recovery rows follow the eight-day work retention. Scope rows persist |
| Blocking | One EDR request cannot be interrupted before its 10 s timeout, so a session may overrun its runtime by about one request |

## Design decisions

| Decision | Rejected alternative | Reason |
| --- | --- | --- |
| Reuse `notification_work` with new motivations | A separate recovery queue | One planner, one gate, one fencing model |
| No synthetic CloudEvents | Fabricate events for gaps | Provider and local provenance must stay distinguishable |
| Origin in the group key | Mixed groups with one label | A snapshot cannot truthfully carry two origins |
| `recovery` snapshot kind | Reuse `event` | The task forbids labelling local work as a provider event |
| Recovery inserts only when no row exists | Bump pending rows | Keeps coalescing deadlines and fencing untouched |
| Cursor and admission in one transaction | A separate progress commit | A crash cannot skip or duplicate ticks |
| Headroom of 1,000 pending slots | Share the full cap | Recovery cannot stall live notifications |
| Streak counter in the archive | The last slot of a cycle | Works with a budget of one and across restarts |
| Sequential phases | Interleaving EDR inside the MQTT loop | A slow request would starve keepalive and the one-message flow |
| Preview as a rolled-back run | A second read-only implementation | Preview cannot drift from admission |
| Persisted hold after a failed session | In-memory backoff | A timer that restarts the command must not hammer a broken endpoint |
| `--since` only inside the horizon | Open-ended history | Older history is a managed, reviewed import |
| Revisit caps and cooldowns | Retry until complete | Some stations never supply a parameter |

## Known limitations

- Habiwise cannot replay arbitrary history through MQTT. Broker retention is
  at most 24 hours.
- A correction to a complete tick that arrives while no session is lost and no
  event is received is not found. Only genuine events and sweeps find it.
- Coverage is judged from the archive. A tick that KNMI never publishes
  becomes `incomplete` and is revisited at most three times.
- Automatic recovery reaches back seven days. Older ranges need a managed
  historical import and an explicit `--clear-unresolved`.
- Coordination covers one archive file only, not other archives or other
  applications using the same key.
- No scheduler exists. Recovery runs only while `collect-knmi`, or
  `recover-knmi --admit` followed by `process-knmi --execute`, runs.
- Desktop benchmarks are not Raspberry Pi results (issue #50). Broker
  redelivery, session resumption across a real interruption and the earliest
  EDR availability remain unverified.

## Operational runbook

Set both keys privately, then replace `$db` and the selection as needed. All
examples use fictional timestamps.

### Start a bounded collection session

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database $db collect-knmi `
    --station 0-20000-0-06249 --parameters ta,ff
```

Without `--live` or `--execute` this previews and sends nothing:

```text
Session limits  reception 600 s  100 deliveries  5 connections  3 provider requests  idle wait 120 s
Reconnect delay 5 s doubling to 300 s, jitter 20%  Permanent failures never reconnect
Preview only. Use --live for MQTT and --execute for EDR requests.
Provider requests 0  MQTT connections 0
```

Add `--live` to receive and `--execute` to fetch. With either, the session
plans and admits recovery work. A session ends when reception, acquisition and
idle waits are done. It never loops forever.

### Interpret session continuity

`event-status` (offline) reports continuity:

```text
Receiver  last connected 2026-12-15T21:30:02Z  broker session present yes  subscription recorded 2026-12-15T20:02:41Z
Continuity  session gap awaiting reconciliation since none  consecutive connection failures 0 (none)  last failure none  connections held until none
Recovery  scopes 1  priority streak 0 of 4
Recovery scope  0-20000-0-06249  ff,ta  coverage since 2026-12-15T19:30:00Z  next scan from 2026-12-15T21:20:00Z  last scan 2026-12-15T21:20:20.441018Z
```

The `Receiver` and `Continuity` lines are illustrative of a connected archive.
The `Recovery` lines come from a real run on a fresh archive.

- `broker session present yes`: the broker kept the subscription.
- `broker session present no` after an earlier connection: the subscription
  was recreated and a sweep is scheduled.
- `connections held until …`: an earlier session failed. Wait or use
  `--ignore-hold` after fixing the cause.

### Preview recovery, inspect an incomplete window and admit

```powershell
uv @cli recover-knmi @selection --since 2026-12-15T19:20:18Z
```

```text
Provider requests 0  MQTT connections 0
Scope 0-20000-0-06249  ff,ta  established now  coverage since 2026-12-15T19:30:00Z  examined 2026-12-15T19:30:00Z to 2026-12-15T21:20:00Z  ticks 11  missing 11
  Missing 2026-12-15T19:30:00Z to 2026-12-15T21:10:00Z
  New recovery work 11  Already pending 0  Incomplete 0  Invalid 0  Deferred 0  Revisited 0  Reconciled 0  Sweep remaining 0
  Partial ticks 0  Incomplete ticks 0  Invalid ticks 0  Revisit limit reached 0  Next revisit none
Recovery work would be admitted 11  Deferred 0  Admission room 500  Pending before 0
Planned provider requests for missing ticks 1  (72 ticks per request)  Next tick due 2026-12-15T21:25:00Z
Preview only. Use --admit to admit recovery work.
```

Repeat the command with `--admit` to admit it. A repeated admission reports
`Already pending` and admits nothing. Then preview and execute through the
usual processor:

```powershell
uv @cli process-knmi
uv @cli process-knmi --execute --max-requests 1
```

### Recover after an interruption, provider backoff, a full queue or an extended outage

- **Interrupted command.** Rerun it. Received notifications and admitted work
  are durable. Claimed work becomes eligible again after its two-minute
  reservation expires.
- **Provider backoff.** The processor reports
  `Deferred by the shared KNMI request gate (backoff)` and the next allowed
  time. Wait. Do not use `--ignore-hold`, which only concerns MQTT.
- **Full pending queue.** Recovery reports `Deferred` and stops at the first
  unadmitted tick. Run `process-knmi --execute`, then recover again.
  Notification receipt stops only at the full 5,000 items, which recovery never
  reaches.
- **Invalid credentials.** The session reports `permanent` and holds
  connections for one hour. Correct the key, then use `--ignore-hold`. EDR
  credential failures defer work through the shared gate.
- **Extended offline period.** Run `collect-knmi --live --execute`. The
  resubscription schedules a sweep, the gap scan admits the last seven days and
  anything older is reported as an unresolved range.
- **Older gaps.** Import the range with the historical import commands, then
  run `recover-knmi --admit --clear-unresolved`.

### Verify that recovery produced the expected observations

```powershell
uv @cli query --provider KNMI --station 0-20000-0-06249 --start $start --end $end
```

Recovered rows show `acquisition recovery`, the measurement validity time and
the later retrieval time. A second preview must report `Recovery work would be
admitted 0`.

## Scenarios

| | Situation | What Habiwise does |
| --- | --- | --- |
| A | Normal uninterrupted collection | Notifications arrive, work coalesces and one request per publication fetches it. Recovery finds nothing and writes nothing |
| B | Brief interruption, broker session resumes | Reconnect after about five seconds. KNMI redelivers unconfirmed notifications, duplicates are counted, the gap scan finds nothing missing |
| C | Expired broker session with missed observations | Session present no: resubscribe, store `gap_since`. The gap scan admits the missing ticks as `recovery` work. A sweep re-requests the 24 h before the interruption |
| D | Missing observation despite successful reception | The gap scan sees no row for the tick and admits `recovery` work. Fetching it records the response |
| E | Partial response that may be corrected | The tick is processed and left. After 24 h, then up to twice more, it is requested again. A genuine update works any time |
| F | Long provider outage | Failures before a recorded response are not measurement omissions, so the five-attempt budget stays unused. The shared gate defers requests with backoff until KNMI recovers |
| G | Large backlog with new observations | Current publications go first. Every fifth reservation serves the longest-waiting work. Recovery leaves 1,000 pending slots free |
| H | Recovery interrupted halfway | The cursor and admitted work were committed together. The next run resumes at the first unadmitted tick |
| I | A genuine update arrives during recovery acquisition | The claimed work keeps its claimed generation, the update advances `generation`, and the work stays pending for another request. The event settles with its own generation |
| J | Outage longer than seven days | The older range becomes an unresolved range and is reported. The last seven days are recovered. Import the rest and clear the range |
| K | Newly configured station | Coverage starts at the first scan. Nothing before it is requested. `--since` declares up to seven days back |

## Windows maintainer validation

Run in PowerShell from the Task 023C checkout with both existing keys set
privately. The procedure uses a fresh archive, Berkhout and `ta,ff`. It makes
two MQTT connections and at most three EDR requests. Do not provoke outages,
rate limiting or broker overload. The offline tests cover those cases. Stop at
the first failed check and keep the archive.

```powershell
git rev-parse HEAD
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python -m mypy
uv run --locked python -m pytest --durations=20 --basetemp "$env:TEMP\habiwise-023c"
git diff --check

foreach ($name in "HABIWISE_KNMI_NOTIFICATION_API_KEY", "HABIWISE_KNMI_EDR_API_KEY") {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        throw "Set $name privately before the live steps."
    }
}
$db = Join-Path $env:LOCALAPPDATA ("Habiwise\recovery-validation-{0}.sqlite3" -f [guid]::NewGuid())
$cli = @("run", "--locked", "python", "-m", "habiwise.observation_archive_cli", "--database", $db)
$selection = @("--station", "0-20000-0-06249", "--parameters", "ta,ff")

# 1. Offline recovery and session previews: no file, no connection.
uv @cli recover-knmi @selection
uv @cli collect-knmi @selection
Test-Path $db

# 2. First MQTT connection: bounded reception, durable receipt, zero EDR requests.
uv @cli init
uv @cli receive-knmi @selection --live --seconds 1800 --max-messages 3
uv @cli event-status

# 3. One EDR request for the received event work.
uv @cli process-knmi
uv @cli process-knmi --execute --max-requests 1

# 4. A naturally incomplete selection: the fresh archive lacks the ticks before
#    reception. Declare coverage from three hours ago and identify the gap locally.
$since = [DateTime]::UtcNow.AddHours(-3).ToString("o")
uv @cli recover-knmi @selection --since "$since"
uv @cli recover-knmi @selection --since "$since" --admit

# 5. Persistence across independent processes, then idempotent preview.
uv @cli event-status
uv @cli recover-knmi @selection

# 6. Recovery through the shared gate: one request for the missing window.
uv @cli process-knmi
uv @cli process-knmi --execute --max-requests 1

# 7. Recovered validity and provenance.
$start = [DateTime]::UtcNow.AddHours(-3.5).ToString("o")
$end = [DateTime]::UtcNow.AddMinutes(1).ToString("o")
uv @cli query --provider KNMI --station 0-20000-0-06249 --start "$start" --end "$end" --limit 40

# 8. Second MQTT connection with the same archive identity: expect session present yes
#    within 24 hours, at most one EDR request, and a clean recovery preview.
uv @cli collect-knmi @selection --live --execute --seconds 300 --max-messages 1 --max-requests 1
uv @cli recover-knmi @selection
uv @cli event-status

# 9. SQLite integrity, foreign keys, provenance and stored columns.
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
    assert db.execute(
        "SELECT COUNT(*) FROM historical_imports WHERE acquisition_kind = 'historical'"
    ).fetchone() == (0,)
    recovery = db.execute(
        "SELECT COUNT(*) FROM notification_work WHERE motivation IN ('recovery', 'reconciliation')"
    ).fetchone()[0]
    linked = db.execute(
        "SELECT COUNT(*) FROM notification_work AS w WHERE w.motivation IN ('recovery', 'reconciliation')"
        " AND EXISTS (SELECT 1 FROM notification_event_work WHERE work_id = w.id)"
    ).fetchone()[0]
    print("recovery work", recovery, "linked to provider events", linked)
    print("recovery snapshots", db.execute(
        "SELECT COUNT(*) FROM historical_imports WHERE acquisition_kind = 'recovery'").fetchone()[0])
    for row in db.execute("SELECT station_id, coverage_start, scan_cursor FROM recovery_scopes"):
        print("scope", *row)
print("Schema 1, SQLite integrity, foreign keys and recovery provenance verified.")
'@ | uv run --locked python - "$db"
```

What to check:

- Step 1 prints `Provider requests 0  MQTT connections 0` twice and
  `Test-Path` prints `False`.
- Step 2 shows `Subscribed` with QoS 1, `durable yes` and zero provider requests.
- Step 4's preview names the missing ranges and the planned requests. The
  admission reports the same count and no provider event is created. Its
  repeat reports `Already pending` and no new work.
- Step 5 shows the recovery scope in a new process. A second preview admits
  zero.
- Step 6 sends one request through the gate. Step 7 shows
  `acquisition recovery` rows with measurement times on the ten-minute grid and
  a later retrieval time. Ticks KNMI has not yet published stay pending and
  count as unavailable attempts. Do not repeat the request earlier than
  `Next work due`.
- Step 8 reports `broker session present yes` if the broker kept the session.
  If it reports `no`, record that result and the sweep it schedules. Do not
  promise redelivery. Report what was observed.
- Step 9 reports zero linked recovery work and no `historical` snapshot.

**Stopping conditions.** Stop when any step fails, when a request returns an
authorization or rate-limit failure, or when three EDR requests have been sent.
Do not wait 24 hours to force session expiry.

## Measurements

`scripts/benchmark_recovery.py` measures offline, synthetic and fictional
workloads. Desktop figures are not Raspberry Pi results.

| Workload | Result |
| --- | --- |
| One day missing, one station | 144 work rows in 2 calls, 2 planned requests (72 ticks each), 16 ms for the first call, +68 kB, 0.13 MB peak Python allocation |
| Seven days missing, four stations | 4,000 admitted over 9 calls, 28 ticks deferred by the pending ceiling, 56 planned requests (71.4 ticks per request), 49 ms for the first call, 0.35 s in total, +1.8 MB, 0.39 MB peak Python allocation |
| Repeat of the same admission | 5.5 ms for four stations: every tick is already pending, nothing is written |
| Rescan of a complete seven-day horizon, four stations | About 9 ms |
| Idle planning call | About 10 ms and the file is byte-identical |
| 28-day archive, one station, seven-day scope | Rescan 2.3 ms against 8.6 ms for the 7-day, four-station archive: cost follows the recovery scope, not the archive size |
| Small gap after an idle period | 12 ticks (3 per station) admitted in one transaction |
| One claim per invocation, a backlog and one new event per round | Recovery served 17.5 % of 40 claims, close to the guaranteed 1 in 5 |
| Existing event benchmark, before and after | Receipt median 9.4 ms against 9.4 ms, duplicates 8.5 against 9.1 ms, processing 0.26 against 0.27 s, backlog planning 38.6 against 41.8 ms. A single `claim_work` sample rose from 48 to 58 ms, since it now also reads and updates the streak |

Plans use `observations` through its unique index, the snapshot lookup through
`historical_import_snapshots (station_key, end_at)` and `notification_work`
through its unique key. Existing event collection and query paths are
unchanged: the full previous suite passes without modification.
