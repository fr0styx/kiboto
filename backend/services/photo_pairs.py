"""Photos that belong together in a folder, so the viewer shows them as one.

- raw_jpeg: a RAW file and a JPEG or HEIC with the same name (IMG_0001.CR3 + IMG_0001.JPG);
  the picture browsers show leads.
- live: an Apple Live Photo, a still (HEIC/JPEG) and a short MOV/MP4 with the same name, or, when
  the names differ, the same ContentIdentifier (the still's Apple maker note, the clip's QuickTime
  metadata).
- motion: a Google or Samsung Motion Photo, a JPEG/HEIC with the clip inside it (Google's XMP
  MicroVideoOffset or Container directory, Samsung's MotionPhoto_Data marker).
- burst: photos taken as one burst: the same Apple BurstUUID, or at least three taken within the
  same second by the same camera.

Only a folder's own files are looked at. Reading is bounded: names first; then the first 128 KB
(and for Samsung the last 64 KB) of at most MAX_READ photos, and the metadata of unmatched clips.
Answers are kept while the folder's modification time stays the same.
"""

from __future__ import annotations

import io
import os
import re
import struct
import threading
from collections import defaultdict
from typing import Any

from backend.config import logger
from backend.services import photo_formats

STILL_EXTS = frozenset({".heic", ".heif", ".jpg", ".jpeg"})
CLIP_EXTS = frozenset({".mov", ".mp4"})
MAX_READ = 1000
HEAD = 128 * 1024
TAIL = 64 * 1024
CONTENT_IDENTIFIER = "com.apple.quicktime.content.identifier"  # a Live Photo clip's metadata name
EXIF_ERRORS = (ValueError, KeyError, IndexError, TypeError, AttributeError, ZeroDivisionError, OSError, struct.error)
_CACHE: dict[tuple[str, int, int], dict[str, Any]] = {}
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 64


def _files(folder: str) -> list[str]:
    with os.scandir(folder) as it:
        return sorted(e.path for e in it if not e.name.startswith(".") and e.is_file(follow_symlinks=False))


def _ext(p: str) -> str:
    return photo_formats.ext_of(p)


def _stem(p: str) -> str:
    return os.path.splitext(os.path.basename(p))[0].lower()


def _head(path: str, size: int = HEAD) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(size)
    except OSError:
        return b""


def _tail(path: str, size: int = TAIL) -> tuple[bytes, int]:
    """The last `size` bytes and where they start."""
    try:
        with open(path, "rb") as f:
            end = f.seek(0, os.SEEK_END)
            start = max(0, end - size)
            f.seek(start)
            return f.read(), start
    except OSError:
        return b"", 0


# ---------- what one file says ----------


def _exif_tags(path: str) -> dict[str, Any]:
    import exifread

    try:
        if _ext(path) in (".jpg", ".jpeg"):
            return exifread.process_file(io.BytesIO(_head(path)), details=True, strict=False) or {}
        with open(path, "rb") as f:
            return exifread.process_file(f, details=True, strict=False) or {}
    except EXIF_ERRORS:  # a damaged file just tells nothing
        logger.debug("[Photos] no EXIF in %s", os.path.basename(path), exc_info=True)
        return {}


def _tag(tags: dict[str, Any], name: str) -> str:
    value = tags.get(name)
    return str(getattr(value, "printable", value) or "").strip().strip("\x00").strip() if value is not None else ""


def still_facts(path: str) -> dict[str, str]:
    """ContentIdentifier, BurstUUID, the capture second and the camera of a still."""
    tags = _exif_tags(path)
    return {
        "content_id": _tag(tags, "MakerNote Tag 0x0011"),
        "burst": _tag(tags, "MakerNote Tag 0x000B"),
        "second": _tag(tags, "EXIF DateTimeOriginal"),
        "camera": _tag(tags, "Image Model"),
    }


def _boxes(data: bytes, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack(">I4s", data[pos : pos + 8])
        header = 8
        if size == 1 and pos + 16 <= end:
            size, header = struct.unpack(">Q", data[pos + 8 : pos + 16])[0], 16
        elif size == 0:
            size = end - pos
        if size < header:
            return
        yield typ, pos + header, min(pos + size, end)
        pos += size


def _moov(path: str) -> bytes:
    """A QuickTime file's moov box (where its metadata is), wherever it sits; at most 8 MB."""
    try:
        with open(path, "rb") as f:
            end = f.seek(0, os.SEEK_END)
            pos = 0
            while pos + 8 <= end:
                f.seek(pos)
                size, typ = struct.unpack(">I4s", f.read(8))
                if size == 1:
                    size = struct.unpack(">Q", f.read(8))[0]
                elif size == 0:
                    size = end - pos
                if size < 8:
                    return b""
                if typ == b"moov":
                    f.seek(pos)
                    return f.read(min(size, 8 * 1024 * 1024))
                pos += size
    except (OSError, struct.error):
        logger.debug("[Photos] %s: no movie header", os.path.basename(path), exc_info=True)
    return b""


def clip_content_id(path: str) -> str:
    """The com.apple.quicktime.content.identifier of a Live Photo clip ('' when it has none)."""
    moov = _moov(path)
    if not moov:
        return ""
    for typ, body, end in _boxes(moov, 8, len(moov)):
        if typ != b"meta":
            continue
        names: list[str] = []
        values: dict[int, str] = {}
        for inner, ib, ie in _boxes(moov, body, end):
            if inner == b"keys":
                count = struct.unpack(">I", moov[ib + 4 : ib + 8])[0]
                pos = ib + 8
                for _ in range(min(count, 256)):
                    size = struct.unpack(">I", moov[pos : pos + 4])[0]
                    names.append(moov[pos + 8 : pos + size].decode("utf-8", "replace"))
                    pos += max(size, 8)
            elif inner == b"ilst":
                for item, vb, ve in _boxes(moov, ib, ie):
                    index = struct.unpack(">I", item)[0]
                    for d, db, de in _boxes(moov, vb, ve):
                        if d == b"data":
                            values[index] = moov[db + 8 : de].decode("utf-8", "replace")
        for i, name in enumerate(names, start=1):
            if name == CONTENT_IDENTIFIER and i in values:
                return values[i].strip()
    return ""


_GOOGLE = re.compile(rb'(?:MicroVideoOffset|GCamera:MicroVideoOffset)(?:="|>)(\d+)')
_CONTAINER_VIDEO = re.compile(
    rb'Item:Mime="video/mp4"[^>]*?Item:Length="(\d+)"|Item:Length="(\d+)"[^>]*?Item:Mime="video/mp4"'
)


def motion_offset(path: str) -> int | None:
    """Where the clip inside a Motion Photo starts (None when the photo has none)."""
    size = os.path.getsize(path)
    head = _head(path)
    length = None
    m = _CONTAINER_VIDEO.search(head)
    if m:
        length = int(m.group(1) or m.group(2))
    elif m := _GOOGLE.search(head):
        length = int(m.group(1))
    candidates = [size - length] if length and 0 < length < size else []
    tail, start = _tail(path, 32 * 1024 * 1024 if length is None else TAIL)
    marker = tail.rfind(b"MotionPhoto_Data")
    if marker >= 0:
        candidates.append(start + marker + len(b"MotionPhoto_Data"))
    for found in (tail.find(b"ftypmp4"), tail.find(b"ftypisom"), tail.find(b"ftypmp42")):
        if found >= 4 and length is None:
            candidates.append(start + found - 4)
    for at in candidates:
        with open(path, "rb") as f:
            f.seek(at + 4)
            if f.read(4) == b"ftyp":
                return at
    return None


def is_motion_photo(path: str) -> bool:
    """Whether the photo says it carries a clip (Google's XMP, or Samsung's trailer) and has one."""
    head = _head(path)
    hinted = b"MotionPhoto" in head or b"MicroVideo" in head
    if not hinted:
        tail, _start = _tail(path, 16)
        hinted = tail.endswith(b"SEFT")  # Samsung's trailer, which holds MotionPhoto_Data
    return hinted and motion_offset(path) is not None


# ---------- grouping ----------


def _group(primary: str, members: list[str], kind: str, **extra: Any) -> dict[str, Any]:
    return {"primary": primary, "members": [primary, *[m for m in members if m != primary]], "kind": kind, **extra}


def _by_name(files: list[str]) -> tuple[list[dict[str, Any]], set[str]]:
    stems: dict[str, list[str]] = defaultdict(list)
    for p in files:
        stems[_stem(p)].append(p)
    groups, used = [], set()
    for same in stems.values():
        stills = [p for p in same if _ext(p) in STILL_EXTS]
        raws = [p for p in same if photo_formats.is_raw(p)]
        clips = [p for p in same if _ext(p) in CLIP_EXTS]
        if not stills:
            continue
        primary = next((p for p in stills if _ext(p) in (".jpg", ".jpeg")), stills[0])
        if clips:
            groups.append(_group(primary, [*stills, *raws, clips[0]], "live", video=clips[0], raw=raws))
        elif raws:
            groups.append(_group(primary, [*stills, *raws], "raw_jpeg", raw=raws))
        else:
            continue
        used.update(groups[-1]["members"])
    return groups, used


def _by_facts(files: list[str], used: set[str]) -> list[dict[str, Any]]:
    stills = [p for p in files if _ext(p) in STILL_EXTS and p not in used][:MAX_READ]
    clips = [p for p in files if _ext(p) in CLIP_EXTS and p not in used][:MAX_READ]
    facts = {p: still_facts(p) for p in stills}
    groups: list[dict[str, Any]] = []
    by_id = {f["content_id"]: p for p, f in facts.items() if f["content_id"]}
    for clip in clips if by_id else []:
        cid = clip_content_id(clip)
        if cid and cid in by_id and by_id[cid] not in used:
            groups.append(_group(by_id[cid], [clip], "live", video=clip, raw=[]))
            used.update((by_id[cid], clip))
    for p in stills:
        if p not in used and is_motion_photo(p):
            groups.append(_group(p, [], "motion", video="embedded", raw=[]))
            used.add(p)
    return groups + _bursts(facts, used)


def _bursts(facts: dict[str, dict[str, str]], used: set[str]) -> list[dict[str, Any]]:
    by_uuid: dict[str, list[str]] = defaultdict(list)
    by_second: dict[tuple[str, str], list[str]] = defaultdict(list)
    for p, f in facts.items():
        if p in used:
            continue
        if f["burst"]:
            by_uuid[f["burst"]].append(p)
        elif f["second"]:
            by_second[(f["second"], f["camera"])].append(p)
    found = [sorted(v) for v in by_uuid.values() if len(v) >= 2]
    found += [sorted(v) for v in by_second.values() if len(v) >= 3]
    return [_group(g[0], g, "burst", raw=[]) for g in found]


def pairs(folder: str) -> dict[str, Any]:
    """{groups: [{primary, members, kind, video?, raw?}], files}: the folder's photos that go together."""
    st = os.stat(folder)
    key = (folder, st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        if key in _CACHE:
            return _CACHE[key]
    files = _files(folder)
    groups, used = _by_name(files)
    groups += _by_facts(files, used)
    groups.sort(key=lambda g: g["primary"])
    out = {"groups": groups, "files": len(files)}
    with _CACHE_LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = out
    return out


def motion_source(path: str) -> tuple[str, int, int] | None:
    """(file, start, length) of the clip that goes with a photo: a Live Photo's MOV/MP4 beside it,
    or the clip inside a Motion Photo. None when it has none."""
    folder, name = os.path.split(path)
    stem = os.path.splitext(name)[0].lower()
    for other in _files(folder):
        if _ext(other) in CLIP_EXTS and _stem(other) == stem:
            return other, 0, os.path.getsize(other)
    if _ext(path) in STILL_EXTS:
        facts = still_facts(path)
        if facts["content_id"]:
            for clip in (p for p in _files(folder) if _ext(p) in CLIP_EXTS):
                if clip_content_id(clip) == facts["content_id"]:
                    return clip, 0, os.path.getsize(clip)
        start = motion_offset(path) if is_motion_photo(path) else None
        if start is not None:
            return path, start, os.path.getsize(path) - start
    return None
