"""
QEMU process lifecycle: building the command line, starting and stopping VMs,
QMP, and keeping vms.json in step with the processes that are actually running.

Split out of backend/api/vms.py (ARC-01); the API re-exports these names.
"""

import asyncio
import contextlib
import functools
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.request
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import DATA_DIR, HOST_PROC, POOL_PATH, VM_ISO_DIR, logger
from backend.confirmations import require_confirmation
from backend.fsutil import READ_JSON_MAX, atomic_write_json, read_json, read_small_file, resolve_within
from backend.ignored_errors import ignored
from backend.services import (
    pool_places,
    vm_balloon,
    vm_gpu,
    vm_guest,
    vm_host,
    vm_hyperv,
    vm_names,
    vm_net,
    vm_nics,
    vm_passthrough,
    vm_spice,
    vm_stats,
    vm_store,
    vm_tap,
    vm_unattend,
    vm_unit,
    vm_usb,
    vm_view,
)
from backend.services.vm_engine import QmpEngine
from backend.settings import test_mode
from backend.state import Z_STATE, add_event, event_text

VMS_LOCK = threading.RLock()  # one writer of the machine list at a time (SET-07)
SHUTDOWN_GRACE = 120  # seconds a machine gets to shut down before "Turn off now" is offered
# a start counts as one from its disks only once the machine has run this long: then its old copies
# (a move) or the disk as it was ("Free N GB") may be removed, and it never gets a new empty disk
RAN_LONG_ENOUGH = 60
ALIVE_STATES = ("running", "paused", "shutting_down")
TEST_PID = 99999  # the stand-in machine of the tests


def locked(fn):
    """For the short routes that read the list, change it and write it back."""

    @functools.wraps(fn)
    def inner(*args, **kwargs):
        with VMS_LOCK:
            return fn(*args, **kwargs)

    return inner


def _pid_is_machine(pid: int, vm_id: str) -> bool | None:
    """True when that process is this machine's engine. A number left in a file by an earlier run
    of Kiboto can belong to any process by now: trusting it showed a machine as running with
    nothing behind it, kept it out of the automatic start, and let Stop or Delete signal an
    unrelated process (SET-07). None means the identity could not be verified. Never signal
    that PID or consider the guest stopped on an inspection failure."""
    if test_mode() and pid == TEST_PID:
        return True
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            raw = f.read()
    except (FileNotFoundError, ProcessLookupError):
        return False
    except OSError as e:
        logger.warning("[VM-%s] could not verify process identity: %s", vm_id, e)
        return None

    # The socket directory can change after launch (for example, a permissions
    # fallback). A matching name alone cannot authorize a signal or prove exit.
    if f"/{vm_id}-qmp.sock".encode() not in raw:
        return False
    try:
        path = _qmp_socket_path(vm_id)
    except (OSError, ValueError) as e:
        logger.warning("[VM-%s] could not verify monitor path: %s", vm_id, e)
        return None
    # Only Kiboto's monitor option (or the older -qmp form) identifies the
    # machine. Another argument could name the same socket as ordinary data.
    argv = raw.split(b"\0")
    if os.path.basename(argv[0]) not in (b"qemu-system-x86_64", b"qemu-system-aarch64"):
        return None
    options = set(zip(argv, argv[1:], strict=False))
    for socket_path in (path.encode(), f"/tmp/{vm_id}-qmp.sock".encode()):
        device = b"socket,id=qmp0,path=" + socket_path + b",server=on,wait=off"
        if (b"-chardev", device) in options and (b"-mon", b"chardev=qmp0,mode=control") in options:
            return True
        for mode in (b",server,nowait", b",server=on,wait=off"):
            if (b"-qmp", b"unix:" + socket_path + mode) in options:
                return True
    return None


def _read_machine_pid(path: str) -> int:
    """A truncated or malformed PID is inconclusive, never an exit or a signal target."""
    with open(path, encoding="ascii") as f:
        raw = f.read().strip()
    if not raw.isdecimal() or int(raw) <= 0:
        raise ValueError("invalid machine PID")
    return int(raw)


def _is_qemu_process_alive(vm_id: str, *, read_only: bool = False) -> bool:
    """Check the process. A timed probe may outlive this run and must never clean it up."""
    try:
        vm_id = vm_store.checked_vm_id(vm_id)
    except ValueError:
        return False
    entry = vm_store._RUNNING_QEMU_PROCS.get(vm_id)
    if entry:
        proc = entry.get("proc")
        if proc:
            if proc.poll() is None:
                return True
            if not read_only and vm_store._RUNNING_QEMU_PROCS.get(vm_id) is entry:
                vm_store._RUNNING_QEMU_PROCS.pop(vm_id, None)
            return False
        pid = entry.get("pid")
        if pid:
            if _pid_is_machine(pid, vm_id) is not False:
                return True
            if read_only:
                return False  # confirmed absent; leave watcher bookkeeping to normal reconciliation
            if entry.get("unit") and not entry.get("ended"):
                # its watcher has not written down how it ended yet (A15): not stopped until then
                gone = entry.setdefault("gone_at", time.monotonic())
                if time.monotonic() - gone < UNIT_END_WAIT:
                    return True
            if vm_store._RUNNING_QEMU_PROCS.get(vm_id) is entry:
                vm_store._RUNNING_QEMU_PROCS.pop(vm_id, None)
            return False

    pid_file = vm_store.vm_file(vm_id, "qemu.pid")
    try:
        pid = _read_machine_pid(pid_file)
    except FileNotFoundError:
        return False
    except (OSError, ValueError) as e:
        logger.warning("[VM-%s] could not read the PID file: %s", vm_id, e)
        return True
    if _pid_is_machine(pid, vm_id) is not False:
        return True
    if not read_only:
        with contextlib.suppress(OSError, ValueError):
            if _read_machine_pid(pid_file) == pid and vm_id not in vm_store._RUNNING_QEMU_PROCS:
                os.remove(pid_file)
    return False


_QMP_EVENT_LOG = {
    "SHUTDOWN": ("info", "VM Shut Down", "VM '{name}' shut down ({reason}).", "vm_guest_shutdown"),
    "RESET": ("info", "VM Reset", "VM '{name}' was reset.", "vm_reset"),
    "GUEST_PANICKED": (
        "warning",
        "VM Guest Crashed",
        "The guest OS in VM '{name}' crashed (kernel panic or BSOD).",
        "vm_guest_crashed",
    ),
}


def _on_qmp_event(vm_id: str, event: str, data: dict[str, Any]) -> None:
    """Logs notable QEMU events to the system event log."""
    vm_usb.on_qmp_event(vm_id, event, data)  # a USB device taken away (ADR 0014)
    spec = _QMP_EVENT_LOG.get(event)
    if not spec or vm_id.startswith("kbtest-"):  # a backup's hidden test start says nothing here
        return
    if event == "SHUTDOWN" and not data.get("guest", False):
        return  # host-initiated stops are already logged by the action that caused them
    name = next((v.get("name") for v in _load_vms() if v.get("id") == vm_id), None) or vm_id
    level, title, message, key = spec
    reason = str(data.get("reason") or "guest")
    add_event(level, title, message.format(name=name, reason=reason), event_text(key, name=name, reason=reason))


def is_machine_running(vm_id: str) -> bool:
    """True while the machine's process lives (running or paused)."""
    return _is_qemu_process_alive(vm_id)


def _qmp_socket_path(vm_id: str) -> str:
    return os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-qmp.sock")


_QMP_ENGINE = QmpEngine(_qmp_socket_path, on_event=_on_qmp_event)


def _qmp_command(
    vm_id: str,
    command: str,
    arguments: dict[str, Any] | None = None,
    timeout: float = 2.5,
    *,
    deadline: float | None = None,
) -> dict[str, Any]:
    """
    Executes a QMP (QEMU Machine Protocol) command over the VM's persistent
    monitor connection (backend/services/vm_engine.py). Returns QEMU's reply,
    {"return": ...} or {"error": ...}.
    """
    if deadline is not None:
        return _QMP_ENGINE.execute(vm_id, command, arguments, timeout, deadline=deadline)
    return _QMP_ENGINE.execute(vm_id, command, arguments, timeout)


def tap_name(vm_id: str, index: int = 0) -> str:
    """The tap device the host door makes for a machine's adapter on a bridge (ADR 0006)."""
    return vm_tap.tap_name(vm_id, index)


def _own_tap(vm_id: str, bridge: str, index: int, vlan: int) -> str:
    """As root (Companion): a VLAN adapter's tap, made here (qemu-bridge-helper knows no VLANs)."""
    try:
        vm_tap.make(tap_name(vm_id, index), bridge, vlan, "root")
    except (OSError, ValueError, RuntimeError) as e:
        logger.warning("[VM-%s] no tap device on %s, VLAN %s: %s", vm_id, bridge, vlan, e)
        return ""
    return tap_name(vm_id, index)


def _door_tap(vm_id: str, bridge: str, index: int = 0, vlan: int = 0) -> str:
    """Once Kiboto is not root, qemu-bridge-helper (set-uid) cannot put a machine on a bridge; the
    host door makes the machine a tap device on it, owned by the account QEMU runs as (kiboto-vm in
    the machine's own unit). Adapter 0 without a VLAN asks vm.tap, which every door has; the others
    vm.tap_at. "" where it does not (as root, only a VLAN adapter gets a tap, made here)."""
    from backend import door

    if os.geteuid() == 0 or not door.available():
        return _own_tap(vm_id, bridge, index, vlan) if vlan and os.geteuid() == 0 else ""
    name = tap_name(vm_id, index)
    try:
        if index == 0 and not vlan:
            door.call("vm.tap", name=name, bridge=bridge)
        else:
            door.call("vm.tap_at", name=name, bridge=bridge, index=index, vlan=vlan)
    except (OSError, door.DoorError) as e:
        logger.warning("[VM-%s] no tap device on %s: %s", vm_id, bridge, e)
        return ""
    return name


def _door_tap_gone(vm_id: str) -> None:
    from backend import door

    # adapters 1 to 3 only where their tap is there (each door call is an audit line)
    more = [tap_name(vm_id, i) for i in range(1, vm_nics.MAX) if os.path.exists(f"{vm_tap.NET}/{tap_name(vm_id, i)}")]
    if os.geteuid() == 0:
        for name in [tap_name(vm_id), *more]:  # VLAN taps Kiboto made as root (_own_tap)
            with contextlib.suppress(OSError):
                vm_tap.remove(name)
        return
    if door.available():
        for name in [tap_name(vm_id), *more]:
            try:
                door.call("vm.tap_remove", name=name)
            except (OSError, door.DoorError) as e:
                logger.debug("[VM-%s] tap device left: %s", vm_id, e)


def _drain_stderr(proc: subprocess.Popen, log_path: str, err_log_path: str, vm_id: str):
    """Background daemon thread to drain QEMU stderr, prevent pipe stall, and log unexpected termination."""
    try:
        if not proc or not proc.stderr:
            return
        with open(log_path, "a", encoding="utf-8") as lf:
            for line in iter(proc.stderr.readline, b""):
                text = line.decode("utf-8", errors="replace")
                lf.write(text)
                lf.flush()
        proc.wait()
        _after_end(vm_id, proc.returncode, err_log_path)
    except Exception:
        ignored("backend.api.vms._drain_stderr")


def _after_end(vm_id: str, rc: int | None, err_log_path: str) -> None:
    """What follows a machine's process ending, a child here or in its own unit (A15)."""
    _door_tap_gone(vm_id)
    vm_usb.release(vm_id)  # its USB devices are no longer the machines' user's (OS9-APPSVM-8)
    if rc is not None:
        vm_store._LAST_EXIT_CODES[vm_id] = rc
    if rc not in (0, None, -signal.SIGTERM, -signal.SIGKILL):
        err_msg = f"QEMU process exited abnormally with return code {rc}."
        logger.warning(f"[VM-{vm_id}] {err_msg}")
        with open(err_log_path, "w", encoding="utf-8") as ef:
            ef.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {err_msg}\n")
        vm_store._LAST_QEMU_ERRORS[vm_id] = err_msg


def _unit_ended(vm_id: str, pid: int, rc: int | None, err_log_path: str) -> None:
    """A machine in its own unit ended (A15). When it has been started again meanwhile, that new run
    is left alone (its network stays); otherwise as for a child, and the end is written down before
    the machine counts as stopped, so a crash is still told."""
    entry = vm_store._RUNNING_QEMU_PROCS.get(vm_id)
    if entry and entry.get("pid") and int(entry["pid"]) != int(pid):
        return
    _after_end(vm_id, rc, err_log_path)
    if entry:
        entry["ended"] = True


UNIT_END_WAIT = 10.0  # how long a unit's machine counts as running after its process went, for the watcher


def _spawn(vm_id: str, cmd: list[str], tpm: bool = False) -> tuple[subprocess.Popen | None, int]:
    """(process, pid): a child of this process, or on Kiboto OS the machine's own unit (A15), which
    Kiboto's restarts and updates leave running."""
    if vm_unit.in_units():
        return None, vm_unit.launch(vm_id, cmd, tpm=tpm)
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL if tpm else subprocess.PIPE)
    return proc, proc.pid


def _run_qemu_img(
    args: list[str], *, check: bool = False, timeout: int = 120
) -> subprocess.CompletedProcess[str] | None:
    qemu_img = shutil.which("qemu-img") or "/usr/bin/qemu-img"
    if not os.path.exists(qemu_img) and not shutil.which("qemu-img"):
        return None
    return subprocess.run(
        [qemu_img, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=check,
    )


def _ended_early(proc: subprocess.Popen | None, pid: int) -> bool:
    if proc is not None:
        return proc.poll() is not None
    return not pid or not os.path.exists(f"/proc/{pid}")


def _log_since(path: str, offset: int) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            return f.read(4000).decode("utf-8", errors="replace").strip()
    except OSError:
        return ""


def in_own_unit(pid: int) -> bool | None:
    """The machine runs in its own unit (A15), so Kiboto stopping leaves it running."""
    try:
        with open(f"/proc/{pid}/cgroup", encoding="utf-8") as f:
            return "/kiboto-vm-" in f.read()
    except OSError:
        return None  # no evidence that a restart may stop this guest


def _pid_file(vm_id: str) -> int:
    """The machine's process from qemu.pid: before adopt_running has run (Kiboto stopping again
    within seconds of its start), or when adopting failed."""
    try:
        pid = _read_machine_pid(vm_store.vm_file(vm_id, "qemu.pid"))
    except (OSError, ValueError):
        return 0
    return pid if _pid_is_machine(pid, vm_id) else 0


def adopt_running() -> list[str]:
    """At Kiboto's start: machines still running in their own units since before (A15) are watched
    again: their end, their monitor, their console port."""
    adopted = []
    vms = _load_vms()
    for vm in vms:
        vm_id = vm.get("id")
        if not vm_id or vm_id in vm_store._RUNNING_QEMU_PROCS:
            continue
        try:
            pid = _read_machine_pid(vm_store.vm_file(vm_id, "qemu.pid"))
        except (OSError, ValueError):
            continue
        if not (_pid_is_machine(pid, vm_id) and in_own_unit(pid)):
            continue
        vm_store._RUNNING_QEMU_PROCS[vm_id] = {
            "proc": None,
            "pid": pid,
            "unit": True,
            "vnc_port": vm.get("vnc_port"),
            "started_at": time.time(),
        }
        err_log = vm_store.vm_file(vm_id, "qemu_last_error.log")
        vm_unit.watch(
            vm_id,
            pid,
            vm_store.vm_file(vm_id, "qemu.log"),
            lambda rc, v=vm_id, p=pid, e=err_log: _unit_ended(v, p, rc, e),
        )
        _QMP_ENGINE.watch(vm_id)
        adopted.append(vm_id)
    if adopted:
        logger.info("[VMs] still running in their own units: %s", ", ".join(adopted))
    return adopted


def ended_unasked(vm: dict[str, Any], rc: int | None, asked: bool) -> bool:
    """A VM that was running and whose process ended with an error or was killed (the kernel's
    out-of-memory killer sends SIGKILL), without anyone asking it to stop, is told (C3): it was only
    written to the server log. A guest that shut itself down (0) is not an alert. True when told."""
    if asked or rc is None or rc == 0 or rc == -signal.SIGTERM:
        return False
    name = str(vm.get("name") or vm.get("id") or "")
    vm_id = str(vm.get("id") or "")
    try:
        from backend.services.notifications import alert_text, send_notification

        # the entry and a phone's tap open that machine's page with "Why it stopped" (#/vms/why/<id>)
        send_notification(
            title=f"{name} stopped by itself",
            message=(
                f"The virtual machine {name} stopped by itself"
                + (" (it may have run out of memory)" if rc == -signal.SIGKILL else "")
                + ". Its log is in the machine's window."
            ),
            level="warning",
            event_type="vm",
            dedup_key=f"vm-ended-{vm.get('id')}-{time.strftime('%Y-%m-%d')}",
            text=alert_text("vm_stopped", name=name, vm_id=vm_id),
            url=f"/#/vms/why/{vm_id}" if vm_id else "/",
        )
    except (OSError, RuntimeError, ValueError):
        logger.warning("[VM-%s] The alert that it stopped could not be sent", vm.get("id"), exc_info=True)
        return False
    return True


def _reconcile_vm_states(vms: list[dict[str, Any]]) -> bool:
    """
    Reconciles in-memory/persisted VM state against actual live QEMU process execution.
    Cleans up phantom 'running' states and captures last recorded errors.
    Returns True if any VM was mutated and requires persistence.
    """
    changed = False
    for vm in vms:
        vm_id = vm.get("id")
        if not vm_id:
            continue
        current_state = vm.get("state", "stopped")
        is_alive = _is_qemu_process_alive(vm_id)

        # Check for recorded error logs
        vm_dir = os.path.join(pool_places.vms_root(DATA_DIR), vm_id)
        err_log = os.path.join(vm_dir, "qemu_last_error.log")
        if os.path.exists(err_log):
            with contextlib.suppress(OSError):
                with open(err_log, encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
                    if content:
                        vm["last_error"] = content

        if current_state in ALIVE_STATES and not is_alive:
            logger.info(
                "[VM-Reconcile] VM '%s' (%s) was marked '%s' but no live process exists. Reconciling to 'stopped'.",
                vm.get("name"),
                vm_id,
                current_state,
            )
            asked = (
                current_state == "shutting_down" or bool(vm.get("shutdown_asked_at")) or vm_id in vm_store._STOP_ASKED
            )
            vm_store._STOP_ASKED.discard(vm_id)
            ended_unasked(vm, vm_store._LAST_EXIT_CODES.pop(vm_id, None), asked)
            vm["state"] = "stopped"
            vm["uptime_seconds"] = 0
            vm["ip_address"] = ""  # an address is only true while the machine runs
            vm["last_on_at"] = int(time.time())  # "Last on Sat 5 Dec" on its card
            for gone in ("shutdown_asked_at", "started_with", "paused_at"):
                vm.pop(gone, None)
            # not on this thread: the monitor's own thread reads the list too, and would wait for itself
            threading.Thread(target=_forget_process, args=(vm_id,), daemon=True).start()
            changed = True
        elif current_state == "stopped" and is_alive:
            vm["state"] = "running"
            changed = True

        if vm.get("state") == "running" and vm_id in vm_store._RUNNING_QEMU_PROCS:
            started = vm_store._RUNNING_QEMU_PROCS[vm_id].get("started_at")
            if started:
                vm["uptime_seconds"] = max(1, int(time.time() - started))
            if started and time.time() - started >= RAN_LONG_ENOUGH:
                changed = _ran_from_its_disks(vm) or changed

        if vm.get("state") == "shutting_down":
            waited = max(0, int(time.time() - float(vm.get("shutdown_asked_at") or time.time())))
            vm["shutdown_waited_seconds"] = waited
            vm["turn_off_offered"] = waited >= SHUTDOWN_GRACE
        else:
            vm.pop("shutdown_waited_seconds", None)
            vm.pop("turn_off_offered", None)

    return changed


def _ran_from_its_disks(vm: dict[str, Any]) -> bool:
    """The machine has run RAN_LONG_ENOUGH from the disks it has now (A11-REL-6): marked as having
    run (a missing disk is never made again), and its old copies of a move or the disk as it was
    before "Free N GB" may go. Not at the start itself: a blank disk QEMU booted for 0.4 s, or a
    start that fails a moment later, must not unlock deleting the real one. True when changed."""
    changed = not vm.get("ever_started")
    vm["ever_started"] = True
    for key in ("moved_from", "compact_kept"):
        note = vm.get(key)
        if isinstance(note, dict) and not note.get("started"):
            vm[key] = {**note, "started": True}
            changed = True
    return changed


def has_run(vm: dict[str, Any], vm_dir: str) -> bool:
    """The machine has started before: marked so (_ran_from_its_disks), its disks were moved or made
    smaller, or QEMU wrote its log in its folder (machines from before the mark)."""
    return bool(
        vm.get("ever_started")
        or vm.get("moved_from")
        or vm.get("compact_kept")
        or os.path.exists(os.path.join(vm_dir, "qemu.log"))
    )


def missing_disk_said(path: str) -> str:
    return (
        f"Its disk is missing at {path}. It has run before, so no new empty disk is made: bring back "
        "the storage it is on, or restore the machine from a backup."
    )


def _load_vms(*, read_only: bool = False) -> list[dict[str, Any]]:
    """Read the inventory. Only ordinary loads may reconcile guests and repair settings."""
    with VMS_LOCK:
        if read_only:
            # Emergency workers may finish after their caller returned. No repairs,
            # process cleanup, notifications or asynchronous socket removal here.
            raw = read_small_file(vm_store.VMS_CONFIG_FILE, READ_JSON_MAX)
            snapshot = json.loads(raw) if raw is not None else None
            if not isinstance(snapshot, list) or not all(isinstance(vm, dict) for vm in snapshot):
                raise ValueError("VM inventory unavailable")
            return snapshot
        vms = read_json(vm_store.VMS_CONFIG_FILE, default=None)
        if vms is None:
            default_vms: list[dict[str, Any]] = []
            atomic_write_json(vm_store.VMS_CONFIG_FILE, default_vms)
            return default_vms

        if _reconcile_vm_states(vms):
            _save_vms(vms)

        return vms


def _save_vms(vms: list[dict[str, Any]]) -> None:
    with VMS_LOCK:
        atomic_write_json(vm_store.VMS_CONFIG_FILE, [vm_view.strip_for_store(v) for v in vms])


def save_fields(
    vm_id: str, fields: dict[str, Any], drop: tuple[str, ...] = (), run: "_ShutdownRun | None" = None
) -> dict[str, Any] | None:
    """Writes some fields of one machine into the list as it is now, and returns the machine.

    An action used to hold a copy of the whole list for seconds (a start, a shutdown, a resize) and
    write it back over whatever had changed meanwhile: an edit, a new machine, another machine's
    state (SET-07)."""
    with VMS_LOCK:
        vms = read_json(vm_store.VMS_CONFIG_FILE, default=None) or []
        vm = next((v for v in vms if v.get("id") == vm_id), None)
        if vm is None or (run is not None and not run.matches(fields.get("state") == "stopped")):
            return None
        vm.update(fields)
        for key in drop:
            vm.pop(key, None)
        _save_vms(vms)
        return vm


def vnc_socket(vm_id: str) -> str:
    """Where a machine's screen is served (next to its serial and monitor sockets)."""
    return os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-vnc.sock")


def _get_qemu_vnc_port(vms: list[dict[str, Any]], vm_id: str) -> int:
    """The port a machine's screen listens on. It belongs to the machine and is stored with it.

    It used to be worked out from the machine's place in the list on every use (SET-03). After one
    machine was deleted, the others moved up: their windows then opened the screen, keyboard and
    mouse of the machine that had held that place, and a machine started afterwards was given a port
    a running one still held."""
    idx = next((i for i, v in enumerate(vms) if v.get("id") == vm_id), None)
    if idx is None:
        return 5901
    target = vms[idx]
    stored = target.get("vnc_port")
    if isinstance(stored, int) and 5900 < stored < 65536:
        return stored
    running = vm_store._RUNNING_QEMU_PROCS
    taken = {v.get("vnc_port") for v in vms if v.get("id") != vm_id}
    taken |= {(p or {}).get("vnc_port") for k, p in running.items() if k != vm_id}
    # first the port it runs on now, then the one its place gave it until today, then the next free
    wanted = [(running.get(vm_id) or {}).get("vnc_port"), 5900 + idx + 1]
    port = next((p for p in wanted if isinstance(p, int) and p not in taken), None)
    if port is None:
        port = next(p for p in range(5901, 65536) if p not in taken)
    target["vnc_port"] = port
    _save_vms(vms)
    return port


def _machine_args(target_vm: dict[str, Any]) -> list[str]:
    """SET-29 stage 4: machines stored as q35 (new UEFI ones) start on q35 with SMM, which the
    secure-boot UEFI firmware and Windows 11 need; the flash they boot from is marked secure."""
    if target_vm.get("machine") != "q35":
        return []
    args = ["-machine", "q35,smm=on"]
    if vm_view.secure_boot_on(target_vm):  # the Secure Boot switch (off: the firmware without it)
        args += ["-global", "driver=cfi.pflash01,property=secure,value=on"]
    return args


def _driver_disc_args(vm_id: str, target_vm: dict[str, Any]) -> list[str]:
    """A second disc beside the installer (SET-29 stage 4): virtio-win for Windows Setup. Confined to
    the ISO folders like the installer; a missing file is left out with a line in the log."""
    raw = target_vm.get("driver_iso_path")
    if not raw:
        return []
    path = vm_store._confined(raw, vm_store._vm_iso_roots(), "file")
    if not path or not os.path.exists(path):
        logger.warning("[VM-%s] The driver disc is missing or outside the ISO folders; not attaching it.", vm_id)
        return []
    return [
        "-drive",
        f"file={path},media=cdrom,readonly=on,if=none,id=drivercd",
        "-device",
        f"ide-cd,drive=drivercd{ide_bus(target_vm, DRIVER_SLOT)}",
    ]


# The IDE/AHCI places a machine's discs and SATA disks take. Each device names its own: left to QEMU,
# a SATA disk beside the driver disc landed on a port already in use on q35, whose AHCI ports hold one
# device each ("Can't create IDE unit 1, bus supports only 1 units"), and Windows Setup did not start.
# The installer stays -cdrom, which QEMU puts at index 2 (q35: port ide.2; i440fx: ide.1 unit 0), so
# -boot order=d still finds it.
DISK_SLOT, DRIVER_SLOT, INSTALLER_SLOT = 0, 1, 2
SETUP_SLOT = 3  # Install Windows for me's answer-file disc (vm_unattend)


def ide_slots(target_vm: dict[str, Any]) -> int:
    """How many IDE/AHCI places the machine has: six AHCI ports on q35, two buses of two on i440fx."""
    return 6 if target_vm.get("machine") == "q35" else 4


def ide_bus(target_vm: dict[str, Any], slot: int) -> str:
    """The device options that put an IDE/AHCI device in this place, numbered like QEMU's if=ide index."""
    if target_vm.get("machine") == "q35":
        return f",bus=ide.{slot}"
    return f",bus=ide.{slot // 2},unit={slot % 2}"


def _prepare_vtpm(vm_id: str, vm_dir: str, wait_secs: float = 3.0) -> list[str]:
    """Starts a swtpm TPM 2.0 emulator for the VM and returns the QEMU args that attach it.

    Waits for swtpm to create its control socket instead of a fixed sleep, so
    QEMU never races a slow start. Returns [] (VM boots without a TPM) when
    swtpm is missing, fails to start, or does not come up in time.
    """
    swtpm_bin = vm_host._swtpm_binary()
    if not swtpm_bin:
        logger.warning("[VM-%s] swtpm binary not found on host; vTPM 2.0 cannot be initialized.", vm_id)
        return []

    tpm_dir = os.path.join(vm_dir, "tpm")
    os.makedirs(tpm_dir, exist_ok=True)
    tpm_sock = os.path.join(tpm_dir, "swtpm.sock")
    if os.path.exists(tpm_sock):
        with contextlib.suppress(OSError):
            os.remove(tpm_sock)

    swtpm_cmd = [
        swtpm_bin,
        "socket",
        "--tpmstate",
        f"dir={tpm_dir},mode=0660",  # Kiboto's group copies it (a clone, a backup): 0640 was swtpm's
        "--ctrl",
        f"type=unixio,path={tpm_sock}",
        "--tpm2",
        "--terminate",
    ]
    try:
        proc, tpm_pid = _spawn(vm_id, swtpm_cmd, tpm=True)  # its own unit too on Kiboto OS (A15)
    except Exception as ex:
        logger.warning("[VM-%s] Failed to spawn swtpm daemon: %s", vm_id, ex)
        return []

    deadline = time.monotonic() + wait_secs
    while not os.path.exists(tpm_sock):
        if _ended_early(proc, tpm_pid):
            logger.warning("[VM-%s] swtpm exited early; booting without vTPM.", vm_id)
            return []
        if time.monotonic() >= deadline:
            logger.warning("[VM-%s] swtpm socket did not appear within %.0fs; booting without vTPM.", vm_id, wait_secs)
            with contextlib.suppress(OSError):
                if proc is not None:
                    proc.kill()
                elif tpm_pid:
                    os.kill(tpm_pid, signal.SIGKILL)
            return []
        time.sleep(0.05)

    logger.info("[VM-%s] Spawned swtpm vTPM 2.0 daemon on %s", vm_id, tpm_sock)
    return [
        "-chardev",
        f"socket,id=chrtpm,path={tpm_sock}",
        "-tpmdev",
        "emulator,id=tpm0,chardev=chrtpm",
        "-device",
        "tpm-tis,tpmdev=tpm0",
    ]


def share_is_read_only(share: dict[str, Any]) -> bool:
    """The create form saves the choice as mode "ro", the edit form as readonly true. Only the
    first was read, so a folder marked read-only was writable after the first edit (SET-07)."""
    return str(share.get("mode") or "rw") == "ro" or share.get("readonly") is True


def extra_disk_problem(target_vm: dict[str, Any]) -> str:
    """Why the machine is not started: an extra disk whose file reads another file under it (a
    backing file QEMU would read from the host, AV-4), named in plain words; "" when none does."""
    for idx, sdisk in enumerate(target_vm.get("secondary_disks") or []):
        path = str((sdisk or {}).get("path") or "") if isinstance(sdisk, dict) else ""
        if not path:
            continue
        fmt = str(sdisk.get("format") or ("raw" if path.endswith((".raw", ".img")) else "qcow2"))
        safe = vm_store._confined(path, vm_store._vm_disk_roots(), "file")
        if safe and vm_store.reads_other_file(safe, fmt):
            name = str(sdisk.get("name") or os.path.basename(path))
            return (
                f"Extra disk {idx + 1} ({name}) reads another file under it, so the machine was not started: "
                "without it, what it keeps there would be missing. Replace it with a copy that stands alone, "
                "or remove it from the machine."
            )
    return ""


def _extra_disk_error(vm_id: str, target_vm: dict[str, Any], err_log_path: str) -> str | None:
    """extra_disk_problem, recorded as the start's error: started without that disk, the guest's
    services would start on an empty mount point."""
    said = extra_disk_problem(target_vm)
    return _record_qemu_start_error(vm_id, target_vm, err_log_path, said)[1] if said else None


def extra_disk_path(vm_dir: str, sdisk: dict[str, Any], idx: int) -> str:
    """The file of an extra disk that has none yet. One left without a name was called "disk", which
    is the system disk's own file: the machine then had its system disk attached twice."""
    name = re.sub(r"[^a-zA-Z0-9_-]", "_", str(sdisk.get("name") or "")).strip("_")
    if not name or name == "disk":
        name = f"extra_disk_{idx + 1}"
    return os.path.join(vm_dir, f"{name}.qcow2")


def drive_args(path: str, bus: str, fmt: str, drive_id: str, where: str = "") -> list[str]:
    """A disk on its bus. QEMU's -drive if= knows virtio, ide and scsi but not sata or nvme: a machine
    set to SATA (what Windows Setup sees without drivers) or NVMe did not start. Those are a drive
    without a bus plus the device: an AHCI/IDE disk (ide-hd) in the place `where` names (ide_bus),
    or an NVMe controller."""
    if bus == "sata":
        return [
            "-drive",
            f"file={path},if=none,format={fmt},id={drive_id}",
            "-device",
            f"ide-hd,drive={drive_id}{where}",
        ]
    if bus == "nvme":
        serial = "kb" + hashlib.sha256(f"{path}{drive_id}".encode()).hexdigest()[:12]
        return [
            "-drive",
            f"file={path},if=none,format={fmt},id={drive_id}",
            "-device",
            f"nvme,drive={drive_id},serial={serial}",
        ]
    return ["-drive", f"file={path},if={bus},format={fmt},id={drive_id}"]


def _append_qemu_uefi_and_boot_disks(
    c: list[str], vm_id: str, vm_dir: str, target_vm: dict[str, Any], disk_path: str
) -> None:
    """Append the primary disk, UEFI OVMF firmware, and ISO boot arguments.

    The disk comes before the firmware's variables: a live snapshot (savevm) keeps the machine's
    memory in the first writable qcow2 it finds, in command-line order, and with the variables
    first that was OVMF_VARS.qcow2, which then grew by the guest's memory with each snapshot."""
    fw: list[str] = []
    if target_vm.get("firmware", "seabios") == "uefi":
        code_path, vars_path = vm_host.ovmf_for(vm_view.secure_boot_on(target_vm))
        if code_path:
            if vars_path:
                vm_vars_qcow2 = os.path.join(vm_dir, "OVMF_VARS.qcow2")
                vm_vars_raw = os.path.join(vm_dir, "OVMF_VARS.fd")
                if not os.path.exists(vm_vars_qcow2):
                    src_vars = vm_vars_raw if os.path.exists(vm_vars_raw) else vars_path
                    if os.path.exists(src_vars) and os.path.getsize(src_vars) > 0:
                        try:
                            conv = _run_qemu_img(
                                ["convert", "-f", "raw", "-O", "qcow2", src_vars, vm_vars_qcow2], timeout=15
                            )
                            if conv is not None and conv.returncode != 0 and os.path.exists(vm_vars_qcow2):
                                with contextlib.suppress(OSError):
                                    os.remove(vm_vars_qcow2)
                        except (OSError, subprocess.SubprocessError, TypeError) as e:
                            logger.warning("[VM-%s] Could not convert OVMF_VARS to qcow2: %s", vm_id, e)
                if os.path.exists(vm_vars_qcow2):
                    fw.extend(
                        [
                            "-drive",
                            f"if=pflash,format=raw,readonly=on,file={code_path}",
                            "-drive",
                            f"if=pflash,format=qcow2,file={vm_vars_qcow2}",
                        ]
                    )
                else:
                    if not os.path.exists(vm_vars_raw):
                        try:
                            shutil.copyfile(vars_path, vm_vars_raw)
                        except Exception as e:
                            logger.warning(f"[VM-{vm_id}] Could not copy OVMF_VARS template: {e}")
                    if os.path.exists(vm_vars_raw):
                        fw.extend(
                            [
                                "-drive",
                                f"if=pflash,format=raw,readonly=on,file={code_path}",
                                "-drive",
                                f"if=pflash,format=raw,file={vm_vars_raw}",
                            ]
                        )
                    else:
                        fw.extend(["-drive", f"if=pflash,format=raw,readonly=on,file={code_path}"])
            else:
                fw.extend(["-drive", f"if=pflash,format=raw,readonly=on,file={code_path}"])

    disk_bus = target_vm.get("disk_bus", "virtio")
    disk_fmt = target_vm.get("disk_format") or ("raw" if disk_path.endswith((".raw", ".img")) else "qcow2")
    if os.path.exists(disk_path):
        base = vm_store.main_disk_base(target_vm, disk_path)[0] if disk_fmt == "qcow2" else None
        if base:
            # a linked clone's shared base, named so the machine's own unit can reach it (A15); only
            # when the disk itself names it, so a restored disk never reads an old base (AV-2)
            disk_fmt = f"qcow2,backing.driver=qcow2,backing.file.filename={base}"
        c.extend(drive_args(disk_path, str(disk_bus), disk_fmt, "drive0", ide_bus(target_vm, DISK_SLOT)))
    c.extend(fw)

    iso_path = (
        vm_store._confined(target_vm.get("iso_path"), vm_store._vm_iso_roots(), "file")
        if target_vm.get("iso_path")
        else None
    )
    if target_vm.get("iso_path") and not iso_path:
        logger.warning(f"[VM-{vm_id}] ISO path is outside the ISO/storage folders; not attaching it.")
    boot_order = target_vm.get("boot_order", "iso" if iso_path else "disk")
    if iso_path and os.path.exists(iso_path):
        c.extend(["-cdrom", iso_path, "-boot", "order=cd,menu=on" if boot_order == "disk" else "order=dc,menu=on"])
    else:
        c.extend(["-boot", "order=c"])


def _append_qemu_shares(c: list[str], vm_id: str, target_vm: dict[str, Any]) -> None:
    """Host shares: over virtiofs for a machine made for it (vm_virtiofs; its memory shared then),
    else, and for any folder whose virtiofsd did not come up, over virtio 9p."""
    from backend.services import vm_virtiofs

    virtiofs = vm_virtiofs.wanted(target_vm)
    fell_back = False
    for idx_s, share in enumerate(target_vm.get("host_shares", [])):
        hp = share.get("host_path")
        raw_tag = str(share.get("mount_tag") or f"share{idx_s}")
        tag = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_tag)
        ro_flag = "readonly=on" if share_is_read_only(share) else "readonly=off"
        if hp and os.path.exists(hp):
            if "," in hp or "\n" in hp or "\r" in hp:
                logger.warning(f"[VMs] Host share path contains prohibited characters: {hp}")
                continue
            safe_hp = vm_store._confined(hp, vm_store._vm_share_roots(), "dir")
            if not safe_hp:
                logger.warning(f"[VMs] Host share path '{hp}' is outside permitted storage roots; omitting.")
                continue
            ro = share_is_read_only(share)
            sock = vm_virtiofs.start(vm_id, idx_s, safe_hp, ro, c[0]) if virtiofs else ""
            if sock:
                c.extend(vm_virtiofs.qemu_args(idx_s, sock, tag))
                continue
            fell_back = fell_back or virtiofs
            c.extend(
                [
                    "-fsdev",
                    f"local,id=fsdev{idx_s},path={safe_hp},security_model=none,{ro_flag}",
                    "-device",
                    f"virtio-9p-pci,fsdev=fsdev{idx_s},mount_tag={tag}",
                ]
            )
    if any(a.startswith("vhost-user-fs-pci,") for a in c):
        c.extend(vm_virtiofs.memory_args(c))
    if virtiofs:  # its page then gives the 9p mount command for this run
        target_vm["shares_fell_back"] = fell_back


def _append_qemu_shares_disks_and_passthrough(c: list[str], vm_id: str, vm_dir: str, target_vm: dict[str, Any]) -> None:
    """Append host shares, vTPM, secondary disks, USB, and PCI passthrough arguments."""
    _append_qemu_shares(c, vm_id, target_vm)
    if target_vm.get("tpm_enabled"):
        c.extend(_prepare_vtpm(vm_id, vm_dir))

    # the IDE/AHCI places already taken: the system disk, the driver disc and the installer (-cdrom)
    used = {DISK_SLOT} if any(a.startswith("ide-hd,drive=drive0") for a in c) else set()
    if any(a.startswith("ide-cd,drive=drivercd") for a in c):
        used.add(DRIVER_SLOT)
    if "-cdrom" in c:
        used.add(INSTALLER_SLOT)
    if any(a.startswith("ide-cd,drive=setupcd") for a in c):
        used.add(SETUP_SLOT)
    for idx_d, sdisk in enumerate(target_vm.get("secondary_disks", [])):
        sd_path = sdisk.get("path")
        if not sd_path:
            sd_path = extra_disk_path(vm_dir, sdisk, idx_d)
            sdisk["path"] = sd_path
        if not vm_store._confined(sd_path, vm_store._vm_disk_roots(), "file"):
            logger.warning(f"[VM-{vm_id}] Secondary disk {idx_d + 1} is outside the VM/storage folders; skipping.")
            continue
        if not os.path.exists(sd_path):
            try:
                _run_qemu_img(
                    ["create", "-f", "qcow2", sd_path, f"{sdisk.get('size_gb', 20)}G"], check=True, timeout=120
                )
            except Exception:
                ignored("backend.api.vms._start_qemu._build_cmd")
        safe_sd = vm_store._confined(sd_path, vm_store._vm_disk_roots(), "file")
        sbus = str(sdisk.get("bus", "virtio"))
        sfmt = str(sdisk.get("format") or ("raw" if str(sd_path).endswith((".raw", ".img")) else "qcow2"))
        if not safe_sd or sbus not in vm_store._DISK_BUSES or sfmt not in vm_store._DISK_FORMATS:
            logger.warning(f"[VM-{vm_id}] Secondary disk {idx_d + 1} has unsafe settings; not attaching it.")
            continue
        if vm_store.reads_other_file(safe_sd, sfmt):  # QEMU would read a host file under it (AV-4)
            logger.warning("[VM-%s] Secondary disk %s reads a backing file; not attaching it.", vm_id, idx_d + 1)
            continue
        if os.path.exists(safe_sd):
            where = ""
            if sbus == "sata":
                free = next((n for n in range(ide_slots(target_vm)) if n not in used), None)
                if free is None:
                    logger.warning("[VM-%s] No SATA place left for extra disk %s; not attaching it.", vm_id, idx_d + 1)
                    continue
                used.add(free)
                where = ide_bus(target_vm, free)
            c.extend(drive_args(safe_sd, sbus, sfmt, f"sdisk{idx_d}", where))

    if target_vm.get("usb_passthrough") and not os.path.exists("/dev/bus/usb") and os.path.exists("/host/dev/bus/usb"):
        with contextlib.suppress(OSError):
            os.makedirs("/dev/bus", exist_ok=True)
            os.symlink("/host/dev/bus/usb", "/dev/bus/usb")
    # always a USB controller, so a device can be attached while the machine runs (ADR 0014), with
    # ports for the tablet and SPICE's USB redirection slots too (ADR 0031 B4)
    tablet = bool(target_vm.get("tablet_input") or vm_spice.wants_tablet(vm_id))
    c.extend(vm_usb.qemu_args(vm_id, target_vm, more=int(tablet) + vm_spice.usb_slots(vm_id)))
    # Android (vm_presets), and a machine with SPICE on (ADR 0031): the pointer lands where the screen points
    if tablet:
        c.extend(["-device", "usb-tablet,bus=xhci.0,id=tablet0"])
    c.extend(vm_spice.usb_redirect_args(vm_id))  # the viewer's own USB devices, when asked for (B4)

    c.extend(vm_gpu.device_args(vm_id, target_vm))  # a card whole, as the screen, with its own vBIOS (vm_gpu)


def _build_qemu_cmd(
    *,
    qemu_bin: str,
    vm_id: str,
    vm_dir: str,
    target_vm: dict[str, Any],
    ram_mb: int,
    has_kvm: bool,
    disk_path: str,
    vnc_display: int,
    sock_path: str,
    qmp_path: str,
    qga_path: str,
    use_bridge: bool,
    bridge_name: str,
    bridge_helper: str,
    tap: str,
    mac: str,
    force_slirp: bool = False,
    more_nics: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Assemble the full QEMU argv list for a VM launch."""
    vcpus_val = target_vm.get("vcpus", 2)
    sockets, cores, threads = target_vm.get("sockets"), target_vm.get("cores"), target_vm.get("threads")
    if sockets and cores:
        smp_parts = [f"{vcpus_val}", f"sockets={sockets}", f"cores={cores}"]
        if threads:
            smp_parts.append(f"threads={threads}")
        smp_str = ",".join(smp_parts)
    else:
        smp_str = str(vcpus_val)

    c = [qemu_bin, "-name", vm_names.qemu_name(target_vm["name"]), "-m", str(ram_mb), "-smp", smp_str]
    c.extend(_machine_args(target_vm) + _driver_disc_args(vm_id, target_vm))
    c.extend(vm_unattend.disc_args(vm_id, target_vm, ide_bus(target_vm, SETUP_SLOT)))  # Install Windows for me
    c.extend(vm_hyperv.cpu_args(target_vm, has_kvm))  # Windows speed settings when on
    _append_qemu_uefi_and_boot_disks(c, vm_id, vm_dir, target_vm, disk_path)

    video_adapter = target_vm.get("video_adapter") or target_vm.get("display_adapter") or "virtio-gpu"
    vga_map = {"none": "none", "qxl": "qxl", "vga": "std"}
    gpu_screen = bool(vm_gpu.primary_card(target_vm))
    vga = ["-vga", "none" if gpu_screen else vga_map.get(video_adapter, "virtio")]
    c.extend(vm_spice.display_args(vm_id, target_vm, vga, gpu_screen))  # more screens for SPICE (ADR 0031 B4)

    # the screen on a socket of its own, never on loopback: a guest on private networking reaches
    # the host's 127.0.0.1 as 10.0.2.2, and from there every other machine's screen (C3-1)
    c.extend(["-vnc", f"unix:{vnc_socket(vm_id)}", "-display", "none"])
    c.extend(["-chardev", f"socket,id=serial0,path={sock_path},server=on,wait=off", "-serial", "chardev:serial0"])
    c.extend(["-chardev", f"socket,id=qmp0,path={qmp_path},server=on,wait=off", "-mon", "chardev=qmp0,mode=control"])
    if vm_unit.in_units():
        # a second monitor for the unit's stop command (A15): QEMU takes one client per monitor,
        # and Kiboto's own watcher holds the first, so the power button at shutdown never got through
        stop_path = vm_unit.stop_socket(vm_id)
        c.extend(
            ["-chardev", f"socket,id=qmp1,path={stop_path},server=on,wait=off", "-mon", "chardev=qmp1,mode=control"]
        )
    c.extend(
        [
            "-chardev",
            f"socket,id=qga0,path={qga_path},server=on,wait=off",
            "-device",
            "virtio-serial-pci,id=qga-serial",
            "-device",
            "virtserialport,bus=qga-serial.0,chardev=qga0,name=org.qemu.guest_agent.0",
        ]
    )
    # the SPICE desktop app, when turned on (ADR 0017), after the serial bus its agent port sits on:
    # before it, QEMU found no bus 'qga-serial.0' and no machine with SPICE on ever started
    c.extend(vm_spice.args(vm_id, target_vm))
    c.extend(_extra_channels(target_vm))

    chosen = str(target_vm.get("bridge") or vm_net.NAT)
    # a bridge chosen and not given (missing, or it failed): its card says so (C8). It was only
    # marked when a bridge had been tried, so a missing one fell back without a word
    target_vm["network_fell_back"] = chosen != vm_net.NAT and (not use_bridge or force_slirp)
    first = vm_nics.adapters(target_vm)[0]
    if use_bridge and not force_slirp:
        target_vm["network_mode"] = "bridge"
        target_vm["network_note"] = f"Bridged to {bridge_name}" + (f", VLAN {first['vlan']}" if first["vlan"] else "")
        netdev = (
            f"tap,id=net0,ifname={tap},script=no,downscript=no"
            if tap
            else f"bridge,id=net0,br={bridge_name},helper={bridge_helper}"
        )
        c.extend(["-netdev", netdev, "-device", vm_nics.device(first["model"], "net0", mac)])
    else:
        target_vm["network_mode"] = "slirp"
        target_vm["network_note"] = (
            f"{chosen} was not available: on the private network instead"
            if target_vm["network_fell_back"]
            else "Private network: the machine reaches out, nothing reaches it"
        )
        c.extend(["-netdev", "user,id=net0", "-device", vm_nics.device(first["model"], "net0", mac)])
    c.extend(_more_nic_args(target_vm, more_nics or [], bridge_helper, force_slirp))

    _append_qemu_shares_disks_and_passthrough(c, vm_id, vm_dir, target_vm)
    c.extend(vm_balloon.qemu_args(target_vm, qemu_bin))  # last: no other device moves (memory give-back)

    affinity = target_vm.get("cpu_affinity")
    if not affinity:  # no choice of its own: off the threads the NAS keeps (Settings › Show advanced)
        from backend.services import vm_household

        affinity = vm_household.machine_threads(vm_host.host_threads())
    if affinity and isinstance(affinity, list):
        aff_str = ",".join(str(int(x)) for x in affinity)
        taskset_bin = shutil.which("taskset") or "/usr/bin/taskset"
        if os.path.exists(taskset_bin):
            c = [taskset_bin, "-c", aff_str] + c
    return c


def _more_nic_args(
    target_vm: dict[str, Any], nics: list[dict[str, Any]], bridge_helper: str, force_slirp: bool
) -> list[str]:
    """Adapters 1 to 3 (_nic_plan), in their order: one whose bridge it did not get, or whose VLAN
    got no tap, is on the private network (never untagged on the bridge), and its number is kept in
    more_nics_fell_back."""
    out: list[str] = []
    fell: list[int] = []
    for n in nics:
        i = int(n["index"])
        if n["use_bridge"] and not force_slirp:
            netdev = (
                f"tap,id=net{i},ifname={n['tap']},script=no,downscript=no"
                if n["tap"]
                else f"bridge,id=net{i},br={n['bridge']},helper={bridge_helper}"
            )
        else:
            netdev = f"user,id=net{i}"
            if n["bridge"] != vm_net.NAT:
                fell.append(i)
        out += ["-netdev", netdev, "-device", vm_nics.device(n["model"], f"net{i}", n["mac"])]
    target_vm["more_nics_fell_back"] = fell
    return out


def _networks_at_start(vm_id: str, target_vm: dict[str, Any]) -> tuple[str, str, str, bool, list[dict[str, Any]]]:
    """Network bridge inspection vs user-mode SLIRP fallback: (bridge of adapter 0, bridge helper, its
    tap, whether it is on its bridge, the other adapters as they start)."""
    bridge_name = str(target_vm.get("bridge") or vm_net.NAT)  # "nat": the private network, chosen
    tun_writable = os.path.exists("/dev/net/tun") and os.access("/dev/net/tun", os.R_OK | os.W_OK)
    bridge_helper = shutil.which("qemu-bridge-helper") or "/usr/lib/qemu/qemu-bridge-helper"
    has_bridge_helper = os.path.exists(bridge_helper) and os.access(bridge_helper, os.X_OK)
    active_bridges = vm_host.scan_bridges(use_cache=False)  # a bridge made a moment ago counts
    vlan0 = int(vm_nics.adapters(target_vm)[0]["vlan"] or 0)
    tap = _door_tap(vm_id, bridge_name, 0, vlan0) if bridge_name in active_bridges and tun_writable else ""
    # a VLAN adapter goes on its bridge only through a tap made for its VLAN, never untagged
    use_bridge = (bridge_name in active_bridges) and tun_writable and (bool(tap) or (has_bridge_helper and not vlan0))
    more_nics = _nic_plan(vm_id, target_vm, active_bridges, tun_writable, has_bridge_helper)
    return bridge_name, bridge_helper, tap, use_bridge, more_nics


def _nic_plan(
    vm_id: str, target_vm: dict[str, Any], active: list[str], tun: bool, helper: bool
) -> list[dict[str, Any]]:
    """Adapters 1 to 3 as they start: on its bridge when it is here (a VLAN one only with a tap
    of its own), an address that is not a hardware address replaced with a new one."""
    out = []
    for a in vm_nics.adapters(target_vm)[1:]:
        here = a["bridge"] in active and tun
        vlan = int(a["vlan"] or 0)
        tap = _door_tap(vm_id, a["bridge"], a["index"], vlan) if here else ""
        mac = a["mac"] if vm_store._MAC_RE.fullmatch(a["mac"]) else vm_nics.new_mac()
        use = here and (bool(tap) or (helper and not vlan))
        out.append({**a, "mac": mac, "tap": tap, "use_bridge": use})
    return out


_SNAP_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")


def _extra_channels(target_vm: dict[str, Any]) -> list[str]:
    """The clipboard channel (off unless chosen: QEMU builds without qemu-vdagent would not start),
    and a live snapshot to start from, memory and all (a snapshot gone back to while off)."""
    out: list[str] = []
    if target_vm.get("clipboard_channel"):
        out += [
            "-chardev",
            "qemu-vdagent,id=vdagent0,name=vdagent,clipboard=on",
            "-device",
            "virtserialport,bus=qga-serial.0,chardev=vdagent0,name=com.redhat.spice.0",
        ]
    snap = str(target_vm.get("loadvm_next_start") or "")
    if snap and _SNAP_NAME.fullmatch(snap) and not snap.startswith("-"):
        out += ["-loadvm", snap]
    return out


def _record_qemu_start_error(
    vm_id: str, target_vm: dict[str, Any], err_log_path: str, err_msg: str, prefix: str = ""
) -> tuple[bool, str]:
    logger.error("[VM-%s] %s", vm_id, err_msg)
    with open(err_log_path, "w", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {prefix}{err_msg}\n")
    target_vm["last_error"] = err_msg
    vm_store._LAST_QEMU_ERRORS[vm_id] = err_msg
    return False, err_msg


def _prepare_qemu_primary_disk(
    vm_id: str, vm_dir: str, target_vm: dict[str, Any], err_log_path: str
) -> tuple[str, str | None]:
    """Validate and lazily create the primary VM disk, returning (disk_path, error_or_None)."""
    disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
    target_vm["disk_path"] = disk_path
    disk_problem = (
        vm_store._primary_disk_problem(target_vm, disk_path) or vm_store.main_disk_base(target_vm, disk_path)[1]
    )
    if disk_problem:
        logger.error("[VM-%s] %s", vm_id, disk_problem)
        target_vm["last_error"] = disk_problem
        vm_store._LAST_QEMU_ERRORS[vm_id] = disk_problem
        return disk_path, disk_problem
    if not os.path.exists(disk_path) and has_run(target_vm, vm_dir):  # its pool is away, or a cut-off switch
        said = missing_disk_said(disk_path)
        logger.error("[VM-%s] %s", vm_id, said)
        target_vm["last_error"] = said
        vm_store._LAST_QEMU_ERRORS[vm_id] = said
        return disk_path, said
    if not os.path.exists(disk_path):  # its first start: the disk is made now
        try:
            vm_store.make_primary_disk(target_vm, disk_path, shutil.which("qemu-img") or "/usr/bin/qemu-img")
        except Exception as e:
            err_msg = f"Failed to initialize primary disk: {e}"
            logger.error("[VM-%s] %s", vm_id, err_msg)
            with open(err_log_path, "w", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {err_msg}\n")
            target_vm["last_error"] = err_msg
            vm_store._LAST_QEMU_ERRORS[vm_id] = err_msg
            return disk_path, err_msg
    elif wrong := vm_store.disk_format_problem(target_vm, disk_path):
        # a refusal of the machine's own settings, not a fault of the NAS (the start checks say it first)
        logger.warning("[VM-%s] %s", vm_id, wrong)
        target_vm["last_error"] = wrong
        vm_store._LAST_QEMU_ERRORS[vm_id] = wrong
        return disk_path, wrong
    return disk_path, None


# what QEMU says when a live snapshot's memory cannot be loaded (-loadvm): a device or section the
# snapshot has and this start does not, a broken migration stream, or a snapshot a disk lacks. Not
# any line that only says "snapshot" (a disk that does not support snapshots, snapshot=on, ...).
_LOADVM_FAILED = re.compile(
    r"while loading VM state|load of migration failed|Unknown savevm section|Missing section footer"
    r"|does not have the requested snapshot|Snapshot '[^']*' does not exist|is a disk-only snapshot"
    r"|Could not load snapshot|Error loading snapshot",
    re.I,
)


def _spawn_or_without_memory(
    target_vm: dict[str, Any], cmd: list[str], build: Callable[..., list[str]], use_bridge: bool, log_path: str
) -> tuple[Any, int, str | None]:
    """_spawn_with_fallback; when a live snapshot's memory could not be loaded (the machine's
    hardware no longer matches it), once more without it, and the person is told (AV-13)."""
    vm_id, name = str(target_vm["id"]), str(target_vm["name"])
    slirp = (lambda: build(force_slirp=True)) if use_bridge else None
    proc, pid, err = _spawn_with_fallback(vm_id, name, cmd, slirp, log_path)
    tried = "-loadvm" in cmd  # only a start that asked for the memory can fail to load it
    if err is None or not tried or not target_vm.get("loadvm_next_start") or not _LOADVM_FAILED.search(err):
        return proc, pid, err
    snap = target_vm.pop("loadvm_next_start")
    save_fields(vm_id, {"loadvm_next_start": None})
    logger.warning("[VM-%s] the memory of snapshot %s could not be restored: %s", vm_id, snap, err)
    _drop_save(target_vm, str(snap))
    add_event(
        "warning",
        "VM memory not restored",
        f"{name} starts without the memory of snapshot {snap}: its settings changed since.",
        event_text("vm_loadvm_dropped", name=name, snap=snap),
    )
    return _spawn_with_fallback(vm_id, name, build(force_slirp=False), slirp, log_path)


def _drop_save(vm: dict[str, Any], snap: str) -> None:
    """The save of the last NAS shutdown that will not be started from leaves the machine's files
    (vm_save.drop_saved): it held the machine's whole memory. Only while the machine is off."""
    from backend.services import vm_save

    if snap == vm_save.SAVED and not _is_qemu_process_alive(str(vm["id"])):
        vm_save.drop_saved(snap, vm_save.files_of(vm, os.path.join(pool_places.vms_root(DATA_DIR), str(vm["id"]))))


def _spawn_with_fallback(
    vm_id: str, name: str, cmd: list[str], slirp_cmd: Callable[[], list[str]] | None, log_path: str
) -> tuple[Any, int, str | None]:
    """Starts the machine; with a bridge that fails, once more on the private network. (process,
    pid, None) when it runs, else why it did not (its own error output)."""

    def why(proc: Any, since: int) -> str:
        if proc is not None:
            _, err = proc.communicate()
            return err.decode("utf-8", errors="replace").strip() if err else "process exited immediately"
        return _log_since(log_path, since) or "process exited immediately"

    since = os.path.getsize(log_path) if os.path.exists(log_path) else 0
    proc, pid = _spawn(vm_id, cmd)
    time.sleep(0.4)
    if not _ended_early(proc, pid):
        return proc, pid, None
    err_msg = why(proc, since)
    if slirp_cmd is not None:
        logger.warning("Bridge network failed for VM '%s'. Retrying with user-mode SLIRP: %s", name, err_msg)
        since = os.path.getsize(log_path) if os.path.exists(log_path) else 0
        proc, pid = _spawn(vm_id, slirp_cmd())
        time.sleep(0.4)
        if not _ended_early(proc, pid):
            return proc, pid, None
        err_msg = why(proc, since) or err_msg
    return proc, pid, err_msg


def _running_or_held(vm_id: str, vm: dict[str, Any] | None = None) -> tuple[bool, str | None] | None:
    """Already running → (True, None); its disks being copied into a dataset of its own (ADR 0015)
    or restored from a backup, or its own files not put back after a restore was cut off → (False, why)."""
    if _is_qemu_process_alive(vm_id):
        return True, None
    if vm_id in vm_store.MOVING:
        return False, vm_store.HELD_SAID.get(vm_id, vm_store.MOVING_SAID)
    if vm and vm_store.still_copying(vm):  # a move or "Free N GB" writes its disks (A11-REL-5)
        return False, COPYING_SAID
    if vm and vm.get("restore_kept"):
        return False, vm_store.RESTORE_CUT_SAID
    if vm and vm.get("template"):  # a template never starts, by any way in (vm_templates)
        return False, vm_store.TEMPLATE_START_SAID
    return None


COPYING_SAID = "Its disks are still being copied. It can start when the job is done."


def _keep_started_with(vm_id: str, target_vm: dict[str, Any]) -> None:
    """What the machine started with, kept with it: a setting changed while it runs is then shown as
    waiting for a restart, and Undo changes puts it back (vm_pending). A machine that started from
    its save at the last NAS shutdown drops that save once QEMU has read it (vm_save); when it can't
    (the machine stopped first), the save is dropped at its next stop (save_left, A11-REL-17). Its
    old copies (vm_move) and the disk as it was (vm_compact) may go only once it has run a while
    (_ran_from_its_disks)."""
    from backend.services import vm_pending, vm_save

    kept = vm_pending.started_with(target_vm)
    target_vm["started_with"] = kept
    fields: dict[str, Any] = {"started_with": kept}
    if snap := target_vm.pop("loadvm_next_start", None):  # the snapshot's memory is back: once
        fields["loadvm_next_start"] = None
        vm_save.after_start(vm_id, str(snap), _qmp_command, on_left=lambda: save_fields(vm_id, {"save_left": True}))
    save_fields(vm_id, fields, ("paused_at",))


def _mock_qemu_start(target_vm: dict[str, Any], vnc_port: int, vm_dir: str) -> None:
    vm_id = target_vm["id"]
    logger.info("Test environment: mocking QEMU start for VM '%s'.", target_vm["name"])
    vm_store._RUNNING_QEMU_PROCS[vm_id] = {
        "proc": None,
        "pid": 99999,
        "vnc_port": vnc_port,
        "started_at": time.time(),
    }
    with open(os.path.join(vm_dir, "qemu.pid"), "w") as f:
        f.write("99999")
    _keep_started_with(vm_id, target_vm)


# QMP and the unit service both address a machine by ID. Keep a start from replacing
# their target between the final identity check and the call. Never wait behind a
# slow launch during emergency shutdown, and hold no claim during the grace period.
_CHANGING: set[str] = set()
_CHANGE_LOCK = threading.Lock()


@contextlib.contextmanager
def _claim_machine(vm_id: str):
    with _CHANGE_LOCK:
        acquired = vm_id not in _CHANGING
        if acquired:
            _CHANGING.add(vm_id)
    try:
        yield acquired
    finally:
        if acquired:
            with _CHANGE_LOCK:
                _CHANGING.remove(vm_id)


def _start_qemu(target_vm: dict[str, Any], vnc_port: int) -> tuple[bool, str | None]:
    with _claim_machine(target_vm["id"]) as acquired:
        if not acquired:
            return False, vm_unit.STILL_STOPPING
        return _start_claimed(target_vm, vnc_port)


def _start_claimed(target_vm: dict[str, Any], vnc_port: int) -> tuple[bool, str | None]:
    vm_id = target_vm["id"]
    if (said := _running_or_held(vm_id, target_vm)) is not None:
        return said

    # A host shutdown may have been cancelled after an emergency stop skipped the caches.
    _forget_live_readings(vm_id)
    vm_dir = os.path.join(pool_places.vms_root(DATA_DIR), vm_id)
    os.makedirs(vm_dir, exist_ok=True)
    err_log_path = os.path.join(vm_dir, "qemu_last_error.log")
    full_log_path = os.path.join(vm_dir, "qemu.log")

    if test_mode():
        _mock_qemu_start(target_vm, vnc_port, vm_dir)
        return True, None

    usb_now = vm_usb.prepare_start(target_vm)  # entries by model found by serial or port when they can be (ADR 0014)
    if vm_unit.in_units():
        # QEMU runs as Kiboto's user there: the root service hands it the chosen devices (A6)
        try:
            vm_passthrough.grant(target_vm, usb=vm_usb.grant_items(target_vm, usb_now))
        except (ValueError, OSError, RuntimeError) as e:
            return _record_qemu_start_error(vm_id, target_vm, err_log_path, str(e))
    pci_problem = vm_host._pci_passthrough_problem(target_vm)
    if pci_problem:
        logger.error("[VM-%s] %s", vm_id, pci_problem)
        return False, pci_problem

    qemu_bin = shutil.which("qemu-system-x86_64") or "/usr/bin/qemu-system-x86_64"
    if not os.path.exists(qemu_bin) and not shutil.which(qemu_bin):
        err_msg = (
            "This is the core Kiboto image, which has no virtual machine support. Switch to the full image (:latest)."
            if vm_host._image_variant() == "core"
            else "qemu-system-x86_64 binary not found on host. Ensure qemu-system-x86 is installed."
        )
        return _record_qemu_start_error(vm_id, target_vm, err_log_path, err_msg)

    disk_path, disk_err = _prepare_qemu_primary_disk(vm_id, vm_dir, target_vm, err_log_path)
    disk_err = disk_err or _extra_disk_error(vm_id, target_vm, err_log_path)
    if disk_err:
        return False, disk_err

    has_kvm = vm_host._can_use_kvm()
    target_vm["kvm_accelerated"] = has_kvm
    target_vm["acceleration"] = "kvm" if has_kvm else "tcg"

    ram_mb = int(float(target_vm.get("ram_gb", 2.0)) * 1024)
    vcpus = str(target_vm.get("vcpus", 2))
    vnc_display = max(1, vnc_port - 5900)

    sock_path = os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-serial.sock")
    qmp_path = _qmp_socket_path(vm_id)
    qga_path = vm_guest._qga_socket_path(vm_id)
    # An emergency stop can also leave the display and unit monitor sockets behind.
    for s in (
        sock_path,
        qmp_path,
        qga_path,
        vnc_socket(vm_id),
        vm_spice.spice_socket(vm_id),
        vm_unit.stop_socket(vm_id),
    ):
        if os.path.exists(s):
            with contextlib.suppress(OSError):
                os.remove(s)

    bridge_name, bridge_helper, tap, use_bridge, more_nics = _networks_at_start(vm_id, target_vm)

    # No port of the NAS leads into the machine. One used to be opened on every network of the NAS
    # for each machine that is not on the home network, without saying so (SET-07).
    target_vm.pop("ssh_port", None)
    mac = target_vm.get("mac") or "52:54:00:12:34:56"

    def _build_cmd(force_slirp: bool = False) -> list[str]:
        return _build_qemu_cmd(
            qemu_bin=qemu_bin,
            vm_id=vm_id,
            vm_dir=vm_dir,
            target_vm=target_vm,
            ram_mb=ram_mb,
            has_kvm=has_kvm,
            disk_path=disk_path,
            vnc_display=vnc_display,
            sock_path=sock_path,
            qmp_path=qmp_path,
            qga_path=qga_path,
            use_bridge=use_bridge,
            bridge_name=bridge_name,
            bridge_helper=bridge_helper,
            tap=tap,
            mac=mac,
            force_slirp=force_slirp,
            more_nics=more_nics,
        )

    cmd = _build_cmd(force_slirp=False)
    # a new run: how a run before it ended, or a stop asked of it, says nothing of this one
    vm_store._LAST_EXIT_CODES.pop(vm_id, None)
    vm_store._STOP_ASKED.discard(vm_id)

    try:
        bridged = use_bridge or any(n["use_bridge"] for n in more_nics)
        proc, pid, err_msg = _spawn_or_without_memory(target_vm, cmd, _build_cmd, bridged, full_log_path)
        if err_msg is not None:
            return _record_qemu_start_error(vm_id, target_vm, err_log_path, err_msg, prefix="QEMU start failure:\n")

        vm_store._RUNNING_QEMU_PROCS[vm_id] = {
            "proc": proc,
            "pid": pid,
            "unit": proc is None,
            "vnc_port": vnc_port,
            "started_at": time.time(),
        }
        vm_store._LAST_QEMU_ERRORS.pop(vm_id, None)
        with open(os.path.join(vm_dir, "qemu.pid"), "w") as f:
            f.write(str(pid))

        if os.path.exists(err_log_path):
            with contextlib.suppress(OSError):
                os.remove(err_log_path)
        target_vm["last_error"] = None
        if proc is not None:
            t = threading.Thread(target=_drain_stderr, args=(proc, full_log_path, err_log_path, vm_id), daemon=True)
            t.start()
        else:  # its own unit writes qemu.log itself; systemd says how it ended
            vm_unit.watch(vm_id, pid, full_log_path, lambda rc: _unit_ended(vm_id, pid, rc, err_log_path))
        _QMP_ENGINE.watch(vm_id)
        _keep_started_with(vm_id, target_vm)

        return True, None
    except Exception as e:
        err_msg = str(e)
        if vm_unit.STILL_STOPPING in err_msg:  # its last run's unit is still going down: not a fault
            logger.warning("[VM-%s] not started yet: its last run is still stopping", vm_id)
            return False, vm_unit.STILL_STOPPING
        logger.error("Exception spawning QEMU for VM '%s': %s", target_vm["name"], err_msg)
        with open(err_log_path, "w", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Exception starting QEMU: {err_msg}\n")
        target_vm["last_error"] = err_msg
        vm_store._LAST_QEMU_ERRORS[vm_id] = err_msg
        return False, err_msg


UNIT_END_SECS = 10.0  # how long Force off waits for a machine in its own unit to go
UNIT_END_POLL = 0.2


def _identity_before(pid: int, vm_id: str, deadline: float | None) -> bool | None:
    # Checking the command line may also have to resolve the monitor's runtime directory.
    checked, identity = _shutdown_step(deadline, _pid_is_machine, pid, vm_id, inventory=False)
    return identity if checked else None


def _wait_for_exit(vm_id: str, pid: int, deadline: float) -> bool:
    while _identity_before(pid, vm_id, deadline) is not False:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(UNIT_END_POLL, remaining))
    return True


def _end_in_unit(
    vm_id: str, pid: int, force: bool, deadline: float | None = None, run: "_ShutdownRun | None" = None
) -> bool:
    """A machine in its own unit (A15) runs as the machines' own user: a signal from the web user
    is refused (EPERM), and Force off said "stopped" while QEMU ran on and the next start failed
    ("Unit … was already loaded"). The root service ends it; True once the process is gone."""
    try:
        if deadline is None and run is None:
            vm_unit.end(vm_id, force)
        else:
            from backend import door

            # A socket timeout does not cancel an operation already at the door. Send the
            # original process identity and an absolute deadline, including for saved guests.
            if deadline is None:
                deadline = time.monotonic() + UNIT_END_SECS
            checked, ticks = _shutdown_step(deadline, vm_unit.process_start_ticks, pid, inventory=False)
            if not checked or ticks is None or (run is not None and not run.current(deadline)):
                return False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            door.call(
                "vm.end_run",
                vm_id=vm_id,
                force=force,
                pid=pid,
                start_ticks=ticks,
                deadline_ns=int(deadline * 1_000_000_000),
                timeout=remaining,
            )
    except (OSError, ValueError, RuntimeError) as e:  # door.DoorError is a RuntimeError
        logger.warning("[VM-%s] could not be ended: %s", vm_id, e)
    return _wait_for_exit(vm_id, pid, deadline if deadline is not None else time.monotonic() + UNIT_END_SECS)


def _signal(
    vm_id: str, pid: int, force: bool, deadline: float | None = None, run: "_ShutdownRun | None" = None
) -> bool:
    """Ends the machine's process: itself, or through the root service when it runs in its own
    unit. False when it is still there (refused)."""
    unit = False
    if os.geteuid() != 0:
        checked, unit = _shutdown_step(deadline, in_own_unit, pid, inventory=False)
        if not checked or unit is None:
            return False
    # Either the identity or cgroup lookup may have blocked. Recheck before signaling.
    if run is not None and not run.current(deadline):
        return False
    if unit:
        return _end_in_unit(vm_id, pid, force, deadline, run)
    if deadline is not None and time.monotonic() >= deadline:
        return False
    try:
        os.kill(pid, signal.SIGKILL if force else signal.SIGTERM)
    except ProcessLookupError:
        return True
    except OSError as e:
        logger.warning("[VM-%s] could not signal the machine: %s", vm_id, e)
        return False
    return deadline is None or _wait_for_exit(vm_id, pid, deadline)


def _sync_cleanup_qemu_process(
    vm_id: str,
    force: bool = False,
    *,
    deadline: float | None = None,
    urgent: bool = False,
    run: "_ShutdownRun | None" = None,
) -> bool:
    """Terminates or kills the QEMU process and removes temporary sockets and PID files. False when
    the process is still running (it was not ours to end): it stays known as running then."""
    vm_id = vm_store.checked_vm_id(vm_id)
    entry = run.entry if run else vm_store._RUNNING_QEMU_PROCS.get(vm_id)
    proc = entry.get("proc") if entry else None
    pid = run.pid if run else (entry.get("pid") if entry else None)

    if run is not None and not run.current(deadline):
        return False
    if not pid and run is None:

        def read_pid():
            try:
                return _read_machine_pid(vm_store.vm_file(vm_id, "qemu.pid"))
            except FileNotFoundError:
                return None

        try:
            checked, pid = _shutdown_step(deadline if urgent else None, read_pid, inventory=False)
            if not checked:
                return False
        except (ValueError, OSError) as e:
            logger.warning("[VM-%s] could not confirm the PID: %s", vm_id, e)
            return False

    status = None
    if proc:
        checked, status = _shutdown_step(deadline, proc.poll, inventory=False)
        if not checked or (run is not None and not run.current(deadline)):
            return False
    if proc and status is None:
        if deadline is not None and time.monotonic() >= deadline:
            return False
        if force:
            try:
                proc.kill()
                if deadline is not None:
                    proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except (OSError, subprocess.TimeoutExpired) as e:
                logger.warning("[VM-%s] could not confirm the child stopped: %s", vm_id, e)
                return False
        else:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()

    if pid and not (pid == TEST_PID and test_mode()):
        identity = _identity_before(pid, vm_id, deadline if urgent else None)
        if identity is None or (identity and run is not None and not run.current(deadline)):
            return False
        if identity and not _signal(vm_id, pid, force, deadline, run):
            return False

    if run is not None and not run.current(deadline, exited=True):
        return False
    current = vm_store._RUNNING_QEMU_PROCS.get(vm_id)
    if current is not None and current is not entry:
        return False  # a newer run already owns the sockets
    vm_store._RUNNING_QEMU_PROCS.pop(vm_id, None)
    if urgent:
        # Even resolving the PID file may consult a failing pool. Normal reconciliation
        # rechecks stale PIDs before removing them. Never queue a late unlink on restart.
        _forget_process(vm_id, urgent=True)
        return True
    pid_file = vm_store.vm_file(vm_id, "qemu.pid")
    if run is not None and not run.matches(exited=True):
        return False
    if os.path.exists(pid_file):
        with contextlib.suppress(OSError):
            os.remove(pid_file)

    _forget_process(vm_id)
    return True


def _remove_socket_in(made: str, allowed_dir: str) -> None:
    """Remove a VM socket only if its canonical realpath sits directly inside allowed_dir."""
    root = os.path.realpath(allowed_dir)
    s = os.path.realpath(made)
    if not s.startswith(root.rstrip(os.sep) + os.sep):
        return
    if os.path.dirname(s) != root:
        return
    if os.path.exists(s):
        with contextlib.suppress(OSError):
            os.remove(s)


# what runs on the stopping thread after a machine is off: vm_compact.look_after_stop, added by
# backend.api.vm_compact (a callback: vm_compact reads machines through this module)
AFTER_STOP: list[Callable[[str], object]] = []


def _forget_live_readings(vm_id: str) -> None:
    vm_guest._forget_vm_ip(vm_id)
    vm_guest.forget_agent(vm_id)
    vm_stats.forget(vm_id)


def _forget_process(vm_id: str, *, urgent: bool = False) -> None:
    """What a machine that is off leaves behind: the monitor connection and its sockets."""
    vm_id = vm_store.checked_vm_id(vm_id)
    if urgent:
        # A reader can hold the stats lock across disk I/O. Leave caches and socket files
        # for the next start. A background unlink could race a replacement guest.
        _QMP_ENGINE.close(vm_id, wait=False)
        return
    _forget_live_readings(vm_id)
    _QMP_ENGINE.close(vm_id)
    sock_dir = os.path.realpath(vm_unit.vm_socket_dir(vm_id))
    tmp_dir = os.path.realpath("/tmp")
    for made in (
        os.path.join(sock_dir, f"{vm_id}-serial.sock"),
        _qmp_socket_path(vm_id),
        vnc_socket(vm_id),
        vm_spice.spice_socket(vm_id),
        vm_unit.stop_socket(vm_id),
        vm_guest._qga_socket_path(vm_id),
    ):
        _remove_socket_in(made, sock_dir)
    for made in (
        os.path.join(tmp_dir, f"{vm_id}-serial.sock"),
        os.path.join(tmp_dir, f"{vm_id}-qmp.sock"),
    ):
        _remove_socket_in(made, tmp_dir)
    _drop_left_save(vm_id)
    for hook in AFTER_STOP:  # its drive is awake now: how much "Free N GB" would give back
        try:
            hook(vm_id)
        except (OSError, RuntimeError, ValueError):
            logger.warning("[VM-%s] a look after it stopped failed", vm_id, exc_info=True)


def _drop_left_save(vm_id: str) -> None:
    """The save it started from that the running machine could not drop (it stopped within seconds
    of its start, A11-REL-17) leaves its files now that it is off; never one a later NAS shutdown
    saved for its next start. Kept noted while a file still holds it, for the next stop."""
    from backend.services import vm_save

    vm = next((v for v in _load_vms() if v.get("id") == vm_id), None)
    if not vm or not vm.get("save_left") or vm.get("loadvm_next_start") == vm_save.SAVED:
        return
    if not _is_qemu_process_alive(vm_id):
        files = vm_save.files_of(vm, os.path.join(pool_places.vms_root(DATA_DIR), vm_id))
        if not vm_save.drop_saved(vm_save.SAVED, files):
            save_fields(vm_id, {}, ("save_left",))


def ask_to_shut_down(vm_id: str, *, deadline: float | None = None) -> bool:
    """Presses the machine's power button. True when the machine took the request. It never ends
    the process: what happens next is up to the system inside. "Shut down" used to wait two seconds
    and then kill, and killed at once when the request was not acknowledged (SET-07)."""
    if "return" in _qmp_command(vm_id, "system_powerdown", None, 1.5, deadline=deadline):
        return True
    entry = vm_store._RUNNING_QEMU_PROCS.get(vm_id) or {}
    if test_mode() and entry.get("pid") == TEST_PID and not entry.get("proc"):
        # The stand-in machine has no monitor: it is off at once.
        _sync_cleanup_qemu_process(vm_id, deadline=deadline, urgent=deadline is not None)
        return True
    return False


async def async_stop_qemu(vm_id: str, force: bool = False) -> bool:
    """Asynchronously stops the QEMU process without blocking the FastAPI event loop. False when it
    is still running."""
    vm_store._STOP_ASKED.add(vm_id)  # however it ends (a powerdown, or SIGKILL after it), it was asked
    if not force:
        qmp_res = await asyncio.to_thread(_qmp_command, vm_id, "system_powerdown", None, 1.5)
        if "return" in qmp_res:
            logger.info("[VM-%s] ACPI powerdown signal sent via QMP.", vm_id)
            for _ in range(20):
                await asyncio.sleep(0.1)
                is_alive = await asyncio.to_thread(_is_qemu_process_alive, vm_id)
                if not is_alive:
                    break

    return await asyncio.to_thread(_sync_cleanup_qemu_process, vm_id, force=force)


def running_now() -> list[dict[str, Any]]:
    """The machines running now: {"name", "stays"}. `stays`: it runs in its own unit (A15), so a
    restart of Kiboto alone leaves it running; the others are shut down first and started again."""
    out = []
    for vm in _load_vms():
        vm_id = vm.get("id")
        if not vm_id or vm.get("state") not in ALIVE_STATES or not _is_qemu_process_alive(vm_id):
            continue
        pid = (vm_store._RUNNING_QEMU_PROCS.get(vm_id) or {}).get("pid") or _pid_file(vm_id)
        out.append({"name": str(vm.get("name") or vm_id), "stays": bool(pid and in_own_unit(int(pid)))})
    return out


@contextlib.contextmanager
def shutdown_lock(deadline: float | None):
    """Pre-acquire the reentrant inventory lock only for deadline-bound callers. Never hold
    it across a monitor request, process wait or host operation. A busy guest edit can otherwise
    block a power emergency for the host service's full timeout."""
    if deadline is None:
        yield True
        return
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not VMS_LOCK.acquire(timeout=min(0.25, remaining)):
        yield False
        return
    try:
        yield True
    finally:
        VMS_LOCK.release()


def _shutdown_step(deadline: float | None, action: Callable, *args, inventory: bool = True) -> tuple[bool, Any]:
    """Bound inventory I/O and PID probes. Never run a signal or monitor request here.
    The worker holds the list lock through any in-flight write, so it cannot overwrite a new
    run. A late worker may finish that write but must never start a guest operation."""
    if deadline is None:
        return True, action(*args)
    if time.monotonic() >= deadline:
        return False, None
    result: Future = Future()

    def run() -> None:
        try:
            guard = shutdown_lock(deadline) if inventory else contextlib.nullcontext(True)
            with guard as acquired:
                if not acquired or time.monotonic() >= deadline:
                    result.set_result((False, None))
                    return
                value = action(*args)
            result.set_result((True, value))
        except Exception as exc:
            result.set_exception(exc)

    threading.Thread(target=run, name="vm-stop-inventory", daemon=True).start()
    try:
        return result.result(timeout=max(0, deadline - time.monotonic()))
    except (OSError, ValueError, RuntimeError) as exc:  # includes a timeout waiting for I/O
        logger.warning("[VMs] shutdown step did not complete: %s", exc)
        return False, None


def _shutdown_alive(vm_id: str, deadline: float | None) -> bool | None:
    """A PID-file-only machine may need a pool lookup. A timeout is never proof of exit."""
    probe = _is_qemu_process_alive if deadline is None else functools.partial(_is_qemu_process_alive, read_only=True)
    checked, alive = _shutdown_step(deadline, probe, vm_id, inventory=False)
    return alive if checked else None


def _pid_record(vm_id: str) -> tuple[int, int, int] | None:
    """Identify a PID-file-only run even if the next launch reuses its PID."""
    try:
        path = vm_store.vm_file(vm_id, "qemu.pid")
        stat = os.stat(path)
        return _read_machine_pid(path), stat.st_ino, stat.st_ctime_ns
    except FileNotFoundError:
        return 0, 0, 0
    except (OSError, ValueError):
        return None


@dataclass(frozen=True)
class _ShutdownRun:
    """A request belongs to this process, even if the same VM starts again during a probe."""

    vm_id: str
    entry: dict[str, Any] | None
    pid: int
    record_id: tuple[int, int, int] | None

    @classmethod
    def capture(cls, vm_id: str):
        entry = vm_store._RUNNING_QEMU_PROCS.get(vm_id)
        record = None if entry else _pid_record(vm_id)
        pid = entry.get("pid") if entry else (record[0] if record else None)
        if pid is None or vm_store._RUNNING_QEMU_PROCS.get(vm_id) is not entry:
            return None
        return cls(vm_id, entry, pid, record)

    def matches(self, exited: bool = False) -> bool:
        if self.entry is None:
            record = _pid_record(self.vm_id)
            if record != self.record_id and not (exited and record == (0, 0, 0)):
                return False
        current = vm_store._RUNNING_QEMU_PROCS.get(self.vm_id)
        if exited and current is None:
            return True
        return current is self.entry and (current is None or current.get("pid") == self.pid)

    def current(self, deadline: float | None, *, exited: bool = False) -> bool:
        if self.entry is not None:
            return self.matches(exited)
        checked, same = _shutdown_step(deadline, self.matches, exited, inventory=False)
        return checked and same

    def alive(self, deadline: float | None) -> bool | None:
        # Ordinary probes can reconcile dead entries. Do not even probe a successor.
        if deadline is None and not self.matches(exited=True):
            return None
        alive = _shutdown_alive(self.vm_id, deadline)
        # A PID file can disappear while the process itself is still running.
        if (
            alive is False
            and self.entry is None
            and self.pid
            and _identity_before(self.pid, self.vm_id, deadline) is not False
        ):
            return None
        return alive if self.current(deadline, exited=alive is False) else None

    def record(self, fields: dict[str, Any], deadline: float | None = None, drop: tuple[str, ...] = ()) -> bool:
        # A timed writer can enter after another machine released the inventory lock.
        def write():
            if self.matches(fields.get("state") == "stopped"):
                return save_fields(self.vm_id, fields, drop, self)
            return None

        try:
            checked, saved = _shutdown_step(deadline, write)
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("[VM-%s] could not update the shutdown record: %s", self.vm_id, exc)
            return False
        return checked and saved is not None


def _stays_in_unit(run: _ShutdownRun) -> bool | None:
    if run.entry and run.entry.get("unit"):
        return True
    pid = run.pid if run.entry else _pid_file(run.vm_id)
    return in_own_unit(pid) if pid else None


def _record_forced_stops(names: list[str], seconds: int) -> None:
    for name in names:
        add_event(
            "warning",
            "VM Turned Off",
            f"VM '{name}' did not shut down within {seconds} seconds and was turned off.",
            event_text("vm_turned_off", name=name, secs=seconds),
        )


def _record_emergency_stops(names: list[str], seconds: int, end: float) -> None:
    # Activity can block on the global state lock or alert preferences. Only after all
    # guest stops, give one writer a brief chance to finish within the remaining budget.
    writer = threading.Thread(
        target=_record_forced_stops,
        args=(names.copy(), seconds),
        name="vm-stop-events",
        daemon=True,
    )
    writer.start()
    writer.join(max(0, min(0.02, end - time.monotonic())))


def _request_shutdown(
    vm: dict[str, Any],
    request_by: float | None,
    keep_own_units: bool,
    come_back: bool,
    saving: bool,
    done: dict[str, list[str]],
) -> dict[str, Any] | None:
    vm_id = vm["id"]
    name = vm.get("name") or vm_id
    checked, run = _shutdown_step(request_by, _ShutdownRun.capture, vm_id, inventory=False)
    alive = run.alive(request_by) if checked and run is not None else None
    if alive is False:
        return None
    if alive is None or run is None:
        done.setdefault("still_running", []).append(name)
        return None
    if keep_own_units:
        checked, stays = _shutdown_step(request_by, _stays_in_unit, run, inventory=False)
        if not checked or stays is None or not run.current(request_by):
            done.setdefault("still_running", []).append(name)
            return None
        if stays:
            # On a whole-host shutdown systemd stops the unit. Bring it back next time.
            if come_back and not run.record({"start_again": True}):
                done.setdefault("not_recorded", []).append(name)
                logger.warning("[VM-%s] could not record the restart of the independent unit", vm_id)
            return None
    if saving and _saved_as_is(vm, run, done):
        return None
    if vm.get("state") == "paused" and run.current(request_by):
        if request_by is not None and time.monotonic() >= request_by:
            done.setdefault("still_running", []).append(name)
            return None
        _qmp_command(vm_id, "cont", deadline=request_by)
    if not run.current(request_by) or (request_by is not None and time.monotonic() >= request_by):
        done.setdefault("still_running", []).append(name)
        return None
    took = ask_to_shut_down(vm_id, deadline=request_by)
    fields: dict[str, Any] = {
        "state": "shutting_down",
        "shutdown_asked_at": vm.get("shutdown_asked_at") or time.time(),
    }
    if come_back:
        fields["start_again"] = True
    request = {"id": vm_id, "name": name, "run": run, "took": took, "fields": fields}
    if request_by is None:
        # The machine may already have exited and been reconciled. Its final write
        # can still record the restart, provided this run has not been replaced.
        recorded = run.record(fields)
        request["restart_pending"] = come_back and not recorded
    return request


def _unconfirmed(request: dict[str, Any], done: dict[str, list[str]]) -> None:
    done.setdefault("still_running", []).append(request["name"])
    if request.get("restart_pending"):
        done.setdefault("not_recorded", []).append(request["name"])
        logger.warning("[VM-%s] could not record the restart", request["id"])


def shut_down_all(
    wait_secs: float | None = None,
    come_back: bool = True,
    turn_off: bool = True,
    keep_own_units: bool = False,
    save: bool | None = None,
) -> dict[str, list[str]]:
    """Asks every running machine to shut down and waits for them, before Kiboto restarts, updates
    or turns the NAS off. Nothing did: the machines were killed with Kiboto, and only those set to
    start with the NAS came back (SET-07).

    A machine still running after the wait is turned off, which is written to Activity; with
    turn_off false it is left to whoever ends Kiboto. With come_back the machines are started again
    at Kiboto's next start. The answer names the machines that shut down and those turned off.
    The wait is the Settings page's "Then turn off after" (vm_household; SHUTDOWN_GRACE by default).
    With "Save them as they are" chosen there, a machine is saved instead (vm_save) and comes back at
    the next start; one that can't be saved is shut down as usual. `still_running` lists any
    unconfirmed stops (known IDs if inventory was unavailable). `not_recorded` flags an unavailable
    inventory or a stop or restart we could not persist. Emergency waits include checking that stops
    actually worked. `save` says whether this shutdown may save (None: when the machines come
    back). The NAS's own Shut down and the power schedule save; a UPS shutdown and the heat guard
    never do."""
    from backend.services import vm_household

    emergency = wait_secs is not None and not come_back and not save
    if wait_secs is None:
        wait_secs = float(vm_household.shutdown_wait())
    end = time.monotonic() + max(0.0, wait_secs) if emergency else None
    saving = (come_back if save is None else save) and vm_household.saves_at_shutdown()
    done: dict[str, list[str]] = {"shut_down": [], "turned_off": []}
    asked = []
    load = functools.partial(_load_vms, read_only=True) if emergency else _load_vms
    loaded, machines = _shutdown_step(end, load)
    if not loaded:
        # Names and PID-file-only machines require an inventory read. Never infer an
        # empty household from a busy list, even if no processes have been adopted yet.
        logger.warning("[VMs] inventory busy, guest shutdown unconfirmed")
        done["still_running"] = list(vm_store._RUNNING_QEMU_PROCS)
        done["not_recorded"] = ["inventory"]
        return done
    # Reserve the force/confirmation window before any guest request or bookkeeping.
    grace = end - min(1.0, wait_secs / 10) if end is not None and turn_off else end
    # Without reconciliation, even a machine last recorded as stopped may now be running.
    states = (*ALIVE_STATES, "stopped") if emergency else ALIVE_STATES
    candidates = [vm for vm in machines if vm.get("id") and vm.get("state", "stopped") in states]
    for index, vm in enumerate(candidates):
        now = time.monotonic()
        request_by = None if grace is None else now + (grace - now) / (len(candidates) - index)
        with _claim_machine(vm["id"]) as acquired:
            if not acquired:
                done.setdefault("still_running", []).append(vm.get("name") or vm["id"])
                continue
            request = _request_shutdown(vm, request_by, keep_own_units, come_back, saving, done)
            if request:
                asked.append(request)
    if not asked:
        return done

    # Dispatch all requests first. A stalled inventory must never remove a machine from
    # the confirmation/force list or consume the time reserved for stopping guests.
    if grace is not None:
        record_by = min(grace, time.monotonic() + 0.25)
        for m in asked:
            if not m["run"].record(m["fields"], record_by):
                logger.warning("[VM-%s] could not record the shutdown request in time", m["id"])
    deadline = time.monotonic() + wait_secs if grace is None else grace
    while any(m["took"] and m["run"].alive(grace) is True for m in asked):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(1.0, remaining))
    if end is None:
        end = time.monotonic() + UNIT_END_SECS

    for index, m in enumerate(asked):
        # A stalled exit record also comes out of this machine's share of the time.
        now = time.monotonic()
        until = now + min(UNIT_END_SECS, (end - now) / (len(asked) - index))
        run = m["run"]
        with _claim_machine(m["id"]) as acquired:
            if not acquired:
                _unconfirmed(m, done)
                continue
            alive = run.alive(until if emergency else None)
            if alive is not False:
                if (
                    alive is None
                    or not turn_off
                    or time.monotonic() >= until
                    or not _sync_cleanup_qemu_process(m["id"], force=True, deadline=until, urgent=emergency, run=run)
                ):
                    _unconfirmed(m, done)
                    if turn_off:
                        logger.warning("[VM-%s] could not confirm shutdown, leaving the machine tracked", m["id"])
                    continue
                done["turned_off"].append(m["name"])
                if not emergency:
                    _record_forced_stops([m["name"]], int(wait_secs))
            else:
                _forget_process(m["id"], urgent=emergency)
                done["shut_down"].append(m["name"])
            stopped = {"state": "stopped", "uptime_seconds": 0}
            if come_back:
                stopped["start_again"] = True
            if not run.record(stopped, until if emergency else None, ("shutdown_asked_at",)):
                done.setdefault("not_recorded", []).append(m["name"])
                logger.warning("[VM-%s] stopped but could not record the exit in time", m["id"])
    if emergency and done["turned_off"]:
        _record_emergency_stops(done["turned_off"], int(wait_secs), end)
    logger.info("[VMs] before Kiboto ends: shut down %s, turned off %s", done["shut_down"], done["turned_off"])
    return done


def _saved_as_is(vm: dict[str, Any], run: _ShutdownRun, done: dict[str, list[str]]) -> bool:
    """Saves a machine as it is for "Save them as they are" (vm_save). False, with the reason in
    Activity and on the machine, when it could not be: it is then shut down as usual."""
    from backend.services import vm_save

    vm_id, name = str(vm["id"]), str(vm.get("name") or vm["id"])
    stopped = False

    def finish(i: str) -> None:
        nonlocal stopped
        alive = run.alive(None)
        stopped = alive is False or (alive is True and _sync_cleanup_qemu_process(i, force=True, run=run))

    try:
        vm_save.save(
            vm,
            lambda *a: _qmp_command(*a) if run.matches() else {"error": "machine restarted"},
            lambda i: run.alive(None) is True,
            finish,
        )
    except vm_save.NotSaved as e:
        run.record(vm_save.failed_fields(e))
        logger.warning("[VMs] %s was not saved as it was, and is shut down instead: %s", name, e)
        add_event(
            "warning",
            "VM Not Saved",
            f"VM '{name}' could not be saved, so it is shut down: {e}",
            event_text("vm_not_saved", name=name, why=str(e)),
        )
        return False
    if not stopped or not run.matches(exited=True):
        return False
    _forget_process(vm_id)
    drop = ("shutdown_asked_at", "save_failed", "paused_at", "started_with")
    if not run.record(vm_save.saved_fields(), drop=drop):
        done.setdefault("not_recorded", []).append(name)
        logger.warning("[VM-%s] could not record the saved machine", vm_id)
        return True
    add_event(
        "info",
        "VM Saved",
        f"VM '{name}' was saved and goes on from there at its next start.",
        event_text("vm_saved", name=name),
    )
    return True


def machines_first(come_back: bool = True, keep_own_units: bool = False, save: bool | None = None) -> None:
    """shut_down_all() for the callers that go on whatever happens: an update, a restart, the
    power buttons. keep_own_units for Kiboto's own update on Kiboto OS: the machines in their own
    units run on through it (A15). `save`: as shut_down_all's."""
    try:
        shut_down_all(come_back=come_back, keep_own_units=keep_own_units, save=save)
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[VMs] could not shut the virtual machines down first: %s", e)


def autostart_plan(vms: list[dict[str, Any]], skip: set[str] | None = None) -> list[dict[str, Any]]:
    """The machines to start with the NAS, in their order (lowest first, then by name), and those
    Kiboto shut down for a restart. Each carries its wait before it starts (autostart_delay_s).
    `skip`: machines in the shared start order of apps and machines (ADR 0012), started there."""
    skip = skip or set()
    picked = [
        v
        for v in vms
        if v.get("id") and str(v.get("id")) not in skip and (vm_view.autostart_view(v)["on"] or v.get("start_again"))
    ]
    # a router (vm_presets) first of all: the machines after it may need its network
    return sorted(
        picked,
        key=lambda v: (not v.get("starts_first"), int(v.get("autostart_order") or 0), str(v.get("name") or "").lower()),
    )


UP_WAIT_S = 30.0  # how long the machines after a router wait at most for its QEMU
UP_POLL_S = 0.5


def wait_until_up(vm_id: str, secs: float = UP_WAIT_S) -> bool:
    """Waits (at most `secs`) until a machine just started answers on its monitor, so a router's
    QEMU is up before the machines and light machines after it start. False when it did not run
    or did not answer in time."""
    deadline = time.monotonic() + secs
    while _is_qemu_process_alive(vm_id):
        if "return" in _qmp_command(vm_id, "query-status"):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(UP_POLL_S)
    return False


load_vms = _load_vms
save_vms = _save_vms
is_qemu_process_alive = _is_qemu_process_alive
qmp_engine = _QMP_ENGINE


# the machine list and monitor for USB devices plugged in and out (vm_usb imports nothing of this module)
vm_usb.bind(
    qmp=lambda *a, **k: _qmp_command(*a, **k),
    load=lambda: load_vms(),
    save=lambda vm_id, fields: save_fields(vm_id, fields),
    alive=lambda vm_id: is_machine_running(vm_id),
)
