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

A backup under way is noted in DATA_DIR: when Kiboto stops in the middle (an update, a crash), the
next start removes the kb-backup-* snapshot left in the disks (a disk that keeps one grows with
every block the guest writes) and the half-written folder. Each backup also removes such leftovers
of its machine before it starts.

A restore holds the machine (it can't start, be backed up or be moved meanwhile), checks that its
folder has room for every file of the backup, and writes every file beside its place first; only
when all are written do they replace the machine's own, and a replace that fails part-way puts every
file back as it was. Restored over the machine, each disk goes to the place the machine's record
names now (a disk moved to another pool is restored there, A11-REL-13); the notes about its old
copies and kept copy stay with it, and a disk file of it that the restored machine no longer names
is moved into a kept copy (Storage, Kept copies), never deleted. While the place its disks are on
is away, the restore over it is refused (restoring as a new machine still works).
"""

from __future__ import annotations

import contextlib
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

from backend import config
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import pool_places, vm_places, vm_store, vm_tools

_RUNNING: set[str] = set()
_LOCK = threading.Lock()
_OUR_SNAPSHOT = re.compile(r"kb-backup-[0-9a-f]{8}")
RESTORING_SAID = "The machine is being restored from a backup; start it when that is done."


class BackupBusy(RuntimeError):
    """A backup of this machine is already running, or the machine is being restored or moved."""

    def __init__(self, vm_id: str, said: str = "A backup of this machine is already running.") -> None:
        super().__init__(vm_id)
        self.said = said


class RestoreRefused(ValueError):
    """The backup cannot be restored this way; the message says why."""


class RestoreBusy(RestoreRefused):
    """The machine is being backed up, moved or restored already."""


class NotEnoughRoom(RestoreRefused):
    """The machine's folder has too little free space for the backup's files written beside its
    own; `need` and `free` in bytes, `pool` the storage it is on. A restore always writes a whole
    copy first (there is no file-by-file way that could leave a machine half restored), so this is
    said before anything is written, with how much is missing, in whole GB rounded up."""

    def __init__(self, need: int, free: int, pool: str = "") -> None:
        self.need, self.free, self.pool = need, free, pool or "its storage"
        self.missing_gb = missing_gb(need, free)
        super().__init__(
            f"Not enough free space on {self.pool} to restore this machine: {self.missing_gb} GB more is "
            f"needed (it needs {size_text(need)} and {size_text(free)} is free). Make room there, then try again."
        )


def missing_gb(need: int, free: int) -> int:
    """How many GB (1024^3 bytes, as size_text counts) are missing, rounded up; at least 1."""
    return max(1, -(-(int(need) - int(free)) // 1024**3))


@contextlib.contextmanager
def held(vm_id: str) -> Iterator[None]:
    """Holds the machine for a restore: it can't start, be backed up, moved or restored again meanwhile."""
    with _LOCK:
        if vm_id in _RUNNING:
            raise RestoreBusy("A backup of this machine is running; restore it when that is done.")
        if not vm_places.hold(vm_id, RESTORING_SAID):
            raise RestoreBusy("The machine is being moved or restored already; try again when that is done.")
    try:
        yield
    finally:
        vm_places.release(vm_id)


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


def backup_bytes(vm: dict[str, Any]) -> int:
    """About what a backup of the machine writes: what its disks hold, and its firmware settings."""
    from backend.services.app_backup import folders_bytes

    files = [d["path"] for d in disks_of(vm)]
    vars_file = _vars_file(str(vm["id"]))
    return folders_bytes([*files, *([vars_file] if vars_file else [])])


def start(
    vm: dict[str, Any], reason: str = "on-demand", owner: str | None = None, running: bool = False
) -> dict[str, Any]:
    """Starts a backup of the machine as a job; {"job_id", "backup_id"}. BackupBusy when one runs."""
    from backend.services.app_backup import get_vm_backup_dir
    from backend.services.jobs import job_manager

    vm_id = str(vm["id"])
    name = str(vm.get("name") or vm_id)
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", name)
    # the pool's folder and its free space are checked before the job exists (OS10-APPSVM-2)
    folder = get_vm_backup_dir(clean, backup_bytes(vm))
    with _LOCK:
        if vm_id in _RUNNING:
            raise BackupBusy(vm_id)
        if vm_places.busy(vm_id):
            raise BackupBusy(vm_id, "The machine is being moved or restored; back it up when that is done.")
        _RUNNING.add(vm_id)
    stop = threading.Event()
    job = job_manager.register(
        "vm_backup",
        f"Back up {name}",
        owner=owner,
        cancel=stop.set,
        title_id="jobs.t.vm_backup",
        title_params={"name": name},
    )
    backup_id = f"vbk_{clean}_{uuid.uuid4().hex[:8]}"
    dest = os.path.join(folder, f"{clean}_{reason}_{time.strftime('%Y%m%d_%H%M%S')}")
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
    vm_id = str(vm["id"])
    clear_leftovers(vm_id, disks, running, qmp)  # a backup cut off earlier left its snapshot
    snap = f"kb-backup-{uuid.uuid4().hex[:8]}"
    _note(vm_id, {"snapshot": snap, "dest": dest, "at": time.time()})
    os.makedirs(os.path.join(dest, "vm_data"), exist_ok=True)
    weights = [max(1, os.path.getsize(d["path"])) for d in disks] or [1]
    total, done = float(sum(weights)), 0.0
    consistency = "stopped"
    snapped: list[dict[str, Any]] = []
    if running:
        consistency, snapped = _snapshot_running(vm_id, disks, snap, qmp, qga)
    try:
        for d, w in zip(disks, weights, strict=False):
            out = os.path.join(dest, "vm_data", _file_name(d))

            def step(pct: float, base: float = done, w: float = w, d: dict[str, Any] = d) -> None:
                progress((base + w * pct / 100.0) / total * 100.0, os.path.basename(d["path"]))

            _copy_disk(str(vm["id"]), d, out, running, d in snapped, snap, convert, step, cancelled, qmp)
            done += w
    finally:
        left = [d for d in snapped if not _drop_snapshot(vm_id, d, snap, True, qmp)]
        if not left:  # a snapshot that stayed is removed at the next start or backup
            _unnote(vm_id)
    _copy_vars(vm_id, dest, running, convert)
    _copy_tpm(vm_id, dest)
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


def _drop_snapshot(vm_id: str, d: dict[str, Any], name: str, running: bool, qmp) -> bool:
    """Removes the internal snapshot `name` from a disk: through the machine while it runs, with
    qemu-img while it is off. False when it stayed."""
    if running:
        res = qmp(vm_id, "blockdev-snapshot-delete-internal-sync", {"device": d["device"], "name": name}, 60.0)
        if isinstance(res, dict) and not res.get("error"):
            return True
        logger.warning("[VM Backup] snapshot %s left in %s: %s", name, d["device"], res)
        return False
    try:
        vm_tools.run([vm_tools.qemu_img(), "snapshot", "-d", name, d["path"]], timeout=600)
        return True
    except (OSError, vm_tools.ToolError) as e:
        logger.warning("[VM Backup] snapshot %s left in %s: %s", name, d["path"], e)
        return False


def _snapshot_names(path: str) -> list[str]:
    """The internal snapshots of a qcow2 disk (qemu-img info -U reads it while its machine runs)."""
    snaps = vm_tools.image_info(path).get("snapshots") or []
    return [str(s.get("name") or "") for s in snaps if isinstance(s, dict)]


def clear_leftovers(vm_id: str, disks: list[dict[str, Any]], running: bool, qmp=None) -> bool:
    """Removes the kb-backup-* snapshots that a backup cut off by a restart left in the machine's
    qcow2 disks. False when one could not be looked at or removed."""
    qmp = qmp or _qmp
    clean = True
    for d in disks:
        if d["format"] != "qcow2":
            continue
        try:
            names = [n for n in _snapshot_names(d["path"]) if _OUR_SNAPSHOT.fullmatch(n)]
        except (OSError, vm_tools.ToolError) as e:
            logger.warning("[VM Backup] the snapshots of %s could not be listed: %s", d["path"], e)
            clean = False
            continue
        for name in names:
            logger.info("[VM Backup] removing %s, left in %s by a backup that was cut off", name, d["path"])
            clean = _drop_snapshot(vm_id, d, name, running, qmp) and clean
    return clean


def _under_way_file() -> str:
    return os.path.join(config.DATA_DIR, "vm_backups_under_way.json")


def _note(vm_id: str, what: dict[str, Any]) -> None:
    with locked_json(_under_way_file()):
        notes = read_json(_under_way_file(), {}) or {}
        notes[vm_id] = what
        atomic_write_json(_under_way_file(), notes)


def _unnote(vm_id: str) -> None:
    with locked_json(_under_way_file()):
        notes = read_json(_under_way_file(), {}) or {}
        if notes.pop(vm_id, None) is not None:
            atomic_write_json(_under_way_file(), notes)


def _drop_half_written(dest: str) -> None:
    """A backup folder a cut-off backup left: never recorded (no manifest.json), never listed."""
    if dest and os.path.isdir(dest) and not os.path.exists(os.path.join(dest, "manifest.json")):
        shutil.rmtree(dest, ignore_errors=True)


def sweep_interrupted(qmp=None) -> list[str]:
    """After Kiboto started again: what the backups cut off by the restart left behind (their
    snapshots in the disks, their half-written folders) is removed. The machines swept."""
    from backend.services import vm_qemu

    with locked_json(_under_way_file()):
        notes = dict(read_json(_under_way_file(), {}) or {})
    vms = {str(v.get("id")): v for v in vm_qemu.load_vms()}
    swept = []
    for vm_id, note in notes.items():
        with _LOCK:
            if vm_id in _RUNNING:
                continue
        vm = vms.get(vm_id)
        running = vm is not None and vm_qemu.is_machine_running(vm_id)
        if vm is None or clear_leftovers(vm_id, disks_of(vm), running, qmp):
            _drop_half_written(str((note or {}).get("dest") or ""))
            _unnote(vm_id)
            swept.append(vm_id)
    return swept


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


def _copy_tpm(vm_id: str, dest: str) -> None:
    """The vTPM's state into vm_data/tpm (OS9-APPSVM-2): restored without it, Windows starts with a
    blank TPM and asks for its BitLocker recovery key. Its socket and lock file are left out."""
    from backend.services import vm_unit

    src = vm_store.vm_file(vm_id, "tpm")
    if not os.path.isdir(src):
        return
    vm_unit.share_tpm_state(vm_id)
    out = os.path.join(dest, "vm_data", "tpm")
    os.makedirs(out, exist_ok=True)
    for name in sorted(os.listdir(src)):
        path = os.path.join(src, name)
        if name.startswith(".") or name.endswith(".sock") or os.path.islink(path) or not os.path.isfile(path):
            continue
        try:
            shutil.copyfile(path, os.path.join(out, name))
        except PermissionError as e:
            raise RuntimeError(f"the machine's TPM state ({name}) could not be read: start the machine once") from e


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
    from backend.services import vm_desktop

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
        "desktop": vm_desktop.for_backup(vm["id"]),  # SPICE, sound, RDP port: kept beside the machine's record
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
        drop_empty_folder(path)
        return True
    done = delete_vm_backup(backup_id)
    drop_empty_folder(path)
    return done


BACKUP_ROOTS = (".backups", "vm_backups")  # app_backup._backup_base("vms", "vm_backups")


def drop_empty_folder(path: str) -> None:
    """The machine's folder in the backups' folder (.backups/<name>), once its last backup is gone:
    it was left behind empty (VM trial, 9 Dec). Only a folder directly in a backups' folder, and only
    when empty; anything else stays."""
    parent = os.path.dirname(os.path.normpath(path)) if path else ""
    if not parent or os.path.basename(os.path.dirname(parent)) not in BACKUP_ROOTS:
        return
    with contextlib.suppress(OSError):  # not empty, or already gone: it stays as it is
        os.rmdir(parent)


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


def _write(opener: Callable[[], Any], dest: str) -> bool:
    """The member's bytes into dest; False when the archive gives none."""
    src = opener()
    if src is None:
        return False
    with src, open(dest, "wb") as out:
        shutil.copyfileobj(src, out, 4 * 1024 * 1024)
    return True


STAGED = ".restoring"  # a backup's file written beside its place, before the swap
ASIDE = ".before-restore"  # the machine's own file during the swap, until every file is in place
ROOM_SPARE = 64 * 1024 * 1024  # left free beyond the backup's own bytes


def _member_bytes(record: dict[str, Any]) -> int:
    """How many bytes the backup's files take once written out (folder or tar archive)."""
    path = str(record.get("filepath") or "")
    if os.path.isdir(path):
        return _size(os.path.join(path, "vm_data"))
    with tarfile.open(path, "r:*") as tar:
        return sum(m.size for m in tar.getmembers() if m.isfile() and m.name.startswith("vm_data/"))


def _existing(path: str) -> str:
    """The folder itself, or the nearest folder above it that is there (a new machine's isn't yet)."""
    path = os.path.abspath(path)
    while not os.path.isdir(path) and os.path.dirname(path) != path:
        path = os.path.dirname(path)
    return path


def pool_name(path: str) -> str:
    """The storage a folder is on, as the person knows it: the recorded pool's name (Kiboto OS), else
    the folder its file system is mounted on."""
    from backend.hardware.pal import pool_registry

    real = os.path.realpath(_existing(path))
    best, name = "", ""
    for row in pool_registry.load():
        mp = os.path.realpath(str(row.get("mountpoint") or ""))
        if mp not in ("", "/") and (real == mp or real.startswith(mp + os.sep)) and len(mp) > len(best):
            best, name = mp, str(row["name"])
    if name:
        return name
    mount = real
    while not os.path.ismount(mount) and os.path.dirname(mount) != mount:
        mount = os.path.dirname(mount)
    return mount


def _check_room(record: dict[str, Any], vm_dir: str, targets: dict[str, str] | None = None) -> None:
    """NotEnoughRoom before anything is written: every file of the backup is written beside the
    machine's own first, so its folder needs room for all of them at once (and each other place a
    disk goes to, for the files that go there: _disk_targets)."""
    if not targets:
        need = _member_bytes(record) + ROOM_SPARE
        free = shutil.disk_usage(_existing(vm_dir)).free
        if free < need:
            raise NotEnoughRoom(need, free, pool_name(vm_dir))
        return
    needs: dict[int, tuple[int, str]] = {}  # file system -> (bytes that go there, a folder on it)
    for rel, size in _member_sizes(record).items():
        folder = os.path.dirname(targets[rel]) if rel in targets else vm_dir
        dev = os.stat(_existing(folder)).st_dev
        needs[dev] = (needs.get(dev, (0, folder))[0] + size, needs.get(dev, (0, folder))[1])
    for total, folder in needs.values():
        free = shutil.disk_usage(_existing(folder)).free
        if free < total + ROOM_SPARE:
            raise NotEnoughRoom(total + ROOM_SPARE, free, pool_name(folder))


def _member_sizes(record: dict[str, Any]) -> dict[str, int]:
    """{path inside vm_data: bytes} of each file the backup holds, folder or tar archive."""
    path = str(record.get("filepath") or "")
    if os.path.isdir(path):
        root = os.path.join(path, "vm_data")
        return {
            os.path.relpath(os.path.join(r, f), root): os.path.getsize(os.path.join(r, f))
            for r, _, fs in os.walk(root)
            for f in fs
        }
    with tarfile.open(path, "r:*") as tar:
        return {
            m.name[len("vm_data/") :]: m.size for m in tar.getmembers() if m.isfile() and m.name.startswith("vm_data/")
        }


def _clear_leftovers(vm_dir: str) -> None:
    """Files a restore stopped by a crash left in the machine's folder (it is held: no restore runs)."""
    for r, _, files in os.walk(vm_dir):
        for f in files:
            if f.endswith((STAGED, ASIDE)):
                with contextlib.suppress(FileNotFoundError):
                    os.remove(os.path.join(r, f))


def _swap_in(staged: list[tuple[str, str]]) -> None:
    """Each staged file takes its place, the machine's own moved aside first; when one fails, every
    file already swapped goes back and the staged ones are removed, so the machine is never left
    half its old files and half the backup's. The old files are removed once all are in place."""
    done: list[tuple[str, str, bool]] = []
    try:
        for tmp, dest in staged:
            had = os.path.lexists(dest)
            if had:
                os.replace(dest, dest + ASIDE)
            done.append((tmp, dest, had))
            os.replace(tmp, dest)
    except OSError:
        for tmp, dest, had in reversed(done):
            with contextlib.suppress(FileNotFoundError):
                if os.path.lexists(tmp):  # its own move was the one that failed
                    os.remove(tmp)
                elif had or os.path.lexists(dest):
                    os.remove(dest)
            if had:
                os.replace(dest + ASIDE, dest)
        for tmp, _ in staged:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
        raise
    for _, dest, had in done:
        if had:
            with contextlib.suppress(FileNotFoundError):
                os.remove(dest + ASIDE)


def _write_all(record: dict[str, Any], vm_dir: str, targets: dict[str, str] | None = None) -> None:
    """Every file of the backup written beside its place (name.restoring) first, after a check that
    there is room for all of them (NotEnoughRoom); only when all are written do they replace the
    machine's own (_swap_in, which puts everything back when a replace fails). A copy that fails
    half-way (no space, a read error) leaves the machine's files as they were, and no staged file.
    `targets`: a disk file's place by its name in the backup (_disk_targets), else in vm_dir."""
    targets = targets or {}
    for folder in {vm_dir, *(os.path.dirname(t) for t in targets.values())}:
        _clear_leftovers(folder)
    _check_room(record, vm_dir, targets)
    staged: list[tuple[str, str]] = []
    whole = False
    try:
        for rel, opener in _members(record):
            if not _safe_rel(rel):
                continue
            dest = targets.get(rel) or os.path.join(vm_dir, rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            staged.append((dest + STAGED, dest))
            if not _write(opener, staged[-1][0]):
                staged.pop()
        whole = True
    finally:
        if not whole:
            for tmp, _ in staged:
                if os.path.exists(tmp):
                    os.remove(tmp)
    _swap_in(staged)


def _new_identity(cfg: dict[str, Any], name: str | None, taken: set[str]) -> dict[str, Any]:
    from backend.services import vm_names

    try:
        new_name = vm_names.checked(name or f"{cfg.get('name') or 'vm'}-restored"[-64:])
    except vm_names.NameRefused as e:
        raise RestoreRefused(str(e)) from e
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
    if out.get("more_nics"):  # its other adapters get addresses of their own too (vm_nics)
        from backend.services import vm_nics

        out["more_nics"] = vm_nics.fresh_macs(cfg)
    # the original's running state, its linked base, and notes about its own folder (OS10-APPSVM-7)
    for key in (
        *("vnc_port", "start_again", "shutdown_asked_at", "loadvm_next_start", "last_error", "cloning"),
        *("disk_base", "linked_clone", "place_kept", "replaced_kept", "restore_kept"),
        *("moved_from", "save_failed", "compact_kept", "reclaim"),
    ):
        out.pop(key, None)
    return out


def _point_disks_home(
    cfg: dict[str, Any], vm_dir: str, manifest: dict[str, Any], targets: dict[str, str] | None = None
) -> None:
    """A restored machine's disks are the files in its own folder, or where `targets` puts them
    (_disk_targets). They stand alone (qemu-img convert made them whole): a linked clone's base,
    still there for the machine it came from, would show through every area the copy left empty
    (AV-2), so it is no longer named."""
    targets = targets or {}
    for key in ("disk_base", "linked_clone"):
        cfg.pop(key, None)
    files = {(d.get("role"), d.get("index")): d.get("file") for d in manifest.get("disks") or []}
    main = files.get(("main", 0)) or "disk.qcow2"
    cfg["disk_path"] = targets.get(main) or os.path.join(vm_dir, main)
    extras = []
    for i, d in enumerate(cfg.get("secondary_disks") or []):
        d = dict(d)
        f = files.get(("extra", i))
        if f:
            d["path"] = targets.get(f) or os.path.join(vm_dir, f)
        elif d.get("path") and os.path.dirname(str(d["path"])) != vm_dir:
            d["path"] = os.path.join(vm_dir, os.path.basename(str(d["path"])))
        extras.append(d)
    cfg["secondary_disks"] = extras


def _disk_targets(current: dict[str, Any] | None, vm_dir: str, manifest: dict[str, Any]) -> dict[str, str]:
    """Where each disk file of the backup goes in a restore over the machine: the place the
    machine's record names now for that disk (its own folder, or a folder named by its id at a place
    it was moved to), the same file when its kind is the same. A disk of the backup the machine has
    no place for now goes beside its system disk. {file name in the backup: path}; empty for a
    machine deleted since, or one whose disk is a file the person picked elsewhere (its folder, as
    always). RestoreRefused while a place is away: nothing would name the disks there (A11-REL-13)."""
    from backend.services import vm_leftovers

    if not current:
        return {}
    vm_id = str(current.get("id") or "")
    now: dict[tuple[str, int], str] = {("main", 0): str(current.get("disk_path") or os.path.join(vm_dir, "disk.qcow2"))}
    for i, d in enumerate(current.get("secondary_disks") or []):
        if isinstance(d, dict) and d.get("path"):
            now[("extra", i)] = str(d["path"])
    if not vm_leftovers.owned(vm_id, now[("main", 0)]):
        return {}
    home = os.path.dirname(now[("main", 0)])
    out: dict[str, str] = {}
    for d in manifest.get("disks") or []:
        f = str(d.get("file") or "")
        if not f or not _safe_rel(f) or os.sep in f:
            continue
        cur = now.get((str(d.get("role")), int(d.get("index") or 0)))
        if not cur or not vm_leftovers.owned(vm_id, cur):
            cur = os.path.join(home, f)
        elif os.path.splitext(cur)[1] != os.path.splitext(f)[1]:
            cur = os.path.join(os.path.dirname(cur), f)
        if not os.path.isdir(os.path.dirname(cur)):
            raise RestoreRefused(
                f"The place its disks are on is not there now ({os.path.dirname(cur)}). Bring that storage back, "
                "or restore it as a new machine."
            )
        if cur not in out.values():
            out[f] = cur
    return out


def _carry_notes(cfg: dict[str, Any], current: dict[str, Any] | None) -> list[str]:
    """The restored record keeps the notes about files that are there now (old copies of a move,
    the disk as it was before "Free N GB"; the backup's own are of its time), and whether it has run.
    The machine's own disk files the restored record no longer names: to be kept aside."""
    from backend.services import vm_leftovers

    for key in ("moved_from", "compact_kept", "reclaim", "ever_started"):
        cfg.pop(key, None)
        if current and current.get(key):
            cfg[key] = current[key]
    if not current:
        return []
    named = vm_leftovers.named(cfg)
    return [p for _, _, p in vm_leftovers.own_disks(current) if os.path.realpath(p) not in named]


def restore(backup_id: str, as_new: bool = False, name: str | None = None) -> dict[str, Any]:
    """Restores a backup over its machine (or the machine deleted since), or as a new machine with
    its own id, name and network address. RestoreRefused (RestoreBusy while the machine is backed
    up, moved or restored), FileNotFoundError, or VmIsRunning."""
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
    with held(cfg["id"]):  # the machine can't start while its disks are written
        if not as_new and vm_qemu.is_machine_running(cfg["id"]):
            raise VmIsRunning(cfg["id"])
        current = None if as_new else next((v for v in vm_qemu.load_vms() if v.get("id") == cfg["id"]), None)
        if current is not None and vm_store.still_copying(current):  # a move or "Free N GB" (A11-REL-5)
            raise RestoreBusy("Its disks are being copied now; restore it when that is done.")
        vm_dir = os.path.dirname(vm_store.vm_file(cfg["id"], "x"))
        targets = _disk_targets(current, vm_dir, manifest)
        _point_disks_home(cfg, vm_dir, manifest, targets)
        _check(cfg)
        _clear_leftovers(vm_dir)
        _check_room(record, vm_dir, targets)  # before a new machine's own folder is made
        if as_new or not os.path.exists(vm_dir):  # new, or deleted since: its own dataset again (ADR 0015)
            vm_places.make_own(cfg["id"])
        os.makedirs(vm_dir, exist_ok=True)
        _write_all(record, vm_dir, targets)  # the copying holds no lock: the list stays usable
        with vm_qemu.VMS_LOCK:
            now = None if as_new else next((v for v in vm_qemu.load_vms() if v.get("id") == cfg["id"]), None)
            left = _carry_notes(cfg, now)
            vms = [v for v in vm_qemu.load_vms() if v.get("id") != cfg["id"]] + [cfg]
            vm_qemu.save_vms(vms)
    _restore_desktop(cfg["id"], manifest.get("desktop"))
    if left:
        from backend.services import vm_leftovers

        vm_leftovers.keep_files(left, str(cfg.get("name") or cfg["id"]), vm_leftovers.RESTORE_INFIX)
    return {
        "success": True,
        "backup_id": backup_id,
        "vm_id": cfg["id"],
        "vm_name": cfg.get("name"),
        "as_new": as_new,
        "message": f"Restored '{cfg.get('name')}' from the backup.",
    }


def _restore_desktop(vm_id: str, saved: Any) -> None:
    """The machine's SPICE, sound and RDP port settings as the backup carried them (older backups
    carry none); the restored machine is there whether or not they could be written."""
    from backend.services import vm_desktop

    try:
        vm_desktop.from_backup(vm_id, saved)
    except (OSError, ValueError):
        logger.warning("[VM-%s] its desktop settings were not restored", vm_id, exc_info=True)


def _check(cfg: dict[str, Any]) -> None:
    from fastapi import HTTPException

    problem = vm_store._primary_disk_problem(cfg, cfg["disk_path"])
    if problem:
        raise RestoreRefused(f"Backup settings refused: {problem}")
    try:
        vm_store._validate_vm_inputs(cfg.get("secondary_disks"), None, cfg.get("host_shares"))
    except HTTPException as e:
        raise RestoreRefused(f"Backup settings refused: {e.detail}") from e
