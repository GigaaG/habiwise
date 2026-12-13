# Getting started

You need Python 3.12 and [uv 0.13.9](https://docs.astral.sh/uv/getting-started/installation/).
The initial targets are Linux and 64-bit Raspberry Pi OS.

Clone the current development branch and install from the committed lockfile.
If you already have the checkout, run only the last command from its root.

```sh
git clone --branch chore/project-foundation https://github.com/GigaaG/habiwise.git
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
