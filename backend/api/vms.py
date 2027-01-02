"""
Kiboto - Virtual Machine (VM) Management & Dynamic Elastic Budgeting API
Provides KVM hypervisor telemetry, adaptive headroom calculations, ISO scanning,
and VM lifecycle orchestration.
"""

import asyncio
import contextlib
import functools
import hashlib
import io
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
import urllib.request
import uuid
from typing import Annotated, Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from backend import legacy_names, page_key
from backend.api.pool_first import no_move_under_way, pool_first
from backend.auth import AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import DATA_DIR, HOST_PROC, POOL_PATH, VM_ISO_DIR, logger
from backend.confirmations import require_confirmation
from backend.errors import ApiError, SaidError, ShownServerError, said
from backend.fsutil import atomic_write_json, child_path, read_json, resolve_within
from backend.ignored_errors import ignored
from backend.logging_config import in_this_request
from backend.services import pool_places
from backend.services.vm_engine import QmpEngine
from backend.state import Z_STATE, add_event, event_text

# A VM id in an address, as the store makes them: it is used in folder names (CodeQL path injection)
VmId = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{1,64}$")]

router = APIRouter(prefix="/vms", tags=["Virtual Machines"])

# Split into service modules (ARC-01); names stay importable from here.
from backend.auth import session_cookie
from backend.services import vm_balloon, vm_guest, vm_host, vm_passthrough, vm_pci, vm_qemu, vm_store, vm_unit, vm_usb  # noqa: E402, F401
from backend.services.vm_guest import (  # noqa: E402, F401
    _VM_IP_BACKGROUND,
    _VM_IP_CACHE,
    _VM_IP_LOCK,
    _VM_IP_REFRESHING,
    VM_IP_TTL_SECS,
    _cached_vm_ip,
    _forget_vm_ip,
    _qga_command,
    _qga_guest_ipv4,
    _qga_socket_path,
    _refresh_vm_ip,
    _resolve_vm_ip_by_mac,
)
from backend.services.vm_host import (  # noqa: E402, F401
    _PCI_SLOT_RE,
    _PCI_SYSFS_BASES,
    _VFIO_NODES,
    _can_use_kvm,
    _ensure_vfio_dev,
    _find_ovmf_firmware,
    _get_host_ip,
    _get_host_memory_bytes,
    _get_target_iso_dir,
    _image_variant,
    _normalize_pci_slot,
    _pci_device_driver,
    _pci_passthrough_problem,
    _sanitize_pci_list,
    _swtpm_binary,
    _vfio_available,
    calculate_cpu_capacity,
    calculate_vm_budget,
    get_kvm_status,
    scan_bridges,
    scan_host_usb_devices,
    scan_isos,
)
from backend.services.vm_qemu import (  # noqa: E402, F401
    _QMP_ENGINE,
    _QMP_EVENT_LOG,
    _drain_stderr,
    _get_qemu_vnc_port,
    _is_qemu_process_alive,
    _load_vms,
    _on_qmp_event,
    _prepare_vtpm,
    _qmp_command,
    _qmp_socket_path,
    _reconcile_vm_states,
    _save_vms,
    _start_qemu,
    _sync_cleanup_qemu_process,
    async_stop_qemu,
)
from backend.services.vm_store import (  # noqa: E402, F401
    _ABORT_DOWNLOAD_TASKS,
    _CONSOLE_TICKETS,
    _DISK_BUSES,
    _DISK_FORMATS,
    _DOWNLOAD_TASKS,
    _LAST_QEMU_ERRORS,
    _QEMU_UNSAFE,
    _RUNNING_QEMU_PROCS,
    KVM_GET_API_VERSION,
    OFFICIAL_ISO_CATALOG,
    VMS_CONFIG_FILE,
    _confined,
    _validate_vm_inputs,
    _vm_disk_roots,
    _vm_iso_roots,
    _vm_share_roots,
)

# ---- Guest IP discovery: QEMU Guest Agent first, host ARP table second ----


# ---- Request / Response Models ----
BRIDGE_PATTERN = r"^[A-Za-z0-9_.-]{2,15}$"  # a Linux interface name, or "nat"


def _name_rule(value: str) -> str:
    """A machine's name by vm_names' rule (spaces are fine); ValueError (a 422) otherwise."""
    from backend.services import vm_names

    return vm_names.checked(value)


class VmCreateRequest(BaseModel):
    # what people read; the machine's id (its folder, unit and sockets) is made apart from it
    name: str = Field(..., min_length=2, max_length=64, description='Spaces are fine; not / \\ < > " or `.')

    @field_validator("name")
    @classmethod
    def _name_ok(cls, value: str) -> str:
        return _name_rule(value)

    description: str | None = ""
    os_family: str = Field("linux", pattern="^(linux|windows|bsd|other)$")
    vcpus: int = Field(2, ge=1, le=128)
    ram_gb: float = Field(4.0, ge=0.5, le=1024.0)
    disk_size_gb: int = Field(32, ge=5, le=4096)
    disk_format: str = Field("qcow2", pattern="^(qcow2|raw)$")
    disk_bus: str = Field("virtio", pattern="^(virtio|sata|nvme)$")
    iso_path: str | None = None
    # VMs decision 5 (Home Assistant): a ready-made disk from the installer folders, copied as the
    # machine's own disk at its first start and grown to disk_size_gb
    disk_image_path: str | None = None
    # SET-29 stage 4 (Windows 11): a second disc beside the installer, e.g. virtio-win, so Windows
    # Setup can see a virtio disk
    driver_iso_path: str | None = None
    # a bridge's name, or "nat" for the private network; left out: the private network, or the home
    # bridge for a catalog entry that asks for it (vm_net.default_network: Home Assistant)
    bridge: str | None = Field(None, min_length=2, max_length=15, pattern=BRIDGE_PATTERN)
    autostart: bool = False
    autostart_order: int = Field(0, ge=0, le=999)
    autostart_delay_s: int = Field(0, ge=0, le=600)
    override_limits: bool = False
    host_shares: list[dict[str, Any]] = Field(default_factory=list)
    # how its folders are shared (vm_virtiofs): left out or "auto", virtiofs when this NAS can and an
    # administrator makes it, else 9p; set once here, never changed after
    folder_sharing: str | None = Field(None, pattern="^(auto|virtiofs|9p)$")
    secondary_disks: list[dict[str, Any]] = Field(default_factory=list)
    boot_order: str | None = Field("iso", pattern="^(iso|disk)$")
    firmware: str | None = Field("seabios", pattern="^(seabios|uefi)$")
    video_adapter: str | None = Field("virtio-gpu", pattern="^(virtio-gpu|qxl|vga|none)$")
    display_adapter: str | None = None
    tpm_enabled: bool | None = False
    usb_passthrough: list[dict[str, Any]] = Field(default_factory=list)
    sockets: int | None = Field(None, ge=1, le=16)
    cores: int | None = Field(None, ge=1, le=128)
    threads: int | None = Field(None, ge=1, le=4)
    cpu_affinity: list[int] | None = None
    pci_passthrough: list[dict[str, Any]] = Field(default_factory=list)
    secure_boot: bool | None = None
    clipboard_channel: bool = False
    # memory give-back (vm_balloon): left out, on unless a PCI device is passed through
    memory_give_back: bool | None = None
    # one-click machines (vm_presets): Windows 11, a Gaming PC (Windows with a graphics card), Home
    # Assistant OS, a cloud image with cloud-init, Android from the person's own disc, or a router
    preset: str | None = Field(None, pattern="^(windows11|gaming|home_assistant|cloud|android|router)$")
    # the new machine's network adapters (vm_nics), first one first; a router's WAN and LAN
    adapters: list[dict[str, Any]] | None = Field(None, min_length=1, max_length=4)
    cloud_image_id: str | None = Field(None, max_length=64)
    # the catalog entry the machine starts from (downloaded first by the page); a cloud image's id
    # stands for cloud_image_id
    catalog_id: str | None = Field(None, max_length=64, pattern=r"^[a-z0-9-]+$")
    cloud_init: dict[str, Any] | None = None
    # Windows speed settings (vm_hyperv): left out, on for a Windows machine
    windows_speed: bool | None = None
    # Install Windows for me (vm_unattend): user, password, language, region, keyboard, edition,
    # product_key; the password is never kept or logged
    windows_setup: dict[str, Any] | None = None


class VmUpdateRequest(BaseModel):
    name: str | None = None
    description: str | None = None
    vcpus: int | None = Field(None, ge=1, le=128)
    ram_gb: float | None = Field(None, ge=0.5, le=1024.0)
    iso_path: str | None = None
    driver_iso_path: str | None = None
    boot_order: str | None = Field(None, pattern="^(iso|disk)$")
    autostart: bool | None = None
    override_limits: bool | None = None
    secondary_disks: list[dict[str, Any]] | None = None
    host_shares: list[dict[str, Any]] | None = None
    firmware: str | None = Field(None, pattern="^(seabios|uefi)$")
    video_adapter: str | None = Field(None, pattern="^(virtio-gpu|qxl|vga|none)$")
    display_adapter: str | None = None
    tpm_enabled: bool | None = None
    usb_passthrough: list[dict[str, Any]] | None = None
    sockets: int | None = Field(None, ge=1, le=16)
    cores: int | None = Field(None, ge=1, le=128)
    threads: int | None = Field(None, ge=1, le=4)
    cpu_affinity: list[int] | None = None
    pci_passthrough: list[dict[str, Any]] | None = None
    bridge: str | None = Field(None, min_length=2, max_length=15, pattern=BRIDGE_PATTERN)
    adapters: list[dict[str, Any]] | None = Field(
        None,
        min_length=1,
        max_length=4,
        description=(
            "The machine's network adapters in order, the first being the one `bridge` names: "
            "{bridge, vlan (1-4094 or null), model (virtio or e1000), mac}. An adapter keeps its address "
            "when it sends one the machine has; a new one gets a new address. Used from the next start."
        ),
    )
    secure_boot: bool | None = None
    disk_bus: str | None = Field(None, pattern="^(virtio|sata|nvme)$")
    autostart_order: int | None = Field(None, ge=0, le=999)
    autostart_delay_s: int | None = Field(None, ge=0, le=600)
    clipboard_channel: bool | None = None
    windows_speed: bool | None = None  # Windows speed settings, from the next start (vm_hyperv)
    memory_give_back: bool | None = None
    seen_counts: dict[str, int] | None = Field(
        None,
        description=(
            "How many USB devices, PCI devices, host shares and extra disks the page's form was drawn "
            "with; a save that sends one of those lists is refused (409) when the stored machine has a "
            "different number. Leave it out to skip the check."
        ),
    )


SNAPSHOT_NAME_PATTERN = r"^[a-zA-Z0-9_-]{1,64}$"


def _snapshot_name(raw: str) -> str:
    """A snapshot name from the URL, held to the rule names are created with: it goes into
    QEMU monitor and qemu-img commands, where a space or a leading dash would change them."""
    name = str(raw or "").strip()
    if not re.fullmatch(SNAPSHOT_NAME_PATTERN, name) or name.startswith("-"):
        raise HTTPException(status_code=400, detail="Invalid snapshot name.")
    return name


class VmSnapshotCreateRequest(BaseModel):
    name: str = Field(..., pattern=SNAPSHOT_NAME_PATTERN, description="Snapshot tag/name")
    description: str | None = Field(None, max_length=256)
    live: bool = Field(False, description="Allow live QGA-quiesced snapshot while VM is running")
    quiesce: bool = Field(True, description="Freeze guest filesystems via QEMU Guest Agent before live snapshot")


class VmSnapshotScheduleRequest(BaseModel):
    enabled: bool = Field(..., description="Enable scheduled VM snapshots")
    cadence: str = Field("daily", pattern="^(hourly|daily|weekly)$", description="Snapshot frequency")
    keep: int = Field(7, ge=1, le=90, description="Number of automatic snapshots to retain")
    quiesce: bool = Field(True, description="Use QEMU Guest Agent fsfreeze for running VMs")


class VmActionRequest(BaseModel):
    # "force_restart" (and the older "restart" / "reboot") press the reset button; a clean restart
    # is POST /vms/{id}/clean-restart
    action: str = Field(..., pattern="^(start|stop|restart|reboot|force_restart|pause|resume|force_off|acpi_shutdown)$")


class VmCleanRestartReply(BaseModel):
    """A clean restart on its way: the page shows "Restarting" and, after wait_seconds, offers
    "Force restart"."""

    status: str = "ok"
    state: str = Field(..., description="The machine's state now (it keeps running while it restarts).")
    restarting: bool = True
    how: str = Field(..., description='"agent" (the guest tools reboot it) or "power_button" (shut down, then start).')
    wait_seconds: int = Field(..., description="How long Kiboto waits before it offers Force restart.")


def kept_disks(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The extra disks after an edit. A disk that is there already keeps its file, name, format and
    size (a size grows through disk/resize, which grows the file too); only its bus can change here.
    It is known by its file, or by its name while it has none yet. Without this an edit sent the
    disks without their files, the list was replaced, and the next start made a new empty disk from
    the name: a disk renamed, or one made without a name, came back empty (its data left behind)."""
    by_path = {str(d["path"]): d for d in old if isinstance(d, dict) and d.get("path")}
    by_name = {str(d["name"]): d for d in old if isinstance(d, dict) and d.get("name")}
    out: list[dict[str, Any]] = []
    for d in new:
        path = str(d.get("path") or "")
        was = by_path.get(path) if path else by_name.get(str(d.get("name") or ""))
        if was is None:
            out.append(dict(d))
        else:
            out.append({**was, "bus": d.get("bus") or was.get("bus") or "virtio"})
    return out


class VmDiskResizeRequest(BaseModel):
    new_size_gb: int = Field(..., ge=1, le=16384, description="Target expanded disk size in Gigabytes")
    disk_index: int | None = Field(0, ge=0, description="0 for primary disk, 1..N for secondary disks")


def _first_answer(opener, urls: list[str]):
    """The first address that answers 200; the last answer (or error) when none does."""
    last_error: Exception | None = None
    for u in urls:
        try:
            resp = opener(u, context="public", headers={"User-Agent": "Kiboto-Hypervisor/2.0"}, timeout=30)
        except OSError as e:
            last_error = e
            continue
        if resp.status == 200 or u == urls[-1]:
            return resp
        resp.close()
    raise last_error or OSError("no address answered")


def _download_iso_worker(task_id: str, catalog_item: dict[str, Any], target_dir: str):
    filename = catalog_item["filename"]
    tmp_path = os.path.join(target_dir, f"{filename}.downloading")
    final_path = os.path.join(target_dir, filename)
    url = catalog_item["download_url"]
    total_bytes = catalog_item.get("size_bytes", 0)
    expected_sha256 = catalog_item.get("sha256")

    expected_sha256 = catalog_item.get("sha512") or expected_sha256  # Debian's cloud images: SHA-512
    start_time = time.time()
    downloaded = 0
    hasher = hashlib.sha512() if catalog_item.get("sha512") else hashlib.sha256()

    try:
        from backend.services.safe_fetch import safe_open

        urls = [url, *(catalog_item.get("mirror_urls") or [])]  # an older release moves to an archive
        with (
            _first_answer(safe_open, urls) as resp,
            open(tmp_path, "wb") as f,
        ):
            if resp.status != 200:
                raise ValueError(f"HTTP {resp.status}")
            content_len = resp.headers.get("Content-Length")
            if content_len:
                with contextlib.suppress(ValueError):
                    total_bytes = int(content_len)
            _DOWNLOAD_TASKS[task_id]["total_bytes"] = total_bytes

            chunk_size = 1024 * 512
            while True:
                if task_id in _ABORT_DOWNLOAD_TASKS:
                    _ABORT_DOWNLOAD_TASKS.discard(task_id)
                    if os.path.exists(tmp_path):
                        with contextlib.suppress(OSError):
                            os.remove(tmp_path)
                    _DOWNLOAD_TASKS[task_id].update(
                        {
                            "status": "cancelled",
                            "error": "Download cancelled by user",
                        }
                    )
                    add_event(
                        "info",
                        "ISO Download Cancelled",
                        f"Download for '{catalog_item['name']}' was cancelled.",
                        event_text("iso_cancelled", name=catalog_item["name"]),
                    )
                    return

                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                hasher.update(chunk)
                downloaded += len(chunk)
                elapsed = max(0.1, time.time() - start_time)
                speed_mb_s = round((downloaded / (1024 * 1024)) / elapsed, 2)
                pct = min(100, int((downloaded / total_bytes) * 100)) if total_bytes > 0 else 50
                _DOWNLOAD_TASKS[task_id].update(
                    {
                        "downloaded_bytes": downloaded,
                        "progress_pct": pct,
                        "speed_mb_s": speed_mb_s,
                    }
                )

        # Mandatory Post-Download Checksum Verification
        computed_sha256 = hasher.hexdigest()
        if expected_sha256 and computed_sha256.lower() != str(expected_sha256).lower():
            if os.path.exists(tmp_path):
                with contextlib.suppress(OSError):
                    os.remove(tmp_path)
            _DOWNLOAD_TASKS[task_id].update(
                {
                    "status": "checksum_mismatch",
                    "error": f"SHA-256 mismatch: expected {expected_sha256}, got {computed_sha256}",
                }
            )
            add_event(
                "warning",
                "ISO Verification Failed",
                f"SHA-256 checksum mismatch for '{catalog_item['name']}'. Corrupted payload removed.",
                event_text("iso_bad", name=catalog_item["name"]),
            )
            return

        if os.path.exists(tmp_path):
            os.replace(tmp_path, final_path)
            with contextlib.suppress(OSError):
                os.chmod(final_path, 0o644)  # QEMU only reads it
        if catalog_item.get("unpack"):  # a ready-made disk (Home Assistant OS, OpenWrt): unpack it
            _DOWNLOAD_TASKS[task_id]["status"] = "unpacking"
            final_path = vm_store.unpack(final_path, catalog_item.get("unpack"))

        _DOWNLOAD_TASKS[task_id].update(
            {
                "status": "completed",
                "progress_pct": 100,
                "path": final_path,
                "sha256": computed_sha256,
            }
        )
        add_event(
            "success",
            "Official ISO Downloaded & Verified",
            f"ISO '{catalog_item['name']}' verified and saved to {final_path}.",
            event_text("iso_ok", name=catalog_item["name"]),
        )
    except Exception as e:
        logger.error("[VM-ISO] Download failed for %s: %s", catalog_item["name"], e)
        if os.path.exists(tmp_path):
            with contextlib.suppress(OSError):
                os.remove(tmp_path)
        _DOWNLOAD_TASKS[task_id].update(
            {
                "status": "failed",
                "error": str(e),
            }
        )
        add_event(
            "warning",
            "ISO Download Failed",
            f"Failed to download '{catalog_item['name']}': {e}",
            event_text("iso_failed", name=catalog_item["name"], error=str(e)),
        )


# causes that are safe and useful to show as they are (an OS or tool message names one of these)
_PLAIN_CAUSES = (
    "No space left on device",
    "Permission denied",
    "Read-only file system",
    "Device or resource busy",
    "Disk quota exceeded",
    "Input/output error",
)


def _vm_failure(what: str, err: object = None) -> ShownServerError:
    """A failed virtual machine action, said as what failed and, where it is a plain one, why. The
    full text goes to the server log. These 500s all answered one generic sentence (VMs finding 27)."""
    raw = (
        err
        if isinstance(err, str)
        else (getattr(err, "stderr", None) or getattr(err, "strerror", None) or str(err or ""))
    )
    cause = next((c for c in _PLAIN_CAUSES if c.lower() in str(raw).lower()), "")
    logger.error("[VM] %s: %s", what, raw)
    if cause:
        return ShownServerError(f"{what}: {cause[0].lower()}{cause[1:]}.", error="vm_failed")
    return ShownServerError(f"{what}. The details are in the server log.", error="vm_failed")


@router.get("/telemetry", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vms_telemetry():
    """Returns KVM hypervisor acceleration state, dynamic memory headroom budget, and CPU capacity."""
    vms = vm_qemu._load_vms()
    host_threads = os.cpu_count() or 8

    budget = vm_host.budget_now(vms)  # what is really free now, the old 10% reserve the least kept
    cpu_cap = vm_host.calculate_cpu_capacity(host_threads, vms)
    kvm = vm_host.get_kvm_status()

    return {
        "kvm": kvm,
        "memory_budget": budget,
        "cpu_capacity": cpu_cap,
        "active_vm_count": len([v for v in vms if v.get("state") == "running"]),
        "total_vm_count": len(vms),
        # what the host really has, for the summary in Settings (VMs report 15-17)
        "vhost_net": any(os.path.exists(p) for p in ("/dev/vhost-net", "/host/dev/vhost-net")),
        "bridges": vm_host.scan_bridges(fallback=False),
        # the real installer folder, named in every ISO text (not an assumed /mnt/user/isos)
        "iso_dir": vm_host.iso_folder(),
    }


def collect_vm_diagnostics() -> dict[str, Any]:
    """Aggregates hypervisor telemetry, VM fleet status, and error logs for diagnostics bundles."""
    telemetry = get_vms_telemetry()
    vms = vm_qemu._load_vms()
    recent_errors: dict[str, list[str]] = {}
    for vm in vms:
        vm_id = vm.get("id")
        vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id) if vm_id else None
        if vm_dir and os.path.isdir(vm_dir):
            err_log = os.path.join(vm_dir, "qemu_last_error.log")
            if os.path.exists(err_log):
                try:
                    with open(err_log, encoding="utf-8", errors="replace") as f:
                        lines = f.readlines()
                        if lines and vm_id:
                            recent_errors[vm_id] = [line.strip() for line in lines[-50:]]
                except Exception:
                    ignored("backend.api.vms.collect_vm_diagnostics")

    return {
        "hypervisor_telemetry": telemetry,
        "vms_inventory": vms,
        "recent_qemu_errors": recent_errors,
    }


@router.get("/kvm/diagnose", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_kvm_diagnose():
    """Returns detailed multi-tier KVM diagnostic report including host hardware and cgroup analysis.
    Always read fresh: it is the "check again" after the owner fixed KVM, not the 5-minute cache."""
    return vm_host.get_kvm_status(use_cache=False)


CONSOLE_SCOPES = ("vms:write", "vms:manage", "system:config")  # who may get a console ticket


@router.get("", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def list_vms(
    light: bool = False,
    launcher: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Lists configured virtual machines with live states and resource allocations. light=1 gives
    only what a refresh of the list needs (state, address, network, CPU and memory), cheaply.
    launcher=1 gives only what a launcher shows, from the saved list alone (no disk, no guest
    agent): [{id, name, state, os_family, console}], console saying whether this person may open
    the machine's screen (the console ticket's own check)."""
    from backend.services import vm_view

    if launcher:  # a template never starts: no launcher shows it
        console = principal.has_any_scope(*CONSOLE_SCOPES)
        saved = read_json(vm_store.VMS_CONFIG_FILE, default=None)
        return [
            vm_view.launcher(vm, console)
            for vm in saved or []
            if isinstance(vm, dict) and vm.get("id") and not vm.get("template")
        ]
    vms = vm_qemu._load_vms()
    build = vm_view.light if light else vm_view.full
    shown = vms if _may_create(principal) else [vm for vm in vms if not vm.get("template")]
    # held: why Delete is not offered now (delete_hold), "" when it is
    return [{**build(vm, vm.get("state") in vm_qemu.ALIVE_STATES), "held": delete_hold(vm, vms)} for vm in shown]


def _may_create(principal: AuthenticatedPrincipal) -> bool:
    """Templates are shown to the people who may make machines (vms:manage), as Create's own rule;
    not to a call without a signed-in person."""
    return isinstance(principal, AuthenticatedPrincipal) and principal.has_any_scope("vms:manage", "system:config")


@router.get("/isos", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_discovered_isos(with_disks: bool = False):
    """Lists available ISO and OS installation images. with_disks (the Disc images page): also the
    disk images in the same folders, marked disk_image: exports (exports/*.qcow2, *.ova), downloaded
    cloud images and ready-made disks, so they can be seen and deleted there too; and with each,
    used_by: the machines that have it in a CD drive or were made from it."""
    isos = vm_host.scan_isos()
    if not with_disks:
        return isos
    from backend.services import vm_disc_use

    disks = vm_host.scan_isos(exts=(*vm_host.DISK_IMAGE_EXTS, ".ova"))
    # used_by (the Disc images page): the machines naming each file, from their saved settings only
    table = vm_disc_use.uses()
    return [
        {**i, "used_by": vm_disc_use.used_by(i["path"], table)}
        for i in isos + [{**d, "disk_image": True} for d in disks]
    ]


@router.get("/disk-images", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def list_disk_images() -> list[dict[str, Any]]:
    """Ready-made disks a new machine can start from (VMs decision 5)."""
    return vm_host.scan_disk_images()


def _image_format(path: str) -> str:
    """iso9660 or udf by the volume descriptor at sector 16, else generic_image."""
    try:
        with open(path, "rb") as f:
            f.seek(32768)
            sector = f.read(1024)
    except Exception:
        ignored("backend.api.vms.upload_iso_file")
        return "generic_image"
    if b"CD001" in sector:
        return "iso9660"
    if any(sig in sector for sig in [b"BEA01", b"NSR02", b"NSR03"]):
        return "udf"
    return "generic_image"


def _write_and_hash_chunk(f, data: bytes, hasher) -> None:
    f.write(data)
    hasher.update(data)


@router.post(
    "/isos/upload",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(pool_first),
        Depends(no_move_under_way),
    ],
)
async def upload_iso_file(
    request: Request,
    filename: str | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Streams an uploaded ISO file into the installer folder (VM_ISO_DIR, or <pool>/vms/isos on a
    managed host: telemetry's iso_dir)."""
    target_dir = vm_host._get_target_iso_dir()
    raw_name = filename or request.headers.get("x-filename") or f"uploaded-{uuid.uuid4().hex[:6]}.iso"
    clean_name = re.sub(r"[^A-Za-z0-9 ._()+-]", "_", os.path.basename(raw_name)).strip(" .") or "uploaded"
    if not clean_name.lower().endswith((".iso", ".img")):
        clean_name += ".iso"

    upload_id = uuid.uuid4().hex[:8]
    root = os.path.normpath(os.path.abspath(target_dir))
    tmp_path = os.path.normpath(os.path.join(root, f".tmp_{upload_id}_{clean_name}"))
    out_path = os.path.normpath(os.path.join(root, clean_name))
    if not (tmp_path.startswith(root + os.sep) and out_path.startswith(root + os.sep)):
        raise HTTPException(status_code=400, detail="Not a file name for an ISO image.")
    total_written = 0
    hasher = hashlib.sha256()

    buffer = bytearray()
    CHUNK_FLUSH_SIZE = 4 * 1024 * 1024  # 4 MB

    try:
        out_file = await asyncio.to_thread(open, tmp_path, "wb")
        with out_file as f:
            async for chunk in request.stream():
                if chunk:
                    buffer.extend(chunk)
                    total_written += len(chunk)
                    if len(buffer) >= CHUNK_FLUSH_SIZE:
                        flush_bytes = bytes(buffer)
                        buffer.clear()
                        await asyncio.to_thread(_write_and_hash_chunk, f, flush_bytes, hasher)
            if buffer:
                flush_bytes = bytes(buffer)
                buffer.clear()
                await asyncio.to_thread(_write_and_hash_chunk, f, flush_bytes, hasher)
    except Exception as e:
        if os.path.exists(tmp_path):
            with contextlib.suppress(OSError):
                os.remove(tmp_path)
        raise _vm_failure("The ISO image was not uploaded", e) from e

    # ISO 9660 & UDF Magic Byte Verification
    # Standard ISO 9660 Primary Volume Descriptor is at sector 16 (offset 32768) with identifier 'CD001'
    format_verified = "generic_image"
    if total_written >= 32774:
        format_verified = await asyncio.to_thread(_image_format, tmp_path)

    try:
        os.replace(tmp_path, out_path)
    except OSError as e:
        if os.path.exists(tmp_path):
            with contextlib.suppress(OSError):
                os.remove(tmp_path)
        raise _vm_failure("The uploaded ISO image could not be stored", e) from e

    sha256_hash = hasher.hexdigest()
    add_event(
        "info",
        "ISO Image Uploaded",
        f"ISO '{clean_name}' ({round(total_written / (1024**3), 2)} GB, {format_verified}) saved to {out_path}.",
        event_text("iso_uploaded", name=clean_name, gb=round(total_written / (1024**3), 2)),
    )
    return {
        "status": "ok",
        "filename": clean_name,
        "path": out_path,
        "size_bytes": total_written,
        "size_formatted": f"{round(total_written / (1024**3), 2)} GB",
        "sha256": sha256_hash,
        "format_verified": format_verified,
    }


def _drop_empty_exports(path: str, roots: list[str]) -> None:
    """The exports folder of an installer folder (vm_clone.export_dir), once its last export is
    deleted: it was left behind empty (VM trial, 9 Dec). Only that folder, directly in an installer
    folder, and only when empty; the next export makes it again."""
    folder = os.path.dirname(path)
    if os.path.basename(folder) != "exports":
        return
    if os.path.realpath(os.path.dirname(folder)) not in {os.path.realpath(r) for r in roots}:
        return
    with contextlib.suppress(OSError):  # not empty, or already gone: it stays as it is
        os.rmdir(folder)


@router.delete("/isos", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
def delete_iso_image(
    path: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    from backend.services.vm_host import iso_dirs

    real_path = resolve_within(path, iso_dirs())
    if not real_path:
        raise HTTPException(status_code=400, detail="Invalid ISO path outside authorized repositories.")

    if not os.path.exists(real_path):
        raise HTTPException(status_code=404, detail="ISO file not found.")
    from backend.services import vm_disc_use

    holders = vm_disc_use.in_a_drive(real_path)
    if holders:  # the machine would lose its disc at its next start, or while it runs
        raise HTTPException(
            status_code=409,
            detail=f"{', '.join(holders)} still has this disc in its CD drive. "
            "Take it out first: Devices on the machine's page.",
        )

    try:
        os.remove(real_path)
    except OSError as e:
        raise _vm_failure("The ISO image was not deleted", e) from e
    _drop_empty_exports(real_path, iso_dirs())

    iso = os.path.basename(real_path)
    add_event("info", "ISO Removed", f"ISO '{iso}' was deleted from repository.", event_text("iso_removed", name=iso))
    return {"status": "ok"}


@router.get("/catalog", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_official_catalog():
    """Lists curated official distribution images with local cache detection."""
    from backend.services import vm_catalog

    # a guided entry (Windows) is "downloaded" once the person saved the file into the ISO folder
    return vm_catalog.with_local_state(vm_host.scan_isos(), vm_host.scan_disk_images())


@router.post(
    "/catalog/{catalog_id}/download",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(pool_first),
        Depends(no_move_under_way),
    ],
)
def download_official_iso(
    catalog_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Initiates a background download of a verified official distribution ISO."""
    from backend.services import vm_catalog

    item = next((c for c in OFFICIAL_ISO_CATALOG if c["id"] == catalog_id), None)
    if not item:
        raise HTTPException(status_code=404, detail=f"Catalog ISO '{catalog_id}' not found.")
    if not item.get("download_url"):  # Windows: from Microsoft's own page (guided_url)
        raise HTTPException(
            status_code=400,
            detail="Kiboto does not download this one: open the link, save the file into the ISO folder.",
        )

    target_dir = vm_host._get_target_iso_dir()
    final_path = os.path.join(target_dir, vm_catalog.kept_name(item))  # what stays on disk, unpacked
    if os.path.exists(final_path):
        return {
            "status": "already_present",
            "message": f"ISO '{item['filename']}' already exists in storage.",
            "path": final_path,
        }

    task_id = f"dl-{catalog_id}-{uuid.uuid4().hex[:6]}"
    _DOWNLOAD_TASKS[task_id] = {
        "task_id": task_id,
        "catalog_id": catalog_id,
        "name": item["name"],
        "filename": item["filename"],
        "status": "downloading",
        "progress_pct": 0,
        "downloaded_bytes": 0,
        "total_bytes": item.get("size_bytes", 0),
        "speed_mb_s": 0.0,
        "started_at": time.time(),
    }

    t = threading.Thread(target=in_this_request(_download_iso_worker), args=(task_id, item, target_dir), daemon=True)
    t.start()

    return {"status": "started", "task_id": task_id, "catalog_id": catalog_id}


@router.get("/catalog/tasks", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_catalog_download_tasks():
    """Returns status and telemetry of active and recent ISO download tasks."""
    return list(_DOWNLOAD_TASKS.values())


@router.delete("/catalog/tasks/{task_id}", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
def cancel_or_remove_catalog_task(
    task_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Cancels an in-flight ISO download task or removes a finished/failed task record."""
    task = _DOWNLOAD_TASKS.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail=f"Download task '{task_id}' not found.")

    if task.get("status") == "downloading":
        _ABORT_DOWNLOAD_TASKS.add(task_id)
        task["status"] = "cancelling"
        return {"status": "cancelling", "task_id": task_id}

    _DOWNLOAD_TASKS.pop(task_id, None)
    return {"status": "removed", "task_id": task_id}


@router.get("/bridges", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_network_bridges():
    """Lists available host network bridges."""
    return vm_host.scan_bridges()


@router.get("/usb-devices", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_host_usb_devices():
    """Lists physical and virtual USB devices connected to the host."""
    return vm_host.scan_host_usb_devices()


def _wants_home(req: VmCreateRequest) -> bool:
    """Whether a new machine's catalog entry or preset asks for the home network (vm_catalog), or
    the household chose "On my home network" for new machines (vm_household)."""
    from backend.services import vm_catalog, vm_household

    entry = vm_catalog.entry(req.catalog_id or "") or {}
    return entry.get("network") == "home" or req.preset == "home_assistant" or vm_household.wants_home()


def _household() -> dict[str, Any]:
    from backend.services import vm_household

    return vm_household.read()


def _new_screen() -> dict[str, str]:
    from backend.services import vm_household

    return vm_household.for_new_screen()


def _new_give_back(req: VmCreateRequest) -> bool:
    """Memory give-back for a new machine (vm_balloon.for_new): asked on with a PCI device is a 400."""
    try:
        return vm_balloon.for_new(req.memory_give_back, req.pci_passthrough)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _give_back(target_vm: dict[str, Any], req: VmUpdateRequest) -> None:
    """Memory give-back from the next start. Asked on for a machine that keeps a PCI device is a 400;
    a PCI device added turns it off. A machine made before keeps no field until it is changed, so its
    page can still offer it (and a value that does not change is not written)."""
    if req.memory_give_back is not None and req.memory_give_back != bool(target_vm.get(vm_balloon.FIELD)):
        if req.memory_give_back and vm_balloon.has_pci(target_vm):
            raise HTTPException(status_code=400, detail=vm_balloon.REFUSED_WITH_PCI)
        target_vm[vm_balloon.FIELD] = bool(req.memory_give_back)
    elif req.memory_give_back is False:
        target_vm[vm_balloon.FIELD] = False  # "Not now" on its page: chosen, no longer offered
    if target_vm.get(vm_balloon.FIELD) and vm_balloon.has_pci(target_vm):
        target_vm[vm_balloon.FIELD] = False


def _bridge_allowed(bridge: str | None) -> None:
    """A link Kiboto makes for machines itself (a VLAN link or bridge, a tap) is never a machine's
    network by name (400, as an adapter on one is refused: vm_nics)."""
    from backend.services import vm_net

    if bridge and vm_net.own_link(bridge):
        raise HTTPException(status_code=400, detail=f"{bridge} is not a network a machine can join.")


def _new_vm_record(req: VmCreateRequest) -> dict[str, Any]:
    """A new machine's stored fields from the request, a preset's filled in (vm_presets)."""
    from backend.services import vm_net, vm_presets

    _bridge_allowed(req.bridge)
    # Generate deterministic random KVM MAC address (52:54:00:xx:xx:xx)
    mac = "52:54:00:" + ":".join(f"{os.urandom(1)[0]:02x}" for _ in range(3))
    firmware = req.firmware or "seabios"
    fields: dict[str, Any] = {
        "id": f"vm-{uuid.uuid4().hex[:8]}",
        "name": req.name,
        "description": req.description or "",
        "os_family": req.os_family,
        "state": "stopped",
        "vcpus": req.vcpus,
        "ram_gb": req.ram_gb,
        "disk_size_gb": req.disk_size_gb,
        "disk_format": req.disk_format,
        "disk_bus": req.disk_bus,
        "iso_path": req.iso_path,
        "driver_iso_path": req.driver_iso_path or None,
        "disk_image_path": req.disk_image_path or None,
        # the private network unless the catalog entry or preset asks for the home one (vm_net)
        "bridge": req.bridge or vm_net.default_network(None, _wants_home(req)),
        "mac": mac,
        "autostart": req.autostart,
        "autostart_order": req.autostart_order,
        "autostart_delay_s": req.autostart_delay_s,
        "uptime_seconds": 0,
        "ip_address": "",
        "override_active": req.override_limits,
        "host_shares": req.host_shares,
        "secondary_disks": req.secondary_disks,
        "boot_order": req.boot_order or "iso",
        "firmware": firmware,
        # new UEFI machines get the q35 chipset with SMM, which the secure-boot UEFI firmware and
        # Windows 11 need; machines made before keep the chipset they were installed on
        "machine": "q35" if firmware == "uefi" else "pc",
        "secure_boot": bool(req.secure_boot) if req.secure_boot is not None else False,
        "video_adapter": req.video_adapter or req.display_adapter or "virtio-gpu",
        "tpm_enabled": bool(req.tpm_enabled),
        "usb_passthrough": usb_checked(req.usb_passthrough or []),
        "pci_passthrough": _pci_list(req.pci_passthrough, []),
        # left out: the household's "Copy and paste" for new machines (vm_household), off by default
        "clipboard_channel": bool(req.clipboard_channel)
        if "clipboard_channel" in req.model_fields_set
        else _household()["clipboard"],
        "memory_give_back": _new_give_back(req),
        "cloud_image_id": req.cloud_image_id or (req.catalog_id if req.cloud_init else None),
        "catalog_id": req.catalog_id,
        "created_at": int(time.time()),
        # the screen scaling and keyboard layout the household gives new machines (Show advanced)
        **_new_screen(),
    }
    if req.cpu_affinity:
        fields["cpu_affinity"] = _cpu_affinity(req.cpu_affinity)
    if req.adapters:  # its adapters (vm_nics), the first one's network included
        from backend.services import vm_nics

        try:
            vm_nics.apply(fields, req.adapters)
        except vm_nics.NicRefused as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
    if req.preset:
        try:
            fields = vm_presets.apply(
                req.preset, fields, set(req.model_fields_set), vm_host.scan_isos(), vm_host.scan_disk_images()
            )
        except vm_presets.PresetError as e:
            from backend.services import vm_view

            raise vm_view.refusal(409, str(e), "vm_preset_missing", e.text_key, e.params) from e
    from backend.services import vm_hyperv

    # on for new Windows machines; machines made before have none, so they stay as they were
    fields["windows_speed"] = vm_hyperv.default_for_new(fields.get("os_family"), req.windows_speed)
    if not fields.get("disk_path"):  # at the place Where machines live › Change chose (vm_move)
        from backend.services import vm_move

        if place := vm_move.new_disk_path(fields["id"]):
            fields["disk_path"] = place
    return fields


def _pci_list(raw: Any, old: Any) -> list[dict[str, Any]]:
    """A machine's PCI entries as sent, with a card's vBIOS mark only as the machine had it: reading
    or uploading the file sets it (vm_gpu)."""
    from backend.services import vm_gpu

    return vm_gpu.kept_marks(vm_host._sanitize_pci_list(raw), old)


def _gaming_card(new_vm: dict[str, Any]) -> None:
    """The Gaming PC's card, refused with the PCI page's own words (vm_passthrough.check_pci)."""
    from backend.services import vm_gpu

    try:
        vm_gpu.check_gaming(new_vm["pci_passthrough"])
    except SaidError as e:
        raise ApiError(409, str(e), "vm_gpu_refused", text=e.text) from e


def _cloud_seed(new_vm: dict[str, Any], raw: dict[str, Any] | None) -> None:
    """The cloud-init seed disc beside a cloud image's disk, attached as its CD."""
    from backend.services import vm_cloudinit, vm_view

    try:
        settings = vm_cloudinit.checked(raw)
    except vm_cloudinit.SeedError as e:
        raise vm_view.refusal(400, str(e), "vm_cloud_init_invalid", e.text_key, e.params) from e
    seed = vm_store.vm_file(new_vm["id"], "seed.iso")
    os.makedirs(os.path.dirname(seed), exist_ok=True)
    try:
        vm_cloudinit.write_seed(seed, vm_cloudinit.seed_files(new_vm, settings))
    except (OSError, RuntimeError) as e:
        raise _vm_failure("The cloud-init disc was not made", e) from e
    new_vm["iso_path"] = seed
    new_vm["cloud_init_user"] = settings["user"]


def _windows_seed(new_vm: dict[str, Any], raw: dict[str, Any]) -> None:
    """Install Windows for me: the answer-file disc in its own CD drive (vm_unattend). Only the
    user name is kept with the machine; the password goes onto the disc and nowhere else."""
    from backend.services import vm_unattend, vm_view

    if new_vm.get("os_family") != "windows" or new_vm.get("firmware") != "uefi":
        raise vm_view.refusal(
            400, "Install Windows for me is for a Windows machine with UEFI.", "vm_windows_setup_invalid",
            "srv.vmwin_needs_uefi",
        )  # fmt: skip
    if not new_vm.get("driver_iso_path"):
        raise vm_view.refusal(
            400, "Install Windows for me needs the driver disc (virtio-win).", "vm_windows_setup_invalid",
            "srv.vmwin_needs_drivers",
        )  # fmt: skip
    try:
        settings = vm_unattend.checked(raw)
    except vm_unattend.SetupError as e:
        raise vm_view.refusal(400, str(e), "vm_windows_setup_invalid", e.text_key, e.params) from e
    try:
        vm_unattend.write(new_vm, settings)
    except (OSError, RuntimeError) as e:
        raise _vm_failure("The Windows setup disc was not made", e) from e
    new_vm["unattend"] = True
    new_vm["windows_setup_user"] = settings["user"]


@router.post(
    "",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(pool_first),
        Depends(no_move_under_way),
    ],
)
@vm_qemu.locked
def create_vm(req: VmCreateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Provisions a new virtual machine with dynamic headroom validation and volume mappings.
    preset "windows11", "home_assistant", "cloud" (with cloud_init), "android" or "router" (OPNsense, or
    pfSense from the person's own disc, with two networks: `adapters`, or a network card in
    pci_passthrough) fills in the rest."""
    vm_store._validate_vm_inputs(req.secondary_disks, req.iso_path, req.host_shares)
    vm_store.refuse_encrypted_shares(req.host_shares)
    vm_store._validate_vm_inputs([], req.driver_iso_path, [])
    vm_store._validate_vm_inputs([], req.disk_image_path, [])
    vm_store.new_disks_problem(req.secondary_disks)
    reads = [
        ("The ISO", req.iso_path),
        ("The driver disc", req.driver_iso_path),
        ("The disk image", req.disk_image_path),
    ]
    vm_store.attach_access(principal, req.secondary_disks, reads, req.host_shares)  # OS10-APPSVM-10
    if vm_host._sanitize_pci_list(req.pci_passthrough):
        _pci_needs_admin(principal)
    vms = vm_qemu._load_vms()
    if any(v["name"].lower() == req.name.lower() for v in vms):
        raise HTTPException(status_code=400, detail=f"Virtual machine '{req.name}' already exists.")
    if req.preset == "cloud" and not req.cloud_init:
        raise HTTPException(status_code=400, detail="A cloud image needs a user and an SSH key or password.")
    from backend.services import vm_places, vm_view

    link = vm_places.link_in_place()
    if link:
        raise vm_view.refusal(
            409, f"{link} is a link, not a folder: nothing was changed.", "place_not_a_folder",
            "srv.place_not_a_folder", {"path": link},
        )  # fmt: skip

    new_vm = _new_vm_record(req)
    if req.preset == "gaming":  # one graphics card the PCI page lets machines have
        _gaming_card(new_vm)
    new_vm["folder_sharing"] = _folder_sharing(req.folder_sharing, principal)
    budget = vm_host.budget_now(vms)
    no_room = vm_host.create_refusal(new_vm["disk_size_gb"], req.disk_format, vm_host.disk_free_bytes())
    if no_room:
        raise HTTPException(status_code=400, detail=no_room)

    # Validate RAM allocation against safe headroom unless overridden
    if not req.override_limits and new_vm["ram_gb"] > budget["safe_headroom_gb"]:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Requested RAM ({new_vm['ram_gb']} GB) exceeds safe headroom "
                f"({budget['safe_headroom_gb']} GB). Enable Advanced Override to bypass safety limits."
            ),
        )
    if new_vm.get("preset") == "cloud" or req.cloud_init:  # the page sends cloud_init with the image's disk
        _cloud_seed(new_vm, req.cloud_init)
    if req.windows_setup is not None:
        _windows_seed(new_vm, req.windows_setup)

    try:  # a dataset or subvolume of its own on Kiboto OS (ADR 0015), before the machine is recorded
        vm_places.make_own(new_vm["id"])
    except (OSError, ValueError) as e:
        raise _vm_failure("The machine's folder was not made, so the machine was not created", e) from e
    vms.append(new_vm)
    vm_qemu._save_vms(vms)
    from backend.api.vm_household import for_new_machine

    for_new_machine(new_vm["id"])  # the household's backup plan and snapshots for new machines

    add_event(
        "info",
        "Virtual Machine Created",
        f"VM '{req.name}' created ({new_vm['vcpus']} vCPUs, {new_vm['ram_gb']} GB RAM).",
        event_text("vm_created", name=req.name, cpus=new_vm["vcpus"], gb=new_vm["ram_gb"]),
    )
    return vm_view.full(new_vm, False)


# ---- Host PCI / GPU passthrough (VFIO) ----


@router.get("/iommu-groups", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_host_iommu_groups():
    """Scans Linux host sysfs /sys/kernel/iommu_groups to report IOMMU isolation groups and PCI devices."""
    iommu_path = "/sys/kernel/iommu_groups"
    if not os.path.exists(iommu_path):
        iommu_path = "/host/sys/kernel/iommu_groups"

    has_iommu = os.path.exists(iommu_path)
    groups = []
    # on Kiboto OS the root service hands a device to vfio-pci as its machine starts (A6)
    binds = vm_unit.in_units()
    system_disk = vm_passthrough.system_disk_slots() if binds and has_iommu else set()

    if has_iommu:
        try:
            for group_dir in sorted(os.listdir(iommu_path), key=lambda x: int(x) if x.isdigit() else 999):
                full_group = os.path.join(iommu_path, group_dir, "devices")
                if not os.path.isdir(full_group):
                    continue
                devs = []
                for pci_slot in sorted(os.listdir(full_group)):
                    dev_path = os.path.join(full_group, pci_slot)
                    vendor_id = ""
                    device_id = ""
                    dev_class = ""
                    boot_vga = False
                    render_nodes: list[str] = []
                    try:
                        vfile = os.path.join(dev_path, "vendor")
                        if os.path.exists(vfile):
                            with open(vfile) as f:
                                vendor_id = f.read().strip().replace("0x", "")
                        dfile = os.path.join(dev_path, "device")
                        if os.path.exists(dfile):
                            with open(dfile) as f:
                                device_id = f.read().strip().replace("0x", "")
                        cfile = os.path.join(dev_path, "class")
                        if os.path.exists(cfile):
                            with open(cfile) as f:
                                dev_class = f.read().strip().replace("0x", "")
                        bvfile = os.path.join(dev_path, "boot_vga")
                        if os.path.exists(bvfile):
                            with open(bvfile) as f:
                                boot_vga = f.read().strip() == "1"
                        drm_dir = os.path.join(dev_path, "drm")
                        if os.path.isdir(drm_dir):
                            render_nodes = sorted(entry for entry in os.listdir(drm_dir) if entry.startswith("renderD"))
                    except Exception:
                        ignored("backend.api.vms.get_host_iommu_groups")
                    is_primary_render_gpu = ("renderD128" in render_nodes) or (
                        dev_class.lower().startswith("03") and boot_vga
                    )
                    devs.append(
                        {
                            "slot": pci_slot,
                            "driver": (drv := vm_host._pci_device_driver(pci_slot)),
                            "vfio_ready": drv == "vfio-pci",
                            "binds_at_start": binds
                            and drv != "vfio-pci"
                            and pci_slot not in system_disk
                            and not dev_class.startswith(("0604", "0600")),
                            "vendor_id": vendor_id,
                            "device_id": device_id,
                            "class_code": dev_class,
                            "boot_vga": boot_vga,
                            "render_nodes": render_nodes,
                            "is_primary_render_gpu": is_primary_render_gpu,
                            "name": f"PCI Device [{vendor_id}:{device_id}]",
                        }
                    )
                groups.append(
                    {
                        "group_id": int(group_dir) if group_dir.isdigit() else group_dir,
                        "devices": devs,
                    }
                )
        except Exception as e:
            logger.warning(f"Error scanning IOMMU groups: {e}")

    # names from the PCI ID list (pciutils on Kiboto OS, ADR 0013), read once for the whole list
    found = vm_pci.names({(d["vendor_id"], d["device_id"]) for g in groups for d in g["devices"]})
    for d in (d for g in groups for d in g["devices"]):
        d["name"] = found.get(f"{d['vendor_id']}:{d['device_id']}") or d["name"]
    return {
        "iommu_enabled": has_iommu and len(groups) > 0,
        "vfio_available": vm_host._vfio_available() or binds,
        "binds_at_start": binds,
        "total_groups": len(groups),
        "groups": groups,
    }


@router.get(
    "/backups",
    dependencies=[Depends(require_scope("vms:read", "system:config"))],
)
async def list_all_virtual_machine_backups():
    """Lists every VM backup, also those of machines deleted since (vm_exists false): they can be
    restored as they were or as a new machine."""
    from backend.services import vm_backup

    try:
        vms = await asyncio.to_thread(vm_qemu._load_vms)
        backups = await asyncio.to_thread(vm_backup.list_all, vms)
        return {"status": "ok", "backups": backups}
    except Exception as e:
        raise _vm_failure("The backups could not be listed", e) from e


class VmRestoreRequest(BaseModel):
    as_new: bool = Field(False, description="Restore as a new machine beside the old one")
    name: str | None = Field(None, max_length=64, description="The new machine's name (as_new)")


@router.post(
    "/backups/{backup_id}/restore",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(no_move_under_way),
        Depends(require_confirmation("vm.restore")),
    ],
)
async def restore_virtual_machine_backup(backup_id: str, req: VmRestoreRequest | None = None):
    """Restores a machine from a backup (a folder or an older archive), over the machine or, with
    as_new, as a new machine of its own (new id, name and network address)."""
    from backend.services import vm_backup
    from backend.services.app_backup import VmIsRunning

    as_new = bool(req and req.as_new)
    try:
        res = await asyncio.to_thread(vm_backup.restore, backup_id, as_new, req.name if req else None)
        return {"status": "ok", "result": res}
    except vm_backup.RestoreBusy as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except vm_backup.NotEnoughRoom as e:
        need, free = vm_backup.size_text(e.need), vm_backup.size_text(e.free)
        text = said("vm_restore_no_room", need=need, free=free, missing=e.missing_gb, pool=e.pool)
        raise ApiError(507, str(e), "no_room", text=text) from e
    except vm_backup.RestoreRefused as e:
        raise HTTPException(status_code=400 if as_new else 404, detail=str(e)) from e
    except VmIsRunning as e:
        raise HTTPException(
            status_code=409,
            detail="The machine is running or paused. Shut it down first, then restore the backup.",
        ) from e
    except ValueError as ve:
        raise HTTPException(status_code=404, detail=str(ve)) from ve
    except FileNotFoundError as fe:
        raise HTTPException(status_code=404, detail=str(fe)) from fe
    except Exception as e:
        raise _vm_failure("The backup was not restored", e) from e


@router.delete(
    "/backups/{backup_id}",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(require_confirmation("backup.delete")),
    ],
)
async def delete_virtual_machine_backup(backup_id: str):
    """Deletes a VM backup archive from disk and updates registry."""
    from backend.services import vm_backup

    try:
        ok = await asyncio.to_thread(vm_backup.delete, backup_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Backup record not found.")
        return {"status": "ok", "deleted": True, "backup_id": backup_id}
    except HTTPException:
        raise
    except Exception as e:
        raise _vm_failure("The backup was not deleted", e) from e


@router.get("/{vm_id}", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vm_detail(vm_id: VmId, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Retrieves detailed virtual machine configuration, attachments, and runtime state. A template
    is there only for those who may make machines."""
    vms = vm_qemu._load_vms()
    target = next((v for v in vms if v["id"] == vm_id), None)
    if not target or (target.get("template") and not _may_create(principal)):
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    from backend.services import vm_snapshots, vm_view

    vnc_port = vm_qemu._get_qemu_vnc_port(vms, vm_id)
    is_alive = vm_qemu._is_qemu_process_alive(vm_id)
    detail = vm_view.full(target, target.get("state") in vm_qemu.ALIVE_STATES)
    detail["vnc_port"] = vnc_port
    detail["is_alive"] = is_alive
    detail["network_mode"] = target.get("network_mode", "slirp")
    detail["connection_summary"] = {
        "web_console": f"/api/vms/{vm_id}/console",
        "ssh_command": detail["ssh_command"],
    }
    detail["snapshot_schedule"] = vm_snapshots.schedule_view(vm_id)
    return detail


def _renamed(new_name: str) -> str:
    """A new name by the rule of a first one, or a 400 that says the rule."""
    from backend.services import vm_names, vm_view

    try:
        return vm_names.checked(new_name)
    except vm_names.NameRefused as e:
        raise vm_view.refusal(400, str(e), "vm_name_bad", e.text_key, {}) from e


@router.put("/{vm_id}", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
@router.patch("/{vm_id}", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
@vm_qemu.locked
def update_vm(
    vm_id: VmId,
    req: VmUpdateRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Updates virtual machine configuration (RAM, vCPUs, name, description, ISO path, boot order, autostart)."""
    vm_store._validate_vm_inputs(req.secondary_disks, req.iso_path, req.host_shares)
    vm_store.refuse_encrypted_shares(req.host_shares)
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    refuse_unseen_lists(target_vm, req)

    is_running = vm_qemu._is_qemu_process_alive(vm_id) or target_vm.get("state") == "running"
    vm_store.new_disks_problem(req.secondary_disks or [], target_vm.get("secondary_disks"))
    sent = req.model_fields_set
    reads = [
        (w, getattr(req, k)) for w, k in (("The ISO", "iso_path"), ("The driver disc", "driver_iso_path")) if k in sent
    ]
    vm_store.attach_access(principal, req.secondary_disks, reads, req.host_shares, had=target_vm)  # OS10-APPSVM-10
    pci = None if req.pci_passthrough is None else _pci_list(req.pci_passthrough, target_vm.get("pci_passthrough"))
    if pci is not None and pci != vm_host._sanitize_pci_list(target_vm.get("pci_passthrough")):
        _pci_needs_admin(principal)
    hardware_before = _hardware(target_vm)

    if req.name is not None and req.name.strip():
        new_name = req.name.strip()
        # a new name follows the rule of a first one (vm_names); the id, not the name, names files
        if new_name != target_vm.get("name"):
            new_name = _renamed(new_name)
        if any(v["id"] != vm_id and v["name"].lower() == new_name.lower() for v in vms):
            raise HTTPException(status_code=400, detail=f"Virtual machine '{new_name}' already exists.")
        target_vm["name"] = new_name

    if req.description is not None:
        target_vm["description"] = req.description

    # processors and memory changed while it runs are used from its next start: the machine's page
    # says so ("Changes apply after a restart", vm_pending) with Undo changes and Shut down and apply
    if req.vcpus is not None:
        target_vm["vcpus"] = req.vcpus

    if req.ram_gb is not None:
        target_vm["ram_gb"] = req.ram_gb

    if "iso_path" in req.model_fields_set:  # sent as null means "none": it used to mean "no change"
        target_vm["iso_path"] = req.iso_path.strip() if req.iso_path and req.iso_path.strip() else None

    if "driver_iso_path" in req.model_fields_set:
        vm_store._validate_vm_inputs([], req.driver_iso_path, [])
        target_vm["driver_iso_path"] = (req.driver_iso_path or "").strip() or None

    if req.boot_order is not None:
        target_vm["boot_order"] = req.boot_order

    if req.autostart is not None:
        target_vm["autostart"] = req.autostart

    if req.override_limits is not None:
        target_vm["override_active"] = req.override_limits

    if req.secondary_disks is not None:
        target_vm["secondary_disks"] = kept_disks(target_vm.get("secondary_disks") or [], req.secondary_disks)

    if req.host_shares is not None:
        target_vm["host_shares"] = req.host_shares

    if req.firmware is not None:
        if req.firmware == "uefi" and target_vm.get("firmware") != "uefi":
            # the switch to UEFI kept the old 'pc' chipset, which the Secure Boot firmware cannot start on
            target_vm["machine"] = "q35"
            target_vm.setdefault("secure_boot", False)  # a choice of its own (the Secure Boot switch)
        target_vm["firmware"] = req.firmware

    if req.video_adapter is not None or req.display_adapter is not None:
        target_vm["video_adapter"] = req.video_adapter or req.display_adapter

    if req.tpm_enabled is not None:
        target_vm["tpm_enabled"] = bool(req.tpm_enabled)

    if req.usb_passthrough is not None:
        # each by a stable name (ADR 0014); never the NAS's own network adapter (OS10-APPSVM-6)
        target_vm["usb_passthrough"] = usb_checked(req.usb_passthrough, target_vm.get("usb_passthrough"))
    if pci is not None:  # a card's vBIOS mark only from reading or uploading its file (vm_gpu)
        target_vm["pci_passthrough"] = pci
    _apply_newer_fields(vm_id, target_vm, req, is_running)
    _drop_memory_restore(target_vm, hardware_before, is_running)

    vm_qemu._save_vms(vms)
    add_event(
        "info",
        "VM Updated",
        f"VM '{target_vm['name']}' configuration updated.",
        event_text("vm_updated", name=target_vm["name"]),
    )
    from backend.services import vm_view

    return vm_view.full(target_vm, target_vm.get("state") in vm_qemu.ALIVE_STATES)


_LISTS = ("usb_passthrough", "pci_passthrough", "host_shares", "secondary_disks")


def refuse_unseen_lists(stored: dict[str, Any], req: VmUpdateRequest) -> None:
    """409 when a save replaces a machine's devices, shares or extra disks from a form drawn with a
    different number of them than are stored (VM R1: a form drawn from the light list sent them all
    empty, and the machine lost them). A list not sent already changes nothing, and one sent empty
    by a form that saw the stored entries removes them as asked; without seen_counts (scripts, older
    pages) nothing is checked."""
    seen = req.seen_counts
    if seen is None:
        return
    for key in _LISTS:
        had = stored.get(key)
        if getattr(req, key) is not None and int(seen.get(key, 0)) != (len(had) if isinstance(had, list) else 0):
            raise ApiError(
                409,
                "This machine's devices, shares or disks changed since the form was opened: open it again.",
                "vm_settings_changed",
            )


def usb_checked(raw: list[dict[str, Any]], had: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The machine's USB entries as they are stored; 400 when a new one is the USB network adapter
    the NAS's own connection runs through (OS10-APPSVM-6). Entries it had are not looked at again."""
    entries = vm_usb.normalize(raw)
    old = {str(e.get("key")) for e in had or [] if isinstance(e, dict)}
    try:
        vm_usb.refuse_uplink([e for e in entries if e["key"] not in old])
    except SaidError as e:
        raise ApiError(400, str(e), "vm_usb_uplink", text=e.text) from e
    return entries


def _folder_sharing(asked: str | None, principal: AuthenticatedPrincipal) -> str:
    """virtiofs or 9p for a new machine (vm_virtiofs.for_new): virtiofs starts a program of the root
    service's for each folder, so it is an administrator's (system:config), like a PCI device."""
    from backend.services import vm_virtiofs

    try:
        return vm_virtiofs.for_new(asked, principal.has_scope("system:config"))
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


def _pci_needs_admin(principal: AuthenticatedPrincipal) -> None:
    """Handing a PCI device to a machine unbinds the host's driver as root: an administrator's
    choice (system:config), like the PCI page itself (AV-9)."""
    if not principal.has_scope("system:config"):
        from backend.errors import ApiError, said

        raise ApiError(
            403,
            "Passing a PCI device to a machine needs the right to change the system settings.",
            "vmpci_needs_admin",
            text=said("vmpci_needs_admin"),
        )


# what a live snapshot's memory was taken with: changed, QEMU cannot load that memory any more
_HARDWARE = (
    "vcpus", "ram_gb", "sockets", "cores", "threads", "machine", "firmware", "secure_boot", "disk_bus",
    "video_adapter", "tpm_enabled", "usb_passthrough", "pci_passthrough", "host_shares", "clipboard_channel",
    "windows_speed",
    "memory_give_back",
)  # fmt: skip


def _hardware(vm: dict[str, Any]) -> str:
    def same(v: Any) -> Any:  # 4 and 4.0 GB are the same memory
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v

    disks = [
        (d.get("path") or d.get("name"), d.get("bus") or "virtio")
        for d in vm.get("secondary_disks") or []
        if isinstance(d, dict)
    ]

    def value(k: str) -> Any:  # a machine made before has no give-back field: the same as off
        return bool(vm.get(k)) if k == vm_balloon.FIELD else same(vm.get(k))

    return json.dumps([[value(k) for k in _HARDWARE], disks], sort_keys=True, default=str)


def _drop_memory_restore(vm: dict[str, Any], before: str, running: bool = False) -> None:
    """A machine gone back to a live snapshot while off starts with its memory (-loadvm); after a
    hardware change that memory no longer fits and every start failed (AV-13). The pending restore
    is dropped then, and said: the machine starts fresh from the snapshot's disks. A save of the
    last NAS shutdown is removed from its files too (vm_save); a person's own snapshot stays."""
    snap = vm.get("loadvm_next_start")
    if not snap or _hardware(vm) == before:
        return
    vm["loadvm_next_start"] = None
    if not running:
        vm_qemu._drop_save(vm, str(snap))
    add_event(
        "warning",
        "VM memory not restored",
        f"{vm.get('name')} starts without the memory of snapshot {snap}: its settings changed since.",
        event_text("vm_loadvm_dropped", name=vm.get("name"), snap=snap),
    )


def _cpu_affinity(cores: list[int] | None) -> list[int] | None:
    """The processor cores a machine is kept to, from its next start (taskset; on Kiboto OS its
    unit's CPUAffinity=). It was accepted and dropped without a word. None for any core."""
    if not cores:
        return None
    count = os.cpu_count() or 1
    if min(cores) < 0 or max(cores) >= count:
        raise HTTPException(status_code=400, detail=f"Processor cores on this computer are numbered 0 to {count - 1}.")
    return sorted(set(cores))


_LAYOUT = ("sockets", "cores", "threads")


def _cpu_layout(target_vm: dict[str, Any], req: VmUpdateRequest) -> None:
    """Sockets x cores x threads (the edit dialog's "For experts"), used from the next start. All
    three sent empty: QEMU lays the processors out itself again. They must make the machine's
    processor count, or QEMU refuses to start it: a layout or a new count that does not is a 400."""
    sent = req.model_fields_set & set(_LAYOUT)
    if sent:
        values = [getattr(req, k) for k in _LAYOUT]
        if all(v is None for v in values):
            for k in _LAYOUT:
                target_vm.pop(k, None)
        else:
            target_vm.update({k: int(v or 1) for k, v in zip(_LAYOUT, values, strict=True)})
    elif req.vcpus is None:
        return
    sockets, cores, threads = (int(target_vm.get(k) or 0) for k in _LAYOUT)
    vcpus = int(target_vm.get("vcpus") or 2)
    if sockets and cores and sockets * cores * (threads or 1) != vcpus:
        raise HTTPException(
            status_code=400,
            detail=f"Sockets x cores x threads make {sockets * cores * (threads or 1)}, not the machine's {vcpus} processors.",
        )


def _apply_newer_fields(vm_id: str, target_vm: dict[str, Any], req: VmUpdateRequest, is_running: bool) -> None:
    """The settings the rebuilt page edits: network, Secure Boot, disk bus, start order, clipboard,
    and the processor layout."""
    _cpu_layout(target_vm, req)
    _give_back(target_vm, req)
    if req.cpu_affinity is not None:
        target_vm["cpu_affinity"] = _cpu_affinity(req.cpu_affinity)  # [] lets it use any core again
    if req.bridge is not None:
        _bridge_allowed(req.bridge)
        target_vm["bridge"] = req.bridge  # takes effect at the next start
    if req.adapters is not None:  # the adapter list (vm_nics), the first one's network included
        from backend.services import vm_nics

        try:
            vm_nics.apply(target_vm, req.adapters)
        except vm_nics.NicRefused as e:
            raise HTTPException(status_code=400, detail=str(e)) from None
    if req.autostart_order is not None:
        target_vm["autostart_order"] = req.autostart_order
    if req.autostart_delay_s is not None:
        target_vm["autostart_delay_s"] = req.autostart_delay_s
    if req.clipboard_channel is not None:
        target_vm["clipboard_channel"] = bool(req.clipboard_channel)
    if req.windows_speed is not None and bool(req.windows_speed) != bool(target_vm.get("windows_speed")):
        target_vm["windows_speed"] = bool(req.windows_speed)  # from the next start; unsent off stays unset
    if req.disk_bus is not None and req.disk_bus != (target_vm.get("disk_bus") or "virtio"):
        if is_running:
            raise HTTPException(
                status_code=400, detail="Shut the machine down before changing how its disk is attached."
            )
        target_vm["disk_bus"] = req.disk_bus
    if req.secure_boot is not None:
        from backend.services import vm_view

        if bool(req.secure_boot) != vm_view.secure_boot_on(target_vm):
            if is_running:
                raise HTTPException(
                    status_code=400, detail="Shut the machine down before turning Secure Boot on or off."
                )
            if req.secure_boot and target_vm.get("firmware") != "uefi":
                raise HTTPException(status_code=400, detail="Secure Boot needs UEFI: choose UEFI first.")
            _vars_aside(vm_id)  # the variables come from the matching template at the next start
        target_vm["secure_boot"] = bool(req.secure_boot)
        if req.secure_boot:
            target_vm["machine"] = "q35"


def _vars_aside(vm_id: str) -> None:
    """Moves the machine's UEFI variables aside (kept, renamed) so the next start makes new ones from
    the template that goes with the Secure Boot choice: keys enrolled, or none."""
    for name in ("OVMF_VARS.qcow2", "OVMF_VARS.fd"):
        path = vm_store.vm_file(vm_id, name)
        if os.path.exists(path):
            with contextlib.suppress(OSError):
                os.replace(path, f"{path}.before-{time.strftime('%Y%m%d-%H%M%S')}")


@router.get("/{vm_id}/connection-info", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vm_connection_info(
    vm_id: VmId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Returns multi-protocol access credentials (SSH, VNC, Web Console) for a target VM."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    from backend.services import vm_view

    vnc_port = vm_qemu._get_qemu_vnc_port(vms, vm_id)
    view = vm_view.light(target_vm, target_vm.get("state") in vm_qemu.ALIVE_STATES)  # one source with the list
    ip = view["ip"] or ""
    return {
        "vm_id": vm_id,
        "name": target_vm["name"],
        "state": target_vm.get("state", "stopped"),
        "ip_address": ip,
        "ssh_command": vm_view.ssh_command(target_vm, ip),
        "vnc_port": vnc_port,
        "console_url": f"/api/vms/{vm_id}/console",
        "has_ip": bool(ip),
        "is_iso_boot": bool(target_vm.get("iso_path")),
        "network": view["network"],
    }


@router.post("/{vm_id}/console/token", dependencies=[Depends(require_scope(*CONSOLE_SCOPES))])
def create_console_token(
    vm_id: VmId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Issues single-use ephemeral ticket for noVNC / serial console WebSocket streaming."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    ticket = f"zct_{uuid.uuid4().hex}"
    _CONSOLE_TICKETS[ticket] = {
        "vm_id": vm_id,
        "user_id": principal.user_id,
        "username": principal.username,
        "created_at": time.time(),
        "expires_at": time.time() + 60,
    }
    return {
        "ticket": ticket,
        "ws_url": f"/api/vms/{vm_id}/console/ws?ticket={ticket}",
        "ws_console_url": f"/api/vms/{vm_id}/console/ws?ticket={ticket}",
        "ws_serial_url": f"/api/vms/{vm_id}/serial/ws?ticket={ticket}",
        "vm_id": vm_id,
        "expires_in": 60,
    }


def _validate_console_ticket(ticket: str | None, vm_id: str) -> bool:
    return _console_credential(ticket, vm_id) is not None


def _console_credential(ticket: str | None, vm_id: str) -> dict[str, Any] | None:
    """What opens this machine's console (its console ticket, a session, an API token or a stream
    ticket with a console scope, as a session-like dict), used up when single-use; None if nothing."""
    if not ticket:
        return None
    now = time.time()
    # Prune expired tickets
    expired = [k for k, v in _CONSOLE_TICKETS.items() if v.get("expires_at", 0) <= now]
    for k in expired:
        _CONSOLE_TICKETS.pop(k, None)

    if ticket in _CONSOLE_TICKETS:
        entry = _CONSOLE_TICKETS.pop(ticket)
        if entry.get("vm_id") == vm_id and entry.get("expires_at", 0) > now:
            return entry
    allowed_console_scopes = (
        "*",
        "vms:*",
        "vms:console",
        "vms:write",
        "vms:manage",
        "system:config",
    )
    try:
        from backend.auth import AuthenticatedPrincipal, get_current_session
        from backend.users_db import validate_scoped_api_token, validate_user_session

        sess = get_current_session(ticket)
        if not sess:
            sess = validate_user_session(ticket)
        if not sess:
            api_tok = validate_scoped_api_token(ticket)
            if api_tok:
                sess = {
                    "user_id": api_tok.get("user_id"),
                    "username": api_tok.get("username"),
                    "role_id": api_tok.get("role_id"),
                    "scopes": api_tok.get("scopes", []),
                    "is_api_token": True,
                }
        if sess:
            principal = AuthenticatedPrincipal(sess)
            if principal.has_any_scope(*allowed_console_scopes):
                return sess
    except Exception:
        ignored("backend.api.vms._validate_console_ticket")
    try:
        from backend.api.auth import validate_and_consume_stream_ticket
        from backend.auth import AuthenticatedPrincipal

        auth_entry = validate_and_consume_stream_ticket(ticket)
        if auth_entry:
            principal = AuthenticatedPrincipal(auth_entry)
            if principal.has_any_scope(*allowed_console_scopes):
                return auth_entry
    except Exception:
        ignored("backend.api.vms._validate_console_ticket")
    return None


async def _console_held_back(websocket: WebSocket, who: dict[str, Any]) -> bool:
    """Closes a console websocket whose session must first change its password or set up two-step
    sign-in, as its HTTP routes would answer (OS9-9). True when it was closed."""
    from backend.auth import websocket_held_back

    held = await websocket_held_back(websocket, who)
    if held:
        await websocket.close(code=held[0], reason=held[1])
    return bool(held)


def _ws_credential(websocket: WebSocket) -> tuple[str | None, bool]:
    """What a console WebSocket signs in with, and whether it came from a cookie.

    A URL may carry only a single-use ticket: URLs end up in logs, history and Referer headers,
    so sessions and API tokens are accepted from cookies only (SEC-12)."""
    query = websocket.query_params.get("ticket") or websocket.query_params.get("token")
    if query:
        if query.startswith(("zct_", "zst_")) or query in _CONSOLE_TICKETS:
            return query, False
        return None, False
    cookie = (
        websocket.cookies.get("session_token")
        or session_cookie(websocket.cookies)
        or websocket.cookies.get("zat_token")
    )
    if page_key.websocket_refused(cookie or "", bool(cookie)):
        return None, True  # a sign-in cookie alone opens no console: the page asks for a ticket (ADR 0025)
    return cookie, bool(cookie)


def _viewer_name(who: dict[str, Any]) -> str:
    """The name the machine's page shows for whoever opened its screen or console."""
    from backend.services import vm_viewers

    return vm_viewers.shown_name(who.get("user_id"), who.get("username"))


SCREEN_GONE = "The machine is not running. Start it first."  # close reason: ASCII, under 123 bytes


async def _screen_gone(websocket: WebSocket, target: dict[str, Any] | None, vm_id: str) -> bool:
    """The screen and text console open only for a machine that is on and whose process lives;
    anything else (stopped, missing, or saved as running with its process gone, which reading the
    list has just turned into "stopped") closes with the not-running answer, which the page shows
    and does not retry. Opening a screen never starts a machine: that skipped the memory and device
    checks a start makes, for anyone who may only open screens (vmfixf, vmfixh)."""
    if (
        target
        and target.get("state") in vm_qemu.ALIVE_STATES
        and await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id)
    ):
        return False
    await websocket.close(code=1011, reason=SCREEN_GONE)
    return True


@router.websocket("/{vm_id}/console/ws")
async def websocket_vm_console(websocket: WebSocket, vm_id: VmId):
    """WebSocket proxy bridging browser to QEMU RFB VNC display socket."""
    from backend.services import console_shares

    ticket, is_cookie_auth = _ws_credential(websocket)
    share = console_shares.peek_ticket(ticket)  # a console share link's screen (ADR 0016)
    who = _console_credential(ticket, vm_id)
    if who is None:
        await websocket.close(code=1008, reason="Unauthorized or expired console ticket")
        return
    if await _console_held_back(websocket, who):
        return

    from backend.auth import validate_websocket_origin

    if not validate_websocket_origin(websocket, is_cookie_auth=is_cookie_auth):
        await websocket.close(code=1008, reason="Forbidden origin")
        return

    subprotocols = [s.strip() for s in websocket.headers.get("sec-websocket-protocol", "").split(",") if s.strip()]
    subprotocol = "binary" if "binary" in subprotocols else (subprotocols[0] if subprotocols else None)
    await websocket.accept(subprotocol=subprotocol)

    vms = vm_qemu._load_vms()
    target = next((v for v in vms if v["id"] == vm_id), None)
    vnc_port = vm_qemu._get_qemu_vnc_port(vms, vm_id)
    if await _screen_gone(websocket, target, vm_id):
        return

    vnc_host = "127.0.0.1"
    # its own socket (waited for when the machine was started just now); a machine started before
    # C3-1 still has its screen on loopback until it restarts
    sock = vm_qemu.vnc_socket(vm_id)
    use_sock = await asyncio.to_thread(os.path.exists, sock)

    from backend.services import vm_viewers
    from backend.services.console_proxy import stream_socket_to_websocket

    # the page says who has the screen open; a share link names no one
    who_name = "" if share is not None else await asyncio.to_thread(_viewer_name, who)
    with vm_viewers.watching(vm_id, who_name):
        await stream_socket_to_websocket(
            websocket, vnc_host, vnc_port, path=sock if use_sock else None, **console_shares.proxy_options(share)
        )


@router.websocket("/{vm_id}/serial/ws")
async def websocket_vm_serial(websocket: WebSocket, vm_id: VmId):
    """WebSocket proxy bridging browser to QEMU serial PTY / UNIX domain socket."""
    from backend.services import console_shares

    ticket, is_cookie_auth = _ws_credential(websocket)
    # a console share link never opens the serial console: it is often a root shell (ADR 0016)
    who = None if console_shares.peek_ticket(ticket) is not None else _console_credential(ticket, vm_id)
    if who is None:
        await websocket.close(code=1008, reason="Unauthorized or expired serial ticket")
        return
    if await _console_held_back(websocket, who):
        return

    from backend.auth import validate_websocket_origin

    if not validate_websocket_origin(websocket, is_cookie_auth=is_cookie_auth):
        await websocket.close(code=1008, reason="Forbidden origin")
        return

    await websocket.accept()

    vms = vm_qemu._load_vms()
    target = next((v for v in vms if v["id"] == vm_id), None)
    if await _screen_gone(websocket, target, vm_id):
        return

    from backend.services import vm_unit

    sock_candidates = [
        os.path.join(vm_unit.vm_socket_dir(vm_id), f"{vm_id}-serial.sock"),
        f"/tmp/{vm_id}-serial.sock",
        f"/var/run/qemu/{vm_id}-serial.sock",
        f"/tmp/{legacy_names.OLD_VM_SOCK_DIR}/{vm_id}/serial.sock",  # a VM started before the rebrand
    ]
    sock_path = next((p for p in sock_candidates if os.path.exists(p)), None)
    if not sock_path:
        sock_path = sock_candidates[0]

    from backend.services import vm_viewers
    from backend.services.console_proxy import stream_unix_socket_to_websocket

    with vm_viewers.watching(vm_id, await asyncio.to_thread(_viewer_name, who)):
        await stream_unix_socket_to_websocket(websocket, sock_path)


_START_KEEPS = (
    "disk_path",
    "kvm_accelerated",
    "acceleration",
    "network_mode",
    "network_note",
    "network_fell_back",
    "shares_fell_back",  # a virtiofs machine's folders went over 9p this run (vm_virtiofs)
    "more_nics_fell_back",  # extra adapters that went to user networking this run (a refused VLAN)
    "secondary_disks",
)


async def _shut_down(vm_id: str, target_vm: dict[str, Any]) -> dict[str, Any]:
    """Asks the system inside to power off through its guest tools when they answer, else presses
    the machine's power button; never ends its process. Returns the fields to save: "stopped" when
    it is off within a moment, else "shutting_down" with the time of asking."""
    from backend.services import vm_guest_tools

    if not await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id):
        return {"state": "stopped", "uptime_seconds": 0, "ip_address": ""}
    if target_vm.get("state") == "paused":
        await asyncio.to_thread(vm_qemu._qmp_command, vm_id, "cont")  # a frozen machine hears nothing
    inside = await asyncio.to_thread(vm_guest_tools.ask_shutdown, vm_id)
    if not inside and not await asyncio.to_thread(vm_qemu.ask_to_shut_down, vm_id):
        raise HTTPException(
            status_code=409,
            detail=(
                f"'{target_vm['name']}' did not take the request to shut down and keeps running. "
                '"Turn off now" ends it like pulling the plug.'
            ),
        )
    for _ in range(10):
        if not await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id):
            await asyncio.to_thread(vm_qemu._forget_process, vm_id)
            return {"state": "stopped", "uptime_seconds": 0, "ip_address": ""}
        await asyncio.sleep(0.1)
    return {"state": "shutting_down", "shutdown_asked_at": time.time()}


def _start_checks(vm_id: str, target_vm: dict[str, Any]) -> None:
    """Refuses a start that cannot go well: disks still being copied, a USB or PCI device another
    running machine holds, not enough memory or disk space. Each says why. The automatic starts use
    the same checks (vm_start_checks)."""
    from backend.services import vm_start_checks, vm_view

    problem = vm_start_checks.start_problem(target_vm, vm_qemu._load_vms(), vm_qemu._is_qemu_process_alive)
    if not problem:
        return
    if not problem["text_key"]:
        raise ShownServerError(problem["text"], status_code=409, error=problem["slug"])
    raise vm_view.refusal(409, problem["text"], problem["slug"], problem["text_key"], problem["params"])


def start_warnings(target_vm: dict[str, Any]) -> list[dict[str, Any]]:
    """What a start goes ahead with but should say: Windows 11 without the TPM it asks for, and
    more network adapters that went on the private network (their bridge or VLAN was not there)."""
    from backend.services import vm_view

    out: list[dict[str, Any]] = []
    name = str(target_vm.get("name") or "")
    if vm_view.tpm_state(target_vm) == "missing":
        out.append(
            {
                "text_key": "srv.vmx_tpm_missing",
                "params": {"name": name},
                "text": "This machine starts without a TPM: swtpm is not installed. Windows 11 Setup will refuse to install.",
            }
        )
    fell = [i for i in target_vm.get("more_nics_fell_back") or [] if isinstance(i, int) and not isinstance(i, bool)]
    if fell:
        adapters = ", ".join(str(i + 1) for i in sorted(fell))  # as the adapters' list numbers them
        out.append(
            {
                "text_key": "vmx.start_nics_fell_back",  # gitleaks:allow (a text key)
                "params": {"name": name, "adapters": adapters},
                "text": f"{name}: these network adapters are on the private network until their bridge or VLAN is there: {adapters}.",
            }
        )
    return out


def _refuse_if_still_stopping(err_msg: str | None) -> None:
    """A start right after Force off, while the last run's unit is still going down: a 409 in plain
    words (try again), not a failed start; nothing is recorded as the machine's error. So is one
    the engine refused because a move or restore of the machine began after the start checks."""
    from backend.services import vm_start_checks, vm_unit, vm_view

    if err_msg == vm_unit.STILL_STOPPING:
        raise vm_view.refusal(409, err_msg, "vm_still_stopping", "srv.vmx_still_stopping")
    if vm_start_checks.is_held_text(err_msg):
        raise ShownServerError(str(err_msg), status_code=409, error="vm_start_refused")


# Automatic starts and the API share this gate with Companion's exit handler.
# Never wait for a launch in the signal handler itself or on the event loop.
VM_START_LOCK = vm_store.VM_START_LOCK


def _launch_vm(target_vm: dict[str, Any], vnc_port: int) -> tuple[bool, str | None]:
    with VM_START_LOCK:
        if Z_STATE.shutting_down:
            raise ShownServerError("Kiboto is shutting down.", status_code=409, error="vm_start_refused")
        return vm_qemu._start_qemu(target_vm, vnc_port)


async def _start(vm_id: str, target_vm: dict[str, Any], vnc_port: int) -> dict[str, Any]:
    """Starts the machine and returns the fields to save."""
    await asyncio.to_thread(_start_checks, vm_id, target_vm)
    vm_guest._forget_vm_ip(vm_id)
    ok, err_msg = await asyncio.to_thread(_launch_vm, target_vm, vnc_port)
    if not ok:
        _refuse_if_still_stopping(err_msg)
        await asyncio.to_thread(vm_qemu.save_fields, vm_id, {"state": "stopped", "last_error": err_msg})
        raise ShownServerError(
            f"Failed to start virtual machine '{target_vm['name']}': {err_msg}", error="vm_start_failed"
        )
    fields = {k: target_vm[k] for k in _START_KEEPS if k in target_vm}
    # no address is carried over from an earlier run: the list asks the guest agent and ARP (vm_view)
    fields.update(state="running", last_error=None, uptime_seconds=1, ip_address="", loadvm_next_start=None)
    return fields


async def _reset(vm_id: str, target_vm: dict[str, Any], vnc_port: int, current_state: str) -> dict[str, Any]:
    """Force restart, the reset button: only a machine that runs (or is paused) has one. A stopped
    machine was started by it, past the memory and device checks a start makes. When the button
    does not answer, a running machine is turned off and started again through the usual start."""
    from backend.services import vm_view

    alive = await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id)
    if current_state not in ("running", "paused") or not alive:
        raise vm_view.refusal(
            409, "Only a running machine can be restarted. Start it instead.", "vm_not_running",
            "srv.vmx_restart_not_running", {"name": str(target_vm.get("name") or "")},
        )  # fmt: skip
    qmp_res = await asyncio.to_thread(vm_qemu._qmp_command, vm_id, "system_reset")
    if "return" in qmp_res:
        if current_state == "paused":
            await asyncio.to_thread(vm_qemu._qmp_command, vm_id, "cont")  # reset, it stayed frozen
        return {"state": "running", "uptime_seconds": 1}
    logger.warning("[VM-%s] The reset button did not answer: %s", vm_id, qmp_res.get("error"))
    if current_state != "running":
        raise ShownServerError(
            f"{target_vm['name']} could not be restarted: it did not answer. Try again in a moment.",
            error="vm_restart_failed",
        )
    if await vm_qemu.async_stop_qemu(vm_id, force=False) is False:
        raise ShownServerError(
            f"{target_vm['name']} could not be restarted: it is still running. Try again in a moment.",
            error="vm_restart_failed",
        )
    await asyncio.sleep(0.5)
    try:
        return await _start(vm_id, target_vm, vnc_port)
    except StarletteHTTPException:
        # off now: the list must not keep saying "running" after a start that was refused
        await asyncio.to_thread(vm_qemu.save_fields, vm_id, {"state": "stopped", "uptime_seconds": 0})
        raise


@router.post("/{vm_id}/action", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def execute_vm_action(
    vm_id: VmId,
    req: VmActionRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Executes lifecycle action on target VM: start, stop, restart, reboot, acpi_shutdown, pause, resume, force_off.

    "stop" and "acpi_shutdown" press the power button and never end the machine: the answer is
    "stopped" or "shutting_down". Only "force_off" ends it. "restart", "reboot" and "force_restart"
    press the reset button of a running or paused machine; 409 for any other."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    action = req.action
    current_state = target_vm.get("state", "stopped")
    vnc_port = vm_qemu._get_qemu_vnc_port(vms, vm_id)
    from backend.services import night_machines, vm_restart

    vm_restart.end(vm_id)  # any other power action ends a clean restart's wait (its task checks)
    await asyncio.to_thread(night_machines.in_a_persons_hands, vm=vm_id)
    fields: dict[str, Any] = {}
    if action == "start" and current_state == "paused":
        action = "resume"  # "Start" on a frozen machine marked it running while it stayed frozen

    if action == "start":
        fields = await _start(vm_id, target_vm, vnc_port)

    elif action in ("stop", "acpi_shutdown"):
        fields = await _shut_down(vm_id, target_vm)

    elif action in ("restart", "reboot", "force_restart"):
        fields = await _reset(vm_id, target_vm, vnc_port, current_state)

    elif action == "pause":
        if current_state == "running":
            await asyncio.to_thread(vm_qemu._qmp_command, vm_id, "stop")
            fields = {"state": "paused", "paused_at": int(time.time())}  # "Paused at 14:20" on its card

    elif action == "resume":
        if current_state == "paused":
            await asyncio.to_thread(vm_qemu._qmp_command, vm_id, "cont")
            fields = {"state": "running"}

    elif action == "force_off":
        if await vm_qemu.async_stop_qemu(vm_id, force=True) is False:
            # still running: "stopped" saved over it made the next start fail
            raise ShownServerError(
                f"{target_vm['name']} could not be turned off: it is still running. Try again in a moment.",
                error="vm_force_off_failed",
            )
        fields = {"state": "stopped", "uptime_seconds": 0, "ip_address": "", "last_on_at": int(time.time())}

    # into the list as it is now, not over it: this copy is seconds old after a start or a shutdown
    drop = ("ssh_port",) if fields.get("state") == "shutting_down" else ("ssh_port", "shutdown_asked_at")
    if fields.get("state") in ("running", "stopped"):
        drop = (*drop, "paused_at")
    saved = await asyncio.to_thread(vm_qemu.save_fields, vm_id, fields, drop) or target_vm
    add_event(
        "warning" if action == "force_off" else "info",
        "VM State Changed",
        f"VM '{target_vm['name']}' action '{action}' executed.",
        event_text("vm_state", name=target_vm["name"], action=action),
    )
    # "tcg" = started without hardware virtualization: the page says it runs slowly (VMs decision 4 a)
    from backend.services import vm_net

    out = {"status": "ok", "state": saved.get("state", "stopped"), "acceleration": saved.get("acceleration")}
    if action == "start":
        out["warnings"] = start_warnings(saved)
        out["network"] = vm_net.view(saved, True)  # a chosen bridge that was not there is said at once
    return out


@router.post("/{vm_id}/start", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def start_vm(
    vm_id: VmId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Starts the target virtual machine."""
    return await execute_vm_action(vm_id, VmActionRequest(action="start"), principal)


@router.post("/{vm_id}/stop", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def stop_vm(
    vm_id: VmId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Stops the target virtual machine."""
    return await execute_vm_action(vm_id, VmActionRequest(action="stop"), principal)


@router.post("/{vm_id}/restart", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def restart_vm(
    vm_id: VmId,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Restarts the target virtual machine."""
    return await execute_vm_action(vm_id, VmActionRequest(action="restart"), principal)


@router.post(
    "/{vm_id}/clean-restart",
    dependencies=[Depends(require_scope("vms:manage", "system:config"))],
    response_model=VmCleanRestartReply,
)
async def clean_restart_vm(vm_id: VmId, apply: bool = False):
    """Restarts the machine cleanly, as a person restarts a computer: through the guest tools when
    they run inside, else with its power button and a start once it is off (vm_restart). Answers at
    once; the list says "restarting" and, after wait_seconds, offers Force restart (action
    "force_restart", the reset button). 409 when the machine is not running. apply=true ("Shut down
    and apply" for settings that wait for a restart) always takes the power button, so the machine's
    process ends and starts again with its new settings: a reboot inside keeps the old ones."""
    from backend.services import vm_restart, vm_view

    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    alive = await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id)
    if target_vm.get("state") != "running" or not alive:
        raise vm_view.refusal(
            409, "Only a running machine can be restarted. Start it instead.", "vm_not_running",
            "srv.vmx_restart_not_running", {"name": str(target_vm.get("name") or "")},
        )  # fmt: skip
    agent = False if apply else await asyncio.to_thread(vm_restart.agent_answers, vm_id)

    async def start_again() -> None:
        fresh = vm_qemu._load_vms()
        again = next((v for v in fresh if v["id"] == vm_id), None)
        if again is None:
            return
        fields = await _start(vm_id, again, vm_qemu._get_qemu_vnc_port(fresh, vm_id))
        await asyncio.to_thread(vm_qemu.save_fields, vm_id, fields, ("ssh_port", "shutdown_asked_at"))

    wait = vm_restart.begin(vm_id, agent, start_again)
    add_event(
        "info",
        "VM State Changed",
        f"VM '{target_vm['name']}' action 'clean_restart' executed.",
        event_text("vm_state", name=target_vm["name"], action="clean_restart"),
    )
    return VmCleanRestartReply(
        state="running", how=str(wait.get("how") or "power_button"), wait_seconds=vm_store.RESTART_GRACE
    )


@router.get("/{vm_id}/error", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vm_error(vm_id: VmId):
    """Returns the last recorded QEMU error or startup failure log for a virtual machine."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    err_log = os.path.join(vm_dir, "qemu_last_error.log")
    err_text = None
    if os.path.exists(err_log):
        with contextlib.suppress(OSError):
            with open(err_log, encoding="utf-8", errors="replace") as f:
                err_text = f.read().strip()

    return {
        "vm_id": vm_id,
        "name": target_vm["name"],
        "has_error": bool(err_text or target_vm.get("last_error")),
        "last_error": err_text or target_vm.get("last_error"),
    }


@router.get("/{vm_id}/status", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vm_qmp_status(vm_id: VmId):
    """Queries live QMP monitor socket for hypervisor execution state and vCPU threads."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    is_alive = vm_qemu._is_qemu_process_alive(vm_id)
    if not is_alive:
        return {
            "vm_id": vm_id,
            "name": target_vm["name"],
            "state": "stopped",
            "qmp_connected": False,
            "running": False,
        }

    qmp_status = vm_qemu._qmp_command(vm_id, "query-status")
    qmp_cpus = vm_qemu._qmp_command(vm_id, "query-cpus-fast")

    return {
        "vm_id": vm_id,
        "name": target_vm["name"],
        "state": target_vm.get("state", "running"),
        "qmp_connected": "return" in qmp_status,
        "hypervisor_status": qmp_status.get("return", {}),
        "vcpus": qmp_cpus.get("return", []),
    }


# vm_id -> (when, raw_bytes, raw_media_type, raw_etag_seed, variants_cache)
_SCREENS_LOCK = threading.Lock()
_SCREENS: dict[str, tuple[float, bytes, str, str, dict[tuple[str, int], tuple[bytes, str]]]] = {}
SCREEN_TTL = 5.0
SCREEN_WEBP_QUALITY = 75
_SCREEN_W_BUCKETS = (320, 480, 640, 960, 1280, 1920, 3840)
_SCREEN_VARIANTS_MAX = 4


def _bucket_screen_w(w: int) -> int:
    if w <= 0:
        return 0
    for bucket in _SCREEN_W_BUCKETS:
        if w <= bucket:
            return bucket
    return _SCREEN_W_BUCKETS[-1]


def _encode_vm_screenshot(raw: bytes, raw_type: str, want_webp: bool, max_w: int) -> tuple[bytes, str]:
    """Optionally resizes and encodes a VM screendump to WebP (q=75) for compact polling previews.
    Falls back cleanly to raw bytes if Pillow cannot decode (e.g. non-standard or mock payloads)."""
    if not want_webp and max_w <= 0:
        return raw, raw_type
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as img:
            work = img.convert("RGB")
            if max_w > 0 and work.width > max_w:
                new_h = max(1, round(work.height * (max_w / work.width)))
                work = work.resize((max_w, new_h), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            if want_webp:
                work.save(out, format="WEBP", quality=SCREEN_WEBP_QUALITY, method=4)
                encoded = out.getvalue()
                if encoded:
                    return encoded, "image/webp"
            elif max_w > 0 and work.width < img.width:
                work.save(out, format="PNG", optimize=True)
                encoded = out.getvalue()
                if encoded:
                    return encoded, "image/png"
    except (OSError, ValueError, ImportError):
        return raw, raw_type
    return raw, raw_type


def _screen_dir(vm_id: str) -> str:
    """Where QEMU writes the screen picture: the machine's own runtime folder beside its sockets
    (memory, under /run), not its folder on a pool that took a write every few seconds while the
    picture was shown (A11-PERF-3). "" when there is none of its own (never the shared /tmp)."""
    try:
        folder = vm_unit.vm_socket_dir(vm_id)
    except ValueError:
        return ""
    return folder if os.path.basename(folder.rstrip("/")) == vm_id else ""


def _screendump(vm_id: str, vm_dir: str) -> tuple[bytes, str] | None:
    """A PNG of the screen from QEMU (QEMU 7.1 writes PNG itself; older ones a PPM, converted)."""
    png_path = os.path.join(vm_dir, "screen.png")
    res = vm_qemu._qmp_command(vm_id, "screendump", {"filename": png_path, "format": "png"})
    if "error" not in res and os.path.exists(png_path):
        with open(png_path, "rb") as f:
            data = f.read()
        with contextlib.suppress(OSError):
            os.remove(png_path)
        return data, "image/png"
    ppm_path = os.path.join(vm_dir, "screen.ppm")
    res = vm_qemu._qmp_command(vm_id, "screendump", {"filename": ppm_path})
    if "error" in res or not os.path.exists(ppm_path):
        return None
    try:
        import io

        from PIL import Image

        with Image.open(ppm_path) as img:
            out_buf = io.BytesIO()
            img.save(out_buf, format="PNG")
        return out_buf.getvalue(), "image/png"
    except (OSError, ValueError, ImportError):
        with open(ppm_path, "rb") as f:
            return f.read(), "image/x-portable-pixmap"
    finally:
        with contextlib.suppress(OSError):
            os.remove(ppm_path)


@router.get("/{vm_id}/screenshot", dependencies=[Depends(require_scope("vms:read", "system:config"))])
def get_vm_screenshot(
    vm_id: VmId,
    request: Request,
    w: int = Query(default=640, ge=0, le=3840),
    fmt: Literal["auto", "webp", "png"] = "auto",
):
    """A picture of the machine's screen, for its card (asked every few seconds while shown). 204
    when there is none to show: the machine is off, has no screen, or the picture failed. Pictures
    are kept SCREEN_TTL seconds, so several open pages ask QEMU once. Encodes as resized WebP
    when requested via `fmt=webp` or `Accept: image/webp`, and supports ETag / `304 Not Modified`."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    if (target_vm.get("video_adapter") or "") == "none" or not vm_qemu._is_qemu_process_alive(vm_id):
        with _SCREENS_LOCK:
            _SCREENS.pop(vm_id, None)
        return Response(status_code=204)
    now = time.monotonic()
    with _SCREENS_LOCK:
        hit = _SCREENS.get(vm_id)
        fresh = hit is not None and (now - hit[0]) < SCREEN_TTL
    if fresh and hit is not None:
        raw_bytes, raw_type, raw_seed, variants = hit[1], hit[2], hit[3], hit[4]
    else:
        run_dir = _screen_dir(vm_id)
        got = _screendump(vm_id, run_dir) if run_dir else None
        if not got:  # QEMU could not write there (or there is no such folder): the machine's own folder
            vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
            os.makedirs(vm_dir, exist_ok=True)
            got = _screendump(vm_id, vm_dir)
        if not got:
            return Response(status_code=204)
        raw_bytes, raw_type = got
        raw_seed = hashlib.blake2b(raw_bytes, digest_size=12).hexdigest()
        variants = {}
        with _SCREENS_LOCK:
            _SCREENS[vm_id] = (time.monotonic(), raw_bytes, raw_type, raw_seed, variants)

    accept = (request.headers.get("accept") or "").lower()
    want_webp = fmt == "webp" or (fmt == "auto" and "image/webp" in accept)
    bucket_w = _bucket_screen_w(w)
    variant_key = ("webp" if want_webp else "png", bucket_w)
    etag = f'"{raw_seed}:{variant_key[0]}:{bucket_w}"'
    headers = {"Cache-Control": "private, no-cache", "ETag": etag, "Vary": "Accept"}
    if etag in (request.headers.get("if-none-match") or ""):
        return Response(status_code=304, headers=headers)
    with _SCREENS_LOCK:
        encoded = variants.get(variant_key)
    if encoded is None:
        encoded = _encode_vm_screenshot(raw_bytes, raw_type, want_webp, bucket_w)
        with _SCREENS_LOCK:
            if len(variants) >= _SCREEN_VARIANTS_MAX and variant_key not in variants:
                variants.pop(next(iter(variants)))
            variants[variant_key] = encoded
    return Response(content=encoded[0], media_type=encoded[1], headers=headers)


def _create_disk(disk_path: str, disk_fmt: str, new_gb: int) -> None:
    """A disk file that was not made yet, made at its new size."""
    try:
        qemu_img = shutil.which("qemu-img") or "/usr/bin/qemu-img"
        if os.path.exists(qemu_img) or shutil.which(qemu_img):
            subprocess.run(
                [qemu_img, "create", "-f", disk_fmt, disk_path, f"{new_gb}G"],
                check=True,
                capture_output=True,
                timeout=300,
            )
        else:
            with open(disk_path, "wb") as f:
                f.truncate(new_gb * 1024 * 1024 * 1024)
    except Exception as e:
        raise _vm_failure("The disk image was not created", e) from e


def _grow_disk_file(vm_id: str, disk_path: str, disk_fmt: str, new_gb: int, device: str) -> None:
    """Grows the disk's file to new_gb. A running machine's QEMU holds the image's write lock, so
    qemu-img can't open it: QMP block_resize grows it through QEMU itself, and its answer is checked
    (OS10-APPSVM-4). Raises before anything is saved when it fails."""
    running = vm_qemu._is_qemu_process_alive(vm_id)
    if not os.path.exists(disk_path):
        _create_disk(disk_path, disk_fmt, new_gb)
    elif not running:
        qemu_img = shutil.which("qemu-img") or "/usr/bin/qemu-img"
        if not (os.path.exists(qemu_img) or shutil.which(qemu_img)):
            raise _vm_failure("The disk was not resized", "qemu-img was not found")
        try:
            subprocess.run(
                [qemu_img, "resize", "-f", disk_fmt, disk_path, f"{new_gb}G"],
                check=True,
                capture_output=True,
                timeout=300,
                text=True,
            )
        except subprocess.CalledProcessError as e:
            raise _vm_failure("The disk was not resized", e) from e
    if running:
        res = vm_qemu._qmp_command(vm_id, "block_resize", {"device": device, "size": new_gb * 1024**3}) or {}
        if "error" in res:
            err = res["error"]
            raise _vm_failure("The disk was not resized", str(err.get("desc") if isinstance(err, dict) else err))


@router.post("/{vm_id}/disk/resize", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
@router.post("/{vm_id}/resize-disk", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
def resize_vm_disk(
    vm_id: VmId,
    req: VmDiskResizeRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Grows a machine's disk (qcow2/raw): with qemu-img while it is off, through QEMU (QMP
    block_resize) while it runs. The new size is saved only once the disk has grown."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    no_move_under_way()
    _not_while_copied(target_vm)
    _not_a_template(target_vm)

    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    os.makedirs(vm_dir, exist_ok=True)
    disk_index = req.disk_index or 0

    if disk_index == 0:
        disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
        target_vm["disk_path"] = disk_path
        current_size_gb = int(target_vm.get("disk_size_gb", 32) or 32)
        said_fmt = target_vm.get("disk_format")
    else:
        sdisks = target_vm.get("secondary_disks", [])
        if disk_index - 1 >= len(sdisks):
            raise HTTPException(status_code=404, detail=f"Secondary disk index {disk_index} not found.")
        sdisk = sdisks[disk_index - 1]
        # the file the machine's start makes for it (an unnamed disk is extra_disk_N, never disk.qcow2)
        disk_path = sdisk.get("path") or vm_qemu.extra_disk_path(vm_dir, sdisk, disk_index - 1)
        current_size_gb = int(sdisk.get("size_gb", 20) or 20)
        said_fmt = sdisk.get("format")
    # the record's format, as the machine's start reads it, not only the file's extension
    disk_fmt = str(said_fmt or "")
    if disk_fmt not in vm_store._DISK_FORMATS:
        disk_fmt = "raw" if disk_path.endswith((".raw", ".img")) else "qcow2"

    if disk_index == 0 and not os.path.exists(disk_path) and vm_qemu.has_run(target_vm, vm_dir):
        raise HTTPException(status_code=409, detail=vm_qemu.missing_disk_said(disk_path))  # never a new empty one

    if req.new_size_gb <= current_size_gb:
        raise HTTPException(
            status_code=400,
            detail=f"Target disk size ({req.new_size_gb} GB) must be larger than current size ({current_size_gb} GB). Disk shrinking is not supported.",
        )

    _grow_disk_file(
        vm_id, disk_path, disk_fmt, req.new_size_gb, "drive0" if disk_index == 0 else f"sdisk{disk_index - 1}"
    )

    if disk_index == 0:
        vm_qemu.save_fields(vm_id, {"disk_size_gb": req.new_size_gb})
    else:
        target_vm["secondary_disks"][disk_index - 1]["size_gb"] = req.new_size_gb
        vm_qemu.save_fields(vm_id, {"secondary_disks": target_vm["secondary_disks"]})
    add_event(
        "info",
        "VM Disk Resized",
        f"Disk {disk_index} expanded from {current_size_gb} GB to {req.new_size_gb} GB for VM '{target_vm['name']}'.",
        event_text("vm_resized", name=target_vm["name"], disk=disk_index, old=current_size_gb, new=req.new_size_gb),
    )
    return {
        "status": "ok",
        "vm_id": vm_id,
        "disk_index": disk_index,
        "disk_path": disk_path,
        "previous_size_gb": current_size_gb,
        "new_size_gb": req.new_size_gb,
    }


@router.delete(
    "/{vm_id}",
    dependencies=[Depends(require_scope("vms:manage", "system:config")), Depends(require_confirmation("vm.delete"))],
)
@vm_qemu.locked
def delete_vm(
    vm_id: VmId,
    purge_disks: bool = True,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Deletes a virtual machine definition and cleans up its virtual disk directory."""
    vms = vm_qemu._load_vms()
    target = next((v for v in vms if v["id"] == vm_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    if target.get("state") in vm_qemu.ALIVE_STATES:  # a paused machine could be deleted
        raise HTTPException(status_code=400, detail="Cannot delete a running virtual machine. Stop it first.")
    held = delete_hold(target, vms)
    if held:  # the web user's rmtree would race root's copy, or a restore would bring back half (OS10-APPSVM-9)
        raise HTTPException(status_code=409, detail=held)

    # Sync endpoint (runs in FastAPI's threadpool); a forced stop needs no ACPI wait.
    vm_qemu._sync_cleanup_qemu_process(vm_id, force=True)
    vm_unit.drop_socket_dir(vm_id)  # its emptied socket folder in /run/kiboto-vms
    vm_unit.forget(vm_id)  # a failed unit of a machine that will never start again stayed failed
    vms = [v for v in vms if v["id"] != vm_id]
    vm_qemu._save_vms(vms)
    from backend.services import vm_snapshots, vm_stats

    vm_snapshots.delete_schedule(vm_id)  # it was left behind, and ran on for a machine that is gone
    vm_stats.drop_usage(vm_id)  # its 1 h / 24 h / 7 days readings
    _forget_desktops(vm_id, str(getattr(principal, "username", "") or ""))
    if purge_disks and target.get("disk_base"):
        from backend.services import vm_clone

        vm_clone.prune_bases(vms)  # a linked clone's base goes with the last machine on it
    if purge_disks:
        from backend.services import vm_move

        vm_move.drop_after_delete(target, vms)  # its disks at a place it moved to or was made at
        vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
        if os.path.exists(vm_dir):
            shutil.rmtree(vm_dir, ignore_errors=True)
        from backend.services import vm_places

        vm_places.drop_after_delete(vm_id)

    add_event(
        "info", "VM Removed", f"VM '{target['name']}' was deleted.", event_text("vm_removed", name=target["name"])
    )
    return {"status": "ok"}


def delete_hold(vm: dict[str, Any], vms: list[dict[str, Any]]) -> str:
    """Why the machine can't be deleted now, or "": it is being moved into a dataset of its own or
    restored, backed up, or its disks are being filled by a clone or import, or a copy of it is
    being made from them, or linked copies are clones of its dataset, or it is a template that
    linked machines made from it use."""
    from backend.services import vm_backup, vm_clone, vm_places, vm_templates

    vm_id = str(vm.get("id") or "")
    if vm_id in vm_store.MOVING:
        return "The machine is being moved or restored; delete it when that is done."
    if vm_id in vm_backup._RUNNING:
        return "A backup of this machine is running; delete it when that is done."
    if vm_clone.still_copying(vm):
        return "Its disks are still being copied; delete it when the job is done."
    if any(v.get("cloned_from") == vm_id and vm_clone.still_copying(v) for v in vms):
        return "A copy of this machine is being made from its disks; delete it when that is done."
    linked = vm_templates.linked_machines(vm_id, vms) if vm.get("template") else []
    if linked:  # they share its disk (or are clones of its dataset)
        return f"Linked machines made from this template use its disk: {', '.join(linked)}. Delete those first."
    copies = vm_places.linked_copies(vm_id, vms)
    if copies:  # ZFS clones of its snapshot: they need its dataset
        return f"Linked copies use this machine's snapshot: {', '.join(copies)}. Delete those copies first."
    return ""


def _forget_desktops(vm_id: str, actor: str) -> None:
    """A deleted machine's console share links stop, and its remembered guest password goes."""
    from backend.services import console_shares, vm_desktop

    try:
        console_shares.revoke_vm(vm_id, actor)
    except sqlite3.Error:
        logger.warning("[VM-%s] could not stop its console share links", vm_id, exc_info=True)
    vm_desktop.forget_machine(vm_id)


# ---- VM Snapshots Lifecycle & Host IOMMU Groups ----


def _must_be_off(target_vm: dict[str, Any], vm_id: str, what: str = "") -> None:
    """qemu-img works on the disk only while the machine is off: on a paused one the disk was
    changed under the engine that still held it open (SET-07). A running machine makes and removes
    snapshots through its own engine instead (vm_snapshots: live, errors checked); going back to
    one always needs the machine off."""
    if target_vm.get("state") in vm_qemu.ALIVE_STATES or vm_qemu._is_qemu_process_alive(vm_id):
        raise HTTPException(
            status_code=409,
            detail=f"Shut '{target_vm['name']}' down first{what or '.'}",
        )
    _not_while_copied(target_vm)


def _not_while_copied(target_vm: dict[str, Any]) -> None:
    """A stopped machine whose disks a move, "Free N GB", a clone or a restore is copying now: no
    snapshot, revert or resize writes them meanwhile, or the copy would be switched to without the
    change (A11-REL-5)."""
    from backend.services import vm_clone, vm_places

    if vm_clone.still_copying(target_vm) or vm_places.busy(str(target_vm.get("id") or "")):
        raise HTTPException(status_code=409, detail=vm_qemu.COPYING_SAID)


def _not_a_template(target_vm: dict[str, Any]) -> None:
    """A template's disks don't change (vm_templates): no snapshot, going back to one or growing."""
    if target_vm.get("template"):
        from backend.services import vm_view

        raise vm_view.refusal(409, vm_store.TEMPLATE_FIXED_SAID, "vm_is_template", "srv.vmtpl_fixed", {})


async def _qemu_img_snapshot(
    flag: str, name: str, disk_path: str, what: str, *, ovmf_vars_path: str = "", extra: list[str] | None = None
) -> None:
    """A snapshot step on the disk and the machine's UEFI variables together (vm_snapshots.snapshot_images):
    a snapshot is made of both or of neither."""
    from backend.services import vm_snapshots

    # the same qemu-img call as before, now one per file (still counted once in adr6_spawn_baseline)
    qemu_img_run = functools.partial(subprocess.run, check=False, capture_output=True, text=True, timeout=120.0)

    def run(cmd: list[str]) -> tuple[int, str, str]:
        try:
            done = qemu_img_run(cmd)
        except subprocess.TimeoutExpired:
            return 124, "", "it took too long."
        except subprocess.CalledProcessError as e:
            return e.returncode or 1, str(e.stdout or ""), str(e.stderr or e)
        return done.returncode, done.stdout or "", done.stderr or ""

    try:
        await asyncio.to_thread(vm_snapshots.snapshot_images, flag, name, disk_path, ovmf_vars_path, run, extra or [])
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=f"The snapshot was not {what}: {e}") from e


def _get_vm_snapshots_metadata(vm_id: str) -> dict[str, Any]:
    meta_path = os.path.join(pool_places.vms_root(DATA_DIR), vm_id, "snapshots.json")
    if os.path.exists(meta_path):
        try:
            with open(meta_path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            ignored("backend.api.vms._get_vm_snapshots_metadata")
    return {}


def _save_vm_snapshots_metadata(vm_id: str, data: dict[str, Any]):
    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    os.makedirs(vm_dir, exist_ok=True)
    meta_path = os.path.join(vm_dir, "snapshots.json")
    try:
        atomic_write_json(meta_path, data)
    except Exception as e:
        logger.warning(f"[VM-{vm_id}] Failed saving snapshots metadata: {e}")


_QEMU_IMG_SNAPSHOT_LINE = re.compile(
    r"^\s*\S+\s+\S+\s+(?P<size>[\d.]+\s*[KMGTPE]?i?B)\s+(?P<date>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})"
)


def _list_qcow2_snapshots(disk_path: str) -> list[dict[str, Any]]:
    if not os.path.exists(disk_path):
        return []
    qemu_img = shutil.which("qemu-img") or "/usr/bin/qemu-img"
    if not os.path.exists(qemu_img):
        return []
    try:
        res = subprocess.run(
            [qemu_img, "snapshot", "-l", "-U", disk_path],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        lines = res.stdout.strip().splitlines()
        snapshots = []
        parsing = False
        for line in lines:
            if "ID" in line and "TAG" in line:
                parsing = True
                continue
            if parsing and line.strip():
                parts = line.split()
                if len(parts) >= 2:
                    snap_id = parts[0]
                    snap_tag = parts[1]
                    # the size is two words ("0 B", "512 MiB"), then the date and time
                    m = _QEMU_IMG_SNAPSHOT_LINE.match(line)
                    vm_size = m.group("size") if m else "0 B"
                    date_str = m.group("date") if m else ""
                    snapshots.append(
                        {
                            "id": snap_id,
                            "tag": snap_tag,
                            "name": snap_tag,
                            "vm_size": vm_size,
                            "date": date_str,
                        }
                    )
        return snapshots
    except Exception as e:
        logger.warning("Failed listing qcow2 snapshots: %s", e)
        return []


@router.get("/{vm_id}/snapshots", dependencies=[Depends(require_scope("vms:read", "system:config"))])
async def get_vm_snapshots(vm_id: VmId):
    """Lists snapshots for target virtual machine with QCOW2 internal and saved metadata."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
    raw_snaps = await asyncio.to_thread(_list_qcow2_snapshots, disk_path)
    meta = await asyncio.to_thread(_get_vm_snapshots_metadata, vm_id)

    enriched = []
    for s in raw_snaps:
        name = s["name"]
        m = meta.get(name, {})
        enriched.append(
            {
                **s,
                "description": m.get("description", ""),
                "created_at": m.get("created_at", s.get("date", "")),
                "state_at_snapshot": m.get("state", "stopped"),
                "parent": m.get("parent", ""),
                "is_current": bool(m.get("is_current", False)),
            }
        )

    for name, m in meta.items():
        if not any(s["name"] == name for s in enriched):
            enriched.append(
                {
                    "id": m.get("id", name),
                    "tag": name,
                    "name": name,
                    "vm_size": m.get("vm_size", "0 B"),
                    "date": m.get("created_at", ""),
                    "description": m.get("description", ""),
                    "created_at": m.get("created_at", ""),
                    "state_at_snapshot": m.get("state", "stopped"),
                    "parent": m.get("parent", ""),
                    "is_current": bool(m.get("is_current", False)),
                }
            )

    return enriched


@router.post(
    "/{vm_id}/snapshots",
    dependencies=[Depends(require_scope("vms:manage", "system:config")), Depends(no_move_under_way)],
)
async def create_vm_snapshot(vm_id: VmId, req: VmSnapshotCreateRequest):
    """Creates a live snapshot (savevm via QMP if running, qemu-img if stopped)."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    _not_a_template(target_vm)

    name = _snapshot_name(req.name)
    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
    is_running = bool(vm_qemu._is_qemu_process_alive(vm_id))
    snap_mode = "offline"
    quiesced = False
    if is_running and req.live:
        from backend.services import vm_snapshots

        try:
            snap_res = await asyncio.to_thread(
                vm_snapshots.live_create_snapshot,
                vm_id,
                name,
                disk_path=disk_path,
                is_running=True,
                quiesce=req.quiesce,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=502, detail=f"The live snapshot was not made: {exc}") from exc
        snap_mode = str(snap_res.get("mode", "live"))
        quiesced = bool(snap_res.get("quiesced", False))
    else:
        _must_be_off(target_vm, vm_id, ", or take the snapshot while it runs.")
        if not os.path.exists(disk_path):
            raise HTTPException(
                status_code=400, detail="This machine has no disk yet. Start it once, then shut it down."
            )
        from backend.services import vm_snapshots

        await _qemu_img_snapshot(
            "-c",
            name,
            disk_path,
            "made",
            ovmf_vars_path=os.path.join(vm_dir, "OVMF_VARS.qcow2"),
            extra=vm_snapshots.extra_qcow2_disks(target_vm),  # all the machine's disks, not only the first
        )

    meta = await asyncio.to_thread(_get_vm_snapshots_metadata, vm_id)
    parent_name = next((k for k, v in meta.items() if isinstance(v, dict) and v.get("is_current")), "")
    if not parent_name and meta:
        parent_name = max(
            (k for k, v in meta.items() if isinstance(v, dict)),
            key=lambda k: str((meta[k] or {}).get("created_at") or ""),
            default="",
        )
    for entry in meta.values():
        if isinstance(entry, dict):
            entry["is_current"] = False
    meta[name] = {
        "id": name,
        "name": name,
        "description": req.description or "",
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "state": "running" if snap_mode == "live" else "stopped",
        "mode": snap_mode,
        "quiesced": quiesced,
        "parent": parent_name if parent_name != name else "",
        "is_current": True,
    }
    await asyncio.to_thread(_save_vm_snapshots_metadata, vm_id, meta)
    add_event(
        "info",
        "VM Snapshot Created",
        f"Snapshot '{name}' created for VM '{target_vm['name']}'.",
        event_text("vm_snap_made", snap=name, name=target_vm["name"]),
    )
    return {"success": True, "name": name, "vm_id": vm_id, "mode": snap_mode, "quiesced": quiesced}


@router.get("/{vm_id}/snapshot-schedule", dependencies=[Depends(require_scope("vms:read", "system:config"))])
async def get_vm_snapshot_schedule(vm_id: VmId):
    """Return the scheduled snapshot retention policy for a VM."""
    from backend.services import vm_snapshots

    vms = vm_qemu._load_vms()
    if not any(v["id"] == vm_id for v in vms):
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return await asyncio.to_thread(vm_snapshots.get_schedule, vm_id)


@router.put("/{vm_id}/snapshot-schedule", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def put_vm_snapshot_schedule(vm_id: VmId, req: VmSnapshotScheduleRequest):
    """Create or update a scheduled snapshot retention policy for a VM."""
    from backend.services import vm_snapshots

    vms = vm_qemu._load_vms()
    if not any(v["id"] == vm_id for v in vms):
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    return await asyncio.to_thread(
        vm_snapshots.save_schedule,
        vm_id,
        enabled=req.enabled,
        cadence=req.cadence,
        keep=req.keep,
        quiesce=req.quiesce,
    )


@router.delete("/{vm_id}/snapshot-schedule", dependencies=[Depends(require_scope("vms:manage", "system:config"))])
async def delete_vm_snapshot_schedule(vm_id: VmId):
    """Remove the scheduled snapshot policy for a VM."""
    from backend.services import vm_snapshots

    removed = await asyncio.to_thread(vm_snapshots.delete_schedule, vm_id)
    return {"success": True, "removed": removed, "vm_id": vm_id}


class VmRevertRequest(BaseModel):
    pre_revert_snapshot: bool = Field(False, description="Take a snapshot of the machine as it is now, first")


@router.post(
    "/{vm_id}/snapshots/{snapshot_name}/revert",
    dependencies=[Depends(require_scope("vms:manage", "system:config")), Depends(no_move_under_way)],
)
async def revert_vm_snapshot(vm_id: VmId, snapshot_name: str, req: VmRevertRequest | None = None):
    """Puts the machine back to a snapshot. A live snapshot brings its memory back too: at once
    while the machine runs (loadvm), or at its next start while it is off (-loadvm). A snapshot
    taken while off needs the machine off. pre_revert_snapshot keeps the present state first."""
    from backend.services import vm_snapshots

    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    _not_a_template(target_vm)

    name = _snapshot_name(snapshot_name)
    meta = await asyncio.to_thread(_get_vm_snapshots_metadata, vm_id)
    live = (meta.get(name) or {}).get("mode") == "live"
    running = bool(vm_qemu._is_qemu_process_alive(vm_id))
    if not (live and running):
        _must_be_off(target_vm, vm_id, " to go back to a snapshot.")
    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
    if not os.path.exists(disk_path):
        raise HTTPException(status_code=400, detail="Primary disk not found.")
    kept = None
    pending = str(target_vm.get("loadvm_next_start") or "")  # a save of the last NAS shutdown, say
    if req and req.pre_revert_snapshot:
        kept = await _keep_before_revert(vm_id, target_vm, disk_path, running)
    if live and running:
        try:
            await asyncio.to_thread(vm_snapshots.load_live, vm_id, name)
        except RuntimeError as e:
            raise HTTPException(status_code=502, detail=f"The snapshot was not restored: {e}") from e
    else:
        await _qemu_img_snapshot(
            "-a",
            name,
            disk_path,
            "restored",
            ovmf_vars_path=os.path.join(vm_dir, "OVMF_VARS.qcow2"),
            extra=vm_snapshots.extra_qcow2_disks(target_vm),
        )
        # its memory comes back as it starts next (-loadvm); a disk-only snapshot starts fresh
        await asyncio.to_thread(vm_qemu.save_fields, vm_id, {"loadvm_next_start": name if live else None})
        if pending and pending != name:  # the save it would have started from leaves its files (A11-REL-17)
            await asyncio.to_thread(vm_qemu._drop_save, target_vm, pending)

    meta_after = await asyncio.to_thread(_get_vm_snapshots_metadata, vm_id)
    for entry_name, entry in meta_after.items():
        if isinstance(entry, dict):
            entry["is_current"] = entry_name == name
    if name in meta_after and isinstance(meta_after[name], dict):
        await asyncio.to_thread(_save_vm_snapshots_metadata, vm_id, meta_after)

    add_event(
        "info",
        "VM Snapshot Reverted",
        f"VM '{target_vm['name']}' reverted to snapshot '{name}'.",
        event_text("vm_snap_reverted", snap=name, name=target_vm["name"]),
    )
    return {
        "success": True,
        "name": name,
        "vm_id": vm_id,
        "memory_restored": live and running,
        "memory_at_next_start": live and not running,
        "pre_revert_snapshot": kept,
    }


async def _keep_before_revert(vm_id: str, target_vm: dict[str, Any], disk_path: str, running: bool) -> str:
    """A snapshot of the machine as it is, before it goes back: live while it runs."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    await create_vm_snapshot(
        vm_id,
        VmSnapshotCreateRequest(
            name=f"before-revert-{stamp}", description="Before going back", live=running, quiesce=True
        ),
    )
    return f"before-revert-{stamp}"


@router.delete(
    "/{vm_id}/snapshots/{snapshot_name}",
    dependencies=[
        Depends(require_scope("vms:manage", "system:config")),
        Depends(no_move_under_way),
        Depends(require_confirmation("storage.snapshot.delete")),
    ],
)
async def delete_vm_snapshot(vm_id: VmId, snapshot_name: str):
    """Deletes a named snapshot."""
    vms = vm_qemu._load_vms()
    target_vm = next((v for v in vms if v["id"] == vm_id), None)
    if not target_vm:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")

    name = _snapshot_name(snapshot_name)
    vm_dir = child_path(pool_places.vms_root(DATA_DIR), vm_id)
    disk_path = target_vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2")
    running = bool(vm_qemu._is_qemu_process_alive(vm_id))
    if running:
        # a running machine removes it through its own engine, as the schedule does
        from backend.services import vm_snapshots

        try:
            await asyncio.to_thread(vm_snapshots.delete_snapshot, vm_id, name, disk_path, running=True)
        except (OSError, RuntimeError, ValueError) as exc:
            if "not found" not in str(exc).lower() and "does not exist" not in str(exc).lower():
                raise HTTPException(status_code=502, detail=f"The snapshot was not deleted: {exc}") from exc
    else:
        _must_be_off(target_vm, vm_id, " to delete a snapshot.")
    # a record with no snapshot behind it is only forgotten; a real one that cannot be removed is said
    if not running and os.path.exists(disk_path):
        try:
            from backend.services import vm_snapshots

            await _qemu_img_snapshot(
                "-d",
                name,
                disk_path,
                "deleted",
                ovmf_vars_path=os.path.join(vm_dir, "OVMF_VARS.qcow2"),
                extra=vm_snapshots.extra_qcow2_disks(target_vm),
            )
        except HTTPException as e:
            if "not found" not in str(e.detail).lower():
                raise

    meta = await asyncio.to_thread(_get_vm_snapshots_metadata, vm_id)
    if name in meta:
        del meta[name]
        await asyncio.to_thread(_save_vm_snapshots_metadata, vm_id, meta)
    if target_vm.get("loadvm_next_start") == name:  # the next start would look for it
        await asyncio.to_thread(vm_qemu.save_fields, vm_id, {"loadvm_next_start": None})

    add_event(
        "info",
        "VM Snapshot Deleted",
        f"Snapshot '{name}' deleted for VM '{target_vm['name']}'.",
        event_text("vm_snap_deleted", snap=name, name=target_vm["name"]),
    )
    return {"success": True, "name": name, "vm_id": vm_id}


class VmBackupRequest(BaseModel):
    reason: str = Field("on-demand", description="'on-demand', 'scheduled', or 'pre-upgrade'")
    custom_name: str | None = Field(None, description="Optional custom name for the backup archive")


@router.post(
    "/{vm_id}/backup",
    dependencies=[Depends(require_scope("vms:manage", "system:config"))],
)
async def backup_virtual_machine(
    vm_id: VmId,
    req: VmBackupRequest | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    """Starts a backup of the machine as a job ({"job_id"}; progress in the Jobs centre and at
    /vms/jobs/{job_id}). A running machine keeps running: its disks are copied from a snapshot,
    the guest's files frozen for that moment when its agent answers."""
    from backend.services import vm_backup
    from backend.services.app_backup import NoBackupRoom

    vms = await asyncio.to_thread(vm_qemu._load_vms)
    target = next((v for v in vms if v["id"] == vm_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Virtual machine not found.")
    reason = re.sub(r"[^a-z-]", "", (req.reason if req else "on-demand").lower())[:20] or "on-demand"
    running = await asyncio.to_thread(vm_qemu._is_qemu_process_alive, vm_id)
    try:
        started = await asyncio.to_thread(vm_backup.start, target, reason, principal.username, running)
    except vm_backup.BackupBusy as e:
        raise HTTPException(status_code=409, detail=e.said) from e
    except NoBackupRoom as e:
        raise HTTPException(status_code=507, detail=str(e)) from e
    return {"status": "started", **started}


@router.get(
    "/{vm_id}/backups",
    dependencies=[Depends(require_scope("vms:read", "system:config"))],
)
async def list_virtual_machine_backups(vm_id: VmId):
    """Lists saved backup archives for target VM."""
    from backend.services.app_backup import list_vm_backups

    try:
        backups = await asyncio.to_thread(list_vm_backups, vm_id)
        return {"status": "ok", "vm_id": vm_id, "backups": backups}
    except Exception as e:
        raise _vm_failure("The backups could not be listed", e) from e
