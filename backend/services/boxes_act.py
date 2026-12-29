"""Several Kiboto boxes from one place (ADR 0030), batch M3: what a household box given `manage` may do
here, as the people linked from there, and the linked accounts themselves.

Linking (once per person and box): the console box asks for a link request (`manage.link_request`,
single use, 10 minutes, only its hash kept, in memory) and opens this box's own page with it. The person
signs in here the normal way and confirms with their own password here (`accept`); this box keeps
{that box, that person there} -> their account here in `data/federation/box_accounts.json` (this
machine's alone: settings backups leave `federation/` out) and tells the console box (`manage.linked`).
Kids, guests and helper sign-ins are never linked.

Every action is checked here with this box's own rights, whatever the console box said: the link has
`manage` and is not paused (peer_link refuses before the op runs), the person there is linked to an
account here that is active and is not a kid, guest or helper, and that account holds the action's scope
now. The console box checked the same scope there first: the lower of both. Each action carries a
16-byte `req` id kept here 15 minutes, so a retry after a timeout never runs twice. An action answers at
once with a job id; `manage.job` says how it went. 20 actions a minute per box ("busy" past that).

What may be done is the table ACTIONS and nothing else: apps (start, stop, restart, update, check for
updates), machines (start, shut down, restart, turn off now) and marking a drive finding as seen. No
password, person, key, file or storage that can be erased is reachable from another box. Each action and
each refusal goes into this box's security log with the person here and the box and person there; a
machine turned off from there, and three refusals in 10 minutes, are told to this box's administrators.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import peer_link

ACCOUNTS_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "box_accounts.json")  # people linked from there
LINKED_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "box_linked.json")  # people here linked there
DONE_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "box_actions.json")  # the last actions from there
REQUEST_SECS = 600.0
SEEN_SECS = 900.0
SEEN_MAX = 256
JOB_SECS = 900.0
JOBS_MAX = 128
ACTS_PER_MIN = 20
KEEP_DONE = 20
REFUSALS_TOLD = (3, 600.0)  # this many refusals from one box in this many seconds: told to the administrators
NOT_LINKABLE = ("kid", "guest", "helper")
NAME_MAX = 64
_REQ = re.compile(r"^[0-9a-f]{32}$")
_UID = re.compile(r"^[A-Za-z0-9_.@-]{1,64}$")
_APP = re.compile(r"^[a-zA-Z0-9_.-]{1,128}$")
_VM = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_DEV = re.compile(r"^[a-z][a-z0-9]{1,31}$")
# what an action may raise while it runs: a service gone, a refusal, a database busy
RUN_ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error)

# op -> (any of these scopes, here and on the console box; the console's confirmation, "" for none)
ACTIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "manage.app.start": (("containers:manage",), ""),
    "manage.app.stop": (("containers:manage",), "boxes.app_stop"),
    "manage.app.restart": (("containers:manage",), ""),
    "manage.app.update": (("containers:manage",), "boxes.app_update"),
    "manage.apps.check": (("containers:manage",), ""),
    "manage.vm.start": (("vms:manage", "system:config"), ""),
    "manage.vm.shutdown": (("vms:manage", "system:config"), "boxes.vm_shutdown"),
    "manage.vm.restart": (("vms:manage", "system:config"), "boxes.vm_force"),
    "manage.vm.force_off": (("vms:manage", "system:config"), "boxes.vm_force"),
    "manage.alert.ack": (("storage:write",), ""),
}
TOLD = ("manage.vm.force_off",)  # told to this box's administrators when done from another box

_lock = threading.Lock()
_requests: dict[str, dict[str, Any]] = {}  # sha256(request) -> {peer, uid, username, until}
_seen: OrderedDict[tuple[str, str], tuple[float, dict[str, Any]]] = OrderedDict()  # (peer, req) -> answer
_jobs: dict[str, dict[str, Any]] = {}  # job id -> what it is and how it went
_acts: dict[str, list[float]] = {}  # peer -> its actions in the last minute
_refusals: dict[str, list[float]] = {}  # peer -> its refusals in the last REFUSALS_TOLD seconds


WHY_CHARS = 400  # why it could not be done, as the asking box shows it: whole sentences


class Refused(RuntimeError):
    """An action that could not be done here; `key` names why for the console box."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


# what each action does here: (target, the account here) -> a small answer. The machines' own code lives
# in the API layer (api/vms.py), which adds theirs (api/boxes.py).
Doer = Callable[[str, dict[str, Any]], dict[str, Any]]
DOERS: dict[str, Doer] = {}


# --- who may ask ---------------------------------------------------------------------------------------
def _household_on(rec: dict[str, Any]) -> None:
    if not peer_link.household(rec):
        raise peer_link.LinkError("not_household", "Only the household's own boxes may ask this.")
    if not peer_link.boxes_enabled():
        raise peer_link.LinkError("off", "Manage several boxes is off on this box.")


def _name(value: Any) -> str:
    return str(value if value is not None else "")[:NAME_MAX]


def _actor(args: dict[str, Any]) -> dict[str, str]:
    """The person on the console box, as it says: their id there and their name there (for the log)."""
    said = args.get("actor")
    uid = str(said.get("uid") or "") if isinstance(said, dict) else ""
    if not _UID.match(uid):
        raise peer_link.LinkError("bad_request", "The request names no person.")
    return {"uid": uid, "username": _name(said.get("username") if isinstance(said, dict) else "")}


def _count(store: dict[str, list[float]], peer: str, window: float, now: float) -> list[float]:
    recent = [t for t in store.get(peer, []) if now - t < window]
    recent.append(now)
    store[peer] = recent
    return recent


def _busy(peer: str, now: float) -> None:
    with _lock:
        recent = [t for t in _acts.get(peer, []) if now - t < 60.0]
        if len(recent) >= ACTS_PER_MIN:
            _acts[peer] = recent
            raise peer_link.LinkError("busy", "Asked too often: wait a minute.", int(60 - (now - recent[0])) + 1)
        _count(_acts, peer, 60.0, now)


# --- linked accounts (this box is the managed one) ------------------------------------------------------
def _read(path: str) -> dict[str, dict[str, Any]]:
    data = read_json(path, {})
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _write(path: str, data: dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    atomic_write_json(path, data)


@json_locked(lambda path, *a, **k: path)
def _edit(path: str, change: Callable[[dict[str, dict[str, Any]]], Any]) -> Any:
    data = _read(path)
    out = change(data)
    _write(path, data)
    return out


def mapping(peer: str, uid: str) -> dict[str, Any] | None:
    """The account here that person there is linked to: {local, local_name, their_name, at}."""
    found = (_read(ACCOUNTS_FILE).get(peer) or {}).get(uid)
    return dict(found) if isinstance(found, dict) else None


def accounts(peer: str) -> list[dict[str, Any]]:
    """The people linked from that box, for this box's administrators: person there -> person here."""
    from backend.users_db import get_user_by_id

    out = []
    for uid, m in sorted((_read(ACCOUNTS_FILE).get(peer) or {}).items()):
        if not isinstance(m, dict):
            continue
        user = get_user_by_id(str(m.get("local") or ""))
        out.append(
            {
                "uid": uid,
                "their_name": _name(m.get("their_name")),
                "local": str(m.get("local") or ""),
                "local_name": str((user or {}).get("username") or m.get("local_name") or ""),
                "active": bool(user and user.get("status", "active") == "active"),
                "at": m.get("at"),
            }
        )
    return out


def link_request(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """`manage.link_request`: a single-use request (10 minutes) the person takes to this box's page, or
    the account they are linked to already."""
    _household_on(rec)
    actor = _actor(args)
    _busy(peer, time.time())
    found = mapping(peer, actor["uid"])
    if found:
        return {"linked_as": _name(found.get("local_name"))}
    request = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        for h in [h for h, r in _requests.items() if r["until"] < now]:
            del _requests[h]
        _requests[_hash(request)] = {"peer": peer, **actor, "until": now + REQUEST_SECS}
    from backend.services import boxes_watch

    addresses = boxes_watch.overview().get("addresses") or []
    return {"request": request, "addresses": [a for a in addresses if isinstance(a, str)][:2]}


def _hash(request: str) -> str:
    return hashlib.sha256(str(request or "").encode()).hexdigest()


def request_info(request: str) -> dict[str, Any] | None:
    """Who asks to be linked with a request (not used up): that box's name and fingerprint and the
    person's name there. None when it is not a request of the last 10 minutes."""
    with _lock:
        found = _requests.get(_hash(request))
    if not found or found["until"] < time.time():
        return None
    rec = peer_link.link(found["peer"]) or {}
    pub = str(rec.get("box_pub") or "")
    return {
        "box": _name(rec.get("name") or "Kiboto"),
        "fingerprint": peer_link.fingerprint(pub) if pub else "",
        "person": found["username"],
    }


def linkable(user: dict[str, Any] | None) -> bool:
    """An account that may be linked to a person on another box: active, not a kid, guest or helper."""
    return bool(user) and user.get("status", "active") == "active" and user.get("role_id") not in NOT_LINKABLE


def accept(request: str, local_uid: str, actor_ip: str = "") -> dict[str, Any]:
    """Uses up a link request for the account signed in here (its password was checked by the route).
    Refused for a kid, guest or helper, a request used or older than 10 minutes, or a box no longer the
    household's with managing on. Tells the console box (best effort)."""
    from backend.users_db import get_user_by_id

    user = get_user_by_id(local_uid)
    if not linkable(user):
        raise peer_link.LinkError("not_linkable", "This account can't be linked to another box.")
    with _lock:
        found = _requests.pop(_hash(request), None)
    if not found or found["until"] < time.time():
        raise peer_link.LinkError("no_request", "That link request is used or too old: start again there.")
    rec = peer_link.link(found["peer"])
    if not rec:
        raise peer_link.LinkError("not_linked", "That box is no longer linked.")
    _household_on(rec)
    local_name = str((user or {}).get("username") or "")
    entry = {"local": local_uid, "local_name": local_name, "their_name": found["username"], "at": time.time()}
    _edit(ACCOUNTS_FILE, lambda data: data.setdefault(found["peer"], {}).__setitem__(found["uid"], entry))
    audit(
        "boxes.account_linked",
        local_name,
        actor_ip,
        local_uid,
        from_box=_name(rec.get("name")),
        from_person=found["username"],
    )
    _tell(found["peer"], "manage.linked", {"uid": found["uid"], "as": local_name})
    return {"box": _name(rec.get("name")), "person": found["username"], "as": local_name}


def drop_mapping(peer: str, uid: str, actor: str = "", tell: bool = True) -> bool:
    """Drops what that person there was linked to here; tells that box. True when there was one."""

    def drop(data: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        gone = (data.get(peer) or {}).pop(uid, None)
        if peer in data and not data[peer]:
            del data[peer]
        return gone

    gone = _edit(ACCOUNTS_FILE, drop) if mapping(peer, uid) else None
    if gone:
        rec = peer_link.link(peer) or {}
        audit("boxes.account_unlinked", actor, "", from_box=_name(rec.get("name")), from_person=gone.get("their_name"))
        if tell:
            _tell(peer, "manage.unlink", {"uid": uid, "of": "answerer"})
    return bool(gone)


# --- linked accounts (this box is the console) ----------------------------------------------------------
def linked_as(peer: str, uid: str) -> str:
    """The account a person here is linked to on that box, as it said ("" when not linked)."""
    found = (_read(LINKED_FILE).get(peer) or {}).get(uid)
    return _name(found.get("as")) if isinstance(found, dict) else ""


def note_linked(peer: str, uid: str, name: str) -> None:
    entry = {"as": _name(name), "at": time.time()}
    _edit(LINKED_FILE, lambda data: data.setdefault(peer, {}).__setitem__(uid, entry))


def forget_linked(peer: str, uid: str) -> bool:
    def drop(data: dict[str, dict[str, Any]]) -> bool:
        gone = (data.get(peer) or {}).pop(uid, None) is not None
        if peer in data and not data[peer]:
            del data[peer]
        return gone

    return bool(_edit(LINKED_FILE, drop)) if linked_as(peer, uid) else False


def forget_box(peer: str) -> int:
    """A box unpaired here (M6): who was linked from it and to it is dropped, without telling it (it
    was told of the unpairing, or is gone). How many links."""
    gone = 0
    for path in (ACCOUNTS_FILE, LINKED_FILE):
        if peer in _read(path):
            gone += len(_edit(path, lambda data: data.pop(peer, None) or {}))
    return gone


def forget_person(uid: str) -> int:
    """A person removed here: what they were linked to on other boxes, and who was linked to their account
    from other boxes, is dropped, and those boxes are told (in the background). How many links."""
    if not uid:
        return 0
    told: list[tuple[str, str, str]] = []

    def mine(data: dict[str, dict[str, Any]]) -> None:
        for peer, people in data.items():
            if people.pop(uid, None) is not None:
                told.append((peer, uid, "asker"))

    def theirs(data: dict[str, dict[str, Any]]) -> None:
        for peer, people in data.items():
            for them in [k for k, m in people.items() if isinstance(m, dict) and m.get("local") == uid]:
                del people[them]
                told.append((peer, them, "answerer"))

    if os.path.exists(LINKED_FILE):
        _edit(LINKED_FILE, mine)
    if os.path.exists(ACCOUNTS_FILE):
        _edit(ACCOUNTS_FILE, theirs)
    for peer, who, of in told:
        _spawn(_tell, peer, "manage.unlink", {"uid": who, "of": of})
    return len(told)


def _tell(peer: str, op: str, args: dict[str, Any]) -> bool:
    """Tells the other box what changed here; it may be away (it asks again when it needs to)."""
    try:
        peer_link.call(peer, op, args)
    except peer_link.LinkError as e:
        logger.info("[Boxes] %s was not told (%s): %s", peer, op, e.key)
        return False
    return True


def _op_linked(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """`manage.linked` (that box tells this one): a person here is linked to an account there."""
    _household_on(rec)
    uid = str(args.get("uid") or "")
    if not _UID.match(uid):
        raise peer_link.LinkError("bad_request", "The request names no person.")
    note_linked(peer, uid, _name(args.get("as")))
    return {"ok": True}


def _op_unlink(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """`manage.unlink`: of="asker", the person is that box's (drop what they are linked to here); of=
    "answerer", the person is this box's (drop what this box knows they are linked to there)."""
    _household_on(rec)
    uid = str(args.get("uid") or "")
    if not _UID.match(uid):
        raise peer_link.LinkError("bad_request", "The request names no person.")
    if args.get("of") == "answerer":
        return {"ok": forget_linked(peer, uid)}
    return {"ok": drop_mapping(peer, uid, tell=False)}


# --- doing ----------------------------------------------------------------------------------------------
def _person(peer: str, actor: dict[str, str], scopes: tuple[str, ...]) -> dict[str, Any]:
    """The account here that acts, checked now: linked, active, not a kid, guest or helper, and holding
    one of `scopes`."""
    from backend.auth import has_scope
    from backend.users_db import get_user_by_id

    found = mapping(peer, actor["uid"])
    if not found:
        raise peer_link.LinkError("not_linked_account", "Link your account on this box first.")
    user = get_user_by_id(str(found.get("local") or ""))
    if user is None:
        drop_mapping(peer, actor["uid"], tell=False)
        raise peer_link.LinkError("not_linked_account", "Link your account on this box first.")
    if user.get("status", "active") != "active":
        raise peer_link.LinkError("account_off", "Your account on this box is turned off.")
    granted = list(user.get("scopes") or [])
    if user.get("role_id") in NOT_LINKABLE or not any(has_scope(granted, s) for s in scopes):
        raise peer_link.LinkError("no_right", "Your account on this box may not do this.")
    return {"user_id": str(user["id"]), "username": str(user.get("username") or ""), "role_id": user.get("role_id")}


# what an action's target looks like, by the op's second word (manage.<kind>.<what>)
TARGETS: dict[str, Callable[[str], Any]] = {
    "app": _APP.match,
    "apps": lambda target: target == "",
    "vm": _VM.match,
    "alert": lambda target: target.startswith("drive:") and _DEV.match(target[6:]),
}


def _target(op: str, args: dict[str, Any]) -> str:
    target = str(args.get("target") or "")
    check = TARGETS.get(op.split(".")[1])
    if not (check and check(target)):
        raise peer_link.LinkError("bad_request", "That is not something this box can do that to.")
    return target


def _req(args: dict[str, Any]) -> str:
    req = str(args.get("req") or "")
    if not _REQ.match(req):
        raise peer_link.LinkError("bad_request", "The request has no id.")
    return req


def _was_seen(peer: str, req: str, now: float) -> dict[str, Any] | None:
    with _lock:
        for k in [k for k, (at, _a) in _seen.items() if now - at > SEEN_SECS]:
            del _seen[k]
        kept = _seen.get((peer, req))
        return dict(kept[1]) if kept else None


def _keep_seen(peer: str, req: str, answer: dict[str, Any], now: float) -> None:
    with _lock:
        _seen[(peer, req)] = (now, dict(answer))
        while len(_seen) > SEEN_MAX:
            _seen.popitem(last=False)


def _spawn(fn: Callable[..., Any], *args: Any) -> None:
    threading.Thread(target=fn, args=args, daemon=True, name="boxes-action").start()


def act(op: str, peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """One action asked by that box: checked here, run in the background; {job, state}. The same `req`
    again answers what it answered the first time and runs nothing."""
    _household_on(rec)
    now = time.time()
    req = _req(args)
    kept = _was_seen(peer, req, now)
    if kept is not None:
        return kept
    _busy(peer, now)
    actor = _actor(args)
    target = str(args.get("target") or "")[:140]
    try:
        target = _target(op, args)
        # the box and the person there go with it: the heavy actions tell this box's administrators who
        person = {**_person(peer, actor, ACTIONS[op][0]), "from_peer": peer, "from_person": actor["username"]}
    except peer_link.LinkError as e:
        refused(peer, op, e.key, actor["username"], target)
        raise
    job = {"id": secrets.token_hex(8), "peer": peer, "op": op, "target": target, "state": "running", "at": now}
    with _lock:
        for old in sorted(_jobs, key=lambda j: _jobs[j]["at"])[: max(0, len(_jobs) - JOBS_MAX + 1)]:
            del _jobs[old]
        _jobs[job["id"]] = job
    _spawn(_run, job, person, actor)
    out = {"job": job["id"], "state": "running"}
    _keep_seen(peer, req, out, now)
    return out


def _run(job: dict[str, Any], person: dict[str, Any], actor: dict[str, str]) -> None:
    doer = DOERS.get(job["op"])
    result: dict[str, Any] = {}
    try:
        if doer is None:
            raise Refused("on_the_box", "This box can't do that from another box.")
        result = doer(job["target"], person) or {}
        state, key, text = "done", "", ""
    except Refused as e:
        state, key, text = "failed", e.key, str(e)
    except RUN_ERRORS as e:
        logger.warning("[Boxes] %s from another box failed: %s", job["op"], type(e).__name__, exc_info=True)
        state, key, text = "failed", "failed", ""  # what went wrong stays in this box's log
    with _lock:
        job.update(state=state, why=key, text=text[:WHY_CHARS], ended=time.time(), result=result)
    rec = peer_link.link(job["peer"]) or {}
    pub = str(rec.get("box_pub") or "")
    details = {
        "op": job["op"],
        "target": job["target"],
        "result": state if not key else f"{state}: {key}",
        "from_box": _name(rec.get("name")),
        "from_fingerprint": peer_link.fingerprint(pub) if pub else "",
        "from_person": actor["username"],
    }
    audit("boxes.remote_action", person["username"], "", person["user_id"], **details)
    _remember(job["peer"], {**details, "as": person["username"], "at": time.time()})
    if job["op"] in TOLD and state == "done":
        _notice("boxes_force_off", details["from_box"], actor["username"], _vm_name(job["target"]))


def _vm_name(vm_id: str) -> str:
    """A machine's name for the administrators' message (its id when it has none)."""
    from backend.services import vm_store

    saved = read_json(vm_store.VMS_CONFIG_FILE, default=None)
    for vm in saved if isinstance(saved, list) else []:
        if isinstance(vm, dict) and vm.get("id") == vm_id and vm.get("name"):
            return _name(vm.get("name"))
    return vm_id


def job(peer: str, args: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """`manage.job`: how an action that box asked for went (only its own)."""
    _household_on(rec)
    held = peer_link.box_grants(rec)
    if not (held["watch"] or "manage" in (rec.get("grants") or [])):
        raise peer_link.LinkError("not_allowed", "This box does not allow that to the other box.")
    with _lock:
        found = dict(_jobs.get(str(args.get("job") or "")) or {})
    if not found or found.get("peer") != peer:
        raise peer_link.LinkError("no_job", "This box knows no such action.")
    # never a field named "error": the asking box reads that as a refusal of the request itself
    return {k: found.get(k) for k in ("op", "target", "state", "why", "text", "result") if k in found}


def _remember(peer: str, line: dict[str, Any]) -> None:
    def put(data: dict[str, Any]) -> None:
        data[peer] = ([line] + [x for x in data.get(peer) or [] if isinstance(x, dict)])[:KEEP_DONE]

    try:
        _edit(DONE_FILE, put)
    except OSError:
        logger.debug("[Boxes] the last actions could not be kept", exc_info=True)


def done_from(peer: str) -> list[dict[str, Any]]:
    """The last actions done here from that box (newest first)."""
    data = read_json(DONE_FILE, {})
    lines = data.get(peer) if isinstance(data, dict) else None
    return [x for x in lines or [] if isinstance(x, dict)][:KEEP_DONE]


def refused(peer: str, op: str, reason: str, from_person: str = "", target: str = "") -> None:
    """A refused action goes into the security log; three in 10 minutes are told to the administrators."""
    rec = peer_link.link(peer) or {}
    box = _name(rec.get("name"))
    audit(
        "boxes.remote_refused",
        "",
        "",
        op=op[:60],
        target=target[:140],
        reason=reason[:40],
        from_box=box,
        from_person=_name(from_person),
    )
    with _lock:
        recent = _count(_refusals, peer, REFUSALS_TOLD[1], time.time())
        tell = len(recent) == REFUSALS_TOLD[0]
    if tell:
        _notice("boxes_refused", box, _name(from_person), str(REFUSALS_TOLD[0]))


def _not_allowed(sender: str, op: str, reason: str) -> None:
    """peer_link refused an action before it ran (not given, paused, unknown): logged like any refusal."""
    if op in ACTIONS or (op.startswith("manage.") and reason == "unknown_op"):
        refused(sender, op, "paused" if (peer_link.link(sender) or {}).get("paused") is True else reason)


# --- telling ---------------------------------------------------------------------------------------------
def _notice(kind: str, box: str, person: str, what: str) -> None:
    from backend.services import notifications

    words = {
        "boxes_force_off": (f"{what} was turned off from {box}", f"{person} on {box} turned off {what} on this box."),
        "boxes_refused": (f"{box} was refused here", f"{box} asked for actions here that were refused {what} times."),
    }[kind]
    try:
        notifications.send_notification(
            words[0],
            words[1],
            level="warning",
            event_type="security",
            dedup_key=f"{kind}:{box}:{what}:{int(time.time() // 600)}",
            text={
                "title_key": f"ev.{kind}.title",
                "msg_key": f"ev.{kind}.msg",
                "params": {"box": box, "person": person, "what": what},
            },
            url="/#/away",
        )
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        logger.warning("[Boxes] could not tell the administrators about %s", box, exc_info=True)


def audit(event: str, actor: str, ip: str, actor_id: str = "", **details: Any) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(
            event,
            "success",
            actor_id=actor_id or None,
            actor_username=actor or None,
            actor_ip=ip or None,
            details=details,
        )
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[Boxes] could not write the security log", exc_info=True)


# --- what the actions do -----------------------------------------------------------------------------------
def _app_power(action: str) -> Doer:
    def do(target: str, _person: dict[str, Any]) -> dict[str, Any]:
        from backend.hardware.docker_stats import container_action

        res = container_action(target, action)
        if not res.get("success"):
            raise Refused("failed", str(res.get("error") or "")[:200])
        return {}

    return do


def _app_update(target: str, person: dict[str, Any]) -> dict[str, Any]:
    """The safe update (its folders kept first, back when it does not hold up). An update that needs a
    password or a database confirmation here is done on this box itself."""
    from backend.services import docker_updates, elevation_password, safe_update, update_runs

    try:
        update_runs.update_now(target, person["username"], False, None)
    except (elevation_password.PasswordNeeded, docker_updates.DatabaseUpgradeWaiting) as e:
        raise Refused("on_the_box", "This update asks for a confirmation on the box itself.") from e
    except safe_update.RolledBack as e:
        raise Refused("rolled_back", str(e)[:200]) from e
    except docker_updates.UpdateRunning as e:
        raise Refused("busy", str(e)[:200]) from e
    return {}


def _apps_check(_target: str, _person: dict[str, Any]) -> dict[str, Any]:
    from backend.services import docker_updates

    found = docker_updates.check_all_container_updates(force=True) or {}
    waiting = [c for c in (found.get("containers") or {}).values() if isinstance(c, dict) and c.get("has_update")]
    return {"waiting": len(waiting)}


def _ack(target: str, _person: dict[str, Any]) -> dict[str, Any]:
    """Drive Health's "I know about this one" for each finding of that drive that may be marked so (to
    watch or replace soon), read from its last reading: no drive is woken. A finding that says replace
    now is dealt with on the box itself."""
    from backend import drive_acks
    from backend.hardware import disks

    dev = target[6:]
    detail = disks.read_smart_detail(dev, False, max_age=7 * 86400.0) or {}
    health = detail.get("drive_health") if isinstance(detail.get("drive_health"), dict) else {}
    serial = str(detail.get("serial") or "")
    if not serial or "standby" in serial.lower():
        serial = str(disks.drive_serials_by_dev().get(dev) or "")
    found = [
        f
        for f in (health or {}).get("findings") or []
        if isinstance(f, dict) and f.get("severity") in drive_acks.ACKABLE and not f.get("acknowledged")
    ]
    if not serial or not found:
        raise Refused("on_the_box", "Nothing here can be marked as seen from another box.")
    for f in found:
        drive_acks.acknowledge(
            serial, str(f.get("code") or ""), f.get("params"), f["severity"], str(f.get("title") or "")
        )
    disks.read_smart_detail(dev, False)  # the verdict again, with them set aside (a sleeping drive stays asleep)
    return {"acked": len(found)}


DOERS.update(
    {
        "manage.app.start": _app_power("start"),
        "manage.app.stop": _app_power("stop"),
        "manage.app.restart": _app_power("restart"),
        "manage.app.update": _app_update,
        "manage.apps.check": _apps_check,
        "manage.alert.ack": _ack,
    }
)


def _handler(op: str) -> Callable[[str, dict[str, Any], dict[str, Any]], Any]:
    return lambda peer, args, rec: act(op, peer, args, rec)


def register(op: str, scopes: tuple[str, ...], confirm: str, doer: Doer | None = None) -> None:
    """One more action a household box given `manage` may ask here (M5 adds Kiboto's own update, power,
    backups and checks): its scopes here and on the console box, the console's confirmation, and what it
    does (a doer in the API layer adds its own)."""
    ACTIONS[op] = (scopes, confirm)
    if doer is not None:
        DOERS[op] = doer
    peer_link.OPS[op] = (_handler(op), "manage")


# what a household box may ask here (peer_link.OPS): actions need `manage` (and not paused); the job, the
# link request and the two notes need only to be the household's own (checked by each handler)
LINK_OPS: dict[str, tuple[Callable[[str, dict[str, Any], dict[str, Any]], Any], str]] = {
    **{op: (_handler(op), "manage") for op in ACTIONS},
    "manage.job": (job, "known"),
    "manage.link_request": (link_request, "manage"),
    "manage.linked": (_op_linked, "known"),
    "manage.unlink": (_op_unlink, "known"),
}
peer_link.OPS.update(LINK_OPS)
peer_link.NOT_ALLOWED.append(_not_allowed)
