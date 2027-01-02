"""
VM settings storage and input confinement (paths and options that reach QEMU),
plus the shared QEMU process state.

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
import stat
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
    # the ISO folder in the data folder (VM_ISO_DIR's default) stays a machine's folder when the
    # machines moved to a pool: it is listed as an ISO root and bound into the machine's unit
    # (vm_unit.data_binds), and its images could be picked but never used
    data_isos = os.path.join(data, "vms", "isos")
    in_vms = any(real == d or real.startswith(d + "/") for d in (vms_dir, data_isos))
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


def reads_other_file(path: str, fmt: str) -> bool:
    """A qcow2 disk image whose header names another file QEMU would read under it: a backing file
    or an external data file (a host file the machine could read). A raw image reads nothing else."""
    from backend.services import vm_tools

    if fmt != "qcow2" or not os.path.isfile(path):
        return False
    try:
        return bool(vm_tools.header_refs(path))
    except OSError:
        return False  # QEMU says so itself at the start


def main_disk_base(vm: dict[str, Any], disk_path: str) -> tuple[str | None, str | None]:
    """(the linked clone's base QEMU reads under the main disk, or None; why the disk can't be
    started, or None). The base is named only when the disk's own header names that very base:
    a restored disk stands alone, and an old base under it would show through (AV-2)."""
    from backend.services import vm_tools

    fmt = str(vm.get("disk_format") or ("raw" if disk_path.endswith((".raw", ".img")) else "qcow2"))
    if fmt != "qcow2" or not os.path.isfile(disk_path):
        return None, None
    try:
        refs = vm_tools.header_refs(disk_path)
    except OSError:
        return None, None
    if not refs:
        return None, None
    base = _confined(vm.get("disk_base"), _vm_disk_roots(), "file") if vm.get("disk_base") else None
    if base and len(refs) == 1 and refs[0][0] == "backing":
        named = refs[0][1]
        named = named if os.path.isabs(named) else os.path.join(os.path.dirname(disk_path), named)
        if os.path.realpath(named) == base:
            return base, None
    return None, "The VM disk reads another file under it (a backing file Kiboto did not make), so it is not started."


def new_disks_problem(disks: list[dict[str, Any]], known: list[dict[str, Any]] | None = None) -> None:
    """400 for an extra disk being attached whose image reads another file. Disks the machine had
    already (`known`, by file) are not read again, so an edit wakes no sleeping drive."""
    had = {str(d.get("path")) for d in known or [] if isinstance(d, dict) and d.get("path")}
    for i, d in enumerate(disks or []):
        path = str(d.get("path") or "") if isinstance(d, dict) else ""
        if not path or path in had:
            continue
        fmt = str(d.get("format") or ("raw" if path.endswith((".raw", ".img")) else "qcow2"))
        real = _confined(path, _vm_disk_roots(), "file")
        if real and reads_other_file(real, fmt):
            raise HTTPException(
                status_code=400,
                detail=f"Secondary disk {i + 1}: the image reads another file under it (a backing file). Use an image that stands alone.",
            )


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


def refuse_encrypted_shares(host_shares: list[dict[str, Any]] | None) -> None:
    """400 for a shared folder inside an encrypted one: no machine is given one, open or locked
    (encrypted_places). Starts are refused too (vm_start_checks), for machines that had one before."""
    from backend import encrypted_places

    for i, sh in enumerate(host_shares or []):
        path = str(sh.get("host_path") or "") if isinstance(sh, dict) else ""
        why = encrypted_places.refused_for_programs(path)
        if why:
            raise HTTPException(status_code=400, detail=f"Host share {i + 1}: {why}")


def _own_places() -> list[str]:
    """The machines' folder and the installer folders: what machine management itself looks after."""
    places = [pool_places.vms_root(DATA_DIR), pool_places.iso_dir(DATA_DIR), VM_ISO_DIR]
    return [os.path.realpath(p) for p in places if p]


def attach_access(
    principal: Any,
    disks: list[dict[str, Any]] | None = None,
    reads: list[tuple[str, Any]] | None = None,
    shares: list[dict[str, Any]] | None = None,
    had: Any = None,
) -> None:
    """403 when the person may not use a file or folder being attached to a machine as they would
    in File Explorer (OS10-APPSVM-10): an extra disk or a shared folder read-write needs write
    access, a disc image or a disk to copy (`reads`: (what, path)) read access. Machine management
    rights never reach around a person's own folder access. The machines' folder and the installer
    folders are machine management's own; what the machine had already (`had`, a machine record)
    is not checked again, so an edit by someone else keeps working."""
    from backend.services.path_access import check_user_path_access

    known = _attached(had) if isinstance(had, dict) else set()
    items: list[tuple[str, Any, bool]] = []
    items += [
        (f"Secondary disk {i + 1}", d.get("path"), True) for i, d in enumerate(disks or []) if isinstance(d, dict)
    ]
    items += [(what, path, False) for what, path in reads or []]
    for i, sh in enumerate(shares or []):
        if isinstance(sh, dict):
            items.append((f"Host share {i + 1}", sh.get("host_path"), sh.get("mode", "rw") == "rw"))
    own = _own_places()
    for what, raw, write in items:
        path = str(raw or "").strip()
        if not path or (path, write) in known or (path, True) in known:
            continue
        real = os.path.realpath(path)
        if any(real == r or real.startswith(r.rstrip("/") + "/") for r in own):
            continue
        try:
            check_user_path_access(path, principal, write=write)
        except HTTPException as e:
            raise HTTPException(status_code=e.status_code, detail=f"{what}: {e.detail}") from e


def _attached(vm: dict[str, Any]) -> set[tuple[str, bool]]:
    """(path, written) of what the machine has attached now."""
    out = {(str(d.get("path")), True) for d in vm.get("secondary_disks") or [] if isinstance(d, dict) and d.get("path")}
    out |= {(str(vm.get(k)), False) for k in ("iso_path", "driver_iso_path", "disk_image_path") if vm.get(k)}
    for sh in vm.get("host_shares") or []:
        if isinstance(sh, dict) and sh.get("host_path"):
            out.add((str(sh["host_path"]), sh.get("mode", "rw") == "rw"))
    return out


VMS_CONFIG_FILE = os.path.join(DATA_DIR, "vms.json")


KVM_GET_API_VERSION = 0xAE00


# In-memory transient caches for download jobs and web console tickets
_DOWNLOAD_TASKS: dict[str, dict[str, Any]] = {}


_ABORT_DOWNLOAD_TASKS: set = set()


# The download catalog: pinned files and the vendors' checksums (vm_catalog)
from backend.services.vm_catalog import CATALOG as OFFICIAL_ISO_CATALOG  # noqa: E402
from backend.tickets import CONSOLE_TICKETS as _CONSOLE_TICKETS  # noqa: E402  (shared with the auth middleware)

VM_START_LOCK = threading.Lock()  # manual launches, delayed starts and Companion update handoff
_RUNNING_QEMU_PROCS: dict[str, dict[str, Any]] = {}


_LAST_QEMU_ERRORS: dict[str, str] = {}
_LAST_EXIT_CODES: dict[str, int] = {}  # how each QEMU process ended (C3: one that died unasked is told)
_STOP_ASKED: set[str] = set()  # machines Kiboto was asked to stop: their end is not "by itself"
# clean restarts on their way (vm_restart): vm_id -> {"token", "how", "asked_at", "late"}; in memory
# only, so a restart Kiboto itself no longer runs (it was restarted) is not shown as one
RESTARTING: dict[str, dict[str, Any]] = {}
RESTART_GRACE = 120  # seconds a clean restart may take before "Force restart" is offered
# machines being moved into a dataset of their own (vm_places, ADR 0015): they don't start meanwhile
MOVING: set[str] = set()
MOVING_SAID = "The machine is being moved into its own dataset; start it when that is done."
HELD_SAID: dict[str, str] = {}  # why a machine in MOVING is held, when it is not a move (a restore)
RESTORE_CUT_SAID = "A restore of this machine was cut off before it finished. Restore it again from its backup."
TEMPLATE_START_SAID = "A template can't be started. Make a new machine from it."  # vm_templates
TEMPLATE_FIXED_SAID = "A template's disks don't change. Make a new machine from it and change that one."


def still_copying(vm: dict[str, Any]) -> bool:
    """The machine's disks are still being filled or moved by a job that runs now (a clone, an
    import, a move of its disks, "Free N GB"). A mark left by a job that ended with Kiboto does not
    count. Here, below the jobs that set it, so starts and restores can ask (vm_clone.still_copying)."""
    job_id = vm.get("cloning")
    if not job_id:
        return False
    from backend.services.jobs import job_manager

    return any(j.get("id") == job_id for j in job_manager.list(everyone=True)["active"])


def _unpack_stream(path: str, suffix: str, opener: Any, errors: tuple[type[BaseException], ...]) -> str:
    """Unpacks a downloaded archive of one file next to itself and removes the archive; returns the
    unpacked file. Streams in pieces, so a disk image several times the download never sits in memory."""
    out = path[: -len(suffix)] if path.endswith(suffix) else path + ".unpacked"
    part = out + ".unpacking"
    try:
        with opener(path, "rb") as src, open(part, "wb") as dst:
            shutil.copyfileobj(src, dst, length=4 * 1024 * 1024)
        os.replace(part, out)
    except (OSError, *errors):
        if os.path.exists(part):
            os.remove(part)
        raise
    os.remove(path)
    # Kiboto writes it, QEMU reads it: on Kiboto OS QEMU runs as its own user and reaches it through Kiboto's
    # group (an installer disc such as OPNsense is opened in place; a ready-made disk is copied into the
    # machine's own disk at its first start); nobody else reads it (CodeQL alert 529)
    os.chmod(out, 0o640)
    return out


def unpack_xz(path: str) -> str:
    """A downloaded .xz (Home Assistant OS)."""
    import lzma

    return _unpack_stream(path, ".xz", lzma.open, (lzma.LZMAError,))


def unpack_bz2(path: str) -> str:
    """A downloaded .bz2 (OPNsense's installer disc)."""
    import bz2

    return _unpack_stream(path, ".bz2", bz2.open, (EOFError, ValueError))


def unpack_gz(path: str) -> str:
    """Unpacks a downloaded .gz disk (OpenWrt) next to itself and removes the archive. Only the first
    gzip member is read: OpenWrt appends its signature after it, which other unpackers refuse."""
    import zlib

    out = path[:-3] if path.endswith(".gz") else path + ".unpacked"
    part = out + ".unpacking"
    unz = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        with open(path, "rb") as src, open(part, "wb") as dst:
            while not unz.eof:
                chunk = src.read(4 * 1024 * 1024)
                if not chunk:
                    break
                dst.write(unz.decompress(chunk))
            if not unz.eof:
                raise OSError("the download ended in the middle of the disk")
        os.replace(part, out)
    except (OSError, zlib.error):
        if os.path.exists(part):
            os.remove(part)
        raise
    os.remove(path)
    os.chmod(out, 0o640)  # as _unpack_stream
    return out


def unpack(path: str, how: str | None) -> str:
    if how == "xz":
        return unpack_xz(path)
    if how == "gz":
        return unpack_gz(path)
    if how == "bz2":
        return unpack_bz2(path)
    return path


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


def _ready_made_format(source: str, qemu_img: str, run: Any) -> str:
    """The format of a ready-made disk, which must read nothing but itself (vm_tools.standalone_info:
    its header first, then qemu-img's own description), as an import's disk must (AV-4): a backing
    file or a VMDK extent elsewhere would copy a host file into the machine's disk."""
    from backend.services import vm_tools

    def describe(argv: list[str], timeout: float = 60) -> str:
        done = run([qemu_img, *argv[1:]], check=True, capture_output=True, text=True, timeout=timeout)
        return str(getattr(done, "stdout", "") or "")

    fmt = str(vm_tools.standalone_info(source, runner=describe).get("format") or "")
    if fmt not in vm_tools.QEMU_FORMATS:
        raise ValueError(f"Kiboto does not read {fmt or 'this kind of'} disks as a ready-made disk.")
    return fmt


def let_qemu_in(path: str) -> None:
    """A machine's folder or disk at a place the household chose (vm_move), open to QEMU. On
    Kiboto OS QEMU runs as its own user (kiboto-vm), which reaches the machines' files through
    Kiboto's group. A pool's folders hand down an access list whose group entry is r-x: a disk
    moved or made there showed rw-rw-r-- (the mask), was read-only to the group, and the machine
    did not start ("Permission denied"). The group gets read and write, and enter for a folder, in
    the mode and in the access lists (a folder's default list too, for what is made in it later)."""
    import stat

    from backend import owned

    # opened, never through a link, and changed on what was opened: the machines' user may write
    # these folders, and a link swapped in after a look would give it a file of Kiboto's (A11-SEC-5)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        return  # nothing there, or a link: nothing to do
    try:
        st = os.fstat(fd)
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            return
        want = 0o070 if stat.S_ISDIR(st.st_mode) else 0o060
        get, put = getattr(os, "getxattr", None), getattr(os, "setxattr", None)
        if st.st_mode & want != want:
            os.fchmod(fd, (st.st_mode & 0o7777) | want)
        if get is None or put is None:
            return  # no access lists here (not Linux): the mode is all there is
        for attr in (owned.ACL_XATTR, owned.ACL_DEFAULT_XATTR):
            try:
                raw = get(fd, attr)
            except OSError:
                continue  # no access list (or none handed down): the mode is all there is
            fixed = owned.group_entry(raw, want >> 3)
            if fixed is not None and fixed != raw:
                put(fd, attr, fixed)
    except OSError as e:
        logger.warning("[VM] QEMU may not reach %s: %s", path, e)
    finally:
        os.close(fd)


def _at_a_place(folder: str) -> bool:
    """A folder outside the machines' own folder: at a place the household chose for disks (vm_move)."""
    root = os.path.realpath(pool_places.vms_root(DATA_DIR))
    return os.path.commonpath([root, os.path.realpath(folder)]) != root


PART = ".part"  # a disk being made, beside its name (as vm_move's copies)


def make_primary_disk(target_vm: dict[str, Any], disk_path: str, qemu_img: str, run: Any = None) -> None:
    """Makes a machine's own disk at its first start: a copy of its ready-made disk (Home Assistant OS,
    VMs decision 5) grown to the size chosen, or an empty disk of that size. Raises on failure. The
    disk has its name only once it is complete and on the drive: a copy cut short (the power, a full
    drive, too slow) was taken for the machine's disk at the next start."""
    import subprocess

    run = run or subprocess.run
    part = disk_path + PART
    _remove_part(part)  # one left by a cut; removed, never written through (it may be a link by now)
    try:
        _fill_primary_disk(target_vm, part, qemu_img, run)
        _sync(part)
        os.replace(part, disk_path)
    finally:
        _remove_part(part)  # there only when it failed
    _sync(os.path.dirname(disk_path) or ".")


def _remove_part(part: str) -> None:
    if os.path.lexists(part):
        os.remove(part)


def _sync(path: str) -> None:
    """A file's bytes, or a folder's names, on the drive. ZFS makes what was synced just before a power
    cut again without the umask, open to everyone: its mode is set once more, which it keeps."""
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        with contextlib.suppress(PermissionError):  # a folder of someone else's was there before
            os.fchmod(fd, stat.S_IMODE(os.fstat(fd).st_mode))
        os.fsync(fd)
    finally:
        os.close(fd)


def _fill_primary_disk(target_vm: dict[str, Any], disk_path: str, qemu_img: str, run: Any) -> None:
    folder = os.path.dirname(disk_path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    placed = bool(folder) and _at_a_place(folder)  # a folder of its own at the household's place (vm_move)
    if placed:
        let_qemu_in(folder)
    size = f"{int(target_vm.get('disk_size_gb', 32) or 32)}G"
    # in the format the machine says it reads (QEMU opens it with that format): a raw machine got a
    # qcow2 file, and its system saw the qcow2 container itself as a disk of a few hundred KiB
    out_fmt = "raw" if target_vm.get("disk_format") == "raw" else "qcow2"
    image = target_vm.get("disk_image_path")
    source = _confined(image, _vm_iso_roots(), "file") if image else None
    if image and not (source and os.path.exists(source)):
        raise ValueError("The ready-made disk is missing or outside the installer folders.")
    if source:
        fmt = _ready_made_format(source, qemu_img, run)
        # the source's own format (qcow2, VMware, Hyper-V, VirtualBox), named: qemu-img never guesses
        # it, and never follows a file the source names; the original stays
        run(
            [qemu_img, "convert", "-f", fmt, "-O", out_fmt, source, disk_path],
            check=True,
            capture_output=True,
            timeout=1800,
        )
        # grow to the size chosen, never shrink: a disk brought from another system keeps its size
        wanted = int(size[:-1]) * 1024**3
        if wanted > _virtual_size(run, qemu_img, disk_path):
            run([qemu_img, "resize", "-f", out_fmt, disk_path, size], check=True, capture_output=True, timeout=120)
    else:
        run([qemu_img, "create", "-f", out_fmt, disk_path, size], check=True, capture_output=True, timeout=120)
    if placed:
        let_qemu_in(disk_path)


QCOW2_MAGIC = b"QFI\xfb"  # the first bytes of every qcow2 file, what qemu-img info knows it by


def disk_format_mismatch(vm: dict[str, Any], disk_path: str) -> tuple[str, str] | None:
    """(format the file is in, format the machine reads it as) when they differ, else None. A
    qcow2 file read as raw shows the system inside the container instead of its disk, and a raw
    file read as qcow2 does not open. Read from the file's first bytes, the way qemu-img info tells
    qcow2 from raw; a file that cannot be read, or is too small to be a disk, is left to QEMU."""
    said = str(vm.get("disk_format") or ("raw" if disk_path.endswith((".raw", ".img")) else "qcow2"))
    try:
        with open(disk_path, "rb") as f:
            head = f.read(512)
    except OSError:
        return None
    if len(head) < 512:
        return None
    found = "qcow2" if head.startswith(QCOW2_MAGIC) else "raw"
    return None if found == said else (found, said)


def disk_format_problem(vm: dict[str, Any], disk_path: str) -> str | None:
    """Why the machine's main disk file is not in the format the machine reads it as, or None."""
    mismatch = disk_format_mismatch(vm, disk_path)
    if not mismatch:
        return None
    found, said = mismatch
    return (
        f"The VM disk file is a {found} image, but the machine is set to read it as {said}, so it was not "
        "started: the system inside would see a broken disk."
    )
