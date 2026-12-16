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
- **The broker remembers us.** When the same client reconnects, the broker
  may still have the session and queued deliveries. Habiwise accepts queued
  deliveries and deduplicates messages it already committed. A resumed
  session alone does not establish that the broker redelivered anything.
- **The broker forgot us.** After a longer outage the session has expired.
  Habiwise subscribes again and notes that notifications may have been missed.
  That schedules a recent check, described below.
- **The archive is the final judge.** Whatever the broker says, Habiwise
  compares the ten-minute grid with its own archive. A resumed session does not
  prove that every measurement arrived, so this check runs every time.

### How Habiwise recognizes missing measurements

For each selected station and parameter set, Habiwise remembers where its
checking stopped. On the next run it looks at the ticks since then that are
already due, meaning at least five minutes have passed since the tick's
validity time. A tick is present when the archive holds a value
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
least six hours apart. A sweep uses the same cooldowns and revisit counts.
Genuine updates follow the normal event rules. A permanently invalid work
item remains invalid.

### How historical corrections are revisited

KNMI may update a file for up to seven days. When Habiwise knows that it could
have missed notifications because the broker lost the session, it schedules a
sweep for every established selection. The sweep starts up to 24 hours before
the interruption and runs through the due ticks, within the seven-day horizon.
An operator can request a sweep with `--sweep-hours`. A changed answer adds a
revision and keeps the old one. An unchanged answer adds a receipt.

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
    12:05 : Measurement tick 12:00 is due after the publication allowance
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
    hold -->|"yes, no --ignore-hold"| plan["Plan recovery, acquire if authorized"]
    hold -->|"no or override"| connect["Connect, clean start off"]
    connect --> ok{"Connected?"}
    ok -->|"yes"| session{"Broker session present?"}
    session -->|"yes"| local{"Local subscription recorded?"}
    local -->|"yes"| resume["Resume the subscription"]
    local -->|"no"| subscribe
    session -->|"no"| subscribe["Subscribe, note the continuity gap"]
    resume --> receive["Save, then acknowledge each delivery"]
    subscribe --> receive
    receive --> over{"Limit reached or connection lost?"}
    over -->|"limit or time"| plan
    over -->|"connection lost"| classify
    ok -->|"no"| classify{"Failure kind"}
    classify -->|"transient"| budget{"Attempts and runtime left?"}
    budget -->|"yes"| wait["Wait with backoff and jitter"]
    wait --> connect
    budget -->|"no"| stop["End reception, store hold, report"]
    classify -->|"permanent: authentication, certificate, client ID taken"| stop
    classify -->|"local: archive busy, full or failing"| stop
    stop --> plan
```

### Resumed versus expired session

```mermaid
sequenceDiagram
    participant H as Habiwise
    participant B as KNMI broker
    participant A as Archive
    Note over H,B: Reconnect while the broker still retains the session
    H->>B: CONNECT, same client ID, clean start off
    B-->>H: CONNACK, session present yes
    opt Broker delivers queued messages
        B-->>H: PUBLISH
        H->>A: save or deduplicate
        H->>B: PUBACK for QoS 1
    end
    opt Local subscription marker is missing
        H->>B: SUBSCRIBE both topics, QoS 1
    end
    Note over H,B: Reconnect after the broker loses the session
    H->>B: CONNECT, same client ID, clean start off
    B-->>H: CONNACK, session present no
    H->>A: record gap_since, clear the subscription mark
    H->>B: SUBSCRIBE both topics, QoS 1
    H->>A: persist sweeps for established scopes and plan selected work
```

`connected(session_present)` records the broker answer. A missing session
after an earlier connection stores `gap_since`, the earlier connection time. The
planner consumes it in the same transaction that stores sweep ranges for all
established station and parameter scopes of the collection source. Only
selected scopes admit work in that call. Other scopes retain their ranges until
selected again, with each pass applying the current seven-day horizon. A new
station or parameter combination gets its own coverage start and inherits no
prior sweep. Use `--since` to extend coverage before requesting a historical
sweep within that horizon.

### Failure classification

| Kind | Examples | Behavior |
| --- | --- | --- |
| Transient | DNS or network error, timeout, connection lost, broker busy or unavailable (reason codes 128, 131, 136, 137, 151, 159), acknowledgement could not be sent | Reconnect with backoff, within the attempt and runtime budgets |
| Permanent | Authentication or authorization rejected (134, 135, 140), invalid certificate, session taken over by another client (142), rejected subscription, unexpected protocol state | Stop at once. The next session waits one hour unless `--ignore-hold` |
| Local | Archive busy, locked, full or failing; pending or event admission limit reached | Stop at once. The next session waits five minutes. Nothing was acknowledged |

Provider text and local detail never appear in these diagnostics. Delays are
`min(300 s, 5 s × 2^(failures−1))` with ±20 % jitter from an injectable
generator. A CONNACK by itself leaves the streak intact. A new or duplicate
notification processed durably, or 60 monotonic seconds connected, resets
escalation. One minute exceeds the 15-second handshake window and separates
brief connection flaps from sustained reception without requiring a message.
A held session skips reception, then plans and acquires if authorized. The
hold is stored in `notification_sessions` (`failures`, `failure_kind`,
`failed_at`, `hold_until`).
The collector carries the transient failure streak into later invocations.
`--ignore-hold` allows an attempt without clearing that streak or changing
the EDR request gate.

### Recovery scope and coverage

`recovery_scopes` holds one row per source, station and parameter set, so a
changed selection is a new scope with its own start:

| Column | Meaning |
| --- | --- |
| `coverage_start` | First tick Habiwise claims to be collecting for this scope |
| `scan_cursor` | Next tick to examine. Advances past present ticks, ticks already represented by work, or newly admitted work, with older skipped ranges recorded separately |
| `unresolved_from`, `unresolved_to` | Ticks older than the horizon that were never examined |
| `sweep_cursor`, `sweep_end` | A pending reconciliation range, consumed in batches |
| `scanned_at` | Last change by a selected-scope planning pass |

The first scan sets the start to the first not-yet-due tick, or to `--since`
when given (at most seven days back). The cursor never moves backwards except
when `--since` lowers the start. A planner with an older timestamp leaves
progress in place if its due window ends at or before the cursor.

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
    room -->|"no"| defer["End gap pass. Cursor stays at first unadmitted tick"]
    each -->|"pending, finished, incomplete, invalid"| skip["Count it. Never touch it"]
    insert --> sweep["Sweep and revisit passes share the room"]
    skip --> sweep
    defer --> sweep
    sweep --> save["Write cursor and sweep range, commit"]
```

A tick is **covered** when an `observations` row exists for any requested
variable at that time, or a recovery or event snapshot of the same parameter
set lists it among its reported ticks. An explicit null value is an observation
row. A response that listed the tick but omitted every parameter is covered by
its reported ticks. A historical observation can establish presence for a tick
without showing that every requested parameter is complete. A partial response
from an exact-scope acquisition has its own work outcome and revisit schedule.
Historical import checkpoints establish no tick presence, and recovery writes
no historical checkpoint.

Preview uses the same planning logic inside a rolled-back `BEGIN IMMEDIATE`
transaction on an existing archive. It can contend with writers. A later
admission recomputes the plan against the then-current archive and time.

### Sharing one acquisition planner

```mermaid
flowchart LR
    event["Provider event: publication or correction"] --> work[("notification_work")]
    gap["Gap scan: recovery"] --> work
    sweep["Sweep or cooldown revisit"] --> work
    work --> groups["plan_groups: adjacent ticks of one origin, up to 72"]
    groups --> choose["claim_work: priority, or longest-waiting after 4 priority claims"]
    choose --> gate{"Shared source gate"}
    gate -->|"reserved"| edr["One EDR location query"]
    edr --> finish["finish_work: observations, provenance and outcome together"]
```

| Work property | Event work | Recovery work |
| --- | --- | --- |
| Motivation | `publication` or `correction` | `recovery` or `reconciliation` |
| Link to a provider event | `notification_event_work` | Local admission creates none. Later genuine events can link to the same work |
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
| Completed | Count | Same persisted cap, and 24 h cooldown for partial ticks | Partial ticks after 24 h |
| Incomplete | Count | After 6 h, with the same persisted cap | After 6 h |
| Invalid | Count | Skip | Never |

Reactivation increments `generation` and `recovery_count`. Because only an
existing finished row is reactivated and only inside one transaction with the
claim logic, a concurrent receipt keeps its own newer generation, and a claim
in flight remains fenced. Work rows live eight days, longer than the seven-day
horizon. Restoring a saved sweep reapplies the horizon and clears an expired
range before it can recreate pruned terminal work. Explicit sweep lower bounds
round up to the reporting grid. If the admission limit is reached, the sweep
resumes at the first unadmitted eligible tick. Ticks still cooling are left to
the ordinary revisit pass.

### Work and progress state transitions

```mermaid
stateDiagram-v2
    [*] --> pending: event, gap scan or sweep inserts
    pending --> completed: tick processed, complete or partial
    pending --> incomplete: five recorded omissions
    pending --> invalid: permanent scope error
    pending --> pending: provider failure, retry
    completed --> pending: genuine event
    completed --> pending: sweep or revisit, cap 3, partial cooldown 24 h
    incomplete --> pending: genuine event
    incomplete --> pending: sweep or revisit, cap 3, cooldown 6 h
    completed --> [*]: pruned after 8 days
    incomplete --> [*]: pruned after 8 days
    invalid --> [*]: pruned after 8 days
```

Scope progress moves independently. `--since` can extend coverage,
`scan_cursor` advances in batches, and a sweep range appears, shrinks and
disappears. A scanned tick, admitted work item, processed response and complete
measurement are separate states. A processed response may still be partial.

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
| Lost broker session | 24 h before the interruption through due ticks, clipped to seven days | About 2 to 3 requests for the lookback if contiguous, plus work since the interruption |
| `--sweep-hours N` | The last N hours, at most 168 | Ticks ÷ 72, rounded up |
| Partial tick | Revisit after 24 h, at most 3 times | Worst case about 6 requests per day for a station that never reports a requested parameter |
| Incomplete tick | Revisit after 6 h, at most 3 times | Only for ticks KNMI never answered |
| Outage of H hours | Missing ticks | ⌈6 × H ÷ 72⌉ requests, for example 1 for 12 h and 14 for seven days |

An unchanged response adds a receipt and no revision. These request estimates
assume contiguous eligible work. Gaps, cooldowns and other work can split
groups. There is no periodic automatic sweep.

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
| Recovery scopes | One persistent row per distinct scope, at most four stations and one parameter set selected per command |
| Work per planning call | 500, and never above `5,000 − 1,000 − pending` |
| Ticks examined per scan window | 1,008 per scope for the forward pass and up to 1,008 for the sweep pass |
| Reported missing ranges | 20 |
| Reception | 1–3,600 s, 1–100 deliveries, 1–10 connection attempts, each attempt at most 1,800 s |
| Acquisition | 1–10 provider requests and at most 600 s idle wait |
| Added storage | About 1.8 MB for 4,000 recovery work rows (desktop measurement) |
| Retention | Recovery rows follow the eight-day work retention. Scope rows persist |
| Blocking | EDR uses a 10 s socket timeout. Connection setup, network I/O and SQLite locking can add time |

`--seconds` budgets the reception phase using a monotonic clock. Planning
and authorized acquisition can follow even if reception used its budget or
stopped with a terminal failure. Acquisition has its own request count and
cumulative idle-wait allowance, plus source-spacing waits. It stops when no
work is eligible or the next due time cannot be reached within the allowance.
An already-due idle result ends the invocation instead of polling. The command
has no hard end-to-end deadline. Cancellation rolls back in-flight archive
transactions. A committed claim that was interrupted can become eligible again
after its reservation expires.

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
- Successful session resumption can leave an undelivered correction to a complete
  tick undiscovered. Genuine events and sweeps can find it. Periodic automatic
  reconciliation is deferred pending operational evidence.
- Coverage is judged from the archive. A tick that KNMI never publishes
  becomes `incomplete` and is revisited at most three times.
- Automatic recovery reaches back seven days. Older ranges need a managed
  historical import and an explicit `--clear-unresolved`.
- Coordination covers one archive file only, not other archives or other
  applications using the same key.
- Distinct station and parameter selections can accumulate persistent scope
  records. There is no automatic deletion. Deleting a record would discard its
  continuity, sweep and unresolved-range information.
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

- **Interrupted command.** Rerun it. Committed notifications and work are
  durable, and an unfinished planning transaction rolls back. Claimed work
  becomes eligible again after its two-minute reservation expires.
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
| B | Brief interruption, broker session resumes | Reconnect after about five seconds. Process queued deliveries if the broker sends them and scan the archive for missing ticks |
| C | Expired broker session with missed observations | Resubscribe and store `gap_since`. Persist sweep obligations across established scopes and scan the selected scopes for missing ticks |
| D | Missing observation despite successful reception | The gap scan sees no row for the tick and admits `recovery` work. Fetching it records the response |
| E | Partial response that may be corrected | Revisit after 24 h, up to three times, even when a sweep encounters it. Genuine events follow normal event rules |
| F | Long provider outage | Failures before a recorded response are not measurement omissions, so the five-attempt budget stays unused. The shared gate defers requests with backoff until KNMI recovers |
| G | Large backlog with new observations | Current publications go first. Every fifth reservation serves the longest-waiting work. Recovery leaves 1,000 pending slots free |
| H | Recovery interrupted halfway | The cursor and admitted work were committed together. The next run resumes at the first unadmitted tick |
| I | A genuine update arrives during recovery acquisition | The claimed work keeps its claimed generation, the update advances `generation`, and the work stays pending for another request. The event settles with its own generation |
| J | Outage longer than seven days | The older range becomes an unresolved range and is reported. The last seven days are recovered. Import the rest and clear the range |
| K | Newly configured station | Coverage starts at the first scan. Nothing before it is requested. `--since` declares up to seven days back |

## Windows maintainer validation

Run in PowerShell from the Task 023C checkout with both existing keys set
privately. Use a fresh archive, Berkhout and `ta,ff`. The complete procedure
authorizes **at most two MQTT connection attempts and three EDR requests**.
Run one numbered stage at a time and check the output before proceeding.
Stop at the first failed precondition or command and keep the archive.

```powershell
git rev-parse HEAD
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked python -m mypy
$testBase = Join-Path $env:TEMP ("habiwise-023c-{0}" -f [guid]::NewGuid())
uv run --locked python -m pytest --durations=20 --basetemp $testBase
git diff --check

foreach ($name in "HABIWISE_KNMI_NOTIFICATION_API_KEY", "HABIWISE_KNMI_EDR_API_KEY") {
    if ([string]::IsNullOrWhiteSpace([Environment]::GetEnvironmentVariable($name))) {
        throw "Set $name privately before the live steps."
    }
}
$db = Join-Path $env:LOCALAPPDATA ("Habiwise\recovery-validation-{0}.sqlite3" -f [guid]::NewGuid())
$cli = @("run", "--locked", "python", "-m", "habiwise.observation_archive_cli", "--database", $db)
$selection = @("--station", "0-20000-0-06249", "--parameters", "ta,ff")
# Windows gives the application no clock-synchronization evidence, so durable
# commands exit with status 3 unless you attest to the clock. Check the machine
# clock first (w32tm /query /status, or Settings, Time & language, Sync now), then
# set this to $true for this session only. The flag is never stored.
$attestClock = $false
if ($attestClock) { $cli += "--trust-clock" }

function Invoke-Archive {
    & uv @cli @args
    if ($LASTEXITCODE -ne 0) { throw "Archive command failed. Stop validation." }
}

$script:EdrRequests = 0
$script:EdrCeiling = 3

function ConvertTo-CanonicalParameters([string]$Value) {
    (($Value -split ',') | ForEach-Object { $_.Trim() } | Sort-Object) -join ','
}

function ConvertTo-UtcTick([string]$Value) {
    $style = [System.Globalization.DateTimeStyles]::AssumeUniversal -bor [System.Globalization.DateTimeStyles]::AdjustToUniversal
    [DateTime]::Parse($Value, [System.Globalization.CultureInfo]::InvariantCulture, $style)
}

function Invoke-ValidationRequest {
    # Show the complete preview, verify that its single planned group is exactly the
    # intended one, then pass its identifier so the request is made only for that
    # group. Parameters are compared as sets: the preview orders them ff,ta.
    param(
        [Parameter(Mandatory)][string]$Station,
        [Parameter(Mandatory)][string]$Parameters,
        [Parameter(Mandatory)][ValidateSet("event", "recovery")][string]$Origin,
        [Parameter(Mandatory)][string]$First,
        [string]$Last = $First,
        [Parameter(Mandatory)][int]$Ticks
    )
    if ($script:EdrRequests -ge $script:EdrCeiling) {
        throw "The validation ceiling of $script:EdrCeiling EDR requests is used up."
    }
    $preview = Invoke-Archive process-knmi --max-requests 1
    $preview | ForEach-Object { Write-Host $_ }
    if (-not ($preview -match '^Shared KNMI request gate eligible\b')) {
        throw "The shared gate is ineligible. Stop this validation step."
    }
    $planned = @($preview | Where-Object { $_ -match '^Planned request \d+ \(' })
    if ($planned.Count -ne 1) { throw "Expected exactly one planned request." }
    $pattern = '^Planned request 1 \([^)]*\)\s+(\S+)\s+(\S+)\s+(\S+)(?: to (\S+))?\s+ticks (\d+)\s+priority \S+\s+waiting since \S+\s+origin (event|recovery)\s+group ([0-9a-f]{16})\s*$'
    if ($planned[0] -notmatch $pattern) { throw "The planned request line is not in the expected format." }
    $found = @{
        Station = $Matches[1]; Parameters = ConvertTo-CanonicalParameters $Matches[2]
        First = ConvertTo-UtcTick $Matches[3]
        Last = ConvertTo-UtcTick $(if ($Matches[4]) { $Matches[4] } else { $Matches[3] })
        Ticks = [int]$Matches[5]; Origin = $Matches[6]; Group = $Matches[7]
    }
    $wanted = @{
        Station = $Station; Parameters = ConvertTo-CanonicalParameters $Parameters
        First = ConvertTo-UtcTick $First; Last = ConvertTo-UtcTick $Last
        Ticks = $Ticks; Origin = $Origin
    }
    foreach ($name in $wanted.Keys) {
        # Strings are compared exactly: -ne ignores case, -cne does not.
        $differs = if ($wanted[$name] -is [string]) { $found[$name] -cne $wanted[$name] } else { $found[$name] -ne $wanted[$name] }
        if ($differs) {
            throw "The planned group differs in ${name}: expected $($wanted[$name]), preview shows $($found[$name])."
        }
    }
    $script:EdrRequests++
    & uv @cli process-knmi --execute --max-requests 1 --expect-group $found.Group | Tee-Object -Variable result
    if ($LASTEXITCODE -ne 0) { throw "EDR acquisition failed or the group changed. Stop validation." }
    if (-not ($result -match '^Provider requests 1$')) {
        throw "Expected one EDR request. This validation step is incomplete."
    }
}

# 0. Clock check: offline and read-only. Continue only if the clock is trusted, or
#    attested (you set $attestClock above). Stop if it is unverified without
#    attestation, or anomalous.
Invoke-Archive time-status

# 1. Offline recovery and session previews: no file, no connection.
Invoke-Archive recover-knmi @selection
Invoke-Archive collect-knmi @selection
if (Test-Path -LiteralPath $db) { throw "Preview created a file." }

# 2. First MQTT connection: bounded reception, durable receipt, zero EDR requests.
Invoke-Archive init
Invoke-Archive receive-knmi @selection --live --seconds 1800 --max-messages 1
Invoke-Archive event-status

# 3. One EDR request for the received event work.
Invoke-Archive process-knmi --max-requests 1
# After confirming the intended event group and gate, run:
# Invoke-ValidationRequest -Station 0-20000-0-06249 -Parameters "ta,ff" -Origin event -First <first tick> -Last <last tick> -Ticks <count>

# 4. A naturally incomplete selection: the fresh archive lacks the ticks before
#    reception. Declare coverage from three hours ago and identify the gap locally.
$since = [DateTime]::UtcNow.AddHours(-3).ToString("o")
$before = Invoke-Archive event-status | Select-String '^Events \d+' | ForEach-Object { $_.Matches[0].Value }
Invoke-Archive recover-knmi @selection --since "$since"
Invoke-Archive recover-knmi @selection --since "$since" --admit
$after = Invoke-Archive event-status | Select-String '^Events \d+' | ForEach-Object { $_.Matches[0].Value }
if (-not $before -or $before -ne $after) { throw "Provider event count changed during offline admission." }

# 5. Persistence across independent processes, then idempotent preview.
Invoke-Archive event-status
Invoke-Archive recover-knmi @selection

# 6. Recovery through the shared gate: one request for the missing window.
Invoke-Archive process-knmi --max-requests 1
# After confirming the intended recovery group and gate, run:
# Invoke-ValidationRequest -Station 0-20000-0-06249 -Parameters "ta,ff" -Origin recovery -First <first tick> -Last <last tick> -Ticks <count>

# 7. Recovered validity and provenance.
$start = $since
$end = [DateTime]::UtcNow.AddMinutes(1).ToString("o")
Invoke-Archive query --provider KNMI --station 0-20000-0-06249 --start "$start" --end "$end" --limit 40

# 8. Second MQTT attempt with the same archive identity. Receive and plan first.
Invoke-Archive collect-knmi @selection --live --seconds 300 --max-messages 1 --max-connections 1 --max-requests 1
Invoke-Archive recover-knmi @selection
Invoke-Archive event-status
# Optional third EDR request, only if the preview identifies an intended group.
Invoke-Archive process-knmi --max-requests 1
# If the preview shows an intended eligible group, run Invoke-ValidationRequest
# with its station, parameters, origin, interval and tick count.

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
    snapshots = db.execute(
        "SELECT COUNT(*) FROM historical_imports WHERE acquisition_kind = 'recovery'"
    ).fetchone()[0]
    assert snapshots >= 1, "No recovery snapshot was recorded"
    print("recovery snapshots", snapshots)
    for row in db.execute("SELECT station_id, coverage_start, scan_cursor FROM recovery_scopes"):
        print("scope", *row)
print("Schema 1, SQLite integrity, foreign keys and recovery provenance verified.")
'@ | uv run --locked python - "$db"
if ($LASTEXITCODE -ne 0) { throw "Archive verification failed." }
```

What to check:

- Step 1 prints `Provider requests 0  MQTT connections 0` twice and leaves no file.
- Step 2 shows `Subscribed` with QoS 1, `durable yes` and zero provider
  requests. Verify one genuine event was durably recorded. A session with
  no usable delivery leaves the event acquisition step incomplete.
- Before each EDR execution, verify `Shared KNMI request gate eligible`
  and match `Planned request 1` to the intended station, parameters, and
  validity range in `event-status`. For step 3 use the announced tick.
  For step 6 use the missing recovery window. Wait locally until coalescing
  and normal source spacing have elapsed, then run the offline preview again.
  A missing group, unexpected group, or source failure is a failed
  precondition. A zero-request deferral leaves the validation step incomplete.
- Step 4's preview names the missing ranges and the planned requests. The
  admission reports the same count and no provider event is created. Its
  repeat reports `Already pending` and no new work.
- Step 5 shows the recovery scope in a new process. Previously admitted ticks
  stay pending. If a new tick became due between commands, identify it
  separately from the already admitted range.
- Step 6 sends one request through the gate. Step 7 shows
  `acquisition recovery` rows with measurement times on the ten-minute grid and
  a later retrieval time. Ticks KNMI has not yet published stay pending and
  count as unavailable attempts. Do not repeat the request earlier than
  `Next work due`.
- Step 8 permits one MQTT attempt and spends no EDR request during reception
  and planning. Record the observed session-present flag and any sweep it
  schedules. Record redelivery only if it was observed. The optional third
  EDR request requires its own eligible group preview.
- Step 9 requires at least one recovery snapshot and no historical import
  checkpoint. It reports links for inspection. Genuine notifications may
  link to previously acquired work.

**Stopping conditions.** Stop when any step fails, when a request returns an
authorization or rate-limit failure, or when three EDR requests have been sent.
Do not wait 24 hours to force session expiry.

## Live validation evidence

The maintainer ran the procedure above on 2026-12-15 against the real KNMI
broker and EDR API (Task 023C.4, accepted revision `63f2a69`). The run used a
fresh archive, station `0-20000-0-06249` (Berkhout) and parameters `ta,ff`.
Environment: Windows 11, Python 3.12.3, SQLite 3.45.1, desktop hardware. Offline
checks at the same revision: 721 tests passed, and 77 further independent probe
cases passed in the independent review (Task 023C.3, conditional pass).

| Step | MQTT attempts | EDR requests | Result |
| --- | ---: | ---: | --- |
| Offline previews | 0 | 0 | No file created, zero provider requests |
| First reception | 1 | 0 | Session present no, QoS 1 subscription, one genuine `updated` event stored and acknowledged |
| Event acquisition | 0 | 1 | Intended group confirmed first. One tick stored, complete |
| Offline recovery admission | 0 | 0 | 17 recovery items admitted, provider event count 1 before and after |
| Recovery acquisition | 0 | 1 | Intended recovery group confirmed first. 16 ticks stored, complete |
| Second reception | 1 | 0 | Session present yes, subscription resumed, second genuine event merged into pending recovery work, acquisition skipped |
| Final acquisition | 0 | 1 | The merged tick stored, complete |
| **Total** | **2 of 2** | **3 of 3** | |

Final archive: schema version 1, integrity and foreign-key checks clean, 18
completed ticks, 36 observations, one `recovery` snapshot and two `event`
snapshots, no `historical` checkpoint, no unsettled work, two events with
distinct identities, and no credentials in the archive bytes. Recovered
observations carry their measurement times on the ten-minute grid and their
retrieval time as availability. The genuine event for the merged tick replaced
the local motivation, as designed.

**Not verified live.** Broker redelivery, expired-session reconciliation,
reconnect backoff during transient failures, authentication failures, provider
rate limits and holds. Commit-before-acknowledgement ordering and atomic
settlement rest on offline tests and source review, not on observation of the
live protocol. Raspberry Pi performance is unverified (#50). The Windows time
service reported an unsynchronized state during the run, while the measured
offset against an NTP server was about 0.4 s.

**Follow-ups from the reviews.** Credential redaction in older KNMI commands
([#65](https://github.com/GigaaG/habiwise/issues/65)), system clock validity
([#66](https://github.com/GigaaG/habiwise/issues/66)), one MQTT message limit
([#67](https://github.com/GigaaG/habiwise/issues/67)) and explicit acquisition
group confirmation ([#68](https://github.com/GigaaG/habiwise/issues/68)) were
implemented in Task 023D and corrected in Task 023D.2. Both await independent
offline review, and their live behavior is not validated. The clock design is in
[Time integrity](time-integrity.md); acquisition confirmation is described in
[Weather data collection](weather-data-collection.md).

**Recovering a scan cursor that ran ahead of the clock.** A scope whose cursor lies
ahead of the clock is reported as `HELD` and admits nothing, and a corrected
clock does not change that. Inspect with `time-status` and `query`, then
`recover-knmi --admit --repair-future-cursor` moves the scan pointer back to
the start of the scope's coverage so the ticks are examined again, and caps the
local planning stamps of untouched recovery work that the fast clock placed in the
future. Observations, provider events and recorded unresolved ranges are kept, and
anything older than the recovery horizon stays unresolved until imported. See
[Time integrity](time-integrity.md#14-poisoned-scan-cursors).

## Measurements

`scripts/benchmark_recovery.py` uses temporary SQLite archives, fictional
stations, fake acquisitions, and an injected clock. The Task 023C.2 run used
Windows 11 build 26300, Python 3.12.3, and SQLite 3.45.1. The scan timings are
medians of five previews before establishing the cursor and five idle
admissions after establishing it. The archive-size comparison holds station
count, parameters, and the 1,007 due ticks examined constant. The admission
samples include SQL tracing and Python allocation measurement. These desktop
samples do not establish Raspberry Pi performance or represent live provider
latency.

| Workload | Result |
| --- | --- |
| One day missing, one station | 144 work rows in 2 calls, 2 planned groups (72 ticks each), 16.4 ms for the first call, +69,632 bytes, 119 kB peak traced Python allocation |
| Seven days missing, four stations | 4,000 admitted over 9 calls, 28 ticks deferred by the pending ceiling, 56 planned groups (71.4 ticks per group), 49.0 ms for the first call, 364 ms in total, +1,880,064 bytes, 390 kB peak traced Python allocation |
| Repeat admission at the pending ceiling | 5.17 ms for four stations. The 28 deferred ticks are still outside available admission capacity |
| Seven-day archive, four stations | 26.35 ms coverage scan (4,028 ticks), 8.66 ms established-scope idle planning |
| Seven-day archive, one station | 7.06 ms coverage scan, 2.18 ms idle planning |
| 28-day archive, one station | 7.27 ms coverage scan, 2.36 ms idle planning |
| Small gap after an idle period | 12 ticks (3 per station) admitted in one transaction |
| One claim per invocation, a backlog and one new event per round | Recovery served 7 of 40 reservations and exhausted its queue. The scheduler guarantee applies to the longest-waiting eligible group |
| Existing event benchmark, initial Task 023C comparison | Receipt median 9.4 ms against 9.4 ms, duplicates 8.5 against 9.1 ms, processing 0.26 against 0.27 s, backlog planning 38.6 against 41.8 ms. A single `claim_work` sample rose from 48 to 58 ms |

Admission and fairness counts match the original run. The old coverage timing
measured a scope with an already advanced cursor, which explains the larger
times for actual coverage scans. Query plans use the observation and work
indexes and `historical_import_snapshots (station_key, end_at)`. Hashes of the
main SQLite file matched before and after each idle sample. That establishes
byte equality at the sampling points. It gives no evidence about transient
journal or filesystem activity or write-lock contention.
