"""HDR photos (a JPEG with a gain map: Ultra HDR, or ISO 21496-1 as iPhones write since iOS 18; and
an iPhone's HEIC with Apple's gain map) kept HDR in Photos' small pictures and its viewer, on screens
and browsers that show HDR.

Photos asks for it (hdr=1) only where the screen says it shows high dynamic range. A picture made
for it is an Ultra HDR JPEG: its base image is the photo as every other picture of it shows it
(turned upright, made smaller), with the photo's own gain map made smaller the same way beside it,
so a browser that shows no HDR shows the base image. libultrahdr's ultrahdr_app (media_tools, in
Kiboto's image) reads the gain map's numbers from the photo and puts the two images together
again. An iPhone's HEIC keeps its gain map as an extra picture beside the photo (read with
pillow-heif, which Kiboto has for HEIC already) and says how much brighter it may go in the
photo's Apple maker note; its gain map is turned into Ultra HDR's form (the same brightness, on a
log scale) and the two are put together the same way. It runs as Kiboto's own user with no root, on a copy in a folder of its own, through the
one place that runs such tools (vm_tools.run, ADR 0006); the photo itself is only ever read.

What is made is kept with the other thumbnails (thumbs.cache_dir(), trimmed with them), and so is
the note that a photo has no gain map, so each photo is looked at once. A photo on a sleeping
drive is not read for it (the picture Kib's index keeps is shown, as before), nor one in an open
encrypted folder or a cloud folder."""

from __future__ import annotations

import io
import math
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
HEIF_EXTS = (".heic", ".heif")
APPLE_GAIN_MAP = "urn:com:apple:photo:2020:aux:hdrgainmap"  # the extra picture's kind in an iPhone's HEIC
_APPLE_URN = APPLE_GAIN_MAP.encode("ascii")
MIN_HEADROOM = 1.05  # a photo that may go less than this much brighter is shown as before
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


def _runner(run: Any) -> Any:
    if run is not None:
        return run
    from backend.services import vm_tools

    return vm_tools.run


def make(data: bytes, limit: int, run: Any = None) -> bytes | None:
    """An Ultra HDR JPEG of the photo `data` (a JPEG, or an iPhone's HEIC) no larger than `limit`, or
    None (no gain map, no tool, or a photo the tool can't read)."""
    prog = program()
    if prog and is_heif(data):
        parts = heif_parts(data, limit)
        return _join(prog, _runner(run), *parts) if parts else None
    if not prog or not has_gain_map(data[:HEAD_BYTES]):
        return None
    gm = gain_map_of(data)
    if gm is None:
        return None
    run = _runner(run)
    with tempfile.TemporaryDirectory(prefix="kiboto-hdr-") as tmp:
        src = os.path.join(tmp, "in.jpg")
        with open(src, "wb") as f:
            f.write(data)
        cfg = _config(run([prog, "-m", "1", "-j", src, "-P"], timeout=RUN_SECS))
    if not cfg:
        return None
    return _join(prog, run, *_parts(data, gm, limit), cfg)


def _join(prog: str, run: Any, base: bytes, small_gm: bytes, cfg: str) -> bytes | None:
    """The base image and the gain map (both JPEG) put together with the gain map's numbers `cfg`."""
    with tempfile.TemporaryDirectory(prefix="kiboto-hdr-") as tmp:
        base_p, gm_p, cfg_p, out_p = (os.path.join(tmp, n) for n in ("b.jpg", "g.jpg", "m.cfg", "o.jpg"))
        for path, body in ((base_p, base), (gm_p, small_gm), (cfg_p, cfg.encode("ascii"))):
            with open(path, "wb") as f:
                f.write(body)
        run([prog, "-m", "0", "-i", base_p, "-g", gm_p, "-f", cfg_p, "-z", out_p], timeout=RUN_SECS)
        with open(out_p, "rb") as f:
            made = f.read()
    return made if made[:2] == b"\xff\xd8" else None


# ---------- an iPhone's HEIC ----------


def is_heif(data: bytes) -> bool:
    """Whether `data` is a HEIF file (HEIC): its first box is "ftyp"."""
    return data[4:8] == b"ftyp"


def _maker_note(exif: bytes | None) -> bytes:
    """The photo's maker note (EXIF tag 0x927C) from its EXIF bytes, or b""."""
    if not exif:
        return b""
    info = Image.Exif()
    try:
        info.load(exif)
    except (SyntaxError, ValueError, OSError, struct.error):  # EXIF Pillow can't read: no maker note
        return b""
    note = info.get_ifd(0x8769).get(0x927C)
    return note if isinstance(note, bytes) else b""


def _apple_tags(note: bytes) -> dict[int, float]:
    """Tags 0x21 and 0x30 of an Apple maker note ("Apple iOS", a version, the byte order, then a list
    of tags whose values sit at offsets from the note's start), as numbers."""
    if not note.startswith(b"Apple iOS\x00") or len(note) < 16:
        return {}
    end = "<" if note[12:14] == b"II" else ">"
    count = struct.unpack(end + "H", note[14:16])[0]
    out: dict[int, float] = {}
    for n in range(min(count, 256)):
        at = 16 + 12 * n
        if at + 12 > len(note):
            break
        tag, kind, cnt, raw = struct.unpack(end + "HHI4s", note[at : at + 12])
        if tag not in (0x21, 0x30) or cnt != 1:
            continue
        if kind in (5, 10):  # a fraction (signed or not), kept at an offset
            where = struct.unpack(end + "I", raw)[0]
            if where + 8 > len(note):
                continue
            num, den = struct.unpack(end + ("ii" if kind == 10 else "II"), note[where : where + 8])
            if den:
                out[tag] = num / den
        elif kind == 11:  # a float, kept in place
            out[tag] = struct.unpack(end + "f", raw)[0]
    return out


def apple_headroom(exif: bytes | None) -> float:
    """How much brighter than white the photo may go (1: not at all), from the two numbers an iPhone
    writes in its maker note for that (Apple's published formula); 0 when the note has neither."""
    tags = _apple_tags(_maker_note(exif))
    if 0x21 not in tags or 0x30 not in tags:
        return 0.0
    m33, m48 = tags[0x21], tags[0x30]
    if m33 < 1.0:
        stops = -20.0 * m48 + 1.8 if m48 <= 0.01 else -0.101 * m48 + 1.601
    else:
        stops = -70.0 * m48 + 3.0 if m48 <= 0.01 else -0.303 * m48 + 2.303
    return 2.0 ** max(stops, 0.0)


def apple_lut(headroom: float) -> list[int]:
    """Apple's gain map value (sRGB-encoded, the share of the headroom to add) → Ultra HDR's (log2
    of the brightening over log2 of the headroom): the same brightness for each of the 256 values."""
    top = math.log2(headroom)
    out = []
    for v in range(256):
        x = v / 255
        lin = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
        out.append(min(255, max(0, round(255 * math.log2(1 + (headroom - 1) * lin) / top))))
    return out


def apple_config(headroom: float) -> str:
    """The gain map's numbers in ultrahdr_app's configuration form for an iPhone's gain map."""
    h = f"{headroom:.4f}"
    return (
        f"--maxContentBoost {h}\n--minContentBoost 1\n--gamma 1\n--offsetSdr 0\n--offsetHdr 0\n"
        f"--hdrCapacityMin 1\n--hdrCapacityMax {h}\n"
    )


def heif_parts(data: bytes, limit: int) -> tuple[bytes, bytes, str] | None:
    """The base image and Ultra HDR's form of the gain map (both JPEG, made smaller by the same
    factor) and their numbers, for an iPhone's HEIC with a gain map; None for any other HEIC. The
    photo comes out of pillow-heif upright; a gain map that does not stand the same way is left."""
    import pillow_heif

    heif = pillow_heif.open_heif(io.BytesIO(data))
    ids = (heif.info.get("aux") or {}).get(APPLE_GAIN_MAP) or []
    headroom = apple_headroom(heif.info.get("exif")) if ids else 0.0
    if headroom < MIN_HEADROOM:
        return None
    base = heif.to_pillow().convert("RGB")
    gmap = heif.get_aux_image(ids[0]).to_pillow().convert("L")
    if (gmap.width > gmap.height) != (base.width > base.height) and gmap.width != gmap.height:
        return None
    full_w, full_h = base.size
    base.thumbnail((limit, limit), Image.Resampling.LANCZOS)
    size = (max(1, round(gmap.width * base.width / full_w)), max(1, round(gmap.height * base.height / full_h)))
    gmap = gmap.point(apple_lut(headroom)).resize(size, Image.Resampling.LANCZOS)
    return _jpeg(base), _jpeg(gmap), apple_config(headroom)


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
    from backend.encrypted_places import inside_encrypted
    from backend.services import remote_guard

    if not path.lower().endswith(HDR_EXTS + HEIF_EXTS):
        return True
    return inside_encrypted(path) or remote_guard.under_remotes(path)


def _read(path: str) -> bytes | None:
    """The photo when its first segments (a HEIC's first boxes) show a gain map, else None (the head
    alone is read)."""
    heic = path.lower().endswith(HEIF_EXTS)
    with open(path, "rb") as f:
        head = f.read(HEAD_BYTES)
        if not (is_heif(head) and _APPLE_URN in head if heic else has_gain_map(head)):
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
