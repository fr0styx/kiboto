"""Turning and mirroring a photo in its file, without losing quality, with an undo for 10 minutes.

How each format is changed:

- JPEG and TIFF: only the EXIF orientation tag changes; the picture data is not touched, so
  nothing is lost however often it is turned. When the file has no such tag one is added: a new
  first directory with the tag is written after the existing EXIF data, the old one is left
  unused, so every offset in the file stays valid (maker notes, the thumbnail, a gain map).
  A tiff:Orientation in the JPEG's embedded XMP is changed with it.
- PNG, lossless WebP, BMP and a GIF of one frame: the pixels are turned and the file written
  again; these formats store pixels exactly, so this loses nothing. Text, colour profile and EXIF
  are kept.
- Everything else (HEIC, AVIF, JPEG XL, lossy WebP, animations, RAW files, SVG) is refused with a
  plain sentence: turning them in place would lose quality or, for HEIC and RAW, means rewriting a
  structure other apps rely on. The viewer can turn them as a non-destructive edit instead
  (photo_xmp, `edit_instead` in the refusal).

The file is replaced in one step (a new file beside it, then renamed over it) and keeps its owner
and permissions. Its modification time always moves on, so thumbnails and copies are made again.
The original bytes are copied to the data folder (streamed, never read whole) for UNDO_SECONDS;
undo puts them back when the file has not changed since. Copies past their time are removed by
the scheduler's sweep even when nobody turns another photo, and the folder is left out of
settings backups. A photo inside an open encrypted folder, or larger than MAX_UNDO_BYTES, is turned
without an undo copy: the original would sit readable outside the encryption (NSEC-3).
"""

from __future__ import annotations

import io
import os
import re
import secrets
import shutil
import struct
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.services import photo_formats

UNDO_SECONDS = 600
MAX_UNDO_BYTES = 64 * 1024 * 1024  # a larger file is still turned, without an undo copy
SWEEP_EVERY_S = 120.0
_last_sweep = [0.0]
_LOCK = threading.Lock()
_ORIENTATION = 0x0112

# EXIF orientation as the linear map that shows the stored picture upright (x right, y down)
_MATRICES = {
    1: ((1, 0), (0, 1)),
    2: ((-1, 0), (0, 1)),
    3: ((-1, 0), (0, -1)),
    4: ((1, 0), (0, -1)),
    5: ((0, 1), (1, 0)),
    6: ((0, -1), (1, 0)),
    7: ((0, -1), (-1, 0)),
    8: ((0, 1), (-1, 0)),
}
_TURN = ((0, -1), (1, 0))  # a quarter turn clockwise
_FLIPS = {"h": ((-1, 0), (0, 1)), "v": ((1, 0), (0, -1))}


class Refused(Exception):
    """A rotation that can't be done; `key` is the srv.* sentence for the person."""

    def __init__(self, key: str, detail: str, edit_instead: bool = False, status: int = 415):
        super().__init__(detail)
        self.key, self.detail, self.edit_instead, self.status = key, detail, edit_instead, status


def _mul(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(2)) for j in range(2)) for i in range(2))


def matrix(orientation: int) -> tuple[tuple[int, int], tuple[int, int]]:
    """The linear map (x right, y down, from the picture's centre) that shows the stored picture
    upright for an EXIF orientation 1-8 (1 for anything else)."""
    return _MATRICES.get(orientation, _MATRICES[1])


def combine(orientation: int, turns: int, flip: str | None) -> int:
    """The orientation that shows the picture as it is shown now, then turned `turns` quarter
    turns clockwise, then mirrored (h: left to right, v: top to bottom)."""
    m = _MATRICES.get(orientation, _MATRICES[1])
    for _ in range(turns % 4):
        m = _mul(_TURN, m)
    if flip:
        m = _mul(_FLIPS[flip], m)
    return next(o for o, mat in _MATRICES.items() if mat == m)


def between(before: int, after: int) -> int:
    """The orientation that turns a picture shown upright by `before` into one shown by `after`
    (what a thumbnail made upright by `before` needs, to show `after`)."""
    a, b = _MATRICES.get(before, _MATRICES[1]), _MATRICES.get(after, _MATRICES[1])
    inverse = tuple(tuple(a[j][i] for j in range(2)) for i in range(2))  # a turn's inverse is its transpose
    m = _mul(b, inverse)
    return next(o for o, mat in _MATRICES.items() if mat == m)


# ---------- the orientation tag in a TIFF structure ----------


def _tiff_header(buf: bytes | bytearray, base: int) -> tuple[str, int]:
    order = bytes(buf[base : base + 2])
    if order not in (b"II", b"MM"):
        raise ValueError("not a TIFF structure")
    e = "<" if order == b"II" else ">"
    if struct.unpack_from(e + "H", buf, base + 2)[0] != 42:
        raise ValueError("not a classic TIFF structure")
    return e, struct.unpack_from(e + "I", buf, base + 4)[0]


def tiff_orientation(buf: bytes | bytearray, base: int = 0) -> tuple[int, int | None]:
    """(orientation, where its value is stored) of the first directory; (1, None) without a tag."""
    e, ifd = _tiff_header(buf, base)
    count = struct.unpack_from(e + "H", buf, base + ifd)[0]
    for i in range(count):
        at = base + ifd + 2 + 12 * i
        tag, typ = struct.unpack_from(e + "HH", buf, at)
        if tag == _ORIENTATION and typ == 3:
            return struct.unpack_from(e + "H", buf, at + 8)[0], at + 8
    return 1, None


def set_tiff_orientation(buf: bytearray, base: int, end: int, value: int) -> bytearray:
    """`buf` with the first directory's orientation set to `value`. The TIFF structure spans
    buf[base:end]; a directory with the tag added is inserted at `end` (the caller fixes the
    lengths of whatever holds the structure)."""
    e, ifd = _tiff_header(buf, base)
    _old, where = tiff_orientation(buf, base)
    if where is not None:
        struct.pack_into(e + "H", buf, where, value)
        return buf
    count = struct.unpack_from(e + "H", buf, base + ifd)[0]
    entries = [bytes(buf[base + ifd + 2 + 12 * i : base + ifd + 14 + 12 * i]) for i in range(count)]
    entries.append(struct.pack(e + "HHI", _ORIENTATION, 3, 1) + struct.pack(e + "H", value) + b"\0\0")
    entries.sort(key=lambda raw: struct.unpack(e + "H", raw[:2])[0])
    nxt = bytes(buf[base + ifd + 2 + 12 * count : base + ifd + 6 + 12 * count])
    pad = b"\0" if (end - base) % 2 else b""
    new_ifd = end - base + len(pad)
    if new_ifd > 0xFFFFFFFF:
        raise ValueError("file too large for a classic TIFF directory")
    block = pad + struct.pack(e + "H", len(entries)) + b"".join(entries) + nxt
    out = buf[:end] + block + buf[end:]
    struct.pack_into(e + "I", out, base + 4, new_ifd)
    return out


# ---------- JPEG ----------


def _segments(data: bytes | bytearray):
    """(marker, start, length) of each JPEG segment before the picture data."""
    i = 2
    while i + 4 <= len(data) and data[i] == 0xFF:
        marker = data[i + 1]
        if marker == 0xDA:
            return
        length = struct.unpack_from(">H", data, i + 2)[0]
        yield marker, i, length
        i += 2 + length


def _exif_segment(data: bytes | bytearray) -> tuple[int, int] | None:
    for marker, start, length in _segments(data):
        if marker == 0xE1 and bytes(data[start + 4 : start + 10]) == b"Exif\0\0":
            return start, length
    return None


def _new_exif(value: int) -> bytes:
    tiff = b"MM\0\x2a\0\0\0\x08" + struct.pack(">H", 1) + struct.pack(">HHIH", _ORIENTATION, 3, 1, value) + b"\0\0"
    body = b"Exif\0\0" + tiff + b"\0\0\0\0"
    return b"\xff\xe1" + struct.pack(">H", len(body) + 2) + body


def _xmp_orientation(data: bytearray, value: int) -> bytearray:
    """tiff:Orientation in the embedded XMP follows (one digit for one digit: no length changes)."""
    for marker, start, length in _segments(data):
        if marker != 0xE1 or bytes(data[start + 4 : start + 33]) != b"http://ns.adobe.com/xap/1.0/\0":
            continue
        seg = bytes(data[start : start + 2 + length])
        fixed = re.sub(rb'(tiff:Orientation(?:="|>))[1-8]', lambda m: m.group(1) + str(value).encode(), seg)
        data[start : start + 2 + length] = fixed
    return data


def rotate_jpeg(data: bytes, turns: int, flip: str | None) -> tuple[bytes, int]:
    buf = bytearray(data)
    if not buf.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    seg = _exif_segment(buf)
    value = combine(1 if seg is None else tiff_orientation(buf, seg[0] + 10)[0], turns, flip)
    return with_orientation(data, value), value


def with_orientation(data: bytes, value: int) -> bytes:
    """The JPEG `data` with its EXIF orientation set to `value` (the picture data untouched)."""
    buf = bytearray(data)
    if not buf.startswith(b"\xff\xd8"):
        raise ValueError("not a JPEG")
    seg = _exif_segment(buf)
    if seg is None:
        at = 2
        first = next(iter(_segments(buf)), None)
        if first and first[0] == 0xE0:  # JFIF first, then EXIF
            at = first[1] + 2 + first[2]
        return bytes(_xmp_orientation(buf[:at] + _new_exif(value) + buf[at:], value))
    start, length = seg
    out = set_tiff_orientation(buf, start + 10, start + 2 + length, value)
    grown = len(out) - len(buf)
    if grown:
        if length + grown > 0xFFFF:
            raise ValueError("the EXIF block is full")
        struct.pack_into(">H", out, start + 2, length + grown)
    return bytes(_xmp_orientation(out, value))


def rotate_tiff(data: bytes, turns: int, flip: str | None) -> tuple[bytes, int]:
    buf = bytearray(data)
    value = combine(tiff_orientation(buf, 0)[0], turns, flip)
    return bytes(set_tiff_orientation(buf, 0, len(buf), value)), value


# ---------- formats whose pixels are written again ----------


def _webp_lossless(head: bytes) -> bool:
    return head[:4] == b"RIFF" and head[8:12] == b"WEBP" and b"VP8L" in head and b"VP8 " not in head


def _turn_pixels(img: Any, turns: int, flip: str | None) -> Any:
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(img)  # a stored orientation is applied first, then dropped
    for _ in range(turns % 4):
        img = img.transpose(Image.Transpose.ROTATE_270)
    if flip:
        img = img.transpose(Image.Transpose.FLIP_LEFT_RIGHT if flip == "h" else Image.Transpose.FLIP_TOP_BOTTOM)
    return img


def _save_args(img: Any, fmt: str, info: dict[Any, Any], text: dict[str, str]) -> dict[str, Any]:
    from PIL import PngImagePlugin

    args: dict[str, Any] = {"format": fmt}
    for key in ("icc_profile", "dpi", "transparency"):
        if info.get(key) is not None:
            args[key] = info[key]
    exif = img.getexif()
    if len(exif) and fmt in ("PNG", "WEBP"):
        args["exif"] = exif.tobytes()
    if fmt == "PNG":
        chunks = PngImagePlugin.PngInfo()
        for k, v in text.items():
            chunks.add_itxt(k, v)
        args["pnginfo"] = chunks
    elif fmt == "WEBP":
        args.update(lossless=True, exact=True, quality=100, method=4)
    return args


def rotate_pixels(path: str, turns: int, flip: str | None) -> bytes:
    from PIL import Image

    with Image.open(path) as img:
        fmt = (img.format or "").upper()
        if getattr(img, "n_frames", 1) > 1:
            raise Refused("photo_rotate_animated", "Animated pictures can't be turned in the file.", True)
        info = dict(img.info)
        img.load()
        text = dict(getattr(img, "text", None) or {})
        turned = _turn_pixels(img, turns, flip)
    buf = io.BytesIO()
    turned.save(buf, **_save_args(turned, fmt, info, text))
    return buf.getvalue()


def method_for(path: str) -> str:
    """'tag' (the orientation tag), 'pixels' (written again losslessly) or raises Refused."""
    ext = photo_formats.ext_of(path)
    if ext in (".jpg", ".jpeg", ".tif", ".tiff"):
        return "tag"
    if ext in (".png", ".bmp", ".gif"):
        return "pixels"
    if ext == ".webp":
        with open(path, "rb") as f:
            head = f.read(4096)
        if b"ANIM" in head:
            raise Refused("photo_rotate_animated", "Animated pictures can't be turned in the file.", True)
        if _webp_lossless(head):
            return "pixels"
        raise Refused("photo_rotate_lossy", "This picture would lose quality if turned in the file.", True)
    if ext in photo_formats.RAW_EXTS or ext in (".heic", ".heif", ".avif", ".jxl"):
        raise Refused(
            "photo_rotate_kept", "This kind of photo can't be turned in its file without losing something.", True
        )
    raise Refused("photo_rotate_not_picture", "This file can't be turned.")


def new_bytes(path: str, turns: int, flip: str | None) -> tuple[bytes, int | None, str]:
    """The file's new content, the new orientation (None when pixels were turned) and the method."""
    method = method_for(path)
    if method == "pixels":
        return rotate_pixels(path, turns, flip), None, method
    with open(path, "rb") as f:
        data = f.read()
    try:
        if photo_formats.ext_of(path) in (".jpg", ".jpeg"):
            out, value = rotate_jpeg(data, turns, flip)
        else:
            out, value = rotate_tiff(data, turns, flip)
    except (ValueError, struct.error) as e:
        logger.info("[Photos] %s can't be turned by its tag: %s", os.path.basename(path), e)
        raise Refused("photo_rotate_damaged", "This photo's file can't be changed safely.", True) from e
    return out, value, method


# ---------- writing the file and undo ----------


def replace_file(path: str, data: bytes, before: os.stat_result) -> os.stat_result:
    """Puts `data` in place of the file in one step, with its owner and permissions; its
    modification time always moves on (caches are keyed by it)."""
    from backend import owned

    folder, name = os.path.split(path)
    tmp = os.path.join(folder, f".{name}.kiboto-{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, before.st_mode & 0o7777)
        # the time moves on before the owner is given back: setting it later is refused on a
        # file the web process no longer owns
        st = os.stat(tmp)
        if st.st_mtime_ns <= before.st_mtime_ns:
            os.utime(tmp, ns=(st.st_atime_ns, before.st_mtime_ns + 1_000_000))
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    owned.like_before(path, before)
    return os.stat(path)


def _undo_dir() -> str:
    return os.path.join(config.DATA_DIR, "photo_undo")


def _index_file() -> str:
    return os.path.join(_undo_dir(), "index.json")


def _load() -> dict[str, Any]:
    from backend.fsutil import read_json

    data = read_json(_index_file(), {})
    return data if isinstance(data, dict) else {}


def _save(data: dict[str, Any]) -> None:
    from backend.fsutil import atomic_write_json

    atomic_write_json(_index_file(), data)


def _blob(token: str) -> str:
    return os.path.join(_undo_dir(), f"{token}.bin")


def _expire(data: dict[str, Any], now: float) -> dict[str, Any]:
    for token in [t for t, e in data.items() if not isinstance(e, dict) or e.get("expires", 0) < now]:
        data.pop(token, None)
        if os.path.exists(_blob(token)):
            os.remove(_blob(token))
    return data


def _orphans(data: dict[str, Any], now: float) -> int:
    """Removes copies the index doesn't name once they are older than UNDO_SECONDS (a turn that
    failed half-way, or stopped by a restart)."""
    gone = 0
    try:
        names = os.listdir(_undo_dir())
    except OSError:
        return 0
    for name in names:
        token, ext = os.path.splitext(name)
        if ext != ".bin" or token in data:
            continue
        try:
            if now - os.stat(_blob(token)).st_mtime > UNDO_SECONDS:
                os.remove(_blob(token))
                gone += 1
        except OSError:
            logger.debug("[Photos] undo copy %s already gone", token, exc_info=True)
    return gone


def sweep(now: float | None = None, force: bool = False) -> int:
    """Removes undo copies past their time, whether or not anyone turns a photo again; returns how
    many went. At most once every SWEEP_EVERY_S unless forced."""
    now = time.time() if now is None else now
    if not force and now - _last_sweep[0] < SWEEP_EVERY_S:
        return 0
    _last_sweep[0] = now
    if not os.path.isdir(_undo_dir()):
        return 0
    with _LOCK:
        data = _load()
        before = len(data)
        _expire(data, now)
        if len(data) != before:
            _save(data)
        return before - len(data) + _orphans(data, now)


def stash(path: str, before: os.stat_result) -> str | None:
    """Copies the photo as it is now into the undo folder, before it is changed; returns the copy's
    token, or None when no undo is kept (too large, or inside an encrypted folder)."""
    from backend.encrypted_places import inside_encrypted

    if before.st_size > MAX_UNDO_BYTES or inside_encrypted(path):
        return None
    token = secrets.token_urlsafe(12)
    os.makedirs(_undo_dir(), mode=0o700, exist_ok=True)
    try:
        shutil.copyfile(path, _blob(token))
    except OSError:
        drop_stash(token)
        raise
    return token


def drop_stash(token: str | None) -> None:
    """Removes a copy that was not needed after all (the turn failed)."""
    if token and os.path.exists(_blob(token)):
        os.remove(_blob(token))


def keep_undo(token: str, path: str, after: os.stat_result, user: str, also: list[str] | None = None) -> dict[str, Any]:
    """Names the stashed copy in the index for UNDO_SECONDS; returns {token, expires}. `also`: the
    tokens of changes undone with it (the turn of a RAW + JPEG pair's RAW, in its sidecar)."""
    entry: dict[str, Any] = {"path": path, "user": user, "size": after.st_size, "mtime_ns": after.st_mtime_ns}
    if also:
        entry["also"] = list(also)
    return keep_entry(token, entry)


def keep_entry(token: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Names a stashed copy (its kind, path and user in `entry`) for UNDO_SECONDS; {token, expires}."""
    now = time.time()
    entry = {**entry, "expires": now + UNDO_SECONDS}
    with _LOCK:
        data = _expire(_load(), now)
        data[token] = entry
        _save(data)
    return {"token": token, "expires": int(entry["expires"])}


def stash_bytes(data: bytes) -> str:
    """Keeps small bytes (a sidecar as it was) in the undo folder; returns their token."""
    token = secrets.token_urlsafe(12)
    os.makedirs(_undo_dir(), mode=0o700, exist_ok=True)
    with open(_blob(token), "wb") as f:
        f.write(data)
    return token


def linked(token: str) -> list[str]:
    """The tokens of the changes undone together with `token` (none when it is unknown)."""
    with _LOCK:
        entry = _load().get(token)
    return [str(t) for t in entry.get("also", [])] if isinstance(entry, dict) else []


def settle(token: str, path: str | None, user: str, kind: str, fn: Any) -> Any:
    """Undoes a change of `kind` that is not the file's own (a sidecar's): runs fn(entry, copy) with
    the stashed copy's path ("" when none was kept) under the undo lock; once it succeeds, the
    change can't be undone again. `path` None: a change linked to another one (keep_undo's
    `also`), whose own path the entry names. Raises Refused like undo()."""
    with _LOCK:
        data = _expire(_load(), time.time())
        entry = data.get(token)
        if not isinstance(entry, dict) or entry.get("user") != user or entry.get("kind") != kind:
            raise Refused("photo_undo_gone", "This change can no longer be undone.", status=404)
        if path is not None and entry.get("path") != path:
            raise Refused("photo_undo_gone", "This change can no longer be undone.", status=404)
        out = fn(entry, _blob(token) if os.path.exists(_blob(token)) else "")
        data.pop(token, None)
        drop_stash(token)
        _save(data)
    return out


def undo(path: str, token: str, user: str) -> os.stat_result:
    """Puts the original back. Raises Refused when the token is unknown, expired, someone else's,
    or the file changed since it was turned."""
    with _LOCK:
        data = _expire(_load(), time.time())
        entry = data.get(token)
        if not entry or entry.get("path") != path or entry.get("user") != user or entry.get("kind", "file") != "file":
            # a sidecar's turn (kind "sidecar") is never put back over the photo itself
            raise Refused("photo_undo_gone", "This change can no longer be undone.", status=404)
        st = os.stat(path)
        if (st.st_size, st.st_mtime_ns) != (entry["size"], entry["mtime_ns"]):
            raise Refused(
                "photo_undo_changed", "The file changed since it was turned, so it was left as it is.", status=409
            )
        with open(_blob(token), "rb") as f:
            original = f.read()  # at most MAX_UNDO_BYTES
        after = replace_file(path, original, st)
        data.pop(token, None)
        os.remove(_blob(token))
        _save(data)
    return after
