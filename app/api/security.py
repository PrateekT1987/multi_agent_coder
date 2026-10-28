"""Admission control: API key auth, per-key rate limiting, run concurrency cap.

Deliberately dependency-free (in-process). Multi-replica deployments should back
these counters with Redis; the interfaces are intentionally small to swap later.
"""

import secrets
import threading
import time
from collections import defaultdict, deque

from fastapi import Header, HTTPException

from app.core.config import settings


def configured_keys() -> list[str]:
    return [k.strip() for k in settings.api_keys.split(",") if k.strip()]


def require_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> str:
    """Secure by default: without configured keys the expensive endpoints stay closed."""
    keys = configured_keys()
    if not keys:
        raise HTTPException(
            status_code=503,
            detail="API_KEYS is not configured; refusing request (set API_KEYS in the environment)",
        )
    if not x_api_key or not any(secrets.compare_digest(x_api_key, key) for key in keys):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing X-API-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return x_api_key


_hits: dict[str, deque[float]] = defaultdict(deque)
_hits_lock = threading.Lock()


def check_rate_limit(key: str) -> None:
    limit = settings.rate_limit_per_minute
    if limit <= 0:
        return
    now = time.monotonic()
    with _hits_lock:
        bucket = _hits[key]
        while bucket and now - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(60 - (now - bucket[0])) + 1)
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded ({limit}/minute)",
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


def reset_rate_limiter() -> None:
    with _hits_lock:
        _hits.clear()


_active_runs = 0
_active_lock = threading.Lock()


def acquire_run_slot() -> None:
    global _active_runs
    with _active_lock:
        if _active_runs >= settings.max_concurrent_runs:
            raise HTTPException(
                status_code=429,
                detail=f"Too many concurrent runs (max {settings.max_concurrent_runs}); retry later",
                headers={"Retry-After": "30"},
            )
        _active_runs += 1


def release_run_slot() -> None:
    global _active_runs
    with _active_lock:
        _active_runs = max(0, _active_runs - 1)


def active_runs() -> int:
    with _active_lock:
        return _active_runs
