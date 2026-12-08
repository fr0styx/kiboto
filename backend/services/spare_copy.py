"""Copy to the spare (ADR 0018): a drive Drive Health says is failing is copied onto an empty drive
already in the machine while it still reads, so the pool keeps its copies the whole time.

When it is offered, from records only (no drive is woken to decide): the drive's verdict says
"now" or "soon", or its score is 30 or less, or its risk is very high; it belongs to a pool Kiboto
runs whose own tool replaces a drive in place, that is not read-only, not locked (on LUKS drives:
only when the machine keeps its key) and on which nothing else runs (scrub, balance, rebuild,
another copy); the failing drive still reads, is not too hot, and an empty drive at least as large
is there. Spares that passed the full new-drive check (a `ready` certificate) come first; an
unchecked one is used only after a plain warning that the person confirms.

A copy is started by a person who can change storage, with the server's confirmation, or, only
when an administrator turned it on (off by default, its own confirmation), by Kiboto itself for a
drive that needs attention now and a spare that passed its check. The start goes through the
adapter (spare_copy in hardware/pal, through the host door where it runs), which checks every rule
again on the machine. A copy is written down here so Drive Health, Storage and the replacement
guide show it, so its end is told once (also after a restart: the pool's own tool resumes it), and
so the drives' histories note it.

Notifications: one when a copy is offered, per failing drive and spare at most once a week; one
when Kiboto starts a copy by itself; one when a copy ends (or stops before it finished); one when
the failing drive gets hot while it is copied (the pool's tools cannot pause a copy)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import drive_baseline
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.state import Z_STATE

STATE_FILE = drive_baseline.SPARE_COPY_FILE  # Drive Health reads it too (drive_baseline.copying_to_spare)
OFFER_EVERY = 7 * 86400  # the offer is told again at most once a week per failing drive and spare
TOLD_KEPT = 30 * 86400
TICK_SECS = 300
DONE_KEPT = 14 * 86400  # a finished copy stays on the drive's page this long
HISTORY_KEPT = 50
SCORE_AT_MOST = 30
FAILING = ("now", "soon")
GUESS_BPS = {True: 150e6, False: 400e6}  # spinning, flash: before anything was measured
COPIES = {"mirror": 2, "raid1": 2, "raid10": 2, "raid1c3": 3, "raid1c4": 4}
PARITY = {"raidz1": 1, "raidz": 1, "raid5": 1, "raid4": 1, "raidz2": 2, "raid6": 2, "raidz3": 3}
AUTO_WHO = "Kiboto (by itself)"
_lock = threading.Lock()
_tick = {"at": 0.0}


class Refused(ValueError):
    """Why a copy is not started; `key` names the sentence (srv.spare_<key>)."""

    def __init__(self, key: str, message: str = ""):
        super().__init__(message or key)
        self.key = key


# --- the record -----------------------------------------------------------------------------------
def _state() -> dict[str, Any]:
    data = read_json(STATE_FILE, {})
    return data if isinstance(data, dict) else {}


def _change(fn: Callable[[dict[str, Any]], Any]) -> Any:
    """fn(state) under the file's lock; the state is written back after it."""
    with _lock, locked_json(STATE_FILE):
        state = _state()
        out = fn(state)
        atomic_write_json(STATE_FILE, state)
        return out


def auto_on() -> bool:
    """Whether Kiboto copies to a checked spare by itself (off unless an administrator turned it on)."""
    return bool((_state().get("auto") or {}).get("on"))


def set_auto(on: bool, who: str = "") -> dict[str, Any]:
    entry = {"on": bool(on), "by": who, "at": time.time()}
    _change(lambda s: s.__setitem__("auto", entry))
    return entry


def copies() -> dict[str, dict[str, Any]]:
    """The copies written down, by pool: running, or ended in the last DONE_KEPT seconds."""
    rows = _state().get("copies") or {}
    return {k: v for k, v in rows.items() if isinstance(v, dict)} if isinstance(rows, dict) else {}


def copy_of(serial: str) -> dict[str, Any] | None:
    """The copy this drive is in (as the failing drive or as the spare), newest first."""
    if not serial:
        return None
    rows = [
        c for c in copies().values() if serial.upper() in (str(c.get("failing")).upper(), str(c.get("spare")).upper())
    ]
    return max(rows, key=lambda c: c.get("started") or 0, default=None)


def running_for(pool_id: str) -> dict[str, Any] | None:
    row = copies().get(pool_id)
    return row if row and row.get("state") == "running" else None


# --- the records a decision reads -----------------------------------------------------------------
def failing(record: dict[str, Any] | None) -> bool:
    """Drive Health's verdict says the drive should go: now or soon, a score of 30 or less, or a
    very high risk."""
    if not record:
        return False
    score = record.get("score")
    low = isinstance(score, (int, float)) and not isinstance(score, bool) and score <= SCORE_AT_MOST
    return record.get("verdict") in FAILING or low or record.get("risk_band") == "very_high"


def checked_at(serial: str) -> float | None:
    """When the drive passed the full new-drive check: its latest certificate says "ready"."""
    from backend.services import drive_burn_in

    certs = (drive_burn_in.certificates().get(serial) or []) if serial else []
    latest = certs[0] if certs else {}
    if latest.get("result") != "ready":
        return None
    return float(latest.get("ended") or 0) or None


def measured_bps(serials: list[str]) -> float | None:
    """The slower of the speeds the drives' last full surface reads measured, when there are any."""
    from backend.services import drive_check

    speeds = []
    for serial in serials:
        last = next((r for r in drive_check.results().get(serial) or [] if r.get("state") == "finished"), None)
        took = float((last or {}).get("ended") or 0) - float((last or {}).get("started") or 0)
        if last and took > 0 and last.get("read_bytes"):
            speeds.append(float(last["read_bytes"]) / took)
    return min(speeds) if speeds else None


def share_bytes(pool: Any, fs: str, members: int, member_size: int) -> int:
    """About how much of the pool's data the failing drive holds: what the copy has to write. An
    mdadm array copies the whole drive."""
    if fs == "md":
        return member_size
    profile = str(getattr(pool, "fs_profile", "") or "").lower().split("+")[0]
    used, n = int(getattr(pool, "used_bytes", 0) or 0), max(1, members)
    if profile in COPIES:
        share = used * COPIES[profile] // n
    elif profile in PARITY:
        share = used // max(1, n - PARITY[profile])
    else:
        share = used // n
    return min(share, member_size) if member_size else share


def estimate_secs(pool: Any, plan: dict[str, Any], member: dict[str, Any], spare: dict[str, Any]) -> int:
    """The time the copy takes, about: the failing drive's share of the used space over the speed
    measured on these drives (their surface reads), else the usual speed of such a drive."""
    nbytes = share_bytes(pool, plan["fs"], len(plan["members"]), int(member.get("size_bytes") or 0))
    speed = measured_bps([member.get("serial", ""), spare.get("serial", "")])
    speed = speed or GUESS_BPS[bool(spare.get("rotational", True)) or bool(member.get("rotational", True))]
    return int(nbytes / speed)


# --- the offer --------------------------------------------------------------------------------------
def _spares(plan: dict[str, Any], member: dict[str, Any]) -> list[dict[str, Any]]:
    """The spares that fit, not being checked now; checked ones first, then the smallest."""
    from backend.services import drive_burn_in, drive_check, drive_replace_guide

    busy = set(drive_check.active()) | set(drive_burn_in.running_devs())
    rows = []
    for s in plan.get("spares") or []:
        serial = str(s.get("serial") or "")
        if not serial or serial.upper() == str(member.get("serial")).upper() or s.get("dev") in busy:
            continue
        if int(s.get("size_bytes") or 0) < int(member.get("size_bytes") or 0):
            continue
        when = checked_at(serial)
        rows.append({**s, "checked": when is not None, "checked_at": when, "bay": drive_replace_guide.bay_of(s["dev"])})
    return sorted(rows, key=lambda s: (not s["checked"], s.get("kind") != "free", int(s.get("size_bytes") or 0)))


def _base(name: str) -> dict[str, Any]:
    from backend.services import drive_check, drive_replace_guide, drive_write_pass, edition_features

    ident = drive_write_pass.identity(name)
    record = Z_STATE.smart.snapshot("verdicts").get(name) or {}
    return {
        "dev": name,
        "serial": ident.get("serial", ""),
        "model": ident.get("model", ""),
        "size_bytes": drive_check.size_bytes(name),
        "bay": drive_replace_guide.bay_of(name),
        "verdict": record.get("verdict", "unknown"),
        "score": record.get("score"),
        "risk_band": record.get("risk_band"),
        "reason": {
            k: record.get(k) or ("" if k != "summary_params" else {})
            for k in ("summary", "summary_key", "summary_params")
        },
        "offered": False,
        "why_not": "",
        "pool": None,
        "redundancy": drive_replace_guide.redundancy(None),
        "spares": [],
        "estimate_secs": None,
        "progress": {"running": False, "percent": None},
        "copy": copy_of(ident.get("serial", "")),
        "auto": auto_on(),
        "edition": edition_features.state("drive_copy_spare"),
        "_record": record,
    }


def _the_pool(view: dict[str, Any]) -> tuple[str, Any, Any]:
    """The refusal before the pool's own tools are asked, the adapter and the pool."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services import drive_check, drive_replace_guide

    adapter = get_storage_platform()
    caps = adapter.get_capabilities()
    if view["edition"] in ("host", "no", "soon") or not caps.can_destroy_pools or caps.is_observer_mode:
        return "unmanaged", adapter, None
    pool = drive_replace_guide.pool_of(view["dev"], adapter.list_pools())
    if pool is None:
        return "no_pool", adapter, None
    view["pool"] = {**drive_replace_guide.pool_row(pool), "used_bytes": int(pool.used_bytes or 0)}
    view["redundancy"] = drive_replace_guide.redundancy(pool)
    temp = drive_check.temperature(view["dev"])
    for why, bad in (
        ("read_only", pool.read_only),
        ("locked", pool.locked),
        ("no_copy", not drive_replace_guide.replaceable(pool, caps)),
        ("no_serial", not view["serial"]),
        ("hot", temp is not None and temp >= drive_check.heat_limit(view["dev"])),
        ("busy_rebuild", running_for(pool.id) is not None),
    ):
        if bad:
            return why, adapter, pool
    return "", adapter, pool


def _with_plan(view: dict[str, Any], adapter: Any, pool: Any) -> str:
    """The refusal the pool's own status gives, or "" with the spares and the estimate filled in."""
    from backend.hardware.pal.base import PlatformCapabilityError

    try:
        plan = adapter.spare_plan(pool.id)
    except (OSError, RuntimeError, ValueError, LookupError, AttributeError, PlatformCapabilityError):
        logger.debug("[SpareCopy] the spare plan of %s could not be read", pool.id, exc_info=True)
        return "no_status"
    view["progress"] = plan.get("progress") or view["progress"]
    if not plan.get("can"):
        return plan.get("why") or "no_copy"
    if plan.get("busy") or view["progress"].get("running"):
        return plan.get("busy") or "busy_rebuild"
    member = next((m for m in plan["members"] if str(m.get("serial") or "").upper() == view["serial"].upper()), None)
    if member is None:
        return "no_member"
    if member.get("state") not in ({"ONLINE", "DEGRADED"} if plan["fs"] == "zfs" else {"ONLINE"}):
        return "gone"
    if plan["fs"] == "md" and not plan.get("complete"):
        return "incomplete"
    view["spares"] = _spares(plan, member)
    if not view["spares"]:
        return "no_spare"
    view["estimate_secs"] = estimate_secs(pool, plan, member, view["spares"][0])
    return ""


def offer(dev: str) -> dict[str, Any]:
    """Whether "Copy to the spare now" is offered for this drive, and everything the dialog shows.
    LookupError: no such drive."""
    from backend.hardware.disks import DRIVE_NAME_RE
    from backend.services import drive_check

    name = drive_check.kernel_name(dev, DRIVE_NAME_RE)  # a virtio disk (vda) is answered like any other
    if name is None:
        raise LookupError("That drive is not there.")
    view = _base(name)
    why = "" if failing(view.pop("_record")) else "healthy"
    if not why:
        why, adapter, pool = _the_pool(view)
        if not why:
            why = _with_plan(view, adapter, pool)
    view["why_not"], view["offered"] = why, not why
    return view


# --- the start --------------------------------------------------------------------------------------
def _dev_of(serial: str) -> str:
    from backend.services import drive_write_pass

    found = next(
        (d for d, i in drive_write_pass.identities().items() if i.get("serial", "").upper() == serial.upper()), None
    )
    if not serial or found is None:
        raise Refused("no_member", "That drive is not there.")
    return found


def start(
    pool_id: str, failing_serial: str, spare_serial: str, who: str, unchecked: bool = False, auto: bool = False
) -> dict[str, Any]:
    """Starts the copy, every rule checked here and again on the machine. An unchecked spare needs
    `unchecked` (the person saw the warning); Kiboto by itself (`auto`) uses only a checked one."""
    from backend.hardware.pal_storage import get_storage_platform

    view = offer(_dev_of(failing_serial))
    if not view["offered"]:
        raise Refused(view["why_not"])
    if (view["pool"] or {}).get("id") != pool_id:
        raise Refused("no_member")
    spare = next((s for s in view["spares"] if s["serial"].upper() == spare_serial.upper()), None)
    if spare is None:
        raise Refused("no_spare")
    if not spare["checked"] and (auto or not unchecked):
        raise Refused("unchecked")
    done = get_storage_platform().copy_to_spare(pool_id, view["serial"], spare["serial"])
    if not done.get("started"):
        raise Refused(str(done.get("why") or "failed"), str(done.get("message") or ""))
    row = {
        "pool": pool_id,
        "pool_name": view["pool"]["name"],
        "state": "running",
        "kind": done.get("kind", "free"),
        "failing": view["serial"],
        "failing_dev": view["dev"],
        "failing_bay": view["bay"],
        "spare": spare["serial"],
        "spare_dev": spare["dev"],
        "spare_bay": spare.get("bay"),
        "checked": spare["checked"],
        "started": time.time(),
        "by": who,
        "auto": auto,
        "estimate_secs": view["estimate_secs"],
        # what the pool's record swaps once the spare has joined (a hot spare only stands in)
        "old_member": "" if done.get("kind") == "hot_spare" else str(done.get("old") or ""),
        "new_member": "" if done.get("kind") == "hot_spare" else str(done.get("new") or ""),
        "copy_uuid": str(done.get("copy_uuid") or ""),  # an encrypted pool's note of the copy
    }
    _change(lambda s: _note_start(s, row))
    logger.info("[SpareCopy] %s started copying %s (%s) onto %s", who, view["serial"], pool_id, spare["serial"])
    return {**done, "copy": row}


def _note_start(state: dict[str, Any], row: dict[str, Any]) -> None:
    state.setdefault("copies", {})[row["pool"]] = row
    state["history"] = [*(state.get("history") or []), dict(row)][-HISTORY_KEPT:]


# --- notifications ----------------------------------------------------------------------------------
def _send(**kwargs: Any) -> None:
    from backend.services.notifications import send_notification

    threading.Thread(target=send_notification, kwargs=kwargs, daemon=True, name="SpareCopyAlert").start()


ENGLISH = {
    "alert.spare_offer.title": "Drive {dev} can be copied to the spare",
    "alert.spare_offer.msg": "Drive {dev} ({serial}) of pool {pool} needs attention, and an empty drive ({spare}) is in the machine. Copy the failing drive onto it now, while it still reads: open Drive Health.",
    "alert.spare_started.title": "Copying drive {dev} to the spare",
    "alert.spare_started.msg": "Kiboto started copying the failing drive {dev} of pool {pool} onto the checked spare {spare} by itself, as set in Drive Health. Keep the server on until it has finished.",
    "alert.spare_done.title": "The failing drive is copied",
    "alert.spare_done.msg": "The data of the failing drive {dev} is on the spare {spare}. Take the old drive out of bay {bay}.",
    "alert.spare_done.msg_nobay": "The data of the failing drive {dev} ({serial}) is on the spare {spare}. Take the old drive out.",
    "alert.spare_done.msg_hot": "The hot spare {spare} now holds the data of the failing drive {dev}. Replace {dev} in Storage with a new drive; the hot spare then waits again.",
    "alert.spare_stopped.title": "The copy to the spare stopped",
    "alert.spare_stopped.msg": "The copy of drive {dev} onto the spare {spare} stopped before it finished. Open Drive Health to see the pool.",
    "alert.spare_hot.title": "Drive {dev} is hot while it is copied",
    "alert.spare_hot.msg": "The failing drive {dev} reached {temp}°C while it is copied to the spare. The copy goes on (the pool's tool cannot pause it): check that the fans run and the vents are free.",
}


def tell(name: str, params: dict[str, Any], level: str, dedup: str, send: Callable[..., Any], msg: str = "msg") -> None:
    """One notification, in the household's language (alert.<name>.title and .<msg>)."""
    from backend import i18n

    title_key, msg_key = f"alert.{name}.title", f"alert.{name}.{msg}"
    send(
        title=i18n.text(title_key, ENGLISH[title_key], params, "en"),
        message=i18n.text(msg_key, ENGLISH[msg_key], params, "en"),
        level=level,
        event_type="storage",
        dedup_key=dedup,
        text={"title_key": title_key, "msg_key": msg_key, "params": params},
    )


# --- following the copies, telling the offers -------------------------------------------------------
def _follow_one(adapter: Any, row: dict[str, Any], now: float, send: Callable[..., Any]) -> dict[str, Any]:
    """A running copy looked at: its end told once; a hot failing drive told once."""
    from backend.services import drive_check

    dev = str(row.get("failing_dev") or "")
    params = {"dev": dev, "serial": row["failing"], "spare": row["spare"], "pool": row.get("pool_name") or row["pool"]}
    stamp = f"{row['failing']}_{int(row['started'])}"
    temp = drive_check.temperature(dev)
    if temp is not None and temp >= drive_check.heat_limit(dev) and not row.get("hot_told"):
        tell("spare_hot", {**params, "temp": round(temp)}, "warning", f"spare_hot_{stamp}", send)
        row = {**row, "hot_told": now}
    end = adapter.finish_spare_copy(
        row["pool"], row["failing"], row["spare"], old=row.get("old_member") or "", new=row.get("new_member") or ""
    )
    if not end.get("ended"):
        return row
    joined = bool(end.get("joined"))
    if joined:
        found = row.get("failing_bay")
        place: dict[str, Any] = found if isinstance(found, dict) else {}
        bay = place.get("slot") if place.get("kind") == "bay" else None  # an M.2 slot is no bay
        msg = "msg_hot" if row.get("kind") == "hot_spare" else ("msg" if bay else "msg_nobay")
        tell("spare_done", {**params, "bay": bay or ""}, "info", f"spare_done_{stamp}", send, msg)
    else:
        tell("spare_stopped", params, "warning", f"spare_stopped_{stamp}", send)
    return {**row, "state": "done" if joined else "stopped", "ended": now, "old_out": bool(end.get("old_out"))}


def follow(now: float | None = None, send: Callable[..., Any] | None = None) -> list[dict[str, Any]]:
    """Looks at every running copy; ended ones are told and kept a while for the pages. Returns the
    copies that changed."""
    from backend.hardware.pal.base import PlatformCapabilityError
    from backend.hardware.pal_storage import get_storage_platform

    now, send = time.time() if now is None else now, send or _send
    adopted = orphans(now)
    changed = list(adopted)
    for row in [r for r in copies().values() if r.get("state") == "running"] + adopted:
        try:
            new = _follow_one(get_storage_platform(), row, now, send)
        except (OSError, RuntimeError, ValueError, LookupError, PlatformCapabilityError) as e:
            logger.info("[SpareCopy] the copy on %s could not be looked at: %s", row["pool"], e)
            continue
        if new != row:
            changed = [c for c in changed if c["pool"] != new["pool"]] + [new]
    if changed or _stale(now):
        _change(lambda s: _note_changes(s, changed, now))
    return changed


ORPHAN_SECS = 900  # an encrypted pool's note of a copy with none here is taken up after this long


def orphans(now: float) -> list[dict[str, Any]]:
    """Copies onto a spare that an encrypted pool's record names (`luks_copy`) and this file does
    not: the start's answer was lost (its call to the host door timed out, or Kiboto stopped in
    between) while the copy went on. Each is taken up as a running copy, so it is finished or
    rolled back like any other and told; until then key rotation and every later copy of the pool
    wait for it. A note younger than ORPHAN_SECS is left alone: the door may still be starting it."""
    from backend.hardware.pal import pool_registry

    state = _state()
    found = state.get("copies")
    rows: dict[str, Any] = found if isinstance(found, dict) else {}
    seen = [r for r in [*rows.values(), *(state.get("history") or [])] if isinstance(r, dict)]
    known = {r.get("copy_uuid") for r in seen if r.get("copy_uuid")}
    running = {p for p, r in rows.items() if isinstance(r, dict) and r.get("state") == "running"}
    out = []
    for rec in pool_registry.load():
        note = rec.get("luks_copy")
        if not isinstance(note, dict) or rec["name"] in running or note.get("uuid") in known:
            continue
        at = note.get("at")
        if isinstance(at, (int, float)) and now - at < ORPHAN_SECS:
            continue
        out.append(_taken_up(rec, note, now))
        logger.warning(
            "[SpareCopy] %s: a copy to the spare %s had no record here; following it", rec["name"], note.get("spare")
        )
    return out


def _taken_up(rec: dict[str, Any], note: dict[str, Any], now: float) -> dict[str, Any]:
    """A running copy's row for an encrypted pool's note of a copy (orphans)."""
    dev, serial = _old_drive(rec, note)
    at = note.get("at")
    return {
        "pool": rec["name"],
        "pool_name": rec["name"],
        "state": "running",
        "kind": "free",
        "failing": serial,
        "failing_dev": dev or serial or rec["name"],
        "failing_bay": None,
        "spare": str(note.get("spare") or ""),
        "spare_dev": "",
        "spare_bay": None,
        "checked": False,
        "started": float(at) if isinstance(at, (int, float)) else now,
        "by": "",
        "auto": False,
        "estimate_secs": None,
        "copy_uuid": str(note.get("uuid") or ""),
        "taken_up": True,
    }


def _old_drive(rec: dict[str, Any], note: dict[str, Any]) -> tuple[str, str]:
    """The failing drive's kernel name and serial, from the container the note says it holds
    ("", "" when that drive is gone): udev's link and lsblk only, no drive is read."""
    from backend.hardware.pal import pool_luks
    from backend.services import drive_write_pass

    try:
        old = str(note.get("old") or "")
        if old not in pool_luks.uuids(rec):
            return "", ""
    except ValueError:
        return "", ""
    link = os.path.join(pool_luks.BY_UUID, old)
    if not os.path.exists(link):
        return "", ""
    dev = os.path.basename(os.path.realpath(link))
    return dev, str((drive_write_pass.identities().get(dev) or {}).get("serial") or "")


def _stale(now: float) -> bool:
    return any(r.get("state") != "running" and now - float(r.get("ended") or 0) > DONE_KEPT for r in copies().values())


def _note_changes(state: dict[str, Any], changed: list[dict[str, Any]], now: float) -> None:
    rows = state.setdefault("copies", {})
    for row in changed:
        rows[row["pool"]] = row
        if row.get("state") != "running":
            state["history"] = [*(state.get("history") or []), dict(row)][-HISTORY_KEPT:]
    for pool_id in [
        p for p, r in rows.items() if r.get("state") != "running" and now - float(r.get("ended") or 0) > DONE_KEPT
    ]:
        del rows[pool_id]


def _auto_start(view: dict[str, Any], now: float, send: Callable[..., Any]) -> bool:
    """Kiboto starts the copy by itself: only when turned on, for a drive that needs attention now,
    onto a spare that passed the full new-drive check."""
    spare = next((s for s in view["spares"] if s["checked"]), None)
    if not auto_on() or view["verdict"] != "now" or spare is None:
        return False
    try:
        start(view["pool"]["id"], view["serial"], spare["serial"], AUTO_WHO, auto=True)
    except Refused as e:
        logger.info("[SpareCopy] Kiboto did not copy %s by itself: %s", view["serial"], e.key)
        return False
    params = {"dev": view["dev"], "serial": view["serial"], "spare": spare["serial"], "pool": view["pool"]["name"]}
    tell("spare_started", params, "warning", f"spare_started_{view['serial']}_{int(now)}", send)
    return True


def tell_offers(now: float | None = None, send: Callable[..., Any] | None = None) -> list[str]:
    """For each failing drive a copy is offered for: Kiboto copies it by itself when that is turned
    on and allowed, else one notification per drive and spare at most once a week. Returns the
    serials told or copied."""
    now, send = time.time() if now is None else now, send or _send
    told = _state().get("told")
    told = told if isinstance(told, dict) else {}
    done = []
    for dev, record in sorted(Z_STATE.smart.snapshot("verdicts").items()):
        if not failing(record):
            continue
        try:
            view = offer(dev)
        except LookupError:
            continue
        if not view["offered"]:
            continue
        if _auto_start(view, now, send):
            done.append(view["serial"])
            continue
        key = f"{view['serial']}>{view['spares'][0]['serial']}"
        if key in told and now - float(told[key] or 0) < OFFER_EVERY:
            continue
        told[key] = now
        params = {
            "dev": view["dev"],
            "serial": view["serial"],
            "spare": view["spares"][0]["serial"],
            "pool": view["pool"]["name"],
        }
        tell("spare_offer", params, "warning", f"spare_offer_{key}_{int(now // OFFER_EVERY)}", send)
        done.append(view["serial"])
    if done:
        kept = {k: v for k, v in told.items() if now - float(v or 0) < TOLD_KEPT}
        _change(lambda s: s.__setitem__("told", kept))
    return done


def tick(now: float | None = None) -> None:
    """From the scheduler: every TICK_SECS, the running copies, then the offers."""
    now = time.time() if now is None else now
    if now - _tick["at"] < TICK_SECS:
        return
    _tick["at"] = now
    follow(now)
    tell_offers(now)


# --- the drives' histories ---------------------------------------------------------------------------
def timeline_events(serial: str) -> list[dict[str, Any]]:
    """The copies a drive was in, as Drive Health timeline events: the failing drive's start and end,
    and the spare joining the pool."""
    out: list[dict[str, Any]] = []
    for row in _state().get("history") or []:
        if not isinstance(row, dict) or not serial:
            continue
        p = {
            "pool": row.get("pool_name") or row.get("pool", ""),
            "spare": row.get("spare", ""),
            "failing": row.get("failing", ""),
        }
        if str(row.get("failing", "")).upper() == serial.upper():
            if row.get("state") == "running":
                out.append(_event(row["started"], "spc.tl_started", "Copy to the spare {spare} started", p))
            elif row.get("state") == "done":
                out.append(_event(row["ended"], "spc.tl_done", "Copied to the spare {spare}; it can come out", p))
            else:
                out.append(
                    _event(
                        row.get("ended") or row["started"], "spc.tl_stopped", "The copy to the spare {spare} stopped", p
                    )
                )
        elif str(row.get("spare", "")).upper() == serial.upper() and row.get("state") == "done":
            out.append(_event(row["ended"], "spc.tl_joined", "Joined pool {pool} in the place of drive {failing}", p))
    return out


def _event(ts: float, key: str, text: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"ts": int(ts or 0), "kind": "note", "text": text.format(**params), "text_key": key, "params": params}
