"""Kiboto's own sign-in for apps: an OpenID Connect provider inside the web process (sso-1).

Apps from the App Center that speak OpenID Connect sign people in with their Kiboto account. The
profile is narrow on purpose: the authorization code flow with PKCE, nothing else (no implicit or
hybrid flow, no dynamic registration, no request objects).

Off by default: until an administrator turns it on every /sso address answers 404, and nothing an
app or Pocket ID (family sign-in) does changes.

Who may sign in to an app is decided here, at each sign-in, never left to the app: the account is
active, it is inside its sign-in hours, no password change or two-step setup waits, it is not a
helper (never), and the app is shared with the person (ADR 0010, "who can open it"). Only Kiboto's
administrators are told they are an app's administrators (the "groups" claim: kiboto-admins,
kiboto-adults, kiboto-kids, kiboto-guests).

A code is only ever made by the POST of the "Continue as" page, which carries the page key (ADR 0025)
and a CSRF token bound to the sign-in: a program at another port of the same address receives
Kiboto's cookie (browsers send it to every port) but can't mint a code with it. With the household
switch "Skip it for adults" the page sends itself at once for adults, through the same POST.

Apps are told an e-mail address only when an administrator entered it or the person confirmed it
with a code; otherwise none, or a placeholder for an app that needs one (an adult who sets their own
address to an app administrator's must not become that administrator).

Each client is bound to the one issuer recorded for it; `iss` never comes from the Host header, and
/sso on a host that is no recorded issuer answers 404. The issuer is picked by `pick_issuer`, in the
order tailnet HTTPS, then HTTPS at home (the DDNS name), then <nas>.local with Kiboto's own CA, unless
an administrator chose another of them.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from collections import OrderedDict
from typing import Any

from backend import config, helper_access
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import sso_clients, sso_keys, sso_store
from backend.services.sso_words import LANGS, say

PATH = "/sso"
ID_TOKEN_SECS = 300
KINDS = ("tailnet", "home", "local")
SCOPES = ("openid", "profile", "email", "groups", "offline_access")
MAX_PARAM = 2048
MAX_SMALL = 512
CHALLENGE_RE = re.compile(r"^[A-Za-z0-9._~-]{43,128}$")
VERIFIER_RE = CHALLENGE_RE
ROLE_CLASS = {"superadmin": "admin", "kid": "kid", "guest": "guest", helper_access.ROLE: ""}
GROUPS = {"admin": "kiboto-admins", "adult": "kiboto-adults", "kid": "kiboto-kids", "guest": "kiboto-guests"}
ADULTS = ("admin", "adult")
PROMPTS = ("none", "login", "consent", "select_account")


class Refused(Exception):
    """A sign-in that stops. `to_app` False: an error page, never a redirect (a bad client or
    redirect address); True: the app gets `error` at its redirect address."""

    def __init__(
        self,
        error: str,
        to_app: bool = False,
        status: int = 400,
        reason: str = "",
        back: tuple[dict[str, Any], dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(error)
        self.error, self.to_app, self.status, self.reason = error, to_app, status, reason or error
        # check_request's: (the client, its checked redirect address and state) the error goes back to
        self.back = back


# --- settings -----------------------------------------------------------------------------------


def _settings_path() -> str:
    return os.path.join(config.DATA_DIR, "sso", "provider.json")


def settings() -> dict[str, Any]:
    data = read_json(_settings_path(), {})
    data = data if isinstance(data, dict) else {}
    return {
        "enabled": data.get("enabled") is True,
        "skip_adults": data.get("skip_adults") is True,
        "issuer": str(data.get("issuer") or ""),
    }


def enabled() -> bool:
    return settings()["enabled"]


def save(enabled: bool | None = None, skip_adults: bool | None = None, issuer: str | None = None) -> dict[str, Any]:
    with locked_json(_settings_path()):
        data = settings()
        if enabled is not None:
            data["enabled"] = bool(enabled)
        if skip_adults is not None:
            data["skip_adults"] = bool(skip_adults)
        if issuer is not None:
            data["issuer"] = str(issuer)
        atomic_write_json(_settings_path(), data)
    if data["enabled"]:
        sso_keys.tick()  # the first key, so the JWKS has one before any app asks
    return data


# --- the issuer ---------------------------------------------------------------------------------


def _with_port(host: str, port: int) -> str:
    return host if port == 443 else f"{host}:{port}"


def available() -> dict[str, str]:
    """The issuers this box can offer now, by kind (tailnet, home, local); each is https."""
    out: dict[str, str] = {}
    try:
        from backend.services import remote_access

        st = remote_access.status()
        kiboto = str((st.get("addresses") or {}).get("kiboto") or "")
        if st.get("https") and kiboto.startswith("https://"):
            out["tailnet"] = kiboto.rstrip("/") + PATH
    except (OSError, RuntimeError, ValueError):
        logger.debug("[SSO] no tailnet address", exc_info=True)
    try:
        from backend.services import acme_dns

        st = acme_dns.public_state()
        host = str(st.get("ddns_hostname") or "").strip().lower()
        if st.get("enabled") and st.get("has_cert") and host:
            port = int(getattr(config.SETTINGS, "https_port", 8443) or 8443)
            out["home"] = f"https://{_with_port(host, port)}{PATH}"
    except (OSError, RuntimeError, ValueError):
        logger.debug("[SSO] no home HTTPS address", exc_info=True)
    try:
        from backend.services import nas_name

        name = nas_name.answering_names(nas_name.config())[0]
        out["local"] = f"https://{_with_port(name + '.local', int(config.PORT))}{PATH}"
    except (OSError, RuntimeError, ValueError, IndexError, KeyError):
        logger.debug("[SSO] no local name", exc_info=True)
    return out


def pick_issuer(avail: dict[str, str], override: str = "") -> str:
    """The issuer for a new client: the administrator's choice when it is one of those offered, else
    tailnet HTTPS, then HTTPS at home, then <nas>.local with Kiboto's CA. "" when there is none."""
    if override and override in avail.values():
        return override
    for kind in KINDS:
        if avail.get(kind):
            return avail[kind]
    return ""


def issuer_now() -> str:
    """The issuer a new app gets now (the household's choice, else the order above)."""
    return pick_issuer(available(), settings()["issuer"])


def _netloc(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    return host if port == 443 else f"{host}:{port}"


def host_of(host_header: str) -> str:
    """The Host header as host[:port], https's port left out, lower case."""
    text = str(host_header or "").strip().lower()
    if text.endswith(":443"):
        text = text[:-4]
    return text


def issuers() -> list[str]:
    """Every issuer an app is bound to, and the one a new app would get."""
    found = {str(c.get("issuer") or "") for c in sso_clients.all_clients()}
    found.add(settings()["issuer"])
    return sorted(i for i in found if i.startswith("https://"))


def issuer_for_host(host_header: str) -> str:
    """The recorded issuer served at this host ("" when none: the caller answers 404)."""
    host = host_of(host_header)
    for iss in issuers():
        if _netloc(iss) == host:
            return iss
    return ""


def discovery(issuer: str) -> dict[str, Any]:
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/authorize",
        "token_endpoint": f"{issuer}/token",
        "userinfo_endpoint": f"{issuer}/userinfo",
        "jwks_uri": f"{issuer}/jwks",
        "end_session_endpoint": f"{issuer}/logout",
        "revocation_endpoint": f"{issuer}/revoke",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["RS256"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post", "none"],
        "revocation_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post", "none"],
        "scopes_supported": list(SCOPES),
        "claims_supported": [
            "sub", "iss", "aud", "exp", "iat", "auth_time", "nonce", "acr", "amr", "azp",
            "name", "preferred_username", "email", "email_verified", "groups", "kiboto_role",
        ],
        "prompt_values_supported": list(PROMPTS),
        "authorization_response_iss_parameter_supported": True,
        "request_parameter_supported": False,
        "request_uri_parameter_supported": False,
        "claims_parameter_supported": False,
    }  # fmt: skip


# --- people -------------------------------------------------------------------------------------


def role_class(role_id: str) -> str:
    """admin, adult, kid or guest; "" for a helper (never let in)."""
    return ROLE_CLASS.get(str(role_id or ""), "adult")


def _person(user: dict[str, Any]) -> dict[str, Any]:
    from backend.services import app_use

    return app_use.person(str(user["id"]), str(user["username"]), list(user.get("scopes") or []))


def refusal(user: dict[str, Any] | None, client: dict[str, Any]) -> str:
    """Why this person may not sign in to this app now ("" when they may)."""
    from backend import mfa_policy, signin_hours

    if not user or user.get("status") != "active":
        return "disabled"
    if not role_class(user.get("role_id", "")):
        return "helper"
    if not signin_hours.account_allowed(user):
        return "hours"
    if getattr(config, "ENFORCE_PASSWORD_CHANGE", True) and (
        user.get("must_change_password") or (user.get("role_id") == "superadmin" and config.is_using_default_password())
    ):
        return "password"
    if mfa_policy.account_needs_setup(user):
        return "two_step"
    from backend.services import app_use

    if not app_use.may(_person(user), str(client.get("app") or ""), "open"):
        return "not_shared"
    roles = client.get("roles")
    if isinstance(roles, dict) and not roles.get(role_class(user.get("role_id", ""))):
        return "role"  # the app has no place for this kind of account (sso-4: guests in Immich)
    return ""


def _nas() -> str:
    try:
        from backend.services import nas_name

        return nas_name.answering_names(nas_name.config())[0]
    except (OSError, ValueError, IndexError, KeyError):
        return "kiboto"


def email_claims(user: dict[str, Any], client: dict[str, Any]) -> dict[str, Any]:
    """The e-mail an app is told: only an address an administrator entered or the person confirmed
    with a code; otherwise none, or a placeholder when the app needs one (never marked verified)."""
    email = str(user.get("email") or "").strip().lower()
    rec = sso_store.email_record(str(user["id"]))
    if email and rec.get("email") == email and rec.get("how") in ("admin", "confirmed"):
        return {"email": email, "email_verified": True}
    if client.get("placeholder_email") or _catalog_needs_email(client):
        return {"email": f"{user['id']}@users.{_nas()}.home.arpa", "email_verified": False}
    return {}


def _catalog_needs_email(client: dict[str, Any]) -> bool:
    """An App Center app whose catalog block asks for a placeholder: a client made before the block did
    gets one too, without being made again."""
    if client.get("source") != "catalog":
        return False
    from backend.services.catalog_sso import SSO_BLOCKS

    return bool((SSO_BLOCKS.get(str(client.get("catalog_id") or "")) or {}).get("placeholder_email"))


def email_state(user: dict[str, Any], now: float | None = None) -> dict[str, Any]:
    """My account (sso-2): the account's address and whether apps are told it, a code on its way, and
    whether this Kiboto can send mail at all."""
    now = time.time() if now is None else now
    address = str(user.get("email") or "").strip().lower()
    if not user.get("id") or not address:
        return {"address": "", "told": False, "how": "", "pending": False, "can_send": False}
    rec = sso_store.email_record(str(user["id"]))
    told = rec.get("email") == address and rec.get("how") in ("admin", "confirmed")
    pending = rec.get("pending_email") == address and float(rec.get("code_expires") or 0) > now
    return {
        "address": address,
        "told": told,
        "how": str(rec.get("how") or "") if told else "",
        "pending": bool(pending and not told),
        "can_send": _mail_ready(),
    }


def _mail_ready() -> bool:
    from backend.services import calendar_imip, notifications

    try:
        cfg = notifications.load_notification_config()
    except (OSError, ValueError):
        return False
    return bool(cfg.get("smtp_host")) and bool(calendar_imip.sender(cfg))


def send_email_code(user: dict[str, Any], secs: float) -> bool:
    """Sends a six-digit code to the account's address with Kiboto's mail settings, in the person's
    language. The code is kept only as a hash; it is never logged."""
    from backend.services import notifications

    address = str(user.get("email") or "").strip().lower()
    if not address or not user.get("id"):
        return False
    code = f"{secrets.randbelow(10**6):06d}"
    sso_store.put_email_code(str(user["id"]), address, code, secs)
    try:
        lang = notifications.person_language(str(user.get("username") or ""))
    except (OSError, ValueError, sqlite3.Error):
        lang = "en"
    lang = lang if lang in LANGS else "en"
    try:
        cfg = notifications.mail_only(notifications.load_notification_config(), address)
        return bool(notifications.send_mail(cfg, say("mail_title", lang), say("mail_body", lang, code=code)))
    except (OSError, ValueError) as e:
        logger.warning("[SSO] the confirmation e-mail was not sent: %s", type(e).__name__)
        return False


def claims_for(user: dict[str, Any], client: dict[str, Any], scope: str) -> dict[str, Any]:
    """What the ID token and userinfo say about the person, by scope (sub always)."""
    asked = set(scope.split())
    out: dict[str, Any] = {"sub": str(user["id"])}
    if "profile" in asked:
        out["preferred_username"] = str(user.get("username") or "")
        out["name"] = str(user.get("display_name") or user.get("username") or "")
    if "email" in asked:
        out.update(email_claims(user, client))
    if "groups" in asked:
        cls = role_class(user.get("role_id", ""))
        out["groups"] = [GROUPS[cls]] if cls else []
        out["kiboto_role"] = cls
    out.update(role_claim(user, client))
    return out


def role_claim(user: dict[str, Any], client: dict[str, Any]) -> dict[str, Any]:
    """An App Center app's own role claim (sso-4), whatever the scope: Immich reads immich_role,
    Audiobookshelf a list in abs_role. {} for other apps and for a role the app has no place for."""
    name, roles = str(client.get("role_claim") or ""), client.get("roles")
    value = roles.get(role_class(user.get("role_id", ""))) if name and isinstance(roles, dict) else None
    if not value:
        return {}
    return {name: [value] if client.get("role_claim_list") else value}


def _amr(user: dict[str, Any]) -> tuple[str, list[str]]:
    if user.get("mfa_enabled"):
        return "kiboto:2fa", ["pwd", "otp"]
    return "kiboto:1fa", ["pwd"]


def _user(user_id: str) -> dict[str, Any] | None:
    from backend.users_db import get_user_by_id

    try:
        return get_user_by_id(user_id)
    except sqlite3.Error:
        return None


def log(event: str, status: str, user: dict[str, Any] | None = None, **details: Any) -> None:
    """One line in the security log: never a code, token or secret."""
    from backend.users_db import log_security_event

    try:
        log_security_event(
            event,
            status,
            actor_id=(user or {}).get("id"),
            actor_username=(user or {}).get("username"),
            details=details,
        )
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[SSO] could not write the security log", exc_info=True)


# --- authorize ----------------------------------------------------------------------------------


def _one(q: dict[str, Any], name: str, cap: int = MAX_PARAM) -> str:
    value = q.get(name)
    value = "" if value is None else str(value)
    if len(value) > cap:
        raise Refused("invalid_request", to_app=False, reason="too_long")
    return value


def check_request(q: dict[str, Any], host_header: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The client and the cleaned parameters of an authorize request. Refused(to_app=False) for an
    unknown client or a redirect address that is not one of its own (no redirect then); otherwise
    Refused(to_app=True) with the OAuth error the app gets, and in `back` the client and the redirect
    address and state checked here: the only ones an error is ever sent to."""
    client = sso_clients.get(_one(q, "client_id", MAX_SMALL))
    if client is None:
        raise Refused("unknown_client", reason="unknown_client")
    redirect = _one(q, "redirect_uri")
    if not sso_clients.redirect_ok(client, redirect):
        raise Refused("bad_redirect", reason="bad_redirect")
    if _netloc(str(client.get("issuer") or "")) != host_of(host_header):
        raise Refused("wrong_issuer", reason="wrong_issuer", status=404)
    params = {"client_id": client["client_id"], "redirect_uri": redirect, "state": _one(q, "state", 1024)}
    back = (client, {"redirect_uri": redirect, "state": params["state"]})

    def to_app(error: str, reason: str = "") -> Refused:
        return Refused(error, to_app=True, reason=reason, back=back)

    for name in ("request", "request_uri"):
        if q.get(name):
            raise to_app(f"{name}_not_supported")
    response_type = _one(q, "response_type", 64)
    if not response_type:
        raise to_app("invalid_request", reason="response_type")  # RFC 6749 4.1.2.1: a missing parameter
    if response_type != "code":
        raise to_app("unsupported_response_type")
    if _one(q, "response_mode", 64) not in ("", "query"):
        raise to_app("invalid_request", reason="response_mode")
    scope = [s for s in _one(q, "scope", MAX_SMALL).split() if s]
    if "openid" not in scope:
        raise to_app("invalid_scope")
    params["scope"] = " ".join(s for s in SCOPES if s in scope)
    if not params["state"]:
        raise to_app("invalid_request", reason="state")
    params["nonce"] = _one(q, "nonce", MAX_SMALL)  # optional for the code flow (OIDC Core 3.1.2.1)
    challenge, method = _one(q, "code_challenge", 256), _one(q, "code_challenge_method", 16)
    if challenge or method:
        if method != "S256" or not CHALLENGE_RE.match(challenge):
            raise to_app("invalid_request", reason="pkce")
    elif client.get("public") or client.get("pkce"):  # an App Center app the catalog says sends it (sso-3)
        raise to_app("invalid_request", reason="pkce_required")
    params["challenge"] = challenge
    prompts = set(_one(q, "prompt", 64).split())
    if not prompts <= set(PROMPTS) or ("none" in prompts and len(prompts) > 1):
        raise to_app("invalid_request", reason="prompt")
    params["prompt"] = " ".join(sorted(prompts))
    max_age = _one(q, "max_age", 12)
    if max_age and not max_age.isdigit():
        raise to_app("invalid_request", reason="max_age")
    params["max_age"] = int(max_age) if max_age else None
    return client, params


def error_redirect(params: dict[str, Any], client: dict[str, Any], error: str) -> str:
    query = {"error": error, "iss": client["issuer"]}
    if params.get("state"):
        query["state"] = params["state"]
    return _add_query(params["redirect_uri"], query)


def _add_query(uri: str, query: dict[str, str]) -> str:
    sep = "&" if "?" in uri else "?"
    return uri + sep + urllib.parse.urlencode(query)


def needs_fresh_signin(params: dict[str, Any], sess: dict[str, Any], now: float, asked_at: float | None = None) -> bool:
    """prompt=login or max_age ask for a sign-in made for this request. One made after the app asked
    (`asked_at`: when the request was kept, on the way back through Kiboto's sign-in screen) is that
    sign-in; without it prompt=login asked again after every sign-in (the conformance suite's
    oidcc-prompt-login), and max_age=1 only held when the browser came back within a second."""
    signed = float(sess.get("created_at") or 0)
    if asked_at is not None and signed >= float(asked_at):
        return False
    if "login" in str(params.get("prompt") or "").split():
        return True
    age = params.get("max_age")
    return age is not None and now - signed > int(age)


def asks_person(params: dict[str, Any]) -> bool:
    """prompt=consent or select_account: the page is shown even with the household switch on."""
    return bool({"consent", "select_account"} & set(str(params.get("prompt") or "").split()))


def skips_page(user: dict[str, Any]) -> bool:
    """With the household switch on, adults' page sends itself (it still checks the page key)."""
    return settings()["skip_adults"] and role_class(user.get("role_id", "")) in ADULTS


def issue_code(params: dict[str, Any], client: dict[str, Any], user: dict[str, Any], sess: dict[str, Any], session_token: str = "") -> str:  # fmt: skip
    """The redirect address with a new code (only ever called from the Continue page's POST).
    `session_token`: the Kiboto session that continued (a header sign-in ends with its Sign out)."""
    why = refusal(user, client)
    if why:
        log("sso.signin.refused", "blocked", user, app=client["name"], client_id=client["client_id"], why=why)
        raise Refused("access_denied", to_app=True, status=403, reason=why)
    _acr, amr = _amr(user)
    code = sso_store.put_code(
        {
            "client_id": client["client_id"],
            "user_id": str(user["id"]),
            "redirect_uri": params["redirect_uri"],
            "scope": params["scope"],
            "nonce": params.get("nonce", ""),
            "challenge": params.get("challenge", ""),
            "auth_time": float(sess.get("created_at") or time.time()),
            "amr": " ".join(amr),
        }
    )
    if client.get("source") == "gate" and session_token:
        _note_code(sso_store.digest(code), sso_store.digest(session_token))
    query = {"code": code, "iss": client["issuer"]}
    if params.get("state"):
        query["state"] = params["state"]
    return _add_query(params["redirect_uri"], query)


# --- token --------------------------------------------------------------------------------------


class TokenError(Exception):
    """An OAuth error at the token, userinfo or revoke address."""

    def __init__(self, error: str, status: int = 400, description: str = "") -> None:
        super().__init__(error)
        self.error, self.status, self.description = error, status, description


def authenticate(form: dict[str, str], basic: tuple[str, str] | None) -> dict[str, Any]:
    """The calling client: its secret (Basic or in the form), or a public client by its id alone."""
    if basic is not None and (form.get("client_secret") or ""):
        raise TokenError("invalid_request", description="one way of client authentication")
    client_id, secret = basic if basic is not None else (form.get("client_id", ""), form.get("client_secret", ""))
    if basic is not None and form.get("client_id") and form.get("client_id") != client_id:
        raise TokenError("invalid_request", description="client_id differs")
    client = sso_clients.get(str(client_id)[:MAX_SMALL])
    if client is None:
        raise TokenError("invalid_client", 401)
    if client.get("public"):
        if secret:
            raise TokenError("invalid_client", 401)
        return client
    if not sso_clients.secret_ok(client, str(secret)[:MAX_SMALL]):
        raise TokenError("invalid_client", 401)
    return client


def pkce_ok(challenge: str, verifier: str) -> bool:
    if not challenge:
        return not verifier
    if not VERIFIER_RE.match(verifier or ""):
        return False
    made = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()
    return made == challenge


def id_token(client: dict[str, Any], user: dict[str, Any], scope: str, auth_time: float, nonce: str, now: float) -> str:
    acr, amr = _amr(user)
    body = {
        "iss": client["issuer"],
        "aud": client["client_id"],
        "azp": client["client_id"],
        "iat": int(now),
        "exp": int(now) + ID_TOKEN_SECS,
        "auth_time": int(auth_time),
        "acr": acr,
        "amr": amr,
        **claims_for(user, client, scope),
    }
    if nonce:
        body["nonce"] = nonce
    return sso_keys.sign(body, now)


def _answer(client: dict[str, Any], user: dict[str, Any], scope: str, auth_time: float, nonce: str, access: str, refresh: str, now: float) -> dict[str, Any]:  # fmt: skip
    out = {
        "access_token": access,
        "token_type": "Bearer",
        "expires_in": sso_store.ACCESS_SECS,
        "scope": scope,
        "id_token": id_token(client, user, scope, auth_time, nonce, now),
    }
    if refresh:
        out["refresh_token"] = refresh
    return out


def _wants_refresh(client: dict[str, Any], scope: str) -> bool:
    return "offline_access" in scope.split() or bool(client.get("refresh"))


def _let_in(user_id: str, client: dict[str, Any]) -> dict[str, Any]:
    user = _user(user_id)
    why = refusal(user, client)
    if why:
        log("sso.signin.refused", "blocked", user, app=client["name"], client_id=client["client_id"], why=why)
        raise TokenError("invalid_grant", description="the person may not sign in to this app now")
    assert user is not None
    return user


def exchange_code(client: dict[str, Any], form: dict[str, str], now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    code = str(form.get("code") or "")[:MAX_SMALL]
    state, row = sso_store.take_code(code, now) if code else ("unknown", None)
    if state == "replay" and row is not None:
        sso_store.revoke_code_results(row)  # whoever holds what the first use gave loses it
        log("sso.code.replayed", "blocked", app=client["name"], client_id=client["client_id"])
        raise TokenError("invalid_grant", description="code already used")
    if state != "ok" or row is None:
        raise TokenError("invalid_grant", description="unknown or expired code")
    if row["client_id"] != client["client_id"]:
        log("sso.code.other_client", "blocked", app=client["name"], client_id=client["client_id"])
        raise TokenError("invalid_grant", description="code of another app")
    if row["redirect_uri"] != str(form.get("redirect_uri") or ""):
        raise TokenError("invalid_grant", description="redirect_uri differs")
    if not pkce_ok(row["challenge"] or "", str(form.get("code_verifier") or "")[:256]):
        raise TokenError("invalid_grant", description="code_verifier")
    user = _let_in(row["user_id"], client)
    refresh, chain = "", ""
    if _wants_refresh(client, row["scope"]):
        refresh, chain = sso_store.put_refresh(client["client_id"], row["user_id"], row["scope"], row["auth_time"], row["amr"], now=now)  # fmt: skip
        sso_store.code_gave(row["code_hash"], chain)
        _note_chain(row["code_hash"], chain)
    access = sso_store.put_access(client["client_id"], row["user_id"], row["scope"], chain, row["code_hash"], now)
    if sso_store.seen(row["user_id"], client["client_id"], now):
        log("sso.signin.first", "success", user, app=client["name"], client_id=client["client_id"])
    return _answer(client, user, row["scope"], row["auth_time"], row["nonce"] or "", access, refresh, now)


def refresh_grant(client: dict[str, Any], form: dict[str, str], now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    token = str(form.get("refresh_token") or "")[:MAX_SMALL]
    state, row = sso_store.take_refresh(token, now) if token else ("unknown", None)
    if state == "reuse":
        log("sso.refresh.reused", "blocked", app=client["name"], client_id=client["client_id"])
    if state != "ok" or row is None:
        raise TokenError("invalid_grant", description="unknown, used or expired refresh token")
    if row["client_id"] != client["client_id"]:
        sso_store.end_chain(row["chain_id"])
        raise TokenError("invalid_grant", description="refresh token of another app")
    scope = row["scope"]
    asked = str(form.get("scope") or "").split()
    if asked:
        if not set(asked) <= set(scope.split()) or "openid" not in asked:
            raise TokenError("invalid_scope")
        scope = " ".join(s for s in SCOPES if s in asked)
    try:
        user = _let_in(row["user_id"], client)
    except TokenError:
        sso_store.end_chain(row["chain_id"])
        raise
    refresh, chain = sso_store.put_refresh(
        client["client_id"], row["user_id"], row["scope"], row["auth_time"], row["amr"], row["chain_id"], row["chain_started"], now
    )  # fmt: skip
    access = sso_store.put_access(client["client_id"], row["user_id"], scope, chain, "", now)
    sso_store.seen(row["user_id"], client["client_id"], now)
    return _answer(client, user, scope, row["auth_time"], "", access, refresh, now)


def userinfo(access_token: str, now: float | None = None) -> dict[str, Any]:
    row = sso_store.get_access(access_token, now) if access_token else None
    client = sso_clients.get(row["client_id"]) if row else None
    if row is None or client is None:
        raise TokenError("invalid_token", 401)
    user = _user(row["user_id"])
    if refusal(user, client):
        sso_store.drop_access(access_token)
        raise TokenError("invalid_token", 401)
    assert user is not None
    return claims_for(user, client, row["scope"])


def revoke(client: dict[str, Any], form: dict[str, str]) -> None:
    """RFC 7009: ends a refresh token's chain or one access token of this client; quiet otherwise."""
    token = str(form.get("token") or "")[:MAX_SMALL]
    if not token:
        raise TokenError("invalid_request")
    row = sso_store.find_refresh(token)
    if row is not None:
        if row["client_id"] == client["client_id"]:
            sso_store.end_chain(row["chain_id"])
        return
    access = sso_store.get_access(token)
    if access is not None and access["client_id"] == client["client_id"]:
        sso_store.drop_access(token)


def logout_target(q: dict[str, Any], issuer: str) -> tuple[dict[str, Any] | None, str]:
    """(the client, the address to go back to) of an RP-initiated logout. Refused when the address
    is not one the client registered, or the hint is not this provider's."""
    hint = _one(q, "id_token_hint", 16384)
    claims = sso_keys.verify(hint) if hint else None
    if hint and (claims is None or claims.get("iss") != issuer):
        raise Refused("bad_hint")
    client_id = _one(q, "client_id", MAX_SMALL) or str((claims or {}).get("aud") or "")
    client = sso_clients.get(client_id) if client_id else None
    if client_id and client is None:
        raise Refused("unknown_client")
    if client is not None and claims is not None and claims.get("aud") != client["client_id"]:
        raise Refused("bad_hint")
    back = _one(q, "post_logout_redirect_uri")
    if back:
        if client is None or not sso_clients.logout_ok(client, back):
            raise Refused("bad_redirect")
        state = _one(q, "state", 1024)
        back = _add_query(back, {"state": state}) if state else back
    return client, back


def forget_person(user_id: str) -> int:
    """Sign out everywhere, a lost device, a new password: the person's app tokens end too."""
    try:
        return sso_store.revoke_person(str(user_id))
    except sqlite3.Error:
        logger.warning("[SSO] app sign-ins of a person were not ended", exc_info=True)
        return 0


# Header sign-in (sso-7): the Kiboto session each of the gate's sign-ins came from, so that session's
# Sign out ends them too (Sign out everywhere ends all of the person's). Kept in memory, as the gate's
# own sessions are: a restart ends those anyway.
MAX_LINKS = 4096
_links_lock = threading.Lock()
_CODE_SESSION: OrderedDict[str, tuple[str, float]] = OrderedDict()  # code hash -> (session hash, until)
_SESSION_CHAINS: OrderedDict[str, set[str]] = OrderedDict()  # session hash -> refresh chains


def _note_code(code_hash: str, session_hash: str, now: float | None = None) -> None:
    now = time.time() if now is None else now
    with _links_lock:
        for h in [h for h, (_s, until) in _CODE_SESSION.items() if until < now]:
            _CODE_SESSION.pop(h, None)
        _CODE_SESSION[code_hash] = (session_hash, now + sso_store.CODE_SECS)
        while len(_CODE_SESSION) > MAX_LINKS:
            _CODE_SESSION.popitem(last=False)


def _note_chain(code_hash: str, chain_id: str) -> None:
    with _links_lock:
        found = _CODE_SESSION.pop(code_hash, None)
        if found is None:
            return
        _SESSION_CHAINS.setdefault(found[0], set()).add(chain_id)
        _SESSION_CHAINS.move_to_end(found[0])
        while len(_SESSION_CHAINS) > MAX_LINKS:
            _SESSION_CHAINS.popitem(last=False)


def signed_out(session_hashes: list[str]) -> None:
    """users_db's hook for a single session's Sign out: the header sign-ins it gave end (the gate lets
    the person go at its next check)."""
    with _links_lock:
        chains = [c for h in session_hashes for c in _SESSION_CHAINS.pop(h, set())]
    for chain in chains:
        sso_store.end_chain(chain)
    if chains:
        logger.info("[SSO] a sign out ended %d header sign-in(s) made with that session", len(chains))


def ended_sessions(user_id: str) -> None:
    """users_db's hook (sign out everywhere, a lost device, a new password): app tokens end too.
    Returns nothing, so the count of sessions ended elsewhere stays the portal's."""
    forget_person(user_id)


def admin_entered_email(user_id: str, email: str | None) -> None:
    """An administrator typed this person's address: apps may be told it (it is no self-claim)."""
    text = str(email or "").strip().lower()
    if not text:
        return
    try:
        sso_store.note_email(str(user_id), text, "admin")
    except sqlite3.Error:
        logger.warning("[SSO] the address an administrator entered was not noted", exc_info=True)


def person_turned_off(user_id: str, status: str | None) -> None:
    if status and status != "active":
        forget_person(user_id)
