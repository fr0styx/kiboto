"""When the NAS shuts down: "Save them as they are" (VM Settings, off by default).

With the household's shutdown_mode "save", a running machine is not asked to shut down when Kiboto
shuts the NAS down (Settings' Shut down, the power schedule), restarts or updates
(vm_qemu.shut_down_all with save, or with come_back): it is paused, its
memory and disks are saved in its own disk as a live snapshot named SAVED (QEMU's savevm, the same
as a live snapshot the person takes), and its process ends. At the next start it is started from
that snapshot (-loadvm, vm_qemu's loadvm_next_start), so it goes on where it was, and the snapshot
is removed once it runs again (after_start). A save that will not be started from (a hardware change
since, or QEMU could not load it) is removed from the machine's files while it is off (drop_saved).

A machine that cannot be saved (a passed-through PCI device, a disk that is not qcow2, an error
from QEMU) is shut down normally instead: the reason goes to Activity and is kept on the machine
(save_failed) for its page, until the person dismisses it. A UPS shutdown and the heat guard never
save: the battery may not last while the memory is written, and a hot NAS must go off at once.
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger

SAVED = "kiboto-saved-at-shutdown"
QUIT_WAIT = 15.0  # seconds a saved machine's process gets to end before it is ended


class NotSaved(RuntimeError):
    """The machine could not be saved; the message says why in plain words, `code` as a word the
    page puts in the reader's language (pci, disk, extra_disk, pause, qemu)."""

    def __init__(self, text: str, code: str = "qemu") -> None:
        super().__init__(text)
        self.code = code


# what why_not finds before anything is tried: (code, the English)
_BEFORE = {
    "pci": "A device passed through to it (a graphics card or another PCI card) can't be saved.",
    "disk": "Its disk is not a qcow2 image, which is where a saved machine is kept.",
    "extra_disk": "One of its extra disks is not a qcow2 image, so the machine can't be saved.",
}


def why_not(vm: dict[str, Any]) -> str | None:
    """Why a machine can't be saved as it is, before anything is tried (a code of _BEFORE), or None."""
    if vm.get("pci_passthrough"):
        return "pci"
    if str(vm.get("disk_format") or "qcow2") != "qcow2":
        return "disk"
    if any(isinstance(d, dict) and d.get("format") == "raw" for d in vm.get("secondary_disks") or []):
        return "extra_disk"
    return None


def _said(res: Any) -> str | None:
    """QEMU's complaint in an answer, or None when it went well."""
    if not isinstance(res, dict):
        return "QEMU gave no answer."
    if res.get("error"):
        err = res["error"]
        return str(err.get("desc") if isinstance(err, dict) else err)
    out = str(res.get("return") or "").strip()
    if "error" in out.lower() or "could not" in out.lower():
        return out
    return None


def save(
    vm: dict[str, Any],
    qmp: Callable[..., dict[str, Any]],
    alive: Callable[[str], bool],
    end: Callable[[str], Any],
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Pauses the machine, saves it in its disk (SAVED) and ends its process. Raises NotSaved with
    the reason, the machine running as before, when it can't be saved."""
    vm_id = str(vm["id"])
    code = why_not(vm)
    if code:
        raise NotSaved(_BEFORE[code], code)
    was_running = vm.get("state") != "paused"
    if was_running and (said := _said(qmp(vm_id, "stop", None, 5.0))):
        raise NotSaved(f"It could not be paused: {said}", "pause")
    # the memory is written into the disk: about a gigabyte a second on a pool's drives, more with time to spare
    wait = 60.0 + 20.0 * float(vm.get("ram_gb") or 1)
    said = _said(qmp(vm_id, "human-monitor-command", {"command-line": f"savevm {SAVED}"}, wait))
    if said:
        if was_running:
            qmp(vm_id, "cont", None, 5.0)  # it goes on, and is shut down as usual
        raise NotSaved(f"QEMU could not save it: {said}", "qemu")
    qmp(vm_id, "quit", None, 5.0)
    deadline = time.monotonic() + QUIT_WAIT
    while alive(vm_id) and time.monotonic() < deadline:
        sleep(0.5)
    end(vm_id)  # paused and saved: ending the process loses nothing


def saved_fields() -> dict[str, Any]:
    """What a saved machine keeps: it starts again at the next start, from the snapshot."""
    return {
        "state": "stopped",
        "uptime_seconds": 0,
        "start_again": True,
        "loadvm_next_start": SAVED,
    }


def files_of(vm: dict[str, Any], vm_dir: str) -> list[str]:
    """The files a save is written into (savevm writes into every qcow2 file the machine has open):
    its disk, its qcow2 extra disks and its UEFI variables, those that exist."""
    files = [str(vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2"))]
    for d in vm.get("secondary_disks") or []:
        path = str((d or {}).get("path") or "") if isinstance(d, dict) else ""
        fmt = str(d.get("format") or ("raw" if path.endswith((".raw", ".img")) else "qcow2")) if path else ""
        if fmt == "qcow2":
            files.append(path)
    files.append(os.path.join(vm_dir, "OVMF_VARS.qcow2"))
    return [p for p in files if os.path.isfile(p)]


def _run(cmd: list[str]) -> tuple[int, str, str]:
    from backend import machine_key

    return machine_key.run(cmd)


def drop_saved(snap: str, files: list[str], run: Callable[[list[str]], tuple[int, str, str]] = _run) -> list[str]:
    """A save that will not be started from (its memory no longer fits the machine after a hardware
    change, or QEMU could not load it) is removed from the machine's files, which hold the machine's
    whole memory in it. Only with the machine off: qemu-img must not write to a disk in use. A
    person's own snapshot stays. Returns the files it could not be removed from (logged)."""
    if snap != SAVED:
        return []
    qemu_img = shutil.which("qemu-img") or "/usr/bin/qemu-img"
    left = []
    for path in files:
        rc, out, err = run([qemu_img, "snapshot", "-l", "-U", path])
        if rc == 0 and SAVED not in out.split():
            continue
        if rc == 0:
            rc, out, err = run([qemu_img, "snapshot", "-d", SAVED, path])
        if rc != 0:
            left.append(path)
            logger.warning("[VM] the save %s was left in %s: %s", SAVED, os.path.basename(path), err or rc)
    return left


def failed_fields(e: NotSaved) -> dict[str, Any]:
    return {"save_failed": {"at": int(time.time()), "why": str(e), "code": e.code}}


def after_start(
    vm_id: str,
    snap: str,
    qmp: Callable[..., Any],
    delay: float = 20.0,
    on_left: Callable[[], object] | None = None,
) -> None:
    """A machine started from its save: the snapshot it was saved in is removed through the running
    machine (delvm; it holds the machine's whole memory), on a thread, once QEMU has read it. A
    person's own snapshot stays. When it can't be (the machine stopped first), `on_left` is told,
    so it is removed from the files at the next stop (A11-REL-17)."""
    if snap != SAVED:
        return

    def drop() -> None:
        time.sleep(delay)
        try:
            said = _said(qmp(vm_id, "human-monitor-command", {"command-line": f"delvm {SAVED}"}, 60.0))
        except (OSError, RuntimeError, ValueError) as e:
            said = str(e)
        if said:
            logger.warning("[VM-%s] the save it started from was not removed yet: %s", vm_id, said)
            if on_left is not None:
                on_left()

    threading.Thread(target=drop, daemon=True, name=f"vm-save-drop-{vm_id}").start()
