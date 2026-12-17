# Getting started

You need Python 3.12 and [uv](https://docs.astral.sh/uv/getting-started/installation/)
0.13.9 or a later 0.13.x release (`>=0.13.9,<0.14`).
The initial targets are Linux and 64-bit Raspberry Pi OS.

On Windows, install Python and uv from PowerShell with Winget:

```powershell
winget install --id Python.Python.3.12 --exact
winget install --id astral-sh.uv --exact --version 0.13.15
```

Open a new PowerShell window and run `uv --version` to check the installed
version. Manage a Winget installation through Winget. If you already have
a supported uv version, keep it.

Clone the repository's default branch and install from the committed lockfile.
If you already have the checkout, run only the last command from its root.

```sh
git clone https://github.com/GigaaG/habiwise.git
cd habiwise
uv sync --locked
```

## Run the first example

From the repository root, run the [README quickstart](../README.md#try-it-locally).
The CLI prints each enabled capability's source, location, type and availability.
When it has a measurement, it also prints the value, unit and UTC timestamp.

See the [simulator guide](integrations/simulator.md) for what the fictional
example reports. To pass a different TOML file, follow the
[configuration guide](configuration.md).

The command-line tools report argument errors on stderr and exit with status
`2`. Diagnostics name the affected option when possible and omit supplied
values. Use `--help` or a subcommand's `--help` to see valid options and
choices.

## Explore available features

- [Home Profile](configuration.md#home-profile): set your location and timezone.
- [Dutch address resolution](integrations/pdok.md): resolve and save coordinates locally.
- [Solar geometry](solar-geometry.md): calculate solar position and daylight offline from configured or cached coordinates.
- [Weather forecast](integrations/open-meteo.md): fetch model-derived current conditions and hourly forecasts on demand.
- [Weather station discovery](integrations/weather-stations.md): use the Home Profile to find nearby KNMI and WOW stations and see measurement availability.
- Use the [observation archive](observation-archive.md) to save recent measurements, preview and resume historical KNMI imports, stream local WOW history, and query offline. Use a fresh path for the current development schema if you have an earlier archive.
- With a KNMI EDR key and a known station ID, use the [KNMI refresh workflow](integrations/knmi-edr.md#refresh-selected-observations) to preview locally, explicitly run one cycle and inspect what the archive can serve.
- Use the [KNMI notification diagnostic](integrations/knmi-notifications.md) to preview the MQTT subscription or explicitly listen with a separate KNMI Notification Service key.
- Keep a fresh archive complete with bounded `collect-knmi` sessions and preview or run `recover-knmi`; see [gap recovery](weather-data-recovery.md).
- Read [how weather data collection works](weather-data-collection.md), then receive KNMI file events into a fresh archive and process the announced windows with explicit, bounded commands.
- [Morning Studio](morning-studio.md): open the TV-style morning briefing prototype in Edge; it runs on simulated data.
- [Zonneplan energy](integrations/zonneplan.md): log in, refresh and review P1 meter totals, prices and sustainability from a local cache. Keep credentials in the optional [private credential file](configuration.md#local-credentials).
- [HVC waste collection](integrations/hvc.md): read the provider requirements and verification limitations before live use.

Windows and Linux development checks are covered by CI. Native Raspberry Pi execution is not yet verified.
