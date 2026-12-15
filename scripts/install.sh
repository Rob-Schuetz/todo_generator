#!/usr/bin/env bash
# One-time setup on the Mac. Run from the project folder:  scripts/install.sh
set -euo pipefail
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
LABEL="com.robschuetz.todo-generator"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

# 1. A dedicated venv, so Full Disk Access goes to this one interpreter only
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
  echo "Needs Python 3.10 or newer (python3 is $(python3 --version)). Try: brew install python" >&2
  exit 1
fi
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
fi
.venv/bin/pip install --quiet --upgrade pip
.venv/bin/pip install --quiet -e ".[dev]"
PY="$PROJECT/.venv/bin/python"
REAL_PY="$("$PY" -c 'import os,sys; print(os.path.realpath(sys.executable))')"

# 2. Settings
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  echo "Created .env. Fill in the app passwords and API key, then run this script again."
  exit 0
fi

# 3. launchd agent (daily at 6:30 AM)
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
sed -e "s#__PYTHON__#$PY#g" -e "s#__PROJECT__#$PROJECT#g" -e "s#__HOME__#$HOME#g" \
  launchd/$LABEL.plist.template > "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"

cat <<MSG

Installed. Runs daily at 6:30 AM, before the 6:45 brief; log: ~/Library/Logs/todo_generator.log

Texts need Full Disk Access for this interpreter:
  System Settings > Privacy & Security > Full Disk Access > +
  then press Cmd-Shift-G and paste:  $REAL_PY

Check a run by hand:   .venv/bin/python -m todo_generator run --verbose
It starts in dry run (TODO_DRY_RUN=1): junk is logged and shown in the brief, not moved.
Set TODO_DRY_RUN=0 in .env when the daily brief looks right.
MSG
