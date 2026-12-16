"""Seamless Jellyfin for the TV (mkt-i): the catalog's Jellyfin app on Kiboto's library, so TVs use
Jellyfin's own apps on the same films, shows and places as Kiboto's Videos.

How Kiboto reaches Jellyfin: the container made from Jellyfin's image is found through Docker, and
its API (port 8096 inside the container) is dialled where Kiboto can reach it: on a network the two
share, on its own address when Kiboto runs on the machine, else through the port it publishes
(app_wiring_write.api_base, as for UrBackup and the other apps). Nothing leaves the machine.

What Kiboto keeps (data/jellyfin_tv.json): an API key of its own in Jellyfin, made with an
administrator's one-time Jellyfin sign-in ("Connect to Kiboto"; that password is used once and never
kept, and the sign-in's session is ended), sealed like the other app secrets (a key rotation seals
it again) and never shown, sent to the page or logged; and, per person, whether they use Jellyfin
on the TV and which Jellyfin account is theirs. Nothing changes in an installed Jellyfin until an
administrator connects it.

People: an adult turns "Use on the TV" on in My account (off by default); a kid's is turned on by
an adult of the household. Kiboto then links the Jellyfin account of the same name, or makes one
(with a random password that is not kept, so it can't be used until the person picks their own in
My account; Kiboto never shows or stores that one either). The account's libraries follow what the
person may open in Kiboto (a library shows when the person may open every folder it reads), and
an age limit an administrator gave the person in Videos becomes Jellyfin's parental rating limit.
A Jellyfin administrator's account is linked but never changed. Turning it off, or a person who
is no longer active, turns off an account Kiboto made (never deletes it).

With "Sign in on TVs with Kiboto" on (jellyfin_quick.py, mkt-u, off by default), every adult who may
watch gets an account without turning it on, and a new account's password is kept sealed so the person
can sign a TV in with Jellyfin's own Quick Connect code from Kiboto.

Watch state (watched, and where each person stopped) is kept the same both ways in jellyfin_watch.py.
"""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from backend import config, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

IMAGES = ("jellyfin/jellyfin", "linuxserver/jellyfin")  # the catalog's image, and LinuxServer's
WEB_PORT = 8096  # Jellyfin's web page and API, inside its container
APP_NAME = "Kiboto"
DEVICE = 'MediaBrowser Client="Kiboto", Device="Kiboto", DeviceId="kiboto-tv", Version="1"'
TIMEOUT_S = 10.0
MAX_ANSWER = 64_000_000  # a big library's item list
MIN_PASSWORD = 8
NO_TV_ROLES = ("guest", "helper")  # never on the TV (a helper is there for a limited time)
KID = "kid"
# what an age limit blocks when the person may not see videos without a rating
UNRATED_BLOCKED = ["Movie", "Series", "Trailer"]
# the only place the sign-in plugin may come from: Jellyfin's official plugin repository
OFFICIAL_REPO_HOST = "repo.jellyfin.org"
_SSO_NAME = re.compile(r"\b(sso|single sign-?on)\b", re.IGNORECASE)
# tests put an httpx.MockTransport here: Jellyfin is never reached for real in tests
TRANSPORT: httpx.BaseTransport | None = None


class JellyfinError(RuntimeError):
    """Jellyfin could not be read or changed; the text says why, for the person."""


class Refused(JellyfinError):
    """Jellyfin did not accept a sign-in or Kiboto's key."""


# --- what Kiboto keeps ----------------------------------------------------------------------------


def _file() -> str:
    return os.path.join(config.DATA_DIR, "jellyfin_tv.json")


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


def _key() -> str:
    """Kiboto's own Jellyfin API key, opened; "" when there is none or it can't be opened."""
    value = settings().get("key")
    if not isinstance(value, str) or not value:
        return ""
    try:
        return secret_box.unseal(value)
    except secret_box.SecretBoxError:
        logger.warning("[TV] Kiboto's Jellyfin key could not be opened (was the secret key changed?)")
        return ""


def quick_on() -> bool:
    """The household switch "Sign in on TVs with Kiboto" (mkt-u, jellyfin_quick.py) is on."""
    return bool(settings().get("quick"))


def connected() -> bool:
    """Kiboto has a key for Jellyfin (read from the data folder only: Jellyfin is not asked)."""
    return bool(settings().get("key"))


# --- finding Jellyfin -------------------------------------------------------------------------------


def _is_jellyfin(c: dict[str, Any]) -> bool:
    from backend.services.image_ref import split_ref

    image = str(c.get("Image") or "")
    repo = split_ref(image)[1] if image else ""
    return any(repo == name or repo.endswith("/" + name) for name in IMAGES)


def _containers() -> list[dict[str, Any]]:
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError as e:
        raise JellyfinError("Docker does not answer, so Jellyfin can't be found.") from e
    if status != 200 or not isinstance(listed, list):
        raise JellyfinError("Docker does not answer, so Jellyfin can't be found.")
    return listed


def find_server() -> dict[str, Any] | None:
    """Jellyfin's container (the first made from its image), or None when it isn't installed."""
    return next((c for c in _containers() if isinstance(c, dict) and _is_jellyfin(c)), None)


def _me() -> dict[str, Any] | None:
    from backend.services import app_networks

    return app_networks._me()


def _base(c: dict[str, Any]) -> str:
    from backend.services.app_wiring_write import api_base

    base = api_base(c, WEB_PORT, _me())
    if not base:
        raise JellyfinError("Kiboto can't reach Jellyfin: it publishes no port and shares no network.")
    return base


def published(c: dict[str, Any]) -> int | None:
    """The port Jellyfin's page has on this NAS (8096 with the host's network), or None."""
    if str((c.get("HostConfig") or {}).get("NetworkMode") or "") == "host":
        return WEB_PORT
    for p in c.get("Ports") or []:
        if p.get("PrivatePort") == WEB_PORT and p.get("PublicPort") and str(p.get("Type") or "tcp") == "tcp":
            return int(p["PublicPort"])
    return None


def mounts(c: dict[str, Any]) -> list[tuple[str, str]]:
    """(folder inside Jellyfin, folder on this NAS) for each folder given to it, the deepest first."""
    out = []
    for m in c.get("Mounts") or []:
        dest, src = str(m.get("Destination") or ""), str(m.get("Source") or "")
        if m.get("Type", "bind") == "bind" and dest.startswith("/") and src.startswith("/"):
            out.append((os.path.normpath(dest), os.path.normpath(src)))
    return sorted(out, key=lambda m: len(m[0]), reverse=True)


def to_nas(path: str, table: list[tuple[str, str]]) -> str:
    """A path as Jellyfin sees it, as it is on this NAS ("" when it is not in a folder given to it)."""
    p = os.path.normpath(str(path or "")).replace("\\", "/")
    for dest, src in table:
        if p == dest or p.startswith(dest.rstrip("/") + "/"):
            return os.path.normpath(src + p[len(dest) :])
    return ""


# --- talking to Jellyfin ----------------------------------------------------------------------------


class Client:
    """Jellyfin's API with Kiboto's device name, and its key (or a sign-in's token) when it has one."""

    def __init__(self, base: str, token: str = ""):
        self.base = base.rstrip("/")
        self.token = token

    def call(self, method: str, path: str, params: dict[str, Any] | None = None, body: Any = None) -> Any:
        auth = DEVICE + (f', Token="{self.token}"' if self.token else "")
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
                r = client.request(method, self.base + path, params=params, json=body, headers={"Authorization": auth})
        except httpx.HTTPError as e:
            raise JellyfinError("Jellyfin does not answer. Is it running?") from e
        if r.status_code in (401, 403):
            raise Refused("Jellyfin did not accept Kiboto's sign-in.")
        if r.status_code not in (200, 204) or len(r.content) > MAX_ANSWER:
            raise JellyfinError(f"Jellyfin answered {r.status_code}.")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:
            raise JellyfinError("Jellyfin's answer could not be read.") from e

    def first(self, method: str, paths: list[str], params: dict[str, Any] | None = None, body: Any = None) -> Any:
        """The first of `paths` that Jellyfin has (newer versions moved some routes)."""
        for i, path in enumerate(paths):
            try:
                return self.call(method, path, params, body)
            except Refused:
                raise
            except JellyfinError as e:
                if i == len(paths) - 1 or not str(e).endswith(("404.", "405.")):
                    raise
        return None


def _server() -> dict[str, Any]:
    c = find_server()
    if c is None or str(c.get("State") or "") != "running":
        raise JellyfinError("Jellyfin is not running. Start it in App Center first.")
    return c


def signed_in() -> tuple[Client, dict[str, Any]]:
    """A client with Kiboto's key, and Jellyfin's container."""
    key = _key()
    if not key:
        raise Refused("Kiboto is not connected to Jellyfin yet.")
    c = _server()
    return Client(_base(c), key), c


def _when(value: Any) -> float:
    """Seconds since 1970 from Jellyfin's date ("2026-12-15T10:20:30.1234567Z"); 0 when unknown."""
    text = str(value or "").strip()
    if not text or text.startswith("0001"):
        return 0.0
    head, _, frac = text.rstrip("Z").partition(".")
    try:
        at = datetime.fromisoformat(head).replace(tzinfo=UTC)
    except ValueError:
        return 0.0
    digits = "".join(ch for ch in frac if ch.isdigit())[:6]
    return at.timestamp() + (int(digits) / 10 ** len(digits) if digits else 0.0)


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


# --- connecting ------------------------------------------------------------------------------------


def connect(name: str, password: str, actor: str = "") -> dict[str, Any]:
    """Makes Kiboto's own API key in Jellyfin with an administrator's one-time sign-in, keeps it
    sealed, and ends that sign-in's session. The password is not kept."""
    name = (name or "").strip()
    if not name or not password:
        raise ValueError("Type a Jellyfin administrator's name and password.")
    c = _server()
    base = _base(c)
    public = Client(base).call("GET", "/System/Info/Public") or {}
    if public.get("StartupWizardCompleted") is False:
        raise JellyfinError("Finish Jellyfin's first steps on its own page first, then connect.")
    try:
        auth = Client(base).call("POST", "/Users/AuthenticateByName", body={"Username": name, "Pw": password})
    except Refused as e:
        raise Refused("Jellyfin did not accept that name and password.") from e
    token = str((auth or {}).get("AccessToken") or "")
    policy = ((auth or {}).get("User") or {}).get("Policy") or {}
    if not token:
        raise Refused("Jellyfin did not accept that name and password.")
    admin = Client(base, token)
    try:
        if not policy.get("IsAdministrator"):
            raise Refused("This Jellyfin account is not an administrator.")
        old = {str(k.get("AccessToken")) for k in _keys(admin)}
        admin.call("POST", "/Auth/Keys", params={"app": APP_NAME})
        made = [k for k in _keys(admin) if str(k.get("AccessToken")) not in old]
        if not made:
            raise JellyfinError("Jellyfin did not make Kiboto's key.")
        key = str(made[-1]["AccessToken"])
    finally:
        try:
            admin.call("POST", "/Sessions/Logout")  # the administrator's sign-in is not kept either
        except JellyfinError:
            logger.debug("[TV] Jellyfin sign-in not ended", exc_info=True)
    _update(
        {
            "key": secret_box.seal(key),
            "server_id": str(public.get("Id") or ""),
            "connected_at": time.time(),
            "connected_by": actor,
        }
    )
    _audit("videos.tv.connect", actor, {"server": str(public.get("ServerName") or "")})
    logger.info("[TV] Kiboto is connected to Jellyfin")
    return status()


def _keys(client: Client) -> list[dict[str, Any]]:
    items = (client.call("GET", "/Auth/Keys") or {}).get("Items") or []
    return [k for k in items if isinstance(k, dict) and str(k.get("AppName") or "") == APP_NAME]


def disconnect(actor: str = "") -> dict[str, Any]:
    """Forgets Kiboto's key (taken back in Jellyfin when it answers). Jellyfin's accounts stay."""
    key = _key()
    if key:
        try:
            client, _c = signed_in()
            client.call("DELETE", f"/Auth/Keys/{quote(key, safe='')}")
        except JellyfinError:
            logger.info("[TV] Kiboto's key could not be taken back in Jellyfin; it is forgotten here")
    _update({"key": "", "signin": False})
    _audit("videos.tv.disconnect", actor, {})
    return status()


def _audit(event: str, actor: str, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the change itself
        logger.debug("[TV] could not write the security log", exc_info=True)


# --- people ----------------------------------------------------------------------------------------


def _users() -> dict[str, dict[str, Any]]:
    from backend.users_db import list_users

    return {str(u["username"]).lower(): u for u in list_users() if u.get("username")}


def may_use(user: dict[str, Any] | None) -> bool:
    """An active person who is not a guest (a kid too, once an adult turned it on)."""
    return bool(user) and user.get("status", "active") == "active" and user.get("role_id") not in NO_TV_ROLES


def wanted(username: str, user: dict[str, Any] | None) -> bool:
    """The person uses Jellyfin on the TV now: turned on, still active, and a kid only by an adult.
    An adult who never turned it on or off uses it while "Sign in on TVs with Kiboto" is on, or when
    Kiboto keeps an account for them from that switch (turning it off leaves those accounts)."""
    rec = person(username)
    if not may_use(user):
        return False
    if (user or {}).get("role_id") == KID:
        return bool(rec.get("on") and rec.get("by"))
    if rec.get("on") is None:
        return quick_on() or bool(rec.get("qc"))
    return bool(rec.get("on"))


def set_own(username: str, role_id: str, on: bool) -> dict[str, Any]:
    """An adult turns "Use on the TV" on or off for themselves."""
    from backend.services.video_lists import adult

    if not adult(role_id) or role_id in NO_TV_ROLES:
        raise PermissionError("An adult of the household turns this on for you.")
    _set_person(username.lower(), {"on": bool(on), "by": ""})
    return _apply_now(username.lower())


def set_kid(kid: str, on: bool, parent: str) -> dict[str, Any]:
    """An adult turns Jellyfin on the TV on or off for a kid of the household."""
    user = _users().get(kid.lower())
    if not user or user.get("role_id") != KID:
        raise KeyError(kid)
    _set_person(kid.lower(), {"on": bool(on), "by": parent if on else ""})
    _audit("videos.tv.kid", parent, {"kid": kid.lower(), "on": bool(on)})
    return _apply_now(kid.lower())


def _apply_now(username: str) -> dict[str, Any]:
    """Links or turns off the person's Jellyfin account at once when Kiboto is connected; the next
    round does it otherwise. Never raises for Jellyfin's sake."""
    if connected():
        try:
            client, c = signed_in()
            keep_person(client, username, _users().get(username), libraries(client, c))
        except JellyfinError as e:
            logger.info("[TV] %s's Jellyfin account waits for the next round: %s", username, e)
    return person(username)


def libraries(client: Client, c: dict[str, Any]) -> list[dict[str, Any]]:
    """Jellyfin's libraries: {id, name, folders (as on this NAS; "" for one outside the given folders)}."""
    table = mounts(c)
    out = []
    for vf in client.call("GET", "/Library/VirtualFolders") or []:
        if isinstance(vf, dict) and vf.get("ItemId"):
            folders = [to_nas(loc, table) for loc in vf.get("Locations") or []]
            out.append({"id": str(vf["ItemId"]), "name": str(vf.get("Name") or ""), "folders": folders})
    return out


def principal_of(user: dict[str, Any]) -> Any:
    """The person as Kiboto's rules see them (their role's rights), for what they may open."""
    import json

    from backend.auth import AuthenticatedPrincipal
    from backend.users_db import get_role

    role = get_role(str(user.get("role_id") or "")) or {}
    try:
        scopes = json.loads(role.get("scopes_json") or "[]")
    except ValueError:
        scopes = []
    return AuthenticatedPrincipal(
        user_id=str(user.get("id") or ""),
        username=str(user.get("username") or ""),
        role_id=str(user.get("role_id") or ""),
        scopes=[s for s in scopes if isinstance(s, str)] if isinstance(scopes, list) else [],
    )


def allowed_libraries(user: dict[str, Any], libs: list[dict[str, Any]]) -> list[str]:
    """The libraries the person may see: every folder a library reads is one they may open in Kiboto."""
    from backend.services.path_access import indexed_path_checker

    readable = indexed_path_checker(principal_of(user))
    return [lib["id"] for lib in libs if lib["folders"] and all(f and readable(f) for f in lib["folders"])]


def policy_for(user: dict[str, Any], libs: list[dict[str, Any]], current: dict[str, Any]) -> dict[str, Any]:
    """The account's Jellyfin rights: its libraries, its age limit, and on or off."""
    from backend.services import video_ratings

    out = dict(current)
    out.update(EnableAllFolders=False, EnabledFolders=allowed_libraries(user, libs), IsDisabled=False)
    limit = video_ratings.limit_for(str(user.get("username") or "").lower())
    if limit and limit.get("max_age") is not None:
        out["MaxParentalRating"] = int(limit["max_age"])
        out["BlockUnratedItems"] = [] if limit.get("unrated") else list(UNRATED_BLOCKED)
    else:
        out["MaxParentalRating"] = None
        out["BlockUnratedItems"] = []
    return out


def _jf_users(client: Client) -> list[dict[str, Any]]:
    return [u for u in client.call("GET", "/Users") or [] if isinstance(u, dict) and u.get("Id")]


def _link(client: Client, username: str) -> tuple[str, dict[str, Any]]:
    """The person's Jellyfin account (its id, and the account as Jellyfin gives it): the one of the
    same name, else a new one with a password nobody knows (the person picks theirs in My account)."""
    rec = person(username)
    accounts = _jf_users(client)
    found = next((u for u in accounts if str(u["Id"]) == rec.get("jf_id")), None)
    found = found or next((u for u in accounts if str(u.get("Name") or "").lower() == username), None)
    # with "Sign in on TVs with Kiboto" on, the account is one Kiboto keeps for TV codes (mkt-u)
    kept: dict[str, Any] = {"qc": True} if quick_on() else {}
    if found:
        made = bool(rec.get("made")) and str(found["Id"]) == rec.get("jf_id")
        _set_person(username, {"jf_id": str(found["Id"]), "made": made, **kept})
        return str(found["Id"]), found
    password = secrets.token_urlsafe(32)
    new = client.call("POST", "/Users/New", body={"Name": username, "Password": password}) or {}
    if not new.get("Id"):
        raise JellyfinError("Jellyfin did not make the account.")
    logger.info("[TV] Made %s's Jellyfin account", username)
    if kept:  # a new account's password is one only Kiboto knows: kept sealed, for TV codes
        kept["qc_pw"] = secret_box.seal(password)
    _set_person(username, {"jf_id": str(new["Id"]), "made": True, **kept})
    return str(new["Id"]), new


def _put_policy(client: Client, jf_id: str, policy: dict[str, Any]) -> None:
    client.call("POST", f"/Users/{quote(jf_id, safe='')}/Policy", body=policy)


def keep_person(client: Client, username: str, user: dict[str, Any] | None, libs: list[dict[str, Any]]) -> None:
    """Brings one person's Jellyfin account in line: linked with the right libraries and limit while
    they use it; an account Kiboto made is turned off when they don't. A Jellyfin administrator's
    account is never changed."""
    if wanted(username, user):
        jf_id, account = _link(client, username)
        current = account.get("Policy") or {}
        if current.get("IsAdministrator"):
            return
        new = policy_for(user or {}, libs, current)
        if new != current:
            _put_policy(client, jf_id, new)
        return
    rec = person(username)
    if user is None and rec.get("qc_pw"):
        _set_person(username, {"qc_pw": ""})  # a removed person's kept password goes with them
    if (rec.get("made") or rec.get("qc_pw")) and rec.get("jf_id"):
        try:
            account = client.call("GET", f"/Users/{quote(rec['jf_id'], safe='')}") or {}
        except JellyfinError:
            return  # removed in Jellyfin: nothing to turn off
        current = account.get("Policy") or {}
        if current and not current.get("IsDisabled") and not current.get("IsAdministrator"):
            _put_policy(client, rec["jf_id"], {**current, "IsDisabled": True})
            logger.info("[TV] Turned off %s's Jellyfin account", username)


def keep_everyone() -> list[str]:
    """Every person's account in line (each round of the watch-state sync); the people using it."""
    client, c = signed_in()
    libs = libraries(client, c)
    users = _users()
    names = set(settings()["people"]) | (set(users) if quick_on() else set())
    using = []
    for username in sorted(names):
        try:
            keep_person(client, username, users.get(username), libs)
        except Refused:
            raise
        except JellyfinError as e:
            logger.info("[TV] %s's Jellyfin account not brought up to date: %s", username, e)
            continue
        if wanted(username, users.get(username)) and person(username).get("jf_id"):
            using.append(username)
    return using


def set_password(username: str, password: str) -> None:
    """Sets the person's own Jellyfin password; Kiboto neither keeps nor shows it."""
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Choose a password of at least {MIN_PASSWORD} characters.")
    rec = person(username)
    if not rec.get("jf_id") or not wanted(username, _users().get(username.lower())):
        raise PermissionError("Turn on Use on the TV first.")
    client, _c = signed_in()
    jf = quote(rec["jf_id"], safe="")
    account = client.call("GET", f"/Users/{jf}") or {}
    if (account.get("Policy") or {}).get("IsAdministrator"):
        raise PermissionError("This is a Jellyfin administrator's account: change its password in Jellyfin.")
    body = {"NewPw": password, "ResetPassword": False}
    client.first("POST", ["/Users/Password", f"/Users/{jf}/Password"], params={"userId": rec["jf_id"]}, body=body)
    _set_person(username.lower(), {"qc_pw": ""})  # the person's own now: Kiboto's kept one no longer works
    _audit("videos.tv.password", username, {})


# --- Kiboto's sign-in in Jellyfin (its SSO plugin, from Jellyfin's official repository) ----------


def _sso_plugins(client: Client) -> list[dict[str, Any]]:
    plugins = client.call("GET", "/Plugins") or []
    return [p for p in plugins if isinstance(p, dict) and "sso" in str(p.get("Name") or "").lower()]


def _active(found: list[dict[str, Any]]) -> bool:
    """The plugin is there and running (one installed a moment ago waits for Jellyfin to restart)."""
    return any(str(p.get("Status") or "Active") == "Active" for p in found)


def _sso_plugin(client: Client) -> bool:
    return _active(_sso_plugins(client))


def official(url: Any) -> bool:
    """Whether a plugin repository's address is Jellyfin's official one (https, its own host)."""
    found = urlparse(str(url or ""))
    return found.scheme == "https" and (found.hostname or "").lower() == OFFICIAL_REPO_HOST


def official_sso(client: Client) -> dict[str, str] | None:
    """The SSO plugin as Jellyfin's official repository offers it ({name, guid, version, repo}), read
    through Jellyfin's own package list; None when that repository has none for this Jellyfin."""
    for pkg in client.call("GET", "/Packages") or []:
        if not isinstance(pkg, dict) or not _SSO_NAME.search(str(pkg.get("name") or "")) or not pkg.get("guid"):
            continue
        for v in pkg.get("versions") or []:
            if isinstance(v, dict) and v.get("version") and official(v.get("repositoryUrl")):
                return {
                    "name": str(pkg["name"]),
                    "guid": str(pkg["guid"]),
                    "version": str(v["version"]),
                    "repo": str(v["repositoryUrl"]),
                }
    return None


def _offers_sso(client: Client) -> bool:
    try:
        return official_sso(client) is not None
    except Refused:
        raise
    except JellyfinError as e:  # the package list is extra: the section still shows
        logger.info("[TV] Jellyfin's plugin list could not be read: %s", e)
        return False


def install_sso(actor: str = "") -> dict[str, Any]:
    """An administrator's click: Jellyfin installs its SSO plugin from its official repository (Jellyfin's
    own install; Kiboto downloads nothing). It starts when Jellyfin next restarts; then Kiboto's
    sign-in is set up as before (wire_signin)."""
    client, _c = signed_in()
    if _sso_plugins(client):
        raise JellyfinError("Jellyfin's SSO plugin is already installed.")
    pkg = official_sso(client)
    if pkg is None:
        raise JellyfinError("Jellyfin's official plugin repository has no SSO plugin for this Jellyfin.")
    params = {"assemblyGuid": pkg["guid"], "version": pkg["version"], "repositoryUrl": pkg["repo"]}
    client.call("POST", f"/Packages/Installed/{quote(pkg['name'], safe='')}", params=params)
    _audit("videos.tv.sso_install", actor, {"plugin": pkg["name"], "version": pkg["version"]})
    logger.info("[TV] Jellyfin installs its %s plugin %s from its official repository", pkg["name"], pkg["version"])
    return status()


def wire_signin(actor: str = "") -> dict[str, Any]:
    """Puts Kiboto's sign-in (Pocket ID) into Jellyfin's SSO plugin, as the other known apps get it.
    The plugin changes nobody's rights (Kiboto keeps the libraries)."""
    from backend.services import family_signin

    client, _c = signed_in()
    if not _sso_plugin(client):
        raise JellyfinError("Jellyfin's SSO plugin is not installed or waits for Jellyfin to restart.")
    if not family_signin.config().get("enabled"):
        raise JellyfinError("Turn on Kiboto's family sign-in first.")
    try:
        creds = family_signin.connect_app("jellyfin", actor)
    except family_signin.SignInError as e:
        raise JellyfinError(str(e)) from e
    body = {
        "OidEndpoint": creds["issuer"],
        "OidClientId": creds["client_id"],
        "OidSecret": creds["client_secret"],
        "Enabled": True,
        "EnableAuthorization": False,
        "EnableAllFolders": False,
        "EnabledFolders": [],
        "Roles": [],
        "AdminRoles": [],
        "OidScopes": ["openid", "profile"],
        "DefaultUsernameClaim": "preferred_username",
    }
    client.call("POST", "/sso/OID/Add/kiboto", body=body)
    _update({"signin": True})
    _audit("videos.tv.signin", actor, {})
    return status()


# --- what the pages show ---------------------------------------------------------------------------


def _nas_address() -> str:
    from backend.hardware.network import read_ip

    return str(read_ip() or "")


def people_rows(users: dict[str, dict[str, Any]], kids_only: bool) -> list[dict[str, Any]]:
    """Who may use Jellyfin on the TV and whether they do (kids only, for an adult who is not an administrator)."""
    rows = []
    for name, u in sorted(users.items()):
        if not may_use(u) or (kids_only and u.get("role_id") != KID):
            continue
        rec = person(name)
        rows.append(
            {
                "username": name,
                "display_name": str(u.get("display_name") or ""),
                "kid": u.get("role_id") == KID,
                "on": wanted(name, u),
                "linked": bool(rec.get("jf_id")) and wanted(name, u),
            }
        )
    return rows


def status(plugins: bool = True) -> dict[str, Any]:
    """The TV section's state. Never raises for Jellyfin's sake: `problem` says why. With plugins
    (an administrator's view), whether Jellyfin's official repository offers the SSO plugin when it
    is missing."""
    data = settings()
    out: dict[str, Any] = {
        "installed": False,
        "running": False,
        "connected": bool(data.get("key")),
        "version": "",
        "address": "",
        "web_port": None,
        "sso_plugin": False,
        "sso_restart": False,
        "sso_offered": False,
        "signin": bool(data.get("signin")),
        "problem": "",
    }
    try:
        c = find_server()
    except JellyfinError as e:
        out["problem"] = str(e)
        return out
    if c is None:
        return out
    port = published(c)
    out.update(installed=True, running=str(c.get("State") or "") == "running", web_port=port)
    ip = _nas_address()
    out["address"] = f"http://{ip}:{port}" if ip and port else ""
    if not out["running"] or not out["connected"]:
        return out
    try:
        client, _c = signed_in()
        out["version"] = str((client.call("GET", "/System/Info/Public") or {}).get("Version") or "")
        found = _sso_plugins(client)
        out["sso_plugin"] = _active(found)
        out["sso_restart"] = bool(found) and not out["sso_plugin"]
        if plugins and not found:
            out["sso_offered"] = _offers_sso(client)
    except Refused:
        out["problem"] = "Kiboto's key in Jellyfin no longer works. Connect again."
    except JellyfinError as e:
        out["problem"] = str(e)
    return out


def mine(username: str, role_id: str) -> dict[str, Any]:
    """My account › TV: whether the person uses Jellyfin on the TV, and where it is."""
    from backend.services.video_lists import adult

    user = _users().get(username.lower())
    rec = person(username)
    on = wanted(username.lower(), user)
    found: dict[str, Any] = {}
    try:
        c = find_server()
        port = published(c) if c else None
        ip = _nas_address() if port else ""
        found = {"installed": c is not None, "address": f"http://{ip}:{port}" if ip else ""}
    except JellyfinError:
        found = {"installed": False, "address": ""}
    return {
        **found,
        "connected": connected(),
        "on": on,
        "linked": on and bool(rec.get("jf_id")),
        "can_turn_on": adult(role_id) and role_id not in NO_TV_ROLES,
        "kid_waits": role_id == KID and not on,
        "name": username.lower(),
    }
