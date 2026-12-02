"""Live QGA-quiesced VM snapshots and scheduled VM snapshot retention (Batch 5.3).

Supports:
- Application-consistent live snapshots on running QEMU/KVM VMs by freezing guest
  filesystems via QEMU Guest Agent (`guest-fsfreeze-freeze`), invoking QMP snapshot
  capture (`savevm`), and guaranteeing `guest-fsfreeze-thaw` in a `finally:` block.
- Graceful degradation to crash-consistent live snapshots when QGA is absent.
- Per-VM scheduled snapshot policies (`hourly`, `daily`, `weekly`) with automatic
  retention pruning that only deletes `auto-` prefixed snapshots.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, read_json

SNAPSHOT_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
AUTO_PREFIX = "auto-"
CADENCE_SECONDS: dict[str, int] = {
    "hourly": 3600,
    "daily": 86400,
    "weekly": 7 * 86400,
}


def _schedules_file() -> str:
    return os.path.join(DATA_DIR, "vm_snapshot_schedules.json")


def validate_snapshot_name(raw: str) -> str:
    name = str(raw or "").strip()
    if not SNAPSHOT_NAME_RE.fullmatch(name) or name.startswith("-"):
        raise ValueError("Invalid snapshot name.")
    return name


def _default_qga(vm_id: str, command: str, timeout: float = 5.0) -> dict[str, Any]:
    from backend.services.vm_guest import qga_command

    return qga_command(vm_id, command, timeout=timeout)


def _default_qmp(vm_id: str, command: str, arguments: dict[str, Any], timeout: float = 60.0) -> dict[str, Any]:
    from backend.services.vm_qemu import qmp_engine

    return qmp_engine.execute(vm_id, command, arguments, timeout=timeout)


RunImg = Callable[[list[str]], tuple[int, str, str]]


def vars_of(vm_id: str) -> str:
    """The machine's UEFI variables (OVMF_VARS.qcow2) in its own folder, wherever its disk is: a
    disk kept elsewhere (disk_path) has no variables beside it."""
    from backend.config import DATA_DIR as data_dir
    from backend.fsutil import child_path
    from backend.services import pool_places

    return os.path.join(child_path(pool_places.vms_root(data_dir), vm_id), "OVMF_VARS.qcow2")


def snapshot_images(flag: str, name: str, disk_path: str, vars_path: str, run: RunImg) -> None:
    """A qemu-img snapshot step on the machine's disk and its UEFI variables, as one: never a
    snapshot with the disk in it and not the variables (or the reverse).

    -c: the variables first; when the disk then fails, their snapshot is taken back.
    -a: the disk, then the variables when they have that snapshot (older snapshots kept only
        the disk); a failure there is said.
    -d: the disk, then the variables' snapshot when there is one (left behind, it harms nothing).
    RuntimeError with qemu-img's words when a step that counts fails."""
    qemu_img = _qemu_img_bin()
    has_vars = bool(vars_path) and os.path.exists(vars_path)

    def step(path: str, what: str = "") -> None:
        rc, _out, err = run([qemu_img, "snapshot", flag, name, path])
        if rc != 0:
            raise RuntimeError(what + (err or f"qemu-img exited {rc}").strip())

    def vars_have_it() -> bool:
        try:
            return name in list_snapshot_names(vars_path, run)
        except RuntimeError:
            return False

    if flag == "-c":
        if has_vars:
            step(vars_path, "The UEFI variables could not be included: ")
        try:
            step(disk_path)
        except RuntimeError:
            if has_vars:
                rc, _o, err = run([qemu_img, "snapshot", "-d", name, vars_path])
                if rc != 0:
                    logger.warning("[VM] UEFI variables' snapshot %s left behind: %s", name, (err or rc))
            raise
    elif flag == "-a":
        step(disk_path)
        if has_vars and vars_have_it():
            step(vars_path, "The disk went back, but the UEFI variables did not: ")
    else:
        step(disk_path)
        if has_vars and vars_have_it():
            rc, _o, err = run([qemu_img, "snapshot", flag, name, vars_path])
            if rc != 0:
                logger.warning("[VM] UEFI variables' snapshot %s (%s) left: %s", name, flag, (err or rc))


def _machine_run(cmd: list[str]) -> tuple[int, str, str]:
    from backend import machine_key

    return machine_key.run(cmd)


def _default_qemu_img(flag: str, name: str, disk_path: str, vars_path: str = "") -> None:
    snapshot_images(flag, name, disk_path, vars_path, _machine_run)


def live_create_snapshot(
    vm_id: str,
    name: str,
    *,
    disk_path: str,
    is_running: bool,
    quiesce: bool = True,
    qga_fn: Callable[[str, str, float], dict[str, Any]] | None = None,
    qmp_fn: Callable[[str, str, dict[str, Any], float], dict[str, Any]] | None = None,
    qemu_img_fn: Callable[[str, str, str], None] | None = None,
) -> dict[str, Any]:
    """Create a VM snapshot: live QGA-quiesced QMP savevm when running, or qemu-img when stopped."""
    clean = validate_snapshot_name(name)
    if not is_running:
        if not os.path.exists(disk_path):
            raise FileNotFoundError("VM disk not found.")
        if qemu_img_fn is not None:
            qemu_img_fn("-c", clean, disk_path)
        else:
            _default_qemu_img("-c", clean, disk_path, vars_of(vm_id))
        return {"name": clean, "mode": "offline", "quiesced": False, "state": "stopped"}

    qga = qga_fn or _default_qga
    qmp = qmp_fn or _default_qmp
    quiesced = False
    frozen_count = 0

    if quiesce:
        freeze_res = qga(vm_id, "guest-fsfreeze-freeze", 5.0)
        ret = freeze_res.get("return") if isinstance(freeze_res, dict) else None
        if isinstance(ret, int) and ret >= 0:
            quiesced = True
            frozen_count = ret
        else:
            logger.info(
                "[VM-%s] QGA fsfreeze unavailable (%s); taking crash-consistent live snapshot", vm_id, freeze_res
            )

    try:
        qmp_res = qmp(vm_id, "human-monitor-command", {"command-line": f"savevm {clean}"}, 60.0)
        if not isinstance(qmp_res, dict):
            raise RuntimeError("Unexpected QMP snapshot response.")
        if qmp_res.get("error"):
            raise RuntimeError(f"QMP live snapshot failed: {qmp_res['error']}")
        hmp_out = str(qmp_res.get("return") or "").strip()
        if "error" in hmp_out.lower() or "could not" in hmp_out.lower():
            raise RuntimeError(f"QMP live snapshot failed: {hmp_out}")
    finally:
        if quiesced:
            try:
                thaw_res = qga(vm_id, "guest-fsfreeze-thaw", 10.0)
                if isinstance(thaw_res, dict) and thaw_res.get("error"):
                    logger.warning("[VM-%s] QGA fsfreeze-thaw reported error: %s", vm_id, thaw_res)
            except (OSError, RuntimeError, ValueError):
                logger.warning("[VM-%s] QGA fsfreeze-thaw failed", vm_id, exc_info=True)

    return {
        "name": clean,
        "mode": "live",
        "quiesced": quiesced,
        "frozen_filesystems": frozen_count,
        "state": "running",
    }


def _qemu_img_bin() -> str:
    return shutil.which("qemu-img") or "/usr/bin/qemu-img"


def list_snapshot_names(disk_path: str, run: RunImg | None = None) -> list[str]:
    """The snapshot names in a qcow2 disk; -U reads it while its VM runs, without taking its lock."""
    rc, out, err = (run or _machine_run)([_qemu_img_bin(), "snapshot", "-l", "-U", disk_path])
    if rc != 0:
        raise RuntimeError((err or f"qemu-img exited {rc}").strip())
    names: list[str] = []
    table = False
    for line in (out or "").splitlines():
        parts = line.split()
        if "ID" in parts and "TAG" in parts:
            table = True
        elif table and len(parts) >= 2:
            names.append(parts[1])
    return names


def delete_snapshot(vm_id: str, name: str, disk_path: str, *, running: bool, qmp_fn=None, qemu_img_fn=None) -> None:
    """Removes a snapshot: through the running VM (delvm), since qemu-img must not write to a disk in use."""
    clean = validate_snapshot_name(name)
    if not running:
        if qemu_img_fn is not None:
            qemu_img_fn("-d", clean, disk_path)
        else:
            _default_qemu_img("-d", clean, disk_path, vars_of(vm_id))
        return
    res = (qmp_fn or _default_qmp)(vm_id, "human-monitor-command", {"command-line": f"delvm {clean}"}, 60.0)
    said = str(res.get("error") or res.get("return") or "") if isinstance(res, dict) else "no answer"
    if not isinstance(res, dict) or res.get("error") or "error" in said.lower() or "could not" in said.lower():
        raise RuntimeError(f"QMP snapshot removal failed: {said.strip()}")


def _disk_of(vm: dict[str, Any], vm_id: str) -> str:
    if vm.get("disk_path"):
        return str(vm["disk_path"])
    from backend.config import DATA_DIR as data_dir
    from backend.fsutil import child_path
    from backend.services import pool_places

    return os.path.join(child_path(pool_places.vms_root(data_dir), vm_id), "disk.qcow2")


def list_schedules() -> dict[str, dict[str, Any]]:
    raw = read_json(_schedules_file(), {})
    if not isinstance(raw, dict):
        return {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)}


def get_schedule(vm_id: str) -> dict[str, Any]:
    existing = list_schedules().get(vm_id)
    if existing:
        return existing
    return {
        "vm_id": vm_id,
        "enabled": False,
        "cadence": "daily",
        "keep": 7,
        "quiesce": True,
        "last_run": 0.0,
        "last_status": "never",
        "last_snapshot": "",
    }


def save_schedule(
    vm_id: str,
    *,
    enabled: bool,
    cadence: str = "daily",
    keep: int = 7,
    quiesce: bool = True,
) -> dict[str, Any]:
    if cadence not in CADENCE_SECONDS:
        raise ValueError(f"Unsupported cadence: {cadence}")
    clean_keep = max(1, min(90, int(keep)))
    all_scheds = list_schedules()
    prev = all_scheds.get(vm_id, {})
    entry = {
        "vm_id": vm_id,
        "enabled": bool(enabled),
        "cadence": cadence,
        "keep": clean_keep,
        "quiesce": bool(quiesce),
        "last_run": float(prev.get("last_run", 0.0)),
        "last_status": str(prev.get("last_status", "never")),
        "last_snapshot": str(prev.get("last_snapshot", "")),
    }
    all_scheds[vm_id] = entry
    atomic_write_json(_schedules_file(), all_scheds, indent=2)
    return entry


def delete_schedule(vm_id: str) -> bool:
    all_scheds = list_schedules()
    if vm_id not in all_scheds:
        return False
    del all_scheds[vm_id]
    atomic_write_json(_schedules_file(), all_scheds, indent=2)
    return True


def is_schedule_due(sched: dict[str, Any], now: float | None = None) -> bool:
    if not sched.get("enabled"):
        return False
    interval = CADENCE_SECONDS.get(str(sched.get("cadence") or "daily"), 86400)
    ts = time.time() if now is None else float(now)
    last_run = float(sched.get("last_run") or 0.0)
    return (ts - last_run) >= interval


def has_due_schedules(now: float | None = None) -> bool:
    """Cheap pre-check for scheduler.py so zero threads spawn when no VM snapshots are due."""
    scheds = list_schedules()
    if not scheds:
        return False
    ts = time.time() if now is None else float(now)
    return any(is_schedule_due(s, ts) for s in scheds.values())


def prune_auto_snapshots(
    existing_names: list[str],
    *,
    keep: int,
    delete_fn: Callable[[str], None],
) -> list[str]:
    """Delete oldest `auto-` snapshots beyond `keep`, never touching manual user snapshots."""
    autos = sorted(n for n in existing_names if n.startswith(AUTO_PREFIX))
    excess = len(autos) - max(1, int(keep))
    if excess <= 0:
        return []
    removed: list[str] = []
    for old_name in autos[:excess]:
        delete_fn(old_name)
        removed.append(old_name)
    return removed


def run_due_schedules(
    *,
    now: float | None = None,
    vms_loader: Callable[[], list[dict[str, Any]]] | None = None,
    running_checker: Callable[[str], bool] | None = None,
    snapshot_fn: Callable[..., dict[str, Any]] | None = None,
    list_snaps_fn: Callable[[str], list[str]] | None = None,
    delete_snap_fn: Callable[[str, str], None] | None = None,
) -> list[dict[str, Any]]:
    """Run all due VM snapshot schedules and prune excess `auto-` snapshots."""
    ts = time.time() if now is None else float(now)
    all_scheds = list_schedules()
    due_ids = [vid for vid, s in all_scheds.items() if is_schedule_due(s, ts)]
    if not due_ids:
        return []

    if vms_loader is None:
        from backend.services import vm_qemu

        vms = vm_qemu.load_vms()
    else:
        vms = vms_loader()
    vm_map = {str(v.get("id")): v for v in vms if isinstance(v, dict) and v.get("id")}

    if running_checker is None:
        from backend.services import vm_qemu

        running_checker = vm_qemu.is_qemu_process_alive

    snap_call = snapshot_fn or live_create_snapshot
    results: list[dict[str, Any]] = []
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(ts))

    for vm_id in due_ids:
        sched = all_scheds[vm_id]
        vm = vm_map.get(vm_id)
        if not vm:
            sched["last_run"] = ts
            sched["last_status"] = "skipped:vm_missing"
            results.append({"vm_id": vm_id, "ok": False, "status": sched["last_status"]})
            continue
        snap_name = f"{AUTO_PREFIX}{stamp}"
        disk_path = _disk_of(vm, vm_id)
        is_running = bool(running_checker(vm_id))
        try:
            res = snap_call(
                vm_id,
                snap_name,
                disk_path=disk_path,
                is_running=is_running,
                quiesce=bool(sched.get("quiesce", True)),
            )
            remove = delete_snap_fn or (
                lambda n, dp, _vid=vm_id, _on=is_running: delete_snapshot(_vid, n, dp, running=_on)
            )
            pruned = prune_auto_snapshots(
                (list_snaps_fn or list_snapshot_names)(disk_path),
                keep=int(sched.get("keep", 7)),
                delete_fn=lambda n, _dp=disk_path, _rm=remove: _rm(n, _dp),
            )
            sched["last_run"] = ts
            sched["last_status"] = "ok"
            sched["last_snapshot"] = snap_name
            results.append({"vm_id": vm_id, "ok": True, "snapshot": snap_name, "pruned": pruned, **res})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            sched["last_run"] = ts
            sched["last_status"] = f"error:{exc}"
            results.append({"vm_id": vm_id, "ok": False, "error": str(exc)})

    atomic_write_json(_schedules_file(), all_scheds, indent=2)
    return results
