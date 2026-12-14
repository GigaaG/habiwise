"""Run local capability discovery with a fictional or household TOML file."""

import sys
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.startup import ConfigurationError, discover_from_config


def main() -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument(
        "config",
        type=Path,
        nargs="?",
        default=Path("integrations.example.toml"),
        help="TOML configuration path (default: integrations.example.toml)",
    )
    args = parser.parse_args()
    try:
        result = discover_from_config(args.config)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2

    for item in result.capabilities:
        capability, reading = item.capability, item.reading
        source = capability.id
        print(
            f"{source.device.integration.name}/{source.device.local_id}/{source.local_id} "
            f"({capability.location.name}, {capability.kind.value}) "
            f"{reading.availability.value}",
            end="",
        )
        observation = reading.observation
        if observation is not None:
            print(
                f" {observation.value:g} {observation.unit.value}"
                f" at {observation.observed_at.isoformat()}",
                end="",
            )
        print()
    for failure in result.failures:
        print(f"{failure.integration.name} discovery failed ({failure.reason})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
