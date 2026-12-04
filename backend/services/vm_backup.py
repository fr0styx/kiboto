"""Backups of virtual machines that keep running, as a job with progress, and restoring them (also
as a new machine, and for machines deleted since).

A running machine was paused for the whole backup, which packed its disks into one tar.gz on a
single thread inside the request: minutes to hours of a frozen machine, no progress, a request
that timed out. Now:

1. the guest agent freezes the guest's file systems, when it answers (consistent files);
2. each qcow2 disk gets an internal snapshot through QMP (blockdev-snapshot-internal-sync),
   which takes a moment, and the guest is thawed at once;
3. qemu-img copies each disk from that snapshot (-U -l snapshot.name=...), which does not change
   while it is read, while the machine runs on; then the snapshots are removed.

A raw disk cannot hold a snapshot: the machine is paused while that disk alone is copied. A stopped
machine's disks are copied as they are. A backup is a folder (manifest.json, vm_config.json,
vm_data/...) next to the older tar.gz archives, which still restore.
"""

from __future__ import annotations

import functools
import json
import os
import re
import shutil
import tarfile
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json
from backend.services import pool_places, vm_places, vm_store, vm_tools

_RUNNING: set[str] = set()
_LOCK = threading.Lock()
_NAME_OK = re.compile(r"[a-zA-Z0-9_-]{2,64}")


class BackupBusy(RuntimeError):
    """A backup of this machine is already running."""


class RestoreRefused(ValueError):
    """The backup cannot be restored this way; the message says why."""


# ---- what a machine has ----


def disks_of(vm: dict[str, Any]) -> list[dict[str, Any]]:
    """[{"role", "index", "path", "format", "device"}]: the system disk and each extra disk."""
    vm_dir = os.path.join(pool_places.vms_root(DATA_DIR), str(vm["id"]))
    main = str(vm.get("disk_path") or os.path.join(vm_dir, "disk.qcow2"))
    out = [{"role": "main", "index": 0, "path": main, "format": _fmt(main, vm.get("disk_format")), "device": "drive0"}]
    for i, d in enumerate(vm.get("secondary_disks") or []):
        path = str((d or {}).get("path") or "")
        if path:
            out.append(
                {
                    "role": "extra",
                    "index": i,
                    "path": path,
                    "format": _fmt(path, d.get("format")),
                    "device": f"sdisk{i}",
                }
            )
    return [d for d in out if os.path.exists(d["path"])]


def _fmt(path: str, said: Any) -> str:
    return str(said or ("raw" if path.endswith((".raw", ".img")) else "qcow2"))


def _vars_file(vm_id: str) -> str | None:
    for name in ("OVMF_VARS.qcow2", "OVMF_VARS.fd"):
        path = vm_store.vm_file(vm_id, name)
        if os.path.exists(path):
            return path
    return None


# ---- the job ----


def start(
    vm: dict[str, Any], reason: str = "on-demand", owner: str | None = None, running: bool = False
) -> dict[str, Any]:
    """Starts a backup of the machine as a job; {"job_id", "backup_id"}. BackupBusy when one runs."""
    from backend.services.app_backup import get_vm_backup_dir
    from backend.services.jobs import job_manager

    vm_id = str(vm["id"])
    with _LOCK:
        if vm_id in _RUNNING:
            raise BackupBusy(vm_id)
        _RUNNING.add(vm_id)
    stop = threading.Event()
    name = str(vm.get("name") or vm_id)
    job = job_manager.register(
        "vm_backup",
        f"Back up {name}",
        owner=owner,
        cancel=stop.set,
        title_id="jobs.t.vm_backup",
        title_params={"name": name},
    )
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    backup_id = f"vbk_{clean}_{uuid.uuid4().hex[:8]}"
    dest = os.path.join(get_vm_backup_dir(clean), f"{clean}_{reason}_{time.strftime('%Y%m%d_%H%M%S')}")
    args = (job.id, dict(vm), backup_id, dest, reason, running, stop)
    threading.Thread(target=_run, args=args, daemon=True, name=f"vm-backup-{vm_id}").start()
    return {"job_id": job.id, "backup_id": backup_id}


def _run(
    job_id: str, vm: dict[str, Any], backup_id: str, dest: str, reason: str, running: bool, stop: threading.Event
) -> None:
    from backend.services.jobs import job_manager

    try:
        record = make_backup(
            vm,
            backup_id,
            dest,
            reason,
            running,
            progress=lambda pct, what: job_manager.update(job_id, percent=round(pct, 1), detail=what),
            cancelled=stop.is_set,
        )
        job_manager.update(job_id, detail=record["size_formatted"])
        job_manager.finish(job_id, "done")
    except (OSError, RuntimeError, ValueError) as e:
        shutil.rmtree(dest, ignore_errors=True)
        status = "cancelled" if stop.is_set() else "error"
        logger.warning("[VM Backup] %s: %s", vm.get("id"), e)
        job_manager.finish(
            job_id, status, error=str(e), error_id="srv.vmx_backup_failed", error_params={"error": str(e)}
        )
    finally:
        with _LOCK:
            _RUNNING.discard(str(vm["id"]))


def make_backup(
    vm: dict[str, Any],
    backup_id: str,
    dest: str,
    reason: str,
    running: bool,
    progress: Callable[[float, str], None] = lambda pct, what: None,
    cancelled: Callable[[], bool] = lambda: False,
    qmp: Callable[..., dict[str, Any]] | None = None,
    qga: Callable[..., dict[str, Any]] | None = None,
    convert: Callable[..., None] | None = None,
) -> dict[str, Any]:
    """Copies the machine into the folder dest and records it; the record."""
    from backend.services.app_backup import save_app_backup_record

    qmp = qmp or _qmp
    qga = qga or _qga
    convert = convert or vm_tools.convert
    disks = disks_of(vm)
    os.makedirs(os.path.join(dest, "vm_data"), exist_ok=True)
    weights = [max(1, os.path.getsize(d["path"])) for d in disks] or [1]
    total, done = float(sum(weights)), 0.0
    consistency = "stopped"
    snap = f"kb-backup-{uuid.uuid4().hex[:8]}"
    snapped: list[dict[str, Any]] = []
    if running:
        consistency, snapped = _snapshot_running(str(vm["id"]), disks, snap, qmp, qga)
    try:
        for d, w in zip(disks, weights, strict=False):
            out = os.path.join(dest, "vm_data", _file_name(d))

            def step(pct: float, base: float = done, w: float = w, d: dict[str, Any] = d) -> None:
                progress((base + w * pct / 100.0) / total * 100.0, os.path.basename(d["path"]))

            _copy_disk(str(vm["id"]), d, out, running, d in snapped, snap, convert, step, cancelled, qmp)
            done += w
    finally:
        for d in snapped:
            res = qmp(
                str(vm["id"]), "blockdev-snapshot-delete-internal-sync", {"device": d["device"], "name": snap}, 60.0
            )
            if isinstance(res, dict) and res.get("error"):
                logger.warning("[VM Backup] snapshot %s left in %s: %s", snap, d["device"], res["error"])
    _copy_vars(str(vm["id"]), dest, running, convert)
    record = _write_manifest(vm, backup_id, dest, reason, consistency, disks)
    save_app_backup_record(record)
    progress(100.0, record["size_formatted"])
    return record


def _snapshot_running(vm_id: str, disks: list[dict[str, Any]], snap: str, qmp, qga) -> tuple[str, list[dict[str, Any]]]:
    """Internal snapshots of the qcow2 disks, the guest's files frozen around them when its agent
    answers. ("snapshot" or "snapshot_frozen", the disks snapshotted)."""
    frozen = False
    res = qga(vm_id, "guest-fsfreeze-freeze", 10.0)
    if isinstance(res, dict) and isinstance(res.get("return"), int):
        frozen = True
    snapped: list[dict[str, Any]] = []
    try:
        for d in disks:
            if d["format"] != "qcow2":
                continue
            r = qmp(vm_id, "blockdev-snapshot-internal-sync", {"device": d["device"], "name": snap}, 30.0)
            if isinstance(r, dict) and r.get("error"):
                raise RuntimeError(f"no snapshot of {os.path.basename(d['path'])}: {r['error']}")
            snapped.append(d)
    finally:
        if frozen:
            qga(vm_id, "guest-fsfreeze-thaw", 10.0)
    return ("snapshot_frozen" if frozen else "snapshot"), snapped


def _copy_disk(vm_id, d, out, running, snapped, snap, convert, step, cancelled, qmp) -> None:
    if running and not snapped:  # a raw disk: the machine holds still while it alone is copied
        r = qmp(vm_id, "stop", None, 30.0)
        if isinstance(r, dict) and r.get("error"):
            raise RuntimeError("the machine could not be paused to copy its raw disk")
        try:
            convert(d["path"], out, d["format"], src_fmt=d["format"], share=True, on_progress=step, cancelled=cancelled)
        finally:
            qmp(vm_id, "cont", None, 30.0)
        return
    convert(
        d["path"],
        out,
        "qcow2" if d["format"] == "qcow2" else d["format"],
        src_fmt=d["format"],
        snapshot=snap if snapped else None,
        share=running,
        on_progress=step,
        cancelled=cancelled,
    )


def _copy_vars(vm_id: str, dest: str, running: bool, convert) -> None:
    src = _vars_file(vm_id)
    if not src:
        return
    fmt = "qcow2" if src.endswith(".qcow2") else "raw"
    convert(src, os.path.join(dest, "vm_data", os.path.basename(src)), fmt, src_fmt=fmt, share=running)


def _file_name(d: dict[str, Any]) -> str:
    ext = "qcow2" if d["format"] == "qcow2" else "raw"
    return "disk.qcow2" if d["role"] == "main" and ext == "qcow2" else f"{d['role']}-{d['index']}.{ext}"


def size_text(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"


def _size(folder: str) -> int:
    return sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(folder) for f in fs)


def _write_manifest(
    vm: dict[str, Any], backup_id: str, dest: str, reason: str, consistency: str, disks: list[dict[str, Any]]
) -> dict[str, Any]:
    now = time.time()
    manifest = {
        "backup_id": backup_id,
        "type": "vm",
        "format": "folder",
        "vm_id": vm["id"],
        "vm_name": vm.get("name"),
        "reason": reason,
        "consistency": consistency,
        "created_at": now,
        "vm_config": vm,
        "disks": [
            {"role": d["role"], "index": d["index"], "format": d["format"], "file": _file_name(d)} for d in disks
        ],
    }
    atomic_write_json(os.path.join(dest, "manifest.json"), manifest, indent=2)
    atomic_write_json(os.path.join(dest, "vm_config.json"), vm, indent=2)
    size = _size(dest)
    return {
        "id": backup_id,
        "type": "vm",
        "format": "folder",
        "app_name": vm.get("name"),
        "vm_id": vm["id"],
        "vm_name": vm.get("name"),
        "reason": reason,
        "consistency": consistency,
        "filename": os.path.basename(dest),
        "filepath": dest,
        "size_bytes": size,
        "size_formatted": size_text(size),
        "created_at": now,
        "created_at_iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
    }


def _qmp(vm_id: str, command: str, arguments: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
    from backend.services.vm_qemu import qmp_engine

    return qmp_engine.execute(vm_id, command, arguments, timeout=timeout)


def _qga(vm_id: str, command: str, timeout: float = 10.0) -> dict[str, Any]:
    from backend.services.vm_guest import qga_command

    return qga_command(vm_id, command, timeout=timeout)


# ---- listing, deleting ----


def list_all(vms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every machine backup, also of machines deleted since (vm_exists false), newest first."""
    from backend.services.app_backup import list_vm_backups

    ids = {v.get("id") for v in vms}
    out = []
    for r in list_vm_backups():
        path = str(r.get("filepath") or "")
        out.append(
            {
                **r,
                "format": r.get("format") or "archive",
                "vm_exists": r.get("vm_id") in ids,
                "restorable": bool(path) and os.path.exists(path),
            }
        )
    return sorted(out, key=lambda r: float(r.get("created_at") or 0), reverse=True)


def delete(backup_id: str) -> bool:
    from backend.services.app_backup import delete_vm_backup, get_app_backups_registry, remove_app_backup_record

    record = next((r for r in get_app_backups_registry() if r.get("id") == backup_id and r.get("type") == "vm"), None)
    if not record:
        return False
    path = str(record.get("filepath") or "")
    if record.get("format") == "folder" and os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)
        remove_app_backup_record(backup_id)
        return True
    return delete_vm_backup(backup_id)


# ---- restoring ----


def _members(record: dict[str, Any]) -> Iterator[tuple[str, Callable[[], Any]]]:
    """(path inside vm_data, opener) of each file a backup holds, folder or tar archive."""
    path = str(record.get("filepath") or "")
    if os.path.isdir(path):
        root = os.path.join(path, "vm_data")
        for r, _, files in os.walk(root):
            for f in files:
                full = os.path.join(r, f)
                yield os.path.relpath(full, root), functools.partial(open, full, "rb")
        return
    with tarfile.open(path, "r:*") as tar:
        for m in tar.getmembers():
            if m.isfile() and m.name.startswith("vm_data/"):
                yield m.name[len("vm_data/") :], (lambda m=m: tar.extractfile(m))


def _manifest(record: dict[str, Any]) -> dict[str, Any]:
    path = str(record.get("filepath") or "")
    if os.path.isdir(path):
        with open(os.path.join(path, "manifest.json"), encoding="utf-8") as f:
            return json.load(f)
    with tarfile.open(path, "r:*") as tar:
        f = tar.extractfile("manifest.json")
        return json.loads(f.read().decode("utf-8")) if f else {}


def _safe_rel(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return bool(rel) and not rel.startswith("/") and ".." not in parts and all(parts)


def _write(opener: Callable[[], Any], dest: str) -> None:
    tmp = dest + ".restoring"
    src = opener()
    if src is None:
        return
    try:
        with src, open(tmp, "wb") as out:
            shutil.copyfileobj(src, out, 4 * 1024 * 1024)
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _new_identity(cfg: dict[str, Any], name: str | None, taken: set[str]) -> dict[str, Any]:
    new_name = (name or f"{cfg.get('name') or 'vm'}-restored").strip()
    if not _NAME_OK.fullmatch(new_name):
        raise RestoreRefused("A name has 2 to 64 letters, digits, hyphens or underscores, and no spaces.")
    if new_name.lower() in taken:
        raise RestoreRefused(f"Virtual machine '{new_name}' already exists.")
    out = dict(cfg)
    out.update(
        id=f"vm-{uuid.uuid4().hex[:8]}",
        name=new_name,
        mac="52:54:00:" + ":".join(f"{os.urandom(1)[0]:02x}" for _ in range(3)),
        state="stopped",
        autostart=False,
        ip_address="",
        created_at=int(time.time()),
    )
    for key in ("vnc_port", "start_again", "shutdown_asked_at", "loadvm_next_start", "last_error", "disk_base"):
        out.pop(key, None)
    return out


def _point_disks_home(cfg: dict[str, Any], vm_dir: str, manifest: dict[str, Any]) -> None:
    """A restored machine's disks are the files in its own folder."""
    files = {(d.get("role"), d.get("index")): d.get("file") for d in manifest.get("disks") or []}
    main = files.get(("main", 0)) or "disk.qcow2"
    cfg["disk_path"] = os.path.join(vm_dir, main)
    extras = []
    for i, d in enumerate(cfg.get("secondary_disks") or []):
        d = dict(d)
        f = files.get(("extra", i))
        if f:
            d["path"] = os.path.join(vm_dir, f)
        elif d.get("path") and os.path.dirname(str(d["path"])) != vm_dir:
            d["path"] = os.path.join(vm_dir, os.path.basename(str(d["path"])))
        extras.append(d)
    cfg["secondary_disks"] = extras


def restore(backup_id: str, as_new: bool = False, name: str | None = None) -> dict[str, Any]:
    """Restores a backup over its machine (or the machine deleted since), or as a new machine with
    its own id, name and network address. RestoreRefused, FileNotFoundError, or VmIsRunning."""
    from backend.services import vm_qemu
    from backend.services.app_backup import VmIsRunning, get_app_backups_registry

    record = next((r for r in get_app_backups_registry() if r.get("id") == backup_id and r.get("type") == "vm"), None)
    if not record:
        raise RestoreRefused(f"VM backup record '{backup_id}' not found.")
    if not os.path.exists(str(record.get("filepath") or "")):
        raise FileNotFoundError("The backup's files are no longer there.")
    manifest = _manifest(record)
    cfg = dict(manifest.get("vm_config") or {})
    taken = {str(v.get("name") or "").lower() for v in vm_qemu.load_vms()}
    if as_new:
        cfg = _new_identity(cfg, name, taken)
    else:
        cfg["id"] = str(record.get("vm_id") or cfg.get("id") or "")
        if vm_qemu.is_machine_running(cfg["id"]):
            raise VmIsRunning(cfg["id"])
    vm_dir = os.path.dirname(vm_store.vm_file(cfg["id"], "x"))
    _point_disks_home(cfg, vm_dir, manifest)
    _check(cfg)
    if as_new:
        vm_places.make_own(cfg["id"])  # a dataset or subvolume of its own on Kiboto OS (ADR 0015)
    os.makedirs(vm_dir, exist_ok=True)
    for rel, opener in _members(record):  # the copying holds no lock: the list stays usable
        if _safe_rel(rel):
            os.makedirs(os.path.dirname(os.path.join(vm_dir, rel)), exist_ok=True)
            _write(opener, os.path.join(vm_dir, rel))
    with vm_qemu.VMS_LOCK:
        vms = [v for v in vm_qemu.load_vms() if v.get("id") != cfg["id"]] + [cfg]
        vm_qemu.save_vms(vms)
    return {
        "success": True,
        "backup_id": backup_id,
        "vm_id": cfg["id"],
        "vm_name": cfg.get("name"),
        "as_new": as_new,
        "message": f"Restored '{cfg.get('name')}' from the backup.",
    }


def _check(cfg: dict[str, Any]) -> None:
    from fastapi import HTTPException

    problem = vm_store._primary_disk_problem(cfg, cfg["disk_path"])
    if problem:
        raise RestoreRefused(f"Backup settings refused: {problem}")
    try:
        vm_store._validate_vm_inputs(cfg.get("secondary_disks"), None, cfg.get("host_shares"))
    except HTTPException as e:
        raise RestoreRefused(f"Backup settings refused: {e.detail}") from e
