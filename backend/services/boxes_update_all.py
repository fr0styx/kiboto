"""Several Kiboto boxes from one place (ADR 0030), batch M5: Update all boxes, one at a time.

A person here who may update Kiboto here (system:power or system:manage) starts it. The boxes it takes are
the household's own that let this box manage them (not paused), the person is linked on, that said an
update waits and that can do it from here (Kiboto OS, `manage.update.apply`); this box itself is updated
from its own Settings. One box at a time, in name order:

1. it is asked to update (the same action as its own Update Kiboto, checked there with the linked
   account's rights; its own update keeps its health gate and way back);
2. its job is followed until it has started (or the box went away to restart);
3. it must answer again on a newer version than before (`manage.caps`), within 30 minutes;
4. it must pass its checks: it answers as watched, and no urgent alert came that it did not have before.

Only then does the next box start. At the first box that fails, the run stops there and says why; the
boxes after it are not asked. Nothing is queued: a run lives in this process (a restart here ends it) and
one runs at a time. Each start and end is in this box's security log; each box's update is logged as any
action (boxes.action here, boxes.remote_action there, a message to that box's administrators).
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.config import logger
from backend.services import boxes_act, boxes_ask, boxes_console, peer_link

OP = "manage.update.apply"
JOB_POLL = 5.0
JOB_MAX = 1200.0  # the update's download and apply, before the box restarts
BACK_POLL = 15.0
BACK_MAX = 1800.0  # back on the new version within this long
STEP_STATES = ("waiting", "updating", "restarting", "checking", "done", "failed", "skipped")

_lock = threading.Lock()
_run: dict[str, Any] = {"running": False, "steps": [], "stopped": "", "by": "", "at": None, "ended": None}
_sleep = time.sleep
_clock = time.monotonic


class UpdateAllError(RuntimeError):
    def __init__(self, key: str, message: str, status: int = 409):
        super().__init__(message)
        self.key = key
        self.status = status


def _sub(d: Any, key: str) -> dict[str, Any]:
    v = d.get(key) if isinstance(d, dict) else None
    return v if isinstance(v, dict) else {}


def candidates(uid: str) -> list[dict[str, Any]]:
    """The boxes a run would update, as last seen (no box is asked)."""
    out = []
    for card in boxes_console.listing().get("boxes") or []:
        there, ov = _sub(card, "there"), _sub(card, "overview")
        waiting = _sub(ov, "kiboto_update")
        if (
            card.get("state") == "ok"
            and there.get("manage")
            and not there.get("paused")
            and OP in (card.get("ops") or [])
            and _sub(card, "features").get("os_updates")
            and waiting.get("waiting")
            and boxes_act.linked_as(card["id"], uid)
        ):
            out.append(
                {
                    "id": card["id"],
                    "name": str(card.get("name") or "")[:80],
                    "from": str(card.get("version") or ov.get("version") or "")[:40],
                    "to": str(waiting.get("latest") or "")[:40],
                    "state": "waiting",
                    "why": "",
                }
            )
    return out


def state() -> dict[str, Any]:
    """The last run as the window shows it: running, steps (id, name, from, to, state, why), stopped."""
    with _lock:
        return {**_run, "steps": [dict(s) for s in _run["steps"]]}


def start(actor: dict[str, str], ip: str = "") -> dict[str, Any]:
    """Starts updating every box that may be updated from here, one at a time (in the background)."""
    with _lock:
        if _run["running"]:
            raise UpdateAllError("boxes_update_running", "Update all boxes is running already.")
        steps = candidates(actor["uid"])
        if not steps:
            raise UpdateAllError("boxes_nothing_to_update", "No box that this box may manage waits for an update.")
        _run.update(running=True, steps=steps, stopped="", by=actor["username"], at=time.time(), ended=None)
    boxes_act.audit("boxes.update_all", actor["username"], ip, boxes=[s["name"] for s in steps], result="started")
    threading.Thread(target=_go, args=(actor, ip), daemon=True, name="boxes-update-all").start()
    return state()


def _set(step: dict[str, Any], st: str, why: str = "") -> None:
    with _lock:
        step.update(state=st, why=why)


def _go(actor: dict[str, str], ip: str) -> None:
    stopped = ""
    for step in list(_run["steps"]):
        if stopped:
            _set(step, "skipped")
            continue
        try:
            why = _one(step, actor, ip)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            logger.warning("[Boxes] Update all boxes stopped at %s", step["name"], exc_info=True)
            why = "failed"
        if why:
            _set(step, "failed", why)
            stopped = step["id"]
        else:
            _set(step, "done")
    with _lock:
        _run.update(running=False, stopped=stopped, ended=time.time())
    done = [s["name"] for s in _run["steps"] if s["state"] == "done"]
    boxes_act.audit(
        "boxes.update_all", actor["username"], ip, boxes=done, result=f"stopped: {stopped}" if stopped else "done"
    )


def _urgent(peer: str) -> set[str]:
    entry = boxes_console.look(peer) or {}
    items = _sub(entry, "alerts").get("items") or []
    return {str(i.get("id") or "") for i in items if isinstance(i, dict) and i.get("level") == "critical"}


def _one(step: dict[str, Any], actor: dict[str, str], ip: str) -> str:
    """Updates one box and waits until it is back and passed its checks. "" when it did, else why not."""
    peer = step["id"]
    before = _urgent(peer)
    _set(step, "updating")
    req = boxes_ask.new_req()
    try:
        try:
            out = boxes_ask.act(peer, OP, "", actor, req, ip)
        except boxes_ask.AskError as e:
            if e.key != "boxes_not_sure":
                raise
            out = boxes_ask.act(peer, OP, "", actor, req, ip)  # the same id: never done twice there
    except boxes_ask.AskError as e:
        return e.key.removeprefix("boxes_")
    why = _started(peer, str(out.get("job") or ""))
    if why:
        return why
    _set(step, "restarting")
    why = _back(peer, step["from"])
    if why:
        return why
    _set(step, "checking")
    entry = boxes_console.look(peer, force=True, fresh_caps=True) or {}
    if entry.get("state") != "ok":
        return "not_back"
    if _urgent(peer) - before:
        return "urgent"
    return ""


def _started(peer: str, job: str) -> str:
    """Follows the update's job there until it has started ("" ) or failed (why). A box that stops
    answering is restarting into the new version."""
    end = _clock() + JOB_MAX
    while _clock() < end:
        try:
            found = boxes_ask.job(peer, job)
        except boxes_ask.AskError:
            return ""  # gone to restart (or the job ended with the old process)
        if found.get("state") == "done":
            return ""
        if found.get("state") == "failed":
            return str(found.get("error") or "failed")
        _sleep(JOB_POLL)
    return "too_long"


def _back(peer: str, before: str) -> str:
    """Waits until that box answers on another version than `before` ("" ), else why not."""
    end = _clock() + BACK_MAX
    answered = False
    while _clock() < end:
        _sleep(BACK_POLL)
        try:
            caps = peer_link.call(peer, "manage.caps")
        except peer_link.LinkError:
            continue
        answered = True
        version = str(caps.get("kiboto_version") or "") if isinstance(caps, dict) else ""
        if version and version != before:
            return ""
    return "kept_old" if answered else "not_back"
