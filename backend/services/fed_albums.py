"""Friends' Kiboto F9 (ADR 0028): albums shared with friends' boxes, to view or to view and add.

The sharing box ("here", when it shares) gives one Photos album (photo_albums) to a friend's box:

  - only the album's maker shares it (adults and administrators; kids and guests share nothing), only
    with a friend's box this box allows *Sharing* (its trust, set here; F2);
  - at *view* or *view and add*. With *view and add* the maker names the folder added photos go to
    (a shared folder they may change); each friend's box gets its own `From <box>'s box` folder in it,
    within a room per share (photos and bytes, ROOMS) that the maker picks.

What leaves this box, and only through the sealed link: screen-size copies (at most SCREEN pixels on
the longest side) and small pictures (THUMB pixels), both made again here without any metadata (no
EXIF, GPS, XMP, camera, faces or people's names), and an opaque id per photo. Never an original, a
path, a file name, a date, a place, who added a photo here, or any other folder of the album. The
photos shown are the ones a share link of the maker would show (photo_albums.link_paths: the photos
the maker added and may still open and change, never from another person's private folder), plus the
photos that friend's box added itself: Photos access on this box still follows file permissions.

Adds from the friend's box are fed_albums_add.py. Shares live in data/federation/albums.json (this
machine's alone, never in a settings backup). Unpairing or blocking ends them (fed_pairing.ON_UNPAIR);
stopping a share, or taking the trust back, refuses the next request."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import secrets
import stat
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import fed_pairing, peer_link, photo_albums
from backend.services.peer_link import LinkError

SHARES_FILE = os.path.join(DATA_DIR, peer_link.FED_DIR, "albums.json")
LEVELS = ("view", "add")
NEED = "sharing"  # the trust a friend's box needs here to see or add to what is shared with it
MAX_SHARES = 40  # albums this box shares, all friends together
MAX_SENT = 2000  # photos of one album a friend's box is told of (the newest added)
THUMB = 320  # the small pictures' longest side
SCREEN = 2048  # the screen-size copies' longest side
SMALLER = 1600  # ... and again when a copy would not fit in one answer
MAX_COPY = 2 * 1024 * 1024  # a copy's bytes in one answer (twice base64 in the sealed reply, under peer_link.MAX_REPLY)
THUMBS_AT_ONCE = 12
# what a friend's box may add to one share: (photos, bytes); "medium" unless the maker picks another
ROOMS = {
    "small": (100, 500 * 1024 * 1024),
    "medium": (500, 2 * 1024 * 1024 * 1024),
    "large": (2000, 10 * 1024 * 1024 * 1024),
}
ROOM = "medium"
FRIEND_MARK = "fed:"  # an album item a friend's box added: added_by "fed:<box id>"
_ID = re.compile(r"^[a-f0-9]{16}$")
_ITEM = re.compile(r"^[a-f0-9]{20}$")
_PERSON = re.compile(r"[\x00-\x1f\x7f]")

_told: dict[str, Any] = {"gen": None}  # the albums file's change stamp at the last look for nudges
_to_tell: set[str] = set()  # friend's boxes to tell at the next look (a share made, changed or stopped)


class Refused(Exception):
    """A share request this box does not take: the HTTP status, a code and a plain sentence."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


# --- the shares this box gives ------------------------------------------------------------------------
def _read() -> list[dict[str, Any]]:
    data = read_json(SHARES_FILE, {})
    shares = data.get("shares") if isinstance(data, dict) else None
    return [s for s in shares if isinstance(s, dict) and s.get("id")] if isinstance(shares, list) else []


def _write(shares: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(SHARES_FILE), mode=0o700, exist_ok=True)
    atomic_write_json(SHARES_FILE, {"shares": shares})


def friend_links() -> dict[str, dict[str, Any]]:
    """The friends' boxes paired here (F2), by id."""
    return {rec["id"]: rec for rec in peer_link.status()["links"] if rec.get("origin") == "friend"}


def sharing_allowed(peer: str) -> bool:
    rec = peer_link.link(peer)
    return bool(rec and rec.get("origin") == "friend" and peer_link.allowed(rec, NEED))


def box_name(peer: str) -> str:
    """That box's name as paired (control signs taken out), for words and the add folder."""
    name = _PERSON.sub("", str((peer_link.link(peer) or {}).get("name") or ""))
    return " ".join(name.replace("/", " ").replace("\\", " ").split())[:60] or "a friend's box"


def person_on(peer: str, person: Any) -> str:
    """ "Jo on Den's box": the friend's box's person as its box said (recorded, never trusted for access)."""
    name = _PERSON.sub("", str(person or ""))[:64].strip()
    return f"{name or 'someone'} on {box_name(peer)}"


def may_share(principal: Any) -> bool:
    """Adults and administrators who may write their own folders; kids and guests share nothing."""
    role = str(getattr(principal, "role_id", "") or "")
    has = getattr(principal, "has_scope", None)
    writes = callable(has) and any(has(s) for s in ("shares:user_write", "files:write", "storage:admin"))
    return role not in ("kid", "guest") and bool(writes)


def _album(album_id: str) -> dict[str, Any] | None:
    return photo_albums.album(str(album_id or ""))


def maker_of(share: dict[str, Any]) -> Any:
    """The album's maker as an account now: None when the album, its maker or their right to share is gone."""
    album = _album(str(share.get("album") or ""))
    if album is None or album.get("owner") != share.get("by"):
        return None
    maker = photo_albums.link_creator(str(share.get("by") or ""))
    return maker if maker is not None and may_share(maker) else None


def _mine_to_share(album_id: str, principal: Any) -> dict[str, Any]:
    album = _album(album_id)
    me = str(getattr(principal, "username", "") or "").lower()
    if album is None or not me or album.get("owner") != me:
        raise Refused(404, "album_not_yours", "Only the person who made the album can share it with a friend's box.")
    if not may_share(principal):
        raise Refused(403, "album_link_role", "Kids and guests can't share albums outside this Kiboto.")
    return album


def checked_folder(folder: Any, principal: Any) -> str:
    """The folder a maker picks for added photos: a shared folder they may change, as it is (no link on
    the way, no `..`), outside an encrypted folder and another person's private folder; Refused else."""
    from fastapi import HTTPException

    from backend import encrypted_places
    from backend.services import shared_folders
    from backend.services.path_access import check_user_path_access, refuse_system_folder

    path = str(folder or "")
    bad = Refused(422, "fedalb_folder", "Pick a folder in a shared folder that you may change.")
    if not path.startswith("/") or "\x00" in path or os.path.normpath(path) != path or ".." in path.split("/"):
        raise bad
    try:
        if os.path.realpath(path) != path or not stat.S_ISDIR(os.lstat(path).st_mode):
            raise bad
        refuse_system_folder(path)
        check_user_path_access(path, principal, write=True)
    except (OSError, HTTPException):
        raise bad from None
    if not shared_folders.in_a_shared_folder(path) or encrypted_places.inside_encrypted(path, resolve=False):
        raise bad
    if others_private(path, principal):
        raise bad
    return path


def _room(room: Any) -> str:
    if room not in ROOMS:
        raise Refused(422, "fedalb_bad", "Pick how much a friend's box may add.")
    return str(room)


def share(
    principal: Any, album_id: str, peer: str, level: str, folder: str = "", room: str = ROOM, actor: str = ""
) -> dict[str, Any]:
    """Shares one of the person's albums with a friend's box (or changes how it is shared)."""
    if not peer_link.friends_enabled():
        raise LinkError("off", "Turn on Friends' Kiboto first.")
    if not _ID.match(peer or "") or peer not in friend_links():
        raise LinkError("not_found", "No friend's box with that id is paired here.")
    if not sharing_allowed(peer):
        raise LinkError("no_sharing", "Allow Sharing for that box first (Settings, Away from home).")
    if level not in LEVELS:
        raise Refused(422, "fedalb_bad", "Share to view, or to view and add.")
    album = _mine_to_share(album_id, principal)
    folder = checked_folder(folder, principal) if level == "add" else ""
    room = _room(room)
    with locked_json(SHARES_FILE):
        shares = _read()
        found = next((s for s in shares if s.get("album") == album_id and s.get("peer") == peer), None)
        if found is None:
            if len(shares) >= MAX_SHARES:
                raise Refused(409, "fedalb_many", f"At most {MAX_SHARES} albums are shared with friends.")
            found = {"id": secrets.token_hex(8), "album": album_id, "peer": peer, "at": time.time()}
            found["salt"] = secrets.token_hex(16)  # photo ids there: never a path, never guessable from one
            shares.append(found)
        found.update(by=album["owner"], level=level, folder=folder, room=room, told="")
        _write(shares)
    peer_link.audit("federation.album_shared", f"{album['title']} with {box_name(peer)}: {level}", actor)
    _to_tell.add(peer)
    return share_out(found)


def change(principal: Any, sid: str, level: str | None, folder: str | None, room: str | None, actor: str = ""):
    with locked_json(SHARES_FILE):
        shares = _read()
        found = _own_share(shares, sid, principal)
        level = level or str(found.get("level") or "view")
        if level not in LEVELS:
            raise Refused(422, "fedalb_bad", "Share to view, or to view and add.")
        if level == "add":
            asked = folder if folder is not None else str(found.get("folder") or "")
            found["folder"] = checked_folder(asked, principal)
        found.update(level=level, room=_room(room or found.get("room") or ROOM), told="")
        _write(shares)
    peer_link.audit("federation.album_changed", f"{title_of(found)}: {level}", actor)
    _to_tell.add(str(found.get("peer") or ""))
    return share_out(found)


def stop(principal: Any, sid: str, actor: str = "") -> None:
    """Stops sharing: the friend's box drops its copy (it is told at once); its photos added here stay."""
    with locked_json(SHARES_FILE):
        shares = _read()
        found = _own_share(shares, sid, principal)
        _write([s for s in shares if s is not found])
    peer_link.audit("federation.album_unshared", title_of(found), actor)
    _to_tell.add(str(found.get("peer") or ""))


def _own_share(shares: list[dict[str, Any]], sid: str, principal: Any) -> dict[str, Any]:
    found = next((s for s in shares if s.get("id") == sid), None)
    me = str(getattr(principal, "username", "") or "").lower()
    album = _album(str((found or {}).get("album") or ""))
    if found is None or album is None or album.get("owner") != me:
        raise Refused(404, "album_not_found", "Not shared")
    return found


def title_of(share_: dict[str, Any]) -> str:
    return str((_album(str(share_.get("album") or "")) or {}).get("title") or "")


def share_out(share_: dict[str, Any]) -> dict[str, Any]:
    """A share as the album's maker sees it: never its salt."""
    out = {k: share_.get(k) for k in ("id", "album", "peer", "level", "folder", "room", "at")}
    peer = str(share_.get("peer") or "")
    out["box"] = str((friend_links().get(peer) or {}).get("name") or "")
    out["allowed"] = sharing_allowed(peer)
    count, size = used(share_)
    out["added"], out["added_bytes"] = count, size
    return out


def shares_of(album_id: str, principal: Any) -> dict[str, Any]:
    """What the album page's *With a friend's box* shows its maker: whether Friends' Kiboto is on, the
    friends' boxes, this album's shares and the rooms; empty for anyone else."""
    on = peer_link.friends_enabled()
    album = _album(album_id)
    me = str(getattr(principal, "username", "") or "").lower()
    if not on or album is None or album.get("owner") != me or not may_share(principal):
        return {"on": on, "can_share": False, "friends": [], "shares": [], "rooms": _rooms()}
    boxes = friend_links()
    friends = [{"id": p, "name": rec.get("name") or "", "sharing": sharing_allowed(p)} for p, rec in boxes.items()]
    shares = [share_out(s) for s in _read() if s.get("album") == album_id]
    return {"on": on, "can_share": True, "friends": friends, "shares": shares, "rooms": _rooms()}


def _rooms() -> list[dict[str, Any]]:
    return [{"id": k, "photos": n, "bytes": b} for k, (n, b) in ROOMS.items()]


def can_share_any(principal: Any) -> bool:
    """Whether the album page offers *With a friend's box* (the server checks again)."""
    return peer_link.friends_enabled() and may_share(principal) and any(sharing_allowed(p) for p in friend_links())


# --- what the friend's box sees -----------------------------------------------------------------------------
def given(peer: str) -> list[dict[str, Any]]:
    """This box's shares with that box whose album and maker are still here; none while Friends'
    Kiboto is off."""
    if not peer_link.friends_enabled():
        return []
    return [s for s in _read() if s.get("peer") == peer and maker_of(s) is not None]


def find(peer: str, sid: Any) -> dict[str, Any] | None:
    return next((s for s in given(peer) if s.get("id") == sid), None)


def item_id(share_: dict[str, Any], path: str) -> str:
    return hashlib.sha256(f"{share_.get('salt')}|{path}".encode("utf-8", "surrogateescape")).hexdigest()[:20]


def friend_added(item: dict[str, Any], peer: str) -> bool:
    return item.get("added_by") == FRIEND_MARK + peer


def shown(share_: dict[str, Any]) -> list[dict[str, Any]]:
    """The album's photos that friend's box sees, newest added last (at most MAX_SENT): the ones a
    share link of the maker shows, and the ones that box added itself while the maker may open them."""
    from backend.services import photo_index

    maker = maker_of(share_)
    album = _album(str(share_.get("album") or ""))
    if maker is None or album is None:
        return []
    peer = str(share_.get("peer") or "")
    linked = set(photo_albums.link_paths({"created_by": share_.get("by"), "album_id": share_.get("album")}))
    readable = photo_index.readable(maker)
    out = []
    for it in album.get("items") or []:
        path = str(it.get("path") or "")
        if path in linked or (friend_added(it, peer) and readable(path) and not others_private(path, maker)):
            out.append(it)
    return out[-MAX_SENT:]


def others_private(path: str, person: Any) -> bool:
    """A path in another person's private folder or own cloud accounts: never shown to a friend's box,
    nor a place for its photos, even when the maker is an administrator who could open it (FM-5)."""
    from backend.services.private_pass import link_owner
    from backend.services.remote_meta import others_personal

    me = str(getattr(person, "username", "") or "").lower()
    return bool(link_owner(path, me, resolve=False)) or others_personal(path, me)


def by_id(share_: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item_id(share_, str(it.get("path") or "")): it for it in shown(share_)}


def used(share_: dict[str, Any]) -> tuple[int, int]:
    """Photos and bytes that friend's box added to this share and are still in the album."""
    album = _album(str(share_.get("album") or "")) or {}
    mine = [
        it
        for it in album.get("items") or []
        if friend_added(it, str(share_.get("peer"))) and it.get("share") == share_.get("id")
    ]
    return len(mine), sum(int(it.get("size") or 0) for it in mine)


def snapshot(share_: dict[str, Any]) -> dict[str, Any]:
    """The album as the friend's box keeps it: a name, its level, the room left and opaque ids; who of
    that box added a photo only for the photos that box added."""
    peer = str(share_.get("peer") or "")
    items = []
    for key, it in by_id(share_).items():
        mine = friend_added(it, peer)
        items.append({"id": key, "mine": mine, "by": str(it.get("friend_person") or "")[:64] if mine else ""})
    count, size = used(share_)
    most, room = ROOMS.get(str(share_.get("room") or ROOM), ROOMS[ROOM])
    head = {"name": title_of(share_)[:80] or "Album", "level": share_.get("level")}
    head["room"] = {"photos": count, "bytes": size, "max_photos": most, "max_bytes": room}
    digest = hashlib.sha256(json.dumps([head, items], sort_keys=True).encode()).hexdigest()[:24]
    return {**head, "items": items, "digest": digest}


def _op_list(peer: str, _args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    return {"shares": [{"id": s["id"], "name": title_of(s)[:80], "level": s.get("level")} for s in given(peer)]}


def _op_pull(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    found = find(peer, args.get("share"))
    if found is None:
        return {"gone": True}
    snap = snapshot(found)
    return {"same": True, "digest": snap["digest"]} if args.get("have") == snap["digest"] else snap


def clean_image(data: bytes, edge: int) -> bytes:
    """A picture made again from its pixels alone (WebP, at most `edge` pixels): no EXIF, GPS, XMP,
    ICC or any other block of the file it came from."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        if img.size[0] * img.size[1] > 4096 * 4096:
            raise ValueError("too large for a small picture")
        img.draft("RGB", (edge, edge))
        pic = img.convert("RGBA" if "A" in img.getbands() else "RGB")
    pic.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    bare = Image.frombytes(pic.mode, pic.size, pic.tobytes())  # pixels only: no info or metadata comes along
    buf = io.BytesIO()
    bare.save(buf, format="WEBP", quality=80, method=4)
    return buf.getvalue()


def real_path(share_: dict[str, Any], path: str) -> str | None:
    """The photo's real file, for a copy: a photo inside the browse folders, outside an encrypted
    folder, that the maker may still open (as stored and as found); None otherwise."""
    from fastapi import HTTPException

    from backend.fsutil import resolve_within
    from backend.services import photo_formats, photo_screen
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS, check_user_path_access

    maker = maker_of(share_)
    real = resolve_within(path, ALLOWED_BROWSE_ROOTS) if maker is not None else None
    if real is None or not photo_formats.is_image(real) or photo_screen.encrypted(real):
        return None
    if others_private(path, maker) or others_private(real, maker):
        return None
    try:
        for p in (path, real):
            check_user_path_access(p, maker)
    except HTTPException:
        return None
    return real


def thumb_of(share_: dict[str, Any], path: str) -> bytes | None:
    """The photo's small picture: the index's (no drive wakes), else made from the file once."""
    from backend.services import photo_index, photo_screen

    small = photo_index.thumb_of(path)
    try:
        if small:
            return clean_image(small, THUMB)
        real = real_path(share_, path)
        found = photo_screen.copy(real, 1024) if real else None
        return clean_image(found[0], THUMB) if found else None
    except (OSError, ValueError, photo_screen.TooLarge) as e:
        logger.info("[Federation] no small picture for a shared album's photo: %s", e)
        return None


def _op_thumbs(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    found = find(peer, args.get("share"))
    if found is None:
        return {"gone": True}
    asked = args.get("ids")
    asked = asked if isinstance(asked, list) else []
    items = by_id(found)
    out = {}
    for key in [str(k) for k in asked if _ITEM.match(str(k))][:THUMBS_AT_ONCE]:
        it = items.get(key)
        small = thumb_of(found, str(it.get("path"))) if it else None
        if small:
            out[key] = base64.b64encode(small).decode()
    return {"thumbs": out}


def screen_copy(share_: dict[str, Any], path: str) -> bytes | None:
    """A screen-size copy without metadata (WebP, at most SCREEN pixels; SMALLER when it would not fit)."""
    from backend.services import photo_screen

    real = real_path(share_, path)
    if real is None:
        return None
    try:
        found = photo_screen.copy(real, SCREEN)
        if found is None:
            return None
        data = clean_image(found[0], SCREEN)
        return data if len(data) <= MAX_COPY else clean_image(found[0], SMALLER)
    except (OSError, ValueError, photo_screen.TooLarge) as e:
        logger.info("[Federation] no copy of a shared album's photo: %s", e)
        return None


def _op_photo(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    found = find(peer, args.get("share"))
    if found is None:
        return {"refused": "gone"}
    it = by_id(found).get(str(args.get("id") or ""))
    data = screen_copy(found, str(it.get("path"))) if it else None
    if data is None or len(data) > MAX_COPY:
        return {"refused": "gone" if it is None else "cannot"}
    return {"data": base64.b64encode(data).decode(), "mime": "image/webp"}


peer_link.OPS.update(
    {
        "alb.list": (_op_list, NEED),
        "alb.pull": (_op_pull, NEED),
        "alb.thumbs": (_op_thumbs, NEED),
        "alb.photo": (_op_photo, NEED),
    }
)


# --- telling friends' boxes that something changed -----------------------------------------------------------
def _nudge(peer: str) -> bool:
    if not peer:
        return False
    try:
        peer_link.call(peer, "alb.nudge", {})
        return True
    except LinkError as e:
        logger.info("[Federation] %s was not told an album changed: %s", peer, e.key)
        return False


def _stamp() -> Any:
    try:
        st = os.stat(photo_albums.albums_file())
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def nudge_due() -> int:
    """Friends' boxes whose shared albums changed since they were last told: told now (once a minute
    at most; the albums are read only when their file changed)."""
    stopped = set(_to_tell)
    _to_tell.difference_update(stopped)
    told = {peer for peer in stopped if _nudge(peer)}
    stamp = _stamp()
    if stamp == _told["gen"] or not os.path.exists(SHARES_FILE):
        return len(told)
    _told["gen"] = stamp
    due: dict[str, list[tuple[str, str]]] = {}
    for s in _read():
        if maker_of(s) is not None:
            digest = snapshot(s)["digest"]
            if digest != s.get("told"):
                due.setdefault(str(s.get("peer")), []).append((s["id"], digest))
    told |= {peer for peer in due if sharing_allowed(peer) and _nudge(peer)}
    if due:
        sent = {sid: d for peer in told & set(due) for sid, d in due[peer]}
        with locked_json(SHARES_FILE):
            shares = _read()
            for s in shares:
                s["told"] = sent.get(s["id"], s.get("told", ""))
            _write(shares)
    return len(told)


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: what this box shares with it goes (the photos it added stay)."""
    with locked_json(SHARES_FILE):
        shares = _read()
        if any(s.get("peer") == peer for s in shares):
            _write([s for s in shares if s.get("peer") != peer])
    _to_tell.discard(peer)


fed_pairing.ON_UNPAIR.append(forget)
