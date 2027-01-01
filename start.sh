#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

VENV_DIR="$(pwd)/.venv"
PID_FILE="$(pwd)/.mediamanager.pid"
LOG_FILE="$(pwd)/.mediamanager.log"
# Listens on all interfaces so LAN devices can connect. There is no login:
# use MEDIAMANAGER_HOST=127.0.0.1 ./start.sh to restrict it to this machine.
HOST="${MEDIAMANAGER_HOST:-0.0.0.0}"

if [ -f "$PID_FILE" ] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
    echo "MediaManager is already running (PID $(cat "$PID_FILE"))."
    exit 0
fi
rm -f "$PID_FILE"

if [ ! -x "$VENV_DIR/bin/python" ]; then
    python3 -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/python" -m pip install -q -e ".[dashboard]"

nohup "$VENV_DIR/bin/python" -c 'from mediamanager.cli import cli; cli()' dashboard --host "$HOST" \
    > "$LOG_FILE" 2>&1 &
echo $! > "$PID_FILE"
echo "MediaManager starting on $HOST:8000 (PID $(cat "$PID_FILE"))."
echo "Logs: $LOG_FILE"
