"""Kiboto's own music server (mkt-s): a song's sound and picture for a player.

Every file is read only after its path is normalised and found inside a Music folder (music_library
.within), both as written and as the disk resolves it (a link can't lead out), right where it is
opened.

Sound: the original file, or, when the player asks for a lower bit rate or another format, the song
converted on the fly with the ffmpeg libraries Kiboto has (PyAV, in this process: no program is
started) to MP3, AAC or Opus. A conversion runs on its own thread at the lowest priority, at most
MAX_CONVERSIONS at once (another player then gets the original file), stops when the player stops
reading for IDLE_S and after MAX_S in all.

Picture: the one in the song's tags (tinytag), else its folder's cover.jpg or folder.jpg; made
smaller (Pillow) when the player asks for a size. Covers (cover) are kept in data/cache/music-art, named
by the picture's hash and a size step (64, 128, 256, 512, 1024 or the original), so players asking for
300 or 320 share one file; at most COVER_CAP bytes, the least recently read go first. The ETag is the
hash and the size asked, so a player that has it gets 304 without anything read. Never inside an
encrypted folder (the system disk's data folder), names are hashes, and turning the server off drops
the cache (drop_caches).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import os
import queue
import shutil
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

from backend import config
from backend.config import logger
from backend.services import music_library

MAX_CONVERSIONS = 2
IDLE_S = 60.0
MAX_S = 3 * 3600.0
MAX_PICTURE = 20 * 1024 * 1024
MAX_SIDE = 1500
CHUNK_QUEUE = 64
# format asked -> (encoder, container, content type, sample rate, sample format)
FORMATS = {
    "mp3": ("libmp3lame", "mp3", "audio/mpeg", 44100, "s16p"),
    "aac": ("aac", "adts", "audio/aac", 48000, "fltp"),
    "opus": ("libopus", "ogg", "audio/ogg", 48000, "s16"),
}
DEFAULT_FORMAT = "mp3"
_SLOTS = threading.BoundedSemaphore(MAX_CONVERSIONS)
COVER_DIR = ""  # tests point it at their own folder; else data/cache/music-art
COVER_STEPS = (64, 128, 256, 512, 1024)
COVER_CAP = 500 * 1024 * 1024
COVER_MAX_AGE = 7 * 24 * 3600
TRIM_EVERY = 50  # covers written between two looks at the cache's size
_COVERS = {"written": 0}
_TRIM = threading.Lock()


def checked(path: str) -> str:
    """The path to open: normalised and inside a Music folder as written and as resolved, else ""."""
    roots = [root for _, root in music_library.music_roots()]
    norm = music_library.within(path, roots)
    if not norm:
        return ""
    real = os.path.realpath(norm)
    for root in roots:
        top = os.path.realpath(root)
        if real.startswith(top + os.sep) and norm.startswith(root + os.sep):
            return norm
    return ""


# --- the sound ------------------------------------------------------------------------------------


def plan(song: dict[str, Any], max_kbps: int, fmt: str) -> tuple[str, int] | None:
    """(format, kbps) when the song is converted, None when the original file is sent."""
    fmt = (fmt or "").lower()
    if fmt == "raw":
        return None
    own = str(song.get("suffix") or "")
    rate = int(song.get("bitrate") or 0)
    if fmt in FORMATS and fmt != own:
        return fmt, min(max_kbps or 192, 320)
    if max_kbps and (rate == 0 or rate > max_kbps):
        return (fmt if fmt in FORMATS else DEFAULT_FORMAT), min(max_kbps, 320)
    return None


class _Sink:
    """Where the encoder writes: the queue the answer reads, given up when the player stops reading."""

    def __init__(self, q: queue.Queue, stop: threading.Event):
        self.q, self.stop = q, stop

    def write(self, data: Any) -> int:
        if self.stop.is_set():
            raise BrokenPipeError("the player stopped")
        self.q.put(bytes(data), timeout=IDLE_S)
        return len(data)


def _convert(path: str, fmt: str, kbps: int, sink: _Sink, deadline: float) -> None:
    import av

    encoder, container, _type, rate, sample_format = FORMATS[fmt]
    with av.open(path, "r") as src, av.open(sink, "w", format=container) as out:
        ain = src.streams.audio[0]
        aout: Any = out.add_stream(encoder, rate=rate)  # an audio encoder, named by a table
        aout.layout = "stereo"
        aout.bit_rate = kbps * 1000
        resampler = av.AudioResampler(format=sample_format, layout="stereo", rate=rate)
        for frame in src.decode(ain):
            if time.monotonic() > deadline:
                raise TimeoutError("the conversion ran too long")
            frame.pts = None
            for ready in resampler.resample(frame):
                for packet in aout.encode(ready):
                    out.mux(packet)
        for ready in resampler.resample(None):
            for packet in aout.encode(ready):
                out.mux(packet)
        for packet in aout.encode():
            out.mux(packet)


def _work(path: str, fmt: str, kbps: int, q: queue.Queue, stop: threading.Event) -> None:
    from backend.services.thread_priority import lower_this_thread

    lower_this_thread(19)
    try:
        from av.error import FFmpegError

        stopped: tuple[type[BaseException], ...] = (FFmpegError, OSError, ValueError, TimeoutError, queue.Full)
    except ImportError:
        stopped = (OSError, ValueError, TimeoutError, queue.Full)
    try:
        _convert(path, fmt, kbps, _Sink(q, stop), time.monotonic() + MAX_S)
    except stopped as e:
        logger.info("[Music] a conversion stopped: %s", type(e).__name__)
    except (ImportError, IndexError):
        logger.warning("[Music] a song could not be converted (no sound track, or no ffmpeg libraries)")
    finally:
        _SLOTS.release()
        try:
            q.put(None, timeout=IDLE_S)
        except queue.Full:
            stop.set()


def start_conversion(path: str, fmt: str, kbps: int) -> tuple[AsyncIterator[bytes], str] | None:
    """(the converted sound as it comes, its content type), or None when MAX_CONVERSIONS run already
    or the file is outside the Music folders."""
    path = checked(path)
    if not path or not _SLOTS.acquire(blocking=False):
        return None
    q: queue.Queue = queue.Queue(maxsize=CHUNK_QUEUE)
    stop = threading.Event()
    threading.Thread(target=_work, args=(path, fmt, kbps, q, stop), name="music-convert", daemon=True).start()

    async def chunks() -> AsyncIterator[bytes]:
        try:
            while True:
                try:
                    part = await asyncio.to_thread(q.get, True, IDLE_S)
                except queue.Empty:
                    return
                if part is None:
                    return
                yield part
        finally:
            stop.set()
            while not q.empty():  # lets a waiting encoder see the stop
                q.get_nowait()

    return chunks(), FORMATS[fmt][2]


# --- the picture ----------------------------------------------------------------------------------


def _small(data: bytes, mime: str, size: int) -> tuple[bytes, str]:
    if not size:
        return data, mime
    from PIL import Image, UnidentifiedImageError

    side = max(16, min(int(size), MAX_SIDE))
    try:
        with Image.open(io.BytesIO(data)) as img:
            img.thumbnail((side, side))
            out = io.BytesIO()
            img.convert("RGB").save(out, "JPEG", quality=85)
            return out.getvalue(), "image/jpeg"
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError):
        return data, mime


def picture(song: dict[str, Any], size: int = 0) -> tuple[bytes, str] | None:
    """The song's picture (its own, else its folder's) as (bytes, content type), or None."""
    if song.get("art"):
        path = checked(str(song.get("path") or ""))
        if path:
            from tinytag import TinyTag, TinyTagException

            try:
                image = TinyTag.get(path, duration=False, image=True).images.any
            except (TinyTagException, OSError, ValueError, LookupError, EOFError):
                image = None
            if image is not None and image.data and len(image.data) <= MAX_PICTURE:
                return _small(image.data, image.mime_type or "image/jpeg", size)
    if song.get("cover"):
        path = checked(os.path.join(os.path.dirname(str(song.get("path") or "")), str(song["cover"])))
        if path:
            try:
                with open(path, "rb") as f:
                    data = f.read(MAX_PICTURE + 1)
            except OSError:
                return None
            if len(data) <= MAX_PICTURE:
                return _small(data, "image/png" if path.lower().endswith(".png") else "image/jpeg", size)
    return None


# --- covers, kept ---------------------------------------------------------------------------------


def art_dir() -> str:
    return COVER_DIR or os.path.join(config.DATA_DIR, "cache", "music-art")


def _step(size: int) -> int:
    """The kept size a request uses: the next step up, or the original (0) past the last."""
    return next((step for step in COVER_STEPS if size <= step), 0) if size else 0


def _kind(data: bytes, name: str = "") -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    return "image/png" if data[:2] != b"\xff\xd8" and name.lower().endswith(".png") else "image/jpeg"


def _raw(path: str, picture: str) -> bytes | None:
    """The picture's bytes: a file beside the song (picture), else the one in its tags."""
    if picture:
        try:
            with open(path, "rb") as f:
                data = f.read(MAX_PICTURE + 1)
        except OSError:
            return None
        return data if len(data) <= MAX_PICTURE else None
    from tinytag import TinyTag, TinyTagException

    try:
        image = TinyTag.get(path, duration=False, image=True).images.any
    except (TinyTagException, OSError, ValueError, LookupError, EOFError):
        return None
    return image.data if image is not None and image.data and len(image.data) <= MAX_PICTURE else None


def _keep(name: str, data: bytes) -> None:
    folder = art_dir()
    try:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        part = os.path.join(folder, f".{name}.{threading.get_ident()}.part")
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, os.path.join(folder, name))
    except OSError:
        logger.debug("[Music] a cover was not kept", exc_info=True)
        return
    _COVERS["written"] += 1
    if _COVERS["written"] % TRIM_EVERY == 0:
        trim_covers()


def trim_covers(cap: int | None = None) -> int:
    """Drops the least recently read covers until the cache is under 90% of its cap; how many went."""
    cap = COVER_CAP if cap is None else cap
    with _TRIM:
        try:
            with os.scandir(art_dir()) as it:
                files = [(e.stat().st_mtime, e.stat().st_size, e.path) for e in it if e.is_file(follow_symlinks=False)]
        except OSError:
            return 0
        total = sum(size for _, size, _ in files)
        gone = 0
        if total <= cap:
            return 0
        for _at, size, path in sorted(files):
            if total <= cap * 0.9:
                break
            with contextlib.suppress(OSError):
                os.remove(path)
                total -= size
                gone += 1
        return gone


def drop_caches() -> None:
    """The server was turned off: what it kept of people's music goes."""
    shutil.rmtree(art_dir(), ignore_errors=True)


def cover(source: dict[str, Any], size: int, has: str = "") -> tuple[bytes | None, str, str] | None:
    """(picture bytes, content type, ETag) for a cover (subsonic_view.cover_source), made `size` pixels
    at most, or None when it can't be read. Bytes are None when `has` (If-None-Match) holds the ETag
    already: nothing was read then."""
    path = checked(str(source.get("path") or ""))
    if not path:
        return None
    picture = ""
    if source.get("file"):
        picture = checked(os.path.join(os.path.dirname(path), str(source["file"])))
        if not picture:
            return None
        try:
            st = os.stat(picture)
        except OSError:
            return None
        key = hashlib.blake2b(f"{picture}\0{st.st_mtime_ns}\0{st.st_size}".encode(), digest_size=8).hexdigest()
    else:
        key = str(source.get("hash") or "")
        if not key:  # a song read before music-2 has no picture hash
            try:
                st = os.stat(path)
            except OSError:
                return None
            key = hashlib.blake2b(f"{path}\0{st.st_mtime_ns}".encode(), digest_size=8).hexdigest()
    tag = f'"{key}-{size}"'
    if has and tag in has:
        return None, "", tag
    step = _step(size)
    name = f"{key}-{step}"
    kept = os.path.join(art_dir(), name)
    try:
        with open(kept, "rb") as f:
            data = f.read()
        if time.time() - os.stat(kept).st_mtime > 3600:
            os.utime(kept)  # read lately: dropped last
    except OSError:
        raw = _raw(picture or path, picture)
        if raw is None:
            return None
        data, kind = _small(raw, _kind(raw, picture), step) if step else (raw, _kind(raw, picture))
        if data is raw and step:  # not a picture Pillow reads: sent as it is, not kept
            return raw, kind, tag
        _keep(name, data)
    if size and size != step:
        data, kind = _small(data, _kind(data, picture), size)
    else:
        kind = _kind(data, picture)
    return data, kind, tag
