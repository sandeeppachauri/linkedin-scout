#!/usr/bin/env bash
# Bootstrap-once runner: creates a venv in the data dir, installs Playwright, then runs a script.
# Usage: run.sh <job_hunt|post_search> [args...]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
HOME_DIR="${LINKEDIN_SCOUT_HOME:-$HOME/.linkedin-scout}"
VENV="$HOME_DIR/.venv"
mkdir -p "$HOME_DIR"
if [ ! -x "$VENV/bin/python" ]; then
  echo "First run: creating $VENV and installing Playwright (one time)..."
  python3 -m venv "$VENV"
  "$VENV/bin/pip" install -q -r "$HERE/../requirements.txt"
  "$VENV/bin/python" -m playwright install chromium
fi
SCRIPT="${1:?usage: run.sh <job_hunt|post_search> [args]}"; shift
exec "$VENV/bin/python" "$HERE/$SCRIPT.py" "$@"
