"""Who can reach each app: home only, the private network, or a public link with Kiboto's sign-in.

Built on what Kiboto already has, nothing new runs until someone picks "Public link":

    home     The default. Kiboto gives the app no address outside the home network, and when
             Kiboto manages the firewall, devices in the private network can't reach its ports
             either (firewall.py drops them; the list is APPS_HOME_FILE, kept here).
    private  Remote access (Tailscale, remote_access.py) serves its web page at
             https://<name>.<tailnet>.ts.net:<port + 10000>/ as it did for every app before, and
             NetBird or Tailscale devices may reach its home address.
    public   Also on the internet through Tailscale Funnel (the share links' mechanism), but
             Funnel publishes Kiboto's sign-in gate for the app (app_gate.py), never the app's own
             port: nobody reaches the app without a Kiboto account. Off until chosen, confirmed in
             the app, and refused for Kiboto itself, for apps without a web page and for apps that
             publish only ports that don't speak HTTP.

Who may open an app, and who may look after it (ADR 0010), is kept with the same choice: the gate
lets in only those people, and backend/services/app_use.py shows each person only their apps.
"Only through Kiboto's sign-in" (off for every app until an admin turns it on) closes the app's own
ports to every network with Kiboto's firewall and sends its address to a gate at home
(app_gate.HOME_GATES), so the sign-in stands in front of it at home too. Offered only where Kiboto
runs the firewall and it is on; apps with clients of their own (TV and phone apps, DLNA) stop
working then, and the page says so. Kiboto's own containers are never restricted.

Header sign-in (sso-7, "headers", off for every app): on top of "Only through Kiboto's sign-in", the
gate tells the app who came in and, at home, sends people to Kiboto's "Continue as" page
(app_gate_sso.py, which hands its functions over in SIGN_IN_KIBOTO when it loads).

The choice is kept by container name (app_access_store.py), and the app's ports are read again from
the running container every time, so an update or a recreate keeps it. An app that stays gone for
an hour loses its choice (and its public address); until then its gate answers "not running" behind
the sign-in. reconcile() runs once a minute (protection_jobs.watch_daemon) and restarts the gates
after Kiboto restarts.
"""

from __future__ import annotations

import socket
import sqlite3
import ssl
import time
from collections.abc import Callable
from typing import Any

from backend import legacy_names
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import app_access_store as store
from backend.services import app_gate, firewall, public_links, tailnet_ports

FUNNEL_PORTS = tailnet_ports.PUBLIC_APP_PORTS  # 10000, then 443 when remote access doesn't use it
MISSING_DROP_SECS = 3600
PROBE_SECS = 1.5
CACHE_SECS = 10.0
# header sign-in (sso-7): app_gate_sso.py puts its functions here when it loads (ready, start, finish,
# check, end, forget); importing it from here would close an import cycle through app_names
SIGN_IN_KIBOTO: dict[str, Callable[..., Any]] = {}
KIBOTO_REF = "sso:"  # a gate session's anchor that is a sign-in at Kiboto's provider, not a Kiboto session
ROLE_GROUPS = {"superadmin": "kiboto-admins", "kid": "kiboto-kids", "guest": "kiboto-guests"}
# ports that never carry a web page: offered for no public link even when they are an app's first port
NOT_WEB_PORTS = frozenset(
    {21, 22, 23, 25, 53, 110, 139, 143, 445, 465, 587, 993, 995, 1194, 1883, 3306, 3389, 5432, 5900, 6379}
    | {8883, 9000, 11211, 25565, 27015, 27017, 51820}
)


class AccessError(ValueError):
    """A choice that can't be made: the English sentence, a code the page words in its language,
    and the HTTP status it answers with."""

    def __init__(self, sentence: str, code: str, status: int = 400, **params: Any) -> None:
        super().__init__(sentence)
        self.code = code
        self.status = status
        self.params = params


# --- the app, read from Docker ------------------------------------------------------------------


def _containers() -> list[dict[str, Any]]:
    from backend.hardware.docker_stats import read_docker_containers

    try:
        return read_docker_containers()
    except (OSError, RuntimeError, ValueError):
        return []


def containers() -> list[dict[str, Any]]:
    """The containers Docker lists now (empty when it does not answer)."""
    return _containers()


def resolve(name: str, containers: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The app's container: by its name, else the container of a stack of that name that has a web
    page (a running one first)."""
    rows = _containers() if containers is None else containers
    for c in rows:
        if c.get("name") == name:
            return c
    members = [c for c in rows if c.get("stack") == name]
    members.sort(key=lambda c: (not c.get("primary_port"), c.get("state") != "running", str(c.get("name"))))
    return members[0] if members else None


def host_ports(c: dict[str, Any], proto: str | None = None) -> list[int]:
    """The ports the app publishes on the host's addresses (not on loopback only)."""
    out = set()
    for p in c.get("ports") or []:
        if not p.get("public_port") or str(p.get("ip") or "") in ("127.0.0.1", "::1"):
            continue
        if proto is None or str(p.get("type") or "tcp") == proto:
            out.add(int(p["public_port"]))
    return sorted(out)


def web_port(c: dict[str, Any]) -> int | None:
    """The port of the app's web page: the one Apps opens, when it is a TCP port that may carry one."""
    tcp = host_ports(c, "tcp")
    port = c.get("primary_port")
    if isinstance(port, int) and port in tcp and port not in NOT_WEB_PORTS:
        return port
    return next((p for p in tcp if p not in NOT_WEB_PORTS), None)


def is_kiboto(c: dict[str, Any]) -> bool:
    name = str(c.get("name") or "").lower()
    return bool(c.get("kiboto_own")) or legacy_names.is_app_container(name) or name.startswith("kiboto")


def probe(port: int) -> str | None:
    """Whether the port answers HTTP ("http"), HTTP inside TLS ("https"), or neither (None)."""
    request = b"HEAD / HTTP/1.0\r\nHost: localhost\r\n\r\n"
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PROBE_SECS) as s:
            s.sendall(request)
            if s.recv(5) == b"HTTP/":
                return "http"
    except OSError:
        return None
    ctx = ssl.create_default_context()
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2  # never TLS 1.0 or 1.1, whatever the system's OpenSSL allows
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=PROBE_SECS) as raw:
            with ctx.wrap_socket(raw, server_hostname="localhost") as s:
                s.sendall(request)
                return "https" if s.recv(5) == b"HTTP/" else None
    except (OSError, ssl.SSLError):
        return None


def on_host_network() -> bool:
    """Whether Kiboto shares the host's network, so the app's port and Funnel's target are on its
    127.0.0.1. Natively always; in a container only with network_mode: host."""
    from backend import runtime
    from backend.services.container_mutator import docker_request

    if runtime.native():
        return True
    for ref in runtime.own_container_refs():
        try:
            code, body = docker_request("GET", f"/containers/{ref}/json")
        except (OSError, RuntimeError):
            return False
        if code == 200 and isinstance(body, dict):
            return str((body.get("HostConfig") or {}).get("NetworkMode") or "") == "host"
    return False


# --- the gate's questions to Kiboto ---------------------------------------------------------------


def _own_port() -> int:
    from backend import settings

    return int(settings.current("port") or 8082)


def read_login(status: int, doc: dict[str, Any]) -> dict[str, Any]:
    """Kiboto's sign-in answer in the gate's words (app_gate.Hooks.sign_in)."""
    if status == 200 and doc.get("status") == "mfa_required":
        return {"status": "code", "mfa_token": str(doc.get("mfa_token") or ""), "passkey_only": not doc.get("code")}
    if status == 200 and doc.get("token"):
        user = doc.get("user") or {}
        if doc.get("must_change_password") or doc.get("mfa_setup_required"):
            _revoke(str(doc["token"]))
            return {"status": "refused", "reason": "finish_at_home"}
        return {"status": "ok", "token": str(doc["token"]), "user": person(user)}
    error = str(doc.get("error") or "")
    reasons = {
        "outside_signin_hours": "hours",
        "account_disabled": "disabled",
        "invalid_mfa_code": "wrong_code",
        "invalid_mfa_token": "wrong_code",
        "invalid_credentials": "wrong",
    }
    if status == 429:
        return {"status": "refused", "reason": "busy"}
    return {"status": "refused", "reason": reasons.get(error, "failed")}


def sign_in(form: dict[str, str]) -> dict[str, Any]:
    """Asks Kiboto's own sign-in on this machine, with the visitor's address, so its lockouts,
    sign-in hours, two-step codes, directory accounts and security log all apply as at home."""
    import httpx

    if form.get("mfa_token"):
        code = form.get("code", "")
        body: dict[str, Any] = {"password": "", "mfa_token": form["mfa_token"], "mfa_code": code, "recovery_code": code}
    else:
        body = {"username": form.get("username", ""), "password": form.get("password", ""), "remember_me": False}
    headers = {"X-Forwarded-For": form.get("ip", ""), "User-Agent": (form.get("agent") or "")[:300]}
    try:
        r = httpx.post(f"http://127.0.0.1:{_own_port()}/api/auth/login", json=body, headers=headers, timeout=30)
        doc = r.json()
    except (httpx.HTTPError, ValueError):
        logger.warning("[AppAccess] Kiboto's sign-in did not answer the app gate", exc_info=True)
        return {"status": "refused", "reason": "failed"}
    return read_login(r.status_code, doc if isinstance(doc, dict) else {})


def person(user: dict[str, Any]) -> dict[str, Any]:
    """The signed-in person as the gate keeps them: id, name, rights, and the groups they are in now
    (read at the sign-in and at every recheck, so a removal from a group is seen within 30 s), and
    what header sign-in tells an app (shown)."""
    from backend.services import people_groups

    username = str(user.get("username") or "")
    out = {
        "id": str(user.get("id") or user.get("user_id") or ""),
        "username": username,
        "scopes": list(user.get("scopes") or []),
        "role": str(user.get("role_id") or user.get("role") or ""),
        "groups": people_groups.groups_of(username),
    }
    return {**out, **shown(out["id"], out["role"])}


def role_group(role: str) -> str:
    """The one group header sign-in tells an app: kiboto-admins for Kiboto's administrators only (as
    Kiboto's sign-in for apps does), "" for a helper, who is never let in."""
    from backend import helper_access

    if role == helper_access.ROLE:
        return ""
    return ROLE_GROUPS.get(role, "kiboto-adults")


def shown(user_id: str, role: str) -> dict[str, str]:
    """The display name, the e-mail address only when an administrator entered it or the person
    confirmed it with a code (the 20 Dec answer: only confirmed e-mails), and the role's group."""
    from backend.services import sso_store
    from backend.users_db import get_user_by_id

    out = {"name": "", "email": "", "role_group": role_group(role)}
    try:
        full = get_user_by_id(user_id) if user_id else None
        rec = sso_store.email_record(user_id) if full else {}
    except (OSError, sqlite3.Error):
        return out
    email = str((full or {}).get("email") or "").strip().lower()
    out["name"] = str((full or {}).get("display_name") or (full or {}).get("username") or "")
    if email and rec.get("email") == email and rec.get("how") in ("admin", "confirmed"):
        out["email"] = email
    return out


def _kiboto(name: str, default: Any, *args: Any) -> Any:
    """Header sign-in's own function `name` (SIGN_IN_KIBOTO), or `default` before it is there."""
    fn = SIGN_IN_KIBOTO.get(name)
    return fn(*args) if fn else default


def _session_user(token: str) -> dict[str, Any] | None:
    from backend.auth import get_current_session, is_person_session

    if token.startswith(KIBOTO_REF):  # "Continue as": the sign-in at Kiboto's provider decides
        return _kiboto("check", None, token)
    sess = get_current_session(token)
    if sess is None or not is_person_session(sess):  # not a token, a ticket or the system (OS9-10)
        return None
    return person(sess)


def _revoke(token: str) -> None:
    from backend.auth import revoke_session

    if token.startswith(KIBOTO_REF):
        _kiboto("end", None, token)  # only this app's sign-in ends, never the person's Kiboto session
        return
    revoke_session(token)


def is_admin(scopes: list[str]) -> bool:
    from backend.auth import has_scope

    return has_scope(list(scopes or []), "system:config")


def runs_apps(scopes: list[str]) -> bool:
    """Administrators, and those who manage every app (the Apps window): all apps are theirs."""
    from backend.auth import has_scope

    return is_admin(scopes) or has_scope(list(scopes or []), "containers:manage")


def picked(user: dict[str, Any], team: dict[str, Any]) -> bool:
    """Whether the person is among the people or in one of the groups picked."""
    people, groups = team.get("people") or [], team.get("groups") or []
    return str(user.get("id") or "") in people or bool(set(user.get("groups") or []) & set(groups))


# accounts a public link lets in from outside only when they are picked by name (not through
# "everyone with an account", nor through a group)
NAMED_ONLY_OUTSIDE = ("kid", "guest")


def _named(user: dict[str, Any], who: Any, w: dict[str, Any]) -> bool:
    """Whether the person is picked by name: among the people who may open it or look after it."""
    me = str(user.get("id") or "")
    team = store.clean_team(who.get("look_after")) if isinstance(who, dict) else {}
    return bool(me) and (me in (w["people"] if w["mode"] == "some" else []) or me in (team.get("people") or []))


def may_open(user: dict[str, Any], who: Any) -> bool:
    """Administrators always; then everyone with an account, or only the people and groups picked
    to open it or to look after it (who["look_after"], ADR 0010). Through a public link
    (who["outside"], set by the Funnel gate), "everyone with an account" means adult accounts:
    kids and guests get in from outside only when they are picked by name."""
    w = store.clean_who(who)
    if runs_apps(user.get("scopes") or []):
        return True
    if isinstance(who, dict) and who.get("outside") and str(user.get("role") or "") in NAMED_ONLY_OUTSIDE:
        return _named(user, who, w)
    if w["mode"] == "everyone":
        return True
    if isinstance(who, dict) and picked(user, store.clean_team(who.get("look_after"))):
        return True
    return w["mode"] == "some" and picked(user, w)


def _text(key: str, default: str, params: dict[str, Any], lang: str) -> str:
    from backend import i18n

    return i18n.t(key, default, params, lang)


def _audit(event: str, detail: str, actor: str) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details={"what": detail})
    except (OSError, ValueError, TypeError, sqlite3.Error):
        logger.debug("[AppAccess] could not write the security log", exc_info=True)


def hooks() -> app_gate.Hooks:
    return app_gate.Hooks(
        sign_in=sign_in,
        session=_session_user,
        revoke=_revoke,
        may_open=may_open,
        text=_text,
        audit=_audit,
        private_cookies=("kiboto_", legacy_names.OLD_SESSION_COOKIE),
        continue_start=lambda app, back, state, challenge: str(_kiboto("start", "", app, back, state, challenge)),
        continue_finish=lambda app, answer, back, verifier: _kiboto(
            "finish", {"status": "refused", "reason": "failed"}, app, answer, back, verifier
        ),
    )


_TARGETS: dict[str, tuple[float, app_gate.Target | None]] = {}
_WHO: dict[str, tuple[float, dict[str, Any]]] = {}


def target(name: str) -> app_gate.Target | None:
    """Where the gate finds the app now (read again every CACHE_SECS: an update changes the
    container, not the name); None while it doesn't run."""
    hit = _TARGETS.get(name)
    if hit and time.time() - hit[0] < CACHE_SECS:
        return hit[1]
    c = resolve(name)
    rec = store.record(name)
    port = app_port(c, rec) if c and c.get("state") == "running" else None
    found = app_gate.Target(port, str(rec.get("scheme") or "http")) if port else None
    _TARGETS[name] = (time.time(), found)
    return found


def app_port(c: dict[str, Any], rec: dict[str, Any]) -> int | None:
    """The port the gate forwards to: the one picked on the "Apps from anywhere" card while the app
    still publishes it, else its web page's."""
    chosen = rec.get("port")
    if isinstance(chosen, int) and chosen in host_ports(c, "tcp") and chosen not in NOT_WEB_PORTS:
        return chosen
    return web_port(c)


def who(name: str) -> dict[str, Any]:
    hit = _WHO.get(name)
    if hit and time.time() - hit[0] < CACHE_SECS / 2:
        return hit[1]
    rec = store.record(name)
    value = {**rec["who"], "look_after": rec["look_after"], "headers": rec["headers"]}
    _WHO[name] = (time.time(), value)
    return value


def gate_for(name: str, funnel_port: int, home: bool = False, by_name: bool = False) -> app_gate.GateApp:
    """The gate of an app: on a Funnel port, (home) on its own port at home, or (by_name) at its own
    name on Kiboto's web port."""
    return app_gate.GateApp(
        app=name,
        funnel_port=funnel_port,
        target=lambda: target(name),
        who=lambda: {**who(name), "outside": not home},  # a Funnel gate: kids and guests by name only
        hooks=hooks(),
        home=home,
        by_name=by_name,
        tell=lambda: bool(who(name).get("headers")),  # header sign-in (sso-7)
    )


# --- Tailscale: the private network's addresses and Funnel ---------------------------------------


def _remote() -> dict[str, Any]:
    from backend.services import remote_access

    try:
        return remote_access.status()
    except (OSError, RuntimeError, ValueError):
        return {"state": "NotInstalled"}


def _netbird() -> dict[str, Any]:
    from backend.services import netbird

    try:
        return netbird.status()
    except (netbird.NetbirdError, OSError, RuntimeError):
        return {"state": "NotInstalled"}


def sync_tailnet() -> str:
    """Serves the apps that may be reached in the private network at their HTTPS addresses, and
    stops serving the others, when remote access is set up (Kiboto has its HTTPS address there).
    Returns an approval link Tailscale asked for, or ""."""
    from backend.services import remote_access

    st = _remote()
    kiboto = str((st.get("addresses") or {}).get("kiboto") or "")
    if st.get("state") != "Running" or not st.get("https") or not kiboto.startswith("https://"):
        return ""
    try:
        return str(remote_access.publish().get("approval_url") or "")
    except remote_access.RemoteAccessError as e:
        logger.warning("[AppAccess] the private network's addresses were not updated: %s", e)
        return ""


def _funnel_doc() -> tuple[str, dict[str, Any], dict[str, Any]]:
    """The NAS's Tailscale name, what Tailscale serves by host:port, and which of those Funnel opens."""
    dns = public_links.dns_name()
    if not dns:
        return "", {}, {}
    code, out = public_links.tailscale(["funnel", "status", "--json"], timeout=4.0)
    doc = tailnet_ports.parse_funnel_status(out) if code == 0 else None
    return dns, (doc or {}).get("Web") or {}, (doc or {}).get("AllowFunnel") or {}


funnel_doc = _funnel_doc  # the "Apps from anywhere" card reads the same (app_access_card.py)


def docker_answers() -> bool:
    """Whether Docker listed any container just now (no answer and no apps look the same)."""
    return bool(_containers())


def remote_state() -> str:
    """Tailscale's state: Running, Stopped, NeedsLogin, NotInstalled…"""
    return str(_remote().get("state") or "")


def _direct_ports(name: str) -> list[int]:
    """Funnel ports on which the older "apps on the internet" card put this app without a sign-in."""
    from backend.services import public_apps

    return sorted(p for p, e in public_apps.records().items() if e.get("name") == name)


def taken_funnel_ports(name: str, web: dict[str, Any], dns: str) -> set[int]:
    """Funnel ports another app uses (gated or the older way), or Tailscale serves for something
    else. This app's own ports count as free: moving it behind the sign-in keeps its address."""
    from backend.services import public_apps

    own = set(_direct_ports(name))
    taken = {int(p) for p in public_apps.recorded_ports()} - own
    for other, rec in store.records().items():
        if other != name and rec["mode"] == "public" and rec.get("funnel_port"):
            taken.add(int(rec["funnel_port"]))
    mine = store.record(name).get("funnel_port")
    for p in FUNNEL_PORTS:
        if f"{dns}:{p}" in web and p != mine and p not in own:
            taken.add(p)  # remote access (443), or anything else Tailscale serves there
    return taken


def public_url(dns: str, funnel_port: int) -> str:
    return f"https://{dns}/" if funnel_port == 443 else f"https://{dns}:{funnel_port}/"


def funnel_on(name: str, funnel_port: int) -> str:
    """Publishes the app's gate on its Funnel port; returns Tailscale's approval link or ""."""
    gate_port = app_gate.GATE_PORTS[funnel_port]
    code, out = public_links.tailscale(
        ["funnel", "--bg", "--yes", f"--https={funnel_port}", f"http://127.0.0.1:{gate_port}"], timeout=15.0
    )
    approval = public_links.APPROVAL.search(out or "")
    if code != 0 and not approval:
        detail = (out or "no answer").strip()[:300]
        raise AccessError(f"Tailscale refused: {detail}", "tailscale_refused", detail=detail)
    if approval:
        logger.info("[AppAccess] %s waits for the tailnet's owner to allow Funnel", name)
        return approval.group(0)
    logger.warning("[AppAccess] %s is on the internet behind Kiboto's sign-in on :%s", name, funnel_port)
    return ""


def funnel_off(name: str, funnel_port: int) -> None:
    public_links.tailscale(["funnel", f"--https={funnel_port}", "off"], timeout=15.0)
    app_gate.GATES.stop(funnel_port)
    logger.info("[AppAccess] %s is off the internet (:%s)", name, funnel_port)


# --- the firewall ----------------------------------------------------------------------------------


def home_only_ports(containers: list[dict[str, Any]]) -> list[int]:
    """The host ports of the apps set to "home": devices in the private network may not reach them."""
    ports: set[int] = set()
    for c in containers:
        if not is_kiboto(c) and store.mode_of(str(c.get("name") or "")) == "home":
            ports.update(host_ports(c))
    return sorted(ports)


def sign_in_only_rules(containers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """For each app set to "Only through Kiboto's sign-in": its web port, the gate at home that its
    address goes to, every host port it publishes, which the firewall closes to every network, and
    its container's own addresses, which the firewall closes the same way. The ports kept when it was
    turned on count too, so a stopped app (Docker lists no ports for it) is still closed the moment
    it starts. Kiboto's own containers never."""
    gated = [(n, r) for n, r in sorted(store.records().items()) if r["sign_in_only"] and r["gate_port"]]
    now = _addresses_now() if gated else {}
    out = []
    for name, rec in gated:
        c = resolve(name, containers)
        if c and is_kiboto(c):
            continue
        kept = [p for p in rec.get("closed_ports") or [] if isinstance(p, int) and 0 < p < 65536]
        web = (app_port(c, rec) if c else None) or rec.get("web_port")
        ports = sorted(set(kept) | set(host_ports(c) if c else []))
        if not isinstance(web, int) or not ports:
            continue
        row: dict[str, Any] = {"name": name, "web": web, "gate": int(rec["gate_port"]), "ports": ports}
        addresses = _kept_addresses(name) if now is None else now.get(str((c or {}).get("full_id") or ""), [])
        if addresses:
            row["addresses"] = addresses
        out.append(row)
    return out


def _addresses_now() -> dict[str, list[str]] | None:
    """{container id: its addresses on its Docker networks} for the running containers, read from
    Docker now (a container started again may have been given another one); None when Docker did
    not answer."""
    from backend import docker_client

    try:
        status, rows = docker_client.request("GET", "/containers/json", timeout=5.0)
    except (docker_client.DockerError, OSError, ValueError):
        return None
    if status != 200 or not isinstance(rows, list):
        return None
    out: dict[str, list[str]] = {}
    for c in rows:
        nets = ((c.get("NetworkSettings") or {}).get("Networks") or {}) if isinstance(c, dict) else {}
        found = {
            str(cfg[key])
            for cfg in (nets.values() if isinstance(nets, dict) else [])
            if isinstance(cfg, dict)
            for key in ("IPAddress", "GlobalIPv6Address")
            if cfg.get(key)
        }
        if found:
            out[str(c.get("Id") or "")] = sorted(found)
    return out


def _kept_addresses(name: str) -> list[str]:
    """The addresses the firewall closes for this app now: Docker not answering says nothing about
    them, so they stay closed."""
    data = read_json(firewall.APPS_HOME_FILE, {})
    rows = data.get("sign_in_only") if isinstance(data, dict) else None
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and r.get("name") == name and isinstance(r.get("addresses"), list):
            return [str(a) for a in r["addresses"]]
    return []


def sync_firewall(containers: list[dict[str, Any]] | None = None) -> bool:
    """Keeps firewall.APPS_HOME_FILE current and loads the rules again when it changed (only where
    Kiboto manages the firewall and it is on). True when the list changed."""
    rows = _containers() if containers is None else containers
    want: dict[str, Any] = {"ports": home_only_ports(rows)}
    gated = sign_in_only_rules(rows)
    if gated:
        want["sign_in_only"] = gated
    with locked_json(firewall.APPS_HOME_FILE):
        old = read_json(firewall.APPS_HOME_FILE, {})
        if isinstance(old, dict) and {k: old.get(k) for k in ("ports", "sign_in_only") if k in old} == want:
            return False
        atomic_write_json(firewall.APPS_HOME_FILE, want)
    try:
        firewall.keep_current()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[AppAccess] the firewall rules were not loaded again: %s", e)
    return True


def firewall_enforcing() -> bool:
    """Whether Kiboto runs the firewall here and it is on: only then can it close an app's ports."""
    return _firewall_view()["enforcing"]


def _firewall_view() -> dict[str, bool]:
    st = firewall.state()
    enforcing = bool(st["enabled"]) and firewall.capability()[0]
    return {"enforcing": enforcing, "apps_open": enforcing and bool(st["outside"].get("apps"))}


# --- what the dialog shows -----------------------------------------------------------------------


def ensure_migrated(containers: list[dict[str, Any]] | None = None) -> None:
    """Once: where the private network is connected, the apps there keep being reachable from it."""
    if store.migrated():
        return
    mesh = _remote().get("state") == "Running" or _netbird().get("state") == "Connected"
    rows = _containers() if containers is None and mesh else (containers or [])
    if mesh and not rows:
        return  # Docker did not answer: look again next time
    names = [str(c["name"]) for c in rows if c.get("name") and not is_kiboto(c) and host_ports(c)] if mesh else []
    kept = store.migrate(names)
    if kept:
        logger.info("[AppAccess] %d apps stay reachable from the private network", len(kept))


def _private_url(name: str, port: int | None, remote: dict[str, Any], nb: dict[str, Any]) -> str:
    if not port:
        return ""
    for a in (remote.get("addresses") or {}).get("apps") or []:
        if a.get("name") == name:
            return str(a.get("url") or "")
    if remote.get("state") == "Running":
        host = remote.get("name") or ((remote.get("ips") or [""])[0])
        if host:
            return f"http://{host}:{port}/"
    if nb.get("state") == "Connected" and nb.get("ip"):
        return f"http://{nb['ip']}:{port}/"
    return ""


def public_refusal(
    name: str, c: dict[str, Any], remote: dict[str, Any], port: int | None = None
) -> tuple[AccessError | None, str]:
    """Why the app can't get a public link now (None when it can), and how its port answers."""
    port = port or app_port(c, store.record(name))
    if is_kiboto(c):
        return AccessError("Kiboto's own parts never go on the internet.", "kiboto_itself"), ""
    if not port:
        return AccessError("This app has no web page Kiboto can put a sign-in in front of.", "no_web_page"), ""
    if remote.get("state") != "Running":
        return AccessError("Connect Tailscale under Away from home first.", "no_tailscale"), ""
    ready = public_links.funnel_readiness()
    if ready.get("headscale"):
        return AccessError("Public links need Tailscale's own servers; Headscale has no Funnel.", "headscale"), ""
    if not ready.get("ready"):
        return AccessError(
            "Tailscale needs two steps from your tailnet's owner first: HTTPS certificates and Funnel for this Kiboto.",
            "funnel_not_ready",
            dns_url=ready.get("dns_url", ""),
            approve_url=ready.get("approve_url", ""),
        ), ""
    if not on_host_network():
        return AccessError("Kiboto must run on the host's network to stand in front of an app.", "not_host_network"), ""
    dns, web, _allow = _funnel_doc()
    if not [p for p in FUNNEL_PORTS if p not in taken_funnel_ports(name, web, dns)]:
        return AccessError("Both public ports are in use. Take another app off the internet first.", "no_free_port"), ""
    if c.get("state") != "running":
        return AccessError("Start the app first.", "not_running"), ""
    scheme = probe(port)
    if not scheme:
        return AccessError(f"Port {port} does not answer like a web page.", "not_http", port=port), ""
    return None, scheme


def _problems(name: str, c: dict[str, Any], rec: dict[str, Any], remote: dict[str, Any], nb: dict[str, Any]) -> list:
    out: list[dict[str, Any]] = []
    mesh = remote.get("state") == "Running" or nb.get("state") == "Connected"
    fw = _firewall_view()
    mode = rec["mode"]
    if mode == "home" and mesh and not fw["enforcing"]:
        out.append(
            {
                "code": "home_not_enforced",
                "detail": "Devices in your private network can still reach it at its home address while Kiboto's firewall is off.",
            }
        )
    if mode == "private" and not mesh:
        out.append({"code": "no_private_network", "detail": "Connect Tailscale or NetBird under Away from home first."})
    if fw["apps_open"]:
        out.append(
            {
                "code": "apps_open_outside",
                "detail": "The firewall lets every app in from outside, so this app is reachable from outside too.",
            }
        )
    direct = _direct_ports(name)
    if direct:
        out.append(
            {
                "code": "public_without_sign_in",
                "detail": "It is on the internet without Kiboto's sign-in.",
                "ports": direct,
            }
        )
    if mode == "public":
        out += _public_problems(name, c, rec)
    return out + _sign_in_only_problems(name, rec, fw)


def _sign_in_only_problems(name: str, rec: dict[str, Any], fw: dict[str, bool]) -> list[dict[str, Any]]:
    if not rec["sign_in_only"]:
        return []
    out: list[dict[str, Any]] = []
    if not fw["enforcing"]:
        out.append(
            {
                "code": "sign_in_only_not_enforced",
                "detail": "Kiboto's firewall is off, so the app's own address still lets everyone at home in.",
            }
        )
    if rec["gate_port"] and app_gate.HOME_GATES.running(int(rec["gate_port"])) != name:
        out.append({"code": "home_gate_down", "detail": "Kiboto's sign-in at home is not running for this app."})
    if rec["headers"] and not fw["enforcing"]:
        out.append(
            {
                "code": "headers_not_enforced",
                "detail": "Kiboto's firewall is off, so anyone at home can reach the app directly and claim to be someone.",
                "level": "error",
            }
        )
    return out


def _public_problems(name: str, c: dict[str, Any], rec: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    fp = int(rec.get("funnel_port") or 0)
    if c.get("state") != "running":
        out.append({"code": "not_running", "detail": "The app is not running; its link shows that after the sign-in."})
    if rec.get("approval_url"):
        out.append(
            {
                "code": "approve",
                "detail": "Tailscale asks your tailnet's owner to allow Funnel.",
                "url": rec["approval_url"],
            }
        )
    if fp and app_gate.GATES.running(fp) != name:
        out.append(
            {"code": "gate_down", "detail": "Kiboto's sign-in for this app is not running; the link doesn't open."}
        )
    dns, _web, allow = _funnel_doc()
    if fp and dns and not allow.get(f"{dns}:{fp}"):
        out.append({"code": "funnel_off", "detail": "Tailscale does not publish the link right now."})
    return out


def candidates() -> dict[str, list[dict[str, Any]]]:
    """The people and groups the dialog can pick from. Administrators are listed as such: they may
    always open a public app, so there is nothing to pick for them."""
    from backend.services import people_groups
    from backend.users_db import get_user_by_id, list_users

    people = []
    for u in list_users():
        if u.get("status") != "active":
            continue
        full = get_user_by_id(str(u["id"])) or {}
        people.append(
            {
                "id": str(u["id"]),
                "username": u.get("username", ""),
                "name": u.get("display_name") or u.get("username", ""),
                "admin": is_admin(full.get("scopes") or []),
            }
        )
    groups = [{"id": g, "name": g, "members": len(m)} for g, m in people_groups.list_groups().items()]
    return {"people": people, "groups": groups}


def view(name: str, with_people: bool = False) -> dict[str, Any]:
    """GET /api/docker/apps/{name}/access; `with_people`: the caller may read the people list."""
    c = resolve(name)
    if not c:
        raise AccessError("There is no app of that name here.", "not_found", 404)
    ensure_migrated()
    key = str(c["name"])
    rec = store.record(key)
    port = app_port(c, rec)
    remote, nb = _remote(), _netbird()
    dns = public_links.dns_name() if remote.get("state") == "Running" else ""
    fp = int(rec.get("funnel_port") or 0)
    urls = {
        "home": f"http://[HOST]:{port}/" if port else "",
        "private": _private_url(key, port, remote, nb),
        "public": public_url(dns, fp) if rec["mode"] == "public" and dns and fp else "",
    }
    refused, _scheme = public_refusal(key, c, remote) if rec["mode"] != "public" else (None, "")
    mesh = remote.get("state") == "Running" or nb.get("state") == "Connected"
    closed = None if rec["sign_in_only"] else sign_in_only_refusal(c, rec)
    return {
        "name": key,
        "mode": rec["mode"],
        "who": rec["who"],
        "look_after": rec["look_after"],
        "sign_in_only": rec["sign_in_only"],
        "headers": rec["headers"],
        "continue_as": bool(_kiboto("ready", False)),
        "gate_port": rec["gate_port"] if rec["sign_in_only"] else None,
        "url": urls[rec["mode"]],
        "urls": urls,
        "sign_in_required": rec["mode"] == "public" and not _direct_ports(key),
        "problems": _problems(key, c, rec, remote, nb),
        "choices": {
            "home": {"ok": True},
            "private": {"ok": mesh, "why": "" if mesh else "no_private_network"},
            "public": {
                "ok": refused is None,
                "why": refused.code if refused else "",
                **(refused.params if refused else {}),
            },
            "sign_in_only": {"ok": closed is None, "why": closed.code if closed else ""},
            # header sign-in goes with "Only through Kiboto's sign-in": offered where that is
            "headers": {"ok": closed is None, "why": closed.code if closed else ""},
        },
        "web_port": port,
        **(candidates() if with_people else {}),
    }


# --- changing it -------------------------------------------------------------------------------------


def _forget_cache(name: str) -> None:
    _TARGETS.pop(name, None)
    _WHO.pop(name, None)


def _take_direct_off(name: str, actor: str) -> None:
    """The older card's address without a sign-in goes whatever the new choice is."""
    from backend.services import public_apps

    for port in _direct_ports(name):
        try:
            public_apps.unpublish(port, actor)
        except KeyError:
            continue


def _go_public(name: str, c: dict[str, Any], who: Any, actor: str, port: int | None, funnel_port: int | None) -> None:
    """The gate first, then Funnel, and Funnel only ever to the gate: never the app's own port.
    `port` and `funnel_port`: what the "Apps from anywhere" card picked."""
    old = store.record(name)
    again = old["mode"] == "public" and not port
    refused, scheme = (None, old.get("scheme")) if again else public_refusal(name, c, _remote(), port)
    if refused:
        raise refused
    dns, web, _allow = _funnel_doc()
    taken = taken_funnel_ports(name, web, dns)
    fp = int(old.get("funnel_port") or 0) if old["mode"] == "public" else 0
    if funnel_port and funnel_port != fp:
        if funnel_port not in FUNNEL_PORTS or funnel_port in taken:
            raise AccessError(f"Port {funnel_port} is not free for an app.", "port_taken", port=funnel_port)
        if fp:
            funnel_off(name, fp)
        fp = funnel_port
    if not fp:
        fp = next(p for p in FUNNEL_PORTS if p not in taken)
    direct = _direct_ports(name)
    _take_direct_off(name, actor)  # its address without a sign-in goes before the gated one comes
    before = old.get("before") if old["mode"] == "public" else old["mode"]
    store.put(
        name, "public", who, actor, funnel_port=fp, scheme=scheme or "http", port=port or old.get("port"), before=before
    )
    _forget_cache(name)
    try:
        app_gate.GATES.ensure(gate_for(name, fp))
        approval = funnel_on(name, fp)
    except (OSError, AccessError) as e:
        funnel_off(name, fp)  # nothing stays on the internet, nor a gate without its app's choice
        store.put(name, "home" if old["mode"] == "public" or direct else old["mode"], old["who"], actor)
        if isinstance(e, AccessError):
            raise
        raise AccessError("Kiboto could not open its sign-in for this app.", "gate_failed") from e
    store.note(name, approval_url=approval or None)


# --- "Only through Kiboto's sign-in" ---------------------------------------------------------------


def sign_in_only_refusal(c: dict[str, Any], rec: dict[str, Any]) -> AccessError | None:
    """Why the app can't be closed off behind Kiboto's sign-in now (None when it can)."""
    if is_kiboto(c):
        return AccessError("Kiboto's own parts are never closed off.", "kiboto_closed")
    if not app_port(c, rec):
        return AccessError("This app has no web page Kiboto can put a sign-in in front of.", "no_web_page")
    if not firewall_enforcing():
        return AccessError("This needs Kiboto's firewall turned on, under Security.", "no_firewall")
    if not on_host_network():
        return AccessError("Kiboto must run on the host's network to stand in front of an app.", "not_host_network")
    if c.get("state") != "running":
        return AccessError("Start the app first.", "not_running")
    return None


def free_gate_port(name: str) -> int:
    """The port for the app's sign-in at home: the one it had, else the first no other app uses."""
    own = store.record(name)["gate_port"]
    if own:
        return int(own)
    used = {int(r["gate_port"]) for n, r in store.records().items() if n != name and r["gate_port"]}
    used |= set(app_gate.HOME_GATES.ports())
    for port in app_gate.HOME_GATE_PORTS:
        if port not in used:
            return port
    raise AccessError("Every port for Kiboto's sign-in at home is in use.", "no_free_gate_port")


def _close_off(name: str, c: dict[str, Any]) -> int:
    """Turns "Only through Kiboto's sign-in" on: the gate at home first, then (sync_firewall, by
    the caller) the firewall sends the app's address there and closes its own ports. Returns the
    gate's port."""
    rec = store.record(name)
    refused = sign_in_only_refusal(c, rec)
    if refused:
        raise refused
    web = int(app_port(c, rec) or 0)
    scheme = probe(web)
    if not scheme:
        raise AccessError(f"Port {web} does not answer like a web page.", "not_http", port=web)
    port = free_gate_port(name)
    store.note(name, closed_ports=host_ports(c), web_port=web, scheme=scheme)
    _forget_cache(name)
    try:
        app_gate.HOME_GATES.ensure(gate_for(name, port, home=True))
    except OSError as e:
        raise AccessError("Kiboto could not open its sign-in for this app.", "gate_failed") from e
    return port


def _open_up(name: str, rec: dict[str, Any]) -> None:
    """Turns it off again: the firewall lets the app's own address in first, then the gate stops."""
    sync_firewall()
    if rec["gate_port"]:
        app_gate.HOME_GATES.stop(int(rec["gate_port"]))
    store.note(name, closed_ports=None, web_port=None)


def _share(key: str, c: dict[str, Any], use: dict[str, Any], actor: str, before: dict[str, Any]) -> None:
    """Who may open and look after the app, and "Only through Kiboto's sign-in"; what was not
    sent stays as it was. `before`: the record before this change, for the security log."""
    rec = store.record(key)
    on = rec["sign_in_only"] if use.get("sign_in_only") is None else bool(use["sign_in_only"])
    tell = on and (rec["headers"] if use.get("headers") is None else bool(use["headers"]))
    port = rec["gate_port"] if rec["sign_in_only"] else None
    if on and not port:
        store.share(key, rec["who"], rec["look_after"], False, None, actor)  # a record to note the ports on
        port = _close_off(key, c)
    who = use.get("who") if use.get("who") is not None else rec["who"]
    team = use.get("look_after") if use.get("look_after") is not None else rec["look_after"]
    store.share(key, who, team, on, port, actor, headers=tell)
    if rec["sign_in_only"] and not on:
        _open_up(key, rec)
    if before["headers"] and not tell:
        _kiboto("forget", None, key)  # its sign-ins through "Continue as" end with it
    w, t = store.clean_who(who), store.clean_team(team)
    if (w, t, on, tell) != (before["who"], before["look_after"], before["sign_in_only"], before["headers"]):
        detail = (
            f"{key}: open {w['mode']} people={w['people']} groups={w['groups']}; "
            f"look after people={t['people']} groups={t['groups']}; sign-in only {'on' if on else 'off'}; "
            f"header sign-in {'on' if tell else 'off'}"
        )
        _audit("app_access.share", detail, actor)


def checked_team(team: Any) -> dict[str, list[str]] | None:
    """Who may look after it, as sent: the people picked must have an account and the groups exist."""
    if team is None:
        return None
    if not isinstance(team, dict):
        raise AccessError("Pick who can look after it.", "bad_who")
    return _known(store.clean_team(team))


def _known(team: dict[str, Any]) -> dict[str, Any]:
    from backend.services import people_groups
    from backend.users_db import list_users

    known = {str(u.get("id")) for u in list_users()}
    if set(team["people"]) - known:
        raise AccessError("Someone picked has no account here any more.", "unknown_person")
    if set(team["groups"]) - set(people_groups.list_groups()):
        raise AccessError("A group picked does not exist any more.", "unknown_group")
    return team


def checked_who(who: Any) -> dict[str, Any] | None:
    """Who may open it, as sent: the people picked must have an account and the groups exist."""
    if who is None:
        return None
    mode = who if isinstance(who, str) else (who.get("mode") if isinstance(who, dict) else None)
    if mode not in store.WHO:
        raise AccessError("Pick who can open it.", "bad_who")
    return _known(store.clean_who(who))


def change(
    name: str,
    mode: str,
    who: Any = None,
    actor: str = "",
    port: int | None = None,
    funnel_port: int | None = None,
    with_people: bool = False,
    look_after: Any = None,
    sign_in_only: bool | None = None,
    headers: bool | None = None,
) -> dict[str, Any]:
    """PUT /api/docker/apps/{name}/access (and the "Apps from anywhere" card, with its ports).
    look_after, sign_in_only and headers (header sign-in): None keeps them as they are."""
    if mode not in store.MODES:
        raise AccessError("Pick home, private or public.", "bad_mode")
    who = checked_who(who)
    look_after = checked_team(look_after)
    c = resolve(name)
    if not c:
        raise AccessError("There is no app of that name here.", "not_found", 404)
    if is_kiboto(c):
        raise AccessError("Kiboto's own parts never go on the internet.", "kiboto_itself")
    ensure_migrated()
    key = str(c["name"])
    old = store.record(key)
    if headers and not (old["sign_in_only"] if sign_in_only is None else sign_in_only):
        raise AccessError(
            "Telling the app who signed in needs Only through Kiboto's sign-in: else anyone could claim to be someone.",
            "headers_need_gate",
        )
    if mode == "public":
        _go_public(key, c, who, actor, port, funnel_port)
    else:
        if old["mode"] == "public" and old.get("funnel_port"):
            funnel_off(key, int(old["funnel_port"]))
        _take_direct_off(key, actor)
        store.put(key, mode, who, actor)
    if who is not None or look_after is not None or sign_in_only is not None or headers is not None:
        use = {"who": who, "look_after": look_after, "sign_in_only": sign_in_only, "headers": headers}
        _share(key, c, use, actor, old)
    _forget_cache(key)
    sync_tailnet()
    sync_firewall()
    _audit("app_access.change", f"{key}: {old['mode']} -> {mode}", actor)
    return view(key, with_people)


# --- once a minute -----------------------------------------------------------------------------------


def funnel_ports() -> set[int]:
    """The Funnel ports Kiboto put a gated app on (its record): expected to be public."""
    return {int(r["funnel_port"]) for r in store.records().values() if r["mode"] == "public" and r.get("funnel_port")}


def _keep_public(name: str, fp: int, published: bool) -> None:
    try:
        app_gate.GATES.ensure(gate_for(name, fp))
    except OSError as e:
        logger.warning("[AppAccess] the sign-in for %s could not start: %s", name, e)
        return
    if not published:
        try:
            store.note(name, approval_url=funnel_on(name, fp) or None)
        except AccessError as e:
            logger.warning("[AppAccess] %s could not be put back on the internet: %s", name, e)


def _keep_home_gate(name: str, port: int) -> None:
    try:
        app_gate.HOME_GATES.ensure(gate_for(name, port, home=True))
    except OSError as e:
        logger.warning("[AppAccess] the sign-in at home for %s could not start: %s", name, e)


def _forget(name: str, rec: dict[str, Any]) -> None:
    if rec["mode"] == "public" and rec.get("funnel_port"):
        funnel_off(name, int(rec["funnel_port"]))
    if rec["gate_port"]:
        app_gate.HOME_GATES.stop(int(rec["gate_port"]))
    if rec["headers"]:
        _kiboto("forget", None, name)
    store.drop(name)
    _forget_cache(name)
    _audit("app_access.forgotten", f"{name} is gone: its choice ({rec['mode']}) is forgotten", "")


def reconcile(now: float | None = None) -> None:
    """Restarts the gates after a restart, puts a public app's Funnel address back when Tailscale lost
    it, forgets the choice of an app gone for MISSING_DROP_SECS, and keeps the firewall's list current."""
    now = time.time() if now is None else now
    containers = _containers()
    ensure_migrated(containers)
    recs = store.records()
    if any(r["mode"] == "public" for r in recs.values()):
        dns, web, allow = _funnel_doc()
    else:
        dns, web, allow = "", {}, {}
    for name, rec in recs.items():
        if resolve(name, containers):
            if rec.get("missing_since"):
                store.note(name, missing_since=None)
        elif containers:  # Docker answered and the app is not there
            since = float(rec.get("missing_since") or 0)
            if not since:
                store.note(name, missing_since=now)
            elif now - since > MISSING_DROP_SECS:
                _forget(name, rec)
                continue
        if rec["mode"] == "public" and rec.get("funnel_port"):
            fp = int(rec["funnel_port"])
            _keep_public(name, fp, not dns or bool(allow.get(f"{dns}:{fp}") and f"{dns}:{fp}" in web))
        if rec["sign_in_only"] and rec["gate_port"]:
            _keep_home_gate(name, int(rec["gate_port"]))
    if containers:
        sync_firewall(containers)
