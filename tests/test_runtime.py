"""The scheduler's rhythm, isolation and backoff, and the jobs of a household folder."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from habiwise import home_jobs, runtime
from habiwise.runtime import Job, Scheduler

START = datetime(2026, 12, 28, 7, 0, tzinfo=UTC)


class Clock:
    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        return self.now


def job(
    name: str, results: list[tuple[int, str]], every: int = 10, **kw: object
) -> Job:
    calls = iter(results)
    return Job(name, timedelta(minutes=every), lambda: next(calls), **kw)  # type: ignore[arg-type]


def test_each_job_runs_on_its_own_rhythm() -> None:
    clock = Clock()
    fast, slow = job("fast", [(0, "")] * 9, 5), job("slow", [(0, "")] * 9, 30)
    scheduler = Scheduler([fast, slow], clock)
    assert [n for n, _ in scheduler.run_due()] == ["fast", "slow"]
    clock.now += timedelta(minutes=5)
    assert [n for n, _ in scheduler.run_due()] == ["fast"]
    clock.now += timedelta(minutes=25)
    assert [n for n, _ in scheduler.run_due()] == ["fast", "slow"]


def test_a_failing_or_raising_job_never_stops_the_others() -> None:
    clock = Clock()

    def explode() -> tuple[int, str]:
        raise RuntimeError("secret-token-123")

    scheduler = Scheduler(
        [Job("bad", timedelta(minutes=5), explode), job("good", [(0, "ok")])], clock
    )
    assert scheduler.run_due() == [("bad", 1), ("good", 0)]
    report = {item["name"]: item for item in scheduler.report()}
    assert report["good"]["ok"] is True and report["bad"]["ok"] is False
    assert "secret-token-123" not in str(report)


def test_failures_back_off_within_bounds_and_success_resets() -> None:
    clock = Clock()
    results = [(1, "x")] * 12 + [(0, "")]
    scheduler = Scheduler([job("w", results, 15)], clock)
    gaps = []
    for _ in range(8):
        scheduler.run_due()
        gaps.append(scheduler.states["w"].due - clock.now)
        clock.now = scheduler.states["w"].due
    assert gaps == sorted(gaps)
    assert max(gaps) == runtime.MAX_BACKOFF
    assert min(gaps) >= timedelta(minutes=30)


def test_configuration_errors_wait_an_hour() -> None:
    clock = Clock()
    scheduler = Scheduler([job("w", [(2, "bad file")], 5)], clock)
    scheduler.run_due()
    assert scheduler.states["w"].due - clock.now == runtime.CONFIGURATION_BACKOFF


def test_a_job_outside_its_window_waits_and_a_broken_window_means_no() -> None:
    clock = Clock()
    closed = job("c", [(0, "")], when=lambda now: False)
    broken = job("b", [(0, "")], when=lambda now: 1 / 0 > 0)
    scheduler = Scheduler([closed, broken], clock)
    assert scheduler.run_due() == []
    assert scheduler.states["c"].due == clock.now + timedelta(minutes=1)


def test_replacing_jobs_keeps_the_schedule_of_the_ones_that_stay() -> None:
    clock = Clock()
    scheduler = Scheduler([job("a", [(0, "")] * 3)], clock)
    scheduler.run_due()
    scheduler.replace_jobs([job("a", [(0, "")]), job("b", [(0, "")])])
    assert [n for n, _ in scheduler.run_due()] == ["b"]


def test_invoke_captures_output_and_exit_status() -> None:
    def main(argv: list[str]) -> int:
        print("hello", *argv)
        raise SystemExit(3)

    assert runtime.invoke(main, ["x"]) == (3, "hello x\n")


# -- the jobs of a household folder ------------------------------------------


@pytest.fixture(autouse=True)
def no_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HABIWISE_CREDENTIALS_FILE", str(tmp_path / ".local.env"))
    monkeypatch.setenv("HABIWISE_ZONNEPLAN_STATE", str(tmp_path / "zp.json"))
    for name in (
        "HABIWISE_GROWATT_TOKEN",
        "HABIWISE_KNMI_OPEN_DATA_API_KEY",
        "HABIWISE_HERE_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)


def names(home: Path) -> list[str]:
    return [item.name for item in home_jobs.build_jobs(home)]


def test_nothing_runs_without_a_household_file(tmp_path: Path) -> None:
    assert names(tmp_path) == []


def test_only_what_is_set_up_runs(tmp_path: Path) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    assert names(tmp_path) == ["weather", "snapshot"]
    (tmp_path / home_jobs.NEWS).write_text("")
    (tmp_path / ".local.env").write_text("HABIWISE_GROWATT_TOKEN=abcdef0123456789\n")
    assert names(tmp_path) == ["growatt", "weather", "news", "snapshot"]


def test_commute_needs_explicit_opt_in_and_a_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    (tmp_path / home_jobs.COMMUTE).write_text("")
    monkeypatch.setenv("HABIWISE_HERE_API_KEY", "k")
    assert "commute" not in names(tmp_path)
    (tmp_path / home_jobs.SETTINGS).write_text("[sources]\ncommute = true\n")
    assert "commute" in names(tmp_path)
    monkeypatch.delenv("HABIWISE_HERE_API_KEY")
    assert "commute" not in names(tmp_path)


def test_waste_runs_twice_a_day_once_there_is_a_dutch_address(tmp_path: Path) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    assert "waste" not in names(tmp_path)
    (tmp_path / home_jobs.HOUSEHOLD).write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        '[home.address]\npostal_code = "1234AB"\nhouse_number = 5\n'
    )
    assert "waste" in names(tmp_path)
    (tmp_path / home_jobs.SETTINGS).write_text("[sources]\nwaste = false\n")
    assert "waste" not in names(tmp_path)
    assert home_jobs.EVERY["waste"] >= timedelta(hours=12)


def test_a_source_can_be_switched_off(tmp_path: Path) -> None:
    (tmp_path / home_jobs.HOUSEHOLD).write_text("[home]\n")
    (tmp_path / home_jobs.SETTINGS).write_text("[sources]\nweather = false\n")
    assert names(tmp_path) == ["snapshot"]
    (tmp_path / home_jobs.SETTINGS).write_text("not toml [")
    assert names(tmp_path) == ["weather", "snapshot"]


def test_rhythms_never_beat_the_provider_limits() -> None:
    assert home_jobs.EVERY["weather"] >= timedelta(minutes=15)
    assert home_jobs.EVERY["news"] >= timedelta(minutes=30)
    assert home_jobs.EVERY["radar"] >= timedelta(minutes=5)
    assert home_jobs.EVERY["growatt"] >= timedelta(minutes=5)
    assert home_jobs.EVERY["commute"] >= timedelta(minutes=10)


def test_the_snapshot_job_is_a_real_offline_run(tmp_path: Path) -> None:
    """Run it for real: a household without sources still gets a snapshot."""
    (tmp_path / home_jobs.HOUSEHOLD).write_text(
        '[home]\ncountry_code = "NL"\ntimezone = "Europe/Amsterdam"\n'
        "[home.coordinates]\nlatitude = 52.1\nlongitude = 5.2\n"
    )
    snapshot = [j for j in home_jobs.build_jobs(tmp_path) if j.name == "snapshot"][0]
    status, _ = snapshot.run()
    assert status == 0
    assert (tmp_path / home_jobs.DATA / "live.local.json").is_file()


def test_importing_an_existing_checkout_copies_names_only_and_overwrites_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from habiwise import serve

    old, home = tmp_path / "old", tmp_path / "home"
    old.mkdir()
    home.mkdir()
    (old / ".local.env").write_text("HABIWISE_GROWATT_TOKEN=secret-value\n")
    (old / home_jobs.SOLAR).write_text("[solar]\n")
    (old / "zonneplan.local.json").write_text("{}")
    (home / home_jobs.SOLAR).write_text("[mine]\n")

    assert serve.main(["--home", str(home), "--import-from", str(old)]) == 0
    shown = capsys.readouterr().out
    assert "secret-value" not in shown
    assert "Copied: .local.env" in shown and f"Kept (already in {home}): " in shown
    assert (home / ".local.env").read_text() == "HABIWISE_GROWATT_TOKEN=secret-value\n"
    assert (home / home_jobs.SOLAR).read_text() == "[mine]\n"  # never overwritten
    assert not (home / "zonneplan.local.json").exists()  # sign in again instead
