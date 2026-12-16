"""Music on your phone (mkt-l): the catalog's Navidrome app on the household's Music folder, so phone
players that speak Subsonic (or OpenSubsonic) play it, each person with their own account.

How Kiboto reaches Navidrome: the container made from Navidrome's image is found through Docker, and
its own API (port 4533 inside the container: POST /auth/login and /auth/createAdmin, /api/user with
the sign-in's token) is dialled where Kiboto can reach it: on a network the two share, on its own
address when Kiboto runs on the machine, else through the port it publishes
(app_wiring_write.api_base, as for Jellyfin and UrBackup). Nothing leaves the machine.

What Kiboto keeps (data/navidrome_phone.json): the password of a Navidrome account of its own
("kiboto", an administrator there, since Navidrome has no API keys), made here at random, sealed like
the other app secrets (a key rotation seals it again) and never shown, sent to the page or logged; and,
per person, whether they use it and which Navidrome account is theirs. "Connect" asks a Navidrome
administrator's name and password once: while Navidrome has no account yet, that administrator is made
first with them (so its page is closed and they can still sign in); the password is then used to make
Kiboto's account and forgotten. Nothing changes in an installed Navidrome until an administrator
connects it.

People: an adult turns "Music on your phone" on in My account (off by default). Kiboto then links the
Navidrome account of the same name, or makes one with a random password that is not kept, so it can't
be used until the person picks their own in My account (Kiboto neither keeps nor shows that one). A
Navidrome administrator's account is linked but never changed. Turning it off, or a person who is no
longer an active adult, gives an account Kiboto made a new random password nobody knows (its playlists
and stars stay; it is never deleted). Every hour while connected the accounts are brought in line.
"""

from __future__ import annotations

import os
import secrets
import sqlite3
import time
from typing import Any
from urllib.parse import quote

import httpx

from backend import config, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

IMAGES = ("deluan/navidrome",)
WEB_PORT = 4533  # Navidrome's web page, its API and the Subsonic API, inside its container
OWN_ACCOUNT = "kiboto"
TIMEOUT_S = 10.0
MAX_ANSWER = 4_000_000
MIN_PASSWORD = 8
NOT_ADULT = ("guest", "kid")
EVERY_S = 3600
_LAST = {"at": 0.0}
# tests put an httpx.MockTransport here: Navidrome is never reached for real in tests
TRANSPORT: httpx.BaseTransport | None = None


class NavidromeError(RuntimeError):
    """Navidrome could not be read or changed; the text says why, for the person."""


class Refused(NavidromeError):
    """Navidrome did not accept a sign-in."""


# --- what Kiboto keeps ----------------------------------------------------------------------------


def _file() -> str:
    return os.path.join(config.DATA_DIR, "navidrome_phone.json")


def settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    data = data if isinstance(data, dict) else {}
    people = data.get("people")
    data["people"] = people if isinstance(people, dict) else {}
    return data


@json_locked(lambda *a, **k: _file())
def _update(changes: dict[str, Any]) -> dict[str, Any]:
    data = {**settings(), **changes}
    atomic_write_json(_file(), data)
    return data


@json_locked(lambda *a, **k: _file())
def _set_person(username: str, changes: dict[str, Any]) -> dict[str, Any]:
    data = settings()
    rec = {**(data["people"].get(username) or {}), **changes}
    data["people"][username] = rec
    atomic_write_json(_file(), data)
    return rec


def person(username: str) -> dict[str, Any]:
    rec = settings()["people"].get((username or "").lower())
    return dict(rec) if isinstance(rec, dict) else {}


def _own_password() -> str:
    value = settings().get("sealed")
    if not isinstance(value, str) or not value:
        return ""
    try:
        return secret_box.unseal(value)
    except secret_box.SecretBoxError:
        logger.warning("[Music] Kiboto's Navidrome password could not be opened (was the secret key changed?)")
        return ""


def connected() -> bool:
    """Kiboto has an account in Navidrome (read from the data folder only: Navidrome is not asked)."""
    return bool(settings().get("sealed"))


# --- finding Navidrome ------------------------------------------------------------------------------


def _is_navidrome(c: dict[str, Any]) -> bool:
    from backend.services.image_ref import split_ref

    image = str(c.get("Image") or "")
    repo = split_ref(image)[1] if image else ""
    return any(repo == name or repo.endswith("/" + name) for name in IMAGES)


def find_server() -> dict[str, Any] | None:
    """Navidrome's container (the first made from its image), or None when it isn't installed."""
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError as e:
        raise NavidromeError("Docker does not answer, so Navidrome can't be found.") from e
    if status != 200 or not isinstance(listed, list):
        raise NavidromeError("Docker does not answer, so Navidrome can't be found.")
    return next((c for c in listed if isinstance(c, dict) and _is_navidrome(c)), None)


def _me() -> dict[str, Any] | None:
    from backend.services import app_networks

    return app_networks._me()


def _base(c: dict[str, Any]) -> str:
    from backend.services.app_wiring_write import api_base

    base = api_base(c, WEB_PORT, _me())
    if not base:
        raise NavidromeError("Kiboto can't reach Navidrome: it publishes no port and shares no network.")
    return base


def published(c: dict[str, Any]) -> int | None:
    """The port Navidrome has on this NAS (4533 with the host's network), or None."""
    if str((c.get("HostConfig") or {}).get("NetworkMode") or "") == "host":
        return WEB_PORT
    for p in c.get("Ports") or []:
        if p.get("PrivatePort") == WEB_PORT and p.get("PublicPort") and str(p.get("Type") or "tcp") == "tcp":
            return int(p["PublicPort"])
    return None


def _server() -> dict[str, Any]:
    c = find_server()
    if c is None or str(c.get("State") or "") != "running":
        raise NavidromeError("Navidrome is not running. Start it in App Center first.")
    return c


# --- talking to Navidrome ---------------------------------------------------------------------------


class Client:
    """Navidrome's own API, with a sign-in's token once it has one."""

    def __init__(self, base: str, token: str = ""):
        self.base = base.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, body: Any = None) -> Any:
        headers = {"X-ND-Authorization": f"Bearer {self.token}"} if self.token else {}
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
                r = client.request(method, self.base + path, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise NavidromeError("Navidrome does not answer. Is it running?") from e
        if r.status_code in (401, 403):
            raise Refused("Navidrome did not accept Kiboto's sign-in.")
        if r.status_code not in (200, 201, 204) or len(r.content) > MAX_ANSWER:
            raise NavidromeError(f"Navidrome answered {r.status_code}.")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:
            raise NavidromeError("Navidrome's answer could not be read.") from e


def _login(base: str, name: str, password: str) -> dict[str, Any]:
    answer = Client(base).call("POST", "/auth/login", {"username": name, "password": password})
    if not isinstance(answer, dict) or not answer.get("token"):
        raise Refused("Navidrome did not accept that name and password.")
    return answer


def signed_in() -> Client:
    """A client signed in as Kiboto's own account."""
    password = _own_password()
    if not password:
        raise Refused("Kiboto is not connected to Navidrome yet.")
    base = _base(_server())
    return Client(base, str(_login(base, OWN_ACCOUNT, password)["token"]))


def _accounts(client: Client) -> list[dict[str, Any]]:
    return [u for u in client.call("GET", "/api/user") or [] if isinstance(u, dict) and u.get("id")]


def _library_ids(client: Client) -> list[int] | None:
    """Every library's id (Navidrome 0.58 and later give a new account its libraries), or None before."""
    try:
        libs = client.call("GET", "/api/library")
    except Refused:
        raise
    except NavidromeError:
        return None
    return [lib["id"] for lib in libs or [] if isinstance(lib, dict) and isinstance(lib.get("id"), int)]


def _new_account(client: Client, name: str, display: str, password: str, admin: bool) -> str:
    body: dict[str, Any] = {"userName": name, "name": display or name, "password": password, "isAdmin": admin}
    libs = _library_ids(client)
    if libs is not None:
        body["libraryIds"] = libs
    made = client.call("POST", "/api/user", body) or {}
    if not made.get("id"):
        raise NavidromeError("Navidrome did not make the account.")
    return str(made["id"])


def _new_password(client: Client, nd_id: str, password: str) -> None:
    """An administrator sets another account's password (Navidrome asks no current one then)."""
    path = f"/api/user/{quote(nd_id, safe='')}"
    account = client.call("GET", path) or {}
    client.call("PUT", path, {**account, "newPassword": password})


# --- connecting ------------------------------------------------------------------------------------


def connect(name: str, password: str, actor: str = "") -> dict[str, Any]:
    """Makes Kiboto's own Navidrome account with an administrator's one-time sign-in (made first when
    Navidrome has no account yet) and keeps its password sealed. The administrator's is not kept."""
    name = (name or "").strip()
    if not name or not password:
        raise ValueError("Type a Navidrome administrator's name and password.")
    if name.lower() == OWN_ACCOUNT:
        raise ValueError(f"{OWN_ACCOUNT} is Kiboto's own account in Navidrome. Choose another name.")
    base = _base(_server())
    first = False
    try:
        answer = Client(base).call("POST", "/auth/createAdmin", {"username": name, "password": password})
        first = isinstance(answer, dict) and bool(answer.get("token"))
    except Refused:
        answer = None  # Navidrome has accounts already: sign in with the one typed
    if not first:
        try:
            answer = _login(base, name, password)
        except Refused as e:
            raise Refused("Navidrome did not accept that name and password.") from e
    if not (answer or {}).get("isAdmin"):
        raise Refused("This Navidrome account is not an administrator.")
    admin = Client(base, str((answer or {})["token"]))
    own = secrets.token_urlsafe(24)
    found = next((u for u in _accounts(admin) if str(u.get("userName") or "").lower() == OWN_ACCOUNT), None)
    if found:
        _new_password(admin, str(found["id"]), own)
        own_id = str(found["id"])
    else:
        own_id = _new_account(admin, OWN_ACCOUNT, "Kiboto", own, admin=True)
    _update({"sealed": secret_box.seal(own), "own_id": own_id, "connected_at": time.time(), "connected_by": actor})
    _audit("music.phone.connect", actor, {"first_admin": first})
    logger.info("[Music] Kiboto is connected to Navidrome")
    try:
        keep_everyone()
    except NavidromeError as e:
        logger.info("[Music] Navidrome accounts wait for the next round: %s", e)
    return status()


def disconnect(actor: str = "") -> dict[str, Any]:
    """Forgets Kiboto's Navidrome password (its account there then opens for nobody). People's
    Navidrome accounts stay as they are."""
    _update({"sealed": "", "own_id": ""})
    _audit("music.phone.disconnect", actor, {})
    return status()


def _audit(event: str, actor: str, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the change itself
        logger.debug("[Music] could not write the security log", exc_info=True)


# --- people ----------------------------------------------------------------------------------------


def _users() -> dict[str, dict[str, Any]]:
    from backend.users_db import list_users

    return {str(u["username"]).lower(): u for u in list_users() if u.get("username")}


def may_use(user: dict[str, Any] | None) -> bool:
    """An active adult of the household."""
    return bool(user) and user.get("status", "active") == "active" and user.get("role_id") not in NOT_ADULT


def wanted(username: str, user: dict[str, Any] | None) -> bool:
    return bool(person(username).get("on")) and may_use(user)


def set_own(username: str, role_id: str, on: bool) -> dict[str, Any]:
    """An adult turns Music on your phone on or off for themselves."""
    if role_id in NOT_ADULT:
        raise PermissionError("Music on your phone is for the household's adults.")
    name = username.lower()
    _set_person(name, {"on": bool(on)})
    if connected():
        try:
            keep_person(signed_in(), name, _users().get(name))
        except NavidromeError as e:
            logger.info("[Music] %s's Navidrome account waits for the next round: %s", name, e)
    return mine(name, role_id)


def _link(client: Client, username: str, user: dict[str, Any]) -> None:
    """The person's Navidrome account: the one of the same name, else a new one with a password nobody
    knows (the person picks theirs in My account)."""
    rec = person(username)
    accounts = [u for u in _accounts(client) if str(u["id"]) != settings().get("own_id")]
    found = next((u for u in accounts if str(u["id"]) == rec.get("nd_id")), None)
    found = found or next((u for u in accounts if str(u.get("userName") or "").lower() == username), None)
    if found:
        made = bool(rec.get("made")) and str(found["id"]) == rec.get("nd_id")
        _set_person(username, {"nd_id": str(found["id"]), "made": made, "admin": bool(found.get("isAdmin"))})
        return
    display = str(user.get("display_name") or username)
    nd_id = _new_account(client, username, display, secrets.token_urlsafe(24), admin=False)
    logger.info("[Music] Made %s's Navidrome account", username)
    _set_person(username, {"nd_id": nd_id, "made": True, "admin": False, "locked": False})


def keep_person(client: Client, username: str, user: dict[str, Any] | None) -> None:
    """Links the person's account while they use it; an account Kiboto made gets a password nobody
    knows when they no longer do (once). A Navidrome administrator's account is never changed."""
    if wanted(username, user):
        if not person(username).get("nd_id"):
            _link(client, username, user or {})
        return
    rec = person(username)
    if rec.get("made") and rec.get("nd_id") and not rec.get("locked") and not rec.get("admin"):
        try:
            _new_password(client, str(rec["nd_id"]), secrets.token_urlsafe(24))
        except Refused:
            raise
        except NavidromeError:
            return  # removed in Navidrome: nothing to close
        _set_person(username, {"locked": True})
        logger.info("[Music] Closed %s's Navidrome account", username)


def keep_everyone() -> int:
    """Every person's account in line; how many use it."""
    client = signed_in()
    users = _users()
    using = 0
    for username in sorted(settings()["people"]):
        try:
            keep_person(client, username, users.get(username))
        except Refused:
            raise
        except NavidromeError as e:
            logger.info("[Music] %s's Navidrome account not brought up to date: %s", username, e)
            continue
        using += wanted(username, users.get(username))
    return using


def due(now: float) -> bool:
    """Every hour while Kiboto is connected to Navidrome (read from the data folder only)."""
    if now - _LAST["at"] < EVERY_S or not connected():
        return False
    _LAST["at"] = now
    return True


def tick(now: float | None = None) -> None:
    """The scheduler's round: Navidrome not answering waits for the next one."""
    try:
        keep_everyone()
    except NavidromeError as e:
        logger.info("[Music] Navidrome accounts wait for the next round: %s", e)


def set_password(username: str, password: str) -> None:
    """Sets the person's own Navidrome password; Kiboto neither keeps nor shows it."""
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Choose a password of at least {MIN_PASSWORD} characters.")
    name = username.lower()
    rec = person(name)
    if not rec.get("nd_id") or not wanted(name, _users().get(name)):
        raise PermissionError("Turn on Music on your phone first.")
    if rec.get("admin"):
        raise PermissionError("This is a Navidrome administrator's account: change its password in Navidrome.")
    _new_password(signed_in(), str(rec["nd_id"]), password)
    _set_person(name, {"locked": False})
    _audit("music.phone.password", name, {})


# --- what the pages show ---------------------------------------------------------------------------


def _nas_address() -> str:
    from backend.hardware.network import read_ip

    return str(read_ip() or "")


def _where() -> dict[str, Any]:
    """Whether Navidrome is installed and running, and the address phone players type."""
    c = find_server()
    if c is None:
        return {"installed": False, "running": False, "address": ""}
    port = published(c)
    ip = _nas_address() if port else ""
    return {
        "installed": True,
        "running": str(c.get("State") or "") == "running",
        "address": f"http://{ip}:{port}" if ip else "",
    }


def people_rows(users: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The household's adults and whether each uses it."""
    return [
        {"username": n, "display_name": str(u.get("display_name") or ""), "on": wanted(n, u)}
        for n, u in sorted(users.items())
        if may_use(u)
    ]


def status() -> dict[str, Any]:
    """The settings card's state. Never raises for Navidrome's sake: `problem` says why."""
    out: dict[str, Any] = {"installed": False, "running": False, "address": "", "connected": connected(), "problem": ""}
    try:
        out.update(_where())
    except NavidromeError as e:
        out["problem"] = str(e)
        return out
    if out["running"] and out["connected"]:
        try:
            signed_in()
        except Refused:
            out["problem"] = "Kiboto's account in Navidrome no longer opens. Connect again."
        except NavidromeError as e:
            out["problem"] = str(e)
    return out


def mine(username: str, role_id: str) -> dict[str, Any]:
    """My account › Music: whether the person uses it, their name there, and where it is."""
    name = username.lower()
    rec = person(name)
    try:
        found = _where()
    except NavidromeError:
        found = {"installed": False, "running": False, "address": ""}
    on = wanted(name, _users().get(name))
    return {
        "installed": found["installed"],
        "address": found["address"],
        "connected": connected(),
        "on": on,
        "linked": on and bool(rec.get("nd_id")),
        "own_admin": bool(rec.get("admin")),
        "can_turn_on": role_id not in NOT_ADULT,
        "name": name,
    }
