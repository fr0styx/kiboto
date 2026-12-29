"""More background work in the Jobs centre (NJOB-2): Docker clean-up, AI model and VM installer
downloads, drive self-tests and storage checks.

Each is read from where that work already keeps its progress; nothing here starts, wakes or asks a
disk anything. Imported by the Jobs API, which adds these sources to the list.
"""

import time
from typing import Any

from backend.services.jobs import PAUSERS, SOURCES, Job

_PRUNE = {"running": "running", "done": "done", "done_with_errors": "done", "cancelled": "cancelled"}
_MODEL = {
    "starting": "running",
    "downloading": "running",
    "verifying": "running",
    "done": "done",
    "failed": "error",
    "cancelled": "cancelled",
}
_ISO = {"downloading": "running", "completed": "done", "cancelled": "cancelled"}


def _docker_cleanup() -> list[Job]:
    from backend.services import docker_cleanup

    j = docker_cleanup.get_prune_job()
    if not j:
        return []
    status = _PRUNE.get(str(j.get("state")), "error")
    detail = " · ".join(x for x in (str(j.get("message") or ""), f"{j.get('freed_human') or '0 B'} freed") if x)
    if j.get("errors"):
        detail += f" · {len(j['errors'])} could not be removed"
    return [
        Job(
            id=f"prune:{j['id']}",
            kind="docker_cleanup",
            title="Cleaning up Docker",
            title_id="jobs.t.docker_cleanup",
            status=status,
            percent=j.get("percent"),
            detail=detail,
            started_at=j.get("started_at"),
            finished_at=j.get("finished_at"),
            can_cancel=status == "running",
        )
    ]


def _cancel_prune(job_id: str) -> bool:
    from backend.services import docker_cleanup

    return docker_cleanup.cancel_prune_job(job_id)


def _model_downloads() -> list[Job]:
    from backend.services import model_installer

    out = []
    for j in model_installer.list_jobs():
        status = _MODEL.get(str(j.get("state")), "running")
        total, done = int(j.get("total_bytes") or 0), int(j.get("completed_bytes") or 0)
        size = f" · {done / 1e9:.1f} of {total / 1e9:.1f} GB" if total else ""
        said = j.get("status") or ""  # the model server's own words for its step
        out.append(
            Job(
                id=f"model:{j['id']}",
                kind="model_download",
                title=f"Downloading the AI model {j.get('model')}",
                title_id="jobs.t.model",
                title_params={"model": j.get("model") or ""},
                status=status,
                owner=j.get("requested_by") or None,
                percent=j.get("percent"),
                detail=f"{said}{size}",
                # the sizes in the reader's number format (A11-UX-5)
                detail_id="jobs.d.model_size" if total else "",
                detail_params={"step": said, "done_bytes": done, "all_bytes": total} if total else {},
                started_at=j.get("started_at"),
                finished_at=j.get("finished_at"),
                error=j.get("error") or None,
                can_cancel=status == "running",
            )
        )
    return out


def _cancel_model(job_id: str) -> bool:
    from backend.services import model_installer

    return model_installer.cancel_job(job_id)


def _iso_downloads() -> list[Job]:
    from backend.services import vm_store

    out = []
    for t in list(vm_store._DOWNLOAD_TASKS.values()):
        status = _ISO.get(str(t.get("status")), "error")
        speed = t.get("speed_mb_s")
        out.append(
            Job(
                id=f"iso:{t['task_id']}",
                kind="vm_download",
                title=f"Downloading {t.get('name')}",
                title_id="jobs.t.iso",
                title_params={"name": t.get("name") or ""},
                status=status,
                percent=t.get("progress_pct"),
                detail=f"{speed} MB/s" if status == "running" and speed else "",
                detail_id="jobs.d.speed" if status == "running" and speed else "",
                detail_params={"speed": round(float(speed), 1)} if status == "running" and speed else {},
                started_at=t.get("started_at"),
                finished_at=None if status == "running" else time.time(),  # kept as first seen
                error=t.get("error") or None,
                can_cancel=status == "running",
            )
        )
    return out


def _cancel_iso(task_id: str) -> bool:
    from backend.services import vm_store

    if (vm_store._DOWNLOAD_TASKS.get(task_id) or {}).get("status") != "downloading":
        return False
    vm_store._ABORT_DOWNLOAD_TASKS.add(task_id)
    return True


SMART_TITLE = {"short": "jobs.t.smart_short", "long": "jobs.t.smart_long"}


def _smart_tests() -> list[Job]:
    """Drive self-tests while the drive runs them; the SMART poller updates how far they are."""
    from backend.state import Z_STATE

    out = []
    for dev, t in Z_STATE.smart.snapshot("active_tests").items():
        disk = f"{t.get('model') or 'disk'} ({dev})"
        test = str(t.get("test_type") or "")
        mins = t.get("expected_minutes")
        out.append(
            Job(
                id=f"smart:{dev}",
                kind="smart_test",
                title=f"SMART {test} test on {disk}",
                # "short" and "long" are words of the title, not values put into it (A11-UX-5)
                title_id=SMART_TITLE.get(test, "jobs.t.smart_test"),
                title_params={"test": test, "disk": disk},
                percent=t.get("last_pct"),
                detail=f"About {mins} minutes in all" if mins else "",
                detail_id="jobs.d.smart_minutes" if mins else "",
                detail_params={"mins": mins} if mins else {},
                started_at=t.get("start_time"),
            )
        )
    return out


def _unraid_checks() -> list[Job]:
    from backend.hardware.unraid import read_unraid_status

    st = read_unraid_status() or {}
    out = []
    pc = st.get("parity_check") or {}
    n_err, fixing = int(pc.get("errors") or 0), bool(pc.get("correcting"))
    if pc.get("active") or pc.get("paused"):
        out.append(
            Job(
                id="storage:parity",
                kind="storage_check",
                title="Parity check",
                title_id="jobs.t.parity",
                status="paused" if pc.get("paused") else "running",
                percent=pc.get("progress_pct"),
                detail=f"{n_err} {'error' if n_err == 1 else 'errors'} {'corrected' if fixing else 'found'} so far",
                detail_id="jobs.d.parity_corrected" if fixing else "jobs.d.parity_found",
                detail_params={"n": n_err},
            )
        )
    mv = st.get("mover") or {}
    if mv.get("active"):
        total, left = int(mv.get("total_files") or 0), int(mv.get("remain_files") or 0)
        out.append(
            Job(
                id="storage:mover",
                kind="mover",
                title="Moving files between the cache and the array",
                title_id="jobs.t.mover",
                percent=100.0 * max(0, total - left) / total if total else None,
                detail=f"{left:,} files left" if total else "",
                detail_id="jobs.d.files_left" if total else "",
                detail_params={"left": left} if total else {},
            )
        )
    return out


# "unread": a pool did not answer, so that no job is shown does not say none runs (night_look asks)
_POOL_CHECKS: dict[str, Any] = {"at": 0.0, "jobs": [], "unread": False}
POOL_CHECKS_CACHE_SECS = 5.0


def _zfs_blocks(text: str) -> dict[str, str]:
    """`zpool status` of every pool, split into each pool's own part."""
    blocks: dict[str, str] = {}
    name = ""
    for line in (text or "").splitlines():
        head = line.strip()
        if head.startswith("pool:"):
            name = head.split(":", 1)[1].strip()
            blocks[name] = ""
        if name:
            blocks[name] += line + "\n"
    return blocks


def _check_job(pool: str, scan: dict[str, Any], pausable: bool = False) -> Job:
    secs = scan.get("seconds_left")
    resilver = scan.get("kind") == "resilver"
    return Job(
        id=f"storage:check:{pool}",
        kind="storage_check",
        title=f"Rebuilding {pool}" if resilver else f"Checking {pool} for errors",
        title_id="jobs.t.resilver_pool" if resilver else "jobs.t.scrub_pool",
        title_params={"pool": pool},
        status="paused" if scan.get("state") == "paused" else "running",
        can_pause=pausable and not resilver,  # a rebuild is never paused: the pool waits for it
        percent=scan.get("percent"),
        detail=f"About {max(1, round(secs / 60))} minutes left" if secs else "",
        detail_id="jobs.d.minutes_left" if secs else "",
        detail_params={"n": max(1, round(secs / 60))} if secs else {},
    )


def _balance_job(row: dict[str, Any]) -> Job | None:
    """A btrfs pool spreading its files over its drives (after "Add a drive", or a balance started
    in Storage), as the kernel says it. btrfs keeps no percent there, and Kiboto has no pause for a
    balance: it runs until it has finished, or is cancelled in Storage."""
    from backend.hardware.pal import pool_grow

    state = pool_grow.balance_state(str(row.get("uuid") or ""))
    if not state:
        return None
    pool = str(row["name"])
    return Job(
        id=f"storage:balance:{pool}",
        kind="storage_check",
        title=f"Spreading files over the drives of {pool}",
        title_id="jobs.t.balance_pool",
        title_params={"pool": pool},
        status="paused" if state == "balance paused" else "running",
        detail="The pool stays in use; keep the server on until it has finished",
        detail_id="jobs.d.balance",
    )


def _pool_checks(adapter: Any, now: float | None = None) -> list[Job]:
    """Each ZFS pool's running scrub or resilver, with how far it is, and each btrfs pool's scrub
    on Kiboto OS. `zpool status` reads no disk; the answer is kept a few seconds, as the Jobs centre polls."""
    from backend.hardware.pal.scrub_parse import parse_zpool_scan

    now = time.time() if now is None else now
    if now - _POOL_CHECKS["at"] < POOL_CHECKS_CACHE_SECS:
        return list(_POOL_CHECKS["jobs"])
    jobs: list[Job] = []
    pausable = bool(getattr(adapter, "SCRUB_PAUSE", False))
    run = getattr(adapter, "_run_cmd", None)  # a platform that runs no commands of its own has no pools to ask
    code, out, err = run(["zpool", "status"]) if run else (127, "", "")
    # not installed, or not loaded: then there is no pool that could be at work
    unread = code not in (0, 127) and "ZFS modules" not in f"{out} {err}"
    for pool, block in (_zfs_blocks(out) if code == 0 else {}).items():
        scan = parse_zpool_scan(block)
        if scan and scan.get("state") in ("running", "paused"):
            jobs.append(_check_job(pool, scan, pausable))
    from backend.hardware.pal import pool_registry
    from backend.services import scrub_pause

    held = scrub_pause.held()
    for row in pool_registry.load():
        if row.get("fs_type") != "btrfs" or row.get("ejected"):
            continue
        spreading = _balance_job(row)
        if spreading is not None:
            jobs.append(spreading)
            continue
        if not hasattr(adapter, "scrub_result_of"):
            continue
        try:
            scan = adapter.scrub_result_of(row["name"]) or {}
        except (OSError, ValueError, RuntimeError):
            unread = True
            continue
        if scan.get("state") == "running":
            jobs.append(_check_job(str(row["name"]), scan, pausable))
        elif row["name"] in held and scan.get("state") in scrub_pause.BTRFS_STOPPED:
            # btrfs pauses a scrub by cancelling it: one paused from Jobs shows as paused, with Resume
            jobs.append(_check_job(str(row["name"]), {**scan, "state": "paused"}, pausable))
    _POOL_CHECKS.update(at=now, jobs=jobs, unread=unread)
    return list(jobs)


def _storage_checks() -> list[Job]:
    """A parity check or the mover on Unraid, and on every system each pool's scrub or resilver
    with how far it is; a balance or other check without a pool of its own as one line (the
    platform keeps that answer for 10 s)."""
    from backend.hardware.pal.base import PlatformType
    from backend.hardware.pal_storage import get_storage_platform

    adapter = get_storage_platform()
    if adapter.get_platform_type() == PlatformType.UNRAID:
        return _unraid_checks()  # Unraid runs its pools' checks, and the container cannot reach ZFS
    checks = _pool_checks(adapter)
    if checks or not adapter.is_storage_busy():
        return checks
    return [
        Job(
            id="storage:check",
            kind="storage_check",
            title="Checking a storage pool for errors",
            title_id="jobs.t.scrub",
        )
    ]


def _faces() -> list[Job]:
    """People in photos reading faces (jobscv-b: with Pause); only while it runs, nothing is loaded to look."""
    from backend.services import photo_faces

    if not photo_faces.running():
        return []
    return [
        Job(
            id="faces:read",
            kind="faces",
            title="Finding faces in photos for People",
            title_id="jobs.w.faces",
            status="paused" if photo_faces.HELD.is_set() else "running",
            can_pause=True,
        )
    ]


def _pause_faces(_id: str, on: bool) -> bool:
    from backend.services import photo_faces

    return photo_faces.hold(on)


def _media_pools() -> list[Job]:
    """Media pools' SnapRAID runs (mkt-v): a sync, scrub or rebuild with its percent, or a held sync."""
    from backend.services import snapraid_pools

    return snapraid_pools.jobs()


def _pause_check(job_id: str, on: bool) -> bool:
    """storage:check:<pool>'s scrub, paused or resumed where its file system keeps the place."""
    from backend.services import scrub_pause

    kind, _, pool = job_id.partition(":")
    return kind == "check" and bool(pool) and scrub_pause.pause(pool, on)


def _zfs_add() -> list[Job]:
    """ZFS being added on Kiboto OS (ADR 0027), from the record its unit writes."""
    from backend.services import zfs_add

    return zfs_add.jobs()


SOURCES.update(
    {
        "prune": (_docker_cleanup, _cancel_prune),
        "model": (_model_downloads, _cancel_model),
        "iso": (_iso_downloads, _cancel_iso),
        "smart": (_smart_tests, None),
        "storage": (_storage_checks, None),
        "faces": (_faces, None),
        "media": (_media_pools, None),
        "zfs": (_zfs_add, None),
    }
)
PAUSERS.update(
    {
        "storage": (_pause_check, ("storage:admin",)),  # the scopes of Storage's own scrub button
        "faces": (_pause_faces, ()),
    }
)
