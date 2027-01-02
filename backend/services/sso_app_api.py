"""Sign in with Kiboto for apps Kiboto sets up through their own API (sso-4): Immich and Audiobookshelf.

Kiboto signs in to the app as the administrator it made (its password is in the app's secrets file),
keeps the app's sign-in settings as they were in that file, and writes Kiboto's issuer, client and
role claim. Turned off, the settings that were there go back. Kiboto reaches the app at the NAS's own
address and the app's port, as a browser at home would.

Only an app whose administrator Kiboto made can be set up this way: an Immich or Audiobookshelf with
an administrator of its own is refused (AppApiError "app_admin"), and the app is left as it was.
Secrets go only into the request body to the app, never into a log, an event or an error.
"""

from __future__ import annotations

import json
import secrets as secrets_lib
import time
from collections.abc import Callable, Iterator
from typing import Any

import httpx

from backend.config import logger

ADMIN_USER = "kiboto-admin"
# Immich's administrator needs an e-mail address: one nobody receives mail at, and that no person's
# address told to apps can be (those are confirmed, or <id>@users.<nas>.home.arpa)
ADMIN_EMAIL = "kiboto-admin@app.kiboto.home.arpa"
ADMIN_PW_NAME = "admin_password"  # the same name the install's own {{secret:admin_password}} uses
BEFORE = "sso_settings_before"  # the app's sign-in settings as they were, kept with its secrets
BUTTON = "Sign in with Kiboto"
WAIT_TRIES, WAIT_EVERY = 60, 5.0  # Immich runs its database migrations first: up to five minutes

_transport: httpx.BaseTransport | None = None  # tests put a stand-in app here


class AppApiError(Exception):
    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


def _pause(secs: float) -> None:
    time.sleep(secs)


def app_url(rec: dict[str, Any]) -> str:
    """Where Kiboto reaches the app: the NAS's own address and the app's port."""
    from backend.hardware.network import read_ip

    try:
        ip = read_ip() or "127.0.0.1"
    except OSError:
        ip = "127.0.0.1"
    return f"http://{ip}:{int(rec.get('port') or 0)}"


def _client(rec: dict[str, Any]) -> httpx.Client:
    return httpx.Client(base_url=app_url(rec), timeout=20, transport=_transport)


def _wait(c: httpx.Client, path: str, label: str) -> Iterator[dict[str, Any]]:
    """Asks `path` until the app answers 200; returns whether it did."""
    for i in range(WAIT_TRIES):
        if _answers(c, path):
            return True
        if i == 0:
            yield {"step": "sso", "percent": 97, "message": f"{label}...", "done": False}
        _pause(WAIT_EVERY)
    return False


def _password(secrets: dict[str, str], keep: Callable[[str, str], None]) -> str:
    if not secrets.get(ADMIN_PW_NAME):
        secrets[ADMIN_PW_NAME] = secrets_lib.token_urlsafe(24)
        keep(ADMIN_PW_NAME, secrets[ADMIN_PW_NAME])
    return secrets[ADMIN_PW_NAME]


# --- Immich --------------------------------------------------------------------------------------


def _immich_login(c: httpx.Client, rec: dict[str, Any], secrets: dict[str, str], keep: Callable[[str, str], None]) -> dict[str, str]:  # fmt: skip
    email, password = ADMIN_EMAIL, _password(secrets, keep)
    info = c.get("/api/server/config").json()
    if not info.get("isInitialized", True):
        r = c.post("/api/auth/admin-sign-up", json={"email": email, "password": password, "name": "Kiboto"})
        if r.status_code not in (200, 201):
            raise AppApiError("app_refused", f"Immich did not make its administrator ({r.status_code}).")
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    if r.status_code not in (200, 201):
        raise AppApiError(
            "app_admin",
            "Immich already has an administrator Kiboto did not make. Turn on OAuth in Immich by hand "
            "(Administration, Settings, Authentication), as docs/SSO.md says.",
        )
    return {"Authorization": f"Bearer {r.json()['accessToken']}"}


def _immich_on(c, rec, ctx, secrets, keep, block) -> None:
    auth = _immich_login(c, rec, secrets, keep)
    cfg = c.get("/api/system-config", headers=auth).json()
    oauth = dict(cfg.get("oauth") or {})
    if BEFORE not in secrets:
        keep(BEFORE, json.dumps(oauth))
    oauth.update(
        {
            "enabled": True,
            "issuerUrl": ctx["issuer"],
            "clientId": ctx["client_id"],
            "clientSecret": ctx["client_secret"],
            "scope": "openid email profile",
            "buttonText": BUTTON,
            "autoRegister": True,
            "autoLaunch": False,
            "roleClaim": str(block.get("role_claim") or "immich_role"),
            "tokenEndpointAuthMethod": "client_secret_post",
            "mobileOverrideEnabled": False,
            "allowInsecureRequests": False,
        }
    )
    cfg["oauth"] = oauth
    r = c.put("/api/system-config", json=cfg, headers=auth)
    if r.status_code not in (200, 201):
        raise AppApiError("app_refused", f"Immich refused the sign-in settings ({r.status_code}).")


def _immich_off(c, rec, secrets, keep) -> None:
    auth = _immich_login(c, rec, secrets, keep)
    cfg = c.get("/api/system-config", headers=auth).json()
    before = _before(secrets)
    cfg["oauth"] = before if before is not None else {**(cfg.get("oauth") or {}), "enabled": False, "clientSecret": ""}
    c.put("/api/system-config", json=cfg, headers=auth)


# --- Audiobookshelf ------------------------------------------------------------------------------

_OPENID = (
    "IssuerURL", "AuthorizationURL", "TokenURL", "UserInfoURL", "JwksURL", "LogoutURL", "ClientID", "ClientSecret",
    "TokenSigningAlgorithm", "ButtonText", "AutoLaunch", "AutoRegister", "MatchExistingBy", "MobileRedirectURIs",
    "GroupClaim", "AdvancedPermsClaim",
)  # fmt: skip
ABS_FIELDS = ("authActiveAuthMethods", *("authOpenID" + n for n in _OPENID))  # the settings kept to put back


def _abs_login(c: httpx.Client, secrets: dict[str, str], keep: Callable[[str, str], None]) -> dict[str, str]:
    password = _password(secrets, keep)
    if not c.get("/status").json().get("isInit", True):
        r = c.post("/init", json={"newRoot": {"username": ADMIN_USER, "password": password}})
        if r.status_code not in (200, 201):
            raise AppApiError("app_refused", f"Audiobookshelf did not make its administrator ({r.status_code}).")
    r = c.post("/login", json={"username": ADMIN_USER, "password": password})
    if r.status_code != 200:
        raise AppApiError(
            "app_admin",
            "Audiobookshelf already has an administrator Kiboto did not make. Set up OpenID Connect in "
            "Audiobookshelf by hand (Settings, Authentication), as docs/SSO.md says.",
        )
    user = r.json().get("user") or {}
    return {"Authorization": f"Bearer {user.get('accessToken') or user.get('token') or ''}"}


def _abs_on(c, rec, ctx, secrets, keep, block) -> None:
    auth = _abs_login(c, secrets, keep)
    now = c.get("/api/auth-settings", headers=auth).json()
    if BEFORE not in secrets:
        keep(BEFORE, json.dumps({k: now.get(k) for k in ABS_FIELDS if k in now}))
    methods = [m for m in now.get("authActiveAuthMethods") or ["local"] if m != "openid"] + ["openid"]
    body = {
        "authActiveAuthMethods": methods,
        "authOpenIDIssuerURL": ctx["issuer"],
        "authOpenIDAuthorizationURL": ctx["authorize"],
        "authOpenIDTokenURL": ctx["token"],
        "authOpenIDUserInfoURL": ctx["userinfo"],
        "authOpenIDJwksURL": ctx["jwks"],
        "authOpenIDLogoutURL": ctx["logout"],
        "authOpenIDClientID": ctx["client_id"],
        "authOpenIDClientSecret": ctx["client_secret"],
        "authOpenIDTokenSigningAlgorithm": "RS256",
        "authOpenIDButtonText": BUTTON,
        "authOpenIDAutoLaunch": False,
        "authOpenIDAutoRegister": True,
        "authOpenIDMatchExistingBy": None,  # never take over an account by its e-mail or name
        "authOpenIDMobileRedirectURIs": ["audiobookshelf://oauth"],
        "authOpenIDGroupClaim": str(block.get("role_claim") or "abs_role"),
        "authOpenIDAdvancedPermsClaim": "",
    }
    r = c.patch("/api/auth-settings", json=body, headers=auth)
    if r.status_code != 200:
        raise AppApiError("app_refused", f"Audiobookshelf refused the sign-in settings ({r.status_code}).")


def _abs_off(c, rec, secrets, keep) -> None:
    auth = _abs_login(c, secrets, keep)
    before = _before(secrets)
    if before is None:
        before = {"authActiveAuthMethods": ["local"], "authOpenIDClientSecret": "", "authOpenIDClientID": ""}
    before.setdefault("authActiveAuthMethods", ["local"])
    c.patch("/api/auth-settings", json=before, headers=auth)


# --- the two ways in -----------------------------------------------------------------------------

APPS: dict[str, dict[str, Any]] = {
    "immich": {"wait": "/api/server/ping", "label": "Waiting for Immich", "on": _immich_on, "off": _immich_off},
    "audiobookshelf": {"wait": "/healthcheck", "label": "Waiting for Audiobookshelf", "on": _abs_on, "off": _abs_off},
}


def _before(secrets: dict[str, str]) -> Any:
    try:
        return json.loads(secrets[BEFORE]) if secrets.get(BEFORE) else None
    except ValueError:
        return None


def connect(
    api: str,
    name: str,
    rec: dict[str, Any],
    ctx: dict[str, str],
    secrets: dict[str, str],
    block: dict[str, Any],
    keep: Callable[[str, str], None],
    *,
    check_owner: Callable[[], None] | None = None,
) -> Iterator[dict[str, Any]]:
    """Waits for the app, then writes Kiboto's sign-in into it; returns what did not finish (the
    app never answered). AppApiError when the app refuses."""
    app = APPS[api]
    with _client(rec) as c:
        # Readiness, login and configuration can all happen between progress events.
        # App removal can revoke the client during any of those waits.
        if check_owner is not None:
            c.event_hooks["request"].append(lambda request: check_owner())
        if not (yield from _wait(c, app["wait"], app["label"])):
            return [app["label"]]
        try:
            app["on"](c, rec, ctx, secrets, keep, block)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            logger.warning("[SSO apps] %s could not be set up through its API: %s", name, type(e).__name__)
            return [app["label"]]
    logger.info("[SSO apps] %s signs people in with Kiboto (set through its API)", name)
    return []


def _answers(c: httpx.Client, path: str) -> bool:
    try:
        return c.get(path).status_code == 200
    except httpx.HTTPError:
        return False


def disconnect(api: str, name: str, rec: dict[str, Any], secrets: dict[str, str], keep: Callable[[str, str], None]) -> None:  # fmt: skip
    """Puts the app's sign-in settings back as they were. Never raises: the client goes anyway, so
    an app that does not answer can no longer sign anyone in with Kiboto."""
    try:
        with _client(rec) as c:
            APPS[api]["off"](c, rec, secrets, keep)
        keep(BEFORE, "")
    except (AppApiError, httpx.HTTPError, ValueError, KeyError) as e:
        logger.warning("[SSO apps] %s: its sign-in settings could not be put back: %s", name, type(e).__name__)
