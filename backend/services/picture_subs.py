"""Picture subtitles in files beside a film, for the player to draw in the page.

The page draws Blu-ray PGS with libpgs-js (frontend/vendor/libpgs). A .sup file is PGS already and
goes to the page as it is. libpgs draws nothing else, so a DVD VobSub (.idx with its .sub) is read
with the FFmpeg Kiboto already has (PyAV: FFmpeg's vobsub demuxer and DVD subtitle decoder, as the
converter's burner reads picture tracks) and written out as PGS: for each subtitle one display set
(its picture, its four colours and where it sits) and an empty one where it ends. The result is made
when the player asks and kept nowhere.
"""

from __future__ import annotations

import logging
import os
import re
import struct
from typing import Any

from backend.logging_config import one_line

logger = logging.getLogger("kiboto.picture_subs")

MAX_SUB_BYTES = 256 * 1024 * 1024  # a whole film's DVD subtitles are a few MB to some tens
MAX_SUBTITLES = 20000
DEFAULT_SHOW_S = 5.0  # a subtitle that says nothing of its end stays this long (or to the next one)
_SIZE = re.compile(rb"size:\s*(\d+)\s*x\s*(\d+)", re.I)
_MAX_RUN = 0x3FFF  # the longest run one PGS code holds
_MAX_SEGMENT = 0xFFFF
_PCS, _WDS, _PDS, _ODS, _END = 0x16, 0x17, 0x14, 0x15, 0x80
_RUNS = re.compile(rb"(.)\1*", re.S)


class Unreadable(ValueError):
    """The VobSub files can't be read (missing .sub, too large, not VobSub, no such track)."""


# --- writing PGS -------------------------------------------------------------------------------


def _segment(kind: int, pts: int, body: bytes) -> bytes:
    return b"PG" + struct.pack(">IIBH", pts & 0xFFFFFFFF, 0, kind, len(body)) + body


def rle_row(row: bytes) -> bytes:
    """One line of palette indices in PGS's run-length code, ended by its end-of-line mark."""
    out = bytearray()
    for m in _RUNS.finditer(row):
        value, left = m.group(1)[0], m.end() - m.start()
        while left:
            n = min(left, _MAX_RUN)
            left -= n
            if value and n < 3:
                out += bytes((value,)) * n  # one or two plain pixels are shorter as they are
            elif value == 0:
                out += bytes((0, n)) if n < 64 else bytes((0, 0x40 | n >> 8, n & 0xFF))
            else:
                out += bytes((0, 0x80 | n, value)) if n < 64 else bytes((0, 0xC0 | n >> 8, n & 0xFF, value))
    return bytes(out + b"\x00\x00")


def rle(indices: bytes, width: int, height: int, stride: int) -> bytes:
    return b"".join(rle_row(indices[y * stride : y * stride + width]) for y in range(height))


def ycrcb(rgba: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """An RGBA colour as PGS's Y, Cr, Cb and alpha, full range BT.601 (what libpgs turns back into RGB)."""
    r, g, b, a = rgba

    def clip(v: float) -> int:
        return max(0, min(255, round(v)))

    y = clip(0.299 * r + 0.587 * g + 0.114 * b)
    cr = clip(128 + 0.5 * r - 0.418688 * g - 0.081312 * b)
    cb = clip(128 - 0.168736 * r - 0.331264 * g + 0.5 * b)
    return y, cr, cb, a


def display_set(pts: int, number: int, size: tuple[int, int], pic: dict[str, Any] | None) -> bytes:
    """One PGS display set at `pts` (90 kHz): the picture `pic` {x, y, w, h, indices, stride, colours},
    or with None an empty screen."""
    width, height = size
    head = struct.pack(">HHBHB", width, height, 0x10, number & 0xFFFF, 0x80 if pic else 0x00)
    if pic is None:
        return _segment(_PCS, pts, head + b"\x00\x00\x00") + _segment(_WDS, pts, b"\x00") + _segment(_END, pts, b"")
    x, y, w, h = pic["x"], pic["y"], pic["w"], pic["h"]
    out = _segment(_PCS, pts, head + b"\x00\x00\x01" + struct.pack(">HBBHH", 0, 0, 0, x, y))
    out += _segment(_WDS, pts, b"\x01" + struct.pack(">BHHHH", 0, x, y, w, h))
    entries = b"".join(bytes((i, *ycrcb(c))) for i, c in enumerate(pic["colours"][:256]))
    out += _segment(_PDS, pts, b"\x00\x00" + entries)
    data = rle(pic["indices"], w, h, pic["stride"])
    first = struct.pack(">I", len(data) + 4)[1:] + struct.pack(">HH", w, h)  # length counts width and height
    room = _MAX_SEGMENT - 4
    pieces = [first + data[: room - len(first)]]
    rest = data[room - len(first) :]
    while rest:
        pieces.append(rest[:room])
        rest = rest[room:]
    for i, piece in enumerate(pieces):
        flags = (0x80 if i == 0 else 0) | (0x40 if i == len(pieces) - 1 else 0)
        out += _segment(_ODS, pts, struct.pack(">HBB", 0, 0, flags) + piece)
    return out + _segment(_END, pts, b"")


def write_pgs(subs: list[dict[str, Any]], size: tuple[int, int]) -> bytes:
    """A .sup from [{start, end (seconds), x, y, w, h, indices, stride, colours}], in time order."""
    out = bytearray()
    number = 0
    for i, s in enumerate(subs):
        end = s["end"]
        if i + 1 < len(subs):
            end = min(end, subs[i + 1]["start"])  # one picture at a time, as a DVD shows them
        if end <= s["start"]:
            continue
        out += display_set(round(s["start"] * 90000), number, size, s)
        out += display_set(round(end * 90000), number + 1, size, None)
        number += 2
    return bytes(out)


# --- reading VobSub ----------------------------------------------------------------------------


def _colours(rect: Any, spu: list | None) -> list[tuple[int, int, int, int]]:
    """A rectangle's colours by palette index: its own palette plane when PyAV lists one, else the
    four the subtitle packet picks (picture_palette.spu_info); index 0 transparent without either."""
    planes = list(rect.planes)
    if len(planes) > 1:
        pal = bytes(planes[1]).ljust(1024, b"\x00")[:1024]
        # ffmpeg keeps each colour as a native-endian 0xAARRGGBB word: B, G, R, A in memory
        return [(pal[i + 2], pal[i + 1], pal[i], pal[i + 3]) for i in range(0, 1024, 4)]
    return list(spu) if spu else [(0, 0, 0, 0), (255, 255, 255, 255), (0, 0, 0, 255), (128, 128, 128, 255)]


def _sub_file(idx: str) -> str:
    stem = os.path.splitext(idx)[0]
    folder = os.path.dirname(idx) or "."
    wanted = os.path.basename(stem).lower() + ".sub"
    for name in os.listdir(folder):
        if name.lower() == wanted:
            return os.path.join(folder, name)
    raise Unreadable("no .sub beside the .idx")


def _canvas(extradata: bytes) -> tuple[int, int]:
    m = _SIZE.search(extradata)
    return (int(m.group(1)), int(m.group(2))) if m else (720, 576)


def vobsub_to_pgs(idx: str, track: int = 0) -> bytes:
    """The subtitles of track `track` of a VobSub .idx (with its .sub) as a PGS .sup."""
    import av
    from av.error import FFmpegError
    from av.subtitles.subtitle import BitmapSubtitle

    from backend.services import picture_palette

    if os.path.getsize(_sub_file(idx)) > MAX_SUB_BYTES:
        raise Unreadable("the .sub is too large")
    try:
        container = av.open(idx, "r", format="vobsub")
    except (FFmpegError, OSError) as e:
        raise Unreadable("not a VobSub index") from e
    with container:
        streams = list(container.streams.subtitles)
        if not 0 <= track < len(streams):
            raise Unreadable("no such track")
        stream = streams[track]
        extradata = bytes(getattr(stream.codec_context, "extradata", None) or b"")
        size = _canvas(extradata)
        dvd = picture_palette.vobsub_palette(extradata)
        subs: list[dict[str, Any]] = []
        for packet in container.demux(stream):
            if len(subs) >= MAX_SUBTITLES:
                break
            if packet.pts is None:
                continue
            spu, stop = picture_palette.spu_info(bytes(packet), dvd)
            start = float(packet.pts * packet.time_base)
            try:
                rects = [r for r in stream.decode(packet) if isinstance(r, BitmapSubtitle) and r.width and r.height]
            except FFmpegError:
                logger.debug("Unreadable DVD subtitle in %s", one_line(idx), exc_info=True)
                continue
            if not rects:
                continue
            r = rects[0]  # a DVD subtitle is one picture
            w, h = int(r.width), int(r.height)
            indices = bytes(list(r.planes)[0])
            subs.append(
                {
                    "start": start,
                    "end": start + (stop if stop else DEFAULT_SHOW_S),
                    "x": int(r.x),
                    "y": int(r.y),
                    "w": w,
                    "h": h,
                    "indices": indices,
                    "stride": len(indices) // h if h else w,
                    "colours": _colours(r, spu),
                }
            )
    subs.sort(key=lambda s: s["start"])
    return write_pgs(subs, size)
