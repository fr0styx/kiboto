"""Kiboto OS: a restart at 03:00 when an update needs one ("Restart tonight").

A person asks for one night, or the setting "Restart when an update needs it" plans each one itself (off
by default). Nothing else restarts this machine on its own. The loop of the power schedule asks `tick`
once a minute, so the two never act at the same moment.

From 03:00 on it looks (night_look): free, it looks again two minutes later, because other work starts at
03:00 as well; then the machines are shut down (night_machines), it looks a last time, and the machine
restarts. Not free, it tries again every five minutes until 05:00, and then not that night. A machine
that does not stop is never turned off by force: everything keeps running and the note names it. A 03:00
that was missed is not made up.
"""

from __future__ import annotations

import datetime as dt
import time
from collections.abc import Callable
from typing import Any

from backend import runtime
from backend.config import logger
from backend.errors import SaidError
from backend.services import host_power, night_look, night_machines, night_own_work, night_state, power_schedule
from backend.services.jobs import RUN
from backend.services.night_look import Reason
from backend.services.security_updates import new_kernel, restart_needs
from backend.services.term_sessions import boot_id

AGAIN_SECS = 290  # every five minutes; the loop looks a moment later each time
SURE_SECS = 110  # free twice, two minutes apart
QUIET_UNTIL = 6  # a power schedule that switches off before this hour finishes the update itself
STOPS = 2  # how often the machines are shut down in one night when work keeps starting meanwhile
GOING_DOWN_SECS = 600  # the restart was asked for and the machine still runs: it did not come to it
LATE_SECS = 3600  # how long a machine that did not stop in time is watched
BRING_BACK_SECS = 600  # how long a machine that does not start again is tried
HOLD_OFF_DAYS = 7  # by itself, after a night a machine or the system refused
BLOCKED_SECS = 600
_blocked = {"until": 0.0}  # by itself: nothing to plan here now, look again later
StartVm = Callable[[str], str]


def _now() -> dt.datetime:
    return dt.datetime.now()


# --- planning ----------------------------------------------------------------------------------------


def switches_off_first(night: str, now: dt.datetime) -> dict[str, str] | None:
    """The power schedule turns this machine off before the morning of that night: off and on again
    finishes the updates, and two actions in one night are one too many."""
    off = power_schedule.next_off(now)
    morning = night_state.starts(night).replace(hour=QUIET_UNTIL)
    return off and {"off_at": off["off_at"], "wake_at": off["wake_at"]} if off and off["at"] < morning else None


def _plan(night: str, by: str, needs: list[str]) -> dict[str, Any]:
    return {"night": night, "by": by, "boot": boot_id(), "needs": needs}


def _unplan(night: str = "", by: str = "", **more: Any) -> bool:
    """No plan any more: what the bell said beforehand is over too. False when it was not there any more, or
    not the one meant (night_state.end_plan)."""
    from backend.state import settle_events

    done = night_state.end_plan(night, by, **more)
    if done:
        settle_events("update_night_planned")
    return done


def plan(who: str) -> dict[str, Any]:
    """A person asks for the next 03:00. SaidError when nothing waits for a restart or it cannot be."""
    needs = restart_needs()
    if needs is None:
        raise SaidError("Nothing waits for a restart any more.", "night_nothing")
    now = _now()
    night = night_state.next_night(now)
    if night_look.never() or switches_off_first(night, now):
        raise SaidError("This machine can't restart by itself that night. Updates says why.", "night_cannot")
    night_state.change(plan=_plan(night, "person", needs), skip="", last=None)
    _event("info", f"{who} asked for a restart at 03:00 to finish updates.", "asked", who)
    return view()


def call_off(who: str) -> dict[str, Any]:
    """Not that night. What Kiboto plans by itself goes on with the night after. Once the restart was asked
    for it is too late, and the page goes on saying that it restarts."""
    planned = night_state.state()["plan"]
    if planned and _unplan(planned["night"], skip=planned["night"]):
        _event("info", f"{who} called off the restart at 03:00.", "called_off", who)
    return view()


def set_auto(on: bool, who: str = "") -> dict[str, Any]:
    """ "Restart when an update needs it". Off drops only what Kiboto planned itself."""
    before = night_state.state()["auto"]
    night_state.change(auto=bool(on))
    if not on:
        _unplan(by="kiboto")
    if on != before:
        words = f"{who} turned “Restart when an update needs it” {'on' if on else 'off'}."
        _event("info", words, "auto_on" if on else "auto_off", who)
    _blocked["until"] = 0.0
    if on:
        _plan_itself(night_state.state(), _now())
    return view()


def _held_off(st: dict[str, Any], needs: list[str], now: dt.datetime) -> bool:
    """By itself, not again for what a night restart did not settle: the same packages ask for one right after
    it, or the last night a machine did not stop (every night the others would be shut down for nothing)."""
    last = st["last"]
    if not last or set(needs) - set(last.get("needs") or []):
        return False
    if last.get("result") == "restarted":
        return last.get("boot") == boot_id()
    since = now.timestamp() - float(last.get("at") or 0)
    return (last.get("why") or {}).get("code") in ("machine", "refused") and since < HOLD_OFF_DAYS * 86400


def _plan_itself(st: dict[str, Any], now: dt.datetime) -> str:
    needs = restart_needs()
    if not st["auto"] or st["plan"] or needs is None or now.timestamp() < _blocked["until"]:
        return ""
    if now.hour < night_state.END:
        return ""  # never for the same night: planned in the day or evening, the bell says it hours before
    if st["skip"] and now < night_state.ends(st["skip"]):
        return ""  # called off: the night after is planned once this one is over
    night = night_state.next_night(now)
    if _held_off(st, needs, now) or switches_off_first(night, now) or night_look.never():
        _blocked["until"] = now.timestamp() + BLOCKED_SECS
        return ""
    night_state.change(plan=_plan(night, "kiboto", needs), skip="")
    _tell_planned(needs)
    return "planned"


# --- the night ------------------------------------------------------------------------------------------


def tick(start_vm: StartVm | None = None) -> str:
    """Once a minute. Returns what it did, "" for nothing."""
    if not runtime.managed_host():
        return ""
    now = _now()
    _late(now, start_vm)
    st = night_state.state()
    if st["acting"] or st["stopped"]:
        done = _settle(st, now, start_vm)
        if done:
            return done
        st = night_state.state()
    planned = st["plan"]
    unwanted = planned and planned.get("by") == "kiboto" and not st["auto"]
    if planned and (unwanted or restart_needs() is None or planned.get("boot") != boot_id()):
        _unplan(planned["night"])  # done already, by a person or by the power
        return "dropped"
    if not planned:
        return _plan_itself(st, now)
    night = planned["night"]
    if now >= night_state.ends(night):
        return _give_up(planned, planned.get("why") or {"code": "missed"}, now)
    if now < night_state.starts(night) or now.timestamp() < float(planned.get("again") or 0):
        return ""
    return _look(planned, now, start_vm)


def _look(planned: dict[str, Any], now: dt.datetime, start_vm: StartVm | None) -> str:
    night, at = planned["night"], now.timestamp()
    if switches_off_first(night, now):
        _unplan(night)
        return "dropped"
    why = night_look.never()
    if why:
        return _give_up(planned, why, now)
    why = night_look.work()
    if why:
        night_state.change_plan(night, why=why, free=False, again=at + AGAIN_SECS)
        return "waiting"
    if not planned.get("free"):
        night_state.change_plan(night, why=None, free=True, again=at + SURE_SECS)
        return "free"
    return _go(planned, start_vm)


def _go(planned: dict[str, Any], start_vm: StartVm | None) -> str:
    """The machines, the last look, the restart. Whatever stops it on the way starts the machines again."""
    night = planned["night"]
    try:
        machines = night_machines.running()
        if not night_state.change_plan(night, free=False):  # called off during this look: they stay on
            return "called off"
        night_state.change(stopped={**machines, "run": RUN, "boot": boot_id(), "at": _now().timestamp()})
        left = night_machines.shut_down(machines)
    except night_look.CANNOT_LOOK as e:
        logger.warning("[Night restart] The machines could not be shut down: %s", e)
        _bring_back(start_vm)
        return _give_up(planned, {"code": "unread"}, _now())
    if night_machines.count(left):
        first = (left["vms"] or left["light"])[0]["name"]
        minutes = max(1, round(night_machines.wait_of(left) / 60))
        night_state.change(late={**left, "until": _now().timestamp() + LATE_SECS})
        _bring_back(start_vm)
        return _give_up(
            planned, {"code": "machine", "name": first, "minutes": minutes, "light": not left["vms"]}, _now()
        )
    if not night_state.change_plan(night, free=False):  # called off while the machines shut down
        _bring_back(start_vm)
        return "called off"
    why = night_look.never() or night_look.work()
    if why or _now() >= night_state.ends(night):
        return _not_yet(planned, why or {"code": "late"}, start_vm)
    return _restart(planned, start_vm)


def _restart(planned: dict[str, Any], start_vm: StartVm | None) -> str:
    at = _now().timestamp()
    acting = {"boot": boot_id(), "at": at, "night": planned["night"], "needs": planned["needs"]}
    if not night_state.begin(planned["night"], acting):  # called off during the last look
        _bring_back(start_vm)
        return "called off"
    _event("info", "This machine restarts now to finish updates, as planned.", "now")
    done = host_power.run("reboot")
    if done["started"]:
        return "restarting"
    logger.error("[Night restart] The restart did not start: %s", done["error"])
    night_state.change(acting=None)
    if host_power.updates_hold_it():  # apt took its lock in this very moment
        return _not_yet(planned, {"code": "debian"}, start_vm)
    _bring_back(start_vm)
    return _give_up(planned, {"code": "refused"}, _now())


def _not_yet(planned: dict[str, Any], why: Reason, start_vm: StartVm | None) -> str:
    """Work began while the machines shut down: they start again, and it is tried once more."""
    _bring_back(start_vm)
    stops = int(planned.get("stops") or 0) + 1
    now = _now()
    if stops >= STOPS or now >= night_state.ends(planned["night"]):
        return _give_up(planned, why, now)
    again = now.timestamp() + AGAIN_SECS
    kept = night_state.change_plan(planned["night"], why=why, free=False, stops=stops, again=again)
    return "waiting" if kept else "called off"


def _give_up(planned: dict[str, Any], why: Reason, now: dt.datetime) -> str:
    """Not this night. When it was called off meanwhile there is nothing to tell, and another plan made
    since stays."""
    last = {"night": planned["night"], "at": now.timestamp(), "result": "not", "why": why, "needs": planned["needs"]}
    if not _unplan(planned["night"], last=last):
        return "called off"
    _tell_not(why)
    return "not"


# --- afterwards ------------------------------------------------------------------------------------------


def _machines_of(note: dict[str, Any]) -> night_machines.Machines:
    return {"vms": list(note.get("vms") or []), "light": list(note.get("light") or [])}


def _bring_back(start_vm: StartVm | None) -> None:
    """Starts what was shut down for the night. What does not start yet stays noted and is tried again."""
    note = night_state.state()["stopped"]
    if not note:
        return
    if note.get("run") != RUN:
        start_vm = None  # Kiboto itself has started since, and brings back the virtual ones it stopped
    try:
        failed = night_machines.start_again(_machines_of(note), start_vm)
    except night_look.CANNOT_LOOK as e:
        logger.warning("[Night restart] The machines could not be started again yet: %s", e)
        return
    night_state.change(stopped={**note, **failed} if failed["light"] else None)


def _settle(st: dict[str, Any], now: dt.datetime, start_vm: StartVm | None) -> str:
    """After the restart, or after a night that broke off: how it ended, and the machines again."""
    from backend.services import vm_household
    from backend.state import settle_events

    acting, note = st["acting"], st["stopped"]
    said = ""
    if acting and acting.get("boot") != boot_id():
        last = {key: acting.get(key) for key in ("night", "at", "needs")}
        night_state.change(plan=None, acting=None, last={**last, "result": "restarted", "boot": boot_id()})
        settle_events("update_night_planned")
        _tell_restarted(float(acting["at"]))
        said = "restarted"
    elif acting:
        if abs(now.timestamp() - float(acting["at"])) < GOING_DOWN_SECS:
            return "restarting"
        night_state.change(acting=None)
        _bring_back(start_vm)
        return _give_up(acting, {"code": "refused"}, now)
    if note:
        since = abs(now.timestamp() - float(note.get("since") or now.timestamp()))
        if note.get("boot") != boot_id() and vm_household.start_none():
            night_state.change(stopped=None)  # "Don't start any machines" holds for these too
        elif since > BRING_BACK_SECS:
            for c in note.get("light") or []:
                words = f"{c['name']} was shut down for a restart at night and did not start again."
                _event("warning", words, "not_back", c["name"])
            night_state.change(stopped=None)
        else:
            night_state.change(stopped={**note, "since": note.get("since") or now.timestamp()})
            _bring_back(start_vm)
            if st["plan"] and not note.get("since"):  # broken off by a restart of Kiboto: it looks again, later
                stops = int(st["plan"].get("stops") or 0) + 1
                again = now.timestamp() + AGAIN_SECS
                night_state.change_plan(st["plan"]["night"], free=False, again=again, stops=stops)
    return said


def _late(now: dt.datetime, start_vm: StartVm | None) -> None:
    """A machine that was asked and did not stop in time may still do so: then it is started again."""
    late = night_state.state()["late"]
    if not late:
        return
    machines = _machines_of(late)
    try:
        up = night_machines.still_running(machines)
        night_machines.start_again(night_machines.without(machines, up), start_vm)
        if now.timestamp() < float(late["until"]) and night_machines.count(up):
            if night_machines.count(up) != night_machines.count(machines):
                night_state.change(late={**late, **up})
            return
        night_machines.leave_running(up)
    except night_look.CANNOT_LOOK as e:
        logger.warning("[Night restart] The machines that did not stop could not be looked at: %s", e)
        return
    night_state.change(late=None)


# --- what it says ---------------------------------------------------------------------------------------


def _event(level: str, english: str, key: str, name: str = "") -> None:
    from backend.state import add_event, event_text

    add_event(level, "Restart at night", english, event_text(f"update_night_{key}", name=name))


def _tell(level: str, title: str, message: str, kind: str, words: str = "msg", **params: Any) -> None:
    """Told once each by what is kept of the night, so nothing holds back a second one within the half hour.
    `kind` is what one alert is about, `words` which of its messages this one is."""
    from backend.services.notifications import alert_text, send_notification

    text = {**alert_text(f"update_night_{kind}", **params), "msg_key": f"alert.update_night_{kind}.{words}"}
    # the bell shows warnings of itself. A restart that worked shows there as well, and asks for nothing
    more = {} if level == "warning" else {"bell": True}
    send_notification(
        title=title,
        message=message,
        level=level,
        event_type="update",
        dedup_key=f"night-restart:{kind}:{time.time_ns()}",
        text={**text, **more},
        url="/#/settings/system/updates",
    )


def _tell_planned(needs: list[str]) -> None:
    kernel = new_kernel(needs)
    waits = "A new Linux kernel is waiting." if kernel else "Updates are waiting for a restart."
    message = f"{waits} You can call {'the restart' if kernel else 'it'} off in Settings, Updates."
    # a warning is what the bell shows of itself: this one asks whether the night suits
    _tell(
        "warning",
        "Restarts tonight at 03:00 to finish updates",
        message,
        "planned",
        "kernel" if kernel else "msg",
    )


def _tell_restarted(at: float) -> None:
    clock = time.strftime("%H:%M", time.localtime(at))
    message = "The updates that waited for a restart are finished."
    _tell("normal", f"Restarted at {clock} to finish updates", message, "ok", time=clock)


NOT_WORDS = {
    "machine": "The virtual machine “{name}” did not shut down in time, so Kiboto left everything running.",
    "light": "The light machine “{name}” did not shut down in time, so Kiboto left everything running.",
    "refused": "The restart did not start. Everything keeps running.",
    "missed": "Kiboto was not running at that time.",
    "busy": "Work was still running until 05:00.",
    "cannot": "Someone would have been needed at the machine to start it again.",
}


def _tell_not(why: Reason) -> None:
    code = "light" if why.get("light") else why["code"]
    words = code if code in ("machine", "light", "refused", "missed") else "busy" if code in WORK_CODES else "cannot"
    name = str(why.get("name", "")) if words in ("machine", "light") else ""
    message = f"{NOT_WORDS[words].format(name=name)} Updates still wait for a restart."
    # one alert whatever the reason, apart from "planned": a person may silence this one and still see that one
    _tell("warning", "Did not restart last night", message, "not", words, **({"name": name} if name else {}))


WORK_CODES = ("job", "drive_check", "move", "kiboto", "debian", "unread", "late")


# --- for the page ---------------------------------------------------------------------------------------


def _phase(st: dict[str, Any], now: dt.datetime, why: Reason | None, off: dict[str, str] | None) -> str:
    planned = st["plan"]
    if off:
        return "power"
    if planned and now >= night_state.starts(planned["night"]):
        return "waiting"
    if why:
        return "never"
    if planned:
        return "planned"
    return "called_off" if st["auto"] and st["skip"] and now < night_state.ends(st["skip"]) else "offer"


def _last_night(last: dict[str, Any] | None, now: dt.datetime) -> Reason | None:
    """Why it did not come to it last night, for the day after."""
    fresh = last and last.get("result") == "not" and now.timestamp() - float(last.get("at") or 0) < 86400
    return (last or {}).get("why") if fresh else None


def view() -> dict[str, Any]:
    """The card "Restart to finish" and the setting, for Updates."""
    now, st = _now(), night_state.state()
    needs = restart_needs()
    out: dict[str, Any] = {"needed": needs is not None, "what": needs or [], "auto": st["auto"]}
    asks = _asks()
    out["auto_never"], out["tpm"], out["unseen"] = bool(asks), bool(asks and asks.get("tpm")), _unseen()
    if needs is None:
        return out
    planned = st["plan"]
    night = planned["night"] if planned else night_state.next_night(now)
    why, off = night_look.never(), switches_off_first(night, now)
    phase = _phase(st, now, why, off)
    try:
        machines = night_machines.running()
    except night_look.CANNOT_LOOK:
        machines = {"vms": [], "light": []}  # only the number on the card; the night itself looks again
    return {
        **out,
        "phase": phase,
        "night": night,
        "tonight": night == night_state.next_night(now) and not night_state.START <= now.hour < night_state.END,
        "by": planned["by"] if planned else "",
        "why": planned.get("why") if planned and phase == "waiting" else why if phase == "never" else None,
        "power": off,
        "machines": night_machines.count(machines),
        "light": len(machines["light"]),
        "saved": night_machines.saved(machines),
        "last_night": _last_night(st["last"], now),
        "held_off": st["auto"]
        and not planned
        and (st["last"] or {}).get("result") == "not"
        and _held_off(st, needs, now),
    }


def _asks() -> Reason | None:
    """This machine asks for a passphrase at every start: the setting cannot be used here at all."""
    try:
        return night_look.passphrase()
    except night_look.CANNOT_LOOK:
        return None


def _unseen() -> bool:
    """Other computers may write here on a way that does not say so: then the card says it."""
    try:
        return night_own_work.unseen()
    except night_look.CANNOT_LOOK:
        return True


def loop_once(start_vm: StartVm | None = None) -> str:
    """For the loop: an error here never ends it."""
    try:
        return tick(start_vm)
    except night_look.CANNOT_LOOK as e:
        logger.warning("[Night restart] This look failed: %s", e)
        return "failed"
