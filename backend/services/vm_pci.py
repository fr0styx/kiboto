"""The PCI and graphics card page for virtual machines (ADR 0013).

The page lists the machine's PCI devices as the hardware groups them (IOMMU groups), with names
from the PCI ID list that `pciutils` ships, what each is used for now, and why a device can't be
handed to a machine (the refusals of vm_passthrough.check_pci, in plain words).

On Kiboto OS Kiboto prepares the machine by itself, each step only on an admin's request with
their password, which the root service checks against its own copy (ssh_admin._reauth):

- turn on the IOMMU for the next start (fixed kernel flags in a GRUB file of Kiboto's own) and
  load vfio-pci at boot;
- keep a card for machines from the start (off by default, per device): vfio-pci claims it before
  its own driver loads, for cards whose driver can't let go while the NAS runs.

Both take effect at the next start, which the person does: Kiboto never restarts the machine. On
the Companion the page is read-only and says how the host does it.
"""

from __future__ import annotations

import contextlib
import glob
import json
import os
import re
import subprocess
import time
from typing import Any

from backend.config import logger
from backend.errors import SaidError
from backend.services import vm_passthrough as vp

SYS = "/sys"
PROC = "/proc"
PCI_IDS = ("/usr/share/misc/pci.ids", "/usr/share/hwdata/pci.ids", "/usr/share/pci.ids")
# what Kiboto writes, on Kiboto OS only, and only on an admin's request
IOMMU_CFG = "/etc/default/grub.d/92-kiboto-iommu.cfg"
VFIO_LOAD = "/etc/modules-load.d/kiboto-vfio.conf"
VFIO_EARLY = "/etc/modprobe.d/kiboto-vfio.conf"
VFIO_HOOK = "/etc/initramfs-tools/hooks/kiboto-vfio"
RESERVED = "/etc/kiboto/vfio-reserved.json"
FLAGS = {"intel": ("intel_iommu=on", "iommu=pt"), "amd": ("iommu=pt",)}
KNOWN_FLAGS = frozenset({"intel_iommu=on", "amd_iommu=on", "iommu=pt"})
_HEADER = "# Written by Kiboto (VMs, PCI and graphics cards). Kiboto changes this file itself.\n"
# the host drivers a kept card must wait for, by vendor (graphics cards and their sound part)
_HOST_DRIVERS = {
    "10de": ("nouveau", "nvidia", "nvidiafb", "snd_hda_intel"),
    "1002": ("amdgpu", "radeon", "snd_hda_intel"),
    "8086": ("i915", "xe", "snd_hda_intel"),
}
_DRIVER = re.compile(r"^[a-z0-9_]{1,40}$")
_ID = re.compile(r"^[0-9a-f]{4}$")
Run = vp.Run
_names_cache: dict[tuple[str, float], dict[str, str]] = {}


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


# --- names and kinds -----------------------------------------------------------------------------
def _ids_file() -> str:
    return next((p for p in PCI_IDS if os.path.isfile(p)), "")


def names(wanted: set[tuple[str, str]], path: str | None = None) -> dict[str, str]:
    """{"vvvv": vendor name, "vvvv:dddd": device name} for the ids wanted, read from pci.ids (the
    vendor list ends where the class list starts). {} without the file."""
    path = _ids_file() if path is None else path
    if not path or not wanted:
        return {}
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return {}
    cached = _names_cache.get((path, stamp))
    if cached is not None and all(v in cached and f"{v}:{d}" in cached for v, d in wanted):
        return cached
    vendors = {v for v, _ in wanted}
    out: dict[str, str] = dict(cached or {})
    vendor = ""
    with contextlib.suppress(OSError), open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.startswith("C "):
                break
            if not line.strip() or line.startswith("#") or line.startswith("\t\t"):
                continue
            if not line.startswith("\t"):
                vendor = line[:4].lower()
                if vendor in vendors:
                    out[vendor] = line[4:].strip()
            elif vendor in vendors:
                device = line[1:5].lower()
                if (vendor, device) in wanted:
                    out[f"{vendor}:{device}"] = line[5:].strip()
    for v, d in wanted:  # asked and not in the list: not looked for again until the file changes
        out.setdefault(v, "")
        out.setdefault(f"{v}:{d}", "")
    _names_cache.clear()
    _names_cache[(path, stamp)] = out
    return out


def kind_of(class_code: str, function: str = "0") -> str:
    """What a device is, in a word the page translates."""
    c = class_code.lower().removeprefix("0x")[:4]
    if c.startswith("03"):
        return "graphics"
    if c == "0403":
        return "graphics_audio" if function != "0" else "audio"
    if c.startswith("04"):
        return "media"
    if c == "0c03":
        return "usb"
    if c.startswith("02"):
        return "network"
    if c == "0108":
        return "nvme"
    if c.startswith("01"):
        return "storage"
    if c in ("0604", "0600", "0601", "0680"):
        return "bridge"
    return "other"


# --- what the hardware and the kernel say ----------------------------------------------------------
def cpu_vendor(proc: str = PROC) -> str:
    text = _read(os.path.join(proc, "cpuinfo"))
    if "GenuineIntel" in text:
        return "intel"
    if "AuthenticAMD" in text:
        return "amd"
    return ""


def interrupt_remapping(sys_root: str = SYS) -> str:
    """ "yes", "no" or "" (can't tell): Intel says it in each unit's extended capabilities (bit 3),
    an AMD IOMMU always has it."""
    units = glob.glob(os.path.join(sys_root, "class", "iommu", "*"))
    if any(os.path.basename(u).startswith("ivhd") for u in units):
        return "yes"
    caps = [c for c in (_read(os.path.join(u, "intel-iommu", "ecap")) for u in units) if c]
    if not caps:
        return ""
    try:
        return "yes" if all(int(c, 16) & 0x8 for c in caps) else "no"
    except ValueError:
        return ""


def written_flags(path: str | None = None) -> list[str]:
    """The kernel flags Kiboto's GRUB file adds (only the fixed ones it writes), for boot copies too."""
    text = _read(IOMMU_CFG if path is None else path)
    return [w for w in re.findall(r"[a-z_]+=[a-z]+", text) if w in KNOWN_FLAGS]


def reserved_slots(path: str | None = None) -> list[str]:
    try:
        with open(RESERVED if path is None else path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        return []
    slots = doc.get("slots") if isinstance(doc, dict) else None
    return [s for s in slots or [] if isinstance(s, str) and vp._SLOT.match(s)]


def checklist(sys_root: str = SYS, proc: str = PROC) -> list[dict[str, str]]:
    """What a passthrough needs, each "ok", "todo" (Kiboto can do it), "restart" (done, at the next
    start), "firmware" (only the firmware's own settings change it) or "check" (can't tell)."""
    groups = bool(glob.glob(os.path.join(sys_root, "kernel", "iommu_groups", "*")))
    cmdline = _read(os.path.join(proc, "cmdline")).split()
    needed = FLAGS.get(cpu_vendor(proc), ())
    active = bool(needed) and all(f in cmdline for f in needed)
    written = bool(needed) and all(f in written_flags() for f in needed)
    vfio_now = os.path.isdir(os.path.join(sys_root, "module", "vfio_pci"))
    remap = interrupt_remapping(sys_root)
    return [
        {"id": "firmware", "state": "ok" if groups else ("firmware" if active else "check")},
        {"id": "flags", "state": "ok" if active else ("restart" if written else "todo")},
        {"id": "vfio", "state": "ok" if vfio_now else ("restart" if os.path.exists(VFIO_LOAD) else "todo")},
        {"id": "remap", "state": {"yes": "ok", "no": "firmware"}.get(remap, "check")},
        {"id": "above4g", "state": "check"},
    ]


# --- the page ------------------------------------------------------------------------------------
def _known(sys_root: str, run: Run | None) -> dict[str, set[str]]:
    """The devices check_pci refuses, found once for the whole page."""
    return {
        "system_disk": vp.system_disk_slots(sys_root, run),
        "pool_disk": vp.pool_disk_slots(sys_root, run),
        "busy_disk": vp.busy_disk_slots(sys_root, run),
        "network": vp.network_slots(sys_root, run),
    }


def _held_by_machines() -> dict[str, str]:
    """slot -> the name of the running machine that has it."""
    from backend.services import vm_qemu

    held: dict[str, str] = {}
    for vm in vm_qemu.load_vms():
        if vm.get("state") not in ("running", "paused") or not vm_qemu.is_machine_running(str(vm.get("id"))):
            continue
        for dev in vm.get("pci_passthrough") or []:
            if isinstance(dev, dict) and dev.get("slot"):
                held[vp.full_slot(str(dev["slot"]))] = str(vm.get("name") or vm.get("id"))
    return held


def _device(slot: str, sys_root: str) -> dict[str, Any]:
    base = os.path.join(sys_root, "bus", "pci", "devices", slot)
    link = os.path.join(base, "driver")
    method = _read(os.path.join(base, "reset_method"))
    class_code = _read(os.path.join(base, "class")).lower().removeprefix("0x")
    boot_vga = _read(os.path.join(base, "boot_vga")) == "1"
    render_nodes = sorted(os.path.basename(p) for p in glob.glob(os.path.join(base, "drm", "renderD*")))
    return {
        "slot": slot,
        "vendor_id": _read(os.path.join(base, "vendor")).lower().removeprefix("0x"),
        "device_id": _read(os.path.join(base, "device")).lower().removeprefix("0x"),
        "class_code": class_code,
        "driver": os.path.basename(os.path.realpath(link)) if os.path.exists(link) else "",
        "boot_vga": boot_vga,
        "render_node": bool(render_nodes),
        "render_nodes": render_nodes,
        "is_primary_render_gpu": ("renderD128" in render_nodes) or (class_code.startswith("03") and boot_vga),
        # no reset of its own (or only the whole bus): such cards often hang a second start
        "may_not_reset": os.path.exists(os.path.join(base, "reset_method")) and method in ("", "bus"),
    }


def _state(dev: dict[str, Any], managed: bool, held: dict[str, str], reserved: set[str]) -> str:
    if dev["slot"] in held:
        return "in_use"
    if dev["slot"] in reserved and dev["driver"] != "vfio-pci":
        return "reserved"
    if dev["driver"] == "vfio-pci":
        return "ready"
    return "at_start" if managed and not dev["why"] else "nas"


def _why(slot: str, members: set[str], dev: dict[str, Any], known: dict[str, set[str]], sys_root: str) -> str:
    """check_pci's answer, with the slow lookups done once for the page (known)."""
    if dev["class_code"].startswith(("0604", "0600")):
        return "bridge"

    def hit(slots: set[str]) -> bool:
        return any(m in slots and not vp._is_bridge(sys_root, m) for m in members | {slot})

    if slot in known["system_disk"] or hit(known["system_disk"]):
        return "system_disk"
    for why in ("pool_disk", "busy_disk", "network"):
        if hit(known[why]):
            return why
    if any(_read(os.path.join(sys_root, "bus", "pci", "devices", m, "boot_vga")) == "1" for m in members | {slot}):
        return "console_gpu"
    return ""


def _warnings(dev: dict[str, Any], app_gpus: bool) -> list[str]:
    out = []
    if dev["kind"] == "graphics" and dev["render_node"] and app_gpus and not dev["why"]:
        out.append("apps_use")
    if dev["may_not_reset"] and dev["kind"] in ("graphics", "graphics_audio"):
        out.append("may_not_reset")
    return out


def _groups(sys_root: str) -> list[tuple[str, list[str]]]:
    root = os.path.join(sys_root, "kernel", "iommu_groups")
    names_ = os.listdir(root) if os.path.isdir(root) else []
    out = []
    for g in sorted(names_, key=lambda x: int(x) if x.isdigit() else 10**9):
        devices = os.path.join(root, g, "devices")
        out.append((g, sorted(os.listdir(devices)) if os.path.isdir(devices) else []))
    return out


def page(sys_root: str = SYS, proc: str = PROC, run: Run | None = None, managed: bool | None = None) -> dict[str, Any]:
    """Everything the page shows: the groups and their devices, the checklist, what is kept."""
    from backend import runtime

    managed = runtime.managed_host() if managed is None else managed
    groups = _groups(sys_root)
    known = _known(sys_root, run) if groups else {"system_disk": set(), "pool_disk": set(), "network": set()}
    held = _held_by_machines() if groups else {}
    reserved = set(reserved_slots())
    rows = []
    for gid, slots in groups:
        devs = [_device(s, sys_root) for s in slots]
        members = {d["slot"] for d in devs}
        for d in devs:
            d["kind"] = kind_of(d["class_code"], d["slot"].rsplit(".", 1)[-1])
            d["why"] = _why(d["slot"], members, d, known, sys_root)
        rows.append((gid, devs))
    wanted = {(d["vendor_id"], d["device_id"]) for _, devs in rows for d in devs if _ID.match(d["vendor_id"])}
    found = names(wanted)
    app_gpus = any(d["render_node"] and not d["why"] for _, devs in rows for d in devs) and _apps_use_gpu()
    out_groups = []
    for gid, devs in rows:
        for d in devs:
            d["vendor"] = found.get(d["vendor_id"], "")
            d["name"] = found.get(f"{d['vendor_id']}:{d['device_id']}", "")
            d["state"] = _state(d, managed, held, reserved)
            d["used_by"] = held.get(d["slot"], "")
            d["reserved"] = d["slot"] in reserved
            d["warnings"] = _warnings(d, app_gpus)
            d["why_key"] = f"srv.{vp._PCI_WHY[d['why']][1]}" if d["why"] else ""
        together = sum(1 for d in devs if d["kind"] != "bridge") > 1
        out_groups.append({"group": gid, "together": together, "devices": devs})
    return {
        "managed": managed,
        "iommu": bool(groups),
        "cpu": cpu_vendor(proc),
        "names": bool(_ids_file()),
        "checklist": checklist(sys_root, proc),
        "groups": out_groups,
        "reserved": sorted(reserved),
    }


def _apps_use_gpu() -> bool:
    """An app (a container) has the graphics card's render nodes (/dev/dri) mapped: Jellyfin,
    Frigate, the AI model servers. Read from Docker, never from the drives."""
    from backend import docker_client

    try:
        for c in docker_client.call("GET", "/containers/json", timeout=5)[:200]:
            info = docker_client.call("GET", f"/containers/{c.get('Id', '')[:64]}/json", timeout=5)
            for dev in (info.get("HostConfig") or {}).get("Devices") or []:
                if str(dev.get("PathOnHost") or "").startswith("/dev/dri"):
                    return True
    except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as e:
        logger.debug("[VM] could not ask Docker which apps use the graphics card: %s", e)
    return False


# --- root's side: the GRUB flags and the early binding --------------------------------------------
def _put(path: str, text: str, mode: int = 0o644) -> bool:
    """True when the file changed."""
    from backend.fsutil import atomic_write_text

    if _read(path) == text.strip():
        return False
    atomic_write_text(path, text, mode)
    return True


def _gone(path: str) -> bool:
    try:
        os.remove(path)
    except FileNotFoundError:
        return False
    return True


def _must_be_kiboto_os() -> None:
    from backend import runtime

    if not runtime.managed_host():
        raise SaidError("Only Kiboto OS prepares the machine for passthrough itself.", "vmpci_only_os")


def iommu_here(on: bool, run: Run | None = None, proc: str = PROC) -> dict[str, Any]:
    """Root: the IOMMU flags (fixed, by the processor's maker) and vfio-pci at boot, or neither."""
    _must_be_kiboto_os()
    run = run or vp._run  # vm_passthrough's runner: the commands are fixed lists
    if on:
        flags = FLAGS.get(cpu_vendor(proc))
        if not flags:
            raise SaidError("Kiboto knows the IOMMU flags of Intel and AMD processors only.", "vmpci_cpu_unknown")
        text = _HEADER + f'GRUB_CMDLINE_LINUX_DEFAULT="$GRUB_CMDLINE_LINUX_DEFAULT {" ".join(flags)}"\n'
        changed = _put(IOMMU_CFG, text)
        _put(VFIO_LOAD, _HEADER + "vfio\nvfio_iommu_type1\nvfio_pci\n")
    else:
        if reserved_slots():
            raise SaidError("Stop keeping cards for machines first.", "vmpci_still_kept")
        flags = ()
        changed = _gone(IOMMU_CFG)
        _gone(VFIO_LOAD)
    if changed:
        done = run(["update-grub"], timeout=300)
        if done.returncode != 0:
            raise RuntimeError(f"update-grub failed: {(done.stderr or done.stdout or '').strip()[:200]}")
    logger.warning("[VM] IOMMU flags %s for the next start", "written" if on else "removed")
    return {"on": bool(on), "flags": list(flags), "restart": changed}


def _same_model_elsewhere(members: set[str], keep: set[str], sys_root: str) -> str:
    """A device outside the group of the same model: the kernel keeps cards by model (ids=), so it
    would be kept too, and it may be the card the NAS uses."""
    base = os.path.join(sys_root, "bus", "pci", "devices")
    ids = {(_read(os.path.join(base, m, "vendor")), _read(os.path.join(base, m, "device"))) for m in members}
    for d in sorted(glob.glob(os.path.join(base, "*"))):
        slot = os.path.basename(d)
        if slot in members or slot in keep:
            continue
        if (_read(os.path.join(d, "vendor")), _read(os.path.join(d, "device"))) in ids:
            return slot
    return ""


def early_text(slots: list[str], sys_root: str = SYS) -> str:
    """The modprobe file: vfio-pci takes these models first, before each host driver loads."""
    ids, drivers = set(), set()
    for slot in slots:
        base = os.path.join(sys_root, "bus", "pci", "devices", slot)
        vid = _read(os.path.join(base, "vendor")).lower().removeprefix("0x")
        did = _read(os.path.join(base, "device")).lower().removeprefix("0x")
        if not (_ID.match(vid) and _ID.match(did)):
            continue
        ids.add(f"{vid}:{did}")
        link = os.path.join(base, "driver")
        now = os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""
        drivers |= {
            d for d in (now, *_HOST_DRIVERS.get(vid, ())) if _DRIVER.match(d) and d not in ("vfio-pci", "vfio_pci")
        }
    if not ids:
        return ""
    lines = [_HEADER, f"options vfio-pci ids={','.join(sorted(ids))}\n"]
    lines += [f"softdep {d} pre: vfio-pci\n" for d in sorted(drivers)]
    return "".join(lines)


HOOK_TEXT = (
    "#!/bin/sh\n"
    "# Written by Kiboto: vfio-pci in the early start, for cards kept for virtual machines.\n"
    'PREREQ=""\n'
    'prereqs() { echo "$PREREQ"; }\n'
    'case "$1" in prereqs) prereqs; exit 0;; esac\n'
    ". /usr/share/initramfs-tools/hook-functions\n"
    "manual_add_modules vfio vfio_iommu_type1 vfio_pci\n"
)


def _group_members(slot: str, sys_root: str) -> set[str]:
    """The device and the rest of its IOMMU group, without bridges: they go to a machine together."""
    group = vp.pci_group(slot, sys_root)
    pattern = os.path.join(sys_root, "kernel", "iommu_groups", group, "devices", "*")
    members = {os.path.basename(m) for m in glob.glob(pattern)} if group else set()
    return {m for m in members | {slot} if not vp._is_bridge(sys_root, m)}


def reserve_here(slot: str, on: bool, sys_root: str = SYS, run: Run | None = None) -> dict[str, Any]:
    """Root: keep a card (with the rest of its group) for machines from the next start, or stop."""
    _must_be_kiboto_os()
    run = run or vp._run  # vm_passthrough's runner: the commands are fixed lists
    slot = vp.full_slot(slot)
    members = _group_members(slot, sys_root)
    keep = set(reserved_slots())
    if on:
        for m in sorted(members):
            why = vp.check_pci(m, sys_root, run)
            if why:
                sentence, key = vp._PCI_WHY[why]
                raise SaidError(sentence.format(slot=m), key, slot=m)
        other = _same_model_elsewhere(members, keep, sys_root)
        if other:
            raise SaidError(
                f"{other} is the same model as {slot}: keeping one would keep both, so neither is kept.",
                "vmpci_same_model",
                slot=slot,
                other=other,
            )
        keep |= members
    else:
        keep -= members
    every_kernel = _write_early(sorted(keep), sys_root, run)
    logger.warning("[VM] PCI %s %s for machines from the next start", slot, "kept" if on else "no longer kept")
    return {"reserved": sorted(keep), "restart": True, "every_kernel": every_kernel}


# every installed kernel's start-up image, so starting an older kernel keeps the cards too (AV-22);
# a boot copy made before this change (a snapshot of the system disk) keeps its own older image
INITRAMFS = ["update-initramfs", "-u", "-k", "all"]
INITRAMFS_NOW = ["update-initramfs", "-u"]  # the running kernel's only: one older kernel's failed
# every run of one change ends inside the time the root service gives it (door.LONG["vm.reserve_pci"],
# 900 s): the web side never gives up while root still writes the start-up images
BUDGET = 840
FIRST_RUN = 480
_clock = time.monotonic


def _made(run: Run, cmd: list[str], timeout: float) -> tuple[str, bool]:
    """('' when the start-up image was made, else why not; whether it took too long)."""
    try:
        done = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "it took too long", True
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)[:200] or "it failed", False
    return ("" if done.returncode == 0 else (done.stderr or done.stdout or "").strip()[:200] or "it failed"), False


def _write_early(keep: list[str], sys_root: str, run: Run) -> bool:
    """Writes the files that keep the cards and the start-up images from them. True when every
    installed kernel's image was made, False when only the running kernel's was; RuntimeError (the
    files put back) when not even that."""
    from backend.fsutil import atomic_write_text

    before = {p: _raw(p) for p in (VFIO_EARLY, VFIO_HOOK, RESERVED)}
    text = early_text(keep, sys_root)
    if text:
        _put(VFIO_EARLY, text)
        _put(VFIO_HOOK, HOOK_TEXT, 0o755)
    else:
        _gone(VFIO_EARLY)
        _gone(VFIO_HOOK)
    os.makedirs(os.path.dirname(RESERVED), exist_ok=True)
    atomic_write_text(RESERVED, json.dumps({"slots": keep, "at": int(time.time())}), 0o644)
    start = _clock()
    said, slow = _made(run, INITRAMFS, FIRST_RUN)
    if not said:
        return True
    left = BUDGET - (_clock() - start)
    if not slow and left > 120:  # one older kernel's image failed (an old DKMS module): the running one's
        again, slow = _made(run, INITRAMFS_NOW, left / 2)
        if not again:
            logger.warning("[VM] the start-up image of an older kernel could not be made: %s", said)
            return False
    # the page must not show a card as kept that the next start does not keep
    _put_back(before, run, max(30.0, BUDGET - (_clock() - start)))
    raise RuntimeError(f"update-initramfs failed: {said}")


def _raw(path: str) -> tuple[str, int] | None:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(), os.stat(path).st_mode & 0o777
    except OSError:
        return None


def _put_back(before: dict[str, tuple[str, int] | None], run: Run, timeout: float = FIRST_RUN) -> None:
    """The files as they were before a change whose start-up image could not be made, and the image
    made again from them (best effort: it failed once already)."""
    from backend.fsutil import atomic_write_text

    for path, was in before.items():
        if was is None:
            _gone(path)
        else:
            atomic_write_text(path, was[0], was[1])
    said, _slow = _made(run, INITRAMFS, timeout)
    if said:
        logger.warning("[VM] the start-up image could not be made again after putting the files back: %s", said)


def _checked(user_id: str, password: str, code: str) -> None:
    """Root: the admin's password against the root service's own copy (never the accounts file)."""
    from backend.services import ssh_admin

    if not ssh_admin._reauth(user_id, password, code):
        raise PermissionError("The password or the code is not right.")


def iommu_with_password(on: bool, user_id: str, password: str, code: str) -> dict[str, Any]:
    _checked(user_id, password, code)
    return iommu_here(bool(on))


def reserve_with_password(slot: str, on: bool, user_id: str, password: str, code: str) -> dict[str, Any]:
    _checked(user_id, password, code)
    return reserve_here(str(slot), bool(on))


# --- the web side ----------------------------------------------------------------------------------
def set_iommu(on: bool, user_id: str, password: str, code: str = "") -> dict[str, Any]:
    from backend import door

    _must_be_kiboto_os()
    return door.via("vm.iommu_flags", iommu_with_password, on=bool(on), user_id=user_id, password=password, code=code)


def set_reserved(slot: str, on: bool, user_id: str, password: str, code: str = "") -> dict[str, Any]:
    from backend import door

    _must_be_kiboto_os()
    slot = vp.full_slot(slot)
    return door.via(
        "vm.reserve_pci", reserve_with_password, slot=slot, on=bool(on), user_id=user_id, password=password, code=code
    )
