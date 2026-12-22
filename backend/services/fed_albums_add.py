"""Friends' Kiboto F9 (ADR 0028): photos a friend's box adds to an album shared with it *view and add*.

A photo comes over the sealed link in pieces (`alb.put_start`, `alb.put_part`, `alb.put_end`): each
call fits the listener's 1 MB body. The pieces are kept in this box's data folder (root's, 0700),
never in a person's folder, until the last one is in. Then, and only then:

  - the share is checked again (still shared, at *view and add*, the trust, the maker), the ransomware
    guard must not hold writes, and the share's room (photos and bytes, fed_albums.ROOMS) must not be
    passed: counted again under the albums' lock when the photo is put in the album;
  - the file must be a picture: JPEG, PNG, WebP or HEIF by what Pillow reads in it (never by its name),
    at most MAX_PIXELS pixels (the photo index's own limit: a decompression bomb is refused before any
    decoding) and at most MAX_BYTES; Pillow's verify() reads it through;
  - it is written into `<add folder>/From <box>'s box/`, the folders held open one at a time from / with
    O_NOFOLLOW (a link or a rename on the way, before or after the check, never makes it land anywhere
    else), under a free name (O_EXCL), made like the folder it is in (owned.like_folder);
  - the ransomware guard counts it for the friend's box itself, the album records it friend-marked
    ("Jo on Den's box") and the security log says so.

The friend's box may take out only what it added: the file goes to this box's Recycle Bin, never
straight out. The add folder is checked when the maker picks it: a shared folder (never a home, an
encrypted folder, a system folder or a link) that the maker may change."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import re
import secrets
import stat
import threading
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.services import fed_albums, fed_pairing, peer_link, photo_albums
from backend.services.fed_albums import Refused

PARTS_DIR = os.path.join(DATA_DIR, peer_link.FED_DIR, "album_parts")
PIECE = 480 * 1024  # bytes of one piece (base64 twice in the sealed call: under the 1 MB body)
MAX_BYTES = 50 * 1024 * 1024  # one photo
MAX_PIXELS = 120_000_000  # one photo (the index reads up to 128 MP)
FORMATS = {"JPEG": ".jpg", "MPO": ".jpg", "PNG": ".png", "WEBP": ".webp", "HEIF": ".heic"}
UPLOAD_SECS = 600  # a photo whose pieces stop coming is dropped after this long
MAX_UPLOADS = 4  # photos on their way from one friend's box at once
MAX_ALL_UPLOADS = 16
MAX_REMOVE = 200
_NAME_BAD = re.compile(r"[\x00-\x1f\x7f/\\:*?\"<>|]")

_lock = threading.Lock()
_uploads: dict[str, dict[str, Any]] = {}  # upload id -> peer, share, name, size, have, file, at


# --- the folder added photos go to ---------------------------------------------------------------------
def sub_name(peer: str) -> str:
    """ "From Den's box": one folder per friend's box in the add folder."""
    return f"From {fed_albums.box_name(peer)}'s box"[:120]


def _where(fd: int, asked: str) -> str:
    """Where the folder held by `fd` is now, as the kernel says (Linux); `asked` elsewhere (tests)."""
    proc = f"/proc/self/fd/{fd}"
    return os.readlink(proc) if os.path.islink(proc) else asked


def _held_folder(share_: dict[str, Any], maker: Any) -> int:
    """The add folder, opened from / one folder at a time without following a link and checked by what
    is held: still the folder the maker picked, still one they may change. From here on only the open
    folder is used."""
    from backend.services import dir_fds

    folder = str(share_.get("folder") or "")
    fed_albums.checked_folder(folder, maker)
    try:
        fd = dir_fds.open_dir_nofollow("/", folder.lstrip("/"))
    except OSError:
        raise Refused(409, "folder", "The folder for added photos is not there.") from None
    if _where(fd, folder) != folder:
        os.close(fd)
        raise Refused(409, "folder", "The folder for added photos is not there.")
    return fd


def _sub_folder(top: int, folder: str, name: str) -> int:
    made = False
    with contextlib.suppress(FileExistsError):
        os.mkdir(name, 0o775, dir_fd=top)
        made = True
    try:
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0), dir_fd=top)
    except OSError:
        raise Refused(409, "folder", "The folder for added photos is not there.") from None
    if made:
        _like_folder(os.path.join(folder, name))
    return fd


def _like_folder(path: str) -> None:
    from backend import owned

    with contextlib.suppress(OSError, RuntimeError, ValueError):
        owned.like_folder(path)


def _free(sub: int, name: str) -> tuple[str, int]:
    """A name not taken in the held folder, and the new file made there (never through a link)."""
    stem, ext = os.path.splitext(name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    for n in range(1, 1000):
        candidate = name if n == 1 else f"{stem} ({n}){ext}"
        try:
            return candidate, os.open(candidate, flags, 0o664, dir_fd=sub)
        except FileExistsError:
            continue
    raise Refused(409, "full", "Too many photos of that name.")


def _place(share_: dict[str, Any], peer: str, src: str, name: str) -> tuple[str, int]:
    """Copies the received photo into `<add folder>/From <box>'s box/`; its path and size."""
    maker = fed_albums.maker_of(share_)
    if maker is None:
        raise Refused(403, "gone", "This album is no longer shared.")
    top = _held_folder(share_, maker)
    try:
        sub_label = sub_name(peer)
        sub = _sub_folder(top, str(share_["folder"]), sub_label)
        try:
            final, out = _free(sub, name)
            size = 0
            try:
                with open(src, "rb") as f, os.fdopen(out, "wb") as dst:
                    while chunk := f.read(1024 * 1024):
                        dst.write(chunk)
                        size += len(chunk)
                    dst.flush()
                    os.fsync(dst.fileno())
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(final, dir_fd=sub)
                raise
        finally:
            os.close(sub)
    finally:
        os.close(top)
    path = os.path.join(str(share_["folder"]), sub_label, final)
    _like_folder(path)
    return path, size


# --- is it a picture -----------------------------------------------------------------------------------
def picture_ext(path: str) -> str:
    """The extension of the picture in the file at `path` (read by Pillow, never by its name); Refused
    when it is not a JPEG, PNG, WebP or HEIF photo of at most MAX_PIXELS pixels."""
    from PIL import Image

    from backend.services import photo_formats

    photo_formats.heif_decoder()
    bad = Refused(422, "not_photo", "That file is not a photo Kiboto takes.")
    try:
        with Image.open(path) as img:  # the header only: nothing is decoded yet
            w, h = img.size
            fmt = str(img.format or "")
            if fmt not in FORMATS or w < 1 or h < 1 or w * h > MAX_PIXELS:
                raise bad
            img.verify()
    except Refused:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise bad from None
    return FORMATS[fmt]


def clean_name(name: Any, ext: str) -> str:
    """The name the photo gets: its own (no folder, no control or special signs), with the extension of
    what it is."""
    base = _NAME_BAD.sub(" ", os.path.basename(str(name or "").replace("\\", "/")))
    stem = " ".join(os.path.splitext(base)[0].split()).strip(". ")[:100] or "Photo"
    return stem + ext


# --- the pieces ------------------------------------------------------------------------------------------
def _held() -> bool:
    from backend.services.ransomware_guard import get_guard

    try:
        return bool(get_guard().frozen)
    except (AttributeError, OSError, RuntimeError, ValueError):  # a guard that cannot be read holds nothing
        return False


def _drop(token: str) -> None:
    with _lock:
        up = _uploads.pop(token, None)
    if up:
        with contextlib.suppress(OSError):
            os.unlink(up["file"])


def tidy(now: float | None = None) -> int:
    """Drops photos whose pieces stopped coming, and pieces left from before Kiboto started."""
    now = time.time() if now is None else now
    with _lock:
        old = [t for t, up in _uploads.items() if now - up["at"] > UPLOAD_SECS]
        files = {up["file"] for up in _uploads.values()}
    for token in old:
        _drop(token)
    with contextlib.suppress(OSError):
        for name in os.listdir(PARTS_DIR):
            path = os.path.join(PARTS_DIR, name)
            if path not in files and now - os.lstat(path).st_mtime > UPLOAD_SECS:
                os.unlink(path)
    return len(old)


def _addable(peer: str, sid: Any) -> dict[str, Any]:
    found = fed_albums.find(peer, sid)
    if found is None:
        raise Refused(403, "gone", "")
    if found.get("level") != "add" or not found.get("folder"):
        raise Refused(403, "read_only", "")
    if _held():
        raise Refused(423, "held", "")
    return found


def _op_put_start(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    try:
        found = _addable(peer, args.get("share"))
    except Refused as e:
        return {"refused": e.code}
    size = args.get("size")
    if not isinstance(size, int) or isinstance(size, bool) or not 0 < size <= MAX_BYTES:
        return {"refused": "too_big"}
    count, used = fed_albums.used(found)
    most, room = fed_albums.ROOMS.get(str(found.get("room") or fed_albums.ROOM), fed_albums.ROOMS[fed_albums.ROOM])
    if count + 1 > most or used + size > room:
        return {"refused": "full"}
    tidy()
    token = secrets.token_hex(12)
    os.makedirs(PARTS_DIR, mode=0o700, exist_ok=True)
    with _lock:
        if sum(1 for up in _uploads.values() if up["peer"] == peer) >= MAX_UPLOADS or len(_uploads) >= MAX_ALL_UPLOADS:
            return {"refused": "busy"}
        path = os.path.join(PARTS_DIR, token)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600))
        _uploads[token] = {"peer": peer, "share": found["id"], "size": size, "have": 0, "file": path, "at": time.time()}
        _uploads[token]["name"] = str(args.get("name") or "")[:200]
    return {"upload": token, "piece": PIECE}


def _op_put_part(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    token = str(args.get("upload") or "")
    try:
        data = base64.b64decode(str(args.get("data") or ""), validate=True)
    except ValueError:
        data = b""
    with _lock:  # one piece at a time: checked, written and counted together
        up = _uploads.get(token)
        if up is None or up["peer"] != peer:
            return {"refused": "gone"}
        ok = args.get("at") == up["have"] and 0 < len(data) <= PIECE and up["have"] + len(data) <= up["size"]
        if ok:
            fd = os.open(up["file"], os.O_WRONLY | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "ab") as f:
                f.write(data)
            up["have"] += len(data)
            up["at"] = time.time()
            have = up["have"]
    if not ok:
        _drop(token)
        return {"refused": "bad"}
    return {"ok": True, "have": have}


def _hash_of(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _op_put_end(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    token = str(args.get("upload") or "")
    with _lock:  # taken out at once: the same photo is never put in twice, nor a piece added meanwhile
        up = _uploads.get(token)
        if up is None or up["peer"] != peer:
            return {"refused": "gone"}
        del _uploads[token]
    try:
        if up["have"] != up["size"] or args.get("sha256") != _hash_of(up["file"]):
            return {"refused": "bad"}
        return _put_in(peer, up, str(args.get("person") or ""))
    except Refused as e:
        return {"refused": e.code}
    except OSError as e:  # a full disk, a folder gone while copying
        logger.warning("[Federation] a photo from a friend's box was not put in: %s", e)
        return {"refused": "cannot"}
    finally:
        with contextlib.suppress(OSError):
            os.unlink(up["file"])


def _put_in(peer: str, up: dict[str, Any], person: str) -> dict[str, Any]:
    found = _addable(peer, up["share"])
    name = clean_name(up["name"], picture_ext(up["file"]))
    path, size = _place(found, peer, up["file"], name)
    who = fed_albums.person_on(peer, person)
    room = fed_albums.ROOMS.get(str(found.get("room") or fed_albums.ROOM), fed_albums.ROOMS[fed_albums.ROOM])
    item = {"path": path, "added_by": fed_albums.FRIEND_MARK + peer, "added_at": time.time(), "share": found["id"]}
    item.update(size=size, by_friend=who, friend_person=" ".join(str(person or "").split())[:64])
    if not photo_albums.add_friend_photo(str(found["album"]), item, room):
        _to_bin(path, who)  # the room was taken meanwhile (counted again under the albums' lock)
        raise Refused(409, "full", "")
    _observe("created", path, peer)
    peer_link.audit("federation.album_photo_added", f"{fed_albums.title_of(found)}: {name} ({who})", "")
    return {"ok": True, "id": fed_albums.item_id(found, path)}


def _observe(kind: str, path: str, peer: str) -> None:
    """Counted for the friend's box itself, whatever person name its requests carry."""
    from backend.services.ransomware_guard import get_guard

    with contextlib.suppress(Exception):
        get_guard().observe(kind, path, user=f"friend-box:{peer}")


def _to_bin(path: str, who: str) -> bool:
    from backend.services import recycle_bin

    try:
        return recycle_bin.move_to_bin(path, original=path, by=who) is not None
    except OSError as e:
        logger.warning("[Federation] a photo a friend's box added was not moved to the Recycle Bin: %s", e)
        return False


def _no_link_below(folder: str, path: str) -> bool:
    """Whether `path` lies in `folder` with no link on the way (each part looked at with lstat)."""
    if not folder or not path.startswith(folder.rstrip("/") + "/"):
        return False
    here = folder
    try:
        if stat.S_ISLNK(os.lstat(folder).st_mode):
            return False
        for part in path[len(folder.rstrip("/")) + 1 :].split("/"):
            if part in ("", ".", ".."):
                return False
            here = os.path.join(here, part)
            if stat.S_ISLNK(os.lstat(here).st_mode):
                return False
    except OSError:
        return False
    return True


def _op_remove(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    """The friend's box takes out photos it added: to this box's Recycle Bin, never straight out."""
    found = fed_albums.find(peer, args.get("share"))
    if found is None:
        return {"refused": "gone"}
    if _held():
        return {"refused": "held"}
    asked = args.get("ids")
    asked = asked if isinstance(asked, list) else []
    items = fed_albums.by_id(found)
    who = fed_albums.person_on(peer, args.get("person"))
    gone: list[str] = []
    paths: set[str] = set()
    for key in [str(k) for k in asked][:MAX_REMOVE]:
        it = items.get(key)
        path = str((it or {}).get("path") or "")
        if it is None or not fed_albums.friend_added(it, peer) or it.get("share") != found["id"]:
            continue
        if os.path.lexists(path) and not (_no_link_below(str(found.get("folder") or ""), path) and _to_bin(path, who)):
            continue
        _observe("deleted", path, peer)
        paths.add(path)
        gone.append(key)
    if paths:
        photo_albums.drop_paths(str(found["album"]), paths)
        peer_link.audit("federation.album_photo_removed", f"{fed_albums.title_of(found)}: {len(paths)} ({who})", "")
    return {"removed": gone}


def forget(peer: str) -> None:
    """A friend's box was unpaired or blocked: its photos on their way are dropped."""
    with _lock:
        tokens = [t for t, up in _uploads.items() if up["peer"] == peer]
    for token in tokens:
        _drop(token)


peer_link.OPS.update(
    {
        "alb.put_start": (_op_put_start, fed_albums.NEED),
        "alb.put_part": (_op_put_part, fed_albums.NEED),
        "alb.put_end": (_op_put_end, fed_albums.NEED),
        "alb.remove": (_op_remove, fed_albums.NEED),
    }
)
fed_pairing.ON_UNPAIR.append(forget)
