"""Kiboto's own sign-in for apps (OpenID Connect provider, sso-1): the /sso addresses and its settings.

    /sso/.well-known/openid-configuration   discovery, for the issuer recorded at this host
    /sso/jwks                               the public signing keys
    /sso/authorize                          an app sends the person here (GET, or a form POST): the
                                            "Continue as" page
    /sso/authorize/resume                   back from Kiboto's sign-in screen with the sign-in's ticket
    /sso/authorize/continue                 the page's POST: the only place a code is made
    /sso/authorize/switch                   "Not you?": ends this device's Kiboto session, then signs in
    /sso/token                              code and refresh token exchange (client authentication)
    /sso/userinfo                           the person, for an access token
    /sso/revoke                             RFC 7009
    /sso/logout                             RFC-initiated logout; /sso/logout/kiboto signs out of Kiboto too

Every /sso address answers 404 while the provider is off, and on a host that is no recorded issuer.
Settings > Security > Sign in to apps (administrators): /api/sso-provider.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import html
import json
import re
import time
import urllib.parse
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from backend import (
    box_session,
    page_key,
    rate_limit,
    users_db,  # noqa: E402
)
from backend.auth import (
    AuthenticatedPrincipal,
    client_ip,
    get_current_principal,
    get_current_session,
    is_ip_in_trusted_proxies,
    require_scope,
    revoke_session,
    same_origin,
    session_cookie,
)
from backend.config import logger
from backend.errors import error_response
from backend.services import sso_clients, sso_keys, sso_store
from backend.services import sso_provider as op
from backend.services.sso_words import language, say

users_db.on_sessions_ended(op.ended_sessions)  # sign out everywhere ends app sign-ins too
users_db.on_session_ended(op.signed_out)  # a session's Sign out ends the header sign-ins it gave

public_router = APIRouter(prefix="/sso", include_in_schema=False)
router = APIRouter(prefix="/sso-provider", tags=["Sign in to apps"])

MAX_FORM = 16 * 1024
TOKEN_PER_CLIENT, TOKEN_PER_IP, TOKEN_WINDOW = 120, 120, 60.0
NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
RETURN_PARAM = "sso_return"

# The pages' one script: reads the page key Kiboto's own page keeps in this origin's storage and sends
# it with the POST (ADR 0025). Allowed by its hash only (PAGE_CSP).
_SCRIPT = (
    "(function(){var m=document.getElementById('kb-sso');if(!m)return;var key='';"
    "try{key=window.localStorage.getItem('kiboto_page_key')||'';}catch(e){key='';}"
    "function show(id){var a=document.querySelectorAll('[data-msg]');"
    "for(var i=0;i<a.length;i++)a[i].hidden=a[i].getAttribute('data-msg')!==id;}"
    "function busy(on){var b=document.querySelectorAll('button');for(var i=0;i<b.length;i++)b[i].disabled=on;}"
    "function forget(){try{localStorage.removeItem('kiboto_page_key');localStorage.removeItem('kiboto_signed_in');}"
    "catch(e){}}"
    "function post(path){if(!key){show('no_key');return;}busy(true);show('sending');"
    "fetch(path,{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json',"
    "'X-Kiboto-Page':key},body:JSON.stringify({ticket:m.getAttribute('data-ticket')||'',"
    "csrf:m.getAttribute('data-csrf')||''})}).then(function(r){return r.json().then(function(b){"
    "return{ok:r.ok,b:b};});}).then(function(x){if(x.ok&&x.b&&x.b.forget)forget();"
    "if(x.ok&&x.b&&x.b.redirect){window.location.replace(x.b.redirect);return;}"
    "if(x.ok&&x.b&&x.b.done){show('done');busy(false);return;}show('failed');busy(false);},"
    "function(){show('failed');busy(false);});}"
    "var b=document.querySelectorAll('[data-post]');for(var i=0;i<b.length;i++){"
    "b[i].addEventListener('click',function(e){post(e.currentTarget.getAttribute('data-post'));});}"
    "if(m.getAttribute('data-auto'))post(m.getAttribute('data-auto'));})();"
)
_SCRIPT_HASH = "'sha256-" + base64.b64encode(hashlib.sha256(_SCRIPT.encode()).digest()).decode() + "'"
PAGE_CSP = (
    f"default-src 'none'; script-src {_SCRIPT_HASH}; style-src 'unsafe-inline'; connect-src 'self'; "
    "form-action 'none'; frame-ancestors 'none'; base-uri 'none'"
)
_STYLE = (
    "body{font-family:system-ui,sans-serif;background:#0f1a24;color:#e8eef3;margin:0;display:flex;"
    "min-height:100vh;align-items:center;justify-content:center;padding:16px;box-sizing:border-box}"
    "main{background:#18283a;border-radius:14px;padding:24px;max-width:380px;width:100%}"
    "h1{font-size:20px;margin:0 0 10px}p{line-height:1.45;margin:0 0 14px}"
    "button{margin-top:8px;width:100%;padding:11px;border:0;border-radius:8px;background:#2bb3a3;color:#06231f;"
    "font-size:16px;font-weight:600;cursor:pointer}button.alt{background:transparent;color:#9fd8cf;font-weight:500}"
    "button:disabled{opacity:.6}a{color:#9fd8cf}.msg{background:#263b52;border-radius:8px;padding:10px}"
)


# --- small helpers ------------------------------------------------------------------------------


def _e(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _page(lang: str, title: str, body: str, status: int = 200, script: bool = False) -> HTMLResponse:
    doc = (
        f"<!doctype html><html lang='{_e(lang)}'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'><meta name='robots' content='noindex'>"
        f"<meta name='referrer' content='no-referrer'><title>{_e(title)}</title><style>{_STYLE}</style></head>"
        f"<body>{body}{'<script>' + _SCRIPT + '</script>' if script else ''}</body></html>"
    )
    headers = {"Content-Security-Policy": PAGE_CSP, "X-Frame-Options": "DENY", **NO_STORE}
    return HTMLResponse(doc, status_code=status, headers=headers)


def _lang(request: Request) -> str:
    return language(request.headers.get("accept-language", ""))


def _host(request: Request) -> str:
    """The host the browser or app used: Host, or X-Forwarded-Host from a trusted proxy."""
    peer = request.client.host if request.client else ""
    fwd = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    if fwd and peer and is_ip_in_trusted_proxies(peer):
        return fwd
    return request.headers.get("host", "")


def _issuer(request: Request) -> str:
    """The issuer served here; "" while off, over plain http, or on a host no client is bound to."""
    if not op.enabled():
        return ""
    from backend.api.caldav import secure_request

    if not secure_request(request):
        return ""
    return op.issuer_for_host(_host(request))


def _not_found() -> Response:
    return Response(status_code=404, headers=NO_STORE)


def _from_home(request: Request) -> bool:
    """The browser pages answer the home network and Tailscale only (never Funnel or a tunnel)."""
    from backend.api.caldav import from_home_or_tailnet

    return from_home_or_tailnet(request)


def _session(request: Request) -> tuple[str, dict[str, Any] | None]:
    token = session_cookie(request.cookies).strip()
    if not token:
        return "", None
    return token, get_current_session(token)


def _msgs(lang: str, app: str) -> str:
    return (
        f"<p class='msg' data-msg='sending' hidden>{_e(say('sending', lang))}</p>"
        f"<p class='msg' data-msg='no_key' hidden>{_e(say('no_key', lang))}</p>"
        f"<p class='msg' data-msg='failed' hidden>{_e(say('failed', lang))}</p>"
        f"<p class='msg' data-msg='done' hidden>{_e(say('out_done', lang))}</p>"
        f"<noscript><p class='msg'>{_e(say('no_script', lang))}</p></noscript>"
    )


def _bad_page(lang: str, key: str = "bad_body", status: int = 400) -> HTMLResponse:
    return _page(lang, say("bad_title", lang), f"<main><h1>{_e(say('bad_title', lang))}</h1><p>{_e(say(key, lang))}</p></main>", status)  # fmt: skip


def _refused_page(lang: str, client: dict[str, Any], params: dict[str, Any], why: str) -> HTMLResponse:
    app = client["name"]
    back = op.error_redirect(params, client, "access_denied")
    reason = say(f"why_{why}", lang, app=app) if f"why_{why}" in _REASONS else say("failed", lang)
    body = (
        f"<main><h1>{_e(say('refused_title', lang, app=app))}</h1><p>{_e(reason)}</p>"
        f"<p><a href='{_e(back)}'>{_e(say('back', lang, app=app))}</a></p></main>"
    )
    return _page(lang, say("refused_title", lang, app=app), body, 403)


_REASONS = {"why_not_shared", "why_hours", "why_disabled", "why_helper", "why_password", "why_two_step", "why_role"}


def _to_signin(ticket: str, again: bool = False) -> str:
    return f"/?{RETURN_PARAM}={urllib.parse.quote(ticket)}" + ("&signin=1" if again else "")


# --- discovery and keys -------------------------------------------------------------------------


@public_router.get("/.well-known/openid-configuration")
def sso_discovery(request: Request) -> Response:
    issuer = _issuer(request)
    if not issuer:
        return _not_found()
    return JSONResponse(op.discovery(issuer), headers={"Cache-Control": "max-age=3600"})


@public_router.get("/jwks")
def sso_jwks(request: Request) -> Response:
    if not _issuer(request):
        return _not_found()
    return JSONResponse(sso_keys.jwks(), headers={"Cache-Control": "max-age=3600"})


# --- authorize ----------------------------------------------------------------------------------


def _decide(request: Request, client: dict[str, Any], params: dict[str, Any], ticket: str = "", asked_at: float | None = None) -> Response:  # fmt: skip
    """With a checked request: sign in first, the "Continue as" page, or an answer to the app.
    `asked_at`: when a resumed request was kept (a sign-in made since is fresh for it)."""
    lang = _lang(request)
    token, sess = _session(request)
    none = "none" in str(params.get("prompt") or "").split()
    from_box = bool(sess and box_session.opened_from(sess))
    if not sess or not page_key.keyed(token) or sess.get("is_api_token") or from_box:
        if none:
            return RedirectResponse(op.error_redirect(params, client, "login_required"), status_code=303)
        # back from the sign-in screen without a session (or with an unconfirmed cross-box session):
        # the sign-in screen waits for a real local sign-in now
        again = bool(ticket) or from_box
        ticket = ticket or sso_store.put_request(client["client_id"], params)[0]
        return RedirectResponse(_to_signin(ticket, again), status_code=303)
    user = op._user(str(sess["user_id"]))
    if user is None:
        return _bad_page(lang, "failed")
    if sess.get("locked"):
        if none:
            return RedirectResponse(op.error_redirect(params, client, "login_required"), status_code=303)
        return _page(lang, say("title", lang, app=client["name"]), f"<main><p>{_e(say('locked', lang))}</p></main>", 403)  # fmt: skip
    why = op.refusal(user, client)
    if why:
        op.log("sso.signin.refused", "blocked", user, app=client["name"], client_id=client["client_id"], why=why)
        if none:
            return RedirectResponse(op.error_redirect(params, client, "access_denied"), status_code=303)
        return _refused_page(lang, client, params, why)
    fresh = op.needs_fresh_signin(params, sess, time.time(), asked_at)
    auto = op.skips_page(user) and not fresh and not op.asks_person(params)
    if none and not auto:
        error = "login_required" if fresh else "interaction_required"
        return RedirectResponse(op.error_redirect(params, client, error), status_code=303)
    ticket = ticket or sso_store.put_request(client["client_id"], params)[0]
    csrf = sso_store.new_csrf(ticket, str(user["id"]))
    return _continue_page(lang, client, user, params, ticket, csrf, fresh, auto)


def _continue_page(lang: str, client: dict[str, Any], user: dict[str, Any], params: dict[str, Any], ticket: str, csrf: str, fresh: bool, auto: bool) -> HTMLResponse:  # fmt: skip
    app = client["name"]
    name = user.get("display_name") or user.get("username")
    head = f"<main id='kb-sso' data-ticket='{_e(ticket)}' data-csrf='{_e(csrf)}'"
    head += " data-auto='/sso/authorize/continue'>" if auto else ">"
    if fresh:
        body = (
            f"{head}<h1>{_e(say('title', lang, app=app))}</h1><p>{_e(say('fresh', lang, app=app))}</p>"
            f"<button type='button' data-post='/sso/authorize/switch'>{_e(say('sign_in_again', lang))}</button>"
            f"{_msgs(lang, app)}</main>"
        )
        return _page(lang, say("title", lang, app=app), body, script=True)
    role = say(f"role_{op.role_class(user.get('role_id', ''))}", lang)
    told = say("told", lang, app=app, role=role)
    email = op.email_claims(user, client).get("email") if "email" in params["scope"].split() else ""
    if email:
        told += " " + say("told_email", lang, email=email)
    body = (
        f"{head}<h1>{_e(say('continue_as', lang, name=name))}</h1><p>{_e(told)}</p>"
        f"<button type='button' data-post='/sso/authorize/continue'>{_e(say('continue', lang))}</button>"
        f"<button type='button' class='alt' data-post='/sso/authorize/switch'>{_e(say('not_you', lang))}</button>"
        f"{_msgs(lang, app)}</main>"
    )
    return _page(lang, say("title", lang, app=app), body, script=True)


def _checked(request: Request, q: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """The checked request; for an App Center app whose sign-in came back to an address not on its
    list, its addresses are worked out again once (sso-3) and the exact match is tried again."""
    try:
        return op.check_request(q, _host(request))
    except op.Refused as r:
        client = sso_clients.get(str(q.get("client_id") or "")[: op.MAX_SMALL])
        if r.reason != "bad_redirect" or client is None or client.get("source") != "catalog":
            raise
        from backend.services import sso_apps

        if not sso_apps.refresh(client):
            raise
        return op.check_request(q, _host(request))


@public_router.get("/authorize")
def sso_authorize(request: Request) -> Response:
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    return _authorize(request, dict(request.query_params))


@public_router.post("/authorize")
async def sso_authorize_form(request: Request) -> Response:
    """The same request sent as a form, which OpenID Connect Core 3.1.2.1 asks a provider to take too
    (sso-5, the conformance suite). It makes no code either: that is only the Continue page's POST."""
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    try:
        form = await _form(request)
    except op.TokenError:
        return _bad_page(_lang(request))
    return _authorize(request, form)


def _authorize(request: Request, q: dict[str, Any]) -> Response:
    lang = _lang(request)
    try:
        client, params = _checked(request, q)
    except op.Refused as r:
        if r.status == 404:
            return _not_found()
        if not r.to_app or r.back is None:
            return _bad_page(lang)
        client, back = r.back  # the client and the redirect address check_request matched exactly
        return RedirectResponse(op.error_redirect(back, client, r.error), status_code=303)
    return _decide(request, client, params)


@public_router.get("/authorize/resume")
def sso_resume(request: Request, ticket: str = "") -> Response:
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    lang = _lang(request)
    pending = sso_store.get_request(ticket[:128]) if ticket else None
    client = sso_clients.get(pending["client_id"]) if pending else None
    if pending is None or client is None:
        return _bad_page(lang, "expired")
    if op.issuer_for_host(_host(request)) != client.get("issuer"):
        return _not_found()
    return _decide(request, client, pending["params"], ticket[:128], float(pending["created_at"]))


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > MAX_FORM:
        return {}
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _page_post_refused(request: Request, token: str, sess: dict[str, Any] | None) -> JSONResponse | None:
    """The Continue page's POSTs need this origin, a keyed session and its page key (ADR 0025)."""
    if not same_origin(request):
        return JSONResponse({"error": "cross_site"}, status_code=403, headers=NO_STORE)
    if not sess or not page_key.keyed(token):
        return JSONResponse({"error": "no_session"}, status_code=401, headers=NO_STORE)
    if not page_key.holds(token, request.headers.get(page_key.HEADER, "")):
        logger.warning("[SSO] A sign-in for an app came without the page key from %s", client_ip(request))
        return JSONResponse({"error": page_key.REFUSED}, status_code=403, headers=NO_STORE)
    return None


@public_router.post("/authorize/continue")
async def sso_continue(request: Request) -> Response:
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    token, sess = _session(request)
    refused = _page_post_refused(request, token, sess)
    if refused is not None:
        return refused
    assert sess is not None
    if box_session.opened_from(sess):
        return JSONResponse({"error": box_session.CONFIRM}, status_code=403, headers=NO_STORE)
    body = await _json_body(request)
    pending = sso_store.take_request(str(body.get("ticket") or "")[:128], str(body.get("csrf") or "")[:128], str(sess["user_id"]))  # fmt: skip
    client = sso_clients.get(pending["client_id"]) if pending else None
    if pending is None or client is None or op.issuer_for_host(_host(request)) != client.get("issuer"):
        return JSONResponse({"error": "expired"}, status_code=400, headers=NO_STORE)
    user = op._user(str(sess["user_id"]))
    params = pending["params"]
    if sess.get("locked") or op.needs_fresh_signin(params, sess, time.time(), float(pending["created_at"])):
        return JSONResponse({"error": "sign_in_again"}, status_code=403, headers=NO_STORE)
    try:
        target = op.issue_code(params, client, user or {}, sess, token)
    except op.Refused:
        return JSONResponse({"redirect": op.error_redirect(params, client, "access_denied")}, headers=NO_STORE)
    except RuntimeError:
        return JSONResponse({"error": "busy"}, status_code=429, headers=NO_STORE)
    return JSONResponse({"redirect": target}, headers=NO_STORE)


def _signed_out(resp: Response) -> Response:
    from backend import legacy_names
    from backend.auth import SESSION_COOKIE

    resp.delete_cookie(key=SESSION_COOKIE, path="/")
    resp.delete_cookie(key=legacy_names.OLD_SESSION_COOKIE, path="/")
    return resp


@public_router.post("/authorize/switch")
async def sso_switch(request: Request) -> Response:
    """ "Not you?" and "Sign in again": ends this device's Kiboto session, then Kiboto's sign-in screen
    comes back to the same sign-in."""
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    token, sess = _session(request)
    refused = _page_post_refused(request, token, sess)
    if refused is not None:
        return refused
    body = await _json_body(request)
    ticket = str(body.get("ticket") or "")[:128]
    if sso_store.get_request(ticket) is None:
        return JSONResponse({"error": "expired"}, status_code=400, headers=NO_STORE)
    revoke_session(token)
    return _signed_out(JSONResponse({"redirect": _to_signin(ticket, again=True), "forget": True}, headers=NO_STORE))


# --- token, userinfo, revoke --------------------------------------------------------------------


def _oauth_error(e: op.TokenError) -> JSONResponse:
    body = {"error": e.error}
    if e.description:
        body["error_description"] = e.description
    headers = dict(NO_STORE)
    if e.status == 401:
        headers["WWW-Authenticate"] = (
            'Bearer error="invalid_token"' if e.error == "invalid_token" else 'Basic realm="sso"'
        )
    return JSONResponse(body, status_code=e.status, headers=headers)


async def _form(request: Request) -> dict[str, str]:
    raw = await request.body()
    if len(raw) > MAX_FORM:
        raise op.TokenError("invalid_request", description="too large")
    if not request.headers.get("content-type", "").lower().startswith("application/x-www-form-urlencoded"):
        raise op.TokenError("invalid_request", description="form encoding")
    try:
        pairs = urllib.parse.parse_qsl(raw.decode("utf-8"), keep_blank_values=True, strict_parsing=False)
    except UnicodeDecodeError as e:
        raise op.TokenError("invalid_request") from e
    out: dict[str, str] = {}
    for k, v in pairs:
        if k in out:
            raise op.TokenError("invalid_request", description=f"{k[:40]} twice")
        out[k] = v
    return out


def _basic(request: Request) -> tuple[str, str] | None:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return None
    try:
        text = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as e:
        raise op.TokenError("invalid_client", 401) from e
    user, sep, password = text.partition(":")
    if not sep:
        raise op.TokenError("invalid_client", 401)
    return urllib.parse.unquote_plus(user), urllib.parse.unquote_plus(password)


def _limited(request: Request, client_id: str) -> bool:
    ip = client_ip(request)
    return bool(
        rate_limit.hit(f"sso.token:ip:{ip}", TOKEN_PER_IP, TOKEN_WINDOW)
        or rate_limit.hit(f"sso.token:client:{client_id[:80]}", TOKEN_PER_CLIENT, TOKEN_WINDOW)
    )


@public_router.post("/token")
async def sso_token(request: Request) -> Response:
    if not _issuer(request):
        return _not_found()
    try:
        form, basic = await _form(request), _basic(request)
        if _limited(request, (basic or (form.get("client_id", ""), ""))[0]):
            return JSONResponse({"error": "slow_down"}, status_code=429, headers={**NO_STORE, "Retry-After": "60"})
        client = op.authenticate(form, basic)
        if op.issuer_for_host(_host(request)) != client.get("issuer"):
            raise op.TokenError("invalid_client", 401)
        grant = form.get("grant_type", "")
        if grant == "authorization_code":
            answer = op.exchange_code(client, form)
        elif grant == "refresh_token":
            answer = op.refresh_grant(client, form)
        else:
            raise op.TokenError("unsupported_grant_type")
    except op.TokenError as e:
        return _oauth_error(e)
    return JSONResponse(answer, headers=NO_STORE)


async def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()[:512]
    if request.method == "POST":
        try:
            return (await _form(request)).get("access_token", "")[:512]
        except op.TokenError:
            return ""
    return ""


@public_router.api_route("/userinfo", methods=["GET", "POST"])
async def sso_userinfo(request: Request) -> Response:
    if not _issuer(request):
        return _not_found()
    try:
        claims = op.userinfo(await _bearer(request))
    except op.TokenError as e:
        return _oauth_error(e)
    return JSONResponse(claims, headers=NO_STORE)


@public_router.post("/revoke")
async def sso_revoke(request: Request) -> Response:
    if not _issuer(request):
        return _not_found()
    try:
        form, basic = await _form(request), _basic(request)
        client = op.authenticate(form, basic)
        op.revoke(client, form)
    except op.TokenError as e:
        return _oauth_error(e)
    return Response(status_code=200, headers=NO_STORE)


# --- logout -------------------------------------------------------------------------------------


@public_router.get("/logout")
def sso_logout(request: Request) -> Response:
    issuer = _issuer(request)
    if not issuer or not _from_home(request):
        return _not_found()
    lang = _lang(request)
    try:
        client, back = op.logout_target(dict(request.query_params), issuer)
    except op.Refused:
        return _bad_page(lang)
    app = client["name"] if client else say("an_app", lang)
    token, sess = _session(request)
    body = f"<main id='kb-sso'><h1>{_e(say('out_title', lang, app=app))}</h1>"
    if sess and page_key.keyed(token):
        body += f"<p>{_e(say('out_body', lang))}</p>"
        body += (
            f"<button type='button' class='alt' data-post='/sso/logout/kiboto'>{_e(say('out_kiboto', lang))}</button>"
        )
    if back:
        body += f"<p><a href='{_e(back)}'>{_e(say('back', lang, app=app))}</a></p>"
    body += f"{_msgs(lang, app)}</main>"
    return _page(lang, say("out_title", lang, app=app), body, script=True)


@public_router.post("/logout/kiboto")
def sso_logout_kiboto(request: Request) -> Response:
    if not _issuer(request) or not _from_home(request):
        return _not_found()
    token, sess = _session(request)
    refused = _page_post_refused(request, token, sess)
    if refused is not None:
        return refused
    revoke_session(token)
    return _signed_out(JSONResponse({"done": True, "forget": True}, headers=NO_STORE))


# --- settings (administrators) ------------------------------------------------------------------


class ProviderSettings(BaseModel):
    enabled: bool | None = None
    skip_adults: bool | None = None
    issuer: str | None = Field(default=None, max_length=300)


def _actor(p: AuthenticatedPrincipal) -> dict[str, Any]:
    return {"id": p.user_id, "username": p.username}


def provider_state() -> dict[str, Any]:
    st = op.settings()
    avail = op.available()
    return {
        **st,
        "available": avail,
        "issuer_now": op.pick_issuer(avail, st["issuer"]),
        "keys": sso_keys.summary() if st["enabled"] else [],
        "apps": len(sso_clients.all_clients()),
    }


@router.get("")
def sso_provider_settings(_p: AuthenticatedPrincipal = Depends(require_scope("system:config"))) -> dict[str, Any]:  # noqa: B008
    """Whether Kiboto's sign-in for apps is on, the issuers it can use and its signing keys."""
    return provider_state()


@router.put("")
def sso_provider_save(
    req: ProviderSettings,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Turns the provider on or off, the household switch "Skip it for adults", and the issuer new apps get."""
    if req.issuer is not None and req.issuer and req.issuer not in op.available().values():
        return error_response(400, "Pick one of the addresses offered.", error="bad_issuer")
    before = op.settings()
    after = op.save(enabled=req.enabled, skip_adults=req.skip_adults, issuer=req.issuer)
    if after["enabled"] != before["enabled"]:
        op.log("sso.provider.on" if after["enabled"] else "sso.provider.off", "success", _actor(p))
    if after["skip_adults"] != before["skip_adults"]:
        op.log("sso.provider.skip_adults", "success", _actor(p), on=after["skip_adults"])
    return provider_state()


@router.post("/keys/rotate")
def sso_provider_rotate(p: AuthenticatedPrincipal = Depends(require_scope("system:config"))) -> Any:  # noqa: B008
    """Rotate now: a new signing key at once; the old ones are dropped (apps fetch the keys again)."""
    if not op.enabled():
        return error_response(409, "Turn on sign-in to apps first.", error="sso_off")
    kid = sso_keys.rotate_now()
    op.log("sso.keys.rotated", "success", _actor(p), kid=kid)
    return provider_state()


# --- sso-2: apps added by hand (administrators) -------------------------------------------------


class ClientIn(BaseModel):
    name: str = Field(max_length=80)
    app: str = Field(max_length=128)
    redirect_uris: list[str] = Field(default_factory=list, max_length=12)
    post_logout_uris: list[str] = Field(default_factory=list, max_length=12)
    public: bool = False
    placeholder_email: bool = False
    refresh: bool = False


def _client_out(client: dict[str, Any]) -> dict[str, Any]:
    issuer = str(client.get("issuer") or "")
    return {**sso_clients.shown(client), "discovery": f"{issuer}/.well-known/openid-configuration" if issuer else ""}


@router.get("/clients")
def sso_provider_clients(_p: AuthenticatedPrincipal = Depends(require_scope("system:config"))) -> dict[str, Any]:  # noqa: B008
    """The apps that sign in with Kiboto: names, addresses and issuer; never a secret. Kiboto's own
    sign-in in front of an app (header sign-in, sso-7) is set on that app's sheet, not here."""
    return {"clients": [_client_out(c) for c in sso_clients.all_clients() if c.get("source") != "gate"]}


@router.post("/clients")
def sso_provider_client_add(
    req: ClientIn,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Add an app by hand: its secret is in this answer only (Kiboto keeps its hash)."""
    if not op.enabled():
        return error_response(409, "Turn on sign-in to apps first.", error="sso_off")
    issuer = op.issuer_now()
    if not issuer:
        return error_response(409, "There is no HTTPS address for apps to reach yet.", error="no_issuer")
    try:
        client, secret = sso_clients.add(
            req.name,
            req.app,
            req.redirect_uris,
            issuer,
            post_logout_uris=req.post_logout_uris,
            public=req.public,
            placeholder_email=req.placeholder_email,
            refresh=req.refresh,
            by=p.username,
        )
    except sso_clients.ClientError as e:
        return error_response(400, str(e), error="bad_client")
    op.log("sso.client.added", "success", _actor(p), client_id=client["client_id"], app=client["app"])
    return {"client": _client_out(client), "secret": secret}


_GATE_CLIENT = "Kiboto's sign-in stands in front of this app: turn Tell the app who signed in off on its Who can open sheet."  # fmt: skip


def _client_or_404(client_id: str) -> dict[str, Any] | None:
    return sso_clients.get(client_id)


@router.post("/clients/{client_id}/secret")
def sso_provider_client_rekey(
    client_id: str,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """New secret: the old one stops at once; the new one is in this answer only."""
    client = _client_or_404(client_id)
    if client is None:
        return error_response(404, "No such app.", error="not_found")
    if client.get("public"):
        return error_response(400, "This app has no secret (it uses PKCE).", error="public_client")
    if client.get("source") == "catalog":
        why = "Kiboto keeps this app's secret in the app itself: turn its sign-in off and on again on its Who can open sheet."  # fmt: skip
        return error_response(409, why, error="catalog_client")
    if client.get("source") == "gate":
        return error_response(409, _GATE_CLIENT, error="gate_client")
    secret = sso_clients.new_secret(client_id)
    op.log("sso.client.rekeyed", "success", _actor(p), client_id=client_id, app=client.get("app"))
    return {"client": _client_out(client), "secret": secret}


@router.delete("/clients/{client_id}")
def sso_provider_client_remove(
    client_id: str,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Disconnect: the app is forgotten and every sign-in it was given ends."""
    client = _client_or_404(client_id)
    if client is None:
        return error_response(404, "No such app.", error="not_found")
    if client.get("source") == "gate":
        return error_response(409, _GATE_CLIENT, error="gate_client")
    if client.get("source") == "catalog":  # the app's own settings are put back too (sso-3)
        from backend.services import sso_apps

        found = sso_apps.record_of_client(client_id)
        if found is not None:
            try:
                sso_apps.turn_off(found[0], p.username)
            except sso_apps.AppSsoError as e:
                if e.code != "not_found":
                    return error_response(e.status, str(e), error=e.code)
                # the app is gone: nothing to put back in it, its client goes all the same
                logger.warning("[SSO] %s is not installed any more: its client is removed without it", found[0])
                sso_apps.app_removed(found[0], p.username)
    sso_clients.remove(client_id)
    sso_store.revoke_client(client_id)
    op.log("sso.client.removed", "success", _actor(p), client_id=client_id, app=client.get("app"))
    return {"ok": True}


# --- sso-3: App Center apps (the install sheet's box, an installed app's switch) -----------------


@router.get("/catalog/{app_id}")
def sso_provider_catalog_app(
    app_id: str,
    _p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> dict[str, Any]:
    """Whether the install sheet offers "Sign in with Kiboto" for this catalog app (ticked when it does)."""
    from backend.services import sso_apps

    return {"app_id": app_id, "offered": sso_apps.offered(app_id[:128])}


class AppSsoSwitchIn(BaseModel):
    host: str = Field(default="", max_length=255)  # where the browser reaches this Kiboto


def _installed(name: str) -> str:
    return name if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name or "") else ""


@router.get("/installed/{name}")
def sso_provider_installed(
    name: str,
    _p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Whether an installed app can sign in with Kiboto, and whether it does."""
    from backend.services import sso_apps

    if not _installed(name):
        return error_response(400, "That is not an app's name.", error="bad_name")
    return sso_apps.state(name)


@router.post("/installed/{name}/on")
def sso_provider_installed_on(
    name: str,
    req: AppSsoSwitchIn,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Sign in with Kiboto on an installed app: it restarts with the settings, then is connected
    (pressed again while something did not finish: that part is tried again)."""
    from backend.services import sso_apps

    if not _installed(name):
        return error_response(400, "That is not an app's name.", error="bad_name")
    try:
        return sso_apps.turn_on(name, req.host, p.username)
    except sso_apps.AppSsoError as e:
        return error_response(e.status, str(e), error=e.code)


@router.post("/installed/{name}/off")
def sso_provider_installed_off(
    name: str,
    p: AuthenticatedPrincipal = Depends(require_scope("system:config")),  # noqa: B008
) -> Any:
    """Turns it off: the app's settings are put back as they were (it restarts) and its sign-ins end."""
    from backend.services import sso_apps

    if not _installed(name):
        return error_response(400, "That is not an app's name.", error="bad_name")
    try:
        return sso_apps.turn_off(name, p.username)
    except sso_apps.AppSsoError as e:
        return error_response(e.status, str(e), error=e.code)


# --- sso-2: My account › Apps, and confirming one's e-mail address ------------------------------

EMAIL_CODE_SECS, EMAIL_CODE_TRIES = 15 * 60, 5
EMAIL_SENDS, EMAIL_SEND_WINDOW = 3, 15 * 60.0


def _me(p: AuthenticatedPrincipal) -> dict[str, Any] | None:
    return users_db.get_user_by_id(p.user_id)


@router.get("/me")
def sso_provider_me(p: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:  # noqa: B008
    """My account: the apps the reader signed in to with Kiboto and whether apps are told their e-mail."""
    if not op.enabled():
        return {"enabled": False, "apps": [], "email": {}}
    user = _me(p) or {}
    names = {c["client_id"]: c for c in sso_clients.all_clients()}
    apps = [
        {**a, "name": names[a["client_id"]].get("name", "")}
        for a in sso_store.apps_of(p.user_id)
        if a["client_id"] in names
    ]
    return {"enabled": True, "apps": apps, "email": op.email_state(user)}


@router.delete("/me/apps/{client_id}")
def sso_provider_me_signout(
    client_id: str,
    p: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """Sign out of this app: it can no longer renew the reader's sign-in (its own session may stay open)."""
    client = sso_clients.get(client_id)
    if client is None:
        return error_response(404, "No such app.", error="not_found")
    n = sso_store.revoke_person(p.user_id, client_id)
    op.log("sso.app.signed_out", "success", _actor(p), client_id=client_id, app=client.get("app"), ended=n)
    return {"ok": True}


@router.post("/me/email/send")
def sso_provider_email_send(p: AuthenticatedPrincipal = Depends(get_current_principal)) -> Any:  # noqa: B008
    """Sends a code to the account's e-mail address, so apps may be told it."""
    if not op.enabled():
        return error_response(409, "Turn on sign-in to apps first.", error="sso_off")
    user = _me(p) or {}
    state = op.email_state(user)
    if not state.get("address"):
        return error_response(400, "Add an e-mail address first.", error="no_email")
    if state.get("told"):
        return {"ok": True, "sent": False, "already": True}
    if not state.get("can_send"):
        return error_response(409, "E-mail is not set up on this Kiboto.", error="no_mail")
    if rate_limit.hit(f"sso-email:{p.user_id}", EMAIL_SENDS, EMAIL_SEND_WINDOW):
        return error_response(429, "Too many codes. Wait a few minutes.", error="slow_down")
    if not op.send_email_code(user, EMAIL_CODE_SECS):
        return error_response(502, "The e-mail could not be sent.", error="mail_failed")
    op.log("sso.email.code_sent", "success", _actor(p))
    return {"ok": True, "sent": True}


class EmailCode(BaseModel):
    code: str = Field(min_length=1, max_length=12)


@router.post("/me/email/confirm")
def sso_provider_email_confirm(
    req: EmailCode,
    p: AuthenticatedPrincipal = Depends(get_current_principal),  # noqa: B008
) -> Any:
    """The code from the e-mail: the address is confirmed and apps may be told it."""
    user = _me(p) or {}
    address = str(user.get("email") or "").strip().lower()
    got = sso_store.try_email_code(p.user_id, address, req.code.strip(), EMAIL_CODE_TRIES) if address else "expired"
    if got != "ok":
        op.log("sso.email.confirm", "failure", _actor(p), why=got)
        status = 429 if got == "tries" else 400
        return error_response(status, "That code did not work.", error=f"code_{got}")
    op.log("sso.email.confirm", "success", _actor(p))
    return {"ok": True, "email": op.email_state(_me(p) or {})}
