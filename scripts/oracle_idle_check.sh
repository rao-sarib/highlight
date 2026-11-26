#!/usr/bin/env bash
# Shows roughly what Oracle sees when deciding whether this instance is idle.
#
# Oracle reclaims an Always Free instance when, over a 7-day period, ALL of:
#   * CPU 95th percentile  < 20%
#   * Network utilization  < 20%
#   * Memory utilization   < 20%   (A1 shapes only)
# Failing any one keeps you alive. Run this after deploying to confirm the
# memory ballast is doing its job.
#
# Usage: ./scripts/oracle_idle_check.sh

set -uo pipefail

echo "=== Oracle idle check — $(date -Is) ==="
echo

# ── Memory ────────────────────────────────────────────────────────────────
read -r total available <<<"$(awk '
    /^MemTotal:/     {t=$2}
    /^MemAvailable:/ {a=$2}
    END              {print t, a}
' /proc/meminfo)"

used=$(( total - available ))
mem_pct=$(awk -v u="$used" -v t="$total" 'BEGIN {printf "%.1f", u / t * 100}')

printf "MEMORY   %6.2f GiB used of %6.2f GiB  =  %s%%\n" \
    "$(awk -v u="$used"  'BEGIN {print u/1048576}')" \
    "$(awk -v t="$total" 'BEGIN {print t/1048576}')" \
    "$mem_pct"

if awk -v p="$mem_pct" 'BEGIN {exit !(p >= 20)}'; then
    echo "         PASS — above Oracle's 20% line, instance is not idle"
else
    echo "         FAIL — below 20%. Raise KEEPALIVE_TARGET_PCT and restart"
    echo "                the keepalive service."
fi
echo

# ── CPU ───────────────────────────────────────────────────────────────────
# Instantaneous sample only. Oracle uses a 95th percentile over 7 days, which
# cannot be reproduced locally — treat this as a sanity check, not a verdict.
cpu_idle=$(top -bn2 -d1 | awk -F'id,' '/^%Cpu/ {split($1, a, ","); gsub(/.*,/, "", a[length(a)]); print a[length(a)]}' | tail -1 | tr -d ' ')
if [ -n "${cpu_idle:-}" ]; then
    cpu_busy=$(awk -v i="$cpu_idle" 'BEGIN {printf "%.1f", 100 - i}')
    echo "CPU      ${cpu_busy}% busy right now (instantaneous sample)"
else
    echo "CPU      could not sample (top output unexpected)"
fi
echo "         Oracle measures the 95th percentile over 7 days. The memory"
echo "         check above is the one that actually keeps you alive."
echo

# ── Containers ────────────────────────────────────────────────────────────
echo "CONTAINERS"
if command -v docker >/dev/null 2>&1; then
    docker ps --format '         {{.Names}}\t{{.Status}}' 2>/dev/null \
        || echo "         (docker ps failed — is the daemon running?)"
else
    echo "         (docker not installed)"
fi
echo

# ── Swap sanity ───────────────────────────────────────────────────────────
swap_used=$(awk '/^SwapTotal:/ {t=$2} /^SwapFree:/ {f=$2} END {print (t-f)/1024}' /proc/meminfo)
printf "SWAP     %.0f MiB in use\n" "$swap_used"
echo "         High swap use means the ballast is being paged out and may not"
echo "         count as resident. Consider: sudo sysctl -w vm.swappiness=10"
