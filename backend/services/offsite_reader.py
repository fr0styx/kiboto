"""Off-site backups on Kiboto OS read every file of the folders they back up (ADR 0006).

Kiboto's web process runs as its own user there, and each person's private folder belongs to that
person's own system account (owner only). restic, started by the web process, could not read those
folders, so every backup left them out ("N files could not be read").

Here the root service runs `restic backup` for one backup as Kiboto's user with one extra right,
CAP_DAC_READ_SEARCH (read any file), in a service of its own. The root service builds the command
itself from the backup's record: only folders inside the storage folder, and the host name and tag
Kiboto's file backups carry; nothing the web process sends becomes an argument. The key is read by
the root service without following links and handed over in a root-only environment file. restic
writes the backup as Kiboto's user, so it stays the web process's to read, and its output goes to
files in Kiboto's user's run folder that the root service opens without following a link and
hands to the unit (systemd-run --pipe)."""

from __future__ import annotations

import os
import re
import shutil
import stat
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

from backend.config import DATA_DIR, POOL_PATH, logger

RUN_DIR = os.path.join(DATA_DIR, "offsite_run")  # the web user's: restic's output, its exit code
ENV_DIR = "/run/kiboto-offsite"  # root's: one environment file per running backup
LIMIT_SECS = 6 * 3600
CAPS = "CAP_DAC_READ_SEARCH"
# a restore keeps each file's owner and mode: root, with only the rights over files, and a machine that
# is read-only but for the restore folder (a link planted in it cannot lead a write anywhere else)
RESTORE_CAPS = "CAP_CHOWN CAP_DAC_OVERRIDE CAP_DAC_READ_SEARCH CAP_FOWNER CAP_FSETID"
ENV_KEYS = ("RESTIC_REPOSITORY", "RCLONE_CONFIG", "RESTIC_CACHE_DIR", "RESTIC_PROGRESS_FPS")
SECRET_KEYS = ("RESTIC_REST_USERNAME", "RESTIC_REST_PASSWORD")
_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")  # offsite_backup's names for a backup
PROXY_KEYS = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")  # a friend's box reached through its tunnel (F4)
_PROXY = re.compile(r"^http://(\d{1,3}\.){3}\d{1,3}:\d{1,5}$")
MAX_KIB = 10**7


def proxy_env(repo: dict[str, Any]) -> dict[str, str]:
    """A friend's box on another network (Friends' Kiboto F4): restic reaches it only through the
    tunnel's own address on this machine, kept in the backup's record; {} for every other backup."""
    proxy = str(repo.get("http_proxy") or "")
    if not proxy:
        return {}
    if not _PROXY.match(proxy):
        raise ValueError("Not here: that backup's way out is not a tunnel on this machine.")
    return {"HTTP_PROXY": proxy, "HTTPS_PROXY": proxy, "NO_PROXY": ""}


def limit_args(repo: dict[str, Any]) -> list[str]:
    """restic's speed limits (KiB/s) a backup has (a friend's box, F4): whole numbers only."""
    found = repo.get("limits")
    limits: dict[str, Any] = found if isinstance(found, dict) else {}
    out: list[str] = []
    for key, flag in (("up_kib", "--limit-upload"), ("down_kib", "--limit-download")):
        try:
            value = int(limits.get(key) or 0)
        except (TypeError, ValueError):
            value = 0
        if 0 < value <= MAX_KIB:
            out += [flag, str(value)]
    return out


class NotHere(RuntimeError):
    """This backup is run by the web process as before (a folder outside the storage folder, an
    rclone location, no root service)."""


def unit(repo_id: str, what: str = "read") -> str:
    return f"kiboto-offsite-{what}-{repo_id}"


def out_base(repo_id: str) -> str:
    return os.path.join(RUN_DIR, repo_id)


# --- the root service's side -----------------------------------------------------------------------
def _inside_storage(paths: Any) -> list[str]:
    root = os.path.realpath(POOL_PATH).rstrip(os.sep) + os.sep
    if not isinstance(paths, list) or not paths or len(paths) > 50:
        raise ValueError("Not reading: no folders, or too many.")
    out = []
    for p in paths:
        real = os.path.realpath(p) if isinstance(p, str) and p.startswith("/") and "\0" not in p else ""
        if not real or not (real + os.sep).startswith(root) or not os.path.exists(real):
            raise ValueError("Not reading: a folder of this backup is not in the storage folder.")
        out.append(real)
    return out


def _excludes(excludes: Any, paths: list[str]) -> list[str]:
    """Validated extra --exclude folders inside the storage folder and below this backup's roots."""
    if excludes is None:
        return []
    if not isinstance(excludes, (list, tuple)) or len(excludes) > 200:
        raise ValueError("Not reading: too many excluded folders.")
    root = os.path.realpath(POOL_PATH).rstrip(os.sep) + os.sep
    bases = [b.rstrip(os.sep) + os.sep for b in paths]
    out: list[str] = []
    for p in excludes:
        if not isinstance(p, str) or not p.startswith("/") or any(c in p for c in "\0\n\r") or ".." in p.split(os.sep):
            raise ValueError("Not reading: an excluded folder is not in the storage folder.")
        real = os.path.realpath(p)
        if not real.startswith(root) or not any(real.startswith(b) for b in bases):
            raise ValueError("Not reading: an excluded folder is not inside this backup's folders.")
        if any(c in real[len(root) :] for c in "*?[\\"):
            raise ValueError("Not reading: an excluded folder may not be a pattern.")
        if real not in out:
            out.append(real)
    return out


def _read_no_link(path: str, owner: int) -> str:
    """A small file of Kiboto's user, read without following a link to someone else's file."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != owner or st.st_size > 4096:
            raise ValueError("Not reading: the backup's key is not Kiboto's own file.")
        return os.read(fd, 4096).decode().strip()
    finally:
        os.close(fd)


_SCHEMES = ("rest:", "s3:", "b2:", "azure:", "gs:", "swift:", "sftp:")
_SNAPSHOT = re.compile(r"^(latest|[0-9a-f]{4,64})$")  # an id or a unique start of one


def location_args(location: str) -> list[str]:
    """restic's extra arguments for a backup location the root service may use, or ValueError. Only
    the kinds Kiboto sets up: rclone locations stay with Kiboto itself, and an sftp one reads no ssh
    settings file (the web user's ~/.ssh/config could name a ProxyCommand, run with the read-any-file
    right) and names no host that ssh would take for an option."""
    loc = str(location or "")
    if any(c in loc for c in "\n\r\0") or loc.startswith("-"):
        raise ValueError("Not here: that backup location is not one Kiboto sets up.")
    if loc.startswith("/"):
        return []
    if not loc.startswith(_SCHEMES):
        raise ValueError("Not here: that backup location is not one Kiboto sets up.")
    if loc.startswith("sftp:"):
        host = loc[len("sftp:") :].lstrip("/").split("@")[-1]
        if not host or host.startswith("-") or any(c.isspace() for c in loc):
            raise ValueError("Not here: that sftp location names no proper host.")
        return ["-o", "sftp.args=-F /dev/null"]
    return []


def systemd_quote(path: str) -> str:
    """A path as one word of a systemd path list (ReadWritePaths=, BindReadOnlyPaths=): quoted, so a
    space in it does not split it in two."""
    from backend.services import user_scripts_door

    return user_scripts_door.systemd_quote(path)


def _env_text(values: dict[str, str]) -> str:
    lines = []
    for k, v in values.items():
        if "\n" in v or "\r" in v or "\0" in v:
            raise ValueError("Not reading: a setting of this backup has a line break.")
        lines.append(f"{k}={v}")
    return "\n".join(lines) + "\n"


def read_with(
    repo_id: str,
    repo: dict[str, Any],
    restic_env: dict[str, str],
    key_file: str,
    marks: tuple[str, str],
    run: Callable[..., tuple[int, str]] | None = None,
    excludes: Sequence[str] = (),
) -> dict[str, Any]:
    """The root service's operation (offsite_backup.read_here hands it the backup's record, restic's
    settings, the key's file and the host name and tag): runs restic backup with the right to read
    every file of its folders, and waits for it. Answers {"done": True}; restic's own exit code is
    in out_base(repo_id) + ".code"."""
    from backend.services.web_user import USER

    run = run or _piped
    import pwd

    if not _ID.match(repo_id or ""):
        raise ValueError("Not reading: that is not a backup's name.")
    location = str(repo["location"])
    if location.startswith("rclone:"):
        raise ValueError("Not reading here: rclone locations are backed up by Kiboto itself.")
    extra = [*location_args(location), *limit_args(repo)]
    paths = _inside_storage(repo.get("paths"))
    skip = [a for p in [".RecycleBin", *_excludes(excludes, paths)] for a in ("--exclude", p)]
    who = pwd.getpwnam(USER)
    restic = shutil.which("restic") or "/usr/bin/restic"
    env = {k: v for k, v in restic_env.items() if k in ENV_KEYS or k in SECRET_KEYS}
    env.update(proxy_env(repo))
    env["RESTIC_PASSWORD"] = _read_no_link(key_file, who.pw_uid)
    env["HOME"] = DATA_DIR
    os.makedirs(ENV_DIR, mode=0o700, exist_ok=True)
    env_file = os.path.join(ENV_DIR, f"{repo_id}.env")
    fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(_env_text(env))
    args = [*extra, "backup", "--json", "--host", marks[0], "--tag", marks[1], *skip, "--", *paths]
    cmd = ["systemd-run", "--wait", "--pipe", "--quiet", "--collect", "--unit", unit(repo_id)]
    cmd += ["--description", "Kiboto: off-site backup, reading every file of its folders"]
    cmd += ["-p", f"User={USER}", "-p", f"Group={who.pw_gid}", "-p", f"AmbientCapabilities={CAPS}"]
    cmd += ["-p", f"CapabilityBoundingSet={CAPS}", "-p", "NoNewPrivileges=yes", "-p", f"RuntimeMaxSec={LIMIT_SECS}"]
    cmd += _hardening()
    cmd += ["-p", f"EnvironmentFile={env_file}", "--working-directory", "/", restic, *args]
    _run_into_files(repo_id, cmd, env_file, (who.pw_uid, who.pw_gid), run, "reading backup")
    return {"done": True}


def _run_into_files(
    repo_id: str, cmd: list[str], env_file: str, owner: tuple[int, int], run: Callable[..., Any], what: str
) -> None:
    """Runs the unit with restic's output and errors on files the root service opened itself in
    Kiboto's user's run folder (_outputs), passed to it (systemd-run --pipe), and writes restic's exit
    code beside them. Never a root shell's redirect into a folder the web process may write in: a link
    put there in place of a file would have had root write restic's output into a disk or any file."""
    try:  # all three before restic runs: never a run whose exit code then has nowhere to go
        out, err, code_fd = _outputs(repo_id, owner)
    except (OSError, ValueError):
        os.remove(env_file)
        raise
    try:
        code, said = run(cmd, timeout=LIMIT_SECS + 120, stdout=out, stderr=err)
    finally:
        os.close(out)
        os.close(err)
        os.remove(env_file)
    _write_code(code_fd, code)
    if code != 0:  # restic's own words are in .err; this says only that it ended badly
        logger.warning("[Offsite] the %s of %s ended with code %s %s", what, repo_id, code, said[:200])


def _piped(cmd: list[str], timeout: float, stdout: int, stderr: int) -> tuple[int, str]:
    """systemd-run --pipe with the unit's output on the files given: (the unit's exit code, "")."""
    import subprocess

    try:
        done = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, timeout=timeout, check=False)  # noqa: S603
        return done.returncode, ""
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)


def _run_dir(owner: tuple[int, int]) -> int:
    """Kiboto's user's run folder (RUN_DIR), opened without following a link and only when it is
    that user's; made for it when it is not there."""
    try:
        fd = os.open(RUN_DIR, _DIR_FLAGS)
    except FileNotFoundError:
        os.mkdir(RUN_DIR, 0o700)
        fd = os.open(RUN_DIR, _DIR_FLAGS)
        os.fchown(fd, *owner)
    except OSError as e:
        raise ValueError("Not running: restic's output folder is not Kiboto's own.") from e
    if os.fstat(fd).st_uid != owner[0]:
        os.close(fd)
        raise ValueError("Not running: restic's output folder is not Kiboto's own.")
    return fd


def _out_file(dir_fd: int, name: str, owner: tuple[int, int]) -> int:
    """`name` in the run folder opened for writing: made new (and given to Kiboto's user), or the one
    Kiboto's user made there, emptied; never a link, a pipe, a device or a file with a second name."""
    try:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600, dir_fd=dir_fd)
    except FileExistsError:
        fd = -1
    if fd >= 0:
        try:
            os.fchown(fd, *owner)
        except OSError:
            os.close(fd)
            raise
        return fd
    flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(name, flags, dir_fd=dir_fd)
    except OSError as e:
        raise ValueError("Not running: restic's output file is not Kiboto's own.") from e
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != owner[0] or st.st_nlink != 1:
        os.close(fd)
        raise ValueError("Not running: restic's output file is not Kiboto's own.")
    os.ftruncate(fd, 0)
    return fd


def _outputs(repo_id: str, owner: tuple[int, int]) -> tuple[int, int, int]:
    """restic's output, its errors and its exit code: each file opened (and checked) before the run."""
    dfd = _run_dir(owner)
    opened: list[int] = []
    try:
        for suffix in ("out", "err", "code"):
            opened.append(_out_file(dfd, f"{repo_id}.{suffix}", owner))
    except (OSError, ValueError):
        for fd in opened:
            os.close(fd)
        raise
    finally:
        os.close(dfd)
    return opened[0], opened[1], opened[2]


def _write_code(fd: int, code: int) -> None:
    """restic's exit code into the .code file _outputs opened (and emptied) before the run."""
    with os.fdopen(fd, "w") as f:
        f.write(f"{code}\n")


# What restic never needs to see, hidden from both units: it reads with the right to read any file,
# and a folder of the backup swapped for a link while it runs (the web process may rename what is in
# a share) would have let it read these into a backup the web process can open. "-": a path that is
# not on this machine is skipped.
HIDDEN = (
    "/etc/kiboto",  # the data key, the pools' keys, root's password checks and second steps
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/ssh",  # the machine's own SSH keys
    "-/root",
    "-/etc/credstore",
    "-/etc/credstore.encrypted",
    "-/var/lib/systemd/credential.secret",
    "-/var/lib/kiboto-door",  # the host door's own records and work
    "-/var/lib/kiboto-samba",  # the file server's accounts and passwords
    "-/var/lib/docker",  # the apps' containers and their secrets
    "-/run/kiboto-door",
    "-/run/kiboto-offsite",  # other backups' settings files, with their keys
    "-/run/credentials",
)


def _hardening() -> list[str]:
    """What both units get on top of their rights: no set-user-ID or set-group-ID file can be made
    (a restore runs as root with the right to change owners, so a backup holding a set-user-ID root
    program would otherwise give one back), no kernel, cgroup, namespace or clock changes, no other
    process's details, and the machine's secrets (HIDDEN) out of sight."""
    props = (
        "RestrictSUIDSGID=yes",
        "ProtectKernelModules=yes",
        "ProtectKernelTunables=yes",
        "ProtectControlGroups=yes",
        "ProtectClock=yes",
        "RestrictNamespaces=yes",
        "LockPersonality=yes",
        "ProtectProc=invisible",
        "PrivateDevices=yes",  # no disk or other device, whatever restic is pointed at
        "InaccessiblePaths=" + " ".join(HIDDEN),
    )
    return [arg for p in props for arg in ("-p", p)]


def stop_here(repo_id: str, run: Callable[..., tuple[int, str]] | None = None) -> bool:
    if run is None:
        from backend.services.host_basics import run
    if not _ID.match(repo_id or ""):
        raise ValueError("Not stopping: that is not a backup's name.")
    return run(["systemctl", "stop", unit(repo_id), unit(repo_id, "restore")], timeout=60)[0] == 0


def restore_with(
    repo_id: str,
    repo: dict[str, Any],
    restic_env: dict[str, str],
    key_file: str,
    restore: tuple[str, str, str],
    in_storage: Callable[[str], bool],
    run: Callable[..., tuple[int, str]] | None = None,
) -> dict[str, Any]:
    """The root service's operation (offsite_backup.restore_here hands it the checked restore: the
    version, the path in it and the folder to restore into): restic restore as root with only the
    rights over files, keeping owners and modes, on a machine read-only but for that folder. The
    folder is held open from the check on and given to the unit as a mount of that very folder
    (_bound); what restic wrote keeps no set-user-ID or set-group-ID bit (restore_bits)."""
    from backend.services import restore_bits
    from backend.services.web_user import USER

    run = run or _piped
    import pwd

    snapshot, inside, target = restore
    if not _ID.match(repo_id or "") or str(repo["location"]).startswith("rclone:"):
        raise ValueError("Not restoring here: Kiboto restores this backup itself.")
    extra = [*location_args(str(repo["location"])), *limit_args(repo)]
    if not _SNAPSHOT.match(snapshot or "") or not isinstance(inside, str) or "\0" in inside or "\n" in inside:
        raise ValueError("Not restoring: that is not a version and a path in it.")
    held = _held_target(target, in_storage)
    try:
        who = pwd.getpwnam(USER)
        restic = shutil.which("restic") or "/usr/bin/restic"
        env = {k: v for k, v in restic_env.items() if k in ENV_KEYS or k in SECRET_KEYS}
        env.pop("RESTIC_CACHE_DIR", None)
        env.update(proxy_env(repo))
        env["RESTIC_PASSWORD"] = _read_no_link(key_file, who.pw_uid)
        env["HOME"] = "/tmp"
        place = _bound(repo_id, held)
        try:
            os.makedirs(ENV_DIR, mode=0o700, exist_ok=True)
            env_file = os.path.join(ENV_DIR, f"{repo_id}.restore.env")
            fd = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(_env_text(env))
            args = [*extra, "--no-lock", "--no-cache", "restore", "--json", f"--target={place}"]
            args += [f"--include={inside}", snapshot]
            cmd = ["systemd-run", "--wait", "--pipe", "--quiet", "--collect", "--unit", unit(repo_id, "restore")]
            cmd += ["--description", "Kiboto: restore from an off-site backup, keeping owners"]
            cmd += ["-p", f"CapabilityBoundingSet={RESTORE_CAPS}", "-p", "NoNewPrivileges=yes"]
            # writable: only the mount of the folder held (quoted: systemd splits a value at spaces).
            # Its output goes to files the root service opened (_run_into_files), so the run folder
            # need not be writable.
            cmd += ["-p", "ProtectSystem=strict", "-p", f"ReadWritePaths={systemd_quote(place)}"]
            cmd += ["-p", "PrivateTmp=yes", "-p", f"RuntimeMaxSec={LIMIT_SECS}"]
            cmd += _hardening()
            cmd += ["-p", f"EnvironmentFile={env_file}", "--working-directory", "/", restic, *args]
            _run_into_files(repo_id, cmd, env_file, (who.pw_uid, who.pw_gid), run, "restore")
        finally:
            try:
                _clear_bits(restore_bits.clear_restored, held, inside)
            finally:
                _unbind(place)
    finally:
        os.close(held)
    return {"done": True}


RESTORE_BINDS = "/run/kiboto-offsite-restore"  # root's alone: the folder a running restore writes into


def _held_target(target: str, in_storage: Callable[[str], bool]) -> int:
    """The folder to restore into, opened from / one folder at a time without following a link (any
    made that is missing), and checked by what is held: a folder on the storage at the very
    path that was asked. A link or a rename on the way, before or after the check, never makes the
    restore write anywhere else: from here on only the open folder is used."""
    from backend.services import dir_fds

    norm = os.path.normpath(target) if target.startswith("/") and "\0" not in target else ""
    if not norm or ".." in target.split("/") or os.path.realpath(norm) != norm or not in_storage(norm):
        raise ValueError("Not restoring: restore into a folder on the storage.")
    try:  # what is missing is made, one folder at a time, as the restore made it before
        fd = dir_fds.open_dir_nofollow("/", norm, create=True)
    except OSError:
        raise ValueError("Not restoring: restore into a folder on the storage.") from None
    now = _where(fd, norm)
    if now != norm or not in_storage(now):
        os.close(fd)
        raise ValueError("Not restoring: restore into a folder on the storage.")
    return fd


def _where(fd: int, asked: str) -> str:
    """Where the folder held by `fd` is now, as the kernel says (Linux); `asked` elsewhere (tests)."""
    proc = f"/proc/self/fd/{fd}"
    return os.readlink(proc) if os.path.islink(proc) else asked


def _bound(repo_id: str, held: int) -> str:
    """RESTORE_BINDS/<backup>: a mount of the folder held, which restic writes into and systemd makes
    writable. It is that folder whatever is renamed or linked in the storage since (fd_mounts)."""
    from backend import fd_mounts

    os.makedirs(RESTORE_BINDS, mode=0o700, exist_ok=True)
    st = os.lstat(RESTORE_BINDS)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid():
        raise ValueError(f"Not restoring: {RESTORE_BINDS} is not root's own folder.")
    os.chmod(RESTORE_BINDS, 0o700)
    place = os.path.join(RESTORE_BINDS, repo_id)
    _unbind(place)  # left by a restore that was cut off
    os.mkdir(place, 0o700)
    try:
        fd_mounts.bind_fd(held, place)
    except OSError as e:
        os.rmdir(place)
        raise ValueError(f"Not restoring: the folder could not be prepared ({e.strerror}).") from None
    return place


def _unbind(place: str) -> None:
    from backend import fd_mounts

    if not os.path.lexists(place):
        return
    fd_mounts.detach(place)
    os.rmdir(place)


def _clear_bits(clear: Callable[[int, str | None], int], held: int, inside: str) -> None:
    """restore_bits on what the restore wrote; RuntimeError when it could not look at all of it (the
    restore is then told as failed, never as done)."""
    try:
        cleared = clear(held, inside)
    except OSError as e:
        raise RuntimeError(f"The restored files could not all be checked: {e.strerror or e}") from None
    if cleared:
        logger.warning("[Offsite] restore: set-user-ID/set-group-ID bits cleared on %d restored entries", cleared)


# --- the web process's side ------------------------------------------------------------------------
class _Running:
    """What offsite_backup keeps for a running restic, so Stop works the same: terminate()."""

    def __init__(self, repo_id: str):
        self.repo_id = repo_id

    def terminate(self) -> None:
        from backend import door

        try:
            door.call("offsite.stop_read", repo_id=self.repo_id, timeout=90)
        except (door.DoorError, OSError):
            logger.warning("[Offsite] the backup of %s could not be stopped", self.repo_id, exc_info=True)


def _follow(path: str, on_line: Callable[[str], Any], done: threading.Event) -> list[str]:
    """Hands each line restic writes to on_line, until `done` and nothing more is written. Once
    `done`, it looks one more time: lines written between its last look and the end were lost
    before, with restic's summary among them (found by CI, now and then)."""
    kept: list[str] = []
    last_look = False
    with open(path, encoding="utf-8", errors="replace") as f:
        part = ""
        while True:
            chunk = f.readline()
            if chunk:
                part += chunk
                if part.endswith("\n"):
                    if '"message_type":"status"' not in part:
                        kept.append(part)
                    try:
                        on_line(part)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        logger.debug("offsite: progress line not understood", exc_info=True)
                    part = ""
                continue
            if last_look:
                return kept
            if done.is_set():
                last_look = True
                continue
            time.sleep(0.5)


def _text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def run(
    repo: dict[str, Any], on_line: Callable[[str], Any], running: dict[str, Any], op: str = "offsite.read", **args: Any
) -> tuple[int, str, str]:
    """Runs this backup's restic through the root service (`op`: the backup's reading run, or
    "offsite.restore" with its version, path and folder) and follows its output. Raises NotHere when
    the web process should run it itself."""
    from backend import door, runtime

    if not runtime.without_root() or not door.available():
        raise NotHere("no root service here")
    base = out_base(repo["id"])
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    for end in (".out", ".err", ".code"):
        if os.path.lexists(base + end):
            os.remove(base + end)
    open(base + ".out", "w", encoding="utf-8").close()  # noqa: SIM115 - restic's shell writes into it
    done = threading.Event()
    kept: list[str] = []
    follower = threading.Thread(target=lambda: kept.extend(_follow(base + ".out", on_line, done)), daemon=True)
    follower.start()
    running[repo["id"]] = _Running(repo["id"])
    try:
        door.call(op, repo_id=repo["id"], timeout=LIMIT_SECS + 300, **args)
    except door.DoorError as e:
        if e.kind == "value" or str(e).startswith("no such operation"):
            raise NotHere(str(e)) from None
        raise
    finally:
        running.pop(repo["id"], None)
        done.set()
        follower.join(30)
    said = _text(base + ".code").strip()
    code = int(said) if said.lstrip("-").isdigit() else 1
    return code, "".join(kept), _text(base + ".err")
