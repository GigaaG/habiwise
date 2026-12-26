# Network health (Network Intelligence, first step)

Status: implemented and verified with simulated measurements only (#106).
No live run on a real home network has been done yet.

## What it does

`python -m habiwise.network_check network.local.toml [--state PATH] [--force]` runs
once and exits. Schedule it with the operating system every 3 or 6 hours (default 6).
It only runs when `network.local.toml` has a `[network]` table; see
`network.example.toml`. If the last run is newer than the interval it does nothing.

Each run, using only the standard library and no credentials:

| Check | How | Finding |
| --- | --- | --- |
| Reachability | TCP connect to each target on port 443 | internet unreachable (critical) |
| Connect time | median of the successful connects | slow connections (warning), slower trend (info) |
| Connect failures | share of failed attempts | unstable connections (warning) |
| DNS | system resolver for each configured name | name lookups fail (warning) |

Connect failures are **not** ICMP packet loss and are labelled that way.

## Behaviour

- A problem becomes a finding only after `consecutive_runs` bad runs (default 2).
- Each finding has severity, confidence, evidence (measurements, source, time), a
  recommended action and a stable key. It is announced once when it opens and once when
  it recovers. Info findings are kept in the state file but never announced.
- A check that cannot run is `unknown`: it creates no finding and does not clear one.
- State is a JSON file (default `network-state.local.json`, ignored by git), 14 days of
  history, written atomically. An incompatible or damaged file is rejected and left alone.
- Targets are host names, not IP addresses. IP and MAC addresses and registered secrets
  are removed from everything stored or printed. No traffic content is read.
- Messages go to standard output; delivery to a phone is not built yet.

## Pace

Every 6 hours (or the configured 3) while everything is fine. After a run with a failed
check, a slow or unstable connection or an open problem, the next run follows in 5 minutes,
so a fault is confirmed after about 5 minutes and a recovery is noticed just as fast. After an
hour of trouble the rhythm relaxes to 30 minutes. History is kept 14 days and at most 400
runs. The CLI decides by the state file, so a scheduler that calls it every few minutes only
measures when a run is due.

## In the home service

Network is a source like the others, **off by default**. Switch *Netwerk* on in the
phone's settings (or `network = true` in `runtime.local.toml`). The service then runs the
check every 6 hours, with the built-in settings or `network.local.toml` when it exists
(the same `[network]` table as above), and keeps the state in `data/network-state.json`.

- **Phone:** the source page names the hosts it measures to, the current problems in plain
  words and checks that could not run. The overview shows "Alles in orde", "1 probleem" or
  "Niet alles gemeten". No hosts other than those listed are contacted.
- **Studio:** *Thuis* shows one card, only when a problem has lasted (two runs) or was solved
  in the last 6 hours. A healthy, unknown or old reading shows nothing. The snapshot's
  `network` block carries codes, never addresses.
- **One slot:** the card sits beside the charts, where the bin card appears. "Geen internet"
  goes first, because other data cannot be right without it; when a bin card is due as well,
  both show, the network card compact above the bin card. Lighter problems and the "solved"
  card yield to a due bin card. The quiet "pick-up days unknown" flag yields to any network card.
- **One cause, one message:** while there is no internet, the phone shows every failing source
  as "Wacht op internet" instead of a separate problem. Studio's own freshness labels are not
  changed by this.
- **Early check:** when two different sources cannot connect within 15 minutes of each other
  (connection failures only, not keys or limits), the service starts a network check at
  once, at most one such extra check every 10 minutes.
- **Dates:** "Sinds ongeveer" is the time of the first bad measurement; "Opgelost rond" the
  first good one.

## Not built yet (issue #106 stays open)

Modem and router data (model, firmware, DOCSIS signal, devices, Wi-Fi, exposure,
advisories), extender support, throughput tests, the weekly review and notification
delivery. The first needs a read-only discovery of the real device: access methods are
unverified and nothing is assumed. The modem will be Ziggo SmartWifi per the issue, but the
brand actually installed is to be confirmed. Out of scope: configuration changes, reboots,
blocking, dashboards and AI.

## Privacy and limits

The checks contact the configured public hosts (default two public DNS providers) and the
system resolver, and nothing else. Reachability seen from one device is likely, not proof,
of the state of the whole network, so findings say "likely" for outages.
