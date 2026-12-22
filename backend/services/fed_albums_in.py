"""Friends' Kiboto F9 (ADR 0028): the albums friends' boxes share with this one.

This box keeps, per album a friend's box shares with it: its name, the sharing box's level (*view* or
*view and add*), the room left for added photos and an opaque id per photo; and the photos' small
pictures (made again here from their pixels, no metadata), so browsing wakes neither the sharing box's
drives nor the link. A photo opened is a screen-size copy asked for over the link then, never kept;
originals never come. Everything the friend's box sends is checked before it is kept or shown.

Nobody here sees an album until an administrator picks its people (or everyone at home). Each person
gets the lower of both boxes' levels: *view and add* only when the sharing box gives it, this box's
administrator gives it and the person may write their own folders; kids only look; guests see it only
when named, to look. Administrators see every album's name and people (to pick them), and its photos
only when they are among its people.

A person who may add picks photos of this box (ones they may open, outside encrypted folders); a job
in Tasks sends each in pieces (fed_albums_add) and says which did not go and why. They may take
out only what this box added. Albums are read every 15 minutes, and within a minute after the sharing
box nudges. Unpairing or blocking drops them at once (fed_pairing.ON_UNPAIR); a box that no longer
shares, or no longer allows this one, has its albums dropped at the next look; one that does not
answer keeps them, marked away. Records: data/federation/albums_in.json and album_thumbs/, this
machine's alone."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import os
import re
import secrets
import shutil
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import fed_albums, fed_albums_add, fed_pairing, peer_link
from backend.services.fed_albums import Refused
from backend.services.peer_link import LinkError

IN_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "albums_in.json")
THUMBS_DIR = os.path.join(DATA_DIR, peer_link.FED_DIR, "album_thumbs")
MAX_IN = 20  # albums one friend's box may share with this box
MAX_ITEMS = fed_albums.MAX_SENT
LOOK_SECS = 900
THUMBS_PER_LOOK = 240  # small pictures asked for in one look at one friend's box
MAX_THUMB = 256 * 1024  # bytes of one small picture as sent
CACHE_CAP = 600 * 1024 * 1024  # all small pictures of friends' albums together
MAX_ADD = 50  # photos added in one go
COVERS = 3
WRITES = ("shares:user_write", "files:write", "storage:admin")
AWAY = "{box} can't be reached just now. Try again later."
_SHARE = re.compile(r"^[a-f0-9]{16}$")
_ITEM = re.compile(r"^[a-f0-9]{20}$")
_PERSON = re.compile(r"[\x00-\x1f\x7f]")

wanted: set[str] = set()  # friend's boxes that said an album changed: read at the next look
_pulled: dict[str, float] = {}  # friend's box -> when its albums were last read
_size: dict[str, Any] = {"at": 0.0, "bytes": 0}  # the small pictures' bytes, counted now and then


# --- the records -----------------------------------------------------------------------------------------
def _read() -> list[dict[str, Any]]:
    data = read_json(IN_FILE, {})
    albums = data.get("albums") if isinstance(data, dict) else None
    return [a for a in albums if isinstance(a, dict) and a.get("id")] if isinstance(albums, list) else []


def _write(albums: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(IN_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(IN_FILE, {"albums": albums})


def _thumb_dir(album_id: str) -> str:
    return os.path.join(THUMBS_DIR, album_id)


def _thumb_path(album_id: str, item: str) -> str:
    return os.path.join(_thumb_dir(album_id), f"{item}.webp")


def _forget_thumbs(album_id: str) -> None:
    if re.fullmatch(r"[a-f0-9]{16}", album_id or ""):
        shutil.rmtree(_thumb_dir(album_id), ignore_errors=True)


# --- what the friend's box sends, checked -----------------------------------------------------------------
def _words(value: Any, size: int) -> str:
    return " ".join(_PERSON.sub("", str(value or "")).split())[:size]


def clean_listed(said: Any) -> list[dict[str, Any]]:
    items = said.get("shares") if isinstance(said, dict) else None
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and _SHARE.match(str(item.get("id") or "")):
            level = item.get("level") if item.get("level") in fed_albums.LEVELS else "view"
            out.append({"id": item["id"], "name": _words(item.get("name"), 80) or "Album", "level": level})
    return out[:MAX_IN]


def _number(value: Any, top: int) -> int:
    return min(max(int(value), 0), top) if isinstance(value, int) and not isinstance(value, bool) else 0


def clean_snapshot(said: Any) -> dict[str, Any] | None:
    """An album as the friend's box sent it, checked: None when it can't be kept."""
    if not isinstance(said, dict) or not isinstance(said.get("items"), list):
        return None
    items, seen = [], set()
    for raw in said["items"][: MAX_ITEMS * 2]:
        key = str(raw.get("id") or "") if isinstance(raw, dict) else ""
        if _ITEM.match(key) and key not in seen:
            seen.add(key)
            mine = raw.get("mine") is True
            items.append({"id": key, "mine": mine, "by": _words(raw.get("by"), 64) if mine else ""})
    room = said.get("room")
    room = room if isinstance(room, dict) else {}
    big = 1 << 50
    kept = {k: _number(room.get(k), big) for k in ("photos", "bytes", "max_photos", "max_bytes")}
    level = said.get("level") if said.get("level") in fed_albums.LEVELS else "view"
    return {"items": items[-MAX_ITEMS:], "room": kept, "level": level, "digest": _words(said.get("digest"), 40)}


def _picture(data: bytes, edge: int) -> bytes | None:
    """The picture the friend's box sent, made again here from its pixels (so only a picture is ever
    kept or shown, and nothing else of the file); None when it is not one."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            if str(img.format or "") not in ("WEBP", "JPEG", "PNG") or max(img.size) > 4096:
                return None
        return fed_albums.clean_image(data, edge)
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


# --- reading what friends' boxes share ---------------------------------------------------------------------
def _apply(peer: str, box: str, listed: list[dict[str, Any]], got: dict[str, Any]) -> list[str]:
    """The records after one look at that box; the ids of the albums dropped."""
    now = time.time()
    with locked_json(IN_FILE):
        albums = _read()
        mine = {a.get("share"): a for a in albums if a.get("peer") == peer}
        others = [a for a in albums if a.get("peer") != peer]
        kept = []
        for item in listed:
            alb = mine.pop(item["id"], None)
            if alb is None:  # nobody here sees it until an administrator picks its people
                alb = {"id": secrets.token_hex(8), "peer": peer, "share": item["id"], "members": [], "everyone": False}
                alb.update(ours="view", items=[], digest="", room={})
            alb.update(name=item["name"], box=box, theirs=item["level"], away_since=None, synced_at=now)
            snap = got.get(item["id"])
            if snap is not None:
                alb.update(items=snap["items"], room=snap["room"], digest=snap["digest"], theirs=snap["level"])
            kept.append(alb)
        _write(others + kept)
    return [str(a.get("id")) for a in mine.values()]


def _mark_away(peer: str) -> None:
    with locked_json(IN_FILE):
        albums = _read()
        if any(a.get("peer") == peer for a in albums):
            for a in albums:
                if a.get("peer") == peer:
                    a["away_since"] = a.get("away_since") or time.time()
            _write(albums)


def pull(peer: str) -> int:
    """Reads what that friend's box shares with this one: the albums kept, then their small pictures.
    How many albums changed. A box that no longer allows it: its albums go. One that does not answer:
    they stay, marked away."""
    _pulled[peer] = time.time()
    wanted.discard(peer)
    rec = peer_link.link(peer)
    if rec is None or rec.get("origin") != "friend":
        return 0
    have = {a.get("share"): str(a.get("digest") or "") for a in _read() if a.get("peer") == peer}
    got: dict[str, Any] = {}
    try:
        listed = clean_listed(peer_link.call(peer, "alb.list", {}))
        for item in list(listed):
            said = peer_link.call(peer, "alb.pull", {"share": item["id"], "have": have.get(item["id"], "")})
            if isinstance(said, dict) and said.get("gone"):
                listed.remove(item)
            elif not (isinstance(said, dict) and said.get("same")):
                snap = clean_snapshot(said)
                if snap is not None:
                    got[item["id"]] = snap
    except LinkError as e:
        if e.key != "refused":
            _mark_away(peer)
            return 0
        listed, got = [], {}  # that box no longer allows this one to see what it shares
    for gone in _apply(peer, fed_albums.box_name(peer), listed, got):
        _forget_thumbs(gone)
    _fill_thumbs(peer)
    return len(got) + sum(1 for s in have if s not in {i["id"] for i in listed})


def _cache_bytes(now: float) -> int:
    if now - _size["at"] > 300:
        total = 0
        for root, _dirs, files in os.walk(THUMBS_DIR):
            for f in files:
                with contextlib.suppress(OSError):
                    total += os.lstat(os.path.join(root, f)).st_size
        _size.update(at=now, bytes=total)
    return int(_size["bytes"])


def _keep_thumb(album_id: str, item: str, sent: Any) -> int:
    if not isinstance(sent, str) or len(sent) > MAX_THUMB * 4 // 3 + 4:
        return 0
    try:
        data = base64.b64decode(sent, validate=True)
    except ValueError:
        return 0
    pic = _picture(data, fed_albums.THUMB)
    if pic is None:
        return 0
    os.makedirs(_thumb_dir(album_id), mode=0o700, exist_ok=True)
    tmp = _thumb_path(album_id, item) + ".tmp"
    with open(tmp, "wb") as f:
        f.write(pic)
    os.replace(tmp, _thumb_path(album_id, item))
    return len(pic)


def _fill_thumbs(peer: str) -> int:
    """Asks that box for the small pictures this box does not have yet (THUMBS_PER_LOOK at most), and
    drops those of photos no longer shared."""
    asked = 0
    for alb in [a for a in _read() if a.get("peer") == peer]:
        ids = {str(i.get("id")) for i in alb.get("items") or []}
        with contextlib.suppress(OSError):
            for name in os.listdir(_thumb_dir(alb["id"])):
                if name.removesuffix(".webp") not in ids:
                    os.unlink(os.path.join(_thumb_dir(alb["id"]), name))
        missing = [i for i in ids if not os.path.exists(_thumb_path(alb["id"], i))]
        while missing and asked < THUMBS_PER_LOOK and _cache_bytes(time.time()) < CACHE_CAP:
            batch, missing = missing[: fed_albums.THUMBS_AT_ONCE], missing[fed_albums.THUMBS_AT_ONCE :]
            asked += len(batch)
            try:
                said = peer_link.call(peer, "alb.thumbs", {"share": alb["share"], "ids": batch})
            except LinkError as e:
                logger.info("[Federation] small pictures of a friend's album were not read: %s", e.key)
                return asked
            thumbs = said.get("thumbs") if isinstance(said, dict) else None
            for key in batch:
                _size["bytes"] += _keep_thumb(alb["id"], key, (thumbs or {}).get(key))
    return asked


def pull_due(now: float | None = None) -> int:
    """Reads the albums of each friend's box that said something changed, or every 15 minutes."""
    if not peer_link.friends_enabled():
        return 0
    now = time.time() if now is None else now
    done = 0
    for peer in fed_albums.friend_links():
        if peer in wanted or now - _pulled.get(peer, 0.0) >= LOOK_SECS:
            done += pull(peer)
    return done


def tick(now: float | None = None) -> None:
    """Once a minute while Friends' Kiboto is on (scheduler): tells friends' boxes what changed here,
    drops photos whose pieces stopped coming, then reads the albums of those that said something changed."""
    if not peer_link.friends_enabled():
        return
    fed_albums.nudge_due()
    fed_albums_add.tidy(now)
    pull_due(now)


def _op_nudge(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    """That box says an album it shares with this one changed: read it at the next look."""
    wanted.add(peer)
    return {"ok": True}


peer_link.OPS["alb.nudge"] = (_op_nudge, "known")


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: its albums and their small pictures go here at once."""
    with locked_json(IN_FILE):
        albums = _read()
        gone = [a for a in albums if a.get("peer") == peer]
        if gone:
            _write([a for a in albums if a.get("peer") != peer])
    for a in gone:
        _forget_thumbs(str(a.get("id")))
    _pulled.pop(peer, None)
    wanted.discard(peer)


fed_pairing.ON_UNPAIR.append(forget)


# --- who sees them here -------------------------------------------------------------------------------------
def _me(principal: Any) -> str:
    return str(getattr(principal, "username", "") or "").lower()


def _admin(principal: Any) -> bool:
    has = getattr(principal, "has_scope", None)
    return bool(callable(has) and has("system:config"))


def sees(alb: dict[str, Any], principal: Any) -> bool:
    """Guests only when named; everyone else when named or when everyone at home sees it."""
    me = _me(principal)
    if not me:
        return False
    if getattr(principal, "role_id", "") == "guest":
        return me in (alb.get("members") or [])
    return bool(alb.get("everyone")) or me in (alb.get("members") or [])


def level_for(alb: dict[str, Any], principal: Any) -> str:
    """The lower of both boxes' levels for this person: "add", "view" or "" (does not see it)."""
    if not sees(alb, principal):
        return ""
    has = getattr(principal, "has_scope", None)
    writes = callable(has) and any(has(s) for s in WRITES)
    both = alb.get("theirs") == "add" and alb.get("ours") == "add"
    return "add" if both and writes and getattr(principal, "role_id", "") not in ("kid", "guest") else "view"


def _row(alb: dict[str, Any], principal: Any) -> dict[str, Any]:
    level = level_for(alb, principal)
    items = alb.get("items") or []
    out = {k: alb.get(k) for k in ("id", "name", "box", "theirs", "ours", "everyone", "away_since", "synced_at")}
    out.update(level=level, sees=bool(level), count=len(items), can_manage=_admin(principal))
    out["covers"] = [i["id"] for i in reversed(items) if os.path.exists(_thumb_path(alb["id"], i["id"]))][:COVERS]
    if not level:
        out["covers"] = []
    if _admin(principal):
        out["members"] = list(alb.get("members") or [])
    room = alb.get("room") or {}
    out["room"] = {k: room.get(k, 0) for k in ("photos", "bytes", "max_photos", "max_bytes")}
    return out


def albums_for(principal: Any) -> list[dict[str, Any]]:
    """The friends' albums this person sees; administrators every one (names and people, not photos)."""
    if not peer_link.friends_enabled():
        return []
    return [_row(a, principal) for a in _read() if sees(a, principal) or _admin(principal)]


def _get(album_id: str, principal: Any, photos: bool = True) -> dict[str, Any]:
    alb = next((a for a in _read() if a.get("id") == album_id), None)
    if (
        alb is None
        or not peer_link.friends_enabled()
        or not (sees(alb, principal) or (_admin(principal) and not photos))
    ):
        raise Refused(404, "album_not_found", "This album is not there, or you are not invited.")
    return alb


def album_for(album_id: str, principal: Any) -> dict[str, Any]:
    """One friend's album: its photos (ids, whether this box added each, who here) for its people;
    an administrator who is not among them gets its name and people only."""
    alb = _get(album_id, principal, photos=False)
    out = _row(alb, principal)
    out["items"] = []
    if out["sees"]:
        out["items"] = [
            {**i, "thumb": os.path.exists(_thumb_path(alb["id"], i["id"]))} for i in reversed(alb.get("items") or [])
        ]
    return out


def thumb(album_id: str, item: str, principal: Any) -> bytes | None:
    alb = _get(album_id, principal)
    if not _ITEM.match(item or "") or not any(i.get("id") == item for i in alb.get("items") or []):
        return None
    try:
        with open(_thumb_path(alb["id"], item), "rb") as f:
            return f.read(MAX_THUMB)
    except OSError:
        return None


def _away(alb: dict[str, Any], e: LinkError) -> Refused:
    if e.key == "refused":
        return Refused(
            403, "fedalb_not_allowed", f"{alb.get('box') or "The friend's box"} no longer shares this album."
        )
    return Refused(503, "fedalb_away", AWAY.format(box=alb.get("box") or "The friend's box"))


def photo(album_id: str, item: str, principal: Any) -> bytes:
    """A screen-size copy, asked for over the link now (never kept here)."""
    alb = _get(album_id, principal)
    if not _ITEM.match(item or "") or not any(i.get("id") == item for i in alb.get("items") or []):
        raise Refused(404, "fedalb_gone", "This photo is no longer in the album.")
    try:
        said = peer_link.call(str(alb["peer"]), "alb.photo", {"share": alb["share"], "id": item})
    except LinkError as e:
        raise _away(alb, e) from None
    sent = said.get("data") if isinstance(said, dict) else None
    data = b""
    if isinstance(sent, str) and len(sent) <= fed_albums.MAX_COPY * 4 // 3 + 4:
        with contextlib.suppress(ValueError):
            data = base64.b64decode(sent, validate=True)
    pic = _check_copy(data)
    if pic is None:
        raise Refused(404, "fedalb_gone", "This photo can't be shown.")
    return pic


def _check_copy(data: bytes) -> bytes | None:
    """The copy as sent when it is a WebP picture of at most SCREEN pixels; None otherwise."""
    from PIL import Image

    if not data:
        return None
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format != "WEBP" or max(img.size) > fed_albums.SCREEN:
                return None
            img.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None
    return data


def set_people(album_id: str, members: list[str] | None, everyone: bool | None, ours: str | None) -> dict[str, Any]:
    """Who here sees a friend's album and whether they may add (administrators)."""
    from backend.users_db import list_users

    known = {str(u["username"]).lower() for u in list_users() if u.get("status", "active") == "active"}
    with locked_json(IN_FILE):
        albums = _read()
        alb = next((a for a in albums if a.get("id") == album_id), None)
        if alb is None:
            raise Refused(404, "album_not_found", "This album is not there, or you are not invited.")
        if members is not None:
            alb["members"] = [m for m in dict.fromkeys(str(x).lower() for x in members) if m in known]
        if everyone is not None:
            alb["everyone"] = bool(everyone)
        if ours is not None:
            if ours not in fed_albums.LEVELS:
                raise Refused(422, "fedalb_bad", "To view, or to view and add.")
            alb["ours"] = ours
        _write(albums)
    return {k: alb.get(k) for k in ("id", "name", "members", "everyone", "ours", "theirs")}


# --- adding and taking out -------------------------------------------------------------------------------------
def _adder(album_id: str, principal: Any) -> dict[str, Any]:
    alb = _get(album_id, principal)
    if level_for(alb, principal) != "add":
        raise Refused(403, "fedalb_view_only", f"{alb.get('box') or "The friend's box"} shares this album to look at.")
    return alb


def checked_paths(paths: list[Any], principal: Any) -> list[str]:
    """The photos of this box the person may send: ones they may open, outside an encrypted folder and
    another person's private folder; Refused when none is."""
    from fastapi import HTTPException

    from backend.fsutil import resolve_within
    from backend.services import photo_formats, photo_screen
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access

    out = []
    for raw in list(dict.fromkeys(str(p) for p in paths))[:MAX_ADD]:
        if not raw.startswith("/") or "\x00" in raw or os.path.normpath(raw) != raw or not photo_formats.is_image(raw):
            continue
        real = resolve_within(raw, ALLOWED_BROWSE_ROOTS)
        if real is None or photo_screen.encrypted(real) or fed_albums.others_private(raw, principal):
            continue
        try:
            check_user_path_access(raw, principal)
            check_user_path_access(real, principal)
        except HTTPException:
            continue
        out.append(raw)
    if not out:
        raise Refused(422, "fedalb_none", "None of these are photos you may send.")
    return out


SENT_WORDS = {
    "full": "There is no more room for added photos.",
    "too_big": "This photo is larger than a friend's box takes.",
    "not_photo": "This file is not a photo Kiboto takes.",
    "held": "The other box holds changes back for now.",
    "read_only": "The album is shared to look at only.",
    "gone": "The album is no longer shared.",
    "busy": "The other box is taking other photos. Try again later.",
    "folder": "The folder for added photos is not there on the other box.",
    "fedalb_folder": "The folder for added photos is not there on the other box.",
}


def _send_one(alb: dict[str, Any], path: str, person: str, stop: threading.Event) -> str:
    """Sends one photo in pieces; "" when it went, else why not (words)."""
    peer, share_id = str(alb["peer"]), str(alb["share"])
    from backend.fsutil import resolve_within
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    real = resolve_within(path, ALLOWED_BROWSE_ROOTS)
    try:
        fd = os.open(real or "", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return "This photo can't be read."
    with os.fdopen(fd, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size > fed_albums_add.MAX_BYTES:
            return SENT_WORDS["too_big"]
        start = peer_link.call(peer, "alb.put_start", {"share": share_id, "name": os.path.basename(path), "size": size})
        if not isinstance(start, dict) or not start.get("upload"):
            why = str((start or {}).get("refused") or "") if isinstance(start, dict) else ""
            return SENT_WORDS.get(why, "The other box did not take this photo.")
        token, at, digest = start["upload"], 0, hashlib.sha256()
        while at < size:
            if stop.is_set():
                return "Stopped."
            piece = f.read(fed_albums_add.PIECE)
            if not piece:
                return "This photo changed while it was sent."
            digest.update(piece)
            said = peer_link.call(
                peer, "alb.put_part", {"upload": token, "at": at, "data": base64.b64encode(piece).decode()}
            )
            if not (isinstance(said, dict) and said.get("ok")):
                return "The other box did not take this photo."
            at += len(piece)
    said = peer_link.call(peer, "alb.put_end", {"upload": token, "sha256": digest.hexdigest(), "person": person})
    if isinstance(said, dict) and said.get("ok"):
        return ""
    return SENT_WORDS.get(str((said or {}).get("refused") or ""), "The other box did not take this photo.")


def _run_add(job_id: str, alb: dict[str, Any], paths: list[str], person: str, stop: threading.Event) -> None:
    from backend.services.jobs import job_manager

    skipped: list[dict[str, str]] = []
    sent = 0
    for n, path in enumerate(paths):
        if stop.is_set():
            break
        try:
            why = _send_one(alb, path, person, stop)
        except LinkError as e:
            why = AWAY.format(box=alb.get("box") or "The friend's box") if e.key != "refused" else SENT_WORDS["gone"]
        except OSError:
            why = "This photo can't be read."
        if why:
            skipped.append({"path": path, "error": why})
        else:
            sent += 1
        job_manager.update(job_id, percent=round(100.0 * (n + 1) / len(paths), 1), detail=f"{sent} / {len(paths)}")
    with contextlib.suppress(LinkError, OSError, ValueError):
        pull(str(alb["peer"]))
    status = "cancelled" if stop.is_set() else ("done" if sent or not skipped else "error")
    error = skipped[0]["error"] if status == "error" else None
    job_manager.finish(job_id, status=status, error=error, skipped=skipped, skipped_n=len(skipped))


def start_add(album_id: str, paths: list[Any], principal: Any) -> str:
    """Starts sending photos to the friend's album as a job in Tasks; its id."""
    from backend.services.jobs import job_manager

    alb = _adder(album_id, principal)
    ok = checked_paths(paths, principal)
    stop = threading.Event()
    person = _words(getattr(principal, "username", ""), 64)
    job = job_manager.register(
        "friend_album_add",
        f"Adding photos to {alb.get('name')} on {alb.get('box')}",
        owner=_me(principal),
        cancel=stop.set,
        title_id="jobs.t.friend_album_add",
        title_params={"album": alb.get("name"), "box": alb.get("box")},
    )
    _spawn(_run_add, job.id, alb, ok, person, stop)
    return job.id


def _spawn(fn: Any, *args: Any) -> None:
    """Runs an add in its own thread (tests stub this: tests/conftest.py)."""
    threading.Thread(target=fn, args=args, name="friend-album-add", daemon=True).start()


def remove(album_id: str, items: list[Any], principal: Any) -> int:
    """Takes out photos this box added (to the sharing box's Recycle Bin); how many went."""
    alb = _adder(album_id, principal)
    mine = {i["id"] for i in alb.get("items") or [] if i.get("mine")}
    asked = [str(i) for i in items if str(i) in mine][: fed_albums_add.MAX_REMOVE]
    if not asked:
        return 0
    person = _words(getattr(principal, "username", ""), 64)
    try:
        said = peer_link.call(str(alb["peer"]), "alb.remove", {"share": alb["share"], "ids": asked, "person": person})
    except LinkError as e:
        raise _away(alb, e) from None
    if isinstance(said, dict) and said.get("refused") == "held":
        raise Refused(423, "fedalb_held", SENT_WORDS["held"])
    gone = said.get("removed") if isinstance(said, dict) else None
    gone = gone if isinstance(gone, list) else []
    with contextlib.suppress(LinkError, OSError, ValueError):
        pull(str(alb["peer"]))
    return len([g for g in gone if g in asked])
