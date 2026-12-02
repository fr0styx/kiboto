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

import json
import logging
import os
import re
import socket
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
    "InaccessiblePaths=/var/lib/kiboto",
    "InaccessiblePaths=-/run/kiboto-door",
    "InaccessiblePaths=-/var/run/docker.sock",
    "InaccessiblePaths=-/run/docker.sock",
)


def vm_socket_dir(vm_id: str) -> str:
    """Returns a per-VM runtime directory for QMP, VNC, serial, and QGA sockets (0770 group-shared
    under /run/kiboto-vms when kiboto-vm and kiboto collaborate, or private 0700 in /tmp)."""
    if not _ID.fullmatch(str(vm_id or "")):
        raise ValueError("Invalid virtual machine id.")
    use_shared = os.path.isdir(VM_RUN_DIR) and os.access(VM_RUN_DIR, os.W_OK | os.X_OK)
    base = VM_RUN_DIR if use_shared else f"/tmp/kiboto-vms-{os.getuid()}"
    mode = 0o770 if use_shared else 0o700
    try:
        os.makedirs(base, mode=mode, exist_ok=True)
        base_real = os.path.realpath(base)
        path = os.path.realpath(os.path.join(base_real, vm_id))
        if not path.startswith(base_real.rstrip(os.sep) + os.sep):
            raise ValueError("Invalid virtual machine socket path.")
        os.makedirs(path, mode=mode, exist_ok=True)
        return path
    except OSError:
        return "/tmp"


Run = Callable[..., subprocess.CompletedProcess[str]]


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


def start_here(
    vm_id: str,
    argv: list[str],
    log_path: str,
    tpm: bool = False,
    run: Run | None = None,
    user: str = "",
    here: str = "",
    find: Callable[[str], str] | None = None,
) -> int:
    """Root: starts `argv` (QEMU, or swtpm for tpm) in the machine's own unit, as Kiboto's user.
    Returns its process id (0 when it did not start). Only those programs, only absolute paths."""
    run = run or _run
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
    groups = "kvm"
    if not user:
        import pwd

        from backend.services import web_user

        if web_user.is_on():
            try:
                pwd.getpwnam(VM_USER)
                user = VM_USER
            except KeyError:
                user = web_user.USER
        else:
            user = "root"
        groups = " ".join(web_user.GROUPS)
    here = here or CURRENT
    if tpm:
        # a vTPM left over from a start that failed after it (QEMU never connected) holds the name
        run(["systemctl", "stop", unit], timeout=30)
    run(["systemctl", "reset-failed", unit], timeout=15)  # the last run's end, kept for its exit status
    cmd = [
        "systemd-run",
        "--unit",
        unit,
        "--quiet",
        f"--uid={user}",
        f"--gid={user}",
        "-p",
        "KillMode=mixed",
        "-p",
        f"TimeoutStopSec={STOP_WAIT_SECS + 20}",
        "-p",
        "StandardOutput=null",
        # the log is opened by the unit's own shell, as Kiboto's user, never by systemd as root: the
        # machine's folder is that user's, and a link left there must not lead root to any file
        "-p",
        f"Environment=KB_LOG={log_path}",
        "-p",
        f"SupplementaryGroups={groups}",
    ]
    if user != "root":  # as root (Kiboto's own user turned off) QEMU still needs root's ways in
        for prop in HARDENING:
            cmd += ["-p", prop]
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
    done = run([*cmd, "--", "/bin/sh", "-c", 'exec "$@" 2>>"$KB_LOG"', "kiboto-vm", *argv], timeout=30)
    if done.returncode != 0:
        raise ValueError(f"The machine could not be started: {(done.stderr or done.stdout or '').strip()[:300]}")
    return main_pid(vm_id, tpm, run)


def main_pid(vm_id: str, tpm: bool = False, run: Run | None = None) -> int:
    done = (run or _run)(["systemctl", "show", "-p", "MainPID", "--value", unit_of(vm_id, tpm)], timeout=15)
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
    goes to qemu.log (swtpm.log) in the machine's folder."""
    from backend import door

    return int(door.call("vm.run_unit", vm_id=vm_id, argv=argv, tpm=tpm) or 0)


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
