"""
Subtitles as WebVTT, the one format every browser shows on its own.

- Subtitle files next to a video (SRT, VTT, ASS/SSA) are read with a guess at their text
  encoding and written out as WebVTT. ASS/SSA can also be handed over as they are, for a
  renderer in the page that keeps their styling; the WebVTT form keeps only the words and
  italics/bold/underline.
- A text subtitle track inside a video (SRT, ASS, mov_text, WebVTT in MKV or MP4) is read with
  PyAV and kept in data/cache/subs, keyed by the file's path, size and modification time: an MKV
  interleaves its subtitles with the film, so reading them reads the whole file once. A video
  inside an open encrypted folder is read each time and never kept (NSEC-3).
- Picture subtitles (Blu-ray PGS, DVD VobSub) can't become text; the converter burns them in
  (video_compat.py).

Every form takes an offset in seconds: a converted stream that starts at 40 s shows its first
frame at 0, so the cues move 40 s earlier with it.
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import os
import re
import threading
from typing import NamedTuple

from backend.logging_config import one_line

logger = logging.getLogger("kiboto.subtitles")

FORMATS = {".srt": "srt", ".vtt": "vtt", ".ass": "ass", ".ssa": "ssa"}
MAX_FILE_BYTES = 8 * 1024 * 1024
_VERSION = "1"
_extract_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class Cue(NamedTuple):
    start: float
    end: float
    text: str  # WebVTT cue text (already escaped, with <i>, <b>, <u> only)
    settings: str = ""


class NotText(ValueError):
    """A subtitle track made of pictures (PGS, VobSub): it can only be burned in."""


# --- reading text files -----------------------------------------------------------------------


def decode_text(raw: bytes) -> str:
    """Subtitle files come in UTF-8, UTF-16 (with a byte-order mark) or an old Windows code page."""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1")


def read_text(path: str) -> str:
    with open(path, "rb") as f:
        raw = f.read(MAX_FILE_BYTES + 1)
    if len(raw) > MAX_FILE_BYTES:
        raise ValueError("subtitle file too large")
    return decode_text(raw).replace("\r\n", "\n").replace("\r", "\n")


def format_of(path: str) -> str | None:
    return FORMATS.get(os.path.splitext(path)[1].lower())


# --- cue text ---------------------------------------------------------------------------------

_KEEP_TAG = re.compile(r"</?([ibu])>", re.I)
_ANY_TAG = re.compile(r"<[^>]*>")
_ASS_BLOCK = re.compile(r"\{[^}]*\}")


def _balanced(text: str) -> str:
    """Closes what was opened and drops closers with no opener, so a cue never breaks the next."""
    out, open_tags = [], []
    pos = 0
    for m in re.finditer(r"<(/?)([ibu])>", text):
        out.append(text[pos : m.start()])
        pos = m.end()
        tag = m.group(2)
        if not m.group(1):
            open_tags.append(tag)
            out.append(f"<{tag}>")
        elif tag in open_tags:
            while open_tags:
                t = open_tags.pop()
                out.append(f"</{t}>")
                if t == tag:
                    break
    out.append(text[pos:])
    out.extend(f"</{t}>" for t in reversed(open_tags))
    return "".join(out)


def _clean_lines(text: str) -> str:
    lines = [ln.strip() for ln in text.split("\n")]
    return "\n".join(ln for ln in lines if ln).replace("-->", "->")


def html_to_vtt(text: str) -> str:
    """SRT cue text: keeps <i>, <b> and <u>, drops <font> and the like, escapes the rest."""
    text = _ASS_BLOCK.sub("", text)
    parts, pos = [], 0
    for m in _ANY_TAG.finditer(text):
        parts.append(html.escape(html.unescape(text[pos : m.start()]), quote=False))
        keep = _KEEP_TAG.fullmatch(m.group(0))
        if keep:
            parts.append(m.group(0).lower())
        pos = m.end()
    parts.append(html.escape(html.unescape(text[pos:]), quote=False))
    return _balanced(_clean_lines("".join(parts)))


def ass_to_vtt(text: str) -> str:
    r"""ASS dialogue text: {\i1}…{\i0} become <i>…</i> (also b and u), other override blocks
    (position, colour, karaoke) go, \N is a new line and \h a space."""
    text = text.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", " ")
    parts, pos = [], 0
    for m in _ASS_BLOCK.finditer(text):
        parts.append(html.escape(text[pos : m.start()], quote=False))
        for tag, on in re.findall(r"\\([ibu])(\d)", m.group(0)):
            parts.append(f"<{tag}>" if on != "0" else f"</{tag}>")
        pos = m.end()
    parts.append(html.escape(text[pos:], quote=False))
    return _balanced(_clean_lines("".join(parts)))


# --- parsers ----------------------------------------------------------------------------------

_SRT_TIME = re.compile(
    r"(\d{1,3}):(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?\s*-->\s*(\d{1,3}):(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?(.*)"
)
_VTT_TIME = re.compile(
    r"((?:\d{1,3}:)?\d{1,2}:\d{1,2}[.,]\d{1,3})\s*-->\s*((?:\d{1,3}:)?\d{1,2}:\d{1,2}[.,]\d{1,3})(.*)"
)


def _secs(h: str, m: str, s: str, ms: str | None) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + (int((ms or "0").ljust(3, "0")[:3]) / 1000)


def parse_srt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        for i, line in enumerate(lines[:3]):
            m = _SRT_TIME.search(line)
            if m:
                g = m.groups()
                body = html_to_vtt("\n".join(lines[i + 1 :]))
                if body:
                    cues.append(Cue(_secs(*g[0:4]), _secs(*g[4:8]), body))
                break
    return cues


def _vtt_secs(stamp: str) -> float:
    parts = stamp.replace(",", ".").split(":")
    if len(parts) == 2:
        parts.insert(0, "0")
    return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])


def parse_vtt(text: str) -> list[Cue]:
    cues: list[Cue] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.split("\n")
        if lines and lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        for i, line in enumerate(lines[:2]):
            m = _VTT_TIME.search(line)
            if m:
                body = _clean_lines("\n".join(lines[i + 1 :]))
                if body:
                    cues.append(Cue(_vtt_secs(m.group(1)), _vtt_secs(m.group(2)), body, m.group(3).strip()))
                break
    return cues


def _ass_time(stamp: str) -> float:
    h, m, s = stamp.strip().split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def parse_ass(text: str) -> list[Cue]:
    """The Dialogue lines of an ASS/SSA file's [Events], in time order."""
    fields: list[str] = []
    in_events = False
    cues: list[Cue] = []
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("["):
            in_events = line.lower() == "[events]"
            continue
        if not in_events:
            continue
        if line.lower().startswith("format:"):
            fields = [f.strip().lower() for f in line[7:].split(",")]
        elif line.lower().startswith("dialogue:") and fields:
            values = line[9:].strip().split(",", len(fields) - 1)
            row = dict(zip(fields, values, strict=False))
            try:
                start, end = _ass_time(row["start"]), _ass_time(row["end"])
            except (KeyError, ValueError):
                continue
            body = ass_to_vtt(row.get("text", ""))
            if body:
                cues.append(Cue(start, end, body))
    cues.sort(key=lambda c: c.start)
    return cues


# --- writing ----------------------------------------------------------------------------------


def _stamp(t: float) -> str:
    ms = int(round(max(0.0, t) * 1000))
    h, rest = divmod(ms, 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def shifted(cues: list[Cue], offset: float) -> list[Cue]:
    """Cues for a stream whose 0 is `offset` seconds into the file; ones already over are dropped."""
    if not offset:
        return cues
    out = []
    for c in cues:
        start, end = c.start - offset, c.end - offset
        if end > 0:
            out.append(c._replace(start=max(0.0, start), end=end))
    return out


def to_vtt(cues: list[Cue], offset: float = 0.0) -> str:
    parts = ["WEBVTT", ""]
    for c in shifted(cues, offset):
        if c.end <= c.start:
            continue
        timing = f"{_stamp(c.start)} --> {_stamp(c.end)}" + (f" {c.settings}" if c.settings else "")
        parts += [timing, c.text, ""]
    return "\n".join(parts) + "\n"


def file_cues(path: str) -> list[Cue]:
    fmt = format_of(path)
    text = read_text(path)
    if fmt == "srt":
        return parse_srt(text)
    if fmt == "vtt":
        return parse_vtt(text)
    if fmt in ("ass", "ssa"):
        return parse_ass(text)
    raise ValueError("not a subtitle file")


def shift_ass(text: str, offset: float) -> str:
    """An ASS/SSA file with its Dialogue times moved `offset` seconds earlier (for a renderer in the page)."""
    if not offset:
        return text

    def stamp(t: float) -> str:
        cs = int(round(max(0.0, t) * 100))
        h, rest = divmod(cs, 360000)
        m, rest = divmod(rest, 6000)
        s, cs = divmod(rest, 100)
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"

    out = []
    for line in text.split("\n"):
        if line.lower().startswith("dialogue:"):
            head, _, rest = line.partition(":")
            parts = rest.split(",", 3)
            if len(parts) == 4:
                try:
                    start, end = _ass_time(parts[1]) - offset, _ass_time(parts[2]) - offset
                except ValueError:
                    out.append(line)
                    continue
                if end <= 0:
                    continue
                line = f"{head}:{parts[0]},{stamp(start)},{stamp(end)},{parts[3]}"
        out.append(line)
    return "\n".join(out)


# --- tracks inside a video ----------------------------------------------------------------------


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "subs")


def _cache_file(path: str, index: int, kind: str) -> str:
    st = os.stat(path)
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}|{index}|{kind}"
    return os.path.join(cache_dir(), hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest() + ".json")


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _extract_locks.setdefault(key, threading.Lock())


def _subtitle_stream(container, index: int):
    from backend.services import media_info

    for s in container.streams.subtitles:
        if s.index == index:
            if media_info.subtitle_kind(s.codec_context.name or "") != "text":
                raise NotText("picture subtitles")
            return s
    raise LookupError("no such subtitle track")


def _read_track(path: str, index: int) -> dict:
    """{"cues": [[start, end, ass_text]], "header": the ASS header (extradata) or ""}."""
    import av
    from av.error import FFmpegError

    with av.open(path) as container:
        stream = _subtitle_stream(container, index)
        base = (container.start_time or 0) / 1_000_000
        header = bytes(stream.codec_context.extradata or b"").decode("utf-8", "replace")
        rows: list[list] = []
        for packet in container.demux(stream):
            if packet.pts is None or packet.time_base is None:
                continue
            start = float(packet.pts * packet.time_base) - base
            end = start + float((packet.duration or 0) * packet.time_base) if packet.duration else None
            try:
                subs = stream.decode(packet)
            except FFmpegError:
                logger.debug("Unreadable subtitle packet in %s", one_line(path), exc_info=True)
                continue
            for sub in subs:
                event = getattr(sub, "ass", None)  # "ReadOrder,Layer,Style,Name,MarginL,MarginR,MarginV,Effect,Text"
                if event:
                    rows.append([start, end, bytes(event).decode("utf-8", "replace")])
    rows.sort(key=lambda r: r[0])
    for i, row in enumerate(rows):  # a cue with no length lasts until the next (at most 5 s)
        if row[1] is None or row[1] <= row[0]:
            nxt = rows[i + 1][0] if i + 1 < len(rows) else row[0] + 5
            row[1] = min(nxt, row[0] + 5) if nxt > row[0] else row[0] + 3
    return {"cues": rows, "header": header}


def track(path: str, index: int) -> dict:
    """The text subtitle track `index` of the video, read once and kept in the cache (read each
    time, and kept nowhere, inside an encrypted folder)."""
    from backend.encrypted_places import inside_encrypted

    if inside_encrypted(path):
        return _read_track(path, index)
    target = _cache_file(path, index, "track")
    with _lock_for(target):
        try:
            with open(target, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            logger.debug("Subtitle track %s of %s not read yet", index, one_line(os.path.basename(path)))
        except ValueError:
            logger.info("Unreadable subtitle cache %s, reading again", target)
        data = _read_track(path, index)
        from backend.fsutil import atomic_write_json

        os.makedirs(cache_dir(), exist_ok=True)
        atomic_write_json(target, data)
        return data


def _event_text(event: str) -> str:
    parts = event.split(",", 8)
    return parts[8] if len(parts) == 9 else event


def track_cues(path: str, index: int) -> list[Cue]:
    return [Cue(s, e, body) for s, e, t in track(path, index)["cues"] if (body := ass_to_vtt(_event_text(t)))]


_ASS_FIELDS = "Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
_DEFAULT_ASS_HEADER = (
    "[Script Info]\nScriptType: v4.00+\nPlayResX: 384\nPlayResY: 288\n\n[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
    "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding\nStyle: Default,Arial,16,&Hffffff,&Hffffff,&H0,&H0,0,0,0,0,100,100,0,0,1,1,0,2,"
    "10,10,10,0\n"
)


def track_ass(path: str, index: int) -> str:
    """The track as an ASS file (its own header and styles when it is ASS), for a renderer in the page."""
    data = track(path, index)
    header = data.get("header") or _DEFAULT_ASS_HEADER
    if "[Events]" not in header:
        header = header.rstrip("\n") + f"\n\n[Events]\nFormat: {_ASS_FIELDS}\n"
    lines = [header.rstrip("\n")]

    def stamp(t: float) -> str:
        cs = int(round(max(0.0, t) * 100))
        return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"

    for start, end, text in data["cues"]:
        # a decoded event reads "ReadOrder,Layer,Style,Name,MarginL,MarginR,MarginV,Effect,Text"
        parts = text.split(",", 8)
        if len(parts) == 9:
            layer, rest = parts[1], ",".join(parts[2:])
        else:
            layer, rest = "0", "Default,,0,0,0,," + text
        lines.append(f"Dialogue: {layer},{stamp(start)},{stamp(end)},{rest}")
    return "\n".join(lines) + "\n"
