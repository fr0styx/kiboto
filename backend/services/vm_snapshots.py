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
from backend.fsutil import atomic_write_json, locked_json, read_json

SRV = "srv."  # the server texts' key prefix in the locale files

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


def snapshot_images(
    flag: str, name: str, disk_path: str, vars_path: str, run: RunImg, extra_disks: tuple[str, ...] | list[str] = ()
) -> None:
    """A qemu-img snapshot step on all the machine's disks and its UEFI variables, as one: never a
    snapshot with the system disk in it and not the variables or the extra disks (or the reverse).
    The extra disks were left out, so going back put the system disk back and kept the data disks
    as they were (VMs finding: offline snapshots skip secondary disks).

    -c: the variables and extra disks first; when one then fails, the snapshots made are taken back.
    -a: the system disk, then each other file that has that snapshot (older snapshots kept only
        the disk); a failure there is said.
    -d: the system disk, then each other file's snapshot when there is one (left behind, it harms
        nothing).
    RuntimeError with qemu-img's words when a step that counts fails."""
    qemu_img = _qemu_img_bin()
    others = [p for p in [*extra_disks, vars_path] if p and os.path.exists(p)]

    def step(path: str, what: str = "") -> None:
        rc, _out, err = run([qemu_img, "snapshot", flag, name, path])
        if rc != 0:
            raise RuntimeError(what + (err or f"qemu-img exited {rc}").strip())

    def has_it(path: str) -> bool:
        try:
            return name in list_snapshot_names(path, run)
        except RuntimeError:
            return False

    def take_back(made: list[str]) -> None:
        for path in made:
            rc, _o, err = run([qemu_img, "snapshot", "-d", name, path])
            if rc != 0:
                logger.warning("[VM] snapshot %s left behind in %s: %s", name, os.path.basename(path), (err or rc))

    if flag == "-c":
        made: list[str] = []
        try:
            for path in others:
                is_vars = path == vars_path
                step(
                    path,
                    "The UEFI variables could not be included: "
                    if is_vars
                    else "An extra disk could not be included: ",
                )
                made.append(path)
            step(disk_path)
        except RuntimeError:
            take_back(made)
            raise
    elif flag == "-a":
        step(disk_path)
        for path in others:
            if has_it(path):
                step(path, "The system disk went back, but not all the other disks and UEFI variables did: ")
    else:
        step(disk_path)
        for path in others:
            if has_it(path):
                rc, _o, err = run([qemu_img, "snapshot", flag, name, path])
                if rc != 0:
                    logger.warning(
                        "[VM] snapshot %s (%s) left in %s: %s", name, flag, os.path.basename(path), (err or rc)
                    )


def extra_qcow2_disks(vm: dict[str, Any]) -> list[str]:
    """The machine's extra disks that can hold a snapshot (qcow2 files that exist)."""
    out = []
    for d in vm.get("secondary_disks") or []:
        path = str((d or {}).get("path") or "")
        fmt = str((d or {}).get("format") or ("raw" if path.endswith((".raw", ".img")) else "qcow2"))
        if path and fmt == "qcow2" and os.path.exists(path):
            out.append(path)
    return out


def _machine_run(cmd: list[str]) -> tuple[int, str, str]:
    from backend import machine_key

    return machine_key.run(cmd)


def _default_qemu_img(
    flag: str, name: str, disk_path: str, vars_path: str = "", extra: list[str] | None = None
) -> None:
    snapshot_images(flag, name, disk_path, vars_path, _machine_run, extra or [])


def _extras_of(vm_id: str) -> list[str]:
    from backend.services import vm_qemu

    vm = next((v for v in vm_qemu.load_vms() if v.get("id") == vm_id), None)
    return extra_qcow2_disks(vm) if vm else []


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
            _default_qemu_img("-c", clean, disk_path, vars_of(vm_id), _extras_of(vm_id))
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
            _default_qemu_img("-d", clean, disk_path, vars_of(vm_id), _extras_of(vm_id))
        return
    res = (qmp_fn or _default_qmp)(vm_id, "human-monitor-command", {"command-line": f"delvm {clean}"}, 60.0)
    said = str(res.get("error") or res.get("return") or "") if isinstance(res, dict) else "no answer"
    if not isinstance(res, dict) or res.get("error") or "error" in said.lower() or "could not" in said.lower():
        raise RuntimeError(f"QMP snapshot removal failed: {said.strip()}")


def load_live(vm_id: str, name: str, qmp_fn=None) -> None:
    """Puts a running machine back to a live snapshot, memory and all (loadvm). It used to go back
    on the disk only, with the machine off, though the page said memory and disk."""
    clean = validate_snapshot_name(name)
    res = (qmp_fn or _default_qmp)(vm_id, "human-monitor-command", {"command-line": f"loadvm {clean}"}, 120.0)
    said = str(res.get("error") or res.get("return") or "") if isinstance(res, dict) else "no answer"
    if not isinstance(res, dict) or res.get("error") or "error" in said.lower() or "could not" in said.lower():
        raise RuntimeError(said.strip() or "no answer")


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
    with locked_json(_schedules_file()):  # a run that ends meanwhile writes its last_* onto this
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
            **{k: prev[k] for k in ("last_ok", "disk_marks") if k in prev},
        }
        all_scheds[vm_id] = entry
        atomic_write_json(_schedules_file(), all_scheds, indent=2)
    return entry


def delete_schedule(vm_id: str) -> bool:
    with locked_json(_schedules_file()):
        all_scheds = list_schedules()
        if vm_id not in all_scheds:
            return False
        del all_scheds[vm_id]
        atomic_write_json(_schedules_file(), all_scheds, indent=2)
    return True


def schedule_view(vm_id: str) -> dict[str, Any]:
    """The schedule with how its last run went, for the machine's page: a failure was kept in
    last_status only, which no page showed."""
    sched = get_schedule(vm_id)
    status = str(sched.get("last_status") or "never")
    out = {**sched, "ok": None, "text_key": None, "params": {}}
    if status == "ok":
        out["ok"] = True
    elif status.startswith("error:"):
        out.update(ok=False, text_key=SRV + "vmx_sched_failed", params={"error": status[len("error:") :][:300]})
    elif status.startswith("skipped:"):
        out.update(ok=False, text_key=SRV + "vmx_sched_skipped", params={})
    return out


def _tell_failure(vm: dict[str, Any] | None, vm_id: str, error: str) -> None:
    from backend.state import add_event, event_text

    name = str((vm or {}).get("name") or vm_id)
    add_event(
        "warning",
        "VM Snapshot Failed",
        f"The scheduled snapshot of {name} was not taken: {error}",
        event_text("vm_snap_failed", name=name, error=error),
    )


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
    asleep: Callable[[str], bool] | None = None,
) -> list[dict[str, Any]]:
    """Run all due VM snapshot schedules and prune excess `auto-` snapshots. A stopped machine whose
    drives sleep waits (never woken for it, unless it is three periods late), and one whose disks did
    not change since its last scheduled snapshot gets no identical new one (AV-16). A machine being
    moved or restored waits too."""
    ts = time.time() if now is None else float(now)
    all_scheds = list_schedules()
    due_ids = [vid for vid, s in all_scheds.items() if is_schedule_due(s, ts)]
    if not due_ids:
        return []

    from backend.services import vm_qemu, vm_store

    vms = vms_loader() if vms_loader is not None else vm_qemu.load_vms()
    vm_map = {str(v.get("id")): v for v in vms if isinstance(v, dict) and v.get("id")}
    running_checker = running_checker or vm_qemu.is_qemu_process_alive
    calls = {"snap": snapshot_fn or live_create_snapshot, "list": list_snaps_fn or list_snapshot_names}
    results: list[dict[str, Any]] = []
    done: dict[str, dict[str, Any]] = {}
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(ts))

    for vm_id in due_ids:
        sched, vm = all_scheds[vm_id], vm_map.get(vm_id)
        if not vm:
            done[vm_id] = {"last_run": ts, "last_status": "skipped:vm_missing"}
            results.append({"vm_id": vm_id, "ok": False, "status": "skipped:vm_missing"})
            continue
        if vm_id in vm_store.MOVING:  # being moved or restored: its disks are not written meanwhile
            results.append({"vm_id": vm_id, "ok": False, "status": "waiting"})
            continue  # still due: it runs at the first look after the move
        disk_path = _disk_of(vm, vm_id)
        is_running = bool(running_checker(vm_id))
        if not is_running and _waits_for_drives(vm_id, sched, disk_path, ts, asleep):
            results.append({"vm_id": vm_id, "ok": False, "status": "waiting"})
            continue  # still due: it runs at the first look that finds the drives awake
        if not is_running and sched.get("last_snapshot") and _marks(vm, disk_path) == sched.get("disk_marks"):
            done[vm_id] = {"last_run": ts, "last_status": "ok"}  # nothing changed: the last one still holds
            results.append({"vm_id": vm_id, "ok": True, "unchanged": True, "snapshot": sched["last_snapshot"]})
            continue
        snap_name = f"{AUTO_PREFIX}{stamp}"
        try:
            res = calls["snap"](
                vm_id, snap_name, disk_path=disk_path, is_running=is_running, quiesce=bool(sched.get("quiesce", True))
            )
            remove = delete_snap_fn or (
                lambda n, dp, _vid=vm_id, _on=is_running: delete_snapshot(_vid, n, dp, running=_on)
            )
            pruned = prune_auto_snapshots(
                calls["list"](disk_path),
                keep=int(sched.get("keep", 7)),
                delete_fn=lambda n, _dp=disk_path, _rm=remove: _rm(n, _dp),
            )
            note_snapshots(vm_id, snap_name, res, pruned)
            done[vm_id] = {"last_run": ts, "last_status": "ok", "last_snapshot": snap_name, "last_ok": ts}
            done[vm_id]["disk_marks"] = None if is_running else _marks(vm, disk_path)
            results.append({"vm_id": vm_id, "ok": True, "snapshot": snap_name, "pruned": pruned, **res})
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            done[vm_id] = {"last_run": ts, "last_status": f"error:{exc}"}
            results.append({"vm_id": vm_id, "ok": False, "error": str(exc)})
            _tell_failure(vm, vm_id, str(exc))

    _write_last(done)
    return results


def _waits_for_drives(
    vm_id: str, sched: dict[str, Any], disk_path: str, now: float, asleep: Callable[[str], bool] | None
) -> bool:
    """A stopped machine's snapshot writes its disks: it waits while their drives sleep (sleep_wait)."""
    from backend.services import sleep_wait

    interval = CADENCE_SECONDS.get(str(sched.get("cadence") or "daily"), 86400)
    since = sched.get("last_ok") or sched.get("last_run") or None
    return sleep_wait.hold(f"vm_snap:{vm_id}", [os.path.dirname(disk_path)], since, since, interval, now, asleep)


def _marks(vm: dict[str, Any], disk_path: str) -> dict[str, list[float]]:
    """Size and change time of each disk a snapshot covers: the same marks, the same disks."""
    out: dict[str, list[float]] = {}
    for path in [disk_path, vars_of(str(vm.get("id") or "")), *extra_qcow2_disks(vm)]:
        try:
            st = os.stat(path) if path else None
        except OSError:
            st = None
        if st is not None:
            out[path] = [float(st.st_size), float(st.st_mtime)]
    return out


def _write_last(done: dict[str, dict[str, Any]]) -> None:
    """Only what the runs changed (the last_* fields) goes onto the schedules as they are now: a
    schedule changed or turned off while a long live snapshot ran keeps that change (AV-16)."""
    if not done:
        return
    with locked_json(_schedules_file()):
        fresh = list_schedules()
        for vm_id, last in done.items():
            if vm_id in fresh:
                fresh[vm_id].update(last)
        atomic_write_json(_schedules_file(), fresh, indent=2)


def note_snapshots(vm_id: str, made: str, res: dict[str, Any], pruned: list[str]) -> None:
    """The page's notes for a scheduled snapshot (live or not, as the manual ones), and the pruned
    ones' notes gone: a scheduled live snapshot showed as taken while off, and going back to it
    never brought its memory back."""
    from backend.services import vm_store

    path = vm_store.vm_file(vm_id, "snapshots.json")
    mode = str(res.get("mode") or "offline")
    with locked_json(path):
        meta = read_json(path, {}) if os.path.exists(path) else {}
        meta = meta if isinstance(meta, dict) else {}
        for name in pruned:
            meta.pop(name, None)
        meta[made] = {
            "id": made,
            "name": made,
            "description": "",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "state": "running" if mode == "live" else "stopped",
            "mode": mode,
            "quiesced": bool(res.get("quiesced", False)),
        }
        atomic_write_json(path, meta)
