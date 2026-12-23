"""Versioned, deduplicated, encrypted offsite backup with restic (Batch 6).

A repository is a folder (a USB disk, another NAS), an rclone remote ("rclone:name:path",
using Kiboto's rclone config, so every cloud rclone supports works) or a restic REST server
("rest:http://host:8000/name/", for example another Kiboto running the backup-target app,
FEAT-08). restic encrypts
everything with the repository key, stores each file once however many versions exist, and
keeps the versions the retention rules ask for. The key lives in the data folder; without it
the backup can't be read, so the interface offers it for safe keeping.
"""

import contextlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from datetime import datetime
from typing import Any

from backend import config, legacy_names
from backend.config import DATA_DIR, RCLONE_CONFIG_FILE, logger
from backend.fsutil import atomic_write_json, atomic_write_text, read_json, resolve_within
from backend.services import object_lock, offsite_reader

REPOS_FILE = os.path.join(DATA_DIR, "offsite_repos.json")
KEY_DIR = os.path.join(DATA_DIR, "offsite_keys")
DEFAULT_KEEP = {"daily": 7, "weekly": 4, "monthly": 12}
_LOCK = threading.Lock()
_RUNNING: dict[str, Any] = {}  # a restic Popen, or offsite_reader's stand-in: each has terminate()
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")
_BUSY: set[str] = set()  # repos with a backup or restore started, before restic itself runs
WARN_EXIT = 3  # restic backup: the snapshot was made, but some files could not be read
OFF_BOX_ROOTS = ("/mnt/disks/", "/mnt/remotes/", "/mnt/addons/")  # USB and network disks
_HOST = re.compile(r"^kiboto-[0-9a-f]{8}$")
FILE_TAG = "kiboto"  # restic's tag on every off-site file backup
# what lists, restores and prunes the file backups: also those made before the rebrand, until each
# repo has been retagged (rename_old_marks); restic takes several --tag as "any of them"
FILE_TAGS = ["--tag", FILE_TAG, "--tag", legacy_names.OLD_BACKUP_TAG]
# rest:http(s)://host[:port][/path]; user and password go in their own fields, never the address
_REST = re.compile(r"^rest:https?://[A-Za-z0-9.\-\[\]:]+(/[A-Za-z0-9._~\-/]*)?$")
# A backup to a friend's box (Friends' Kiboto F4, fed_backup_guest) also carries: the friend's box, the
# hours it may run in, its speed limits (KiB/s), the friend's tunnel as its way out, the share of the data
# the weekly check reads. save_repo keeps them; only set_friend_fields sets them.
FRIEND_FIELDS = ("friend", "window", "limits", "http_proxy", "check_percent")


class ResticError(RuntimeError):
    pass


class BusyError(RuntimeError):
    pass


def host_id() -> str:
    """The host name this NAS's backups carry in restic (REL-16). It stays the same across
    updates, which give the container a new hostname each time; with a new one restic re-read
    every file and the old versions were never pruned."""
    path = os.path.join(DATA_DIR, "offsite_host")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            value = f.read().strip()
        if _HOST.match(value):
            return value
        old = legacy_names.OLD_RESTIC_HOST_START
        if value.startswith(old) and _HOST.match("kiboto-" + value[len(old) :]):
            value = "kiboto-" + value[len(old) :]  # the same mark in Kiboto's name (rename_old_marks)
            atomic_write_text(path, value + "\n")
            atomic_write_text(os.path.join(DATA_DIR, "offsite_host_renamed"), "1\n")
            return value
    value = f"kiboto-{secrets.token_hex(4)}"
    os.makedirs(DATA_DIR, exist_ok=True)
    atomic_write_text(path, value + "\n")
    return value


def rename_old_marks(repo: dict[str, Any]) -> bool:
    """Once per repo, before a backup: its snapshots made before the rebrand take Kiboto's tag and
    host, so they are pruned with the rest and the next backup finds its parent (restic looks for it
    by host). A failure is logged and tried again next time; the backup goes on either way.
    True when the repo is done."""
    host_id()  # an old host is renamed first, which says there are old names to rename
    mark = os.path.join(DATA_DIR, "offsite_renamed", str(repo["id"]))
    if os.path.exists(mark) or not os.path.exists(os.path.join(DATA_DIR, "offsite_host_renamed")):
        return True
    old_tag, old_host = legacy_names.OLD_BACKUP_TAG, legacy_names.OLD_RESTIC_HOST_START + host_id()[len("kiboto-") :]
    try:
        run_restic(repo, ["tag", "--tag", old_tag, "--add", FILE_TAG, "--remove", old_tag], timeout=1800)
        run_restic(repo, ["rewrite", "--host", old_host, "--new-host", host_id(), "--forget"], timeout=3600)
    except ResticError as e:
        logger.warning("[Offsite] %s: the old names of earlier backups stay for now: %s", repo.get("name"), e)
        return False
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    atomic_write_text(mark, "done\n")
    return True


def _device(path: str) -> int | None:
    while path and path != "/" and not os.path.exists(path):
        path = os.path.dirname(path)
    try:
        return os.stat(path or "/").st_dev
    except OSError:
        return None


def same_disk(location: str, paths: list[str]) -> bool:
    """True when a folder destination sits on the same storage as the folders it protects, so
    one failed disk, a theft or a fire takes both (REL-16)."""
    if not location.startswith("/") or location.startswith(OFF_BOX_ROOTS):
        return False
    dev = _device(location)
    return dev is not None and any(_device(p) == dev for p in paths)


def _in_storage(path: str) -> bool:
    """True for paths inside the storage folders (pool, remotes, disks); never the app or system."""
    return resolve_within(path, config.ALLOWED_BROWSE_ROOTS) is not None


def restic_available() -> bool:
    return shutil.which("restic") is not None


def _repos() -> dict[str, dict[str, Any]]:
    data = read_json(REPOS_FILE, {}) or {}
    return data.get("repos") or {}


def _save(repos: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(REPOS_FILE, {"repos": repos})


def _key_file(repo_id: str) -> str:
    return os.path.join(KEY_DIR, f"{repo_id}.key")


def _public(repo: dict[str, Any]) -> dict[str, Any]:
    """A repository as the interface sees it: the REST password stays on the server."""
    out = {k: v for k, v in repo.items() if k not in ("rest_password", "complete_pair")}
    out["has_rest_password"] = bool(repo.get("rest_password"))
    out["same_disk"] = same_disk(repo.get("location") or "", repo.get("paths") or [])
    out["locked_until"] = object_lock.locked_until(repo)  # FEAT-03
    out["plain_http"] = plain_http_outside(repo.get("location") or "")  # NSEC-17
    return out


_CGNAT = ipaddress.ip_network("100.64.0.0/10")  # Tailscale and Headscale addresses
_LAN_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".ts.net")


def plain_http_outside(location: str) -> bool:
    """rest:http:// to a host that isn't on this network or a tailnet: the REST user and password
    would cross the internet in the clear (NSEC-17). Names without a dot count as local."""
    m = re.match(r"^rest:http://(\[[^\]]+\]|[^/:]+)", location or "")
    if not m:
        return False
    host = m.group(1).strip("[]").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "." in host and not host.endswith(_LAN_SUFFIXES)
    return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip in _CGNAT)


def list_repos() -> list[dict[str, Any]]:
    return [_public(r) for r in _repos().values()]


def _check_location(location: str) -> None:
    if location.startswith("rest:"):
        if not _REST.match(location):
            raise ValueError(
                "A REST server address looks like rest:http://friend-nas:8000/yourname/ "
                "(put the user name and password in their own fields)."
            )
        return
    if not location or not location.startswith(("/", "rclone:")):
        raise ValueError(
            "The destination is a folder (/mnt/disks/usb/backup), an rclone remote (rclone:name:path) "
            "or a restic REST server (rest:http://host:8000/name/)."
        )
    if location.startswith("/") and not _in_storage(location):
        raise ValueError("A folder destination must be on the storage (for example a USB disk under /mnt/disks).")


def _access_fields(location: str, old: dict[str, Any], user: str, password: str) -> dict[str, Any]:
    """The saved kit includes the REST sign-in. A blank password keeps the last one."""
    saved = old.get("kit_saved_at")
    if not location.startswith("rest:"):
        return {"kit_saved_at": saved}
    from backend import secret_box

    user = (user or "").strip()
    if user and not re.fullmatch(r"[A-Za-z0-9._@-]{1,64}", user):
        raise ValueError("Use letters, digits, dots, dashes and @ for the REST user name.")
    previous = old.get("rest_password", "")
    if user != old.get("rest_user", ""):
        saved = None
    elif saved and password:
        # Sealing the same password twice produces different values.
        try:
            if secret_box.unseal(previous) != password:
                saved = None
        except secret_box.SecretBoxError:
            saved = None  # allow replacing an unreadable password
    sealed = secret_box.seal(password) if password else previous
    return {"rest_user": user, "rest_password": sealed, "kit_saved_at": saved}


def refit_paths(where: Callable[[str], str]) -> tuple[list[tuple[str, str]], list[str]]:
    """After a move to Kiboto OS (moved_in): each backed-up folder, and a destination folder on the
    storage, that is not there is pointed where `where` finds it on this machine's pools (D4).
    Returns (before, now) pairs and the names of repositories with a folder found on no pool."""
    changed: list[tuple[str, str]] = []
    left: list[str] = []
    with _LOCK:
        repos = _repos()
        touched = False
        for repo in repos.values():
            new_paths = []
            for p in repo.get("paths") or []:
                now = where(p)
                if now:
                    changed.append((p, now))
                    touched = True
                elif not os.path.isdir(p):
                    left.append(str(repo.get("name") or repo.get("id")))
                new_paths.append(now or p)
            repo["paths"] = new_paths
            loc = str(repo.get("location") or "")
            if loc.startswith("/"):
                now = where(loc)
                if now:
                    changed.append((loc, now))
                    repo["location"] = now
                    touched = True
                elif not os.path.isdir(loc):  # a local copy that would land on the system disk
                    left.append(str(repo.get("name") or repo.get("id")))
        if touched:
            _save(repos)
    return changed, sorted(set(left))


def get_repo(repo_id: str) -> dict[str, Any]:
    repo = _repos().get(repo_id)
    if not repo:
        raise KeyError("No such backup.")
    return repo


def _scope(repo: dict[str, Any]) -> tuple[str, frozenset[str], bool]:
    return str(repo.get("location") or ""), frozenset(repo.get("paths") or []), bool(repo.get("apps"))


def _clear_stale_results(previous: dict[str, Any], current: dict[str, Any]) -> None:
    """The old snapshots remain useful, but cannot prove this new selection is protected."""
    if not previous or _scope(previous) == _scope(current):
        return
    current.update(
        last_backup=None,
        last_complete_backup=None,
        complete_pair=None,
        last_result="",
        last_unreadable=0,
        unreadable_files=[],
        backup_gaps=[],
        database_exports=[],
        apps_seen=0,
        apps_outside=[],
        last_drill=None,
        last_drill_result="",
        last_drill_verified="",
        kit_saved_at=None,
    )
    if previous.get("location") != current.get("location"):
        current.update(initialized=False, last_check=None, check_failed=False)
    if not set(previous.get("paths") or []).issubset(current.get("paths") or []):
        # A replacement that drops the original source must not retire the old job.
        current["replaces_job"] = ""


def _require_sources(paths: list[str], apps: bool) -> None:
    if not paths and not apps:
        raise ValueError("Choose at least one folder on the storage to back up.")


def save_repo(
    repo_id: str,
    name: str,
    location: str,
    paths: list[str],
    keep: dict[str, int] | None = None,
    hour: int | None = 2,
    rest_user: str = "",
    rest_password: str = "",
    lock_days: int = 0,
    apps: bool | None = None,
) -> dict[str, Any]:
    """Adds or changes a backup. `apps`: whether it holds "Apps and their data" (ADR 0008); None
    keeps what it was (off for a new one: the pages tick it for a new backup when apps exist)."""
    if not _ID.match(repo_id or ""):
        raise ValueError("Use lowercase letters, digits and dashes for the id.")
    _check_location(location or "")
    clean_paths = [p for p in (paths or []) if p.startswith("/") and ".." not in p.split("/") and _in_storage(p)]
    k = {**DEFAULT_KEEP, **{x: max(0, min(int(v), 1000)) for x, v in (keep or {}).items() if x in DEFAULT_KEEP}}
    days = object_lock.lock_days(lock_days) if location.startswith("rclone:") else 0
    with _LOCK:
        repos = _repos()
        old = repos.get(repo_id, {})
        selected_apps = bool(old.get("apps")) if apps is None else bool(apps)
        _require_sources(clean_paths, selected_apps)
        repos[repo_id] = {
            "id": repo_id,
            "name": name or repo_id,
            "location": location,
            "paths": clean_paths,
            "keep": k,
            "hour": None if hour is None else max(0, min(int(hour), 23)),
            "initialized": old.get("initialized", False),
            "last_backup": old.get("last_backup"),
            "last_check": old.get("last_check"),
            "check_failed": old.get("check_failed", False),
            "last_unreadable": old.get("last_unreadable", 0),
            "unreadable_files": old.get("unreadable_files", []),
            "backup_gaps": old.get("backup_gaps", []),
            "database_exports": old.get("database_exports", []),
            "last_complete_backup": old.get("last_complete_backup"),
            "complete_pair": old.get("complete_pair"),
            "last_result": old.get("last_result", ""),
            "last_drill": old.get("last_drill"),
            "last_drill_result": old.get("last_drill_result", ""),
            "last_drill_verified": old.get("last_drill_verified", ""),
            "created_at": old.get("created_at") or time.time(),
            "restored_from_kit": old.get("restored_from_kit") if old.get("location") == location else None,
            # the server refused deletes once (append-only); a new address is asked again
            "append_only": bool(old.get("append_only")) and old.get("location") == location,
            **_access_fields(location, old, rest_user, rest_password),
            # a bucket with Object Lock keeps every write this many days (FEAT-03)
            "lock_days": days,
            "lock_check": old.get("lock_check") if old.get("location") == location else None,
            # a copy job this backup takes over goes off after its first good run (NREL-19)
            "replaces_job": old.get("replaces_job", ""),
            # "Apps and their data" (ADR 0008): never turned on by itself for a backup made before
            "apps": selected_apps,
            "apps_offered": bool(old.get("apps_offered")) or apps is not None,
            "apps_seen": old.get("apps_seen", 0),
            "apps_outside": old.get("apps_outside", []),
            **{k: old[k] for k in FRIEND_FIELDS if k in old},
        }
        _clear_stale_results(old, repos[repo_id])
        _save(repos)
    return _public(repos[repo_id])


def set_friend_fields(repo_id: str, **fields: Any) -> dict[str, Any]:
    """A backup to a friend's box (fed_backup_guest): sets FRIEND_FIELDS, None takes one away. The
    backup as the interface sees it."""
    unknown = set(fields) - set(FRIEND_FIELDS)
    if unknown:
        raise ValueError(f"Not a field of a friend's backup: {', '.join(sorted(unknown))}")
    with _LOCK:
        repos = _repos()
        if repo_id not in repos:
            raise KeyError("No such backup.")
        row = repos[repo_id]
        for key, value in fields.items():
            if value is None:
                row.pop(key, None)
            else:
                row[key] = value
        _save(repos)
    return _public(repos[repo_id])


def move_repo(repo_id: str, location: str, rest_user: str = "", rest_password: str = "") -> dict[str, Any]:
    """The same repository at a new address, its versions and results kept (a first copy made on a
    disk at home, carried to the friend's box and taken in there: Friends' Kiboto F4)."""
    _check_location(location or "")
    with _LOCK:
        repos = _repos()
        if repo_id not in repos:
            raise KeyError("No such backup.")
        old = repos[repo_id]
        row = {**old, "location": location, **_access_fields(location, old, rest_user, rest_password)}
        if not location.startswith("rest:"):
            row.pop("rest_user", None)
            row.pop("rest_password", None)
        row["append_only"] = False  # asked again at the new address
        repos[repo_id] = row
        _save(repos)
    return _public(repos[repo_id])


def in_window(window: Any, now: float) -> bool:
    """Whether the local hour of `now` is inside a window {"from": h, "to": h} (to may be past midnight;
    from == to: all day). No window: always."""
    if not isinstance(window, dict):
        return True
    start, end = int(window.get("from") or 0) % 24, int(window.get("to") or 0) % 24
    hour = time.localtime(now).tm_hour
    if start == end:
        return True
    return start <= hour < end if start < end else (hour >= start or hour < end)


def set_apps(repo_id: str, on: bool) -> dict[str, Any]:
    """Adds "Apps and their data" to a backup, or answers the offer with no (it is not made again)."""
    with _LOCK:
        repos = _repos()
        if repo_id not in repos:
            raise KeyError("No such backup.")
        old = repos[repo_id]
        _require_sources(old.get("paths") or [], on)
        repos[repo_id] = {**old, "apps": bool(on), "apps_offered": True}
        _clear_stale_results(old, repos[repo_id])
        _save(repos)
    return _public(repos[repo_id])


def reseal_rest_passwords() -> int:
    """Seals the REST passwords again with a new secret key (services/key_rotation.py)."""
    from backend import secret_box

    with _LOCK:
        repos = _repos()
        count = 0
        for repo in repos.values():
            value = str(repo.get("rest_password") or "")
            if secret_box.is_sealed(value):
                repo["rest_password"] = secret_box.seal(secret_box.unseal(value))
                count += 1
        if count:
            _save(repos)
    return count


def delete_repo(repo_id: str) -> bool:
    """Forgets the backup in Kiboto. The repository and its key file stay where they are."""
    with _LOCK:
        repos = _repos()
        found = repos.pop(repo_id, None) is not None
        if found:
            _save(repos)
    return found


def _env(repo: dict[str, Any]) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "RESTIC_REPOSITORY": repo["location"],
            "RESTIC_PASSWORD_FILE": _key_file(repo["id"]),
            "RCLONE_CONFIG": RCLONE_CONFIG_FILE,
            "RESTIC_CACHE_DIR": os.path.join(DATA_DIR, "restic_cache"),
            "RESTIC_PROGRESS_FPS": "0.5",
        }
    )
    env.pop("RESTIC_PASSWORD", None)
    for name in ("RESTIC_REST_USERNAME", "RESTIC_REST_PASSWORD"):
        env.pop(name, None)
    env.update(offsite_reader.proxy_env(repo))  # a friend's box on another network: through its tunnel (F4)
    if repo["location"].startswith("rest:"):
        from backend import secret_box

        if repo.get("rest_user"):
            env["RESTIC_REST_USERNAME"] = repo["rest_user"]
        if repo.get("rest_password"):
            env["RESTIC_REST_PASSWORD"] = secret_box.unseal(repo["rest_password"])
    return env


def _stream(proc: subprocess.Popen, timeout: int, on_line: Callable[[str], Any]) -> tuple[str, str]:
    """Hands each output line to on_line as restic prints it; keeps all but the progress lines."""
    err: list[str] = []
    reader = threading.Thread(target=lambda: err.append(proc.stderr.read() if proc.stderr else ""), daemon=True)
    reader.start()
    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(timeout, _kill)
    timer.start()
    kept: list[str] = []
    try:
        for line in proc.stdout or []:
            if '"message_type":"status"' not in line:
                kept.append(line)
            try:
                on_line(line)
            except Exception:
                logger.debug("offsite: progress line not understood", exc_info=True)
        proc.wait()
    finally:
        timer.cancel()
    reader.join(5)
    if timed_out.is_set():
        raise subprocess.TimeoutExpired(proc.args, timeout)
    return "".join(kept), "".join(err)


def _run(
    repo: dict[str, Any],
    args: list[str],
    timeout: int = 6 * 3600,
    track: bool = False,
    ok: tuple[int, ...] = (0,),
    on_line: Callable[[str], Any] | None = None,
) -> tuple[int, str]:
    """Runs restic; returns its exit code (one of `ok`) and output."""
    code, out, _err = _run_full(repo, args, timeout=timeout, track=track, ok=ok, on_line=on_line)
    return code, out


def _run_full(
    repo: dict[str, Any],
    args: list[str],
    timeout: int = 6 * 3600,
    track: bool = False,
    ok: tuple[int, ...] = (0,),
    on_line: Callable[[str], Any] | None = None,
) -> tuple[int, str, str]:
    """Runs restic; returns its exit code (one of `ok`), output and error output."""
    if not restic_available():
        raise ResticError("restic is not installed in this image.")
    cmd = ["restic", *offsite_reader.limit_args(repo), *args]
    proc = subprocess.Popen(cmd, env=_env(repo), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if track:
        _RUNNING[repo["id"]] = proc
    try:
        out, err = _stream(proc, timeout, on_line) if on_line else proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise ResticError("restic took too long and was stopped.") from None
    finally:
        _RUNNING.pop(repo["id"], None)
    if proc.returncode not in ok:
        raise ResticError((err or out or f"restic exited with {proc.returncode}").strip().splitlines()[-1][:300])
    return proc.returncode, out, err or ""


def run_restic(repo: dict[str, Any], args: list[str], timeout: int = 6 * 3600, track: bool = False) -> str:
    return _run(repo, args, timeout=timeout, track=track)[1]


def _unlock(repo: dict[str, Any]) -> None:
    """Removes locks left by a restic that was killed (a restart, an update, a power cut), which
    would otherwise block every later run. Locks of a running restic stay."""
    try:
        run_restic(repo, ["unlock"], timeout=300)
    except ResticError as e:
        logger.info("[Offsite] unlock of %s skipped: %s", repo["id"], e)


def _message(line: str) -> dict[str, Any]:
    line = line.strip()
    if not line.startswith("{"):
        return {}
    try:
        msg = json.loads(line)
    except ValueError:
        return {}
    return msg if isinstance(msg, dict) else {}


def _progress(job_id: str, msg: dict[str, Any], done_key: str) -> None:
    from backend.services.jobs import job_manager

    pct = msg.get("percent_done")
    if msg.get("message_type") != "status" or pct is None:
        return
    total = msg.get("total_files")
    detail = f"{msg.get(done_key) or 0} of {total} files" if total else ""
    job_manager.update(job_id, percent=round(float(pct) * 100, 1), detail=detail)


# Folders under these hold one mounted disk each (Unraid Unassigned Devices, ZettOS): a backup there
# needs that disk, not a folder made inside the container in its place (NREL-11)
DISK_PARENTS = ("/mnt/disks", "/mnt/remotes", "/mnt/addons")


def disk_missing(location: str) -> str | None:
    """Why a folder destination's disk isn't there, or None. Checks the mount table only, so no
    disk is woken."""
    real = os.path.normpath(location)
    for parent in DISK_PARENTS:
        if real.startswith(parent + "/"):
            top = os.path.join(parent, real[len(parent) + 1 :].split("/")[0])
            if not os.path.ismount(top):
                return f"The disk for this backup ({top}) isn't connected. Plug it in and try again."
    return None


def init(repo_id: str) -> dict[str, Any]:
    repo = get_repo(repo_id)
    if repo["location"].startswith("/"):
        missing = disk_missing(repo["location"])
        if missing:
            raise ResticError(missing)
    os.makedirs(KEY_DIR, mode=0o700, exist_ok=True)
    key = _key_file(repo_id)
    if not os.path.exists(key):
        fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_urlsafe(32))
    if repo["location"].startswith("/"):
        os.makedirs(repo["location"], exist_ok=True)
    try:
        run_restic(repo, ["init"], timeout=600)
    except ResticError as e:
        if "already" not in str(e) and "exists" not in str(e):
            raise
        _opens_with_this_key(repo)  # a backup already there must be this one, not one made with another key
    _update(repo_id, expected=repo, initialized=True)
    return {"initialized": True}


ANOTHER_KEY = (
    "A backup made with another key is already in this place. To use it, add it from its recovery kit "
    "(Backup, Off-site, Connect from a recovery kit); otherwise choose another folder."
)


def _opens_with_this_key(repo: dict[str, Any]) -> None:
    """Reads the backup's settings with this backup's key. A folder that already held a backup from
    another machine or an older setup was taken as ready, and every run, list and restore then failed
    with restic's "wrong password or no key found"."""
    try:
        run_restic(repo, ["cat", "config"], timeout=300)
    except ResticError as e:
        if "wrong password" in str(e) or "no key found" in str(e):
            raise ResticError(ANOTHER_KEY) from e
        raise


def recovery_key(repo_id: str) -> str:
    get_repo(repo_id)
    with open(_key_file(repo_id), encoding="utf-8") as f:
        return f.read().strip()


def _rclone_section(remote: str) -> str:
    """The rclone settings of one remote, as rclone.conf text (empty when unknown)."""
    import configparser

    cp = configparser.RawConfigParser()
    try:
        cp.read(RCLONE_CONFIG_FILE, encoding="utf-8")
    except (OSError, configparser.Error):
        return ""
    if not cp.has_section(remote):
        return ""
    lines = [f"[{remote}]"] + [f"{k} = {v}" for k, v in cp.items(remote)]
    return "\n".join(lines)


KIT_APOSTROPHE = "'\"'\"'"


def _kit_quote(value: str) -> str:
    """One literal shell argument, including spaces and apostrophes."""
    return "'" + value.replace("'", KIT_APOSTROPHE) + "'"


def recovery_kit(repo_id: str) -> str:
    """Everything needed to read this backup on another computer, with plain restic (REL-17):
    the key, where the backup is, the cloud settings it needs, and the commands."""
    repo = get_repo(repo_id)
    key = recovery_key(repo_id)
    loc = repo["location"]
    lines = [
        "Kiboto off-site backup: recovery kit",
        "Keep this outside the NAS (a password manager, a USB stick in a drawer, or printed).",
        "Anyone with this kit can read the backup.",
        "",
        f"Name: {repo.get('name') or repo_id}",
        f"Backup location: {loc}",
        f"Recovery key: {key}",
        f"Folders in it: {', '.join(repo.get('paths') or [])}",
        "",
    ]
    rclone_conf = ""
    if loc.startswith("rclone:"):
        remote = loc.split(":", 2)[1] if loc.count(":") >= 2 else ""
        rclone_conf = _rclone_section(remote)
    quoted = _kit_quote(loc)
    tags = " ".join(FILE_TAGS)
    lines += [
        "To recover files without a working NAS (Linux or macOS terminal):",
        "  1. Keep restic and this kit on a separate device. Open a new, empty folder on another disk.",
        "     Leave space for the restored data. Connect the backup drive at the location above.",
        "     A cloud or network backup still needs a connection to its server.",
        "     Use a private terminal without saved history. Never share the key or the cloud settings.",
    ]
    if rclone_conf:
        lines += [
            "  2. Install rclone. Save the cloud settings below as rclone.conf, then: export RCLONE_CONFIG=./rclone.conf"
        ]
    elif loc.startswith("rclone:"):
        lines += ["  2. Cloud settings missing. Set up the named remote in rclone before continuing."]
    step = 3 if loc.startswith("rclone:") else 2
    if loc.startswith("rest:") and repo.get("rest_user"):
        from backend import secret_box

        password = secret_box.unseal(repo["rest_password"]) if repo.get("rest_password") else ""
        lines += [
            f"  {step}. export RESTIC_REST_USERNAME={_kit_quote(repo['rest_user'])} "
            f"RESTIC_REST_PASSWORD={_kit_quote(password)}",
        ]
        step += 1
    lines += [
        f"  {step}. export RESTIC_PASSWORD={_kit_quote(key)}",
        f"  {step + 1}. List file versions: restic -r {quoted} snapshots {tags}",
        "     Check the date and paths. If no file version is listed, stop and check the location.",
        "     For an earlier version, replace latest with the file snapshot ID from that list.",
        f"  {step + 2}. Run: restic -r {quoted} restore latest --target ./restored {tags}",
        "     To rehearse, append --include '/exact/path/to/a/file' using a known file in that version.",
        "     Open the recovered file and compare it with the original. Keep the original until verified.",
        "     Check database exports separately before starting apps. Restored files alone do not verify an app.",
        "     Clear the terminal environment: unset RESTIC_PASSWORD RESTIC_REST_PASSWORD RESTIC_REST_USERNAME RCLONE_CONFIG",
        "",
        "To bring back the whole server on new hardware: install Kiboto, choose 'Restore from a recovery kit'",
        "in the setup wizard and paste this kit ('Recover on new hardware' in BACKUP_GUIDE.md).",
    ]
    if rclone_conf:
        lines += ["", "----- rclone.conf -----", rclone_conf, "-----------------------"]
    return "\n".join(lines) + "\n"


def mark_kit_saved(repo_id: str) -> float:
    """The person downloaded or copied the kit (REL-17)."""
    with _LOCK:
        repos = _repos()
        if repo_id not in repos:
            raise KeyError("No such backup.")
        now = time.time()
        repos[repo_id]["kit_saved_at"] = now
        _save(repos)
    return now


def kits_not_saved() -> list[dict[str, Any]]:
    """Set-up backups whose recovery kit nobody saved yet."""
    return [
        {"id": r["id"], "name": r.get("name") or r["id"]}
        for r in list_repos()
        if r.get("initialized") and not r.get("kit_saved_at")
    ]


def _backup_job(repo: dict[str, Any], owner: str | None) -> Any:
    from backend.services.jobs import job_manager

    rid = repo["id"]
    return job_manager.register(
        "backup",
        f"Offsite backup: {repo['name']}",
        owner=owner,
        cancel=lambda: cancel(rid),
        title_id="jobs.t.offsite",
        title_params={"name": repo["name"]},
    )


def backup(repo_id: str, owner: str | None = None, job: Any = None) -> dict[str, Any]:
    """Backs up the repository's folders, then applies the retention rules. Files that could not
    be read (restic exit 3) leave a backup of everything else and a warning, not a failure."""
    repo = get_repo(repo_id)
    missing = disk_missing(repo["location"]) if repo["location"].startswith("/") else None
    if missing:
        raise ResticError(missing)  # not a backup into the container where the disk should be (NREL-11)
    if not repo.get("initialized"):
        init(repo_id)
    from backend.services.jobs import job_manager

    job = job or _backup_job(repo, owner)
    summary: dict[str, Any] = {}
    unreadable: list[str] = []
    count = [0]

    def line(text: str) -> None:
        msg = _message(text)
        kind = msg.get("message_type")
        if kind == "status":
            _progress(job.id, msg, "files_done")
        elif kind == "error":
            count[0] += 1
            if len(unreadable) < 20:
                unreadable.append(str(msg.get("item") or (msg.get("error") or {}).get("message") or "")[:300])
        elif kind == "summary":
            summary.update(msg)

    try:
        from backend.services import backup_apps, backup_hooks, encrypted_share_state
        from backend.services.backup_coverage import database_exports, run_coverage

        started = time.time()
        paths = backup_apps.paths_for(repo)  # with the apps' folders when it holds the apps (ADR 0008)
        # an encrypted shared folder goes in as its encrypted files and key box, never readable
        skip = [a for p in [".RecycleBin", *encrypted_share_state.inside_paths(paths)] for a in ("--exclude", p)]
        paths = encrypted_share_state.backup_paths(paths)
        paths, shut = _without_locked(paths)
        if shut and not paths:
            raise ResticError("Nothing to back up: every folder of this backup is an encrypted folder that is locked.")
        if not paths:
            raise ResticError("Nothing to back up: the apps' folder is not on the storage yet.")
        for folder in shut:  # left out: counted as not read, so this run never lets older versions go
            count[0] += 1
            unreadable.append(f"{folder}: an encrypted folder that is locked, left out of this run")
        dumps: list[dict[str, Any]] = []

        def export() -> None:
            job_manager.update(job.id, detail="Writing database dumps")
            dumps.extend(backup_hooks.run_dumps(paths))

        _unlock(repo)
        rename_old_marks(repo)
        with backup_apps.stopped_for_backup(paths, export=export) as stopped:  # only apps a person marked
            code, _out = _read_all(
                repo,
                ["backup", "--json", "--host", host_id(), "--tag", FILE_TAG, *skip, *paths],
                line,
            )
        if code == WARN_EXIT and not count[0]:
            count[0] = 1
        job_manager.update(job.id, detail="Storing a copy of the settings")
        # RES-7: the kit alone brings a whole box back. Dated at the start of this run, so the
        # files stay the newest version for kits that say plain `restore latest`.
        apps = backup_apps.manifest(paths)
        apps["database_exports"] = database_exports(dumps)
        files_id = summary.get("snapshot_id") or ""
        settings_copy = backup_settings(repo, at=started, apps=apps, files_id=files_id)
        result = {
            "snapshot": files_id[:8],
            "files_new": summary.get("files_new", 0),
            "files_changed": summary.get("files_changed", 0),
            "data_added": summary.get("data_added", 0),
            "unreadable": count[0],
            "unreadable_files": unreadable,
            "dumps": dumps,
            "settings_copy": settings_copy[:8] if settings_copy else None,
            "apps_stopped": stopped,
        }
        fields = run_coverage(repo, result, apps, backup_apps.outside_lines(apps), files_id)
        prune = _verify_candidate(repo, fields, files_id, settings_copy, count[0], paths)
        _update(
            repo_id,
            expected=repo,
            **fields,
            last_result="ok",
            last_unreadable=count[0],
            unreadable_files=unreadable,
            apps_seen=len(apps.get("apps") or []),
        )
        if prune:
            _retain(repo, fields["complete_pair"])
        if count[0]:
            job_manager.update(job.id, detail=f"{count[0]} files could not be read")
        job_manager.finish(job.id, "done")
        _log_finished(str(repo.get("name") or repo_id))
        return result
    except (ResticError, backup_apps.StopError) as e:
        _update(repo_id, expected=repo, last_result=f"failed: {e}"[:300])
        job_manager.finish(job.id, "error", error=str(e))
        if isinstance(e, backup_apps.StopError):
            raise ResticError(str(e)) from e
        raise


def _without_locked(paths: list[str]) -> tuple[list[str], list[str]]:
    """(the folders to back up, the encrypted folders left out because they are locked): a locked
    folder is an empty one, and a backup of it must never stand for its files."""
    from backend.services import folder_zfs_state

    is_locked = folder_zfs_state.locked_test()
    return [p for p in paths if not is_locked(p)], [p for p in paths if is_locked(p)]


def _read_all(repo: dict[str, Any], args: list[str], line: Callable[[str], Any]) -> tuple[int, str]:
    """restic backup. On Kiboto OS through the root service, which lets it read every file of the
    folders (people's private folders belong to their own accounts); elsewhere, or for a location
    the root service leaves to Kiboto, by this process as before."""
    from backend import door
    from backend.services import offsite_reader

    try:
        code, out, err = offsite_reader.run(repo, line, _RUNNING)
    except offsite_reader.NotHere as e:
        if str(e) != "no root service here":
            logger.info("[Offsite] %s is backed up by Kiboto itself: %s", repo["id"], e)
        return _run(repo, args, track=True, ok=(0, WARN_EXIT), on_line=line)
    except (door.DoorError, OSError) as e:
        raise ResticError(f"The backup could not be started: {e}") from None
    if code not in (0, WARN_EXIT):
        raise ResticError((err or out or f"restic exited with {code}").strip().splitlines()[-1][:300])
    return code, out


def read_here(repo_id: str, run: Callable[..., tuple[int, str]] | None = None) -> dict[str, Any]:
    """The root service's operation "offsite.read": this backup's restic with the right to read every
    file of its folders (offsite_reader checks them and builds the command)."""
    from backend.services import backup_apps, encrypted_share_state, offsite_reader

    repo = get_repo(repo_id)  # an unknown backup raises KeyError
    raw = repo.get("paths")
    paths: Any = backup_apps.paths_for(repo) if repo.get("apps") and (raw is None or isinstance(raw, list)) else raw
    excludes: list[str] = []
    if isinstance(paths, list) and paths and all(isinstance(p, str) for p in paths):
        # Match backup_now: archive gocryptfs ciphertext/keybox rather than unlocked plaintext,
        # skip locked ZFS mountpoints, and exclude nested encrypted shares.
        paths = encrypted_share_state.backup_paths(paths)
        paths, shut = _without_locked(paths)
        if shut and not paths:
            raise ResticError("Nothing to back up: every folder of this backup is an encrypted folder that is locked.")
        excludes = encrypted_share_state.inside_paths(paths)
        repo = {**repo, "paths": paths}
    elif repo.get("apps"):
        repo = {**repo, "paths": paths}
    return offsite_reader.read_with(
        repo_id, repo, _env(repo), _key_file(repo_id), (host_id(), FILE_TAG), run=run, excludes=excludes
    )


def _pruning_held() -> bool:
    """While writes are frozen, and for restore_pins.PIN_DAYS after the freeze is lifted, old
    versions are not forgotten: the copies from before a suspected attack stay, as they do for
    shares, replicas and backup jobs (storage re-audit ST-8)."""
    from backend.services import restore_pins
    from backend.services.ransomware_guard import get_guard

    return bool(get_guard().frozen or restore_pins.freeze_times())


def _covers_sources(actual: list[str], expected: list[str]) -> bool:
    """Restic can collapse nested selections. Never accept a missing root or a sibling prefix."""
    roots = {os.path.normpath(p) for p in actual if isinstance(p, str) and p.startswith("/")}
    wanted = {os.path.normpath(p) for p in expected}
    return (
        bool(roots)
        and roots <= wanted
        and all(any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots) for path in wanted)
    )


def _pair_state(repo: dict[str, Any], pair: dict[str, Any]) -> str:
    """Only a uniquely newest file snapshot is eligible for retention with --keep-last 1."""
    files, settings = pair.get("files", ""), pair.get("settings", "")
    if not all(re.fullmatch("[0-9a-f]{64}", key) for key in (files, settings)):
        return "unverified"
    try:
        rows = json.loads(run_restic(repo, ["snapshots", "--json"], timeout=600))
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            return "unverified"
        times = {row["id"]: datetime.fromisoformat(row["time"]) for row in rows if FILE_TAG in (row.get("tags") or [])}
        if not any(
            row.get("id") == files and _covers_sources(row.get("paths") or [], pair.get("paths") or []) for row in rows
        ):
            return "unverified"
        if files not in times or not any(
            row.get("id") == settings and SETTINGS_TAG in (row.get("tags") or []) and _files_id(row["tags"]) == files
            for row in rows
        ):
            return "unverified"
        return "newest" if all(t < times[files] for key, t in times.items() if key != files) else "present"
    except (ResticError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("[Offsite] Could not verify the recovery point. Keeping all versions.")
        return "unverified"


def _verify_candidate(
    repo: dict[str, Any],
    fields: dict[str, Any],
    files_id: str,
    settings_id: str | None,
    unreadable: int,
    paths: list[str],
) -> bool:
    """On partial runs keep every version and only report a previous pair still in the repository."""
    complete = not unreadable and not fields["backup_gaps"]
    pair = {"files": files_id, "settings": settings_id or "", "paths": paths} if complete else repo.get("complete_pair")
    state = _pair_state(repo, pair) if pair else "unverified"
    if state == "unverified":
        if fields["last_complete_backup"]:
            fields["backup_gaps"].append("unverified")
        fields.update(complete_pair=None, last_complete_backup=None)
        return False
    fields["complete_pair"] = pair
    return complete and state == "newest"


def _retain(repo: dict[str, Any], pair: dict[str, Any]) -> None:
    # Record the verified replacement before the first removal, including across a restart.
    current = _repos().get(repo["id"])
    if not current or current.get("complete_pair") != pair or _scope(current) != _scope(repo):
        return
    if current.get("append_only") or _pruning_held():
        return
    try:
        _forget(current, current["keep"])
        refreshed = _repos().get(repo["id"])
        if refreshed and _scope(refreshed) == _scope(current) and refreshed.get("complete_pair") == pair:
            _forget_settings(refreshed, pair["files"])
    finally:
        if _pair_state(current, pair) == "unverified":
            _invalidate_pair(current)


def prune_at(repo_id: str, location: str) -> bool:
    """A backup on a server that only adds (a friend's box, Friends' Kiboto F4): its retention rules
    applied through another address of the same repository that may delete for a while (the friend's
    tidy window), with the same key and sign-in. Only after a verified complete backup and not while
    pruning is held. True when it ran."""
    repo = get_repo(repo_id)
    _check_location(location or "")
    pair = repo.get("complete_pair")
    if not pair or _pruning_held():
        return False
    at = {**repo, "location": location}
    if _pair_state(at, pair) == "unverified":
        return False
    _run_full(at, _forget_args(repo["keep"], int(repo.get("lock_days") or 0)))
    return True


def _invalidate_pair(repo: dict[str, Any]) -> None:
    with _LOCK:
        repos = _repos()
        row = repos.get(repo["id"])
        if row and _scope(repo) == _scope(row) and row.get("complete_pair") == repo.get("complete_pair"):
            row.update(last_complete_backup=None, complete_pair=None)
            row["backup_gaps"] = list(dict.fromkeys([*(row.get("backup_gaps") or []), "unverified"]))
            _save(repos)


def _forget(repo: dict[str, Any], k: dict[str, int]) -> None:
    """Applies the retention rules. An append-only server (FEAT-08) refuses every delete with
    HTTP 403: restic exits 0 when only snapshots were to go and fails when packs were, so the
    refusal is read from its messages either way. The backup is then marked append-only and
    later runs leave pruning to the server's owner."""
    if repo.get("append_only"):
        return
    try:
        err = _run_full(repo, _forget_args(k, int(repo.get("lock_days") or 0)))[2]
    except ResticError as e:
        if "(403)" not in str(e):
            raise
        err = str(e)
    if "(403)" in err:
        logger.info("[Offsite] %s: the server is append-only; old versions stay there", repo["name"])
        _update(repo["id"], append_only=True)


def _forget_args(k: dict[str, int], lock_days: int = 0) -> list[str]:
    """restic forget for the retention rules; with a locked bucket every version inside the lock
    stays too (deleting it would only hide it, FEAT-03)."""
    within = ["--keep-within", f"{lock_days}d"] if lock_days else []
    return within + [
        "forget",
        "--prune",
        *FILE_TAGS,
        "--group-by",
        "paths,tags",
        "--keep-last",
        "1",
        "--keep-daily",
        str(k["daily"]),
        "--keep-weekly",
        str(k["weekly"]),
        "--keep-monthly",
        str(k["monthly"]),
    ]


def _start(repo_id: str, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    with _LOCK:
        if repo_id in _BUSY or repo_id in _RUNNING:
            raise BusyError("A backup or restore of this repository is already running.")
        _BUSY.add(repo_id)

    def run() -> None:
        try:
            _safe(fn, *args, **kwargs)
        finally:
            _BUSY.discard(repo_id)

    threading.Thread(target=run, daemon=True, name=f"offsite-{fn.__name__}-{repo_id}").start()


def start_backup(repo_id: str, owner: str | None = None) -> dict[str, Any]:
    """A backup as a job (REL-16): returns at once; progress and the result show in Jobs."""
    repo = get_repo(repo_id)
    job = _backup_job(repo, owner)
    try:
        _start(repo_id, backup, repo_id, owner=owner, job=job)
    except BusyError:
        from backend.services.jobs import job_manager

        job_manager.finish(job.id, "cancelled")
        raise
    return {"status": "started", "job": job.id}


def busy(repo_id: str) -> bool:
    """Whether a backup, restore or check of this repository runs now."""
    return repo_id in _RUNNING or repo_id in _BUSY


def cancel(repo_id: str) -> bool:
    proc = _RUNNING.get(repo_id)
    if proc:
        proc.terminate()
        return True
    return False


def snapshots(repo_id: str) -> list[dict[str, Any]]:
    repo = get_repo(repo_id)
    out = run_restic(repo, ["snapshots", "--json", *FILE_TAGS], timeout=600)  # not the settings copies
    snaps = json.loads(out or "[]")
    return [
        {
            "id": s.get("short_id") or s["id"][:8],
            "full_id": s["id"],
            "time": s.get("time"),
            "paths": s.get("paths", []),
            "hostname": s.get("hostname"),
        }
        for s in sorted(snaps, key=lambda s: s.get("time", ""), reverse=True)
    ]


def browse(repo_id: str, snapshot_id: str, path: str = "/", principal: Any = None) -> list[dict[str, Any]]:
    """Entries directly inside `path` of a backup version. With a principal, only what that
    person may open today (REL-23)."""
    repo = get_repo(repo_id)
    if not re.fullmatch(r"[0-9a-f]{6,64}|latest", snapshot_id):
        raise ValueError("Pick a backup version.")
    path = "/" + path.strip("/")
    can: Callable[[str, bool], bool] | None = None
    if principal is not None:
        from backend.services.path_access import user_can_access_path

        if path != "/" and not user_can_access_path(path, principal, allow_list=True):
            raise PermissionError("You don't have access to this folder.")

        def _can(p: str, is_dir: bool) -> bool:
            return user_can_access_path(p, principal, allow_list=is_dir)

        can = _can

    out = run_restic(repo, ["ls", "--json", snapshot_id, path], timeout=600)
    entries = []
    for line in out.splitlines():
        try:
            node = json.loads(line)
        except ValueError:
            continue
        if node.get("struct_type") != "node":
            continue
        p = node.get("path", "")
        if os.path.dirname(p.rstrip("/")) != path.rstrip("/") and not (path == "/" and p.count("/") == 1):
            continue
        if can is not None and not can(p, node.get("type") == "dir"):
            continue
        entries.append(
            {
                "name": node.get("name"),
                "path": p,
                "is_dir": node.get("type") == "dir",
                "size": node.get("size", 0),
                "mtime": node.get("mtime"),
            }
        )
    return sorted(entries, key=lambda e: (not e["is_dir"], str(e["name"]).lower()))


def _restore_plan(repo_id: str, snapshot_id: str, path: str, target: str) -> tuple[dict[str, Any], list[str], str]:
    repo = get_repo(repo_id)
    if not re.fullmatch(r"[0-9a-f]{6,64}|latest", snapshot_id):
        raise ValueError("Pick a backup version.")
    if not target.startswith("/") or ".." in target.split("/") or not _in_storage(target):
        raise ValueError("Restore into a folder on the storage.")
    _target_fits(target)
    args = ["restore", "--json", snapshot_id, "--target", target, "--include", "/" + path.strip("/")]
    return repo, args, os.path.join(target, path.strip("/"))


def _refuse_locked_target(target: str) -> None:
    """ValueError when `target` is inside a locked encrypted shared folder (gocryptfs or ZFS):
    never write restored plaintext into an empty locked mountpoint."""
    from backend.services import folder_zfs_state
    from backend.services.encrypted_share_state import LOCKED, refuse_locked

    refuse_locked(target)
    if folder_zfs_state.locked(target):
        raise ValueError(LOCKED.format(folder=os.path.basename(os.path.normpath(target)) or target))


def _target_fits(target: str) -> None:
    """ValueError when a restore into `target` would write where no pool is: the folder it goes in
    does not exist (the pool it was on is gone, or was made again under another name), that pool
    is away, or the place is on the system disk. The restore runs as root and makes the folders it
    needs, so before it could fill the system disk with what was meant for a pool."""
    from backend.hardware.pal import pool_registry, system_disk

    parent = os.path.dirname(target.rstrip("/"))
    if not os.path.isdir(parent):
        raise ValueError(f"{parent} does not exist. Choose a folder on a pool that is there now to restore into.")
    away = pool_registry.away_pool_of(target)
    if away:
        raise ValueError(f"The pool {away} is not connected. Connect it, or restore into a folder on another pool.")
    _refuse_locked_target(target)  # never unencrypted into a locked folder's empty place
    if system_disk.on_it(target):
        raise ValueError("That folder is on the system disk, not on a pool. Choose a folder on a pool.")


def _restore_all(repo: dict[str, Any], args: list[str], target: str, line: Callable[[str], Any] | None) -> None:
    """restic restore. On Kiboto OS through the root service, which keeps each file's owner and mode
    (a person's restored private file stays theirs); elsewhere by this process as before."""
    from backend import door
    from backend.services import offsite_reader

    try:
        code, out, err = offsite_reader.run(
            repo,
            line or (lambda text: None),
            _RUNNING,
            "offsite.restore",
            snapshot_id=args[2],
            path=args[6],
            target=target,
        )
    except offsite_reader.NotHere as e:
        if str(e) != "no root service here":
            logger.info("[Offsite] restore from %s by Kiboto itself: %s", repo["id"], e)
        os.makedirs(target, exist_ok=True)
        try:
            _run(repo, args, track=line is not None, on_line=line)
        finally:  # as root, restic gives back owners and modes as the backup has them
            _clear_bits(target, args[6])
        return
    except (door.DoorError, OSError) as e:
        raise ResticError(f"The restore could not be started: {e}") from None
    if code != 0:
        raise ResticError((err or out or f"restic exited with {code}").strip().splitlines()[-1][:300])


def restore_keeping_owners(
    repo_id: str, snapshot_id: str, folder: str, target: str, on_line: Callable[[str], Any] | None = None
) -> None:
    """What `folder` held in a version, into `target` (restic writes <target><folder>), by the root
    service keeping each file's owner and mode (offsite.restore); never by Kiboto itself, whose user
    would then own every file (one app replaced on Kiboto OS, feat-offsite-replace). Checked like
    any restore. ResticError when the root service did not do it, or restic failed or was stopped."""
    from backend import door
    from backend.services import offsite_reader

    repo, args, _restored_to = _restore_plan(repo_id, snapshot_id, folder, target)
    try:
        code, out, err = offsite_reader.run(
            repo,
            on_line or (lambda text: None),
            _RUNNING,
            "offsite.restore",
            snapshot_id=args[2],
            path=args[6],
            target=target,
        )
    except offsite_reader.NotHere as e:
        raise ResticError(f"The root service did not restore it: {e}") from None
    except (door.DoorError, OSError) as e:
        raise ResticError(f"The restore could not be started: {e}") from None
    if code != 0:
        raise ResticError((err or out or f"restic exited with {code}").strip().splitlines()[-1][:300])


def restore_here(repo_id: str, snapshot_id: str, path: str, target: str) -> dict[str, Any]:
    """The root service's operation "offsite.restore": checked like any restore, then restic restore
    keeping owners (offsite_reader)."""
    from backend.services import offsite_reader

    repo, args, _restored_to = _restore_plan(repo_id, snapshot_id, path, target)
    restore = (args[2], args[6], target)
    return offsite_reader.restore_with(repo_id, repo, _env(repo), _key_file(repo_id), restore, _in_storage)


def _run_restore(repo: dict[str, Any], args: list[str], target: str, job: Any = None) -> None:
    from backend.services.jobs import job_manager

    if job is None:
        _restore_all(repo, args, target, None)
        return
    try:
        _restore_all(repo, args, target, lambda text: _progress(job.id, _message(text), "files_restored"))
    except ResticError as e:
        job_manager.finish(job.id, "error", error=str(e))
        raise
    job_manager.finish(job.id, "done")


def restore(repo_id: str, snapshot_id: str, path: str, target: str) -> dict[str, Any]:
    """Restores one file or folder of a backup version into `target` (a folder that gets the
    original path below it), never over the live files."""
    repo, args, restored_to = _restore_plan(repo_id, snapshot_id, path, target)
    _run_restore(repo, args, target)
    return {"restored_to": restored_to}


@contextlib.contextmanager
def held(repo_id: str) -> Iterator[None]:
    """While one app is restored from this repository, nothing else runs restic on it (BusyError
    when something does already)."""
    with _LOCK:
        if repo_id in _BUSY or repo_id in _RUNNING:
            raise BusyError("A backup or restore of this repository is already running.")
        _BUSY.add(repo_id)
    try:
        yield
    finally:
        _BUSY.discard(repo_id)


def restore_contents(
    repo_id: str, snapshot_id: str, folder: str, target: str, on_line: Callable[[str], Any] | None = None
) -> None:
    """What `folder` held in a backup version, put straight into `target` (restic's version:path),
    by Kiboto itself as the whole-box restore's files step does; Stop (cancel) ends it. One app's
    restore (app_restore_one) checks both folders first."""
    repo = get_repo(repo_id)
    if not re.fullmatch(r"[0-9a-f]{6,64}", snapshot_id) or not folder.startswith("/") or not target.startswith("/"):
        raise ValueError("Pick a backup version and a folder in it.")
    args = ["restore", "--json", f"{snapshot_id}:{folder}", "--target", target]
    try:
        _run(repo, args, track=True, on_line=on_line or (lambda text: None))
    finally:
        _clear_bits(target, None)


def _clear_bits(target: str, inside: str | None) -> None:
    """No set-user-ID or set-group-ID bit (nor a file's sticky bit) on what a restore Kiboto ran
    itself wrote into `target`, whatever the backup says (restore_bits); ResticError when not all of
    it could be looked at."""
    from backend.services import restore_bits

    try:
        cleared = restore_bits.clear_restored_at(target, inside)
    except OSError as e:
        raise ResticError(f"The restored files could not all be checked: {e.strerror or e}") from None
    if cleared:
        logger.warning("[Offsite] restore: set-user-ID/set-group-ID bits cleared on %d restored entries", cleared)


def start_restore(repo_id: str, snapshot_id: str, path: str, target: str, owner: str | None = None) -> dict[str, Any]:
    """A restore as a job (REL-16): checked first, then run in the background with progress."""
    from backend.services.jobs import job_manager

    repo, args, restored_to = _restore_plan(repo_id, snapshot_id, path, target)
    rid = repo["id"]
    name = os.path.basename(path.rstrip("/")) or "/"
    job = job_manager.register(
        "restore",
        f"Restore {name} from {repo['name']}",
        owner=owner,
        cancel=lambda: cancel(rid),
        title_id="jobs.t.restore",
        title_params={"name": name, "repo": repo["name"]},
    )
    try:
        _start(rid, _run_restore, repo, args, target, job=job)
    except BusyError:
        job_manager.finish(job.id, "cancelled")
        raise
    return {"status": "started", "job": job.id, "restored_to": restored_to}


def check(repo_id: str, read_percent: int = 0) -> dict[str, Any]:
    """Verifies the repository's structure and reads back a sample of the data (0: the backup's own
    share, 5 % unless it says another: a friend's box reads 2 %)."""
    repo = get_repo(repo_id)
    pct = max(1, min(int(read_percent or repo.get("check_percent") or 5), 100))
    try:
        _unlock(repo)
        run_restic(repo, ["check", f"--read-data-subset={pct}%"])
    except ResticError:
        _update(repo_id, expected=repo, last_check=time.time(), check_failed=True)
        raise
    if repo.get("complete_pair") and _pair_state(repo, repo["complete_pair"]) == "unverified":
        _invalidate_pair(repo)
    # An integrity check cannot repair a failed backup. Clear only a legacy check error.
    with _LOCK:
        repos = _repos()
        if repo_id in repos and _scope(repos[repo_id]) == _scope(repo):
            row = repos[repo_id]
            row.update(last_check=time.time(), check_failed=False)
            if str(row.get("last_result") or "").startswith("check failed:"):
                row["last_result"] = ""
            _save(repos)
    return {"ok": True, "read_percent": pct}


DRILL_EVERY_SECS = 30 * 86400
DRILL_MAX_FILE_BYTES = 20 * 1024 * 1024


def _pick_file(out: str) -> dict[str, Any] | None:
    """One file picked at random among the small ones (reservoir sampling, one pass)."""
    pick, seen = None, 0
    for line in out.splitlines():
        node = _message(line)
        if (
            node.get("struct_type") == "node"
            and node.get("type") == "file"
            and 0 < int(node.get("size") or 0) <= DRILL_MAX_FILE_BYTES
        ):
            seen += 1
            if secrets.randbelow(seen) == 0:
                pick = node
    return pick


def _sha256(path: str) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _mtime(value: Any) -> float | None:
    """restic's RFC 3339 time (nanoseconds) as a timestamp."""
    from datetime import datetime

    text = re.sub(r"(\.\d{6})\d+", r"\1", str(value or "")).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _unchanged(live: str, node: dict[str, Any]) -> bool:
    """The live file still is what the backup holds (same size and modification time)."""
    when = _mtime(node.get("mtime"))
    try:
        st = os.stat(live)
    except OSError:
        return False
    return when is not None and st.st_size == int(node.get("size") or -1) and abs(st.st_mtime - when) < 1


def drill(repo_id: str) -> dict[str, Any]:
    """A restore drill: brings back one small file, picked at random, of the newest version into a
    scratch folder. Its SHA-256 is compared with the live file when that has not changed since the
    backup, otherwise its size is checked; this proves the backup can actually be restored."""
    import shutil
    import tempfile

    repo = get_repo(repo_id)
    out = run_restic(repo, ["ls", "--json", "latest", *FILE_TAGS], timeout=900)
    pick = _pick_file(out)
    if not pick:
        _update(repo_id, expected=repo, last_drill=time.time(), last_drill_result="no file small enough to test")
        return {"ok": False, "reason": "no file small enough to test"}
    scratch = tempfile.mkdtemp(prefix="kiboto-drill-")
    try:
        run_restic(
            repo,
            ["restore", "latest", *FILE_TAGS, "--target", scratch, "--include", pick["path"]],
            timeout=1800,
        )
        restored = os.path.join(scratch, pick["path"].lstrip("/"))
        ok = os.path.isfile(restored) and os.path.getsize(restored) == int(pick["size"])
        digest = _sha256(restored) if ok else ""
        verified = "size"
        if ok and _unchanged(pick["path"], pick):
            verified = "sha256"
            ok = digest == _sha256(pick["path"])
    except ResticError as e:
        _update(repo_id, expected=repo, last_drill=time.time(), last_drill_result=f"failed: {e}"[:300])
        raise
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    _update(
        repo_id,
        expected=repo,
        last_drill=time.time(),
        last_drill_result="ok" if ok else "failed: restored file differs",
        last_drill_verified=verified,
    )
    if not ok:
        raise ResticError("the restored test file differs from the backup")
    return {"ok": True, "file": pick["path"], "size": int(pick["size"]), "sha256": digest, "verified": verified}


def check_lock(repo_id: str) -> dict[str, Any]:
    """Asks the cloud provider whether this backup's bucket keeps every write (FEAT-03)."""
    repo = get_repo(repo_id)
    try:
        result = object_lock.check(repo["location"])
    except object_lock.LockCheckError as e:
        result = {"ok": False, "error": e.reason}
    result["at"] = time.time()
    _update(repo_id, expected=repo, lock_check=result)
    return result


def _update(repo_id: str, *, expected: dict[str, Any] | None = None, **fields: Any) -> None:
    with _LOCK:
        repos = _repos()
        # A slow job can finish after its selection or destination was edited.
        if repo_id in repos and (expected is None or _scope(repos[repo_id]) == _scope(expected)):
            repos[repo_id].update(fields)
            _save(repos)


# Backup A16: a NAS that was off at its hour catches the day up once it is on again
CATCH_UP_AFTER_SECS = 26 * 3600
RETRY_AFTER_SECS = 3600  # one try an hour: a failed backup no longer starts again every minute


def backup_due(repo: dict[str, Any], now: float) -> bool:
    """Whether the daily backup should start now: at its hour, or late when a day was missed; never
    twice within an hour, whatever the last try did."""
    last = float(repo.get("last_backup") or 0)
    if now - float(repo.get("last_attempt") or 0) < RETRY_AFTER_SECS:
        return False
    at_hour = time.localtime(now).tm_hour == repo["hour"] and now - last > 20 * 3600
    missed = last > 0 and now - last > CATCH_UP_AFTER_SECS  # a first backup still waits for its hour
    return at_hour or missed


def _due_and_awake(repo: dict[str, Any], now: float) -> bool:
    """backup_due, or owed since its drives slept; never while the drives of its folders (or of a
    folder destination here) sleep, unless it has had no good backup for three days (sleep_wait)."""
    from backend.services import sleep_wait

    key = f"offsite:{repo['id']}"
    if not (backup_due(repo, now) or sleep_wait.waiting(key)):
        return False
    location = str(repo.get("location") or "")
    paths = [str(p) for p in repo.get("paths") or []] + ([location] if location.startswith("/") else [])
    return not sleep_wait.hold(key, paths, repo.get("last_backup"), repo.get("created_at"), 86400, now)


CHECK_EVERY_SECS = 7 * 86400


def _check_due(repo: dict[str, Any], now: float, hour: int) -> bool:
    """The weekly check, three hours after the backup's hour (or owed since its drives slept)."""
    from backend.services import sleep_wait

    if sleep_wait.waiting(f"offsite-check:{repo['id']}"):
        return True
    late = now - float(repo.get("last_check") or 0) > CHECK_EVERY_SECS
    return late and bool(repo.get("initialized")) and hour == (repo["hour"] + 3) % 24


def _drill_due(repo: dict[str, Any], now: float, hour: int) -> bool:
    """The monthly restore drill, four hours after the backup's hour (or owed since its drives slept)."""
    from backend.services import sleep_wait

    if sleep_wait.waiting(f"offsite-drill:{repo['id']}"):
        return True
    late = now - float(repo.get("last_drill") or 0) > DRILL_EVERY_SECS
    return late and bool(repo.get("last_backup")) and hour == (repo["hour"] + 4) % 24


def _held(repo: dict[str, Any], what: str, now: float) -> bool:
    """The check reads a repository kept on a drive here, and the drill also reads a live file of
    the backed-up folders: while those drives sleep it waits, and starts once they are awake
    (sleep_wait), unless it is overdue."""
    from backend.services import sleep_wait

    location = str(repo.get("location") or "")
    paths = [location] if location.startswith("/") else []
    if what == "drill":
        paths += [str(p) for p in repo.get("paths") or []]
    every, last = (CHECK_EVERY_SECS, "last_check") if what == "check" else (DRILL_EVERY_SECS, "last_drill")
    return sleep_wait.hold(f"offsite-{what}:{repo['id']}", paths, repo.get(last), repo.get("created_at"), every, now)


def run_due(now: float | None = None) -> list[str]:
    """Called every minute by the scheduler: daily backups at their hour (or late, once, when a day
    was missed), a weekly check."""
    now = now or time.time()
    t = time.localtime(now)
    started = []
    for repo in list_repos():
        if repo.get("window") and not in_window(repo["window"], now):
            if cancel(repo["id"]):  # a friend's box: restic stops at the window's end, goes on the next night
                logger.info("[Offsite] %s: its hours ended; it goes on in the next window", repo.get("name"))
            continue
        if repo.get("hour") is None or repo["id"] in _RUNNING or repo["id"] in _BUSY:
            continue
        # each through _start: the repository is marked busy for the whole run (the prune after
        # a backup too), so a restore started meanwhile is refused instead of failing half-way
        if _due_and_awake(repo, now):
            _update(repo["id"], last_attempt=now)
            if _scheduled(repo["id"], backup):
                started.append(repo["id"])
        elif _check_due(repo, now, t.tm_hour) and not _held(repo, "check", now):
            _scheduled(repo["id"], check)
        elif _drill_due(repo, now, t.tm_hour) and not _held(repo, "drill", now):
            _scheduled(repo["id"], drill)
    return started


def _scheduled(repo_id: str, fn: Callable[..., Any]) -> bool:
    try:
        _start(repo_id, fn, repo_id)
    except BusyError:
        return False  # started by hand meanwhile
    return True


def check_now(repo_id: str, read_percent: int = 5) -> dict[str, Any]:
    """The check started on the page: refused while a backup, restore or check of this repository
    runs, and the repository is marked busy while it runs."""
    with _LOCK:
        if repo_id in _BUSY or repo_id in _RUNNING:
            raise BusyError("A backup or restore of this repository is already running.")
        _BUSY.add(repo_id)
    try:
        return check(repo_id, read_percent)
    finally:
        _BUSY.discard(repo_id)


def _log_finished(name: str) -> None:
    """A finished off-site backup as an entry in the event log; nothing is sent (SET-13)."""
    try:
        from backend.services.notifications import alert_text, send_notification

        send_notification(
            f"Off-site backup finished: {name}",
            f"The off-site backup “{name}” finished.",
            level="info",
            event_type="backup",
            text=alert_text("offsite_ok", name=name),
            deliver=False,
        )
    except (ImportError, OSError, ValueError, RuntimeError, TypeError):
        logger.debug("offsite: the finished backup was not logged", exc_info=True)


def _safe(fn: Any, repo_or_id: Any, *args: Any, **kwargs: Any) -> None:
    repo_id = repo_or_id["id"] if isinstance(repo_or_id, dict) else repo_or_id
    try:
        fn(repo_or_id, *args, **kwargs)
    except Exception as e:
        logger.warning("[Offsite] %s of %s failed: %s", fn.__name__, repo_id, e)
        try:
            from backend.services.notifications import alert_text, send_notification

            send_notification(
                "Kiboto offsite backup failed",
                f"{repo_id}: {e}",
                level="warning",
                event_type="backup",
                dedup_key=f"offsite-{repo_id}",
                text=alert_text("offsite_failed", repo=repo_id, error=f"{e}"),
            )
        except Exception:
            logger.debug("offsite: notification failed", exc_info=True)


# ---- the settings copy that rides along with each backup (RES-7, box_restore) ----

SETTINGS_TAG = "kiboto-settings"
SETTINGS_DIR = os.path.join(DATA_DIR, "backups", "offsite-settings")  # "backups" is never exported
SETTINGS_FILE = "kiboto-settings.kibak"
KEEP_SETTINGS = 30


# File retention groups by paths and tags. Only the settings snapshot gets a unique tag.
FILES_TAG = "kiboto-files-"


def _files_id(tags: list[str]) -> str:
    matches = [tag[len(FILES_TAG) :] for tag in tags if tag.startswith(FILES_TAG)]
    return matches[0] if len(matches) == 1 and re.fullmatch("[0-9a-f]{64}", matches[0]) else ""


def backup_settings(
    repo: dict[str, Any], at: float | None = None, apps: dict[str, Any] | None = None, files_id: str = ""
) -> str | None:
    """After a backup run: stores Kiboto's settings, encrypted with the recovery key, as their own
    snapshot, and keeps the newest KEEP_SETTINGS of them. Returns the snapshot id, or None when it
    could not be made (the backup itself still counts). `at` dates the snapshot (a second before
    it), so a file backup started at that time stays the newest version. `apps` is the list of
    apps of the run (backup_apps.manifest), stored beside the settings for a whole-box restore."""
    from backend import machine_key
    from backend.services import backup_apps
    from backend.services.backup_engine import generate_backup_zip_stream

    try:
        key = recovery_key(repo["id"])
        folder = os.path.join(SETTINGS_DIR, repo["id"])
        os.makedirs(folder, mode=0o700, exist_ok=True)
        stream = generate_backup_zip_stream(passphrase=key)
        try:
            data = stream.read()
        finally:
            stream.close()
        path = os.path.join(folder, SETTINGS_FILE)
        tmp = path + ".part"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        listed = os.path.join(folder, backup_apps.MANIFEST)
        # The full restic snapshot ID survives reconnecting the kit on another machine.
        pair = ["--tag", FILES_TAG + files_id] if re.fullmatch("[0-9a-f]{64}", files_id) else []
        if apps is not None:
            backup_apps.write_manifest(folder, {**apps, "files_id": files_id})
        elif os.path.exists(listed):
            os.remove(listed)  # never the list of an earlier run
        required = machine_key.active()
        if not keep_data_key(folder) and required:
            if apps is not None:
                apps["recovery_key_missing"] = True
            return None
        out = run_restic(
            repo,
            ["backup", "--json", "--host", host_id(), "--tag", SETTINGS_TAG, *pair, *_dated(at), folder],
            timeout=1800,
        )
        snap = ""
        for line in out.splitlines():
            if '"summary"' in line:
                snap = _message(line).get("snapshot_id") or ""
        return snap or None
    except (OSError, ValueError, RuntimeError, ResticError) as e:  # never fail the backup over its settings copy
        logger.warning("[Offsite] %s: the settings copy was not stored: %s", repo.get("name"), e)
        return None


def keep_data_key(folder: str) -> bool:
    """Kiboto OS: this machine's data key, wrapped under its recovery key as the settings copy on the
    pools carries it (pool_copy.WRAPPED), beside the settings. Their AI databases are encrypted with
    it, so on a new machine the settings could not be brought back without it; the recovery key opens
    it there. Elsewhere, or when it can't be had, none (an earlier one is never left behind)."""
    from backend import machine_key
    from backend.services.pool_copy import WRAPPED

    path = os.path.join(folder, WRAPPED)
    try:
        if machine_key.active():
            wrapped = machine_key.wrapped_text()
            machine_key.check_pair(machine_key.key_text(), wrapped)  # never a box the recovery key can't open
            atomic_write_text(path, wrapped, mode=0o600)
            return True
    except (machine_key.MachineKeyError, OSError, RuntimeError, ValueError) as e:
        logger.warning("[Offsite] The data key does not go with the settings copy: %s", e)
    if os.path.exists(path):
        os.remove(path)
    return False


def _dated(at: float | None) -> list[str]:
    if at is None:
        return []
    return ["--time", time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(at - 1))]


def _forget_settings(repo: dict[str, Any], files_id: str) -> None:
    if repo.get("append_only") or _pruning_held():  # during an attack and a while after, nothing is pruned (REL-9)
        return
    lock = int(repo.get("lock_days") or 0)
    within = ["--keep-within", f"{lock}d"] if lock else []
    try:
        run_restic(
            repo,
            [
                "forget",
                "--tag",
                SETTINGS_TAG,
                "--keep-last",
                str(KEEP_SETTINGS),
                "--keep-tag",
                FILES_TAG + files_id,
                *within,
            ],
            timeout=900,
        )
    except ResticError as e:
        if "(403)" not in str(e):
            raise


def settings_copies(repo_id: str) -> list[dict[str, Any]]:
    """The settings copies in a backup, newest first."""
    repo = get_repo(repo_id)
    out = run_restic(repo, ["snapshots", "--json", "--tag", SETTINGS_TAG], timeout=600)
    try:
        snaps = json.loads(out or "[]")
    except ValueError:
        return []
    return [
        {
            "id": s.get("short_id") or s["id"][:8],
            "full_id": s["id"],
            "files_id": _files_id(s.get("tags") or []),
            "time": s.get("time"),
            "paths": s.get("paths", []),
        }
        for s in sorted(snaps, key=lambda s: s.get("time", ""), reverse=True)
    ]
