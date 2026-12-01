#!/usr/bin/env bash
# CPU heartbeat — backup defence against Oracle's idle-instance reclamation.
#
# Oracle's CPU condition is "95th percentile below 20%". To push the 95th
# percentile above 20%, the box needs to be busy for more than 5% of the time.
# Burning one core for 90 seconds every 15 minutes is a 10% duty cycle, which
# on a 2-OCPU shape reads as ~50% CPU while it runs. That puts the 95th
# percentile well clear of the 20% line, with margin.
#
# This is pure waste — it computes nothing. Only enable it if you want a second
# line of defence behind the memory ballast, which costs nothing to run.
#
# DO NOT RUN THIS ON A 1-OCPU INSTANCE. With a single core, the busy loop takes
# 100% of the only CPU the machine has, so the API stops responding for the full
# 90 seconds, every 15 minutes. On 1 OCPU the memory ballast is the whole
# defence — and it is enough, because the stack by itself already holds more
# than 20% of 6 GB.
#
# Install (on the VM):
#   chmod +x ~/highlight/scripts/keepalive_cpu.sh
#   crontab -e
#   */15 * * * * /home/ubuntu/highlight/scripts/keepalive_cpu.sh 90 >/dev/null 2>&1
#
# Usage: keepalive_cpu.sh [seconds]   (default 90)

set -euo pipefail

BURN_SECONDS="${1:-90}"

if ! [[ "$BURN_SECONDS" =~ ^[0-9]+$ ]] || [ "$BURN_SECONDS" -lt 1 ]; then
    echo "usage: $0 [seconds]   (positive integer)" >&2
    exit 2
fi

# Guard: never let a stuck run pile up on the next cron tick.
if [ "$BURN_SECONDS" -gt 600 ]; then
    echo "refusing to burn more than 600 seconds" >&2
    exit 2
fi

# Busy-loop one core. `timeout` guarantees it stops even if something goes wrong.
timeout "${BURN_SECONDS}s" bash -c 'while :; do :; done' || true

echo "[keepalive-cpu] burned ${BURN_SECONDS}s at $(date -Is)"
