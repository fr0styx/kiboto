"""The System disk page (Settings, System) and the clean-up that runs by itself.

system_disk_clean does the work, as root. Here is what the web process adds: the switch, what the
last clean-up did, when one runs by itself, and the note about it.

By itself: once the disk is FULL_PCT full, when no job a person or a schedule started is running (a
photo index or thumbnails may run for days, so those do not count). Then not again until the disk was
under CALM_PCT, or a week later: on a disk that stays full for another reason it would find nothing
every ten minutes and say so every time."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from backend import door, runtime
from backend.config import DATA_DIR, HOST_SYS, logger
from backend.fsutil import atomic_write_json, json_locked, read_json
from backend.services import boot_environments, system_disk_clean

STATE_FILE = os.path.join(DATA_DIR, "system_disk.json")
FULL_PCT, CALM_PCT = 85, 80
AGAIN_SECS = 7 * 86400
WORN_FOR = 7 * 86400  # a drive wears slowly: the last reading of a week is good enough
PAGE = "/#/settings/system/disk"
QUIET_JOBS = {"ai_index", "ai_reindex", "faces", "thumbnails", "captions"}  # days of low-priority work

_ONE = threading.Lock()  # one clean-up at a time in this process; the door allows one as well
_UNSAVED: dict[str, Any] = {}  # what a full disk did not take: kept until it can be written


class Busy(RuntimeError):
    """A clean-up is running already."""


def _path() -> str:
    return STATE_FILE  # read at call time: tests point it elsewhere


def state() -> dict[str, Any]:
    data = read_json(_path(), {})
    return {**(data if isinstance(data, dict) else {}), **_UNSAVED}


@json_locked(lambda *a, **k: _path())
def _save(**fields: Any) -> None:
    data = read_json(_path(), {})
    atomic_write_json(_path(), {**(data if isinstance(data, dict) else {}), **_UNSAVED, **fields})
    _UNSAVED.clear()


def _keep(**fields: Any) -> None:
    """Saves, or remembers until the next save when the disk takes nothing."""
    try:
        _save(**fields)
    except OSError as e:
        _UNSAVED.update(fields)
        logger.warning("[System disk] the last clean-up is remembered only until a restart: %s", e)


def by_itself() -> bool:
    return state().get("by_itself") is not False


def set_by_itself(on: bool) -> None:
    _save(by_itself=bool(on))


def drive() -> dict[str, Any] | None:
    """The drive the system is on, from what Kiboto knows already: nothing is read from the drive."""
    from backend.hardware import blockdev
    from backend.hardware.disks import cached_smart_detail
    from backend.services.drive_alerts import life_left
    from backend.services.drive_replace_guide import bay_of
    from backend.state import Z_STATE

    disks = blockdev.disks_for_path("/") or []
    if not disks:
        return None
    dev = disks[0]
    verdict = Z_STATE.smart.snapshot("verdicts").get(dev) or {}
    seen = (cached_smart_detail(dev, WORN_FOR) or {}).get("nvme_endurance") or {}
    worn, left = seen.get("percentage_used"), life_left(verdict)
    if worn is None and left is not None:
        worn = 100 - left
    kind = "nvme" if dev.startswith("nvme") else "hdd" if blockdev.is_rotational(dev) else "ssd"
    return {
        "dev": dev,
        "kind": "virtual" if dev.startswith("vd") else kind,
        "size": _size(dev),
        "place": bay_of(dev),
        "worn": worn,
        "verdict": str(verdict.get("verdict") or "unknown"),
        "label": str(verdict.get("label") or ""),
        "label_key": str(verdict.get("label_key") or "unknown"),
        "count": len(disks),
    }


def _size(dev: str) -> int:
    try:
        with open(f"{HOST_SYS}/block/{dev}/size", encoding="ascii") as f:
            return int(f.read()) * 512
    except (OSError, ValueError):
        return 0


def page() -> dict[str, Any]:
    """Everything the page shows."""
    seen = door.via("system_disk.look", system_disk_clean.look)
    return {
        **seen,
        "drive": drive(),
        "running": _ONE.locked(),
        "by_itself": by_itself(),
        "full_at": FULL_PCT,
        "last": state().get("last"),
    }


def clean(alone: bool = False, now: float | None = None) -> dict[str, Any]:
    """Removes what the page lists. Raises Busy when a clean-up runs already; {"waits": why} and
    nothing removed while something else owns the system."""
    if not _ONE.acquire(blocking=False):
        raise Busy("the system disk is being cleaned up already")
    try:
        res = door.via("system_disk.clean", system_disk_clean.clean)
    finally:
        _ONE.release()
    if not res.get("waits"):
        last = {"at": int(time.time() if now is None else now), "by_itself": alone, "bytes": res["bytes"]}
        _keep(last={**last, "about": bool(res["about"])})
    return res


# --- by itself ------------------------------------------------------------------------------------


def _others_at_work() -> bool:
    """A running copy, backup, restore or check of a drive: the clean-up waits for it. A locked or
    unlocked encrypted folder is no reason to wait (it stays unlocked for weeks)."""
    from backend.services import drive_burn_in, drive_check
    from backend.services.jobs import job_manager

    jobs = [j for j in job_manager.list(everyone=True)["active"] if j.get("kind") not in QUIET_JOBS]
    return bool(jobs or drive_check.active() or drive_burn_in.running_count())


def _rests(pct: float, now: float) -> bool:
    """Whether the last clean-up by itself is still too recent for another one."""
    kept, last = state(), system_disk_clean.last_result()
    done = float(kept.get("alone_at") or 0)
    # a full disk may not have taken the state before a restart; root's own note is in memory
    if float(last.get("after") or 0) >= FULL_PCT:
        done = max(done, float(last.get("at") or 0))
    if done <= float(kept.get("calm_at") or 0):
        return False
    if pct < CALM_PCT:
        _keep(calm_at=int(now))
        return False
    return 0 <= now - done < AGAIN_SECS


def tick(now: float | None = None) -> str:
    """Every ten minutes (scheduler): what was done, "" when nothing was."""
    now = time.time() if now is None else now
    if not runtime.managed_host() or not by_itself():
        return ""
    layout = boot_environments.detect_root_layout()
    pct = float(system_disk_clean.fill(layout).get("pct") or 0)
    if _rests(pct, now) or pct < FULL_PCT or _others_at_work():
        return ""
    try:
        res = clean(alone=True, now=now)
    except Busy:
        return ""
    if res.get("waits"):
        return ""  # asked again in ten minutes
    _keep(alone_at=int(now))
    return _tell(res)


WHAT = {  # what went, in the order of the page
    "packages": "update packages",
    "logs": "old system logs",
    "versions": "old versions",
    "packages_logs": "update packages and old system logs",
    "packages_versions": "update packages and old versions",
    "logs_versions": "old system logs and old versions",
    "packages_logs_versions": "update packages, old system logs and old versions",
}


def _tell(res: dict[str, Any]) -> str:
    """One note: what came free, or that the disk is still full and Kiboto may remove nothing more.
    Its values are readings alone (figures, and what went as `value`), so that the same note next
    month counts as the same thing."""
    from backend import i18n
    from backend.services.notifications import alert_text, send_notification

    gone = [i["id"] for i in res["items"] if i["count"]]
    freed = f"{res['bytes'] / 1e9:.1f}"
    was, pct = round(res["before"]), round(res["after"])
    said = WHAT.get("_".join(gone), "")
    what = i18n.ref("alert.system_disk.what_" + "_".join(gone), said) if gone else None
    if res["after"] < FULL_PCT and gone:
        send_notification(
            "The system disk was cleaned up",
            f"It was {was} % full. {freed} GB came free: {said}. Now it is {pct} % full.",
            level="info",
            event_type="storage",
            dedup_key="system_disk_cleaned",  # gitleaks:allow (a text key)
            text=alert_text("system_disk_cleaned", used=was, freed=freed, pct=pct, value=what),
            url=PAGE,
        )
        return "cleaned"
    if res["after"] < FULL_PCT:
        return ""  # room came from elsewhere meanwhile
    send_notification(
        f"The system disk is still {pct} % full",
        f"{freed} GB came free: {said}. That was all Kiboto may remove by itself."
        if gone
        else "There was nothing left that Kiboto may remove by itself.",
        level="warning",
        event_type="storage",
        dedup_key="system_disk_full",
        text={
            "title_key": "alert.system_disk_full.title",  # gitleaks:allow (a text key)
            "msg_key": f"alert.system_disk_full.{'msg' if gone else 'nothing'}",  # gitleaks:allow (a text key)
            "params": {"freed": freed, "pct": pct, **({"value": what} if gone else {})},
        },
        url=PAGE,
    )
    return "full"
