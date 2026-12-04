"""USB and PCI devices handed to machines: which one another running machine holds, and which USB
sticks are Zigbee or Z-Wave radios (for Home Assistant's "pick your stick")."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

SRV = "srv."  # the server texts' key prefix in the locale files

# vendor:product pairs that are one radio and nothing else
RADIO_IDS: dict[str, tuple[str, str]] = {
    "0451:16a8": ("zigbee", "Texas Instruments CC2531"),
    "1cf1:0030": ("zigbee", "dresden elektronik ConBee II"),
    "10c4:8a2a": ("zigbee_zwave", "Nortek HUSBZB-1"),
    "0658:0200": ("zwave", "Aeotec Z-Stick Gen5"),
}
# USB-serial chips radios are built on: which radio it is comes from the product text
SERIAL_BRIDGES = frozenset({"10c4:ea60", "1a86:55d4", "1a86:7523", "0403:6015", "0451:bef3"})
_ZIGBEE_WORDS = ("zigbee", "skyconnect", "zbt-1", "conbee", "zbdongle", "sonoff", "thread")
_ZWAVE_WORDS = ("z-wave", "zwave", "z-stick", "zst10", "zst39")


def _ids(dev: dict[str, Any]) -> str:
    vid = str(dev.get("vendor_id") or "").lower().replace("0x", "").zfill(4)
    pid = str(dev.get("product_id") or "").lower().replace("0x", "").zfill(4)
    return f"{vid}:{pid}"


def radio_of(dev: dict[str, Any]) -> dict[str, Any]:
    """{"radio": "zigbee"|"zwave"|"zigbee_zwave"|None, "radio_name": str, "maybe_radio": bool}."""
    ids = _ids(dev)
    if ids in RADIO_IDS:
        kind, name = RADIO_IDS[ids]
        return {"radio": kind, "radio_name": name, "maybe_radio": False}
    text = f"{dev.get('manufacturer') or ''} {dev.get('product') or ''}".lower()
    if ids in SERIAL_BRIDGES:
        if any(w in text for w in _ZWAVE_WORDS):
            return {"radio": "zwave", "radio_name": str(dev.get("product") or ""), "maybe_radio": False}
        if any(w in text for w in _ZIGBEE_WORDS):
            return {"radio": "zigbee", "radio_name": str(dev.get("product") or ""), "maybe_radio": False}
        return {"radio": None, "radio_name": "", "maybe_radio": True}
    return {"radio": None, "radio_name": "", "maybe_radio": False}


def picker(devices: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The USB devices a machine can be given, radios first; hubs and the NAS's own disks left out."""
    out = []
    for dev in devices:
        if dev.get("is_root_hub") or dev.get("nas_use") == "storage":
            continue
        out.append({**dev, "ids": _ids(dev), **radio_of(dev)})
    out.sort(key=lambda d: (d["radio"] is None, not d["maybe_radio"], str(d.get("description") or "").lower()))
    return out


def held_devices(vm: dict[str, Any]) -> list[tuple[str, str]]:
    """(key, label) of each device a machine is given: usb:<vid>:<pid> (any device of the model),
    usb:<vid>:<pid>@serial:<s> or @port:<p> (one exact device, ADR 0014), pci:<slot>."""
    held = []
    for dev in vm.get("usb_passthrough") or []:
        if isinstance(dev, dict) and dev.get("vendor_id") and dev.get("product_id"):
            label = str(dev.get("label") or dev.get("description") or dev.get("product") or _ids(dev))
            match = dev.get("match")
            exact = f"@{match}:{dev.get(match)}" if match in ("serial", "port") and dev.get(match) else ""
            held.append((f"usb:{_ids(dev)}{exact}", label))
    for dev in vm.get("pci_passthrough") or []:
        if isinstance(dev, dict) and dev.get("slot"):
            slot = str(dev["slot"]).lower().removeprefix("0000:")
            held.append((f"pci:{slot}", str(dev.get("name") or slot)))
    return held


def _usb_claims(vm: dict[str, Any], devices: list[dict[str, Any]]) -> list[tuple[str, str, str, set[str], str]]:
    """(label, model "vid:pid", match, sockets it takes now, key) of each USB entry. An entry by
    model takes every plugged-in device of its model; an exact one the device it resolves to."""
    from backend.services import vm_usb

    out = []
    for e in vm_usb.normalize(vm.get("usb_passthrough") or [], devices):
        if e["match"] == "model":
            ports = {vm_usb._port(d) for d in devices if vm_usb.ids(d) == vm_usb.ids(e)}
        else:
            dev, _why = vm_usb.resolve(e, devices)
            ports = {vm_usb._port(dev)} if dev else set()
        out.append((vm_usb.label(e), ":".join(vm_usb.ids(e)), e["match"], ports - {""}, e["key"]))
    return out


def _usb_clash(mine: tuple[str, str, str, set[str], str], theirs: tuple[str, str, str, set[str], str]) -> bool:
    """The same entry, the same device found by serial on one side and by socket on the other, or
    an entry by model and any entry of that model (AV-21)."""
    if mine[4] == theirs[4] or mine[3] & theirs[3]:
        return True
    return mine[1] == theirs[1] and "model" in (mine[2], theirs[2])


def conflict(
    vm: dict[str, Any],
    vms: list[dict[str, Any]],
    alive: Callable[[str], bool],
    devices: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """A device this machine wants that another running machine holds: {"text_key", "params", "text"}."""
    pci = {k: label for k, label in held_devices(vm) if k.startswith("pci:")}
    if not pci and not vm.get("usb_passthrough"):
        return None
    if devices is None and vm.get("usb_passthrough"):
        from backend.services import vm_usb

        devices = vm_usb.plugged()
    mine = _usb_claims(vm, devices or [])
    for other in vms:
        oid = str(other.get("id") or "")
        if not oid or oid == vm.get("id") or other.get("state") not in ("running", "paused", "shutting_down"):
            continue
        if not alive(oid):
            continue
        hit = next((k for k, _l in held_devices(other) if k in pci), "")
        device = pci.get(hit, "")
        if not device:
            theirs = _usb_claims(other, devices or [])
            device = next((m[0] for m in mine for t in theirs if _usb_clash(m, t)), "")
        if device:
            params = {"device": device, "vm": str(other.get("name") or oid)}
            return {
                "text_key": SRV + "vmx_device_held",
                "params": params,
                "text": f"{params['device']} is in use by {params['vm']}, which is running. Shut it down first.",
            }
    return None

    def clash(key: str) -> str:
        """The key of mine this one takes: the same device, or a model entry and one of that model."""
        if key in mine:
            return key
        model = key.split("@")[0]
        if key.startswith("usb:"):
            return next((k for k in mine if k.split("@")[0] == model and ("@" not in k or "@" not in key)), "")
        return ""

    for other in vms:
        oid = str(other.get("id") or "")
        if not oid or oid == vm.get("id") or other.get("state") not in ("running", "paused", "shutting_down"):
            continue
        if not alive(oid):
            continue
        for theirs, _label in held_devices(other):
            key = clash(theirs)
            if key:
                params = {"device": mine[key], "vm": str(other.get("name") or oid)}
                return {
                    "text_key": SRV + "vmx_device_held",
                    "params": params,
                    "text": f"{params['device']} is in use by {params['vm']}, which is running. Shut it down first.",
                }
    return None
