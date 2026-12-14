"""Resolve a configured Dutch home address and save it locally."""

import sys
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.home import DutchAddress, InvalidAddress
from habiwise.home_cache import save_resolution
from habiwise.pdok import ResolutionError, resolve_address
from habiwise.startup import ConfigurationError, load_home_profile


def main(argv: list[str] | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    args = parser.parse_args(argv)
    path: Path = args.config
    try:
        profile = load_home_profile(path)
        if profile is None or not isinstance(profile.address, DutchAddress):
            raise InvalidAddress(
                "Address resolution requires a configured Dutch address."
            )
        resolution = resolve_address(profile.address)
        current = load_home_profile(path)
        if current is None or current.address != profile.address:
            raise InvalidAddress(
                "The configured address changed during resolution. Run again."
            )
        save_resolution(path, profile.address, resolution)
    except (ConfigurationError, InvalidAddress) as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    except ResolutionError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError:
        print(
            "Cannot save the resolved address. Check local file permissions.",
            file=sys.stderr,
        )
        return 1

    print("Home address resolved and saved locally.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
