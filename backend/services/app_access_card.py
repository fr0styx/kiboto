"""The "Apps from anywhere" card (RES-6) on top of per-app access: every app it puts on the internet
goes behind Kiboto's sign-in (backend/services/app_access.py), never straight onto Funnel.

The card and its routes stay as they were: a publish sets the app's access to "public" through
app_access (the gate first, Funnel to the gate), and "Take off the internet" puts the app back to
what it was before (home or private). A request made before the tailnet's owner allowed Funnel
waits (public_apps.pending) and is finished by the next reading of someone who may change settings.

An app the card published before this version went straight from Funnel to its port, with no
sign-in. At the first start after the update each one is moved behind the gate once, keeping its
address, or taken off the internet when that can't be done; either way the activity log and the
notifications say so. While Tailscale doesn't answer, nothing is decided (its Funnel settings
outlive a restart, so the app could otherwise stay published without the gate).
"""

from __future__ import annotations

from typing import Any

from backend.config import logger
from backend.services import app_access, public_apps, public_links
from backend.services import app_access_store as store

MOVED_FLAG = "older_card_behind_sign_in"


def _row(name: str, rec: dict[str, Any], dns: str, web: dict[str, Any], allow: dict[str, Any]) -> dict[str, Any]:
    fp = int(rec.get("funnel_port") or 0)
    host = f"{dns}:{fp}"
    handlers = (web.get(host) or {}).get("Handlers") or {} if allow.get(host) else {}
    c = app_access.resolve(name) or {}
    return {
        "name": name,
        "funnel_port": fp,
        "url": f"https://{dns}" + ("" if fp == 443 else f":{fp}") if dns else "",
        "live": "/" in handlers,
        "approval_url": rec.get("approval_url", ""),
        "controls_server": bool(public_apps.controls_server(name, str(c.get("image") or ""))),
        "sign_in": True,
        "who": rec["who"],
    }


def status(finish_pending: bool = False) -> dict[str, Any]:
    """GET /api/network/public-apps. `finish_pending`: a request that waited for the tailnet owner's
    steps is carried out now; only for someone who may change settings (SET-02)."""
    ready = public_links.funnel_readiness()
    waiting = public_apps.pending()
    if finish_pending and waiting and ready["ready"]:
        public_apps.clear_pending()
        try:
            publish(waiting["name"], int(waiting["host_port"]), int(waiting["funnel_port"]), waiting.get("actor", ""))
        except app_access.AccessError as e:
            logger.warning("[PublicApps] the waiting request could not be finished: %s", e)
        waiting = {}
    dns, web, allow = app_access.funnel_doc()
    published = [
        _row(name, rec, dns, web, allow)
        for name, rec in sorted(store.records().items())
        if rec["mode"] == "public" and rec.get("funnel_port")
    ]
    for port, entry in sorted(public_apps.records().items()):  # the older way, until moved
        published.append({**entry, "funnel_port": port, "url": "", "live": False, "sign_in": False})
    taken = app_access.taken_funnel_ports("", web, dns)
    return {
        "tailscale": bool(dns),
        "funnel": ready,
        "pending": {"name": waiting["name"], "funnel_port": waiting["funnel_port"]} if waiting else None,
        "published": published,
        "free_ports": [
            p for p in app_access.FUNNEL_PORTS if p not in taken and (not ready["ports"] or p in ready["ports"])
        ],
        "apps": public_apps.apps() if dns else [],
    }


def publish(name: str, host_port: int, funnel_port: int, actor: str = "") -> dict[str, Any]:
    """POST /api/network/public-apps: the app goes public behind Kiboto's sign-in."""
    if funnel_port not in app_access.FUNNEL_PORTS:
        raise app_access.AccessError("Apps go on port 10000 or 443.", "port_taken", port=funnel_port)
    app = next((a for a in public_apps.apps() if a["name"] == name), None)
    if not app or host_port not in app["ports"]:
        # not a running app with that port on the host, or Kiboto itself (its page, its parts)
        raise app_access.AccessError(
            f"{name} can't go on the internet on port {host_port}.", "not_offered", app=name, port=host_port
        )
    if public_links.dns_name() and not public_links.funnel_readiness()["ready"]:
        public_apps.keep_pending(name, host_port, funnel_port, actor)
        return status()
    app_access.change(name, "public", None, actor, port=host_port, funnel_port=funnel_port)
    return status()


def unpublish(funnel_port: int, actor: str = "") -> dict[str, Any]:
    """DELETE /api/network/public-apps/{funnel_port}: back to what the app was before (home or
    private); a waiting request or an app published the older way just goes."""
    if (public_apps.pending() or {}).get("funnel_port") == funnel_port:
        public_apps.clear_pending()
        return status()
    for name, rec in store.records().items():
        if rec["mode"] == "public" and int(rec.get("funnel_port") or 0) == funnel_port:
            app_access.change(name, str(rec.get("before") or "home"), actor=actor)
            return status()
    public_apps.unpublish(funnel_port, actor)  # KeyError when nothing is there
    return status()


def _notice(name: str, moved: bool, url: str) -> None:
    from backend.services.notifications import send_notification
    from backend.state import event_text

    if moved:
        title = "An app now asks for Kiboto's sign-in"
        msg = (
            f"{name} was on the internet without Kiboto's sign-in. Its link stays the same; visitors now "
            "sign in to Kiboto first, and only administrators get in until you choose who can open it."
        )
        text = event_text("app_behind_signin", name=name, url=url)
    else:
        title = "An app was taken off the internet"
        msg = (
            f"{name} was on the internet without Kiboto's sign-in and could not be put behind it, so it "
            "was taken off. Give it a public link again from its Access settings."
        )
        text = event_text("app_off_internet", name=name)
    try:
        send_notification(title, msg, level="warning", event_type="security", dedup_key=f"app-gate-{name}", text=text)
    except (OSError, RuntimeError, ValueError):
        logger.warning("[PublicApps] the notice about %s was not sent", name, exc_info=True)


def move_older_once() -> list[str]:
    """Once after the update: every app the card published straight onto Funnel goes behind the
    sign-in at the same address, or off the internet. Returns the names handled."""
    if store.flag(MOVED_FLAG):
        return []
    older = public_apps.records()
    if older and (app_access.remote_state() != "Running" or not app_access.docker_answers()):
        return []  # Tailscale or Docker doesn't answer: nothing is decided now, look again later
    done = []
    for port, entry in sorted(older.items()):
        name = str(entry.get("name") or "")
        try:
            view = app_access.change(
                name, "public", None, "", port=int(entry.get("host_port") or 0) or None, funnel_port=port
            )
            _notice(name, True, str(view.get("url") or ""))
        except app_access.AccessError as e:
            logger.warning("[PublicApps] %s could not go behind the sign-in (%s): taken off the internet", name, e)
            if port in public_apps.records():  # still there: the gate step never started
                public_apps.unpublish(port, "")
            _notice(name, False, "")
        done.append(name)
    store.set_flag(MOVED_FLAG)
    return done
