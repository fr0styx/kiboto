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
smaller (Pillow) when the player asks for a size.
"""

from __future__ import annotations

import asyncio
import io
import os
import queue
import threading
import time
from collections.abc import AsyncIterator
from typing import Any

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
