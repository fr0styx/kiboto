"""HDR photos (a JPEG with a gain map: Ultra HDR, or ISO 21496-1 as iPhones write since iOS 18) kept
HDR in Photos' small pictures and its viewer, on screens and browsers that show HDR.

Photos asks for it (hdr=1) only where the screen says it shows high dynamic range. A picture made
for it is an Ultra HDR JPEG: its base image is the photo as every other picture of it shows it
(turned upright, made smaller), with the photo's own gain map made smaller the same way beside it,
so a browser that shows no HDR shows the base image. libultrahdr's ultrahdr_app (media_tools, in
Kiboto's image) reads the gain map's numbers from the photo and puts the two images together
again. It runs as Kiboto's own user with no root, on a copy in a folder of its own, through the
one place that runs such tools (vm_tools.run, ADR 0006); the photo itself is only ever read.

What is made is kept with the other thumbnails (thumbs.cache_dir(), trimmed with them), and so is
the note that a photo has no gain map, so each photo is looked at once. A photo on a sleeping
drive is not read for it (the picture Kib's index keeps is shown, as before), nor one in an open
encrypted folder or a cloud folder."""

from __future__ import annotations

import io
import os
import re
import struct
import tempfile
import threading
from typing import Any

from PIL import Image

from backend.config import logger
from backend.services import thumbs

HDR_EXTS = (".jpg", ".jpeg")
HEAD_BYTES = 256 * 1024  # a gain map's markers are in the first segments
MAX_BYTES = 80 * 1024 * 1024  # larger files are left as they are shown today
THUMB_EDGE = 512  # as the index's small picture (photo_thumb.EDGE)
QUALITY = 90
RUN_SECS = 30.0
WAIT_SECS = 5.0  # a picture waits this long for a free slot; then the usual one is shown this time
_slots = threading.BoundedSemaphore(2)
_GM_XMP = b"http://ns.adobe.com/hdr-gain-map/1.0/"
_GM_ISO = b"urn:iso:std:iso:ts:21496:-1"
_CFG_LINE = re.compile(r"--[A-Za-z]+(?: [-+0-9.eE]+){1,3}")
# what reading a broken photo can raise: the tool's ToolError is a RuntimeError, Pillow's are OSError,
# ValueError or its decompression-bomb guard; a damaged MPF list raises struct.error or IndexError
_FAILS = (
    OSError,
    ValueError,
    RuntimeError,
    struct.error,
    IndexError,
    KeyError,
    MemoryError,
    Image.DecompressionBombError,
)
_TURNS = {
    2: "FLIP_LEFT_RIGHT",
    3: "ROTATE_180",
    4: "FLIP_TOP_BOTTOM",
    5: "TRANSPOSE",
    6: "ROTATE_270",
    7: "TRANSVERSE",
    8: "ROTATE_90",
}


def program() -> str:
    """ultrahdr_app when Kiboto's image has it, else "" (no HDR pictures: they look as before)."""
    from backend import media_tools

    return media_tools.program("ultrahdr_app") if media_tools.ultrahdr_version() else ""


def _segments(data: bytes) -> list[tuple[int, int, int]]:
    """(marker, start of its data, its length) of a JPEG's segments before the picture data."""
    out: list[tuple[int, int, int]] = []
    if data[:2] != b"\xff\xd8":
        return out
    at = 2
    while at + 4 <= len(data) and data[at] == 0xFF:
        marker = data[at + 1]
        if marker == 0xDA:  # start of scan: the picture data follows
            break
        length = struct.unpack(">H", data[at + 2 : at + 4])[0]
        out.append((marker, at + 4, length - 2))
        at += 2 + length
    return out


def has_gain_map(head: bytes) -> bool:
    """Whether a JPEG's first segments say it carries a gain map (an MPF list of images, and the
    gain map's XMP or ISO 21496-1 marker)."""
    mpf = gm = False
    for marker, start, length in _segments(head):
        body = head[start : start + length]
        if marker == 0xE2 and body.startswith(b"MPF\x00"):
            mpf = True
        if marker in (0xE1, 0xE2) and (_GM_XMP in body or body.startswith(_GM_ISO)):
            gm = True
    return mpf and gm


def _mp_images(data: bytes) -> list[tuple[int, int]]:
    """(offset, size) in the file of each image the MPF segment lists after the first."""
    for marker, start, length in _segments(data):
        body = data[start : start + length]
        if marker != 0xE2 or not body.startswith(b"MPF\x00") or len(body) < 12:
            continue
        base = start + 4  # offsets count from the MPF's own TIFF header
        tiff = body[4:]
        end = "<" if tiff[:2] == b"II" else ">"
        ifd = struct.unpack(end + "I", tiff[4:8])[0]
        if ifd + 2 > len(tiff):
            return []
        count = struct.unpack(end + "H", tiff[ifd : ifd + 2])[0]
        for n in range(count):
            at = ifd + 2 + 12 * n
            if at + 12 > len(tiff):
                return []
            tag, _kind, size, where = struct.unpack(end + "HHII", tiff[at : at + 12])
            if tag != 0xB002:
                continue
            entries = []
            for e in range(size // 16):
                item = tiff[where + 16 * e : where + 16 * e + 16]
                if len(item) < 16:
                    break
                _attr, length_e, offset_e, _d1, _d2 = struct.unpack(end + "IIIHH", item)
                if offset_e:  # the first image (offset 0) is the photo itself
                    entries.append((base + offset_e, length_e))
            return entries
    return []


def gain_map_of(data: bytes) -> bytes | None:
    """The gain map image of a JPEG with one: the listed image that holds the gain map's metadata."""
    for offset, size in _mp_images(data):
        part = data[offset : offset + size]
        if _is_map(part):
            return part
    return None


def _is_map(part: bytes) -> bool:
    if part[:2] != b"\xff\xd8":
        return False
    for marker, start, length in _segments(part[:HEAD_BYTES]):
        body = part[start : start + length]
        if marker in (0xE1, 0xE2) and (_GM_XMP in body or body.startswith(_GM_ISO)):
            return True
    return False


def _turned(img: Any, turn: int) -> Any:
    name = _TURNS.get(turn)
    return img.transpose(getattr(Image.Transpose, name)) if name else img


def _jpeg(img: Any) -> bytes:
    """JPEG bytes without the photo's colour profile, as every other small picture of it is made
    (thumbs.encode, photo_thumb.encode): its colours look the same as before."""
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=QUALITY)
    return buf.getvalue()


def _parts(data: bytes, gm: bytes, limit: int) -> tuple[bytes, bytes]:
    """The base image and the gain map, both turned upright and made smaller by the same factor."""
    from backend.services import photo_thumb

    base = Image.open(io.BytesIO(data))
    full_w, full_h = base.size
    base.draft("RGB", (limit, limit))
    upright, turn = photo_thumb.upright(base)
    small = upright.convert("RGB")
    small.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    if turn in (5, 6, 7, 8):
        full_w, full_h = full_h, full_w
    gmap = _turned(Image.open(io.BytesIO(gm)), turn)
    gmap = gmap.convert("L" if gmap.mode in ("L", "P", "1") else "RGB")
    size = (
        max(1, round(gmap.width * small.width / full_w)),
        max(1, round(gmap.height * small.height / full_h)),
    )
    return _jpeg(small), _jpeg(gmap.resize(size, Image.Resampling.LANCZOS))


def _config(said: str) -> str:
    """The gain map's numbers as ultrahdr_app's probe printed them, as its configuration file."""
    if "Ultra HDR Image: Yes" not in said:
        return ""
    lines = [line.strip() for line in said.splitlines() if _CFG_LINE.fullmatch(line.strip())]
    return "\n".join(lines) + "\n" if lines else ""


def make(data: bytes, limit: int, run: Any = None) -> bytes | None:
    """An Ultra HDR JPEG of the photo `data` no larger than `limit`, or None (no gain map, no tool,
    or a photo the tool can't read)."""
    prog = program()
    if not prog or not has_gain_map(data[:HEAD_BYTES]):
        return None
    gm = gain_map_of(data)
    if gm is None:
        return None
    if run is None:
        from backend.services import vm_tools

        run = vm_tools.run
    with tempfile.TemporaryDirectory(prefix="kiboto-hdr-") as tmp:
        src, base_p, gm_p, cfg_p, out_p = (os.path.join(tmp, n) for n in ("in.jpg", "b.jpg", "g.jpg", "m.cfg", "o.jpg"))
        with open(src, "wb") as f:
            f.write(data)
        cfg = _config(run([prog, "-m", "1", "-j", src, "-P"], timeout=RUN_SECS))
        if not cfg:
            return None
        base, small_gm = _parts(data, gm, limit)
        for path, body in ((base_p, base), (gm_p, small_gm), (cfg_p, cfg.encode("ascii"))):
            with open(path, "wb") as f:
                f.write(body)
        run([prog, "-m", "0", "-i", base_p, "-g", gm_p, "-f", cfg_p, "-z", out_p], timeout=RUN_SECS)
        with open(out_p, "rb") as f:
            made = f.read()
    return made if made[:2] == b"\xff\xd8" else None


def _paths(path: str, size: int, mtime_ns: int, limit: int) -> tuple[str, str]:
    key = thumbs._key_of(f"{path}|hdr", size, mtime_ns, limit)
    base = os.path.join(thumbs.cache_dir(), key[:2], key)
    return base + ".hdr.jpg", base + ".hdr.none"


def _cached(hit: str, none: str) -> tuple[bytes | None, bool]:
    try:
        with open(hit, "rb") as f:
            return f.read(), True
    except OSError:
        return None, os.path.exists(none)


def _left_alone(path: str) -> bool:
    from backend.fsutil import ENCRYPTED_ROOT
    from backend.services import remote_guard

    if not path.lower().endswith(HDR_EXTS):
        return True
    return os.path.realpath(path).startswith(ENCRYPTED_ROOT + os.sep) or remote_guard.under_remotes(path)


def _read(path: str) -> bytes | None:
    """The photo when its first segments show a gain map, else None (the head alone is read)."""
    with open(path, "rb") as f:
        head = f.read(HEAD_BYTES)
        if not has_gain_map(head):
            return None
        rest = f.read(MAX_BYTES - len(head) + 1)
    data = head + rest
    return data if len(data) <= MAX_BYTES else None


def picture(path: str, size: int, mtime_ns: int, limit: int, asleep: bool = False) -> tuple[bytes | None, bool]:
    """(the HDR picture or None, whether that answer stays: False while the drive sleeps or the
    slots are busy, so the browser asks again later). `size` and `mtime_ns` are the file's as the
    index or a stat knows them; a picture already made is read without touching the photo."""
    if not program() or _left_alone(path):
        return None, True
    hit, none = _paths(path, size, mtime_ns, limit)
    found, known = _cached(hit, none)
    if known:
        return found, True
    if asleep:
        return None, False
    if not _slots.acquire(timeout=WAIT_SECS):
        return None, False
    try:
        data = _read(path)
        made = make(data, limit) if data else None
    except _FAILS as e:  # a photo the tool or Pillow can't read is shown as before, once noted
        logger.info("[Photos] no HDR picture of %s: %s", os.path.basename(path), type(e).__name__)
        made = None
    finally:
        _slots.release()
    thumbs._store(hit if made else none, made or b"")
    return made, True


_INDEX_SQL = """
SELECT f.file_id, f.canonical_path, f.size_bytes, f.mtime_ns, f.backing_dev, f.parent_dir
FROM indexed_files f JOIN photo_assets p ON p.file_id = f.file_id
WHERE f.file_id = ? AND f.parse_status = 'ok' AND {rbac}
"""


def index_picture(file_id: int, principal: Any) -> tuple[bytes | None, bool]:
    """picture() for a photo Kib's index knows, at the index's own size, read as the person (None
    for a photo they may not open). Whether its drive sleeps is asked without waking it."""
    if not program():
        return None, True
    from backend.services import photo_index, photo_library

    rows = photo_index._query(_INDEX_SQL, [int(file_id)], principal)
    if not rows:
        return None, True
    r = rows[0]
    path = r["canonical_path"]
    if _left_alone(path):
        return None, True
    asleep = photo_library.Sleep()(r["backing_dev"] or "", r["parent_dir"] or "")
    return picture(path, int(r["size_bytes"] or 0), int(r["mtime_ns"] or 0), THUMB_EDGE, asleep)
