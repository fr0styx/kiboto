"""USB and PCI devices for a virtual machine on Kiboto OS (A6).

QEMU runs as Kiboto's own user there (in the machine's own unit, vm_unit), and the device nodes a
passthrough needs belong to root: /dev/bus/usb/BBB/DDD for a USB device, /dev/vfio/<group> for a
PCI one, which must also be handed to the vfio-pci driver first. Before a machine starts, the root
service gives Kiboto's user the chosen devices and nothing else (an access-list entry on each
node; a USB device plugged in again gets a fresh node without it). What is never handed over: a
USB hub, a PCI bridge, and the controller the system disk hangs off.

Elsewhere (Companion in a container) the container's own device rules apply, as before.
"""

import contextlib
import glob
import os
import re
import shutil
import subprocess
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.errors import SaidError

SYS = "/sys"
DEV = "/dev"
_HEX4 = re.compile(r"^[0-9a-f]{1,4}$")
_SLOT = re.compile(r"^(?:([0-9a-f]{4}):)?([0-9a-f]{2}:[0-9a-f]{2}\.[0-7])$")
Run = Callable[..., subprocess.CompletedProcess[str]]


def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)  # noqa: S603


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _write(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def usb_nodes(vid: str, pid: str, sys_root: str = SYS, dev_root: str = DEV) -> list[str]:
    """The device nodes of every plugged-in USB device with that vendor and product; never a hub."""
    vid, pid = vid.lower().removeprefix("0x"), pid.lower().removeprefix("0x")
    if not (_HEX4.match(vid) and _HEX4.match(pid)):
        return []
    found = []
    for d in sorted(glob.glob(os.path.join(sys_root, "bus", "usb", "devices", "*"))):
        if _read(os.path.join(d, "idVendor")).lower().lstrip("0") != vid.lstrip("0"):
            continue
        if _read(os.path.join(d, "idProduct")).lower().lstrip("0") != pid.lstrip("0"):
            continue
        if _read(os.path.join(d, "bDeviceClass")).lower() == "09":
            continue  # a hub: everything behind it would go with it
        try:
            bus, num = int(_read(os.path.join(d, "busnum"))), int(_read(os.path.join(d, "devnum")))
        except ValueError:
            continue
        node = os.path.join(dev_root, "bus", "usb", f"{bus:03d}", f"{num:03d}")
        if os.path.exists(node):
            found.append(node)
    return found


def full_slot(slot: str) -> str:
    m = _SLOT.match(str(slot or "").strip().lower())
    if not m:
        raise SaidError(f"{slot} is not a PCI address.", "vm_pci_bad_slot", slot=str(slot)[:20])
    return f"{m.group(1) or '0000'}:{m.group(2)}"


def system_disk_slots(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """The PCI devices the system disk hangs off (its controller and the bridges above it)."""
    done = (run or _run)(["findmnt", "-no", "SOURCE", "/"], timeout=10)
    source = (done.stdout or "").strip().split("[")[0]
    disk = os.path.basename(os.path.realpath(source)) if source.startswith("/dev/") else ""
    return block_slots([disk], sys_root) if disk else set()


def pool_disk_slots(sys_root: str = SYS) -> set[str]:
    """The PCI devices the storage pools' drives hang off (C3-3): handed to a machine, the pool's
    drives vanish from the host mid-write and the pool is suspended."""
    from backend.hardware.pal import pool_registry

    names = []
    for row in pool_registry.load():
        for member in row.get("members") or []:
            if isinstance(member, str) and os.path.isabs(member) and os.path.exists(member):
                names.append(os.path.basename(os.path.realpath(member)))
    return block_slots(names, sys_root)


def network_slots(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """The PCI device of the network port this machine reaches its network through (C3-3): handed
    to a machine, the NAS is gone from the network and only its screen can bring it back."""
    done = (run or _run)(["ip", "-o", "route", "show", "default"], timeout=10)
    found: set[str] = set()
    for words in (done.stdout or "").split("\n"):
        parts = words.split()
        dev = parts[parts.index("dev") + 1] if "dev" in parts[:-1] else ""
        if dev:
            real = os.path.realpath(os.path.join(sys_root, "class", "net", dev, "device"))
            found |= set(re.findall(r"([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", real))
    return found


def block_slots(disks: list[str], sys_root: str = SYS) -> set[str]:
    """The PCI devices under these block devices, through what they are made of (slaves)."""
    found: set[str] = set()
    todo, seen = [d for d in disks if d], set()
    while todo:  # an encrypted or mirrored system disk: the drives under it (slaves)
        name = todo.pop()
        if name in seen or len(seen) > 32:
            continue
        seen.add(name)
        real = os.path.realpath(os.path.join(sys_root, "class", "block", name))
        found |= set(re.findall(r"([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", real))
        todo += [os.path.basename(x) for x in glob.glob(os.path.join(sys_root, "class", "block", name, "slaves", "*"))]
    return found


def pci_group(slot: str, sys_root: str = SYS) -> str:
    link = os.path.join(sys_root, "bus", "pci", "devices", slot, "iommu_group")
    return os.path.basename(os.readlink(link)) if os.path.islink(link) else ""


def check_pci(slot: str, sys_root: str = SYS, run: Run | None = None) -> str:
    """Why this PCI device may not be handed to a machine ("" when it may)."""
    base = os.path.join(sys_root, "bus", "pci", "devices", slot)
    if not os.path.isdir(base):
        return "no_device"
    if _is_bridge(sys_root, slot):
        return "bridge"
    disk = system_disk_slots(sys_root, run)
    if slot in disk:  # said first: no firmware switch makes this one possible
        return "system_disk"
    group = pci_group(slot, sys_root)
    if not group:
        return "no_iommu"
    # the whole group goes to the machine together: none of it may carry the system disk
    members = {
        os.path.basename(m) for m in glob.glob(os.path.join(sys_root, "kernel", "iommu_groups", group, "devices", "*"))
    }
    if any(m in disk and not _is_bridge(sys_root, m) for m in members):
        return "system_disk"
    for why, slots in (("pool_disk", pool_disk_slots(sys_root)), ("network", network_slots(sys_root, run))):
        if any(m in slots and not _is_bridge(sys_root, m) for m in members | {slot}):
            return why
    if any(
        _read(os.path.join(sys_root, "bus", "pci", "devices", m, "boot_vga")).strip() == "1" for m in members | {slot}
    ):
        return "console_gpu"  # the screen the machine shows its console and its recovery on
    return ""


def _is_bridge(sys_root: str, slot: str) -> bool:
    cls = _read(os.path.join(sys_root, "bus", "pci", "devices", slot, "class")).lower()
    return cls.startswith(("0x0604", "0x0600"))


_PCI_WHY = {
    "no_device": ("There is no PCI device {slot}.", "vm_pci_no_device"),
    "bridge": ("{slot} is a bridge: everything behind it would go with it.", "vm_pci_bridge"),
    "system_disk": ("{slot} is the controller of the system disk.", "vm_pci_system_disk"),
    "pool_disk": ("{slot} is the controller of a storage pool's drives.", "vm_pci_pool_disk"),
    "network": ("{slot} is the network port this NAS is reached through.", "vm_pci_network"),
    "console_gpu": ("{slot} is the graphics card the NAS shows its own screen on.", "vm_pci_console_gpu"),
    "no_iommu": (
        "{slot} has no IOMMU group: turn on VT-d or AMD-Vi (IOMMU) in the firmware first.",
        "vm_pci_no_iommu",
    ),
}


USB_RULES = "/etc/udev/rules.d/71-kiboto-vm-usb.rules"


def usb_rule_text(ids: list[tuple[str, str]], user: str, setfacl: str) -> str:
    """One udev line per device: its node, made again when it is plugged in again or resets (a
    Zigbee stick after a firmware update), gets Kiboto's user's entry too. Only four-hex ids."""
    lines = ["# Written by Kiboto: USB devices handed to its virtual machines keep that when made again.\n"]
    for vid, pid in sorted(set(ids)):
        v, p = vid.lower().removeprefix("0x").zfill(4), pid.lower().removeprefix("0x").zfill(4)
        if (
            re.fullmatch(r"[0-9a-f]{4}", v)
            and re.fullmatch(r"[0-9a-f]{4}", p)
            and re.fullmatch(r"[a-z_][a-z0-9_-]*", user)
        ):
            lines.append(
                f'ACTION=="add", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ATTR{{idVendor}}=="{v}", '
                f'ATTR{{idProduct}}=="{p}", RUN+="{setfacl} -m u:{user}:rw $devnode"\n'
            )
    return "".join(lines)


def keep_usb_rule(
    ids: list[tuple[str, str]], user: str, setfacl: str, path: str = USB_RULES, run: Run | None = None
) -> bool:
    """Root: the devices granted so far in the rule, with these added (C3-8: a device made again had
    no entry and was lost to its machine until it was restarted). True when the file changed."""
    old = ""
    with contextlib.suppress(OSError), open(path, encoding="utf-8") as f:
        old = f.read()
    known = re.findall(r'ATTR\{idVendor\}=="([0-9a-f]{4})", ATTR\{idProduct\}=="([0-9a-f]{4})"', old)
    text = usb_rule_text([*known, *ids], user, setfacl)
    if text == old or text.count("\n") < 2:
        return False
    if not os.path.isdir(os.path.dirname(path)):
        return False
    with open(path + ".new", "w", encoding="utf-8") as f:
        f.write(text)
    os.chmod(path + ".new", 0o644)
    os.replace(path + ".new", path)
    (run or _run)(["udevadm", "control", "--reload"])
    return True


def grant_here(
    usb: list[Any],
    pci: list[Any],
    user: str = "",
    sys_root: str = SYS,
    dev_root: str = DEV,
    run: Run | None = None,
) -> dict[str, list[str]]:
    """Root: gives Kiboto's user the chosen USB devices and PCI devices (bound to vfio-pci first).
    Refuses the whole request when one PCI device may not go; a USB device not plugged in is skipped
    (QEMU waits for it as before)."""
    run = run or _run
    if not user:
        from backend.services import web_user

        user = web_user.USER
    setfacl = shutil.which("setfacl") or "/usr/bin/setfacl"
    slots = [full_slot(s) for s in pci[:8]]
    for slot in slots:
        why = check_pci(slot, sys_root, run)
        if why:
            sentence, key = _PCI_WHY[why]
            raise SaidError(sentence.format(slot=slot), key, slot=slot)
    granted: dict[str, list[str]] = {"usb": [], "pci": []}
    ids = []
    for item in usb[:16]:
        vid, _, pid = str(item).partition(":")
        ids.append((vid, pid))
        for node in usb_nodes(vid, pid, sys_root, dev_root):
            if run([setfacl, "-m", f"u:{user}:rw", node]).returncode == 0:
                granted["usb"].append(node)
    if ids and sys_root == SYS:
        keep_usb_rule(ids, user, setfacl, run=run)
    if slots:
        run(["modprobe", "vfio-pci"])
    for slot in slots:
        base = os.path.join(sys_root, "bus", "pci", "devices", slot)
        link = os.path.join(base, "driver")
        driver = os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""
        if driver != "vfio-pci":
            _write(os.path.join(base, "driver_override"), "vfio-pci")
            if driver:
                _write(os.path.join(base, "driver", "unbind"), slot)
            _write(os.path.join(sys_root, "bus", "pci", "drivers_probe"), slot)
        node = os.path.join(dev_root, "vfio", pci_group(slot, sys_root))
        if run([setfacl, "-m", f"u:{user}:rw", node]).returncode == 0:
            granted["pci"].append(node)
        logger.info("[VM] PCI %s handed to vfio-pci (was %s) for a machine", slot, driver or "no driver")
    return granted


def grant(vm: dict[str, Any]) -> dict[str, list[str]]:
    """The web side: before a machine starts on Kiboto OS, its devices through the root service."""
    from backend import door
    from backend.services import vm_host

    usb = [
        f"{str(u.get('vendor_id', '')).lower().removeprefix('0x')}:{str(u.get('product_id', '')).lower().removeprefix('0x')}"
        for u in vm.get("usb_passthrough") or []
        if isinstance(u, dict)
    ]
    pci = [p["slot"] for p in vm_host._sanitize_pci_list(vm.get("pci_passthrough"))]
    if not usb and not pci:
        return {"usb": [], "pci": []}
    return door.via("vm.grant_devices", grant_here, usb=usb, pci=pci) or {"usb": [], "pci": []}
