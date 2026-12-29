"""Reset, "Settings to new" (root's half): the settings go, everything else stays.

What goes is a named list (system_reset_list); people's own content and keys move into a folder only root
can read, and a name nobody knows goes there too. Nothing is removed before the new start is well:

  asked    the job is written down; the machine restarts
  moving   before anything of Kiboto starts (kiboto-reset.service), each thing that goes is renamed into
           ASIDE and each closed one into BEFORE. Every rename is written down first and can be repeated
  trying   Kiboto starts as after an install. Not well: the machine restarts and everything is put back
  clearing well: the old containers, the saved versions of the system and ASIDE go
  done     what is kept closed stays here, readable only by root

So a power cut leaves a machine that is as before or new, never half: a phase is written down only once
everything before it is on the disk, and while the files are a mix (HOLD) neither Kiboto nor its root
service starts. Going back takes away what the new start made, by the list of what was there. A link, a socket, a mounted folder
or one on another file system is never followed or moved: it is named and left. The web process hands on
a password, nothing else."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Any

from backend import runtime
from backend.config import PORT, logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_json, locked_json, read_json, read_small_file
from backend.services import apps_kept, boot_environments, native_update, system_disk_clean
from backend.services import system_reset_list as rl
from backend.services.system_disk_pick import Run, run_tool

UNIT = "kiboto-reset.service"
TRY_SECS = 600.0
# lists that stay but name people: file -> the part with one row each ("": the machines' own settings)
NAMES_IN = {
    "encrypted_folders.json": "folders",
    "encrypted_places.json": "places",
    "encrypted_shares.json": "shares",
    "encrypted_shares_zfs.json": "folders",
    "vm_household.json": "",
}
KEPT_APPS = "kept_apps.json"  # what the apps of before keep (apps_kept)
KEPT_LISTS = "lists"  # these files as they were, beside what is kept closed
ASKED_FOR = 3600  # seconds: a restart that comes later than this is not the one that was asked for
CLEAR_EVERY = 300.0
ROOM = 64 * 2**20  # free on the system disk before anything begins: notes and lists have to be written
HOLD_TEXT = """# Written by Kiboto for a reset; goes with it. While only a part of the settings is in place nothing starts.
[Unit]
ConditionPathExists=!{hold}
"""
STARTS = 2  # starts that may be tried before the settings of before are put back
_NOTE = threading.Lock()  # the note is read and written in two of the root service's threads
_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Places:
    """Root's own folders and files; tests hand in others."""

    data: str = "/var/lib/kiboto"
    aside: str = "/var/lib/kiboto-reset"
    before: str = "/var/lib/kiboto-before"
    etc: str = "/etc/kiboto"
    door: str = "/var/lib/kiboto-door"
    state: str = "/etc/kiboto/system-reset.json"
    unit: str = f"/etc/systemd/system/{UNIT}"
    mounts: str = "/proc/self/mountinfo"
    hold: str = "/etc/kiboto/system-reset-half"
    holds: tuple[str, ...] = (
        "/etc/systemd/system/kiboto.service.d/reset.conf",
        "/etc/systemd/system/kiboto-door.service.d/reset.conf",
    )
    exports: str = "/etc/exports"
    docker: str = "/var/lib/docker/containers"
    others_go: tuple[str, ...] = (
        "/etc/kiboto-iscsi",
        "/etc/samba/kiboto.conf",
        "/var/lib/kiboto-samba",
        "/etc/exports.d/kiboto.exports",
    )
    others_closed: tuple[str, ...] = ("/etc/kiboto-rest",)


HERE = Places()
# in /etc/kiboto and in the root service's folder: only these go, every other name there stays
ETC_GOES = (
    "admin-verifiers.json",
    "admin-verifiers.seeded",
    "second-steps.json",
    "second-steps.seeded",
    "restore-permit.json",
    "replication",
    "iscsi",
    "home-networks",
)
DOOR_GOES = ("scripts", "tier-move", "firewall_trial.json")

UNIT_TEXT = """# Written by Kiboto when an administrator asked for new settings; goes with the reset.
[Unit]
Description=Kiboto: settings to new
After=local-fs.target
Before=kiboto-pools.service kiboto-firewall.service kiboto-door.service kiboto.service kiboto-screen.service docker.service smbd.service nfs-server.service
ConditionPathExists=/etc/kiboto/system-reset.json
StartLimitIntervalSec=0

[Service]
Type=oneshot
RemainAfterExit=yes
Restart=on-failure
RestartSec=30
WorkingDirectory=/opt/kiboto/current
Environment=DATA_DIR=/run/kiboto-reset
RuntimeDirectory=kiboto-reset
ExecStart=/opt/kiboto/current/venv/bin/python -m backend.services.system_reset start

[Install]
WantedBy=multi-user.target
"""


def state(at: Places = HERE) -> dict[str, Any]:
    doc = read_json(at.state, {})
    return doc if isinstance(doc, dict) else {}


def _save(doc: dict[str, Any], at: Places) -> dict[str, Any]:
    """The note. What it says was done is on the disk before it: a sync of one file does not promise the
    renames in other folders."""
    os.sync()
    atomic_write_json(at.state, doc)
    os.chmod(at.state, 0o600)
    return doc


# --- what is there --------------------------------------------------------------------------------


def _mounted_below(at: Places) -> list[str]:
    """Every folder something is mounted on, as the kernel lists them."""
    with open(at.mounts, encoding="utf-8", errors="replace") as f:
        rows = [line.split() for line in f]
    if not rows or any(len(r) < 6 for r in rows):
        raise OSError("The mount list is incomplete.")
    # the kernel writes a space, a tab, a line break and a backslash as \ooo, and every other letter as it is
    return [re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), r[4]) for r in rows if len(r) > 4]


def _movable(path: str, mounted: list[str], dev: int) -> bool:
    """A plain file or folder of the system disk, with nothing mounted on or in it."""
    st = os.lstat(path)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)) or st.st_dev != dev:
        return False
    return not any(m == path or m.startswith(path + "/") for m in mounted)


def _disk_at(path: str) -> int:
    """The file system `path` is on, or will be on once it is made."""
    while not os.path.lexists(path):
        path = os.path.dirname(path)
    return os.lstat(path).st_dev


def _size(path: str) -> int:
    """The room it takes, without following a link or going into another file system."""
    try:
        top = os.lstat(path)
    except OSError:
        return 0
    total = top.st_blocks * 512
    if not stat.S_ISDIR(top.st_mode):
        return total
    for _here, dirs, files, fd in os.fwalk(path, follow_symlinks=False):
        for name in files + dirs:
            with contextlib.suppress(OSError):
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if st.st_dev == top.st_dev:
                    total += st.st_blocks * 512
        dirs[:] = [d for d in dirs if _same_disk(d, fd, top.st_dev)]
    return total


def _same_disk(name: str, fd: int, dev: int) -> bool:
    try:
        return os.stat(name, dir_fd=fd, follow_symlinks=False).st_dev == dev
    except OSError:
        return False


def plan(at: Places = HERE) -> dict[str, Any]:
    """What a reset would do now: {"moves": [[from, to]], "unknown": names, "left": names, "was": the names
    in the data folder, "absent": paths of the list that are not there}. `to` is below ASIDE (goes) or
    BEFORE (closed). Raises SaidError when something that has to go can't be moved."""
    # a rename works only within one file system: what counts is where things go, not where the data is
    try:
        mounted = _mounted_below(at)
    except OSError as e:
        raise SaidError(
            "Kiboto can't check the mounted folders, so it changes nothing.", "sysreset_stuck", names=at.data
        ) from e
    dev = _disk_at(at.aside)
    if any(_disk_at(p) != dev for p in (at.before, at.data, at.etc, at.door)):
        raise SaidError(
            "Parts of Kiboto's settings are on different file systems here, so they can't be set to new.",
            "sysreset_apart",
        )
    moves: list[list[str]] = []
    unknown, left, stuck, absent = [], [], [], []

    def add(path: str, how: str, group: str) -> None:
        if not os.path.lexists(path):
            absent.append(path)
            return
        if not _movable(path, mounted, dev):
            (stuck if how == "goes" else left).append(os.path.basename(path))
            return
        moves.append([path, os.path.join(at.aside if how == "goes" else at.before, group, os.path.basename(path))])

    was = sorted(os.listdir(at.data))
    for name in was:
        path, how = os.path.join(at.data, name), rl.answer(name)
        real = os.path.isdir(path) and not os.path.islink(path)
        for part in rl.PARTS_THAT_GO.get(name, ()) if real else ():
            add(os.path.join(path, part), "goes", f"data-{name}")
        if how != "stays":
            add(path, how, "data")
        if not rl.known(name):
            unknown.append(name)
    for group, folder, names in (("etc", at.etc, ETC_GOES), ("door", at.door, DOOR_GOES)):
        for name in names:
            add(os.path.join(folder, name), "goes", group)
    for path in at.others_go:
        add(path, "goes", "others")
    for path in at.others_closed:
        add(path, "closed", "others")
    if stuck:
        raise SaidError(
            f"Kiboto can't move {', '.join(sorted(stuck))} aside, so it changes nothing.",
            "sysreset_stuck",
            names=", ".join(sorted(stuck)),
        )
    return {"moves": moves, "unknown": unknown, "left": sorted(left), "was": was, "absent": absent}


# --- the job --------------------------------------------------------------------------------------


def _root_only() -> None:
    if os.geteuid() != 0:
        raise PermissionError("the settings are reset by the root service")


def _mark(found: dict[str, Any], containers: list[str], at: Places) -> str:
    """What the person was shown, as one word: another name that is closed, not known or left, or another
    app, makes another one. Sizes don't, and neither does what a program leaves beside a file for a moment."""

    def names(of: list[str]) -> list[str]:
        return sorted({rl.file_of(n) for n in of if not n.startswith(".tmp-")})

    closed, unknown = names([os.path.basename(s) for s in _closed(found, at)]), names(found["unknown"])
    return hashlib.sha256(json.dumps([closed, unknown, found["left"], sorted(containers)]).encode()).hexdigest()


def _closed(found: dict[str, Any], at: Places) -> list[str]:
    return [src for src, dst in found["moves"] if dst.startswith(at.before + "/")]


def _holds_more(path: str) -> bool:
    """False for a folder of which only parts that go are there: nothing in it is anybody's."""
    parts = rl.PARTS_THAT_GO.get(os.path.basename(path))
    return parts is None or not os.path.isdir(path) or bool(set(os.listdir(path)) - set(parts))


def _full(at: Places) -> bool:
    room = os.statvfs(at.data)
    return room.f_bavail * room.f_frsize < ROOM


def look_here(at: Places = HERE, run: Run = run_tool) -> dict[str, Any]:
    """Root, reads only: what goes, what is closed and what nobody knows, with sizes; and what an
    earlier reset keeps closed. `mark` stands for all of it: ask_here wants to see it again."""
    _root_only()
    doc = state(at)
    out: dict[str, Any] = {"phase": doc.get("phase") or "", "kept": kept(at), "back": doc.get("back") or ""}
    out["still"] = {"apps": 0, "versions": [], "files": False, **(doc.get("still") or {})}
    try:
        found = plan(at)
        containers = _containers(run, at)
    except SaidError as e:
        nothing: dict[str, Any] = {"names": [], "unknown": [], "left": [], "closed": 0, "mark": ""}
        return {**out, "cannot": str(e), "cannot_said": e.text, **nothing}
    closed = _closed(found, at)
    return {
        **out,
        "cannot": "",
        "mark": _mark(found, containers, at),
        "names": sorted(os.path.basename(s) for s in closed if _holds_more(s)),
        "closed": sum(_size(s) for s in closed),
        "unknown": found["unknown"],
        "left": found["left"],
    }


def ask_here(user_id: str, password: str, seen: str, at: Places = HERE, run: Run = run_tool) -> dict[str, Any]:
    """Root: new settings at the next start, with an administrator's password (checked against root's own
    copy). `seen`: the mark of the list the person was shown; when it is another one by now, nothing
    happens and the list is shown again. Nothing has changed until the machine restarts; cancel_here
    takes it back."""
    from backend.services import admin_verifiers, system_disk_start

    admin_verifiers.check_admin_here(user_id, password)
    _root_only()
    if not runtime.managed_host():
        raise ValueError("Only a machine Kiboto runs itself can have its settings reset.")
    with system_disk_start.alone():
        return _ask(user_id, seen, at, run)


def _ask(user_id: str, seen: str, at: Places, run: Run) -> dict[str, Any]:
    from backend.services import app_folder_remove

    if state(at).get("phase") not in (None, "", "done"):
        raise SaidError("A reset is under way already.", "sysreset_under_way")
    _nothing_else(run)
    if _full(at):
        raise SaidError("There is not enough room on the system disk. Clean it up first.", "sysdisk_stop_room")
    found, containers = plan(at), _containers(run, at)  # says now what could not be moved then
    if found["left"]:
        names = ", ".join(found["left"])
        raise SaidError(f"Kiboto can't move {names} aside, so it changes nothing.", "sysreset_stuck", names=names)
    if seen != _mark(found, containers, at):
        raise SaidError("Something has changed since the list was made. Look at it again.", "sysreset_changed")
    doc = {
        "phase": "asked",
        "at": int(time.time()),
        "next": next_number(at),
        "containers": containers,
        "listed": _there_now(at),
        "seen": seen,
        "roots": app_folder_remove.apps_roots(),  # the apps' folder may be another one afterwards
        "earlier": state(at).get("earlier") or [],
    }
    _save(doc, at)
    boot_environments._write(at.unit, UNIT_TEXT, 0o644)
    for path in at.holds:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        boot_environments._write(path, HOLD_TEXT.format(hold=at.hold), 0o644)
    for cmd in (["systemctl", "daemon-reload"], ["systemctl", "enable", UNIT]):
        code, said = run(cmd, timeout=60)
        if code != 0:
            cancel_here(at, run)
            raise SaidError(f"The reset could not be prepared: {said.strip()[-200:]}", "sysreset_not_prepared")
    logger.warning("[Reset] settings to new, asked for by administrator %s", user_id)
    return {"asked": True}


def _nothing_else(run: Run) -> None:
    """Nothing that changes the system or moves files may be half done."""
    from backend.services import system_disk_start

    disk = system_disk_start.state()
    moved = disk.get("moved") or {}
    if (
        system_disk_start.disk_busy(run)
        or disk.get("job")
        or disk.get("left")
        or moved.get("trying")
        or moved.get("unwell")
    ):
        raise SaidError("Kiboto is working on its system disks. Try again when that is done.", "sysreset_disks")
    layout = boot_environments.detect_root_layout()
    if system_disk_clean.waits_for(layout, native_update.PREFIX, run):
        raise SaidError("Something else is changing the system now. Try again later.", "sysreset_wait")
    if layout.get("root_fs") == "btrfs" and boot_environments.once_choice():
        raise SaidError("A saved version is chosen for the next start. Cancel that first.", "sysreset_once")


def cancel_here(at: Places = HERE, run: Run = run_tool) -> dict[str, Any]:
    """Root: the reset that was asked for doesn't happen. Only before the restart."""
    from backend.services import system_disk_start

    _root_only()
    if not runtime.managed_host():
        raise ValueError("Only a machine Kiboto runs itself can have its settings reset.")
    with system_disk_start.alone():
        doc = state(at)
        if doc.get("phase") != "asked":
            raise SaidError("There is no reset to take back.", "sysreset_nothing")
        _finish(at, doc)
        _drop_unit(at, run)
        return {"asked": False}


def _drop_unit(at: Places, run: Run) -> None:
    run(["systemctl", "disable", UNIT], timeout=60)
    for path in (at.unit, *at.holds):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(path)
    run(["systemctl", "daemon-reload"], timeout=60)


def _finish(at: Places, doc: dict[str, Any], **more: Any) -> None:
    """The note after a reset: only what is still of use. Nothing to say: no file."""
    rest = {k: v for k, v in {"earlier": doc.get("earlier"), **more}.items() if v}
    if rest:
        _save({"phase": "done", **rest}, at)
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(at.state)


def next_number(at: Places = HERE) -> int:
    """The first account number no person, group or app account of this machine ever had. A new person
    with an old number would own that person's files."""
    import grp
    import pwd

    from backend.services.smb_accounts import FIRST_UID, LAST_UID

    try:  # the web process can write there: never through a link, never a pipe that would hold up the start
        given = json.loads(read_small_file(os.path.join(at.data, "smb_accounts.json")) or b"{}")
    except ValueError:
        given = {}
    given = given if isinstance(given, dict) else {}
    used = _numbers_in(given.get("uids")) + _numbers_in(read_json(os.path.join(at.etc, "machine-accounts.json"), {}))
    used += [e.pw_uid for e in pwd.getpwall()] + [g.gr_gid for g in grp.getgrall()] + sorted(_owners())
    top = max((n for n in used if FIRST_UID <= n < LAST_UID), default=FIRST_UID - 1)
    said = [n for n in _numbers_in(given.get("next")) if n <= LAST_UID]
    return max(top + 1, *said, FIRST_UID)


def _numbers_in(doc: Any) -> list[int]:
    if isinstance(doc, bool):
        return []
    if isinstance(doc, int):
        return [doc]
    if isinstance(doc, dict):
        return [n for v in doc.values() for n in _numbers_in(v)]
    return [n for v in doc for n in _numbers_in(v)] if isinstance(doc, list) else []


def _owners() -> set[int]:
    """Whom the folders at the top of each pool and the private folders belong to."""
    from backend.hardware.pal import pool_registry

    found: set[int] = set()
    tops = [str(r.get("mountpoint") or "") for r in pool_registry.load() if not r.get("ejected")]
    for top in [t for t in tops if t and os.path.ismount(t)]:
        for folder in (top, os.path.join(top, "homes")):
            with contextlib.suppress(OSError), os.scandir(folder) as rows:
                for e in rows:
                    st = e.stat(follow_symlinks=False)
                    found |= {st.st_uid, st.st_gid}
    return found


def _containers(run: Run, at: Places) -> list[str]:
    """The ids of the apps' containers there are now. Kiboto's own stay. A Docker that runs and doesn't
    answer stops it here: apps nobody could name would go on running afterwards, unseen."""
    from backend.docker_client import docker_request

    try:
        status, rows = docker_request("GET", "/containers/json?all=1", timeout=20)
    except OSError:
        status, rows = 0, None
    if status == 200 and isinstance(rows, list):
        return _apps_of(rows)
    if run(["systemctl", "is-active", "docker.service"], timeout=30)[1].strip() in ("inactive", "unknown"):
        if not _there_now(at):
            return []
    raise SaidError("Docker doesn't say which apps there are. Try again in a few minutes.", "sysreset_docker")


def _apps_of(rows: list[Any]) -> list[str]:
    from backend.hardware.docker_stats import is_kiboto_own

    found = []
    for r in rows:
        names = r.get("Names") or [""]
        if _ID.fullmatch(str(r.get("Id"))) and not is_kiboto_own(str(r["Id"]), str(names[0])):
            found.append(str(r["Id"]))
    return found


def _there_now(at: Places) -> list[str]:
    """Docker is down during the reset. Compare its folder to the one checked before the restart."""
    try:
        return sorted(n for n in os.listdir(at.docker) if _ID.fullmatch(n))
    except FileNotFoundError:
        return []


# --- at the start, before anything of Kiboto runs -------------------------------------------------


def _folder(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def _copy_whole(src: str, dst: str) -> None:
    """A copy that is there whole or not at all, also after a power cut; owner and rights as they were. It is
    written into a new file with a name nobody could know: the data folder belongs to the web process, and
    a link laid there would have root write somewhere else."""
    with open(os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC), "rb") as f:
        st = os.fstat(f.fileno())
        fd, part = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(dst))
        try:
            with os.fdopen(fd, "wb") as out:
                shutil.copyfileobj(f, out)
                os.fchown(out.fileno(), st.st_uid, st.st_gid)
                os.fchmod(out.fileno(), stat.S_IMODE(st.st_mode))
                out.flush()
                os.fsync(out.fileno())
            os.replace(part, dst)
        except (OSError, ValueError, OverflowError):
            with contextlib.suppress(OSError):
                os.unlink(part)
            raise


def _hold(at: Places, on: bool) -> None:
    """While this file is there neither Kiboto nor its root service starts (HOLD_TEXT)."""
    if on:
        with open(at.hold, "w", encoding="utf-8") as f:
            f.write("a reset is half done\n")
            os.fsync(f.fileno())
    else:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(at.hold)
    os.sync()


def _hold_before(at: Places, run: Run) -> None:
    """Held before the first file moves. An earlier round that could not even write this let Kiboto start:
    then nothing moves under it, and the next start of the machine goes on."""
    if not os.path.lexists(at.hold) and _runs(run):
        raise RuntimeError("Kiboto runs already, so nothing is moved now")
    _hold(at, True)


def _move(src: str, dst: str) -> None:
    """One rename that can be repeated: done already when only `dst` is there."""
    if os.path.lexists(dst) or not os.path.lexists(src):
        return
    _folder(os.path.dirname(dst))
    os.rename(src, dst)


def start(at: Places = HERE, run: Run = run_tool, on: bool = False) -> str:
    """kiboto-reset.service: one step further, or back. Returns the phase it ends in. Raises when neither
    could be finished: then nothing of Kiboto starts, and it is tried again (main). `on`: going back
    failed again and again, so the reset is finished instead."""
    doc = state(at)
    phase = doc.get("phase")
    if os.path.lexists(at.hold) and phase not in ("moving", "trying", "back"):
        raise RuntimeError("A reset is half finished and its note cannot be read.")
    if phase in (None, "", "done", "clearing"):  # the power went after the note, before the unit was gone
        _hold(at, False)
        _drop_unit(at, run)
        return str(phase or "")
    if phase == "asked":
        why, doc = _begin(doc, at, run)
        if why:  # nothing has moved: the machine starts as it was
            logger.error("[Reset] nothing was changed: %s", why)
            _finish(at, doc, back=why)
            _drop_unit(at, run)
            return "back"
        phase = "moving"
    if phase == "moving" or (phase == "back" and on):
        _hold_before(at, run)
        try:
            for folder in (at.aside, at.before):
                _folder(folder)
            for src, dst in doc["moves"]:
                _move(src, dst)
            _put_new(doc, at)
            phase = "trying"
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, OverflowError):
            if on:
                raise
            logger.exception("[Reset] not everything could be moved aside")
            phase = "back"
        doc = _save({**doc, "phase": phase, "starts": 0, "unwell": False, "no_way_back": on}, at)
    if phase == "trying":
        if doc.get("unwell") or int(doc.get("starts") or 0) >= STARTS:
            doc, phase = _save({**doc, "phase": "back"}, at), "back"
        else:
            _save({**doc, "starts": int(doc.get("starts") or 0) + 1}, at)
            _hold(at, False)
    if phase == "back":
        _hold_before(at, run)
        _put_back(doc, at)
        _hold(at, False)
        _finish(at, doc, back="unwell")
        _drop_unit(at, run)
    return str(phase or "")


def _begin(doc: dict[str, Any], at: Places, run: Run) -> tuple[str, dict[str, Any]]:
    """Looks at everything again right before anything moves: (why not, the note). The restart may come
    late or into something else, and people or apps may have been added since the question."""
    if not -ASKED_FOR <= time.time() - (doc.get("at") or 0) <= ASKED_FOR:
        return "late", doc
    if boot_environments.running_from_copy():
        return "copy", doc
    # an earlier round could not write its note, and the start went on without it: too late for this one
    if _runs(run):
        return "running", doc
    if _full(at):
        return "full", doc
    try:
        _nothing_else(run)
    except (SaidError, OSError, RuntimeError, subprocess.SubprocessError) as e:
        logger.warning("[Reset] something else is under way: %s", e)
        return "busy", doc
    stamp = time.strftime("%Y-%m-%d-%H%M%S", time.gmtime(doc["at"]))
    mine = Places(**{**at.__dict__, "aside": f"{at.aside}/{stamp}", "before": f"{at.before}/{stamp}"})
    if os.path.lexists(mine.before) or os.path.lexists(mine.aside):
        return "stuck", doc  # never merge a second reset into the first one's files
    try:
        people = _people(at)  # before the plan: reading it can leave a file beside it
        found = plan(mine)
        if (
            found["left"]
            or doc.get("seen") != _mark(found, doc.get("containers") or [], mine)
            or _there_now(at) != doc.get("listed")
        ):
            return "stuck", doc
        number = max(int(doc.get("next") or 0), next_number(at))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, sqlite3.Error):
        logger.exception("[Reset] what there is could not be looked at")
        return "stuck", doc
    try:
        versions = boot_environments.names_on_disk()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        logger.warning("[Reset] the saved versions could not be looked at yet: %s", e)
        versions = None
    more = {"phase": "moving", "stamp": stamp, "people": people, "next": number}
    return "", _save({**doc, **found, **more, "versions": versions}, at)


def _runs(run: Run) -> bool:
    """Whether Kiboto or its root service runs or is being started: it would write into what is moved."""
    code, text = run(["systemctl", "is-active", "kiboto.service", "kiboto-door.service"], timeout=30)
    states = text.split()
    # Both must be known to be stopped. An error from systemd is not permission to move open files.
    return code != 3 or len(states) != 2 or not set(states) <= {"inactive", "failed"}


def _people(at: Places) -> dict[str, str]:
    """Account number and name of everyone, so closed content can be told apart later. No passwords."""
    try:
        if not stat.S_ISREG(os.lstat(os.path.join(at.data, "users.db")).st_mode):
            return {}
        where = f"file:{os.path.join(at.data, 'users.db')}?mode=ro"
        with contextlib.closing(sqlite3.connect(where, uri=True, timeout=5)) as db:
            return {str(i): str(n) for i, n in db.execute("SELECT id, username FROM users")}
    except (sqlite3.Error, OSError):  # a broken list of people is one reason for a reset
        logger.warning("[Reset] the names of the people could not be read", exc_info=True)
        return {}


def _nobody_in(have: dict[str, Any], part: str) -> dict[str, Any]:
    """The same list without the people of before: an encrypted folder with a list of its own opens for
    nobody until an administrator chooses again, as when an account is deleted (a new person may get an old
    name), and no password is kept to open one by itself. Only administrators make virtual machines."""
    if not part:
        return {**have, "makers": "admins"} if have.get("makers", "admins") != "admins" else have
    rows = have.get(part)
    if not isinstance(rows, dict):
        return have

    def row(r: Any) -> Any:
        if not isinstance(r, dict):
            return r
        r = {**r, "people": []} if isinstance(r.get("people"), list) else r
        return {**r, "password": ""} if r.get("password") else r

    return {**have, part: {k: row(r) for k, r in rows.items()}}


EXPORTS = "exports"
EXPORTS_MARK = "# Kiboto NFS"  # what nfs_engine writes before its part of /etc/exports
_OURS = re.compile(r'\s*(#.*)?|"/.*')  # a line of that part: a remark, an empty one, or a folder in quotes


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _without_ours(text: str) -> str:
    """/etc/exports without what Kiboto added to it; a line somebody else wrote stays."""
    out, ours = [], False
    for line in text.splitlines(keepends=True):
        ours = line.strip() == EXPORTS_MARK or (ours and bool(_OURS.fullmatch(line.rstrip("\n"))))
        if not ours:
            out.append(line)
    return "".join(out)


def _keep_as_it_was(path: str, name: str, doc: dict[str, Any], at: Places) -> None:
    keep = os.path.join(at.before, doc["stamp"], KEPT_LISTS, name)
    if not os.path.exists(keep):  # the first time only: afterwards `path` may be the new one
        _folder(os.path.dirname(keep))
        _copy_whole(path, keep)


def _put_new(doc: dict[str, Any], at: Places) -> None:
    """The few things a new start must find: the next account number, shared folders for administrators
    only, and the lists that stay without the people of before."""
    owner = os.lstat(at.data)

    def write(name: str, data: Any) -> None:
        path = os.path.join(at.data, name)
        atomic_write_json(path, data)  # a new file, for its owner only, in place of whatever was there
        os.chown(path, owner.st_uid, owner.st_gid, follow_symlinks=False)

    write("smb_accounts.json", {"uids": {}, "next": doc["next"]})
    write("share_access.json", {"default_level": "none", "role_defaults": {}, "shares": {}})
    for name, part in NAMES_IN.items():
        path = os.path.join(at.data, name)
        with locked_json(path):
            have = read_json(path, {}) if os.path.isfile(path) and not os.path.islink(path) else None
            if not isinstance(have, dict) or (new := _nobody_in(have, part)) == have:
                continue
            _keep_as_it_was(path, name, doc, at)
            write(name, new)
    text = _read(at.exports)
    if EXPORTS_MARK in text:  # where the NFS server has no folder for more lists, Kiboto adds to this one
        _keep_as_it_was(at.exports, EXPORTS, doc, at)
        boot_environments._write(at.exports, _without_ours(text), 0o644)
    names = os.path.join(at.before, doc["stamp"], "people.json")
    _folder(os.path.dirname(names))
    atomic_write_json(names, doc.get("people") or {})


def _put_back(doc: dict[str, Any], at: Places) -> None:
    """Everything where it was. First what the new start made goes into ASIDE, told by the list of what
    was there and not by names: a database's -wal left beside the old file would be played into it."""
    new = os.path.join(at.aside, f"{doc['stamp']}-new")

    def away(path: str, group: str) -> None:
        into = os.path.join(new, group, os.path.basename(path))
        _folder(os.path.dirname(into))
        while os.path.lexists(into):  # an earlier round of this put one there already
            into += "~"
        os.rename(path, into)

    _folders_of_old(doc, at, away)
    gone = {os.path.basename(src) for src, _dst in doc["moves"] if os.path.dirname(src) == at.data}
    stayed = set(doc["was"]) - gone
    # a name that stayed out of the way is in `was` too, so a second round finds nothing more to take
    for name in sorted(os.listdir(at.data), key=lambda n: not n.endswith(("-wal", "-shm", "-journal"))):
        beside = re.sub(r"-(wal|shm|journal)$", "", name) in stayed  # belongs to a database that stays
        if name not in doc["was"] and not beside:
            away(os.path.join(at.data, name), "data")
    moved = {src for src, _dst in doc["moves"]}
    for path in doc["absent"]:
        # A whole folder that went (models) comes back as a whole below. Never descend into the
        # replacement to clear an absent child: even the folder itself may be a link now.
        if os.path.dirname(path) not in moved and os.path.lexists(path):
            away(path, os.path.basename(os.path.dirname(path)))
    # the last one moved comes back first: a folder before the parts that were taken out of it
    waiting = [(src, dst) for src, dst in reversed(doc["moves"]) if os.path.lexists(dst)]
    for src, dst in waiting:
        if os.path.lexists(src):
            away(src, os.path.basename(os.path.dirname(dst)))
    os.sync()
    for src, dst in waiting:
        os.rename(dst, src)
    for name, path in {**{n: os.path.join(at.data, n) for n in NAMES_IN}, EXPORTS: at.exports}.items():
        keep = os.path.join(at.before, doc["stamp"], KEPT_LISTS, name)
        if os.path.exists(keep):
            _copy_whole(keep, path)
    os.sync()  # before the kept ones go
    for path, below in (
        (os.path.join(at.before, doc["stamp"]), at.before),
        (os.path.join(at.aside, doc["stamp"]), at.aside),
    ):
        try:
            _remove(path, below, at)
        except OSError as e:  # everything is back: what is left over is no reason to undo that
            logger.warning("[Reset] %s could not be deleted: %s", path, e)


def _folders_of_old(doc: dict[str, Any], at: Places, away: Any) -> None:
    """A folder that stayed while parts of it went must still be one: the new start could write there, and
    through a link in its place those parts would be put back, or taken, somewhere else."""
    moved = {src for src, _dst in doc["moves"]}
    parents = {os.path.dirname(p) for p in [*moved, *doc["absent"]]}
    for parent in sorted(p for p in parents if os.path.dirname(p) == at.data and p not in moved):
        if os.path.isdir(parent) and not os.path.islink(parent):
            continue
        if os.path.lexists(parent):
            away(parent, "data")
        owner = os.lstat(at.data)
        os.mkdir(parent, 0o700)
        os.chown(parent, owner.st_uid, owner.st_gid, follow_symlinks=False)


# --- once Kiboto runs -----------------------------------------------------------------------------


def settle(at: Places = HERE, run: Run = run_tool, healthy: Any = None) -> str:
    """The root service, once after its start: is the new start well? Then the old goes; else back. What
    can't be deleted yet is tried again (clear_until_done), and the page names it."""
    doc = state(at)
    if doc.get("phase") == "trying":
        ok, why = _well(healthy or native_update.healthy)
        if not ok and doc.get("no_way_back"):  # the old ones could not be put back: they stay kept
            logger.error("[Reset] Kiboto is not well (%s), and the old settings could not come back", why)
            return "trying"
        if not ok:
            logger.error("[Reset] Kiboto is not well with new settings (%s): the old ones come back", why)
            _save({**doc, "unwell": True}, at)
            run(["systemctl", "--no-block", "reboot"], timeout=60)
            return "back"
        entry = {"at": doc["at"], "stamp": doc["stamp"], "unknown": doc["unknown"], "left": doc["left"]}
        doc = _save({**doc, "phase": "clearing", "earlier": [*(doc.get("earlier") or []), entry]}, at)
        _drop_unit(at, run)
    if doc.get("phase") != "clearing":
        return str(doc.get("phase") or "")
    return _clear(doc, at)


def _well(healthy: Any) -> tuple[bool, str]:
    """TRY_SECS for a start that is well. The check of an update gives up after a minute of "degraded";
    here that is no answer: a part may take its time, and going back takes everything back."""
    end = time.monotonic() + TRY_SECS
    while True:
        ok, why = healthy(int(PORT), timeout=max(1.0, end - time.monotonic()))
        if ok or time.monotonic() >= end:
            return ok, why
        time.sleep(2)


def _clear(doc: dict[str, Any], at: Places) -> str:
    """What went is deleted. Done only when all of it is known to be gone: a Docker that is silent or a
    list that can't be read means try again."""
    still: dict[str, Any] = {}
    try:
        _note_apps(doc, at)  # never orphan a volume before the list that protects it is on disk
        still["apps"] = _drop_containers(doc.get("containers") or [])
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Reset] the old apps' containers could not be asked about: %s", e)
        still["apps"] = len(doc.get("containers") or [])
    try:
        if doc.get("versions") is None:
            with _NOTE:  # from here on only these: a version made later belongs to the new settings
                doc = _save({**state(at), "versions": boot_environments.names_on_disk()}, at)
        still["versions"] = _drop_saved_versions(doc["versions"])
        doc = {**doc, "versions": still["versions"]}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:
        logger.warning("[Reset] the saved versions could not be looked at: %s", e)
        still["versions"] = [""]
    try:
        _remove(os.path.join(at.aside, doc["stamp"]), at.aside, at)
    except OSError as e:
        logger.warning("[Reset] the old settings could not be deleted: %s", e)
        still["files"] = True
    versions = doc.get("versions")
    with _NOTE:
        doc = state(at)
        if any(still.values()):
            _save({**doc, "still": still, "versions": versions}, at)
            return "clearing"
        _finish(at, doc)
    logger.warning("[Reset] the settings are new; what was closed is in %s", at.before)
    return "done"


def clear_until_done(at: Places = HERE, run: Run = run_tool, sleep: Any = time.sleep) -> None:
    """In a thread of the root service's: settle, and again while something is left; seldom after an hour."""
    rounds = 0
    while settle(at, run) == "clearing":
        rounds += 1
        sleep(CLEAR_EVERY if rounds < 12 else CLEAR_EVERY * 12)


def _note_apps(doc: dict[str, Any], at: Places) -> None:
    """What each app of before keeps where no list shows it once its containers are gone: its volumes, and
    its own folder in the apps' folder. For the System disk page's "Kept by apps you had" (apps_kept).
    Only now that there is no way back, so nothing has to be taken off that list again."""
    from backend.services import app_folder_remove

    roots: list[str] = sorted({*(doc.get("roots") or []), *app_folder_remove.apps_roots()})
    apps_kept.add(apps_kept.of_now(roots, only=set(doc.get("containers") or [])), os.path.join(at.data, KEPT_APPS))


def _drop_containers(ids: list[str]) -> int:
    """The apps of before, never a volume of theirs: not an unnamed one either. Returns how many are still
    there; raises when Docker doesn't say."""
    from backend.docker_client import docker_request

    def there() -> list[str]:
        status, rows = docker_request("GET", "/containers/json?all=1", timeout=20)
        if status != 200 or not isinstance(rows, list):
            raise RuntimeError("Docker did not list its containers.")
        return [cid for cid in _apps_of(rows) if cid in ids]

    for cid in there():
        status, said = docker_request("DELETE", f"/containers/{cid}?v=false&force=true", timeout=120)
        if status not in (204, 404):
            logger.warning("[Reset] an old app's container is still there: %s", json.dumps(said)[:200])
    return len(there())


def _drop_saved_versions(old: list[str]) -> list[str]:
    """The saved versions of before the reset (`old`) hold the old settings and passwords. Returns the names
    of those that are still there. They are read from the disk: the page's list went with the settings."""
    for name in [n for n in boot_environments.names_on_disk() if n in old]:
        try:
            boot_environments.delete_copy(name)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
            logger.warning("[Reset] the saved version %s could not be deleted: %s", name, e)
    return [n for n in boot_environments.names_on_disk() if n in old]


def _remove(path: str, below: str, at: Places) -> None:
    """A folder of the reset's own, never through a link, never beyond this file system."""
    if os.path.dirname(path) != below or os.path.islink(path) or not os.path.isdir(path):
        return
    dev = os.lstat(path).st_dev
    if any(m == path or m.startswith(path + "/") for m in _mounted_below(at)):
        raise OSError(f"something is mounted in {path}")
    for _here, dirs, _files, fd in os.fwalk(path, follow_symlinks=False):
        if not all(_same_disk(d, fd, dev) for d in dirs):
            raise OSError(f"{path} holds a part of another file system")
    shutil.rmtree(path)


# --- what stays closed ----------------------------------------------------------------------------


def kept(at: Places = HERE) -> list[dict[str, Any]]:
    """Root, reads only: what earlier resets keep closed, newest first."""
    rows = []
    for e in reversed(state(at).get("earlier") or []):
        path = os.path.join(at.before, str(e.get("stamp") or "-"))
        if os.path.isdir(path) and not os.path.islink(path):
            rows.append({"at": e.get("at"), "id": e["stamp"], "bytes": _size(path), "unknown": e.get("unknown") or []})
    return rows


def main(what: str, sleep: Any = time.sleep, at: Places = HERE, run: Run = run_tool) -> int:
    """`start`: tried again right away, then every half minute (the unit's Restart). As long as the files
    are a mix nothing of Kiboto starts, so every fourth time it goes forward instead of back: a machine
    never stays without Kiboto because of one file that can't be moved one way."""
    if what != "start":
        return 2
    held = os.path.exists(at.hold)
    for n in range(4):
        try:
            start(at, run, on=n == 3)
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError):
            logger.exception("[Reset] the reset stopped, and is tried again")
            sleep(3)
            continue
        if held:  # an earlier round failed, so their start may be over
            run(["systemctl", "start", "--no-block", "kiboto-door.service", "kiboto.service"], timeout=60)
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
