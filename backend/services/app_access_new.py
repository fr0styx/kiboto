"""A new app starts with the household's defaults (App Center → Settings, appcv-c).

What a new app is open to is chosen by an administrator (app_center_prefs): who may open it
("admins" until shared, or "everyone"), where it can be reached from ("home", or "private": also the
private network; never the internet), and whether Kiboto's sign-in stands in front of it (on). It
is kept as the app's own access choice (app_access_store), so the app's own Settings change it later
and the firewall's per-port rules and remote access follow it as for any app (app_access).

Apps installed before this version keep what they have: the first look Docker really answered
records the apps there and the time (remember_existing; a look Docker did not answer records nothing,
A11-REL-4), and only a container made after that, with a name not seen then and no choice of its
own, is new. A container seen made before that time keeps its name known too, so an update that
recreates it later never makes it new. Every way to install counts, because the look is at Docker's containers
once a minute (protection_jobs.watch_daemon, before app_access.reconcile); an install from App
Center's catalog or from My apps adopts its app at once.

The sign-in in front is Kiboto's existing "Only through Kiboto's sign-in" (app_access): it needs
Kiboto's firewall on and a web page that answers. A new app is tried until it answers, for
PENDING_SECS; where it can't stand in front (no firewall, no web page, Kiboto not on the host's
network) the app stays as it is and its record says why (sign_in_skipped). Kiboto's own containers
are never touched.
"""

from __future__ import annotations

import time
from typing import Any

from backend.config import logger
from backend.services import app_access as aa
from backend.services import app_access_store as store
from backend.services import app_center_prefs

PENDING_SECS = 15 * 60
# refusals that pass while a new app starts up: tried again
WAIT = ("not_running", "not_http", "gate_failed")


def _apps(containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in containers if c.get("name") and not aa.is_kiboto(c)]


def adopt(name: str, installer: dict[str, Any] | None = None, now: float | None = None) -> bool:
    """Gives a new app the household's defaults; an app with a choice of its own keeps it. The
    person who installed it from My apps may open it too while new apps are for administrators,
    also when the once-a-minute look adopted it first, mid-install (A11-QA-21)."""
    if name in store.records():
        found = installer or {}
        return store.let_installer_in(name, str(found.get("id") or ""), float(found.get("since") or 0))
    if name in store.existing()[0]:
        return False
    now = time.time() if now is None else now
    prefs = app_center_prefs.read()
    who: dict[str, Any] = {"mode": prefs["new_open"]}
    if installer and who["mode"] == "admins" and installer.get("id"):
        who = {"mode": "some", "people": [str(installer["id"])]}
    extra: dict[str, Any] = {"new_app": now}
    if prefs["new_sign_in"]:
        extra["sign_in_wanted"] = now
    store.put(name, prefs["new_reach"], who, "", **extra)
    aa._audit(
        "app_access.new_app",
        f"{name}: new app, {prefs['new_reach']}, open {who['mode']}, sign-in {'on' if prefs['new_sign_in'] else 'off'}",
        str((installer or {}).get("username") or ""),
    )
    if prefs["new_reach"] == "private":
        aa.sync_tailnet()
    return True


def _new_names(containers: list[dict[str, Any]]) -> list[str]:
    known, since = store.existing()
    if since <= 0:
        return []  # no record of what was here: nothing counts as new
    recs = store.records()
    out, older = [], []
    for c in _apps(containers):
        name = str(c["name"])
        created = c.get("created")
        made = float(created) if isinstance(created, (int, float)) and not isinstance(created, bool) else 0.0
        if made < since and name not in known:
            older.append(name)  # here before, though the first look missed it: known from now on
        elif name not in recs and name not in known and made >= since:
            out.append(name)
    if older:
        store.add_existing(older)
    return out


def _docker_answered() -> bool:
    """Docker answered the last question with its list (an empty list is then really no apps)."""
    from backend.hardware.docker_stats import docker_state

    st = docker_state()
    return bool(st.get("available") and st.get("answering") and st.get("as_of"))


def _sign_in(name: str, rec: dict[str, Any], containers: list[dict[str, Any]], now: float) -> None:
    """Puts Kiboto's sign-in in front of a new app when it can; else waits, or gives up and says why."""
    wanted = float(rec.get("sign_in_wanted") or now)
    c = aa.resolve(name, containers)
    if not c:
        return  # gone for now: app_access.reconcile forgets it after an hour
    refused = aa.sign_in_only_refusal(c, rec)
    code = refused.code if refused else ""
    if not code:
        try:
            aa.change(name, rec["mode"], sign_in_only=True)
            store.note(name, sign_in_wanted=None, sign_in_skipped=None)
            return
        except aa.AccessError as e:
            code = e.code
    if code in WAIT and now - wanted < PENDING_SECS:
        store.note(name, sign_in_wanted=wanted)  # a refused change may have rewritten the record
        return
    store.note(name, sign_in_wanted=None, sign_in_skipped=code)
    logger.info("[AppAccess] Kiboto's sign-in is not in front of the new app %s: %s", name, code)


def apply(containers: list[dict[str, Any]], now: float | None = None) -> list[str]:
    """Once a minute: the first time, records the apps here; then gives every new app the defaults
    and puts the sign-in in front of those waiting for it. Returns the apps adopted."""
    now = time.time() if now is None else now
    if not containers and not _docker_answered():
        return []  # Docker did not answer (slow at boot, restarting): nothing is recorded now
    if store.remember_existing([str(c["name"]) for c in _apps(containers)], now) or not containers:
        return []
    adopted = [n for n in _new_names(containers) if adopt(n, now=now)]
    for name, rec in store.records().items():
        if rec.get("sign_in_wanted"):
            _sign_in(name, rec, containers, now)
    return adopted
