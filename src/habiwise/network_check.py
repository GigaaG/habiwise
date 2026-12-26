"""Run the opt-in home network health check once, when it is due.

    python -m habiwise.network_check network.local.toml --state network-state.local.json

Schedule this with the operating system (every 3 or 6 hours). It prints only
meaningful changes; with nothing to report it prints nothing. See
docs/integrations/network-health.md.
"""

import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from habiwise.network_health import (
    DEFAULT_INTERVAL_HOURS,
    NetworkConfig,
    Notification,
    Probe,
    is_due,
    load_config,
    load_state,
    next_interval,
    record_run,
    redact,
    save_state,
)
from habiwise.network_probe import StandardProbe


def run(
    config_path: Path | None,
    state_path: Path,
    *,
    force: bool,
    probe: Probe,
    now: datetime,
) -> list[Notification]:
    """`config_path` None means the built-in settings (the home service's switch opts in)."""
    config = load_config(config_path) if config_path else NetworkConfig()
    state = load_state(state_path)
    if not force and not is_due(state, now, config):
        return []
    due = record_run(state, probe.measure(config, now), now, config)
    save_state(state, state_path)
    return due


def service_interval(config_path: Path | None, state_path: Path) -> timedelta:
    """Time to the next run for the home service; the normal interval on any damage."""
    try:
        config = load_config(config_path) if config_path else NetworkConfig()
        return next_interval(load_state(state_path), config)
    except (OSError, ValueError):
        return timedelta(hours=DEFAULT_INTERVAL_HOURS)


def format_notification(item: Notification) -> str:
    f = item.finding
    if item.kind == "recovered":
        return f"Recovered: {f.title}"
    lines = [
        f"[{f.severity}, {f.confidence}] {f.title}",
        *f.evidence,
        f"Action: {f.action}",
    ]
    return redact("\n".join(lines))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0] if __doc__ else None
    )
    parser.add_argument("config", type=Path, nargs="?", default=None)
    parser.add_argument(
        "--defaults",
        action="store_true",
        help="use the built-in settings instead of a file (the home service uses this)",
    )
    parser.add_argument("--state", type=Path, default=Path("network-state.local.json"))
    parser.add_argument("--force", action="store_true", help="run even if not yet due")
    args = parser.parse_args(argv)
    if (args.config is None) == (not args.defaults):
        parser.error("give either a configuration file or --defaults")
    try:
        due = run(
            args.config,
            args.state,
            force=args.force,
            probe=StandardProbe(),
            now=datetime.now(UTC),
        )
    except (OSError, ValueError) as error:
        print(f"Network check: {redact(str(error))}", file=sys.stderr)
        return 2
    for item in due:
        print(format_notification(item))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
