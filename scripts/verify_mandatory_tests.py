"""Fail unless the platform-specific tests that must run on this runner passed.

    python scripts/verify_mandatory_tests.py pytest-results.xml

A green pytest run can hide a skipped test: the Linux-only `adjtimex` probe is
skipped on Windows, and the PowerShell helper tests skip where Windows PowerShell
or its execution policy is missing. A skip is acceptable where the test does not
apply, but not where it is mandatory. This reads the JUnit report that pytest wrote
and requires every mandatory test for the current platform to be present and to
have passed, with no skip, failure or error. It reads only a local file.
"""

import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

EVERYWHERE = (
    "test_network_isolation.py::test_the_wrapper_verifies_isolation_then_runs_a_target",
    "test_network_isolation.py::test_an_unauthorized_or_unguarded_child_is_refused_before_it_starts",
    "test_network_isolation.py::test_a_permitted_child_starts_guarded_even_if_its_environment_tries_to_disable_that",
    "test_network_isolation.py::test_a_violation_hidden_by_a_child_with_a_reduced_environment_fails_the_run[omitted]",
    "test_network_isolation.py::test_a_violation_in_a_grandchild_started_without_a_log_fails_the_run",
    "test_network_isolation.py::test_an_interpreter_that_cannot_establish_the_log_does_not_run_at_all[missing]",
    "test_time_integrity.py::test_the_timex_layout_matches_the_64_bit_linux_abi",
)
LINUX = (
    "test_time_integrity.py::test_the_kernel_clock_can_be_read_without_changing_it",
)
WINDOWS = (
    "test_validation_procedure.py::test_the_station_must_match_exactly_including_case",
    "test_validation_procedure.py::test_the_identical_station_is_still_accepted_in_any_case",
    "test_validation_procedure.py::test_the_documented_example_accepts_the_preview_order_of_parameters",
    "test_validation_procedure.py::test_a_different_group_is_never_requested",
    "test_network_isolation.py::test_powershell_runs_only_a_verified_fake_executable_script[fake-uv]",
)


def mandatory(platform: str) -> tuple[str, ...]:
    if platform.startswith("linux"):
        return EVERYWHERE + LINUX
    if platform == "win32":
        return EVERYWHERE + WINDOWS
    return EVERYWHERE


def outcomes(report: Path) -> dict[str, str]:
    """Map `file::test[id]` to passed, skipped, failed or error."""
    result: dict[str, str] = {}
    for case in ET.parse(report).getroot().iter("testcase"):
        module = (case.get("classname") or "").split(".")[-1]
        name = f"{module}.py::{case.get('name')}"
        state = "passed"
        for child in case:
            if child.tag in ("skipped", "failure", "error"):
                state = {"skipped": "skipped", "failure": "failed"}.get(
                    child.tag, "error"
                )
        result[name] = state
    return result


def problems(report: Path, platform: str) -> Iterable[str]:
    found = outcomes(report)
    for name in mandatory(platform):
        # Parametrized tests are named `test[id]`; a bare name matches all variants.
        matches = [state for key, state in found.items() if key.startswith(name)]
        if not matches:
            yield f"missing: {name}"
        elif any(state != "passed" for state in matches):
            yield f"{sorted(set(matches) - {'passed'})[0]}: {name}"


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    report = Path(arguments[0])
    failures = list(problems(report, sys.platform))
    for failure in failures:
        print(f"Mandatory platform test not satisfied: {failure}", file=sys.stderr)
    if failures:
        return 1
    print(
        f"All {len(mandatory(sys.platform))} mandatory tests for {sys.platform}"
        " ran and passed."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
