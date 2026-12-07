"""Watch together: a host plays a film from the player and others watch it with them, in step.

A session is held in memory only (a restart of Kiboto ends every session; nothing of it is written to
disk but the security log and whether Funnel publishes the guests' path). It has:

- one film, chosen by the host from the player: guests read that one file, its subtitles and the
  session's own channel, as the host would read it, and nothing else of Kiboto;
- a link, `/watch/#zwt_…`: anyone who has it may join, with a name of their choice. The token is in
  the #fragment, which browsers never send to the server, put in logs or pass on in Referer. Joining
  gives a cookie limited to /watch (`kiboto_watch`, session id, person id and a secret of its own);
  `get_current_session` refuses `zwt_` tokens, so a guest has no way into the rest of the API;
- "Let people outside join", per session, off until the host (an admin) turns it on, confirmed: then
  /watch is published through Tailscale Funnel on the share links' port, beside the share links and
  the family portal (the same path-on-a-port pattern, backend/services/family_portal.py). It is taken
  off the internet again as soon as no session has it on. While it is off, guests join only from the
  home network or the tailnet (console_shares.from_home);
- an end: when the host ends it, after MAX_SECS (24 hours) at most, or when the host's player has not
  been seen for HOST_IDLE_SECS;
- the play state: only the host plays, pauses and seeks. Guests watch only: a guest's play, pause or
  seek is refused here whatever an older page asks for (there is no "share control"); guests may
  chat. The state is {playing, position, rate, at}: where the film was at server time `at`. Each player works out where it
  should be from it and corrects its own drift (frontend/src/components/player/watch-sync.js);
- people (the host removes anyone; a removed browser can't join again with the link) and a chat that
  lives only as long as the session.

Every start, join, refusal, removal, change of the outside switch, new link and end is written to the
security log.
"""

from __future__ import annotations

import asyncio
import collections
import hashlib
import hmac
import os
import secrets
import threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from backend.config import logger
from backend.services import tailnet_ports

PREFIX = "zwt_"
COOKIE = "kiboto_watch"
PATH = tailnet_ports.WATCH_PATH
MAX_SECS = 24 * 3600  # a session, and so its link, lives this long at most
HOST_IDLE_SECS = 15 * 60  # the host's player gone this long: the session ends
ONLINE_SECS = 45.0  # a guest seen within this is listed as watching
MAX_GUESTS = 20
MAX_SESSIONS = 8
MAX_PER_HOST = 2
CHAT_KEEP = 200
CHAT_MAX = 500
NAME_MAX = 40
QUEUE_MAX = 200
ACTIONS = ("play", "pause", "seek", "tick")
_lock = threading.RLock()
_SESSIONS: dict[str, Session] = {}


class Refused(PermissionError):
    """The session can't be used (wrong link, ended, removed, full, not from here, not allowed)."""

    def __init__(self, why: str, message: str, status: int = 403):
        self.why = why
        self.status = status
        super().__init__(message)


@dataclass
class Person:
    id: str
    name: str
    secret_hash: str = ""
    host: bool = False
    joined: float = field(default_factory=time.time)
    seen: float = field(default_factory=time.time)
    outside: bool = False
    removed: bool = False
    streams: int = 0  # open event channels


@dataclass
class Session:
    id: str
    token: str
    path: str
    name: str
    duration: float
    subs: list[dict[str, Any]]
    host_id: str
    host_name: str
    principal: Any
    created: float
    expires: float
    host_seen: float
    outside: bool = False
    state: dict[str, Any] = field(default_factory=dict)
    people: dict[str, Person] = field(default_factory=dict)
    chat: collections.deque = field(default_factory=lambda: collections.deque(maxlen=CHAT_KEEP))
    listeners: list[tuple[Any, Any, str]] = field(default_factory=list)
    banned: set[str] = field(default_factory=set)
    seq: int = 0


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def audit(event: str, status: str = "success", actor: str = "", ip: str = "", agent: str = "", **details: Any) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event, status, actor_username=actor or None, actor_ip=ip, actor_user_agent=agent[:200], details=details
    )


def clean_text(value: str, limit: int) -> str:
    """One line of plain text: control characters out, spaces folded, at most `limit` characters."""
    kept = "".join(" " if unicodedata.category(c).startswith("C") else c for c in str(value or ""))
    return " ".join(kept.split())[:limit]


# --- making and ending sessions ---------------------------------------------------------------


def start(path: str, film: dict[str, Any], principal: Any, now: float | None = None) -> Session:
    """A new session for the film the host plays. film: {name, duration, subs}."""
    now = time.time() if now is None else now
    sweep(now)
    with _lock:
        if len(_SESSIONS) >= MAX_SESSIONS:
            raise Refused("busy", "Too many sessions are running on this NAS. End one first.", 429)
        if sum(1 for s in _SESSIONS.values() if s.host_id == principal.user_id) >= MAX_PER_HOST:
            raise Refused("busy", "You are already hosting two sessions. End one first.", 429)
        sid = secrets.token_hex(8)
        session = Session(
            id=sid,
            token=PREFIX + secrets.token_urlsafe(32),
            path=path,
            name=str(film.get("name") or os.path.basename(path)),
            duration=float(film.get("duration") or 0),
            subs=list(film.get("subs") or []),
            host_id=principal.user_id,
            host_name=principal.username,
            principal=principal,
            created=now,
            expires=now + MAX_SECS,
            host_seen=now,
            state={"playing": False, "position": 0.0, "rate": 1.0, "at": now, "by": principal.username, "who": "host"},
        )
        session.people["host"] = Person(id="host", name=principal.username, host=True, joined=now, seen=now)
        _SESSIONS[sid] = session
    audit("watch.start", actor=principal.username, session=sid, film=session.name)
    return session


def guest_viewer(session: Session, pid: str) -> str:
    """A guest's live conversion, as video_compat knows it."""
    return f"{(session.principal.username or '').lower()}|watch-{session.id}-{pid}"


def _halt_stream(session: Session, pid: str) -> None:
    """A guest's converted stream stops when they are removed or the session ends: it was checked
    only when it started, and would hold a conversion slot while their browser kept pulling (FM-14)."""
    from backend.services import video_compat

    if pid != "host":
        video_compat.halt_viewer(guest_viewer(session, pid))


def end(sid: str, why: str = "host", actor: str = "") -> bool:
    """Ends a session: everyone's channel closes, the link stops, and Funnel's path goes when unused."""
    with _lock:
        session = _SESSIONS.pop(sid, None)
    if session is None:
        return False
    _send(session, {"type": "ended", "why": why})
    for pid in list(session.people):
        _halt_stream(session, pid)
    audit("watch.end", actor=actor, session=sid, why=why, people=len(session.people) - 1)
    if session.outside:
        withdraw_if_unused()
    return True


# kids and guests don't open things to people with a link (the start route refuses them too)
NO_HOST_ROLES = ("kid", "guest")


def _host_active(user_id: str) -> bool:
    """The host still exists, is active and may still host: a session kept serving after its host
    became a kid or a guest (OS10-SEC-14)."""
    from backend.users_db import get_user_by_id

    user = get_user_by_id(user_id) if user_id else None
    return bool(user) and user.get("status", "active") == "active" and user.get("role_id") not in NO_HOST_ROLES


def _why_over(s: Session, now: float, check_host: bool) -> str:
    if now >= s.expires:
        return "expired"
    if now - s.host_seen > HOST_IDLE_SECS and not s.people["host"].streams:
        return "host_idle"
    if check_host and not _host_active(s.host_id):
        return "host_gone"
    return ""


def sweep(now: float | None = None, check_host: bool = False) -> list[str]:
    """Ends sessions past their 24 hours, whose host's player has gone, or (check_host) whose host's
    account was turned off or removed, and takes the guests' path off the internet when no session
    needs it (after a restart of Kiboto too). Called once a minute with check_host."""
    now = time.time() if now is None else now
    with _lock:
        listed = list(_SESSIONS.values())
    gone = [(s.id, why) for s in listed if (why := _why_over(s, now, check_host))]
    for sid, why in gone:
        end(sid, why)
    withdraw_if_unused()
    return [sid for sid, _why in gone]


def get(sid: str, host_id: str = "") -> Session:
    """A live session; with host_id, only that host's (a person can't steer someone else's)."""
    with _lock:
        session = _SESSIONS.get(sid)
    if session is None or time.time() >= session.expires:
        raise Refused("ended", "This session has ended.", 404)
    if host_id and session.host_id != host_id:
        raise Refused("ended", "This session has ended.", 404)
    return session


def hosted_by(user_id: str) -> list[Session]:
    with _lock:
        return [s for s in _SESSIONS.values() if s.host_id == user_id]


def host_group(user_id: str, path: str) -> str | None:
    """The conversion group of the session this person hosts for the film at `path` (their own
    converted stream shares the session's one slot with its guests), or None."""
    if not user_id:
        return None
    real = os.path.realpath(path)
    now = time.time()
    with _lock:
        hosted = [s for s in _SESSIONS.values() if s.host_id == user_id and now < s.expires]
    for s in hosted:
        if os.path.realpath(s.path) == real:
            return f"watch-{s.id}"
    return None


def outside_on() -> bool:
    with _lock:
        return any(s.outside for s in _SESSIONS.values())


def host_seen(session: Session) -> None:
    session.host_seen = time.time()
    session.people["host"].seen = session.host_seen


def new_link(session: Session, actor: str) -> str:
    """A new link: the old one stops working; people already watching stay."""
    with _lock:
        session.token = PREFIX + secrets.token_urlsafe(32)
    audit("watch.new_link", actor=actor, session=session.id)
    return session.token


# --- joining ----------------------------------------------------------------------------------


def find(token: str) -> Session | None:
    if not token.startswith(PREFIX) or len(token) > 128:
        return None
    with _lock:
        for s in _SESSIONS.values():
            if hmac.compare_digest(_hash(s.token), _hash(token)):
                return s
    return None


def join(token: str, name: str, device: str, where: dict[str, Any]) -> tuple[Session, Person, str]:
    """Lets someone with the link in: (session, person, cookie). `device` is the browser's cookie from
    before: the same browser comes back as the same person, a removed one stays out. where: {ip,
    agent, home: on the home network or tailnet}."""
    session = find(token)
    try:
        if session is None or time.time() >= session.expires:
            raise Refused("unknown", "This link isn't valid any more.", 404)
        if not (where.get("home") or session.outside):
            raise Refused("outside", "This session is open only on the home network.")
        person, cookie = _admit(session, name, device, bool(not where.get("home")))
    except Refused as e:
        audit("watch.join", "failure", ip=where.get("ip", ""), agent=where.get("agent", ""), why=e.why)
        raise
    audit("watch.join", ip=where.get("ip", ""), agent=where.get("agent", ""), session=session.id, person=person.id)
    _send_people(session)
    return session, person, cookie


def _admit(session: Session, name: str, device: str, outside: bool) -> tuple[Person, str]:
    sid, _, rest = (device or "").partition(".")
    pid, _, secret = rest.partition(".")
    with _lock:
        if sid == session.id and secret and _hash(secret) in session.banned:
            raise Refused("removed", "The host removed you from this session.")
        known = session.people.get(pid) if sid == session.id else None
        if known and not known.removed and secret and hmac.compare_digest(known.secret_hash, _hash(secret)):
            known.name = clean_text(name, NAME_MAX) or known.name
            known.seen = time.time()
            return known, device
        if sum(1 for p in session.people.values() if not p.host and not p.removed) >= MAX_GUESTS:
            raise Refused("full", "This session is full.", 429)
        secret = secrets.token_urlsafe(24)
        person = Person(
            id="g" + secrets.token_hex(4),
            name=clean_text(name, NAME_MAX) or "Guest",
            secret_hash=_hash(secret),
            outside=outside,
        )
        session.people[person.id] = person
    return person, f"{session.id}.{person.id}.{secret}"


def guest(cookie: str, home: bool) -> tuple[Session, Person]:
    """The session and person a guest's cookie belongs to, while it holds."""
    sid, _, rest = (cookie or "").partition(".")
    pid, _, secret = rest.partition(".")
    if not (sid and pid and secret):
        raise Refused("no_cookie", "Open the link you were given again.", 401)
    session = get(sid)
    if _hash(secret) in session.banned:
        raise Refused("removed", "The host removed you from this session.")
    person = session.people.get(pid)
    if person is None or person.host or not hmac.compare_digest(person.secret_hash, _hash(secret)):
        raise Refused("no_cookie", "Open the link you were given again.", 401)
    if not (home or session.outside):
        raise Refused("outside", "This session is open only on the home network.")
    person.seen = time.time()
    return session, person


def leave(session: Session, person: Person) -> None:
    with _lock:
        session.people.pop(person.id, None)
    _send_people(session)


def remove(session: Session, pid: str, actor: str) -> bool:
    """The host removes someone: their channel closes and their browser can't come back with the link."""
    with _lock:
        person = session.people.get(pid)
        if person is None or person.host:
            return False
        person.removed = True
        session.banned.add(person.secret_hash)
        session.people.pop(pid, None)
    _send(session, {"type": "removed"}, only=pid)
    _halt_stream(session, pid)
    audit("watch.remove", actor=actor, session=session.id, person=pid)
    _send_people(session)
    return True


# --- playing in step --------------------------------------------------------------------------


def expected(state: dict[str, Any], now: float) -> float:
    """Where the film is at server time `now` by the state."""
    pos = float(state.get("position") or 0)
    if state.get("playing"):
        pos += max(0.0, now - float(state.get("at") or now)) * float(state.get("rate") or 1)
    return pos


def control(session: Session, who: Person, action: str, position: float | None, now: float | None = None) -> dict:
    """play, pause or seek by the host; tick is the host's player saying where it really is, every few
    seconds while it plays. Guests watch only: anything from a guest is refused."""
    if action not in ACTIONS:
        raise Refused("bad_action", "Unknown action.", 400)
    if not who.host:
        raise Refused("not_allowed", "Only the host pauses and seeks.")
    now = time.time() if now is None else now
    limit = session.duration or 7 * 24 * 3600.0
    with _lock:
        st = session.state
        pos = expected(st, now) if position is None else max(0.0, min(float(position), limit))
        playing = {"play": True, "pause": False}.get(action, bool(st.get("playing")))
        session.seq += 1
        session.state = {"playing": playing, "position": pos, "rate": 1.0, "at": now, "by": who.name, "who": who.id}
        state = dict(session.state, seq=session.seq, action=action)
    _send(session, {"type": "state", "state": state})
    return state


def chat(session: Session, who: Person, text: str) -> dict[str, Any]:
    text = clean_text(text, CHAT_MAX)
    if not text:
        raise Refused("empty", "Type a message first.", 400)
    with _lock:
        session.seq += 1
        msg = {"id": session.seq, "at": time.time(), "who": who.id, "name": who.name, "host": who.host, "text": text}
        session.chat.append(msg)
    _send(session, {"type": "chat", "message": msg})
    return msg


# --- what each side sees ----------------------------------------------------------------------


def people_of(session: Session) -> list[Person]:
    with _lock:
        return list(session.people.values())


def people(session: Session, now: float | None = None) -> list[dict[str, Any]]:
    now = time.time() if now is None else now
    listed = people_of(session)
    return [
        {
            "id": p.id,
            "name": p.name,
            "host": p.host,
            "outside": p.outside,
            "online": bool(p.streams) or now - p.seen < ONLINE_SECS,
            "joined": p.joined,
        }
        for p in sorted(listed, key=lambda p: (not p.host, p.joined))
        if not p.removed
    ]


def view(session: Session, me: Person) -> dict[str, Any]:
    """The session as a person in it sees it (guests: no link, no addresses, no host's account)."""
    with _lock:
        state = dict(session.state, seq=session.seq)
        chat_log = list(session.chat)[-50:]
    return {
        "id": session.id,
        "film": session.name,
        "duration": session.duration,
        "subs": [{"n": s["n"], "label": s["label"], "language": s.get("language", "")} for s in session.subs],
        "people": people(session),
        "chat": chat_log,
        "state": state,
        "can_control": me.host,
        "expires_at": session.expires,
        "me": me.id,
        "now": time.time(),
    }


def host_view(session: Session, outside_url: str = "") -> dict[str, Any]:
    out = view(session, session.people["host"])
    out.update(
        {
            "path": session.path,
            "token": session.token,
            "link": f"{PATH}/#{session.token}",
            "outside": session.outside,
            "outside_url": outside_url if session.outside else "",
        }
    )
    return out


# --- the channel ------------------------------------------------------------------------------


def listen(session: Session, person: Person) -> asyncio.Queue:
    """A queue for one event channel (SSE) of this person; stop_listening() when it closes."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
    with _lock:
        session.listeners.append((queue, asyncio.get_running_loop(), person.id))
        person.streams += 1
    _send_people(session)
    return queue


def stop_listening(session: Session, person: Person, queue: asyncio.Queue) -> None:
    with _lock:
        session.listeners = [entry for entry in session.listeners if entry[0] is not queue]
        person.streams = max(0, person.streams - 1)
        person.seen = time.time()
    _send_people(session)


def _put(queue: asyncio.Queue, msg: dict[str, Any]) -> None:
    try:
        queue.put_nowait(msg)
    except asyncio.QueueFull:
        logger.info("[WatchTogether] a slow channel missed a message")


def _send(session: Session, msg: dict[str, Any], only: str = "") -> None:
    msg = {**msg, "now": time.time()}
    with _lock:
        targets = [(q, loop) for q, loop, pid in session.listeners if not only or pid == only]
    for queue, loop in targets:
        try:
            loop.call_soon_threadsafe(_put, queue, msg)
        except RuntimeError:
            logger.debug("[WatchTogether] a channel's loop is closed")


def _send_people(session: Session) -> None:
    _send(session, {"type": "people", "people": people(session)})


# --- people outside: /watch on the share links' port through Funnel ---------------------------

NOT_CONNECTED = "Tailscale isn't connected on this NAS."
NOT_OFF = "Tailscale did not confirm that the watch together page is off the internet."


def _state_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "watch_together.json")


def _record(published: bool) -> None:
    from backend.fsutil import atomic_write_json

    atomic_write_json(_state_file(), {"published": bool(published)})


def recorded_published() -> bool:
    from backend.fsutil import read_json

    data = read_json(_state_file(), {})
    return isinstance(data, dict) and bool(data.get("published"))


def _served(handlers: dict[str, Any]) -> bool:
    return any(p.rstrip("/") == PATH for p in handlers)


def outside_base(dns: str = "") -> str:
    from backend.services import public_links

    dns = dns or public_links.dns_name()
    return f"https://{dns}:{tailnet_ports.SHARE_LINKS}" if dns else ""


def publish(web_port: int) -> dict[str, Any]:
    """Puts /watch on the internet through Funnel. {ok, error, code, approval_url, funnel}: until the
    tailnet's owner allowed Funnel and HTTPS certificates nothing is published and `funnel` says which
    step. `code` names a refusal for the panel's own words; `error` keeps Tailscale's (English) ones."""
    from backend.services import public_links

    dns = public_links.dns_name()
    if not dns:
        return {"ok": False, "error": NOT_CONNECTED, "code": "not_connected"}
    ready = public_links.funnel_readiness()
    if not ready["ready"]:
        return {"ok": False, "error": "", "code": "funnel", "funnel": ready}
    handlers, _public, _read = public_links.port_state(dns)
    if public_links.others_on_port(handlers):
        return {"ok": False, "error": public_links.OTHERS_ON_PORT, "code": "others_on_port"}
    target = f"http://127.0.0.1:{int(web_port)}{PATH}"
    code, out = public_links.tailscale(
        ["funnel", "--bg", "--yes", f"--https={tailnet_ports.SHARE_LINKS}", f"--set-path={PATH}", target]
    )
    approval = public_links.APPROVAL.search(out or "") if out else None
    if code != 0 and not approval:
        said = (out or "Tailscale did not publish the page.").strip()[:300]
        return {"ok": False, "error": said, "code": "tailscale_failed"}
    _record(True)
    logger.info("[WatchTogether] guests' page published at %s%s/", outside_base(dns), PATH)
    return {"ok": True, "error": "", "approval_url": approval.group(0) if approval else "", "base": outside_base(dns)}


def unpublish() -> dict[str, Any]:
    """Takes /watch off the internet; "off" only once Tailscale shows it."""
    from backend.services import public_links

    dns = public_links.dns_name()
    if not dns:
        _record(False)
        return {"ok": True, "error": ""}
    public_links.tailscale(["funnel", f"--https={tailnet_ports.SHARE_LINKS}", f"--set-path={PATH}", "off"])
    handlers, public, read = public_links.port_state(dns)
    if not read or (public and _served(handlers)):
        logger.warning("[WatchTogether] taking the page off the internet was not confirmed by Tailscale")
        return {"ok": False, "error": NOT_OFF, "code": "not_off"}
    _record(False)
    return {"ok": True, "error": ""}


def set_outside(session: Session, on: bool, web_port: int, actor: str) -> dict[str, Any]:
    """Lets people outside join this session (publishing /watch first), or stops it."""
    if on:
        res = publish(web_port)
        if not res.get("ok"):
            return res
        session.outside = True
    else:
        session.outside = False
        res = {"ok": True, "error": ""}
        for p in [p for p in people_of(session) if p.outside]:
            _send(session, {"type": "ended", "why": "outside_off"}, only=p.id)
        if not outside_on():
            res = unpublish()
    audit("watch.outside", actor=actor, session=session.id, on=session.outside)
    _send(session, {"type": "settings", "outside": session.outside})
    return res


def withdraw_if_unused() -> None:
    if outside_on() or not recorded_published():
        return
    try:
        res = unpublish()
    except (OSError, RuntimeError, ValueError):
        logger.warning("[WatchTogether] could not take the page off the internet", exc_info=True)
        return
    if res.get("ok"):
        audit("watch.outside", session="", on=False, why="unused")
