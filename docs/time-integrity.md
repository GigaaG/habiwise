# Time integrity

Habiwise stamps durable state with the time it observes: when an event was
received, when a response became available, how far recovery has scanned and when
work may be retried. A wrong system clock can therefore damage more than one
request. This guide explains how the application decides whether to trust the
clock, what it does when it cannot, and what it cannot detect.

The design is implemented in `src/habiwise/time_integrity.py` and the command
boundary in `src/habiwise/_time_cli.py`. The work is tracked in
[#66](https://github.com/GigaaG/habiwise/issues/66). Evidence for it comes from
offline tests with injected clocks. No physical Raspberry Pi, real-time-clock
failure or operating-system time change has been exercised
([#50](https://github.com/GigaaG/habiwise/issues/50)).

Contents: [1 Purpose](#1-purpose-and-scope) · [2 Time-dependent state](#2-what-depends-on-time) ·
[3 Failure scenarios](#3-failure-scenarios) · [4 Anchored time](#4-anchored-time) ·
[5 Clock trust](#5-clock-trust) · [6 Evidence](#6-evidence) ·
[7 Behavior matrix](#7-what-each-state-permits) · [8 Steps during a run](#8-clock-steps-during-a-run) ·
[9 Recovery](#9-recovering-from-an-anomalous-clock) ·
[10 Acquisition and recovery](#10-interaction-with-acquisition-and-recovery) ·
[11 Persisted deadlines](#11-persisted-deadlines) · [12 Platforms and limits](#12-platforms-validation-and-limits) ·
[13 Future integrations](#13-guidance-for-future-integrations)

## 1. Purpose and scope

The goal is narrow: before a command writes durable state that depends on the
current time, it checks whether the clock is plausible, and it refuses the
operations that would be hardest to undo when it is not. Reading and previewing
always work, so a poisoned clock can always be inspected.

In scope:

- one anchored clock per command, so a wall-clock step during a run cannot reach
  a stored timestamp;
- a classification of the clock as trusted, unverified or anomalous;
- a fixed matrix of operations that each class permits;
- a read-only `time-status` command and a per-run `--trust-clock` override.

Out of scope: setting or correcting the system clock, contacting a time service,
running subprocesses, repairing or rewriting archives, and any schema change. The
archive schema stays at version 1.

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
| Forward jump of more than a week | Recovery sees a long silent period and scans a far larger window than the archive can hold. |
| Forward jump while scan progress was recorded | The cursor moves ahead of reality. Later, correct times look already scanned. |
| Step during a run | One command writes stamps from two different timelines. |
| Clock behind data the provider has already published | The application stamps observations as available before they were valid. |

## 4. Anchored time

Each command creates one `TimeGuard`. It reads the wall clock once and then
advances it with the monotonic clock:

```text
now = wall clock at the first reading + monotonic time elapsed since then
```

All durable stamps in the command come from `time_integrity.now()`. A step of the
wall clock during the run is therefore invisible to stored data. The guard
compares the wall clock with the anchored time whenever it is asked; a difference
of more than two minutes is a step ([section 8](#8-clock-steps-during-a-run)).

Anchored time can differ from the wall clock after the host suspends, because the
monotonic clock may not advance during suspension. Commands are short and
bounded, so this affects at most the run in which the suspension happens, and it
is judged as a step.

## 5. Clock trust

The guard classifies the clock once, before the first durable write.

```mermaid
stateDiagram-v2
    [*] --> Assessing: command starts
    Assessing --> Trusted: OS reports synchronized and no anomaly
    Assessing --> Unverified: no anomaly but no positive evidence
    Assessing --> Anomalous: anomaly found
    Unverified --> Trusted: OS reports synchronized later
    Unverified --> Unverified: --trust-clock accepts an overridable anomaly
    Anomalous --> Unverified: --trust-clock accepts an overridable anomaly
    Anomalous --> Trusted: OS reports synchronized, history anomalies only
    Trusted --> Anomalous: wall clock steps during the run
    Unverified --> Anomalous: wall clock steps during the run
    Anomalous --> Trusted: stable 5 min and synchronized again
    Trusted --> [*]: command ends
    Unverified --> [*]: command ends
    Anomalous --> [*]: command ends
```

| State | Meaning |
| --- | --- |
| `trusted` | The operating system positively reports a synchronized clock and nothing in the archive contradicts it. |
| `unverified` | Nothing contradicts the clock, but nothing vouches for it either, or an operator accepted it for this run. |
| `anomalous` | The clock contradicts evidence, or moved during the run. |

Anomalies:

| Reason | Condition | Override |
| --- | --- | --- |
| `implausibly-old` | Before 2026-12-01, earlier than the software can have existed | Never |
| `behind-provider-data` | More than two minutes before an observation time a provider published | Never |
| `behind-recorded-history` | More than two minutes before a time the application recorded | `--trust-clock` |
| `future-progress-recorded` | A recovery scan cursor is more than one step beyond the clock | `--trust-clock` |
| `unverified-forward-step` | More than 7 days after the last recorded time, with no synchronization evidence | `--trust-clock` |
| `clock-stepped` | The wall clock moved during this run | Never |

Positive synchronization evidence is the exception that matters. When the
operating system reports a synchronized clock, `behind-recorded-history`,
`future-progress-recorded` and `unverified-forward-step` no longer block. Scan
progress ahead of the clock is then reported as a warning
(`future-progress-warning`) only. Provider data ahead of the clock and an
implausibly old clock still block, because synchronization evidence cannot
explain them.

## 6. Evidence

All evidence is read-only and comes from three places. No evidence needs a
network request.

**The archive.** Times the application recorded itself: scan times, attempt and
response times, session connection, subscription and failure times, and the
receipt and last-delivery times of the latest 200 events. The latest of these is
the *high-water mark*. Deadline columns (holds, leases, due times, retry times)
are deliberately excluded because they legitimately lie in the future.
The latest `valid_at` among the same 200 events is the *provider time*. A recovery
cursor more than one step beyond the clock is *future progress*.

**The operating system.** On Linux the guard checks for the marker
`/run/systemd/timesync/synchronized`, which `systemd-timesyncd` creates after a
successful exchange. The marker present means `synchronized`, its directory
present without the marker means `unsynchronized`, and anything else means
`unknown`. No subprocess runs. Other time services and other platforms leave no
marker the application reads, so Windows and macOS report `unknown`.

**The operator.** `--trust-clock` accepts the overridable anomalies for a single
run. It never persists, and never overrides an implausibly old clock, provider
data ahead of the clock or a step during the run.

Use `time-status` to see all of it:

```powershell
uv run --locked python -m habiwise.observation_archive_cli --database observations.local.sqlite3 time-status
```

`time-status` is read-only and never contacts a provider. It prints the clock
class and reasons, the synchronization evidence, the latest recorded and provider
times, whether scan progress is ahead of the clock, the current anchored time and
the behavior matrix.

## 7. What each state permits

| Operation | Trusted | Unverified, evidence unknown | Unverified, OS unsynchronized | Anomalous |
| --- | --- | --- | --- | --- |
| Read (status, queries) | allowed | allowed | allowed | allowed |
| Preview (rolled back) | allowed | allowed | allowed | allowed |
| Receive (live reception) | allowed | allowed | allowed | refused |
| Admit (recovery admission, cursors) | allowed | allowed | allowed | refused |
| Acquire (provider requests, availability stamps) | allowed | allowed | refused | refused |
| Prune (retention) | allowed | allowed | refused | refused |

The matrix printed by `time-status` is generated from the same policy that
enforces it. A host that gives no evidence (`unknown`) keeps its previous
permissions, so a platform without a probe is not locked out. The anomaly
checks still apply to it, including the seven-day forward-step check
([section 12](#12-platforms-validation-and-limits)). A host that
positively reports an unsynchronized clock may still receive and queue events,
which preserves what the broker delivers, but does not make requests or delete
history.

```mermaid
flowchart TD
    A[Command starts] --> B[Read evidence from archive and OS]
    B --> C{Clock before 2026-12-01 or behind provider data?}
    C -- yes --> X[Anomalous, no override]
    C -- no --> D{OS reports synchronized?}
    D -- yes --> T[Trusted]
    D -- no --> E{Behind history, future progress or forward step over 7 days?}
    E -- no --> U[Unverified]
    E -- yes --> F{"--trust-clock given?"}
    F -- yes --> U
    F -- no --> X
    T --> G[Run with anchored time]
    U --> H{Operation allowed in this state?}
    H -- yes --> G
    H -- no --> R["Refuse: exit status 3, nothing changed"]
    X --> I{Read or preview?}
    I -- yes --> G
    I -- no --> R
```

A refused command prints one line and exits with status 3:

```text
Time integrity: acquire refused. Clock anomalous (the clock is earlier than times already in the archive). Nothing was changed. See docs/time-integrity.md.
```

A command that runs while the clock is not trusted prints a one-line warning on
standard error first. Refusal happens before any archive write and before any
provider or broker contact.

## 8. Clock steps during a run

The guard compares the wall clock with anchored time each time a command asks
whether a new phase may start. A difference of more than two minutes latches the
step: the state becomes anomalous with reason `clock-stepped`, and no new
reception, admission, acquisition or pruning phase starts. Work already in
flight finishes with its anchored stamps, so nothing is written on a mixed
timeline. A collection session that is stopped this way ends with the stop reason
`clock-untrusted`.

After a step the guard no longer compares against the anchor, because that would
keep reporting the same step forever. It observes the wall clock incrementally. It
adopts the wall clock again only after the clock has stayed consistent for five
minutes **and** the operating system positively reports a synchronized clock.
Another step restarts the five-minute window. Stamps written earlier in the run
keep their anchored values.

A clock that is synchronized after the command started (delayed synchronization)
is adopted without waiting, because no step occurred.

Gradual drift below two minutes is not a step and is not detected.

## 9. Recovering from an anomalous clock

The application never repairs an archive destructively. Recovery from a clock
anomaly is deliberate and uses ordinary commands.

```mermaid
flowchart TD
    A[time-status shows anomalous] --> B{Which reason?}
    B -- implausibly-old or behind-provider-data --> C[Fix the system clock. Rerun time-status.]
    B -- behind-recorded-history --> D[Wait for time to pass the marker, or fix the clock]
    B -- future-progress-recorded --> E{Is the system clock now correct?}
    B -- unverified-forward-step --> F{Was the host really off for this long?}
    E -- yes --> G["--trust-clock per run, or restore synchronization evidence"]
    E -- no --> C
    F -- yes --> G
    F -- no --> C
    G --> H{Recovery range falsely marked unresolved?}
    H -- yes --> I["import-knmi, then recover-knmi --admit --clear-unresolved"]
    H -- no --> J[Continue normally]
    C --> K[time-status trusted or unverified]
    D --> K
    K --> J
```

What is deliberately left alone:

- Work for ticks in the future stays pending. It is acquired only once its time
  arrives, because a provider cannot serve it earlier.
- Records written under an unverified clock keep their stamps. Rewriting history
  to match a later correction would hide that something went wrong.
- A recovery cursor that moved ahead of the clock is not rewound
  automatically. If a range was marked unresolved because of it, fetch the data
  with `import-knmi` and clear the marker with
  `recover-knmi --admit --clear-unresolved`
  ([gap recovery guide](weather-data-recovery.md)).

Explicit rewind tooling is possible later, but nothing needs it yet.

## 10. Interaction with acquisition and recovery

Time integrity gates *when* a phase may start. It does not change how recovery
plans work, how requests are spaced or what the source gate protects.
`plan_recovery(now)` remains a pure function of an injected time.

```mermaid
sequenceDiagram
    participant C as collect-knmi
    participant G as TimeGuard
    participant R as Reception
    participant P as Recovery planning
    participant A as Acquisition
    C->>G: assess clock
    G-->>C: state and matrix
    C->>G: receive allowed?
    C->>R: receive events (anchored stamps)
    R->>G: proceed before each reconnect
    C->>G: admit allowed?
    C->>P: plan and admit recovery work
    C->>G: acquire allowed?
    C->>A: request within budget
    A->>G: proceed and may_prune before each request
    Note over G,A: A step during the run stops the next phase. In-flight work finishes with anchored stamps.
```

- `collect-knmi` assesses before any phase. A refusal for any phase it would run
  stops it before reception, so a command never starts what it cannot finish.
- `receive-knmi --live` is a receive. `recover-knmi --admit` is an admission.
  `process-knmi`, `refresh-knmi` and the imports are acquisitions when they
  execute. Their previews are previews.
- If the clock steps during reception, recovery admission is skipped and the
  command exits with status 3.
- The group confirmation added alongside, `process-knmi --expect-group`, is
  independent: it confirms *which* work is requested, while time integrity
  decides *whether* acquisition may start. Both must hold.

## 11. Persisted deadlines

Several stored columns are future times: `refresh_sources.next_attempt` and
`reserved_until`, `refresh_scopes.next_attempt`, `notification_sessions.hold_until`
and `notification_work.due_at`.

| Clock error when written | Consequence | Mitigation |
| --- | --- | --- |
| Too early | The deadline is early, so the request may be made sooner than the provider's rate limit allows. | The anomaly is refused before acquisition. The shared gate also limits request rates independently. |
| Too late | The deadline is far in the future and work waits. | The same wait would apply to an honest clock far ahead. `time-status` shows it, and `--trust-clock` after the clock is fixed lets the work be reclaimed once the real time arrives. |

These columns are excluded from the high-water mark. A hold is a promise about
the future, not a record that the clock reached that time, so it cannot show the
clock moved. Leases are short (about two minutes) and expire on their own.

## 12. Platforms, validation and limits

**Platforms.** Linux with `systemd-timesyncd` gives positive evidence in both
directions. Hosts that use another time service (chrony, ntpd), Windows and
macOS give `unknown` and behave as they did before this feature, apart from the
anomaly checks that need no evidence. A probe for another service can be added
behind the same `SyncEvidence` interface without changing the policy
([#70](https://github.com/GigaaG/habiwise/issues/70)).

**Validation.** The matrix, every anomaly, mid-run steps, revalidation, the
command refusals, the prune and acquire gates and the interaction with recovery
are covered by offline tests with injected clocks:
`tests/test_time_integrity.py` and `tests/test_time_integrity_commands.py`. The
whole suite passes on the Windows development machine. That run establishes the
logic, not Raspberry Pi reliability: no real-time clock failure, resume from
suspend or time-daemon behavior has been exercised on a device
([#50](https://github.com/GigaaG/habiwise/issues/50)).

**Overhead.** A synthetic measurement on a 1,008-event archive (4,032 work rows)
on the Windows development machine gave a median of about 1.2 ms to read time
evidence and about 1.1 ms to construct and assess a guard. Fingerprinting all 56
groups of that archive took about 12 ms in total. These are desktop figures
that do not carry over to a Raspberry Pi.

**Known limits.**

- A forward jump of up to 7 days between two runs, on a host without
  synchronization evidence, cannot be told apart from a quiet period.
- On hosts that report `unknown`, a genuine absence of more than 7 days is
  indistinguishable from a forward step and needs `--trust-clock` once.
- A forward jump before an unverified run leaves records with availability
  stamps nobody can vouch for. Retention can then prune earlier than intended,
  by up to the size of the jump, until synchronization evidence exists.
- Sub-tolerance (under two minutes) steps are not detected.
- Only the latest 200 events and the small status tables are examined, so an
  old inconsistency outside that window cannot be found.
- Code that does not write the archive still reads the wall clock directly: the
  Open-Meteo forecast retrieval time, PDOK validation time, the solar and
  station-discovery command-line tools, waste collection dates and the month
  bound check for historical WOW files. A wrong clock affects what those show,
  not stored archive data ([#71](https://github.com/GigaaG/habiwise/issues/71)).
- No external time service is contacted, so the accuracy of a synchronized clock
  is the operating system's.

## 13. Guidance for future integrations

- Obtain every durable timestamp from `time_integrity.now()`, never from
  `datetime.now()`. Pure planning functions should keep taking an injected `now`.
- Add a new operation to the `Operation` enum and to the matrix only when it
  writes time-dependent state; reading and previewing always stay allowed.
- Gate a new command in `_time_cli.operations`, so the refusal happens before any
  write or provider contact.
- New provider adapters should check that an observation's time is not ahead of
  the anchored time by more than the provider's known latency before storing it.
  The current KNMI path does not yet compare receipt lag against valid time
  ([#71](https://github.com/GigaaG/habiwise/issues/71)).
- Time-dependent adapters outside the archive, such as the WOW client, already
  read time through the guard, but have no separate hardening.
- Keep deadlines out of the high-water mark.

Related guides: [Observation archive](observation-archive.md) ·
[Weather data collection](weather-data-collection.md) ·
[Gap recovery](weather-data-recovery.md) · [Architecture](architecture.md).
