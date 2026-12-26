# Validation status

This guide records what has and has not been validated for the weather features,
and how offline validation is kept offline. The README links here instead of
repeating it.

## Live validation by the maintainer

| Capability | Status |
| --- | --- |
| Station catalogue, nine Berkhout parameters, WOW snapshot (1,282 stations) | Verified live by the maintainer on Windows, 2026-12-14 |
| Combined KNMI EDR and WOW station discovery | Verified live on Windows at the pre-hardening baseline |
| KNMI notification sample | Both event types received on Windows; filename validity matched the source file and EDR |
| Local archive (KNMI and WOW), historical KNMI import, bounded refresh | Verified live on Windows; the original archive on 2026-12-14 |
| KNMI event collection and gap recovery | Verified live on Windows with one station: two broker sessions, two genuine events, three EDR requests |

## Offline tests only

| Capability | Status |
| --- | --- |
| Reconnect backoff and session-loss reconciliation in `collect-knmi` | Offline tests only |
| Time integrity: fail-closed clock trust, transactional enforcement, scan-cursor holds ([guide](time-integrity.md)) | Offline tests with injected clocks and kernel readings, including a decision at every dispatch and a commit-time recheck. Awaiting independent targeted review. The Linux probe layout is tested and read-only checked on x86-64 only, not on ARM64 or a Raspberry Pi (#50) |
| Zonneplan energy integration: login with OTP, token refresh and rotation, selection, normalization, fair-use caching and the CLI ([guide](integrations/zonneplan.md)) | Offline tests with simulated responses modelled on public community fixtures. The maintainer reported a successful Windows smoke test of login, acquisition, cache and fair-use behaviour on 2026-12-17. Usage conditions and remaining live validation are tracked in [#77](https://github.com/GigaaG/habiwise/issues/77) |
| Optional credential file (`.local.env`): loading, KNMI compatibility, atomic private updates ([guide](configuration.md#local-credentials)) | Offline tests on Linux; Windows runs in CI. Permissions are not verified on Windows |
| [News feeds (RSS)](integrations/news-rss.md): neutral model, RSS adapter, bounded refresh, Morning Studio news scene | Offline tests with fictional feeds (the photograph path with original fixture images); the structure of the NOS and NH Nieuws feeds was checked once on 2026-12-17 and parsed by the adapter from saved copies; screens verified with Playwright on fixture snapshots at 1920 × 1080. The maintainer's Windows smoke test with the real NOS and NH Nieuws feeds, including photographs, succeeded (2026-12-17). Not verified: reuse of introductions, photographs and logos beyond the headline terms (issue #87) |
| [Commute intelligence](commute.md): neutral model, HERE and NDW adapters, bounded on-demand command | Offline tests with fictional responses. The HERE request shape (durations, alternatives, later departures, Traffic corridor) was verified live in the 028B smoke test; the combined command and advisor passed the maintainer's live smoke test (028D). The full Morning Studio smoke test (weather, prices, HERE, NDW, advice) passed on the maintainer's machine; the final screen refinements (028F) are verified against offline fixture snapshots and controlled clocks; HERE transaction counting, the subscription allowance and display on third-party maps are not verified |
| Group confirmation, credential protection at exception and output boundaries, one message limit | Offline tests only. Awaiting independent review |
| [PDOK basemap](integrations/pdok-basemap.md): vector tile decoder, RD projection, shared map for Weer and Onderweg | Offline tests with synthetic tiles (decoding, alignment, caching, failure states); one bounded real fetch of 16 tiles (2026-12-18) decoded and checked against known city positions; screens checked at 1920 × 1080 with fixtures. Maintainer accepted the visual design of the shared map in Weer and Onderweg and the sea/land rendering on 2026-12-18. HERE-on-PDOK display follows the terms as read, not confirmed with HERE; HERE on a non-HERE map such as MapKit is open (issue #88). Not verified: a live Onderweg run on the new map by the maintainer is not recorded here |
| [KNMI rain radar](integrations/knmi-radar.md): nowcast model, HDF5 adapter, snapshot block, Weer scene | Offline tests with synthetic files; one real KNMI file (2026-12-17, one listing and one download with KNMI's anonymous key) parsed and projected correctly; screens checked at 1920 × 1080 with fixtures. Maintainer's live Windows smoke test (2026-12-18, registered Open Data API key, real KNMI radar) succeeded for **dry conditions**, and the Weer layout was accepted. **Not yet observed live:** rain over the household and the step-0 (radar analysis) semantics against a reference radar; those remain covered by fixtures only (issue #89) |
| [Solar-aware appliance timing](morning-studio.md#solar-aware-appliance-timing) (Task 031C) | Offline Python tests: planner (whole-programme cost, sun versus feed-in value, ties, connection limit and order, unplaced runs, missing data, DST), settings with origins and validation, advice fallbacks, postponement and snapshot wiring; fixture screenshots. **Not validated:** live Zonneplan prices and feed-in price, real appliance profiles, base load, cooking and fuse values, any live smoke test |
| [Solar production in Morning Studio](morning-studio.md#solar-production) (Task 031B) | Offline Python tests (snapshot block, past hours kept across rebuilds, no simulated input, backward compatibility) and Playwright fixture screenshots at 1920×1080 with a fixed clock for sunny, overcast winter, two-array, after sunset, midnight, unknown and stale hours, partial day, both DST changes, negative prices, no installation, no weather and the radar scene. **Not validated:** the maintainer's live smoke test and visual review on a real TV; accuracy against measured production |
| [Solar setup wizard](solar-wizard.md) (Task 031D) | Offline tests for direction, parcel selection, request handling, token, file round trip and invalid input; a Playwright walk-through at phone and desktop sizes. PDOK aerial imagery, parcels and 3DBAG fetched live from the development environment (computed and published roof angles agree). **Not validated:** whether roof faces agree with real installations, the maintainer's Windows smoke test, a real phone over `--lan` |
| [Solar production forecast](solar-forecast.md): installation file, PV model chain, clear-sky reference, command | Offline tests only: building blocks compared with recorded pvlib-python 0.16.1 values, physical and behavioural tests for orientation, hemispheres, seasons, clipping, local days in Amsterdam (both DST changes), Kolkata, Kathmandu, Adelaide and high latitudes, missing data and freshness. **Maintainer's Windows live smoke test, 2026-12-18 (commit 3eb03f3):** passed with a two-array flat-roof installation on one shared inverter (capacities, orientation and tilt were estimates) and a live Open-Meteo / KNMI forecast. For the next day the command reported about 131 Wh DC and 37 Wh AC against a 2.53 kWh clear-sky reference; the maintainer inspected the stored snapshot (daily GHI 49 Wh/m², DNI zero, daytime cloud cover almost entirely 100 %) and found the very low value consistent with the weather and the model. That establishes plausibility and correct end-to-end operation (cache, configuration, display), **not** accuracy: no measured production was compared. The smoke test also exposed a next-peak report for an hour with no production left, fixed afterwards. **Not validated:** accuracy against measured production or a PVGIS benchmark; Open-Meteo irradiance semantics beyond the existing integration notes; the maintainer's Windows smoke test; Raspberry Pi (#50) |
| [Growatt measured production](integrations/growatt.md): V1 adapter, local store, fetch policy, comparison with the forecast | Offline tests with fictional answers (request shape, token handling, errors without retry, backoff, partial runs, store refusal, hour coverage, comparison). The response shapes come from the public `growattServer` client and are **not verified against a real account**; whether the token works for the maintainer's inverter type, past power curves and the provider's request limits are unknown until the first live run |
| [Morning Studio](morning-studio.md) prototype, its live-data snapshot and actual household mode | Snapshot, weather refresh, Zonneplan cache reading and all advice covered by offline tests with fake providers. Actual, stale, unavailable and simulated display states, the seven scenarios and keyboard navigation checked in headless Chromium at 1920 × 1080 with fixture snapshots. The [real-data smoke test](morning-studio.md#real-data-smoke-test-on-windows) is not yet run by the maintainer. The demonstration scenarios were checked by hand in Edge on Windows at 1920 × 1080; not on TV hardware |

## Not verified

Zonneplan: live behavior of the unofficial App API, its field semantics (meter
window meaning, net power sign), its usage conditions and rate limits. Broker
redelivery, expired-session recovery, provider rate limits and Raspberry Pi
operation ([#50](https://github.com/GigaaG/habiwise/issues/50)). Windows
validation does not establish Raspberry Pi reliability.

## Keeping offline validation offline

Automated tests must never contact a provider. The test suite and ad-hoc
reproductions are protected as follows. This is a test harness that prevents
*accidental* provider contact from Python code. It is not an operating-system
sandbox or a universal security boundary: native extensions that open their own
sockets, and programs it does not know about, are outside it. Do not run
provider-capable code outside it.

- **Credentials.** `tests/conftest.py` removes any real
  `HABIWISE_KNMI_EDR_API_KEY` and `HABIWISE_KNMI_NOTIFICATION_API_KEY` from the
  test process, and every child interpreter starts with dummy values instead,
  even if the parent tried to pass real ones. The Zonneplan token variables are
  removed too, and the optional credential file is disabled
  (`HABIWISE_CREDENTIALS_FILE` is empty), so a developer's `.local.env` is never
  read. Zonneplan tests use fictional tokens and a scripted transport.
- **Network.** The guard blocks DNS lookups, socket connects and datagram or
  message sends and fails the test. A violation is a `BaseException`, so
  `except Exception` cannot swallow it, and every violation is also written to a
  log that fails the run.
- **Violation reporting.** The log's location is fixed when the guard installs and
  is held in the guard, not re-read from the environment. Every permitted Python
  child is started with that log written into its environment, so a child started
  with a reduced environment (the variable missing, empty or naming another file)
  still reports to the enclosing run, through any number of generations. A guard
  that cannot name and write its log does not start: the process ends with status
  97 before any other code runs, and a violation that cannot be written ends the
  process the same way. A violation that a child catches and hides therefore still
  ends the enclosing run with status 99. The isolation wrapper and
  `tests/_isolation/contained.py` are the only nested boundaries that point at a log
  of their own: self-tests that provoke violations on purpose use them, assert on
  that log or exit status and leave the enclosing run's log clean. There is no
  environment setting that redirects reporting. A plain `pytest` run, which installs
  no process guard in the test process, creates a log for its children and fails
  the session when one is recorded; the forced propagation above is the guarantee
  of the wrapper run that CI uses. Processes that bypass `subprocess.Popen`
  (native code, `multiprocessing` on Windows) and PowerShell children, which carry
  no guard, are outside the reporting boundary.
- **Child processes: fail closed, no switch.** There is no setting that enables
  child processes broadly. The guard permits only two narrow cases and refuses
  everything else, including shell command lines, explicit executables and any
  program it does not know:
  - A **Python child** that is the running interpreter, started in a mode that
    still loads the guard. `-I`, `-E` and `-S` are refused (also inside a short
    option cluster), because they skip `PYTHONPATH` or `site` and the child would
    start unguarded. The guard rewrites the child's environment so isolation is
    enabled, `PYTHONPATH` leads with `tests/_isolation` and the KNMI keys are
    dummies; an environment that tries to switch this off is repaired, not trusted.
    The child is guarded in the same way and so are its own children.
  - **Windows PowerShell** running one script file, as `-NoProfile
    -NonInteractive -File <script>`, whose first line is the marker
    `# habiwise-isolation-allow: fake-uv` and which defines a fake `uv` function,
    or the marker `policy-probe` for a script that only exits. PowerShell is **not**
    guarded by this harness: it is permitted only because the script is verified
    before it runs, and the helper tests replace `uv` with a fake function that
    prints fixtures. A non-Python child is otherwise treated as unguarded and
    refused.
- **Ad-hoc and whole-suite runs.** `tests/_isolation/run_isolated.py <module or
  script> [args]` (for example `pytest`, or `scripts/benchmark_recovery.py`) first
  proves that DNS, TCP, UDP, an MQTT-style connect, a shell, an unknown program,
  an unverified PowerShell command and a Python child started with `-I`, `-E` or
  `-S` are each refused, and that a permitted child starts guarded with dummy
  credentials even from a bare environment, before any application code runs.
- **Benchmarks.** The shipped benchmark scripts run under that wrapper unchanged.
  They label the platform with process-free calls (`scripts/_benchmark_environment.py`)
  instead of `platform.platform()`, which can start a Windows version query.
- **GitHub CI.** The workflow installs the locked dependencies (the one step that
  needs a package repository), then runs lint, formatting and type checks and the
  whole suite through the wrapper above on Ubuntu 24.04 and Windows. No provider
  credential is available to the workflow. A separate step reads the JUnit report
  and fails the job unless the platform-specific tests that must run on that
  runner passed rather than skipped (`scripts/verify_mandatory_tests.py`):
  - Ubuntu: the read-only `adjtimex` probe and the child-process guard, plus a
    native check that compiles `<sys/timex.h>` and compares `sizeof` and `offsetof`
    with the ctypes mirror (`scripts/check_timex_abi.py`, run outside the
    isolated suite because it starts the compiler).
  - Windows: the PowerShell validation helper with its fake executable, including
    the case-sensitive station refusal (`abc` against `Abc`), and the
    child-process guard.
  Skips that do not apply to a platform (the Linux probe on Windows, the
  PowerShell tests on Linux) are expected. Native ARM64 and Raspberry Pi
  validation remain under [#50](https://github.com/GigaaG/habiwise/issues/50).

## Record of an earlier unauthorized request

During the first implementation round of the operational-hardening task
(023D), the implementation agent reported that one outgoing KNMI EDR request was
made while it was exercising code that was meant to run offline, and that a dummy
credential was used. The independent review could not establish which credential
was transmitted, whether authentication succeeded, whether any observations were
retrieved or whether an archive changed. No credential compromise and no
successful acquisition has been established, and the available evidence is not
sufficient to exclude either. The correction round made no provider request,
MQTT connection, EDR acquisition or external time-service request, and it added
the isolation above so that a repeat fails closed instead of reaching a provider.
