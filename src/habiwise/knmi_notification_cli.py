"""Preview or listen to one explicitly authorized KNMI MQTT session."""

import argparse
import json
import os
from collections.abc import Sequence

from habiwise import _credentials
from habiwise import knmi_notifications as knmi
from habiwise._weather_cli import report_error


def _emit(record: dict[str, object]) -> None:
    print(json.dumps(record), flush=True)


def main(argv: Sequence[str] | None = None) -> int:
    with _credentials.protected_output():
        return _main(argv)


def _main(argv: Sequence[str] | None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--live", action="store_true", help="Authorize one MQTT connection."
    )
    parser.add_argument("--client-id", help="Stable local diagnostic UUID4 for --live.")
    parser.add_argument(
        "--seconds", type=int, default=1800, help="Session duration, 1–1800 seconds."
    )
    parser.add_argument(
        "--max-messages", type=int, default=3, help="Stop after 1–100 deliveries."
    )
    args = parser.parse_args(argv)
    try:
        limits = knmi.SessionLimits(args.seconds, args.max_messages)
        if args.live:
            knmi.receive(
                limits,
                args.client_id or "",
                os.environ.get(knmi.API_KEY_ENV, ""),
                _emit,
            )
        else:
            _emit(
                {
                    "status": "preview",
                    "endpoint": f"wss://{knmi.HOST}:{knmi.PORT}{knmi.WEBSOCKET_PATH}",
                    "mqtt_version": 5,
                    "topics": knmi.TOPICS,
                    "requested_qos": 1,
                    "clean_start": True,
                    "session_expiry_seconds": 0,
                    "seconds": limits.seconds,
                    "max_messages": limits.messages,
                }
            )
    except knmi.NotificationError as error:
        report_error(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
