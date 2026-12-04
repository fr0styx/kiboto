"""What a TV or speaker can play decides how a film is sent to it: as it is (direct), with only
its sound made AAC in a fragmented MP4 (copy), or converted to H.264 and AAC (full).

From what Kiboto knows of each kind of device:
- Chromecast and Google TV: MP4 and WebM; H.264 (8-bit) and VP8 everywhere, VP9 and HEVC on
  Chromecast Ultra and Chromecast with Google TV, AV1 on the Google TV Streamer; HDR only on
  those; sound AAC, MP3, Opus, Vorbis, FLAC (AC-3 only with passthrough, which Kiboto can't know).
  A speaker without a screen ("ca" without its video bit) takes songs, not films.
- DLNA renderers say which MIME types they take (GetProtocolInfo); the codecs inside are the
  renderer's business, so a type it names goes as it is.
- AirPlay (Apple TV): MP4, MOV and M4V with H.264 or HEVC and AAC, AC-3, E-AC-3, MP3 or ALAC.
"""

from __future__ import annotations

import mimetypes
import os
from typing import Any

DIRECT, COPY, FULL = "direct", "copy", "full"
MP4_FORMAT = "mov,mp4,m4a,3gp,3g2,mj2"
_TYPES = {
    ".mkv": "video/x-matroska",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".ts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".mts": "video/mp2t",
    ".wmv": "video/x-ms-wmv",
    ".avi": "video/x-msvideo",
    ".3gp": "video/3gpp",
    ".ogv": "video/ogg",
    ".webm": "video/webm",
    ".opus": "audio/ogg",
    ".oga": "audio/ogg",
    ".flac": "audio/flac",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".aac": "audio/aac",
    ".wav": "audio/wav",
}
CC_AUDIO = {"aac", "mp3", "mp3float", "opus", "libopus", "vorbis", "libvorbis", "flac", "pcm_s16le"}
CC_SONG_EXTS = {".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav", ".webm", ".mp4"}
CC_HEVC_MODELS = ("ultra", "google tv", "streamer", "chromecast hd")
CC_AV1_MODELS = ("streamer",)
AP_VIDEO = {"h264", "hevc"}
AP_AUDIO = {"aac", "ac3", "eac3", "mp3", "mp3float", "alac"}
AP_SONG_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".mp4", ".mov"}


def mime_of(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return _TYPES.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def family(info: dict[str, Any], name: str) -> str:
    """mp4, webm, mkv or the file's extension, from the container PyAV read and the name."""
    ext = os.path.splitext(name)[1].lower()
    fmt = str(info.get("container") or "")
    if fmt == MP4_FORMAT and ext in (".mp4", ".m4v", ".mov", ".m4a", ".3gp"):
        return "mp4"
    if fmt.startswith("matroska"):
        return "webm" if ext == ".webm" else "mkv"
    return ext.lstrip(".") or fmt


def _codecs(info: dict[str, Any]) -> tuple[str, int, bool, str | None]:
    video = info.get("video") or {}
    audio = info.get("audio") or None
    return (
        str(video.get("codec") or ""),
        int(video.get("bit_depth") or 8),
        bool(info.get("hdr")),
        str(audio["codec"]) if audio else None,
    )


def chromecast(model: str, has_screen: bool, info: dict[str, Any], name: str) -> str | None:
    vcodec, depth, hdr, acodec = _codecs(info)
    fam = family(info, name)
    audio_ok = acodec is None or acodec in CC_AUDIO
    if not info.get("video"):
        ext = os.path.splitext(name)[1].lower()
        return DIRECT if audio_ok and ext in CC_SONG_EXTS else None
    if not has_screen:
        return None
    m = model.lower()
    big = any(k in m for k in CC_HEVC_MODELS)
    ok = (
        {"h264", "vp8"}
        | ({"vp9", "hevc"} if big else set())
        | ({"av1"} if any(k in m for k in CC_AV1_MODELS) else set())
    )
    picture_ok = vcodec in ok and (vcodec != "h264" or depth == 8) and (not hdr or big)
    if picture_ok and fam in ("mp4", "webm") and audio_ok:
        return DIRECT
    if picture_ok and vcodec in ("h264", "hevc"):
        return COPY
    return FULL


def dlna(sink: list[str], info: dict[str, Any], name: str) -> str | None:
    mime = mime_of(name)
    wildcard = "*" in sink or "video/*" in sink and mime.startswith("video/")
    if mime in sink or wildcard:
        return DIRECT
    if not info.get("video"):
        return None
    if sink and "video/mp4" not in sink:
        return None
    vcodec, depth, hdr, _a = _codecs(info)
    return COPY if vcodec == "h264" and depth == 8 and not hdr else FULL


def airplay(info: dict[str, Any], name: str) -> str | None:
    vcodec, _depth, _hdr, acodec = _codecs(info)
    audio_ok = acodec is None or acodec in AP_AUDIO
    if not info.get("video"):
        ext = os.path.splitext(name)[1].lower()
        return DIRECT if audio_ok and ext in AP_SONG_EXTS else None
    if vcodec in AP_VIDEO and family(info, name) == "mp4" and audio_ok:
        return DIRECT
    return COPY if vcodec in AP_VIDEO else FULL


def choose(device: dict[str, Any], info: dict[str, Any], name: str) -> str | None:
    """direct, copy, full, or None when this device can't play this file at all."""
    kind = device.get("kind")
    if kind == "chromecast":
        return chromecast(str(device.get("model") or ""), bool(device.get("video", True)), info, name)
    if kind == "dlna":
        return dlna(list(device.get("sink") or []), info, name)
    if kind == "airplay":
        return airplay(info, name)
    return None
