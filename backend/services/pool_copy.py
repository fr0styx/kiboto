"""A copy of Kiboto's settings on every pool, for the day the system disk fails.

On a machine set up for Kiboto the settings live on the system disk and the files on the pools.
When that disk dies the pools still hold everything but the settings: the people, the shared
folders, the apps, the schedules. So Kiboto keeps a copy of its settings on each of its pools, in
the folder .kiboto at the pool's root: encrypted with the machine's data key, beside that key
wrapped under the recovery key (machine_key.py). The pools and the recovery key are then enough
to bring a machine back.

A pool gets a new copy at most once a day, and never while its drives are asleep: a sleeping pool
keeps the copy it has. A copy that another install left on a pool is not written over. It is
moved aside, into .kiboto/earlier/<its id>/, where it stays until someone removes it."""

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import threading
import time
from typing import Any

from backend import machine_key, runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

FOLDER = ".kiboto"
ARCHIVE = "settings.kbak"
BEFORE = "settings.kbak.1"  # the copy before this one, in case today's caught a bad day
WRAPPED = "data-key.recovery"
ABOUT = "about.json"
EARLIER = "earlier"
EVERY = 24 * 3600
FORMAT = 1
FOUND = "/run/kiboto/found"  # copies found on the drives, kept in memory until the machine restarts
MAX_ARCHIVE = 256 * 1024 * 1024
ADOPT_FLAG = ".adopt-restored-pools"  # in the data folder: the next start takes the restored pools as its own
_KEY = re.compile(r"^[a-z0-9]{1,16}-[a-z0-9]{1,40}$")
_lock = threading.Lock()
_restored_at_start = [False]


def _state_file() -> str:
    return os.path.join(DATA_DIR, "pool_copy.json")


def _state() -> dict[str, Any]:
    data = read_json(_state_file(), {}) if os.path.exists(_state_file()) else {}
    return data if isinstance(data, dict) else {}


def install_id() -> str:
    """Which install a copy belongs to: made from the data folder's own mark, not the mark itself."""
    from backend.fsutil import data_id

    return hashlib.sha256(b"kiboto:pool-copy:install:" + data_id(DATA_DIR).encode()).hexdigest()[:16]


def passphrase(data_key: str) -> str:
    """What the copy is encrypted with: made from the data key, so the recovery key opens both."""
    return hashlib.sha256(b"kiboto:pool-copy:v1:" + data_key.encode()).hexdigest()


def pools() -> list[dict[str, Any]]:
    """The pools Kiboto made or took in, that are mounted now."""
    from backend.hardware.pal import pool_registry

    return [
        row
        for row in pool_registry.load()
        if not row.get("ejected") and row.get("mountpoint") and os.path.ismount(row["mountpoint"])
    ]


def _disk_of(device: str) -> str:
    """The whole disk a member is on: sdb for /dev/disk/by-id/...-part1."""
    name = os.path.basename(os.path.realpath(device))
    sysfs = os.path.realpath(os.path.join("/sys/class/block", name))
    return os.path.basename(os.path.dirname(sysfs)) if os.path.exists(os.path.join(sysfs, "partition")) else name


def asleep(row: dict[str, Any]) -> bool:
    """True when any drive of the pool is spun down. Asked without waking it."""
    from backend.hardware.disks import is_drive_asleep

    return any(is_drive_asleep(_disk_of(member)) for member in row.get("members") or [])


def _about(folder: str) -> dict[str, Any]:
    data = read_json(os.path.join(folder, ABOUT), {}) if os.path.exists(os.path.join(folder, ABOUT)) else {}
    return data if isinstance(data, dict) else {}


def _refuse_links(top: str, path: str) -> None:
    """`path` below the pool's root `top` is reached through no link: the copy sits at the pool's top,
    where anyone who may write there (Kiboto's own user, the people of a share of the whole pool)
    could leave one, and the copy would be written wherever it led."""
    rest = os.path.relpath(path, top)
    if rest.startswith("..") or os.path.realpath(path) != os.path.join(os.path.realpath(top), rest):
        raise ValueError(f"{path} is a link; the settings copy is not written through it")


def _set_aside(folder: str, theirs: dict[str, Any]) -> str:
    """A copy another install left here goes into earlier/<its id>/, in place of an older one of that id."""
    their_id = "".join(ch for ch in str(theirs.get("install") or "unknown") if ch.isalnum())[:16] or "unknown"
    aside = os.path.join(folder, EARLIER, their_id)
    _refuse_links(folder, aside)
    shutil.rmtree(aside, ignore_errors=True)
    os.makedirs(aside, mode=0o700)
    for name in (ARCHIVE, BEFORE, WRAPPED, ABOUT):
        if os.path.exists(os.path.join(folder, name)):
            os.replace(os.path.join(folder, name), os.path.join(aside, name))
    return aside


def _put(path: str, data: bytes) -> None:
    tmp = path + ".part"
    if os.path.lexists(tmp):
        os.unlink(tmp)  # a part left by a copy that stopped, or a link put there: never written through
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_one(row: dict[str, Any], archive: bytes, wrapped: bytes, about: dict[str, Any]) -> None:
    folder = os.path.join(row["mountpoint"], FOLDER)
    _refuse_links(row["mountpoint"], folder)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    _refuse_links(row["mountpoint"], folder)  # once more, now that it is there
    theirs = _about(folder)
    if theirs and theirs.get("install") != about["install"]:
        logger.info(
            "[PoolCopy] %s holds the settings of another install; kept in %s", row["name"], _set_aside(folder, theirs)
        )
    if os.path.exists(os.path.join(folder, ARCHIVE)):
        os.replace(os.path.join(folder, ARCHIVE), os.path.join(folder, BEFORE))
    _put(os.path.join(folder, ARCHIVE), archive)
    _put(os.path.join(folder, WRAPPED), wrapped)
    _put(os.path.join(folder, ABOUT), json.dumps({**about, "pool": row["name"]}, indent=1).encode())


def _archive(data_key: str) -> bytes:
    from backend.services.backup_engine import generate_backup_zip_stream

    stream = generate_backup_zip_stream(passphrase=passphrase(data_key))
    try:
        return stream.read()
    finally:
        stream.close()


def _named() -> str:
    from backend.services import host_basics
    from backend.services.identity import get_identity

    return get_identity().get("server_name") or host_basics.host_name()


def copy_if_due(now: float | None = None, force: bool = False) -> dict[str, str]:
    """Writes the copy to every pool that is due and awake. Says per pool: 'copied', 'waiting' (not
    due yet), 'asleep', or why it failed. `force` is the person asking for a copy now."""
    if not runtime.managed_host():
        return {}
    from backend.services.boot_environments import running_from_copy

    if running_from_copy():
        # the copy's settings are days old: written to every pool, they replaced today's (A8)
        return {}
    now = now or time.time()
    with _lock:
        state, out, made = _state(), {}, None
        for row in pools():
            name, last = row["name"], state.get(row["name"]) or {}
            if not force and last.get("at") and now - float(last["at"]) < EVERY:
                out[name] = "waiting"
                continue
            if asleep(row):
                out[name] = "asleep"
                continue
            try:
                if made is None:  # one archive for every pool of this round
                    data_key = machine_key.key_text()
                    wrapped_box = machine_key.wrapped_text()
                    machine_key.check_pair(data_key, wrapped_box)  # never a copy the recovery key can't open
                    wrapped = wrapped_box.encode("utf-8")
                    from backend import __version__

                    about = {
                        "format": FORMAT,
                        "install": install_id(),
                        "name": _named(),
                        "version": __version__,
                        "at": now,
                    }
                    made = (_archive(data_key), wrapped, about)
                write_one(row, *made)
                state[name] = {"at": now, "error": ""}
                out[name] = "copied"
            except (OSError, RuntimeError, ValueError) as e:
                logger.warning("[PoolCopy] The settings were not copied to %s: %s", name, e)
                state[name] = {"at": float(last.get("at") or 0), "error": str(e)}
                out[name] = str(e)
        if out and any(v != "waiting" for v in out.values()):
            atomic_write_json(_state_file(), {k: v for k, v in state.items() if k in out})
    if made is not None:
        refresh_key_boxes()
    return out


def refresh_key_boxes() -> list[str]:
    """Each encrypted pool's key box with the data key as wrapped now (A1): after a new recovery key
    the box still opens with the key the person has. Root's work: the host door."""
    from backend import door

    try:
        if door.available():
            return list(door.call("pools.keybox_refresh") or [])
        if os.geteuid() == 0:
            from backend.hardware.pal import pool_keybox, pool_registry

            return pool_keybox.refresh(pool_registry.load(), machine_key.run, asleep=asleep)
    except (OSError, RuntimeError, ValueError, door.DoorError) as e:
        logger.warning("[PoolCopy] The pools' key boxes were not renewed: %s", e)
    return []


def status() -> dict[str, Any]:
    """For the page: per pool when its copy was written, and whether the last try failed. No pool
    is touched to answer."""
    if not runtime.managed_host():
        return {"managed": False}
    state = _state()
    return {
        "managed": True,
        "locked": machine_key.status().get("locked", False),
        "found": found(),  # the settings of other installs that the last look turned up
        "pools": [
            {
                "name": row["name"],
                "at": float((state.get(row["name"]) or {}).get("at") or 0),
                "error": (state.get(row["name"]) or {}).get("error") or "",
            }
            for row in pools()
        ],
    }


# --- bringing the settings back from a copy --------------------------------------------------------
def _plain_text(text: Any, limit: int = 64) -> str:
    return "".join(ch for ch in str(text or "") if ch.isprintable())[:limit]


_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
MAX_SMALL = 1024 * 1024  # a note or the wrapped key: never more


def _sub(fd: int, name: str) -> int | None:
    """The folder `name` in the open folder `fd`, opened only when it is no link."""
    try:
        return os.open(name, _DIR, dir_fd=fd)
    except OSError:
        return None


def _plain(fd: int, name: str, limit: int) -> int | None:
    """The file `name` in the open folder `fd`, opened without following a link, when what was
    opened is a plain file of at most `limit` bytes. The web user may write in .kiboto and swap a
    file for a link at any moment; what is read is only ever what was opened here."""
    try:
        got = os.open(name, _FILE, dir_fd=fd)
    except OSError:
        return None
    st = os.fstat(got)
    if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
        os.close(got)
        return None
    return got


def _about_at(fd: int) -> dict[str, Any]:
    got = _plain(fd, ABOUT, MAX_SMALL)
    if got is None:
        return {}
    with open(got, "rb") as f:
        try:
            data = json.loads(f.read(MAX_SMALL))
        except ValueError:
            return {}
    return data if isinstance(data, dict) else {}


def _sets_in(top: int) -> list[tuple[int, dict[str, Any]]]:
    """The copies under a pool's root (open as `top`): its own and those set aside, each as its open
    folder and its note. The caller closes the folders."""
    base = _sub(top, FOLDER)
    if base is None:
        return []
    folders = [base]
    earlier = _sub(base, EARLIER)
    if earlier is not None:
        try:
            for name in sorted(os.listdir(earlier)):
                sub = _sub(earlier, name)
                if sub is not None:
                    folders.append(sub)
        finally:
            os.close(earlier)
    out = []
    for fd in folders:
        about = _about_at(fd)
        if about:
            out.append((fd, about))
        else:
            os.close(fd)
    return out


def _copy_set(folder: int, into: str) -> bool:
    """The archive and the wrapped key, read from the files opened in `folder`, written as new files
    into `into` (root's, 0600). False when either is missing, too big or not a plain file."""
    held = {name: _plain(folder, name, MAX_ARCHIVE if name == ARCHIVE else MAX_SMALL) for name in (ARCHIVE, WRAPPED)}
    try:
        if any(fd is None for fd in held.values()):
            return False
        shutil.rmtree(into, ignore_errors=True)
        os.makedirs(into, mode=0o700)
        for name, fd in held.items():
            out = os.open(os.path.join(into, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with open(int(fd or 0), "rb", closefd=False) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst)
        return True
    finally:
        for fd in held.values():
            if fd is not None:
                os.close(fd)


def _take(root: str, pool: str, mine: str) -> list[str]:
    """Copies every other install's settings copy found under `root` into FOUND; returns their keys.
    The way to each file is opened one folder at a time without following a link."""
    from backend import owned

    try:
        top = owned._open_folder(root)
    except OSError:
        return []  # a link on the way to the pool, or nothing there
    keys = []
    try:
        for folder, about in _sets_in(top):
            try:
                theirs = "".join(ch for ch in str(about.get("install") or "") if ch.isalnum()).lower()[:16]
                if not theirs or theirs == mine:
                    continue
                key = f"{theirs}-{''.join(ch for ch in pool.lower() if ch.isalnum())[:40] or 'pool'}"
                if not _copy_set(folder, os.path.join(FOUND, key)):
                    continue
            finally:
                os.close(folder)
            note = {
                "key": key,
                "install": theirs,
                "name": _plain_text(about.get("name")) or "Kiboto",
                "version": _plain_text(about.get("version"), 24),
                "at": float(about.get("at") or 0),
                "pool": _plain_text(pool),
            }
            atomic_write_json(os.path.join(FOUND, key, ABOUT), note)
            keys.append(key)
    finally:
        os.close(top)
    return keys


def found() -> list[dict[str, Any]]:
    """The copies the last look turned up, newest first. No drive is touched."""
    out = []
    try:
        names = sorted(os.listdir(FOUND))
    except OSError:
        return []
    for name in names:
        note = _about(os.path.join(FOUND, name))
        if note.get("key") == name and _KEY.match(name):
            out.append(note)
    return sorted(out, key=lambda n: -float(n.get("at") or 0))


def _fresh_found() -> None:
    """FOUND made new, empty and this process's own. After a look the web user owns it; whatever is
    there now (that folder, a link, files still being written into it) is moved aside and never
    walked, and the folder is made without exist_ok: one put back in between fails the look."""
    if os.path.lexists(FOUND):
        aside = f"{FOUND}.old-{os.getpid()}-{time.time_ns()}"
        os.rename(FOUND, aside)
        if os.path.islink(aside) or not os.path.isdir(aside):
            os.remove(aside)
        else:
            shutil.rmtree(aside, ignore_errors=True)  # rmtree never follows a link inside
    os.makedirs(os.path.dirname(FOUND), mode=0o755, exist_ok=True)
    os.mkdir(FOUND, 0o700)
    if os.lstat(FOUND).st_uid != os.geteuid():
        raise OSError(f"{FOUND} is not this process's own")


def look(run: Any = None, recovery_key: str = "", live_only: bool = False) -> list[dict[str, Any]]:
    """Looks on every pool, in use or not, for the settings of another install. This reads the
    drives, so it wakes them: only ever at a person's request. Pools this system does not use are
    opened read-only and closed again (hardware/pal/pool_probe.py). `live_only` (the host door): of
    the pools in use, only those the kernel has mounted inside the storage root, never a folder the
    web process's pool list names."""
    if not runtime.managed_host():
        return []
    if run is None and os.geteuid() != 0:  # opening pools is root's: the host door (ADR 0006)
        from backend import door

        if door.available():
            if recovery_key:
                return list(door.call("pools.look_with_key", recovery_key=str(recovery_key), timeout=1800))
            return list(door.call("pools.look", timeout=1800))
    from backend.hardware.pal import pool_probe

    if run is None:
        from backend.hardware.pal_storage import get_storage_platform

        run = get_storage_platform()._run_cmd  # type: ignore[attr-defined]
    with _lock:
        _fresh_found()
        mine = install_id()
        live = _live_tops() if live_only else None
        for row in pools():
            if live is None or os.path.realpath(row["mountpoint"]) in live:
                _take(row["mountpoint"], row["name"], mine)
        # with the recovery key, encrypted pools are opened by their key boxes too (A1)
        opened = pool_probe.open_locked_drives(run, recovery_key) if recovery_key else []
        try:
            for candidate in pool_probe.candidates(run):
                try:
                    reader = lambda root, c=candidate: _take(root, c["name"], mine)  # noqa: E731
                    if recovery_key:
                        pool_probe.look_into(candidate, run, reader, recovery_key)
                    else:
                        pool_probe.look_into(candidate, run, reader)
                except OSError as e:
                    logger.warning("[PoolCopy] %s could not be looked into: %s", candidate["name"], e)
        finally:
            pool_probe.close_drives(opened, run)
    return found()


def _live_tops() -> set[str]:
    from backend import door_places

    return set(door_places.live_pools())


def look_in_door(user: str, recovery_key: str = "") -> list[dict[str, Any]]:
    """The door's side (pools.look): the look, then what it found handed to the web user, who
    reads it to offer and bring back the settings."""
    import pwd

    got = look(recovery_key=recovery_key, live_only=True)
    try:
        who = pwd.getpwnam(user)
    except KeyError:
        return got  # no such user yet: the web process is root
    # deepest first, never through a link, the top folder last: what the web user already owns
    # sits only inside folders still root's, so nothing in them can be swapped for a link to /etc
    for _folder, dirs, files, dir_fd in os.fwalk(FOUND, topdown=False, follow_symlinks=False):
        for name in files + dirs:  # by the open folder, never by a path that could be swapped
            os.chown(name, who.pw_uid, who.pw_gid, dir_fd=dir_fd, follow_symlinks=False)
    if os.path.isdir(FOUND) and not os.path.islink(FOUND):
        os.lchown(FOUND, who.pw_uid, who.pw_gid)
    return got


STARTED = ".started"  # beside the mark: the start that ran with it


def mark_adopted(install: str = "") -> None:
    """After settings that bring another install's data key were staged (a copy on the pools, an
    off-site settings copy): the next start drops the search index encrypted with the key replaced,
    builds it again, and takes the restored pools as its own (ADOPT_FLAG)."""
    with contextlib.suppress(FileNotFoundError):
        os.remove(os.path.join(DATA_DIR, ADOPT_FLAG + STARTED))  # an earlier restore's: this one runs too
    with open(os.path.join(DATA_DIR, ADOPT_FLAG), "w", encoding="utf-8") as f:
        f.write(install)


def drop_index_after_restore(data_dir: str = "") -> bool:
    """At the start after settings were brought back from a pool copy: the AI search index of the
    install they replaced is encrypted under a key this machine no longer has. It is dropped, and
    Kiboto builds it again. Its files were not in the copy; the running Kiboto may have written to
    it until the restart, so this happens at the start, not at the restore."""
    data_dir = data_dir or DATA_DIR
    flag = os.path.join(data_dir, ADOPT_FLAG)
    if not os.path.exists(flag):
        return False
    # once: the mark stays while a pool is still away (a dead drive, one that asks for its key), and
    # every start then dropped the index (hours of reading) and put removed apps back (B3-7)
    started = flag + STARTED
    if os.path.exists(started):
        return False
    with open(started, "w", encoding="utf-8") as f:
        f.write(f"{time.time()}\n")
    for end in ("", "-wal", "-shm"):
        path = os.path.join(data_dir, "rag_index.db" + end)
        if os.path.exists(path):
            os.remove(path)
    logger.info("[PoolCopy] The search index of the install before is dropped; it is built again")
    _restored_at_start[0] = True
    return True


def restored_at_this_start() -> bool:
    """Whether settings came back from a pool copy at this start (the apps are then started again)."""
    return _restored_at_start[0]


def _stage(folder: str, data_key: str) -> tuple[dict[str, Any], str]:
    """Today's settings saved, then the copy staged under its own data key: (result, saved copy)."""
    from backend import db_crypto
    from backend.services.backup_engine import restore_backup_archive
    from backend.services.data_snapshot import take_snapshot

    try:  # today's settings first, under this machine's own key
        saved = take_snapshot(DATA_DIR, label="pre-restore", extra={"kind": "restore"})
    except (OSError, RuntimeError, ValueError) as e:
        raise ValueError(f"Could not save the current data before restoring: {e}") from e
    # the copy's AI databases are encrypted with its own data key, which becomes this machine's
    with open(os.path.join(folder, ARCHIVE), "rb") as f, db_crypto.key_for_this_thread(data_key):
        return restore_backup_archive(f, passphrase=passphrase(data_key), snapshot=False, staged=True), saved


def restore(key: str, typed_recovery_key: str, user_id: str = "", password: str = "") -> dict[str, Any]:
    """Brings back the settings of a found copy: opened with the recovery key of the install that
    wrote it, staged, and applied at the next start. That install's data key and recovery key
    become this machine's (Kiboto OS: the host door takes them only with the administrator's
    password, `user_id` and `password`; a wrong one is a PermissionError and nothing is staged).
    Raises ValueError with a sentence for the person."""
    from backend import config, first_run
    from backend.services.backup_engine import discard_staged_restore

    folder = os.path.join(FOUND, key) if _KEY.match(key or "") else ""
    note = _about(folder) if folder else {}
    if not note:
        raise ValueError("That copy is no longer at hand. Look for it again.")
    recovery = machine_key.tidy(typed_recovery_key)
    box = read_json(os.path.join(folder, WRAPPED), None)
    if not recovery or not isinstance(box, dict):
        raise ValueError(machine_key.NOT_THE_KEY)
    try:
        data_key = machine_key.unwrap(box, recovery)
    except machine_key.MachineKeyError as e:
        raise ValueError(str(e)) from None
    from backend.services import restore_permit

    try:  # the root service checks the password before anything is saved or staged
        restore_permit.ask(user_id, password)
    except RuntimeError as e:  # the root service is down
        raise ValueError(str(e)) from None
    staged = False
    try:
        result, saved = _stage(folder, data_key)
        try:
            machine_key.adopt(data_key, box, user_id=user_id, password=password)
        except PermissionError:
            discard_staged_restore(DATA_DIR)  # the door refused the password: nothing comes back
            raise
        staged = True
    finally:
        if not staged:  # nothing waits: the root service's permit goes too
            restore_permit.drop()
    result["snapshot"] = saved
    first_run.clear()  # the settings coming back have their own people and passwords
    if os.path.exists(config.initial_password_file()):
        os.remove(config.initial_password_file())
    config.clear_default_password_cache()
    mark_adopted(note.get("install", ""))
    logger.warning(
        "[PoolCopy] The settings of %s (from pool %s) are staged; they apply at the next start",
        note["name"],
        note["pool"],
    )
    out = {"restored": result.get("restored"), "name": note["name"], "pool": note["pool"]}
    if runtime.managed_host():  # Samba's accounts are root's, outside the copy (services/smb_after_move)
        from backend.services.smb_after_move import SIGN_IN_SAID

        out["shares_note"] = SIGN_IN_SAID
    return out
