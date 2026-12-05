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


def _is_storage(device_dir: str) -> bool:
    """A USB device with a mass-storage interface (a disk, an enclosure, a stick)."""
    return any(_read(f).lower() == "08" for f in glob.glob(os.path.join(device_dir, "*:*", "bInterfaceClass")))


def usb_nodes(
    vid: str,
    pid: str,
    sys_root: str = SYS,
    dev_root: str = DEV,
    storage: list[str] | None = None,
    dirs: list[str] | None = None,
    port: str = "",
) -> list[str]:
    """The device nodes of every plugged-in USB device with that vendor and product; never a hub.
    With `port` (3-1.4), only the device in that socket (ADR 0014: one exact device, not every one
    of the model). `dirs` collects the devices' own folders under /sys (to find the drives under them)."""
    vid, pid = vid.lower().removeprefix("0x"), pid.lower().removeprefix("0x")
    if not (_HEX4.match(vid) and _HEX4.match(pid)):
        return []
    found = []
    for d in sorted(glob.glob(os.path.join(sys_root, "bus", "usb", "devices", port or "*"))):
        if _read(os.path.join(d, "idVendor")).lower().lstrip("0") != vid.lstrip("0"):
            continue
        if _read(os.path.join(d, "idProduct")).lower().lstrip("0") != pid.lstrip("0"):
            continue
        if _read(os.path.join(d, "bDeviceClass")).lower() == "09":
            continue  # a hub: everything behind it would go with it
        if storage is not None and _is_storage(d):
            storage.append(f"{vid}:{pid}")
        if dirs is not None:
            dirs.append(d)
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


def pool_disk_slots(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """The PCI devices the storage pools' drives hang off (C3-3): handed to a machine, the pool's
    drives vanish from the host mid-write and the pool is suspended. The recorded members, and what
    is live now: every imported ZFS pool's drives (a pool imported read-only, or by ZFS's own cache,
    has no members recorded) and every pool mounted under the storage folders."""
    return block_slots(_pool_member_names(sys_root, run), sys_root)


def _pool_member_names(sys_root: str = SYS, run: Run | None = None) -> list[str]:
    """The block devices (sdb, sdb1, dm-3…) the storage pools are made of."""
    from backend.hardware.pal import pool_registry

    paths = [m for row in pool_registry.load() for m in (row.get("members") or []) if isinstance(m, str)]
    done = (run or _run)(["zpool", "status", "-P"], timeout=20)
    # each drive line of the config, by its full path (-P): /dev/disk/by-id/…, /dev/sdX, or a file
    paths += re.findall(r"(?m)^\s+(/\S+)\s", done.stdout or "") if done.returncode == 0 else []
    mounts = (run or _run)(["findmnt", "-rno", "SOURCE,TARGET"], timeout=10)
    for line in (mounts.stdout or "").splitlines() if mounts.returncode == 0 else []:
        source, _, target = line.partition(" ")
        if source.startswith("/dev/") and target.startswith(("/mnt/", "/srv/")):
            paths.append(source.split("[")[0])
    return [os.path.basename(os.path.realpath(p)) for p in paths if os.path.isabs(p) and os.path.exists(p)]


PROC = "/proc"


def busy_disk_slots(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """The PCI devices under the drives the NAS uses outside its pools (AV-9): handed to a machine,
    their driver is unbound under a mounted filesystem or live swap."""
    return block_slots(_busy_names(sys_root, run), sys_root)


def _busy_names(sys_root: str = SYS, run: Run | None = None) -> list[str]:
    """The block devices the NAS really uses: mounted (Docker's data, /boot/efi, a backup drive),
    live swap, held by an assembled md array, active LVM or encryption (holders), part of a mounted
    filesystem made of several drives, or the spare a copy writes to; imported ZFS pools are
    pool_disk_slots'. A drive that only carries a pool's or array's signature, one the NAS has not
    imported or assembled (a guest NAS's own pool behind its card), is not in use here."""
    run = run or _run
    names: set[str] = set()
    uuids: set[str] = set()
    mounts = run(["findmnt", "-rno", "SOURCE,UUID"], timeout=10)
    for line in (mounts.stdout or "").splitlines() if mounts.returncode == 0 else []:
        source, _, uuid = line.partition(" ")
        if source.startswith("/dev/"):
            names.add(os.path.basename(os.path.realpath(source.split("[")[0])))
        if uuid.strip():
            uuids.add(uuid.strip())
    for line in _read(os.path.join(PROC, "swaps")).splitlines()[1:]:
        dev = (line.split() or [""])[0]
        if dev.startswith("/dev/"):
            names.add(os.path.basename(os.path.realpath(dev)))
    for holders in glob.glob(os.path.join(sys_root, "class", "block", "*", "holders")):
        if os.path.isdir(holders) and os.listdir(holders):
            names.add(os.path.basename(os.path.dirname(holders)))
    sigs = run(["lsblk", "-rno", "NAME,FSTYPE,UUID"], timeout=10)
    for line in (sigs.stdout or "").splitlines() if sigs.returncode == 0 else []:
        parts = line.split()
        if len(parts) >= 3 and parts[2] in uuids:  # another drive of a mounted filesystem (btrfs raid)
            names.add(parts[0])
    return sorted(n for n in names | _spare_targets() if n and "/" not in n)


def _spare_targets() -> set[str]:
    """The drives a running copy to a spare writes to (Drive Health, ADR 0018)."""
    from backend.services import spare_copy

    try:
        rows = spare_copy.copies().values()
    except (OSError, ValueError):
        return set()
    return {os.path.basename(str(r.get("spare_dev") or "")) for r in rows if r.get("state") == "running"}


def block_paths(disks: list[str], sys_root: str = SYS) -> set[str]:
    """Where these block devices sit under /sys/devices, and what they are made of (slaves): an
    encrypted or mirrored drive, the drives under it."""
    found: set[str] = set()
    todo, seen = [d for d in disks if d], set()
    while todo:
        name = todo.pop()
        if name in seen or len(seen) > 32:
            continue
        seen.add(name)
        found.add(os.path.realpath(os.path.join(sys_root, "class", "block", name)))
        todo += [os.path.basename(x) for x in glob.glob(os.path.join(sys_root, "class", "block", name, "slaves", "*"))]
    return found


def network_slots(sys_root: str = SYS, run: Run | None = None) -> set[str]:
    """The PCI device of the network port this machine reaches its network through (C3-3): handed
    to a machine, the NAS is gone from the network and only its screen can bring it back."""
    done = (run or _run)(["ip", "-o", "route", "show", "default"], timeout=10)
    found: set[str] = set()
    for words in (done.stdout or "").split("\n"):
        parts = words.split()
        dev = parts[parts.index("dev") + 1] if "dev" in parts[:-1] else ""
        for port in _ports_under(dev, sys_root) if dev else []:
            real = os.path.realpath(os.path.join(sys_root, "class", "net", port, "device"))
            found |= set(re.findall(r"([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", real))
    return found


def _ports_under(dev: str, sys_root: str = SYS, seen: set[str] | None = None) -> list[str]:
    """The physical ports under a network device: itself, or what a bridge (brif), a bond (slaves)
    or a VLAN (lower_*) is made of. The default route is on Kiboto's own VM bridge when one exists,
    and a bridge has no PCI device of its own (the port under it was offered)."""
    seen = seen if seen is not None else set()
    if dev in seen or len(seen) > 32 or "/" in dev:
        return []
    seen.add(dev)
    base = os.path.join(sys_root, "class", "net", dev)
    under = [os.path.basename(p) for p in glob.glob(os.path.join(base, "brif", "*"))]
    under += _read(os.path.join(base, "bonding", "slaves")).split()
    under += [os.path.basename(p)[len("lower_") :] for p in glob.glob(os.path.join(base, "lower_*"))]
    if not under:
        return [dev]
    return [port for u in under for port in _ports_under(u, sys_root, seen)]


def block_slots(disks: list[str], sys_root: str = SYS) -> set[str]:
    """The PCI devices under these block devices, through what they are made of (slaves)."""
    found: set[str] = set()
    for real in block_paths(disks, sys_root):
        found |= set(re.findall(r"([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])", real))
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
    for why, slots in (
        ("pool_disk", pool_disk_slots(sys_root, run)),
        ("busy_disk", busy_disk_slots(sys_root, run)),
        ("network", network_slots(sys_root, run)),
    ):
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
    "busy_disk": (
        "{slot} is the controller of a drive the NAS is using (mounted, swap, or part of an array).",
        "vm_pci_busy_disk",
    ),
    "network": ("{slot} is the network port this NAS is reached through.", "vm_pci_network"),
    "console_gpu": ("{slot} is the graphics card the NAS shows its own screen on.", "vm_pci_console_gpu"),
    "no_iommu": (
        "{slot} has no IOMMU group: turn on VT-d or AMD-Vi (IOMMU) in the firmware first.",
        "vm_pci_no_iommu",
    ),
}


USB_RULES = "/etc/udev/rules.d/71-kiboto-vm-usb.rules"
# what a grant names: vid:pid (every device of the model), vid:pid@port (the one in that socket),
# vid:pid@port#serial (that one, kept by its serial number when made again) (ADR 0014)
USB_ITEM = re.compile(
    r"^(?:0x)?([0-9a-fA-F]{1,4}):(?:0x)?([0-9a-fA-F]{1,4})"
    r"(?:@(\d{1,3}-\d{1,3}(?:\.\d{1,3}){0,6}))?(?:#([A-Za-z0-9._:-]{1,64}))?$"
)


_RULE_SERIAL = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_RULE_PORT = re.compile(r"^\d{1,3}-\d{1,3}(?:\.\d{1,3}){0,6}$")


def _rule_entry(item: tuple[str, ...]) -> tuple[str, str, str, str] | None:
    """(vid, pid, kind, value): kind "model" (every device of it), "port" (the one in that socket)
    or "serial" (the one with that serial number); None for anything else."""
    vid, pid = item[0].lower().removeprefix("0x").zfill(4), item[1].lower().removeprefix("0x").zfill(4)
    kind, value = (item[2], item[3]) if len(item) == 4 else ("model", "")
    if not (re.fullmatch(r"[0-9a-f]{4}", vid) and re.fullmatch(r"[0-9a-f]{4}", pid)):
        return None
    if (kind == "port" and _RULE_PORT.match(value)) or (kind == "serial" and _RULE_SERIAL.match(value)):
        return vid, pid, kind, value
    return (vid, pid, "model", "") if kind == "model" else None


def usb_rule_text(ids: list[tuple[str, ...]], user: str, setfacl: str) -> str:
    """One udev line per device: its node, made again when it is plugged in again or resets (a
    Zigbee stick after a firmware update), gets Kiboto's user's entry too. Only four-hex ids; a
    device kept by its socket or serial number (ADR 0014) gets a line for that one device only."""
    lines = ["# Written by Kiboto: USB devices handed to its virtual machines keep that when made again.\n"]
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*", user):
        return lines[0]
    for vid, pid, kind, value in sorted({e for e in map(_rule_entry, ids) if e}):
        exact = {"port": f'KERNEL=="{value}", ', "serial": f'ATTR{{serial}}=="{value}", '}.get(kind, "")
        lines.append(
            f'ACTION=="add", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", {exact}ATTR{{idVendor}}=="{vid}", '
            f'ATTR{{idProduct}}=="{pid}", ATTR{{bDeviceClass}}!="09", RUN+="{setfacl} -m u:{user}:rw $devnode"\n'
        )
    return "".join(lines)


def _rule_entries(text: str) -> list[tuple[str, str, str, str]]:
    found: list[tuple[str, str, str, str]] = []
    for line in text.splitlines():
        m = re.search(r'ATTR\{idVendor\}=="([0-9a-f]{4})", ATTR\{idProduct\}=="([0-9a-f]{4})"', line)
        if not m:
            continue
        port = re.search(r'KERNEL=="([^"]+)"', line)
        serial = re.search(r'ATTR\{serial\}=="([^"]+)"', line)
        kind, value = ("port", port.group(1)) if port else ("serial", serial.group(1)) if serial else ("model", "")
        entry = _rule_entry((m.group(1), m.group(2), kind, value))
        if entry:
            found.append(entry)
    return found


def keep_usb_rule(
    ids: list[tuple[str, ...]], user: str, setfacl: str, path: str = USB_RULES, run: Run | None = None
) -> bool:
    """Root: the devices granted so far in the rule, with these added (C3-8: a device made again had
    no entry and was lost to its machine until it was restarted). A model kept as one exact device
    now loses its every-device line (ADR 0014), unless this grant asks for the model again. True
    when the file changed."""
    old = ""
    with contextlib.suppress(OSError), open(path, encoding="utf-8") as f:
        old = f.read()
    new = [e for e in map(_rule_entry, ids) if e]
    exact = {(v, p) for v, p, kind, _ in new if kind != "model"}
    asked = {(v, p) for v, p, kind, _ in new if kind == "model"}
    known = [e for e in _rule_entries(old) if e[2] != "model" or (e[0], e[1]) not in exact - asked]
    text = usb_rule_text([*known, *new], user, setfacl)
    if text == old or text.count("\n") < 2:
        return False
    if not os.path.isdir(os.path.dirname(path)):
        return False
    _write_rule(path, text, run)
    return True


def _write_rule(path: str, text: str, run: Run | None) -> None:
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(text)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    os.replace(tmp, path)
    (run or _run)(["udevadm", "control", "--reload"])


def shrink_usb_rule(keep: list[tuple[str, ...]], user: str, setfacl: str, path: str = USB_RULES, run=None) -> bool:
    """Root: the rule keeps only the devices still given to a running machine (OS9-APPSVM-8: a
    device tried once with a machine was handed to the machines' user at every plug, for good).
    It never gains a line here. True when the file changed."""
    old = ""
    with contextlib.suppress(OSError), open(path, encoding="utf-8") as f:
        old = f.read()
    wanted = {e for e in map(_rule_entry, keep) if e}
    known = _rule_entries(old)
    if not known or all(e in wanted for e in known):
        return False
    _write_rule(path, usb_rule_text([e for e in known if e in wanted], user, setfacl), run)
    return True


def _usb_rules_of(items: list[Any]) -> list[tuple[str, tuple[str, ...]]]:
    """(port, rule entry) of each "vid:pid[@port][#serial]" item, as grant_here keeps them."""
    out = []
    for item in items[:64]:
        m = USB_ITEM.match(str(item).strip())
        if m:
            vid, pid, port, serial = m.group(1).lower(), m.group(2).lower(), m.group(3) or "", m.group(4) or ""
            rule = (vid, pid, "serial", serial) if serial else (vid, pid, "port", port) if port else (vid, pid)
            out.append((port, rule))
    return out


def release_here(
    keep: list[Any], drop: list[Any], user: str = "", sys_root: str = SYS, dev_root: str = DEV, run: Run | None = None
) -> dict[str, list[str]]:
    """Root: the devices of `drop` (a machine stopped, or a device was taken from it) lose the
    machines' user's access-list entry, unless a device of `keep` (what the running machines still
    hold) is the same node; the re-plug rule shrinks to `keep`. Nothing is ever granted here."""
    run = run or _run
    user = user or _vm_runtime_user()
    setfacl = shutil.which("setfacl") or "/usr/bin/setfacl"
    kept, dropped = _usb_rules_of(keep), _usb_rules_of(drop)

    def nodes(rows: list[tuple[str, tuple[str, ...]]]) -> set[str]:
        return {n for port, rule in rows for n in usb_nodes(rule[0], rule[1], sys_root, dev_root, port=port)}

    taken = []
    for node in sorted(nodes(dropped) - nodes(kept)):
        if run([setfacl, "-x", f"u:{user}", node]).returncode == 0:
            taken.append(node)
    if sys_root == SYS:
        shrink_usb_rule([rule for _, rule in kept], user, setfacl, run=run)
    return {"usb": taken}


def _vm_runtime_user() -> str:
    """User account running QEMU units on Kiboto OS (`kiboto-vm` when provisioned, else `kiboto`)."""
    import pwd

    from backend.services import vm_unit, web_user

    if web_user.is_on():
        try:
            pwd.getpwnam(vm_unit.VM_USER)
            return vm_unit.VM_USER
        except KeyError:
            return web_user.USER
    return web_user.USER


def grant_here(
    usb: list[Any],
    pci: list[Any],
    user: str = "",
    sys_root: str = SYS,
    dev_root: str = DEV,
    run: Run | None = None,
) -> dict[str, list[str]]:
    """Root: gives Kiboto's user the chosen USB devices and PCI devices (bound to vfio-pci first).
    Refuses the whole request when one PCI device may not go, or a USB disk holds a pool's drives; a
    USB device not plugged in is skipped (QEMU waits for it as before)."""
    run = run or _run
    if not user:
        user = _vm_runtime_user()
    setfacl = shutil.which("setfacl") or "/usr/bin/setfacl"
    slots = [full_slot(s) for s in pci[:8]]
    for slot in slots:
        why = check_pci(slot, sys_root, run)
        if why:
            sentence, key = _PCI_WHY[why]
            raise SaidError(sentence.format(slot=slot), key, slot=slot)
    found = []
    pool: set[str] | None = None
    for item in usb[:16]:
        m = USB_ITEM.match(str(item).strip())
        if not m:
            continue
        vid, pid, port, serial = m.group(1).lower(), m.group(2).lower(), m.group(3) or "", m.group(4) or ""
        storage: list[str] = []
        dirs: list[str] = []
        nodes = usb_nodes(vid, pid, sys_root, dev_root, storage, dirs, port=port)
        if storage:  # a disk or an enclosure: never one holding a pool's drives (like the PCI rule)
            if pool is None:  # nor one the NAS uses otherwise: mounted, swap, an array's member
                pool = block_paths(_pool_member_names(sys_root, run) + _busy_names(sys_root, run), sys_root)
            under = [os.path.realpath(d).rstrip("/") + "/" for d in dirs]
            if any(p.startswith(u) for p in pool for u in under):
                device = f"{vid}:{pid}"[:9]
                raise SaidError(f"{device} holds drives of a storage pool.", "vm_usb_pool_disk", device=device)
        rule = (vid, pid, "serial", serial) if serial else (vid, pid, "port", port) if port else (vid, pid)
        found.append((rule, nodes, storage))
    granted: dict[str, list[str]] = {"usb": [], "pci": []}
    ids = []
    for rule, nodes, storage in found:
        for node in nodes:
            if run([setfacl, "-m", f"u:{user}:rw", node]).returncode == 0:
                granted["usb"].append(node)
        # kept for a re-plug only when it was granted now and is not a disk: the rule stays, and a
        # second enclosure of the same model holding a pool must never get the entry by itself
        if nodes and not storage:
            ids.append(rule)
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


def grant(vm: dict[str, Any], usb: list[str] | None = None) -> dict[str, list[str]]:
    """The web side: before a machine starts on Kiboto OS, its devices through the root service.
    `usb` names the exact devices (vm_usb.grant_items, ADR 0014); without it, every device of each
    entry's model, as before."""
    from backend import door
    from backend.services import vm_host

    if usb is None:
        usb = [
            f"{str(u.get('vendor_id', '')).lower().removeprefix('0x')}:{str(u.get('product_id', '')).lower().removeprefix('0x')}"
            for u in vm.get("usb_passthrough") or []
            if isinstance(u, dict)
        ]
    pci = [p["slot"] for p in vm_host._sanitize_pci_list(vm.get("pci_passthrough"))]
    if not usb and not pci:
        return {"usb": [], "pci": []}
    return door.via("vm.grant_devices", grant_here, usb=usb, pci=pci) or {"usb": [], "pci": []}
