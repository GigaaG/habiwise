# Time integrity

Habiwise stamps durable state with the time it observes: when an event was
received, when a response became available, how far recovery has scanned and when
work may be retried. A wrong system clock can therefore damage more than one
request. This guide explains how the application decides whether to trust the
clock, what it does when it cannot, what it cannot establish and how to recover.

The design is implemented in `src/habiwise/time_integrity.py` (policy, anchor,
context and operating-system evidence), `src/habiwise/_time_cli.py` (the command
boundary) and the write gate in `src/habiwise/observation_archive.py`. The work
is tracked in [#66](https://github.com/GigaaG/habiwise/issues/66). All evidence
comes from offline tests with injected clocks and kernel readings. No physical
Raspberry Pi, real-time-clock failure, suspend or operating-system time change
has been exercised ([#50](https://github.com/GigaaG/habiwise/issues/50)), and the
Linux kernel probe has not been run on Linux at all ([section 6](#6-operating-system-evidence)).

Contents: [1 Purpose](#1-purpose-and-scope) · [2 Time-dependent state](#2-what-depends-on-time) ·
[3 Failure scenarios](#3-failure-scenarios) · [4 Anchored time](#4-anchored-time) ·
[5 Clock trust](#5-clock-trust) · [6 Operating-system evidence](#6-operating-system-evidence) ·
[7 What each state permits](#7-what-each-state-permits) · [8 Operator trust](#8-operator-trust) ·
[9 Decisions at durable boundaries](#9-decisions-at-durable-boundaries) ·
[10 Anomalies during a run](#10-anomalies-during-a-run) · [11 Exit statuses](#11-exit-statuses-and-messages) ·
[12 Durable evidence](#12-durable-evidence) · [13 Retention](#13-retention) ·
[14 Poisoned scan cursors](#14-poisoned-scan-cursors) · [15 Poisoned history](#15-history-stamped-ahead-of-the-clock) ·
[16 Boundaries of enforcement](#16-where-trust-is-enforced) · [17 Platforms, validation and limits](#17-platforms-validation-and-limits) ·
[18 Future integrations](#18-guidance-for-future-integrations)

## 1. Purpose and scope

The goal is narrow: before a command writes durable state that depends on the
current time, it checks whether the clock is trustworthy, and it refuses the
operations that would be hardest to undo when it is not. The default is closed:
an unknown clock is not a trusted clock. Reading and previewing always work, so a
poisoned clock can always be inspected.

In scope:

- one immutable time anchor per command, so a wall-clock step during a run cannot
  reach a stored timestamp;
- a classification of the clock as trusted, unverified, attested or anomalous;
- a fixed matrix of operations that each class permits;
- authorization of every durable archive write, with evidence read inside the
  write transaction;
- a read-only `time-status` command, a per-invocation `--trust-clock` attestation
  and an explicit, non-destructive `--repair-future-cursor`.

Out of scope: setting or correcting the system clock, contacting a time service,
running subprocesses, deleting or rewriting archived measurements, and any schema
change. The archive schema stays at version 1 and existing archives remain
compatible.

## 2. What depends on time

| State | Written from | Used for |
| --- | --- | --- |
| Receipt and delivery times of events | Reception | Coalescing, ordering, retention |
| Source request gate and scope retry times | Acquisition | Rate limits, backoff |
| Availability of stored observations | Acquisition and import | As-of queries, revision history |
| Recovery scan progress and scan time | Recovery admission | Which ticks have been examined |
| Session connection, failure and hold times | Reception | Reconnect backoff |
| Retention cutoff | Pruning | Which history is deleted |

Every one of these is compared with the clock again later. A stamp written under a
wrong clock is therefore wrong for as long as the row lives.

## 3. Failure scenarios

| Scenario | Effect without a guard |
| --- | --- |
| Boot without a real-time clock (date far in the past) | Events, availability and holds are stamped in the past. Pruning and expiry misjudge what is old. |
| Clock behind the archive | Newly stamped rows sort before older ones. Leases and holds look unexpired or expired in the wrong order. |
| Forward jump | Recovery sees a long silent period. Scan progress, retention and as-of stamps follow the wrong time. |
| Forward jump while scan progress was recorded | The cursor moves ahead of reality. Later, correct times look already scanned, and a corrected clock does not undo that. |
| Step during a run | One command writes stamps from two different timelines. |
| Clock behind data the provider has already published | The application stamps observations as available before they were valid. |
| Receipt-side pruning at capacity on a fast clock | Settled history is deleted early to make room. |

## 4. Anchored time

Each command creates one `TimeGuard`. It reads the wall clock once and then
advances it with the monotonic clock:

```text
now = wall clock at the first reading + monotonic time elapsed since then
```

All durable stamps in the command come from `time_integrity.now()`. The anchor is
**immutable**: nothing replaces it during the invocation, not a step, not hours of
stable time and not a later synchronization report. A wall clock that differs from
anchored time by more than two minutes is a *step*. The first time any decision
notices it, the invocation is classified anomalous with reason `clock-stepped`
and **stays anomalous until it ends**. A new invocation starts from a fresh
assessment and a fresh anchor.

Elapsed-time budgets (session seconds, reconnect delays, source spacing, idle
waits) are measured with the monotonic clock only, so a wall-clock step cannot
lengthen or shorten them. Anchored time and those budgets advance together.

Anchored time can differ from the wall clock after the host suspends, because the
monotonic clock may not advance during suspension. Commands are short and
bounded, so this affects at most the run in which the suspension happens, and it
is judged as a step.

Gradual drift below two minutes is not a step and is not detected.

## 5. Clock trust

```mermaid
stateDiagram-v2
    [*] --> Assessing: command starts
    Assessing --> Anomalous: contradiction found
    Assessing --> Trusted: OS positively reports synchronized
    Assessing --> Attested: no evidence, operator attested
    Assessing --> Unverified: no evidence, or OS reports unsynchronized
    Trusted --> Unverified: synchronization evidence lost
    Unverified --> Trusted: synchronization evidence returns
    Trusted --> Anomalous: step or contradiction appears
    Attested --> Anomalous: step or contradiction appears
    Unverified --> Anomalous: step or contradiction appears
    Anomalous --> Anomalous: latched for the invocation
    Anomalous --> [*]: command ends, next invocation reassesses
```

| State | Meaning |
| --- | --- |
| `trusted` | The operating system positively reports a synchronized clock and nothing recorded contradicts it. |
| `attested` | There is no evidence either way, nothing contradicts the clock, and an operator attested to it for this invocation ([section 8](#8-operator-trust)). |
| `unverified` | There is no positive evidence, or the operating system explicitly reports an unsynchronized clock. This is the default when nothing is known. |
| `anomalous` | The clock contradicts evidence, or moved during this run. Latched. |

Contradictions make a clock anomalous whatever else is claimed:

| Reason | Condition |
| --- | --- |
| `implausibly-old` | Before 2026-12-01, earlier than the software can have existed |
| `behind-provider-data` | More than two minutes before an observation time a provider published |
| `behind-recorded-history` | More than two minutes before a time the application recorded ([section 12](#12-durable-evidence)) |
| `clock-stepped` | The wall clock moved during this run |

Reasons that accompany the other states are `no-synchronization-evidence`,
`os-reports-unsynchronized`, `unverified-forward-step` (more than 7 days after the
last recorded time with no evidence, informational), `operator-attestation` and
`future-progress-warning` ([section 14](#14-poisoned-scan-cursors)).

A synchronized clock does **not** outvote recorded history or provider data.
If synchronization evidence is stale, wrong or from a clock that was set a moment
ago, history is the harder fact. Only an explicit repair of scan pointers
([section 14](#14-poisoned-scan-cursors)) accepts that exception.

## 6. Operating-system evidence

The only evidence of synchronization is the kernel's own clock state, read with
`adjtimex(2)` in read-only mode (`modes = 0`, no privilege, no adjustment, no
subprocess), through `ctypes` from the standard library:

| Kernel report | Evidence |
| --- | --- |
| Clock state is `TIME_ERROR`, or `STA_UNSYNC` is set | `unsynchronized` |
| Clock is not marked unsynchronized and its error bound is at most 5 s | `synchronized` |
| The error bound is larger, negative or the state is out of range | `unknown` |
| Any other platform, a 32-bit layout, an unreadable state, any error | `unknown` |

Why this is stronger than a marker file. The kernel marks its clock
unsynchronized whenever the clock is set, and a synchronizing daemon
(`systemd-timesyncd`, chrony or ntpd) clears the mark and keeps the error bound
fresh. Both facts are current, independent of the wall clock being judged, and
change when synchronization is lost. A marker file's existence only proves that
synchronization happened once, and its modification time is a wall-clock reading.
No marker file is consulted.

The probe runs at startup and again at every durable decision, so losing
evidence mid-run is noticed at the next boundary and regaining it restores trust
unless a step latched an anomaly.

Limits that matter:

- **Not validated on Linux.** The `struct timex` layout (208 bytes, 64-bit ABI) was
  written from the `adjtimex(2)` manual and checked only for its size. This
  development machine runs Windows, so only fake kernel readings were exercised.
  The probe falls back to `unknown` on any layout or call problem, which fails
  closed. Validate it on the Raspberry Pi before relying on it
  ([#50](https://github.com/GigaaG/habiwise/issues/50)).
- **32-bit systems.** On a 32-bit operating system (including 32-bit Raspberry Pi
  OS) the probe reports `unknown` always. Nothing prunes, and acquisition and
  reception need `--trust-clock`. Use a 64-bit image or accept that.
- **Windows and macOS** always report `unknown`. Developers there operate with
  `--trust-clock` ([section 8](#8-operator-trust)).
- A kernel that reports synchronization may still be wrong. Positive evidence is
  the best the application can read, not proof.
- Other probes can be added behind `SyncEvidence` without changing the policy
  ([#70](https://github.com/GigaaG/habiwise/issues/70)).

## 7. What each state permits

| Operation | Trusted | Attested | Unverified | Anomalous |
| --- | --- | --- | --- | --- |
| Read (status, queries, historical inspection) | allowed | allowed | allowed | allowed |
| Preview (rolled back planning) | allowed | allowed | allowed | allowed |
| Receive (durable event reception) | allowed | allowed | refused | refused |
| Admit (recovery admission, coverage advancement) | allowed | allowed | refused | refused |
| Acquire (provider requests, new availability stamps) | allowed | allowed | refused | refused |
| Prune (automatic retention) | allowed | **refused** | refused | refused |
| Settle (accounting for a request already made) | allowed | allowed | in flight only | in flight only |

The matrix printed by `time-status` is generated from the same policy that
enforces it. "In flight only" for settle means: allowed for the rest of an
invocation whose own start was trusted or attested, whatever the clock does
afterwards ([section 10](#10-anomalies-during-a-run)); never for an invocation
that started unverified or anomalous.

Repair of a scan pointer is a separate operation with its own rule
([section 14](#14-poisoned-scan-cursors)).

Previews and reads under an unproven clock print a caution that eligibility,
freshness and coverage are computed from that clock and may be wrong. They never
reserve, claim, admit or consume anything.

```mermaid
flowchart TD
    A[Command starts] --> B["Anchor the clock, read evidence from archive and kernel"]
    B --> C{"Contradiction: too old, behind provider data, behind history, step?"}
    C -- yes --> X["Anomalous, latched"]
    C -- no --> D{Kernel reports synchronized?}
    D -- yes --> T[Trusted]
    D -- no --> E{Kernel reports unsynchronized?}
    E -- yes --> U["Unverified, attestation does not apply"]
    E -- no --> F{"--trust-clock?"}
    F -- yes --> AT[Attested]
    F -- no --> U
    T --> G{Operation permitted?}
    AT --> G
    U --> G
    X --> G
    G -- yes --> H["Run, each durable write asks again"]
    G -- no --> R["Refuse: exit status 3, before any write or provider contact"]
```

## 8. Operator trust

`--trust-clock` is an informed, per-invocation statement by the operator that
they checked the clock independently, for example against a trusted device. It is:

- never persisted, never stored in the archive and never converted into
  synchronization evidence (`time-status` shows `Operator attestation  given`
  and the evidence stays `unknown`);
- sufficient for reception, admission and acquisition when nothing contradicts the
  clock and the operating system does not explicitly report an unsynchronized
  clock;
- insufficient for automatic pruning, which deletes history;
- unable to override a step detected in the run, an implausibly old clock, provider
  timestamps ahead of the clock, an explicit unsynchronized report or recorded
  history ahead of the clock.

On Windows and macOS, and on any host without a probe, development work uses it
deliberately:

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database observations.local.sqlite3 --trust-clock recover-knmi --station 0-20000-0-06249 --parameters ta --admit
```

Check the machine's clock first (Windows: Settings, Time & language, "Sync now",
or `w32tm /query /status`). The flag goes before the command name. Without it,
Windows development runs of durable commands exit with status 3 by design.

## 9. Decisions at durable boundaries

A startup assessment does not authorize later writes. Every durable archive write
names the time operation it performs, and the archive asks the active guard to
authorize it **inside the same write transaction**, with evidence read in that
transaction. Another process that changes the archive after startup is therefore
seen at the next write, and a refusal rolls the transaction back.

| Archive write | Operation |
| --- | --- |
| `notification_session`, `record_subscription`, `record_rejection`, `record_event` | Receive |
| `plan_recovery` with admission | Admit |
| `plan_recovery` with `repair_future_cursor` | Repair |
| `plan_recovery` preview (rolled back) | Preview (not gated) |
| `reserve_refresh`, `reserve_source`, `claim_work`, `ingest`, `import_chunk`, `import_source_artifact`, `finish_work`, `finish_refresh` storing observations | Acquire |
| `release_source`, `fail_work`, `record_connection_failure`, `clear_connection_hold`, `finish_refresh` without observations | Settle |
| `prune_notifications`, and the receipt-side prune at capacity | Prune |

A write that does not name an operation is a programming error and raises, so a
new write cannot bypass the gate silently. Evidence is read once per transaction,
not per SQL statement.

**A decision at every dispatch.** A reservation or claim that committed says the
clock was trustworthy *then*. Immediately before a provider callback is invoked,
the loop and the transport adapter each decide again with a fresh assessment
(`check_dispatch`: the kernel probe, the step check and the recorded-history
evidence). A refusal raises `DispatchRefused` strictly before any transport work:
no request is made, no counter that means "a request was made" is incremented, and
the reservation and gate stay held until they expire. This holds when the clock
steps *after* the reservation, after a spacing wait, between two requests of one
cycle, and inside the transport of a single request (EDR, WOW and the MQTT
connection). A decision is never reused across two dispatches.

**A recheck at commit.** The archive repeats the check after a write's own
statements ran and before the transaction commits (`verify`). It reuses the
evidence the transaction began with, plus a fresh kernel probe and step check, and
it does not re-read the archive, so the transaction's own uncommitted stamps are not
mistaken for contradicting history. A refusal rolls everything back. This closes
the window in which a step landed between the first check and the commit.

**Settlement is owned by the invocation.** A hold, failure streak or release must
be recorded after a step, so SETTLE is allowed without a trusted clock, but only
for something this invocation created. When a write commits, the archive grants the
guard an in-memory ownership token (a gate stamp, a connection hold or a source
hold). A settling write must present the matching token; row fencing
(`attempted_at`, `claimed_at`) still applies on top. Another process's reservation,
a record that existed before this invocation, or a stale claim therefore cannot be
settled, released or failed under an untrusted clock. Tokens live in memory only;
nothing about them is stored, and the archive schema stays at version 1.

**Not atomic with the network.** A request cannot be undone. The final check
before a dispatch narrows, but cannot remove, the window between the check and the
bytes leaving the host, and a refusal at the commit that stores a response happens
after the request was made. That is why those requests stay counted (see below)
and why the response is reported rather than silently dropped.

```mermaid
sequenceDiagram
    participant C as Command
    participant G as TimeGuard
    participant A as Archive write transaction
    participant P as Provider
    C->>G: assess at startup (anchor, kernel, archive)
    C->>A: reserve or claim (Acquire)
    A->>A: BEGIN IMMEDIATE, read evidence
    A->>G: authorize(Acquire, evidence)
    G-->>A: allowed or ClockRefused
    A-->>C: reserved (committed)
    C->>P: one request
    C->>A: store response (Acquire) or record failure (Settle)
    A->>G: authorize again with fresh evidence
    Note over G,A: A step or contradiction appearing here refuses Acquire, never Settle
```

## 10. Anomalies during a run

Phases that have not started do not start. Work in flight is handled by what it
has already consumed:

| Boundary | Behavior |
| --- | --- |
| Before reception, admission, a reservation or a claim | Refused. Nothing is reserved, claimed or changed. |
| Before an event is stored | The write is refused. The delivery is not acknowledged (no PUBACK) and the broker redelivers it in a later session. |
| After the spacing or retry wait, before the next request | The reservation refuses. The cycle ends with `clock-untrusted`. |
| After a reservation committed, immediately before the provider callback | Refused (`dispatch-refused`). **No request was made**: it is reported as `Reserved but not dispatched`, the reservation and the provider gate stay held until they expire and no failure is invented. |
| After a request was made, storing its response | Refused. **No observation and no availability stamp is written**; the response is reported as unrecorded and the reservation stays until it expires, so the work becomes eligible again. Its request still counts against the budget. |
| After a request was made, recording its failure, rate limit or hold | Allowed (settle), with anchored time, so a hold or failure streak is never lost. |
| Retention after the loop, not permitted (an attested or unverified clock) | Skipped by policy, nothing deleted, status unchanged. This is not an error. |
| Retention after the loop, permitted, then the clock stops being trustworthy before its transaction commits | The transaction rolls back and nothing is deleted. The acquisition that already committed stays stored and counted. The command reports the refusal (`prune refused during the run`, work committed earlier remains durable) and exits with status 3. No further cycle starts. |

Holds, leases and claims are not released or expired because the clock changed.
Reservation accounting, request-budget consumption and failure accounting stay
consistent: the anchored time used for them never moves.

**Request accounting.** The report says what happened to each reservation, in
stages that never overlap:

| Scenario | Dispatched logical requests | Unrecorded responses |
| --- | ---: | ---: |
| Refusal before reservation | 0 | 0 |
| Reservation committed, dispatch refused | 0 (`Reserved but not dispatched 1`) | 0 |
| Successful acquisition and storage | 1 | 0 |
| Response received, storage refused | 1 | 1 |
| Error response (HTTP 4xx or 5xx) received, its failure or hold not stored | 1 | 1 |
| Timeout, reset or refused connection, no response | 1 | 0 |
| Timeout followed by a retry the clock refuses | 1 | 0 |
| Response received by an earlier attempt, then a retry the clock refuses | 1 | 1 |

**Definitions.** A *transport attempt* is a request or connection that passed the
dispatch check; a *dispatched logical request* is an acquisition whose provider
callback was invoked. A request counts from the moment its callback was invoked and
is never un-counted, whatever became of its response, because a request cannot be
recalled and the budget is conservative. A request is un-counted in exactly one
case: the dispatch was refused before any transport attempt started. An
*unrecorded response* is narrower: a provider response of any HTTP status arrived
(the transports note it when it does) and the clock stopped being trustworthy before
its result, or the hold that an error response implies, could be stored. A timeout
or a reset delivers no response, and a retry refused after it leaves nothing
unrecorded. Inside a transport the request count is conservative: an attempt
counts when its check passed, even if the connection then failed, so a total can
overstate but never understate what was asked of a provider.

## 11. Exit statuses and messages

A refusal because of the clock always exits with status **3**, on every path.

| Situation | Message and effect |
| --- | --- |
| Refused at startup | `Time integrity: <operation> refused. Clock <state> (<reasons>). Nothing was changed.` Before any write or provider contact. |
| Refused at a boundary mid-run | `... refused during the run at <boundary>. ... Work committed earlier in this run remains durable. The refused transaction made no change.` Never says that nothing was changed. |
| Stopped before the next request | `Stopped: the clock stopped being trustworthy ... No further request was started.` and, where a response arrived but could not be stored, `Unrecorded responses N`. The provider request count includes those requests. |
| Scope held ahead of the clock (admission) | `HELD ...` and status 3 |
| Interrupted by the user | Status 130, with the existing interruption text |

`time-status` always exits 0 and is read-only.

## 12. Durable evidence

The high-water mark is the latest time the application itself recorded:

| Table and column | Read |
| --- | --- |
| `recovery_scopes.scanned_at`, `refresh_sources.attempted_at`, `refresh_scopes.attempted_at` and `response_at` | each write |
| `notification_sessions` created, connected, subscribed and failed times | each write |
| `notification_events.received_at` and `last_delivery_at` (all rows; covers late redelivery of an older event) | each write |
| `notification_work` created, pending-since, claimed and finished times | each write |
| `historical_imports.imported_at`, `station_retrievals.retrieved_at` (one index probe per station) | each write |
| `observation_retrievals.available_at` (stored availability, scan of the covering primary key) | startup and `time-status` only |

Deadline columns (holds, leases, due and retry times) are excluded because they
legitimately lie in the future. The provider time is the latest observation time
among all event and work rows. `time-status` names the column that supplied the
high-water mark, so the scope of a problem can be inspected.

Nothing samples the latest rows: events and work are bounded by the admission
limit and by retention, and those tables are read completely.

**Cost.** Measured offline on the Windows development machine with a synthetic
archive of 100,000 observations, 12,000 events (the admission limit) and a 55 MB
file, medians over 300 events:

| Measure | Reviewed baseline (`5121001`) | This implementation |
| --- | --- | --- |
| `record_event` without a guard | 13.6 ms | 13.1 to 14.0 ms (two runs) |
| `record_event` under a guard | not applicable | 32.0 ms (p95 47 ms) |
| Evidence read per write at the 12,000-event limit | not applicable | 15.8 to 17.1 ms, of which about 7.2 ms events and 3.9 ms work |
| Evidence read at startup including stored availability stamps | not applicable | 36 to 42 ms |
| `plan_recovery` preview | 16 to 26 ms (noisy) | 15.5 to 17.7 ms |

**Cost of the dispatch decision, the commit-time recheck and ownership (Task
023D.4).** `scripts/benchmark_time_integrity.py` runs each scenario once without a
guard and once under an active guard on a synthetic archive of 1, 7 and 8 processed
days (294 to 1,302 events, 1 to 6 MB), with fake clocks and a fixed synchronization
probe. Medians of 25 repeats on the Windows development machine, the pre-change
commit `26a924d` against this implementation, on the same workload:

| Scenario (guarded) | 1 day | 7 days | 8 days |
| --- | --- | --- | --- |
| Idle planning | 3.1 → 3.1 ms | 11.2 → 12.0 ms | 12.2 → 11.0 ms |
| Recovery admission | 12.8 → 15.7 ms | 23.5 → 23.4 ms | 24.6 → 23.8 ms |
| Event receipt | 13.7 → 13.0 ms | 17.8 → 17.3 ms | 16.9 → 20.1 ms |
| Receipt, reservation and settlement (stored) | 43.7 → 49.5 ms | 57.5 → 61.2 ms | 60.3 → 58.8 ms |
| Receipt, reservation and settlement (failure) | 48.9 → 45.5 ms | 56.5 → 60.8 ms | 59.2 → 63.1 ms |
| Evidence read, shallow / deep | 1.9 / 3.7 → 1.8 / 2.1 ms | 7.6 / 5.4 → 5.9 / 6.1 ms | 5.1 / 7.9 → 7.5 / 7.9 ms |

The differences are within the run-to-run variance of a few milliseconds
(several unguarded-versus-guarded differences are even negative). The sequences
that settle a request are about 2 to 6 ms slower at 7 to 8 days, where the commit
recheck and the ownership token add one more kernel probe and step check to each
write; they do not grow with the archive size beyond the baseline's own growth. An
earlier run with 7 repeats suggested a larger settlement cost. It was noise, and
the 25-repeat comparison above replaces it. These are desktop figures, not
Raspberry Pi measurements (issue #50).

The guarded write costs about 18 ms more at the admission limit, because schema v1
has no index on `notification_events.received_at` or the work time columns, so
their maxima need a scan of at most 12,000 rows. At a few hundred events the cost
is a small fraction of a millisecond. A collection session stores at most 100
events, so the added time at the worst case is about 1.8 s per session. An index
on those columns would remove it; that is a schema change, which this work does
not make.

**What cannot be established.**

- Retention deletes events and work. After that, their stamps are no evidence, so
  a poisoned stamp that retention already deleted is no longer visible.
- A stored availability stamp (`observation_retrievals.available_at`) is checked at
  startup but not at every write, because no index leads with it.
- Receipt-side and housekeeping pruning is skipped unless the clock is trusted,
  which limits how much evidence a wrong clock can delete.

## 13. Retention

Only a trusted clock may delete history. This applies to housekeeping after a
cycle and to the prune that frees room when the event admission limit is reached.
Without a trusted clock the second becomes **backpressure**: the delivery is
deferred, not acknowledged and nothing is deleted, with the existing
"admission limit is reached" diagnostic. Process pending work, restore a trusted
clock or raise the limit deliberately. `process-knmi` prints `Retention skipped`
instead of a pruned count.

## 14. Poisoned scan cursors

A recovery scan cursor that ran ahead of the clock (for example from a run on a
fast clock before this protection) claims that ticks were examined which never
were. Correcting the clock does not repair that claim, and a synchronized clock
does not make the cursor trustworthy.

- A cursor more than 10 minutes ahead of the clock is *held*. Admission for
  that scope admits nothing and changes nothing, in every state, including a
  trusted one. `recover-knmi` prints `HELD ...` and exits with status 3 when
  `--admit` was requested. Other scopes continue. `time-status` lists the held
  scopes and whether an unresolved range is recorded.
- Archived measurements stay readable, so the observations that exist can be
  inspected independently with `query`.
- The explicit repair moves only the scan pointer:

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database observations.local.sqlite3 recover-knmi --station 0-20000-0-06249 --parameters ta --admit --repair-future-cursor
```

The repair moves the cursor back to the start of the scope's claimed coverage.
Observations, provenance, recorded unresolved ranges and existing work are kept.
The ordinary scan then examines the ticks again within the usual limits
(recovery horizon, scan window, admission limits), admitting work for ticks that
have no archived measurement. Whatever lies older than the recovery horizon is
recorded as an unresolved range, never as coverage; recover it with a managed
historical import, and clear the marker only afterwards with `--clear-unresolved`
in a separate run. Nothing is deleted, rewound automatically or overwritten, and
coverage is never declared complete.

The repair rewinds to the start of the scope's coverage, not to the last
trustworthy position. A scope that was scanned correctly for longer than the
recovery horizon before it was poisoned therefore gets a conservatively large
unresolved range. That is safe, since nothing is claimed as covered and the
range is imported or cleared deliberately, but it can be larger than necessary.

The repair needs positive evidence: a trusted clock, or a synchronized clock that
only recorded history contradicts. Attestation is not accepted. It is refused
with a step, a provider contradiction or an implausible date.

**Recovery work admitted ahead of the clock.** A fast clock also let recovery
admit placeholder work whose creation, waiting and due times lie ahead of the real
clock. Those are local planning stamps, not provider claims, yet they hold recorded
history in the future. The repair therefore also caps those three times at the
corrected clock (`restamped` in its report). It touches only a row that is still
`pending`, was never claimed or attempted, has motivation `recovery` or
`reconciliation` and is linked to no provider event. Its tick identity (`valid_at`),
generation and motivation are unchanged, so deduplication and revisit rules do not
change and a tick that is not yet due still waits for it. Observations, provider
events, event-linked work, claimed or attempted work and all provenance stay
exactly as they were. Provider times are evidence and are never backdated,
rewritten or deleted. The classification is:

| Evidence | Kind | Effect on the clock |
| --- | --- | --- |
| `valid_at` of every `notification_events` row, and of `notification_work` whose motivation is `publication` or `correction` or that is linked to a provider event | provider evidence | a time ahead of the clock is a provider contradiction: the clock is anomalous and the repair is refused |
| Creation, waiting, claim and finish stamps of any `notification_work`, receipt and delivery stamps, scan and attempt stamps | recorded history (the application's own stamps) | a stamp ahead of the clock is `behind-recorded-history`; durable writes are refused, but the repair is still permitted on a synchronized clock |
| `valid_at` of recovery or reconciliation work with no event link | neither: a local tick identity | ignored as evidence; the row keeps its identity |
| `recovery_scopes.scan_cursor` | the local planner | held when ahead; moved back by the repair |

Recovery work that nobody attempted is therefore never a provider claim, which is
what lets the repair cap its local stamps. Claimed or attempted recovery work keeps
its stamps (they record something that happened), so such a stamp ahead of the
clock still counts as recorded history and keeps durable writes refused until
time passes it, as described in the next section.

**Operating a poisoned archive.** Preserve the poisoned file read-only (copy it
aside, and do not edit it with SQLite tooling). Restore synchronization, confirm
with `time-status` that the clock is trusted, then run the repair above against a
copy or the original after a backup. Where evidence cannot be classified, or
the unresolved range is large, start a separately initialized archive (`init` at a
new path) and bring the older history in with a managed `import-knmi` rather than
by editing rows. The application never deletes, backdates or rewrites provider
evidence for you.

```mermaid
flowchart TD
    A[time-status or recover-knmi shows HELD] --> B{Is the clock now trusted by the OS?}
    B -- no --> C[Restore synchronization, then rerun time-status]
    B -- yes --> D[Inspect archived data with query]
    D --> E["recover-knmi --admit --repair-future-cursor"]
    E --> F[Ordinary recovery re-examines ticks within the horizon]
    F --> G{Older range marked unresolved?}
    G -- yes --> H["import-knmi, then recover-knmi --admit --clear-unresolved"]
    G -- no --> I[Continue normally]
    H --> I
```

## 15. History stamped ahead of the clock

If a fast clock also stamped other tables (scan times, events, attempts), every
later run on the corrected clock is anomalous (`behind-recorded-history`) until
time passes the latest stamp, which can be as long as the original jump. This is
deliberate: those stamps cannot be told from a correct record. During that period
nothing durable is written except the scan-pointer repair above, but everything
can be inspected:

- `time-status` names the table and column holding the latest stamp;
- `query`, `stats`, `event-status` and previews work;
- `--trust-clock` does not help, by design;
- the options are to wait, or for the maintainer to correct the offending stamps
  deliberately with SQLite tooling after taking a backup. The application does not
  do that.

## 16. Where trust is enforced

Enforced: every command of `python -m habiwise.observation_archive_cli`, the only
entry point that opens an archive. It assesses the clock before the command starts
and makes the guard active; the archive enforces it on each durable write. This
covers `collect-knmi`, `receive-knmi`, `recover-knmi`, `process-knmi`,
`refresh-knmi`, `ingest-*`, `import-*` and the status commands.

Not enforced:

- **Library use.** Code that calls `ObservationArchive` without an active guard is
  not protected, and `time_integrity.now()` falls back to the wall clock. The
  protection is not library-wide.
- **Other entry points** (`knmi_notification_cli`, `weather_observations_cli`,
  `weather_stations_cli`, `wow_cli`) do not write an archive.
- **Clock reads outside the archive path**: Open-Meteo forecast retrieval time,
  PDOK validation time, the solar and station-discovery tools, waste collection
  dates and the WOW month bound check. A wrong clock affects what those show,
  not archived data ([#71](https://github.com/GigaaG/habiwise/issues/71)).

The active guard is held in a `ContextVar`: a thread, task or nested command has
its own, and restores the enclosing one on exit. A new thread does **not** inherit
it. Nothing under `src/` writes the archive from a worker thread. Code that adds
one must run the work in `contextvars.copy_context().run(...)` or capture
`time_integrity.bound_now()`; otherwise that thread runs unguarded.

## 17. Platforms, validation and limits

**Platforms.** On 64-bit Linux the kernel state gives positive evidence in both
directions. The probe is a read-only `adjtimex` call (`modes = 0`) over a ctypes
mirror of `struct timex`. The layout is pinned by a platform-independent test
(208 bytes, 8-byte alignment; `maxerror` at 24, `status` at 40, `time` at 72, `tai`
at 160) and a Linux-only test performs the real read-only call, skipped on other
systems. A read-only check by the maintainer on x86-64 Linux reported size 208,
alignment 8, `adjtimex` returning 0 with `modes` 0 and `status` 0. That is evidence
for the layout and the call on x86-64 only. It is **not** an ARM64 or Raspberry Pi
result and not an end-to-end integration test; native validation stays with
[#50](https://github.com/GigaaG/habiwise/issues/50). Windows, macOS and
32-bit Linux report `unknown`: durable commands need `--trust-clock`, and nothing
prunes automatically. Operate with attestation, or prune by a deliberate process,
on those hosts.

**Validation.** The matrix, anchor immutability, the context, evidence cases,
boundary refusals, in-flight handling, exit statuses, retention, scan-cursor
holds and repair, concurrency and the production guard factory are covered by
offline tests: `tests/test_time_integrity.py`,
`tests/test_time_integrity_transactions.py`,
`tests/test_time_integrity_dispatch.py` (the decision at every dispatch and request
accounting by stage), `tests/test_time_integrity_ownership.py` (invocation-owned
settlement and the commit-time recheck), `tests/test_time_integrity_poisoned_recovery.py`
(the poisoned archive and its repair),
`tests/test_time_integrity_commands.py` (including a second process that changes
the archive after this invocation started, and a step inside the first fetch of
`refresh-knmi` and `import-knmi`) and a PUBACK case in
`tests/test_knmi_notifications.py`. The suite passes on the Windows development
machine. That establishes the logic, not Raspberry Pi reliability.

**Known limits.**

- A forward jump on a host without synchronization evidence is refused rather
  than detected by size: every unproven clock is `unverified`.
- A kernel that reports synchronization after a wrong manual setting will be
  trusted until the kernel itself marks the clock unsynchronized.
- Sub-tolerance (under two minutes) steps and gradual drift are not detected.
- Stored availability stamps are checked at startup, not at every write. Every
  writer of `available_at` also writes an indexed stamp at least as late, which a
  test enforces, so the per-write evidence still detects the same history.
- A provider request cannot be recalled: a check immediately before dispatch and a
  recheck at commit narrow the window around a request but cannot make a request
  atomic with a database transaction.
- Evidence that retention deleted cannot be recovered.
- No external time service is contacted, so the accuracy of a synchronized clock
  is the operating system's.

## 18. Guidance for future integrations

- Obtain every durable timestamp from `time_integrity.now()`, never from
  `datetime.now()`. Pure planning functions keep taking an injected `now`.
- Every new archive write names its `Operation`; a missing name raises. Add an
  operation to the enum and the matrix only when it writes time-dependent state.
- Gate a new command in `_time_cli.operations`, so the refusal happens before any
  write or provider contact.
- Provider adapters should check that an observation's time is not ahead of the
  anchored time by more than the provider's known latency before storing it
  ([#71](https://github.com/GigaaG/habiwise/issues/71)).
- Keep deadlines out of the high-water mark.

Related guides: [Observation archive](observation-archive.md) ·
[Weather data collection](weather-data-collection.md) ·
[Gap recovery](weather-data-recovery.md) · [Validation status](validation-status.md) ·
[Architecture](architecture.md).
