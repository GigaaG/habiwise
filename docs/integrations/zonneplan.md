# Zonneplan energy

Read-only household energy data from the Zonneplan App API: net power and
P1 meter totals, quarter-hour electricity prices, the daily gas price and the
provider's sustainability score. You start every network operation yourself;
there is no background service, history import or device control.

**Status:** offline-tested against simulated responses only. No live request has
been made by Habiwise yet; a maintainer smoke test is pending
([#77](https://github.com/GigaaG/habiwise/issues/77), see
[validation status](../validation-status.md)). The App API is unofficial and
can change without notice, and Habiwise has not verified Zonneplan's usage
conditions for recurring use. The refresh intervals below are Habiwise's
conservative defaults, not provider-approved limits. Respect Zonneplan's
[discussion about excessive API usage](https://github.com/fsaris/home-assistant-zonneplan-one/discussions/89).

## Use

Store credentials privately first: see [local credentials](../configuration.md#local-credentials).

```sh
uv run --locked python -m habiwise.zonneplan login --installation-name "Habiwise Raspberry Pi"
uv run --locked python -m habiwise.zonneplan refresh --section all
uv run --locked python -m habiwise.zonneplan show
```

| Command | Network | Does |
| --- | --- | --- |
| `login --installation-name NAME` | yes | Asks for your account email, Zonneplan emails a one-time code, you type it (hidden). Saves the tokens to the credential file and selects your household. `NAME` is shown in your Zonneplan account to recognise this installation. |
| `select [--household N]` | one request | Chooses the household again without a new login. With several address groups, `--household N` is required; no other address is queried. |
| `refresh --section meter\|gas\|prices\|all` | yes, only what is due | Fetches the requested sections whose cache is older than its minimum interval. |
| `show` | **never** | Prints the cached snapshot with timestamps and freshness. Needs no credentials. |

Exit status: `0` success, `1` login, provider or cache problem, `2` invalid
arguments, `3` the system clock is earlier than the cache. A rejected login
reports that login is required; Habiwise never retries it or requests another
code by itself.

## What it reads

Selected connections come from `GET /user-accounts/me`: the contracts of type
`electricity`, `gas` and `p1_installation` that have not ended. Only their
identifiers are kept, in the private cache file.

| Section | Endpoint | Provides |
| --- | --- | --- |
| `summary` (meter) | `GET /connections/{id}/summary` | Net power in W with its measurement time (`usage.value`, `usage.measured_at`). Without a measurement time the value is unavailable, not 0 W. |
| `electricity` (meter) | `GET /connections/{id}/electricity-delivered` | Imported and exported kWh and the cost of imported energy (EUR, incl. and excl. tax) per window. A window whose zero totals come with an explicit `energy_delivered_sum: null` has no measurement yet and is shown as unavailable, not as 0 kWh. A non-zero total, or a zero beside a present sum, is shown. |
| `gas` | `GET /connections/{id}/gas` | Gas in m³ and its cost per window, with the same rule for a window that is still pending. |
| `electricity_tariffs` (prices) | `GET /api/connections/{id}/consumer-prices/charts/electricity-quarter-hourly` | 15-minute prices in EUR/kWh, incl. and excl. tax, and the sustainability score per interval. |
| `gas_tariff` (prices) | `GET /api/connections/{id}/consumer-prices/charts/gas-daily` | Daily price in EUR/m³, incl. and excl. tax. |

No historical, hourly-price or battery endpoint is called. The Python entry
points are `habiwise.zonneplan_api` (adapter), `habiwise.energy`
(provider-independent readings, tariff intervals and scores) and
`habiwise.zonneplan_cache` (snapshot and policy).

### Semantics

- Monetary amounts are integers in 1e-7 EUR and are converted exactly. Wh become
  kWh and gas dm³ become m³.
- All timestamps are timezone-aware and stored as UTC; `show` prints
  Europe/Amsterdam time. An interval runs from its start up to, not including,
  its end. Electricity intervals must be exactly 15 minutes. Observed gas
  intervals start at 06:00 local time.
- Meter totals come in windows of a day, a month and a year (the provider's
  `hours`, `days` and `months` groups, named by their breakdown). The window
  meaning is inferred from the reference data and unverified live. Windows
  overlap: Habiwise shows them side by side and never adds them. Only the
  latest window of each kind is shown, and the `live` group is not used.
- Exported energy is energy returned to the grid. It is **not** gross solar
  generation. The summary's `solar_percentage` and `solar_yield` were zero in
  every observed sample and are not used; there are no solar forecasts.
- The sustainability score is the provider's value in permille. It is not a
  verified carbon-intensity measurement.
- A missing value stays missing. Duplicate measurements are counted once;
  overlapping or inconsistent intervals reject the whole response and keep the
  previous snapshot.
- The sign convention of net power (positive for import) and the request header
  `x-app-version` are assumptions taken from community implementations.

## Fair use and caching

All sections share one local cache file; `show` and a fresh cache make no
request. A refresh fetches only the sections you ask for, and only when due:

| Section | Minimum interval |
| --- | --- |
| Summary / net power | 5 minutes |
| P1 electricity | 15 minutes |
| P1 gas | 60 minutes |
| Gas tariff | Until the cached tariff interval expires (then at most every 15 minutes) |
| Electricity tariffs | Reused while a cached interval covers the current time. After 13:00 local, if tomorrow's prices are not yet cached, at most one search per hour; once tomorrow is cached, no refresh until the intervals expire. Expired data is fetched at most every 15 minutes. |

Quarter-hour prices are used; the hourly price endpoint is not requested.
There is no automatic retry. A failure, a rejected login or a rate limit stops
the run and keeps the last successful snapshot, which `show` labels stale when
it has aged.

On HTTP 429 from any command (`login`, `select` or `refresh`), Habiwise stores a
pause in the cache. Until it ends, `login`, `select` and `refresh` make no
request, prompt for nothing and change no credential. They exit with status 1
and name the time the pause ends. `show` reads only the cache, so it keeps
working and reports the pause. A valid `Retry-After` (seconds or an HTTP date in
the future) is honored in full, however long. A missing, malformed, zero or past
value gets a conservative 15-minute pause.

## Files

| File | Holds |
| --- | --- |
| Credential file (`HABIWISE_CREDENTIALS_FILE`, default `.local.env`) | The three Zonneplan token values, written atomically. |
| Cache (`HABIWISE_ZONNEPLAN_STATE`, default `zonneplan.local.json`) | Selected connection identifiers, normalized snapshots and any rate-limit pause. No email, address, meter number or token. Created private (`0600`). |

Both are Git-ignored. The cache format is version 1; an unreadable or
incompatible file is refused and left unchanged, so choose another path or remove
it. Do not run two commands against one cache at the same time.
Move an installation with the [transfer procedure](../configuration.md#move-an-installation-to-another-machine).

The [Morning Studio snapshot](../morning-studio.md#household-block) reads the
same cache offline for today's prices and appliance advice. It never requests,
refreshes or writes the cache.

## Known limitations

- Offline-tested only; field mapping follows public community fixtures and the
  maintainer's earlier discovery sessions, not a live run by this code.
- No background collection, history, solar generation, forecasts or control.
- Times are shown in Europe/Amsterdam; there is no localized output yet.
- Developed and tested on Linux; the CI matrix also runs Windows. Raspberry Pi is
  not verified ([#50](https://github.com/GigaaG/habiwise/issues/50)).
