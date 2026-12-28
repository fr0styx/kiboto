"""Kiboto's web process as the unprivileged user `kiboto` (ADR 0006 step 9), on a machine Kiboto runs.

On by default on a machine Kiboto runs: everything that
changes the machine goes through the host door (steps 1 to 8). `default` turns it on while
Kiboto is stopped: the door's unit runs it before the door starts (ExecStartPre), which is before
Kiboto starts at boot, after an install and after an update. Root's `off` is kept: it leaves a mark
(OFF_MARK) that `default` respects, and `on` takes it away. Turned on, it

- makes the system user `kiboto`, in the file server's group `users` (shared folders),
  `dialout` (the front screen's serial port) and `kvm` (virtual machines);
- gives it Kiboto's data folder, except the logs the door and the Docker proxy write, which stay
  root's so the web process cannot change what they recorded, and Samba's private folder (its
  password databases), which smbd needs root's;
- lets it into the private homes with an access list, the others still out, and into each
  pool's own folder (what it makes there, a Recycle Bin, stays open to it when it goes to the
  folder's owner) and the Recycle Bins already there;
- writes a systemd drop-in that runs kiboto.service as that user with no new privileges, no
  kernel modules, kernel settings or cgroups to change, no set-id files to make, and only the
  right to use the low ports (HTTPS on 443).

Turned off, the drop-in goes and Kiboto runs as root again at its next start; the user and the
owners stay, which root does not mind.

    python -m backend.services.web_user on|off|status|default
"""

from __future__ import annotations

import logging
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from typing import Any

# nothing of Kiboto's at the top: importing its settings without DATA_DIR makes a data folder
# beside the code, and this is run by hand (main sets the service's folder first)
logger = logging.getLogger("Kiboto")
DATA = "/var/lib/kiboto"  # kiboto.service's DATA_DIR

USER = "kiboto"
VM_USER = "kiboto-vm"
SCRIPT_USER = "kiboto-script"
VM_RUN_DIR = "/run/kiboto-vms"
SCREEN_USER = "kiboto-screen"  # the machine's own screen (screen_unit.py): in no group of anyone's
SCREEN_RUN_DIR = "/run/kiboto-screen"  # the web process answers the screen there (machine_screen.py)
VM_TMPFILES = "/etc/tmpfiles.d/kiboto-vms.conf"
ELEVATION_TICKET_MARK = "/etc/kiboto/require-elevation-ticket"
# shared folders, the front screen, virtual machines, the graphics chip (/dev/dri/renderD*: Videos'
# "Use the graphics chip"). Nothing more: not video, not display (tests/test_web_user.py pins it)
GROUPS = ("users", "dialout", "kvm", "render")
DROP_IN = "/etc/systemd/system/kiboto.service.d/web-user.conf"
OFF_MARK = "/etc/kiboto/web-user.off"  # root chose root: the default leaves it so
MANAGED = "/etc/kiboto/managed"  # written by install.sh: a machine Kiboto runs
YAMA_SYSCTL = "/etc/sysctl.d/90-kiboto-yama.conf"


YAMA_PROC = "/proc/sys/kernel/yama/ptrace_scope"


def _scope(path: str) -> int | None:
    """The ptrace_scope a sysctl file or /proc says, None when there is none to read."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return None
    for line in text.splitlines():
        value = line.split("=", 1)[-1].strip()
        if value.isdigit():
            return int(value)
    return None


def ensure_ptrace_scope(path: str = YAMA_SYSCTL, do: Run | None = None, proc: str = YAMA_PROC) -> bool:
    """At least kernel.yama.ptrace_scope=1, so same-UID sandboxed units cannot ptrace the web process.
    A stricter value the admin set (2 or 3, now or in this file) is never lowered, and nothing is
    written when the machine already has what it needs."""
    current = _scope(proc)
    want = max(1, current or 0, _scope(path) or 0)
    try:
        if _scope(path) != want:
            os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"kernel.yama.ptrace_scope = {want}\n")
        if do is not None and current is not None and current < want:
            do(["sysctl", "-w", f"kernel.yama.ptrace_scope={want}"])
        return True
    except OSError:
        return False


ROOTS_LOGS = ("door-audit.log", "docker-proxy-audit.log")  # written by root, read by people (also .1, .2)
SAMBA_PRIVATE = ("samba", "private")  # smbd's accounts and secrets, and its msg.sock (samba_host: private dir)


def is_roots_log(name: str) -> bool:
    """A log root writes in the data folder, or one of its rotated copies (door-audit.log.1)."""
    return any(name == log or name.startswith(log + ".") for log in ROOTS_LOGS)


def _open_below(top_fd: int, parts: tuple[str, ...]) -> int:
    """A folder below an open one, never through a link at any step (the web user owns the way there)."""
    fd = top_fd
    try:
        for part in parts:
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            if fd != top_fd:
                os.close(fd)
            fd = nxt
    except OSError:
        if fd != top_fd:
            os.close(fd)
        raise
    return fd


def _web_gid() -> int:
    import grp

    try:
        return grp.getgrnam(USER).gr_gid
    except KeyError:
        return 0


def _web_uid() -> int | None:
    """The web user's number; None on a machine where Kiboto's web process has no user of its own."""
    import pwd

    try:
        return pwd.getpwnam(USER).pw_uid
    except KeyError:
        return None


def data_file_owner(path: str, data_dir: str = "") -> tuple[int, int] | None:
    """The web user's (uid, gid) for a file root writes in Kiboto's data folder (fsutil.NEW_FILE_OWNER,
    set in the host door): the web process owns that folder and reads what is in it. None for a file
    outside it, for root's own there (its logs, Samba's private folder), and where there is no web user."""
    from backend import config

    data = os.path.realpath(data_dir or config.DATA_DIR)
    folder = os.path.realpath(os.path.dirname(os.path.abspath(path)))  # the file itself may not be there yet
    if folder != data and not folder.startswith(data + os.sep):
        return None
    rel = os.path.relpath(os.path.join(folder, os.path.basename(path)), data).split(os.sep)
    if (len(rel) == 1 and is_roots_log(rel[0])) or tuple(rel[:2]) == SAMBA_PRIVATE:
        return None
    uid = _web_uid()
    return None if uid is None else (uid, _web_gid())


def keep_roots_own(data_dir: str) -> list[str]:
    """What root keeps in the data folder goes back to root, at every start of the door and after the
    first hand-over: Samba's private folder (password databases, machine secrets) and its msg.sock,
    root's with mode 0700, which smbd's start insists on; root's logs and their rotated copies, root's
    and read by the web user's group. Earlier updates handed them to the web user. And the other way:
    Kiboto's Samba folder itself goes to the web user (_samba_folder_to_web). Through open folders,
    never through a link. Returns what was put right."""
    try:
        top = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return []
    try:
        done = _samba_folder_to_web(top) + _samba_private_to_root(top) + _logs_to_root(top) + _data_files_to_web(top)
    finally:
        os.close(top)
    if done:
        logger.warning("[WebUser] Owners put right: %s", ", ".join(done[:10]))
    return done


def _data_files_to_web(top: int) -> list[str]:
    """The plain files directly in the data folder that root made (the ransomware guard's state, saved
    by the host door at a fresh install's first start) go back to the web user: it could no longer
    read them, and every settings copy, which reads the whole data folder, failed. Never a link, a
    pipe or a file with a second name; root's logs stay root's. Only while the web process runs as
    its own user (as root, Kiboto writes its files as root itself)."""
    uid = _web_uid()
    if uid is None or not is_on():
        return []
    done = []
    for name in sorted(n for n in os.listdir(top) if not is_roots_log(n)):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=top)
        except OSError:
            continue  # a link (O_NOFOLLOW), or gone
        try:
            st = os.fstat(fd)
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == 0:
                os.fchown(fd, uid, _web_gid())
                done.append(name)
        except OSError as e:
            logger.warning("[WebUser] %s stays as it is: %s", name, e)
        finally:
            os.close(fd)
    return done


def restore_folders_to_web(data_dir: str, rels: list[str]) -> list[str]:
    """Root (door operation restore.prepare): the folders on the way to each file a staged settings
    restore puts back that root made in the data folder (Samba's folder, made by the door at a fresh
    install's first start) go to the web user, which applies the restore. Folders only, through open
    folders and never a link; nothing outside the data folder, and Samba's private folder stays root's.
    Only while the web process runs as its own user."""
    uid = _web_uid()
    if uid is None or not is_on():
        return []
    try:
        top = os.open(data_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except OSError:
        return []
    done: list[str] = []
    try:
        for rel in rels[:4096]:
            parts = os.path.normpath(str(rel)).split(os.sep)[:-1]
            if os.path.isabs(str(rel)) or ".." in parts or tuple(parts[:2]) == SAMBA_PRIVATE:
                continue
            for depth in range(1, len(parts) + 1):
                name = "/".join(parts[:depth])
                if name in done:
                    continue
                try:
                    fd = _open_below(top, tuple(parts[:depth]))
                except OSError:
                    break  # not there yet (the web user makes it) or a link: nothing below is touched
                try:
                    if os.fstat(fd).st_uid == 0:
                        os.fchown(fd, uid, _web_gid())
                        done.append(name)
                finally:
                    os.close(fd)
    finally:
        os.close(top)
    if done:
        logger.warning("[WebUser] Folders given back for the restore: %s", ", ".join(done[:10]))
    return done


def _logs_to_root(top: int) -> list[str]:
    done = []
    gid = _web_gid()
    for name in sorted(n for n in os.listdir(top) if is_roots_log(n)):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=top)
        except OSError:
            continue  # a link or gone: the door begins a new log rather than write through one
        try:
            st = os.fstat(fd)
            if st.st_uid != 0 or st.st_gid != gid or st.st_mode & 0o7777 != 0o640:
                os.fchown(fd, 0, gid)
                os.fchmod(fd, 0o640)
                done.append(name)
        except OSError as e:
            logger.warning("[WebUser] %s stays as it is: %s", name, e)
        finally:
            os.close(fd)
    return done


def _samba_folder_to_web(top: int) -> list[str]:
    """Kiboto's Samba folder and the plain files in it (smb.conf, shares.json) are the web user's,
    which writes its settings there through a temporary file beside each one. A folder root made
    (smbd making its private folder, a tool run as root before the hand-over) left the web process
    unable to save its file server settings. The private folder in it stays root's."""
    uid = _web_uid()
    if uid is None:
        return []
    try:
        fd = _open_below(top, SAMBA_PRIVATE[:1])
    except OSError:
        return []  # no file server here yet, or a link in its place
    done = []
    try:
        st = os.fstat(fd)
        if st.st_uid != uid or st.st_mode & 0o700 != 0o700:
            os.fchown(fd, uid, _web_gid())
            os.fchmod(fd, st.st_mode & 0o7777 | 0o700)
            done.append(SAMBA_PRIVATE[0])
        done += _plain_files_to(fd, uid, skip=SAMBA_PRIVATE[1])
    except OSError as e:
        logger.warning("[WebUser] Kiboto's Samba folder stays as it is: %s", e)
    finally:
        os.close(fd)
    return done


def _plain_files_to(folder: int, uid: int, skip: str) -> list[str]:
    """The plain files of an open folder given to `uid`: never a link, a pipe or a file with a second name."""
    done = []
    for name in sorted(n for n in os.listdir(folder) if n != skip):
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=folder)
        except OSError:
            continue
        try:
            st = os.fstat(fd)
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid != uid:
                os.fchown(fd, uid, _web_gid())
                done.append(f"{SAMBA_PRIVATE[0]}/{name}")
        finally:
            os.close(fd)
    return done


def _samba_private_to_root(top: int) -> list[str]:
    try:
        fd = _open_below(top, SAMBA_PRIVATE)
    except OSError:
        return []  # no file server here yet, or a link in its place (smbd makes its folder itself)
    done = []
    try:
        st = os.fstat(fd)
        if st.st_uid != 0 or st.st_mode & 0o7777 != 0o700:
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o700)
            done.append("/".join(SAMBA_PRIVATE))
        for folder, dirs, files, dfd in os.fwalk(".", dir_fd=fd, follow_symlinks=False):
            for name in [*dirs, *files]:
                if os.stat(name, dir_fd=dfd, follow_symlinks=False).st_uid != 0:
                    os.chown(name, 0, 0, dir_fd=dfd, follow_symlinks=False)
                    done.append(os.path.normpath(os.path.join(*SAMBA_PRIVATE, folder, name)))
            if folder == "." and "msg.sock" in dirs:
                sock = _open_below(dfd, ("msg.sock",))
                try:
                    os.fchmod(sock, 0o700)
                finally:
                    os.close(sock)
    except OSError as e:
        logger.warning("[WebUser] Samba's private folder stays as it is: %s", e)
    finally:
        os.close(fd)
    return done


ACL = f"u:{USER}:rwX"
BIN = ".RecycleBin"  # services/recycle_bin.BIN
POOL_COPY = ".kiboto"  # services/pool_copy.FOLDER: the settings copy on each pool
UNIT = f"""# ADR 0006 step 9: Kiboto's web process without root (backend/services/web_user.py)
[Service]
User={USER}
Group={USER}
SupplementaryGroups={" ".join(GROUPS)}
NoNewPrivileges=yes
ProtectKernelModules=yes
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
AmbientCapabilities=CAP_NET_BIND_SERVICE
"""
# OS10-DOOR-14: what ADR 0006 promises the web process beside the user (docs/adr/0006-web-without-root.md):
# - ProtectSystem=strict: the whole file system is read-only to it, but for the folders it keeps
#   (ReadWritePaths): its data folder (also its home), the storage root and what Kiboto mounts in
#   /mnt and /media (pools, cloud folders, USB disks), /run/kiboto-vms (the virtual machines'
#   sockets, shared with QEMU's own account) and /run/kiboto-screen (its answers to the machine's
#   own screen). /dev, /proc and /sys stay as the lines above leave them;
#   the root service's sockets in /run are still reached (connecting is not writing).
# - PrivateTmp=yes: a /tmp and /var/tmp of its own, gone when it stops; nothing it puts there is
#   meant for another process (the machines' sockets fall back to /tmp only without /run/kiboto-vms).
# - RestrictAddressFamilies: IPv4 and IPv6 (the web pages, casting, mDNS), local sockets (the root
#   service, the Docker proxy, the machines' monitors) and netlink (network addresses, disks coming
#   and going); no raw packets, Bluetooth or other families, for it or anything it starts.
PROTECTIONS = """ProtectSystem=strict
ReadWritePaths={paths}
PrivateTmp=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
"""


def unit_text(data_dir: str = "", pool_path: str = "") -> str:
    """The drop-in for kiboto.service: the user and the protections above, with the data folder and
    the storage root this machine has (kiboto.env may move them)."""
    data_dir = data_dir or os.environ.get("DATA_DIR") or DATA
    pool = pool_path or os.environ.get("POOL_PATH") or "/mnt/storage"
    if not _plain(data_dir):  # a folder a unit file can't name as it is: no read-only system, never no start
        return UNIT
    paths = [os.path.normpath(data_dir), "-/mnt", "-/media", "-" + VM_RUN_DIR, "-" + SCREEN_RUN_DIR]
    if _plain(pool) and not os.path.normpath(pool).startswith(("/mnt/", "/media/")):
        paths.append("-" + os.path.normpath(pool))  # a storage root kept elsewhere
    return UNIT + PROTECTIONS.format(paths=" ".join(paths))


def _plain(path: str) -> bool:
    """An absolute path a unit file names as it is: no spaces, quotes, backslashes or % specifiers."""
    return os.path.isabs(path) and not any(c.isspace() or c in "\"'\\%" for c in path)


Run = Callable[..., tuple[int, str]]


def run(cmd: list[str], timeout: float = 600) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def is_on(drop_in: str = DROP_IN) -> bool:
    return os.path.exists(drop_in)


def _homes() -> str:
    try:
        from backend import places

        return places.homes_root()
    except (OSError, ValueError, ImportError):
        return ""


def _pool_roots() -> list[str]:
    """The pools mounted now inside the storage root, as the kernel lists them: never the pool list
    in the data folder, which the web user writes (door_places.live_pools)."""
    try:
        from backend import door_places

        return door_places.live_pools()
    except (OSError, ValueError, ImportError):
        return []


def _plain_below(top: str, folder: str) -> bool:
    """`folder` is a folder below `top` reached through no link. The Recycle Bins and the settings
    copy sit where Kiboto's own user and the shares' people may write: any of them could leave a
    link there, and root giving the web user rights on it would give them on wherever it led."""
    rest = os.path.relpath(folder, top)
    return (
        not rest.startswith("..")
        and os.path.isdir(folder)
        and os.path.realpath(folder) == os.path.join(os.path.realpath(top), rest)
    )


def _bins(root: str) -> list[str]:
    found = [os.path.join(root, BIN)] if _plain_below(root, os.path.join(root, BIN)) else []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        return found
    return found + [os.path.join(root, n, BIN) for n in names if _plain_below(root, os.path.join(root, n, BIN))]


def _apps_root() -> str:
    try:
        from backend.services import apps_place

        return apps_place.root()[0]
    except (OSError, ValueError, ImportError):
        return ""


def _vm_folders(data_dir: str) -> list[str]:
    try:
        from backend.services import pool_places

        return sorted({pool_places.vms_root(data_dir), pool_places.iso_dir(data_dir)} - {""})
    except (OSError, ValueError, ImportError):
        return []


def _let_into_apps(do: Run, root: str) -> None:
    """The apps' folder, each app's folder and the files directly in it (its compose file and
    settings, which Kiboto writes); not the apps' own data further down."""
    if not root or not os.path.isdir(root):
        return
    _let_in(do, root)
    for name in sorted(os.listdir(root)):
        app = os.path.join(root, name)
        if not os.path.isdir(app) or os.path.islink(app):
            continue
        _let_in(do, app)
        for f in sorted(os.listdir(app)):
            path = os.path.join(app, f)
            if os.path.isfile(path) and not os.path.islink(path):
                do(["setfacl", "-m", ACL, path])


def _let_in(do: Run, folder: str, recursive: bool = False) -> bool:
    """An access list for the web user on `folder`: what is there, and what is made in it later.
    Never on a link: setfacl changes what a link given to it leads to, and with -P a walk follows
    no link either."""
    if os.path.islink(folder):
        logger.warning(
            "[WebUser] %s is a link; Kiboto's user is not let in through it",
            str(folder).replace("\r", "").replace("\n", ""),
        )
        return False
    deep = ["-R", "-P"] if recursive else []
    return all(do(["setfacl", *deep, *acl, folder])[0] == 0 for acl in (["-m", ACL], ["-d", "-m", ACL]))


def let_into_pools(roots: list[str] | None = None, do: Run | None = None, drop_in: str = DROP_IN) -> int:
    """The web user's access list on each pool's top folder, its Recycle Bin and its settings copy,
    as turn_on gives the pools there when it runs. A pool made or imported afterwards had none: Kiboto
    could not make its Recycle Bin, and a delete there could only be for good. Only while the web user
    is on; the folders themselves, not what is in them (their default list covers what comes later).
    Returns how many pools were let into."""
    if not is_on(drop_in):
        return 0
    do = do or run
    done = 0
    for root in _pool_roots() if roots is None else roots:
        if not root or not os.path.isdir(root):
            continue
        done += bool(_let_in(do, root))
        bin_dir = os.path.join(root, BIN)
        for folder in (
            bin_dir,
            os.path.join(bin_dir, "files"),
            os.path.join(bin_dir, "info"),
            os.path.join(root, POOL_COPY),
        ):
            if _plain_below(root, folder):
                _let_in(do, folder)
    return done


def turn_on(do: Run | None = None, drop_in: str = DROP_IN, data_dir: str = "", mark: str = OFF_MARK) -> list[str]:
    """Everything above; returns what could not be done (empty when all went well)."""
    if os.path.exists(mark):  # root asked for it again
        os.remove(mark)
    do = do or run
    data_dir = data_dir or os.environ.get("DATA_DIR") or DATA
    if not os.path.isdir(data_dir):
        return [f"there is no data folder at {data_dir}"]
    problems = []
    if do(["id", "-u", USER])[0] != 0:
        code, said = do(
            ["useradd", "--system", "--home-dir", data_dir, "--no-create-home", "--shell", "/usr/sbin/nologin", USER]
        )
        if code != 0:
            return [f"the user {USER} could not be made: {said.strip()[-200:]}"]
    # its home is the data folder (Sigstore keeps its trust root there), also for a user made before
    if do(["usermod", "--home", data_dir, USER])[0] != 0:
        problems.append(f"the home of {USER} is not {data_dir}")
    problems += _join_groups(do)
    if do(["chown", "-R", f"{USER}:{USER}", data_dir])[0] != 0:
        problems.append(f"{data_dir} was not given to {USER}")
    keep_roots_own(data_dir)  # Samba's private folder, root's logs and their rotated copies stay root's
    homes = _homes()
    if homes and os.path.isdir(homes) and not _let_in(do, homes, recursive=True):
        problems.append(f"{USER} could not be let into {homes} (setfacl)")
    for root in _pool_roots():
        if os.path.isdir(root) and not _let_in(do, root):
            problems.append(f"{USER} could not be let into {root} (setfacl)")
        for recycle in _bins(root):
            _let_in(do, recycle, recursive=True)
        if _plain_below(root, os.path.join(root, POOL_COPY)):  # made by root before: Kiboto writes its copy there
            _let_in(do, os.path.join(root, POOL_COPY), recursive=True)
    _let_into_apps(do, _apps_root())
    for folder in _vm_folders(data_dir):  # a few large disk images: all of it
        if os.path.isdir(folder) and not _let_in(do, folder, recursive=True):
            problems.append(f"{USER} could not be let into {folder} (setfacl)")
    on_host = drop_in == DROP_IN
    problems += _ensure_sandbox_users(do, data_dir, on_host=on_host, mark=SANDBOX_MARK if on_host else "")
    if drop_in == DROP_IN:
        ensure_ptrace_scope(do=do)
        _write_elevation_marker(ELEVATION_TICKET_MARK)
    _write_drop_in(drop_in, unit_text(data_dir))
    do(["systemctl", "daemon-reload"], timeout=60)
    logger.warning("[WebUser] kiboto.service runs as %s from its next start", USER)
    return problems


def _join_groups(do: Run) -> list[str]:
    """The web user joins GROUPS this machine has; what could not be done."""
    problems = []
    for group in GROUPS:
        if do(["getent", "group", group])[0] == 0 and do(["usermod", "-aG", group, USER])[0] != 0:
            problems.append(f"{USER} is not in {group}")
    return problems


def _write_drop_in(drop_in: str, text: str) -> None:
    os.makedirs(os.path.dirname(drop_in), exist_ok=True)
    with open(drop_in + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(drop_in + ".new", drop_in)


def brought_up_to_date(do: Run, drop_in: str = DROP_IN, data_dir: str = "") -> bool:
    """A drop-in written by an older Kiboto is written again as this one has it (new protections:
    OS10-DOOR-14), from Kiboto's next start. True when it was."""
    want = unit_text(data_dir)
    try:
        with open(drop_in, encoding="utf-8") as f:
            if f.read() == want:
                return False
    except OSError:
        return False
    _write_drop_in(drop_in, want)
    for p in _join_groups(do):  # a group added since (render): also in /etc/group, not only the unit
        logger.warning("[WebUser] %s", p)
    do(["systemctl", "daemon-reload"], timeout=60)
    logger.warning("[WebUser] kiboto.service's protections brought up to date: from its next start")
    return True


def _write_elevation_marker(mark: str) -> bool:
    """The marker the Docker proxy reads: with it, an elevated request needs a ticket from the root
    service, never the bare header the web process could send itself. Written whole; True when it
    was written now."""
    if os.path.isfile(mark) and not os.path.islink(mark) and os.path.getsize(mark) == len("enabled\n"):
        return False  # there already (a link in its place is replaced, never written through)
    try:
        os.makedirs(os.path.dirname(mark), mode=0o755, exist_ok=True)
        part = f"{mark}.part"
        with open(part, "w", encoding="utf-8") as f:
            f.write("enabled\n")
        os.replace(part, mark)
        return True
    except OSError:
        logger.warning("[WebUser] the Docker proxy's ticket marker could not be written", exc_info=True)
        return False


def ensure_elevation_marker(drop_in: str = DROP_IN, managed: str = MANAGED, mark: str = ELEVATION_TICKET_MARK) -> bool:
    """At every start of the root service: a machine Kiboto runs, whose web process runs as its own
    user, has the marker. turn_on wrote it only on a fresh install (the hand-over runs once), so a
    machine updated in place from before 2.1.2 kept accepting the bare header from the web process:
    a privileged container, and root, for whoever took the web process over. Kiboto's own elevated
    containers (the GPU for the AI pack, the VPN helpers, the tier mover) get their ticket from the
    root service, so nothing of Kiboto's own needs the header alone."""
    if not os.path.exists(managed) or not is_on(drop_in):
        return False
    wrote = _write_elevation_marker(mark)
    if wrote:
        logger.warning("[WebUser] Docker requests for elevated containers now need the root service's ticket")
    return wrote


def _ensure_sandbox_users(
    do: Run, data_dir: str, *, on_host: bool = False, mark: str = "", folders: list[str] | None = None
) -> list[str]:
    """Provisions dedicated unprivileged VM and script accounts so ProtectProc=invisible hides
    kiboto.service from VMs and user scripts, and sets up group-shared /run/kiboto-vms. The VM
    folders stay the web user's (it makes the disks); the VM user is let in by an access list, and
    is in the web user's group for the sockets. The scripts' own copies are written for each run by
    the root service (user_scripts_door), so there is nothing of theirs to hand over. With
    everything done, `mark` (SANDBOX_MARK) says so. `folders`: the VM folders (_vm_folders when
    not given). Returns what could not be done."""
    if not on_host:
        return []
    problems = [p for acct, groups in _SANDBOX_ACCOUNTS for p in _sandbox_account(do, acct, groups)]
    try:
        os.makedirs(VM_RUN_DIR, mode=0o770, exist_ok=True)
        do(["chown", f"{VM_USER}:{USER}", VM_RUN_DIR])
        do(["chmod", "2770", VM_RUN_DIR])
        os.makedirs(os.path.dirname(VM_TMPFILES), mode=0o755, exist_ok=True)
        with open(VM_TMPFILES, "w", encoding="utf-8") as f:
            f.write(f"d {VM_RUN_DIR} 2770 {VM_USER} {USER} -\n")
    except OSError:
        logger.debug("[WebUser] could not configure %s", VM_RUN_DIR, exc_info=True)
        problems.append(f"{VM_RUN_DIR} could not be set up")
    for folder in _vm_folders(data_dir) if folders is None else folders:
        if os.path.isdir(folder) and not os.path.islink(folder):
            for acl in (["-m", f"u:{VM_USER}:rwX"], ["-d", "-m", f"u:{VM_USER}:rwX"]):
                if do(["setfacl", "-R", "-P", *acl, folder])[0] != 0:
                    problems.append(f"{VM_USER} could not be let into {folder} (setfacl)")
    if mark and not problems:
        _write_mark(mark, "kiboto-vm and kiboto-script made; the VM folders let them in\n")
    return problems


_SANDBOX_ACCOUNTS = ((VM_USER, ("kvm", USER)), (SCRIPT_USER, ("users",)))
SANDBOX_MARK = "/etc/kiboto/sandbox-users"  # written once kiboto-vm and kiboto-script are set up


def _sandbox_account(do: Run, acct: str, groups: tuple[str, ...]) -> list[str]:
    if do(["id", "-u", acct])[0] != 0:
        cmd = ["useradd", "--system", "--home-dir", "/nonexistent", "--no-create-home", "--shell", "/usr/sbin/nologin"]
        code, said = do([*cmd, acct])
        if code != 0:
            return [f"the user {acct} could not be made: {said.strip()[-200:]}"]
    return [
        f"{acct} is not in {grp}"
        for grp in groups
        if do(["getent", "group", grp])[0] == 0 and do(["usermod", "-aG", grp, acct])[0] != 0
    ]


def ensure_screen_user(do: Run | None = None, managed: str = "", from_image: str = "", run_dir: str = "") -> str:
    """The user of the machine's own screen, and the folder in /run where the web process answers it. At
    every start of the root service, before Kiboto starts (its unit may write in that folder only when
    it is there), and again before the screen is put in place. "" when both are there, else why not:
    then there is no such screen, and the first console keeps its login prompt.

    The user has a group of its own, no sign-in and no home, and is in no other group: its unit adds
    `video` for the picture. An account of that name which is not such a user is left alone and not used.
    The folder is made by root in /run, so neither side can put another in its place: the web process
    alone writes in it, the screen's group goes in, and nobody else."""
    from backend.services.boot_look import FROM_IMAGE

    if not os.path.exists(managed or MANAGED) or not os.path.exists(from_image or FROM_IMAGE):
        return "not a machine with a screen of Kiboto's"
    do = do or run
    problems = _sandbox_account(do, SCREEN_USER, ())
    if problems:
        return problems[0]
    gid, why = _screen_account(do)
    if gid is None:
        return why
    owner = _web_uid() if is_on() else 0
    run_dir = run_dir or SCREEN_RUN_DIR
    try:
        os.makedirs(run_dir, mode=0o750, exist_ok=True)
        fd = os.open(run_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
        try:
            os.fchown(fd, owner or 0, gid)
            os.fchmod(fd, 0o2750)  # what is made in it gets the screen's group
        finally:
            os.close(fd)
    except OSError as e:
        return f"{run_dir} could not be set up: {e.strerror or e}"
    return ""


def _screen_account(do: Run) -> tuple[int | None, str]:
    """(its group, "") when the account is the system user it has to be; (None, why) when it is not."""
    import grp
    import pwd

    try:
        who, group = pwd.getpwnam(SCREEN_USER), grp.getgrnam(SCREEN_USER)
    except KeyError:
        return None, f"the user {SCREEN_USER} is not there"
    if not 0 < who.pw_uid < 1000 or who.pw_gid != group.gr_gid or not who.pw_shell.endswith("/nologin"):
        return None, f"the account {SCREEN_USER} is not the one Kiboto makes, so it is not used"
    if any(SCREEN_USER in g.gr_mem for g in grp.getgrall()):  # in someone's group: the unit would bring it along
        if do(["usermod", "-G", "", SCREEN_USER])[0] != 0:
            return None, f"{SCREEN_USER} could not be taken out of the other groups"
        logger.warning("[WebUser] %s was taken out of every group but its own", SCREEN_USER)
    return who.pw_gid, ""


def _write_mark(path: str, text: str) -> None:
    try:
        os.makedirs(os.path.dirname(path), mode=0o755, exist_ok=True)
        with open(f"{path}.part", "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(f"{path}.part", path)
    except OSError:
        logger.warning("[WebUser] %s could not be written", path, exc_info=True)


def _machines_running(do: Run) -> bool:
    """A virtual machine (or a user script) of Kiboto's runs now, or systemd could not say. Its
    sockets are where the user it runs as put them; they are not moved under it."""
    code, said = do(
        ["systemctl", "list-units", "--plain", "--no-legend", "--all", "kiboto-vm-*", "kiboto-script-*"], timeout=30
    )
    if code != 0:
        return True
    return any(
        line.split()[2:3] in (["active"], ["activating"], ["deactivating"]) for line in said.splitlines() if line
    )


def _vm_folders_as_recorded(data_dir: str) -> list[str]:
    """The VM folders as Kiboto wrote them down, never choosing them: pool_places.vms_root writes its
    choice down, and a file root writes into the data folder is one the web process cannot read."""
    try:
        from backend import places

        root = places.recorded("vms")
    except (OSError, ValueError, ImportError):
        root = ""
    default = os.path.join(data_dir, "vms")
    return [default] if root in ("", default) else [root, os.path.join(root, "isos")]


def ensure_sandbox_users(
    do: Run | None = None,
    drop_in: str = "",
    managed: str = "",
    mark: str = "",
    data_dir: str = "",
    pools_up: bool = False,
) -> str:
    """Before Kiboto starts, at the root service's start (with the default above) and once the pools
    are back (pools_at_boot, `pools_up`), so at the latest at the machine's next restart: a machine
    updated in place from before 2.1.2 gets the VM and script users a fresh install has, set up as
    there. Once (the mark), only on a machine Kiboto runs whose web process runs as its own user, and
    never while a machine or script of Kiboto's runs (they keep running as they are, and it is done at
    a later start). Returns which it was."""
    mark, managed, drop_in = mark or SANDBOX_MARK, managed or MANAGED, drop_in or DROP_IN
    if not os.path.exists(managed) or not is_on(drop_in):
        return "not needed"
    if os.path.exists(mark):
        return "set up before"
    do = do or run
    if _machines_running(do):
        return "a virtual machine or script runs: at the next restart"
    data_dir = data_dir or os.environ.get("DATA_DIR") or DATA
    folders = _vm_folders_as_recorded(data_dir)
    if not pools_up and not os.path.isdir(folders[0]) and folders[0] != os.path.join(data_dir, "vms"):
        return "the virtual machines' pool is not back yet: once it is"
    problems = _ensure_sandbox_users(do, data_dir, on_host=True, mark=mark, folders=folders)
    for p in problems:
        logger.warning("[WebUser] %s", p)
    if problems:
        return f"VM and script users: {len(problems)} problems, tried again at the next start"
    logger.warning(
        "[WebUser] virtual machines and scripts run as %s and %s from their next start", VM_USER, SCRIPT_USER
    )
    return "VM and script users set up"


def turn_off(do: Run | None = None, drop_in: str = DROP_IN, mark: str = OFF_MARK) -> list[str]:
    do = do or run
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        f.write("Kiboto's web process runs as root: chosen with `web_user off`; `web_user on` undoes it.\n")
    if os.path.exists(drop_in):
        os.remove(drop_in)
        do(["systemctl", "daemon-reload"], timeout=60)
        logger.warning("[WebUser] kiboto.service runs as root again from its next start")
    return []


def status(drop_in: str = DROP_IN, mark: str = OFF_MARK) -> dict[str, Any]:
    return {"on": is_on(drop_in), "user": USER, "kept_off": os.path.exists(mark)}


def default(
    do: Run | None = None, drop_in: str = DROP_IN, mark: str = OFF_MARK, managed: str = MANAGED, data_dir: str = ""
) -> str:
    """Turns it on unless it is on, root turned it off, this is not a machine Kiboto runs, or
    Kiboto is running (its files would be written as root after the hand-over: the next start
    of the door, with Kiboto stopped, does it). Returns which of these it was."""
    do = do or run
    if is_on(drop_in):
        return "already on" + (" (protections brought up to date)" if brought_up_to_date(do, drop_in, data_dir) else "")
    if os.path.exists(mark):
        return "kept off by root"
    if not os.path.exists(managed):
        return "not a machine Kiboto runs"
    if do(["systemctl", "is-active", "kiboto.service"], timeout=30)[1].strip() == "active":
        return "Kiboto is running: at the next start"
    problems = turn_on(do, drop_in, data_dir, mark)
    for p in problems:
        logger.warning("[WebUser] %s", p)
    return "turned on" + (f" ({len(problems)} problems)" if problems else "")


def main(argv: list[str]) -> int:
    os.environ.setdefault("DATA_DIR", DATA)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    what = argv[1] if len(argv) > 1 else "status"
    if what not in ("on", "off", "status", "default"):
        print("usage: python -m backend.services.web_user on|off|status|default")
        return 2
    if what == "status":
        print(status())
        return 0
    if what == "default":  # before the door starts, Kiboto stopped: nothing to stop or start here
        print("[WebUser] " + default())
        print("[WebUser] " + ensure_sandbox_users())  # machines updated in place from before 2.1.2
        print("[WebUser] the machine's own screen: " + (ensure_screen_user() or "its user and folder are there"))
        return 0
    # Kiboto stopped first: running as root it would write files into the data folder after it
    # was handed over, and the new user could not open them
    run(["systemctl", "stop", "kiboto.service"], timeout=180)
    problems = turn_on() if what == "on" else turn_off()
    ensure_screen_user()  # the folder it answers the machine's own screen in goes to the user it runs as now
    run(["systemctl", "start", "kiboto.service"], timeout=120)
    for p in problems:
        print(p)
    print("Kiboto was started again as " + (USER if what == "on" else "root"))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
