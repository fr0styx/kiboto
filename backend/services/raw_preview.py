"""The JPEG preview inside a RAW camera file (DNG, Canon, Nikon, Sony, Fujifilm, Olympus, ...).

A RAW file carries, besides the sensor data, ready-made 8-bit JPEG previews the camera made,
usually one at full size (PreviewImage / JpgFromRaw). Browsers and Pillow can't show the sensor
data, so thumbnails and the viewer use the preview that fits: the smallest one at least as large
as asked for, else the largest. Only the file's directories are read, then that one JPEG:

- TIFF-based files (DNG, CR2, NEF, NRW, ARW, SRF, SR2, PEF, SRW, 3FR, IIQ, ERF, ORF, RW2): the
  TIFF directories and their sub-directories; Panasonic's RW2 keeps it in its own JpgFromRaw tag.
- Fujifilm RAF: the header names where the JPEG is.
- Canon CR3 (ISO media boxes): the full-size JPEG track, the PRVW preview and the THMB thumbnail.
- Sigma X3F: the directory at the end of the file lists the JPEG sections.
- Anything else (Minolta MRW, a file laid out unusually): the largest JPEG found in the first
  64 MB of the file, whose markers are walked, so a thumbnail inside another JPEG doesn't count.

A lossless JPEG (the sensor data of a CR2, for one) is never taken: Pillow can't decode it.
"""

import io
import logging
import mmap
import os
import struct
from typing import IO

from backend.services.photo_formats import RAW_EXTS

logger = logging.getLogger("kiboto.raw_preview")
UNKNOWN_ORIENTATION = 0  # the container didn't say: the JPEG's own EXIF tells
SCAN_LIMIT = 64 * 1024 * 1024
_SOF_DECODABLE = {0xC0, 0xC1, 0xC2}
_SOF_OTHER = {0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
_RW2_JPEG = 0x002E
_TIFF_MAGICS = {42, 0x4F52, 0x5352, 0x55}  # TIFF, Olympus ORF (two kinds), Panasonic RW2

_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4, 16: 8}
_INT_FORMATS = {3: "H", 4: "I", 13: "I", 16: "Q"}
_WIDTH, _HEIGHT, _BITS, _COMPRESSION, _ORIENTATION = 256, 257, 258, 259, 274
_STRIP_OFFSETS, _SAMPLES, _STRIP_BYTES, _SUB_IFDS = 273, 277, 279, 330
_JPEG_OFFSET, _JPEG_LENGTH = 513, 514
_JPEG_COMPRESSIONS = {6, 7}
_MAX_IFDS = 32


class _Reader:
    def __init__(self, f: IO[bytes]):
        self.f = f
        f.seek(0)
        head = f.read(8)
        if len(head) < 8 or head[:2] not in (b"II", b"MM"):
            raise ValueError("not a TIFF file")
        self.e = "<" if head[:2] == b"II" else ">"
        if struct.unpack(self.e + "H", head[2:4])[0] not in _TIFF_MAGICS:
            raise ValueError("not a TIFF file")
        self.first = struct.unpack(self.e + "I", head[4:8])[0]

    def ifd(self, offset: int) -> tuple[dict[int, list[int]], int]:
        """The integer tags of one directory, and the offset of the next one (0 at the end)."""
        f, e = self.f, self.e
        f.seek(offset)
        raw = f.read(2)
        if len(raw) < 2:
            raise ValueError("truncated directory")
        tags: dict[int, list[int]] = {}
        for _ in range(min(struct.unpack(e + "H", raw)[0], 1024)):
            entry = f.read(12)
            if len(entry) < 12:
                raise ValueError("truncated directory")
            tag, typ, count, value = struct.unpack(e + "HHI4s", entry)
            if tag == _RW2_JPEG and typ == 7 and count > 4:
                tags[tag] = [struct.unpack(e + "I", value)[0], count]  # the embedded JPEG: offset, length
                continue
            fmt = _INT_FORMATS.get(typ)
            if fmt is None or count > 4096:
                continue
            size = _TYPE_SIZES[typ] * count
            if size > 4:
                here = f.tell()
                f.seek(struct.unpack(e + "I", value)[0])
                value = f.read(size)
                f.seek(here)
            if len(value) >= size:
                tags[tag] = list(struct.unpack(e + fmt * count, value[:size]))
        nxt = f.read(4)
        return tags, (struct.unpack(e + "I", nxt)[0] if len(nxt) == 4 else 0)

    def directories(self) -> list[dict[int, list[int]]]:
        """Every directory: the main chain and their sub-directories, a bounded number."""
        found: list[dict[int, list[int]]] = []
        todo, seen = [self.first], set()
        while todo and len(found) < _MAX_IFDS:
            offset = todo.pop(0)
            if not offset or offset in seen:
                continue
            seen.add(offset)
            tags, nxt = self.ifd(offset)
            found.append(tags)
            todo.extend(tags.get(_SUB_IFDS, []))
            todo.append(nxt)
        return found


def _jpeg_at(tags: dict[int, list[int]]) -> tuple[int, int] | None:
    """(offset, length) of the directory's whole-picture 8-bit JPEG, or None."""
    if _RW2_JPEG in tags:
        return tags[_RW2_JPEG][0], tags[_RW2_JPEG][1]
    if tags.get(_COMPRESSION, [0])[0] not in _JPEG_COMPRESSIONS:
        return None
    if any(b != 8 for b in tags.get(_BITS, [8])) or tags.get(_SAMPLES, [3])[0] not in (1, 3):
        return None
    if _JPEG_OFFSET in tags and _JPEG_LENGTH in tags:
        return tags[_JPEG_OFFSET][0], tags[_JPEG_LENGTH][0]
    offsets, counts = tags.get(_STRIP_OFFSETS, []), tags.get(_STRIP_BYTES, [])
    if len(offsets) == 1 and len(counts) == 1:
        return offsets[0], counts[0]
    return None


def jpeg_size(head: bytes) -> tuple[int, int] | None:
    """(width, height) of a JPEG Pillow can decode, from its frame header; None for a lossless or
    otherwise unusual JPEG, or bytes that are not a JPEG."""
    if not head.startswith(b"\xff\xd8"):
        return None
    i = 2
    while i + 4 <= len(head):
        if head[i] != 0xFF:
            return None
        marker = head[i + 1]
        if marker == 0xFF:
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", head[i + 2 : i + 4])[0]
        if marker in _SOF_DECODABLE and i + 9 <= len(head):
            h, w = struct.unpack(">HH", head[i + 5 : i + 9])
            return (w, h) if w and h else None
        if marker in _SOF_OTHER or marker == 0xDA or length < 2:
            return None
        i += 2 + length
    return None


def _measure(f: IO[bytes], offset: int) -> int | None:
    """The longest side of the JPEG at `offset`, or None when it isn't one Pillow decodes."""
    f.seek(offset)
    size = jpeg_size(f.read(256 * 1024))
    return max(size) if size else None


def _choose(f: IO[bytes], found: list[tuple[int, tuple[int, int]]], limit: int) -> bytes | None:
    """The smallest candidate at least `limit` on its longest side, else the largest."""
    if not found:
        return None
    big_enough = [c for c in found if c[0] >= limit]
    _longest, (offset, length) = min(big_enough) if big_enough else max(found)
    f.seek(offset)
    data = f.read(length)
    return data if data.startswith(b"\xff\xd8") else None


def _candidates(f: IO[bytes], spans: list[tuple[int, int]]) -> list[tuple[int, tuple[int, int]]]:
    out = []
    for offset, length in spans:
        longest = _measure(f, offset) if length > 4 else None
        if longest:
            out.append((longest, (offset, length)))
    return out


def preview(f: IO[bytes], limit: int) -> tuple[bytes, int] | None:
    """The best JPEG preview of a TIFF-based RAW file for a picture `limit` pixels on its longest
    side, and the file's orientation (EXIF numbering, 1 = upright); None when the file has none."""
    reader = _Reader(f)
    dirs = reader.directories()
    orientation = dirs[0].get(_ORIENTATION, [1])[0] if dirs else 1
    spans = [at for at in (_jpeg_at(tags) for tags in dirs) if at]
    data = _choose(f, _candidates(f, spans), limit)
    return None if data is None else (data, orientation)


def _raf(f: IO[bytes]) -> list[tuple[int, int]]:
    f.seek(0)
    head = f.read(100)
    if not head.startswith(b"FUJIFILMCCD-RAW") or len(head) < 92:
        return []
    offset, length = struct.unpack(">II", head[84:92])
    return [(offset, length)] if offset and length else []


def _boxes(f: IO[bytes], start: int, end: int):
    """(type, payload start, box end) of the ISO media boxes between start and end."""
    pos, seen = start, 0
    while pos + 8 <= end and seen < 512:
        seen += 1
        f.seek(pos)
        head = f.read(8)
        if len(head) < 8:
            return
        size, typ = struct.unpack(">I4s", head)
        header = 8
        if size == 1:
            size, header = struct.unpack(">Q", f.read(8))[0], 16
        elif size == 0:
            size = end - pos
        if size < header:
            return
        yield typ, pos + header, min(pos + size, end)
        pos += size


_CR3_UUIDS = {
    bytes.fromhex("85c0b687820f11e08111f4ce462b6a48"),  # Canon's metadata box (holds THMB)
    bytes.fromhex("eaf42b5e1c984b88b9fbb7dc406e4d16"),  # the preview box (holds PRVW)
}


def _jpeg_in_box(f: IO[bytes], start: int, end: int) -> tuple[int, int] | None:
    f.seek(start)
    at = f.read(min(64, end - start)).find(b"\xff\xd8\xff")
    return (start + at, end - start - at) if at >= 0 else None


def _first_sample(f: IO[bytes], stbl: dict[bytes, tuple[int, int]]) -> tuple[int, int] | None:
    """Offset and size of a track's first sample (CR3: the first track is the full-size JPEG)."""
    if b"stsz" not in stbl or not (b"co64" in stbl or b"stco" in stbl):
        return None
    f.seek(stbl[b"stsz"][0] + 4)
    sample_size, count = struct.unpack(">II", f.read(8))
    if not sample_size and count:
        sample_size = struct.unpack(">I", f.read(4))[0]
    wide = b"co64" in stbl
    f.seek(stbl[b"co64" if wide else b"stco"][0] + 8)
    offset = struct.unpack(">Q" if wide else ">I", f.read(8 if wide else 4))[0]
    return (offset, sample_size) if sample_size else None


def _cr3_uuid(f: IO[bytes], body: int, end: int) -> list[tuple[int, int]]:
    """The PRVW preview or THMB thumbnail inside one of Canon's boxes."""
    f.seek(body)
    if f.read(16) not in _CR3_UUIDS:
        return []
    spans: list[tuple[int, int]] = []
    for skip in (16, 24):  # the preview box has 8 more bytes before its PRVW box
        for typ, start, box_end in _boxes(f, body + skip, end):
            if typ in (b"PRVW", b"THMB"):
                at = _jpeg_in_box(f, start, box_end)
                spans += [at] if at else []
        if spans:
            break
    return spans


def _sample_table(f: IO[bytes], start: int, end: int, depth: int = 0) -> dict[bytes, tuple[int, int]]:
    for typ, body, box_end in _boxes(f, start, end):
        if typ in (b"mdia", b"minf") and depth < 3:
            return _sample_table(f, body, box_end, depth + 1)
        if typ == b"stbl":
            return {t: (b, e) for t, b, e in _boxes(f, body, box_end) if t in (b"stsz", b"stco", b"co64")}
    return {}


def _cr3(f: IO[bytes]) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    for typ, body, end in _boxes(f, 0, os.fstat(f.fileno()).st_size):
        if typ == b"uuid":
            spans += _cr3_uuid(f, body, end)
        if typ != b"moov":
            continue
        first_track = True
        for inner, start, inner_end in _boxes(f, body, end):
            if inner == b"uuid":
                spans += _cr3_uuid(f, start, inner_end)
            elif inner == b"trak" and first_track:
                first_track = False  # Canon's first track is the full-size JPEG
                sample = _first_sample(f, _sample_table(f, start, inner_end))
                spans += [sample] if sample else []
    return spans


def _x3f(f: IO[bytes]) -> list[tuple[int, int]]:
    f.seek(0)
    if f.read(4) != b"FOVb":
        return []
    f.seek(-4, os.SEEK_END)
    f.seek(struct.unpack("<I", f.read(4))[0])
    head = f.read(12)
    if len(head) < 12 or head[:4] != b"SECd":
        return []
    count = min(struct.unpack("<I", head[8:12])[0], 256)
    entries = [struct.unpack("<II4s", f.read(12)) for _ in range(count)]
    spans = []
    for offset, length, typ in entries:
        if typ not in (b"IMA2", b"IMAG") or length <= 28:
            continue
        f.seek(offset)
        sec = f.read(28)
        if sec[:4] == b"SECi" and struct.unpack("<I", sec[12:16])[0] == 18:  # format 18: JPEG
            spans.append((offset + 28, length - 28))
    return spans


def _scan(f: IO[bytes]) -> list[tuple[int, int]]:
    """The JPEGs in the first SCAN_LIMIT bytes, found by their start and walked to their end."""
    size = os.fstat(f.fileno()).st_size
    if size < 4:
        return []
    with mmap.mmap(f.fileno(), min(size, SCAN_LIMIT), access=mmap.ACCESS_READ) as m:
        spans: list[tuple[int, int]] = []
        pos, covered = 0, 0
        while len(spans) < 64:
            at = m.find(b"\xff\xd8\xff", pos)
            if at < 0:
                break
            pos = at + 3
            if at < covered:
                continue  # inside a JPEG already found (its EXIF thumbnail)
            if jpeg_size(m[at : at + 256 * 1024]) is None:
                continue
            end = m.find(b"\xff\xd9", _scan_start(m, at))
            if end < 0:
                break
            spans.append((at, end + 2 - at))
            covered = end + 2
        return spans


def _scan_start(m: mmap.mmap, at: int) -> int:
    """Where the compressed data of the JPEG at `at` starts (after its first SOS header)."""
    i = at + 2
    while i + 4 <= len(m):
        marker = m[i + 1]
        length = struct.unpack(">H", m[i + 2 : i + 4])[0]
        if marker == 0xDA:
            return i + 2 + length
        i += 2 + length
    return len(m)


def preview_file(path: str, limit: int) -> tuple[bytes, int] | None:
    """The best embedded JPEG of any RAW file the viewer knows, and its orientation
    (UNKNOWN_ORIENTATION when only the JPEG's own EXIF says); None when it has none."""
    ext = os.path.splitext(path)[1].lower()
    with open(path, "rb") as f:
        if ext == ".dng":
            return preview(f, limit)  # DNG is always TIFF: what its directories say is the answer
        found = None
        if ext == ".raf":
            spans = _raf(f)
        elif ext == ".cr3":
            spans = _cr3(f)
        elif ext == ".x3f":
            spans = _x3f(f)
        else:
            try:
                found = preview(f, limit)
            except (ValueError, struct.error):
                found = None
            spans = []
        if found is not None:
            return found
        data = _choose(f, _candidates(f, spans), limit) if spans else None
        if data is None:
            data = _choose(f, _candidates(f, _scan(f)), limit)
        return None if data is None else (data, UNKNOWN_ORIENTATION)


def is_raw(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in RAW_EXTS


def _jpeg_orientation(data: bytes) -> int:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as img:
            return int(img.getexif().get(0x0112) or 1)
    except (OSError, ValueError, SyntaxError):
        return 1


def _tiff_dimensions(path: str) -> tuple[int, int, int] | None:
    try:
        with open(path, "rb") as f:
            dirs = _Reader(f).directories()
    except (OSError, ValueError, struct.error):
        logger.debug("raw_preview: %s is not TIFF-based", os.path.basename(path))
        return None
    sized = [(t[_WIDTH][0], t[_HEIGHT][0]) for t in dirs if t.get(_WIDTH) and t.get(_HEIGHT)]
    if not sized:
        return None
    w, h = max(sized, key=lambda s: s[0] * s[1])
    return w, h, dirs[0].get(_ORIENTATION, [1])[0]


def dimensions(path: str) -> tuple[int, int, int] | None:
    """(width, height, orientation) of a RAW file as stored: the largest picture its TIFF
    directories describe (the sensor's), else its largest embedded JPEG's."""
    tiff = _tiff_dimensions(path)
    if tiff:
        return tiff
    found = preview_file(path, 1 << 30)
    if not found or not (size := jpeg_size(found[0][: 256 * 1024])):
        return None
    orientation = found[1] or _jpeg_orientation(found[0])
    return size[0], size[1], orientation
