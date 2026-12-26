"""Make Habiwise start by itself: a systemd service on Linux or a task on Windows.

Run it from a checkout after `uv sync --locked` (add `--extra radar` for the rain
radar). It writes nothing outside the user's own service settings, asks for no
network and keeps no secret: the household folder holds the keys and is created
private. `--print` shows what would be installed and changes nothing.

    python scripts/install_service.py --print
    python scripts/install_service.py            # Linux: asks for sudo once
    python scripts/install_service.py --uninstall
"""

import argparse
import getpass
import os
import shlex
import subprocess
import sys
from pathlib import Path
from xml.sax.saxutils import escape

NAME = "habiwise"
DEFAULT_PORT = 8780
ROOT = Path(__file__).resolve().parents[1]


def systemd_unit(python: Path, home: Path, user: str, port: int, root: Path) -> str:
    """A system unit that runs as `user` and restarts on failure."""
    command = " ".join(
        shlex.quote(part)
        for part in (str(python), "-m", "habiwise.serve", "--home", str(home))
        + (("--port", str(port)) if port != DEFAULT_PORT else ())
    )
    return f"""[Unit]
Description=Habiwise home service
Wants=network-online.target time-sync.target
After=network-online.target time-sync.target

[Service]
User={user}
WorkingDirectory={root}
ExecStart={command}
Restart=on-failure
RestartSec=10
TimeoutStopSec=90
NoNewPrivileges=true
PrivateTmp=true

[Install]
WantedBy=multi-user.target
"""


def windows_task(python: Path, home: Path, port: int, root: Path) -> str:
    """A task that starts at sign-in and restarts every minute if it stops."""
    arguments = f'-m habiwise.serve --home "{home}"'
    if port != DEFAULT_PORT:
        arguments += f" --port {port}"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
  </Settings>
  <Actions Context="Author"><Exec>
    <Command>{escape(str(python))}</Command>
    <Arguments>{escape(arguments)}</Arguments>
    <WorkingDirectory>{escape(str(root))}</WorkingDirectory>
  </Exec></Actions>
</Task>
"""


def checkout_python(root: Path) -> Path:
    windows = root / ".venv" / "Scripts" / "python.exe"
    return windows if sys.platform == "win32" else root / ".venv" / "bin" / "python"


def _run(command: list[str]) -> None:
    print("+ " + " ".join(shlex.quote(part) for part in command))
    subprocess.run(command, check=True)  # noqa: S603


def install_linux(unit: str) -> None:
    if not Path("/run/systemd/system").is_dir():
        raise SystemExit("This system does not run systemd; start Habiwise by hand.")
    target = Path(f"/etc/systemd/system/{NAME}.service")
    staged = Path(f"/tmp/{NAME}.service.{os.getpid()}")
    staged.write_text(unit, encoding="utf-8")
    try:
        _run(["sudo", "install", "-m", "644", str(staged), str(target)])
    finally:
        staged.unlink(missing_ok=True)
    _run(["sudo", "systemctl", "daemon-reload"])
    _run(["sudo", "systemctl", "enable", "--now", NAME])


def install_windows(xml: str) -> None:
    staged = Path(os.environ.get("TEMP", ".")) / f"{NAME}-task.xml"
    staged.write_text(xml, encoding="utf-16")
    try:
        _run(["schtasks", "/Create", "/TN", NAME, "/XML", str(staged), "/F"])
    finally:
        staged.unlink(missing_ok=True)
    _run(["schtasks", "/Run", "/TN", NAME])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path.home() / ".habiwise")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--print", action="store_true", dest="show")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)
    python = checkout_python(ROOT)
    home = args.home.expanduser().resolve()
    if sys.platform == "win32":
        text = windows_task(python, home, args.port, ROOT)
    else:
        text = systemd_unit(python, home, getpass.getuser(), args.port, ROOT)
    if args.show:
        print(text)
        return 0
    if args.uninstall:
        if sys.platform == "win32":
            _run(["schtasks", "/Delete", "/TN", NAME, "/F"])
        else:
            _run(["sudo", "systemctl", "disable", "--now", NAME])
            _run(["sudo", "rm", f"/etc/systemd/system/{NAME}.service"])
        print(f"Removed. Your private files stay in {home}.")
        return 0
    if not python.is_file():
        print("Run `uv sync --locked` in the checkout first.", file=sys.stderr)
        return 1
    home.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        home.chmod(0o700)
    if sys.platform == "win32":
        install_windows(text)
        print(
            "Allow phones on your home network (run once, as administrator):\n"
            f'  netsh advfirewall firewall add rule name="Habiwise" dir=in '
            f"action=allow protocol=TCP localport={args.port} profile=private"
        )
    else:
        install_linux(text)
    print(
        f"Habiwise starts by itself now. Pair a phone with: {python} -m "
        "habiwise.serve --pair"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
