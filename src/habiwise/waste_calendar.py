"""Show upcoming HVC waste collections for a configured household."""

import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.home import DutchAddress
from habiwise.hvc import HvcError, fetch_collections
from habiwise.startup import ConfigurationError, load_home_profile


def main(argv: list[str] | None = None, *, reference_date: date | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    args = parser.parse_args(argv)
    try:
        profile = load_home_profile(args.config)
        if profile is not None and profile.country_code != "NL":
            raise ConfigurationError("HVC supports Dutch addresses only.")
        if profile is None or not isinstance(profile.address, DutchAddress):
            raise ConfigurationError("HVC requires a configured Dutch address.")
        today = reference_date or datetime.now(UTC).astimezone(profile.timezone).date()
        collections = fetch_collections(profile.address, today)
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    except HvcError as error:
        print(error, file=sys.stderr)
        return 1

    if not collections:
        print("No upcoming waste collections.")
    tomorrow = today + timedelta(days=1)
    labels = {today: " (today)", tomorrow: " (tomorrow)"}
    for collection in collections:
        day = collection.collection_date
        print(f"{day}{labels.get(day, '')}  {collection.waste_type}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
