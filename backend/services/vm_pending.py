"""Settings changed while a machine runs, which it only takes at its next start (the machine page's
"Changes apply after a restart" banner, with Undo changes and Shut down and apply).

When a machine starts, what it started with is kept with it (started_with, the raw values of KEYS);
while it runs or is paused, every field that differs from that now is a pending change. Lists (USB and
PCI devices, shared folders, extra disks) are compared by what names each entry, so the start's own
tidy-up of a USB entry (vm_usb.normalize) is no change. Undo puts the kept values back.
"""

from __future__ import annotations

import copy
import json
from typing import Any

# what a machine reads only when it starts (the update route stores them for the next start)
KEYS = (
    "vcpus",
    "ram_gb",
    "sockets",
    "cores",
    "threads",
    "machine",
    "firmware",
    "secure_boot",
    "disk_bus",
    "video_adapter",
    "tpm_enabled",
    "boot_order",
    "bridge",
    "nic_vlan",
    "nic_model",
    "more_nics",
    "cpu_affinity",
    "clipboard_channel",
    "windows_speed",
    "usb_passthrough",
    "pci_passthrough",
    "host_shares",
    "secondary_disks",
    "memory_give_back",
)
LISTS = ("usb_passthrough", "pci_passthrough", "host_shares", "secondary_disks")
ALIVE = ("running", "paused")


def started_with(vm: dict[str, Any]) -> dict[str, Any]:
    """The values a machine starts with now (kept as they are, for Undo)."""
    return {k: copy.deepcopy(vm.get(k)) for k in KEYS}


def _entry_id(field: str, entry: Any) -> str:
    if not isinstance(entry, dict):
        return json.dumps(entry, sort_keys=True, default=str)
    if field == "usb_passthrough":
        return f"{entry.get('vendor_id')}:{entry.get('product_id')}:{entry.get('serial') or ''}".lower()
    if field == "pci_passthrough":
        return str(entry.get("slot") or "")
    if field == "secondary_disks":
        return f"{entry.get('path') or entry.get('name')}|{entry.get('bus') or 'virtio'}|{entry.get('size_gb') or ''}"
    return json.dumps(entry, sort_keys=True, default=str)


def _label(field: str, entry: Any) -> str:
    if not isinstance(entry, dict):
        return str(entry)
    return str(
        entry.get("label")
        or entry.get("description")
        or entry.get("name")
        or entry.get("tag")
        or entry.get("path")
        or _entry_id(field, entry)
    )


def _same(field: str, was: Any, now: Any) -> bool:
    if field in LISTS:
        ids = lambda v: sorted(_entry_id(field, e) for e in (v if isinstance(v, list) else []))  # noqa: E731
        return ids(was) == ids(now)
    if field in ("vcpus", "ram_gb"):
        try:
            return float(was or 0) == float(now or 0)
        except (TypeError, ValueError):
            return was == now
    if field in ("secure_boot", "tpm_enabled", "clipboard_channel", "windows_speed", "memory_give_back"):
        return bool(was) == bool(now)
    return (was or None) == (now or None)


def changes(vm: dict[str, Any]) -> list[dict[str, Any]]:
    """The pending changes of a running or paused machine: [{"key", "was", "now"}], and for a list
    {"key", "added": [names], "removed": [names]}. [] for a machine that is off or has no record."""
    kept = vm.get("started_with")
    if vm.get("state") not in ALIVE or not isinstance(kept, dict):
        return []
    out: list[dict[str, Any]] = []
    for field in KEYS:
        if field not in kept or _same(field, kept.get(field), vm.get(field)):
            continue
        if field in LISTS:
            was = {_entry_id(field, e): e for e in kept.get(field) or [] if e is not None}
            now = {_entry_id(field, e): e for e in vm.get(field) or [] if e is not None}
            out.append(
                {
                    "key": field,
                    "added": [_label(field, now[i]) for i in now if i not in was],
                    "removed": [_label(field, was[i]) for i in was if i not in now],
                }
            )
        else:
            out.append({"key": field, "was": kept.get(field), "now": vm.get(field)})
    return out


def undo_fields(vm: dict[str, Any]) -> dict[str, Any]:
    """The fields that put a running machine's settings back to what it started with."""
    kept = vm.get("started_with")
    if not isinstance(kept, dict):
        return {}
    return {c["key"]: copy.deepcopy(kept.get(c["key"])) for c in changes(vm)}
