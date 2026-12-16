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
| Group confirmation, credential protection at exception and output boundaries, one message limit | Offline tests only. Awaiting independent review |

## Not verified

Broker redelivery, expired-session recovery, provider rate limits and Raspberry Pi
operation ([#50](https://github.com/GigaaG/habiwise/issues/50)). Windows
validation does not establish Raspberry Pi reliability.

## Keeping offline validation offline

Automated tests must never contact a provider. The test suite and ad-hoc
reproductions are protected as follows:

- **Credentials.** `tests/conftest.py` removes any real
  `HABIWISE_KNMI_EDR_API_KEY` and `HABIWISE_KNMI_NOTIFICATION_API_KEY` from the
  test process, and every child interpreter starts with dummy values instead.
- **Network.** The pytest guard blocks DNS lookups, socket connects and datagram
  or message sends in the test process and fails the test. The
  `tests/_isolation/` package extends the same fail-closed guard to child
  interpreters through `sitecustomize`, including the creation of new processes.
  A child's violation is a `BaseException`, so `except Exception` cannot swallow
  it, and every violation is also written to a log that fails the run.
- **Ad-hoc runs.** `tests/_isolation/run_isolated.py <module> [args]` starts a
  module under that guard and first proves that DNS, TCP, UDP, an MQTT-style
  connect and a child process are each refused, and that a child interpreter is
  isolated with dummy credentials, before any application code runs.
- **Whole-suite runs.** `HABIWISE_ISOLATION_PROCESSES=0` lets the wrapper run a
  test suite that starts Python children, which the tests need. Network access
  stays blocked in the wrapper and in every Python child. PowerShell children
  are not covered by `sitecustomize`; the PowerShell helper tests replace `uv`
  with a fake function that prints fixtures.
- **Scope of the guard.** It is a Python-level guard, not an operating-system
  firewall. It does not stop native extensions that open their own sockets.
  Do not run provider-capable code outside it.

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
