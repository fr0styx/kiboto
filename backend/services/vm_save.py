"""When the NAS shuts down: "Save them as they are" (VM Settings, off by default).

With the household's shutdown_mode "save", a running machine is not asked to shut down when Kiboto
shuts the NAS down, restarts or updates (vm_qemu.shut_down_all with come_back): it is paused, its
memory and disks are saved in its own disk as a live snapshot named SAVED (QEMU's savevm, the same
as a live snapshot the person takes), and its process ends. At the next start it is started from
that snapshot (-loadvm, vm_qemu's loadvm_next_start), so it goes on where it was, and the snapshot
is removed once it runs again (after_start).

A machine that cannot be saved (a passed-through PCI device, a disk that is not qcow2, an error
from QEMU) is shut down normally instead: the reason goes to Activity and is kept on the machine
(save_failed) for its page, until the person dismisses it. A UPS shutdown never saves: the battery
may not last while the memory is written.
"""

from __future__ import annotations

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
        "saved_at": int(time.time()),
    }


def failed_fields(e: NotSaved) -> dict[str, Any]:
    return {"save_failed": {"at": int(time.time()), "why": str(e), "code": e.code}}


def after_start(vm_id: str, snap: str, qmp: Callable[..., Any], delay: float = 20.0) -> None:
    """A machine started from its save: the snapshot it was saved in is removed through the running
    machine (delvm; it holds the machine's whole memory), on a thread, once QEMU has read it. A
    person's own snapshot stays."""
    if snap != SAVED:
        return

    def drop() -> None:
        time.sleep(delay)
        try:
            said = _said(qmp(vm_id, "human-monitor-command", {"command-line": f"delvm {SAVED}"}, 60.0))
        except (OSError, RuntimeError, ValueError) as e:
            said = str(e)
        if said:
            logger.info("[VM-%s] the save it started from was not removed: %s", vm_id, said)

    threading.Thread(target=drop, daemon=True, name=f"vm-save-drop-{vm_id}").start()
