"""
What the host offers VMs: memory and CPU budget, KVM status, ISOs, bridges, USB
and PCI passthrough, UEFI firmware and vTPM.

Split out of backend/api/vms.py (ARC-01); the API re-exports these names.
"""

import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend import settings as _settings
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import DATA_DIR, HOST_PROC, POOL_PATH, VM_ISO_DIR, logger
from backend.confirmations import require_confirmation
from backend.fsutil import atomic_write_json, read_json, resolve_within
from backend.services import vm_balloon, vm_household, vm_store
from backend.services.vm_engine import QmpEngine
from backend.state import Z_STATE, add_event


def _get_host_memory_bytes() -> int:
    """Read total host memory in bytes from /proc/meminfo or system state."""
    mem_info = "/host/proc/meminfo" if os.path.exists("/host/proc/meminfo") else "/proc/meminfo"
    if os.path.exists(mem_info):
        with contextlib.suppress(OSError, ValueError, IndexError):
            with open(mem_info, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        parts = line.split()
                        return int(parts[1]) * 1024

    # Fallback to cached stats
    cached = getattr(Z_STATE, "cached_stats", {})
    if cached and "mem" in cached and cached["mem"].get("total_gb"):
        return int(cached["mem"]["total_gb"] * (1024**3))

    return 32 * 1024 * 1024 * 1024  # Standard default 32GB


ARCSTATS = "/proc/spl/kstat/zfs/arcstats"


def _meminfo_field(name: str) -> int:
    mem_info = "/host/proc/meminfo" if os.path.exists("/host/proc/meminfo") else "/proc/meminfo"
    try:
        with open(mem_info, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith(name + ":"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return -1
    return -1


def arc_reclaimable_bytes(path: str = "") -> int:
    """What ZFS's read cache (ARC) gives back when programs need memory: its size above its floor.
    Linux counts the ARC as used, so MemAvailable alone left a ZFS NAS no room for machines."""
    stats: dict[str, int] = {}
    try:
        with open(path or ARCSTATS, encoding="ascii", errors="replace") as f:
            for line in f:
                parts = line.split()
                if len(parts) == 3 and parts[0] in ("size", "c_min"):
                    stats[parts[0]] = int(parts[2])
    except (OSError, ValueError):
        return 0
    return max(0, stats.get("size", 0) - stats.get("c_min", 0))


def real_available_bytes(vms: list[dict[str, Any]], total_bytes: int, rss_of=None) -> int | None:
    """Memory free for a new machine now: MemAvailable plus the ARC's spare part, less what running
    machines were given and have not touched yet (QEMU takes it as the guest uses it). None when
    the host does not say, or when its size is not the total the budget works with (the figures
    would describe two different machines)."""
    avail = _meminfo_field("MemAvailable")
    real_total = _meminfo_field("MemTotal")
    if avail < 0 or real_total <= 0 or abs(real_total - total_bytes) > total_bytes * 0.01:
        return None
    from backend.services import vm_stats

    def measured(vm: dict[str, Any]) -> int:
        if rss_of is not None:
            return int(rss_of(vm))
        pid = vm_stats.machine_pid(str(vm.get("id") or ""))
        return vm_stats.rss_bytes(pid) if pid else 0

    untouched = 0
    for vm in vms:
        if vm.get("state") in ("running", "paused"):
            untouched += max(0, int(float(vm.get("ram_gb") or 0) * 1024**3) - measured(vm))
    return max(0, avail + arc_reclaimable_bytes() - untouched)


def calculate_vm_budget(
    total_ram_bytes: int, running_vms: list[dict[str, Any]], available_bytes: int | None = None
) -> dict[str, Any]:
    """
    Evaluates the Dynamic Elastic Headroom Reserve Formula:
    Host Reserve = max(2.0 GB, 0.10 * Total RAM GB)
    Safe Max VM Allocatable RAM = Total RAM GB - Host Reserve
    Remaining Safe Headroom = max(0, Safe Max VM Allocatable RAM - Allocated VM RAM)

    With available_bytes (real_available_bytes), the headroom is also held to what is really free
    less the same reserve: a NAS busy with its own work has less room than its size says. The old
    figure stays the most it can be. "A fixed amount" on the Settings page (vm_household) replaces
    the automatic reserve.
    """
    total_ram_gb = total_ram_bytes / (1024**3)
    fixed = vm_household.kept_gb(total_ram_gb)  # "A fixed amount" on the Settings page
    host_reserve_gb = fixed if fixed is not None else max(2.0, round(0.10 * total_ram_gb, 2))
    safe_max_vm_ram_gb = max(0.0, round(total_ram_gb - host_reserve_gb, 2))

    # Allocated RAM in currently running VMs
    allocated_vm_ram_gb = 0.0
    for vm in running_vms:
        if vm.get("state") in ("running", "paused"):
            allocated_vm_ram_gb += float(vm.get("ram_gb", 0.0))

    allocated_vm_ram_gb = round(allocated_vm_ram_gb, 2)
    safe_headroom_gb = max(0.0, round(safe_max_vm_ram_gb - allocated_vm_ram_gb, 2))
    safe_slider_max_gb = int(safe_max_vm_ram_gb)
    basis = "static"
    available_gb = None
    if available_bytes is not None and available_bytes >= 0:
        available_gb = round(available_bytes / (1024**3), 2)
        real = max(0.0, round(available_gb - host_reserve_gb, 2))
        if real < safe_headroom_gb:
            safe_headroom_gb, basis = real, "available"

    return {
        "available_now_gb": available_gb,
        "budget_basis": basis,
        "total_host_ram_gb": round(total_ram_gb, 2),
        "host_reserve_gb": host_reserve_gb,
        "host_reserve_pct": (
            10.0
            if fixed is None and total_ram_gb >= 20.0
            else round((host_reserve_gb / max(total_ram_gb, 0.01)) * 100, 1)
        ),
        "reserve_mode": "auto" if fixed is None else "fixed",
        "safe_max_vm_ram_gb": safe_max_vm_ram_gb,
        "safe_slider_max_gb": safe_slider_max_gb,
        "allocated_vm_ram_gb": allocated_vm_ram_gb,
        "safe_headroom_gb": safe_headroom_gb,
        "override_max_ram_gb": max(1.0, round(total_ram_gb - 1.0, 2)),
    }


MIN_FREE_BYTES = 1024**3  # a machine's disk grows as it writes: below this it may stop in the middle


def disk_free_bytes() -> int:
    """Free space where machine disks are kept (Kiboto's data folder)."""
    try:
        return shutil.disk_usage(DATA_DIR).free
    except OSError:
        return -1  # not known: no refusal on a guess


def _gb(n_bytes: float) -> str:
    return f"{n_bytes / 1024**3:.1f} GB"


def start_refusal(
    vm: dict[str, Any], vms: list[dict[str, Any]], total_bytes: int, free_bytes: int, available_bytes: int | None = None
) -> str:
    """Why a machine may not start now, or "". Memory was checked once, at creation, against the
    machines running then; a start checked nothing, so a second large machine could take the
    memory the NAS itself needs. Disks grow in the data folder with no check anywhere (SET-14)."""
    name = str(vm.get("name") or "the machine")
    if not vm.get("override_active") and total_bytes > 0:
        others = [v for v in vms if v.get("id") != vm.get("id")]
        budget = calculate_vm_budget(total_bytes, others, available_bytes)
        want = float(vm.get("ram_gb") or 0)
        if want > budget["safe_headroom_gb"]:
            if budget["budget_basis"] == "available":
                return (
                    f"{name} needs {want:g} GB of memory, and only {budget['safe_headroom_gb']:g} GB is free for "
                    f"virtual machines right now: the NAS keeps {budget['host_reserve_gb']:g} GB for itself and its "
                    f"own work uses the rest. Shut another machine down or give {name} less memory."
                )
            return (
                f"{name} needs {want:g} GB of memory, and only {budget['safe_headroom_gb']:g} GB is left for virtual "
                f"machines: this NAS has {budget['total_host_ram_gb']:g} GB, keeps {budget['host_reserve_gb']:g} GB for "
                f"itself, and running machines hold {budget['allocated_vm_ram_gb']:g} GB. Shut another machine down or "
                f"give {name} less memory."
            )
    if 0 <= free_bytes < MIN_FREE_BYTES:
        return (
            f"Only {_gb(free_bytes)} is free in Kiboto's data folder, where the disk of {name} is kept. "
            "Free some space first: a machine whose disk cannot grow stops in the middle of what it does."
        )
    return ""


def create_refusal(disk_size_gb: float, disk_format: str, free_bytes: int) -> str:
    """Why a new machine's disk may not be made, or "". A raw disk takes its whole size at once."""
    need = disk_size_gb * 1024**3 if disk_format == "raw" else MIN_FREE_BYTES
    if 0 <= free_bytes < need:
        return (
            f"The new disk needs {_gb(need)} and only {_gb(free_bytes)} is free in Kiboto's data folder. "
            "Choose a smaller disk or free some space."
        )
    return ""


def budget_now(vms: list[dict[str, Any]]) -> dict[str, Any]:
    """The memory budget with what is really free now (calculate_vm_budget)."""
    total = _get_host_memory_bytes()
    budget = calculate_vm_budget(total, vms, real_available_bytes(vms, total))
    budget["given_back_gb"] = round(vm_balloon.given_back_bytes(vms, _rss_of) / 1024**3, 2)  # memory give-back
    return budget


def _rss_of(vm: dict[str, Any]) -> int:
    """A running machine's QEMU resident memory (/proc/<pid>/status), 0 when it can't be read."""
    from backend.services import vm_stats

    pid = vm_stats.machine_pid(str(vm.get("id") or ""))
    return vm_stats.rss_bytes(pid) if pid else 0


def host_threads() -> int:
    """The NAS's processor threads (the telemetry's host_threads)."""
    return os.cpu_count() or 8


def calculate_cpu_capacity(host_threads: int, running_vms: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Evaluates CPU thread allocation and overcommit ratio:
    R_cpu = (Allocated vCPUs) / (Host Threads)
    """
    allocated_vcpus = sum(int(vm.get("vcpus", 1)) for vm in running_vms if vm.get("state") in ("running", "paused"))
    ratio = round(allocated_vcpus / max(1, host_threads), 2)

    if ratio <= 1.0:
        status = "nominal"
        badge = "1:1 Physical Mapping"
    elif ratio <= 2.0:
        status = "moderate_overcommit"
        badge = f"Overcommit: {ratio}x"
    else:
        status = "heavy_overcommit"
        badge = f"Heavy Overcommit: {ratio}x"

    return {
        "host_threads": host_threads,
        "allocated_vcpus": allocated_vcpus,
        "overcommit_ratio": ratio,
        "status": status,
        "badge": badge,
        "recommended_max_vcpus": host_threads,
        "override_max_vcpus": min(64, host_threads * 4),
    }


_KVM_CACHE_TTL_SECS = 300.0
_BRIDGE_CACHE_TTL_SECS = 30.0
_kvm_status_cache: dict[str, Any] = {"ts": 0.0, "val": None}
_bridges_cache: dict[bool, tuple[float, list[str]]] = {}


def clear_host_caches() -> None:
    """Clears cached KVM and bridge probes (used by tests and explicit diagnostics refreshes)."""
    _kvm_status_cache["ts"] = 0.0
    _kvm_status_cache["val"] = None
    _bridges_cache.clear()


def _cache_enabled(use_cache: bool) -> bool:
    return bool(use_cache and "pytest" not in sys.modules)


def get_kvm_status(use_cache: bool = True) -> dict[str, Any]:
    """Inspects /dev/kvm presence, host kernel modules, and CPU virtualization flags with multi-tier diagnosis."""
    now = time.monotonic()
    if _cache_enabled(use_cache) and _kvm_status_cache["val"] is not None:
        if now - float(_kvm_status_cache["ts"]) < _KVM_CACHE_TTL_SECS:
            return dict(_kvm_status_cache["val"])
    # Auto-link host KVM and vhost-net nodes if present
    for node, host_node in [("/dev/kvm", "/host/dev/kvm"), ("/dev/vhost-net", "/host/dev/vhost-net")]:
        if not os.path.exists(node) and os.path.exists(host_node):
            with contextlib.suppress(OSError):
                os.symlink(host_node, node)

    kvm_candidates = ["/dev/kvm", "/host/dev/kvm"]
    kvm_present = any(os.path.exists(p) for p in kvm_candidates)

    found_node = None
    kvm_rw = False
    cgroup_restricted = False
    probe_error = None
    kvm_api_version = None

    for p in kvm_candidates:
        if os.path.exists(p):
            found_node = p
            try:
                fd = os.open(p, os.O_RDWR)
                kvm_rw = True
                try:
                    import fcntl

                    kvm_api_version = fcntl.ioctl(fd, vm_store.KVM_GET_API_VERSION, 0)
                except Exception:
                    kvm_api_version = 12
                finally:
                    os.close(fd)
                if p == "/host/dev/kvm" and not os.path.exists("/dev/kvm"):
                    with contextlib.suppress(OSError):
                        os.symlink(p, "/dev/kvm")
                break
            except PermissionError as pe:
                if pe.errno == 1:
                    cgroup_restricted = True
                probe_error = f"PermissionError: errno={pe.errno} ({os.strerror(pe.errno or 0)})"
            except OSError as oe:
                probe_error = f"OSError: errno={oe.errno} ({os.strerror(oe.errno or 0)})"

    vmx = False
    svm = False
    for cpu_path in [os.path.join(HOST_PROC, "cpuinfo"), "/host/proc/cpuinfo", "/proc/cpuinfo"]:
        if os.path.exists(cpu_path):
            with contextlib.suppress(OSError):
                with open(cpu_path, encoding="utf-8", errors="replace") as f:
                    content = f.read()
                    vmx = "vmx" in content
                    svm = "svm" in content
                break

    hardware_virt = vmx or svm

    kvm_mod = False
    vendor_mod = False
    for mod_path in [os.path.join(HOST_PROC, "modules"), "/host/proc/modules", "/proc/modules"]:
        if os.path.exists(mod_path):
            with contextlib.suppress(OSError):
                with open(mod_path, encoding="utf-8", errors="replace") as f:
                    content = f.read()
                    kvm_mod = "kvm " in content
                    vendor_mod = ("kvm_intel " in content) or ("kvm_amd " in content)
                break

    host_kvm_ready = hardware_virt and (kvm_mod or kvm_present)

    if kvm_present and kvm_rw:
        state = "active"
        substate = "active"
        badge = "KVM Accelerated: Active (" + ("Intel VT-x" if vmx else ("AMD-V" if svm else "Hardware Virt")) + ")"
        remediation = None
    elif hardware_virt:
        state = "restricted"
        if found_node and not kvm_rw and _native():
            # Kiboto OS: no container; Kiboto's own user is in the kvm group from its start (D7)
            substate = "native_restricted"
            badge = "KVM: Kiboto may not use /dev/kvm yet"
            remediation = (
                "Kiboto's own user may not open /dev/kvm. Restart the machine: Kiboto's user joins "
                "the kvm group when Kiboto starts."
            )
        elif cgroup_restricted or (found_node and not kvm_rw):
            substate = "container_restricted"
            badge = "KVM: Host Ready (Docker cgroup restricted)"
            remediation = (
                "Hardware virtualization is active on the host, but the Docker container cgroup "
                "blocks access to /dev/kvm. Add '--device /dev/kvm' to Extra Parameters in your "
                "Unraid container template, or add devices: ['/dev/kvm:/dev/kvm'] and "
                "device_cgroup_rules: ['c 10:232 rwm'] to docker-compose.yml."
            )
        elif not vendor_mod and not kvm_mod:
            substate = "module_missing"
            badge = "KVM Kernel Module Missing"
            remediation = "Run 'modprobe kvm_intel' (or 'modprobe kvm_amd') on the host to load the KVM kernel module."
        else:
            substate = "restricted"
            badge = "KVM Emulation: Device restricted or module missing"
            remediation = "Ensure /dev/kvm exists on the host and has read/write permissions."
    else:
        state = "disabled"
        substate = "bios_disabled"
        badge = "Hardware Virtualization Disabled in BIOS"
        remediation = (
            "Reboot your server and enable Intel Virtualization Technology (VT-x) or AMD SVM in the BIOS/UEFI settings."
        )

    result = {
        "device_present": kvm_present,
        "device_writable": kvm_rw,
        "kvm_rw": kvm_rw,
        "device_node": found_node,
        "intel_vtx": vmx,
        "amd_v": svm,
        "hardware_virt": hardware_virt,
        "module_loaded": kvm_mod and vendor_mod,
        "host_kvm_ready": host_kvm_ready,
        "cgroup_restricted": cgroup_restricted,
        "probe_error": probe_error,
        "state": state,
        "substate": substate,
        "badge": badge,
        "remediation": remediation,
        "kvm_api_version": kvm_api_version,
        "vtpm_available": _swtpm_binary() is not None,
        # The core image has no QEMU (OPS-11)
        "qemu_available": bool(shutil.which("qemu-system-x86_64") or os.path.exists("/usr/bin/qemu-system-x86_64")),
        "image_variant": _image_variant(),
    }
    if _cache_enabled(use_cache):
        _kvm_status_cache["ts"] = now
        _kvm_status_cache["val"] = dict(result)
    return result


def _image_variant() -> str:
    from backend.config import IMAGE_VARIANT

    return IMAGE_VARIANT


def iso_folder() -> str:
    """The installer folder as the pages name it: with the machines on a pool, else VM_ISO_DIR.
    Nothing is made, listed or written (the telemetry that carries it is read every 30 s)."""
    from backend.services import pool_places

    return _images_place() or pool_places.iso_dir(DATA_DIR) or VM_ISO_DIR or os.path.join(DATA_DIR, "isos")


def _get_target_iso_dir() -> str:
    """Returns the primary writable directory for storing ISO images."""
    from backend.services import pool_places

    candidates = [
        d for d in [_images_place(), pool_places.iso_dir(DATA_DIR)] if d
    ]  # the chosen place, or with the machines
    if VM_ISO_DIR and VM_ISO_DIR not in candidates:
        candidates.append(VM_ISO_DIR)
    for d in [
        "/mnt/user/isos",
        "/mnt/storage/isos",
        os.path.join(POOL_PATH, "isos"),
        os.path.join(DATA_DIR, "isos"),
    ]:
        if d not in candidates:
            candidates.append(d)
    for d in candidates:
        with contextlib.suppress(OSError):
            if not os.path.exists(d):
                os.makedirs(d, exist_ok=True)
            if os.access(d, os.W_OK):
                return d
    fallback = os.path.join(DATA_DIR, "isos")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def _images_place() -> str:
    """Where new disc images go when VM Settings › Where machines live chose a place ("" else);
    the images kept before stay where they are, and are still listed."""
    from backend.services import vm_household

    return vm_household.read()["images_place"]


def iso_dirs() -> list[str]:
    """Every folder installer images are kept in: the scan reads these and a delete may act in them.
    The delete check had its own list without VM_ISO_DIR, where downloads and uploads go by
    default, so those images could not be deleted (SET-14, VMs 13)."""
    from backend.services import pool_places

    dirs: list[str] = []
    for d in [
        _images_place(),
        pool_places.iso_dir(DATA_DIR),
        VM_ISO_DIR,
        "/mnt/user/isos",
        "/mnt/user/system/isos",
        "/mnt/storage/isos",
        os.path.join(POOL_PATH, "isos"),
        os.path.join(DATA_DIR, "isos"),
    ]:
        if d and d not in dirs:
            dirs.append(d)
    return dirs


def _asleep(d: str) -> bool:
    """True when the disk behind an installer folder sleeps (never wakes it to find out). Kiboto's own
    data folder is read all the time anyway, so it is never skipped (VMs report 28)."""
    from backend.services import rag_standby

    real = os.path.realpath(d)
    if real == os.path.realpath(DATA_DIR) or real.startswith(os.path.realpath(DATA_DIR) + os.sep):
        return False
    return rag_standby.is_backing_disk_in_standby(rag_standby.resolve_path_backing_dev(d) or d)


DISK_IMAGE_EXTS = (".qcow2", ".vmdk", ".vhdx", ".vhd", ".vdi", ".img")
# a raw .img is either an installer disc (ISO-hybrid, as some systems ship them) or a ready-made disk
# (OpenWrt): told apart by the disc's volume descriptor at sector 16
RAW_EXT = ".img"


def is_disc(path: str) -> bool:
    """Whether the file holds an ISO 9660 or UDF volume (an installer disc, whatever its name)."""
    try:
        with open(path, "rb") as f:
            f.seek(32768)
            sector = f.read(1024)
    except OSError:
        return False
    return any(sig in sector for sig in (b"CD001", b"BEA01", b"NSR02", b"NSR03"))


def scan_disk_images(asleep=_asleep) -> list[dict[str, Any]]:
    """Ready-made disks in the installer folders: Home Assistant OS (.qcow2, VMs decision 5) and the
    disks of machines made elsewhere: VMware (.vmdk), Hyper-V (.vhdx, .vhd), VirtualBox (.vdi), and
    raw disks (.img, such as OpenWrt's) that are not installer discs."""
    return scan_isos(asleep, DISK_IMAGE_EXTS)


def scan_isos(asleep=_asleep, exts: tuple[str, ...] = (".iso", ".img")) -> list[dict[str, Any]]:
    """Discovers bootable ISO and raw disk images in storage shares. A folder whose disk sleeps is
    left out until it is awake: opening the VM window walked every installer folder, which could
    wake the pool's drives just to draw a list (VMs report 28)."""
    iso_dirs_list = iso_dirs()
    discovered = []
    seen = set()

    for d in iso_dirs_list:
        if os.path.isdir(d) and not asleep(d):
            with contextlib.suppress(OSError):
                for root, _, files in os.walk(d):
                    for f in files:
                        if f.lower().endswith(exts):
                            p = os.path.join(root, f)
                            # a raw .img goes with the discs when it is one, else with the disks
                            if f.lower().endswith(RAW_EXT) and is_disc(p) != (".iso" in exts):
                                continue
                            if p not in seen:
                                seen.add(p)
                                with contextlib.suppress(OSError):
                                    stat = os.stat(p)
                                    size_gb = round(stat.st_size / (1024**3), 2)
                                    discovered.append(
                                        {
                                            "name": f,
                                            "path": p,
                                            "size_bytes": stat.st_size,
                                            "size_formatted": f"{size_gb} GB",
                                            "mtime": stat.st_mtime,
                                        }
                                    )

    return sorted(discovered, key=lambda x: x["name"].lower())


def scan_bridges(fallback: bool = True, use_cache: bool = True) -> list[str]:
    """Inspects Linux kernel network bridges for virtual machine attachment. With fallback, an empty
    scan still offers br0 and virbr0 for the create form; without it, only bridges really found."""
    now = time.monotonic()
    if _cache_enabled(use_cache) and fallback in _bridges_cache:
        ts, cached = _bridges_cache[fallback]
        if now - ts < _BRIDGE_CACHE_TTL_SECS:
            return list(cached)
    from backend.services import vm_net

    found = []
    for nd in vm_net.NET_DIRS:  # Docker's own bridges are never offered (vm_net)
        if os.path.isdir(nd):
            found.extend(vm_net.bridges_in(nd))
    if not found and fallback:
        found = ["br0", "virbr0"]
    result = sorted(set(found))
    if _cache_enabled(use_cache):
        _bridges_cache[fallback] = (now, list(result))
    return result


# UPS makers whose USB UPS units Kiboto's UPS watch talks to (APC, CyberPower, Eaton/MGE, Tripp Lite, generic)
UPS_VENDORS = frozenset({"051d", "0764", "0463", "09ae", "0665"})


def usb_nas_use(usb_dir: str, entry: str, entries: list[str], vid: str, uplinks: set[str] | None = None) -> str:
    """What the NAS itself uses a USB device for: "network" (the adapter its own connection runs
    through, `uplinks` from vm_uplink.uplink_devices; never handed over, OS10-APPSVM-6), "storage"
    (a USB disk, or Unraid's boot stick), "ups" (a UPS on its data cable), or "". Handing such a
    device to a machine takes it away from the NAS (VMs report 26)."""
    from backend.services import vm_uplink

    if uplinks and vm_uplink.carries_uplink(os.path.join(usb_dir, entry), uplinks):
        return "network"
    classes = set()
    for ent in entries:
        if ent.startswith(entry + ":"):
            with contextlib.suppress(OSError):
                with open(os.path.join(usb_dir, ent, "bInterfaceClass"), encoding="ascii", errors="replace") as f:
                    classes.add(f.read().strip().lower())
    if "08" in classes:
        return "storage"
    if "03" in classes and vid in UPS_VENDORS:
        return "ups"
    return ""


def _uplinks_for(usb_dir: str) -> set[str]:
    """The NAS's own network ports' devices, read in the same /sys as the USB devices."""
    from backend.services import vm_uplink

    sys_root = os.path.dirname(os.path.dirname(os.path.dirname(usb_dir)))  # <sys>/bus/usb/devices
    try:
        return vm_uplink.uplink_devices(sys_root)
    except OSError:
        return set()


def scan_host_usb_devices() -> list[dict[str, Any]]:
    """
    Discovers physical USB devices connected to the host via sysfs (/host/sys/bus/usb/devices or /sys/bus/usb/devices).
    Returns list of devices sorted with physical peripherals first and root hubs last.
    """
    sys_paths = ["/host/sys/bus/usb/devices", "/sys/bus/usb/devices"]
    usb_dir = next((p for p in sys_paths if os.path.isdir(p)), None)
    if not usb_dir:
        return []

    devices = []
    seen = set()

    try:
        entries = sorted(os.listdir(usb_dir))
    except OSError:
        return []
    uplinks = _uplinks_for(usb_dir)

    for entry in entries:
        # Skip sub-interface descriptors (e.g. 1-0:1.0, 3-5:1.0)
        if ":" in entry:
            continue
        dev_path = os.path.join(usb_dir, entry)
        id_vendor_f = os.path.join(dev_path, "idVendor")
        id_product_f = os.path.join(dev_path, "idProduct")
        if not (os.path.exists(id_vendor_f) and os.path.exists(id_product_f)):
            continue

        try:
            with open(id_vendor_f, encoding="utf-8", errors="replace") as f:
                vid = f.read().strip().lower()
            with open(id_product_f, encoding="utf-8", errors="replace") as f:
                pid = f.read().strip().lower()
        except OSError:
            continue

        def _read_prop(prop_name: str) -> str:
            p = os.path.join(dev_path, prop_name)  # noqa: B023
            if os.path.exists(p):
                with contextlib.suppress(OSError):
                    with open(p, encoding="utf-8", errors="replace") as f:
                        return f.read().strip()
            return ""

        mfr = _read_prop("manufacturer")
        prod = _read_prop("product")
        bus = _read_prop("busnum")
        dev = _read_prop("devnum")
        serial = _read_prop("serial")

        is_root_hub = vid == "1d6b"
        composite_key = f"{vid}:{pid}:{bus}:{dev}"
        if composite_key in seen:
            continue
        seen.add(composite_key)

        display_name = prod or (f"Root Hub ({bus})" if is_root_hub else f"USB Device ({vid}:{pid})")
        mfr_name = mfr or ("Linux Foundation" if is_root_hub else "Generic")

        devices.append(
            {
                "vendor_id": vid,
                "product_id": pid,
                "vendor_hex": f"0x{vid}",
                "product_hex": f"0x{pid}",
                "manufacturer": mfr_name,
                "product": display_name,
                "description": f"{mfr_name} {display_name}".strip(),
                "bus": bus,
                "dev": dev,
                "serial": serial,
                "is_root_hub": is_root_hub,
                "nas_use": usb_nas_use(usb_dir, entry, entries, vid, uplinks),
                "sysfs_path": entry,
            }
        )

    # Sort: physical devices first, then root hubs
    return sorted(devices, key=lambda x: (x["is_root_hub"], x["description"].lower()))


# The firmware builds without Secure Boot, for a machine that has it turned off (Home Assistant OS
# and most Linux live systems start either way; Windows 11 wants it on)
OVMF_PLAIN_CODE = (
    "/usr/share/OVMF/OVMF_CODE_4M.fd",
    "/usr/share/OVMF/OVMF_CODE.fd",
    "/usr/share/qemu/ovmf-x64/OVMF_CODE-pure-efi.fd",
    "/usr/share/edk2/ovmf/OVMF_CODE.fd",
    "/usr/share/edk2-ovmf/x64/OVMF_CODE.fd",
    "/usr/share/qemu/edk2-x86_64-code.fd",
)
OVMF_PLAIN_VARS = (
    "/usr/share/OVMF/OVMF_VARS_4M.fd",
    "/usr/share/OVMF/OVMF_VARS.fd",
    "/usr/share/qemu/ovmf-x64/OVMF_VARS-pure-efi.fd",
    "/usr/share/edk2/ovmf/OVMF_VARS.fd",
    "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd",
    "/usr/share/qemu/edk2-x86_64-vars.fd",
)
OVMF_SECURE_CODE = (
    "/usr/share/OVMF/OVMF_CODE_4M.ms.fd",
    "/usr/share/OVMF/OVMF_CODE_4M.secboot.fd",
    "/usr/share/OVMF/OVMF_CODE.secboot.fd",
    "/usr/share/edk2/ovmf/OVMF_CODE.secboot.fd",
    "/usr/share/qemu/ovmf-x64/OVMF_CODE-pure-efi-tpm.fd",
)
OVMF_SECURE_VARS = (
    "/usr/share/OVMF/OVMF_VARS_4M.ms.fd",
    "/usr/share/OVMF/OVMF_VARS.ms.fd",
    "/usr/share/edk2/ovmf/OVMF_VARS.secboot.fd",
    "/usr/share/qemu/ovmf-x64/OVMF_VARS-pure-efi-tpm.fd",
)


def ovmf_for(secure: bool) -> tuple[str | None, str | None]:
    """The UEFI firmware and variables template with Secure Boot on (Microsoft's keys enrolled) or
    off. Without a build of the kind asked for, the other kind (the old order) is used."""
    code_list, vars_list = (OVMF_SECURE_CODE, OVMF_SECURE_VARS) if secure else (OVMF_PLAIN_CODE, OVMF_PLAIN_VARS)
    code = next((p for p in code_list if os.path.exists(p)), None)
    if code is None:
        return _find_ovmf_firmware()
    return code, next((p for p in vars_list if os.path.exists(p)), None) or _find_ovmf_firmware()[1]


def _find_ovmf_firmware() -> tuple[str | None, str | None]:
    """Discovers OVMF/EDK2 UEFI firmware binary and NVRAM variable template."""
    code_candidates = [
        "/usr/share/OVMF/OVMF_CODE_4M.ms.fd",
        "/usr/share/OVMF/OVMF_CODE_4M.fd",
        "/usr/share/qemu/ovmf-x64/OVMF_CODE-pure-efi.fd",
        "/usr/share/qemu/ovmf-x64/OVMF_CODE-pure-efi-tpm.fd",
        "/usr/share/qemu/edk2-x86_64-code.fd",
        "/usr/share/OVMF/OVMF_CODE.fd",
        "/usr/share/edk2-ovmf/x64/OVMF_CODE.fd",
        "/usr/share/edk2/ovmf/OVMF_CODE.fd",
        "/usr/share/ovmf/OVMF.fd",
        "/usr/share/qemu/OVMF.fd",
    ]
    vars_candidates = [
        "/usr/share/OVMF/OVMF_VARS_4M.ms.fd",
        "/usr/share/OVMF/OVMF_VARS_4M.fd",
        "/usr/share/qemu/ovmf-x64/OVMF_VARS-pure-efi.fd",
        "/usr/share/qemu/ovmf-x64/OVMF_VARS-pure-efi-tpm.fd",
        "/usr/share/qemu/edk2-x86_64-vars.fd",
        "/usr/share/OVMF/OVMF_VARS.fd",
        "/usr/share/edk2-ovmf/x64/OVMF_VARS.fd",
        "/usr/share/edk2/ovmf/OVMF_VARS.fd",
    ]
    code_path = next((p for p in code_candidates if os.path.exists(p)), None)
    vars_path = next((p for p in vars_candidates if os.path.exists(p)), None)
    return code_path, vars_path


def _can_use_kvm() -> bool:
    """Verifies KVM hardware acceleration availability by testing character device read/write open."""
    for kvm_path in ("/dev/kvm", "/host/dev/kvm"):
        if os.path.exists(kvm_path):
            try:
                fd = os.open(kvm_path, os.O_RDWR)
                os.close(fd)
                if kvm_path == "/host/dev/kvm" and not os.path.exists("/dev/kvm"):
                    with contextlib.suppress(OSError):
                        os.symlink(kvm_path, "/dev/kvm")
                return True
            except (PermissionError, OSError):
                continue
    return False


_PCI_SLOT_RE = re.compile(r"^(?:[0-9a-fA-F]{4}:)?([0-9a-fA-F]{2}:[0-9a-fA-F]{2}\.[0-7])$")


_PCI_SYSFS_BASES = ("/sys/bus/pci/devices", "/host/sys/bus/pci/devices")


_VFIO_NODES = ("/dev/vfio/vfio", "/host/dev/vfio/vfio")


def _normalize_pci_slot(raw: Any) -> str | None:
    """'0000:01:00.0' or '01:00.0' -> '01:00.0'; None for anything else."""
    m = _PCI_SLOT_RE.match(str(raw or "").strip())
    return m.group(1).lower() if m else None


# a graphics card's choices (vm_gpu), kept only when on, so machines made before keep their records
PCI_OPTIONS = ("all_functions", "primary", "rom")


def _sanitize_pci_list(items: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen = set()
    for item in items or []:
        if not isinstance(item, dict):
            continue
        slot = _normalize_pci_slot(item.get("slot"))
        if not slot or slot in seen:
            continue
        seen.add(slot)
        entry: dict[str, Any] = {"slot": slot, "name": str(item.get("name") or "")[:120]}
        # one primary card at most: the first one asked for
        primary = any(d.get("primary") for d in out)
        entry.update({k: True for k in PCI_OPTIONS if item.get(k) is True and not (k == "primary" and primary)})
        out.append(entry)
    return out


def pci_functions(slot: str) -> list[str]:
    """Every function of the card in this slot ('01:00.0' -> ['01:00.0', '01:00.1']): a graphics
    card and its sound part, read from sysfs; the slot alone when sysfs does not list it."""
    norm = _normalize_pci_slot(slot)
    if not norm:
        return []
    head = "0000:" + norm.rsplit(".", 1)[0] + "."
    for base in _PCI_SYSFS_BASES:
        try:
            found = sorted(n[5:] for n in os.listdir(base) if n.startswith(head) and _PCI_SLOT_RE.match(n))
        except OSError:
            continue
        if found:
            return found
    return [norm]


def pci_slots(items: Any) -> list[str]:
    """The slots a machine's PCI entries hand over: an entry with "all functions" brings every
    function of its card (the sound part of a graphics card), each once."""
    out: list[str] = []
    for dev in _sanitize_pci_list(items):
        for slot in pci_functions(dev["slot"]) if dev.get("all_functions") else [dev["slot"]]:
            if slot not in out:
                out.append(slot)
    return out


def rom_name(slot: str) -> str:
    """The file a card's vBIOS is kept in, in its machine's folder: rom-01-00.0.rom."""
    return "rom-" + str(_normalize_pci_slot(slot) or "").replace(":", "-") + ".rom"


def _pci_device_driver(slot: str) -> str:
    """Kernel driver currently bound to a PCI device ('' when none or unknown)."""
    norm = _normalize_pci_slot(slot)
    if not norm:
        return ""
    full = f"0000:{norm}"
    for base in _PCI_SYSFS_BASES:
        dev = os.path.join(base, full)
        link = os.path.join(dev, "driver")
        if os.path.islink(link):
            return os.path.basename(os.readlink(link))
        if os.path.exists(dev):
            return ""
    return ""


def _vfio_available() -> bool:
    return any(os.path.exists(p) for p in _VFIO_NODES)


def _ensure_vfio_dev() -> bool:
    """Makes /dev/vfio usable inside the container, linking the host node like /dev/kvm."""
    if os.path.exists("/dev/vfio/vfio"):
        return True
    if os.path.isdir("/host/dev/vfio") and not os.path.lexists("/dev/vfio"):
        try:
            os.symlink("/host/dev/vfio", "/dev/vfio")
        except OSError:
            return False
    return os.path.exists("/dev/vfio/vfio")


def _pci_passthrough_problem(target_vm: dict[str, Any]) -> str | None:
    """Why the VM's PCI passthrough cannot work right now, or None when it can.

    QEMU only takes devices that the host has handed to vfio-pci; anything else
    (a GPU on i915/nvidia, a SATA controller on ahci...) is still in host use.
    """
    devices = _sanitize_pci_list(target_vm.get("pci_passthrough"))
    if not devices:
        return None
    for slot in pci_slots(devices):
        driver = _pci_device_driver(slot)
        if driver != "vfio-pci":
            current = f"the '{driver}' driver" if driver else "no driver"
            return f"PCI device {slot} is on {current}. Bind it to vfio-pci on the host before starting this VM."
    for dev in devices:  # the card's own vBIOS file (vm_gpu): read or uploaded into the machine's folder
        if dev.get("rom") and not os.path.isfile(vm_store.vm_file(target_vm.get("id"), rom_name(dev["slot"]))):
            return f"The vBIOS file of {dev['slot']} is missing: read it from the card or upload it again."
    if not _ensure_vfio_dev():
        if _native():
            return "/dev/vfio is not available on this machine: PCI passthrough is not set up on Kiboto OS yet."
        return "/dev/vfio is not available in the container. Pass it through (e.g. --device /dev/vfio) to use PCI passthrough."
    return None


def _native() -> bool:
    """Kiboto runs on the machine itself (Kiboto OS or by hand), not in a container."""
    from backend import runtime

    return runtime.native()


def _swtpm_binary() -> str | None:
    """Path to the swtpm TPM emulator, or None when it is not installed."""
    found = shutil.which("swtpm")
    if found:
        return found
    return "/usr/bin/swtpm" if os.path.exists("/usr/bin/swtpm") else None


def _get_host_ip() -> str:
    from backend.state import Z_STATE

    return getattr(Z_STATE, "discovered_host_ip", None) or _settings.current("host_ip") or "127.0.0.1"
