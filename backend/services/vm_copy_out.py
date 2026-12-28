"""Copy files out of a running virtual machine into a folder on the NAS, through its guest tools
(QEMU's guest agent). Nothing happens unless someone asks for a copy: there is no setting.

The machine must run and its guest agent must answer with its file commands turned on
(guest-file-open, -read, -seek and -close; some systems turn them off). Kiboto reads each file in
pieces of at most CHUNK bytes (guest-file-read, base64), never more than the file's size, and
writes them into a hidden folder of its own inside the chosen folder. Only when everything has
arrived does the file or folder move into place, under a free name ("report (2).pdf") when the
name is taken; a copy that fails or is cancelled leaves nothing behind.

A folder (Linux machines): the agent runs `find` once (guest-exec, no shell) with a fixed list of
arguments; the path is its own argument and always starts with "/", so find never reads it as an
option. The listing (type, size and path of each entry, NUL-separated) is checked entry by entry:
a name that would lead out of the folder, links, devices and names that are not UTF-8 are left out.
Windows machines, and machines whose agent may not run programs or whose find has no -printf
(BusyBox), copy single files.

Limits: MAX_BYTES and MAX_FILES per copy, MAX_DEPTH folders deep, one copy per machine at a time;
the person's space (user_spaces) and ROOM_KEPT of the pool's free space are kept as uploads keep
them. The copy is a job in the Jobs centre with its progress, and can be cancelled there.
"""

from __future__ import annotations

import base64
import binascii
import ntpath
import os
import posixpath
import re
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend import owned
from backend.config import logger
from backend.fsutil import move_dir_to_free_name, move_to_free_name, new_file
from backend.services import vm_guest
from backend.services.job_words import Words, detail_fields

# bytes asked for per guest-file-read (the agent allows 48 MiB): each read is a connection and a sync, so 48 KiB
# reads made 0.4 MB/s on real hardware (20 Dec trial); 1 MiB is ~1.4 MB of base64 per answer
CHUNK = 1024 * 1024
MAX_BYTES = 4 * 1024**3  # one copy: at most this much
MAX_FILES = 5000
MAX_DEPTH = 32
MAX_PATH = 4096
ROOM_KEPT = 1024**3  # the copy stops before the pool has less than this free
CALL_TIMEOUT = 10.0  # seconds the agent may take for one command
LIST_WAIT_S = 60.0  # seconds find may take
FILE_CMDS = ("guest-file-open", "guest-file-read", "guest-file-seek", "guest-file-close")
EXEC_CMDS = ("guest-exec", "guest-exec-status")
STAGE_PREFIX = ".kiboto-vmcopy-"
TOO_BIG = ("Up to 4 GB can be copied at once. Copy fewer files.", "vmcp.e_too_big")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_WINDOWS_PATH = re.compile(r"^[A-Za-z]:[\\/]")

_BUSY: set[str] = set()  # machines a copy is reading from now
_BUSY_LOCK = threading.Lock()


class CopyOutRefused(ValueError):
    """Why a copy can't start or stopped, in English, with the page's key for its words."""

    def __init__(self, text: str, text_key: str, status: int = 409, **params: Any):
        super().__init__(text)
        self.text_key = text_key
        self.status = status
        self.params = params


class _Cancelled(Exception):
    pass


class AgentError(RuntimeError):
    """The guest agent refused a command or did not answer; `desc` is its own words."""

    def __init__(self, command: str, desc: str):
        super().__init__(f"{command}: {desc}")
        self.desc = desc


@dataclass
class Entry:
    rel: str  # where it lands below the copy's top, "/"-separated, cleaned; "" is the top itself
    guest: str  # its path inside the machine
    is_dir: bool
    size: int  # bytes, as the machine said (0 for a folder)


# ---- the guest agent ----


def _call(vm_id: str, command: str, arguments: dict[str, Any] | None = None, timeout: float = CALL_TIMEOUT) -> Any:
    res = vm_guest.qga_command(vm_id, command, timeout, arguments)
    if isinstance(res, dict) and "return" in res:
        return res["return"]
    err = res.get("error") if isinstance(res, dict) else None
    desc = str(err.get("desc") or err.get("class") or "") if isinstance(err, dict) else str(err or "")
    raise AgentError(command, desc or "no answer")


def system_of(vm: dict[str, Any]) -> str:
    return "windows" if str(vm.get("os_family") or "") == "windows" else "unix"


def status(vm: dict[str, Any], running: bool) -> dict[str, Any]:
    """Whether files can be copied out of the machine now: {"ready", "reason", "system", "folders"}.
    reason: "off" (not running), "no_agent" (the guest tools don't answer) or "no_file_access"
    (they answer, with their file commands turned off). folders: a folder can be copied too."""
    system = system_of(vm)
    out: dict[str, Any] = {"ready": False, "reason": "off", "system": system, "folders": False}
    if not running:
        return out
    res = vm_guest.qga_command(str(vm.get("id") or ""), "guest-info", 2.0)
    info = res.get("return") if isinstance(res, dict) else None
    if not isinstance(info, dict):
        out["reason"] = "no_agent"
        return out
    enabled = {
        str(c.get("name")) for c in info.get("supported_commands") or [] if isinstance(c, dict) and c.get("enabled")
    }
    if not all(c in enabled for c in FILE_CMDS):
        out["reason"] = "no_file_access"
        return out
    out.update(ready=True, reason="", folders=system == "unix" and all(c in enabled for c in EXEC_CMDS))
    return out


REFUSALS = {
    "off": ("Start the machine and install its guest tools to copy files out.", "vmcp.e_off"),
    "no_agent": ("Install the guest tools in the machine to copy files out of it.", "vmcp.e_no_agent"),
    "no_file_access": (
        "The guest tools in this machine don't allow reading files. Turn on their file commands, then try again.",
        "vmcp.e_no_files",
    ),
}


def refuse_unless_ready(state: dict[str, Any]) -> None:
    if not state.get("ready"):
        text, key = REFUSALS.get(str(state.get("reason")), REFUSALS["no_agent"])
        raise CopyOutRefused(text, key)


# ---- paths: inside the machine, and on the NAS ----


def guest_path(raw: str, system: str) -> str:
    """The path inside the machine as typed, checked: a full path in the machine's own form (Linux
    "/home/sam/report.pdf", Windows "C:\\Users\\sam\\report.pdf"), never the whole disk."""
    path = str(raw or "").strip()
    bad = CopyOutRefused(
        "Type the full path of a file or folder inside the machine.", "vmcp.e_path", 400, system=system
    )
    if not path or len(path) > MAX_PATH or _CONTROL.search(path):
        raise bad
    if system == "windows":
        if not _WINDOWS_PATH.match(path):
            raise bad
        whole = len(path.rstrip("\\/")) <= 2
    else:
        if not path.startswith("/"):
            raise bad
        path = posixpath.normpath(path)
        path = "/" + path.lstrip("/")  # normpath keeps a leading "//"
        whole = path == "/"
    if whole:
        raise CopyOutRefused("Choose a file or folder inside the machine, not its whole disk.", "vmcp.e_whole", 400)
    return path


def clean_name(raw: str) -> str:
    """A name from the machine as a plain name in a NAS folder: no control characters, no slash or
    backslash, never "." or "..", at most 255 bytes. "" when nothing is left."""
    name = _CONTROL.sub("", str(raw or "")).replace("/", "_").replace("\\", "_").strip()
    if name in ("", ".", ".."):
        return ""
    while len(name.encode("utf-8", "surrogatepass")) > 255:
        name = name[:-1]
    return name


def top_name(path: str, system: str) -> str:
    base = ntpath.basename(path.rstrip("\\/")) if system == "windows" else posixpath.basename(path.rstrip("/"))
    return clean_name(base) or "file"


def _inside(stage: str, rel: str) -> str:
    """stage/rel, refused when it would lead out of the hidden folder."""
    target = os.path.normpath(os.path.join(stage, *rel.split("/")))
    if os.path.commonpath([os.path.realpath(stage), os.path.realpath(os.path.dirname(target))]) != os.path.realpath(
        stage
    ):
        raise CopyOutRefused("A name in the machine leads out of the folder.", "vmcp.e_bad_name", 400)
    return target


# ---- what to copy: one file, or a folder's listing ----


def _find_args(path: str) -> list[str]:
    """find's arguments: no shell runs them, and the path is one of them on its own (it starts with
    "/", so find never takes it for an option). One line per entry: its type, size and path below
    the top, ended by a NUL (names may hold anything else)."""
    return ["-H", path, "-xdev", "-maxdepth", str(MAX_DEPTH), "-printf", "%y %s %P\\0"]


def _run_find(vm_id: str, path: str, wait: Callable[[float], None] = time.sleep) -> tuple[int, bytes, bytes, bool]:
    started = _call(vm_id, "guest-exec", {"path": "find", "arg": _find_args(path), "capture-output": True})
    pid = started.get("pid") if isinstance(started, dict) else None
    if not isinstance(pid, int):
        raise AgentError("guest-exec", "no process")
    deadline = time.monotonic() + LIST_WAIT_S
    while True:
        st = _call(vm_id, "guest-exec-status", {"pid": pid})
        if isinstance(st, dict) and st.get("exited"):
            break
        if time.monotonic() > deadline:
            raise CopyOutRefused("Listing the folder took too long. Copy a smaller folder.", "vmcp.e_slow")
        wait(0.2)

    def data(field: str) -> bytes:
        try:
            return base64.b64decode(str(st.get(field) or ""), validate=True)
        except (binascii.Error, ValueError):
            return b""

    code = st.get("exitcode")
    truncated = bool(st.get("out-truncated"))
    return code if isinstance(code, int) else -1, data("out-data"), data("err-data"), truncated


_TYPES = {b"f": False, b"d": True}


def parse_listing(raw: bytes, path: str) -> tuple[list[Entry], int]:
    """find's lines as entries, checked; and how many were left out. The first line is the top
    itself (an empty path). Refuses a listing whose top is not a file or folder."""
    entries: list[Entry] = []
    left_out = 0
    records = [r for r in raw.split(b"\0") if r]
    for n, rec in enumerate(records):
        parts = rec.split(b" ", 2)
        if len(parts) != 3 or not parts[1].isdigit() or len(parts[0]) != 1:
            if n == 0:
                break
            left_out += 1
            continue
        kind, size, rel_b = parts
        if n == 0:
            if rel_b or kind not in _TYPES:
                break
            entries.append(Entry("", path, _TYPES[kind], 0 if _TYPES[kind] else int(size)))
            continue
        if kind not in _TYPES or not entries[0].is_dir:
            left_out += 1
            continue
        try:
            rel = rel_b.decode("utf-8")
        except UnicodeDecodeError:
            left_out += 1
            continue
        names = rel.split("/")
        if rel.startswith("/") or any(p in ("", ".", "..") for p in names):
            left_out += 1
            continue
        cleaned = [clean_name(p) for p in names]
        if not all(cleaned):
            left_out += 1
            continue
        entries.append(
            Entry("/".join(cleaned), posixpath.join(path, rel), _TYPES[kind], 0 if _TYPES[kind] else int(size))
        )
    if not entries:
        raise CopyOutRefused("This is not a file or a folder Kiboto can copy.", "vmcp.e_not_file")
    if not entries[0].is_dir:
        return entries[:1], left_out
    kept = {""}  # a folder left out takes everything below it along
    taken: set[str] = set()  # two names that clean to one: the first stays
    out = [entries[0]]
    for e in entries[1:]:
        parent = e.rel.rsplit("/", 1)[0] if "/" in e.rel else ""
        if parent in kept and e.rel not in taken:
            taken.add(e.rel)
            out.append(e)
            if e.is_dir:
                kept.add(e.rel)
        else:
            left_out += 1
    return out, left_out


_NOT_THERE = ("No such file", "not found", "cannot find", "does not exist")


def plan(
    vm_id: str, path: str, folders: bool, wait: Callable[[float], None] = time.sleep, size: int | None = None
) -> tuple[list[Entry], int]:
    """What the copy takes: the file alone, or with `folders` the folder at `path` and everything in
    it; and how many entries of the folder were left out. `size`: the file's, when already known."""
    if not folders:
        return [Entry("", path, False, size_of_file(vm_id, path) if size is None else size)], 0
    try:
        code, out, err, truncated = _run_find(vm_id, path, wait)
    except AgentError as e:
        logger.info("[VM copy-out] %s: listing with find did not work (%s); copying one file", vm_id, e.desc)
        return plan(vm_id, path, False)
    if truncated:
        raise CopyOutRefused(
            "This folder holds too many files to copy at once. Copy a smaller folder.", "vmcp.e_too_many"
        )
    if not out:
        said = err.decode("utf-8", "replace")
        if any(w.lower() in said.lower() for w in _NOT_THERE):
            raise CopyOutRefused(f"There is nothing at {path} in the machine.", "vmcp.e_missing", 404, path=path)
        logger.info("[VM copy-out] %s: find answered %s (%s); copying one file", vm_id, code, said[:200])
        return plan(vm_id, path, False)
    entries, left_out = parse_listing(out, path)
    if sum(1 for e in entries if not e.is_dir) > MAX_FILES:
        raise CopyOutRefused(
            "This folder holds too many files to copy at once. Copy a smaller folder.", "vmcp.e_too_many"
        )
    return entries, left_out


def _open(vm_id: str, path: str) -> Any:
    try:
        return _call(vm_id, "guest-file-open", {"path": path, "mode": "r"})
    except AgentError as e:
        raise CopyOutRefused(
            f"Kiboto could not open {path} in the machine: {e.desc}", "vmcp.e_open", 404, path=path, error=e.desc
        ) from None


def _close(vm_id: str, handle: Any) -> None:
    try:
        _call(vm_id, "guest-file-close", {"handle": handle})
    except AgentError as e:
        logger.debug("[VM copy-out] %s: closing a file in the machine: %s", vm_id, e.desc)


def _unreadable(path: str, e: AgentError) -> CopyOutRefused:
    if "directory" in e.desc.lower():
        return CopyOutRefused(
            "The guest tools in this machine can copy single files only. Type the path of a file.", "vmcp.e_folder"
        )
    return CopyOutRefused(
        f"Kiboto could not read {path} in the machine: {e.desc}", "vmcp.e_read", 502, path=path, error=e.desc
    )


def check_open(vm_id: str, path: str) -> None:
    """Opens and closes the path once, so a wrong path is said at once, before any job starts."""
    _close(vm_id, _open(vm_id, path))


def size_of_file(vm_id: str, path: str) -> int:
    """A file's size as the agent sees it: opened, one byte read (a folder, which Linux opens too,
    fails there), then its end looked up."""
    handle = _open(vm_id, path)
    try:
        _decoded(_call(vm_id, "guest-file-read", {"handle": handle, "count": 1}), 1)
        end = _call(vm_id, "guest-file-seek", {"handle": handle, "offset": 0, "whence": "end"})
        pos = end.get("position") if isinstance(end, dict) else None
        if not isinstance(pos, int) or pos < 0:
            raise AgentError("guest-file-seek", "no size")
        return pos
    except AgentError as e:
        raise _unreadable(path, e) from None
    finally:
        _close(vm_id, handle)


# ---- the copy ----


class Budget:
    """The pool's room while the copy writes: never its last ROOM_KEPT, looked at again every 64
    pieces. The person's space is held for the whole copy before it starts (_hold)."""

    def __init__(self, folder: str) -> None:
        self.folder = folder
        self._since = 0

    def room(self, need: int) -> None:
        if shutil.disk_usage(self.folder).free < need + ROOM_KEPT:
            raise CopyOutRefused("There is not enough free space in that folder for this copy.", "vmcp.e_room", 507)

    def spend(self, n: int) -> None:
        self._since += n
        if self._since >= 64 * CHUNK:
            self._since = 0
            self.room(0)


def _decoded(ret: Any, asked: int) -> tuple[bytes, bool]:
    if not isinstance(ret, dict):
        raise AgentError("guest-file-read", "no data")
    try:
        data = base64.b64decode(str(ret.get("buf-b64") or ""), validate=True)
    except (binascii.Error, ValueError):
        raise AgentError("guest-file-read", "the data could not be read") from None
    if len(data) > asked:
        raise AgentError("guest-file-read", "the machine sent more than was asked for")
    return data, bool(ret.get("eof"))


def copy_file(
    vm_id: str, entry: Entry, target: str, budget: Budget, step: Callable[[int], None], stopped: Callable[[], bool]
) -> int:
    """Reads one file out of the machine into `target`, CHUNK bytes per read and never more than its
    size; the bytes written. A file that became shorter meanwhile is kept as far as it goes."""
    handle = _open(vm_id, entry.guest)
    done = 0
    try:
        with open(target, "wb", opener=new_file) as out:
            while done < entry.size:
                if stopped():
                    raise _Cancelled
                asked = min(CHUNK, entry.size - done)
                data, eof = _decoded(_call(vm_id, "guest-file-read", {"handle": handle, "count": asked}), asked)
                budget.spend(len(data))
                out.write(data)
                done += len(data)
                step(len(data))
                if eof or not data:
                    break
    except AgentError as e:
        raise _unreadable(entry.guest, e) from None
    finally:
        _close(vm_id, handle)
    owned.like_folder(target)
    return done


def _hold(owner: str, folder: str, total: int, hold: str) -> None:
    """Holds the copy's size against the person's space (when the folder is in their home and they
    have a limit) until release_upload(hold)."""
    from backend.services.user_spaces import QuotaExceeded, check_upload

    try:
        check_upload(owner, folder, total, key=hold)
    except QuotaExceeded as e:
        raise CopyOutRefused(str(e), "vmcp.e_quota", 507) from None


@dataclass
class Copy:
    """One copy out of a machine: which machine, what (its path inside), where to (a folder the
    person may write to, checked by the caller) and for whom."""

    vm_id: str
    path: str
    folder: str
    system: str
    folders: bool
    owner: str
    size: int | None = None  # the file's, when it was looked up already


def copy_out(
    job: Copy,
    report: Callable[[float | None, str], None],
    stopped: Callable[[], bool],
    wait: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    """The whole copy: the plan, the checks of space, every file into the hidden folder, then the
    top into place. {"landed": its path on the NAS, "files", "bytes", "left_out"}."""
    from backend.services.user_spaces import release_upload

    report(None, Words("Looking at what to copy", "vmcp.job_plan"))
    entries, left_out = plan(job.vm_id, job.path, job.folders, wait, job.size)
    files = [e for e in entries if not e.is_dir]
    planned = sum(e.size for e in files)
    if planned > MAX_BYTES:
        raise CopyOutRefused(*TOO_BIG, 413)
    hold = f"vm-copy-{uuid.uuid4().hex[:12]}"
    budget = Budget(job.folder)
    budget.room(planned)
    _hold(job.owner, job.folder, planned, hold)
    stage = os.path.join(job.folder, STAGE_PREFIX + uuid.uuid4().hex[:12])
    name = top_name(job.path, job.system)
    got = {"bytes": 0, "at": 0.0}

    def step(k: int) -> None:
        got["bytes"] += k
        now = time.monotonic()
        if now - got["at"] >= 0.5:
            got["at"] = now
            report(min(99.0, got["bytes"] * 100.0 / max(1, planned)), "")

    try:
        owned.make_dirs(stage)
        n = 0
        for e in entries:
            if stopped():
                raise _Cancelled
            target = _inside(stage, name + ("/" + e.rel if e.rel else ""))
            if e.is_dir:
                owned.make_dirs(target)
                continue
            n += 1
            shown = posixpath.basename(e.rel) if e.rel else name
            words = f"Copying {shown} (file {n} of {len(files)})"
            report(None, Words(words, "vmcp.job_file", name=shown, n=n, all=len(files)))
            copy_file(job.vm_id, e, target, budget, step, stopped)
        top = os.path.join(stage, name)
        if entries[0].is_dir:
            landed = move_dir_to_free_name(top, job.folder, name)
        else:
            landed = move_to_free_name(top, job.folder, name)
        if landed is None:
            raise CopyOutRefused("Too many files with that name are in the folder.", "vmcp.e_name_taken")
        return {"landed": landed, "files": len(files), "bytes": got["bytes"], "left_out": left_out}
    finally:
        shutil.rmtree(stage, ignore_errors=True)
        release_upload(job.owner, hold)


def _spawn(work: Callable[[], None], name: str) -> None:
    threading.Thread(target=work, daemon=True, name=name).start()


def _claim(vm_id: str) -> None:
    with _BUSY_LOCK:
        if vm_id in _BUSY:
            raise CopyOutRefused(
                "Files are being copied out of this machine already. Wait for that copy.", "vmcp.e_busy"
            )
        _BUSY.add(vm_id)


def _free(vm_id: str) -> None:
    with _BUSY_LOCK:
        _BUSY.discard(vm_id)


def _run(job: Copy, job_id: str, stop: threading.Event) -> None:
    from backend.services.jobs import job_manager

    def report(percent: float | None, detail: str) -> None:
        fields: dict[str, Any] = {} if percent is None else {"percent": round(percent, 1)}
        if detail:
            fields.update(detail=str(detail), **detail_fields(detail))
        job_manager.update(job_id, **fields)

    try:
        done = copy_out(job, report, stop.is_set)
        landed = os.path.basename(done["landed"])
        words = Words(f"Copied into {landed}", "vmcp.job_done", name=landed)
        job_manager.update(job_id, detail=str(words), **detail_fields(words))
        job_manager.finish(job_id, "done")
        logger.info("[VM copy-out] %s: %d file(s) copied into %s", job.vm_id, done["files"], done["landed"])
    except _Cancelled:
        job_manager.finish(job_id, "cancelled")
    except CopyOutRefused as e:
        job_manager.finish(job_id, "error", error=str(e), error_id=e.text_key, error_params=dict(e.params))
    except OSError as e:
        logger.warning("[VM copy-out] %s: %s", job.vm_id, e)
        why = str(e.strerror or e)
        job_manager.finish(
            job_id, "error", error=f"The copy stopped: {why}", error_id="vmcp.e_disk", error_params={"error": why}
        )
    finally:
        _free(job.vm_id)


def start(vm: dict[str, Any], path: str, folder: str, owner: str, state: dict[str, Any]) -> dict[str, Any]:
    """Starts copying `path` out of the running machine into `folder` (checked by the caller: a folder
    the person may write to) as a job; {"job_id", "name"}. `state` is status() of the machine now.
    A path that can't be opened, or (copying single files) can't be read, is refused at once."""
    from backend.services.jobs import job_manager

    refuse_unless_ready(state)
    vm_id, vm_name = str(vm.get("id") or ""), str(vm.get("name") or "")
    system = str(state.get("system") or system_of(vm))
    job = Copy(vm_id, guest_path(path, system), folder, system, bool(state.get("folders")), owner)
    _claim(vm_id)
    try:
        if job.folders:
            check_open(vm_id, job.path)
        else:
            job.size = size_of_file(vm_id, job.path)
            if job.size > MAX_BYTES:
                raise CopyOutRefused(*TOO_BIG, 413)
    except CopyOutRefused:
        _free(vm_id)
        raise
    place = os.path.basename(folder.rstrip("/")) or folder
    stop = threading.Event()
    registered = job_manager.register(
        "vm_copy_out",
        f"Copy files out of {vm_name} into {place}",
        owner=owner,
        cancel=stop.set,
        title_id="jobs.t.vm_copy_out",
        title_params={"name": vm_name, "dest": place},
    )
    _spawn(lambda: _run(job, registered.id, stop), f"vm-copy-{vm_id}")
    return {"job_id": registered.id, "name": top_name(job.path, system)}
