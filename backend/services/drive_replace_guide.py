"""What "Replace this drive" shows for one drive: which bay it is in, which pool it belongs to and
what that pool's copies mean for the files right now, whether an empty drive is there to take its
place, and the replacement under way. The steps themselves are the ones Kiboto already has: where
Kiboto runs the pools, the pool's own "Replace a drive" (drive_replace.plan, through the host door
where it runs); beside Unraid, TrueNAS and the like, that system's steps (the page's drive guide).

Only records are read (the pool list, the bay map, the last verdict): no drive is woken."""

import os
import time
from typing import Any

from backend.config import logger
from backend.services import drive_check, drive_write_pass
from backend.state import Z_STATE

# how many drives each layout can lose and keep every file (a ZFS mirror counted as two-way: the
# pool list does not say how wide each mirror is, so this errs on the careful side)
CAN_LOSE = {
    "mirror": 1,
    "raid1": 1,
    "raid1c3": 2,
    "raid1c4": 3,
    "raid10": 1,
    "raid4": 1,
    "raid5": 1,
    "raid6": 2,
    "raidz1": 1,
    "raidz2": 2,
    "raidz3": 3,
}
FINE = {"OK", "ONLINE", "STANDBY", "HEALTHY", "ACTIVE", "ACTIVE SYNC", ""}


def can_lose(pool: Any) -> int:
    """How many of the pool's drives can fail at once with every file kept (0: no copy)."""
    profile = str(getattr(pool, "fs_profile", "") or "").lower()
    kind = str(getattr(pool, "pool_type", "") or "").lower()
    if profile.startswith("parity-"):  # an Unraid array with 1 or 2 parity drives
        return int(profile.removeprefix("parity-") or 0) if profile.removeprefix("parity-").isdigit() else 0
    if kind == "md_raid1" or (kind.startswith("md_") and profile == "raid1"):
        return max(0, len(getattr(pool, "members", None) or []) - 1)  # every member is a full copy
    parts = [p for p in profile.split("+") if p]
    if not parts:
        return 0
    return min(CAN_LOSE.get(p, 0) for p in parts)


def missing(pool: Any) -> int:
    """The pool's drives that are gone or failed now."""
    return sum(1 for m in getattr(pool, "members", None) or [] if str(getattr(m, "status", "")).upper() not in FINE)


def redundancy(pool: Any | None) -> dict[str, Any]:
    """What the pool's copies mean for the files now, as a sentence key and its numbers."""
    if pool is None:
        return {"key": "no_pool", "can_lose": 0, "params": {}}
    tolerance, gone = can_lose(pool), missing(pool)
    left = tolerance - gone
    if tolerance == 0:
        key = "no_copy"
    elif left <= 0:
        key = "none_left"
    elif left == 1:
        key = "one_left"
    else:
        key = "more_left"
    return {"key": key, "can_lose": max(0, left), "params": {"n": max(0, left), "missing": gone}}


def pool_of(dev: str, pools: list[Any]) -> Any | None:
    names = set(drive_check.parts(dev))
    for pool in pools:
        for member in getattr(pool, "members", None) or []:
            if str(getattr(member, "device", "")).removeprefix("/dev/") in names:
                return pool
    return None


def others(name: str, pool: Any | None) -> list[dict[str, Any]]:
    """The pool's other drives with their last verdict and bay ("check the others" before a swap):
    only records, a sleeping drive is not read."""
    if pool is None:
        return []
    members = {str(getattr(m, "device", "")).removeprefix("/dev/") for m in getattr(pool, "members", None) or []}
    verdicts = Z_STATE.smart.snapshot("verdicts")
    out = []
    for d in drive_check.drives():
        dev = d["dev"]
        if dev == name or not members & set(drive_check.parts(dev)):
            continue
        out.append({"dev": dev, "verdict": (verdicts.get(dev) or {}).get("verdict", "unknown"), "bay": bay_of(dev)})
    return out


def bay_of(dev: str) -> dict[str, Any] | None:
    """The bay (or M.2 slot) the drive is in, as the bay picture shows it; None when unknown."""
    from backend.hardware.chassis import ChassisEngine

    try:
        status = ChassisEngine.get_chassis_status()
    except (OSError, RuntimeError, ValueError, KeyError):
        logger.debug("[DriveGuide] the bay map could not be read", exc_info=True)
        return None
    for bay in status.get("bays") or []:
        if (bay.get("disk") or {}).get("dev") == dev:
            return {
                "kind": "bay",
                "slot": bay["slot_index"],
                "label": bay.get("custom_label") or "",
                "mapped": bool(bay.get("mapped")),
            }
    for slot in status.get("nvme_slots") or []:
        if (slot.get("disk") or {}).get("dev") == dev:
            return {"kind": "m2", "slot": slot["slot_index"], "label": "", "mapped": True}
    return None


def replaceable(pool: Any, caps: Any) -> bool:
    """The pool's own tool rebuilds onto a new drive from the app (the Storage page's rule)."""
    return bool(
        caps.can_destroy_pools
        and not caps.is_observer_mode
        and (pool.fs_type in ("zfs", "btrfs") or str(getattr(pool, "pool_type", "") or "").startswith("md_"))
        and not pool.read_only
    )


def pool_row(pool: Any) -> dict[str, Any]:
    return {
        "id": pool.id,
        "name": pool.name,
        "fs": pool.fs_type,
        "profile": pool.fs_profile or "",
        "status": pool.status,
        "members": len(pool.members or []),
        "missing": missing(pool),
    }


def _plan(adapter: Any, pool: Any, replaceable: bool) -> dict[str, Any] | None:
    """The pool's replace plan (drive_replace.plan, through the host door where it runs), or None."""
    from backend.hardware.pal.base import PlatformCapabilityError

    if pool is None or not replaceable:
        return None
    try:
        return adapter.replace_plan(pool.id)
    except (OSError, RuntimeError, ValueError, LookupError, PlatformCapabilityError):
        logger.debug("[DriveGuide] the replace plan of %s could not be read", pool.id, exc_info=True)
        return None


def _spares(plan: dict[str, Any] | None, dev: str, size: int) -> tuple[list[dict], dict, int]:
    """Empty drives that could take its place, the replacement running now, and drives that hold
    something but that nothing uses (to erase first)."""
    if plan is not None:
        return list(plan.get("drives") or []), dict(plan.get("progress") or {}), len(plan.get("used") or [])
    idents = drive_write_pass.identities()
    free = [
        {**c, **{k: (idents.get(c["dev"]) or {}).get(k, "") for k in ("serial", "model")}}
        for c in drive_check.candidates()
        if c["free"] and c["dev"] != dev and c["size_bytes"] >= size
    ]
    return free, {"running": False, "percent": None}, 0


def hot_swap_said(name: str) -> bool | None:
    """Whether the host says the drive's port takes a drive out while it runs: the kernel marks a
    hot-plug capable port (AHCI's hot-plug bit, a hot-plug PCIe slot, USB) "removable" on the
    device it hangs from, the flag lsblk shows as HOTPLUG. True when one says "removable", False
    when they say "fixed", None when none says (the guide then asks to shut down first: never a
    guess). Reads sysfs only: no drive is woken."""
    base = os.path.realpath(drive_check.HOST_SYS)
    path = os.path.realpath(os.path.join(drive_check.HOST_SYS, "block", name))
    said = None
    while path.startswith(base + os.sep) and path != base:
        word = drive_check._read(os.path.join(path, "removable")).strip()
        if word == "removable":
            return True
        if word == "fixed":
            said = False
        path = os.path.dirname(path)
    return said


def take_out(name: str, bay: dict[str, Any] | None) -> dict[str, Any]:
    """How the drive comes out: {"how": "hot_swap" | "power_off", "host_says": True | False | None}.
    Hot-swap only where the host says the port supports it; an M.2 drive always after a shutdown."""
    said = hot_swap_said(name)
    hot = said is True and (bay or {}).get("kind") != "m2"
    return {"how": "hot_swap" if hot else "power_off", "host_says": said}


TEST_RATE_MIN_SECS = 1800  # a full check shorter than this says little about the drive's speed
TEST_RATE_MAX_AGE = 365 * 86400
# bytes per second a rebuild usually manages when no full check of the pool's drives was timed:
# (slow, fast) for hard drives, SATA SSDs and NVMe drives
USUAL_RATES = {"hdd": (80e6, 200e6), "ssd": (200e6, 450e6), "nvme": (400e6, 1500e6)}
SLOWER = 2.0  # a rebuild runs up to this much slower than the drive's own full read (other work, layout)


def _rebuild_bytes(pool: Any, size: int) -> int:
    """What the new drive is filled with: the whole drive for an md array or an Unraid parity
    array (they copy every sector), else the drive's share of the pool's used space."""
    kind = str(getattr(pool, "pool_type", "") or "").lower()
    profile = str(getattr(pool, "fs_profile", "") or "").lower()
    members = len(getattr(pool, "members", None) or []) or 1
    used = int(getattr(pool, "used_bytes", 0) or 0)
    if kind.startswith("md_") or profile.startswith("parity-") or used <= 0:
        return size
    tolerance = can_lose(pool)
    part = profile.split("+")[0]
    if part.startswith(("mirror", "raid1")):  # every block on tolerance + 1 drives
        share = used * (tolerance + 1) / members
    else:  # parity layouts: the data spread over the drives that are not parity
        share = used / max(1, members - tolerance)
    return int(min(size or share, share))


def _measured_rate(devs: list[str]) -> tuple[float, str] | None:
    """(bytes per second, dev) from the newest passed full check of one of these drives that
    Kiboto timed: its size over the time it took."""
    from backend.db import get_smart_test_history

    now = time.time()
    best: tuple[float, float, str] | None = None
    for dev in devs:
        size = drive_check.size_bytes(dev)
        for run in get_smart_test_history(dev, 10) if size else []:
            long = any(w in str(run.get("test_type") or "").lower() for w in ("long", "extended"))
            secs = float(run.get("duration_sec") or 0)
            ts = float(run.get("ts") or 0)
            if not (long and run.get("passed") and secs >= TEST_RATE_MIN_SECS and now - ts <= TEST_RATE_MAX_AGE):
                continue
            if best is None or ts > best[0]:
                best = (ts, size / secs, dev)
    return (best[1], best[2]) if best else None


def _kind(name: str) -> str:
    if name.startswith("nvme"):
        return "nvme"
    rot = drive_check._read(os.path.join(drive_check.HOST_SYS, "block", name, "queue", "rotational")).strip()
    return "ssd" if rot == "0" else "hdd"


def rebuild_estimate(pool: Any | None, name: str, size: int) -> dict[str, Any] | None:
    """About how long the rebuild onto the new drive takes, as a range: {low_s, high_s, bytes,
    basis}. From what the pool fills it with and how fast its drives read in their last timed full
    check ("check"), else the usual speed of this kind of drive ("usual"). None without a copy to
    rebuild from. Records only: no drive is read."""
    if pool is None or can_lose(pool) == 0:
        return None
    amount = _rebuild_bytes(pool, size)
    if amount <= 0:
        return None
    members = {str(getattr(m, "device", "")).removeprefix("/dev/") for m in pool.members or []}
    devs = [name] + [
        d["dev"] for d in drive_check.drives() if d["dev"] != name and members & set(drive_check.parts(d["dev"]))
    ]
    measured = _measured_rate(devs)
    if measured:
        fast, slow, basis = measured[0], measured[0] / SLOWER, "check"
    else:
        slow, fast = USUAL_RATES[_kind(name)]
        basis = "usual"
    return {"low_s": int(amount / fast), "high_s": int(amount / slow), "bytes": amount, "basis": basis}


# the swap time (feat-swap-time): from the pool's own last rebuild or full check, never a guess
RECORD_SPREAD = (0.8, 1.25)  # a rebuild timed on this very pool: the box's other work moves it either way


def _pool_record(adapter: Any, pool: Any, plan: dict[str, Any] | None) -> dict[str, Any] | None:
    """The pool's own last finished rebuild (ZFS shows it in the replace plan), else its last finished
    full check (scrub_result): {kind: "rebuild" | "check", took_s, bytes (None when the tool does not
    say), at}. Only one that took long enough to say something and is under a year old; None
    otherwise. What ZFS and btrfs keep: no drive is read."""
    from backend.hardware.pal.base import PlatformCapabilityError

    now = time.time()

    def fresh(rec: Any) -> bool:
        took, at = float((rec or {}).get("took_s") or 0), float((rec or {}).get("finished_at") or 0)
        return took >= TEST_RATE_MIN_SECS and 0 < now - at <= TEST_RATE_MAX_AGE

    rebuilt = (plan or {}).get("last_rebuild") or {}
    if fresh(rebuilt) and int(rebuilt.get("bytes") or 0) > 0:
        return {
            "kind": "rebuild",
            "took_s": int(rebuilt["took_s"]),
            "bytes": int(rebuilt["bytes"]),
            "at": rebuilt["finished_at"],
        }
    last_check = getattr(adapter, "scrub_result", None)  # a platform that keeps no check of its own
    if last_check is None:
        return None
    try:
        scan = last_check(pool)
    except (OSError, RuntimeError, ValueError, LookupError, PlatformCapabilityError):
        logger.debug("[DriveGuide] the last check of %s could not be read", pool.id, exc_info=True)
        return None
    if not isinstance(scan, dict) or scan.get("state") != "finished" or not fresh(scan):
        return None
    read = int(scan.get("bytes") or 0) or None
    return {"kind": "check", "took_s": int(scan["took_s"]), "bytes": read, "at": scan["finished_at"]}


def swap_estimate(pool: Any | None, record: dict[str, Any] | None, size: int) -> dict[str, Any] | None:
    """About how long from the swap until the pool has its copies again, from the pool's own record
    (_pool_record): {low_s, high_s, bytes, basis: "pool_rebuild" | "pool_check", took_s, done_bytes,
    at}. A rebuild: what this one copies at the speed the last one went. A full check: each drive
    read its share of the pool in that time, and the new drive is written its share, so about that
    long (scaled when the tool says how much it read), up to SLOWER times (writing, other work).
    None without a copy to rebuild from or without a record: never a guess."""
    if pool is None or record is None or can_lose(pool) == 0:
        return None
    amount = _rebuild_bytes(pool, size)
    took, done = int(record["took_s"]), record.get("bytes")
    if amount <= 0 or took <= 0:
        return None
    if record["kind"] == "rebuild" and done:
        secs = amount * took / done
        low, high, basis = secs * RECORD_SPREAD[0], secs * RECORD_SPREAD[1], "pool_rebuild"
    else:
        members = len(getattr(pool, "members", None) or []) or 1
        secs = amount * members * took / done if done else float(took)  # btrfs says what it read; ZFS doesn't
        low, high, basis = secs, secs * SLOWER, "pool_check"
    return {
        "low_s": int(low),
        "high_s": int(high),
        "bytes": amount,
        "basis": basis,
        "took_s": took,
        "done_bytes": done,
        "at": record["at"],
    }


def build(dev: str) -> dict[str, Any]:
    """Everything the replacement guide shows for this drive. LookupError: no such drive."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import edition_features

    name = drive_check.kernel_name(dev)
    if name is None:
        raise LookupError("That drive is not there.")
    size = drive_check.size_bytes(name)
    ident = drive_write_pass.identity(name)
    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    pools = adapter.list_pools()
    pool = pool_of(name, pools)
    if pool is None and (was := out_pool(str(ident.get("serial") or ""))):
        # an mdadm drive taken out here is no longer one of its array's: the guide still shows that pool
        pool = next((p for p in pools if p.id == was), None)
    can_replace = pool is not None and replaceable(pool, caps)
    plan = _plan(adapter, pool, can_replace)
    spares, progress, used = _spares(plan, name, size)
    swap = swap_estimate(pool, _pool_record(adapter, pool, plan) if pool is not None else None, size)
    bay = bay_of(name)
    system = drive_check.in_use(name) == "os"
    return {
        "dev": name,
        "serial": ident.get("serial", ""),
        "model": ident.get("model", ""),
        "size_bytes": size,
        "verdict": (Z_STATE.smart.snapshot("verdicts").get(name) or {}).get("verdict", "unknown"),
        "system": system,
        "bay": bay,
        "take_out": take_out(name, bay),
        # the pool's own record is the better guide; without one, the drives' speed as before
        "rebuild": swap or rebuild_estimate(pool, name, size),
        "swap": swap,
        "platform": caps.platform.value,
        "managed": bool(caps.can_destroy_pools and not caps.is_observer_mode),
        "pool": pool_row(pool) if pool is not None else None,
        "replaceable": can_replace,
        "redundancy": redundancy(pool),
        "others": others(name, pool),
        "spares": spares,
        "used_drives": used,
        "progress": progress,
        "edition": edition_features.state("drive_replace"),
        "out": out_state(str(ident.get("serial") or ""), pool, plan, system),
        "checked_at": time.time(),  # the guide watches for drives that come in after this (arrivals)
    }


# --- taking the drive out of use before the pull (drive_out) ----------------------------------------
def _out_file() -> str:
    from backend import config

    return os.path.join(config.DATA_DIR, "drives_out_of_use.json")


def out_records() -> dict[str, dict[str, Any]]:
    """serial -> {pool, dev, since}: the drives taken out of use from the guide."""
    from backend.fsutil import read_json

    data = read_json(_out_file(), {})
    return data if isinstance(data, dict) else {}


def note_out(serial: str, pool_id: str, dev: str, now: float | None = None) -> float:
    """Remembers when the drive was taken out of use (the guide's "out of use since"); returns it."""
    from backend.fsutil import atomic_write_json, locked_json

    since = time.time() if now is None else now
    with locked_json(_out_file()):
        data = out_records()
        data[serial] = {"pool": pool_id, "dev": dev, "since": since}
        atomic_write_json(_out_file(), data)
    return since


def forget_out(serial: str) -> None:
    from backend.fsutil import atomic_write_json, locked_json

    with locked_json(_out_file()):
        data = out_records()
        if data.pop(serial, None) is not None:
            atomic_write_json(_out_file(), data)


def out_pool(serial: str) -> str:
    """The pool a drive taken out of use belonged to ("" when it was not taken out here)."""
    return str((out_records().get(serial) or {}).get("pool") or "")


def out_state(serial: str, pool: Any | None, plan: dict[str, Any] | None, system: bool) -> dict[str, Any]:
    """{out, since, can, why}: whether the drive is out of use now (a ZFS drive offline; an mdadm
    drive no longer in its array after the guide took it out) and since when, else whether it may
    be taken out and, when not, why (drive_out.why_not). Read from the plan: no drive is woken."""
    from backend.hardware.pal import drive_out

    rec = out_records().get(serial) if serial else None
    if plan is None:
        fs = str(getattr(pool, "fs_type", "") or "")
        managed = fs in ("zfs", "btrfs") or str(getattr(pool, "pool_type", "") or "").startswith("md_")
        why = (
            "no_pool"
            if pool is None
            else "read_only"
            if getattr(pool, "read_only", False)
            else "btrfs"
            if fs == "btrfs"
            else "no_status"
            if managed
            else "no_copy"
        )
        return {"out": False, "since": None, "can": False, "why": why}
    why = drive_out.why_not(plan, serial, system)
    out = why == "out" or (rec is not None and why == "no_member" and plan.get("fs") == "md")
    if out:
        return {"out": True, "since": (rec or {}).get("since"), "can": False, "why": ""}
    return {"out": False, "since": None, "can": not why, "why": why}


class OutRefused(ValueError):
    """Why the drive was not taken out of use or put back; `key` names the sentence (drive_out)."""

    def __init__(self, key: str, message: str):
        super().__init__(message)
        self.key = key


def use_drive(dev: str, out: bool, now: float | None = None) -> dict[str, Any]:
    """Takes the drive out of use before the pull (`out`), or puts it back, through the storage
    adapter (and the host door where it runs), which checks every rule again. {out, since, pool, already}.
    LookupError: no such drive; OutRefused: a rule says no; PlatformCapabilityError: not here."""
    from backend.hardware.pal import drive_out
    from backend.hardware.pal_storage import get_storage_platform

    name = drive_check.kernel_name(dev)
    if name is None:
        raise LookupError("That drive is not there.")
    serial = str(drive_write_pass.identity(name).get("serial") or "")
    adapter = get_storage_platform()
    pool = pool_of(name, adapter.list_pools())
    pool_id = pool.id if pool is not None else out_pool(serial)
    if not serial or not pool_id:
        raise OutRefused("no_member", drive_out.REASONS["no_member"])
    if out and drive_check.in_use(name) == "os":
        raise OutRefused("system", drive_out.REASONS["system"])
    # the kernel name goes too: the pool's member with this serial must sit on this very drive (A11-SEC-3)
    done = adapter.drive_use(pool_id, serial, out, dev=name)
    if not isinstance(done, dict) or not done.get("done"):
        why = str((done or {}).get("why") or "failed")
        raise OutRefused(why, str((done or {}).get("message") or drive_out.REASONS.get(why, "")))
    already, member = bool(done.get("already")), str(done.get("member") or "")
    if not out:  # only once the pool keeps it in use again (drive_out.put_back checks that)
        forget_out(serial)
        return {"out": False, "since": None, "pool": pool_id, "already": already, "member": member}
    kept = out_records().get(serial) if already else None
    since = kept["since"] if kept and kept.get("pool") == pool_id else note_out(serial, pool_id, name, now)
    return {"out": True, "since": since, "pool": pool_id, "already": already, "member": member}


ARRIVAL_READ_MAX_AGE = 6 * 3600  # a new drive's health is read once; later looks reuse that reading
# a new drive whose probe failed (smartctl timed out or couldn't run) is asked again only after this:
# the page looks every 15 s, and a dying drive's 6 s timeout each time was smartctl without end (A11-QA-24)
ARRIVAL_PROBE_RETRY_S = 10 * 60
_PROBE_FAILED: dict[str, float] = {}  # drive -> when its probe last failed (time.monotonic)


def arrivals(since: float) -> list[dict[str, Any]]:
    """The drives that came into the box after `since` (server time, the guide's checked_at): the
    guide's last step, "check the new drive", done by itself. Each comes with its identity and its
    health, read once and only while it is awake; a sleeping or unanswering drive is left alone."""
    from backend.hardware import disks
    from backend.services import drive_registry

    present = []
    for d in disks._discover_disks():
        name = str(d.get("dev") or "")
        ident = drive_write_pass.identity(name) if name else {}
        serial = str(d.get("serial") or ident.get("serial") or "").strip()
        if name and serial:
            present.append({"dev": name, "serial": serial, "model": d.get("model") or ident.get("model") or ""})
    drive_registry.note_present(present)  # a drive never seen before is first seen now
    out = []
    for d in present:
        when = drive_registry.first_seen(d["serial"])
        if when is None or when < since:
            continue
        out.append({**d, "size_bytes": drive_check.size_bytes(d["dev"]), **_arrived_health(d["dev"])})
    return out


def _arrived_health(name: str) -> dict[str, Any]:
    """{asleep, health}: the drive's Drive Health verdict, read only when the probe says it is awake
    (an unknown answer counts as asleep: it is not read)."""
    from backend.hardware import disks, power_state

    detail = disks.cached_smart_detail(name, ARRIVAL_READ_MAX_AGE)  # read once: no probe while it is kept
    if detail is None:
        failed = _PROBE_FAILED.get(name)
        if failed is not None and time.monotonic() - failed < ARRIVAL_PROBE_RETRY_S:
            return {"asleep": True, "health": None}
        state = power_state.probe(name)
        if state == power_state.UNKNOWN:
            _PROBE_FAILED[name] = time.monotonic()
        else:
            _PROBE_FAILED.pop(name, None)
        if power_state.asleep(state, power_state.DEFER):
            return {"asleep": True, "health": None}
        detail = disks.read_smart_detail(name, False, ARRIVAL_READ_MAX_AGE)
    dh = detail.get("drive_health") or {}
    if detail.get("error") or detail.get("is_standby") or not dh:
        return {"asleep": bool(detail.get("is_standby")), "health": None}
    return {
        "asleep": False,
        "health": {"verdict": dh.get("verdict"), "label_key": dh.get("label_key"), "score": dh.get("score")},
    }
