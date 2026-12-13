# Simulator

The `simulated` adapter provides deterministic, read-only temperature and
relative humidity capabilities. It builds an in-memory snapshot from local
TOML values and assigns a fixed observation time of `2026-01-01T12:00:00+00:00`.
It uses no devices, network services or accounts. The adapter reports fixed
readings and does not model changes over time or accept device commands.

## Setup

Set `adapter = "simulated"` on an integration in your
[local TOML configuration](../configuration.md). Add these optional fields
to individual capability tables.

| Field | Accepted values |
| --- | --- |
| `value` | Finite number in degrees Celsius for temperature or percent for relative humidity. Temperature must be at least −273.15 °C. Humidity must be between 0 and 100 percent inclusive. |
| `availability` | `available`, `unavailable` or `unknown`. Defaults to `available` when a value is present and `unknown` otherwise. A supplied value requires `available` status. |

Omitting the value yields no observation, even if the status is explicitly
set to `available`.

## Fictional household example

Run the [README quickstart](../../README.md#try-it-locally) to load
[`integrations.example.toml`](../../integrations.example.toml). The two enabled
simulator instances report independent measurements for a main house and an
annex. The annex attic sensor appears as unavailable. Discovery omits the
disabled spare channel and the disabled shed integration.

The first line of output is:

```text
cedar-main/multisensor/indoor (living room, temperature) available 21.5 °C at 2026-01-01T12:00:00+00:00
```
