"""Log in to Zonneplan and show or refresh a household energy snapshot.

`login` and `refresh` are explicit network operations. `show` reads only the
local cache and makes no request.
"""

import getpass
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from habiwise import _credentials, local_credentials
from habiwise._cli import REFUSED, SafeArgumentParser, bounded_whole_number
from habiwise._weather_cli import report_error, safe_label
from habiwise.energy import (
    EnergyReading,
    TariffInterval,
)
from habiwise.zonneplan_api import (
    ACCOUNTS,
    DEFAULT_OPENER,
    PROVIDER_TIMEZONE,
    Opener,
    RateLimited,
    TokenStore,
    ZonneplanClient,
    ZonneplanError,
    parse_households,
)
from habiwise.zonneplan_cache import (
    SECTIONS,
    ClockError,
    NotSelected,
    Section,
    State,
    StateError,
    StateFile,
    check_cooldown,
    is_due,
    record_rate_limit,
    refresh,
    state_file_path,
)

_GROUPS = {
    "meter": ("summary", "electricity"),
    "gas": ("gas",),
    "prices": ("electricity_tariffs", "gas_tariff"),
    "all": SECTIONS,
}
_NAMES = {
    "summary": "net power",
    "electricity": "electricity totals",
    "gas": "gas totals",
    "electricity_tariffs": "electricity prices",
    "gas_tariff": "gas price",
}


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _prompt_email() -> str:
    try:
        return input("Zonneplan account email: ").strip()
    except EOFError:
        raise ZonneplanError("Login is interactive. Run it in a terminal.") from None


def _prompt_otp() -> str:
    try:
        return getpass.getpass("Login code from the email (hidden): ").strip()
    except EOFError:
        raise ZonneplanError("Login is interactive. Run it in a terminal.") from None


# -- commands -----------------------------------------------------------------


def _select(client: ZonneplanClient, file: StateFile, number: int | None) -> int:
    households = parse_households(client.get(ACCOUNTS))
    if not households:
        print("No Zonneplan address group was found for this account.", file=sys.stderr)
        return 1
    if number is None and len(households) > 1:
        print("Several households were found. Choose one with --household N:")
        for index, household in enumerate(households, start=1):
            print(f"  {index}. {safe_label(household.label)}")
        return 1
    if number is not None and not 1 <= number <= len(households):
        print(f"There is no household {number}.", file=sys.stderr)
        return 1
    chosen = households[0 if number is None else number - 1]
    state = file.load()
    state.select(chosen)
    file.save(state)

    def found(value: object) -> str:
        return "found" if value else "not found"

    print(f"Selected household: {safe_label(chosen.label)}")
    print(
        f"  electricity contract {found(chosen.electricity_connection)}, "
        f"P1 meter {found(chosen.p1_connection)}, "
        f"gas contract {found(chosen.gas_connection)}, "
        f"P1 gas {found(chosen.p1_has_gas)}"
    )
    print("Run `refresh --section all` to fill the local cache.")
    return 0


def _login(
    client: ZonneplanClient,
    file: StateFile,
    credentials: Path | None,
    name: str,
    household: int | None,
) -> int:
    if credentials is None:
        print(
            f"Set {local_credentials.CREDENTIALS_FILE_ENV} to a file path: "
            "the login tokens need somewhere private to be stored.",
            file=sys.stderr,
        )
        return 1
    # Prove the file can be written before a code is requested, so a consumed
    # code can never end with tokens that have nowhere to go.
    local_credentials.update_values(credentials, {})
    email = _prompt_email()
    if "@" not in email:
        print("Enter the email address of the Zonneplan account.", file=sys.stderr)
        return 1
    challenge = client.request_otp(email, name)
    print("Zonneplan emailed a login code to that address.")
    client.submit_otp(challenge, _prompt_otp())
    print("Login succeeded. The tokens were saved to the private credential file.")
    return _select(client, file, household)


def _refresh(
    client: ZonneplanClient, file: StateFile, section: str, now: datetime
) -> int:
    result = refresh(client, file, _GROUPS[section], now)
    for outcome in result.outcomes:
        print(f"{_NAMES[outcome.section]}: {outcome.status}")
    if result.error is not None:
        report_error(result.error)
        return 1
    return 0


# -- show ---------------------------------------------------------------------


def _round(value: Decimal, places: int) -> str:
    return format(value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP), "f")


def _clock(instant: datetime) -> str:
    return instant.astimezone(PROVIDER_TIMEZONE).strftime("%Y-%m-%d %H:%M")


def _hours(start: datetime, end: datetime) -> str:
    """The interval as clock times, or with dates when it spans a day or more."""
    if end - start >= timedelta(hours=23):
        return f"{_clock(start)} to {_clock(end)}"
    first, last = (t.astimezone(PROVIDER_TIMEZONE) for t in (start, end))
    return f"{first:%H:%M}–{last:%H:%M}"


def _ago(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 120:
        return f"{minutes} min ago"
    return f"{minutes // 60} h ago" if minutes < 2880 else f"{minutes // 1440} d ago"


def _freshness(name: str, section: Section | None, now: datetime) -> str:
    if section is None:
        return "not fetched yet"
    state = "stale" if is_due(name, section, now, honor_gap=False) else "fresh"
    age = _ago(now - section.fetched_at)
    return f"fetched {_clock(section.fetched_at)} ({age}), {state}"


def _amount(reading: EnergyReading) -> str:
    places = {"W": 0, "kWh": 3, "m³": 3, "EUR": 2}[reading.unit.value]
    return f"{_round(reading.value, places)} {reading.unit.value}"


def _window(start: datetime, end: datetime) -> str:
    span = end - start
    if span <= timedelta(hours=25):
        return "day"
    return "month" if span <= timedelta(days=32) else "year"


def _describe(reading: EnergyReading) -> str:
    taxed = {None: "", True: " incl. tax", False: " excl. tax"}[reading.tax_included]
    return f"{reading.quantity.value}{taxed} {_amount(reading)}"


def _show_readings(title: str, name: str, state: State, now: datetime) -> list[str]:
    section = state.sections.get(name)
    lines = [f"{title}: {_freshness(name, section, now)}"]
    if section is None:
        return lines
    if not section.readings:
        return [*lines, "  unavailable: Zonneplan returned no values"]
    periods: dict[tuple[datetime, datetime], list[EnergyReading]] = {}
    for reading in section.readings:
        if reading.measured_at is not None:
            age = _ago(now - reading.measured_at)
            measured = _clock(reading.measured_at)
            lines.append(f"  {_amount(reading)}, measured {measured} ({age})")
        elif reading.period_start is not None and reading.period_end is not None:
            key = (reading.period_start, reading.period_end)
            periods.setdefault(key, []).append(reading)
    for (start, end), readings in periods.items():
        text = "; ".join(_describe(reading) for reading in readings)
        lines.append(f"  {_window(start, end)} from {_clock(start)}: {text}")
    return lines


def _price(tariff: TariffInterval) -> str:
    including, excluding = (
        "unavailable" if price is None else _round(price, 4)
        for price in (tariff.price_including_tax, tariff.price_excluding_tax)
    )
    unit = f"{tariff.currency}/{tariff.unit.value}"
    return f"{including} / {excluding} {unit} (incl. / excl. tax)"


def _extremes(label: str, tariffs: Sequence[TariffInterval]) -> str | None:
    priced = [t for t in tariffs if t.price_including_tax is not None]
    if not priced:
        return None
    low = min(priced, key=lambda t: t.price_including_tax or Decimal(0))
    high = max(priced, key=lambda t: t.price_including_tax or Decimal(0))
    return (
        f"  {label}: lowest {_round(low.price_including_tax or Decimal(0), 4)} "
        f"{_hours(low.start, low.end)}, highest "
        f"{_round(high.price_including_tax or Decimal(0), 4)} "
        f"{_hours(high.start, high.end)} (incl. tax, {len(priced)} intervals)"
    )


def _show_prices(
    title: str, name: str, state: State, now: datetime, *, ahead: bool
) -> list[str]:
    section = state.sections.get(name)
    lines = [f"{title}: {_freshness(name, section, now)}"]
    if section is None:
        return lines
    ordered = sorted(section.tariffs, key=lambda tariff: tariff.start)
    current = next((t for t in ordered if t.covers(now)), None)
    if current is None:
        return [*lines, "  unavailable: no cached interval covers the current time"]
    lines.append(f"  now {_hours(current.start, current.end)}: {_price(current)}")
    upcoming = [t for t in ordered if t.start >= current.end]
    if upcoming:
        following = upcoming[0]
        lines.append(
            f"  next {_hours(following.start, following.end)}: {_price(following)}"
        )
    if ahead:
        today = now.astimezone(PROVIDER_TIMEZONE).date()
        tomorrow = today + timedelta(days=1)

        def on(day: date) -> list[TariffInterval]:
            return [
                t
                for t in upcoming
                if t.start.astimezone(PROVIDER_TIMEZONE).date() == day
            ]

        lines += [
            line
            for line in (
                _extremes("rest of today", on(today)),
                _extremes("tomorrow", on(tomorrow)) or "  tomorrow: not published yet",
            )
            if line
        ]
    return lines


def _show_sustainability(state: State, now: datetime) -> list[str]:
    title = "Sustainability score (provider-reported; not a verified carbon intensity)"
    section = state.sections.get("electricity_tariffs")
    scores = section.sustainability if section else ()
    current = next((score for score in scores if score.start <= now < score.end), None)
    if current is None:
        return [title, "  unavailable: no cached score covers the current time"]
    return [
        title,
        f"  now {_hours(current.start, current.end)}: "
        f"{_round(current.value, 0)} {current.unit}",
    ]


def _show(file: StateFile, now: datetime) -> int:
    state = file.load()
    selection = state.selection
    if selection is None:
        print("No Zonneplan snapshot yet. Run `login`, then `refresh --section all`.")
        if state.blocked_until is not None and now < state.blocked_until:
            print(f"Zonneplan asked for a pause until {_clock(state.blocked_until)}.")
        return 1
    lines = [
        f"Zonneplan energy snapshot from the local cache, {_clock(now)} "
        f"({PROVIDER_TIMEZONE.key} time)"
    ]
    lines += _show_readings("Net power", "summary", state, now)
    lines += _show_readings(
        "Electricity totals (windows overlap)", "electricity", state, now
    )
    if selection.p1_has_gas:
        lines += _show_readings("Gas totals (windows overlap)", "gas", state, now)
    lines += _show_prices(
        "Electricity prices", "electricity_tariffs", state, now, ahead=True
    )
    if selection.gas_connection:
        lines += _show_prices("Gas price", "gas_tariff", state, now, ahead=False)
    lines += _show_sustainability(state, now)
    if state.blocked_until is not None and now < state.blocked_until:
        lines.append(
            f"Zonneplan asked for a pause until {_clock(state.blocked_until)}."
        )
    print("\n".join(lines))
    return 0


def _remember_pause(file: StateFile, error: RateLimited, now: datetime) -> None:
    try:
        record_rate_limit(file, error, now)
    except (StateError, local_credentials.CredentialFileError) as problem:
        print(f"The pause could not be recorded: {problem}", file=sys.stderr)


# -- entry point --------------------------------------------------------------


def main(
    argv: Sequence[str] | None = None,
    *,
    opener: Opener | None = None,
    now: Callable[[], datetime] = _utc_now,
) -> int:
    with _credentials.protected_output():
        return _main(argv, opener, now)


def _main(
    argv: Sequence[str] | None, opener: Opener | None, now: Callable[[], datetime]
) -> int:
    parser = SafeArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    login = commands.add_parser("login", help="Log in with an emailed code (network)")
    login.add_argument(
        "--installation-name",
        required=True,
        help="Name shown in your Zonneplan account, e.g. 'Habiwise Raspberry Pi'",
    )
    login.add_argument(
        "--household",
        type=bounded_whole_number(1, 99),
        help="Household number when the account has several",
    )
    select = commands.add_parser(
        "select", help="Choose the household (network, one request)"
    )
    select.add_argument("--household", type=bounded_whole_number(1, 99))
    commands.add_parser("show", help="Show the cached snapshot (no network)")
    refresh_parser = commands.add_parser(
        "refresh", help="Fetch sections that are due (network)"
    )
    refresh_parser.add_argument("--section", choices=tuple(_GROUPS), required=True)
    args = parser.parse_args(argv)

    file = StateFile(state_file_path())
    try:
        if args.command == "show":
            return _show(file, now())
        # Every network command honors a pause that Zonneplan asked for, before
        # it prompts, writes or sends anything.
        check_cooldown(file, now())
        credentials = local_credentials.credentials_file()
        client = ZonneplanClient(
            TokenStore(credentials),
            opener=opener or DEFAULT_OPENER,
            now=now,
        )
        if args.command == "login":
            name = args.installation_name
            if (
                not name
                or name != name.strip()
                or not name.isprintable()
                or len(name) > 100
            ):
                parser.fail(
                    "Invalid installation name. Use 1–100 printable characters."
                )
            return _login(client, file, credentials, name, args.household)
        if args.command == "select":
            return _select(client, file, args.household)
        return _refresh(client, file, args.section, now())
    except ClockError as error:
        report_error(error)
        return REFUSED
    except RateLimited as error:
        report_error(error)
        _remember_pause(file, error, now())
        return 1
    except (
        ZonneplanError,
        NotSelected,
        StateError,
        local_credentials.CredentialFileError,
    ) as error:
        report_error(error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
