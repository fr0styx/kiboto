"""
Seek previews: small pictures of a video every few seconds, in tile sheets with a WebVTT index
(the format Jellyfin and video.js thumbnail plugins read: each cue points at sheet.jpg#xywh=...).

Made in the background, one video at a time at the lowest CPU priority, only for videos someone
opened, and never while the video's disk sleeps (the request is dropped; opening the video again
asks again). Only keyframes are decoded, one per step, found by seeking. Kept in
data/cache/trickplay on the system disk, keyed by the file's path, size and modification time,
and trimmed to a size limit, least recently made first. A video inside an open encrypted folder
gets none: its frames would sit readable on the system disk after the folder is locked (NSEC-3).
"""

from __future__ import annotations

import collections
import contextlib
import hashlib
import json
import logging
import os
import shutil
import threading
import time
from collections.abc import Callable

logger = logging.getLogger("kiboto.trickplay")

TILE_W = 240
COLS = ROWS = 10
MIN_STEP_S = 10.0
MAX_TILES = 600
CACHE_LIMIT_BYTES = 512 * 1024 * 1024
_VERSION = "1"
_queue: collections.deque[str] = collections.deque()
_queued: set[str] = set()
_lock = threading.Lock()
_worker: list[threading.Thread] = []


def cache_dir() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "cache", "trickplay")


def _folder(path: str) -> str:
    st = os.stat(path)
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}"
    return os.path.join(cache_dir(), hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest())


def manifest(path: str) -> dict | None:
    try:
        with open(os.path.join(_folder(path), "manifest.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _webp_supported() -> bool:
    from PIL import features

    return bool(features.check("webp"))


def sheet_media_type(sheet_path: str) -> str:
    """Content-Type for a cached trickplay sheet based on magic bytes, then extension."""
    base = os.path.realpath(cache_dir())
    safe_path = os.path.realpath(sheet_path)
    if not safe_path.startswith(base.rstrip(os.sep) + os.sep):
        return "image/jpeg"
    try:
        with open(safe_path, "rb") as f:
            head = f.read(12)
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if head[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
    except OSError:
        logger.debug("Could not sniff trickplay sheet header")
    return "image/webp" if safe_path.lower().endswith(".webp") else "image/jpeg"


def sheet_file(path: str, n: int) -> str | None:
    m = manifest(path)
    idx = int(n)
    if m is None or not 0 <= idx < int(m["sheets"]):
        return None
    base = os.path.realpath(cache_dir())
    prefix = base.rstrip(os.sep) + os.sep
    folder = _folder(path)
    webp = os.path.realpath(os.path.join(folder, f"{idx}.webp"))
    if not webp.startswith(prefix):
        return None
    if os.path.isfile(webp):
        return webp
    jpg = os.path.realpath(os.path.join(folder, f"{idx}.jpg"))
    if not jpg.startswith(prefix):
        return None
    return jpg


def _stamp(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def vtt(path: str, sheet_url: Callable[[int], str]) -> str | None:
    """The WebVTT index; `sheet_url(n)` is the address of sheet n."""
    m = manifest(path)
    if m is None:
        return None
    lines = ["WEBVTT", ""]
    per = COLS * ROWS
    for i in range(m["count"]):
        start, end = i * m["step"], min((i + 1) * m["step"], m["duration"])
        x, y = (i % per) % COLS * m["tile_w"], (i % per) // COLS * m["tile_h"]
        lines += [
            f"{_stamp(start)} --> {_stamp(end)}",
            f"{sheet_url(i // per)}#xywh={x},{y},{m['tile_w']},{m['tile_h']}",
            "",
        ]
    return "\n".join(lines)


def offered(path: str) -> bool:
    """Whether the video may have seek previews: not inside an encrypted folder."""
    from backend.encrypted_places import inside_encrypted

    return not inside_encrypted(path)


def queue(path: str) -> bool:
    """Asks for the previews of a video someone opened; False when they exist, are already asked
    for, or are never made (inside an encrypted folder)."""
    if not offered(path) or manifest(path) is not None:
        return False
    with _lock:
        if path in _queued:
            return False
        _queued.add(path)
        _queue.append(path)
        if not (_worker and _worker[0].is_alive()):
            t = threading.Thread(target=_drain, name="trickplay", daemon=True)
            _worker[:] = [t]
            t.start()
    return True


def _low_priority() -> None:
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 19)  # Linux: this thread only
    except (AttributeError, OSError):
        logger.debug("Could not lower the preview thread's priority", exc_info=True)


def _drain() -> None:
    _low_priority()
    while True:
        with _lock:
            if not _queue:
                return
            path = _queue.popleft()
        try:
            make(path)
        except (OSError, ValueError, RuntimeError) as e:
            logger.info("No seek previews for %s: %s", os.path.basename(path), e)
        finally:
            with _lock:
                _queued.discard(path)


def _asleep(path: str) -> bool:
    from backend.services.sleep_wait import path_asleep

    return path_asleep(path)


def make(path: str, asleep: Callable[[str], bool] | None = None) -> bool:
    """Makes the sheets and manifest; False when the disk sleeps, the file has no video or it is
    inside an encrypted folder."""
    asleep = asleep or _asleep
    from backend.services import media_info

    if not offered(path):
        return False
    if asleep(path):
        logger.info("Seek previews wait: the disk of %s is asleep", os.path.basename(path))
        return False
    info = media_info.probe(path) or {}
    duration = float(info.get("duration") or 0)
    if not info.get("video") or duration <= 0:
        return False
    step = max(MIN_STEP_S, duration / MAX_TILES)
    folder = _folder(path)
    tmp = f"{folder}.{threading.get_ident()}.tmp"
    os.makedirs(tmp, exist_ok=True)
    try:
        tiles = _tiles(path, duration, step)
        if not tiles:
            return False
        tile_w, tile_h = tiles[0].size
        sheets = _write_sheets(tmp, tiles, tile_w, tile_h)
        meta = {
            "step": step,
            "duration": duration,
            "count": len(tiles),
            "tile_w": tile_w,
            "tile_h": tile_h,
            "sheets": sheets,
            "made": time.time(),
        }
        from backend.fsutil import atomic_write_json

        atomic_write_json(os.path.join(tmp, "manifest.json"), meta)
        shutil.rmtree(folder, ignore_errors=True)
        os.replace(tmp, folder)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    prune()
    return True


def _tiles(path: str, duration: float, step: float) -> list:
    import av
    from av.error import FFmpegError

    from backend.services import media_info

    tiles = []
    with av.open(path) as container:
        stream = media_info.main_video(container)
        if stream is None:
            return []
        stream.codec_context.thread_count = 1  # decode one selected frame at a time
        stream.codec_context.skip_frame = "NONKEY"  # keyframes only: one decode per step
        base = (container.start_time or 0) / 1_000_000
        t = 0.0
        while t < duration and len(tiles) < MAX_TILES:
            try:
                container.seek(int((base + t) * 1_000_000), stream=None)
                frame = next(container.decode(stream), None)
            except (FFmpegError, StopIteration):
                frame = None
            if frame is None:
                break
            img = frame.to_image(threads=1)
            rotation = getattr(frame, "rotation", 0) or 0
            if rotation:
                img = img.rotate(rotation, expand=True)
            h = max(2, round(img.height * TILE_W / img.width))
            tiles.append(img.resize((TILE_W, h)))
            t += step
    return tiles


def _write_sheets(folder: str, tiles: list, tile_w: int, tile_h: int) -> int:
    from PIL import Image

    per = COLS * ROWS
    use_webp = _webp_supported()
    count = 0
    for n in range(0, len(tiles), per):
        chunk = tiles[n : n + per]
        rows = (len(chunk) + COLS - 1) // COLS
        sheet = Image.new("RGB", (tile_w * min(COLS, len(chunk)), tile_h * rows))
        for i, tile in enumerate(chunk):
            sheet.paste(tile.resize((tile_w, tile_h)), ((i % COLS) * tile_w, (i // COLS) * tile_h))
        if use_webp:
            webp_path = os.path.join(folder, f"{count}.webp")
            try:
                sheet.save(webp_path, format="WEBP", quality=78, method=4)
            except (OSError, KeyError, ValueError):
                with contextlib.suppress(OSError):
                    os.unlink(webp_path)
                use_webp = False
                sheet.save(os.path.join(folder, f"{count}.jpg"), format="JPEG", quality=70)
        else:
            sheet.save(os.path.join(folder, f"{count}.jpg"), format="JPEG", quality=70)
        count += 1
    return count


def prune(limit: int | None = None) -> int:
    """Removes the oldest previews until the cache is under `limit`; returns how many went."""
    limit = CACHE_LIMIT_BYTES if limit is None else limit
    root = cache_dir()
    try:
        names = [n for n in os.listdir(root) if not n.endswith(".tmp")]
    except FileNotFoundError:
        return 0
    entries = []
    for n in names:
        p = os.path.join(root, n)
        try:
            size = sum(e.stat().st_size for e in os.scandir(p))
            entries.append((os.stat(p).st_mtime, size, p))
        except OSError:
            continue
    total = sum(e[1] for e in entries)
    removed = 0
    for _m, size, p in sorted(entries):
        if total <= limit:
            break
        shutil.rmtree(p, ignore_errors=True)
        total -= size
        removed += 1
    return removed
