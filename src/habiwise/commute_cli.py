"""Read-only commute estimate: HERE route times plus NDW events on the route.

    python -m habiwise.commute_cli --commute commute.local.toml --later 30 60
    python -m habiwise.commute_cli --commute commute.local.toml --later 30 60 --live --fetch-ndw

Without `--live` it only prints what it would request (no network, no key). With
`--live` it sends one request for the fastest route, one more for the preferred
route when `via` waypoints are configured, and one per `--later` departure: at
most four HERE requests, no retries. `--fetch-ndw` adds one download of the
national NDW feed; `--ndw FILE` uses a saved copy instead. Output has no
coordinates, names, key or provider messages.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from habiwise import here_routing, local_credentials
from habiwise.commute import (
    EventsOnRoute,
    describe_estimate,
    describe_events,
    events_on_route,
    load_commute,
)
from habiwise.departure_advisor import advise, describe_advice
from habiwise.ndw_situations import (
    SituationsUnavailable,
    fetch_situations,
    parse_situations,
)


def parse_arrive_by(text: str, now: datetime) -> datetime:
    """The next occurrence of a local HH:MM time at or after `now`."""
    try:
        hour, minute = (int(part) for part in text.split(":"))
        moment = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    except ValueError:
        raise ValueError("--arrive-by must be a time such as 09:00.") from None
    return moment if moment >= now else moment + timedelta(days=1)


def main(
    argv: Sequence[str] | None = None,
    *,
    now: datetime | None = None,
    opener: Callable[..., Any] | None = None,
    ndw_opener: Callable[..., Any] | None = None,
) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m habiwise.commute_cli", description=__doc__
    )
    parser.add_argument(
        "--commute", required=True, type=Path, help="private commute TOML file"
    )
    parser.add_argument(
        "--later",
        nargs="*",
        type=int,
        default=[],
        metavar="MINUTES",
        help="also estimate leaving this many minutes from now",
    )
    traffic = parser.add_mutually_exclusive_group()
    traffic.add_argument("--ndw", type=Path, help="a saved NDW actueel_beeld file")
    traffic.add_argument(
        "--fetch-ndw", action="store_true", help="download the NDW feed once"
    )
    parser.add_argument(
        "--arrive-by", metavar="HH:MM", help="latest desired arrival, local time"
    )
    parser.add_argument("--live", action="store_true", help="send the requests")
    parser.add_argument(
        "--credentials", type=Path, help="credential file (default .local.env)"
    )
    args = parser.parse_args(argv)
    try:
        commute = load_commute(args.commute)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    needed = here_routing.request_count(commute, sorted(set(args.later)))
    if needed > here_routing.MAX_REQUESTS or any(
        not 0 < m <= here_routing.MAX_LATER_MINUTES for m in args.later
    ):
        print(
            f"At most {here_routing.MAX_REQUESTS} HERE requests per run, each later departure "
            f"1 to {here_routing.MAX_LATER_MINUTES} minutes ahead; this needs {needed}.",
            file=sys.stderr,
        )
        return 2
    clock = (now or datetime.now().astimezone()).astimezone(ZoneInfo(commute.timezone))
    try:
        if args.arrive_by:
            parse_arrive_by(args.arrive_by, clock)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    print(
        f"HERE requests: {needed} of at most {here_routing.MAX_REQUESTS}, no retries."
    )
    if not args.live:
        print("Dry run: nothing was sent. Add --live to send the requests.")
        return 0
    try:
        key = here_routing.load_api_key(args.credentials)
    except local_credentials.CredentialFileError as error:
        print(error, file=sys.stderr)
        return 2
    if not key:
        print(
            "Set HABIWISE_HERE_API_KEY in the environment or the credential file.",
            file=sys.stderr,
        )
        return 2
    estimate = here_routing.estimate(
        commute, key, later_minutes=args.later, now=now, opener=opener
    )
    latest = parse_arrive_by(args.arrive_by, clock) if args.arrive_by else None
    route = estimate.pinned
    found: EventsOnRoute | None = None
    events_problem = ""
    if (args.ndw or args.fetch_ndw) and route is not None:
        try:
            events = (
                parse_situations(args.ndw.read_bytes())
                if args.ndw
                else fetch_situations(ndw_opener)
            )
        except (OSError, SituationsUnavailable):
            events_problem = "the NDW traffic events are unavailable."
        else:
            if route.path:
                found = events_on_route(route, events)
            else:
                events_problem = "no route geometry, so events cannot be matched."
    print()
    print(
        "\n".join(
            describe_advice(advise(estimate, events=found, latest_arrival=latest))
        )
    )
    print()
    print("\n".join(describe_estimate(estimate)))
    if found is not None:
        print()
        print("\n".join(describe_events(found, clock)))
    if events_problem:
        print(f"\nProblem: {events_problem}")
    return 1 if estimate.problems or events_problem else 0


if __name__ == "__main__":
    raise SystemExit(main())
