"""The CI guard that a mandatory platform test cannot hide behind a skip."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "verify_mandatory_tests.py"


def verifier() -> ModuleType:
    spec = importlib.util.spec_from_file_location("verify_mandatory_tests", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def report(tmp_path: Path, states: dict[str, str]) -> Path:
    """A JUnit report in pytest's own shape: `module::name` mapped to an outcome."""
    cases = []
    for key, state in states.items():
        file, name = key.split("::", 1)
        module = file.removesuffix(".py")
        inner = {
            "passed": "",
            "skipped": '<skipped type="pytest.skip" message="why"/>',
            "failed": '<failure message="boom"/>',
            "error": '<error message="boom"/>',
        }[state]
        cases.append(
            f'<testcase classname="tests.{module}" name="{name}">{inner}</testcase>'
        )
    path = tmp_path / "results.xml"
    path.write_text(f"<testsuites><testsuite>{''.join(cases)}</testsuite></testsuites>")
    return path


def everything(platform: str, **overrides: str) -> dict[str, str]:
    states = {name: "passed" for name in verifier().mandatory(platform)}
    return {**states, **overrides}


@pytest.mark.parametrize("platform", ["linux", "win32", "darwin"])
def test_a_report_with_every_mandatory_test_passing_is_accepted(
    tmp_path: Path, platform: str
) -> None:
    assert (
        list(verifier().problems(report(tmp_path, everything(platform)), platform))
        == []
    )


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        (
            "linux",
            "test_time_integrity.py::test_the_kernel_clock_can_be_read_without_changing_it",
        ),
        (
            "win32",
            "test_validation_procedure.py::test_the_station_must_match_exactly_including_case",
        ),
        (
            "win32",
            "test_network_isolation.py::test_powershell_runs_only_a_verified_fake_executable_script[fake-uv]",
        ),
        (
            "linux",
            "test_network_isolation.py::test_an_unauthorized_or_unguarded_child_is_refused_before_it_starts",
        ),
    ],
)
@pytest.mark.parametrize("state", ["skipped", "failed", "error"])
def test_a_mandatory_test_that_skipped_or_failed_is_rejected(
    tmp_path: Path, platform: str, name: str, state: str
) -> None:
    found = list(
        verifier().problems(
            report(tmp_path, everything(platform, **{name: state})), platform
        )
    )
    assert found and state in found[0] and name in found[0]


def test_a_mandatory_test_missing_from_the_report_is_rejected(tmp_path: Path) -> None:
    states = everything("win32")
    missing = "test_validation_procedure.py::test_the_station_must_match_exactly_including_case"
    del states[missing]
    found = list(verifier().problems(report(tmp_path, states), "win32"))
    assert found == [f"missing: {missing}"]


def test_a_skip_that_does_not_apply_to_the_platform_is_not_required(
    tmp_path: Path,
) -> None:
    """The adjtimex probe is skipped on Windows and the PowerShell tests on Linux."""
    windows = everything("win32")
    windows[
        "test_time_integrity.py::test_the_kernel_clock_can_be_read_without_changing_it"
    ] = "skipped"
    linux = everything("linux")
    linux[
        "test_validation_procedure.py::test_the_station_must_match_exactly_including_case"
    ] = "skipped"
    assert list(verifier().problems(report(tmp_path, windows), "win32")) == []
    assert list(verifier().problems(report(tmp_path, linux), "linux")) == []


# --- The generated C source of the native ABI check -------------------------------------------

ABI_SCRIPT = Path(__file__).parent.parent / "scripts" / "check_timex_abi.py"


def abi_check() -> ModuleType:
    spec = importlib.util.spec_from_file_location("check_timex_abi", ABI_SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_generated_c_source_has_whole_statements_with_escaped_newlines() -> None:
    """A real line break inside a printf literal once made the compiler fail."""
    module = abi_check()
    source: str = module.PROGRAM
    printed = [line for line in source.splitlines() if "printf(" in line]
    labels = ["size", "alignment", *module.FIELDS, "time"]
    assert len(printed) == len(labels)
    for label, line in zip(labels, printed, strict=True):
        # One statement per line: balanced quotes, a closed call, the C escape \n.
        assert line.count('"') == 2, line
        escape = chr(92) + "n"  # a backslash and an n, as C source spells a newline
        assert line.startswith(f'  printf("{label} %zu{escape}", '), line
        assert line.endswith(");"), line
    assert source.endswith("}\n") and "\r" not in source
    assert source.count("{") == source.count("}") == 1


def test_every_field_the_native_check_compares_exists_in_the_ctypes_mirror() -> None:
    from habiwise import time_integrity

    module = abi_check()
    for name in module.FIELDS:
        assert hasattr(time_integrity._Timex, name), name
    assert hasattr(time_integrity._Timex, "time_sec")
