# Growatt measured production (early)

Reads what your Growatt plant actually produced and keeps it locally, so the solar
forecast can be compared with reality. It is a command line tool; nothing in Morning
Studio uses it yet. **Not validated against a real account.** Everything below was
built from the public `growattServer` client and the documentation it references;
the first live run will confirm or correct it.

**What it cannot do:** it does not tell what the household *consumed*. A Growatt plant
reports production (and, for some systems with a meter, grid flows through other
endpoints that are not used here). House consumption, and therefore self-consumption
and surplus, are not available from this data. It is not a substitute for the P1 or
consumption detection tracked in #103.

## Setup

1. Create an API token in the ShinePhone app or the Growatt web portal (account
   settings, API token). Home Assistant documents this V1 token as working for
   **MIN/TLX** inverters only; for other families the plant-level data used here may
   or may not be served.
2. Put it in `.local.env` (never on the command line, never in the repository):

   ```
   HABIWISE_GROWATT_TOKEN=...
   HABIWISE_GROWATT_SERVER=openapi.growatt.com
   ```

   The server is optional. Only `openapi.growatt.com` (default, Europe and most of
   the world), `openapi-us.growatt.com` and `openapi-cn.growatt.com` are accepted;
   the token is never sent anywhere else.
3. Test it (four requests: plant list, device list, today's energy, today's power):

   ```
   python -m habiwise.growatt check
   ```

   It prints the number of plants, each device's type, model, the last four
   characters of its serial number, online state and last update. It then asks for
   today's energy and power once, stops at the first refusal and says whether `fetch`
   can work and what the next step is.

### Older inverters (for example Growatt 3000-S)

Home Assistant documents the V1 token for MIN/TLX only. A 3000-S is a "classic"
(device type 1) inverter. The V1 API does have per-inverter endpoints for classic
inverters (`device/inverter/...`; one call per 5 minutes per device, error 10012
otherwise), tried by the `growattServer` library on a 7000TL3-S only. Whether the
plant-level endpoints used here are served for a classic inverter is not documented,
so `check` is the test. If they are refused, the next step is to add the per-inverter
endpoints, which still use only the token. A login with username and password (the
older "classic" web API) is not built: it needs no token but has repeatedly been
reported to lock ShinePhone accounts after frequent logins, so it is a last resort
and only with explicit approval.

## Commands

| Command | Requests | What it does |
| --- | --- | --- |
| `check` | 4 | Tests the token, lists the plant and inverter. Stores nothing. |
| `fetch HOME.toml [--days N]` | about 5 the first time (3 days), 1 to 3 afterwards | Stores daily energy and the five-minute power curve of the last N days (default 3, at most 14) in `growatt.local.sqlite` (`--store`). |
| `compare HOME.toml --solar solar.local.toml [--hourly]` | 0 | Per day, the hours that have both a stored measurement and a forecast estimate: measured, forecast, ratio. |

Endpoints (all `GET`, header `token`): `plant/list`, `device/list`, `plant/energy`
(daily energy, one request for up to seven days) and `plant/power` (five-minute
power of one day). Nothing here writes to the inverter or the account.

## Being careful with the account

A community report describes a blocked account after too many queries
([Home Assistant forum](https://community.home-assistant.io/t/1007887)), so:

- Requests in one run are two seconds apart and are never retried. The first error
  ends the run; what was stored before it is kept.
- `fetch` refuses to ask again within five minutes. Finished days are fetched once
  more after they end and then kept; only today is refreshed.
- After a rate-limit or API error, `fetch` makes no request for an hour (or the
  provider's `Retry-After` if longer). A rejected token, a network problem or a
  server error only stops that run.
- Run `fetch` by hand, or at most every 15 minutes in a schedule; there is no
  background collection.

## Stored data and its limits

- `growatt.local.sqlite` (git-ignored) holds plant id, daily kWh and five-minute
  power per day. It never holds the token. A file from another version, another
  plant or a damaged file is refused and left unchanged.
- A missing power reading is unknown, never zero. An hour counts for `compare` only
  with at least ten of its twelve readings; hours on days with a clock change are
  skipped. Night hours without readings are therefore not compared.
- Timestamps of the power curve are taken as local time of your home profile. This
  is an assumption until verified (a plant in another time zone would shift hours).
- Unexpected shapes and implausible values (negative power, more than 5 MW, more
  than 5,000 kWh a day) are refused instead of stored.

## Reading `compare`

Both sides are **gross plant production**. The forecast side is the model estimate
for elapsed hours from the stored weather, not an earlier forecast: the comparison
tests the model, not how good yesterday's forecast was. Shading, snow, dirt and
curtailment are not modelled, and a few days say little about accuracy.

## Assumptions to check on the first live run

- The `plant/energy` and `plant/power` response fields (`energys[].date/energy`,
  `powers[].time/power`) and `time` format.
- Whether past days' power curves are served and for how long.
- What the provider's error codes and frequency limits are in practice; any API error
  is treated as a one-hour pause.
