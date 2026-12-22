"""Header sign-in (sso-7): Kiboto's sign-in in front of an app that has none of its own, telling the
app who came in.

An administrator turns it on per app ("Tell <app> who signed in", on the app's Who can open sheet),
only together with "Only through Kiboto's sign-in" (app_access.py): the firewall closes the app's
own ports, so every request reaches the app through its gate (app_gate.py). The gate then adds
Remote-User, Remote-Name, Remote-Email (an address an administrator entered or the person confirmed
only) and Remote-Groups (kiboto-admins for Kiboto's administrators only), and drops any such header
a visitor sends. Kiboto can't close the way in from the machine itself: other apps on this Kiboto
(their own Docker network, the host's network) still reach the app directly; the sheet says so.

At home, in the tailnet and at the app's own name, the gate sends a visitor without a session to
Kiboto's own sign-in for apps (sso_provider.py): its "Continue as" page, the same as for apps that
speak OpenID Connect. The gate is that provider's client for the app (source "gate"): made the first
time it is needed, its secret kept by nobody (only this process exchanges its codes, with PKCE), its
return addresses the app's own addresses as Kiboto knows them (never one taken from a Host header
alone). Who may continue is decided by the provider at each sign-in (the app's "who can open it"
list, sign-in hours, an account turned off) and again by the gate every 30 seconds: the sign-in lives
as long as its refresh chain at the provider, which "Sign out everywhere", My account's sign out of
an app, a new password and turning header sign-in off all end.

When the provider is off or has no HTTPS address yet, or the visitor came by an address that is none
of the app's, the gate shows its own password page, as for every gated app.

This module hands its functions to app_access.SIGN_IN_KIBOTO when it loads (backend/api/app_access.py
imports it): app_access importing it would close an import cycle through app_names.
"""

from __future__ import annotations

import sqlite3
import time
import urllib.parse
from typing import Any

from backend.config import logger
from backend.services import app_access, app_gate, sso_apps, sso_clients, sso_store
from backend.services import app_access_store as store
from backend.services import sso_provider as op

SOURCE = "gate"
SCOPE = "openid profile email groups"
REF = app_access.KIBOTO_REF


def ready() -> bool:
    """Whether Kiboto's sign-in for apps can take people now (on, with an HTTPS address)."""
    return op.enabled() and bool(op.issuer_now())


def client_of(app: str) -> dict[str, Any] | None:
    return next((c for c in sso_clients.all_clients() if c.get("source") == SOURCE and c.get("app") == app), None)


def origin(url: str) -> str:
    """scheme://host[:port] of an address, the scheme's own port left out, "" when it is none."""
    try:
        parts = urllib.parse.urlsplit(str(url or "").strip())
        port = parts.port
    except ValueError:
        return ""
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return ""
    host = f"[{host}]" if ":" in host else host
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + ("" if port in (None, default) else f":{port}")


def origins(app: str) -> list[str]:
    """Where the app's gate is reached, as Kiboto knows it: the machine's address and .local names at
    the app's port, the app's own name (when on) and its tailnet address (sso_apps.bases)."""
    rec = store.record(app)
    c = app_access.resolve(app)
    port = (app_access.app_port(c, rec) if c else None) or rec.get("web_port")
    found = sso_apps.bases(app, int(port or 0), "http", "") if port else []
    out: list[str] = []
    for url in found:
        o = origin(url)
        if o and o not in out:
            out.append(o)
    return out


def _client(app: str, back: str) -> dict[str, Any] | None:
    """The app's client at the provider, made or brought up to date, when `back` is one of the app's
    own return addresses; None when the provider can't take this sign-in."""
    if not op.enabled():
        return None
    issuer = op.issuer_now()
    uris = [o + app_gate.BACK for o in origins(app)]
    if not issuer or back not in uris:
        return None
    client = client_of(app)
    if client is None:
        try:
            client = sso_clients.add_gate(app, uris, issuer)
        except sso_clients.ClientError as e:
            logger.warning("[AppGateSSO] %s: no client: %s", app, e)
            return None
        op.log("sso.client.added", "success", None, client_id=client["client_id"], app=app, by="header sign-in")
        return client
    if client.get("issuer") not in op.available().values():
        sso_clients.set_issuer(client["client_id"], issuer)  # the old address is gone (tailnet off, say)
    if back not in (client.get("redirect_uris") or []):
        sso_clients.set_redirects(client["client_id"], uris, [])
    return sso_clients.get(client["client_id"])


def start(app: str, back: str, state: str, challenge: str) -> str:
    """The address of the "Continue as" page for a sign-in to `app` coming back to `back` ("" when
    the gate shows its password form instead)."""
    if not store.record(app)["headers"]:
        return ""
    client = _client(app, back)
    if client is None:
        return ""
    query = {
        "client_id": client["client_id"],
        "redirect_uri": back,
        "response_type": "code",
        "scope": SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    return f"{client['issuer']}/authorize?{urllib.parse.urlencode(query)}"


def _user(user_id: str) -> dict[str, Any] | None:
    from backend.users_db import get_user_by_id

    try:
        return get_user_by_id(user_id)
    except sqlite3.Error:
        return None


def finish(app: str, answer: dict[str, str], back: str, verifier: str) -> dict[str, Any]:
    """Takes the code the "Continue as" page gave, here in this process (only the issuer this app's
    client is bound to, only for the address it was sent to, only with this sign-in's verifier)."""
    failed = {"status": "refused", "reason": "failed"}
    client = client_of(app)
    if client is None or not answer.get("code") or answer.get("iss") != client.get("issuer"):
        return failed
    form = {"code": answer["code"], "redirect_uri": back, "code_verifier": verifier}
    try:
        got = op.exchange_code(client, form)
    except op.TokenError as e:
        logger.info("[AppGateSSO] %s: the code was refused (%s)", app, e.description or e.error)
        return failed
    access = str(got.get("access_token") or "")
    row = sso_store.get_access(access) if access else None
    if access:
        sso_store.drop_access(access)  # the gate needs only the refresh chain: the sign-in's life
    user = _user(str(row["user_id"])) if row else None
    if user is None or not got.get("refresh_token"):
        return failed
    return {"status": "ok", "token": REF + str(got["refresh_token"]), "user": app_access.person(user)}


def _row(ref: str, now: float) -> dict[str, Any] | None:
    row = sso_store.find_refresh(ref[len(REF) :]) if ref.startswith(REF) else None
    if not row or row.get("used_at") is not None or float(row.get("expires_at") or 0) < now:
        return None
    return row


def check(ref: str, now: float | None = None) -> dict[str, Any] | None:
    """The person of a gate session that came through "Continue as", while its sign-in at the provider
    lasts and the provider would still let them in (None ends the gate session)."""
    now = time.time() if now is None else now
    row = _row(ref, now)
    client = sso_clients.get(str(row["client_id"])) if row else None
    if row is None or client is None or client.get("source") != SOURCE:
        return None
    user = _user(str(row["user_id"]))
    if op.refusal(user, client):
        sso_store.end_chain(str(row["chain_id"]))
        return None
    assert user is not None
    return app_access.person(user)


def end(ref: str) -> None:
    """Signing out of the app at its gate: this sign-in's chain ends (the Kiboto session stays)."""
    row = _row(ref, time.time())
    if row is not None:
        sso_store.end_chain(str(row["chain_id"]))


def forget(app: str) -> None:
    """Header sign-in turned off, or the app gone: its client goes and every sign-in it gave ends."""
    client = client_of(app)
    if client is None:
        return
    sso_clients.remove(client["client_id"])
    sso_store.revoke_client(client["client_id"])
    op.log("sso.client.removed", "success", None, client_id=client["client_id"], app=app, by="header sign-in")


app_access.SIGN_IN_KIBOTO.update(ready=ready, start=start, finish=finish, check=check, end=end, forget=forget)
