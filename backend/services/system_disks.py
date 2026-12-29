"""One or two system disks, the web process's side (Kiboto OS): what the page shows, and the alert when
one of two fails. Root does the work and all checking (system_disk_pair, through the host door)."""

from __future__ import annotations

import os
import threading
import time
from collections.abc import Callable
from typing import Any

from backend import door
from backend.config import HOST_SYS, logger
from backend.hardware.disks import cached_smart_detail
from backend.services import boot_environments, system_disk_care, system_disk_home, system_disk_pair

# restarts the machine ("reboot"), or switches it off, the way the power menu does: put here by the web
# side's routes. The second argument: whatever else runs, once it has waited long enough.
power: Callable[[str, bool], bool] | None = None
LOOK_EVERY = 10.0
_following = threading.Lock()

REMIND_SECS = 86400  # a disk that failed is said again once a day while it lasts, like a pool's


def _known(disk: dict[str, Any]) -> dict[str, Any]:
    """Where the drive sits and how worn it is, from what Kiboto knows already: no drive is read."""
    from backend.services.drive_replace_guide import bay_of

    dev = str(disk.get("dev") or "")
    if not dev:
        return disk
    seen = (cached_smart_detail(dev, system_disk_care.WORN_FOR) or {}).get("nvme_endurance") or {}
    return {**disk, "place": bay_of(dev), "worn": seen.get("percentage_used")}


def page() -> dict[str, Any]:
    """The system disk or disks, the work that runs, and the other disks with why they can't be used."""
    seen = door.via("sysdisks.look", system_disk_pair.look_here)
    failed_at = system_disk_care.state().get("pair_failed_at")
    since = float(seen.get("since") or 0)
    copies = boot_environments._read_status("").get("copies") or [] if since else []
    return {
        **seen,
        "disks": [_known(d) for d in seen.get("disks") or []],
        "others": [_known(d) for d in seen.get("others") or []],
        "failed_at": failed_at if seen.get("state") == "failed" else None,
        # copies of the system from before the second disk: they start only while both are there
        "old_copies": any(float(c.get("made_at") or 0) < since for c in copies),
    }


def add(disk: str, seen: str, user_id: str, password: str) -> dict[str, Any]:
    """Root checks the password and the disk, then begins; PermissionError and SaidError are refusals."""
    args = {"disk": disk, "seen": seen, "user_id": user_id, "password": password}
    res = door.via("sysdisks.add", system_disk_pair.add_here, **args)
    system_disk_care._keep(pair_began=int(time.time()))
    return res


def remove(disk: str, user_id: str, password: str) -> dict[str, Any]:
    """Root checks the password and that both work, then begins; refuses as add does."""
    args = {"disk": disk, "user_id": user_id, "password": password}
    return door.via("sysdisks.remove", system_disk_pair.remove_here, **args)


def leave() -> dict[str, Any]:
    return door.via("sysdisks.leave", system_disk_pair.leave_here)


def move(disk: str, seen: str, user_id: str, password: str) -> dict[str, Any]:
    """Root checks the password and the disk, then copies; the restart at the end is asked for here."""
    args = {"disk": disk, "seen": seen, "user_id": user_id, "password": password}
    res = door.via("sysdisks.move", system_disk_home.move_here, **args)
    system_disk_care._keep(move_began=int(time.time()))
    _follow()
    return res


def stop(disk: str, user_id: str, password: str) -> dict[str, Any]:
    args = {"disk": disk, "user_id": user_id, "password": password}
    res = door.via("sysdisks.stop", system_disk_home.stop_here, **args)
    system_disk_care._keep(move_began=None)
    return res


def _follow() -> None:
    threading.Thread(target=follow, daemon=True, name="system-disk-restart").start()


def follow(sleep: Callable[[float], Any] = time.sleep) -> str:
    """Waits until everything is copied, then restarts the machine; one at a time. "" when another one
    waits already, else how it ended."""
    if power is None or not _following.acquire(blocking=False):
        return ""
    try:
        while True:
            job = door.via("sysdisks.look", system_disk_pair.look_here).get("job") or {}
            if job.get("kind") != "move" or job.get("failed") or job.get("step") in ("over", "arrive"):
                return "ended"
            if job.get("step") == "ready" and not job.get("running"):
                try:
                    if power("shutdown" if job.get("bios") else "reboot", False):
                        return "restarts"
                    logger.warning("[System disks] the restart after the copy did not start; tried again")
                except (OSError, ValueError, RuntimeError) as e:  # packages are changed, or other work runs
                    logger.info("[System disks] the restart after the copy waits: %s", e)
            sleep(LOOK_EVERY)
    except (OSError, ValueError, RuntimeError) as e:  # the door is away: the ten-minute round begins again
        logger.info("[System disks] the move could not be followed: %s", e)
        return "lost"
    finally:
        _following.release()


def two() -> bool:
    """Whether the system's file system spans two disks, from the kernel's own list: asked every ten
    minutes on every machine, so nothing is started for it."""
    source = str(boot_environments.detect_root_layout().get("root_source") or "")
    part = os.path.basename(os.path.realpath(source))
    top = os.path.join(HOST_SYS, "fs", "btrfs")
    try:
        for name in os.listdir(top):
            if part in _names(os.path.join(top, name, "devices")):
                return len(_names(os.path.join(top, name, "devinfo"))) > 1
    except OSError:
        logger.debug("[System disks] the kernel's list could not be read", exc_info=True)
    return False


def _names(folder: str) -> list[str]:
    try:
        return os.listdir(folder)
    except OSError:
        return []


def tick(now: float | None = None) -> str:
    """Every ten minutes with the clean-up's round: "failed", "still" or "fixed" when it was said."""
    kept = system_disk_care.state()
    if kept.get("move_began"):
        return _moved()
    if kept.get("pair_began"):
        return _finished()
    if not two():
        if kept.get("pair_failed_at"):  # gone on with one: nothing to say
            system_disk_care._keep(pair_failed_at=None, pair_told_at=None)
        return ""
    now = time.time() if now is None else now
    door.via("sysdisks.check", system_disk_pair.check_here)
    seen = door.via("sysdisks.look", system_disk_pair.look_here)
    bad = next((d for d in seen["disks"] if d["state"] in ("missing", "errors")), None)
    if bad is None or seen["state"] != "failed":
        if not kept.get("pair_failed_at") or seen["state"] in ("filling", "unsure"):
            return ""
        system_disk_care._keep(pair_failed_at=None, pair_told_at=None)
        _tell("mended", "")
        return "fixed"
    if now - float(kept.get("pair_told_at") or 0) < REMIND_SECS:
        return ""
    system_disk_care._keep(pair_failed_at=kept.get("pair_failed_at") or int(now), pair_told_at=int(now))
    _tell("failed", str(bad.get("model") or bad.get("id") or ""))
    return "still" if kept.get("pair_failed_at") else "failed"


def _finished() -> str:
    """The page says anyone may leave it while a disk is filled: how it ended is a note of its own."""
    seen = door.via("sysdisks.look", system_disk_pair.look_here)
    job = seen.get("job")
    if job and not job.get("failed"):
        return ""
    system_disk_care._keep(pair_began=None)
    what = (
        ("unfinished_in" if job.get("joined") else "unfinished")
        if job
        else "added"
        if seen.get("state") == "two"
        else ""
    )
    if what:
        _tell(what, str((job or {}).get("model") or ""))
    return what


def _moved() -> str:
    """On either disk after the restart: how the move ended. While it copies: that the restart is not
    forgotten when Kiboto itself was restarted meanwhile."""
    seen = door.via("sysdisks.look", system_disk_pair.look_here)
    job = seen.get("job") or {}
    if job and not job.get("failed"):
        if job.get("step") not in ("over", "arrive"):
            _follow()
        return ""
    system_disk_care._keep(move_began=None)
    what = "left" if seen.get("left") else "not_moved" if job else "moved" if seen.get("moved") else ""
    if what:
        _tell(what, str((seen.get("left") or job).get("model") or ""))
    return what


SAID = {
    "moved": (
        "Kiboto runs from the new disk",
        "The old one still holds everything as it was. Keep it for a few days, then use it for something else.",
    ),
    "not_moved": (
        "Kiboto did not move to the new disk",
        "Kiboto runs from the old disk as before, and nothing is lost. The System disk page says why.",
    ),
    "left": (
        "This is the old system disk",
        "Kiboto moved to {name}, but the machine started from the old disk. What changed since is only on the "
        "new one. Restart, and choose the new disk in the machine's start menu.",
    ),
    "added": ("Two disks hold Kiboto now", "Both hold the same. If one fails, Kiboto keeps running."),
    "unfinished": (
        "The second system disk was not finished",
        "Kiboto runs from the same disk as before. The System disk page says why.",
    ),
    "unfinished_in": (
        "The second system disk was not finished",
        "Leave both disks in: a part of Kiboto may be only on one of them. The System disk page says how it goes on.",
    ),
    "failed": (
        "One of the two system disks has failed",
        "{name} doesn't work any more. Kiboto runs from the other one, and nothing is lost. "
        "Put a new disk in on the System disk page.",
    ),
    "mended": ("Both system disks work", "Both hold the same again. If one fails, Kiboto keeps running."),
}


def _tell(what: str, name: str) -> None:
    from backend.services.notifications import alert_text, send_notification

    title, said = SAID[what]
    send_notification(
        title,
        said.format(name=name),
        level={
            "failed": "critical",
            "unfinished": "warning",
            "unfinished_in": "warning",
            "not_moved": "warning",
            "left": "warning",
        }.get(what, "info"),
        event_type="storage",
        dedup_key=f"system_disk_{what}",  # gitleaks:allow (a text key)
        text=alert_text(f"system_disk_{what}", name=name),
        url=system_disk_care.PAGE,
    )
