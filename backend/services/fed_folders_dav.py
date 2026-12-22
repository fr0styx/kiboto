"""Friends' Kiboto F6 (ADR 0028): the folder server friends' boxes reach, and its way in.

`/fed/v1/fold/<ticket>` on the federation listener is a WebSocket (the tailnet or a friend's tunnel only,
a ticket from `fold.open` that has not run out) whose bytes go to this server's unix socket: TLS with this
run's certificate, which the box key signed (fed_folders.tls). Inside TLS each request names its share
(`/<share id>/<path>`) and carries the ticket's secret (`Authorization: Bearer`), and is checked again:
Friends' Kiboto on, the friend's box linked with *Sharing*, the share still there, writing only on a
share to read and change, and not while the ransomware guard holds writes.

What it answers is the part of WebDAV rclone's WebDAV client uses (the friend's box mounts the folder
with rclone, ADR 0021): OPTIONS, PROPFIND (depth 0 or 1), GET and HEAD with one range, PUT (keeping the
time a sync sends in X-OC-Mtime, F7), MKCOL, DELETE and MOVE. COPY, PROPPATCH, LOCK and UNLOCK answer
501. Request bodies are never parsed as XML.

Paths: every part is checked, none may be a link (each is looked at with lstat; files are opened with
O_NOFOLLOW), the Recycle Bin and anything inside an encrypted folder are refused. Deletes, and files
replaced by a save or a move, go to this box's Recycle Bin with "Jo at Sam's Kiboto" as who deleted them,
never straight out. A new file or folder is made like the folder it is in (owned.like_folder). Each
change goes to the shared folder's activity record (when it is on, as SMB and WebDAV do) and to the
ransomware guard with the same name."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import mimetypes
import os
import re
import secrets
import shutil
import stat
import time
import urllib.parse
from collections.abc import AsyncIterator
from email.utils import formatdate
from typing import Any
from xml.sax.saxutils import escape

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from backend.config import logger
from backend.services import fed_folders, fed_folders_pipe, peer_link
from backend.services.fed_folders import Refused

SERVER = "front"  # its socket in fed_folders_pipe.run_dir()
METHODS = [
    "OPTIONS",
    "PROPFIND",
    "GET",
    "HEAD",
    "PUT",
    "DELETE",
    "MKCOL",
    "MOVE",
    "COPY",
    "PROPPATCH",
    "LOCK",
    "UNLOCK",
]
WRITES = frozenset({"PUT", "DELETE", "MKCOL", "MOVE"})
NOT_HERE = frozenset({"COPY", "PROPPATCH", "LOCK", "UNLOCK"})
BIN_NAMES = frozenset({".recyclebin", ".recycle.bin"})
# a pool's snapshot folders: ZFS opens .zfs by name even when it is not listed, and it holds past versions
# (files deleted before sharing, a folder before it was encrypted); never reachable from a friend's box
SNAP_NAMES = frozenset({".zfs", ".snapshot", ".snapshots"})
PART = ".kiboto-friend-"  # a file being received: never listed, never a name the friend's box may use
CHUNK = 256 * 1024
KEEP_FREE = 64 * 1024 * 1024  # a save from a friend's box never takes the last of the disk
MAX_LISTED = 20000  # entries of one folder in one answer
WS_MAX = 1024 * 1024
_PERSON = re.compile(r"[\x00-\x1f\x7f]")
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


# --- who may do what -------------------------------------------------------------------------------------------
def allowed(peer: str, sid: str) -> tuple[dict[str, Any], str]:
    """The share and its folder, for a request of that friend's box; Refused when it may not open it now."""
    if not peer_link.friends_enabled():
        raise Refused(403, "off")
    found = fed_folders.find(peer, sid)
    if found is None:
        raise Refused(403, "not_shared")
    path = fed_folders.path_of(found)
    if not path:
        raise Refused(404, "gone")
    return found, path


def who(peer: str, person: str) -> str:
    """ "Jo at Sam's Kiboto": the friend's box's person as its box said (recorded, never trusted for access).
    Always "<someone> at <box>", so a friend's box can never pass for an account of this box."""
    box = _PERSON.sub("", str((peer_link.link(peer) or {}).get("name") or ""))[:64].strip() or "a friend's box"
    name = _PERSON.sub("", str(person or ""))[:64].strip()
    return f"{name or 'someone'} at {box}"


def guard_actor(peer: str) -> str:
    """Who the ransomware guard counts: the friend's box itself, whatever person name its requests carry."""
    return f"friend-box:{peer}"


def local(root: str, rest: str) -> str:
    """The path inside the shared folder for the words after the share; Refused for a way out, a link on
    the way, the Recycle Bin, a pool's snapshot folder, a file being received or anything inside an
    encrypted folder."""
    from backend import encrypted_places

    parts = [p for p in str(rest or "").split("/") if p]
    for p in parts:
        if p in (".", "..") or "\x00" in p or "\\" in p or p.lower() in BIN_NAMES | SNAP_NAMES or p.startswith(PART):
            raise Refused(404, "bad_path")
    try:
        if not stat.S_ISDIR(os.lstat(root).st_mode):
            raise Refused(404, "gone")
    except OSError:
        raise Refused(404, "gone") from None
    here = root
    for p in parts:
        here = os.path.join(here, p)
        try:
            if stat.S_ISLNK(os.lstat(here).st_mode):
                raise Refused(404, "link")
        except FileNotFoundError:
            break
        except OSError:
            raise Refused(404, "bad_path") from None
    path = os.path.join(root, *parts) if parts else root
    if encrypted_places.inside_encrypted(path, resolve=False):
        raise Refused(403, "encrypted")
    return path


def _lstat(path: str) -> os.stat_result | None:
    try:
        return os.lstat(path)
    except OSError:
        return None


# --- the answers -----------------------------------------------------------------------------------------
def _href(sid: str, rel: str, folder: bool) -> str:
    path = "/" + sid + ("/" + rel.strip("/") if rel.strip("/") else "")
    return urllib.parse.quote(path + ("/" if folder else ""), safe="/")


def _entry(href: str, st: os.stat_result) -> str:
    folder = stat.S_ISDIR(st.st_mode)
    props = [
        f"<D:getlastmodified>{formatdate(st.st_mtime, usegmt=True)}</D:getlastmodified>",
        "<D:resourcetype><D:collection/></D:resourcetype>" if folder else "<D:resourcetype/>",
    ]
    if not folder:
        props.append(f"<D:getcontentlength>{st.st_size}</D:getcontentlength>")
        props.append(f'<D:getetag>"{int(st.st_mtime_ns):x}-{st.st_size:x}"</D:getetag>')
    return (
        f"<D:response><D:href>{escape(href)}</D:href><D:propstat><D:prop>{''.join(props)}</D:prop>"
        "<D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"
    )


def listing(sid: str, root: str, path: str, depth: str) -> str:
    """The multistatus answer of a PROPFIND (links, the Recycle Bin and files being received left out)."""
    st = _lstat(path)
    if st is None or not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
        raise Refused(404, "not_found")
    rel = os.path.relpath(path, root) if path != root else ""
    rel = "" if rel == "." else rel
    out = [_entry(_href(sid, rel, stat.S_ISDIR(st.st_mode)), st)]
    if depth == "1" and stat.S_ISDIR(st.st_mode):
        with os.scandir(path) as found:
            for n, entry in enumerate(found):
                if n >= MAX_LISTED:
                    break
                name = entry.name
                if name.lower() in BIN_NAMES | SNAP_NAMES or name.startswith(PART) or entry.is_symlink():
                    continue
                try:
                    est = entry.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not (stat.S_ISDIR(est.st_mode) or stat.S_ISREG(est.st_mode)):
                    continue
                child = f"{rel}/{name}" if rel else name
                out.append(_entry(_href(sid, child, stat.S_ISDIR(est.st_mode)), est))
    return '<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">' + "".join(out) + "</D:multistatus>"


def _range(header: str, size: int) -> tuple[int, int] | None:
    """(first, last) of one byte range, or None for the whole file; Refused(416) for one outside it."""
    m = _RANGE.match(str(header or "").strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    if not m.group(1):
        n = int(m.group(2))
        first, last = max(0, size - n), size - 1
    else:
        first = int(m.group(1))
        last = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
    if first >= size or first > last:
        raise Refused(416, "range")
    return first, last


def _open_file(path: str) -> tuple[int, os.stat_result]:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        raise Refused(404, "not_found") from None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise Refused(405, "folder")
    return fd, st


async def _read_out(fd: int, first: int, count: int) -> AsyncIterator[bytes]:
    try:
        left = count
        pos = first
        while left > 0:
            data = await asyncio.to_thread(os.pread, fd, min(CHUNK, left), pos)
            if not data:
                return
            pos += len(data)
            left -= len(data)
            yield data
    finally:
        os.close(fd)


def _note(action: str, path: str, by: str, box: str, target: str = "", detail: str = "") -> None:
    from backend.services import share_activity

    share_activity.note("webdav", action, path, by, target=target, device=box, detail=detail, who=by, friend=True)


def _observe(kind: str, path: str, peer: str, new_path: str = "") -> None:
    """Counted per friend's box (never per the person name it sends, which it could change every request)."""
    from backend.services.ransomware_guard import get_guard

    with contextlib.suppress(Exception):
        get_guard().observe(kind, path, user=guard_actor(peer), new_path=new_path)


def _held() -> bool:
    from backend.services.ransomware_guard import get_guard

    try:
        return bool(get_guard().frozen)
    except (AttributeError, OSError, RuntimeError, ValueError):  # a guard that cannot be read holds nothing back
        return False


def _to_bin(path: str, by: str) -> None:
    from backend.services import recycle_bin

    if recycle_bin.move_to_bin(path, original=path, by=by) is None:
        raise Refused(403, "no_bin")


def _ours(path: str) -> None:
    from backend import owned

    with contextlib.suppress(OSError, RuntimeError, ValueError):
        owned.like_folder(path)


def _parent_ok(path: str, root: str) -> None:
    parent = os.path.dirname(path)
    st = _lstat(parent)
    if path == root or st is None or not stat.S_ISDIR(st.st_mode):
        raise Refused(409, "no_parent")


def _make_folder(path: str, root: str) -> int:
    _parent_ok(path, root)
    if _lstat(path) is not None:
        raise Refused(405, "exists")
    os.mkdir(path, 0o775)
    _ours(path)
    return 201


def _delete(path: str, root: str, by: str) -> int:
    if path == root:
        raise Refused(403, "top")
    if _lstat(path) is None:
        raise Refused(404, "not_found")
    _to_bin(path, by)
    return 204


def _destination(header: str, sid: str, root: str) -> str:
    """A MOVE's Destination inside the same share (its host is the friend's box's own: not read)."""
    parsed = urllib.parse.urlsplit(str(header or ""))
    path = urllib.parse.unquote(parsed.path or "")
    head = f"/{sid}"
    if not path.startswith(head + "/") and path != head:
        raise Refused(403, "other_share")
    return local(root, path[len(head) :])


def _move(src: str, dst: str, root: str, overwrite: bool, by: str) -> int:
    if src == root or dst == root:
        raise Refused(403, "top")
    if _lstat(src) is None:
        raise Refused(404, "not_found")
    if dst == src or dst.startswith(src.rstrip("/") + "/"):
        raise Refused(403, "into_itself")
    _parent_ok(dst, root)
    existed = _lstat(dst) is not None
    if existed:
        if not overwrite:
            raise Refused(412, "exists")
        _to_bin(dst, by)
    try:
        os.rename(src, dst)
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
        shutil.move(src, dst)  # another disk of a pool that spreads one folder over several
    return 204 if existed else 201


def file_time(header: str) -> int | None:
    """The time a sync sends with a file (X-OC-Mtime, seconds since 1970; F7), None when none or not one,
    or later than a day from now (a friend's copy is never made to look newer than it can be)."""
    text = str(header or "").strip()
    if not (text.isascii() and text.isdigit()) or len(text) > 11:
        return None
    when = int(text)
    return when if when <= time.time() + 86400 else None


async def _put(request: Request, path: str, root: str, by: str, mtime: int | None = None) -> int:
    _parent_ok(path, root)
    st = _lstat(path)
    if st is not None and not stat.S_ISREG(st.st_mode):
        raise Refused(405, "not_a_file")
    try:
        size = int(request.headers.get("content-length") or 0)
    except ValueError:
        raise Refused(400, "bad_length") from None
    parent = os.path.dirname(path)
    if shutil.disk_usage(parent).free < size + KEEP_FREE:
        raise Refused(507, "full")
    part = os.path.join(parent, f"{PART}{secrets.token_hex(6)}")
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o664)
    done = False
    try:
        with os.fdopen(fd, "wb") as f:
            buf = bytearray()
            async for chunk in request.stream():
                buf += chunk
                if len(buf) >= 4 * CHUNK:
                    if not size and (await asyncio.to_thread(shutil.disk_usage, parent)).free < len(buf) + KEEP_FREE:
                        raise Refused(507, "full")  # sent without a length: stopped before the disk fills
                    await asyncio.to_thread(f.write, bytes(buf))
                    buf.clear()
            if buf:
                await asyncio.to_thread(f.write, bytes(buf))
        if mtime is not None:  # kept as sent, so the friend's sync sees the file as it left that box
            await asyncio.to_thread(os.utime, part, (mtime, mtime), follow_symlinks=False)
        existed = _lstat(path) is not None
        if existed:
            await asyncio.to_thread(_to_bin, path, by)  # a save keeps the version it replaced (REL-14)
        os.replace(part, path)
        done = True
        _ours(path)
        return 204 if existed else 201
    finally:
        if not done:
            with contextlib.suppress(OSError):
                os.unlink(part)


def _refused(e: Refused) -> Response:
    return Response(status_code=e.status, headers={"X-Kiboto-Refused": e.reason})


async def handle(request: Request) -> Response:
    """One WebDAV request of a friend's box, inside TLS."""
    sid = str(request.path_params.get("share") or "")
    rest = str(request.path_params.get("rest") or "")
    method = request.method.upper()
    t = fed_folders.by_secret(fed_folders.secret_of(request.headers.get("authorization", "")))
    if t is None or t["share"] != sid:
        return Response(status_code=401)
    if method == "OPTIONS":
        return Response(status_code=200, headers={"DAV": "1", "Allow": ", ".join(METHODS[:9])})
    if method in NOT_HERE:
        return Response(status_code=501)
    peer = t["peer"]
    try:
        found, root = await asyncio.to_thread(allowed, peer, sid)
        if method in WRITES and found.get("level") != "write":
            raise Refused(403, "read_only")
        if method in WRITES and _held():
            raise Refused(423, "held")
        path = await asyncio.to_thread(local, root, rest)
        by = who(peer, request.headers.get("x-kiboto-person", ""))
        box = str((peer_link.link(peer) or {}).get("name") or "")
        return await _answer(request, method, sid, root, path, by, box, peer)
    except Refused as e:
        return _refused(e)
    except OSError as e:
        logger.info("[Federation] A shared folder request failed: %s", e.strerror or e.errno)
        return Response(status_code=507 if e.errno == errno.ENOSPC else 409)


async def _answer(
    request: Request, method: str, sid: str, root: str, path: str, by: str, box: str, peer: str
) -> Response:
    if method == "PROPFIND":
        depth = request.headers.get("depth", "infinity").strip().lower()
        if depth not in ("0", "1"):
            raise Refused(403, "depth")
        body = await asyncio.to_thread(listing, sid, root, path, depth)
        return Response(body, status_code=207, media_type="application/xml; charset=utf-8")
    if method in ("GET", "HEAD"):
        fd, st = await asyncio.to_thread(_open_file, path)
        try:
            span = _range(request.headers.get("range", ""), st.st_size)
        except Refused:
            os.close(fd)
            raise
        first, last = span or (0, st.st_size - 1)
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(max(0, last - first + 1)),
            "Last-Modified": formatdate(st.st_mtime, usegmt=True),
        }
        kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if span:
            headers["Content-Range"] = f"bytes {first}-{last}/{st.st_size}"
        if method == "HEAD":
            os.close(fd)
            return Response(status_code=206 if span else 200, headers=headers, media_type=kind)
        if not span or first == 0:
            _note("read", path, by, box)
        return StreamingResponse(_read_out(fd, first, last - first + 1), 206 if span else 200, headers, kind)
    if method == "PUT":
        new = _lstat(path) is None
        mtime = file_time(request.headers.get("x-oc-mtime", ""))
        status = await _put(request, path, root, by, mtime)
        await asyncio.to_thread(_observe, "write", path, peer)
        _note("create" if new else "write", path, by, box)
        fed_folders.note_change(sid, by, "write")
        return Response(status_code=status, headers={"X-OC-Mtime": "accepted"} if mtime is not None else None)
    if method == "MKCOL":
        if int(request.headers.get("content-length") or 0):
            raise Refused(415, "body")
        status = await asyncio.to_thread(_make_folder, path, root)
        _note("mkdir", path, by, box)
        fed_folders.note_change(sid, by, "mkdir")
        return Response(status_code=status)
    if method == "DELETE":
        status = await asyncio.to_thread(_delete, path, root, by)
        await asyncio.to_thread(_observe, "delete", path, peer)
        _note("delete", path, by, box)
        fed_folders.note_change(sid, by, "delete")
        return Response(status_code=status)
    # MOVE
    dst = await asyncio.to_thread(_destination, request.headers.get("destination", ""), sid, root)
    overwrite = request.headers.get("overwrite", "T").strip().upper() != "F"
    status = await asyncio.to_thread(_move, path, dst, root, overwrite, by)
    await asyncio.to_thread(_observe, "rename", path, peer, new_path=dst)
    if os.path.dirname(dst) == os.path.dirname(path):
        _note("rename", path, by, box, target=dst)
    else:
        name = os.path.basename(dst)
        _note(
            "move",
            path,
            by,
            box,
            target=os.path.dirname(dst),
            detail="" if name == os.path.basename(path) else f"new name: {name}",
        )
    fed_folders.note_change(sid, by, "move")
    return Response(status_code=status)


def app() -> Starlette:
    return Starlette(
        routes=[
            Route("/{share:str}", handle, methods=METHODS),
            Route("/{share:str}/{rest:path}", handle, methods=METHODS),
        ]
    )


def ensure_server() -> str:
    """The folder server runs with this run's certificate (started on the first ticket; again after a new box key)."""
    made = fed_folders.tls()
    if fed_folders_pipe.running(SERVER) and fed_folders_pipe.mark(SERVER) == made["sha256"]:
        return fed_folders_pipe.socket_path(SERVER)
    return fed_folders_pipe.serve(SERVER, app(), fed_folders.server_context(), made["sha256"])


# --- the way in: the listener's WebSocket ------------------------------------------------------------------------
async def socket_in(ws: WebSocket, guard: Any) -> None:
    """`/fed/v1/fold/<ticket>`: from the tailnet or a friend's tunnel (`guard(host)`), with a ticket that has
    not run out, carried to the folder server's socket."""
    host = ws.client.host if ws.client else ""
    t = fed_folders.ticket(str(ws.path_params.get("ticket") or ""))
    if t is None or not await asyncio.to_thread(guard, host) or not peer_link.friends_enabled():
        await ws.close(code=1008)
        return
    if not fed_folders_pipe.reserve(t["peer"]):  # its most at once: calls, pairing and backups keep their room
        await ws.close(code=1013)
        return
    try:
        await _carry_in(ws, t)
    finally:
        fed_folders_pipe.release(t["peer"])


async def _carry_in(ws: WebSocket, t: dict[str, Any]) -> None:
    try:
        sock = await asyncio.to_thread(ensure_server)
        reader, writer = await asyncio.open_unix_connection(sock)
    except (OSError, RuntimeError) as e:
        logger.warning("[Federation] The shared folder server could not be reached: %s", e)
        await ws.close(code=1011)
        return
    await ws.accept()

    async def receive() -> bytes | None:
        try:
            msg = await ws.receive()
        except WebSocketDisconnect:
            return None
        if msg.get("type") == "websocket.disconnect":
            return None
        data = msg.get("bytes")
        return data if data else b""

    await fed_folders_pipe.carry(receive, ws.send_bytes, reader, writer, peer=t["peer"], share=t["share"])
    with contextlib.suppress(Exception):
        await ws.close()


def routes(guard: Any) -> list[Any]:
    """The listener's route for friends' boxes opening a shared folder; `guard(host)` says where it came from."""

    async def route(ws: WebSocket) -> None:
        await socket_in(ws, guard)

    return [WebSocketRoute(fed_folders.FOLD_PATH, route)]


# --- the link's operations ------------------------------------------------------------------------------------
def _op_open(peer: str, args: dict[str, Any], _rec: dict[str, Any]) -> dict[str, Any]:
    said = fed_folders.op_open(peer, args)
    if not said.get("gone"):
        ensure_server()
    return said


peer_link.OPS.update({"fold.list": (fed_folders.op_list, fed_folders.NEED), "fold.open": (_op_open, fed_folders.NEED)})
