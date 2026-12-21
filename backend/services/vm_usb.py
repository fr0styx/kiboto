"""USB devices for machines by a stable name, plugged in and out while they run (ADR 0014).

Each USB entry of a machine says how Kiboto finds its device again ("match"):

- "serial": by its serial number, when no other plugged-in device of the same model shares it
  (cheap adapters often all say 0001); it follows the device to any socket;
- "port": by the socket it is in (the USB port path, 3-1.4), when it has no usable serial;
- "model": by vendor and product only, as entries were stored before; QEMU then takes any device
  of that model. Such an entry is converted by itself at the next start when exactly one device
  of the model is plugged in, and the machine's notes say so.

A machine always gets a USB controller, so a device can be attached while it runs (QMP device_add
with the exact bus and port) and taken away again (device_del). A watcher notices devices plugged
in and out: an entry with "Attach when plugged in" (on for new entries) is attached to its running
machine by itself, and an unplugged device is noted on the machine.

Hubs are never handed over and a USB disk holding a pool's drives is refused (vm_passthrough).
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import select
import socket
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.errors import SaidError

SRV = "srv."
MATCHES = ("serial", "port", "model")
MAX_ENTRIES = 16
MAX_NOTES = 10
PORT_RE = re.compile(r"^\d{1,3}-\d{1,3}(?:\.\d{1,3}){0,6}$")
SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")  # what may go into the udev rule and the grant
Scan = Callable[[], list[dict[str, Any]]]
CONVERTED = {
    "serial": "{device} is now found by its serial number.",
    "port": "{device} is now found by its socket: keep it there.",
}
WHY = {
    "not_plugged": "{device} is not plugged in.",
    "other_in_socket": "Another device is in the socket of {device}.",
    "serial_repeats": "Two devices like {device} say the same serial number.",
    "two_of_model": "Two devices like {device} are plugged in: choose one in Settings, USB.",
}

# machine id -> {entry key: port it is attached at ("" for an entry by model: QEMU's to take)}
_ATTACHED: dict[str, dict[str, str]] = {}
# machine id -> the models ("vid:pid") its entries by model take: every device of the model (AV-21)
_MODELS: dict[str, set[str]] = {}
_DELETED: dict[tuple[str, str], threading.Event] = {}
_lock = threading.Lock()
# the machine list and monitor, handed over by vm_qemu (bind) instead of imported from it
_HOOKS: dict[str, Callable[..., Any]] = {}


def bind(**hooks: Callable[..., Any]) -> None:
    """vm_qemu gives its own functions: qmp, load, save, alive."""
    _HOOKS.update(hooks)


def _hook(name: str) -> Callable[..., Any]:
    if name not in _HOOKS:
        raise RuntimeError("The machine list is not loaded yet.")
    return _HOOKS[name]


def _hex4(value: Any) -> str:
    v = str(value or "").strip().lower().removeprefix("0x")
    return v.zfill(4) if re.fullmatch(r"[0-9a-f]{1,4}", v) else ""


def ids(dev: dict[str, Any]) -> tuple[str, str]:
    return _hex4(dev.get("vendor_id")), _hex4(dev.get("product_id"))


def plugged(scan: Scan | None = None) -> list[dict[str, Any]]:
    """The USB devices plugged in now, without the NAS's own root hubs."""
    from backend.services import vm_host

    return [d for d in (scan or vm_host.scan_host_usb_devices)() if not d.get("is_root_hub")]


def _serial(dev: dict[str, Any]) -> str:
    s = str(dev.get("serial") or "").strip()
    return s if SERIAL_RE.match(s) else ""


def _port(dev: dict[str, Any]) -> str:
    p = str(dev.get("port") or dev.get("sysfs_path") or "").strip()
    return p if PORT_RE.match(p) else ""


def serial_usable(dev: dict[str, Any], devices: list[dict[str, Any]]) -> bool:
    """It has a serial and no other plugged-in device of the same model says the same."""
    s = _serial(dev)
    if not s:
        return False
    return not [d for d in devices if ids(d) == ids(dev) and _serial(d) == s and _port(d) != _port(dev)]


def choose(dev: dict[str, Any], devices: list[dict[str, Any]]) -> str:
    if serial_usable(dev, devices):
        return "serial"
    return "port" if _port(dev) else "model"


def entry_key(entry: dict[str, Any]) -> str:
    vid, pid = ids(entry)
    match = entry.get("match")
    value = _serial(entry) if match == "serial" else _port(entry) if match == "port" else ""
    return "u" + hashlib.sha256(f"{vid}:{pid}:{match}:{value}".encode()).hexdigest()[:10]


def _picked(entry: dict[str, Any], devices: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The plugged-in device an entry from the page's picker names, by its serial or socket. An entry
    with neither (stored before, or typed as vendor and product) stays by model: it is converted at
    the machine's next start, with a note (convert_old)."""
    s, p = _serial(entry), _port(entry)
    if not (s or p):
        return None
    exact = [d for d in devices if ids(d) == ids(entry) and (not s or _serial(d) == s) and (not p or _port(d) == p)]
    return exact[0] if len(exact) == 1 else None


def _clean(entry: dict[str, Any]) -> dict[str, Any]:
    vid, pid = ids(entry)
    return {
        "vendor_id": vid,
        "product_id": pid,
        "description": str(entry.get("description") or entry.get("product") or "")[:120],
        "manufacturer": str(entry.get("manufacturer") or "")[:80],
        "label": str(entry.get("label") or "").strip()[:60],
        "serial": _serial(entry),
        "port": _port(entry),
        "auto_attach": bool(entry.get("auto_attach", True)),
        "nas_use": str(entry.get("nas_use") or "")[:16],
    }


def normalize(entries: Any, devices: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The entries as they are stored: each with its match and key. A new entry from the picker (no
    match yet) gets the best match for the device it names; one naming no plugged-in device keeps
    what it has."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in entries if isinstance(entries, list) else []:
        if not isinstance(raw, dict) or not all(ids(raw)):
            continue
        entry = _clean(raw)
        match = raw.get("match")
        if match not in MATCHES:
            dev = None
            if _serial(raw) or _port(raw):
                devices = plugged() if devices is None else devices
                dev = _picked(raw, devices)
            if dev is not None:
                match = choose(dev, devices or [])
                entry["serial"], entry["port"] = _serial(dev), _port(dev)
            else:
                match = "serial" if entry["serial"] else "port" if entry["port"] else "model"
        if match == "serial" and not entry["serial"]:
            match = "port" if entry["port"] else "model"
        if match == "port" and not entry["port"]:
            match = "model"
        entry["match"] = match
        entry["key"] = entry_key(entry)
        if entry["key"] not in seen:
            seen.add(entry["key"])
            out.append(entry)
    return out[:MAX_ENTRIES]


def resolve(entry: dict[str, Any], devices: list[dict[str, Any]]) -> tuple[dict[str, Any] | None, str]:
    """The plugged-in device an entry means now, or None and why: "not_plugged", "other_in_socket",
    "serial_repeats", "two_of_model"."""
    same = [d for d in devices if ids(d) == ids(entry)]
    match = entry.get("match") or "model"
    if match == "serial":
        cands = [d for d in same if _serial(d) == _serial(entry)]
        if len(cands) > 1:  # the serial repeats after all: the socket it had decides
            cands = [d for d in cands if _port(d) == _port(entry)]
            return (cands[0], "") if len(cands) == 1 else (None, "serial_repeats")
        return (cands[0], "") if cands else (None, "not_plugged")
    if match == "port":
        there = next((d for d in devices if _port(d) == _port(entry)), None)
        if there is None:
            return None, "not_plugged"
        return (there, "") if ids(there) == ids(entry) else (None, "other_in_socket")
    if len(same) == 1:
        return same[0], ""
    return None, ("two_of_model" if same else "not_plugged")


def _note(vm: dict[str, Any], key: str, text: str, **params: Any) -> None:
    notes = [n for n in vm.get("usb_notes") or [] if isinstance(n, dict)]
    if notes and notes[-1].get("text_key") == SRV + key and notes[-1].get("params") == params:
        notes.pop()  # said again (at every start while two of a model are plugged in): once, with the new time
    notes.append({"at": int(time.time()), "text_key": SRV + key, "params": params, "text": text})
    vm["usb_notes"] = notes[-MAX_NOTES:]


def label(entry: dict[str, Any]) -> str:
    vid, pid = ids(entry)
    return str(entry.get("label") or entry.get("description") or f"{vid}:{pid}")


def convert_old(vm: dict[str, Any], devices: list[dict[str, Any]]) -> bool:
    """Entries stored by model become serial or port entries when exactly one device of the model is
    plugged in (by themselves, with a note). True when something changed."""
    changed = False
    entries = normalize(vm.get("usb_passthrough") or [], devices)
    for entry in entries:
        if entry["match"] != "model":
            continue
        same = [d for d in devices if ids(d) == ids(entry)]
        if len(same) == 1:
            match = choose(same[0], devices)
            if match == "model":
                continue
            entry["serial"], entry["port"], entry["match"] = _serial(same[0]), _port(same[0]), match
            entry["key"] = entry_key(entry)
            _note(vm, f"vmusb_converted_{match}", CONVERTED[match].format(device=label(entry)), device=label(entry))
            changed = True
        elif len(same) > 1:
            _note(vm, "vmusb_two_of_model", WHY["two_of_model"].format(device=label(entry)), device=label(entry))
    if changed or entries != (vm.get("usb_passthrough") or []):
        vm["usb_passthrough"] = entries
    return changed


def prepare_start(vm: dict[str, Any], scan: Scan | None = None) -> list[dict[str, Any]]:
    """Before a machine starts: old entries converted (and saved), the devices plugged in now."""
    devices = plugged(scan)
    before = list(vm.get("usb_notes") or [])
    old = list(vm.get("usb_passthrough") or [])
    convert_old(vm, devices)
    if before != (vm.get("usb_notes") or []) or old != (vm.get("usb_passthrough") or []):
        fields = {"usb_passthrough": vm.get("usb_passthrough") or [], "usb_notes": vm.get("usb_notes") or []}
        _hook("save")(str(vm.get("id")), fields)
    return devices


def _split(port: str) -> tuple[int, str]:
    bus, _, path = port.partition("-")
    return int(bus), path


def qemu_id(entry: dict[str, Any]) -> str:
    return "usb-" + str(entry.get("key") or entry_key(entry))


XHCI_PORTS = 4  # qemu-xhci's own ports: each takes a device of any speed (its p2 and p3 share them)
XHCI_MAX_PORTS = 15  # the most QEMU gives it


def controller(entries: int, more: int = 0) -> str:
    """The USB controller for a machine with `entries` passthrough entries and `more` devices of its
    own on it (a tablet, SPICE's USB redirection slots, ADR 0031 B4). The plain controller, as every
    machine had, while they fit its 4 ports; else enough ports for them and two more plugged in later,
    at most 15."""
    need = max(0, int(entries)) + max(0, int(more))
    if need <= XHCI_PORTS:
        return "qemu-xhci,id=xhci"
    ports = min(XHCI_MAX_PORTS, max(8, need + 2))
    return f"qemu-xhci,id=xhci,p2={ports},p3={ports}"


def qemu_args(vm_id: str, vm: dict[str, Any], devices: list[dict[str, Any]] | None = None, more: int = 0) -> list[str]:
    """The controller (always, so devices can come later) and each entry plugged in now: the exact
    bus and port for serial and port entries, vendor and product for an entry by model. `more`: the
    machine's own devices that go on the controller after these (controller())."""
    devices = plugged() if devices is None else devices
    entries = normalize(vm.get("usb_passthrough") or [], devices)
    args = ["-device", controller(len(entries), more)]
    attached: dict[str, str] = {}
    models: set[str] = set()
    for entry in entries:
        vid, pid = ids(entry)
        if entry["match"] == "model":
            args += ["-device", f"usb-host,vendorid=0x{vid},productid=0x{pid},bus=xhci.0,id={qemu_id(entry)}"]
            attached[entry["key"]] = ""  # QEMU takes any device of the model, now or when one is plugged in
            models.add(f"{vid}:{pid}")
            continue
        dev, _why = resolve(entry, devices)
        if dev is None:
            continue  # attached when it is plugged in (the watcher), when the entry asks for it
        bus, path = _split(_port(dev))
        exact = f"hostbus={bus},hostport={path},vendorid=0x{vid},productid=0x{pid}"
        args += ["-device", f"usb-host,{exact},bus=xhci.0,id={qemu_id(entry)}"]
        attached[entry["key"]] = _port(dev)
    with _lock:
        _ATTACHED[vm_id] = attached
        _MODELS[vm_id] = models
    return args


def grant_item(entry: dict[str, Any], dev: dict[str, Any] | None) -> str:
    """What the root service is asked to hand over: vid:pid (every device of the model, as before),
    vid:pid@port (that one device), vid:pid@port#serial (that one, and by its serial when made again)."""
    vid, pid = ids(entry)
    if entry.get("match") == "model" or dev is None:
        return f"{vid}:{pid}"
    item = f"{vid}:{pid}@{_port(dev)}"
    return item + (f"#{_serial(dev)}" if entry.get("match") == "serial" and _serial(dev) else "")


def grant_items(vm: dict[str, Any], devices: list[dict[str, Any]] | None = None) -> list[str]:
    devices = plugged() if devices is None else devices
    items = []
    for entry in normalize(vm.get("usb_passthrough") or [], devices):
        dev, _why = resolve(entry, devices)
        if entry["match"] != "model" and dev is None:
            continue  # not plugged in: granted when it arrives
        items.append(grant_item(entry, dev))
    return items


# --- while a machine runs ------------------------------------------------------------------------
def _qmp(vm_id: str, command: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    return _hook("qmp")(vm_id, command, arguments, timeout=5.0)


def _error(reply: dict[str, Any]) -> str:
    """QEMU's error ({"class", "desc"}) or the engine's own (a sentence); "" when it worked."""
    err = reply.get("error")
    if isinstance(err, dict):
        return str(err.get("desc") or err.get("class") or "error")
    return str(err or "")


def _grant(item: str) -> None:
    from backend import door
    from backend.services import vm_passthrough, vm_unit

    if vm_unit.in_units():
        door.via("vm.grant_devices", vm_passthrough.grant_here, usb=[item], pci=[])


def release(vm_id: str, keys: list[str] | None = None, devices: list[dict[str, Any]] | None = None) -> None:
    """On Kiboto OS: what a machine no longer holds goes back from the machines' user (OS9-APPSVM-8),
    through the root service: every entry's device when it stopped (keys None), else those entries'
    (taken from it while it runs). A device another running machine holds keeps its access."""
    from backend import door
    from backend.services import vm_passthrough, vm_unit

    if not vm_unit.in_units():
        return
    try:
        devices = plugged() if devices is None else devices
        vms = _hook("load")()
        mine = next((v for v in vms if str(v.get("id")) == vm_id), {})
        drop, keep = [], []
        for entry in normalize(mine.get("usb_passthrough") or [], devices):
            item = grant_item(entry, resolve(entry, devices)[0])
            (drop if keys is None or entry["key"] in keys else keep).append(item)
        if keys is None:
            keep = []  # it stopped: nothing of it is held any more
        keep += [i for v in _running_with_entries() if str(v.get("id")) != vm_id for i in grant_items(v, devices)]
        door.via("vm.release_devices", vm_passthrough.release_here, keep=keep, drop=drop)
    except (OSError, RuntimeError, ValueError, door.DoorError) as e:
        logger.warning("[VM-%s] USB devices could not be taken back: %s", vm_id, e)


def _find(vm: dict[str, Any], key: str) -> dict[str, Any]:
    entry = next((e for e in normalize(vm.get("usb_passthrough") or [], []) if e["key"] == key), None)
    if entry is None:
        raise SaidError("This machine has no such USB device.", "vmusb_no_entry")
    return entry


def refuse_uplink(entries: list[dict[str, Any]], devices: list[dict[str, Any]] | None = None) -> None:
    """SaidError when an entry names the USB network adapter the NAS's own connection runs through
    (OS10-APPSVM-6): given to a machine, the NAS would drop off the network. Checked again by the
    root service at every start (vm_passthrough.grant_here)."""
    from backend.services import vm_passthrough

    if not entries:
        return
    devices = plugged() if devices is None else devices
    for entry in entries:
        dev, _ = resolve(entry, devices)
        if dev is not None and dev.get("nas_use") == "network":
            name = label(entry)
            raise SaidError(vm_passthrough.UPLINK_SAID.format(device=name), "vm_usb_uplink", device=name)


def held_elsewhere(vm_id: str, port: str, model: str = "") -> str:
    """The machine that has the device in this socket now, or takes every device of its model
    ("vid:pid") by an entry by model ('' when none)."""
    with _lock:
        for other, keys in _ATTACHED.items():
            if other != vm_id and ((port and port in keys.values()) or (model and model in _MODELS.get(other, ()))):
                return other
    return ""


def attach(vm: dict[str, Any], key: str, devices: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Hands an entry's device to the running machine (granted first, then QMP device_add)."""
    vm_id = str(vm.get("id"))
    entry = _find(vm, key)
    devices = plugged() if devices is None else devices
    dev, why = resolve(entry, devices)
    name = label(entry)
    if dev is None:
        why = why if why in WHY else "not_plugged"
        raise SaidError(WHY[why].format(device=name), f"vmusb_{why}", device=name)
    port = _port(dev)
    if held_elsewhere(vm_id, port, ":".join(ids(entry))):
        raise SaidError(f"{name} is in use by another machine.", "vmusb_in_use", device=name)
    with _lock:
        now = _ATTACHED.get(vm_id, {}).get(key)
    if now == port:
        return {"attached": True, "port": port}
    if now:  # moved to another socket: the old one goes first
        detach(vm, key)
    _grant(grant_item(entry, dev))
    vid, pid = ids(entry)
    bus, path = _split(port)
    args = {
        "driver": "usb-host",
        "bus": "xhci.0",
        "hostbus": bus,
        "hostport": path,
        "vendorid": int(vid, 16),
        "productid": int(pid, 16),
        "id": qemu_id(entry),
    }
    err = _error(_qmp(vm_id, "device_add", args))
    if err and "Duplicate" not in err:
        if "xhci" in err:
            raise SaidError(
                "Restart this machine once: it was started before devices could be added while it runs.",
                "vmusb_needs_restart",
            )
        raise SaidError(f"{name} was not attached: {err[:160]}", "vmusb_attach_failed", device=name, error=err[:160])
    with _lock:
        _ATTACHED.setdefault(vm_id, {})[key] = port
    logger.info("[VM-%s] USB %s attached at %s", vm_id, name, port)
    return {"attached": True, "port": port}


def detach(vm: dict[str, Any], key: str, wait: float = 5.0) -> dict[str, Any]:
    """Takes an entry's device from the running machine and waits for QEMU to say it is gone."""
    vm_id = str(vm.get("id"))
    entry = _find(vm, key)
    qid = qemu_id(entry)
    done = threading.Event()
    with _lock:
        _DELETED[(vm_id, qid)] = done
    try:
        err = _error(_qmp(vm_id, "device_del", {"id": qid}))
        if err and "not found" not in err.lower():
            raise SaidError(
                f"{label(entry)} was not taken away: {err[:160]}", "vmusb_detach_failed", device=label(entry)
            )
        if not err:
            done.wait(wait)
    finally:
        with _lock:
            _DELETED.pop((vm_id, qid), None)
            _ATTACHED.get(vm_id, {}).pop(key, None)
    release(vm_id, [key])
    return {"attached": False}


def on_qmp_event(vm_id: str, event: str, data: dict[str, Any]) -> None:
    """QEMU said a device is gone (after device_del, or the guest let it go)."""
    if event != "DEVICE_DELETED":
        return
    qid = str((data or {}).get("device") or "")
    with _lock:
        waiting = _DELETED.get((vm_id, qid))
        for key in [k for k in _ATTACHED.get(vm_id, {}) if "usb-" + k == qid]:
            _ATTACHED[vm_id].pop(key, None)
    if waiting is not None:
        waiting.set()


def status(vm: dict[str, Any], running: bool, devices: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The machine's USB entries as the page shows them: plugged in, attached, why not."""
    devices = plugged() if devices is None else devices
    with _lock:
        attached = dict(_ATTACHED.get(str(vm.get("id")), {}))
    rows = []
    for entry in normalize(vm.get("usb_passthrough") or [], devices):
        dev, why = resolve(entry, devices)
        same = [d for d in devices if ids(d) == ids(entry)]
        rows.append(
            {
                **entry,
                "plugged": dev is not None,
                "why": why,
                "attached": running and entry["key"] in attached,
                # "not found; plugged in elsewhere?": one device of the model in another socket
                "rematch": dev is None and entry["match"] != "model" and len(same) == 1,
            }
        )
    return {"running": running, "devices": rows, "notes": list(vm.get("usb_notes") or [])[-MAX_NOTES:]}


def rematch(vm: dict[str, Any], key: str, devices: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The entry follows the only device of its model plugged in now (a new hub changed the port)."""
    devices = plugged() if devices is None else devices
    entries = normalize(vm.get("usb_passthrough") or [], devices)
    entry = next((e for e in entries if e["key"] == key), None)
    if entry is None:
        raise SaidError("This machine has no such USB device.", "vmusb_no_entry")
    same = [d for d in devices if ids(d) == ids(entry)]
    if len(same) != 1:
        raise SaidError(f"Plug in {label(entry)} first, alone of its kind.", "vmusb_rematch_none", device=label(entry))
    entry["serial"], entry["port"] = _serial(same[0]), _port(same[0])
    entry["match"] = choose(same[0], devices)
    entry["key"] = entry_key(entry)
    return entries


# --- the watcher -----------------------------------------------------------------------------------
USB_SYS = ("/host/sys/bus/usb/devices", "/sys/bus/usb/devices")


def snapshot(roots: tuple[str, ...] | None = None) -> dict[str, str]:
    """{port: devnum} of the USB devices now: a change means something was plugged in or out."""
    root = next((r for r in (roots or USB_SYS) if os.path.isdir(r)), "")
    out: dict[str, str] = {}
    with contextlib.suppress(OSError):
        for name in os.listdir(root) if root else []:
            if PORT_RE.match(name):
                with contextlib.suppress(OSError), open(os.path.join(root, name, "devnum"), encoding="ascii") as f:
                    out[name] = f.read().strip()
    return out


def _running_with_entries() -> list[dict[str, Any]]:
    alive = _hook("alive")
    return [
        vm
        for vm in _hook("load")()
        if vm.get("usb_passthrough") and vm.get("state") in ("running", "paused") and alive(str(vm.get("id")))
    ]


def on_change(
    before: dict[str, str],
    now: dict[str, str],
    vms: list[dict[str, Any]] | None = None,
    devices: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Devices plugged out are taken from their machines and noted; devices plugged in whose entry
    says "attach when plugged in" go to their running machine. Returns what was done, for the log."""
    gone = {p for p in before if p not in now or before[p] != now[p]}
    came = {p for p in now if p not in before or before[p] != now[p]}
    vms = _running_with_entries() if vms is None else vms
    if not vms:
        return []
    devices = plugged() if devices is None else devices
    done: list[str] = []
    for vm in vms:
        done += _unplugged(vm, gone)
        done += _plugged_in(vm, came, devices)
    return done


def _save_notes(vm: dict[str, Any]) -> None:
    _hook("save")(str(vm.get("id")), {"usb_notes": vm.get("usb_notes") or []})


def _unplugged(vm: dict[str, Any], gone: set[str]) -> list[str]:
    vm_id = str(vm.get("id"))
    with _lock:
        attached = dict(_ATTACHED.get(vm_id, {}))
    done = []
    for entry in normalize(vm.get("usb_passthrough") or [], []):
        port = attached.get(entry["key"])
        if not port or port not in gone:
            continue
        with contextlib.suppress(SaidError):
            detach(vm, entry["key"], wait=2.0)
        _note(vm, "vmusb_unplugged", f"{label(entry)} was unplugged.", device=label(entry))
        _save_notes(vm)
        done.append(f"{vm_id}: {label(entry)} unplugged")
    return done


def _plugged_in(vm: dict[str, Any], came: set[str], devices: list[dict[str, Any]]) -> list[str]:
    vm_id = str(vm.get("id"))
    done = []
    for entry in normalize(vm.get("usb_passthrough") or [], devices):
        if not entry["auto_attach"] or entry["match"] == "model":
            continue  # an entry by model: QEMU takes it back by itself, as before
        dev, _why = resolve(entry, devices)
        if dev is None or _port(dev) not in came:
            continue
        try:
            attach(vm, entry["key"], devices)
        except (SaidError, OSError, RuntimeError) as e:
            logger.warning("[VM-%s] USB %s was plugged in but not attached: %s", vm_id, label(entry), e)
            continue
        _note(vm, "vmusb_attached", f"{label(entry)} was plugged in and attached.", device=label(entry))
        _save_notes(vm)
        done.append(f"{vm_id}: {label(entry)} attached")
    return done


def _uevents() -> socket.socket | None:
    """The kernel's device events (readable without root); None where there are none (macOS, some
    containers): the watcher then only looks every few seconds."""
    family = getattr(socket, "AF_NETLINK", None)
    if family is None:
        return None
    try:
        s = socket.socket(family, socket.SOCK_DGRAM, 15)  # NETLINK_KOBJECT_UEVENT
        s.bind((0, 1))
        s.setblocking(False)
        return s
    except OSError as e:
        logger.debug("[VM] no kernel device events, looking every few seconds: %s", e)
        return None


def _wait(events: socket.socket | None, seconds: float) -> None:
    if events is None:
        time.sleep(seconds)
        return
    ready, _, _ = select.select([events], [], [], seconds)
    if ready:
        with contextlib.suppress(OSError):
            while events.recv(16384):
                pass
        time.sleep(0.5)  # the device's files appear a moment after its event


def watch_daemon(every: float = 3.0) -> None:
    """Runs for as long as Kiboto does (supervised); does nothing while no machine has USB entries."""
    from backend.services.supervisor import beat

    events = _uevents()
    before = snapshot()
    while True:
        beat("VmUsbWatch")
        _wait(events, every)
        now = snapshot()
        if now != before:
            try:
                for line in on_change(before, now):
                    logger.info("[VM] %s", line)
            except (OSError, RuntimeError, ValueError) as e:
                logger.warning("[VM] the USB watcher missed a change: %s", e)
            before = now
