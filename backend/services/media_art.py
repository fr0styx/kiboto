"""
Posters and backdrops for the player, local first.

A poster comes from, in order: a picture file next to the video (media_sidecars.local_art), the
cover kept inside the file (MP4 covr, an MKV attachment, MP3 APIC), the TMDb poster when the
person turned TMDb on and it was looked up (tmdb.py), and for a video a frame from about a
tenth of the way in (thumbs.py). A backdrop comes from fan art next to the video or TMDb.
Pictures are served as WebP from the thumbnail cache; covers read out of a file are kept in
data/cache/art (never for a file in an open encrypted folder).
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import threading

logger = logging.getLogger("kiboto.media_art")

KINDS = ("poster", "backdrop")
SIZES = {"poster": 600, "backdrop": 1920}


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "art")


def cover_bytes(path: str) -> bytes | None:
    """The picture kept inside a media file, or None."""
    import av
    from av.error import FFmpegError

    from backend.services import media_info

    try:
        with av.open(path) as container:
            stream = media_info.cover_stream(container)
            if stream is None:
                return None
            for packet in container.demux(stream):
                if packet.size:
                    return bytes(packet)
    except (FFmpegError, OSError, ValueError):
        logger.debug("No cover in %s", os.path.basename(path), exc_info=True)
    return None


def source(path: str, kind: str, username: str = "", info: dict | None = None) -> tuple[str, str] | None:
    """Where the picture comes from: ("file", picture), ("cover", media file), ("tmdb", cached
    picture) or ("frame", video); None when there is none."""
    from backend.services import media_info, media_sidecars, tmdb

    local = media_sidecars.local_art(path).get(kind)
    if local:
        return "file", local
    info = info if info is not None else (media_info.probe(path) or {})
    if kind == "poster" and info.get("has_cover"):
        return "cover", path
    online = tmdb.cached_image(path, kind, username) if username else None
    if online:
        return "tmdb", online
    if kind == "poster" and info.get("video"):
        return "frame", path
    return None


def _encrypted(path: str) -> bool:
    from backend.fsutil import ENCRYPTED_ROOT

    return os.path.realpath(path).startswith(ENCRYPTED_ROOT + os.sep)


def _cover_webp(path: str, limit: int) -> bytes | None:
    from PIL import Image, UnidentifiedImageError

    from backend.services import thumbs

    st = os.stat(path)
    key = hashlib.sha256(f"cover|{path}|{st.st_size}|{st.st_mtime_ns}|{limit}".encode("utf-8", "surrogateescape"))
    target = os.path.join(cache_dir(), key.hexdigest() + ".webp")
    try:
        with open(target, "rb") as f:
            return f.read()
    except FileNotFoundError:
        logger.debug("Cover of %s not kept yet", os.path.basename(path))
    raw = cover_bytes(path)
    if not raw:
        return None
    try:
        data = thumbs.encode(Image.open(io.BytesIO(raw)), limit)
    except (UnidentifiedImageError, OSError, ValueError):
        logger.info("Unreadable cover in %s", os.path.basename(path))
        return None
    if not _encrypted(path):
        os.makedirs(cache_dir(), exist_ok=True)
        tmp = f"{target}.{threading.get_ident()}.tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, target)
    return data


def render(path: str, kind: str, limit: int | None = None, username: str = "") -> bytes | None:
    """The picture as WebP no larger than `limit`, or None."""
    from backend.services import thumbs

    limit = max(64, min(int(limit or SIZES[kind]), thumbs.MAX_SIZE))
    found = source(path, kind, username)
    if found is None:
        return None
    how, where = found
    if how == "cover":
        return _cover_webp(where, limit)
    if how == "frame":
        return thumbs.get(where, limit)
    return thumbs.get(where, limit) if thumbs.kind(where) == "image" else None
