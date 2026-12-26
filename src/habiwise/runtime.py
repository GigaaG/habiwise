"""Keep every configured source fresh, each on its own rhythm.

The scheduler only decides *when* a job runs. What a job requests, and how often
the provider may be asked, stays in the existing commands: they keep their own
cooldowns, request budgets and rate-limit pauses, and they keep them across
restarts. This module therefore adds no request of its own. A job that fails,
raises or is refused never stops another job.
"""

import contextlib
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from habiwise import _credentials

MAX_BACKOFF = timedelta(hours=1)
CONFIGURATION_BACKOFF = timedelta(hours=1)
"""Exit status 2 means a person has to fix a file or a key; asking again helps nobody."""
MESSAGE_LINES = 3
MESSAGE_LENGTH = 200


def always(_: datetime) -> bool:
    return True


@dataclass(frozen=True, slots=True)
class Job:
    """One source: `run` returns an exit status, 0 for success."""

    name: str
    every: timedelta
    run: Callable[[], tuple[int, str]]
    when: Callable[[datetime], bool] = always
    """A window in which the job is relevant, such as the commute hours."""
    after_success: Callable[[], timedelta] | None = None
    """Time to the next run after a success, when it depends on what the run found."""


@dataclass(slots=True)
class JobState:
    due: datetime
    failures: int = 0
    last_run: datetime | None = None
    last_status: int | None = None
    message: str = ""


@dataclass(slots=True)
class Scheduler:
    jobs: Sequence[Job]
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    watch: Callable[["Scheduler", str, int, str, datetime], None] | None = None
    """Told after every job (scheduler, name, status, message, time); may move other jobs."""
    states: dict[str, JobState] = field(init=False)

    def __post_init__(self) -> None:
        start = self.clock()
        self.states = {job.name: JobState(due=start) for job in self.jobs}

    def replace_jobs(self, jobs: Sequence[Job]) -> None:
        """Adopt a new job list; jobs that stay keep their schedule and failures."""
        start = self.clock()
        self.jobs = jobs
        self.states = {
            job.name: self.states.get(job.name) or JobState(due=start) for job in jobs
        }

    def run_due(self) -> list[tuple[str, int]]:
        """Run every due job once, in order, and return their names and statuses."""
        ran: list[tuple[str, int]] = []
        for job in self.jobs:
            state = self.states[job.name]
            now = self.clock()
            if now < state.due:
                continue
            if not _inside(job, now):
                state.due = now + timedelta(minutes=1)
                continue
            try:
                status, message = job.run()
            except Exception as error:  # isolate every source
                status, message = 1, f"{type(error).__name__} while refreshing."
            finished = self.clock()
            state.last_run, state.last_status = finished, status
            state.message = _short(message)
            if status == 0:
                state.failures = 0
                state.due = finished + _after_success(job)
            else:
                state.failures += 1
                state.due = finished + _backoff(job, status, state.failures)
            self._watched(job.name, status, message, finished)
            ran.append((job.name, status))
        return ran

    def _watched(self, name: str, status: int, message: str, now: datetime) -> None:
        if self.watch is None:
            return
        try:
            self.watch(self, name, status, message, now)
        except Exception:  # a broken observer never stops a source
            pass

    def report(self) -> list[dict[str, object]]:
        return [
            {
                "name": job.name,
                "lastRun": _iso(self.states[job.name].last_run),
                "ok": self.states[job.name].last_status in (None, 0),
                "failures": self.states[job.name].failures,
                "next": _iso(self.states[job.name].due),
                "message": self.states[job.name].message,
            }
            for job in self.jobs
        ]


def _after_success(job: Job) -> timedelta:
    if job.after_success is None:
        return job.every
    try:
        return max(timedelta(minutes=1), job.after_success())
    except Exception:  # a broken hook falls back to the normal rhythm
        return job.every


def _inside(job: Job, now: datetime) -> bool:
    try:
        return job.when(now)
    except Exception:  # a broken setting must not stop the others
        return False


def _backoff(job: Job, status: int, failures: int) -> timedelta:
    if status == 2:
        return max(job.every, CONFIGURATION_BACKOFF)
    return min(max(job.every, MAX_BACKOFF), job.every * (1 << min(failures, 6)))


def _iso(moment: datetime | None) -> str | None:
    return moment.astimezone(UTC).isoformat() if moment else None


def _short(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " ".join(lines[-MESSAGE_LINES:])[:MESSAGE_LENGTH]


def invoke(main: Callable[[list[str]], int], argv: Sequence[str]) -> tuple[int, str]:
    """Run a command-line entry point in this process and capture what it says.

    Output goes through the credential filter, so a key never reaches the report.
    """
    buffer = io.StringIO()
    status = 1
    with (
        _credentials.protected_output(),
        contextlib.redirect_stdout(buffer),
        contextlib.redirect_stderr(buffer),
    ):
        try:
            status = main(list(argv))
        except SystemExit as stop:
            status = stop.code if isinstance(stop.code, int) else 1
    return status, buffer.getvalue()
