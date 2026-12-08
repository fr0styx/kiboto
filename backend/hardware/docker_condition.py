"""What state an app is really in (SET-14).

The list of apps had two looks: green for "running" and grey for everything else. "Up 2 days
(unhealthy)" was green, and an app that had crashed or was caught in a restart loop was the same
quiet grey as one somebody had stopped. This module turns what Docker reports into one word a
page can show, and says whether somebody should look.

Kiboto records its own stops (stopped.json in the data folder): Docker reports exit code 137 for
an app that ignored the stop signal and was then ended, which is also what an app killed for
using too much memory reports. Without the record, "stopped by you" and "crashed" look the same.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, read_json_cached
from backend.hardware import docker_start_error

_EXITED = re.compile(r"^Exited \((\d+)\)")
_HEALTH = re.compile(r"\((healthy|unhealthy|health: starting)\)")
_STOP_SIGNALS = (137, 143)  # ended by SIGKILL or SIGTERM: a stop, unless Docker says it ran out of memory
NEEDS_LOOK = ("unhealthy", "restarting", "crashed", "dead")
_LOCK = threading.Lock()
_stopped: set[str] | None = None
# Why Kiboto's last start of an app was refused, by each of its keys: {why, at}. Docker leaves no
# State.Error for a start Kiboto refused before asking it (a missing folder), nor for some mount
# errors, and the details said "It did its job and ended". Kept for this run only.
_REFUSED: dict[str, dict[str, Any]] = {}


def _file() -> str:
    return os.path.join(config.DATA_DIR, "docker_stopped.json")


def _load() -> set[str]:
    global _stopped
    if _stopped is None:
        try:
            with open(_file(), encoding="utf-8") as f:
                data = json.load(f)
            _stopped = {str(x) for x in data} if isinstance(data, list) else set()
        except (OSError, ValueError):
            _stopped = set()
    return _stopped


def note_stopped(*keys: str) -> None:
    """Kiboto stopped this app (by id or name): it is "stopped", whatever exit code follows."""
    with _LOCK:
        known = _load()
        before = len(known)
        known.update(k for k in keys if k)
        if len(known) != before:
            _save(known)


def note_refused(why: dict[str, Any], *keys: str) -> None:
    """A start of this app (by id or name) was refused for `why` (docker_start_error.explain)."""
    with _LOCK:
        for k in keys:
            if k:
                _REFUSED[k] = {"why": dict(why), "at": time.time()}


def refused_why(data: dict[str, Any]) -> dict[str, Any] | None:
    """Why the last start of this container (its inspect answer) was refused, unless it has been
    started since: a refusal older than its last start is no longer the reason it is not running."""
    cid = str(data.get("Id") or "")
    with _LOCK:
        kept = next((_REFUSED[k] for k in (cid, cid[:12], _name(data)) if k and k in _REFUSED), None)
    if not kept:
        return None
    started = _seconds(_when((data.get("State") or {}).get("StartedAt")))
    return None if started is not None and started > kept["at"] else dict(kept["why"])


def note_started(*keys: str) -> None:
    with _LOCK:
        for k in keys:
            _REFUSED.pop(k, None)
        known = _load()
        gone = known & {k for k in keys if k}
        if gone:
            known -= gone
            _save(known)


def _save(known: set[str]) -> None:
    try:
        atomic_write_json(_file(), sorted(known))
    except OSError:
        config.logger.warning("[Docker] The list of apps Kiboto stopped could not be saved", exc_info=True)


def stopped_by_kiboto(*keys: str) -> bool:
    with _LOCK:
        return bool(_load() & {k for k in keys if k})


def forget_missing(present: set[str]) -> None:
    """Drops the record of apps that no longer exist, so the file does not grow for ever."""
    with _LOCK:
        for k in set(_REFUSED) - present:
            del _REFUSED[k]
        known = _load()
        gone = known - present
        if gone:
            known -= gone
            _save(known)


def exit_code(status: str) -> int | None:
    m = _EXITED.match(status or "")
    return int(m.group(1)) if m else None


def health(status: str) -> str:
    """ "healthy", "unhealthy" or "starting" for an app with a health check; "" for one without."""
    m = _HEALTH.search(status or "")
    return {"health: starting": "starting"}.get(m.group(1), m.group(1)) if m else ""


def describe(state: str, status: str, by_kiboto: bool = False, inspect: dict[str, Any] | None = None) -> dict[str, Any]:
    """{condition, condition_word, needs_look, health, exit_code, restart_count, reason} for one app.
    `condition` is the full picture (condition_of); `condition_word` the one word pages used before."""
    info = (inspect or {}).get("State") or {}
    code = exit_code(status)
    if code is None and isinstance(info.get("ExitCode"), int) and state in ("exited", "dead"):
        code = info["ExitCode"]
    well = health(status)
    reason = ""
    if state == "running":
        condition = {"unhealthy": "unhealthy", "starting": "starting"}.get(well, "running")
    elif state == "exited":
        if info.get("OOMKilled"):
            condition, reason = "crashed", "out_of_memory"
        elif code == 0 or by_kiboto:
            condition = "stopped"
        elif code in _STOP_SIGNALS:
            condition, reason = "stopped", "stopped_outside"  # something else on the host stopped it
        else:
            condition, reason = "crashed", "exit_code"
    elif state in ("restarting", "paused", "created", "dead", "removing"):
        condition = state
    else:
        condition = "unknown"
    restarts = (inspect or {}).get("RestartCount")
    full = condition_of(state, status, by_kiboto, inspect)
    return {
        "condition": full,
        "condition_word": condition,
        # a stop somebody dismissed is no longer one to look at, until the app ends again
        "needs_look": condition in NEEDS_LOOK and not full["dismissed"],
        "health": well,
        "exit_code": code,
        "restart_count": restarts if isinstance(restarts, int) else 0,
        "reason": reason,
    }


# --- the full picture of an app's state (the Apps page's rows and its details) ------------------

ONE_SHOT_SECS = 600  # a container that ran less than this, ended well and has no restart policy did its job
UNEXPECTED = ("crashed", "oom", "unhealthy", "restarting")  # the kinds somebody should look at
DISMISSABLE = (*UNEXPECTED, "stopped_outside")
_NEVER = ("", "0001-01-01T00:00:00Z")
_HEALTH_OUTPUT_MAX = 500


def _dismissed_file() -> str:
    return os.path.join(config.DATA_DIR, "docker_dismissed.json")


def _when(raw: Any) -> str | None:
    """Docker's time ("0001-01-01T00:00:00Z" for never) as ISO 8601, or None."""
    text = str(raw or "")
    return None if text in _NEVER or text.startswith("0001-") else text


def _seconds(raw: str | None) -> float | None:
    from datetime import datetime

    if not raw:
        return None
    text = re.sub(r"\.(\d{6})\d*", r".\1", raw.replace("Z", "+00:00"))
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _policy(inspect: dict[str, Any]) -> tuple[str, int]:
    rp = ((inspect.get("HostConfig") or {}).get("RestartPolicy")) or {}
    count = rp.get("MaximumRetryCount")
    return (str(rp.get("Name") or "no"), count if isinstance(count, int) else 0)


def health_of(inspect: dict[str, Any] | None, entries: int = 5) -> dict[str, Any] | None:
    """The app's own health check and its last answers, or None for an app without one."""
    h = ((inspect or {}).get("State") or {}).get("Health")
    if not isinstance(h, dict):
        return None
    log = []
    for e in (h.get("Log") or [])[-entries:]:
        if isinstance(e, dict):
            code = e.get("ExitCode")
            log.append(
                {
                    "at": _when(e.get("End") or e.get("Start")),
                    "exit_code": code if isinstance(code, int) else None,
                    "output": str(e.get("Output") or "").strip()[-_HEALTH_OUTPUT_MAX:],
                }
            )
    return {"status": str(h.get("Status") or ""), "log": log}


def one_shot(inspect: dict[str, Any] | None, code: int | None) -> bool:
    """A container that did its job and ended: exit 0, no restart policy, and either a short run or
    a Compose service that asked for no restart."""
    data = inspect or {}
    if code != 0 or _policy(data)[0] not in ("", "no"):
        return False
    labels = (data.get("Config") or {}).get("Labels") or {}
    if labels.get("com.docker.compose.project"):
        return True  # `restart: "no"` in its Compose file
    st = data.get("State") or {}
    started, finished = _seconds(_when(st.get("StartedAt"))), _seconds(_when(st.get("FinishedAt")))
    return started is not None and finished is not None and 0 <= finished - started < ONE_SHOT_SECS


def _kind(state: str, status: str, by_kiboto: bool, data: dict[str, Any], code: int | None) -> str:
    st = data.get("State") or {}
    if state == "running":
        sick = health(status) == "unhealthy" or (st.get("Health") or {}).get("Status") == "unhealthy"
        return "unhealthy" if sick else "running"
    if state == "restarting":
        return "restarting"
    if state == "created":
        return "never_started"
    if state == "paused":
        return "paused"
    if state == "dead":
        return "crashed"
    if state != "exited":
        return "stopped_outside"
    if st.get("OOMKilled"):
        return "oom"
    if by_kiboto:
        return "stopped_by_you"
    if code == 0 and one_shot(data, code):
        return "finished"
    if code == 0 or code in _STOP_SIGNALS:
        return "stopped_outside"
    return "crashed"


def _will_restart(kind: str, policy: str, retries: int, restarts: int, code: int | None) -> bool:
    """Whether Docker starts it again by itself: for a running app if it stops, else still to come."""
    if kind in ("running", "unhealthy", "restarting"):
        return kind == "restarting" or policy in ("always", "unless-stopped", "on-failure")
    if kind not in ("crashed", "oom"):
        return False
    if policy in ("always", "unless-stopped"):
        return True
    return policy == "on-failure" and code not in (0, None) and (retries == 0 or restarts < retries)


def of_inspect(inspect: dict[str, Any], health_entries: int = 5) -> dict[str, Any]:
    """condition_of from a container's inspect answer alone (the details window)."""
    st = inspect.get("State") or {}
    name, cid = _name(inspect), str(inspect.get("Id") or "")
    full = condition_of(str(st.get("Status") or "unknown"), "", stopped_by_kiboto(cid[:12], cid, name), inspect)
    if health_entries != 5:
        full["health"] = health_of(inspect, health_entries)
    return full


def condition_of(
    state: str, status: str, by_kiboto: bool = False, inspect: dict[str, Any] | None = None
) -> dict[str, Any]:
    """{kind, text_key, params, exit_code, oom, restart_count, finished_at, restart_policy,
    will_restart, health, one_shot, dismissed, start_error} for one app (the Apps page's rows and
    details). start_error: why Docker could not start it (docker_start_error.explain), or None."""
    data = inspect or {}
    st = data.get("State") or {}
    code = exit_code(status)
    if code is None and isinstance(st.get("ExitCode"), int) and state in ("exited", "dead"):
        code = st["ExitCode"]
    kind = _kind(state, status, by_kiboto, data, code)
    count = data.get("RestartCount")
    restarts = count if isinstance(count, int) else 0
    policy, retries = _policy(data)
    finished = _when(st.get("FinishedAt")) if state != "running" else None
    params: dict[str, Any] = {"code": code, "count": restarts}
    return {
        "kind": kind,
        "text_key": f"apc.cond.{kind}",
        "params": params,
        "exit_code": code if state in ("exited", "dead") else None,
        "oom": bool(st.get("OOMKilled")),
        "restart_count": restarts,
        "finished_at": finished,
        "restart_policy": policy,
        "will_restart": _will_restart(kind, policy, retries, restarts, code),
        "health": health_of(data),
        "one_shot": kind == "finished",
        "dismissed": kind in DISMISSABLE and is_dismissed(_name(data), _image(data), finished),
        # Docker clears State.Error when a start works; a running app never shows an old one. A start
        # refused with no State.Error (Kiboto's own check, some mount errors) is the one remembered.
        "start_error": (docker_start_error.explain(st.get("Error")) or refused_why(data))
        if state != "running"
        else None,
    }


def _name(data: dict[str, Any]) -> str:
    return str(data.get("Name") or "").lstrip("/")


def _image(data: dict[str, Any]) -> str:
    return str((data.get("Config") or {}).get("Image") or "")


def dismiss_key(name: str, image: str) -> str:
    """By name and image without its digest: the dismissal outlives a recreate or an update."""
    return f"{name}|{image.split('@', 1)[0]}"


def _load_dismissed() -> dict[str, dict[str, Any]]:
    data = read_json_cached(_dismissed_file(), {}, max_age=30.0)
    return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def _save_dismissed(known: dict[str, dict[str, Any]]) -> None:
    try:
        atomic_write_json(_dismissed_file(), known)
    except OSError:
        config.logger.warning("[Docker] The dismissed app stops could not be saved", exc_info=True)


def dismiss(name: str, image: str, finished_at: str | None) -> None:
    """Somebody saw this stop and needs no warning for it; a later stop warns again."""
    import time

    with _LOCK:
        known = _load_dismissed()
        known[dismiss_key(name, image)] = {"finished_at": finished_at, "at": time.time()}
        _save_dismissed(known)


def undismiss(name: str, image: str) -> bool:
    with _LOCK:
        known = _load_dismissed()
        if known.pop(dismiss_key(name, image), None) is None:
            return False
        _save_dismissed(known)
        return True


def is_dismissed(name: str, image: str, finished_at: str | None) -> bool:
    """Dismissed for this stop: one that ended later than the dismissed one clears the dismissal."""
    if not name:
        return False
    key = dismiss_key(name, image)
    with _LOCK:
        entry = _load_dismissed().get(key)
        if entry is None:
            return False
        then, now = _seconds(entry.get("finished_at")), _seconds(finished_at)
        if now is not None and then is not None and now > then + 1:
            known = _load_dismissed()
            known.pop(key, None)
            _save_dismissed(known)
            return False
        return True
