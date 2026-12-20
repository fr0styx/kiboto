"""A machine's network adapters: up to four, each on a network (the private one or a bridge), with
an optional VLAN number, a model and its own hardware (MAC) address.

Adapter 0 is kept where machines always kept their one adapter ("bridge", "mac"), with its VLAN
and model beside it ("nic_vlan", "nic_model"), so a machine made before has the same adapter and
the same address. Adapters 1 to 3 are "more_nics". Nothing is rewritten on an upgrade: a machine
without the new fields reads as one virtio adapter with no VLAN.
"""

from __future__ import annotations

import os
import re
from typing import Any

from backend.services import vm_net

MAX = 4
MODELS = {"virtio": "virtio-net-pci", "e1000": "e1000"}  # e1000: older systems without virtio drivers
BRIDGE_RE = re.compile(r"[A-Za-z0-9_.-]{2,15}")


class NicRefused(ValueError):
    """An adapter list the update route refuses (400), said in words."""


def new_mac() -> str:
    return "52:54:00:" + ":".join(f"{b:02x}" for b in os.urandom(3))


def _vlan(v: Any) -> int | None:
    return v if type(v) is int and 1 <= v <= 4094 else None


def _model(v: Any) -> str:
    return v if v in MODELS else "virtio"


def adapters(vm: dict[str, Any]) -> list[dict[str, Any]]:
    """[{"index", "bridge", "vlan", "model", "mac"}]: adapter 0 from the machine's own fields, then
    the ones it has besides (an entry that is not a dict is left out)."""
    first = {
        "index": 0,
        "bridge": str(vm.get("bridge") or vm_net.NAT),
        "vlan": _vlan(vm.get("nic_vlan")),
        "model": _model(vm.get("nic_model")),
        "mac": str(vm.get("mac") or ""),
    }
    more = [e for e in (vm.get("more_nics") or []) if isinstance(e, dict)][: MAX - 1]
    return [first] + [
        {
            "index": i,
            "bridge": str(e.get("bridge") or vm_net.NAT),
            "vlan": _vlan(e.get("vlan")),
            "model": _model(e.get("model")),
            "mac": str(e.get("mac") or ""),
        }
        for i, e in enumerate(more, start=1)
    ]


def _checked(entry: Any, n: int) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise NicRefused(f"Network adapter {n} is not readable.")
    bridge = str(entry.get("bridge") or vm_net.NAT)
    if bridge != vm_net.NAT and (not BRIDGE_RE.fullmatch(bridge) or vm_net.VLAN_BRIDGE.fullmatch(bridge)):
        raise NicRefused(f"Network adapter {n}: {bridge} is not a network a machine can join.")
    vlan = entry.get("vlan")
    if vlan in (None, "", 0):
        vlan = None
    elif type(vlan) is not int or not 1 <= vlan <= 4094:
        raise NicRefused(f"Network adapter {n}: a VLAN number is between 1 and 4094.")
    if vlan and bridge == vm_net.NAT:
        raise NicRefused(f"Network adapter {n}: the private network has no VLANs; choose a bridge for VLAN {vlan}.")
    model = entry.get("model") or "virtio"
    if model not in MODELS:
        raise NicRefused(f"Network adapter {n}: the model is virtio or e1000.")
    return {"bridge": bridge, "vlan": vlan, "model": model, "mac": str(entry.get("mac") or "").lower()}


def apply(vm: dict[str, Any], entries: list[Any]) -> None:
    """Stores the adapter list a save sends, in order, the first one as adapter 0. An adapter keeps
    its address when it sends one the machine has; a new one gets a new address (never one typed
    in, never one used twice)."""
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX:
        raise NicRefused(f"A machine has 1 to {MAX} network adapters.")
    own = {a["mac"].lower(): a["mac"] for a in adapters(vm) if a["mac"]}  # kept as they were written
    rows = [_checked(e, n) for n, e in enumerate(entries, start=1)]
    used: set[str] = set()
    for row in rows:
        if row["mac"] in own and row["mac"] not in used:
            used.add(row["mac"])
            row["mac"] = own[row["mac"]]
            continue
        row["mac"] = new_mac()
        while row["mac"] in used or row["mac"] in own:
            row["mac"] = new_mac()
        used.add(row["mac"])
    first, more = rows[0], rows[1:]
    vm["bridge"], vm["mac"] = first["bridge"], first["mac"]
    for key, value in (("nic_vlan", first["vlan"]), ("nic_model", None if first["model"] == "virtio" else "e1000")):
        if value is None:
            vm.pop(key, None)
        else:
            vm[key] = value
    if more:
        vm["more_nics"] = [{k: r[k] for k in ("bridge", "vlan", "model", "mac")} for r in more]
    else:
        vm.pop("more_nics", None)


def fresh_macs(vm: dict[str, Any]) -> list[dict[str, Any]] | None:
    """A copy's adapters besides the first, each with a new address (a copy on the same network
    with the same address would fight its original for it); None when it has none."""
    more = [dict(e) for e in (vm.get("more_nics") or []) if isinstance(e, dict)][: MAX - 1]
    for e in more:
        e["mac"] = new_mac()
    return more or None


def device(model: str, netdev: str, mac: str) -> str:
    """QEMU's -device for an adapter."""
    return f"{MODELS.get(model, 'virtio-net-pci')},netdev={netdev},mac={mac}"
