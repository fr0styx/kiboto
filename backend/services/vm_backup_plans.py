"""Scheduled backups of virtual machines to another pool or a second NAS (ADR 0015).

A plan names machines, a target (another pool here, or a NAS over SSH: the replication targets),
a schedule and how many copies to keep (7 daily, 4 weekly, 3 monthly by default). Each machine is
in a dataset or subvolume of its own (vm_places) and goes over as a replication job of the plan's:

1. the machine's definition is written into its folder (kiboto-machine.json), so a copy is a
   whole machine with its UEFI variables and TPM state;
2. a running machine's files are held still by its guest agent (guest-fsfreeze) for the moment
   the pool snapshot takes, then thawed (at most FREEZE_MAX_S); without an agent the snapshot is
   like a power cut, and the card says so;
3. replication_engine sends the snapshot (incrementally after the first) and prunes both sides.

Plans wait while the drives sleep (sleep_wait), and once a month (on by default once a plan
exists) one machine of the plan is test-started from its newest copy, hidden and with no network
(vm_backup_test); a copy on another NAS is only checked, without bringing it back. A failed run
or test is sent as an alert. Nothing changes for a machine until a person puts it in a plan.
"""

from __future__ import annotations

import os
import re
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import vm_places

PLANS_FILE = os.path.join(DATA_DIR, "vm_backup_plans.json")
SHOTS_DIR = os.path.join(DATA_DIR, "vm_backup_tests")
SCHEDULES = {"daily": 86400, "weekly": 7 * 86400}
DEFAULT_KEEP = {"daily": 7, "weekly": 4, "monthly": 3}
TESTS = ("monthly", "off")
TEST_EVERY = 30 * 86400
MACHINE_FILE = "kiboto-machine.json"
FREEZE_MAX_S = 60.0
_RUNNING: set[str] = set()
_LOCK = threading.Lock()


class PlanRefused(ValueError):
    """A plan or a run can't be done as asked; the message says why."""


# ---- the store ----


def list_plans() -> list[dict[str, Any]]:
    data = read_json(PLANS_FILE, [])
    return [p for p in data if isinstance(p, dict) and p.get("id")] if isinstance(data, list) else []


def get_plan(plan_id: str) -> dict[str, Any] | None:
    return next((p for p in list_plans() if p.get("id") == plan_id), None)


def _change(plan_id: str, fn: Callable[[dict[str, Any]], None]) -> dict[str, Any] | None:
    with locked_json(PLANS_FILE):
        plans = list_plans()
        found = next((p for p in plans if p.get("id") == plan_id), None)
        if found is not None:
            fn(found)
            atomic_write_json(PLANS_FILE, plans)
        return found


def _set(plan_id: str, **fields: Any) -> None:
    _change(plan_id, lambda p: p.update(fields))


def _set_machine(plan_id: str, vm_id: str, **fields: Any) -> None:
    _change(plan_id, lambda p: p.setdefault("machines", {}).setdefault(vm_id, {}).update(fields))


def all_machines() -> list[dict[str, Any]]:
    from backend.services import vm_qemu

    return vm_qemu.load_vms()


def clean(data: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    """A plan as given, checked: name, machines that exist, target, schedule, keep and test."""
    name = str(data.get("name") or "").strip()
    if not 1 <= len(name) <= 64:
        raise PlanRefused("A plan needs a name of up to 64 characters.")
    known = {str(v.get("id")) for v in all_machines()}
    vms = [str(v) for v in dict.fromkeys(data.get("vms") or [])]
    if not vms or any(v not in known for v in vms):
        raise PlanRefused("Pick one or more machines that exist.")
    schedule = str(data.get("schedule") or "daily")
    hour = data.get("hour", 1)
    if schedule not in SCHEDULES or type(hour) is not int or not 0 <= hour <= 23:
        raise PlanRefused("The schedule is daily or weekly, at an hour from 0 to 23.")
    given = data.get("keep")
    given = given if isinstance(given, dict) else {}
    keep = {k: given.get(k, v) for k, v in DEFAULT_KEEP.items()}
    if not all(type(v) is int and 0 <= v <= 400 for v in keep.values()) or not any(keep.values()):
        raise PlanRefused("Keep counts are whole numbers, and at least one is above 0.")
    test = str(data.get("test") or "monthly")
    if test not in TESTS:
        raise PlanRefused("Test starts are monthly or off.")
    machines = dict((old or {}).get("machines") or {})
    for v in vms:
        machines.setdefault(v, {"job_id": str(uuid.uuid4())})
    out = {
        "name": name,
        "vms": vms,
        "target": _clean_target(data.get("target") or {}),
        "schedule": schedule,
        "hour": hour,
        "keep": keep,
        "test": test,
        "enabled": data.get("enabled", True) is not False,
        "machines": machines,
    }
    _check_job_shape(out)
    return out


def _clean_target(t: dict[str, Any]) -> dict[str, Any]:
    kind = str(t.get("type") or "local")
    if kind not in ("local", "remote_ssh"):
        raise PlanRefused("The target is another pool here or another NAS over SSH.")
    out: dict[str, Any] = {"type": kind, "pool": str(t.get("pool") or "").strip()}
    if kind == "remote_ssh":
        out.update(host=str(t.get("host") or "").strip(), user=str(t.get("user") or "root").strip())
        port = t.get("port", 22)
        out["port"] = port if type(port) is int and 1 <= port <= 65535 else 22
        _known_remote(out)
    return out


def _known_remote(t: dict[str, Any]) -> None:
    """Another NAS is a target only as a replication job already reaches it (host, port, user and
    pool): a plan runs with the NAS's own replication key, which the Replication page gives out
    only to storage administrators (AV-10). Pools here stay open to vms:manage."""
    if t.get("type") != "remote_ssh":
        return
    from backend.services.replication_engine import get_replication_engine

    want = (t.get("host"), int(t.get("port") or 22), t.get("user") or "root", t.get("pool"))
    for j in get_replication_engine().list_jobs():
        if j.get("target_type", "local") == "local":
            continue
        have = (
            j.get("target_host"),
            int(j.get("target_port") or 22),
            j.get("target_user") or "root",
            j.get("target_pool"),
        )
        if have == want:
            return
    raise PlanRefused(
        "Another NAS can be a target only as a replication job already reaches it: set one up on the Replication page first."
    )


def _check_job_shape(plan: dict[str, Any]) -> None:
    """The target as replication_engine checks it, with a stand-in source."""
    from backend.services import replication_engine

    t = plan["target"]
    if t["type"] == "local" and t["pool"] == source_pool_of_machines():
        raise PlanRefused("Pick another pool than the one the machines are on, or another NAS.")
    mismatch = target_mismatch(plan)
    if mismatch:
        raise PlanRefused(mismatch)
    try:
        replication_engine.validate({**_target_fields(plan, "vm-x"), "source_pool": "src", "keep": plan["keep"]})
    except ValueError as e:
        raise PlanRefused(str(e)) from e


def _target_fields(plan: dict[str, Any], vm_id: str) -> dict[str, Any]:
    t = plan["target"]
    return {
        "target_type": t["type"],
        "target_host": t.get("host"),
        "target_port": int(t.get("port") or 22),
        "target_user": t.get("user") or "root",
        "target_pool": t["pool"],
        # one replica per machine and plan: two plans to the same pool never share one
        "target_dataset": f"kiboto-{vm_id}-{str(plan.get('id') or 'new')[:6]}",
    }


def create(data: dict[str, Any]) -> dict[str, Any]:
    plan = {**clean(data), "id": uuid.uuid4().hex[:12], "created_at": time.time(), "last_status": "idle"}
    with locked_json(PLANS_FILE):
        atomic_write_json(PLANS_FILE, [*list_plans(), plan])
    return plan


def update(plan_id: str, data: dict[str, Any]) -> dict[str, Any]:
    old = get_plan(plan_id)
    if old is None:
        raise KeyError(plan_id)
    fields = clean(data, old)
    if fields["target"] != old.get("target"):  # a new target starts new replicas
        fields["machines"] = {v: {"job_id": str(uuid.uuid4())} for v in fields["vms"]}
    got = _change(plan_id, lambda p: p.update(fields))
    if got is None:
        raise KeyError(plan_id)
    return got


def add_machine(plan_id: str, vm_id: str) -> bool:
    """Puts a new machine in a plan (the household's plan for new machines). False when the plan
    is gone; its target was checked when the plan was kept, so nothing else is asked."""

    def join(p: dict[str, Any]) -> None:
        vms = p.setdefault("vms", [])
        if vm_id not in vms:
            vms.append(vm_id)
        p.setdefault("machines", {}).setdefault(vm_id, {"job_id": str(uuid.uuid4())})

    return _change(plan_id, join) is not None


def delete(plan_id: str) -> bool:
    """The plan goes; its copies stay where they are (the page says so)."""
    with locked_json(PLANS_FILE):
        plans = list_plans()
        kept = [p for p in plans if p.get("id") != plan_id]
        if len(kept) == len(plans):
            return False
        atomic_write_json(PLANS_FILE, kept)
    return True


# ---- where a machine is, as a replication job ----


def source_pool_of_machines() -> str:
    """The pool the machines' folder is on ("" when it can't be told)."""
    try:
        from backend.hardware.pal_storage import get_storage_platform

        adapter = get_storage_platform()
        top = vm_places.root()
        for p in adapter.list_pools():
            mnt = os.path.realpath(str(adapter.get_pool_path(p.id) or ""))
            if mnt and mnt != "/" and (top == mnt or top.startswith(mnt + os.sep)):
                return str(p.id)
    except (OSError, ValueError, RuntimeError, AttributeError, KeyError):
        logger.debug("[VM plans] the machines' pool is not known", exc_info=True)
    return ""


def source_of(vm_id: str) -> tuple[str, str]:
    """(pool, dataset) of the machine's own dataset or subvolume, as replication names them."""
    from backend.hardware.pal.generic_linux import zfs_dataset_at
    from backend.hardware.pal_storage import get_storage_platform

    path = vm_places.path_of(vm_id)
    kind = vm_places.kind(path)
    if kind not in ("dataset", "subvolume"):
        raise PlanRefused("This machine is not in a dataset of its own yet: move it in from its Backups tab first.")
    adapter = get_storage_platform()
    pools = {str(p.id): p for p in adapter.list_pools()}
    if kind == "dataset":
        pool, _, rel = zfs_dataset_at(path).partition("/")
        if rel and pool in pools:
            return pool, rel
    else:
        for pid in pools:
            top = os.path.realpath(str(adapter.get_pool_path(pid) or ""))
            if top and top != "/" and path.startswith(top + os.sep):
                return pid, os.path.relpath(path, top)
    raise PlanRefused("The machine's dataset is on no pool Kiboto knows.")


PLAIN_FOLDER = (
    "It is in a plain folder, not a dataset or subvolume of its own: the pool can't take a snapshot of it "
    "alone, so the plan can't copy it until it is moved into one from its Backups tab."
)


FS_NAMES = {"zfs": "ZFS", "btrfs": "btrfs"}


def pool_kinds() -> dict[str, str]:
    """Each pool here by id: its file system. {} where plans don't run or the pools can't be read."""
    try:
        if not vm_places.managed():
            return {}
        from backend.hardware.pal_storage import get_storage_platform

        return {str(p.id): str(p.fs_type or "") for p in get_storage_platform().list_pools()}
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[VM plans] the pools' file systems are not known", exc_info=True)
        return {}


def target_mismatch(plan: dict[str, Any], kinds: dict[str, str] | None = None) -> str:
    """Why the plan's pool here can't take the machines' copies: a copy is sent the way the
    machines' pool sends it (ZFS to ZFS, btrfs to btrfs). "" when it can, or that can't be told."""
    pool = _local_target(plan)
    if not pool:
        return ""
    kinds = kinds if kinds is not None else pool_kinds()
    src = source_pool_of_machines() if kinds else ""
    have, want = kinds.get(pool, ""), kinds.get(src, "")
    if not have or not want or have == want:
        return ""
    have, want = FS_NAMES.get(have, have), FS_NAMES.get(want, want)
    return (
        f"{pool} is a {have} pool and the machines are on {src}, a {want} pool: their copies can go only to "
        f"a {want} pool. Pick a {want} pool or another NAS for this plan."
    )


def machine_problems(vm: dict[str, Any]) -> list[str]:
    """Why a machine can't be copied whole: it lives in a plain folder (no snapshot of it alone can
    be taken), a disk outside its own folder, or a linked clone's base."""
    home = vm_places.path_of(vm["id"])
    out = []
    if vm_places.managed() and vm_places.kind(home) == "folder":
        out.append(PLAIN_FOLDER)
    if vm.get("disk_base"):
        out.append("It is a linked clone: its shared base disk is outside its folder.")
    disks = [str(vm.get("disk_path") or os.path.join(home, "disk.qcow2"))]
    disks += [str(d.get("path")) for d in vm.get("secondary_disks") or [] if isinstance(d, dict) and d.get("path")]
    outside = [os.path.basename(p) for p in disks if not os.path.realpath(p).startswith(home + os.sep)]
    if outside:
        out.append(f"Its disk {', '.join(outside)} is outside the machine's folder, so a copy would miss it.")
    return out


def job_for(plan: dict[str, Any], vm_id: str) -> dict[str, Any]:
    """The machine's replication job in this plan; the source comes from its last run when the
    machine's folder is gone (a deleted machine restored from its copies)."""
    m = (plan.get("machines") or {}).get(vm_id) or {}
    if not m.get("job_id"):
        raise PlanRefused("That machine is not in this plan.")
    _known_remote(plan.get("target") or {})  # a plan saved before the rule, or a job removed since
    try:
        pool, dataset = source_of(vm_id)
    except PlanRefused:
        if not m.get("source_pool"):
            raise
        pool, dataset = str(m["source_pool"]), str(m["source_dataset"])
    return {
        "id": m["job_id"],
        "name": f"{plan.get('name')}: {vm_id}",
        "source_pool": pool,
        "source_dataset": dataset,
        **_target_fields(plan, vm_id),
        "keep": plan.get("keep") or dict(DEFAULT_KEEP),
        "schedule": "manual",
        "last_snapshot": m.get("last_snapshot"),
    }


def repl(op: str, job: dict[str, Any], **args: Any) -> Any:
    """A replication operation on a machine's job: the host door's on Kiboto OS, here elsewhere."""
    from backend import door
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import replication_engine as re_

    here = {  # where this process does it itself: with its own SSH key, as the Replication page does
        "replication.run": lambda job: re_.replicate(job),
        "replication.copies": lambda job: re_.copies(job),
        "replication.bring_back": lambda job, snapshot, remote_id="": re_.bring_back(job, snapshot),
        "replication.open_copy": lambda job, snapshot: re_.open_copy(job, snapshot, get_storage_platform()),
        "replication.close_copy": lambda job: re_.close_copy(job, get_storage_platform()),
        "replication.check_copy": lambda job, snapshot: re_.check_copy(job, snapshot, get_storage_platform()),
    }[op]
    if op == "replication.bring_back":  # from another machine: the root service's record of it (OS10-DOOR-5)
        from backend.services.replication_remotes import remote_id_for

        args["remote_id"] = remote_id_for(job)
    return door.via(op, here, job=job, **args)


# ---- an encrypted pool: its key must be loaded when a plan runs ----

KEY_NOT_LOADED = re.compile(r"key (?:is )?not loaded|keystatus|key load error", re.IGNORECASE)


def pool_flags() -> dict[str, dict[str, bool]]:
    """Each pool here by id: whether it is encrypted, locked now (its key not loaded) and unlocked
    at start-up by this NAS. {} where plans don't run (not Kiboto OS) or the pools can't be read."""
    try:
        if not vm_places.managed():
            return {}
        from backend.hardware.pal_storage import get_storage_platform

        return {
            str(p.id): {
                "encrypted": bool(getattr(p, "encrypted", False)),
                "locked": bool(getattr(p, "locked", False)),
                "auto_unlock": bool(getattr(p, "auto_unlock", False)),
            }
            for p in get_storage_platform().list_pools()
        }
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[VM plans] the pools' encryption is not known", exc_info=True)
        return {}


def _local_target(plan: dict[str, Any]) -> str:
    t = plan.get("target") or {}
    return str(t.get("pool") or "") if t.get("type", "local") == "local" else ""


def notes(plan: dict[str, Any], pools: dict[str, dict[str, bool]] | None = None) -> list[str]:
    """What the plan's card says of its target when it is made and after: an encrypted pool's key
    must be loaded whenever the plan runs."""
    pool = _local_target(plan)
    flags = (pools if pools is not None else pool_flags()).get(pool) if pool else None
    if not flags or not flags["encrypted"]:
        return []
    if flags["locked"]:
        return [
            f"{pool} is encrypted and locked now: unlock it on the Storage page before the plan runs, or its runs fail."
        ]
    if flags["auto_unlock"]:
        return [f"{pool} is encrypted: its key must be loaded when the plan runs. This NAS loads it at start-up."]
    return [
        f"{pool} is encrypted: its key must be loaded when the plan runs. After a restart it stays locked "
        "until it is unlocked on the Storage page, and runs fail meanwhile."
    ]


def locked_reason(plan: dict[str, Any], pools: dict[str, dict[str, bool]]) -> str:
    """Why no machine of the plan can be copied now: the target pool here, or the machines' own
    pool, is encrypted and its key is not loaded. "" when neither is."""
    for pool in (_local_target(plan), source_pool_of_machines() if pools else ""):
        if pool and (pools.get(pool) or {}).get("locked"):
            return f"{pool} is encrypted and its key is not loaded: unlock it on the Storage page, then back up again."
    return ""


def plain_error(text: str, plan: dict[str, Any]) -> str:
    """A run's error in plain words: the storage tools' "key not loaded" (an encrypted pool, here or
    on another NAS, locked when the copy was received) says which pool and what to do."""
    if not KEY_NOT_LOADED.search(text):
        return text
    t = plan.get("target") or {}
    pool = str(t.get("pool") or "")
    if t.get("type", "local") != "local":
        return f"Pool {pool} on {t.get('host')} is encrypted and its key is not loaded: unlock it there, then back up again."
    return f"{pool} is encrypted and its key is not loaded: unlock it on the Storage page, then back up again."


# ---- one run ----


def _write_machine_file(vm: dict[str, Any]) -> None:
    """The machine's definition beside its disks, so each copy holds the whole machine."""
    from backend.services import vm_desktop

    home = vm_places.path_of(vm["id"])
    record = {"vm": vm, "vm_dir": home, "desktop": vm_desktop.for_backup(str(vm["id"])), "saved_at": time.time()}
    atomic_write_json(os.path.join(home, MACHINE_FILE), record)


def _freeze(vm_id: str) -> bool:
    from backend.services.vm_guest import qga_command

    res = qga_command(vm_id, "guest-fsfreeze-freeze", 10.0)
    return isinstance(res, dict) and isinstance(res.get("return"), int)


def _thaw(vm_id: str) -> bool:
    from backend.services.vm_guest import qga_command

    for _ in range(3):
        res = qga_command(vm_id, "guest-fsfreeze-thaw", 10.0)
        if isinstance(res, dict) and "return" in res:
            return True
        time.sleep(1.0)
    logger.warning("[VM plans] %s did not answer the thaw: its next backups skip the freeze", vm_id)
    return False


def _held_snapshot(vm_id: str, job: dict[str, Any], running: bool, freeze: bool, call: Callable) -> tuple[str, str]:
    """The snapshot step, the guest's files frozen around it when it runs and its agent answers.
    The thaw comes after the snapshot or after FREEZE_MAX_S, whichever is first. (snapshot, how)."""
    step = dict(job, step="snapshot")
    if not running:
        return str(call(step)["snapshot"]), "stopped"
    frozen = freeze and _freeze(vm_id)
    box: dict[str, Any] = {}

    def take() -> None:
        try:
            box["res"] = call(step)
        except (OSError, RuntimeError, ValueError) as e:  # a ReplicationError or DoorError is a RuntimeError
            box["err"] = e

    worker = threading.Thread(target=take, daemon=True, name=f"vm-plan-snap-{vm_id}")
    worker.start()
    worker.join(FREEZE_MAX_S)
    late = worker.is_alive()  # thawed before the snapshot was made: like a power cut after all
    thawed = _thaw(vm_id) if frozen else True
    worker.join()
    if "err" in box:
        raise box["err"]
    how = ("frozen" if thawed else "frozen_no_thaw") if frozen and not late else "crash"
    return str(box["res"]["snapshot"]), how


def back_up_machine(plan: dict[str, Any], vm: dict[str, Any], call: Callable | None = None) -> dict[str, Any]:
    """One machine of a plan copied: {"snapshot", "how", "bytes", "source_pool", "source_dataset"}."""
    from backend.services import vm_qemu

    problems = machine_problems(vm)
    if problems:
        raise PlanRefused(problems[0])
    vm_id = str(vm["id"])
    if vm_places.busy(vm_id):  # a half-moved or half-restored machine is not sent
        raise PlanRefused("The machine is being moved or restored; it is backed up at the next run.")
    job = job_for(plan, vm_id)
    call = call or (lambda j: repl("replication.run", j))
    _write_machine_file(vm)
    m = (plan.get("machines") or {}).get(vm_id) or {}
    running = vm_qemu.is_machine_running(vm_id)
    snap, how = _held_snapshot(vm_id, job, running, not m.get("no_freeze"), call)
    res = call(dict(job, step="send", snapshot=snap))
    return {
        "snapshot": str(res.get("snapshot") or snap),
        "how": how,
        "bytes": int(res.get("bytes") or 0),
        "source_pool": job["source_pool"],
        "source_dataset": job["source_dataset"],
    }


def run_plan(plan_id: str, now: float | None = None, call: Callable | None = None) -> dict[str, Any]:
    """Every machine of the plan, one after another; {"status": ok|partly|failed, "errors"}."""
    plan = get_plan(plan_id)
    if plan is None:
        raise KeyError(plan_id)
    now = now or time.time()
    _set(plan_id, last_status="running", last_run=now)
    vms = {str(v.get("id")): v for v in all_machines()}
    errors: dict[str, str] = {}
    locked = locked_reason(plan, pool_flags())  # asked once, before any machine: none is copied then
    for vm_id in plan.get("vms") or []:
        try:
            vm = vms.get(vm_id)
            if vm is None:
                raise PlanRefused("The machine no longer exists.")
            if locked:
                raise PlanRefused(locked)
            _machine_done(plan_id, vm, back_up_machine(plan, vm, call))
        except (OSError, RuntimeError, ValueError, LookupError) as e:  # LookupError: an answer missing a field
            errors[vm_id] = (str(e) if isinstance(e, PlanRefused) else plain_error(str(e), plan))[:300]
            _set_machine(plan_id, vm_id, last_error=errors[vm_id], last_try=now)
            logger.warning("[VM plans] %s: %s was not backed up: %s", plan.get("name"), vm_id, e)
    status = "ok" if not errors else ("failed" if len(errors) == len(plan.get("vms") or []) else "partly")
    fields: dict[str, Any] = {"last_status": status, "last_error": "; ".join(errors.values())[:500] or None}
    if status == "ok":
        fields["last_ok"] = time.time()
    _set(plan_id, **fields)
    _tell(plan, status, errors, vms)
    return {"status": status, "errors": errors}


def _machine_done(plan_id: str, vm: dict[str, Any], res: dict[str, Any]) -> None:
    vm_id = str(vm["id"])
    _set_machine(
        plan_id,
        vm_id,
        last_snapshot=res["snapshot"],
        last_ok=time.time(),
        last_error=None,
        how=res["how"],
        bytes=res["bytes"],
        source_pool=res["source_pool"],
        source_dataset=res["source_dataset"],
        no_freeze=res["how"] == "frozen_no_thaw",
    )
    vm_places.forget_kept(vm)  # the folder kept from its move: the copy holds the machine now
    _forget_replaced(vm)


def _forget_replaced(vm: dict[str, Any]) -> None:
    """Disks set aside by a restore over the machine: a good backup of the restored machine exists."""
    import shutil

    from backend.services import vm_qemu

    kept = str(vm.get("replaced_kept") or "")
    if not kept:
        return
    real = os.path.realpath(kept)
    home = vm_places.path_of(vm["id"])
    if os.path.dirname(real) == home and os.path.basename(real).startswith(".replaced-"):
        shutil.rmtree(real, ignore_errors=True)
    vm_qemu.save_fields(str(vm["id"]), {}, drop=("replaced_kept",))


def _tell(plan: dict[str, Any], status: str, errors: dict[str, str], vms: dict[str, Any]) -> None:
    """A failed run is sent (once a day per plan); a good one goes into the log only."""
    from backend.services.notifications import alert_text, send_notification

    name = str(plan.get("name") or plan.get("id"))
    try:
        if status == "ok":
            send_notification(
                f"Machine backup finished: {name}",
                f"Every machine of {name} was copied.",
                level="info",
                event_type="backup",
                text=alert_text("vm_plan_ok", name=name),
                deliver=False,
            )
            return
        what = "; ".join(f"{(vms.get(k) or {}).get('name') or k}: {v}" for k, v in errors.items())[:600]
        send_notification(
            f"Machine backup failed: {name}",
            what,
            level="warning",
            event_type="backup",
            dedup_key=f"vm-plan-{plan.get('id')}",
            text=alert_text("vm_plan_failed", name=name, error=what),
        )
    except (ImportError, OSError, ValueError, RuntimeError, TypeError):
        logger.debug("[VM plans] the alert was not sent", exc_info=True)


# ---- runs as jobs, on the schedule ----


def _start(plan_id: str, kind: str, title: str, work: Callable[[str], None], owner: str | None) -> dict[str, Any]:
    from backend.services.jobs import job_manager

    plan = get_plan(plan_id)
    if plan is None:
        raise KeyError(plan_id)
    with _LOCK:
        if plan_id in _RUNNING:
            raise PlanRefused("This plan is busy: a backup, test or restore of it is running.")
        _RUNNING.add(plan_id)
    name = str(plan.get("name") or plan_id)
    job = job_manager.register(
        kind, f"{title} {name}", owner=owner, title_id=f"jobs.t.{kind}", title_params={"name": name}
    )

    def run() -> None:
        try:
            work(job.id)
        except (OSError, RuntimeError, ValueError, KeyError) as e:
            logger.warning("[VM plans] %s of %s stopped: %s", kind, name, e)
            job_manager.finish(job.id, "error", str(e)[:300])
        finally:
            with _LOCK:
                _RUNNING.discard(plan_id)

    threading.Thread(target=run, daemon=True, name=f"{kind}-{plan_id}").start()
    return {"job_id": job.id, "plan_id": plan_id}


def run_async(plan_id: str, owner: str | None = None, scheduled: bool = False) -> dict[str, Any]:
    from backend.services.jobs import job_manager

    mismatch = target_mismatch(get_plan(plan_id) or {})
    if mismatch:  # a plan kept before the rule: its runs would only fail
        raise PlanRefused(mismatch)

    def work(job_id: str) -> None:
        res = run_plan(plan_id)
        job_manager.finish(
            job_id, "done" if res["status"] == "ok" else "error", "; ".join(res["errors"].values())[:300] or None
        )
        plan = get_plan(plan_id)
        if scheduled and plan and res["status"] != "failed" and test_due(plan, time.time()):
            try:
                test_plan(plan_id)
            except (OSError, RuntimeError, ValueError, KeyError) as e:
                logger.warning("[VM plans] the monthly test of %s was not made: %s", plan.get("name"), e)

    return _start(plan_id, "vm_plan", "Back up", work, owner)


def test_async(plan_id: str, owner: str | None = None) -> dict[str, Any]:
    from backend.services.jobs import job_manager

    def work(job_id: str) -> None:
        res = test_plan(plan_id)
        job_manager.update(job_id, detail=res.get("said") or "")
        job_manager.finish(
            job_id,
            "error" if res.get("result") == "failed" else "done",
            res.get("said") if res.get("result") == "failed" else None,
        )

    return _start(plan_id, "vm_plan_test", "Test", work, owner)


def _on_time(plan: dict[str, Any], interval: int, now: float) -> bool:
    if now - float(plan.get("last_run") or 0) < interval * 0.9:
        return False
    t = time.localtime(now)
    return t.tm_hour == int(plan.get("hour", 1)) and (interval != SCHEDULES["weekly"] or t.tm_wday == 6)


def due(plan: dict[str, Any], now: float) -> bool:
    """Whether a plan's scheduled run starts now: at its hour (weekly ones on Sundays), or later
    when it waited for sleeping drives (never woken for it, unless it is three intervals late)."""
    from backend.services import sleep_wait

    interval = SCHEDULES.get(str(plan.get("schedule") or ""))
    if not interval or not plan.get("enabled", True) or plan.get("id") in _RUNNING:
        return False
    key = f"vm_plan:{plan.get('id')}"
    if not (_on_time(plan, interval, now) or sleep_wait.waiting(key)):
        return False
    if target_mismatch(plan):  # its card says why; it is not run to fail each night
        return False
    paths = [vm_places.root()]
    if (plan.get("target") or {}).get("type") == "local":
        paths.append(sleep_wait.pool_path(str(plan["target"].get("pool") or "")))
    return not sleep_wait.hold(key, paths, plan.get("last_ok"), plan.get("created_at"), interval, now)


def run_due(now: float | None = None) -> list[str]:
    """Called every minute by the scheduler."""
    now = now or time.time()
    started = []
    for plan in list_plans():
        if due(plan, now):
            try:
                run_async(str(plan["id"]), scheduled=True)
                started.append(str(plan["id"]))
            except PlanRefused:
                continue
    return started


def overdue(now: float | None = None) -> list[dict[str, Any]]:
    """Plans whose last run failed or that have no good run within twice their interval (backup_watch)."""
    now = now or time.time()
    out = []
    for p in list_plans():
        interval = SCHEDULES.get(str(p.get("schedule") or ""))
        if not interval or not p.get("enabled", True):
            continue
        base = {"id": p.get("id"), "name": p.get("name"), "kind": "vm_plan"}
        if p.get("last_status") in ("failed", "partly"):
            out.append({**base, "why": "its last run failed"})
        elif now - max(float(p.get("last_ok") or 0), float(p.get("created_at") or now)) > 2 * interval:
            out.append({**base, "why": "it hasn't run lately"})
    return out


# ---- test starts ----


# skipped test starts in a row (memory short each night) before the household is told (A11-QA-16)
SKIPS_TOLD = 3


def _tested_at(last: dict[str, Any]) -> float:
    """When a copy was last really tested: a skipped start keeps the time of the test before it."""
    return float((last.get("tested_at") if last.get("result") == "skipped" else last.get("at")) or 0)


def test_due(plan: dict[str, Any], now: float) -> bool:
    """A month since the last real test; a skipped start is tried again the next night."""
    return plan.get("test", "monthly") == "monthly" and now - _tested_at(plan.get("last_test") or {}) >= TEST_EVERY


def _next_to_test(plan: dict[str, Any]) -> str:
    """The machine of the plan with a copy whose test is oldest."""
    ms = plan.get("machines") or {}
    ready = [v for v in plan.get("vms") or [] if (ms.get(v) or {}).get("last_snapshot")]
    if not ready:
        raise PlanRefused("No machine of this plan has a copy to test yet.")
    return min(ready, key=lambda v: float((ms.get(v) or {}).get("last_test_at") or 0))


def shot_path(plan_id: str) -> str:
    return os.path.join(SHOTS_DIR, f"{plan_id}.png")


def test_plan(plan_id: str) -> dict[str, Any]:
    """One machine's newest copy tested: started hidden on this NAS for a copy here, checked
    without reading its data for a copy on another NAS. {"result": passed|failed|skipped, "said"}."""
    from backend.services import vm_backup_test

    plan = get_plan(plan_id)
    if plan is None:
        raise KeyError(plan_id)
    vm_id = _next_to_test(plan)
    m = plan["machines"][vm_id]
    job = job_for(plan, vm_id)
    vm = next((v for v in all_machines() if v.get("id") == vm_id), {"id": vm_id, "name": vm_id})
    if plan["target"]["type"] == "local":
        os.makedirs(SHOTS_DIR, exist_ok=True)
        res = vm_backup_test.start_copy(job, str(m["last_snapshot"]), vm, shot_path(plan_id), repl)
        how = "start"
    else:
        res = vm_backup_test.check_copy(job, str(m["last_snapshot"]), repl)
        how = "integrity"
    now = time.time()
    record = {"at": now, "vm_id": vm_id, "vm_name": vm.get("name") or vm_id, "how": how, **res}
    record["shot"] = how == "start" and os.path.exists(shot_path(plan_id)) and res.get("result") == "passed"
    if res.get("result") == "skipped":  # nothing was tested: due again the next night, told on the third
        last = plan.get("last_test") or {}
        record["tested_at"] = _tested_at(last)
        record["skips"] = int(last.get("skips") or 0) + 1 if last.get("result") == "skipped" else 1
        _set(plan_id, last_test=record)
        if record["skips"] == SKIPS_TOLD:
            _tell_test(plan, record)
        return record
    _set(plan_id, last_test=record)
    _set_machine(plan_id, vm_id, last_test_at=now)
    if res.get("result") == "failed":
        _tell_test(plan, record)
    return record


def _tell_test(plan: dict[str, Any], record: dict[str, Any]) -> None:
    from backend.services.notifications import alert_text, send_notification

    name = str(plan.get("name") or plan.get("id"))
    try:
        send_notification(
            f"Test start of a machine backup failed: {name}",
            f"{record.get('vm_name')}: {record.get('said')}",
            level="warning",
            event_type="backup",
            dedup_key=f"vm-plan-test-{plan.get('id')}",
            text=alert_text("vm_plan_test_failed", name=name, machine=record.get("vm_name"), error=record.get("said")),
        )
    except (ImportError, OSError, ValueError, RuntimeError, TypeError):
        logger.debug("[VM plans] the test alert was not sent", exc_info=True)


# ---- copies and restores ----


def copies(plan_id: str, vm_id: str) -> list[dict[str, Any]]:
    """The machine's copies on the plan's target, newest first, with when each was made."""
    from backend.services import restore_pins

    plan = get_plan(plan_id)
    if plan is None:
        raise KeyError(plan_id)
    m = (plan.get("machines") or {}).get(vm_id) or {}
    if m.get("job_id") and not m.get("last_snapshot"):  # never copied: its target holds nothing yet
        return []
    names = list(repl("replication.copies", job_for(plan, vm_id)) or [])
    return [{"snapshot": n, "at": restore_pins.stamp_time(n, utc=False)} for n in names]


def restore_async(
    plan_id: str, vm_id: str, snapshot: str, as_new: bool, name: str | None, owner: str | None = None
) -> dict[str, Any]:
    from backend.services import vm_backup_test
    from backend.services.jobs import job_manager

    def work(job_id: str) -> None:
        plan = get_plan(plan_id)
        if plan is None:
            raise KeyError(plan_id)
        res = vm_backup_test.restore_copy(plan, job_for(plan, vm_id), vm_id, snapshot, as_new, name, repl)
        job_manager.update(job_id, detail=str(res.get("vm_name") or ""))
        job_manager.finish(job_id)

    return _start(plan_id, "vm_plan_restore", "Restore from", work, owner)


# ---- what the page shows ----


def view(
    plan: dict[str, Any],
    vms: dict[str, dict[str, Any]] | None = None,
    pools: dict[str, dict[str, bool]] | None = None,
) -> dict[str, Any]:
    vms = vms if vms is not None else {str(v.get("id")): v for v in all_machines()}
    machines = []
    for vm_id in plan.get("vms") or []:
        m = (plan.get("machines") or {}).get(vm_id) or {}
        vm = vms.get(vm_id)
        machines.append(
            {
                "id": vm_id,
                "name": (vm or {}).get("name") or vm_id,
                "exists": vm is not None,
                "problems": machine_problems(vm) if vm else [],
                **{k: m.get(k) for k in ("last_ok", "last_error", "how", "bytes", "last_snapshot", "no_freeze")},
            }
        )
    out = {k: v for k, v in plan.items() if k != "machines"}
    mismatch = target_mismatch(plan)
    out.update(
        machines=machines,
        running=plan.get("id") in _RUNNING,
        notes=[mismatch, *notes(plan, pools)] if mismatch else notes(plan, pools),
    )
    return out


def targets() -> dict[str, Any]:
    """What a plan can copy to: the other pools here of the machines' pool's kind (ZFS or btrfs),
    and the other NASes the replication jobs reach (to pick again)."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services.replication_engine import get_replication_engine

    here = source_pool_of_machines()
    pools = []
    try:
        listed = get_storage_platform().list_pools()
        # the machines' copies go only to a pool of their own pool's kind (ZFS to ZFS, btrfs to btrfs)
        kind = next((p.fs_type for p in listed if str(p.id) == here), "")
        for p in listed:
            if p.fs_type in ("zfs", "btrfs") and str(p.id) != here and p.fs_type == (kind or p.fs_type):
                pools.append({"id": str(p.id), "name": str(p.name or p.id), "fs": p.fs_type})
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[VM plans] pools unreadable", exc_info=True)
    seen, remotes = set(), []
    for j in get_replication_engine().list_jobs():
        key = (j.get("target_host"), int(j.get("target_port") or 22), j.get("target_user"), j.get("target_pool"))
        if j.get("target_type", "local") != "local" and key not in seen:
            seen.add(key)
            remotes.append({"host": key[0], "port": key[1], "user": key[2], "pool": key[3]})
    return {"pools": pools, "remotes": remotes, "machines_pool": here}


def availability() -> tuple[bool, str]:
    """Whether plans can run here, and why not."""
    from backend.services import replication_engine

    if not vm_places.managed():
        return False, "Scheduled machine backups need Kiboto OS with a ZFS or btrfs pool."
    return replication_engine.availability()
