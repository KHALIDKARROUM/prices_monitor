#!/usr/bin/env bash
# Start Price Monitor with one command: bash run.sh
#
# Works on Linux, macOS, WSL and Git Bash on Windows. It looks for a Python 3.11+
# that can create virtual environments. When there is none, it installs uv
# (https://docs.astral.sh/uv/) in your user folder and lets uv download a private
# Python for this project. Nothing is installed system-wide and no admin rights
# are needed. Extra arguments go to run.py (for example: bash run.sh --check).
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

exec "${PYTHON[@]}" "$ROOT_DIR/run.py" "$@"
