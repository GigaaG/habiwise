"""Measured Growatt production: check the connection, store it, compare it.

    python -m habiwise.growatt check
    python -m habiwise.growatt fetch HOME.toml
    python -m habiwise.growatt compare HOME.toml --solar solar.local.toml

`check` makes four requests (plant list, device list, today's energy and power) and says whether `fetch` can work.
`fetch` stores the last days (default 3) and makes about five requests on the
first run and one to three afterwards; it refuses to ask again within five
minutes, or after an error until the provider's wait has passed. `compare` makes no
request. Everything is read-only; the token is never printed or stored.
"""

import sys
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from habiwise import growatt, growatt_store, local_credentials
from habiwise._cli import SafeArgumentParser, bounded_whole_number
from habiwise.growatt import GrowattClient, GrowattUnavailable
from habiwise.growatt_store import StoreError
from habiwise.morning_studio import (
    DEFAULT_OUTPUT_DIR,
    IncompatibleSnapshot,
    load_home_forecast,
)
from habiwise.solar_forecast import (
    IntervalState,
    forecast_solar,
    weather_from_record,
)
from habiwise.solar_geometry import SolarGeometry
from habiwise.solar_installation import load_installation
from habiwise.startup import ConfigurationError, load_home_profile


def main(
    argv: list[str] | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    parser = SafeArgumentParser(description="Measured Growatt PV production.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("check", "Test the token and list the plant and its devices."),
        ("fetch", "Store recent measured production locally."),
        ("compare", "Compare stored production with the solar forecast."),
    ):
        command = sub.add_parser(name, description=text, help=text)
        if name != "check":
            command.add_argument("config", type=Path, help="Local household TOML")
            command.add_argument(
                "--store", type=Path, default=growatt_store.DEFAULT_PATH
            )
        if name == "check":
            command.add_argument("--plant-id")
        if name == "fetch":
            command.add_argument("--plant-id")
            command.add_argument(
                "--days",
                type=bounded_whole_number(1, growatt_store.MAX_DAYS),
                default=3,
                help="how many days to keep up to date (default 3)",
            )
        if name == "compare":
            command.add_argument("--solar", type=Path, required=True)
            command.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
            command.add_argument("--hourly", action="store_true")
        command.add_argument("--credentials", type=Path, help="default .local.env")
    args = parser.parse_args(argv)
    now = clock()
    try:
        if args.command == "compare":
            return _compare(args, now)
        token = growatt.load_token(args.credentials)
        if not token:
            print(growatt.MISSING_TOKEN_MESSAGE, file=sys.stderr)
            return 2
        client = GrowattClient(
            token,
            growatt.configured_server(),
            opener=opener,
            sleep=sleep or time.sleep,
        )
        if args.command == "check":
            return _check(client, args.plant_id, now)
        return _fetch(args, client, now)
    except local_credentials.CredentialFileError as error:
        print(f"Credential file problem: {error}", file=sys.stderr)
        return 2
    except ConfigurationError as error:
        print(f"Configuration error: {error}", file=sys.stderr)
        return 2
    except GrowattUnavailable as error:
        print(growatt.describe(error), file=sys.stderr)
        return 2 if error.reason in growatt.CONFIG_REASONS else 1
    except StoreError as error:
        print(str(error), file=sys.stderr)
        return 2
    except (IncompatibleSnapshot, ValueError, KeyError):
        print(
            "The stored snapshot or file is unreadable or from another version. "
            "It was left unchanged.",
            file=sys.stderr,
        )
        return 2


def _check(client: GrowattClient, plant_id: str | None, now: datetime) -> int:
    plants = client.plants()
    print(f"Connection works. Plants on this account: {len(plants)}.")
    if not plants:
        return 1
    shown = [p for p in plants[:3] if not plant_id or p.plant_id == plant_id]
    classic = False
    for plant in shown:
        devices = client.devices(plant.plant_id)
        print(f"Plant '{plant.name}' · {len(devices)} device(s)")
        for device in devices:
            kind = growatt.DEVICE_TYPES.get(device.type_id or 0, "unknown type")
            classic = classic or device.type_id == 1
            state = {True: "offline", False: "online", None: "state unknown"}[
                device.lost
            ]
            print(
                f"  {kind} · model {device.model or 'unknown'} · "
                f"serial …{device.serial_tail} · {state} · "
                f"last update {device.last_update or 'unknown'}"
            )
    if len(plants) > 1 and not plant_id:
        print("Several plants: pass --plant-id to fetch.")
    if not shown:
        return 1
    # The data `fetch` needs: ask for today only, and stop at the first refusal.
    target = shown[0].plant_id
    today = now.date()
    outcome = {"energy": "not tried", "power": "not tried"}
    try:
        rows = client.energy(target, today, today)
        outcome["energy"] = f"works ({len(rows)} day)"
        points = client.power(target, today)
        outcome["power"] = f"works ({len(points)} readings so far today)"
    except GrowattUnavailable as error:
        step = "energy" if outcome["energy"] == "not tried" else "power"
        outcome[step] = f"refused: {growatt.describe(error)}"
    print(f"Daily energy: {outcome['energy']}")
    print(f"Five-minute power: {outcome['power']}")
    if outcome["power"].startswith("works"):
        print("Next step: `fetch` can store production for this account.")
        return 0
    if classic:
        print(
            "Next step: this is a classic (type 1) inverter. The V1 token also offers "
            "per-inverter endpoints for it (one call per 5 minutes per device); "
            "support for them can be added without a password. A password login is "
            "not needed and not advised."
        )
    else:
        print("Next step: report this outcome; no password route is needed yet.")
    return 1


def _fetch(args: Any, client: GrowattClient, now: datetime) -> int:
    profile = load_home_profile(args.config)
    if profile is None:
        raise ConfigurationError("A [home] profile is needed for the local time zone.")
    report = growatt_store.fetch(
        client,
        args.store,
        now,
        profile.timezone,
        days=args.days,
        plant_id=args.plant_id,
    )
    if report.skipped == "blocked" and report.blocked_until:
        print(
            "Not asking Growatt before "
            f"{report.blocked_until.astimezone(profile.timezone):%Y-%m-%d %H:%M}"
            " (an earlier error)."
        )
        return 1
    if report.skipped == "recent":
        print("Growatt was asked less than five minutes ago; nothing requested.")
        return 0
    print(
        f"Requests: {report.requests} · energy days stored: {report.energy_days} · "
        f"power curves stored: {report.power_days}"
    )
    if report.stopped is not None:
        code = (
            f" (code {report.stopped.api_code})"
            if report.stopped.api_code is not None
            else ""
        )
        print(f"Stopped: {growatt.describe(report.stopped)}{code}", file=sys.stderr)
        if report.blocked_until:
            print(
                "Next request not before "
                f"{report.blocked_until.astimezone(profile.timezone):%Y-%m-%d %H:%M}.",
                file=sys.stderr,
            )
        return 1
    return 0


def _compare(args: Any, now: datetime) -> int:
    profile = load_home_profile(args.config)
    if profile is None or profile.coordinates is None:
        raise ConfigurationError("Comparison needs home coordinates.")
    installation = load_installation(args.solar)
    record, missing = load_home_forecast(args.output_dir, profile, now)
    weather = weather_from_record(record) if record else None
    timezone = profile.timezone
    forecast = forecast_solar(
        installation,
        SolarGeometry(profile.coordinates, timezone),
        weather,
        now,
        missing=missing or "not-refreshed",
    )
    stored = growatt_store.read(args.store)
    days: dict[date, list[tuple[datetime, float, float]]] = {}
    for item in forecast.intervals:
        if item.state is not IntervalState.ESTIMATED or item.expected is None:
            continue
        if item.end > now:
            continue
        measured = growatt_store.measured_wh(stored, item.start, item.end, timezone)
        if measured is None:
            continue
        local = item.start.astimezone(timezone)
        days.setdefault(local.date(), []).append(
            (local, measured, item.expected.ac_energy_wh)
        )
    print("Measured production (Growatt) against the solar forecast, same hours.")
    if not days:
        print(
            "No hour can be compared yet: it needs stored production for hours "
            "the stored weather covers (run fetch, and refresh Morning Studio)."
        )
        return 1
    for day in sorted(days):
        rows = days[day]
        measured = sum(row[1] for row in rows)
        expected = sum(row[2] for row in rows)
        ratio = f"{measured / expected:.0%}" if expected >= 1 else "n/a"
        print(
            f"\n{day} · {len(rows)} hour(s) compared · measured {measured / 1000:.2f} "
            f"kWh · forecast {expected / 1000:.2f} kWh · measured/forecast {ratio}"
        )
        if args.hourly:
            for local, hour_measured, hour_expected in rows:
                print(
                    f"  {local:%H:%M} · measured {hour_measured:.0f} Wh · "
                    f"forecast {hour_expected:.0f} Wh"
                )
        total = stored.energy_kwh.get(day)
        if total is not None:
            print(f"  Growatt daily total for the whole day: {total:.2f} kWh")
    print(
        "\nLimits: both sides are gross plant production, not household consumption "
        "or surplus. Past forecast hours are model estimates from the stored weather, "
        "so this tests the model, not an earlier forecast. A few days say little about "
        "accuracy; shading, snow and curtailment are not modelled."
    )
    return 0
