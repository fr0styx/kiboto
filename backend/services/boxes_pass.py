"""Several Kiboto boxes from one place (ADR 0030), batch M4: "Open Box B", the managed box's side.

A person on the console box opens this box's own page signed in as their linked account here, without
typing a password: the console box asks for a pass (`manage.pass`, needs `manage`, not paused) for the
person, and opens `https://<this box>/#kb-box-pass=<pass>`. The pass is 256 random bits, single use,
PASS_SECS (60 s), bound to this box's account, the asking box and its person; only its hash is kept, in
memory. In the fragment it never reaches a server log, a proxy or a Referer. The page takes it out of
the address bar and posts it to /api/auth/box-pass (home network and tailnet only, 10 a minute per
address), and `use()` hands back the account the session is made for.

The pass counts as this box's second sign-in step only when the console box said its person finished one
in the last 12 hours (`stepped`, box_session.STEPPED_SECS); an account here with a second step and a pass
without it is refused (`second_step`): the person signs in here the normal way. The session it makes is
not remembered, ends within 8 hours and is marked as opened from that box: the sensitive pages here ask
this box's own password first (backend/box_session.py).

Everything is checked again when the pass is used: the link is still the household's with `manage` and
not paused, Manage several boxes is still on, the person is still linked to the same account, which is
active and not a kid, guest or helper. Each box may ask PASSES_PER_MIN passes a minute.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import threading
import time
from typing import Any

from backend.services import boxes_act, peer_link

PASS_SECS = 60.0
PASSES_PER_MIN = 10
PASSES_MAX = 64  # passes kept at once (each lives a minute)
_UID = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")  # a person's id on the asking box (as boxes_act reads it)

_lock = threading.Lock()
_passes: dict[str, dict[str, Any]] = {}  # sha256(pass) -> {peer, uid, their_name, local, stepped, until}
_asked: dict[str, list[float]] = {}  # peer -> the passes it asked for in the last minute


class PassRefused(RuntimeError):
    """A pass that opens nothing; `key` names why (for the log and the page)."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def _hash(value: str) -> str:
    return hashlib.sha256(str(value or "").encode()).hexdigest()


def _busy(peer: str, now: float) -> None:
    with _lock:
        recent = [t for t in _asked.get(peer, []) if now - t < 60.0]
        if len(recent) >= PASSES_PER_MIN:
            _asked[peer] = recent
            raise peer_link.LinkError("busy", "Asked too often: wait a minute.", int(60 - (now - recent[0])) + 1)
        _asked[peer] = [*recent, now]


def _account(peer: str, uid: str) -> dict[str, Any]:
    """The account here that person there is linked to, checked now: linked, active, not a kid, guest or
    helper. LinkError with the reason the console box reads."""
    from backend.users_db import get_user_by_id

    found = boxes_act.mapping(peer, uid)
    if not found:
        raise peer_link.LinkError("not_linked_account", "Link your account on this box first.")
    user = get_user_by_id(str(found.get("local") or ""))
    if user is None:
        boxes_act.drop_mapping(peer, uid, tell=False)
        raise peer_link.LinkError("not_linked_account", "Link your account on this box first.")
    if not boxes_act.linkable(user):
        raise peer_link.LinkError("account_off", "Your account on this box can't be opened from another box.")
    return user


def _op_pass(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """`manage.pass` (needs manage, not paused): a single-use pass for the person's linked account here,
    and this box's own browser addresses to open it at."""
    if not peer_link.household(rec):
        raise peer_link.LinkError("not_household", "Only the household's own boxes may ask this.")
    if not peer_link.boxes_enabled():
        raise peer_link.LinkError("off", "Manage several boxes is off on this box.")
    now = time.time()
    _busy(peer, now)
    said = args.get("actor")
    actor = said if isinstance(said, dict) else {}
    uid = str(actor.get("uid") or "")
    if not _UID.match(uid):
        raise peer_link.LinkError("bad_request", "The request names no person.")
    user = _account(peer, uid)
    value = secrets.token_urlsafe(32)  # 256 bits
    entry = {
        "peer": peer,
        "uid": uid,
        "their_name": str(actor.get("username") or "")[: boxes_act.NAME_MAX],
        "local": str(user["id"]),
        "stepped": args.get("stepped") is True,
        "until": now + PASS_SECS,
    }
    with _lock:
        for h in [h for h, p in _passes.items() if p["until"] < now]:
            del _passes[h]
        while len(_passes) >= PASSES_MAX:
            del _passes[min(_passes, key=lambda h: _passes[h]["until"])]
        _passes[_hash(value)] = entry
    from backend.services import boxes_watch

    addresses = boxes_watch.overview().get("addresses") or []
    return {"pass": value, "addresses": [a for a in addresses if isinstance(a, str)][:2]}


def use(value: str) -> dict[str, Any]:
    """Uses up a pass: {user, box: {id, name, fingerprint}, their_name, stepped}. PassRefused when it is
    unknown, used or older than a minute, or when what it was given for no longer holds."""
    now = time.time()
    with _lock:
        found = _passes.pop(_hash(value), None)
    if not found or found["until"] < now:
        raise PassRefused("no_pass", "That pass is used or too old: open this box again from the other one.")
    peer = found["peer"]
    rec = peer_link.link(peer)
    if not rec or not peer_link.household(rec) or not peer_link.box_grants(rec)["manage"]:
        raise PassRefused("not_allowed", "That box may no longer manage this one.")
    try:
        user = _account(peer, found["uid"])
    except peer_link.LinkError as e:
        raise PassRefused(e.key, str(e)) from None
    if str(user["id"]) != found["local"]:
        raise PassRefused("not_linked_account", "That person is now linked to another account here.")
    pub = str(rec.get("box_pub") or "")
    box = {
        "id": peer,
        "name": str(rec.get("name") or "Kiboto")[: boxes_act.NAME_MAX],
        "fingerprint": peer_link.fingerprint(pub) if pub else "",
    }
    return {"user": user, "box": box, "their_name": found["their_name"], "stepped": bool(found["stepped"])}


def has_second_step(user: dict[str, Any]) -> bool:
    """Whether an account here signs in with a second step (a code or a passkey)."""
    from backend.services import passkeys

    return bool(user.get("mfa_enabled")) or bool(passkeys.has_passkeys(str(user["id"])))


def forget() -> None:
    """Drops every pass and count (tests; a restart does the same)."""
    with _lock:
        _passes.clear()
        _asked.clear()


peer_link.OPS["manage.pass"] = (_op_pass, "manage")
