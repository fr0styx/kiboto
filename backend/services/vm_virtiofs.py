"""NAS folders shared with a virtual machine over virtiofs (vfs-1).

New machines share folders over virtiofs when this NAS can: virtiofsd is installed and QEMU is new
enough. It is faster than virtio 9p, and Windows reaches it too (WinFsp with virtio-win's VirtIO-FS
service). A machine made before keeps 9p: its record has no folder_sharing, and records are never
rewritten. 9p stays for every machine that has it.

Each shared folder gets a virtiofsd of its own, started before QEMU, which connects to it over a
socket in the machine's socket folder; QEMU then needs the guest's memory shared with that process
(memory_args), added only for a machine that really has a virtiofs folder. On Kiboto OS the root
service starts it in a unit of its own (kiboto-vm-<id>-fs<n>) as the machines' own user, like QEMU:
the guest reaches what QEMU reaches with 9p, no more. Elsewhere (Companion) it is a child of the web
process, like swtpm. A virtiofsd that does not come up leaves that folder on 9p for the run, and the
machine says so (shares_fell_back).
"""

from __future__ import annotations

import contextlib
import functools
import os
import re
import shutil
import signal
import stat
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import vm_store, vm_unit

VIRTIOFS, NINE_P = "virtiofs", "9p"
# Debian's virtiofsd (the Rust one) is in /usr/libexec; QEMU's old C virtiofsd took other options
PROGRAM_PATHS = ("/usr/libexec/virtiofsd", "/usr/bin/virtiofsd", "/usr/local/bin/virtiofsd")
MIN_QEMU = (5, 0)  # vhost-user-fs-pci with a memfd memory backend
MAX_SHARES = 16
TAG_MAX = 36  # the guest's virtiofs driver takes tags of up to 36 bytes
UP_SECS = 5.0
UP_POLL = 0.05
# virtiofsd makes its socket before it has set its limits; one that then exits leaves the socket behind, so a
# socket alone is not "up": it must still be running a moment later (hardware trial 20 Dec)
SETTLE_SECS = 0.3
# the machines' hardening, less ProcSubset=pid: virtiofsd reads /proc/sys/fs/nr_open at start and exits without it
# (ProtectProc=invisible still hides other users' processes)
HARDENING = tuple(p for p in vm_unit.HARDENING if p != "ProcSubset=pid")
NOT_INSTALLED = "virtiofsd is not installed."
# Companion's own virtiofsd children: (machine, folder number) -> process, ended when started again
_CHILDREN: dict[tuple[str, int], subprocess.Popen] = {}
_VERSION = re.compile(r"version (\d+)\.(\d+)")


def program(paths: tuple[str, ...] | None = None) -> str:
    """The system's own virtiofsd: a file owned by root that nobody else can change; "" when there is none."""
    for path in paths or PROGRAM_PATHS:
        real = os.path.realpath(path)
        try:
            st = os.stat(real)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022 and os.access(real, os.X_OK):
            return real
    return ""


@functools.lru_cache(maxsize=4)
def qemu_version(qemu_bin: str) -> tuple[int, int] | None:
    """(major, minor) of the QEMU at `qemu_bin`, or None when it can't be told. Asked once per path."""
    try:
        done = subprocess.run([qemu_bin, "--version"], capture_output=True, text=True, timeout=10, check=False)  # noqa: S603
    except (OSError, subprocess.SubprocessError):
        return None
    found = _VERSION.search(done.stdout or "")
    return (int(found.group(1)), int(found.group(2))) if found else None


def _qemu_bin() -> str:
    return shutil.which("qemu-system-x86_64") or "/usr/bin/qemu-system-x86_64"


def host_supports(qemu_bin: str = "") -> bool:
    """This NAS can share folders over virtiofs: virtiofsd is installed and QEMU is new enough."""
    if not program():
        return False
    version = qemu_version(qemu_bin or _qemu_bin())
    return version is not None and version >= MIN_QEMU


def for_new(asked: str | None, admin: bool, supported: bool | None = None) -> str:
    """How a new machine shares folders. Left to Kiboto ("auto" or nothing): virtiofs when this NAS
    can and an administrator makes it, else 9p. virtiofs asked for: PermissionError for someone who is
    not an administrator, ValueError when this NAS can't."""
    if asked == NINE_P:
        return NINE_P
    can = host_supports() if supported is None else supported
    if asked == VIRTIOFS:
        if not admin:
            raise PermissionError("Sharing folders over virtiofs needs the right to change the system settings.")
        if not can:
            raise ValueError(
                "This NAS can't share folders over virtiofs (virtiofsd is not installed, or QEMU is too old)."
            )
        return VIRTIOFS
    return VIRTIOFS if admin and can else NINE_P


def wanted(vm: dict[str, Any]) -> bool:
    """The machine was made to share folders over virtiofs (machines made before have no such field)."""
    return vm.get("folder_sharing") == VIRTIOFS


def unit_of(vm_id: str, index: int) -> str:
    return f"{vm_unit.unit_of(vm_id)}-fs{_index(index)}"


def _index(index: Any) -> int:
    if type(index) is not int or not 0 <= index < MAX_SHARES:
        raise ValueError(f"A machine has at most {MAX_SHARES} shared folders.")
    return index


def socket_path(vm_id: str, index: int) -> str:
    """The folder's socket in the machine's own socket folder (short: a socket path has 108 bytes).
    Never the shared /tmp that vm_socket_dir falls back to when that folder can't be made."""
    vm_id = vm_store.checked_vm_id(vm_id)
    folder = vm_unit.vm_socket_dir(vm_id)
    if os.path.basename(folder) != vm_id:
        raise ValueError("The machine's socket folder could not be made.")
    return os.path.join(folder, f"fs{_index(index)}.sock")


def checked_folder(path: Any) -> str:
    """The folder to share, when it is its own real path (no `..`, no link on the way, which a later
    change could point elsewhere), inside the storage folders and not Kiboto's own data folder; else
    ValueError. The web process sends the real path it resolved; root starts virtiofsd on nothing else."""
    if not isinstance(path, str) or not os.path.isabs(path) or "\x00" in path or ".." in path.split("/"):
        raise ValueError("A shared folder must be an absolute path with no '..' in it.")
    norm = os.path.normpath(path)
    if os.path.realpath(norm) != norm:
        raise ValueError("A shared folder's path must not go through a link.")
    real = vm_store._confined(norm, vm_store._vm_share_roots(), "dir")
    if not real or real != norm or not os.path.isdir(real):
        raise ValueError("A shared folder must be a folder inside the storage pool.")
    from backend import encrypted_places

    why = encrypted_places.refused_for_programs(real)
    if why:
        raise ValueError(why)
    return real


def argv(prog: str, sock: str, folder: str, read_only: bool, sandbox: str, ids: tuple[int, int] | None) -> list[str]:
    """virtiofsd's command. `ids`: run as that user and group without root, where every guest user
    becomes that one (it can't switch to another), as with 9p."""
    cmd = [
        prog,
        f"--socket-path={sock}",
        f"--shared-dir={folder}",
        f"--sandbox={sandbox}",
        "--announce-submounts",  # a pool's datasets inside the folder keep their own file numbers
        "--rlimit-nofile=0",  # the unit's (or container's) own limit: raising it needs root
    ]
    if ids is not None:
        cmd += [
            f"--translate-uid=squash-guest:0:{ids[0]}:4294967295",
            f"--translate-gid=squash-guest:0:{ids[1]}:4294967295",
        ]
    if read_only:
        cmd.append("--readonly")
    return cmd


def _drop_stale_socket(sock: str) -> None:
    """A socket a virtiofsd left (a start that did not go on): virtiofsd will not bind over it. Only a socket."""
    with contextlib.suppress(OSError):
        if stat.S_ISSOCK(os.lstat(sock).st_mode):
            os.unlink(sock)


# --- the root service's side ---------------------------------------------------------------------
def start_here(
    vm_id: str,
    path: str,
    index: int,
    read_only: bool,
    run: vm_unit.Run | None = None,
    user: str = "",
    find: Callable[[], str] | None = None,
) -> int:
    """Root: virtiofsd for one of a machine's folders in a unit of its own, as the machines' user
    (vm_unit.machine_user), with the machine unit's protections. Returns its process id."""
    from backend.services import web_user

    run = run or vm_unit._run
    vm_id = vm_store.checked_vm_id(vm_id)
    index = _index(index)
    folder = checked_folder(path)
    prog = (find or program)()
    if not prog:
        raise ValueError(NOT_INSTALLED)
    unit = unit_of(vm_id, index)
    sock = socket_path(vm_id, index)
    # the last start's virtiofsd still waits for a QEMU that never came: it holds the socket
    run(["systemctl", "stop", unit], timeout=30)
    if not vm_unit.wait_unit_gone(unit, run):
        raise vm_unit.StillStopping(vm_unit.STILL_STOPPING)
    run(["systemctl", "reset-failed", unit], timeout=15)
    _drop_stale_socket(sock)
    user = user or vm_unit.machine_user()
    group = "root" if user == "root" else vm_unit.QEMU_GROUP_UMASK[0]
    ids = None if user == "root" else _ids(user, group)
    cmd = [
        "systemd-run",
        "--unit",
        unit,
        "--quiet",
        f"--uid={user}",
        f"--gid={group}",
        "-p",
        "KillMode=mixed",
        "-p",
        "StandardOutput=null",
        "-p",
        "StandardError=journal",
        "-p",
        "SupplementaryGroups=" + " ".join((*web_user.GROUPS, web_user.USER)),
        "-p",
        "LimitNOFILE=65536",
    ]
    if user != "root":
        named = [prog, folder, sock]
        for prop in (*HARDENING, f"UMask={vm_unit.QEMU_GROUP_UMASK[1]}", *vm_unit.data_props(named, sock)):
            cmd += ["-p", prop]
    sandbox = "namespace" if user == "root" else "none"
    done = run([*cmd, "--", *argv(prog, sock, folder, bool(read_only), sandbox, ids)], timeout=30)
    if done.returncode != 0:
        raise ValueError(f"The shared folder could not be started: {(done.stderr or done.stdout or '').strip()[:300]}")
    shown = run(["systemctl", "show", "-p", "MainPID", "--value", unit], timeout=15)
    try:
        return int((shown.stdout or "0").strip() or 0)
    except ValueError:
        return 0


def _ids(user: str, group: str) -> tuple[int, int]:
    import grp
    import pwd

    try:
        return pwd.getpwnam(user).pw_uid, grp.getgrnam(group).gr_gid
    except KeyError as e:
        raise ValueError(f"The machines' account {user}:{group} is not on this system.") from e


# --- the web process's side -----------------------------------------------------------------------
def _alive(proc: subprocess.Popen | None, pid: int) -> bool:
    if proc is not None:
        return proc.poll() is None
    return bool(pid) and os.path.exists(f"/proc/{pid}")


def _came_up(sock: str, proc: subprocess.Popen | None, pid: int, secs: float = UP_SECS) -> bool:
    deadline = time.monotonic() + secs
    while True:
        listening = False
        with contextlib.suppress(OSError):
            listening = stat.S_ISSOCK(os.stat(sock).st_mode)
        if listening:
            time.sleep(SETTLE_SECS)
            return _alive(proc, pid) or (proc is None and not pid)  # no pid to look at: the socket is all there is
        if not _alive(proc, pid) or time.monotonic() >= deadline:
            return False
        time.sleep(UP_POLL)


def _end_child(key: tuple[str, int]) -> None:
    proc = _CHILDREN.pop(key, None)
    if proc is not None and proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.send_signal(signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=3)


def _start_child(vm_id: str, index: int, folder: str, read_only: bool, sock: str) -> tuple[subprocess.Popen, int]:
    """Companion: virtiofsd as this process's child. As root in a container its namespaces are the
    container's (chroot keeps it in the folder); without root it runs as this user."""
    prog = program()
    if not prog:
        raise ValueError(NOT_INSTALLED)
    key = (vm_id, index)
    _end_child(key)
    _drop_stale_socket(sock)
    root = os.geteuid() == 0
    cmd = argv(
        prog,
        sock,
        checked_folder(folder),
        read_only,
        "chroot" if root else "none",
        None if root else (os.getuid(), os.getgid()),
    )
    log = vm_store.vm_file(vm_id, f"virtiofsd-{index}.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "ab") as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=err)  # noqa: S603
    _CHILDREN[key] = proc
    return proc, proc.pid


def start(vm_id: str, index: int, folder: str, read_only: bool, qemu_bin: str = "") -> str:
    """Starts virtiofsd for one of the machine's folders; its socket once it listens, or "" when it
    did not come up (this NAS can't, or it failed): the folder then goes over 9p for this run."""
    from backend import door
    from backend.logging_config import one_line

    if not host_supports(qemu_bin):
        logger.warning("[VM-%s] virtiofs is not available here; folder %s is shared over 9p.", vm_id, index + 1)
        return ""
    proc: subprocess.Popen | None = None
    try:
        sock = socket_path(vm_id, index)
        if vm_unit.in_units():
            pid = int(
                door.call("vm.virtiofs_start", vm_id=vm_id, path=folder, index=index, read_only=bool(read_only)) or 0
            )
        else:
            proc, pid = _start_child(vm_id, index, folder, read_only, sock)
    except (OSError, ValueError, RuntimeError) as e:  # door.DoorError is a RuntimeError
        logger.warning("[VM-%s] virtiofsd did not start for folder %s (%s); 9p instead.", vm_id, index + 1, one_line(e))
        return ""
    if _came_up(sock, proc, pid):
        return sock
    logger.warning("[VM-%s] virtiofsd for folder %s did not come up; 9p instead.", vm_id, index + 1)
    if proc is not None:
        _end_child((vm_id, index))
    _drop_stale_socket(sock)  # QEMU must not be handed a socket nobody listens on
    return ""


def qemu_args(index: int, sock: str, tag: str) -> list[str]:
    """The folder as a virtiofs device, its tag as the guest mounts it."""
    return [
        "-chardev",
        f"socket,id=vfs{index},path={sock}",
        "-device",
        f"vhost-user-fs-pci,queue-size=1024,chardev=vfs{index},tag={tag[:TAG_MAX]}",
    ]


def memory_args(cmd: list[str]) -> list[str]:
    """The guest's memory as a shared memfd, which virtiofsd maps: only for a machine with a virtiofs
    folder. Its size is the machine's own -m."""
    size = cmd[cmd.index("-m") + 1]
    return ["-object", f"memory-backend-memfd,id=kbmem,size={size}M,share=on", "-numa", "node,memdev=kbmem"]
