"""Bring the settings of an existing checkout into the household folder.

Copies the known setting files from another folder, never overwrites a file that is
already in the household folder, and reports file names only, never a value. The
Zonneplan login is not copied: two copies of one login would drift apart when either
one refreshes it, so sign in once again in the household folder instead.
"""

from pathlib import Path

from habiwise import home_jobs, local_credentials

PRIVATE = (
    ".local.env",
    home_jobs.HOUSEHOLD,
    f"{home_jobs.HOUSEHOLD}.home.local.json",  # the cached address lookup
    home_jobs.PLANNING,
    home_jobs.SOLAR,
    home_jobs.NEWS,
    home_jobs.COMMUTE,
    home_jobs.ROUTINES,
    home_jobs.RADAR,
    home_jobs.SETTINGS,
)


def import_settings(source: Path, home: Path) -> tuple[list[str], list[str]]:
    """Return the names copied and the names left alone because they already exist."""
    copied: list[str] = []
    kept: list[str] = []
    if source.resolve() == home.resolve():
        return copied, kept
    for name in PRIVATE:
        original = source / name
        if not original.is_file():
            continue
        target = home / name
        if target.exists():
            kept.append(name)
            continue
        local_credentials.write_private_text(
            target, original.read_text(encoding="utf-8")
        )
        copied.append(name)
    return copied, kept
