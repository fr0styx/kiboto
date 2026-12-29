"""Pool health that reaches a person (B12a, REL-11 / FEAT-05).

A degraded pool, a disabled or missing disk, disk errors, scrub (or parity check) errors and a
pool that is 85 % or 95 % full become alerts, show on the Overview, and go into a weekly health
report. Everything is read from what the host already keeps (Unraid's ini files, zpool status,
btrfs's saved scrub status): no disk is woken.

An alert goes out when a problem appears, a critical one is repeated once a day while it lasts,
and a short note says when it is fixed.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

FULL_WARN_PCT = 85
FULL_CRIT_PCT = 95
CHECK_EVERY_S = 300
REMIND_CRITICAL_S = 86400
CACHE_S = 300
WEEKLY_DAY = 6  # Sunday (time.struct_time.tm_wday)
WEEKLY_HOUR = 9

GOOD_POOL = {"HEALTHY", "ONLINE", "STANDBY", "SYNCING", "OK"}
BAD_MEMBER = {
    "DISABLED",
    "DISK_DSBL",
    "DISK_DSBL_NEW",
    "DISK_INVALID",
    "DISK_NP_DSBL",
    "DISK_NP_MISSING",
    "DISK_WRONG",
    "MISSING",
    "FAULTED",
    "UNAVAIL",
    "REMOVED",
    "OFFLINE",
    "DEGRADED",
}

_cache: dict[str, Any] = {"at": 0.0, "items": [], "ok": True, "failures": 0}
READ_FAILURES_ALERT = 3  # failed reads in a row before one warning
_cache_lock = threading.Lock()
_last_check = {"at": 0.0}


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "pool_alerts.json")


from backend.hardware.pal.base import whole_disk  # noqa: E402
from backend.hardware.pal.scrub_parse import parse_btrfs_scrub, parse_zpool_scan  # noqa: E402,F401


def _names(files: list[str], count: int, shown: int = 3) -> str:
    """The first few damaged files by name, and how many more there are."""
    names = ", ".join(os.path.basename(f.rstrip("/")) or f for f in files[:shown])
    return f"{names} (+{count - shown})" if count > shown else names


def damaged_files() -> list[dict[str, Any]]:
    """Per pool with damaged files: the list ZFS gives (read now; no disk is woken)."""
    try:
        pools, scrubs = _read()
    except (OSError, RuntimeError, ValueError):
        logger.debug("[PoolAlerts] could not read the pools", exc_info=True)
        return []
    out = []
    for p in pools:
        damaged = (scrubs.get(p.id) or {}).get("damaged") or {}
        if int(damaged.get("count") or 0) > 0:
            out.append(
                {
                    "pool": getattr(p, "name", "") or p.id,
                    "count": int(damaged["count"]),
                    "other": int(damaged.get("other") or 0),
                    "files": list(damaged.get("files") or []),
                }
            )
    return out


# --- what is wrong -----------------------------------------------------------------------------
def _taken_out(pid: str, m: Any, records: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    """The guide's record when this OFFLINE member was taken out of use on purpose (Drive Health's
    "Take it out of use", drive_replace_guide.out_records), with its serial; else None."""
    ident = str(getattr(m, "id", "") or "")
    dev = os.path.basename(str(getattr(m, "device", "") or ""))
    for serial, rec in records.items():
        if not isinstance(rec, dict) or rec.get("pool") != pid or not serial:
            continue
        # the member's id is the serial or its by-id name (ata-<model>_<serial>, maybe -partN)
        by_id = re.search(rf"(?:^|[_-]){re.escape(serial)}(?:-part\d+)?$", ident, re.IGNORECASE)
        if by_id or (dev and rec.get("dev") == dev):
            return {**rec, "serial": serial}
    return None


def _md_taken_out(pool: Any, pid: str, members: list[Any], records: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The guide's records of drives taken out of this mdadm array that are no longer among its
    members (mdadm --remove drops them from /proc/mdstat), each with its serial; [] for other pools."""
    if not str(getattr(pool, "pool_type", "") or "").startswith("md_"):
        return []
    out = []
    for serial, rec in records.items():
        if not isinstance(rec, dict) or rec.get("pool") != pid or not serial:
            continue
        if not any(_taken_out(pid, m, {serial: rec}) for m in members):
            out.append({**rec, "serial": serial})
    return out


def _bad_member(m: Any, md_out: bool) -> bool:
    """A member in a bad state. On an mdadm array that is down a drive only because one was taken
    out on purpose, "DEGRADED" is the array's state written on each drive left, not theirs."""
    status = str(getattr(m, "status", "OK") or "OK").upper()
    return status in BAD_MEMBER and not (md_out and status == "DEGRADED")


def _out_item(
    pid: str, name: str, rec: dict[str, Any], dev: str, device: str, where: Any, now: float
) -> dict[str, Any]:
    """The warning for a drive taken out of use on purpose: where it is and since when."""
    place = (where(dev) if where and dev else None) or {}
    since = float(rec.get("since") or 0)
    return {
        "id": f"pool:{pid}:out:{dev or rec['serial']}",
        "level": "warning",
        "kind": "drive_out_of_use",
        "subject": _place_en(place, dev or rec["serial"]),
        "detail": _clock(since, now) if since else "",
        "pool": name,
        "device": device,
        "serial": rec["serial"],
        "dev": dev,
        "bay": place.get("bay"),
        "m2": bool(place.get("m2")),
        "model": str(place.get("model") or ""),
        "since": since,
    }


def _which_drive(m: Any, serials: dict[str, str]) -> dict[str, str]:
    """Which drive a pool's member is. `serial`: its number in the drive list, by its device (`serials`:
    disks.drive_serials_by_dev), else the lasting name the pool has for it (Unraid's, ZFS's by-id name), and ""
    where all it has is the name the drive is plugged in at, which the next drive there has too. `listed`:
    the number only where the drive list gave it: a pool's own name for a drive cannot be compared with it."""
    dev = os.path.basename(str(getattr(m, "device", "") or ""))
    known = serials.get(dev) or serials.get(whole_disk(dev))
    ident = os.path.basename(str(getattr(m, "id", "") or ""))
    plugged = {dev, whole_disk(dev), str(getattr(m, "name", "") or "")}
    lasting = "" if ident in plugged or whole_disk(ident) in plugged else ident
    return {"serial": known or lasting, "listed": known or ""}


def _clock(at: float, now: float) -> str:
    """When a drive went out of use: "14:05" today, else "2026-12-14 14:05" (the NAS's own clock)."""
    day = time.strftime("%Y-%m-%d", time.localtime(at))
    hm = time.strftime("%H:%M", time.localtime(at))
    return hm if day == time.strftime("%Y-%m-%d", time.localtime(now)) else f"{day} {hm}"


def problems(
    pools: list[Any],
    scrubs: dict[str, dict[str, Any] | None] | None = None,
    out_of_use: dict[str, dict[str, Any]] | None = None,
    where: Any = None,
    now: float | None = None,
    serials: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """[{id, level, kind, subject, pool, detail}] for the pools and their last scrubs (`serials`: a drive's
    serial number by its device; what is about one drive says which). A drive taken out of
    use on purpose (`out_of_use`: drive_replace_guide.out_records) is a warning that says where it is
    (`where(dev)`: {bay, m2, model}), not a disk failure; its pool's own "degraded" alert stays."""
    scrubs = scrubs or {}
    records = out_of_use or {}
    now = time.time() if now is None else now
    out: list[dict[str, Any]] = []
    for p in pools:
        name = getattr(p, "name", "") or getattr(p, "id", "")
        pid = getattr(p, "id", name)
        status = str(getattr(p, "status", "HEALTHY") or "HEALTHY").upper()
        if status == "MISSING":  # its drives say nothing more: one alert for the pool, none per drive
            out.append(
                {
                    "id": f"pool:{pid}:missing",
                    "level": "critical",
                    "kind": "pool_missing",
                    "subject": name,
                    "detail": "",
                }
            )
            continue
        members = list(getattr(p, "members", None) or [])
        taken = {
            id(m): rec
            for m in members
            if str(getattr(m, "status", "") or "").upper() == "OFFLINE" and (rec := _taken_out(pid, m, records))
        }
        # mdadm takes a drive out with --fail then --remove: it leaves the array, never OFFLINE (A11-QA-8)
        gone = _md_taken_out(p, pid, members, records) if status not in GOOD_POOL else []
        if status not in GOOD_POOL:
            bad = [m for m in members if _bad_member(m, bool(gone))]
            item = {
                "id": f"pool:{pid}:degraded",
                "level": "critical",  # it really runs without a copy: still critical
                "kind": "pool_degraded",
                "subject": name,
                "detail": status,
            }
            if (bad and all(id(m) in taken for m in bad)) or (gone and not bad):
                item["because"] = "out_of_use"  # said in its words: no drive failed
            out.append(item)
        out.extend(_out_item(pid, name, rec, str(rec.get("dev") or ""), "", where, now) for rec in gone)
        for m in members:
            mstatus = str(getattr(m, "status", "OK") or "OK").upper()
            disk = getattr(m, "name", "") or getattr(m, "device", "")
            if id(m) in taken:
                rec = taken[id(m)]
                dev = str(rec.get("dev") or os.path.basename(str(getattr(m, "device", "") or "")) or disk)
                out.append(_out_item(pid, name, rec, dev, str(getattr(m, "device", "") or ""), where, now))
            elif _bad_member(m, bool(gone)):
                out.append(
                    {
                        "id": f"pool:{pid}:disk:{disk}",
                        "level": "critical",
                        "kind": "disk_disabled",
                        "subject": f"{disk} ({name})",
                        "detail": mstatus,
                        # which drive it is, for Drive Health's missing-drive alert (drive_alerts.check_drive_list)
                        "pool": name,
                        "device": str(getattr(m, "device", "") or ""),
                        **_which_drive(m, serials or {}),
                    }
                )
            elif int(getattr(m, "num_errors", 0) or 0) > 0:
                out.append(
                    {
                        "id": f"pool:{pid}:errors:{disk}",
                        "level": "warning",
                        "kind": "disk_errors",
                        "subject": f"{disk} ({name})",
                        "detail": str(int(m.num_errors)),
                        **_which_drive(m, serials or {}),
                    }
                )
        pct = float(getattr(p, "used_pct", 0) or 0)
        if pct >= FULL_WARN_PCT and int(getattr(p, "total_bytes", 0) or 0) > 0:
            out.append(
                {
                    "id": f"pool:{pid}:full",
                    "level": "critical" if pct >= FULL_CRIT_PCT else "warning",
                    "kind": "pool_full",
                    "subject": name,
                    "detail": f"{round(pct)}%",
                }
            )
            locked = _locked_notice(str(pid), name, int(getattr(p, "total_bytes", 0) or 0), pct, now)
            if locked:  # space nobody can free before a date: said once, with the date (mkt-h)
                out.append(locked)
        scrub = scrubs.get(pid)
        if scrub and int(scrub.get("errors") or 0) > 0:
            out.append(
                {
                    "id": f"pool:{pid}:scrub",
                    "level": "critical",
                    "kind": "scrub_errors",
                    "subject": name,
                    "detail": str(int(scrub["errors"])),
                }
            )
        damaged = (scrub or {}).get("damaged") or {}
        if int(damaged.get("count") or 0) > 0:
            out.append(
                {
                    "id": f"pool:{pid}:damaged",
                    "level": "critical",
                    "kind": "damaged_files",
                    "subject": name,
                    "detail": str(int(damaged["count"])),
                    "files": _names(damaged.get("files") or [], int(damaged["count"])),
                }
            )
    out.sort(key=lambda i: 0 if i["level"] == "critical" else 1)
    return out


def _locked_notice(pid: str, name: str, total: int, pct: float, now: float) -> dict[str, Any] | None:
    """The notice for a full pool whose time-locked snapshots hold more than a tenth of it."""
    from backend.services import snapshot_locks

    return snapshot_locks.notice(pid, name, total, pct, now)


def _place_en(place: dict[str, Any], dev: str) -> str:
    """ "Bay 2 (WDC WD40EFRX)", in English (the Overview's fallback; alerts are worded in _text)."""
    bay = place.get("bay")
    where = dev if bay is None else (f"M.2 slot {bay}" if place.get("m2") else f"Bay {bay}")
    return f"{where} ({place['model']})" if place.get("model") else where


def _where(dev: str) -> dict[str, Any]:
    """{bay, m2, model} of a drive: the bay map and the cached drive list (nothing is woken)."""
    from backend.hardware import disks
    from backend.services import drive_replace_guide

    out: dict[str, Any] = {"bay": None, "m2": False, "model": ""}
    try:
        bay = drive_replace_guide.bay_of(dev)
        if bay:
            out.update(bay=bay["slot"], m2=bay.get("kind") == "m2")
        out["model"] = disks._drive_model(dev)  # the cached list: a sleeping drive is not woken
    except (OSError, RuntimeError, ValueError, KeyError, AttributeError):
        logger.debug("[PoolAlerts] where %s sits could not be read", dev, exc_info=True)
    return out


def _out_of_use() -> dict[str, dict[str, Any]]:
    from backend.services import drive_replace_guide

    try:
        return drive_replace_guide.out_records()
    except (OSError, ValueError):
        logger.debug("[PoolAlerts] the drives taken out of use could not be read", exc_info=True)
        return {}


def _serials() -> dict[str, str]:
    from backend.hardware import disks

    try:
        return disks.drive_serials_by_dev()  # the cached list: a sleeping drive is not woken
    except (OSError, RuntimeError, ValueError, KeyError, AttributeError):
        logger.debug("[PoolAlerts] the drives' serial numbers could not be read", exc_info=True)
        return {}


def _read() -> tuple[list[Any], dict[str, dict[str, Any] | None]]:
    from backend.hardware import drive_signals
    from backend.hardware.pal_storage import get_storage_platform

    adapter = get_storage_platform()
    pools = list(adapter.list_pools())
    drive_signals.note_pools(pools)  # per-drive error counts for Drive Health, read here anyway
    scrubs: dict[str, dict[str, Any] | None] = {}
    for p in pools:
        try:
            scrubs[p.id] = adapter.scrub_result(p)
        except Exception:
            logger.debug("[PoolAlerts] no scrub result for %s", p.id, exc_info=True)
            scrubs[p.id] = None
    return pools, scrubs


def _checked(pools: list[Any], scrubs: dict[str, dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Each pool's last check as the damaged-files list reads it (mkt-b): where the pool is, its
    drives, and what its last scrub found, without the pool objects."""
    out = []
    for p in pools:
        scrub = scrubs.get(p.id) or {}
        out.append(
            {
                "id": str(p.id),
                "name": str(getattr(p, "name", "") or p.id),
                "fs_type": str(getattr(p, "fs_type", "") or ""),
                "mountpoint": str(getattr(p, "mountpoint", "") or ""),
                "devices": [
                    os.path.basename(str(getattr(m, "device", "") or ""))
                    for m in list(getattr(p, "members", None) or [])
                    if getattr(m, "device", "")
                ],
                "state": str(scrub.get("state") or ""),
                "errors": int(scrub.get("errors") or 0),
                # what the drives count since (btrfs read errors outside a check: feat-btrfs-path)
                "member_errors": sum(int(getattr(m, "num_errors", 0) or 0) for m in getattr(p, "members", None) or []),
                "finished_at": scrub.get("finished_at"),
                **({"started_at": scrub["started_at"]} if scrub.get("started_at") else {}),
                "damaged": dict(scrub.get("damaged") or {}),
            }
        )
    return out


def current(max_age: float = CACHE_S, now: float | None = None) -> list[dict[str, Any]]:
    """The problems now, read at most every max_age seconds (the Overview asks often)."""
    now = now or time.time()
    with _cache_lock:
        if now - _cache["at"] < max_age:
            return list(_cache["items"])
    checked = None
    try:
        pools, scrubs = _read()
        items, ok = problems(pools, scrubs, _out_of_use(), _where, now, _serials()), True
        checked = _checked(pools, scrubs)
    except Exception:
        # a read that failed says nothing about the pools: keep what was known (NREL-8)
        logger.debug("[PoolAlerts] could not read the pools", exc_info=True)
        with _cache_lock:
            items = list(_cache["items"])
        ok = False
    with _cache_lock:
        _cache.update(at=now, items=items, ok=ok, failures=0 if ok else int(_cache.get("failures") or 0) + 1)
        if checked is not None:
            _cache["checked"] = checked
            _cache["sizes"] = sizes_of(pools)
    return list(items)


def sizes_of(pools: list[Any]) -> list[dict[str, Any]]:
    """Each pool's name, state and room, as another household box is shown it (ADR 0030 M2)."""
    return [
        {
            "name": str(getattr(p, "name", "") or p.id),
            "state": str(getattr(p, "status", "") or ""),
            "size": int(getattr(p, "total_bytes", 0) or 0),
            "used": int(getattr(p, "used_bytes", 0) or 0),
        }
        for p in pools
    ]


def sizes(max_age: float = CACHE_S, now: float | None = None) -> list[dict[str, Any]]:
    """The pools as read with the problems (current): nothing more is read for them."""
    current(max_age, now)
    with _cache_lock:
        return [dict(p) for p in _cache.get("sizes") or []]


def checks(max_age: float = CACHE_S, now: float | None = None) -> list[dict[str, Any]]:
    """Each pool's last check (scrub) as read with the problems (current): no more is read for it."""
    current(max_age, now)
    with _cache_lock:
        return [dict(c) for c in _cache.get("checked") or []]


# --- alerts ------------------------------------------------------------------------------------
TITLES = {
    "pool_degraded": "Storage pool {subject} is degraded",
    "pool_missing": "Storage pool {subject} was not found",
    "pool_degraded_out": "Storage pool {subject} is degraded because a drive was taken out of use",
    "disk_disabled": "Disk {subject} is {detail}",
    "drive_out_of_use": "{subject} is out of use since {detail}",
    "disk_errors": "Disk {subject} reports {detail} errors",
    "pool_full": "Storage pool {subject} is {detail} full",
    "scrub_errors": "The last check of {subject} found {detail} errors",
    "damaged_files": "Damaged files in {subject}: {detail}",
    "locked_snapshots": "Locked snapshots hold {detail} of {subject} until {until}",
}
ADVICE = {
    "pool_degraded": "Your data has less protection until it is fixed. Open Storage and check the disks.",
    "pool_missing": "Its drives are not connected, or it could not be opened. Its shared folders stay empty until "
    "it is back, and nothing is written in its place. Check the drives, then restart the NAS.",
    "pool_degraded_out": "Your data has less protection until the new drive is in. Finish the replacement in Drive "
    "Health.",
    "disk_disabled": "Replace or reconnect it soon; until then a second failure can lose data.",
    "drive_out_of_use": "Finish the replacement in Drive Health.",
    "disk_errors": "Keep an eye on it in Drive Health; replace it if the errors keep growing.",
    "pool_full": "Delete or move files, or add a disk, before it fills up completely.",
    "scrub_errors": "Some data could not be read back correctly. Check Drive Health and your backups.",
    "damaged_files": "Restore them from a backup or a snapshot, then run the check again: {files}",
    "locked_snapshots": "Nobody can delete them before then. Move or delete other files, or add a drive.",
}


def _lang() -> str:
    from backend.services.notifications import alert_language

    return alert_language()


def _text(item: dict[str, Any], lang: str = "en") -> tuple[str, str]:
    """The alert's title and message, in the household's language when asked (NUX-3)."""
    from backend import i18n

    kind = str(item["kind"])
    params = {k: v for k, v in item.items() if isinstance(v, (str, int, float))}
    if kind == "pool_degraded" and item.get("because") == "out_of_use":
        kind = "pool_degraded_out"
    elif kind == "drive_out_of_use" and item.get("bay") is not None:  # "Bay 2 (WDC WD40EFRX)" in their words
        n = {"n": item["bay"]}
        place = i18n.t("alert.pool.place_m2", "M.2 slot {n}", n, lang) if item.get("m2") else None
        place = place or i18n.t("alert.pool.place_bay", "Bay {n}", n, lang)
        params["subject"] = f"{place} ({item['model']})" if item.get("model") else place
    title = i18n.t(f"alert.pool.{kind}.title", TITLES.get(kind) or kind, params, lang)
    advice = i18n.t(f"alert.pool.{kind}.advice", ADVICE.get(kind, ""), params, lang)
    return title, i18n.t("alert.pool.msg", "{title}. {advice}", {"title": title, "advice": advice}, lang).strip()


# what a check found damaged is listed file by file (mkt-b): its alert opens that list
DAMAGED_LIST = "drives/damaged"


def _what(item: dict[str, Any], kind: str = "") -> dict[str, Any]:
    """What an alert's entry is about, and the place it opens where it is not the storage page. A new
    problem and its daily reminder have other words (written here, in the household's language) and are one
    thing: one card in the bell, and one to silence."""
    text: dict[str, Any] = {
        "kind": f"pool.{kind or item.get('kind')}",
        "params": {"pool": str(item.get("subject") or ""), "id": str(item.get("id") or "")},
    }
    if item.get("serial"):  # a new drive at this name is another drive
        text["params"]["serial"] = str(item["serial"])
    if not kind and item.get("kind") in ("damaged_files", "scrub_errors"):
        text["link"] = DAMAGED_LIST
    return {"text": text}


def _another_drive(prev: dict[str, Any], item: dict[str, Any]) -> bool:
    """Whether a problem known by the same name is now another drive's (swapped while Kiboto was off): the
    drive list gave a serial number both times, and not the same one."""
    old = str((prev.get("item") or {}).get("listed") or "").upper()
    new = str(item.get("listed") or "").upper()
    return bool(old and new) and old != new


def _as_first_told(prev: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    """The item with the serial number its problem was first told with, so that every report of it is one card
    and one silence: a dying drive drops out of the drive list, and one found late gets into it. The list's
    number is noted when it comes later; so is what a problem from before these were kept has now."""
    stored = prev.get("item")
    if "listed" not in item or not isinstance(stored, dict):
        return item
    if "listed" not in stored:
        stored["serial"] = item["serial"]
    stored["listed"] = stored.get("listed") or item["listed"]
    return {**item, "serial": stored["serial"], "listed": stored["listed"]}


def tell_full_again() -> None:
    """A full pool was only written in History, and is wanted in Needs you now: the next check tells it anew."""
    from backend.services.notifications import forget_written

    with locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        full = [pid for pid, s in state.items() if ((s or {}).get("item") or {}).get("kind") == "pool_full"]
        if full:
            atomic_write_json(_state_file(), {k: v for k, v in state.items() if k not in full})
    for pid in full:
        forget_written(pid)


def check_and_alert(now: float | None = None, send=None) -> dict[str, list[str]]:
    """Every CHECK_EVERY_S from the scheduler: new problems alert, critical ones are repeated
    daily, fixed ones get a short note. Returns what was sent, by kind of message."""
    now = now or time.time()
    if send is None and now - _last_check["at"] < CHECK_EVERY_S:
        return {"new": [], "reminded": [], "fixed": []}
    _last_check["at"] = now
    if send is None:
        from backend.services.notifications import send_notification as send
    items = {i["id"]: i for i in current(max_age=0, now=now)}
    from backend.services import monitor_levels

    # an administrator's own pool levels in Monitor tell a full pool instead, once (later-monitor)
    to_monitor = monitor_levels.owns("pool_full")
    if to_monitor:
        items = {k: i for k, i in items.items() if i.get("kind") != "pool_full"}
    sent: dict[str, list[str]] = {"new": [], "reminded": [], "fixed": []}
    if not _cache.get("ok", True):
        # nothing is "fixed" on a failed read; a read that keeps failing is said once (NREL-8)
        if int(_cache.get("failures") or 0) == READ_FAILURES_ALERT:
            from backend import i18n

            lang = _lang()
            send(
                title=i18n.t("alert.pool.unreadable.title", "Kiboto can't read the storage health", None, lang),
                message=i18n.t(
                    "alert.pool.unreadable.msg",
                    "Checking the pools failed several times in a row, so problems may go unnoticed. "
                    "Restart Kiboto; if this stays, look at the storage page.",
                    None,
                    lang,
                ),
                level="warning",
                event_type="storage",
                dedup_key="pool:unreadable",
                text={"kind": "pool.unreadable", "params": {}},
            )
            sent["new"].append("pool:unreadable")
        return sent
    from backend import i18n

    lang = _lang()
    with locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        before = repr(sorted(state.items()))
        for pid, item in items.items():
            prev = state.get(pid)
            another = prev is not None and _another_drive(prev, item)
            if prev is not None and not another:
                item = _as_first_told(prev, item)
            title_en = _text(item)[0]  # kept in the state file, read by people looking at it
            title, message = _text(item, lang)
            worse = prev is not None and item["level"] == "critical" and prev.get("level") != "critical"
            if prev is None or worse or another:
                send(
                    title=i18n.t("alert.pool.new", "Kiboto: {title}", {"title": title}, lang),
                    message=message,
                    level=item["level"],
                    event_type="storage",
                    dedup_key=pid,
                    **_what(item),
                )
                state[pid] = {"first": now, "last_sent": now, "level": item["level"], "title": title_en, "item": item}
                sent["new"].append(pid)
            elif item["level"] == "critical" and now - float(prev.get("last_sent") or 0) >= REMIND_CRITICAL_S:
                send(
                    title=i18n.t("alert.pool.still", "Kiboto: still — {title}", {"title": title}, lang),
                    message=message,
                    level="critical",
                    event_type="storage",
                    dedup_key=f"{pid}:reminder",
                    **_what(item),
                )
                prev.update(last_sent=now, level=item["level"])
                sent["reminded"].append(pid)
            else:
                prev["level"] = item["level"]
        for pid in [p for p in state if p not in items and p.startswith("pool:")]:
            gone = state.pop(pid)
            if to_monitor and (gone.get("item") or {}).get("kind") == "pool_full":
                continue  # not fixed: left to Monitor's own levels
            was = _text(gone["item"], lang)[0] if isinstance(gone.get("item"), dict) else gone.get("title") or pid
            send(
                title=i18n.t("alert.pool.fixed.title", "Kiboto: fixed — {title}", {"title": was}, lang),
                message=i18n.t("alert.pool.fixed.msg", "This storage problem is gone.", None, lang),
                level="info",
                event_type="storage",
                dedup_key=f"{pid}:fixed",
                **_what(gone.get("item") or {"id": pid}, "fixed"),
            )
            sent["fixed"].append(pid)
        if repr(sorted(state.items())) != before:
            atomic_write_json(_state_file(), state)  # only on a change, not every 5 minutes (NPERF-6)
    return sent


# --- the weekly report -------------------------------------------------------------------------
def weekly_report(now: float | None = None, lang: str | None = None) -> tuple[str, str]:
    """A short summary of how the server is doing: pools, drives and backups, in the household's
    language (NUX-3)."""
    from backend import i18n
    from backend.hardware.pal_storage import get_storage_platform
    from backend.state import Z_STATE

    now = now or time.time()
    lang = lang or _lang()
    lines: list[str] = []
    try:
        adapter = get_storage_platform()
        for p in adapter.list_pools():
            if not p.total_bytes:
                continue
            try:
                scrub = adapter.scrub_result(p)
            except Exception:
                scrub = None
            line = i18n.t(
                "alert.weekly.pool",
                "- {name}: {pct}% used, {status}",
                {"name": p.name, "pct": round(p.used_pct), "status": str(p.status).lower()},
                lang,
            )
            if scrub and scrub.get("finished_at"):
                days = int((now - float(scrub["finished_at"])) // 86400)
                line += i18n.t(
                    "alert.weekly.checked",
                    ", last checked {days, plural, one {# day} other {# days}} ago with {errors, plural, one {# error} other {# errors}}",
                    {"days": days, "errors": int(scrub.get("errors") or 0)},
                    lang,
                )
            lines.append(line)
    except Exception:
        logger.debug("[PoolAlerts] weekly report: pools unavailable", exc_info=True)
    with Z_STATE.smart.lock:
        verdicts = Z_STATE.smart.snapshot("verdicts")
    attention = [d for d, v in verdicts.items() if v.get("verdict") in ("now", "soon")]
    if verdicts:
        n = {"fine": len(verdicts) - len(attention), "all": len(verdicts), "list": ", ".join(sorted(attention))}
        lines.append(
            i18n.t("alert.weekly.drives_attention", "- Drives: {fine} of {all} fine; needs attention: {list}", n, lang)
            if attention
            else i18n.t("alert.weekly.drives", "- Drives: {fine} of {all} fine", n, lang)
        )
    try:
        from backend.services.backup_watch import overdue_backups

        late = [b.get("name") or "" for b in overdue_backups(now)]
        lines.append(
            i18n.t("alert.weekly.backups_late", "- Backups: overdue: {list}", {"list": ", ".join(late)}, lang)
            if late
            else i18n.t("alert.weekly.backups_ok", "- Backups: all on time", None, lang)
        )
    except Exception:
        logger.debug("[PoolAlerts] weekly report: backups unavailable", exc_info=True)
    issues = current(max_age=CACHE_S, now=now)
    head = (
        i18n.t("alert.weekly.fine", "Everything looks fine.", None, lang)
        if not issues and not attention
        else i18n.t(
            "alert.weekly.attention",
            "{n, plural, one {# thing needs attention.} other {# things need attention.}}",
            {"n": len(issues) + len(attention)},
            lang,
        )
    )
    for i in issues:
        lines.append(f"! {_text(i, lang)[0]}")
    return i18n.t("alert.weekly.title", "Kiboto weekly health report", None, lang), head + "\n\n" + "\n".join(lines)


def send_weekly_if_due(now: float | None = None, send=None) -> bool:
    """From the scheduler every minute: on Sunday at 9 (local time), once a week."""
    from backend.services.notifications import load_notification_config

    now = now or time.time()
    cfg = load_notification_config()
    if not cfg.get("weekly_report", True):
        return False
    t = time.localtime(now)
    if t.tm_wday != int(cfg.get("weekly_day", WEEKLY_DAY)) or t.tm_hour != int(cfg.get("weekly_hour", WEEKLY_HOUR)):
        return False
    with locked_json(_state_file()):
        state = read_json(_state_file(), {}) or {}
        if now - float(state.get("_weekly_at") or 0) < 6 * 86400:
            return False
        state["_weekly_at"] = now
        atomic_write_json(_state_file(), state)
    if send is None:
        from backend.services.notifications import send_notification as send
    title, message = weekly_report(now)
    send(title=title, message=message, level="normal", event_type="health", dedup_key="weekly_health")
    return True
