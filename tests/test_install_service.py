"""The generated service definitions; installing itself needs a real systemd or Windows."""

import importlib.util
import xml.etree.ElementTree as ET
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "install_service.py"


@pytest.fixture(scope="module")
def installer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("install_service", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_linux_unit_restarts_and_runs_as_the_user_not_root(
    installer: ModuleType,
) -> None:
    unit = installer.systemd_unit(
        Path("/opt/my habiwise/.venv/bin/python"),
        Path("/home/pi/.habiwise"),
        "pi",
        8780,
        Path("/opt/my habiwise"),
    )
    assert "User=pi" in unit and "Restart=on-failure" in unit
    assert "WantedBy=multi-user.target" in unit
    assert (
        "ExecStart='/opt/my habiwise/.venv/bin/python' -m habiwise.serve "
        "--home /home/pi/.habiwise\n"
    ) in unit
    assert "--port" not in unit
    assert "--port 9000" in installer.systemd_unit(
        Path("/p"), Path("/h"), "pi", 9000, Path("/r")
    )


def test_the_windows_task_is_valid_xml_even_with_special_characters(
    installer: ModuleType,
) -> None:
    xml = installer.windows_task(
        Path(r"C:\Habi & Co\.venv\Scripts\python.exe"),
        Path(r"C:\Users\Jan Jansen\.habiwise"),
        8780,
        Path(r"C:\Habi & Co"),
    )
    root = ET.fromstring(xml.split("?>", 1)[1])
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    command = root.find(".//t:Command", ns)
    arguments = root.find(".//t:Arguments", ns)
    assert command is not None and arguments is not None
    assert command.text == r"C:\Habi & Co\.venv\Scripts\python.exe"
    assert arguments.text == r'-m habiwise.serve --home "C:\Users\Jan Jansen\.habiwise"'
    assert root.find(".//t:RestartOnFailure", ns) is not None
    assert root.find(".//t:LogonTrigger", ns) is not None
