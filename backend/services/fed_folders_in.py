"""Friends' Kiboto F6 (ADR 0028): shared folders from friends' boxes. The receiving side.

A friend's box that shares a folder with this one lists it over the sealed link (`fold.list`). Each such
folder becomes one of this box's cloud folders (ADR 0021): an rclone WebDAV remote that reaches the
friend's box only through this box's relay (fed_folders_relay: a unix socket only Kiboto opens), with an
access record that names nobody until an administrator picks its people and groups. It is mounted when
someone opens it and let go when idle, and its listings are guarded against hangs like every cloud
folder's. Each person gets the lower of both boxes' levels (remote_meta.friend_level): what the friend's
box gives (read, or read and change), and what this box's administrator gives; kids read at most, guests
only when named. A folder the friend's box gives to read only is mounted read only.

The list is read every 15 minutes, and within a minute after the friend's box says it changed
(`fold.nudge`). A folder no longer shared goes (unmounted, its remote and record removed); when the
friend's box does not answer, its folders stay and are marked away. Unpairing or blocking removes them
at once (fed_pairing.ON_UNPAIR).

Records: data/federation/folders_in.json (this machine's alone). The relay's password for each folder is
kept only as a hash here; rclone's settings hold it obscured, as for every remote."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import fed_folders, fed_folders_pipe, fed_pairing, peer_link
from backend.services.peer_link import LinkError

FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "folders_in.json")
LOOK_SECS = 900
MAX_IN = 40  # folders one friend's box may give this box
RELAY = "relay"  # the relay's socket in fed_folders_pipe.run_dir()
HOST = "kiboto-friend"  # the name rclone's settings give the relay (it is reached by its socket only)
_ID = re.compile(r"^[a-f0-9]{16}$")
_NAME_OUT = re.compile(r"[^A-Za-z0-9._-]+")
_TEXT = re.compile(r"[\x00-\x1f\x7f]")

_pulled: dict[str, float] = {}  # friend's box -> when its folders were last read
_wanted: set[str] = set()  # friend's boxes that said something changed
_halted: set[str] = set()  # syncs of friends' folders (F7) the relay refuses from now on
# F7: told when a friend's box stops sharing a folder ("gone") or changes how ("level"), with the folder;
# fed_folders_sync stops a sync kept in step with it at once (a callback, so this module imports neither)
CHANGED: list[Any] = []


def halt(sync_id: str) -> None:
    """The relay refuses that sync's requests from now on (stopped, or its job cancelled)."""
    _halted.add(sync_id)


def resume(sync_id: str) -> None:
    _halted.discard(sync_id)


def halted(sync_id: str) -> bool:
    return sync_id in _halted


def _tell(events: list[tuple[dict[str, Any], str]]) -> None:
    for folder, what in events:
        for hook in list(CHANGED):
            try:
                hook(folder, what)
            except (OSError, RuntimeError, ValueError, KeyError) as e:
                logger.warning("[Federation] A friend's folder change was not passed on: %s", e)


def _read() -> list[dict[str, Any]]:
    data = read_json(FILE, {})
    found = data.get("folders") if isinstance(data, dict) else None
    return (
        [f for f in found if isinstance(f, dict) and _ID.match(str(f.get("id") or ""))]
        if isinstance(found, list)
        else []
    )


def _write(folders: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(FILE), mode=0o700, exist_ok=True)
    atomic_write_json(FILE, {"folders": folders})


def folders() -> list[dict[str, Any]]:
    return _read()


def by_share(sid: str) -> dict[str, Any] | None:
    return next((f for f in _read() if f.get("id") == sid), None)


def password_ok(folder: dict[str, Any], password: str) -> bool:
    want = str(folder.get("pass") or "")
    got = hashlib.sha256(str(password or "").encode()).hexdigest()
    return bool(want) and hmac.compare_digest(want, got)


def want(peer: str) -> None:
    """fold.nudge: that friend's box says what it shares with this one changed."""
    _wanted.add(peer)


def _text(value: Any, size: int) -> str:
    return " ".join(_TEXT.sub("", str(value or "")).split())[:size]


def _listed(said: Any) -> list[dict[str, Any]]:
    """What a friend's box listed, checked: ids, names and levels."""
    items = said.get("shares") if isinstance(said, dict) else None
    out, seen = [], set()
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not _ID.match(str(item.get("id") or "")) or item["id"] in seen:
            continue
        name = _text(item.get("name"), 96)
        if not name or item.get("level") not in fed_folders.LEVELS:
            continue
        seen.add(item["id"])
        out.append({"id": item["id"], "name": name, "level": item["level"]})
    return out[:MAX_IN]


# --- the remote of one friend's folder --------------------------------------------------------------------
def _engine() -> Any:
    from backend.services import rclone_engine

    return rclone_engine.get_rclone_engine()


def _free_name(name: str, box: str) -> str:
    """A name for the remote (its folder under /mnt/remotes): the folder's and the box's words, unique."""
    import backend.config as config
    from backend.services import remote_guard, remote_meta

    base = _NAME_OUT.sub("_", f"{name}-{box}").strip("._-")[:48] or "friend"
    taken = set(remote_guard.conf_sections(config.RCLONE_CONFIG_FILE)) | {remote_meta.PEOPLE}
    taken |= set(remote_meta.load()["servers"])
    found, n = base, 2
    while found.lower() in {t.lower() for t in taken}:
        found, n = f"{base}-{n}", n + 1
    return found


def _meta(remote: str, fn: Any) -> None:
    from backend.services import remote_meta, share_access

    def apply(data: dict[str, Any]) -> None:
        entry = dict(data["remotes"].get(remote) or {})
        fn(entry)
        data["remotes"][remote] = entry

    remote_meta.change(apply)
    share_access.invalidate()


def _friend_meta(folder: dict[str, Any]) -> dict[str, Any]:
    keep = ("peer", "name", "box", "level")
    return {**{k: folder.get(k) for k in keep}, "share": folder["id"]}


def _make(folder: dict[str, Any]) -> dict[str, Any]:
    """The rclone remote and access record of a folder new here (nobody may open it yet)."""
    remote = _free_name(folder["name"], folder["box"])
    password = secrets.token_urlsafe(24)
    params = {
        "url": f"http://{HOST}/{folder['id']}/",
        "vendor": "other",
        "user": "kiboto",
        "pass": password,
        "unix_socket": fed_folders_pipe.socket_path(RELAY),
    }
    _engine().create_remote(remote, "webdav", params, new_only=True)

    def fill(entry: dict[str, Any]) -> None:
        entry.update(access={"users": {}, "groups": {}, "default": "none"}, auto_mount=False)
        entry.update(read_only=folder["level"] != "write", friend=_friend_meta(folder))

    _meta(remote, fill)
    return {**folder, "remote": remote, "pass": hashlib.sha256(password.encode()).hexdigest()}


def _still_there(folder: dict[str, Any]) -> bool:
    from backend.services import remote_meta

    return remote_meta.friend_of(remote_meta.record(str(folder.get("remote") or ""))) is not None


def _remove(folder: dict[str, Any]) -> None:
    """Unmounted, its remote and access record removed (a mount kept busy is let go lazily by rclone)."""
    from backend.services import fed_folders_who, remote_guard, remote_meta, share_access

    remote = str(folder.get("remote") or "")
    if not remote:
        return
    try:
        _engine().delete_remote(remote)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Federation] A friend's folder could not be removed at once: %s", e)
    remote_meta.forget_remote(remote)
    remote_guard.forget("", remote)
    fed_folders_who.forget(remote)
    share_access.invalidate()


def _update(folder: dict[str, Any]) -> None:
    def fill(entry: dict[str, Any]) -> None:
        entry["friend"] = _friend_meta(folder)
        entry["read_only"] = folder["level"] != "write"

    _meta(str(folder["remote"]), fill)


# --- reading what friends' boxes share -----------------------------------------------------------------------
def _away(peer: str) -> None:
    with locked_json(FILE):
        found = _read()
        for f in found:
            if f.get("peer") == peer and not f.get("away_since"):
                f["away_since"] = time.time()
        _write(found)


def apply(peer: str, box: str, listed: list[dict[str, Any]]) -> int:
    """Keeps this box's folders from that friend's box as it listed them; how many changed."""
    changed = 0
    events: list[tuple[dict[str, Any], str]] = []
    with locked_json(FILE):
        have = _read()
        mine = {f["id"]: f for f in have if f.get("peer") == peer}
        others = [f for f in have if f.get("peer") != peer]
        keep: list[dict[str, Any]] = []
        for item in listed:
            if item["id"] in {f["id"] for f in others}:
                continue  # another box's share with the same id: never mixed up
            old = mine.pop(item["id"], None)
            if old is not None and not _still_there(old):
                old = None  # its cloud folder was deleted here: made again (nobody may open it until picked)
            fresh = {**(old or {}), "id": item["id"], "peer": peer, "name": item["name"], "level": item["level"]}
            fresh.update(box=box, away_since=None, seen_at=time.time())
            if old is None:
                try:
                    fresh = _make({**fresh, "at": time.time()})
                except (OSError, RuntimeError, ValueError, FileExistsError) as e:
                    logger.warning("[Federation] A friend's folder could not be added: %s", e)
                    continue
                changed += 1
            elif any(old.get(k) != fresh.get(k) for k in ("name", "level", "box")):
                _update(fresh)
                changed += 1
                if old.get("level") != fresh.get("level"):
                    events.append((fresh, "level"))
            keep.append(fresh)
        for gone in mine.values():
            _remove(gone)
            changed += 1
            events.append((gone, "gone"))
        _write(others + keep)
    _tell(events)
    return changed


def pull(peer: str) -> int:
    """Reads what that friend's box shares with this one now. A box that no longer allows it: its folders
    go. One that does not answer: they stay, marked away."""
    _pulled[peer] = time.time()
    _wanted.discard(peer)
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        return 0
    try:
        listed = _listed(peer_link.call(peer, "fold.list", {}))
    except LinkError as e:
        if e.key != "refused":
            _away(peer)
            return 0
        listed = []  # that box no longer allows this one to see what it shares
    return apply(peer, str(rec.get("name") or ""), listed)


def pull_due(now: float | None = None) -> int:
    if not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    done = 0
    for link in peer_link.status()["links"]:
        peer = link["id"]
        if link.get("origin") == "friend" and (peer in _wanted or now - _pulled.get(peer, 0.0) >= LOOK_SECS):
            done += pull(peer)
    return done


def tick(now: float | None = None) -> None:
    """Once a minute while Friends' Kiboto is on (scheduler): friends' boxes are told what changed in what
    this box shares, then what they share is read when they said it changed, or every 15 minutes."""
    if not peer_link.friends_enabled():
        return
    fed_folders.tell_due()
    pull_due(now)


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: its folders here go at once."""
    with locked_json(FILE):
        have = _read()
        gone = [f for f in have if f.get("peer") == peer]
        if gone:
            _write([f for f in have if f.get("peer") != peer])
    for f in gone:
        _remove(f)
    _pulled.pop(peer, None)
    _wanted.discard(peer)


def _op_nudge(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    want(peer)
    return {"ok": True}


fed_pairing.ON_UNPAIR.append(forget)
peer_link.OPS["fold.nudge"] = (_op_nudge, "known")


# --- what the card shows ------------------------------------------------------------------------------------------
def shown() -> list[dict[str, Any]]:
    """Each friend's folder here and how many were picked to open it (never who, nor what is in it)."""
    from backend.services import remote_meta

    data = remote_meta.load()
    out = []
    for f in _read():
        entry = data["remotes"].get(str(f.get("remote") or "")) or {}
        access = remote_meta.clean_access(entry.get("access"))
        named = [v for v in (*access["users"].values(), *access["groups"].values()) if v != "none"]
        out.append(
            {
                "id": f["id"],
                "peer": f.get("peer"),
                "name": f.get("name"),
                "box": f.get("box"),
                "level": f.get("level"),
                "remote": f.get("remote"),
                "away_since": f.get("away_since"),
                "people": len(named),  # how many people and groups were picked (who: the access dialog)
                "everyone": access["default"] != "none",
            }
        )
    return out
