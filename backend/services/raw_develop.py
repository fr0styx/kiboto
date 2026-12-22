"""RAW photos developed on this NAS with LibRaw (rawcv-b), when the household turned it on.

Without it Photos shows the JPEG preview the camera stored inside a RAW file (raw_preview.py). With
"Develop RAW photos on this Kiboto" on (Photos → Settings → Household; off on new installs, on where
"Also read RAW files from other cameras" was on before), the sensor data is developed by LibRaw's
dcraw_emu (Debian's libraw-bin, in Kiboto's image and in Kiboto OS's package list) with the camera's
white balance, the camera's colour matrix, sRGB output and highlight recovery (blend):

    ionice -c 3 nice -n 19 prlimit --as=<cap> -- dcraw_emu -w +M -o 1 -H 2 -q 3 -t 0 <copy>

Starting it is the one program start this file holds in tests/adr6_spawn_baseline.json (ADR 0006):
LibRaw's dcraw_emu develops a RAW photo, no root, idle priority, one at a time, 60 s, memory cap
(owner OK 15 Dec). It never runs through a shell and never as root: a web process that is root (the
container) runs it as nobody. It reads a copy of the photo in a folder of Kiboto's own data folder
that only it can open, so it sees nothing else of the person's files, and it writes its picture
there. Only one runs at a time; it is stopped after TIMEOUT_S; its address space is capped
(prlimit), and a photo whose sensor needs more memory than MEMORY_CAP is refused before it starts.

When: on demand only (the viewer's full size, zooming past the preview, the JPEG/RAW switch of a
pair, "Download as JPEG"), and in the background only for a camera whose preview is smaller than
the index's small picture needs, while Kib reads the photo (its drive is awake then). Never for a
photo in an open encrypted folder or a cloud folder: nothing of those is kept outside them.

The developed picture is kept as a high-quality JPEG in DATA_DIR/cache/raw (never beside the
photo), as the sensor stores it (no turn), keyed by path, size and change time; the household's
cap (2 GB unless changed in Photos' settings) drops the oldest first. The turn (the sidecar's, else
the camera's) is applied when a picture of it is made (raw_look.py).
"""

from __future__ import annotations

import contextlib
import glob
import hashlib
import os
import pwd
import shutil
import tempfile
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.proc import TIMED_OUT, run_bounded

TIMEOUT_S = 60.0
WAIT_S = 4.0  # an on-demand picture waits this long for the one decode; then "busy, try again"
BACKGROUND_WAIT_S = 30.0  # Kib's reading waits longer: nobody looks at it
MEMORY_CAP = 1536 * 1024 * 1024  # what LibRaw may use for one photo
BYTES_PER_PIXEL = 14  # its 4 x 16-bit picture, the raw data and the output rows
ADDRESS_SPACE = MEMORY_CAP + 512 * 1024 * 1024  # prlimit --as: libraries and threads too
MAX_FILE_BYTES = 400 * 1024 * 1024
QUALITY = 92
NICE = 19
# the white balance the picture is developed with: the camera's, LibRaw's average of the whole
# picture, or daylight (no -w: the camera's daylight multipliers; raw_look turns it to a light colour)
MODES = {"shot": ["-w"], "auto": ["-a"], "day": []}
_VERSION = "1"
_slot = threading.Lock()
_writes = [0]


class NotDeveloped(Exception):
    """The photo was not developed; `code` says why (off, busy, too_large, failed, not_here)."""

    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def program() -> str:
    """dcraw_emu where Kiboto's image (or Kiboto OS) has LibRaw, else "" (previews only, as before)."""
    from backend import media_tools

    return media_tools.program("dcraw_emu") if media_tools.libraw_version() else ""


def enabled() -> bool:
    """The household turned developing on and LibRaw is here."""
    from backend.services import photo_settings

    return bool(photo_settings.household()["develop"] and program())


def cache_dir() -> str:
    return os.path.join(config.DATA_DIR, "cache", "raw")


def cache_limit_bytes() -> int:
    from backend.services import photo_settings

    return int(photo_settings.household()["develop_cache_mb"]) * 1024 * 1024


def _key(path: str, st: os.stat_result, mode: str) -> str:
    raw = f"{_VERSION}|{path}|{st.st_size}|{st.st_mtime_ns}|{mode}"
    return hashlib.sha256(raw.encode("utf-8", "surrogateescape")).hexdigest()


def _paths(key: str) -> tuple[str, str]:
    base = os.path.join(cache_dir(), key[:2], key)
    return base + ".jpg", base + ".fail"


def cached(path: str, mode: str = "shot") -> str | None:
    """The developed picture already kept for the photo as it is now, else None (nothing starts)."""
    hit, _fail = _paths(_key(path, os.stat(path), mode))
    return hit if os.path.isfile(hit) else None


def left_alone(path: str) -> bool:
    """A photo in an open encrypted folder or a cloud folder is never developed (nothing of it is
    kept outside it)."""
    from backend.encrypted_places import inside_encrypted
    from backend.services import remote_guard

    return inside_encrypted(path) or remote_guard.under_remotes(path)


def need_bytes(path: str, st: os.stat_result) -> int:
    """About how much memory LibRaw needs for the photo: its sensor's pixels (the largest picture its
    directories describe), else a guess from the file's size."""
    from backend.services import raw_preview

    dims = raw_preview.dimensions(path)
    pixels = dims[0] * dims[1] if dims else st.st_size
    return pixels * BYTES_PER_PIXEL


def argv(src: str, mode: str) -> list[str]:
    """The command for one photo (a path that is not absolute is never passed: it could read as an
    option); [] without dcraw_emu."""
    exe = program()
    if not exe or not os.path.isabs(src) or mode not in MODES:
        return []
    cmd = [exe, *MODES[mode], "+M", "-o", "1", "-H", "2", "-q", "3", "-t", "0", src]
    prlimit = shutil.which("prlimit")
    if prlimit:
        cmd = [prlimit, f"--as={ADDRESS_SPACE}", "--", *cmd]
    nice = shutil.which("nice")
    if nice:
        cmd = [nice, "-n", str(NICE), *cmd]
    ionice = shutil.which("ionice")
    if ionice:
        cmd = [ionice, "-c", "3", *cmd]
    return cmd


def _nobody() -> tuple[int, int]:
    try:
        rec = pwd.getpwnam("nobody")
        return rec.pw_uid, rec.pw_gid
    except KeyError:
        return 65534, 65534


def run(cmd: list[str], work: str) -> int:
    """Runs dcraw_emu in `work`, never as root, with a small environment; its exit code (124 when
    it took longer than TIMEOUT_S)."""
    extra: dict[str, Any] = {}
    if os.geteuid() == 0:
        uid, gid = _nobody()
        os.chown(work, uid, gid)
        for name in os.listdir(work):
            os.chown(os.path.join(work, name), uid, gid)
        extra = {"user": uid, "group": gid, "extra_groups": []}
    env = {"PATH": "/usr/bin:/bin", "LANG": "C", "OMP_NUM_THREADS": str(max(1, (os.cpu_count() or 2) // 2))}
    done = run_bounded(cmd, timeout=TIMEOUT_S, capture_output=True, check=False, cwd=work, env=env, **extra)
    if done.returncode not in (0, TIMED_OUT):
        said = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        logger.info("[Photos] LibRaw could not develop a photo: %s", said[-1] if said else done.returncode)
    return done.returncode


RUNNER = run  # tests put a fake here (tests/conftest.py): no test starts LibRaw


def _work_dir() -> str:
    top = os.path.join(cache_dir(), "work")
    os.makedirs(top, mode=0o700, exist_ok=True)
    return tempfile.mkdtemp(prefix="dev-", dir=top)


def _copy_in(path: str, work: str) -> str:
    src = os.path.join(work, "in" + os.path.splitext(path)[1].lower())
    with open(path, "rb") as f, open(src, "wb") as out:
        shutil.copyfileobj(f, out, 1024 * 1024)
    os.chmod(src, 0o600)
    return src


def _develop_now(path: str, mode: str, hit: str, fail: str) -> str:
    from PIL import Image

    work = _work_dir()
    try:
        src = _copy_in(path, work)
        code = RUNNER(argv(src, mode), work)
        made = sorted(glob.glob(os.path.join(work, "in*.ppm")) + glob.glob(os.path.join(work, "in*.tiff")))
        if code == TIMED_OUT:  # noted too: a file that holds LibRaw that long is not tried on every look
            _note(fail)
            raise NotDeveloped("failed", f"LibRaw took longer than {TIMEOUT_S:.0f} s")
        if code != 0 or not made:
            _note(fail)
            raise NotDeveloped("failed", "LibRaw could not read this RAW file")
        try:
            with Image.open(made[0]) as img:
                img.load()
                rgb = img.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError) as e:
            _note(fail)
            raise NotDeveloped("failed", "LibRaw's picture could not be read") from e
        _store(hit, rgb)
        return hit
    finally:
        shutil.rmtree(work, ignore_errors=True)


def develop(path: str, mode: str = "shot", wait: float = WAIT_S) -> str:
    """The developed picture of the RAW file `path` (a JPEG in the cache, as the sensor stores it),
    made now when it isn't kept yet. Raises NotDeveloped (off, busy, too_large, failed, not_here)."""
    if not program():
        raise NotDeveloped("off", "LibRaw is not on this NAS")
    if left_alone(path):
        raise NotDeveloped("not_here", "Photos in encrypted or cloud folders are not developed")
    st = os.stat(path)
    hit, fail = _paths(_key(path, st, mode))
    if os.path.isfile(hit):
        _touch(hit)
        return hit
    if os.path.exists(fail):
        raise NotDeveloped("failed", "LibRaw could not read this RAW file")
    if st.st_size > MAX_FILE_BYTES or need_bytes(path, st) > MEMORY_CAP:
        raise NotDeveloped("too_large", "This RAW file needs more memory than developing may use")
    if not _slot.acquire(timeout=max(0.0, wait)):
        raise NotDeveloped("busy", "Another RAW photo is being developed")
    try:
        if os.path.isfile(hit):  # made while this one waited
            return hit
        return _develop_now(path, mode, hit, fail)
    finally:
        _slot.release()


def _note(fail: str) -> None:
    """Remembers a file LibRaw can't read, so it is not tried on every look (a new version of the
    file has another key)."""
    with contextlib.suppress(OSError):  # only a note: tried again next time when it can't be kept
        os.makedirs(os.path.dirname(fail), exist_ok=True)
        with open(fail, "wb"):
            pass


def _touch(hit: str) -> None:
    """Recently used: dropped last (touched at most once a day)."""
    with contextlib.suppress(OSError):  # the order of dropping is only a little less fair
        if time.time() - os.stat(hit).st_mtime > 86400:
            os.utime(hit)


def _store(target: str, img: Any) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.{os.getpid()}.{threading.get_ident()}.tmp"
    img.save(tmp, format="JPEG", quality=QUALITY, optimize=True)
    os.replace(tmp, target)
    _writes[0] += 1
    prune()


def used_bytes() -> int:
    """What the kept developed pictures take (Kiboto's own data folder; no drive of photos is read)."""
    total = 0
    for root, _dirs, files in os.walk(cache_dir()):
        for name in files:
            with contextlib.suppress(OSError):  # gone while counted
                total += os.stat(os.path.join(root, name)).st_size
    return total


def prune(limit: int | None = None) -> int:
    """Drops the oldest developed pictures until the cache is under 80 % of the household's cap.
    Returns the bytes freed."""
    limit = cache_limit_bytes() if limit is None else limit
    entries, total = [], 0
    for root, _dirs, files in os.walk(cache_dir()):
        if os.path.basename(root).startswith("dev-"):
            continue  # a decode at work
        for name in files:
            p = os.path.join(root, name)
            try:
                st = os.stat(p)
            except OSError:
                continue
            entries.append((st.st_mtime, st.st_size, p))
            total += st.st_size
    if total <= limit:
        return 0
    freed, goal = 0, total - int(limit * 0.8)
    for _mtime, size, p in sorted(entries):
        if freed >= goal:
            break
        with contextlib.suppress(OSError):  # gone already
            os.remove(p)
            freed += size
    logger.info("[Photos] developed RAW pictures trimmed by %.1f MB", freed / 1048576)
    return freed
