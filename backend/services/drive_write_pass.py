"""The write pass of the new-drive check: a pattern written over the whole drive, then read back and
compared, so every part of it has held data once before it is trusted with any.

It erases the drive. So it is allowed only on Kiboto OS (beside another NAS system that system owns
the drives), only on a drive that is in no pool, holds nothing (no partition, no file system or
other signature, nothing mounted, nothing built on it) and is not the system's own, and only after
the person typed the drive's serial number (or its model when it reports none). Where the host door
runs, the writing happens there (op drive_check.write_span), and the door checks all of that again
for every span it writes: the web process cannot write to a drive by itself, and a drive whose /dev
name now belongs to another drive (after a restart) is refused because its serial differs.

Why not badblocks: it is on the image (e2fsprogs), but it counts blocks in 32 bits, so with
`-b 4096` it stops at 16 TiB, and its four patterns take eight passes (days on a large drive). One
pattern is written here: each 4 KiB block carries its own position, so a write that lands in the
wrong place is found as surely as one that does not stick.

Two programs are started here (tests/adr6_spawn_baseline.json): lsblk, which reads udev's records
and needs no root, and blkid, which probes the drive and runs only in check(), the door's side
(ops drive_check.may_erase and drive_check.write_span)."""

import errno
import json
import mmap
import os
import re
import struct
import threading
import time
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.proc import run_bounded

CHUNK = 4 * 1024 * 1024
BLOCK = 4096
SPAN = 512 * 1024**2  # what one call writes or reads (a door call each); stopping waits at most this long
SPAN_MAX = 8 * 1024**3
WAIT_SECS = 120.0  # how long a span waits for the one before it on the same drive to let go
# the full check (every pool listed, the drive probed) runs on a drive's first span and then at
# least this often; the spans in between check the drive cheaply (quick_check): an 18 TB drive
# takes some 67,000 spans (R5-SECSTORE-9)
FULL_EVERY_SECS = 300.0
MARK = b"KIBOTO NEW-DRIVE CHECK  "  # 24 bytes, then the block's position (8 bytes)
FILL = 0xA5  # the rest of each block: alternate bits, as badblocks' first pattern
PHASES = ("write", "verify")


def refuse(key: str, sentence: str) -> SaidError:
    """A refusal the page words (srv.burn_in_<key>); the key comes back through the door too."""
    return SaidError(sentence, f"burn_in_{key}")


def refusal_key(e: Exception) -> str:
    """The key of a refusal from refuse(), here or through the door ("" for any other error)."""
    text = getattr(e, "text", None)
    key = str((text or {}).get("msg_key", "")) if isinstance(text, dict) else ""
    return key.removeprefix("srv.burn_in_") if key.startswith("srv.burn_in_") else ""


# --- may this drive be erased? --------------------------------------------------------------------
def edition_allows() -> bool:
    """Kiboto OS only: Companion leaves the drives to the system it runs beside, or to plain Linux."""
    from backend.services import edition_features

    return edition_features.column() == "os"


def identities() -> dict[str, dict[str, str]]:
    """Each whole drive's serial number, model and what lsblk knows is on it, from the kernel's and
    udev's records: no drive is read, so none is woken."""
    try:
        r = run_bounded(
            ["lsblk", "-J", "-d", "-b", "-o", "NAME,SERIAL,MODEL,FSTYPE,PTTYPE"],
            timeout=10,
            capture_output=True,
            text=True,
        )
    except OSError:
        logger.debug("[DriveCheck] lsblk could not be run", exc_info=True)
        return {}
    rows: list[Any] = []
    if r.returncode == 0:
        try:
            rows = json.loads(r.stdout or "{}").get("blockdevices") or []
        except (ValueError, AttributeError):
            rows = []
    return {
        str(row.get("name")): {k: str(row.get(k) or "").strip() for k in ("serial", "model", "fstype", "pttype")}
        for row in rows
        if isinstance(row, dict) and row.get("name")
    }


def identity(dev: str) -> dict[str, str]:
    return identities().get(dev) or {"serial": "", "model": "", "fstype": "", "pttype": ""}


def confirm_word(ident: dict[str, str]) -> str:
    """What the person types to allow the erase: the serial number, or the model when the drive
    reports no serial; "" when it reports neither (then it is not erased: it cannot be told apart)."""
    return ident.get("serial") or ident.get("model") or ""


def signatures(dev: str) -> str:
    """Whatever blkid finds on the drive itself (a partition table, a file system, a pool's or an
    array's label), probed on the drive: "" when there is nothing. The drive is awake: it is being
    checked. A probe that fails says "unknown", which refuses as surely as a signature."""
    from backend.services import drive_check

    try:
        r = run_bounded(
            ["blkid", "-p", "-o", "export", os.path.join(drive_check.DEV_DIR, dev)],
            timeout=30,
            capture_output=True,
            text=True,
        )
    except OSError:
        logger.debug("[DriveCheck] blkid could not be run", exc_info=True)
        return "unknown"
    if r.returncode == 2 and not (r.stdout or "").strip():
        return ""  # blkid's own answer for "nothing found"
    found = re.findall(r"^(TYPE|PTTYPE)=(\S+)", r.stdout or "", re.M)
    return ",".join(v for _, v in found) or "unknown"


def check(dev: str, confirm: str, probe: bool = True) -> str:
    """The drive's kernel name when it may be erased now with this confirmation; else raises the
    refusal. `probe` False skips reading the drive (for showing whether erasing would be offered)."""
    from backend.services import drive_check

    name = drive_check.kernel_name(dev)
    if name is None or drive_check.size_bytes(name) <= 0:
        raise refuse("no_drive", "That drive is not there.")
    if not edition_allows():
        raise refuse("edition", "Erasing a drive during its check is for Kiboto OS only.")
    why = drive_check.in_use(name)
    if why:
        raise refuse(f"in_use_{why}", "This drive is in use, so it is not erased.")
    if drive_check.parts(name) != [name]:
        raise refuse("partitions", "This drive has partitions, so it is not erased. Erase it in Storage first.")
    ident = identity(name)
    if ident["fstype"] or ident["pttype"] or (probe and signatures(name)):
        raise refuse(
            "signatures", "Something is written on this drive, so it is not erased. Erase it in Storage first."
        )
    word = confirm_word(ident)
    if not word:
        raise refuse("no_identity", "This drive reports no serial number or model, so it is not erased.")
    if (confirm or "").strip() != word:
        raise refuse("confirm", "Type the drive's serial number exactly to erase it.")
    return name


def quick_check(dev: str, confirm: str) -> str:
    """The drive's kernel name when the cheap checks still pass: the same drive (its serial or
    model as typed), Kiboto OS, no partitions, nothing mounted from it or built on it. From the
    kernel's and udev's records only; the pools and the drive's own contents are left to check()."""
    from backend.services import drive_check

    name = drive_check.kernel_name(dev)
    if name is None or drive_check.size_bytes(name) <= 0:
        raise refuse("no_drive", "That drive is not there.")
    if not edition_allows():
        raise refuse("edition", "Erasing a drive during its check is for Kiboto OS only.")
    names = drive_check.parts(name)
    if names != [name]:
        raise refuse("partitions", "This drive has partitions, so it is not erased. Erase it in Storage first.")
    if drive_check._mounted() & set(names):
        raise refuse("in_use_mounted", "This drive is in use, so it is not erased.")
    try:
        held = os.listdir(os.path.join(drive_check.HOST_SYS, "block", name, "holders"))
    except OSError:
        held = []
    if held:
        raise refuse("in_use_held", "This drive is in use, so it is not erased.")
    word = confirm_word(identity(name))
    if not word or (confirm or "").strip() != word:
        raise refuse("confirm", "Type the drive's serial number exactly to erase it.")
    return name


_FULL: dict[tuple[str, str], float] = {}  # (drive, confirmation): when the full check last passed


def reset_for_tests() -> None:
    _FULL.clear()


def _checked(dev: str, confirm: str, start: int, full: bool = False) -> str:
    """check() on a drive's first span, when asked, and at least every FULL_EVERY_SECS; else the
    cheap quick_check(). A refusal forgets the drive, so its next span is checked in full."""
    key = (dev, (confirm or "").strip())
    last = _FULL.get(key)
    try:
        if full or start == 0 or last is None or time.monotonic() - last >= FULL_EVERY_SECS:
            name = check(dev, confirm)
            _FULL[key] = time.monotonic()
            return name
        return quick_check(dev, confirm)
    except (OSError, ValueError):  # SaidError is a ValueError
        _FULL.pop(key, None)
        raise


# --- the pattern ----------------------------------------------------------------------------------
def pattern(offset: int, length: int) -> bytes:
    """What the drive holds from `offset` for `length` bytes once written: every 4 KiB block is the
    mark, the block's own position, then the fill."""
    block = bytearray(MARK + b"\0" * 8 + bytes([FILL]) * (BLOCK - len(MARK) - 8))
    out = bytearray(block * (length // BLOCK)) + bytearray(block[: length % BLOCK])
    at = len(MARK)
    for i in range(0, length, BLOCK):
        if i + at + 8 <= length:
            struct.pack_into(">Q", out, i + at, offset + i)
    return bytes(out)


def _open(path: str, phase: str) -> tuple[int, bool]:
    # writing holds the drive exclusively: a drive a pool, an array or a mapping claimed meanwhile
    # refuses it (EBUSY), and a pool made while a span writes is refused instead (OS9-STORAGE-9)
    flags = os.O_WRONLY | os.O_EXCL if phase == "write" else os.O_RDONLY
    past_cache = getattr(os, "O_DIRECT", 0)
    if past_cache:
        try:
            return os.open(path, flags | past_cache), True
        except OSError as e:
            if e.errno != errno.EINVAL:  # this storage cannot be worked past the cache
                raise
    return os.open(path, flags), False


def _piece(fd: int, buf: mmap.mmap, phase: str, offset: int, want: int) -> tuple[bool, bool]:
    """One piece written, or read and compared: (it failed, it read back different)."""
    from backend.services import drive_check

    expected = pattern(offset, want)
    view = memoryview(buf)[:want]
    try:
        if phase == "write":
            view[:] = expected
            done = os.pwritev(fd, [view], offset)
            return done != want, False
        got = os.preadv(fd, [view], offset)
        return False, got != want or bytes(view) != expected
    except OSError as e:
        if e.errno not in drive_check.UNREADABLE:
            raise  # the drive is gone or cannot be worked at all: that is the result
        return True, False
    finally:
        view.release()


def work(
    path: str, size: int, start: int, length: int, phase: str, cancel: threading.Event | None = None
) -> dict[str, Any]:
    """Writes the pattern over [start, start+length), or reads it back and compares. Counts the
    pieces that failed and those that read back different, and lists where (the first few).
    `cancel` set ends it early, after the piece it is on: "done" then says how far it got."""
    end = min(size, start + length)
    errors = mismatched = 0
    bad: list[int] = []
    buf = mmap.mmap(-1, CHUNK)  # page-aligned, as working past the cache needs
    fd, _direct = _open(path, phase)
    try:
        offset = start
        while offset < end and not (cancel is not None and cancel.is_set()):
            want = min(CHUNK, end - offset)
            failed, differs = _piece(fd, buf, phase, offset, want)
            if failed or differs:
                errors += failed
                mismatched += differs
                if len(bad) < 20:
                    bad.append(offset)
            offset += want
        if phase == "write":
            os.fsync(fd)
    finally:
        os.close(fd)
        buf.close()
    return {"done": offset - start, "errors": errors, "mismatched": mismatched, "bad": bad}


# --- one writer per drive -------------------------------------------------------------------------
class _Writer:
    """Held while a span works a drive; `cancel` asks that span to end early."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.cancel = threading.Event()


_WRITERS: dict[str, _Writer] = {}
_WRITERS_LOCK = threading.Lock()


def _writer(name: str) -> _Writer:
    with _WRITERS_LOCK:
        return _WRITERS.setdefault(name, _Writer())


def _take(name: str) -> tuple[_Writer, bool]:
    """The drive's writer, held, and whether it had to wait for it. A span still working the drive
    belongs to a caller that gave up on it (its answer timed out, or Kiboto restarted): it is asked
    to end, and this one waits for it, so two spans never write one drive at once. Refused when it
    does not end in time."""
    w = _writer(name)
    waited = not w.lock.acquire(blocking=False)
    if waited:
        w.cancel.set()
        logger.warning("[DriveCheck] %s: the span before is still working the drive; asked it to end", name)
        if not w.lock.acquire(timeout=WAIT_SECS):
            raise refuse(
                "still_writing", "The drive is still busy with the part it was writing before. Try again later."
            )
    w.cancel.clear()
    return w, waited


def span(dev: str, start: int, length: int, phase: str, confirm: str) -> dict[str, Any]:
    """One span of the write pass, after every check again (the door's operation)."""
    from backend.services import drive_check

    if phase not in PHASES:
        raise ValueError("phase is write or verify")
    if start < 0 or length <= 0 or length > SPAN_MAX or start % BLOCK:
        raise ValueError("start and length: a span of the drive, in 4 KiB steps")
    name = _checked(dev, confirm, start)
    w, waited = _take(name)
    try:
        if waited:  # checked again in full: the drive may have changed while the span before ended
            name = _checked(dev, confirm, start, full=True)
        size = drive_check.size_bytes(name)
        if start >= size:
            raise ValueError("start is past the end of the drive")
        if start == 0 and phase == "write":
            logger.warning("[DriveCheck] Erasing %s (%s) for its new-drive check", name, confirm)
        return work(os.path.join(drive_check.DEV_DIR, name), size, start, length, phase, w.cancel)
    finally:
        w.lock.release()
