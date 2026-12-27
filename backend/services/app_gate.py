"""Kiboto's sign-in in front of an app on the internet (per-app access, "Public link").

Off by default: nothing listens until an app is set to "Public link", and the gate of an app stops
when it leaves the internet. Each public app gets its own small web server on a loopback port
(GATE_PORTS), and Tailscale Funnel publishes that server, never the app's own port:

    browser --HTTPS--> Funnel --> gate on 127.0.0.1:<gate port> --> the app on 127.0.0.1:<its port>

Every request needs a gate session first. Without one a page is sent to the sign-in page under
/.kiboto/, which asks for the Kiboto account (and its two-step code) and checks it with Kiboto's own
sign-in (Hooks.sign_in: lockouts, sign-in hours, disabled accounts and the security log all apply).
The gate session only opens this one app; it holds the Kiboto session it came from, so ending that
session (Settings, sessions) or turning the account off closes the app too, within CHECK_EVERY.
Nothing under /.kiboto/ ever reaches the app, and Kiboto's own cookies never do either (the browser
sends cookies for every port of the name, Kiboto's remote access address included).

The same gate also stands at home in front of an app set to "Only through Kiboto's sign-in"
(ADR 0010): then it listens on a port of the home network (HOME_GATE_PORTS) and the firewall sends
the app's own address there, so the sign-in is the only way in from any network:

    browser --http--> the app's address --firewall--> gate on <home gate port> --> 127.0.0.1:<its port>

Header sign-in (sso-7, app_gate_sso.py): for an app with no sign-in of its own the gate also tells
the app who came in (identity_headers: Remote-User, Remote-Name, Remote-Email, Remote-Groups), and at
home it sends a visitor without a session to Kiboto's "Continue as" page instead of its password
form, and takes them back at /.kiboto/back. Whatever the app, a visitor's own identity headers never
reach it (claims_identity), however they are spelled.

This module imports nothing from the rest of Kiboto: what it asks goes through Hooks
(backend/services/app_access.py hands them over), so it is tested on its own.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import errno
import hashlib
import hmac
import html
import logging
import re
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

logger = logging.getLogger("Kiboto.AppGate")

PREFIX = "/.kiboto"
SIGN_IN = f"{PREFIX}/sign-in"
SIGN_OUT = f"{PREFIX}/sign-out"
BACK = f"{PREFIX}/back"  # back from Kiboto's "Continue as" page (header sign-in)
COOKIE_PREFIX = "kiboto_gate_"
GATE_PORTS = {10000: 47110, 443: 47111}  # Funnel port -> the gate's loopback port
HOME_GATE_PORTS = range(47120, 47200)  # the gates at home, one per app set to "Only through Kiboto's sign-in"
CHECK_EVERY = 30.0  # seconds a gate session trusts its Kiboto session before asking again
SESSION_SECS = 12 * 3600
MAX_FORM = 8192
LANGS = ("en", "de", "es", "fr", "zh")
METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "PROPFIND", "PROPPATCH", "MKCOL", "COPY", "MOVE"]
HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "host",
}
PAGE_CSP = "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
FLOW_SECS = 600  # a sign-in on its way through the "Continue as" page
MAX_FLOWS = 512
MAX_HEADER = 256
# headers that say who someone is, to apps that trust a sign-in in front of them: only the gate says
# that, so a visitor's own never reach the app (compared with "_" read as "-": many app servers do so)
IDENTITY_PREFIXES = (
    "remote-",
    "x-remote-",
    "x-forwarded-",
    "x-auth-request-",
    "x-authenticated-",
    "x-authentik-",
    "x-webauth-",
    "x-pomerium-",
    "x-ms-client-principal",
    "x-goog-authenticated-",
    "x-proxy-user",
    "x-user",
    "x-email",
    "x-preferred-username",
    "x-groups",
    "cf-access-",
)


@dataclass
class Target:
    """Where the app answers on this machine. scheme "https": an app that speaks only HTTPS (its own
    certificate isn't checked: the connection never leaves the machine)."""

    port: int
    scheme: str = "http"


@dataclass
class Hooks:
    """What the gate asks Kiboto.

    sign_in(form) -> {"status": "ok", "token", "user"} | {"status": "code", "mfa_token", "passkey_only"}
                     | {"status": "refused", "reason"}; form has username, password, code, mfa_token, ip, agent
    session(kiboto_token) -> the signed-in user ({"id", "username", "scopes", "groups"}) or None; the
                     groups are read again here, so the 30-second recheck sees a removal from a group
    may_open(user, who) -> whether this person may open the app (who: {"mode", "people", "groups"})
    text(key, default, params, lang) -> a sentence in the visitor's language
    continue_start(app, back, state, challenge) -> the address of Kiboto's "Continue as" page for this
                     app ("" when it can't be used here: the gate shows its password form then)
    continue_finish(app, answer, back, verifier) -> {"status": "ok", "token", "user"} | {"status":
                     "refused", "reason"}; answer is what came back ({"code", "iss"})
    """

    sign_in: Callable[[dict[str, str]], dict[str, Any]]
    session: Callable[[str], dict[str, Any] | None]
    revoke: Callable[[str], None]
    may_open: Callable[[dict[str, Any], Any], bool]
    text: Callable[[str, str, dict[str, Any], str], str]
    audit: Callable[[str, str, str], None] = lambda event, detail, actor: None
    private_cookies: tuple[str, ...] = ("kiboto_",)
    continue_start: Callable[[str, str, str, str], str] = lambda app, back, state, challenge: ""
    continue_finish: Callable[[str, dict[str, str], str, str], dict[str, Any]] = lambda app, answer, back, v: {
        "status": "refused",
        "reason": "failed",
    }


class Sessions:
    """Gate sessions, in memory: a restart of Kiboto signs everyone out of the apps."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._all: dict[str, dict[str, Any]] = {}

    def new(self, app: str, kiboto_token: str, user: dict[str, Any]) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            self._all[token] = {
                "app": app,
                "kiboto": kiboto_token,
                "user": user,
                "until": now + SESSION_SECS,
                "checked": now,
            }
        return token

    def get(self, token: str, app: str, who: Any, hooks: Hooks) -> dict[str, Any] | None:
        """The session's user while it is valid for this app; ends it (and its Kiboto session) when not:
        expired, signed out in Kiboto, or no longer among who may open the app."""
        with self._lock:
            s = self._all.get(token or "")
        if not s or s["app"] != app:
            return None
        now = time.time()
        if now > s["until"]:
            self.end(token, hooks)
            return None
        if now - s["checked"] > CHECK_EVERY:
            user = hooks.session(s["kiboto"])
            if not user:
                self.end(token, hooks)
                return None
            s["user"], s["checked"] = user, now
        if not hooks.may_open(s["user"], who):
            self.end(token, hooks)
            return None
        return s["user"]

    def end(self, token: str, hooks: Hooks) -> None:
        with self._lock:
            s = self._all.pop(token or "", None)
        if s:
            hooks.revoke(s["kiboto"])

    def end_app(self, app: str, hooks: Hooks) -> int:
        """Signs everyone out of an app (it left the internet)."""
        with self._lock:
            gone = [t for t, s in self._all.items() if s["app"] == app]
        for token in gone:
            self.end(token, hooks)
        return len(gone)


SESSIONS = Sessions()


class Flows:
    """Sign-ins on their way through Kiboto's "Continue as" page, by their state, for FLOW_SECS and at
    most MAX_FLOWS (the oldest go first): each is taken once, by the browser that started it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._all: OrderedDict[str, dict[str, Any]] = OrderedDict()

    def new(self, app: str, verifier: str, nxt: str, back: str, now: float | None = None) -> str:
        state = secrets.token_urlsafe(24)
        now = time.time() if now is None else now
        with self._lock:
            self._all[state] = {"app": app, "verifier": verifier, "next": nxt, "back": back, "until": now + FLOW_SECS}
            while len(self._all) > MAX_FLOWS:
                self._all.popitem(last=False)
        return state

    def take(self, state: str, app: str, now: float | None = None) -> dict[str, Any] | None:
        now = time.time() if now is None else now
        with self._lock:
            flow = self._all.pop(state or "", None)
        if not flow or flow["app"] != app or now > flow["until"]:
            return None
        return flow


FLOWS = Flows()


def cookie_name(funnel_port: int) -> str:
    return f"{COOKIE_PREFIX}{int(funnel_port)}"


def flow_cookie(funnel_port: int) -> str:
    """The browser's half of a sign-in through the "Continue as" page (only sent to /.kiboto)."""
    return f"{COOKIE_PREFIX}flow_{int(funnel_port)}"


def pkce_pair() -> tuple[str, str]:
    """(verifier, S256 challenge) for one sign-in."""
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def claims_identity(name: str) -> bool:
    """Whether a request header says who someone is (or where they came from), "_" read as "-"."""
    low = name.lower().replace("_", "-")
    return low.startswith(IDENTITY_PREFIXES)


def _header_text(value: Any) -> str:
    """A header value as sent on the wire: no control characters, at most MAX_HEADER characters,
    UTF-8 (carried as latin-1 text, which is how both HTTP clients here send bytes as they are)."""
    text = "".join(ch for ch in str(value or "") if ord(ch) >= 32 and ord(ch) != 127).strip()[:MAX_HEADER]
    return text.encode("utf-8").decode("latin-1")


def identity_headers(user: dict[str, Any]) -> list[tuple[str, str]]:
    """Who signed in, for an app with header sign-in: the account's name, its display name, its e-mail
    address only when an administrator entered it or the person confirmed it, and its one group
    (kiboto-admins for Kiboto's administrators only, never a group of the household's own)."""
    username = _header_text(user.get("username"))
    if not username:
        return []
    out = [("Remote-User", username)]
    for header, key in (("Remote-Name", "name"), ("Remote-Email", "email"), ("Remote-Groups", "role_group")):
        value = _header_text(user.get(key))
        if value:
            out.append((header, value))
    return out


def _unmapped(peer: str) -> str:
    """An IPv4 visitor of a gate listening on both families shows as ::ffff:a.b.c.d."""
    return peer[7:] if peer.lower().startswith("::ffff:") and "." in peer else peer


def client_ip(headers: Any, peer: str) -> str:
    """The visitor's address: Funnel connects from this machine and says who in X-Forwarded-For."""
    peer = _unmapped(peer)
    if peer not in ("127.0.0.1", "::1"):
        return peer
    hops = [h.strip() for h in (headers.get("x-forwarded-for") or "").split(",") if h.strip()]
    for hop in reversed(hops):
        if hop not in ("127.0.0.1", "::1"):
            return hop
    return peer


def language(headers: Any) -> str:
    for part in (headers.get("accept-language") or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"


def safe_next(value: str) -> str:
    """Only a path of this address, never another site or the gate's own pages."""
    value = (value or "/").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value or value.startswith(PREFIX):
        return "/"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return "/"  # browsers drop tabs and line breaks: "/\t/site" would become "//site"
    return value


def same_origin(headers: Any, scheme: str = "") -> bool:
    """A form or WebSocket from another site is refused; a request without Origin is a plain one."""
    origin = headers.get("origin")
    if not origin:
        return True
    host = headers.get("host", "")
    if scheme:
        return origin == f"{scheme}://{host}"
    return origin in (f"https://{host}", f"http://{host}")


def strip_cookies(header: str, private: tuple[str, ...]) -> str:
    """The Cookie header without the gate's or Kiboto's own cookies."""
    keep = []
    for part in (header or "").split(";"):
        name = part.split("=", 1)[0].strip()
        if name and not name.startswith((COOKIE_PREFIX, *private)):
            keep.append(part.strip())
    return "; ".join(keep)


def host_only(cookie: str) -> str:
    """A Set-Cookie without its Domain: an app at its own name may not set cookies for Kiboto's
    name above it."""
    return ";".join(p for p in cookie.split(";") if not p.strip().lower().startswith("domain="))


def raw_path(scope: Any) -> str:
    """The path as the visitor sent it, still percent-encoded, for the app: decoding it first would
    turn an encoded slash into a real one. The gate's own checks use the decoded path."""
    raw = scope.get("raw_path")
    if isinstance(raw, bytes) and raw.startswith(b"/"):
        return raw.decode("latin-1")
    return urllib.parse.quote(scope.get("path") or "/")


def _page(title: str, body: str, status: int = 200, lang: str = "en") -> HTMLResponse:
    """A gate page in `lang` (its <html lang>, so a screen reader reads it in that language, A11-UX-23)."""
    doc = (
        f"<!doctype html><html lang='{html.escape(lang if lang in LANGS else 'en')}'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='robots' content='noindex'><title>{html.escape(title)}</title><style>"
        "body{font-family:system-ui,sans-serif;background:#0f1a24;color:#e8eef3;margin:0;display:flex;"
        "min-height:100vh;align-items:center;justify-content:center;padding:16px;box-sizing:border-box}"
        "main{background:#18283a;border-radius:14px;padding:24px;max-width:360px;width:100%}"
        "h1{font-size:20px;margin:0 0 8px}p{line-height:1.45;margin:0 0 14px}"
        "label{display:block;font-size:14px;margin:10px 0 4px}"
        "input{width:100%;box-sizing:border-box;padding:10px;border-radius:8px;border:1px solid #3a5068;"
        "background:#0f1a24;color:inherit;font-size:16px}"
        "button{margin-top:16px;width:100%;padding:11px;border:0;border-radius:8px;background:#2bb3a3;"
        "color:#06231f;font-size:16px;font-weight:600;cursor:pointer}"
        ".err{background:#4a1f24;border-radius:8px;padding:10px}"
        "a.btn{display:block;box-sizing:border-box;margin-top:16px;width:100%;min-height:44px;padding:12px;border-radius:8px;"
        "background:#2bb3a3;color:#06231f;font-size:16px;font-weight:600;text-decoration:none;text-align:center}"
        "</style></head>"
        f"<body><main>{body}</main></body></html>"
    )
    return HTMLResponse(
        doc,
        status_code=status,
        headers={"Content-Security-Policy": PAGE_CSP, "Cache-Control": "no-store", "X-Frame-Options": "DENY"},
    )


@dataclass
class GateApp:
    """One public app behind the sign-in. target() and who() are read on each request, so a new
    container (an update) or a changed choice applies at once."""

    app: str
    funnel_port: int
    target: Callable[[], Target | None]
    who: Callable[[], Any]
    hooks: Hooks
    sessions: Sessions = field(default_factory=lambda: SESSIONS)
    home: bool = False  # the gate at home: plain http there, https when Tailscale serves it
    by_name: bool = False  # the app's own name on Kiboto's web port (app_names.py): its scheme as reached
    tell: Callable[[], bool] = lambda: False  # header sign-in: the app is told who came in (read each time)
    flows: Flows = field(default_factory=lambda: FLOWS)
    _client: httpx.AsyncClient | None = None

    def scheme(self, request: Any) -> str:
        """How the visitor reached the gate. Through Funnel always https; at home the address's own
        scheme, or https when Tailscale serves the gate from this machine and says so."""
        if not self.home:
            return "https"
        if self.by_name:
            return "https" if request.url.scheme in ("https", "wss") else "http"
        peer = _unmapped(request.client.host if request.client else "")
        forwarded = (request.headers.get("x-forwarded-proto") or "").lower()
        return "https" if peer in ("127.0.0.1", "::1") and forwarded == "https" else "http"

    def t(self, lang: str, key: str, default: str, **params: Any) -> str:
        return self.hooks.text(f"gate.{key}", default, {"app": self.app, **params}, lang)

    # --- the sign-in pages -------------------------------------------------------------------
    def sign_in_page(self, lang: str, nxt: str, error: str = "", mfa_token: str = "", status: int = 200) -> Response:
        e = html.escape
        err = f"<p class='err' role='alert'>{e(error)}</p>" if error else ""
        if mfa_token:
            fields = (
                f"<input type='hidden' name='mfa_token' value='{e(mfa_token)}'>"
                f"<label for='code'>{e(self.t(lang, 'code', 'Code from your authenticator app, or a recovery code'))}</label>"
                "<input id='code' name='code' autocomplete='one-time-code' inputmode='text' required autofocus>"
            )
        else:
            fields = (
                f"<label for='u'>{e(self.t(lang, 'username', 'User name'))}</label>"
                "<input id='u' name='username' autocomplete='username' required autofocus>"
                f"<label for='p'>{e(self.t(lang, 'password', 'Password'))}</label>"
                "<input id='p' name='password' type='password' autocomplete='current-password' required>"
            )
        title = self.t(lang, "title", "Sign in to open {app}")
        body = (
            f"<h1>{e(title)}</h1><p>{e(self.t(lang, 'intro', '{app} is on this Kiboto. Sign in with your Kiboto account to open it.'))}</p>"
            f"{err}<form method='post' action='{SIGN_IN}'><input type='hidden' name='next' value='{e(nxt)}'>"
            f"{fields}<button type='submit'>{e(self.t(lang, 'sign_in', 'Sign in'))}</button></form>"
        )
        return _page(title, body, status, lang)

    def refusal(self, lang: str, reason: str) -> str:
        texts = {
            "wrong": ("wrong", "Wrong user name or password."),
            "wrong_code": ("wrong_code", "That code is not right."),
            "busy": ("busy", "Too many tries. Wait a few minutes and try again."),
            "disabled": ("disabled", "This account is turned off."),
            "hours": ("hours", "This account can't be signed in at this time."),
            "finish_at_home": ("finish_at_home", "Finish setting up your account in Kiboto at home first."),
            "passkey_only": (
                "passkey_only",
                "Your account's second step is a passkey, which this page can't use. Type a recovery code instead.",
            ),
            "not_allowed": ("not_allowed", "Your account may not open {app}. Ask the person who runs this Kiboto."),
        }
        key, default = texts.get(reason, ("failed", "Signing in did not work. Try again in a moment."))
        return self.t(lang, key, default)

    async def form(self, request: Request) -> dict[str, str]:
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_FORM:
                return {}
        parsed = urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
        return {k: (v[0] if v else "") for k, v in parsed.items()}

    async def post_sign_in(self, request: Request) -> Response:
        lang = language(request.headers)
        if not same_origin(request.headers, self.scheme(request)):
            return PlainTextResponse("Refused.", status_code=403)
        f = await self.form(request)
        nxt = safe_next(f.get("next", "/"))
        if not (f.get("username", "").strip() and f.get("password")) and not f.get("mfa_token"):
            return self.sign_in_page(lang, nxt, self.refusal(lang, "wrong"), status=400)
        ip = client_ip(request.headers, request.client.host if request.client else "")
        form = {
            "username": f.get("username", "").strip(),
            "password": f.get("password", ""),
            "code": f.get("code", "").strip(),
            "mfa_token": f.get("mfa_token", ""),
            "ip": ip,
            "agent": request.headers.get("user-agent", ""),
        }
        res = await asyncio.to_thread(self.hooks.sign_in, form)
        form["scheme"] = self.scheme(request)
        return self.after_sign_in(res, lang, nxt, form)

    def after_sign_in(self, res: dict[str, Any], lang: str, nxt: str, form: dict[str, str]) -> Response:
        status = res.get("status")
        if status == "code":
            if res.get("passkey_only"):
                return self.sign_in_page(lang, nxt, self.refusal(lang, "passkey_only"), str(res.get("mfa_token")))
            return self.sign_in_page(lang, nxt, "", str(res.get("mfa_token") or ""))
        if status != "ok":
            reason = str(res.get("reason") or "failed")
            again = form["mfa_token"] if reason == "wrong_code" else ""
            code = 429 if reason == "busy" else 401
            return self.sign_in_page(lang, nxt, self.refusal(lang, reason), again, status=code)
        user = res.get("user") or {}
        if not self.hooks.may_open(user, self.who()):
            self.hooks.revoke(str(res.get("token") or ""))
            return self.sign_in_page(lang, nxt, self.refusal(lang, "not_allowed"), status=403)
        token = self.sessions.new(self.app, str(res.get("token") or ""), user)
        self.hooks.audit("app_gate.sign_in", f"{self.app} from {form['ip']}", str(user.get("username") or ""))
        out = RedirectResponse(nxt, status_code=303)
        secure = form.get("scheme", "https") == "https"
        out.set_cookie(
            cookie_name(self.funnel_port), token, max_age=SESSION_SECS, httponly=True, secure=secure, samesite="lax"
        )
        return out

    async def sign_out_page(self, request: Request) -> Response:
        lang = language(request.headers)
        if request.method == "POST":
            if not same_origin(request.headers, self.scheme(request)):
                return PlainTextResponse("Refused.", status_code=403)
            self.sessions.end(request.cookies.get(cookie_name(self.funnel_port), ""), self.hooks)
            out = (
                self.message_page(lang, self.t(lang, "signed_out", "You are signed out."), "", "again", "/")
                if self.continues()
                else self.sign_in_page(lang, "/", self.t(lang, "signed_out", "You are signed out."))
            )
            secure = self.scheme(request) == "https"
            out.delete_cookie(cookie_name(self.funnel_port), secure=secure, httponly=True, samesite="lax")
            return out
        title = self.t(lang, "sign_out", "Sign out")
        body = (
            f"<h1>{html.escape(title)}</h1><form method='post' action='{SIGN_OUT}'>"
            f"<button type='submit'>{html.escape(title)}</button></form>"
        )
        return _page(title, body, lang=lang)

    async def gate_page(self, request: Request) -> Response:
        if request.url.path == SIGN_OUT:
            return await self.sign_out_page(request)
        if request.url.path == BACK and request.method == "GET":
            return await self.back(request)
        if request.url.path != SIGN_IN:
            return PlainTextResponse("Not found.", status_code=404)
        if request.method == "POST":
            return await self.post_sign_in(request)
        nxt = safe_next(request.query_params.get("next", "/"))
        if request.query_params.get("form") != "1":
            sent = await asyncio.to_thread(self.to_continue, request, nxt)
            if sent is not None:
                return sent
        return self.sign_in_page(language(request.headers), nxt)

    # --- header sign-in: Kiboto's "Continue as" page and the way back -----------------------------
    def continues(self) -> bool:
        """Whether a visitor without a session is sent to Kiboto's "Continue as" page: header sign-in
        at home (in the tailnet and at the app's own name too), never through a public link."""
        return self.home and self.tell()

    def own_address(self, request: Any) -> str:
        """Where the visitor reached the gate (scheme://host[:port]), "" for a Host header that is no
        plain name or address: the "Continue as" page only ever sends people back to one of the app's
        own addresses (continue_start checks this one is), and to the same one they came from."""
        host = (request.headers.get("host") or "").strip().lower()
        ok = re.fullmatch(r"(?:[a-z0-9.-]+|\[[0-9a-f:.]+\])(?::[0-9]{1,5})?", host) is not None
        return f"{self.scheme(request)}://{host}" if ok and host else ""

    def to_continue(self, request: Request, nxt: str) -> Response | None:
        """Sends the visitor to the "Continue as" page with a new sign-in (None: the password form)."""
        if not self.continues():
            return None
        origin = self.own_address(request)
        if not origin:
            return None
        back = origin + BACK
        verifier, challenge = pkce_pair()
        state = self.flows.new(self.app, verifier, nxt, back)
        url = self.hooks.continue_start(self.app, back, state, challenge)
        if not url:
            self.flows.take(state, self.app)
            return None
        out = RedirectResponse(url, status_code=303, headers={"Cache-Control": "no-store"})
        secure = origin.startswith("https://")
        out.set_cookie(
            flow_cookie(self.funnel_port),
            state,
            max_age=FLOW_SECS,
            path=PREFIX,
            httponly=True,
            secure=secure,
            samesite="lax",
        )
        return out

    def message_page(self, lang: str, title: str, text: str, link: str, nxt: str, status: int = 200) -> Response:
        """A short page: what happened, and one way on (sign in again, or with another account)."""
        e = html.escape
        q = urllib.parse.quote(nxt, safe="")
        to, label = {
            "again": (f"{SIGN_IN}?next={q}", self.t(lang, "sign_in_again", "Sign in again")),
            "other": (f"{SIGN_IN}?form=1&next={q}", self.t(lang, "other_account", "Sign in with another account")),
        }[link]
        body = f"<h1>{e(title)}</h1>" + (f"<p>{e(text)}</p>" if text else "")
        body += f"<p><a class='btn' href='{e(to)}'>{e(label)}</a></p>"
        return _page(title, body, status, lang)

    def not_allowed_page(self, lang: str, nxt: str) -> Response:
        return self.message_page(
            lang,
            self.t(lang, "not_allowed_title", "{app} is not open to you"),
            self.refusal(lang, "not_allowed"),
            "other",
            nxt,
            403,
        )

    async def back(self, request: Request) -> Response:
        """Back from the "Continue as" page: only the browser that started this sign-in (its cookie
        holds the state), only at the address it started from, once."""
        lang = language(request.headers)
        q = request.query_params
        state = q.get("state", "")[:128]
        mine = request.cookies.get(flow_cookie(self.funnel_port), "")
        same = bool(state) and bool(mine) and hmac.compare_digest(state.encode(), mine.encode())
        flow = self.flows.take(state, self.app) if same else None
        if flow is None or flow["back"] != self.own_address(request) + BACK:
            return self.forget_flow(self.failed_page(lang, "/"), request)
        if q.get("error"):
            page = self.not_allowed_page(lang, flow["next"]) if q.get("error") == "access_denied" else None
            return self.forget_flow(page or self.failed_page(lang, flow["next"]), request)
        answer = {"code": q.get("code", "")[:512], "iss": q.get("iss", "")[:512]}
        res = await asyncio.to_thread(self.hooks.continue_finish, self.app, answer, flow["back"], flow["verifier"])
        user = res.get("user") or {}
        if res.get("status") != "ok":
            page = self.not_allowed_page(lang, flow["next"]) if res.get("reason") == "not_allowed" else None
            return self.forget_flow(page or self.failed_page(lang, flow["next"]), request)
        if not self.hooks.may_open(user, self.who()):
            self.hooks.revoke(str(res.get("token") or ""))
            return self.forget_flow(self.not_allowed_page(lang, flow["next"]), request)
        token = self.sessions.new(self.app, str(res.get("token") or ""), user)
        ip = client_ip(request.headers, request.client.host if request.client else "")
        self.hooks.audit("app_gate.sign_in", f"{self.app} from {ip} (Continue as)", str(user.get("username") or ""))
        out = RedirectResponse(flow["next"], status_code=303)
        secure = flow["back"].startswith("https://")
        out.set_cookie(
            cookie_name(self.funnel_port), token, max_age=SESSION_SECS, httponly=True, secure=secure, samesite="lax"
        )
        return self.forget_flow(out, request)

    def failed_page(self, lang: str, nxt: str) -> Response:
        return self.message_page(lang, self.t(lang, "title", "Sign in to open {app}"), self.refusal(lang, "failed"), "again", nxt, 400)  # fmt: skip

    def forget_flow(self, out: Response, request: Request) -> Response:
        out.delete_cookie(flow_cookie(self.funnel_port), path=PREFIX, secure=self.scheme(request) == "https", httponly=True, samesite="lax")  # fmt: skip
        return out

    # --- everything else goes to the app, once signed in -------------------------------------
    def user_of(self, cookies: Any) -> dict[str, Any] | None:
        return self.sessions.get(cookies.get(cookie_name(self.funnel_port), ""), self.app, self.who(), self.hooks)

    async def endpoint(self, request: Request) -> Response:
        if request.url.path == PREFIX or request.url.path.startswith(f"{PREFIX}/"):
            return await self.gate_page(request)
        user = self.user_of(request.cookies)
        if not user:
            wants_page = request.method == "GET" and "text/html" in request.headers.get("accept", "")
            if wants_page:
                nxt = request.url.path + (f"?{request.url.query}" if request.url.query else "")
                return RedirectResponse(f"{SIGN_IN}?next={urllib.parse.quote(nxt, safe='')}", status_code=303)
            return PlainTextResponse("Sign in first.", status_code=401, headers={"Cache-Control": "no-store"})
        target = self.target()
        if target is None:
            lang = language(request.headers)
            msg = self.t(lang, "not_running", "{app} is not running right now.")
            return _page(msg, f"<h1>{html.escape(msg)}</h1>", status=502, lang=lang)
        return await self.forward(request, target, user)

    def upstream_headers(
        self, headers: Any, peer: str, scheme: str = "https", user: dict[str, Any] | None = None
    ) -> list[tuple[str, str]]:
        """What the app is sent: the visitor's headers but the hop-by-hop ones, Kiboto's and the gate's
        cookies and anything that says who someone is; then where the visitor came from and, with header
        sign-in, who they are (identity_headers)."""
        out = []
        for k, v in headers.items():
            low = k.lower()
            if low in HOP_BY_HOP or low == "cookie" or claims_identity(low):
                continue
            out.append((k, v))
        cookies = strip_cookies(headers.get("cookie", ""), self.hooks.private_cookies)
        if cookies:
            out.append(("cookie", cookies))
        out += [
            ("host", headers.get("host", "")),
            ("x-forwarded-for", client_ip(headers, peer)),
            ("x-forwarded-proto", scheme),
            ("x-forwarded-host", headers.get("host", "")),
        ]
        if user and self.tell():
            out += identity_headers(user)
        return out

    def response_headers(self, resp: httpx.Response, target: Target) -> list[tuple[bytes, bytes]]:
        origin = f"{target.scheme}://127.0.0.1:{target.port}"
        out = []
        for k, v in resp.headers.multi_items():
            low = k.lower()
            if low in HOP_BY_HOP:
                continue
            if low == "set-cookie" and v.split("=", 1)[0].strip().startswith(
                (COOKIE_PREFIX, *self.hooks.private_cookies)
            ):
                continue  # the app may not set (or wipe) the gate's or Kiboto's cookies
            if low == "location" and v.startswith(origin):
                v = v[len(origin) :] or "/"
            if low == "set-cookie" and self.by_name:
                v = host_only(v)
            out.append((k.encode("latin-1"), v.encode("latin-1")))
        return out

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0), verify=False)
        return self._client

    async def forward(self, request: Request, target: Target, user: dict[str, Any] | None = None) -> Response:
        url = f"{target.scheme}://127.0.0.1:{target.port}{raw_path(request.scope)}"
        if request.url.query:
            url += f"?{request.url.query}"
        peer = request.client.host if request.client else ""
        has_body = "content-length" in request.headers or "transfer-encoding" in request.headers
        client = self.client()
        sent = self.upstream_headers(request.headers, peer, self.scheme(request), user)
        req = client.build_request(
            request.method,
            url,
            headers=[(k.encode("latin-1"), v.encode("latin-1", "replace")) for k, v in sent],  # the bytes as received
            content=request.stream() if has_body else None,
        )
        try:
            resp = await client.send(req, stream=True)
        except httpx.HTTPError:
            lang = language(request.headers)
            msg = self.t(lang, "not_running", "{app} is not running right now.")
            return _page(msg, f"<h1>{html.escape(msg)}</h1>", status=502, lang=lang)

        async def body():
            try:
                async for chunk in resp.aiter_raw():
                    yield chunk
            finally:
                await resp.aclose()

        out = StreamingResponse(body(), status_code=resp.status_code)
        out.raw_headers = self.response_headers(resp, target)
        return out

    async def websocket(self, ws: WebSocket) -> None:
        user = self.user_of(ws.cookies) if same_origin(ws.headers, self.scheme(ws)) else None
        if not user:
            await ws.close(code=4401)
            return
        target = self.target()
        if target is None:
            await ws.close(code=1013)
            return
        peer = ws.client.host if ws.client else ""
        cookies = dict(ws.cookies)
        await bridge(
            ws,
            target,
            self.upstream_headers(ws.headers, peer, self.scheme(ws), user),
            still_allowed=lambda: bool(self.user_of(cookies)),
        )

    def starlette(self) -> Starlette:
        return Starlette(
            routes=[
                Route("/{path:path}", self.endpoint, methods=METHODS),
                WebSocketRoute("/{path:path}", self.websocket),
            ]
        )


async def bridge(
    ws: WebSocket,
    target: Target,
    headers: list[tuple[str, str]],
    still_allowed: Callable[[], bool] | None = None,
) -> None:
    """Carries a WebSocket between the visitor and the app. The connection to the app is opened on a
    socket of its own, so the app sees the visitor's Host header, as it does for pages."""
    from websockets.asyncio.client import connect
    from websockets.exceptions import WebSocketException
    from websockets.typing import Subprotocol

    host = dict((k.lower(), v) for k, v in headers).get("host") or "localhost"
    scheme = "wss" if target.scheme == "https" else "ws"
    path = raw_path(ws.scope) + (f"?{ws.url.query}" if ws.url.query else "")
    protocols = [
        Subprotocol(p.strip()) for p in (ws.headers.get("sec-websocket-protocol") or "").split(",") if p.strip()
    ]
    skip = {"host", "sec-websocket-key", "sec-websocket-version", "sec-websocket-extensions", "sec-websocket-protocol"}
    extra = [(k, v) for k, v in headers if k.lower() not in skip]
    kwargs: dict[str, Any] = {}
    if scheme == "wss":
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        kwargs.update(ssl=ctx, server_hostname="localhost")
    try:
        sock = socket.create_connection(("127.0.0.1", target.port), timeout=5)
        sock.setblocking(False)
        upstream = await connect(
            f"{scheme}://{host}{path}",
            sock=sock,
            additional_headers=extra,
            subprotocols=protocols or None,
            user_agent_header=None,
            max_size=None,
            open_timeout=10,
            **kwargs,
        )
    except (TimeoutError, OSError, WebSocketException):
        await ws.close(code=1011)
        return
    await ws.accept(subprotocol=upstream.subprotocol)
    await _pump(ws, upstream, still_allowed=still_allowed)


async def _pump(ws: WebSocket, upstream: Any, still_allowed: Callable[[], bool] | None = None) -> None:
    from websockets.exceptions import ConnectionClosed

    close_code = [1000]
    visitor_disconnected = False

    async def to_app() -> None:
        nonlocal visitor_disconnected
        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                visitor_disconnected = True
                return
            await upstream.send(msg["bytes"] if msg.get("bytes") is not None else msg.get("text") or "")

    async def to_visitor() -> None:
        async for data in upstream:
            if isinstance(data, bytes):
                await ws.send_bytes(data)
            else:
                await ws.send_text(data)

    async def recheck() -> None:
        assert still_allowed is not None
        while True:
            wait = max(0.05, CHECK_EVERY + 0.05) if CHECK_EVERY > 0 else 0.05
            await asyncio.sleep(wait)
            if not await asyncio.to_thread(still_allowed):
                close_code[0] = 4401
                return

    import anyio

    async def _run_and_stop(coro_fn: Callable[[], Any], scope: anyio.CancelScope) -> None:
        try:
            await coro_fn()
        finally:
            scope.cancel()

    try:
        async with anyio.create_task_group() as tg:
            tg.start_soon(_run_and_stop, to_app, tg.cancel_scope)
            tg.start_soon(_run_and_stop, to_visitor, tg.cancel_scope)
            if still_allowed is not None:
                tg.start_soon(_run_and_stop, recheck, tg.cancel_scope)
    finally:
        with anyio.CancelScope(shield=True):
            with contextlib.suppress(ConnectionClosed, OSError, RuntimeError, WebSocketDisconnect):
                await upstream.close()
            if not visitor_disconnected:
                with contextlib.suppress(RuntimeError, WebSocketDisconnect):
                    await ws.close(code=close_code[0])


def _bound(family: socket.AddressFamily, host: str, port: int) -> socket.socket:
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if family == socket.AF_INET6:
            sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # IPv4 visitors too
        sock.bind((host, port))
        sock.listen(128)
    except OSError:
        sock.close()
        raise
    return sock


def _listen(host: str, port: int) -> socket.socket:
    """A listening socket. "::" is every address of both families (an app's web port reached over
    IPv6 is sent to its gate too), or every IPv4 address where the machine has no IPv6."""
    if host == "::":
        try:
            return _bound(socket.AF_INET6, host, port)
        except OSError as e:
            if e.errno == errno.EADDRINUSE:
                raise
            logger.info("[AppGate] No IPv6 here (%s); the gate listens on IPv4 only", e)
            host = "0.0.0.0"  # noqa: S104 (the home network's way in)
    return _bound(socket.AF_INET6 if ":" in host else socket.AF_INET, host, port)


class Server:
    """Runs one gate on its port in a thread of its own (like the WebDAV front): on loopback for
    Funnel, on every address of the machine for a gate at home."""

    def __init__(self, gate: GateApp, port: int, host: str = "127.0.0.1") -> None:
        self.gate = gate
        self.port = port
        self.host = host
        self._server: Any = None
        self._thread: threading.Thread | None = None

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        """Binds first, so a port in use is an error here, not in the thread."""
        import uvicorn

        from backend.quiet_server import QuietServer

        sock = _listen(self.host, self.port)
        config = uvicorn.Config(
            self.gate.starlette(),
            log_level="warning",
            access_log=False,
            lifespan="off",
            proxy_headers=False,
            ws_max_size=64 * 1024 * 1024,
        )
        self._server = QuietServer(config)  # wakes once a second when idle (hwidle-1)
        self._thread = threading.Thread(
            target=self._server.run, kwargs={"sockets": [sock]}, daemon=True, name=f"app-gate-{self.port}"
        )
        self._thread.start()
        deadline = time.time() + 5
        while not self._server.started and self._thread.is_alive() and time.time() < deadline:
            time.sleep(0.02)
        logger.info("[AppGate] %s behind the sign-in on %s:%s", self.gate.app, self.host, self.port)

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None


class Gates:
    """The running gates, by Funnel port (or, at home, by the gate's own port)."""

    def __init__(self, host: str = "127.0.0.1", port_of: Callable[[int], int] = GATE_PORTS.__getitem__) -> None:
        self._lock = threading.Lock()
        self._by_port: dict[int, Server] = {}
        self.host = host
        self.port_of = port_of

    def running(self, funnel_port: int) -> str:
        """The app whose gate runs for this Funnel port ("" when none)."""
        with self._lock:
            s = self._by_port.get(funnel_port)
        return s.gate.app if s and s.running() else ""

    def ensure(self, gate: GateApp) -> None:
        """Starts the gate for its Funnel port unless that very app's gate runs there already."""
        with self._lock:
            old = self._by_port.get(gate.funnel_port)
            if old and old.running() and old.gate.app == gate.app:
                return
            if old:
                old.stop()
            server = Server(gate, self.port_of(gate.funnel_port), self.host)
            server.start()
            self._by_port[gate.funnel_port] = server

    def stop(self, funnel_port: int) -> None:
        with self._lock:
            s = self._by_port.pop(funnel_port, None)
        if s:
            s.stop()
            s.gate.sessions.end_app(s.gate.app, s.gate.hooks)

    def ports(self) -> list[int]:
        with self._lock:
            return sorted(self._by_port)


GATES = Gates()
HOME_GATES = Gates(host="::", port_of=lambda port: port)  # the home network's way in, IPv4 and IPv6
