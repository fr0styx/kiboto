"""Work a restart at night would cut off and the job list does not show (Kiboto OS).

Most long work is a job (jobs.py), and night_look asks the job list. What keeps a state of its own is here:
parts of Kiboto by the names they note while they work, files other devices are writing, copies made by
other programs, and commands in terminals. Nothing here wakes a drive. A part that was never loaded is not
loaded to be asked: it has no work.

New work that takes longer than a few seconds belongs in the job list. What cannot be there goes in here.
"""

from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

from backend import incoming
from backend.fsutil import read_json

Reason = dict[str, Any]
PROC = "/proc"
SMB_PORT = 445
MAKING_SECS = 6 * 3600  # a light machine noted as being made for longer was cut off
# threads that work on something and are seen nowhere else, by the name they are started with
THREADS = frozenset(
    {
        *("AcousticFanSweepThread", "ModelBenchmark", "RebuildWatch", "app-updates", "boxes-action"),
        *("boxes-update-all", "ha-app-add", "malware-scan", "music-import", "netboot-check"),
        *("netboot-prepare", "tiering-unmerge"),
    }
)
COPIES = frozenset({"borg", "cp", "dd", "mv", "restic", "rsync", "scp"})
# what borg and restic are told to do; the first of these in the line is meant, a folder may have such a name too
BACKUP_WORDS = frozenset({"backup", "check", "copy", "create", "extract", "mount", "prune", "restore", "serve"})
STREAMS = frozenset({"btrfs", "zfs"})  # these only while they send or receive


def _job(title: str, title_id: str, **params: Any) -> Reason:
    return {"code": "job", "name": title, "title_id": title_id, "title_params": params}


def _named(title: str, title_id: str, name: Any) -> Reason:
    return _job(title.format(name=name), title_id, name=str(name))


def _part(name: str) -> Any:
    return sys.modules.get(f"backend.services.{name}")


def _first(names: Any) -> str:
    return next(iter(tuple(names)), "")


# --- parts of Kiboto --------------------------------------------------------------------------------


def _tiering() -> Reason | None:
    part = _part("tiering")
    # its mover is a program of its own and goes on when Kiboto alone starts again
    if not part or not (part._busy or (part.folders() and part._mover_at_work())):
        return None
    return _job("Moving files between fast and slow storage", "jobs.t.tiering")


def _sync() -> Reason | None:
    part = _part("two_way_sync")
    pair_id = _first(part._RUNNING) if part else ""
    if not pair_id:
        return None
    pair = next((p for p in part.list_pairs() if p["id"] == pair_id), {})
    folder, box = os.path.basename(str(pair.get("local") or "")), str(pair.get("remote") or "").split(":", 1)[0]
    words = {"folder": folder or pair_id, "box": box or "?"}
    return _job("Keep {folder} in step with {box}".format(**words), "jobs.t.fedsync", **words)


def _machine_held() -> Reason | None:
    part = _part("vm_store")
    vm_id = _first(part.MOVING) if part else ""
    if not vm_id:
        return None
    vms = read_json(part.VMS_CONFIG_FILE, default=None) or []
    name = next((vm["name"] for vm in vms if vm.get("id") == vm_id and vm.get("name")), vm_id)
    return _named("Put back {name}", "jobs.t.put_back", name)


def _light_machine_made() -> Reason | None:
    part = _part("lxc_machines")
    for name, note in (part._notes() if part else {}).items():
        since = time.time() - float(note.get("created_at") or time.time())
        if note.get("state") == "creating" and since < MAKING_SECS:
            return _named("Installing {name}", "jobs.t.app_install", name)
    return None


def _offsite() -> Reason | None:
    """A check or a tidy of a backup's store; a backup itself is a job."""
    part = _part("offsite_backup")
    repo_id = _first(part._BUSY) or _first(part._RUNNING) if part else ""
    if not repo_id:
        guest = _part("fed_backup_guest")
        peer = _first(guest._busy) if guest else ""
        repo_id = guest.repo_id(peer) if peer else ""
    if not repo_id:
        return None
    rows = part.list_repos() if part else []
    name = next((r.get("name") for r in rows if r.get("id") == repo_id), "") or repo_id
    return _named("Offsite backup: {name}", "jobs.t.offsite", name)


def _app() -> Reason | None:
    """An app being changed, up to the look whether it holds up."""
    stacks, git = _part("docker_stacks"), _part("git_stacks")
    name = (_first(stacks._APPLYING) if stacks else "") or (_first(git._IN_FLIGHT) if git else "")
    return _named("Apply {name}", "jobs.t.stack_apply", name) if name else None


def _netboot() -> bool:
    """Another computer is being installed from here. One that never said it had finished stays "started"
    until somebody opens that page: it counts while it may still fetch files."""
    part = _part("netboot")
    begun = (
        [float(j.get("started_at") or 0) for j in part.state()["jobs"] if j.get("state") == "started"] if part else []
    )
    return bool(begun) and time.time() < max(begun) + part.TOKEN_SECS


def _in_the_background() -> Reason | None:
    threads = any(t.name in THREADS for t in threading.enumerate())
    if not (threads or incoming.at_work() == "change" or _netboot()):
        return None
    return _job("Work in the background", "jobs.t.background")


def _md_array() -> Reason | None:
    """A RAID the kernel builds again or checks. ZFS and btrfs are asked by the job list."""
    name = ""
    for line in _read("mdstat").splitlines():
        head = re.match(r"(md\S+) :", line)
        name = head.group(1) if head else name
        work = re.search(r"\b(recovery|resync|reshape|check|repair)\s*=", line)
        if work and work.group(1) == "check":
            return _job(f"Checking {name} for errors", "jobs.t.scrub_pool", pool=name)
        if work:
            return _job(f"Rebuilding {name}", "jobs.t.resilver_pool", pool=name)
    return None


# --- other devices and other programs -------------------------------------------------------------------


def _read(*parts: str) -> str:
    """ "" for what is not there (a program that has just ended); anything else that can't be read is an error."""
    try:
        with open(os.path.join(PROC, *parts), encoding="utf-8", errors="replace") as f:
            return f.read()
    except (FileNotFoundError, ProcessLookupError):
        return ""


def _sends_files() -> Reason | None:
    return _job("Copy from another device", "jobs.t.incoming") if incoming.at_work() == "file" else None


def _smb_connected() -> bool:
    for table in ("tcp", "tcp6"):
        for line in _read("net", table).splitlines()[1:]:
            part = line.split()
            if len(part) > 3 and part[3] == "01" and part[1].endswith(f":{SMB_PORT:04X}"):
                return True
    return False


def _smb_writes() -> Reason | None:
    """A file another computer has open for writing in a shared folder: a copy, a Mac's backup, or a document
    left open. Which of these cannot be told, so each counts. The file server is asked only while a
    computer is connected."""
    if not _smb_connected():
        return None
    from backend.services import smb_sessions

    said = smb_sessions.list_sessions()
    if any(f.get("writes", True) for f in said.get("open_files") or []):
        return _job("Copy or open file on another computer", "jobs.t.smb_open")
    return None


def _programs() -> Iterator[tuple[str, list[str]]]:
    try:
        pids = [p for p in os.listdir(PROC) if p.isdigit()]
    except FileNotFoundError:  # no Linux: tests
        return
    for pid in pids:
        name = _read(pid, "comm").strip()
        # without a command line it has ended, and whoever started it has not asked how
        if (name in COPIES or name in STREAMS) and (line := _read(pid, "cmdline")):
            yield name, line.split("\0")


def _copies() -> Reason | None:
    """A copy made by a program: another machine's replication or backup into this one, an app's, a person's."""
    for name, line in _programs():
        waits = "--daemon" in line  # rsync's server, which runs all day
        if name in ("borg", "restic"):  # a backup opened to look into it, for as long as that takes
            waits = next((word for word in line if word in BACKUP_WORDS), "") == "mount"
        streams = any(word in ("send", "receive", "recv") for word in line[1:3])
        if (name in COPIES and not waits) or (name in STREAMS and streams):
            return _job("Copy from another device", "jobs.t.incoming")
    return None


def _terminal() -> Reason | None:
    """A command in a terminal that Kiboto keeps open."""
    part = _part("term_sessions")
    broker = part._BROKER if part else None
    for session in list(broker.sessions.values()) if broker else []:
        if session.started and not session.ended and not session.holder.foreground()[0]:
            return _job("Command in a terminal", "jobs.t.terminal")
    return None


LOOKS: tuple[Callable[[], Reason | None], ...] = (
    *(_tiering, _sync, _machine_held, _light_machine_made, _offsite, _app, _md_array),
    *(_sends_files, _smb_writes, _copies, _terminal, _in_the_background),
)


def look() -> Reason | None:
    return next((why for ask in LOOKS if (why := ask())), None)


def unseen() -> bool:
    """Whether files can come in on a way that does not tell what is written: NFS, SFTP, iSCSI."""
    from backend.services import iscsi_target, nfs_engine, sftp_engine

    sftp = sftp_engine.get_sftp_engine().get_config().get("enabled")
    return bool(sftp or iscsi_target.enabled() or nfs_engine.get_nfs_engine().list_exports())
