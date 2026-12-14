"""The colours of picture subtitles (Blu-ray PGS, DVD VobSub), read from the track itself.

ffmpeg decodes a picture subtitle into palette indices plus a palette, but PyAV (19) hands over
only the indices: the palette sits in a plane PyAV does not list. So the burner (video_pipeline.py)
reads the colours the way ffmpeg's decoders do:

- PGS: each display set carries palette segments (an id, then index, Y, Cr, Cb, alpha per entry)
  and a presentation segment naming the palette to use; a new epoch starts with no palettes.
  YCbCr is studio range, BT.709 above 576 lines and BT.601 at or below (as pgssubdec.c).
- VobSub: the track's header lists 16 RGB colours ("palette: rrggbb, ..."); each subtitle picks
  four of them and their transparency (SPU commands 0x03 and 0x04); pixel value i is colour i.
"""

from __future__ import annotations

import re

RGBA = tuple[int, int, int, int]
_PALETTE_LINE = re.compile(rb"palette:\s*([0-9a-fA-F, \t]+)")


def _clip(v: float) -> int:
    return max(0, min(255, round(v)))


def ycbcr_rgba(y: int, cr: int, cb: int, alpha: int, hd: bool) -> RGBA:
    """A studio-range YCbCr colour as RGBA."""
    yy = 1.164 * (y - 16)
    cr, cb = cr - 128, cb - 128
    if hd:  # BT.709
        r, g, b = yy + 1.793 * cr, yy - 0.213 * cb - 0.533 * cr, yy + 2.112 * cb
    else:  # BT.601
        r, g, b = yy + 1.596 * cr, yy - 0.392 * cb - 0.813 * cr, yy + 2.017 * cb
    return _clip(r), _clip(g), _clip(b), alpha


def _segments(data: bytes):
    pos = 0
    while pos + 3 <= len(data):
        kind, size = data[pos], int.from_bytes(data[pos + 1 : pos + 3], "big")
        yield kind, data[pos + 3 : pos + 3 + size]
        pos += 3 + size


class PgsPalettes:
    """The palettes a PGS track has defined so far, and the one its latest display set uses."""

    def __init__(self) -> None:
        self.palettes: dict[int, dict[int, RGBA]] = {}
        self.current = 0
        self.size = (0, 0)  # the picture the display sets are drawn for

    def packet(self, data: bytes) -> None:
        for kind, body in _segments(data):
            if kind == 0x16 and len(body) >= 10:  # presentation: size, rate, number, state, flags, palette
                self.size = (int.from_bytes(body[0:2], "big"), int.from_bytes(body[2:4], "big"))
                if body[7] >> 6:  # epoch start or acquisition point: palettes start again
                    self.palettes.clear()
                self.current = body[9]
            elif kind == 0x14 and len(body) >= 2:  # palette: id, version, entries of five bytes
                hd = not 0 < self.size[1] <= 576
                entries = self.palettes.setdefault(body[0], {})
                for i in range(2, len(body) - 4, 5):
                    entries[body[i]] = ycbcr_rgba(body[i + 1], body[i + 2], body[i + 3], body[i + 4], hd)

    def colours(self) -> list[RGBA]:
        """The current palette as 256 RGBA entries (undefined ones transparent)."""
        entries = self.palettes.get(self.current, {})
        return [entries.get(i, (0, 0, 0, 0)) for i in range(256)]


def vobsub_palette(extradata: bytes) -> list[tuple[int, int, int]]:
    """The 16 colours of a VobSub track's header; grey steps when it has none."""
    m = _PALETTE_LINE.search(extradata or b"")
    found: list[tuple[int, int, int]] = []
    for part in m.group(1).split(b",") if m else []:
        part = part.strip()
        if len(part) == 6:
            v = int(part, 16)
            found.append(((v >> 16) & 255, (v >> 8) & 255, v & 255))
    if len(found) >= 16:
        return found[:16]
    return [(i * 17, i * 17, i * 17) for i in range(16)]


def spu_info(data: bytes, palette: list[tuple[int, int, int]]) -> tuple[list[RGBA] | None, float | None]:
    """The four RGBA colours a DVD subtitle packet (SPU) chooses (None when it sets none) and the
    second it says to take the subtitle off (None when it doesn't)."""
    if len(data) < 4:
        return None, None
    pos = int.from_bytes(data[2:4], "big")  # the first control sequence
    picks = alpha = stop = None
    seen: set[int] = set()
    while pos + 4 <= len(data) and pos not in seen:
        seen.add(pos)
        date, nxt, i = (
            int.from_bytes(data[pos : pos + 2], "big"),
            int.from_bytes(data[pos + 2 : pos + 4], "big"),
            pos + 4,
        )
        while i < len(data) and data[i] != 0xFF:
            cmd = data[i]
            if cmd in (0x03, 0x04) and i + 3 <= len(data):
                nibbles = [data[i + 2] & 15, data[i + 2] >> 4, data[i + 1] & 15, data[i + 1] >> 4]
                picks, alpha = (nibbles, alpha) if cmd == 0x03 else (picks, nibbles)
                i += 3
            else:
                if cmd == 0x02:
                    stop = date * 1024 / 90000  # SPU dates count 1024 ticks of the 90 kHz clock
                i += {0x05: 7, 0x06: 5}.get(cmd, 1)  # 0x00-0x02 (forced start, start, stop) carry nothing
        if nxt == pos:
            break
        pos = nxt
    if picks is None:
        return None, stop
    alpha = alpha or [0, 15, 15, 15]
    return [(*palette[picks[n]], alpha[n] * 17) for n in range(4)], stop
