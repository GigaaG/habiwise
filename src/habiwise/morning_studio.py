"""Write an offline data snapshot for the Morning Studio prototype.

The snapshot holds derived local times only, never coordinates or an address,
and is computed without contacting any provider.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

from habiwise._cli import SafeArgumentParser
from habiwise.solar_geometry import SolarGeometry
from habiwise.startup import ConfigurationError, load_home_profile

SCHEMA = "habiwise.morning-studio.live"
VERSION = "0.1.0"
DEFAULT_OUTPUT = Path("prototypes/morning-studio/data/live.local.js")


def build_snapshot(config: Path, now: datetime) -> dict[str, object]:
    """Describe today's solar day at the home, or why it is unavailable."""
    profile = load_home_profile(config)
    snapshot: dict[str, object] = {
        "schema": SCHEMA,
        "version": VERSION,
        "generatedAt": now.astimezone(UTC).isoformat(),
    }
    if profile is None:
        snapshot["solar"] = {"provenance": "unavailable", "reason": "missing-home"}
        return snapshot
    snapshot["timezone"] = profile.timezone.key
    if profile.coordinates is None:
        snapshot["solar"] = {
            "provenance": "unavailable",
            "reason": "missing-coordinates",
        }
        return snapshot
    local_date = now.astimezone(profile.timezone).date()
    day = SolarGeometry.from_home(profile).daily(local_date)
    snapshot["solar"] = {
        "provenance": "real",
        "source": "habiwise.solar_geometry",
        "date": local_date.isoformat(),
        "sunrise": day.sunrise.isoformat() if day.sunrise else None,
        "sunset": day.sunset.isoformat() if day.sunset else None,
        "solarNoon": day.solar_noon.isoformat() if day.solar_noon else None,
        "daylightSeconds": round(day.daylight_duration.total_seconds()),
        "daylightChangeSeconds": round(day.daylight_change.total_seconds()),
    }
    return snapshot


def main(argv: list[str] | None = None, *, now: datetime | None = None) -> int:
    parser = SafeArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="Local household TOML configuration")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Snapshot script to write (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    try:
        snapshot = build_snapshot(args.config, now or datetime.now(UTC))
    except (ConfigurationError, ValueError) as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    payload = json.dumps(snapshot, ensure_ascii=False, indent=2)
    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(f"window.HABIWISE_LIVE = {payload};\n", encoding="utf-8")
    except OSError:
        print("Could not write the snapshot to the output path.", file=sys.stderr)
        return 1
    print("Morning Studio snapshot written. Reload the studio to use it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
