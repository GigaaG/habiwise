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
