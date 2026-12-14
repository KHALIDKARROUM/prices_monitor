#!/usr/bin/env bash
# Start Price Monitor with one command: bash run.sh
#
# Works on Linux, macOS, WSL and Git Bash on Windows. It looks for a Python 3.11+
# that can create virtual environments. When there is none, it installs uv
# (https://docs.astral.sh/uv/) in your user folder and lets uv download a private
# Python for this project. Nothing is installed system-wide and no admin rights
# are needed. Use bash run.sh --check to set up without starting the server.
set -eu

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

MIN_MINOR=11
UV_PYTHON_VERSION=3.12

say() { printf '%s\n' "$*"; }
fail() { printf 'Price Monitor could not start: %s\n' "$*" >&2; exit 1; }

# True when "$@" runs a Python 3.11+ that has the venv and ensurepip modules.
python_ok() {
  "$@" -c "import sys, venv, ensurepip; sys.exit(0 if sys.version_info >= (3, $MIN_MINOR) else 1)" >/dev/null 2>&1
}

find_python() {
  local candidate
  for candidate in python3.14 python3.13 python3.12 python3.11 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 && python_ok "$candidate"; then
      PYTHON=("$candidate")
      return 0
    fi
  done
  # The Windows launcher, when bash runs on Windows (Git Bash, MSYS2, Cygwin).
  if command -v py >/dev/null 2>&1 && python_ok py -3; then
    PYTHON=(py -3)
    return 0
  fi
  return 1
}

find_uv() {
  local candidate
  for candidate in uv "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" "$HOME/.local/bin/uv.exe"; do
    if command -v "$candidate" >/dev/null 2>&1 || [ -x "$candidate" ]; then
      UV="$candidate"
      return 0
    fi
  done
  return 1
}

install_uv() {
  say "No Python 3.$MIN_MINOR+ with virtual environment support was found."
  say "Installing uv in your user folder to download one for this project..."
  case "$(uname -s)" in
    MINGW*|MSYS*|CYGWIN*)
      command -v powershell.exe >/dev/null 2>&1 || command -v powershell >/dev/null 2>&1 \
        || fail "PowerShell is needed to install uv. Install Python $UV_PYTHON_VERSION from https://www.python.org/downloads/ and run this again."
      powershell -NoProfile -ExecutionPolicy ByPass -Command "irm https://astral.sh/uv/install.ps1 | iex" ;;
    *)
      if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
      elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://astral.sh/uv/install.sh | env UV_NO_MODIFY_PATH=1 sh
      else
        fail "curl or wget is needed to download Python. Install one of them, or Python $UV_PYTHON_VERSION, and run this again."
      fi ;;
  esac
  find_uv || fail "uv was installed but could not be found. Open a new terminal and run this again."
}

PYTHON=()
if ! find_python; then
  find_uv || install_uv
  UV_PY="$("$UV" python find --managed-python "$UV_PYTHON_VERSION" 2>/dev/null || true)"
  if [ -z "$UV_PY" ] || ! python_ok "$UV_PY"; then
    say "Downloading Python $UV_PYTHON_VERSION for this project (only the first time)..."
    "$UV" python install "$UV_PYTHON_VERSION" >/dev/null 2>&1 \
      || fail "Python $UV_PYTHON_VERSION could not be downloaded. Check the internet connection and run this again."
    UV_PY="$("$UV" python find --managed-python "$UV_PYTHON_VERSION" 2>/dev/null || "$UV" python find "$UV_PYTHON_VERSION")"
  fi
  python_ok "$UV_PY" || fail "the Python at $UV_PY cannot create virtual environments."
  PYTHON=("$UV_PY")
fi

# The rest of the launcher runs in Python, read from this file.
exec "${PYTHON[@]}" - "$@" <<'PY'
# Launcher: create the environment, install dependencies, pick a port, start the server.

from __future__ import annotations

import argparse
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys


ROOT = Path.cwd()  # run.sh starts this in the project folder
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
    parser = argparse.ArgumentParser(prog="bash run.sh", description="Start Price Monitor.")
    parser.add_argument("--check", action="store_true", help="verify the local setup without starting the server")
    args = parser.parse_args(sys.argv[1:])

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
PY
