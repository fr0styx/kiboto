"""Desktop widgets that apps offer (mkt-o): small cards an app serves itself, shown on the desktop.

An app's catalog entry may name its widgets:

    "widgets": [{"id": "status", "title": "Downloads", "path": "/kiboto-widget/index.html",
                 "sizes": ["small", "medium"], "titles": {"de": "Downloads", "zh": "下载"}}]

"titles" is optional: the widget's title in Kiboto's other languages, shown when the person's
language is one of them; the desktop shows "title" otherwise.

The app serves the page at that path on its own web port; Kiboto reaches it where it reaches the
other apps it talks to (app_wiring_write.api_base), so it works with Kiboto in a container too. Nothing shows until an administrator
allows the app (ALLOWED_FILE, empty by default), and only people who may open the app see its
widgets in the desktop's widget list (app_use's levels; administrators every app).

The desktop shows a widget in an iframe with sandbox="allow-scripts" and nothing more: the app's
page runs in an origin of its own (an opaque one), so it can't read Kiboto's page, storage or
cookies, open windows, send forms or move the desktop to another address. The page comes through
Kiboto at /api/app-widgets/f/<token>/<file>: the token, signed with Kiboto's secret, names the app,
the widget's folder, the person and when it runs out, and is the only credential the address
carries; each request checks again that the app is allowed and the person may still open it.
Relative addresses in the page (its scripts, styles, pictures and the data it fetches) stay under
the same token and so reach only the widget's folder of that app, by GET. The person's session is
never sent to the app: Kiboto's cookies, the Authorization header and every other request header
stay behind, and the app's cookies and headers never reach the browser. Every answer carries its
own sandbox policy as well, so the address opened on its own is just as closed in."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import time
from typing import Any

from backend import config
from backend.fsutil import atomic_write_json, locked_json, read_json

ALLOWED_FILE = os.path.join(config.DATA_DIR, "app_widgets.json")
SIZES = {"small": 96, "medium": 176}  # the frame's height in pixels; the width is a widget's
MAX_WIDGETS = 4  # per app
TOKEN_SECS = 6 * 3600  # the desktop asks for new addresses at each load and every few hours
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT_SECS = 5.0
PREFIX = "/api/app-widgets/f/"
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_PATH = re.compile(r"^/[A-Za-z0-9._~/-]{0,199}$")
_SUB = re.compile(r"^[A-Za-z0-9._~/-]{0,200}$")
_LABEL = b"kiboto-app-widget:"
LANGS = ("en", "de", "es", "fr", "zh")  # the languages Kiboto's pages speak
_MAC_LEN = 32
# what the browser gets of the app's answer
_TYPES = re.compile(r"^[a-z]+/[a-z0-9.+-]+(; *charset=[A-Za-z0-9_-]+)?$")


def _path() -> str:
    return ALLOWED_FILE  # read at call time: tests point it elsewhere


def allowed() -> set[str]:
    """The apps (container names) an administrator allowed to show widgets; none by default."""
    data = read_json(_path(), {})
    names = data.get("apps") if isinstance(data, dict) else None
    return {str(n) for n in names or [] if isinstance(n, str) and _NAME.match(n)}


def set_allowed(name: str, on: bool) -> bool:
    """Allows the app's widgets or takes them away again; whether they are allowed now."""
    with locked_json(_path()):
        names = allowed()
        names = names | {name} if on else names - {name}
        atomic_write_json(_path(), {"apps": sorted(names)})
    return on


def _clean_path(path: Any) -> str:
    p = str(path or "")
    if not _PATH.match(p) or "//" in p or any(s in (".", "..") for s in p.split("/")):
        return ""
    return p


def _title(value: Any) -> str:
    return " ".join(str(value or "").split())[:40]


def _titles(value: Any) -> dict[str, str]:
    """A widget's title in Kiboto's languages, from "titles": {"de": ..., "zh-CN": ...}; others left out."""
    out: dict[str, str] = {}
    for lang, words in value.items() if isinstance(value, dict) else ():
        code = str(lang).lower()[:2]
        text = _title(words) if isinstance(words, str) else ""
        if code in LANGS and text and code not in out:
            out[code] = text
    return out


def declared(entry: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The widgets a catalog entry names, checked: an id, a title (and its words in Kiboto's other
    languages, if given), a path on the app and the sizes it fits ("small", "medium"; the first is
    the default). Anything else is left out."""
    raw = (entry or {}).get("widgets")
    out: list[dict[str, Any]] = []
    for w in raw if isinstance(raw, list) else []:
        if not isinstance(w, dict) or len(out) >= MAX_WIDGETS:
            continue
        wid, path = str(w.get("id") or ""), _clean_path(w.get("path"))
        title = _title(w.get("title"))
        fits = w.get("sizes", ["small"])
        sizes = [s for s in fits if s in SIZES] if isinstance(fits, list) else []
        if _ID.match(wid) and path and title and sizes and wid not in {o["id"] for o in out}:
            out.append({"id": wid, "title": title, "path": path, "sizes": list(dict.fromkeys(sizes))})
            if titles := _titles(w.get("titles")):
                out[-1]["titles"] = titles
    return out


def _catalog() -> dict[str, dict[str, Any]]:
    """The catalog entries that name widgets, by image repository (the first entry of an image wins)."""
    from backend.services.app_catalog import get_all_catalog_apps
    from backend.services.app_logos import image_repo

    out: dict[str, dict[str, Any]] = {}
    try:
        apps = get_all_catalog_apps()
    except (OSError, ValueError, TypeError):
        return out
    for app in apps:
        if isinstance(app, dict) and app.get("widgets"):
            out.setdefault(image_repo(str(app.get("image") or "")), app)
    return out


def _rows() -> list[dict[str, Any]]:
    from backend.services import app_access

    return app_access._containers()


def _offers(c: dict[str, Any], catalog: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    from backend.services.app_logos import image_repo

    return declared(catalog.get(image_repo(str(c.get("image") or ""))))


def available(user: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """The widgets this person may add: of running apps an administrator allowed, that the person
    may open; each with a fresh address for its frame."""
    from backend.services import app_use

    names = allowed()
    if not names:
        return []
    catalog = _catalog()
    out = []
    for name, (c, _rec, _lvl) in sorted(app_use._visible(user, _rows() if rows is None else rows).items()):
        if name not in names or c.get("state") != "running":
            continue
        for w in _offers(c, catalog):
            base, _, page = w["path"].rpartition("/")
            out.append(
                {
                    "app": name,
                    "id": w["id"],
                    "title": w["title"],
                    "sizes": w["sizes"],
                    "url": PREFIX + mint(name, w["id"], base + "/", str(user.get("id") or "")) + "/" + page,
                }
            )
            if w.get("titles"):
                out[-1]["titles"] = w["titles"]
    return out


def offered(rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """For administrators: every installed app whose catalog entry names widgets, and whether it is allowed."""
    from backend.services import app_access

    names = allowed()
    catalog = _catalog()
    out = []
    for c in _rows() if rows is None else rows:
        name = str(c.get("name") or "")
        widgets = _offers(c, catalog) if name and not app_access.is_kiboto(c) else []
        if widgets:
            out.append({"app": name, "widgets": [w["title"] for w in widgets], "allowed": name in names})
    return sorted(out, key=lambda e: e["app"].lower())


# --- the frame's address ------------------------------------------------------------------------


def _mac(body: str) -> str:
    return hmac.new(config.SECRET_KEY.encode("utf-8"), _LABEL + body.encode(), hashlib.sha256).hexdigest()[:_MAC_LEN]


def mint(app: str, wid: str, base: str, user_id: str, now: float | None = None) -> str:
    """The token of a widget's frame: app, widget, its folder on the app, the person, the end."""
    end = int((time.time() if now is None else now) + TOKEN_SECS)
    body = base64.urlsafe_b64encode(json.dumps([app, wid, base, user_id, end]).encode()).decode().rstrip("=")
    return f"{body}.{_mac(body)}"


def opened(token: str, now: float | None = None) -> dict[str, Any] | None:
    """What a token opens, when it is Kiboto's and still runs: {app, id, base, user_id}."""
    body, _, mac = (token or "").partition(".")
    if len(body) > 1200 or len(mac) != _MAC_LEN or not hmac.compare_digest(_mac(body), mac):
        return None
    try:
        app, wid, base, user_id, end = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, TypeError):
        return None
    if not isinstance(end, int) or end < (time.time() if now is None else now):
        return None
    return {"app": str(app), "id": str(wid), "base": str(base), "user_id": str(user_id)}


def may_see(grant: dict[str, Any]) -> bool:
    """Whether the token's person may still see the app's widget: the app allowed, the account
    active, and the person still one who may open the app."""
    from backend.services import app_use
    from backend.users_db import get_user_by_id

    if grant["app"] not in allowed():
        return False
    u = get_user_by_id(grant["user_id"])
    if not u or str(u.get("status") or "active") != "active":
        return False
    user = app_use.person(str(u["id"]), str(u.get("username") or ""), list(u.get("scopes") or []))
    return app_use.may(user, grant["app"], "open")


def sub_ok(sub: str) -> bool:
    """A file under the widget's folder: no way out of it, no odd characters."""
    return (
        bool(_SUB.match(sub or ""))
        and "//" not in sub
        and not sub.startswith("/")
        and all(s not in (".", "..") for s in sub.split("/"))
    )


def frame_policy(origin: str, token: str) -> str:
    """The answer's own policy: sandboxed (no same origin, so no Kiboto cookies or storage), and
    everything it loads or asks for only under its own token."""
    own = f"{origin}{PREFIX}{token}/" if re.match(r"^https?://[A-Za-z0-9.:\[\]-]+$", origin) else "'self'"
    return "; ".join(
        [
            "sandbox allow-scripts",
            "default-src 'none'",
            f"script-src {own} 'unsafe-inline'",
            f"style-src {own} 'unsafe-inline'",
            f"img-src {own} data:",
            f"font-src {own} data:",
            f"connect-src {own}",
            "frame-ancestors 'self'",
            "form-action 'none'",
            "base-uri 'none'",
        ]
    )


def answer_type(value: str) -> str:
    v = (value or "").strip().lower()
    return v if _TYPES.match(v) else "application/octet-stream"


_BASES: dict[str, tuple[float, str]] = {}  # app -> (when, scheme://host:port), read again now and then


def _docker() -> list[dict[str, Any]]:
    """Docker's own container list (with each container's networks), empty when it does not answer."""
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError:
        return []
    return listed if status == 200 and isinstance(listed, list) else []


def _me() -> dict[str, Any] | None:
    from backend.services import app_networks

    return app_networks._me()


def _inside_port(c: dict[str, Any], public: int) -> int:
    """The port inside the container behind the web port the app publishes (the same with the
    host's network)."""
    for p in c.get("ports") or []:
        if p.get("public_port") == public and str(p.get("type") or "tcp") == "tcp" and p.get("private_port"):
            return int(p["private_port"])
    return public


def address(app: str) -> str | None:
    """scheme://host:port where Kiboto itself reaches the app's web page, as for the other apps
    Kiboto talks to (app_wiring_write.api_base: on a network Kiboto shares with it, by its own
    address when Kiboto runs on the machine, else through the port it publishes). The port is the
    app's own web port from its container, never anything the request says. None while the app
    doesn't run or Kiboto can't reach it."""
    from backend.services import app_access
    from backend.services.app_wiring_write import api_base

    hit = _BASES.get(app)
    if hit and time.time() - hit[0] < app_access.CACHE_SECS:
        return hit[1]
    target = app_access.target(app)
    c = app_access.resolve(app) if target else None
    if not target or not c:
        return None
    raw = next((d for d in _docker() if "/" + str(c.get("name") or "") in (d.get("Names") or [])), None)
    base = api_base(raw, _inside_port(c, target.port), _me()) if raw else ""
    if not base.startswith("http://"):
        return None
    found = ("https" if target.scheme == "https" else "http") + base[len("http") :]
    _BASES[app] = (time.time(), found)
    return found


def upstream(grant: dict[str, Any], sub: str, query: str) -> str | None:
    """The app's own address of the file, or None while the app doesn't run. Host and port come
    only from address(); the path is quoted (no "@", ":", "?" or "#" left to read as anything but
    path) and always starts with "/"."""
    from urllib.parse import quote

    at = address(grant["app"])
    if not at:
        return None
    path = "/" + (grant["base"] + sub).lstrip("/")
    url = at + quote(path, safe="/._~-")
    return url + ("?" + quote(query, safe="=&+%._~-") if query else "")


async def fetch(url: str) -> tuple[int, bytes, str]:
    """GET the file from the app with no header of the person's: (status, body, type). A move to
    another address, an answer too large or no answer at all is a 502."""
    import httpx

    try:
        # an app on https has a certificate of its own making, as the gate takes it
        async with httpx.AsyncClient(timeout=TIMEOUT_SECS, verify=False, follow_redirects=False) as client:
            async with client.stream("GET", url, headers={"Accept": "*/*", "User-Agent": "Kiboto-widget"}) as r:
                if 300 <= r.status_code < 400:
                    return 502, b"", "text/plain"
                body = b""
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        return 502, b"", "text/plain"
                return r.status_code, body, answer_type(r.headers.get("content-type", ""))
    except httpx.HTTPError:
        return 502, b"", "text/plain"
