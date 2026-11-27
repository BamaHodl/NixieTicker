#!/bin/bash

# Usage: ./mypkill.sh <process_name> [delay_seconds]

if [[ $# -lt 1 ]]; then
    echo "Usage: $0 <process_name> [delay_seconds]"
    exit 1
fi

PROCESS="$1"
DELAY="${2:-12}"

if ! pgrep -A -f "$PROCESS"  > /dev/null; then
    echo "$PROCESS was not running."
    exit 0
fi    

# Try graceful termination first
RESULT=$(pgrep -A -f "$PROCESS")
pgrep -A -f "$PROCESS" |  xargs -r kill

# Wait up to DELAY seconds, checking once per second
for ((i=1; i<=DELAY; i++)); do
    RESULT=$(pgrep -A -f "$PROCESS")
    if ! pgrep -A -f "$PROCESS"  > /dev/null; then
        echo "$PROCESS terminated gracefully."
        exit 0
    fi
    echo "Still waiting for $PROCESS to die..."
    sleep 1
done

# Still running after the grace period, force kill it
echo "$PROCESS is still running after ${DELAY}s. Sending SIGKILL..."
pgrep -A -f "$PROCESS" | xargs -r kill -9

# Verify it exited
sleep 1
if pgrep -A -f "$PROCESS" >/dev/null; then
    echo "Failed to terminate $PROCESS."
    exit 1
else
    echo "$PROCESS terminated."
fi

