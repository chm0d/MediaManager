#!/usr/bin/env bash
set -e
cd "$(dirname "$0")"

PID_FILE="$(pwd)/.mediamanager.pid"

if [ ! -f "$PID_FILE" ]; then
    echo "MediaManager is not running (no PID file)."
    exit 0
fi

PID="$(cat "$PID_FILE")"
if ! [[ "$PID" =~ ^[0-9]+$ ]]; then
    echo "Invalid PID in $PID_FILE; remove the file after checking the process."
    exit 1
fi

if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PID_FILE"
    echo "Removed stale PID file; MediaManager was not running."
    exit 0
fi

kill "$PID"
for _ in {1..10}; do
    if ! kill -0 "$PID" 2>/dev/null; then
        rm -f "$PID_FILE"
        echo "MediaManager stopped."
        exit 0
    fi
    sleep 1
done

echo "MediaManager (PID $PID) did not stop within 10 seconds; leaving PID file in place."
exit 1
