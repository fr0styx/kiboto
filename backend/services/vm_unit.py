"""Each virtual machine as a service of its own on Kiboto OS (A15).

A machine's QEMU was a child of the web process, inside kiboto.service: every Kiboto update or
restart, and every crash, stopped every running machine (a Home Assistant VM went down with each
update). On Kiboto OS the root service now starts a machine in a systemd unit of its own,
kiboto-vm-<id>, running as Kiboto's own user (the rights the web process has, no more), and its
vTPM in kiboto-vm-<id>-tpm. Kiboto can stop, update and start again while the machines run on; it
finds them again by their process (qemu.pid, checked by its command line) and watches them as
before. When the machine itself shuts down, systemd stops each unit, and the unit's stop command
presses the machine's power button and waits, so the guest shuts down cleanly then too.

Elsewhere (Companion in a container) nothing changes: QEMU stays a child of the web process.
"""

import contextlib
import errno
import json
import logging
import os
import re
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

# Only the standard library at the top: the unit's stop command runs this file as a plain script,
# as Kiboto's user, at the machine's shutdown, where backend.config (which needs its data folder)
# can't be loaded. It failed so on the test machine and the guest was killed instead of shut down.
logger = logging.getLogger("Kiboto")

UNIT = "kiboto-vm-{}"
TPM_UNIT = "kiboto-vm-{}-tpm"
PROGRAMS = ("qemu-system-x86_64", "qemu-system-aarch64", "swtpm")
STOP_WAIT_SECS = 100
# the stop command runs whatever version is current then: a release folder named here would be
# pruned by later updates, and the guest killed instead of shut down
CURRENT = "/opt/kiboto/current"
_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
# where the root service looks for those programs itself: what the web process names is never run
PROGRAM_DIRS = ("/usr/bin", "/usr/local/bin", "/usr/sbin")
# the web service's own hardening (web_user.UNIT), for code that outlives it in these units
VM_RUN_DIR = "/run/kiboto-vms"
VM_USER = "kiboto-vm"
DATA = "/var/lib/kiboto"  # kiboto.service's data folder (web_user.DATA): hidden from the machine's unit

HARDENING = (
    "NoNewPrivileges=yes",
    "ProtectKernelModules=yes",
    "ProtectKernelTunables=yes",
    "ProtectControlGroups=yes",
    "RestrictSUIDSGID=yes",
    "LockPersonality=yes",
    "CapabilityBoundingSet=",
    "ProtectProc=invisible",
    "ProcSubset=pid",
    "InaccessiblePaths=-/run/kiboto-door",
    "InaccessiblePaths=-/var/run/docker.sock",
    "InaccessiblePaths=-/run/docker.sock",
)
# what the units make. The vTPM's state is the web user's to read (a clone, a backup, a test start
# copies it): group kiboto, 0660 (swtpm's own default was 0640, kiboto-vm's own group, and Kiboto
# could not read it). QEMU's files in a folder shared with the machine (9p) are the household's to
# change over the network: group users, umask 0002, as for scripts (user_scripts_door).
TPM_GROUP_UMASK = ("", "0007")  # "": the web user's own group
QEMU_GROUP_UMASK = ("users", "0002")
_CPUS = re.compile(r"[0-9]{1,4}")
# a unit Force off just ended still runs its stop command for a moment: systemd keeps its name until
# it is inactive (or failed), and a start in that moment was refused with "already loaded"
UNIT_GONE_SECS = 10.0
UNIT_GONE_POLL = 0.2
_BUSY_STATES = ("active", "activating", "deactivating", "reloading")
STILL_STOPPING = "The machine is still stopping from its last run. Start it again in a few seconds."


class StillStopping(ValueError):
    """The machine's unit from its last run did not go within UNIT_GONE_SECS."""


def valid_vm_id(vm_id: str) -> bool:
    """Only a single VM identifier may be used to name a monitor socket."""
    return isinstance(vm_id, str) and _ID.fullmatch(vm_id) is not None


def vm_socket_dir(vm_id: str) -> str:
    """Returns a per-VM runtime directory for QMP, VNC, serial, and QGA sockets (2770 group-shared
    under /run/kiboto-vms when kiboto-vm and kiboto collaborate, or private 0700 in /tmp)."""
    if not valid_vm_id(vm_id):
        raise ValueError("Invalid virtual machine id.")
    use_shared = os.path.isdir(VM_RUN_DIR) and os.access(VM_RUN_DIR, os.W_OK | os.X_OK)
    base = VM_RUN_DIR if use_shared else _tmp_base()
    path = base
    try:
        os.makedirs(base, mode=0o770 if use_shared else 0o700, exist_ok=True)
        base_real = os.path.realpath(base)
        path = os.path.realpath(os.path.join(base_real, vm_id))
        if not path.startswith(base_real.rstrip(os.sep) + os.sep):
            raise ValueError("Invalid virtual machine socket path.")
        if use_shared:
            _make_shared(path)
        else:
            os.makedirs(path, mode=0o700, exist_ok=True)
            _own_mode(path, 0o700)
        return path
    except OSError as e:
        # console and monitor then fail for QEMU in its own unit (kiboto-vm cannot reach the web
        # user's /tmp): said, not hidden
        from backend.logging_config import one_line

        logger.warning(
            "[VM-%s] sockets go to /tmp: %s could not be made (%s)", one_line(vm_id), one_line(path), one_line(e)
        )
        return "/tmp"


def _tmp_base() -> str:
    return f"/tmp/kiboto-vms-{os.getuid()}"


def drop_socket_dir(vm_id: str) -> bool:
    """A deleted machine's (or a finished test start's) socket folder, once it is empty (rmdir alone):
    nothing else took them away, and /run/kiboto-vms filled with empty folders. True when none is left."""
    if not _ID.fullmatch(str(vm_id or "")):
        return False
    gone = True
    from backend.fsutil import child_path
    from backend.logging_config import one_line

    for base in (VM_RUN_DIR, _tmp_base()):
        try:
            target = child_path(os.path.realpath(base), vm_id)
            os.rmdir(target)
        except (FileNotFoundError, ValueError):
            continue
        except OSError as e:  # a socket QEMU left, or not ours to remove: it stays
            logger.debug("[VM-%s] its socket folder in %s stays: %s", one_line(vm_id), base, one_line(e))
            gone = False
    return gone


SHARED_MODE = 0o770
_UMASK_LOCK = threading.Lock()


def shared_mode_ok(mode: int, parent_mode: int) -> bool:
    """A machine's socket folder is right when its group may use it and it has the set-group-id bit
    whenever its parent (VM_RUN_DIR, 2770 from tmpfiles) has it: Linux hands that bit on to a
    folder made in it, and through it the web user's group to the sockets QEMU makes."""
    want = SHARED_MODE | (parent_mode & stat.S_ISGID)
    return stat.S_ISDIR(mode) and (mode & want) == want


def _make_shared(path: str, again: bool = True) -> None:
    """The machine's folder under VM_RUN_DIR, for QEMU (kiboto-vm, in the web user's group) to make
    its sockets in. Under kiboto.service's RestrictSUIDSGID=yes every chmod whose mode has the
    set-group-id bit is refused (EPERM), and one without it clears the bit the folder inherited:
    the folder gets its rights when it is made, under a umask that lets the group in, and is never
    changed after. A folder of ours left wrong by an earlier Kiboto (2750) is made again when it is
    empty; anything else is an OSError (the caller falls back to /tmp and says so)."""
    with _UMASK_LOCK:
        old = os.umask(0o007)
        try:
            with contextlib.suppress(FileExistsError):  # made before: its rights are checked below
                os.mkdir(path, SHARED_MODE)
        finally:
            os.umask(old)
    st = os.lstat(path)
    if shared_mode_ok(st.st_mode, os.stat(os.path.dirname(path)).st_mode):
        return
    if again and stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid():
        os.rmdir(path)  # OSError when something is still in it
        _make_shared(path, again=False)
        return
    raise PermissionError(errno.EACCES, f"not group-shared ({oct(st.st_mode & 0o7777)})", path)


def _own_mode(path: str, mode: int) -> None:
    """makedirs' mode passes through the umask (0770 came out 0750, and QEMU as kiboto-vm, only in
    the group, could not make its sockets): the folder gets its mode when it is ours, never through
    a link."""
    st = os.lstat(path)
    if st.st_uid == os.getuid() and not os.path.islink(path) and (st.st_mode & 0o7777) != mode:
        os.chmod(path, mode)


Run = Callable[..., subprocess.CompletedProcess[str]]


def named_paths(argv: list[str]) -> list[str]:
    """The absolute paths QEMU's (or swtpm's) arguments name: whole arguments, and the values in
    their comma-separated options (file=..., dir=..., path=...)."""
    found: list[str] = []
    for arg in argv[1:]:
        for part in str(arg).split(","):
            value = part.split("=", 1)[1] if "=" in part else part
            if value.startswith("/") and value not in found:
                found.append(value)
    return found


def data_binds(argv: list[str], log_path: str, data: str = "") -> list[str]:
    """The machine's own folders inside Kiboto's data folder (<data>/vms/<id>, the ISO folder), for
    machines kept there (no pool, or kept there before one came). The rest of the data folder
    (users, keys, settings) stays out of the unit: only these are bound into it. Root resolves
    each path itself, and only folders right below <data>/vms count."""
    real_data = os.path.realpath(data or DATA)
    vms = os.path.join(real_data, "vms")
    binds: list[str] = []
    for named in [log_path, *named_paths(argv)]:
        real = os.path.realpath(named)
        rest = os.path.relpath(real, vms)
        if rest in (".", "") or rest.startswith(".."):
            continue
        folder = os.path.join(vms, rest.split(os.sep)[0])
        # BindPaths= splits on spaces and colons: such a folder is not bound (and so not reachable)
        if os.path.isdir(folder) and folder not in binds and not any(c.isspace() or c == ":" for c in folder):
            binds.append(folder)
    return binds


def data_props(argv: list[str], log_path: str, data: str = "") -> list[str]:
    """systemd properties that hide Kiboto's data folder from the machine's unit, all but the
    machine's own folders in it: a machine kept in the data folder could not reach its own disk
    or log with the whole folder hidden, and never started."""
    binds = data_binds(argv, log_path, data)
    real_data = os.path.realpath(data or DATA)
    if not binds:
        return [f"InaccessiblePaths=-{real_data}"]
    return [f"TemporaryFileSystem={real_data}:ro", "BindPaths=" + " ".join(binds)]


def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603


def loopback_closed(resolv: str = "/etc/resolv.conf") -> list[str]:
    """The machine's process reaches nothing on loopback (C3-1): with private networking libslirp
    turns the guest's 10.0.2.2 into the host's 127.0.0.1, where Kiboto (trusted there as a
    proxy) and the loopback-only file services listen. A local resolver the host's DNS goes
    through (systemd-resolved's 127.0.0.53) stays reachable, or the guest's names stop working."""
    props = ["IPAddressDeny=localhost"]
    try:
        with open(resolv, encoding="utf-8") as f:
            local = sorted(
                {
                    p[1]
                    for p in (ln.split() for ln in f)
                    if len(p) > 1 and p[0] == "nameserver" and p[1].startswith("127.")
                }
            )
    except OSError:
        local = []
    if local:
        props.append("IPAddressAllow=" + " ".join(local))
    return props


def in_units() -> bool:
    """Machines get units of their own: on Kiboto OS, where the root service can start them."""
    from backend import door, runtime

    return runtime.native() and door.available()


def stop_socket(vm_id: str) -> str:
    """The machine's second monitor, for the unit's stop command alone (Kiboto holds the first)."""
    return os.path.join(vm_socket_dir(vm_id), f"{vm_id}-qmp-stop.sock")


def unit_of(vm_id: str, tpm: bool = False) -> str:
    if not _ID.fullmatch(str(vm_id or "")):
        raise ValueError("Invalid virtual machine id.")
    return (TPM_UNIT if tpm else UNIT).format(vm_id)


# --- the root service's side ---------------------------------------------------------------------
def program(name: str, dirs: tuple[str, ...] = PROGRAM_DIRS) -> str:
    """The system's own copy of QEMU or swtpm: a file owned by root that nobody else can change."""
    if name not in PROGRAMS:
        raise ValueError("Only QEMU or swtpm starts in a virtual machine's unit.")
    for d in dirs:
        path = os.path.realpath(os.path.join(d, name))
        try:
            st = os.stat(path)
        except OSError:
            continue
        if os.path.isfile(path) and st.st_uid == 0 and not st.st_mode & 0o022:
            return path
    raise ValueError(f"{name} is not installed.")


def machine_user() -> str:
    """The account a machine's unit runs QEMU as: its own (kiboto-vm) when Kiboto runs as its own
    user and that account is there, else Kiboto's user; root where Kiboto runs as root."""
    import pwd

    from backend.services import web_user

    if not web_user.is_on():
        return "root"
    try:
        pwd.getpwnam(VM_USER)
    except KeyError:
        return web_user.USER
    return VM_USER


def wait_unit_gone(
    unit: str,
    run: Run,
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], object] = time.sleep,
    secs: float = UNIT_GONE_SECS,
) -> bool:
    """Root: waits until the unit is no longer active or on its way down (inactive, failed, or not
    known); False when it is still there after `secs`."""
    deadline = clock() + secs
    while True:
        done = run(["systemctl", "show", "-p", "ActiveState", "--value", unit], timeout=15)
        if done.returncode != 0 or (done.stdout or "").strip() not in _BUSY_STATES:
            return True
        if clock() >= deadline:
            return False
        pause(UNIT_GONE_POLL)


# The unit's shell opens the log as Kiboto's user and runs the program with its errors in it. A log it
# cannot open (a folder hidden from the unit, or not there) is said in the journal and the program
# runs without it: before, the shell ended at once (exit 2) and every machine "exited immediately".
# The try is in a subshell: a failed redirection of a special builtin ends a POSIX shell.
LOG_SHELL = (
    'if ( : >>"$KB_LOG" ) 2>/dev/null; then exec "$@" 2>>"$KB_LOG"; fi; '
    'echo "kiboto-vm: the log $KB_LOG cannot be written; the machine runs without it" >&2; exec "$@"'
)


def start_here(
    vm_id: str,
    argv: list[str],
    log_path: str,
    tpm: bool = False,
    run: Run | None = None,
    user: str = "",
    here: str = "",
    find: Callable[[str], str] | None = None,
    cpus: str = "",
    clock: Callable[[], float] = time.monotonic,
    pause: Callable[[float], object] = time.sleep,
) -> int:
    """Root: starts `argv` (QEMU, or swtpm for tpm) in the machine's own unit, as Kiboto's user.
    Returns its process id (0 when it did not start). Only those programs, only absolute paths.
    `cpus` ("2,3"): the processors the machine is kept to (CPUAffinity=; taskset can't start here).
    A unit of the last run still on its way down is waited for (StillStopping when it stays)."""
    run = run or _run
    affinity = cpu_affinity(cpus)
    unit = unit_of(vm_id, tpm)
    if not argv or not os.path.isabs(argv[0]) or os.path.basename(argv[0]) not in PROGRAMS:
        raise ValueError("Only QEMU or swtpm starts in a virtual machine's unit.")
    argv = [(find or program)(os.path.basename(argv[0])), *argv[1:]]
    if len(argv) > 512 or not all(isinstance(a, str) and "\x00" not in a and len(a) < 4096 for a in argv):
        raise ValueError("Invalid arguments for a virtual machine.")
    if (os.path.basename(argv[0]) == "swtpm") != tpm:
        raise ValueError("The vTPM unit runs swtpm, the machine's unit runs QEMU.")
    if not os.path.isabs(log_path) or "\n" in log_path:
        raise ValueError("Invalid log path.")
    from backend.services import web_user

    groups = "kvm"
    if not user:
        user = machine_user()
        groups = " ".join((*web_user.GROUPS, web_user.USER))
    group, umask = TPM_GROUP_UMASK if tpm else QEMU_GROUP_UMASK
    group = "root" if user == "root" else group or web_user.USER
    here = here or CURRENT
    if tpm:
        # a vTPM left over from a start that failed after it (QEMU never connected) holds the name
        run(["systemctl", "stop", unit], timeout=30)
        if user != "root":  # state an earlier swtpm made 0640 in its own group: Kiboto's to read too
            share_tpm_state_here(os.path.join(os.path.dirname(log_path), "tpm"), user)
    if not wait_unit_gone(unit, run, clock, pause):
        raise StillStopping(STILL_STOPPING)
    run(["systemctl", "reset-failed", unit], timeout=15)  # the last run's end, kept for its exit status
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
        f"TimeoutStopSec={STOP_WAIT_SECS + 20}",
        "-p",
        "StandardOutput=null",
        "-p",
        "StandardError=journal",  # only the shell's own word that the log could not be opened (LOG_SHELL)
        # the log is opened by the unit's own shell, as Kiboto's user, never by systemd as root: the
        # machine's folder is that user's, and a link left there must not lead root to any file
        "-p",
        f"Environment=KB_LOG={log_path}",
        "-p",
        f"SupplementaryGroups={groups}",
    ]
    if user != "root":  # as root (Kiboto's own user turned off) QEMU still needs root's ways in
        for prop in (*HARDENING, f"UMask={umask}", *data_props(argv, log_path)):
            cmd += ["-p", prop]
    if affinity and not tpm:
        cmd += ["-p", affinity]
    if not tpm:
        # the machine's power button, pressed when systemd stops the unit (the machine shuts down);
        # the user's own groups (kvm among them) come with --uid
        cmd += ["-p", f"ExecStop={here}/venv/bin/python -I {here}/backend/services/vm_unit.py stop {vm_id} $MAINPID"]
        cmd += ["-p", f"WorkingDirectory={here}"]
        if "-tpmdev" in argv:
            # stopped before its vTPM at the machine's shutdown: the guest shuts down with its TPM
            cmd += ["-p", f"After={unit_of(vm_id, tpm=True)}.service"]
        if any(a.startswith("vfio-pci,") for a in argv):
            cmd += ["-p", "LimitMEMLOCK=infinity"]  # a PCI device pins all of the guest's memory
        cmd += [arg for prop in loopback_closed() for arg in ("-p", prop)]
    done = run([*cmd, "--", "/bin/sh", "-c", LOG_SHELL, "kiboto-vm", *argv], timeout=30)
    if done.returncode != 0:
        raise ValueError(f"The machine could not be started: {(done.stderr or done.stdout or '').strip()[:300]}")
    return main_pid(vm_id, tpm, run)


def cpu_affinity(cpus: str, count: int = 0) -> str:
    """CPUAffinity= for a machine's unit from "2,3": only this host's processors; "" for none."""
    if not cpus:
        return ""
    count = count or os.cpu_count() or 1
    nums = str(cpus).split(",")
    if len(nums) > count or not all(_CPUS.fullmatch(n) and int(n) < count for n in nums):
        raise ValueError("The processor cores chosen for the machine are not this computer's.")
    return "CPUAffinity=" + " ".join(str(n) for n in sorted({int(n) for n in nums}))


def share_tpm_state_here(tpm_dir: str, user: str = VM_USER, group: str = "") -> int:
    """Root: the vTPM's state files the machines' user owns get the web user's group, with read and
    write for it (swtpm made them 0640 in its own group before; Kiboto could not copy them for a
    clone, a backup or a test start). Only regular files right in the folder, owned by that user,
    never through a link. How many were changed."""
    import grp
    import pwd

    from backend.services import web_user

    try:
        uid, gid = pwd.getpwnam(user).pw_uid, grp.getgrnam(group or web_user.USER).gr_gid
        dfd = os.open(tpm_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except (KeyError, OSError):
        return 0
    changed = 0
    try:
        for name in os.listdir(dfd):
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
            except OSError:
                continue  # a link, a socket
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_uid != uid:
                    continue
                if st.st_gid != gid or (st.st_mode & 0o060) != 0o060:
                    os.fchown(fd, -1, gid)
                    os.fchmod(fd, (st.st_mode & 0o777) | 0o060)
                    changed += 1
            finally:
                os.close(fd)
    finally:
        os.close(dfd)
    return changed


def share_tpm_state(vm_id: str) -> None:
    """The web side: before Kiboto copies a machine's vTPM state, through the root service."""
    if os.getuid() == 0 or not in_units():
        return
    from backend import door

    try:
        door.call("vm.tpm_share", vm_id=vm_id)
    except (OSError, door.DoorError) as e:
        logger.warning("[VM-%s] the vTPM's state could not be made readable: %s", vm_id, e)


def process_start_ticks(pid: int) -> int | None:
    """Linux /proc field 22. The command name in parentheses can itself contain spaces and ')'."""
    try:
        with open(f"/proc/{int(pid)}/stat", "rb") as f:
            return int(f.read().rsplit(b")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def end_run_here(
    vm_id: str, force: bool, pid: int, start_ticks: int, deadline_ns: int, gone: Callable[[], bool]
) -> bool:
    """Root: a delayed shutdown request must never end the next occupant of the unit."""
    remaining = deadline_ns - time.monotonic_ns()
    if not valid_vm_id(vm_id) or not 1 < pid <= 2**31 - 1 or start_ticks <= 0:
        raise ValueError("Invalid virtual machine process.")
    if not 0 < remaining <= 15_000_000_000 or gone():
        raise ValueError("The machine shutdown request expired.")
    if not hasattr(os, "pidfd_open") or not hasattr(signal, "pidfd_send_signal"):
        raise ValueError("Cannot signal this machine safely.")
    # Pin before checking membership. Even PID reuse between the check and the
    # signal cannot redirect a pidfd. Never fall back to systemctl kill by name.
    fd = os.pidfd_open(pid)
    try:
        if main_pid(vm_id, timeout=remaining / 1e9) != pid or process_start_ticks(pid) != start_ticks:
            raise ValueError("The machine's original process could not be verified.")
        if gone() or time.monotonic_ns() >= deadline_ns:
            raise ValueError("The machine shutdown request expired.")
        signal.pidfd_send_signal(fd, signal.SIGKILL if force else signal.SIGTERM)
    finally:
        os.close(fd)
    return True


def end_here(vm_id: str, force: bool, run: Run | None = None) -> bool:
    """Root: ends the machine's process in its own unit (Force off, or after a shutdown that was not
    heard). The web user cannot signal it: it runs as the machines' own user. SIGKILL for force,
    else SIGTERM; never the unit's stop command (its power button waits up to STOP_WAIT_SECS)."""
    sig = "SIGKILL" if force else "SIGTERM"
    run = run or _run
    unit = f"{unit_of(vm_id)}.service"
    done = run(["systemctl", "kill", f"--signal={sig}", unit], timeout=15)
    if done.returncode != 0:
        raise ValueError(f"The machine could not be ended: {(done.stderr or done.stdout or '').strip()[:300]}")
    # Force off leaves the unit "failed" (killed by a signal): every machine turned off was listed as a
    # failed unit of the system until its next start. Nothing is lost: a forced end has no exit status
    # worth keeping, and the next start clears it the same way.
    if force and wait_unit_gone(unit, run):
        run(["systemctl", "reset-failed", unit], timeout=15)
    return True


def end(vm_id: str, force: bool) -> None:
    """The web process's side of end_here, through the root service."""
    from backend import door

    door.call("vm.end_unit", vm_id=vm_id, force=bool(force))


def forget_here(vm_id: str, run: Run | None = None) -> bool:
    """Root: a deleted machine's units leave the system's list of failed units. A machine whose
    process failed (or that was killed) keeps a "failed" unit until its next start, and a deleted
    machine never starts again, so kiboto-vm-<id> stayed failed for good (vmfixh). Its vTPM unit too.
    A unit the system no longer knows answers non-zero: nothing to clear then. Never stops a unit."""
    run = run or _run
    for tpm in (False, True):
        run(["systemctl", "reset-failed", f"{unit_of(vm_id, tpm)}.service"], timeout=15)
    return True


def forget(vm_id: str) -> None:
    """The web process's side of forget_here, through the root service (only where machines get
    units of their own; elsewhere there is nothing to clear). A refusal is logged, never raised:
    the machine is deleted either way."""
    if not in_units():
        return
    from backend import door

    try:
        door.call("vm.forget_unit", vm_id=vm_id)
    except (OSError, ValueError, RuntimeError) as e:  # door.DoorError is a RuntimeError
        from backend.logging_config import one_line

        logger.warning("[VM-%s] its failed unit could not be cleared: %s", one_line(vm_id), one_line(e))


def main_pid(vm_id: str, tpm: bool = False, run: Run | None = None, *, timeout: float = 15) -> int:
    done = (run or _run)(["systemctl", "show", "-p", "MainPID", "--value", unit_of(vm_id, tpm)], timeout=timeout)
    if done.returncode:
        return 0
    try:
        return int((done.stdout or "0").strip() or 0)
    except ValueError:
        return 0


def exit_status(vm_id: str, run: Run | None = None, pid: int = 0) -> int | None:
    """How the machine's process ended, as Popen says it: the code, or minus the signal. None when
    the unit has run again since `pid` (a new start): that end is not known any more."""
    done = (run or _run)(
        ["systemctl", "show", "-p", "ExecMainCode", "-p", "ExecMainStatus", "-p", "ExecMainPID", unit_of(vm_id)],
        timeout=15,
    )
    vals = dict(line.split("=", 1) for line in (done.stdout or "").splitlines() if "=" in line)
    if pid and vals.get("ExecMainPID") not in (None, "", "0", str(pid)):
        return None
    try:
        status = int(vals.get("ExecMainStatus") or 0)
    except ValueError:
        return None
    # ExecMainCode: 1 exited, 2 killed, 3 dumped (systemd's CLD_* codes)
    return -status if vals.get("ExecMainCode") in ("2", "3") else status


# --- the web process's side -----------------------------------------------------------------------
def launch(vm_id: str, argv: list[str], tpm: bool = False) -> int:
    """Starts the machine (or its vTPM) through the root service; its process id. Its error output
    goes to qemu.log (swtpm.log) in the machine's folder. A `taskset -c 2,3` in front (a machine
    kept to chosen processors) becomes the unit's CPUAffinity=: the unit starts only QEMU."""
    from backend import door
    from backend.services import vm_store

    cpus = ""
    if len(argv) > 3 and os.path.basename(argv[0]) == "taskset" and argv[1] == "-c":
        cpus, argv = argv[2], argv[3:]
    log = vm_store.vm_file(vm_id, "swtpm.log" if tpm else "qemu.log")
    if os.getuid() != 0:  # root's files are root's to share; only the web user's own are changed
        named = named_paths(argv)
        # the vTPM's state as a clone or a restore wrote it: the machine's user writes it too
        inside = [f for d in named if tpm for f in _files_in(d)]
        let_machine_write(os.path.dirname(log), [log, *named, *inside], owner=os.getuid())
    return int(door.call("vm.run_unit", vm_id=vm_id, argv=argv, tpm=tpm, cpus=cpus) or 0)


def _files_in(folder: str) -> list[str]:
    try:
        return [os.path.join(folder, n) for n in os.listdir(folder)] if os.path.isdir(folder) else []
    except OSError:
        return []


def _shares_group(path: str, st: os.stat_result) -> bool:
    """The machine's user reaches `path` through its group bits: an access list (where chmod's
    group bits are the list's mask) or the web user's own group (kiboto-vm is in it)."""
    if st.st_gid == os.getgid():
        return True
    getxattr = getattr(os, "getxattr", None)
    if getxattr is None:
        return False
    try:
        return bool(getxattr(path, "system.posix_acl_access", follow_symlinks=False))
    except OSError:
        return False


def let_machine_write(vm_dir: str, paths: list[str], owner: int) -> list[str]:
    """The machine's folder and the files in it that QEMU writes, group-writable before it starts.
    QEMU runs as its own user (kiboto-vm), let in by group or by the folder's access list; but
    qemu-img makes disks and the UEFI variables 0644, which under an access list sets its mask to
    r--: the machine could read its disk and not write it. Only files of `owner` (the web user),
    only in the machine's folder, never through a link. Returns what was changed."""
    if not vm_dir:
        return []
    folder = os.path.realpath(vm_dir)
    changed: list[str] = []
    for path in [vm_dir, *paths]:
        real = os.path.realpath(path)
        if real != folder and not real.startswith(folder + os.sep):
            continue
        try:
            st = os.lstat(real)
        except OSError:
            continue
        want = 0o070 if os.path.isdir(real) else 0o060
        if st.st_uid != owner or os.path.islink(real) or (st.st_mode & want) == want:
            continue
        if not _shares_group(real, st):
            continue
        try:
            os.chmod(real, (st.st_mode & 0o7777) | want)
            changed.append(real)
        except OSError:
            logger.debug("[VM] %s could not be made writable for the machine", real, exc_info=True)
    return changed


def watch(vm_id: str, pid: int, log_path: str, on_end: Callable[[int | None], None]) -> threading.Thread:
    """Waits for the machine's process to end (it is not our child: /proc says when), then hands
    on its exit status from systemd."""

    def wait() -> None:
        while os.path.exists(f"/proc/{pid}"):
            time.sleep(1.0)
        time.sleep(0.5)  # systemd writes the status down as the process goes
        try:
            on_end(exit_status(vm_id, pid=pid))
        except (OSError, ValueError, subprocess.SubprocessError):
            logger.debug("[VM-%s] how the machine ended could not be read", vm_id, exc_info=True)

    t = threading.Thread(target=wait, daemon=True, name=f"vm-unit-{vm_id}")
    t.start()
    return t


# --- the unit's stop command ---------------------------------------------------------------------
def _qmp(sock_path: str, *commands: str, timeout: float = 3.0) -> bool:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(sock_path)
            s.recv(65536)  # the greeting
            for cmd in ("qmp_capabilities", *commands):
                s.sendall(json.dumps({"execute": cmd}).encode() + b"\n")
                s.recv(65536)
        return True
    except OSError:
        return False


def stop(vm_id: str, pid: int, wait_secs: float = STOP_WAIT_SECS) -> int:
    """systemd stops the unit (the machine shuts down, or Stop for good): the power button first,
    then a wait for the guest; what is left after it, systemd ends."""
    if not _ID.fullmatch(vm_id):
        return 2
    if _qmp(stop_socket(vm_id), "cont", "system_powerdown"):  # a paused machine hears nothing
        deadline = time.monotonic() + wait_secs
        while pid and os.path.exists(f"/proc/{pid}") and time.monotonic() < deadline:
            time.sleep(1.0)
    return 0


def main(argv: list[str]) -> int:
    if len(argv) in (3, 4) and argv[1] == "stop":
        pid = argv[3] if len(argv) == 4 else "0"
        return stop(argv[2], int(pid) if pid.isdigit() else 0)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
