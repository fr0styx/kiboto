"""Each person's own apps (ADR 0010): which apps they see, and what they may do with each.

An app's record (app_access_store) says who may open it ("who") and who may look after it
("look_after"). From that, every person has one level per app:

    hidden      the default: the app is not theirs; Kiboto's pages answer as if it did not exist
    open        it is in their Apps list and they can open it (past Kiboto's sign-in where it has one)
    look_after  open, and also restart it, read its logs and update it (the safe update)
    admin       administrators and those who manage all apps: everything, in the Apps window

A new app is for administrators only until one shares it. Looking after an app never reaches its
Compose file, folders, devices, ports, access or terminal: those stay in the Apps window, for
administrators. An update that asks for an administrator's password, or moves a database to a new
major version, is skipped for someone who only looks after the app (update_runs says why).

Every route of this module checks the level itself (may / need), so hiding an app in the page is
never the only thing standing in the way. Kiboto's own containers are never anyone's app here.
"""

from __future__ import annotations

from typing import Any

from backend.services import app_access as aa
from backend.services import app_access_store as store

LEVELS = ("hidden", "open", "look_after", "admin")
LOG_LINES_MAX = 500


class NotYours(LookupError):
    """The app is not this person's at the level asked: answered like an app that is not there."""


def person(user_id: str, username: str, scopes: list[str]) -> dict[str, Any]:
    """The signed-in person as the checks need them, with the groups they are in now."""
    from backend.services import people_groups

    return {
        "id": str(user_id or ""),
        "username": username,
        "scopes": list(scopes or []),
        "groups": people_groups.groups_of(username),
    }


def level(user: dict[str, Any], rec: dict[str, Any]) -> str:
    """This person's level for an app with this record."""
    if aa.runs_apps(user.get("scopes") or []):
        return "admin"
    if aa.picked(user, rec["look_after"]):
        return "look_after"
    who = rec["who"]
    if who["mode"] == "everyone" or (who["mode"] == "some" and aa.picked(user, who)):
        return "open"
    return "hidden"


def may(user: dict[str, Any], name: str, need: str) -> bool:
    """Whether the person has at least the level `need` for the app (by its record's name)."""
    return LEVELS.index(level(user, store.record(name))) >= LEVELS.index(need)


def _address(c: dict[str, Any], rec: dict[str, Any]) -> str:
    """Where the person opens the app at home: its own web address (the firewall sends that to the
    sign-in when only Kiboto's sign-in lets people in)."""
    port = aa.app_port(c, rec)
    if not port:
        return ""
    scheme = "https" if str(c.get("webui_url") or "").startswith("https://") else "http"
    return f"{scheme}://[HOST]:{port}/"


def _entry(c: dict[str, Any], rec: dict[str, Any], lvl: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """What a person's list shows of an app: no container details. The logo is an address of
    Kiboto's that serves it to the people the app is shared with; category and tags (search words)
    come from the catalog app of the same image. `rows`: every container (a stack's part wears its
    main container's icon)."""
    from backend.services import app_logos

    public = ""
    if rec["mode"] == "public" and rec.get("funnel_port"):
        from backend.services import public_links

        dns = public_links.dns_name_cached()  # one Tailscale lookup a minute, not one per app per call
        public = aa.public_url(dns, int(rec["funnel_port"])) if dns else ""
    known = app_logos.facts(c)
    return {
        "name": str(c.get("name") or ""),
        "stack": c.get("stack") or "",
        "logo": app_logos.logo_url(c, rows),
        "category": known["category"],
        "tags": known["tags"],
        "state": str(c.get("state") or ""),
        "url": _address(c, rec),
        "public_url": public,
        "sign_in": rec["sign_in_only"] or bool(public),
        "level": lvl,
        "can": ["open", "restart", "logs", "update"] if lvl in ("look_after", "admin") else ["open"],
        "in_start": store.in_start(rec),
        "group": store.start_group(rec),
        "ask": [],
    }


def _visible(user: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, tuple[dict[str, Any], dict[str, Any], str]]:
    """The person's apps by container name: (container, record, level). Administrators get every
    app with a web page or a record; others only those shared with them. Never Kiboto's own."""
    admin = aa.runs_apps(user.get("scopes") or [])
    out: dict[str, tuple[dict[str, Any], dict[str, Any], str]] = {}
    for name, rec in store.records().items():
        c = aa.resolve(name, rows)
        lvl = level(user, rec)
        if c and not aa.is_kiboto(c) and lvl != "hidden":
            out[str(c["name"])] = (c, rec, lvl)
    if admin:
        for c in rows:
            key = str(c.get("name") or "")
            if key and key not in out and not aa.is_kiboto(c) and aa.web_port(c):
                out[key] = (c, store.record(key), "admin")
    return out


def askers(rec: dict[str, Any], people: list[dict[str, Any]], groups: dict[str, list[str]]) -> list[str]:
    """Whom to ask to start a stopped app: the people who look after it (picked, or in a group picked),
    else the administrators; by the names they show, at most three."""
    from backend.services import people_groups

    team = rec["look_after"]
    active = [u for u in people if u.get("status", "active") == "active"]
    shown = [str(u.get("display_name") or u.get("username") or "") for u in active]
    picked = [
        n
        for u, n in zip(active, shown, strict=True)
        if str(u.get("id") or "") in team["people"]
        or set(people_groups.groups_of(str(u.get("username") or ""), groups)) & set(team["groups"])
    ]
    admins = [n for u, n in zip(active, shown, strict=True) if u.get("role_id") in ("superadmin", "admin")]
    return [n for n in (picked or admins) if n][:3]


def mine(user: dict[str, Any], containers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """GET /api/apps/mine: the person's apps, by name (see _visible). A stopped app the person may
    only open also says whom to ask to start it ("ask")."""
    rows = aa._containers() if containers is None else containers
    out = []
    lookup: tuple[list[dict[str, Any]], dict[str, list[str]]] | None = None
    for c, rec, lvl in _visible(user, rows).values():
        entry = _entry(c, rec, lvl, rows)
        if lvl == "open" and entry["state"] != "running":
            if lookup is None:  # read the people once per list, and only when an app needs it
                from backend.services import people_groups
                from backend.users_db import list_users

                lookup = (list_users(), people_groups.list_groups())
            entry["ask"] = askers(rec, *lookup)
        out.append(entry)
    return sorted(out, key=lambda e: e["name"].lower())


def logo(user: dict[str, Any], name: str, containers: list[dict[str, Any]] | None = None) -> tuple[bytes, str]:
    """The logo of an app in the person's list (GET /api/apps/{name}/logo): only an app that list
    holds, by the name it shows. NotYours when it is not theirs or has no logo to show."""
    from backend.services import app_logos

    rows = aa._containers() if containers is None else containers
    hit = _visible(user, rows).get(name)
    found = app_logos.logo(hit[0], rows) if hit else None
    if not found:
        raise NotYours(name)
    return found


def allowed_people(name: str) -> list[str]:
    """The active people (user ids) who may open the app: administrators, and those it is shared with.
    Family sign-in lets exactly these into an app connected after ADR 0010."""
    from backend.services import people_groups
    from backend.users_db import get_user_by_id, list_users

    rec = store.record(name) if store.NAME.match(name or "") else store.record("")
    groups = people_groups.list_groups()
    out = []
    for u in list_users():
        if u.get("status") != "active":
            continue
        uid = str(u.get("id") or "")
        scopes = list(u.get("scopes") or (get_user_by_id(uid) or {}).get("scopes") or [])
        if str(u.get("role_id") or "") == "admin":
            scopes.append("system:config")
        user = {"id": uid, "username": str(u.get("username") or ""), "scopes": scopes}
        user["groups"] = people_groups.groups_of(user["username"], groups)
        if level(user, rec) != "hidden":
            out.append(uid)
    return sorted(out)


def need(user: dict[str, Any], name: str, lvl: str) -> dict[str, Any]:
    """The app's container when the person has at least `lvl` for it; NotYours otherwise (an app
    that is not there, is Kiboto's own, or is not theirs at that level all answer the same)."""
    c = aa.resolve(name)
    if not c or aa.is_kiboto(c) or not may(user, str(c["name"]), lvl):
        raise NotYours(name)
    return c


def _members(c: dict[str, Any]) -> list[str]:
    """The containers that make up the app: its Compose project's, or itself."""
    stack = c.get("stack")
    if not stack:
        return [str(c["name"])]
    rows = aa._containers()
    found = sorted(str(r["name"]) for r in rows if r.get("stack") == stack and not aa.is_kiboto(r))
    return found or [str(c["name"])]


def restart(user: dict[str, Any], name: str) -> dict[str, Any]:
    """Restarts every container of the app (a stopped one starts)."""
    from backend.hardware.docker_stats import container_action

    c = need(user, name, "look_after")
    results = {m: container_action(m, "restart") for m in _members(c)}
    failed = [m for m, r in results.items() if not r.get("success")]
    said = f"failed {', '.join(failed)}" if failed else "restarted"
    aa._audit("app_use.restart", f"{c['name']}: {said}", user["username"])
    return {"name": str(c["name"]), "restarted": [m for m in results if m not in failed], "failed": failed}


def logs(user: dict[str, Any], name: str, tail: int = 200) -> dict[str, Any]:
    """The app's last log lines (its web page's container)."""
    from backend.services.compose_synthesizer import get_container_logs_chunk

    c = need(user, name, "look_after")
    out = get_container_logs_chunk(str(c["name"]), max(10, min(LOG_LINES_MAX, int(tail))))
    return {"name": str(c["name"]), "lines": out.get("lines") or [], "error": out.get("error") or ""}


def update(user: dict[str, Any], name: str) -> dict[str, Any]:
    """Starts the safe update of the app as a job, when there is a new version. An update that needs
    an administrator's password or moves a database is skipped and said so in the job's line."""
    from backend.services import update_runs

    c = need(user, name, "look_after")
    app = str(c.get("stack") or c["name"])
    res = update_runs.start_update_all(user["username"] or None, only=[app], kind="manual")
    aa._audit("app_use.update", f"{app}: {res.get('status')}", user["username"])
    return {"name": str(c["name"]), "app": app, "status": res.get("status"), "job_id": res.get("job_id")}


def update_report(user: dict[str, Any], name: str, job_id: str) -> dict[str, Any]:
    """How the update of this app goes: only a job about this very app."""
    from backend.services import update_runs

    c = need(user, name, "look_after")
    app = str(c.get("stack") or c["name"])
    found = update_runs.report(job_id)
    if not found or [a.get("app") for a in found.get("apps") or []] != [app]:
        raise NotYours(job_id)
    return found
