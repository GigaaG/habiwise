# Configuration

Habiwise reads a UTF-8 TOML file once at startup. Pass its path as the
positional argument to the example CLI. The following command assumes you
have created a file at the example path and are in the repository root.

```sh
uv run --locked python -m habiwise.example household.local.toml
```

Keep household files outside the repository when possible. Inside the
checkout, use a filename ending in `.local.toml`, which Git ignores.
Keep household data and secrets out of version control.

## Integration settings

A blank file or `integrations = []` starts with no integrations. A populated
file uses one `[[integrations]]` table per integration and one
`[[integrations.capabilities]]` table per capability.

| Table | Field | Accepted values |
| --- | --- | --- |
| `[[integrations]]` | `id` | Required integration ID, unique within the file. |
| | `adapter` | Required registered adapter name. See the [simulator guide](integrations/simulator.md) for the currently supported adapter. |
| | `enabled` | Optional boolean. Defaults to `true`. |
| | `capabilities` | Required array of capability tables. Use `capabilities = []` for an integration with no capabilities. |
| `[[integrations.capabilities]]` | `device`, `id` | Required local IDs. A capability ID must be unique within its device and integration. |
| | `type` | Required capability type. Supported types are `temperature` and `relative humidity`. |
| | `location` | Required logical location name. |
| | `enabled` | Optional boolean. Defaults to `true`. |

IDs and locations are nonempty strings without surrounding whitespace.
See the relevant integration guide for adapter-specific fields.

## Configuration errors

Habiwise rejects unknown fields and validates all entries, including
disabled entries, before creating any adapters. Validation errors identify
fields using zero-based array positions. Invalid TOML reports the parser's
position when available. Diagnostics omit input values. The example CLI
writes configuration errors to stderr and exits with status 2.

## Home profile

Add an optional `[home]` table to share a location and timezone across
integrations. It can coexist with integration settings in the same file.
This fictional coordinates-only profile is valid:

```toml
[home]
country_code = "NL"
timezone = "Europe/Amsterdam"

[home.coordinates]
latitude = 52.3
longitude = 5.1
```

`country_code` is a two-letter country code stored in uppercase.
`timezone` is an IANA timezone identifier such as `Europe/Amsterdam`.
On Linux, use the system's IANA timezone database (typically provided by the
distribution's `tzdata` package). On Windows, `uv sync --locked` installs
Python's first-party `tzdata` package. Python's
[`zoneinfo` module](https://docs.python.org/3.12/library/zoneinfo.html#data-sources)
uses it when system timezone data is unavailable.

If you include `[home.coordinates]`, provide both finite WGS84 values
in decimal degrees. Latitude ranges from −90 to 90 and longitude from
−180 to 180. Manual coordinates take precedence when a resolved address
also supplies coordinates.

For Dutch addresses, see the [address resolution guide](integrations/pdok.md).
The [solar geometry CLI](solar-geometry.md) uses the profile's timezone and
effective coordinates entirely offline.
The [weather forecast CLI](integrations/open-meteo.md) uses the same profile
and sends its effective coordinates to Open-Meteo on an explicit invocation.
For other countries, an optional `[home.address]` can contain any of
`address_line`, `postal_code`, `locality`, and `region`. Supply at
least one nonempty string and use the local address format. Other country
resolvers are deferred.

## Solar installation

A separate private file, `solar.local.toml`, describes the PV installation for
the [solar production forecast](solar-forecast.md#installation-file). It is not
part of the household file and is passed with `--solar`. Copy the fictional
[`solar.example.toml`](../solar.example.toml). Azimuth is clockwise from true
north (south 180°), tilt is from horizontal, and every value carries its
provenance.

## Local credentials

Provider credentials can live in an optional private file instead of the shell
environment. This keeps one installation portable between Windows, Linux, an
Azure VM and a Raspberry Pi without a desktop keyring or a cloud secret service.

```sh
cp .local.env.example .local.env
```

Fill in only the values you use. [`.local.env.example`](../.local.env.example)
lists them: the KNMI API keys (`HABIWISE_KNMI_EDR_API_KEY`,
`HABIWISE_KNMI_NOTIFICATION_API_KEY`, and `HABIWISE_KNMI_OPEN_DATA_API_KEY` for the
[rain radar](integrations/knmi-radar.md), a separate key), the HERE key for the
[routing discovery script](integrations/here-routing.md)
(`HABIWISE_HERE_API_KEY`) and the Zonneplan session
(`HABIWISE_ZONNEPLAN_ACCESS_TOKEN`, `HABIWISE_ZONNEPLAN_REFRESH_TOKEN`,
`HABIWISE_ZONNEPLAN_TOKEN_EXPIRES_AT`). The Zonneplan tokens are written by
`python -m habiwise.zonneplan login`; do not type them. The Growatt API token
(`HABIWISE_GROWATT_TOKEN`, optional `HABIWISE_GROWATT_SERVER`) is created by you in
the ShinePhone app or web portal; see the [Growatt guide](integrations/growatt.md).

| Setting | Meaning |
| --- | --- |
| `HABIWISE_CREDENTIALS_FILE` | Path of the credential file. Defaults to `.local.env` in the working directory. It may be outside the repository. Set it to an empty value to disable the file. |
| `HABIWISE_ZONNEPLAN_STATE` | Path of the Zonneplan cache and household selection. Defaults to `zonneplan.local.json` in the working directory. |

Git ignores `.local.env`, `*.local.env` and `*.local.json`.

- **Precedence.** An environment variable that is already set always wins, so
  the existing KNMI variable names and behavior are unchanged. The file fills
  only variables that are unset or empty. For the rotating Zonneplan tokens the
  file wins, because it is where refreshed tokens are written; an environment
  variable only seeds a fresh installation.
- **Updates.** Zonneplan updates preserve every other line, comment and
  credential. The file is replaced atomically, so a reader sees the old or the
  new file, never a partial one. The path must be writable.
- **Tests.** Automated tests never read it: the test harness disables the file
  and removes the credential variables, including in child processes.
- **Output.** Values are never printed or logged. Configured KNMI keys and
  loaded Zonneplan tokens are redacted from command output; this covers only
  those values, see [validation status](validation-status.md).

### Protect the file

The file is **unencrypted** plain text, intended for private local storage on a
machine you control. Anyone who can read it can use your accounts.

- **Linux and Raspberry Pi.** Habiwise creates the file readable by its owner
  only (mode `0600`). Check it with `ls -l`, tighten an existing file with
  `chmod 600 .local.env` and keep a directory outside the repository private
  with `chmod 700`.
- **Windows.** Keep the file in your user profile, for example
  `%USERPROFILE%\.habiwise\credentials.env`, and point
  `HABIWISE_CREDENTIALS_FILE` there. Do not place it in a shared, synced or
  public folder. Windows ignores POSIX modes; rely on the profile's default
  access control.

### Move an installation to another machine

Zonneplan refresh tokens rotate: every refresh invalidates the previous one, so
two runtimes cannot share one session.

1. Stop the old runtime, or finish its last command.
2. Copy the credential file and, if you want the household selection and
   cached snapshot, the Zonneplan cache file over a private channel. Remove the
   copies you no longer need.
3. Point `HABIWISE_CREDENTIALS_FILE` and `HABIWISE_ZONNEPLAN_STATE` at them on
   the new machine and run `python -m habiwise.zonneplan show` or `refresh`.

To run a second installation while the first stays active, do not copy the
tokens. Run `login` on the new machine with its own `--installation-name`; it
establishes an independent session. If a copied session is rejected, run
`login` again.
