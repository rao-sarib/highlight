#!/usr/bin/env python3
"""
Memory ballast — keeps an Oracle Cloud Always Free instance from being
reclaimed as "idle".

Oracle reclaims an Always Free compute instance when, over a 7-day period,
ALL of these are true:

    * CPU utilization (95th percentile) is below 20%
    * Network utilization is below 20%
    * Memory utilization is below 20%   (Ampere A1 shapes only)

Failing any ONE of the three is enough to stay alive. Memory is the cheapest
and most reliable one to fail on: it costs no CPU, no bandwidth and no API
credits. This script simply holds enough memory to keep the host above the
threshold, with margin.

Notes:
  * /proc/meminfo inside a container reports the HOST's memory, which is
    exactly what Oracle measures.
  * Linux page cache counts as "available", so caching will NOT save you.
    Only anonymous memory (what this allocates) counts as used.
  * The buffer is re-touched periodically so the kernel never swaps it out
    to the swapfile, which would drop resident memory back down.

Env vars:
  KEEPALIVE_TARGET_PCT     target host memory usage, percent  (default 35)
  KEEPALIVE_MAX_PCT        never allocate beyond this          (default 50)
  KEEPALIVE_TOUCH_SECONDS  re-touch interval, seconds          (default 300)
"""

import os
import sys
import time

PAGE = 4096
GIB = 1024 ** 3


def meminfo() -> dict[str, int]:
    """Read /proc/meminfo and return values in bytes."""
    out: dict[str, int] = {}
    with open("/proc/meminfo", encoding="ascii") as fh:
        for line in fh:
            key, _, rest = line.partition(":")
            parts = rest.split()
            if parts:
                out[key] = int(parts[0]) * 1024
    return out


def used_pct(mi: dict[str, int]) -> float:
    total = mi["MemTotal"]
    available = mi.get("MemAvailable", mi.get("MemFree", 0))
    return (total - available) / total * 100.0


def main() -> int:
    target_pct = float(os.environ.get("KEEPALIVE_TARGET_PCT", "35"))
    max_pct = float(os.environ.get("KEEPALIVE_MAX_PCT", "50"))
    interval = int(os.environ.get("KEEPALIVE_TOUCH_SECONDS", "300"))

    mi = meminfo()
    total = mi["MemTotal"]
    current = used_pct(mi)

    print(
        f"[keepalive] host memory: {total / GIB:.2f} GiB total, "
        f"{current:.1f}% in use before ballast",
        flush=True,
    )

    need = int(total * (target_pct - current) / 100.0)
    ceiling = int(total * max_pct / 100.0)
    need = max(0, min(need, ceiling))

    if need < 64 * 1024 * 1024:
        print(
            f"[keepalive] already at {current:.1f}% (target {target_pct:.0f}%); "
            "holding a token 64 MiB only",
            flush=True,
        )
        need = 64 * 1024 * 1024

    print(f"[keepalive] allocating {need / GIB:.2f} GiB of ballast", flush=True)

    try:
        buf = bytearray(need)
    except MemoryError:
        print("[keepalive] ERROR: allocation failed — lower KEEPALIVE_TARGET_PCT", flush=True)
        return 1

    # Touch every page so the pages become resident, not just reserved.
    for off in range(0, need, PAGE):
        buf[off] = 1

    print(
        f"[keepalive] holding {need / GIB:.2f} GiB; host now at "
        f"{used_pct(meminfo()):.1f}%. Re-touching every {interval}s.",
        flush=True,
    )

    # Re-touch on a coarse stride so the kernel keeps the pages resident
    # instead of swapping them out. Costs a negligible amount of CPU.
    stride = 1024 * 1024
    while True:
        time.sleep(interval)
        for off in range(0, need, stride):
            buf[off] = (buf[off] + 1) & 0xFF
        print(f"[keepalive] host memory at {used_pct(meminfo()):.1f}%", flush=True)


if __name__ == "__main__":
    sys.exit(main())
