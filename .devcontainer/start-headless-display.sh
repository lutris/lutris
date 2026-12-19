#!/usr/bin/env bash
set -euo pipefail

# Codespaces/headless profile only. No host display is mounted.
export DISPLAY=:99
if xdpyinfo >/dev/null 2>&1; then
    exit 0
fi
nohup Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp \
    >"${TMPDIR:-/tmp}/lutris-xvfb.log" 2>&1 </dev/null &
pid=$!
for _ in $(seq 1 50); do
    if xdpyinfo >/dev/null 2>&1; then
        exit 0
    fi
    if ! kill -0 "$pid" 2>/dev/null; then
        break
    fi
    sleep 0.2
done
echo "Unable to start the headless X display; see ${TMPDIR:-/tmp}/lutris-xvfb.log" >&2
exit 1
