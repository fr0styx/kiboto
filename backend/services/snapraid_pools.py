"""Media pools (mkt-v), the web process's side: what the page shows and what runs at night.

A media pool is drives of any size, each with a file system of its own, shown as one folder (mergerfs),
and one or two safety drives on which SnapRAID keeps what it needs to rebuild any one drive (two with a
second safety drive). Kiboto OS only; the host door makes and changes it (snapraid_pool_door.py).

Each night at the household's time (03:00 unless changed) a sync brings the safety copy up to date;
before it, `snapraid diff` counts what would be removed, and a sync that would remove more than 50
files or 5 % of them is HELD (snapraid_runner.held) and the administrators are told: someone chooses
"Sync anyway" or "Look first". Once a week, right after a good sync, a scrub checks a small share of
the safety copy. Both show in Jobs with SnapRAID's own progress. Nothing here asks a drive anything:
what the page shows is read from the door's record and the state the runs write.

"Remove pool" (mkt-v2) takes a pool apart and keeps every file: each drive can then be mounted alone.
It is refused while a run is under way or while shared folders use the pool, naming them."""

from __future__ import annotations

import os
import time
from typing import Any

from backend import config, door, runtime
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.hardware.pal import media_pool_rules as mr

DEFAULT_AT = "03:00"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DEFAULT_SCRUB_DAY = "sun"
STALE_SECS = 600  # a run whose state has not moved for this long has stopped (the machine restarted)
SHOWN_DONE_SECS = 3600  # a finished run stays in Jobs this long, so its end is seen
NOT_HERE = "Media pools are available on Kiboto OS."


class NotNow(ValueError):
    """Something a media pool cannot do now, said in plain words."""


def available() -> bool:
    """Media pools are made on Kiboto OS only (the door, mount units and SnapRAID are there)."""
    return runtime.managed_host()


# --- settings the household chooses ------------------------------------------------------------------
def _file() -> str:
    return os.path.join(config.DATA_DIR, "media_pools.json")


def _saved() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def schedule(name: str) -> dict[str, str]:
    row = _saved().get(name) or {}
    at, day = str(row.get("sync_at") or DEFAULT_AT), str(row.get("scrub_day") or DEFAULT_SCRUB_DAY)
    return {"sync_at": at, "scrub_day": day if day in DAYS else DEFAULT_SCRUB_DAY}


def _valid_time(at: str) -> bool:
    parts = at.split(":") if isinstance(at, str) else []
    return (
        len(parts) == 2
        and all(p.isdigit() and len(p) == 2 for p in parts)
        and int(parts[0]) < 24
        and int(parts[1]) < 60
    )


def set_schedule(name: str, sync_at: str, scrub_day: str) -> dict[str, str]:
    if mr.find(name) is None:
        raise LookupError("There is no media pool of that name.")
    if not _valid_time(sync_at) or scrub_day not in DAYS:
        raise NotNow("The time is HH:MM and the day mon to sun.")
    _note(name, sync_at=sync_at, scrub_day=scrub_day)
    return schedule(name)


def _note(name: str, **fields: Any) -> None:
    with locked_json(_file()):
        data = _saved()
        data[name] = {**(data.get(name) or {}), **fields}
        atomic_write_json(_file(), data)


# --- what the runs wrote ---------------------------------------------------------------------------------
def state(name: str, state_dir: str = "") -> dict[str, Any]:
    """A pool's run state as the runner wrote it; a run that stopped answering reads as stopped."""
    from backend.services import snapraid_runner

    root = os.path.realpath(state_dir or mr.STATE_DIR)
    path = mr.state_path(name, root)
    if not path or not path.startswith(root + os.sep):  # read only inside the state folder
        return {}
    got = snapraid_runner.read_state(path)
    if got.get("status") == "running" and time.time() - float(got.get("beat_at") or 0) > STALE_SECS:
        got = {**got, "status": "error", "reason": "stopped"}
    return got


def _device(uuid: str) -> str:
    """The drive's kernel name now (names move between starts; the file system's id does not). The
    media pool's drives carry their file system on the whole drive, so the id names the drive."""
    if not uuid or "/" in uuid or uuid.startswith("."):
        return ""
    link = os.path.join("/dev/disk/by-uuid", uuid)
    name = os.path.basename(os.path.realpath(link)) if os.path.exists(link) else ""
    return name if mr.dev_ok(name) else ""


def _health(dev: str, now: float) -> str:
    """Drive Health's last verdict for the drive (ok, watch, soon, now), "" when none is recent."""
    from backend.services.status_summary import VERDICT_MAX_AGE
    from backend.state import Z_STATE

    v = Z_STATE.smart.snapshot("verdicts").get(dev) or {}
    if not v or now - float(v.get("ts") or 0) >= VERDICT_MAX_AGE:
        return ""
    return str(v.get("verdict") or "")


def status(row: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """One media pool as the page shows it: its drives, when the safety copy last matched the files,
    how many files are not protected yet, the safety drives' health, the scrub's age, a run under way
    and a held sync."""
    now = now or time.time()
    name = row["name"]
    st = state(name)
    drives = []
    for d in row["drives"]:
        dev = _device(str(d.get("uuid") or ""))
        where = mr.slot_mount(name, d["slot"])
        drives.append(
            {
                "slot": d["slot"],
                "role": "data" if d["slot"].startswith("d") else "parity",
                "device": dev,
                "size_bytes": int(d.get("size_bytes") or 0),
                "mounted": os.path.ismount(where),
                "health": _health(dev, now) if dev else "",
                "fs": str(d.get("fs") or "ext4"),
            }
        )
    last_diff = st.get("last_diff") if isinstance(st.get("last_diff"), dict) else {}
    run = None
    if st.get("status") in ("running", "error", "done") and st.get("started_at"):
        run = {
            k: st.get(k)
            for k in ("action", "status", "phase", "percent", "eta_s", "started_at", "finished_at", "reason")
        }
    held = None
    if st.get("status") == "held":
        got = st.get("counts")
        counts: dict[str, Any] = got if isinstance(got, dict) else {}
        held = {"at": st.get("finished_at"), "removed": int(counts.get("removed", 0)), "counts": counts}
    return {
        "name": name,
        "fs": str(row.get("fs") or "ext4"),
        "mountpoint": row["mount"],
        "mounted": os.path.ismount(row["mount"]),
        "drives": drives,
        "space_bytes": mr.space([(d["slot"], d["size_bytes"]) for d in drives if d["role"] == "data"]),
        "last_sync_ok_at": st.get("last_sync_ok_at"),
        "not_protected": int(last_diff.get("changed", 0)) if last_diff else None,
        "looked_at": last_diff.get("at") if last_diff else None,
        "last_scrub_at": st.get("last_scrub_at"),
        "run": run,
        "held": held,
        "schedule": schedule(name),
    }


def pools() -> list[dict[str, Any]]:
    return [status(r) for r in mr.records()] if available() else []


# --- planning and making ---------------------------------------------------------------------------------
def plan(data: list[str], parity: list[str]) -> dict[str, Any]:
    """What the sheet says before anything is made: the space, and what is wrong with the drives (the
    door checks all of it again)."""
    from backend.services import snapraid_pool_door

    listed = snapraid_pool_door.listed_drives()
    unknown = [d for d in data + parity if d not in listed]
    problems = [f"{d}: not a drive this machine lists for pools now." for d in unknown]
    known = [d for d in data if d in listed], [p for p in parity if p in listed]
    problems += mr.check_plan([(d, listed[d]) for d in known[0]], [(p, listed[p]) for p in known[1]])
    return {
        "ok": not problems,
        "problems": problems,
        "space_bytes": mr.space([(d, listed[d]) for d in known[0]]),
        "second_safety_allowed": len(data) >= mr.TWO_SAFETY_FROM,
        "available": available(),
    }


def create(name: str, data: list[str], parity: list[str], fs: str = "ext4") -> dict[str, Any]:
    from backend.services import snapraid_pool_door

    if not available():
        raise NotNow(NOT_HERE)
    made = door.via("media_pool.create", snapraid_pool_door.create_here, name=name, data=data, parity=parity, fs=fs)
    _note(name, sync_at=DEFAULT_AT, scrub_day=DEFAULT_SCRUB_DAY)
    return made


def run(name: str, action: str, force: bool = False) -> dict[str, Any]:
    """Starts a sync ("Protect now"), a look for changes (diff) or a scrub now."""
    from backend.services import snapraid_pool_door

    if not available():
        raise NotNow(NOT_HERE)
    if action not in ("sync", "diff", "scrub"):
        raise NotNow("A media pool runs sync, diff or scrub from here.")
    if mr.find(name) is None:
        raise LookupError("There is no media pool of that name.")
    return door.via("media_pool.run", snapraid_pool_door.run_here, name=name, action=action, disk="", force=force)


def replace(name: str, slot: str, disk: str) -> dict[str, Any]:
    from backend.services import snapraid_pool_door

    if not available():
        raise NotNow(NOT_HERE)
    if mr.find(name) is None:
        raise LookupError("There is no media pool of that name.")
    return door.via("media_pool.replace", snapraid_pool_door.replace_here, name=name, slot=slot, disk=disk)


def _shares_on(mount: str) -> list[str]:
    """The shared folders inside a media pool's folder, by name (as Storage's erase plan finds them)."""
    from backend.hardware.pal_storage import get_storage_platform

    root = os.path.normpath(mount)
    return sorted(
        str(sh.name)
        for sh in get_storage_platform().list_shares()
        if os.path.normpath(str(sh.mountpoint or "/")) == root
        or os.path.normpath(str(sh.mountpoint or "/")).startswith(root + os.sep)
    )


def remove(name: str) -> dict[str, Any]:
    """Remove pool, files kept: refused while a run is under way or while shared folders use the pool
    (named); the door then takes it apart (snapraid_pool_door.remove_here) and Kiboto forgets its
    schedule. Nothing on the drives is erased."""
    from backend.services import snapraid_pool_door

    if not available():
        raise NotNow(NOT_HERE)
    row = mr.find(name)
    if row is None:
        raise LookupError("There is no media pool of that name.")
    if state(name).get("status") == "running":
        raise NotNow("A run of this pool is under way: wait until it has finished, then remove the pool.")
    shares = _shares_on(row["mount"])
    if shares:
        raise NotNow(
            f"Shared folders still use {name}: {', '.join(shares)}. Remove them or move them to another pool first."
        )
    done = door.via("media_pool.remove", snapraid_pool_door.remove_here, name=name)
    with locked_json(_file()):
        data = _saved()
        if data.pop(name, None) is not None:
            atomic_write_json(_file(), data)
    return done


def look(name: str) -> dict[str, Any]:
    """ "Look first" on a held sync: what would be removed (the first files of it), and the hold stays.
    The administrators are not told again about this hold."""
    if mr.find(name) is None:
        raise LookupError("There is no media pool of that name.")
    st = state(name)
    if st.get("status") != "held":
        raise NotNow("No sync of this pool is held.")
    _note(name, looked=st.get("started_at"))
    got = st.get("removed")
    removed: list[Any] = got if isinstance(got, list) else []
    return {"counts": st.get("counts") or {}, "removed": [str(x) for x in removed], "at": st.get("finished_at")}


# --- at night -------------------------------------------------------------------------------------------
def _tell(name: str, st: dict[str, Any], send: Any) -> None:
    """One message to the administrators for a held sync and one for a run that failed."""
    saved = _saved().get(name) or {}
    run_id = st.get("started_at")
    if st.get("status") == "held" and saved.get("told") != run_id and saved.get("looked") != run_id:
        removed = int((st.get("counts") or {}).get("removed", 0))
        send(
            f"Media pool {name}: nightly protection held",
            f"{removed} files of {name} would be removed from the safety copy at once, so the sync waits. "
            "Open Storage and choose Sync anyway or Look first.",
            level="warning",
            event_type="storage",
            dedup_key=f"media-held-{name}-{run_id}",
            text={"kind": "media_held", "params": {"pool": name}},
        )
        _note(name, told=run_id)
    elif st.get("status") == "error" and saved.get("told") != run_id:
        send(
            f"Media pool {name}: {st.get('action') or 'a run'} did not finish",
            f"SnapRAID's {st.get('action') or 'run'} of {name} stopped ({st.get('reason') or 'failed'}). "
            "Open Storage to see the pool's drives.",
            level="warning",
            event_type="storage",
            dedup_key=f"media-failed-{name}-{run_id}",
            text={"kind": "media_failed", "params": {"pool": name}},
        )
        _note(name, told=run_id)


def _due(name: str, st: dict[str, Any], now: float) -> str:
    """What the pool runs now, if anything: the nightly sync at its time, and once a week (on the
    household's day) a scrub right after that night's sync went well."""
    from backend import timing

    when, saved = schedule(name), _saved().get(name) or {}
    if st.get("status") == "running":
        return ""
    day = timing.day_of(when["sync_at"], now)
    if day and saved.get("synced_day") != day:
        _note(name, synced_day=day)
        return "sync"
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    if (
        DAYS[time.localtime(now).tm_wday] == when["scrub_day"]
        and saved.get("synced_day") == today
        and st.get("action") == "sync"
        and st.get("status") == "done"
        and saved.get("scrubbed_day") != today
    ):
        _note(name, scrubbed_day=today)
        return "scrub"
    return ""


def tick(now: float | None = None, send: Any = None) -> list[str]:
    """From the scheduler every minute: tells the administrators of held and failed runs, and starts
    what is due. Returns "<pool>:<action>" for each run started."""
    if not available():
        return []
    now = now or time.time()
    if send is None:
        from backend.services.notifications import send_notification as send
    started = []
    for row in mr.records():
        name = row["name"]
        st = state(name)
        _tell(name, st, send)
        action = _due(name, st, now)
        if not action:
            continue
        try:
            done = run(name, action)
        except (OSError, ValueError, RuntimeError, LookupError, door.DoorError) as e:
            logger.warning("[Media pool] %s: the %s did not start: %s", name, action, e)
            continue
        if done.get("started"):
            started.append(f"{name}:{action}")
    return started


# --- Jobs -----------------------------------------------------------------------------------------------
TITLES = {
    "sync": ("Protecting the files of {pool}", "jobs.t.media_sync"),
    "diff": ("Looking for changed files in {pool}", "jobs.t.media_diff"),
    "scrub": ("Checking the safety copy of {pool}", "jobs.t.media_scrub"),
    "fix": ("Rebuilding a drive of {pool}", "jobs.t.media_fix"),
}


def jobs(now: float | None = None) -> list[Any]:
    """Each media pool's run in the Jobs centre: running with SnapRAID's percent, held (waiting for an
    administrator), or ended within the last hour."""
    from backend.services.jobs import Job

    if not available():
        return []
    now = now or time.time()
    out = []
    for row in mr.records():
        name = row["name"]
        st = state(name)
        action, status = str(st.get("action") or ""), str(st.get("status") or "")
        if action not in TITLES or not st.get("started_at"):
            continue
        ended = float(st.get("finished_at") or 0)
        if status in ("done", "error") and now - ended > SHOWN_DONE_SECS:
            continue
        title, title_id = TITLES[action]
        job = Job(
            id=f"media:{name}",
            kind="storage_check",
            title=title.format(pool=name),
            title_id=title_id,
            title_params={"pool": name},
            status={"running": "running", "done": "done", "held": "paused"}.get(status, "error"),
            percent=st.get("percent") if status == "running" else None,
            started_at=st.get("started_at"),
            finished_at=ended or None,
            error=str(st.get("reason") or "failed") if status == "error" else None,
        )
        if status == "held":
            removed = int((st.get("counts") or {}).get("removed", 0))
            job.detail = f"Waiting for an administrator · files it would remove: {removed}"
            job.detail_id, job.detail_params = "jobs.d.media_held", {"removed": removed}
        out.append(job)
    return out
