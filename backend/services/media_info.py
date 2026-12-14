"""
What is inside a video or audio file, read with PyAV (the ffmpeg libraries).

Used by the explorer's details panel and by the viewer, which decides from it
whether the browser can play the file as it is or needs the converted stream
(backend/services/video_compat.py). Reading the headers takes a few
milliseconds; results are kept in memory per path, size and modification time
(the DLNA server shows a film's length from there without reading the file).

Every audio and subtitle track is listed (language, title, default, and whether a
browser plays that audio as it is), with the chapters, HDR and bit depth. A cover
picture inside the file (MP4 covr, an MKV attachment, MP3 APIC) is not the video:
an MP3 with a cover is an audio file. Fonts an MKV carries as attachments (for its
styled ASS/SSA subtitles) are listed by name and size; the player loads them by index.
"""

import logging
import os
import threading
from collections import OrderedDict
from typing import Any

from backend.logging_config import one_line

logger = logging.getLogger("kiboto.media_info")

_CACHE: OrderedDict[tuple, dict[str, Any] | None] = OrderedDict()
_LOCK = threading.Lock()
_MAX = 512
_HDR_TRANSFER = {16, 18}  # SMPTE ST 2084 (PQ), ARIB STD-B67 (HLG)
ATTACHED_PIC = 1024  # AV_DISPOSITION_ATTACHED_PIC
DEFAULT = 1  # AV_DISPOSITION_DEFAULT
FORCED = 64  # AV_DISPOSITION_FORCED

# audio every current browser plays as it is (in MP4, WebM or MKV), the ones only some do
# (AC-3/E-AC-3 in Safari and Edge, ALAC in Safari) and the ones none does (DTS, TrueHD, PCM in a video)
_AUDIO_EVERYWHERE = {"aac", "mp3", "mp3float", "opus", "libopus", "vorbis", "libvorbis", "flac"}
_AUDIO_SOME = {"ac3", "eac3", "alac", "mp2"}
TEXT_SUBTITLES = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "microdvd", "subviewer", "realtext"}
IMAGE_SUBTITLES = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "dvbsub", "xsub"}
# attachments that are fonts, by their MIME type (MKV writers use several) or their name
FONT_TYPES = {
    "font/ttf": "font/ttf",
    "font/otf": "font/otf",
    "font/collection": "font/collection",
    "font/sfnt": "font/sfnt",
    "font/woff": "font/woff",
    "font/woff2": "font/woff2",
    "application/x-truetype-font": "font/ttf",
    "application/x-font-ttf": "font/ttf",
    "application/x-font-truetype": "font/ttf",
    "application/vnd.ms-opentype": "font/otf",
    "application/x-font-otf": "font/otf",
    "application/x-font-opentype": "font/otf",
    "application/font-sfnt": "font/sfnt",
}
FONT_EXTS = {".ttf": "font/ttf", ".otf": "font/otf", ".ttc": "font/collection", ".otc": "font/collection"}
MAX_FONTS = 64  # listed per file; a release with more leaves the rest to the fallback font


def probe(path: str) -> dict[str, Any] | None:
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime_ns)
    with _LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    info = _probe(path)
    with _LOCK:
        _CACHE[key] = info
        while len(_CACHE) > _MAX:
            _CACHE.popitem(last=False)
    return info


def cached(path: str, size: int, mtime_ns: int) -> dict[str, Any] | None:
    """What probe() found in this file before, known by the size and time an index holds; the file
    itself is not touched (its drive may sleep). None when it was not read yet."""
    with _LOCK:
        return _CACHE.get((path, int(size), int(mtime_ns)))


def _flags(stream) -> int:
    return int(getattr(stream, "disposition", 0) or 0)


def main_video(container):
    """The film itself: the first video stream that is not a cover picture, or None."""
    for s in container.streams.video:
        if not _flags(s) & ATTACHED_PIC:
            return s
    return None


def cover_stream(container):
    """The cover picture kept in the file (MP4 covr, MKV attachment, MP3 APIC), or None."""
    for s in container.streams.video:
        if _flags(s) & ATTACHED_PIC:
            return s
    return None


def default_audio(container):
    """The audio a player starts with: the one marked default, else the first."""
    tracks = list(container.streams.audio)
    for s in tracks:
        if _flags(s) & DEFAULT:
            return s
    return tracks[0] if tracks else None


def _first_frame_rotation(container, stream) -> int:
    """Display rotation in degrees (iPhone portrait clips say -90); only a decoded frame carries it."""
    import av
    from av.error import FFmpegError

    try:
        for frame in container.decode(stream):
            return int(getattr(frame, "rotation", 0) or 0)
    except (FFmpegError, ValueError, OSError):
        logger.debug("No frame to read the rotation from", exc_info=True)
    return 0


def _meta(stream, name: str) -> str:
    md = getattr(stream, "metadata", None) or {}
    for k, v in md.items():
        if str(k).lower() == name:
            return str(v)
    return ""


def _language(stream) -> str:
    lang = getattr(stream, "language", None) or _meta(stream, "language")
    return "" if not lang or lang == "und" else str(lang)


def audio_browser_ok(codec: str, container: str = "") -> bool | None:
    """True: every browser plays it; None: only some (Safari, Edge); False: none does."""
    if codec in _AUDIO_EVERYWHERE:
        return True
    if codec in _AUDIO_SOME:
        return None
    return codec.startswith("pcm_") and container.startswith("wav")  # a WAV plays everywhere; PCM in a video doesn't


def _audio_streams(container) -> list[dict[str, Any]]:
    out = []
    fmt = container.format.name or ""
    for s in container.streams.audio:
        cc = s.codec_context
        layout = getattr(cc, "layout", None)
        out.append(
            {
                "index": s.index,
                "codec": cc.name,
                "language": _language(s),
                "title": _meta(s, "title"),
                "channels": getattr(layout, "nb_channels", None),
                "layout": getattr(layout, "name", None),
                "default": bool(_flags(s) & DEFAULT),
                "browser_ok": audio_browser_ok(cc.name or "", fmt),
            }
        )
    return out


def subtitle_kind(codec: str) -> str:
    return "text" if codec in TEXT_SUBTITLES else "image"


def _subtitle_streams(container) -> list[dict[str, Any]]:
    out = []
    for s in container.streams.subtitles:
        codec = s.codec_context.name or ""
        title = _meta(s, "title")
        out.append(
            {
                "index": s.index,
                "codec": codec,
                "language": _language(s),
                "title": title,
                "forced": bool(_flags(s) & FORCED) or "forced" in title.lower(),
                "default": bool(_flags(s) & DEFAULT),
                "kind": subtitle_kind(codec),
            }
        )
    return out


def font_type(stream) -> str | None:
    """The font MIME type of an attachment stream, or None when it is not a font (a cover picture)."""
    mime = str(getattr(stream, "mimetype", "") or _meta(stream, "mimetype")).strip().lower()
    if mime in FONT_TYPES:
        return FONT_TYPES[mime]
    name = str(getattr(stream, "name", "") or _meta(stream, "filename"))
    return FONT_EXTS.get(os.path.splitext(name)[1].lower())


def _fonts(container) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for s in container.streams.attachments:
        mime = font_type(s)
        if mime is None:
            continue
        name = os.path.basename(str(getattr(s, "name", "") or _meta(s, "filename")))[:120]
        out.append({"index": s.index, "name": name, "type": mime, "size": len(s.data or b"")})
        if len(out) >= MAX_FONTS:
            break
    return out


def font_data(path: str, index: int) -> tuple[bytes, str]:
    """(the bytes, the MIME type) of font attachment `index` of the file; LookupError when it has none."""
    import av
    from av.error import FFmpegError

    try:
        container = av.open(path)
    except (FFmpegError, OSError, ValueError, UnicodeDecodeError) as e:
        raise LookupError("not a media file") from e
    with container:
        for s in container.streams.attachments:
            if s.index == index and (mime := font_type(s)) is not None:
                return bytes(s.data or b""), mime
    raise LookupError("no such font")


def _chapters(container) -> list[dict[str, Any]]:
    try:
        raw = container.chapters()
    except (AttributeError, ValueError):
        return []
    out = []
    for c in raw or []:
        tb = c.get("time_base")
        if not tb:
            continue
        title = str((c.get("metadata") or {}).get("title") or "")
        out.append({"start": round(float(c["start"] * tb), 3), "end": round(float(c["end"] * tb), 3), "title": title})
    return out


_TAGS = ("title", "artist", "album", "album_artist", "date", "track", "genre")


def _tags(container) -> dict[str, str]:
    md = {str(k).lower(): str(v) for k, v in (container.metadata or {}).items()}
    return {k: md[k] for k in _TAGS if md.get(k)}


def _video(container, s) -> dict[str, Any]:
    cc = s.codec_context
    pix = cc.pix_fmt or ""
    fps = float(s.average_rate) if s.average_rate else None
    rotation = _first_frame_rotation(container, s)
    width, height = cc.width, cc.height
    if abs(rotation) % 180 == 90:
        width, height = height, width
    return {
        "codec": cc.name,
        "profile": cc.profile,
        "width": width,
        "height": height,
        "fps": round(fps, 3) if fps else None,
        "rotation": rotation,
        "bit_depth": 12 if "12" in pix else (10 if "10" in pix else 8),
        "hdr": getattr(cc, "color_trc", None) in _HDR_TRANSFER,
        "index": s.index,
    }


def _probe(path: str) -> dict[str, Any] | None:
    import av
    from av.error import FFmpegError

    try:
        container = av.open(path)
    except (FFmpegError, OSError, ValueError, UnicodeDecodeError) as e:
        logger.info("Not a media file %s: %s", one_line(os.path.basename(path)), one_line(e))  # CodeQL 472
        return None
    with container:
        audio = _audio_streams(container)
        first = default_audio(container)
        info: dict[str, Any] = {
            "container": container.format.name,
            "duration": round(container.duration / 1_000_000, 3) if container.duration else None,
            "start_time": round(container.start_time / 1_000_000, 3) if container.start_time else 0.0,
            "bitrate": container.bit_rate or None,
            "video": None,
            "audio": None,
            "audio_streams": audio,
            "subtitle_streams": _subtitle_streams(container),
            "chapters": _chapters(container),
            "fonts": _fonts(container),
            "tags": _tags(container),
            "has_cover": cover_stream(container) is not None,
            "hdr": False,
            "bit_depth": None,
        }
        if first is not None:
            a = next(x for x in audio if x["index"] == first.index)
            info["audio"] = {
                "codec": a["codec"],
                "channels": a["channels"],
                "sample_rate": first.codec_context.sample_rate,
                "index": a["index"],
                "language": a["language"],
            }
        s = main_video(container)
        if s is not None:
            info["video"] = _video(container, s)
            info["hdr"], info["bit_depth"] = info["video"]["hdr"], info["video"]["bit_depth"]
            if info["duration"] is None and s.duration and s.time_base:
                info["duration"] = round(float(s.duration * s.time_base), 3)
        info["kind"] = "video" if info["video"] else ("audio" if audio else None)
        if info["kind"] is None:
            return None
        return info
