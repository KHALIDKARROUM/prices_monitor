"""Start Price Monitor with one command on Windows, macOS, or Linux."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
REQUIRED_MODULES = ("waitress", "argon2", "tzdata", "openpyxl", "mysql.connector", "apscheduler")


def venv_executable(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def choose_venv() -> Path:
    """Use .venv, or a per-system folder when .venv was made by another system.

    The same checkout can be started from Windows and from WSL, whose
    environments cannot share one folder.
    """
    primary = ROOT / ".venv"
    foreign_layout = primary / ("bin" if os.name == "nt" else "Scripts")
    if primary.exists() and not venv_executable(primary).exists() and foreign_layout.exists():
        return ROOT / f".venv-{platform.system().lower() or 'local'}"
    return primary


def venv_python() -> Path:
    """Create the project virtual environment when it is missing or broken."""
    if sys.version_info < (3, 11):
        raise RuntimeError("Python 3.11 or a newer version is required.")
    venv = choose_venv()
    executable = venv_executable(venv)
    if executable.exists():
        if subprocess.run([str(executable), "-c", ""], check=False, capture_output=True).returncode == 0:
            return executable
        print(f"The Python environment in {venv.name} no longer works; recreating it...")
    else:
        print("Creating the local Python environment...")
    subprocess.run([sys.executable, "-m", "venv", "--clear", str(venv)], check=True)
    if not executable.exists():
        raise RuntimeError("The local Python environment could not be created.")
    return executable


def dependencies_available(python: Path) -> bool:
    imports = "; ".join(f"import {name}" for name in REQUIRED_MODULES)
    return subprocess.run([str(python), "-c", imports], check=False, capture_output=True).returncode == 0


def ensure_dependencies(python: Path) -> None:
    if dependencies_available(python):
        return
    print("Installing application dependencies...")
    quiet_pip = {**os.environ, "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    subprocess.run([str(python), "-m", "pip", "install", "-q", "-e", "."], cwd=ROOT, check=True, env=quiet_pip)


def dotenv_value(key: str) -> str | None:
    """Read one setting from .env the way the application does (process environment first)."""
    if key in os.environ:
        return os.environ[key]
    path = ROOT / ".env"
    if not path.exists():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("export "):
            line = line[7:].lstrip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        if name.strip() == key:
            return value.strip().strip('"').strip("'")
    return None


def windows_port_taken(port: int) -> bool:
    """Under WSL, tell whether a Windows program already listens on the port.

    WSL forwards Windows' localhost to Linux only when Windows does not use
    the port itself, so such a port would show the other program instead.
    """
    try:
        if "microsoft" not in Path("/proc/version").read_text(encoding="utf-8").lower():
            return False
        listing = subprocess.run(
            ["netstat.exe", "-an", "-p", "TCP"], capture_output=True, timeout=10, check=False
        ).stdout.decode("ascii", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return False
    return any(
        # A listening socket has no remote end (remote port 0); the state word is translated.
        fields[1].endswith(f":{port}") and fields[2].endswith(":0")
        for fields in (line.split() for line in listing.splitlines())
        if len(fields) >= 4 and fields[0].upper() == "TCP"
    )


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return not windows_port_taken(port)


def choose_port(host: str, environment: dict[str, str]) -> int:
    """Use the configured port, or the first free one from 8080 when none is configured."""
    configured = dotenv_value("PRICE_MONITOR_PORT")
    if configured and configured.strip():
        port = int(configured)
        if not port_free(host, port):
            raise RuntimeError(
                f"Port {port} (set by PRICE_MONITOR_PORT) is already in use by another program. "
                "Stop that program or choose another port."
            )
        return port
    for port in range(8080, 8100):
        if port_free(host, port):
            environment["PRICE_MONITOR_PORT"] = str(port)
            return port
    raise RuntimeError("Ports 8080 to 8099 are all in use. Set PRICE_MONITOR_PORT to a free port.")


def main() -> int:
    sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify the local setup without starting the server")
    args = parser.parse_args()

    python = venv_python()
    ensure_dependencies(python)
    if args.check:
        print("Price Monitor is ready.")
        return 0

    environment = os.environ.copy()
    source_path = str(ROOT / "src")
    environment["PYTHONPATH"] = source_path + os.pathsep + environment.get("PYTHONPATH", "")
    host = (dotenv_value("PRICE_MONITOR_HOST") or "").strip() or "127.0.0.1"
    port = choose_port(host, environment)
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    if port != 8080:
        print(f"Port 8080 is busy; using port {port} instead.")
    print(f"Starting Price Monitor at http://{shown_host}:{port}  (Ctrl+C to stop)")
    try:
        return subprocess.run([str(python), "-m", "price_monitor.app"], cwd=ROOT, env=environment).returncode
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"Price Monitor could not start: {error}", file=sys.stderr)
        raise SystemExit(1)
