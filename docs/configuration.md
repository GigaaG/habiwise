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
