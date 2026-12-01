"""
VM settings storage and input confinement (paths and options that reach QEMU),
plus the shared QEMU process state.

Split out of backend/api/vms.py (ARC-01); the API re-exports these names.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import urllib.request
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import DATA_DIR, HOST_PROC, POOL_PATH, VM_ISO_DIR, logger
from backend.confirmations import require_confirmation
from backend.fsutil import atomic_write_json, read_json, resolve_within
from backend.services import pool_places
from backend.services.vm_engine import QmpEngine
from backend.state import Z_STATE, add_event

# ---- QEMU input confinement (SEC-07) ----
# Paths and options from VM settings end up inside QEMU option strings, where a comma
# starts a new option. Disks, ISOs and host shares must be regular files or folders
# inside the VM and storage roots; host block devices and the app's data folder are out.
_QEMU_UNSAFE = re.compile(r"[,\r\n\x00]")


_DISK_BUSES = {"virtio", "sata", "nvme", "ide", "scsi"}


_DISK_FORMATS = {"qcow2", "raw"}


def _vm_disk_roots() -> list[str]:
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    roots = [pool_places.vms_root(DATA_DIR)] + [r for r in ALLOWED_BROWSE_ROOTS if r]
    return [os.path.realpath(r) for r in roots]


def _vm_iso_roots() -> list[str]:
    return [os.path.realpath(r) for r in [pool_places.iso_dir(DATA_DIR), VM_ISO_DIR, *(_vm_disk_roots())] if r]


def _vm_share_roots() -> list[str]:
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS

    data = os.path.realpath(DATA_DIR)
    return [os.path.realpath(r) for r in ALLOWED_BROWSE_ROOTS if r and os.path.realpath(r) != data]


def _confined(path: Any, roots: list[str], want: str = "file") -> str | None:
    """realpath of `path` if it is safe to give QEMU, else None."""
    if not isinstance(path, str) or not path.strip() or _QEMU_UNSAFE.search(path):
        return None
    real = os.path.realpath(path.strip())
    if _QEMU_UNSAFE.search(real):
        return None
    if not any(real == r or real.startswith(r.rstrip("/") + "/") for r in roots):
        return None
    data = os.path.realpath(DATA_DIR)
    vms_dir = os.path.realpath(pool_places.vms_root(DATA_DIR))
    in_vms = real == vms_dir or real.startswith(vms_dir + "/")
    if (real == data or real.startswith(data + "/")) and not in_vms:
        return None
    # Kiboto's data folder also shows under the storage path (/mnt/user/appdata/kiboto/data is the
    # same folder as DATA_DIR): its database as a VM's raw disk, or appdata as a VM's shared
    # folder, handed a machine Kiboto's keys and people
    from backend.fsutil import is_protected, protected_dirs

    if not in_vms and is_protected(real):
        return None
    if want == "dir" and any(d == real or d.startswith(real.rstrip("/") + "/") for d in protected_dirs()):
        return None
    if os.path.exists(real):
        if want == "file" and not os.path.isfile(real):
            return None
        if want == "dir" and not os.path.isdir(real):
            return None
    return real


_MAC_RE = re.compile(r"[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}")
_VM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


def checked_vm_id(vm_id: Any) -> str:
    """A VM id that is safe in a file name, or ValueError: "..", slashes and the like never name a
    path (CodeQL py/path-injection)."""
    vm_id = str(vm_id or "")
    if not _VM_ID_RE.fullmatch(vm_id):
        raise ValueError("Not a virtual machine id.")
    return vm_id


def vm_file(vm_id: Any, name: str) -> str:
    """DATA_DIR/vms/<vm_id>/<name>, refused when it would leave the VM's own folder."""
    root = os.path.realpath(pool_places.vms_root(DATA_DIR))
    path = os.path.normpath(os.path.join(root, checked_vm_id(vm_id), name))
    if not path.startswith(root + os.sep):
        raise ValueError("Not a virtual machine file.")
    return path


def _primary_disk_problem(vm: dict[str, Any], disk_path: str) -> str | None:
    """Why the VM's main disk settings can't be given to QEMU, or None."""
    if not _confined(disk_path, _vm_disk_roots(), "file"):
        return "The VM disk must be an image file inside the VM or storage folders."
    if str(vm.get("disk_bus") or "virtio") not in _DISK_BUSES:
        return "The VM disk uses an unsupported bus."
    if vm.get("disk_format") and str(vm.get("disk_format")) not in _DISK_FORMATS:
        return "The VM disk format must be qcow2 or raw."
    if vm.get("mac") and not _MAC_RE.fullmatch(str(vm.get("mac"))):
        return "The VM network MAC address is not valid."
    return None


def _validate_vm_inputs(
    secondary_disks: list[dict[str, Any]] | None = None,
    iso_path: str | None = None,
    host_shares: list[dict[str, Any]] | None = None,
) -> None:
    """Refuses VM settings that would reach host devices or inject QEMU options (400)."""
    for i, d in enumerate(secondary_disks or []):
        if not isinstance(d, dict):
            raise HTTPException(status_code=400, detail=f"Secondary disk {i + 1} is not valid.")
        if d.get("path") and not _confined(d.get("path"), _vm_disk_roots(), "file"):
            raise HTTPException(
                status_code=400,
                detail=f"Secondary disk {i + 1}: use an image file inside the VM or storage folders (not a host device).",
            )
        if str(d.get("bus", "virtio")) not in _DISK_BUSES:
            raise HTTPException(status_code=400, detail=f"Secondary disk {i + 1}: unsupported bus.")
        if d.get("format") and str(d.get("format")) not in _DISK_FORMATS:
            raise HTTPException(status_code=400, detail=f"Secondary disk {i + 1}: format must be qcow2 or raw.")
        if d.get("name") and not re.match(r"^[A-Za-z0-9_-]{1,64}$", str(d.get("name"))):
            raise HTTPException(status_code=400, detail=f"Secondary disk {i + 1}: invalid name.")
    if iso_path and iso_path.strip() and not _confined(iso_path, _vm_iso_roots(), "file"):
        raise HTTPException(status_code=400, detail="The ISO must be a file in the ISO or storage folders.")
    for i, sh in enumerate(host_shares or []):
        if not isinstance(sh, dict) or not _confined(sh.get("host_path"), _vm_share_roots(), "dir"):
            raise HTTPException(status_code=400, detail=f"Host share {i + 1}: choose a folder inside the storage pool.")
        if sh.get("mode", "rw") not in ("ro", "rw"):
            raise HTTPException(status_code=400, detail=f"Host share {i + 1}: mode must be ro or rw.")


VMS_CONFIG_FILE = os.path.join(DATA_DIR, "vms.json")


KVM_GET_API_VERSION = 0xAE00


# In-memory transient caches for download jobs and web console tickets
_DOWNLOAD_TASKS: dict[str, dict[str, Any]] = {}


_ABORT_DOWNLOAD_TASKS: set = set()


from backend.tickets import CONSOLE_TICKETS as _CONSOLE_TICKETS  # noqa: E402  (shared with the auth middleware)

# Curated Official Operating System ISO Catalog
OFFICIAL_ISO_CATALOG: list[dict[str, Any]] = [
    {
        "id": "ubuntu-2404",
        "name": "Ubuntu Server 24.04.1 LTS",
        "distribution": "Ubuntu",
        "version": "24.04.1",
        "category": "linux",
        "badge": "Official Canonical",
        "architecture": "x86_64",
        "kernel": "Linux 6.8",
        "description": "Enterprise-grade cloud and container host with modern Linux 6.8 kernel and cloud-init.",
        "download_url": "https://old-releases.ubuntu.com/releases/24.04.1/ubuntu-24.04.1-live-server-amd64.iso",
        "filename": "ubuntu-24.04.1-live-server-amd64.iso",
        "size_bytes": 2831155200,
        "size_formatted": "2.6 GB",
        "sha256": "e240e4b801f7bb68c20d1356b60968ad0c33a41d00d828e74ceb3364a0317be9",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 25, "recommended_bus": "virtio"},
    },
    {
        "id": "debian-12",
        "name": "Debian 12.7.0 (Bookworm) Netinst",
        "distribution": "Debian",
        "version": "12.7.0",
        "category": "linux",
        "badge": "Stable Minimal",
        "architecture": "x86_64",
        "kernel": "Linux 6.1 LTS",
        "description": "Rock-solid, universal operating system with minimal memory footprint and high package stability.",
        "download_url": "https://cdimage.debian.org/cdimage/archive/12.7.0/amd64/iso-cd/debian-12.7.0-amd64-netinst.iso",
        "filename": "debian-12.7.0-amd64-netinst.iso",
        "size_bytes": 660602880,
        "size_formatted": "630 MB",
        "sha256": "8fde79cfc6b20a696200fc5c15219cf6d721e8feb367e9e0e33a79d1cb68fa83",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 1.0, "min_disk_gb": 10, "recommended_bus": "virtio"},
    },
    {
        "id": "alpine-320",
        "name": "Alpine Linux 3.20.3",
        "distribution": "Alpine",
        "version": "3.20.3",
        "category": "linux",
        "badge": "Micro Hypervisor",
        "architecture": "x86_64",
        "kernel": "Linux 6.6 LTS",
        "description": "Ultra-lightweight security-oriented Linux based on musl libc and busybox. Boots in 400ms.",
        "download_url": "https://dl-cdn.alpinelinux.org/alpine/v3.20/releases/x86_64/alpine-standard-3.20.3-x86_64.iso",
        "filename": "alpine-standard-3.20.3-x86_64.iso",
        "size_bytes": 219152384,
        "size_formatted": "209 MB",
        "sha256": "c66fc1e0470781f8ecbab8eb9cc8d906066171a5e0c6c1ab20aedc7061836d27",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 4, "recommended_bus": "virtio"},
    },
    {
        "id": "fedora-40",
        "name": "Fedora Server 40",
        "distribution": "Fedora",
        "version": "40",
        "category": "linux",
        "badge": "Modern Enterprise",
        "architecture": "x86_64",
        "kernel": "Linux 6.8",
        "description": "Cutting-edge Linux server platform with native systemd, Podman containerization, and Cockpit.",
        "download_url": "https://archives.fedoraproject.org/pub/archive/fedora/linux/releases/40/Server/x86_64/iso/Fedora-Server-dvd-x86_64-40-1.14.iso",
        "filename": "Fedora-Server-dvd-x86_64-40-1.14.iso",
        "size_bytes": 2684354560,
        "size_formatted": "2.5 GB",
        "sha256": "32d9ab1798fc8106a0b06e873bdcd83a3efea8412c9401dfe4097347ed0cfc65",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 20, "recommended_bus": "virtio"},
    },
    {
        "id": "truenas-scale",
        "name": "TrueNAS SCALE 24.04.2",
        "distribution": "TrueNAS",
        "version": "24.04.2",
        "category": "storage",
        "badge": "Scale-Out NAS",
        "architecture": "x86_64",
        "kernel": "Linux 6.6 LTS",
        "description": "Debian-based open hyper-converged scale-out storage, ZFS pools, and containerized apps.",
        "download_url": "https://download.sys.truenas.net/TrueNAS-SCALE-Dragonfish/24.04.2/TrueNAS-SCALE-24.04.2.iso",
        "filename": "TrueNAS-SCALE-24.04.2.iso",
        "size_bytes": 1824522240,
        "size_formatted": "1.7 GB",
        "sha256": "471543fb06548a7ec5b1cef242b58c9b48eb5bcebd1c57e4a23be14964239608",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 8.0, "min_disk_gb": 32, "recommended_bus": "virtio"},
    },
    {
        "id": "virtio-win",
        "name": "VirtIO Windows Guest Tools",
        "distribution": "VirtIO",
        "version": "0.1.262",
        "category": "drivers",
        "badge": "KVM Drivers",
        "architecture": "x86_64 / x86",
        "kernel": "WHQL Signed",
        "description": "Essential Red Hat signed VirtIO storage (viostor), network (NetKVM), and memory balloon drivers.",
        "download_url": "https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/archive-virtio/virtio-win-0.1.262-2/virtio-win-0.1.262.iso",
        "filename": "virtio-win-0.1.262.iso",
        "size_bytes": 725135360,  # measured 16 Nov 2026 with the pinned checksum (VMs report 19)
        "size_formatted": "692 MB",
        "sha256": "bdc2ad1727a08b6d8a59d40e112d930f53a2b354bdef85903abaad896214f0a3",
        "recommended_specs": {"min_vcpus": 1, "min_ram_gb": 0.5, "min_disk_gb": 1, "recommended_bus": "sata"},
    },
    {
        # VMs decision 5, third preset: Home Assistant ships as a ready-made disk, not an installer. The
        # download is checked against GitHub's digest, then unpacked next to the installers.
        "id": "haos",
        "name": "Home Assistant OS 18.4",
        "distribution": "Home Assistant",
        "version": "18.4",
        "category": "appliance",
        "badge": "Ready-made disk",
        "architecture": "x86_64",
        "kernel": "UEFI",
        "description": "Home Assistant's own system as a ready-made disk: no installer, it starts straight away.",
        "download_url": "https://github.com/home-assistant/operating-system/releases/download/18.4/haos_ova-18.4.qcow2.xz",
        "filename": "haos_ova-18.4.qcow2.xz",
        "unpack": "xz",
        "size_bytes": 508539728,  # GitHub's asset size, 27 Oct 2026 release
        "size_formatted": "485 MB",
        "sha256": "756ec485b1b153099ca53e88a5eebd63a801d56b791afe5c6d63ef94a35dc02d",
        "recommended_specs": {"min_vcpus": 2, "min_ram_gb": 2.0, "min_disk_gb": 32, "recommended_bus": "virtio"},
    },
]


_RUNNING_QEMU_PROCS: dict[str, dict[str, Any]] = {}


_LAST_QEMU_ERRORS: dict[str, str] = {}
_LAST_EXIT_CODES: dict[str, int] = {}  # how each QEMU process ended (C3: one that died unasked is told)
_STOP_ASKED: set[str] = set()  # machines Kiboto was asked to stop: their end is not "by itself"


def unpack_xz(path: str) -> str:
    """Unpacks a downloaded .xz next to itself and removes the archive; returns the unpacked file.
    Streams in pieces, so a disk image several times the download never sits in memory."""
    import lzma

    out = path[:-3] if path.endswith(".xz") else path + ".unpacked"
    part = out + ".unpacking"
    try:
        with lzma.open(path, "rb") as src, open(part, "wb") as dst:
            shutil.copyfileobj(src, dst, length=4 * 1024 * 1024)
        os.replace(part, out)
    except (OSError, lzma.LZMAError):
        if os.path.exists(part):
            os.remove(part)
        raise
    os.remove(path)
    os.chmod(out, 0o600)  # it becomes a machine's disk: for Kiboto, which runs QEMU, and nobody else
    return out


def _virtual_size(run: Any, qemu_img: str, disk_path: str) -> int:
    """The size the machine sees, in bytes; 0 when qemu-img cannot say."""
    import json

    try:
        info = run(
            [qemu_img, "info", "--output=json", disk_path], check=True, capture_output=True, text=True, timeout=60
        )
        return int(json.loads(info.stdout).get("virtual-size") or 0)
    except (AttributeError, TypeError, ValueError, OSError):
        return 0


def make_primary_disk(target_vm: dict[str, Any], disk_path: str, qemu_img: str, run: Any = None) -> None:
    """Makes a machine's own disk at its first start: a copy of its ready-made disk (Home Assistant OS,
    VMs decision 5) grown to the size chosen, or an empty disk of that size. Raises on failure."""
    import subprocess

    run = run or subprocess.run
    size = f"{int(target_vm.get('disk_size_gb', 32) or 32)}G"
    image = target_vm.get("disk_image_path")
    source = _confined(image, _vm_iso_roots(), "file") if image else None
    if image and not (source and os.path.exists(source)):
        raise ValueError("The ready-made disk is missing or outside the installer folders.")
    if source:
        # qemu-img reads the source's own format (qcow2, VMware, Hyper-V, VirtualBox); the original stays
        run([qemu_img, "convert", "-O", "qcow2", source, disk_path], check=True, capture_output=True, timeout=1800)
        # grow to the size chosen, never shrink: a disk brought from another system keeps its size
        wanted = int(size[:-1]) * 1024**3
        if wanted > _virtual_size(run, qemu_img, disk_path):
            run([qemu_img, "resize", disk_path, size], check=True, capture_output=True, timeout=120)
    else:
        run([qemu_img, "create", "-f", "qcow2", disk_path, size], check=True, capture_output=True, timeout=120)
