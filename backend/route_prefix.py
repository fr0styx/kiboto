"""A router included under a prefix is asked only about paths that begin with it.

FastAPI asks each included router in turn about every request, whatever its prefix, and the
first question makes it build the request state of all the router's routes, kept for good. Every
page load so built (and kept, some 20 MB) the state of the whole API a second time for /api/v1,
which the web UI never calls, and every request for a page or a file tried thousands of routes.
"""

from __future__ import annotations

from typing import Any

from starlette.routing import Match


def ask_only_under_prefix(router: Any) -> int:
    """Puts the check in front of each router included in `router`. Which route answers a request
    does not change: every path of an included router begins with its prefix. Returns how many
    routers got it. Call it once all routers are included."""
    done = 0
    for branch in router.routes:
        prefix = getattr(getattr(branch, "include_context", None), "prefix", "")
        if prefix and "{" not in prefix:
            branch.matches = _under(prefix, branch.matches)
            done += 1
    return done


def _under(prefix: str, matches: Any) -> Any:
    def checked(scope: Any) -> Any:
        # behind a root path (a mounted app) the router works out the path itself: always ask it
        if scope.get("root_path") or scope["path"].startswith(prefix):
            return matches(scope)
        return Match.NONE, {}

    return checked
