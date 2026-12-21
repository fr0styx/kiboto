"""
Simple sliding-window rate limits for expensive or abusable endpoints.

    @router.post("/ai/chat", dependencies=[Depends(rate_limit("ai.chat", 20, 60))])

Keys are per user (signed-in requests) or per client address (public routes).
Over the limit the request gets 429 with Retry-After. Counters are in memory:
they protect against floods, not against a determined attacker across restarts.
"""

import threading
import time
from collections import deque

from fastapi import HTTPException, Request

_hits: dict[str, deque[float]] = {}
_lock = threading.Lock()
_MAX_KEYS = 20000


def hit(key: str, limit: int, window: float) -> int:
    """Records one request; returns 0 if allowed, else seconds until the next one is."""
    now = time.time()
    with _lock:
        q = _hits.get(key)
        if q is None:
            if len(_hits) >= _MAX_KEYS:
                for k in [k for k, v in _hits.items() if not v or now - v[-1] > window][: _MAX_KEYS // 4]:
                    _hits.pop(k, None)
            q = _hits[key] = deque()
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return max(1, int(window - (now - q[0])) + 1)
        q.append(now)
        return 0


def waiting(key: str, limit: int, window: float) -> int:
    """Seconds until `key` may try again, without counting a request; 0 when it may now. For
    routes that count only what went wrong (with `hit`) and so cannot use the dependency."""
    now = time.time()
    with _lock:
        q = _hits.get(key)
        if not q:
            return 0
        while q and now - q[0] > window:
            q.popleft()
        return max(1, int(window - (now - q[0])) + 1) if len(q) >= limit else 0


def reset() -> None:
    with _lock:
        _hits.clear()


def _who(request: Request, per: str) -> str:
    sess = getattr(request.state, "session", None) or {}
    who = ""
    if per == "user":
        who = str(sess.get("user_id") or sess.get("username") or "")
    if not who:
        from backend.auth import client_ip

        who = "ip:" + client_ip(request)
    return who


def _too_many(wait: int) -> HTTPException:
    return HTTPException(
        status_code=429,
        detail=f"Too many requests. Try again in {wait}s.",
        headers={"Retry-After": str(wait)},
    )


def rate_limit(name: str, limit: int, window: float, per: str = "user"):
    """FastAPI dependency: at most `limit` requests per `window` seconds per user (or per IP)."""

    async def _dep(request: Request) -> None:
        wait = hit(f"{name}:{_who(request, per)}", limit, window)
        if wait:
            raise _too_many(wait)

    _dep.rate_limit = (limit, window)  # type: ignore[attr-defined]  # read by the OpenAPI document (ARC-25)
    return _dep


def failed_tries(name: str, limit: int, window: float, per: str = "user"):
    """FastAPI dependency for a route that checks a password or key: 429 once `limit` WRONG ones
    were counted in `window` seconds for this person (or address). Right ones never count, so a
    normal sequence of steps is never held up; the route counts each wrong one with count_failure()."""

    async def _dep(request: Request) -> None:
        key = f"{name}:{_who(request, per)}"
        wait = waiting(key, limit, window)
        if wait:
            raise _too_many(wait)
        request.state.failed_tries = (key, limit, window)

    _dep.rate_limit = (limit, window)  # type: ignore[attr-defined]  # read by the OpenAPI document (ARC-25)
    return _dep


def count_failure(request: Request) -> None:
    """One wrong try on the route's failed_tries() limit; nothing for a route without one."""
    spec = getattr(request.state, "failed_tries", None)
    if spec:
        hit(*spec)
