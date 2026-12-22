"""People's phones, tablets and laptops on this NAS's own private network (ADR 0029, batch H4).

Every device belongs to one Kiboto person. Their Headscale user is `kb-<Kiboto user id>` (stable when
they are renamed), made on their first device, never for everyone. Kiboto is the only writer: a sync
at start, every 15 minutes and after every change to the people makes Headscale match Kiboto:
- a person removed from Kiboto: their devices and their Headscale user are deleted;
- a person turned off, or given a role without devices (guest, helper): their devices are signed
  out at once (they join again with a new key once allowed);
- every role change: the access rules are written again (headscale_policy).

**Add a device** opens a 15-minute window for one person: a single-use, pre-approved key of theirs
that ends with the window and is expired when the window closes unused. The key goes back only in
the answer that opened the window, to the person who opened it; it is never kept (only its id),
logged, put in the security log or in an error. A device that signs in on a web page instead (the
iPhone, the Apple TV) shows a link; pasted into the open window, Kiboto registers that device to the
person (Headscale 0.29: `auth register`). Adults and administrators add their own devices; an
administrator adds a kid's (People); guests and helpers have none.

**Devices stay signed in** (no forced re-login, decision 8): each shows when it was last seen, one
not seen for 90 days is marked, and Remove (one tap, the person or an administrator) deletes it.
Every add, register and removal is in the security log. Nothing here runs while the server is off."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import urlsplit

from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import headscale_api, headscale_policy, headscale_routes, headscale_server, headscale_state

WINDOW_MINUTES = 15
UNSEEN_DAYS = 90
SYNC_EVERY_SECS = 900
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,58}$")
_AUTH = r"[A-Za-z0-9_-]{8,128}"
_sync_lock = threading.Lock()


class DeviceError(RuntimeError):
    """Why a device could not be added or removed, in words the page shows."""

    def __init__(self, message: str, code: str, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def hs_name(user_id: str) -> str:
    """A person's Headscale user: kb-<their Kiboto id> (a hash of it when the id is not a plain name)."""
    uid = str(user_id or "").strip().lower()
    if _ID.fullmatch(uid):
        return f"kb-{uid}"
    return "kb-h" + hashlib.sha256(str(user_id or "").encode()).hexdigest()[:24]


def group(user: dict[str, Any] | None) -> str:
    """The person's group on the private network; "" when they may have no devices (off, a guest)."""
    if not user or str(user.get("status") or "active") != "active":
        return ""
    return headscale_policy.group_of(str(user.get("role_id") or ""))


def may_add_own(user: dict[str, Any] | None) -> bool:
    """Adults and administrators add their own devices; an administrator adds a kid's."""
    return group(user) in ("admins", "adults")


def _audit(event: str, actor: str, ip: str, **details: Any) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, actor_ip=ip or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Headscale] could not write the security log", exc_info=True)


def _api() -> Any:
    return headscale_api.adapter(headscale_server.MINOR)


def _running() -> bool:
    return headscale_state.is_on() and headscale_server.status()["state"] == "running"


def _ready() -> Any:
    if not headscale_state.is_on():
        raise DeviceError("The remote access server is off.", "server_off", 409)
    if headscale_server.status()["state"] != "running":
        raise DeviceError("The remote access server is not running right now.", "server_off", 409)
    return _api()


def _theirs(nodes: list[dict[str, Any]], user_id: str) -> list[dict[str, Any]]:
    name = hs_name(user_id)
    return [n for n in nodes if n.get("user") == name and headscale_policy.NAS_TAG not in n.get("tags", [])]


def row(n: dict[str, Any], now: float) -> dict[str, Any]:
    """One device as the page shows it."""
    seen = float(n.get("last_seen") or 0)
    seen = seen if seen > 0 else 0.0
    expiry = float(n.get("expiry") or 0)
    return {
        "id": str(n.get("id") or ""),
        "name": str(n.get("name") or n.get("hostname") or ""),
        "hostname": str(n.get("hostname") or ""),
        "ip": next((a for a in n.get("ips") or [] if "." in a), ""),
        "online": bool(n.get("online")),
        "last_seen": seen,
        "unseen": bool(seen) and not n.get("online") and now - seen > UNSEEN_DAYS * 86400,
        "expired": 0 < expiry <= now,
    }


# ----------------------------------------------------------------------------------- windows
def _windows_file() -> str:
    return os.path.join(headscale_state.HOME, "windows.json")


def _take(user_id: str) -> dict[str, Any]:
    """Removes and returns a person's window record ({} when none)."""
    path = _windows_file()
    if not os.path.exists(path):
        return {}
    with locked_json(path):
        data = read_json(path, {})
        data = data if isinstance(data, dict) else {}
        rec = data.pop(str(user_id), None)
        if rec is not None:
            atomic_write_json(path, data)
    return rec if isinstance(rec, dict) else {}


def _put(user_id: str, rec: dict[str, Any]) -> None:
    path = _windows_file()
    os.makedirs(headscale_state.HOME, mode=0o700, exist_ok=True)
    with locked_json(path):
        data = read_json(path, {})
        data = data if isinstance(data, dict) else {}
        data[str(user_id)] = rec
        atomic_write_json(path, data)


def close_window(user_id: str, api: Any = None) -> bool:
    """Closes a person's window: its key, if unused, stops working at once. True when one was open."""
    rec = _take(user_id)
    if not rec:
        return False
    if rec.get("key_id"):
        with contextlib.suppress(headscale_api.HeadscaleApiError, ValueError, OSError):
            (api or _api()).expire_key(str(rec["key_id"]))
    return True


def window(user_id: str, now: float, api: Any = None) -> dict[str, Any]:
    """The person's open window ({} when none); one past its time is closed here."""
    data = read_json(_windows_file(), {})
    rec = data.get(str(user_id)) if isinstance(data, dict) else None
    if not isinstance(rec, dict):
        return {}
    if float(rec.get("until") or 0) <= now:
        close_window(user_id, api)
        return {}
    return rec


# -------------------------------------------------------------------------------------- views
def view(user: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """A person's devices, their open window and the devices that joined through it just now."""
    now = time.time() if now is None else now
    uid = str(user.get("id") or "")
    out: dict[str, Any] = {
        "on": headscale_state.is_on(),
        "running": False,
        "url": headscale_state.own_url(),
        "group": group(user),
        "devices": [],
        "window": None,
        "added": [],
    }
    if not out["on"] or not _running():
        return out
    api = _api()
    nodes = _theirs(api.nodes(), uid)
    win = window(uid, now, api)
    if win:
        new = [n for n in nodes if n["id"] not in win.get("seen", [])]
        if new:  # the key was used (single use anyway): the window's work is done
            close_window(uid, api)
            out["added"] = [row(n, now)["name"] for n in new]
            _audit("headscale.device_joined", "", "", person=str(user.get("username") or ""), devices=out["added"])
            sync_quietly()
        else:
            out["window"] = {"until": float(win["until"])}
    out["devices"] = [row(n, now) for n in nodes]
    out["running"] = True
    return out


def _hs_user(api: Any, user: dict[str, Any]) -> dict[str, Any]:
    """The person's Headscale user, made now when it is their first device."""
    name = hs_name(str(user.get("id") or ""))
    found = next((u for u in api.users() if u["name"] == name), None)
    if found:
        return found
    shown = str(user.get("display_name") or user.get("username") or "")
    try:
        made = api.create_user(name, shown)
    except ValueError:  # a name Headscale can't show: the user without it
        made = api.create_user(name)
    if not made.get("id"):
        made = next((u for u in api.users() if u["name"] == name), {})
    if not made.get("id"):
        raise DeviceError("The server did not make this person's account.", "no_user")
    return made


def open_window(user: dict[str, Any], by: str = "", ip: str = "", now: float | None = None) -> dict[str, Any]:
    """Opens Add a device for this person: {key, until, url}. The key is single use, pre-approved and
    ends with the window; it is returned here only."""
    now = time.time() if now is None else now
    if not group(user):
        raise DeviceError("This person can't have devices on the private network.", "no_devices", 403)
    api = _ready()
    uid = str(user["id"])
    close_window(uid, api)  # one window per person: an older key stops working
    try:
        hs = _hs_user(api, user)
        seen = [n["id"] for n in _theirs(api.nodes(), uid)]
        sync_quietly(api)  # the person is in their group before the device joins
        key = api.create_key(user_id=str(hs["id"]), minutes=WINDOW_MINUTES)
    except headscale_api.HeadscaleApiError as e:
        raise DeviceError(str(e), "server_refused", 502) from None
    until = now + WINDOW_MINUTES * 60
    _put(uid, {"key_id": str(key.get("id") or ""), "until": until, "seen": seen, "by": by})
    _audit("headscale.device_window", by, ip, person=str(user.get("username") or ""), minutes=WINDOW_MINUTES)
    return {"key": key["key"], "until": until, "url": headscale_state.own_url()}


def auth_id_from(text: str) -> str:
    """The sign-in code in what the person pasted: the device's link (…/register/<code>), the command
    the page shows (--auth-id <code>), or the code alone. "" when there is none."""
    s = str(text or "").strip()[:600]
    found = (
        re.search(rf"/register/({_AUTH})(?:[/?#]|$)", s)
        or re.search(rf"--(?:auth-id|key)[ =]({_AUTH})(?:\s|$)", s)
        or re.fullmatch(rf"({_AUTH})", s)
    )
    return found.group(1) if found else ""


def register(user: dict[str, Any], code: str, by: str = "", ip: str = "", now: float | None = None) -> dict[str, Any]:
    """A device that signed in on a web page joins as this person's, from the link it showed."""
    now = time.time() if now is None else now
    api = _ready()
    uid = str(user["id"])
    if not group(user):
        raise DeviceError("This person can't have devices on the private network.", "no_devices", 403)
    if not window(uid, now, api):
        raise DeviceError("Open Add a device first: a sign-in link is taken only while it is open.", "no_window", 409)
    host = urlsplit(str(code or "").strip()).hostname if "://" in str(code or "") else None
    own = urlsplit(headscale_state.own_url()).hostname
    if host and own and host.lower() != own:
        raise DeviceError("That link is for another server, not this NAS's.", "other_server")
    auth_id = auth_id_from(code)
    if not auth_id:
        raise DeviceError("That isn't a sign-in link from the device.", "bad_code")
    hs = _hs_user(api, user)
    target = hs["name"] if headscale_server.MINOR == "0.29" else str(hs["id"])
    try:
        node = api.register(auth_id, target)
    except (headscale_api.HeadscaleApiError, ValueError) as e:
        raise DeviceError(f"The device was not added: {e} Sign in on it again for a new link.", "not_added") from None
    close_window(uid, api)
    added = row(node, now)
    _audit("headscale.device_added", by, ip, person=str(user.get("username") or ""), device=added["name"])
    sync_quietly(api)
    return added


def remove(user: dict[str, Any], node_id: str = "", by: str = "", ip: str = "") -> int:
    """Removes one of the person's devices (node_id) or all of them (""): it must join again to come
    back. Returns how many went."""
    api = _ready()
    theirs = _theirs(api.nodes(), str(user["id"]))
    gone = [n for n in theirs if not node_id or n["id"] == str(node_id)]
    if node_id and not gone:
        raise DeviceError("That device is not this person's.", "not_found", 404)
    for n in gone:
        try:
            api.delete_node(n["id"])
        except headscale_api.HeadscaleApiError as e:
            raise DeviceError(str(e), "server_refused", 502) from None
    if gone:
        names = [row(n, 0)["name"] for n in gone]
        _audit("headscale.device_removed", by, ip, person=str(user.get("username") or ""), devices=names)
        sync_quietly(api)
    return len(gone)


# ----------------------------------------------------------------------------------------- sync
def _follow(
    api: Any, hs: dict[str, Any], person: dict[str, Any] | None, theirs: list[dict[str, Any]], now: float
) -> int:
    """One Headscale user made to match Kiboto; returns the devices it touched."""
    if person is None:  # gone from Kiboto: devices first (Headscale keeps a user that has some)
        for n in theirs:
            api.delete_node(n["id"])
        api.delete_user(str(hs["id"]))
        _audit("headscale.person_removed", "", "", devices=len(theirs))
        return len(theirs)
    if group(person):
        return 0
    live = [n for n in theirs if not row(n, now)["expired"]]
    for n in live:
        api.expire_node(n["id"])
    if live:
        _audit("headscale.devices_signed_out", "", "", person=str(person.get("username") or ""), devices=len(live))
    return len(live)


def sync(now: float | None = None, api: Any = None) -> dict[str, Any]:
    """Makes Headscale match Kiboto's people and writes the access rules (see the module's text)."""
    from backend import users_db

    now = time.time() if now is None else now
    if api is None:
        if not _running():
            return {"skipped": True}
        api = _api()
    with _sync_lock:
        people = {hs_name(str(p["id"])): p for p in users_db.list_users()}
        users = [u for u in api.users() if str(u.get("name") or "").startswith("kb-")]
        nodes = api.nodes()
        touched = 0
        for hs in users:
            theirs = [n for n in nodes if n.get("user") == hs["name"]]
            try:
                touched += _follow(api, hs, people.get(hs["name"]), theirs, now)
            except (headscale_api.HeadscaleApiError, ValueError) as e:
                logger.warning("[Headscale] %s was not brought in line: %s", hs["name"], e)
        members: dict[str, list[str]] = {g: [] for g in headscale_policy.GROUPS}
        tested: dict[str, str] = {}
        nas = any(headscale_policy.NAS_TAG in n.get("tags", []) for n in nodes)
        for hs in sorted(users, key=lambda u: u["name"]):
            g = group(people.get(hs["name"]))
            if not g:
                continue
            members[g].append(hs["name"])
            has = any(n.get("user") == hs["name"] and not row(n, now)["expired"] for n in nodes)
            if nas and has and g not in tested:
                tested[g] = hs["name"]
        routes, exit_node = headscale_routes.wanted()  # what administrators turned on (H6)
        doc = headscale_policy.build(members, headscale_policy.ports(), tested, routes=routes, exit_node=exit_node)
        why = headscale_policy.apply(doc, api, now)
        headscale_routes.reconcile(api, nodes)  # the server lets the NAS serve exactly that
    return {"touched": touched, "rules": why or "ok"}


def sync_quietly(api: Any = None) -> None:
    """sync(), for the hooks and the scheduler: a server that does not answer waits for the next one."""
    try:
        sync(api=api)
    except (OSError, ValueError, RuntimeError, KeyError, sqlite3.Error) as e:
        logger.warning("[Headscale] people were not brought in line: %s", e)


def follow_people() -> None:
    """users_db.on_people_change: someone was added, renamed, given a new role or removed."""
    if headscale_state.is_on():
        sync_quietly()


def follow_status(_user: Any = None, _active: Any = None) -> None:
    """users_db.on_status_change: someone was turned off or on."""
    follow_people()
