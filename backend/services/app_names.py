"""Per-app HTTPS names: an installed web app opened at a name of its own (mkt-q).

Off for every app until an administrator turns it on, on the app's "Who can open" sheet. An app
with a name answers at <name>-<nas>.local at home (the name service announces it, and the
machine's own certificate covers it) and, while HTTPS with Let's Encrypt is on, at
<name>.<that name> too (the certificate then also covers *.<that name>, asked for once).

Nothing new listens. A request reaches the web port as any other; ByName, the outermost layer but
the HTTPS redirect, looks its Host header up in the table kept here (exact match, nothing else) and
hands it to the app's sign-in gate (app_gate.GateApp, the same as at home), so Kiboto's sign-in
always stands in front of the app. A name nobody turned on, or any other Host, goes to Kiboto as
before. Who may come in by the name follows the app's own reach (app_access): from the home
network only, and from Tailscale or NetBird too when the app is open to the private network.

The names are kept by container name in DATA_DIR/app_names.json, held by an app while it is
turned off, and refused when they clash with another app's, the NAS's own names or names kept
for Kiboto."""

from __future__ import annotations

import contextlib
import ipaddress
import re
import threading
import time
from typing import Any

from backend.config import logger
from backend.fsutil import locked_json
from backend.services import app_names_store as store

LABEL = store.LABEL
RESERVED = frozenset(
    {"kiboto", "www", "admin", "api", "app", "apps", "local", "localhost", "mail", "portal", "dav", "login"}
    | {"auth", "sso", "wpad", "isatap", "autodiscover", "ns", "dns", "home", "nas", "router", "gateway"}
)
MESH = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
CACHE_SECS = 10.0
GATE_PORT = 0  # names the gate's cookie; each name is a host of its own, so one name serves all


class AddressError(ValueError):
    """A name that can't be given: the English sentence, a code the page words, the HTTP status."""

    def __init__(self, code: str, text: str, status: int = 400) -> None:
        super().__init__(text)
        self.code = code
        self.status = status


def nas_names() -> list[str]:
    """The names the NAS answers to (its name first), and the machine's own host name."""
    from backend.services import local_tls, nas_name

    out = list(nas_name.answering_names(nas_name.config()))
    with contextlib.suppress(Exception):
        if (single := local_tls._host_label()) and single not in out:
            out.append(single)
    return out


def acme_host() -> str:
    """The Let's Encrypt name while HTTPS at home is on ("" otherwise)."""
    from backend.services import acme_dns

    st = acme_dns.state()
    return str(st.get("hostname") or "").lower().rstrip(".") if st.get("enabled") else ""


def hosts_of(label: str, nas: str, domain: str) -> list[str]:
    """The names an app called `label` answers at."""
    out = [f"{label}-{nas}.local"]
    if domain:
        out.append(f"{label}.{domain}")
    return out


def wanted() -> bool:
    return store.wanted()


def refusal(app: str, label: str, names: dict[str, dict[str, Any]], nas: list[str]) -> AddressError | None:
    """Why `app` may not take `label`, or None."""
    if not LABEL.match(label) or len(f"{label}-{nas[0]}") > 63:
        return AddressError("bad", "Use 1 to 32 small letters, digits or dashes.")
    if label in RESERVED or label in nas or any(f"{label}-{nas[0]}" == n for n in nas):
        return AddressError("reserved", "This name is kept for this Kiboto.")
    if any(other != app and r["name"] == label for other, r in names.items()):
        return AddressError("taken", "Another app has this name.", 409)
    return None


def suggest(app: str) -> str:
    """A first name for the app: its own, cut to what a name may hold."""
    base = re.sub(r"[^a-z0-9-]+", "-", app.lower()).strip("-")[:32].strip("-")
    return base or "app"


def url(host: str, scheme: str, port: int) -> str:
    default = 443 if scheme == "https" else 80
    return f"{scheme}://{host}" + ("" if port == default else f":{port}") + "/"


def view(app: str) -> dict[str, Any]:
    """The app's name, whether it is on, and the addresses it answers at (or would)."""
    from backend.config import SETTINGS
    from backend.tls_names import scheme

    rec = store.read().get(app)
    label = rec["name"] if rec else suggest(app)
    local, *domain = hosts_of(label, nas_names()[0], acme_host())
    urls = [url(local, scheme(), int(SETTINGS.port))]
    urls += [url(d, "https", int(SETTINGS.https_port)) for d in domain]
    return {"name": app, "on": bool(rec and rec["on"]), "label": label, "addresses": urls}


def change(app: str, on: bool, label: str, actor: str = "") -> dict[str, Any]:
    """Turns the app's own name on or off, or gives it another. Refused for Kiboto's own containers,
    for apps without a web page and for names that clash."""
    from backend.services import app_access

    label = (label or "").strip().lower()
    c = app_access.resolve(app)
    if c is None:
        raise AddressError("missing", "This app is not installed.", 404)
    if app_access.is_kiboto(c):
        raise AddressError("kiboto", "Kiboto's own parts keep Kiboto's address.")
    if on and app_access.web_port(c) is None:
        raise AddressError("no_web", "This app has no web page to name.")
    with locked_json(store.path()):
        names = store.read()
        if (why := refusal(app, label, names, nas_names())) is not None:
            raise why
        names[app] = {"name": label, "on": bool(on)}
        store.write(names)
    forget()
    from backend.services import nas_name

    nas_name.ensure_soon()  # the name service announces it (or stops)
    logger.info("[AppNames] %s: %s %s (by %s)", app, label, "on" if on else "off", actor or "?")
    app_access._audit("app_names.change", f"{app}: {label} {'on' if on else 'off'}", actor)
    return view(app)


def app_removed(app: str) -> bool:
    """The app was removed: its name is given back (the name service stops announcing it). True when
    it had one."""
    with locked_json(store.path()):
        names = store.read()
        if names.pop(app, None) is None:
            return False
        store.write(names)
    forget()
    from backend.services import nas_name

    nas_name.ensure_soon()
    logger.info("[AppNames] %s was removed: its name is given back", app)
    return True


# --- the table requests are looked up in --------------------------------------------------------
_lock = threading.Lock()
_table: list[Any] = [0.0, {}]  # [read at, {host: app}]
_gates: dict[str, Any] = {}


def forget() -> None:
    with _lock:
        _table[0] = 0.0


def table(now: float | None = None) -> dict[str, str]:
    """{host name: app} for every name turned on, read again every CACHE_SECS."""
    now = time.monotonic() if now is None else now
    with _lock:
        if _table[0] and now - _table[0] < CACHE_SECS:
            return _table[1]
    found: dict[str, str] = {}
    try:
        names = store.read()
        if any(r["on"] for r in names.values()):
            nas, domain = nas_names()[0], acme_host()
            for app, r in sorted(names.items()):
                for host in hosts_of(r["name"], nas, domain) if r["on"] else ():
                    found.setdefault(host, app)
    except (OSError, ValueError, KeyError, TypeError):
        logger.warning("[AppNames] the names could not be read", exc_info=True)
    with _lock:
        _table[:] = [now, found]
    return found


def host_of(scope: dict[str, Any]) -> str:
    """The request's Host header: lower case, without its port or a final dot."""
    raw = next((v for k, v in scope.get("headers") or () if k == b"host"), b"")
    host = raw.decode("latin-1").strip().lower()
    if re.fullmatch(r"[a-z0-9.-]+(:[0-9]{1,5})?", host) is None:
        return ""
    return host.split(":", 1)[0].rstrip(".")


def may_reach(app: str, address: str, home: Any = None) -> bool:
    """Whether a visitor at `address` may use the app's name: from the home network, and from
    Tailscale or NetBird when the app is open to the private network. Unreadable: no."""
    from backend.services import app_access_store

    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if any(ip in net for net in MESH if net.version == ip.version):
        return app_access_store.in_private_network(app)
    if ip.is_loopback:
        return True
    return any(ip in net for net in (home_nets() if home is None else home) if net.version == ip.version)


_home: list[Any] = [0.0, ()]


def home_nets(now: float | None = None) -> tuple[Any, ...]:
    """The home network's ranges as the firewall knows them (read again every CACHE_SECS)."""
    from backend.services import firewall

    now = time.monotonic() if now is None else now
    if _home[0] and now - _home[0] < CACHE_SECS:
        return _home[1]
    v4, v6 = firewall.home()
    nets = tuple(ipaddress.ip_network(n, strict=False) for n in (*v4, *v6))
    _home[:] = [now, nets]
    return nets


def gate(app: str) -> Any:
    """The app's sign-in gate for its name (made once, read again on every request)."""
    from backend.services import app_access

    with _lock:
        hit = _gates.get(app)
    if hit is None:
        made = app_access.gate_for(app, GATE_PORT, home=True, by_name=True).starlette()
        with _lock:
            hit = _gates.setdefault(app, made)
    return hit


class ByName:
    """Plain ASGI: a request for a name in the table goes to that app's gate; everything else to
    Kiboto. A Host header can only pick an app the table names."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        kind = scope.get("type")
        app = table().get(host_of(scope)) if kind in ("http", "websocket") else None
        if app is None:
            await self.app(scope, receive, send)
            return
        from backend.services import app_gate

        peer = (scope.get("client") or ("", 0))[0]
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope.get("headers") or ()}
        if not may_reach(app, app_gate.client_ip(headers, str(peer))):
            if kind == "websocket":
                await send({"type": "websocket.close", "code": 4403})
                return
            body = b"This app is not open to your network."
            await send(
                {
                    "type": "http.response.start",
                    "status": 403,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"cache-control", b"no-store")],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        await gate(app)(scope, receive, send)
