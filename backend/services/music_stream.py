"""Kiboto's own music server (mkt-s): a song's sound and picture for a player.

Every file is read only after its path is normalised and found inside a Music folder (music_library
.within), both as written and as the disk resolves it (a link can't lead out), right where it is
opened.

Sound: the original file, or, when the player asks for a lower bit rate or another format, the song
converted with the ffmpeg libraries Kiboto has (PyAV, in this process: no program is started) to MP3,
AAC (ADTS), M4A (AAC in fragmented MP4, for iPhone players) or Opus. Since music-4 a conversion is
written into a file in data/cache/music-conv as fast as one core allows, at the lowest priority, so it
holds one of MAX_CONVERSIONS slots (half the cores, 2 to 6) for seconds, not for the song's length. The
answer follows the file while it grows; once done the file is kept, named by a hash of the song file,
format and bit rate, so a repeat play, a seek or a player's offline download gets it with ranges. A
player that finds every slot busy waits up to WAIT_S for one (or for a kept copy) before it gets the
original. A player that asks for a range waits for the whole conversion (seconds) and gets the kept
file. timeOffset converts from a point on and is not kept; estimateContentLength gives the length
before the end is known (estimate), padded so it holds. Each person has at most MAX_STREAMS answers at
once (hold_stream). Kept conversions are capped (CONV_CAP, or the administrator's lower choice), the
least recently played go first, trimmed after conversions and hourly; turning the server off drops them.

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
import itertools
import os
import secrets
import shutil
import struct
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from backend import config
from backend.config import logger
from backend.services import music_library


def _cores() -> int:
    """The cores this process may use (a container's limit counts), else the machine's."""
    affinity = getattr(os, "sched_getaffinity", None)  # Linux only
    try:
        return len(affinity(0)) if affinity else (os.cpu_count() or 2)
    except OSError:
        return os.cpu_count() or 2


def slots_for(cores: int) -> int:
    """Conversions at once: half the cores, at least 2 and at most 6."""
    return max(2, min(6, cores // 2))


MAX_CONVERSIONS = slots_for(_cores())
WAIT_S = 10.0  # a player waits this long for a free slot before it gets the original file
WHOLE_S = 30.0  # a player asking for a range waits this long for the whole conversion
POLL_S = 0.1
IDLE_S = 60.0
MAX_S = 3 * 3600.0
MAX_STREAMS = 4  # answers at once per person
HOLD_S = 3600.0  # a hold never given back (a lost answer) counts no longer than this
MIN_KBPS, MAX_KBPS, OPUS_MAX_KBPS = 32, 320, 510
ESTIMATE_ROOM, ESTIMATE_EXTRA = 1.02, 8192
READ_CHUNK = 128 * 1024
MAX_PICTURE = 20 * 1024 * 1024
MAX_SIDE = 1500
# format asked -> (encoder, container, content type, sample rate, sample format)
FORMATS = {
    "mp3": ("libmp3lame", "mp3", "audio/mpeg", 44100, "s16p"),
    "aac": ("aac", "adts", "audio/aac", 48000, "fltp"),
    "m4a": ("aac", "ipod", "audio/mp4", 48000, "fltp"),
    "opus": ("libopus", "ogg", "audio/ogg", 48000, "s16"),
}
EXTENSIONS = {"mp3": "mp3", "aac": "aac", "m4a": "m4a", "opus": "opus"}
# M4A is written in fragments, so a player can start before it is done
MUX_OPTIONS = {"m4a": {"movflags": "frag_keyframe+empty_moov+default_base_moof"}}
# Opus keeps close to the bit rate asked, so an estimated length holds
ENCODER_OPTIONS = {"opus": {"vbr": "constrained"}}
DEFAULT_FORMAT = "mp3"
_SLOTS = threading.BoundedSemaphore(MAX_CONVERSIONS)
_USABLE: dict[str, bool] = {}
_STREAMS: dict[str, dict[int, float]] = {}
_NUMBERS = itertools.count(1)
CONV_DIR = ""  # tests point it at their own folder; else data/cache/music-conv
CONV_CAP = 2 * 1024 * 1024 * 1024
TRIM_CONV_EVERY = 10  # conversions kept between two looks at the cache's size
_CONVS = {"written": 0}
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


def plan(song: dict[str, Any], max_kbps: int, fmt: str, preferred: str = "") -> tuple[str, int] | None:
    """(format, kbps) when the song is converted, None when the original file is sent. `preferred` is the
    person's own format for converted songs (My account › Music), used when the player names none. Bit
    rates are kept within 32–320 kbps (510 for Opus); a lossy song is never made bigger."""
    fmt = (fmt or "").lower()
    if fmt == "raw":
        return None
    own = str(song.get("suffix") or "").lower()
    rate = int(song.get("bitrate") or 0)
    if fmt in FORMATS and fmt != own:
        chosen, kbps = fmt, max_kbps or 192
    elif max_kbps and (rate == 0 or rate > max_kbps):
        chosen = fmt if fmt in FORMATS else (preferred if preferred in FORMATS else DEFAULT_FORMAT)
        kbps = max_kbps
    else:
        return None
    if not usable(chosen):  # this NAS's ffmpeg libraries lack the encoder: MP3, else the file
        if not usable(DEFAULT_FORMAT):
            return None
        chosen = DEFAULT_FORMAT
    return chosen, max(MIN_KBPS, min(kbps, OPUS_MAX_KBPS if chosen == "opus" else MAX_KBPS))


def usable(fmt: str) -> bool:
    """Whether the ffmpeg libraries here have the format's encoder (looked up once)."""
    if fmt not in _USABLE:
        try:
            from av.codec.codec import Codec

            Codec(FORMATS[fmt][0], "w")
            _USABLE[fmt] = True
        except (ImportError, ValueError, KeyError):
            _USABLE[fmt] = False
    return _USABLE[fmt]


def missing_formats() -> list[str]:
    """The formats a player can't get converted to here (shown to administrators)."""
    return [fmt for fmt in FORMATS if not usable(fmt)]


def estimate(seconds: float, kbps: int, fmt: str = "") -> int:
    """Content-Length for a song still being converted (estimateContentLength): its length at the bit rate
    with a little room for the container, so the end is padded, not cut."""
    if seconds <= 0 or kbps <= 0:
        return 0
    return int(seconds * kbps * 125 * ESTIMATE_ROOM) + ESTIMATE_EXTRA


def conv_dir() -> str:
    return CONV_DIR or os.path.join(config.DATA_DIR, "cache", "music-conv")


def _key(path: str, fmt: str, kbps: int) -> str:
    """The kept conversion's name: a hash of the file (path, size, last change), format and bit rate."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    text = f"{path}\0{st.st_mtime_ns}\0{st.st_size}\0{fmt}\0{kbps}"
    return hashlib.blake2b(text.encode(), digest_size=12).hexdigest()


class _Job:
    """One conversion being written: readers follow its file while it grows."""

    def __init__(self, key: str, part: str, final: str):
        self.key, self.part, self.final = key, part, final
        self.done, self.stop = threading.Event(), threading.Event()
        self.ok = False
        self.readers = 0


_JOBS: dict[str, _Job] = {}
_LOCK = threading.Lock()


def _convert(path: str, fmt: str, kbps: int, out_file: io.BufferedWriter, offset: float, stop: threading.Event) -> None:
    import av

    encoder, container, _type, rate, sample_format = FORMATS[fmt]
    deadline = time.monotonic() + MAX_S
    with av.open(path, "r") as src, av.open(out_file, mode="w", format=container, options=MUX_OPTIONS.get(fmt)) as out:
        ain = src.streams.audio[0]
        if offset > 0:
            src.seek(int(offset * 1_000_000))  # the nearest point before, in AV_TIME_BASE
        aout: Any = out.add_stream(encoder, rate=rate, options=ENCODER_OPTIONS.get(fmt))  # an encoder named by a table
        aout.codec_context.layout = "stereo"
        aout.codec_context.bit_rate = kbps * 1000
        resampler = av.AudioResampler(format=sample_format, layout="stereo", rate=rate)
        for frame in src.decode(ain):
            if stop.is_set():
                raise BrokenPipeError("the player stopped")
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


def _work(job: _Job, path: str, fmt: str, kbps: int, offset: float, out_file: io.BufferedWriter) -> None:
    from backend.services.thread_priority import lower_this_thread

    lower_this_thread(19)
    try:
        from av.error import FFmpegError

        stopped: tuple[type[BaseException], ...] = (FFmpegError, OSError, ValueError, TimeoutError)
    except ImportError:
        stopped = (OSError, ValueError, TimeoutError)
    try:
        with out_file:
            _convert(path, fmt, kbps, out_file, offset, job.stop)
        job.ok = True
    except stopped as e:
        logger.info("[Music] a conversion stopped: %s", type(e).__name__)
    except (ImportError, IndexError):
        logger.warning("[Music] a song could not be converted (no sound track, or no ffmpeg libraries)")
    finally:
        _SLOTS.release()
        _finish(job)


def _finish(job: _Job) -> None:
    with _LOCK:
        if job.key:
            _JOBS.pop(job.key, None)
            with contextlib.suppress(OSError):  # the cache was dropped meanwhile: readers still have it open
                if job.ok:
                    os.replace(job.part, job.final)
                else:
                    os.remove(job.part)
    job.done.set()
    if job.ok and job.key:
        _CONVS["written"] += 1
        if _CONVS["written"] % TRIM_CONV_EVERY == 0:
            trim_conversions()


class Converted:
    """A converted song for one answer: a kept file (`path`, sent with ranges), or a conversion being
    written that `chunks` follows as it grows."""

    def __init__(self, fmt: str, path: str = "", job: _Job | None = None, reader: Any = None):
        self.fmt, self.media, self.path, self.job, self.reader = fmt, FORMATS[fmt][2], path, job, reader

    def _close(self) -> None:
        job = self.job
        if self.reader is not None:
            self.reader.close()
            self.reader = None
            if job is not None:
                with _LOCK:
                    job.readers -= 1
                    if job.readers <= 0 and not job.key:  # nobody hears a partial conversion now
                        job.stop.set()

    def written(self) -> int:
        try:
            return os.fstat(self.reader.fileno()).st_size if self.reader is not None else 0
        except (OSError, ValueError):
            return 0

    async def chunks(self, length: int = 0) -> AsyncIterator[bytes]:
        """The conversion as it is written; with `length`, exactly that many bytes (padded at the end)."""
        job, sent, idle_since = self.job, 0, time.monotonic()
        try:
            while job is not None and self.reader is not None and (not length or sent < length):
                finished = job.done.is_set()
                data = await asyncio.to_thread(self.reader.read, READ_CHUNK)
                if data:
                    data = data[: length - sent] if length else data
                    sent, idle_since = sent + len(data), time.monotonic()
                    yield data
                elif finished or time.monotonic() - idle_since > IDLE_S:
                    break
                else:
                    await asyncio.sleep(POLL_S)
            if length and sent < length and job is not None and job.ok:
                for part in _padding(length - sent, self.fmt):
                    yield part
        finally:
            self._close()


def _padding(n: int, fmt: str) -> list[bytes]:
    """n bytes players skip after the sound: an MP4 "free" box for M4A, zeros for the others."""
    head = struct.pack(">I4s", n, b"free") if fmt == "m4a" and n >= 8 else b""
    rest = n - len(head)
    return ([head] if head else []) + [bytes(min(READ_CHUNK, rest - at)) for at in range(0, rest, READ_CHUNK)]


class Ticket:
    """A conversion asked for (start_conversion): `ready` waits for a free slot, a kept file or a
    conversion of the same song already being written."""

    def __init__(self, path: str, fmt: str, kbps: int, offset: float = 0.0):
        self.path, self.fmt, self.kbps, self.offset = path, fmt, kbps, max(0.0, offset)
        self.key = "" if self.offset else _key(path, fmt, kbps)  # a conversion from a point on is not kept
        name = f"{self.key}.{EXTENSIONS[fmt]}"
        self.final = os.path.join(conv_dir(), name) if self.key else ""

    def _kept(self) -> Converted | None:
        if not self.final:
            return None
        try:
            os.utime(self.final)  # read now: dropped last
        except OSError:
            return None
        return Converted(self.fmt, path=self.final)

    def _try(self) -> Converted | None | bool:
        """A kept file, the same conversion followed, or a new one started; None while every slot is
        busy; False when it can't be written here."""
        with _LOCK:
            kept = self._kept()
            if kept:
                return kept
            job = _JOBS.get(self.key) if self.key else None
            if job is not None:
                try:
                    reader = open(job.part, "rb")  # noqa: SIM115 (the answer closes it)
                except OSError:
                    return False
                job.readers += 1
                return Converted(self.fmt, job=job, reader=reader)
            if not _SLOTS.acquire(blocking=False):
                return None
            try:
                return self._start()
            except OSError:
                _SLOTS.release()
                logger.warning("[Music] a conversion could not be written to the system disk's data folder")
                return False

    def _start(self) -> Converted:
        folder = conv_dir()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        part = (self.final or os.path.join(folder, f"from-{secrets.token_hex(8)}")) + ".part"
        out_file = open(part, "wb")  # noqa: SIM115 (the conversion's thread closes it)
        try:
            reader = open(part, "rb")  # noqa: SIM115 (the answer closes it)
        except OSError:
            out_file.close()
            raise
        if not self.key:  # nobody else reads it, and nothing is left behind
            with contextlib.suppress(OSError):
                os.remove(part)
        job = _Job(self.key, part, self.final)
        job.readers = 1
        if self.key:
            _JOBS[self.key] = job
        args = (job, self.path, self.fmt, self.kbps, self.offset, out_file)
        threading.Thread(target=_work, args=args, name="music-convert", daemon=True).start()
        return Converted(self.fmt, job=job, reader=reader)

    async def ready(self, whole: bool = False) -> Converted | None:
        """The converted song, or None (the original file is sent then) when no slot came free within
        WAIT_S or the conversion failed before its first bytes. `whole`: the player asks for a range, so
        a conversion still being written is waited for (up to WHOLE_S) and sent as a kept file."""
        whole = whole and bool(self.key)
        deadline = time.monotonic() + WAIT_S
        got = self._try()
        while got is None and time.monotonic() < deadline:
            await asyncio.sleep(POLL_S)
            got = self._try()
        if not isinstance(got, Converted):
            return None
        job = got.job
        if job is None:
            return got
        until = time.monotonic() + (WHOLE_S if whole else WAIT_S)
        while time.monotonic() < until:
            if job.done.is_set() or (not whole and got.written()):
                break
            await asyncio.sleep(POLL_S)
        if job.done.is_set() and not got.written() and not job.ok:
            got._close()
            return None
        if whole and job.ok and await asyncio.to_thread(os.path.exists, self.final):
            got._close()
            return Converted(self.fmt, path=self.final)
        return got


def start_conversion(path: str, fmt: str, kbps: int, offset: float = 0.0) -> Ticket | None:
    """A conversion of the song to ask for (Ticket.ready), or None when the file is outside the Music
    folders or the format is unknown."""
    path = checked(path)
    if not path or fmt not in FORMATS:
        return None
    return Ticket(path, fmt, kbps, offset)


def conv_cap() -> int:
    """The kept conversions' cap in bytes: the administrator's choice (music_phones), else CONV_CAP."""
    from backend.services import music_phones

    mb = music_phones.conv_cap_mb()
    return mb * 1024 * 1024 if mb else CONV_CAP


def _kept_files() -> list[tuple[float, int, str]]:
    try:
        with os.scandir(conv_dir()) as it:
            return [(e.stat().st_mtime, e.stat().st_size, e.path) for e in it if e.is_file(follow_symlinks=False)]
    except OSError:
        return []


def conv_bytes() -> int:
    """What the kept conversions use on the system disk now."""
    return sum(size for _, size, _ in _kept_files())


def trim_conversions(cap: int | None = None) -> int:
    """Drops the least recently played conversions until they are under 90% of the cap, and parts a
    stopped Kiboto left behind; how many went. Conversions being written stay."""
    cap = conv_cap() if cap is None else cap
    with _TRIM:
        files = _kept_files()
        with _LOCK:
            busy = {job.part for job in _JOBS.values()}
        now, total, gone = time.time(), sum(size for _, size, _ in files), 0
        for at, size, path in sorted(files):
            stale = path.endswith(".part") and path not in busy and now - at > MAX_S
            if (total <= cap * 0.9 and not stale) or path in busy:
                continue
            with contextlib.suppress(OSError):
                os.remove(path)
                total -= size
                gone += 1
        return gone


def hold_stream(user: str) -> Callable[[], None] | None:
    """One of the person's MAX_STREAMS answers at once: the call that gives it back, or None when they
    have that many already (a runaway player can't use up the server)."""
    now = time.monotonic()
    with _LOCK:
        mine = {n: at for n, at in _STREAMS.get(user, {}).items() if now - at < HOLD_S}
        if len(mine) >= MAX_STREAMS:
            _STREAMS[user] = mine
            return None
        number = next(_NUMBERS)
        mine[number] = now
        _STREAMS[user] = mine

    def give_back() -> None:
        with _LOCK:
            held = _STREAMS.get(user)
            if held is not None:
                held.pop(number, None)
                if not held:
                    _STREAMS.pop(user, None)

    return give_back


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


def resized(data: bytes, mime: str, size: int) -> tuple[bytes, str]:
    """A picture made `size` pixels at most on its long side (a JPEG), or as it is for 0 (music-8: the
    online covers)."""
    return _small(data, mime, size)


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
    """The server was turned off: what it kept of people's music goes (covers and conversions)."""
    shutil.rmtree(art_dir(), ignore_errors=True)
    shutil.rmtree(conv_dir(), ignore_errors=True)


def _cover_cache_key(source: dict[str, Any]) -> str:
    """Deterministic system-disk cache key from SQLite metadata only (zero disk stat on shares)."""
    if source.get("file"):
        folder = os.path.dirname(str(source.get("path") or ""))
        raw = f"{folder}\0{source['file']}"
        return "dir-" + hashlib.blake2b(raw.encode("utf-8"), digest_size=8).hexdigest()
    return str(source.get("hash") or "")


def cached_cover(source: dict[str, Any], size: int, has: str = "") -> tuple[bytes | None, str, str] | None:
    """Zero-wake cover lookup from system-disk art cache (both embedded and folder covers).
    Returns (bytes | None, mime, etag) on cache/ETag hit without stat-ing the share/pool, else None."""
    key = _cover_cache_key(source)
    if not key:
        return None
    tag = f'"{key}-{size}"'
    if has and tag in has:
        return None, "", tag
    step = _step(size)
    kept = os.path.join(art_dir(), f"{key}-{step}")
    try:
        with open(kept, "rb") as f:
            data = f.read()
        if time.time() - os.stat(kept).st_mtime > 3600:
            os.utime(kept)
    except OSError:
        return None
    if size and size != step:
        data, kind = _small(data, _kind(data, str(source.get("file") or "")), size)
    else:
        kind = _kind(data, str(source.get("file") or ""))
    return data, kind, tag


def cover(source: dict[str, Any], size: int, has: str = "") -> tuple[bytes | None, str, str] | None:
    """(picture bytes, content type, ETag) for a cover (subsonic_view.cover_source), made `size` pixels
    at most, or None when it can't be read or its drive is asleep. Bytes are None when `has` (If-None-Match)
    holds the ETag already: nothing on the share/pool was read then."""
    hit = cached_cover(source, size, has)
    if hit is not None:
        return hit
    raw_path = str(source.get("path") or "")
    if not raw_path:
        return None
    from backend.services import sleep_wait

    if sleep_wait.path_asleep(raw_path):
        return None
    path = checked(raw_path)
    if not path:
        return None
    picture = ""
    if source.get("file"):
        picture = checked(os.path.join(os.path.dirname(path), str(source["file"])))
        if not picture:
            return None
        key = _cover_cache_key(source)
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
