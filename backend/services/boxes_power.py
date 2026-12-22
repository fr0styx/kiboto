"""Several Kiboto boxes from one place (ADR 0030), batch M5: the managed box's side of Kiboto's own update,
restart and shut down, a backup now, a drive's short self-test and a pool's scrub, asked by a household box
given `manage`.

Each is one more action of boxes_act (the same checks: the household link with `manage`, not paused, the
person there linked to an active account here holding the action's scope now, a `req` id, 20 a minute, the
security log with both people's names). Each runs this box's own existing code: the update through the
update routes (their check first, then the same apply as Settings › Updates, with its health gate and way
back), restart and shut down through the power routes (machines first), a backup through
offsite_backup.start_backup, the self-test through disks.run_disk_smart_test and the scrub through the
storage route. Those in the API layer are added by backend/api/boxes_doers.py.

Kiboto's update, restart and shut down are told to this box's administrators before they start (security
messages), and only on Kiboto OS: a Companion's host is not Kiboto's to update, restart or switch off.
Restart and shut down start a few seconds after the answer, so the asking box hears that they began and the
message and the log line are written first.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections.abc import Callable
from typing import Any

from backend.config import logger
from backend.services import boxes_act, peer_link

POWER_DELAY = 8.0  # seconds between the answer and the restart or shut down
_REPO = re.compile(r"^[a-z0-9][a-z0-9-]{0,40}$")  # an off-site backup's id (offsite_backup._ID)
_POOL = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,63}$")  # a pool's name (no path, no leading dash)
_DEV = re.compile(r"^[a-z][a-z0-9]{1,31}$")

# op -> (any of these scopes, here and on the console box; the console's confirmation)
ACTIONS: dict[str, tuple[tuple[str, ...], str]] = {
    "manage.update.apply": (("system:power", "system:manage"), "boxes.kiboto_update"),
    "manage.power.restart": (("system:power",), "boxes.power_restart"),
    "manage.power.shutdown": (("system:power",), "boxes.power_shutdown"),
    "manage.backup.run": (("backup:manage",), ""),
    "manage.drive.smart_short": (("storage:admin",), "boxes.drive_test"),
    "manage.pool.scrub": (("storage:admin",), "boxes.pool_scrub"),
}
# what the console holds the away alert for after asking (the box is expected to go away)
HOLDS = ("manage.update.apply", "manage.power.restart", "manage.power.shutdown")

boxes_act.TARGETS.update(
    {
        "update": lambda target: target == "",
        "power": lambda target: target == "",
        "backup": _REPO.match,
        "drive": _DEV.match,
        "pool": lambda target: bool(_POOL.match(target)) and ".." not in target,
    }
)


def on_kiboto_os() -> None:
    """Kiboto's own update, restart and shut down only where Kiboto is the system (manage.caps says so)."""
    from backend import runtime

    if runtime.edition() != "os":
        raise boxes_act.Refused("on_the_box", "This box runs beside another system: do this on that system.")


def _box_name(person: dict[str, Any]) -> str:
    rec = peer_link.link(str(person.get("from_peer") or "")) or {}
    return str(rec.get("name") or "Kiboto")[:64]


WORDS = {
    "boxes_update": ("Kiboto updates, started from {box}", "{person} on {box} started Kiboto's update to {what} here."),
    "boxes_restart": ("Restarted from {box}", "{person} on {box} restarted this box. It is back in a few minutes."),
    "boxes_shutdown": (
        "Shut down from {box}",
        "{person} on {box} shut this box down. It stays off until its power button is pressed or it is woken.",
    ),
}


def tell(kind: str, person: dict[str, Any], what: str = "") -> None:
    """Tells this box's administrators (a security message) that another box started an update, a
    restart or a shut down here, and by whom."""
    from backend.services import notifications

    params = {"box": _box_name(person), "person": str(person.get("from_person") or "")[:64], "what": what[:40]}
    title, message = (w.format(**params) for w in WORDS[kind])
    try:
        notifications.send_notification(
            title,
            message,
            level="warning",
            event_type="security",
            dedup_key=f"{kind}:{params['box']}:{int(time.time() // 60)}",
            text={"title_key": f"ev.{kind}.title", "msg_key": f"ev.{kind}.msg", "params": params},
            url="/#/away",
        )
    except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error):
        logger.warning("[Boxes] could not tell the administrators about %s", kind, exc_info=True)


def later(fn: Callable[[], Any], delay: float = POWER_DELAY) -> None:
    """Runs a restart or shut down a few seconds from now, in the background."""

    def run() -> None:
        time.sleep(delay)
        try:
            fn()
        except boxes_act.RUN_ERRORS:
            logger.warning("[Boxes] a restart or shut down asked from another box did not start", exc_info=True)

    threading.Thread(target=run, daemon=True, name="boxes-power").start()


# --- what the services' actions do -----------------------------------------------------------------------
def _backup(target: str, person: dict[str, Any]) -> dict[str, Any]:
    """An off-site backup now, as a job here (its progress and result show in Jobs on this box)."""
    from backend.services import offsite_backup

    try:
        out = offsite_backup.start_backup(target, owner=str(person.get("username") or "") or None)
    except KeyError as e:
        raise boxes_act.Refused("failed", "There is no such backup on this box.") from e
    except offsite_backup.BusyError as e:
        raise boxes_act.Refused("busy", str(e)[:200]) from e
    return {"started": bool(out.get("job"))}


def _smart_short(target: str, _person: dict[str, Any]) -> dict[str, Any]:
    """A drive's short self-test (about two minutes; a sleeping drive wakes for it, which the console's
    confirmation says). Its result shows in Drive Health here and in the box's alerts."""
    from backend.hardware import disks

    out = disks.run_disk_smart_test(target, "short") or {}
    if not out.get("success"):
        raise boxes_act.Refused("failed", str(out.get("error") or out.get("output") or "")[:200])
    return {}


for _op, (_scopes, _confirm) in ACTIONS.items():
    boxes_act.register(_op, _scopes, _confirm)
boxes_act.DOERS.update({"manage.backup.run": _backup, "manage.drive.smart_short": _smart_short})
