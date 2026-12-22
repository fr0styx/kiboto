"""Who can reach each app: the record behind per-app access (backend/services/app_access.py).

Kept apart and with no imports of other features, so remote access (which apps get an address in
the private network) and the firewall (which apps devices in the private network may reach) can
read it without an import cycle. An app is named by its container name, which stays the same when
Kiboto updates or recreates it, so its choice survives both.

    home     only devices at home reach it (the default for every app)
    private  also devices in your Tailscale or NetBird network
    public   also anyone on the internet, through Kiboto's sign-in (Tailscale Funnel)

Who may open an app ("who") is {"mode": "admins" | "everyone" | "some", "people": [user ids],
"groups": [group names]}; administrators always may. It decides who sees the app in their own
Apps list and who gets past Kiboto's sign-in in front of it (a public link, or "Only through
Kiboto's sign-in"), ADR 0010. An app never shared is for administrators only. An older record that
kept a plain "admins" or "everyone" reads as that mode with nobody picked.

Who may look after an app ("look_after": {"people", "groups"}) may also restart it, read its logs
and update it. "sign_in_only": the app's own ports are closed to every network by the firewall and
Kiboto's sign-in on "gate_port" is the only way in (app_access.py). "headers" (header sign-in, sso-7,
off until turned on, and only ever on with sign_in_only): the gate tells the app who came in.

"in_start": false hides the app from the household's Start menus (an administrator's choice; the
app stays in each person's Apps list and opens as before). "start_group" is the group of Start the
app is listed in when Start shows groups (one of START_GROUPS; Installed apps when not set).

On the first start of this version an install whose private network is already connected keeps
what works: every app that publishes a port is recorded as "private" then (migrate), because those
apps were reachable from the private network before. Later apps start as "home".
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from backend.config import DATA_DIR
from backend.fsutil import atomic_write_json, locked_json, read_json

STATE_FILE = os.path.join(DATA_DIR, "app_access.json")
MODES = ("home", "private", "public")
WHO = ("admins", "everyone", "some")  # who may open a public app after Kiboto's sign-in
DEFAULT_MODE = "home"
DEFAULT_WHO = "admins"
MAX_PICKED = 200
# what an app's record keeps when its reach (mode) changes: who may use it is not about its reach
KEPT = ("look_after", "sign_in_only", "headers", "gate_port", "closed_ports", "web_port", "scheme", "start_group")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
# the Start menu's groups (frontend/src/app-registry.js APP_GROUPS); a household app is in "installed"
START_GROUPS = ("files", "installed", "vms", "tools", "storage", "system")
DEFAULT_START_GROUP = "installed"


def _path() -> str:
    return STATE_FILE  # read at call time: tests point it elsewhere


def _read() -> dict[str, Any]:
    data = read_json(_path(), {})
    if not isinstance(data, dict):
        return {"apps": {}}
    apps = data.get("apps")
    return {**data, "apps": apps if isinstance(apps, dict) else {}}


def clean_who(value: Any) -> dict[str, Any]:
    """Who may open a public app, from what was kept or sent: an old plain string, or the dict."""
    if isinstance(value, str):
        value = {"mode": value}
    value = value if isinstance(value, dict) else {}
    mode = value.get("mode") if value.get("mode") in WHO else DEFAULT_WHO

    def ids(key: str) -> list[str]:
        raw = value.get(key) if mode == "some" else None
        return sorted({str(i) for i in raw or [] if isinstance(i, (str, int)) and str(i).strip()})[:MAX_PICKED]

    return {"mode": mode, "people": ids("people"), "groups": ids("groups")}


def clean_team(value: Any) -> dict[str, list[str]]:
    """Who may look after an app: the people (user ids) and groups picked; nobody by default."""
    value = value if isinstance(value, dict) else {}

    def ids(key: str) -> list[str]:
        raw = value.get(key)
        raw = raw if isinstance(raw, list) else []
        return sorted({str(i) for i in raw if isinstance(i, (str, int)) and str(i).strip()})[:MAX_PICKED]

    return {"people": ids("people"), "groups": ids("groups")}


def _clean(entry: Any) -> dict[str, Any]:
    entry = entry if isinstance(entry, dict) else {}
    mode = entry.get("mode") if entry.get("mode") in MODES else DEFAULT_MODE
    port = entry.get("gate_port")
    return {
        **entry,
        "mode": mode,
        "who": clean_who(entry.get("who")),
        "look_after": clean_team(entry.get("look_after")),
        "sign_in_only": entry.get("sign_in_only") is True,
        # header sign-in only counts behind "Only through Kiboto's sign-in": else anyone could name themselves
        "headers": entry.get("headers") is True and entry.get("sign_in_only") is True,
        "gate_port": port if isinstance(port, int) and not isinstance(port, bool) else None,
    }


def records() -> dict[str, dict[str, Any]]:
    """Every app with a choice of its own, by name."""
    return {name: _clean(e) for name, e in _read()["apps"].items() if NAME.match(str(name))}


def record(name: str) -> dict[str, Any]:
    """The app's choice; an app never set is "home", for admins."""
    return _clean(_read()["apps"].get(name))


def mode_of(name: str) -> str:
    return record(name)["mode"]


def in_private_network(name: str) -> bool:
    """Whether devices in the private network may reach the app (a public app too). Before the
    first look of this version (migrate) an app without a choice stays where it was: reachable."""
    data = _read()
    if not data.get("migrated") and name not in data["apps"]:
        return True
    return _clean(data["apps"].get(name))["mode"] in ("private", "public")


def put(name: str, mode: str, who: Any = None, actor: str = "", **extra: Any) -> dict[str, Any]:
    """Keeps an app's choice; extra fields (the Funnel port a public app uses) go with it."""
    if not NAME.match(name or ""):
        raise ValueError("That is not an app name.")
    if mode not in MODES:
        raise ValueError("Pick home, private or public.")
    with locked_json(_path()):
        data = _read()
        old = _clean(data["apps"].get(name))
        kept = clean_who(who) if who is not None else old["who"]
        entry = {"mode": mode, "who": kept, "since": time.time(), "actor": actor}
        entry.update({k: old[k] for k in KEPT if old.get(k)})
        if old.get("in_start") is False:
            entry["in_start"] = False  # where Start lists the app is not about its reach either
        entry.update({k: v for k, v in extra.items() if v is not None})
        data["apps"][name] = entry
        atomic_write_json(_path(), data)
    return _clean(entry)


def note(name: str, **fields: Any) -> None:
    """Changes fields of an app's record without changing its choice (missing_since, for example);
    a field set to None is removed."""
    with locked_json(_path()):
        data = _read()
        if name not in data["apps"]:
            return
        entry = dict(data["apps"][name])
        for k, v in fields.items():
            if v is None:
                entry.pop(k, None)
            else:
                entry[k] = v
        data["apps"][name] = entry
        atomic_write_json(_path(), data)


def let_installer_in(name: str, person: str, since: float) -> bool:
    """The person whose own install made this app may open it, when the once-a-minute look adopted
    it first, mid-install (A11-QA-21): only a record no person made or shared (the look's own, its
    sign-in step included), made after their install started (`since`: never an app that was here
    before it), that is still for administrators. Checked under the lock; True when added."""
    if not person or since <= 0:
        return False
    with locked_json(_path()):
        data = _read()
        entry = data["apps"].get(name)
        if not isinstance(entry, dict) or entry.get("actor") or entry.get("shared_by"):
            return False
        if float(entry.get("since") or 0) < since:  # saved before the install started: not this install's
            return False
        if clean_who(entry.get("who"))["mode"] != "admins":
            return False
        data["apps"][name] = {**entry, "who": clean_who({"mode": "some", "people": [person]})}
        atomic_write_json(_path(), data)
    return True


def share(
    name: str,
    who: Any,
    look_after: Any,
    sign_in_only: bool,
    gate_port: int | None,
    actor: str = "",
    headers: bool | None = None,
) -> None:
    """Keeps who may open and look after an app, and whether only Kiboto's sign-in lets people in,
    without changing its reach (an app never set stays "home"). headers: header sign-in (None keeps
    it), never on without sign_in_only."""
    if not NAME.match(name or ""):
        raise ValueError("That is not an app name.")
    with locked_json(_path()):
        data = _read()
        entry: dict[str, Any] = dict(data["apps"].get(name) or {"mode": DEFAULT_MODE, "since": time.time()})
        entry.update(who=clean_who(who), look_after=clean_team(look_after), shared_by=actor, shared_at=time.time())
        entry["sign_in_only"] = bool(sign_in_only)
        tell = entry.get("headers") is True if headers is None else bool(headers)
        if tell and sign_in_only:
            entry["headers"] = True
        else:
            entry.pop("headers", None)
        if sign_in_only and gate_port:
            entry["gate_port"] = int(gate_port)
        else:
            entry.pop("gate_port", None)
        data["apps"][name] = entry
        atomic_write_json(_path(), data)


def in_start(rec: dict[str, Any]) -> bool:
    """Whether the household's Start menus list the app (an administrator's choice; on unless turned
    off). Presentation only: who may open the app is "who" above."""
    return rec.get("in_start") is not False


def set_in_start(name: str, show: bool, actor: str = "") -> None:
    """Shows or hides the app in everyone's Start menu, without changing who may open or reach it."""
    if not NAME.match(name or ""):
        raise ValueError("That is not an app name.")
    with locked_json(_path()):
        data = _read()
        entry: dict[str, Any] = dict(data["apps"].get(name) or {"mode": DEFAULT_MODE, "since": time.time()})
        if show:
            entry.pop("in_start", None)
        else:
            entry["in_start"] = False
        entry["start_by"] = actor
        data["apps"][name] = entry
        atomic_write_json(_path(), data)


def start_group(rec: dict[str, Any]) -> str:
    """The Start group the app is listed in (an administrator's choice; Installed apps unless moved)."""
    group = rec.get("start_group")
    return group if group in START_GROUPS else DEFAULT_START_GROUP


def set_start_group(name: str, group: str, actor: str = "") -> None:
    """Moves the app to another group of everyone's Start menu. Presentation only."""
    if not NAME.match(name or ""):
        raise ValueError("That is not an app name.")
    if group not in START_GROUPS:
        raise ValueError("That is not a group of the Start menu.")
    with locked_json(_path()):
        data = _read()
        entry: dict[str, Any] = dict(data["apps"].get(name) or {"mode": DEFAULT_MODE, "since": time.time()})
        if group == DEFAULT_START_GROUP:
            entry.pop("start_group", None)
        else:
            entry["start_group"] = group
        entry["start_by"] = actor
        data["apps"][name] = entry
        atomic_write_json(_path(), data)


def without(person: str = "", group: str = "") -> int:
    """Takes a person (user id) who left, or a group that was removed, off every app's lists, so a
    new account or group of the same name gets nothing. Returns how many apps changed."""
    changed = 0
    with locked_json(_path()):
        data = _read()
        for name, raw in data["apps"].items():
            if not isinstance(raw, dict):
                continue
            entry = _clean(raw)
            lists = [entry["who"], entry["look_after"]]
            before = repr(lists)
            for part in lists:
                part["people"] = [p for p in part["people"] if p != person]
                part["groups"] = [g for g in part["groups"] if g != group]
            if repr(lists) != before:
                data["apps"][name] = {**raw, "who": entry["who"], "look_after": entry["look_after"]}
                changed += 1
        if changed:
            atomic_write_json(_path(), data)
    return changed


def drop(name: str) -> None:
    with locked_json(_path()):
        data = _read()
        if data["apps"].pop(name, None) is not None:
            atomic_write_json(_path(), data)


def migrated() -> bool:
    return bool(_read().get("migrated"))


def flag(name: str) -> bool:
    """A one-time step of this version that ran already (the older card's apps moved behind the
    sign-in, for example)."""
    return bool((_read().get("done") or {}).get(name))


def set_flag(name: str) -> None:
    with locked_json(_path()):
        data = _read()
        kept = data.get("done")
        done: dict[str, Any] = dict(kept) if isinstance(kept, dict) else {}
        data["done"] = {**done, name: True}
        atomic_write_json(_path(), data)


EXISTING_FLAG = "new_app_defaults"


def remember_existing(names: list[str], now: float) -> bool:
    """Once (appcv-c): the apps here now, and the time, so that the household's defaults for new
    apps never change an app installed before. True when this call recorded them."""
    with locked_json(_path()):
        data = _read()
        kept = data.get("done")
        done: dict[str, Any] = dict(kept) if isinstance(kept, dict) else {}
        if done.get(EXISTING_FLAG):
            return False
        data["existing"] = {"names": sorted({n for n in names if NAME.match(n)}), "since": now}
        data["done"] = {**done, EXISTING_FLAG: True}
        atomic_write_json(_path(), data)
    return True


def add_existing(names: list[str]) -> None:
    """Apps seen made before the defaults for new apps began, though not in the first look's list
    (Docker had not answered it fully): never new, even once an update recreates their container."""
    with locked_json(_path()):
        data = _read()
        raw = data.get("existing")
        if not isinstance(raw, dict) or not isinstance(raw.get("names"), list):
            return
        have = {str(n) for n in raw["names"]}
        more = {n for n in names if NAME.match(n)} - have
        if more:
            data["existing"] = {**raw, "names": sorted(have | more)}
            atomic_write_json(_path(), data)


def existing() -> tuple[set[str], float]:
    """The apps that were here when the defaults for new apps began, and when that was."""
    raw = _read().get("existing")
    raw = raw if isinstance(raw, dict) else {}
    names = raw.get("names")
    since = raw.get("since")
    kept = {str(n) for n in names} if isinstance(names, list) else set()
    return kept, float(since) if isinstance(since, (int, float)) and not isinstance(since, bool) else 0.0


def migrate(private_names: list[str]) -> list[str]:
    """Once: the named apps keep being reachable from the private network. Returns those recorded."""
    with locked_json(_path()):
        data = _read()
        if data.get("migrated"):
            return []
        done = []
        for name in private_names:
            if NAME.match(name) and name not in data["apps"]:
                data["apps"][name] = {"mode": "private", "who": clean_who(None), "since": time.time(), "actor": ""}
                done.append(name)
        data["migrated"] = True
        atomic_write_json(_path(), data)
    return done
