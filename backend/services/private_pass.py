"""Another person's private folder is shut to administrators too, until they give their own password
(FM-25a). One password entry opens that one person's folder for GRACE_SECONDS in that one browser
session (the sign-in session, and the single-use tickets it asks for); then it asks again. Every
entry is written to the security log (who, whose folder, when): backend/api/auth.py does that.

API tokens can't give a password, so they never open another person's private folder; nor does an
administrator signed in through a sign-in proxy (Authelia, Authentik: no Kiboto session, so no
password step), FM-6. Work Kiboto does itself (a principal made in code, not from a request) is not
asked. Share, upload and album links never reach another person's private folder (link_owner, FM-5)."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from fastapi import HTTPException

from backend.errors import ApiError, said

GRACE_SECONDS = 15 * 60
ERROR = "private_folder_password"

_lock = threading.Lock()
_passes: dict[tuple[str, str, str], float] = {}  # (admin's user id, session, owner) -> until


def _data(principal: Any) -> dict[str, Any]:
    data = getattr(principal, "raw_data", None)
    return data if isinstance(data, dict) else {}


def from_request(principal: Any) -> bool:
    """Made from a request (a session, a token, a ticket), not by Kiboto's own code."""
    data = _data(principal)
    if data.get("is_system"):
        return False
    return bool(
        data.get("is_proxy_sso")  # a sign-in proxy's header: a request, never Kiboto's own work (FM-6)
        or data.get("created_at")
        or data.get("session_created")
        or data.get("is_api_token")
        or data.get("is_stream_ticket")
        or data.get("is_console_ticket")
    )


def session_of(principal: Any) -> str:
    """The browser session a request belongs to ("" for an API token or a ticket of one)."""
    data = _data(principal)
    if data.get("is_api_token") or data.get("is_proxy_sso"):
        return ""  # nothing to keep a password entry for: such a folder never opens (FM-6)
    when = data.get("session_created") if data.get("is_stream_ticket") else data.get("created_at")
    return repr(float(when)) if when else ""


def grant(principal: Any, owner: str) -> float:
    """Opens owner's private folder for this person's session; when it shuts again."""
    session = session_of(principal)
    if not session:
        raise ValueError("Only a person signed in to Kiboto can open another person's private folder.")
    until = time.time() + GRACE_SECONDS
    now = time.time()
    with _lock:
        for key, end in list(_passes.items()):
            if end < now:
                _passes.pop(key, None)
        _passes[(str(principal.user_id or ""), session, owner.lower())] = until
    return until


def has(principal: Any, owner: str) -> bool:
    """Owner's folder is open for this person's session now."""
    session = session_of(principal)
    if not session:
        return False
    with _lock:
        until = _passes.get((str(principal.user_id or ""), session, owner.lower()), 0.0)
    return until >= time.time()


def open_owners(principal: Any) -> set[str]:
    """Whose private folders are open for this person's session now (lowercase names)."""
    session = session_of(principal)
    if not session:
        return set()
    me, now = str(getattr(principal, "user_id", "") or ""), time.time()
    with _lock:
        return {
            owner for (uid, sess, owner), until in _passes.items() if uid == me and sess == session and until >= now
        }


def clear() -> None:
    """Tests: every folder shut."""
    with _lock:
        _passes.clear()


SNAPSHOT_HOME = "homes."  # btrfs: <pool>/@snapshots/homes.<person>@auto-<time> is one person's folder


def live_paths(path: str, homes: str) -> list[str]:
    """Where the files a snapshot path shows live now (FM-2): <dataset>/.zfs/snapshot/<snap>/rest is
    <dataset>/rest; <pool>/@snapshots/homes.<person>@<tag>/rest is that person's folder; another
    <pool>/@snapshots/<share>@<tag>/rest is the share's. A list of snapshots stands for what they copy,
    whole. The path itself comes last; outside the snapshot areas it is the only one."""
    parts = path.split("/")
    for i, part in enumerate(parts):
        base = "/".join(parts[:i]) or "/"
        if part == ".zfs":
            tail = parts[i + 3 :] if len(parts) > i + 2 and parts[i + 1] == "snapshot" else []
            return [os.path.join(base, *tail), path]
        if part == "@snapshots":
            name = parts[i + 1].split("@", 1)[0] if len(parts) > i + 1 else ""
            tail = parts[i + 2 :]
            if name.startswith(SNAPSHOT_HOME) and name[len(SNAPSHOT_HOME) :]:
                return [os.path.join(homes, name[len(SNAPSHOT_HOME) :], *tail), path]
            if name:
                return [os.path.join(base, name, *tail), os.path.join(base, "@shares", name, *tail), path]
            return [base, path]
    return [path]


def _seen(path: str, resolve: bool) -> list[str]:
    raw = os.path.normpath(str(path or "")).replace("\\", "/")
    if not raw.startswith("/"):
        return []
    return [raw, os.path.realpath(raw)] if resolve else [raw]


def others_owner(path: str, principal: Any, resolve: bool = True) -> str:
    """Whose private folder path is in, when it is someone else's ("" otherwise, and for the
    folder that holds everyone's, which only lists names). A snapshot of a private folder is that
    folder too (FM-2)."""
    from backend import places

    me = str(getattr(principal, "username", "") or "").lower()
    roots = places.homes_roots(resolve=resolve)
    for seen in _seen(path, resolve):
        for p in live_paths(seen, roots[0]):
            for root in roots:
                if p.startswith(root.rstrip("/") + "/"):
                    owner = p[len(root) :].strip("/").split("/", 1)[0].lower()
                    if owner and owner != me and owner != ".zfs":
                        return owner
    return ""


def holds_homes(path: str, resolve: bool = True) -> bool:
    """The path is a homes folder, a folder above one (the pool, /mnt), or a snapshot of one: zipping,
    copying or sharing it carries every person's private folder along (FM-1, FM-2)."""
    from backend import places

    roots = places.homes_roots(resolve=resolve)
    for seen in _seen(path, resolve):
        for p in live_paths(seen, roots[0]):
            above = p.rstrip("/") + "/"
            if any(root == p or root.startswith(above) for root in roots):
                return True
    return False


def people(resolve: bool = True) -> list[str]:
    """The names of the private folders in the homes folders (lowercase)."""
    from backend import places

    names: set[str] = set()
    for root in places.homes_roots(resolve=resolve):
        try:
            with os.scandir(root) as it:
                names.update(e.name.lower() for e in it if not e.name.startswith(".") and e.is_dir())
        except OSError:
            continue
    return sorted(names)


def shut_inside(path: str, principal: Any) -> str:
    """For a folder that holds the private folders (holds_homes): the first other person whose folder
    is still shut to this administrator, as if the path were inside it; "" when none is (FM-1)."""
    if not from_request(principal) or not holds_homes(path):
        return ""
    me = str(getattr(principal, "username", "") or "").lower()
    return next((o for o in people() if o != me and not has(principal, o)), "")


def shut_to(path: str, principal: Any, resolve: bool = True) -> str:
    """The owner whose folder this administrator must give a password for first; "" when open."""
    if not from_request(principal):
        return ""
    owner = others_owner(path, principal, resolve)
    if not owner or has(principal, owner):
        return ""
    return owner


class PrivateFolderShut(ApiError, HTTPException):
    """An ApiError that code catching FastAPI's HTTPException (lists, filters) takes as "no access"
    too, so a folder that is shut is left out of them instead of ending the whole request."""


def proxy_signed_in(principal: Any) -> bool:
    """Signed in through a sign-in proxy's header (Authelia, Authentik): no Kiboto session (FM-6)."""
    return bool(_data(principal).get("is_proxy_sso"))


def link_owner(path: str, maker: str, resolve: bool = True) -> str:
    """Whose private folder a share, upload or album link of `maker` would reach, when it is someone
    else's ("" otherwise). A link is never opened by a password entry: links reach only shared folders
    and the maker's own (FM-5). A link with no recorded maker counts every private folder."""
    from types import SimpleNamespace

    return others_owner(path, SimpleNamespace(username=maker or ""), resolve) if path else ""


def refusal(owner: str, path: str = "", principal: Any = None):
    """The 403 the page answers with the password dialog (api.js), then sends the request again.
    Signed in through a sign-in proxy there is no password to give: a plain refusal (FM-6)."""
    if principal is not None and proxy_signed_in(principal):
        return PrivateFolderShut(
            403,
            f"This is {owner}'s private folder. It doesn't open when you signed in through single sign-on.",
            "private_folder_sso",
            text=said("private_folder_sso", owner=owner),
            extra={"owner": owner, "path": path},
        )
    return PrivateFolderShut(
        403,
        f"This is {owner}'s private folder. Enter your own password to open it; it stays open for "
        f"{GRACE_SECONDS // 60} minutes and the opening is recorded.",
        ERROR,
        text=said("private_folder_password", owner=owner, minutes=GRACE_SECONDS // 60),
        extra={"owner": owner, "path": path, "minutes": GRACE_SECONDS // 60},
    )
