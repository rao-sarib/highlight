"""
In-memory sliding-window rate limiting for the authentication endpoints.

Scope and limits
----------------
The backend runs as a single uvicorn process (see backend/Dockerfile), so a
per-process store is enough to stop password guessing and email flooding. If
the API is ever scaled to several processes or hosts, move these counters to
Redis (already in the stack) so the limits are shared.

Two keys are counted for every auth request:
  * the client IP  — caps one source hammering many accounts;
  * the target email — caps many sources hammering one account.

The IP is the socket peer address. X-Forwarded-For is deliberately NOT
trusted: the backend port is reachable directly, so any client could set that
header to dodge the limit. Behind the Vercel/Netlify proxy many users share a
few proxy IPs, which is why the per-IP limit is generous and the per-email
limit does the real work.
"""

from __future__ import annotations

import threading
import time
from collections import deque

from fastapi import HTTPException, Request, status


class SlidingWindowLimiter:
    """Allow at most `limit` hits per `window` seconds for each key."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float, now: float | None = None) -> float:
        """Record one hit for *key*.

        Returns 0 if allowed, otherwise the seconds until the oldest hit in the
        window expires (the Retry-After value). A refused hit is not recorded.
        """
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            cutoff = now - window
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if len(hits) >= limit:
                return max(hits[0] + window - now, 1.0)
            hits.append(now)
            # Opportunistic cleanup so idle keys do not accumulate forever.
            if len(self._hits) > 10_000:
                for k in [k for k, v in self._hits.items() if not v or v[-1] <= cutoff]:
                    del self._hits[k]
            return 0.0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


auth_limiter = SlidingWindowLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def enforce(
    request: Request,
    *,
    action: str,
    email: str | None,
    per_ip: int,
    per_email: int,
    window: int,
) -> None:
    """Raise 429 if this request exceeds the IP or email limit for *action*."""
    checks = [(f"{action}:ip:{client_ip(request)}", per_ip)]
    if email:
        checks.append((f"{action}:email:{email.strip().lower()}", per_email))
    for key, limit in checks:
        retry_after = auth_limiter.hit(key, limit, window)
        if retry_after:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many attempts. Please wait a few minutes and try again.",
                headers={"Retry-After": str(int(retry_after))},
            )
