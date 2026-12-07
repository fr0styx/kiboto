"""Console share links that expire (ADR 0016): someone without an account sees, or uses, one
machine's screen for a while, in one browser, and nothing else.

A link is a row in the accounts database; only the hash of its token is kept (the token, "zcs_…",
is shown once, in the link's #fragment, which browsers never send to the server). The first browser
that opens it gets a cookie bound to it, and only that browser can then ask for a screen ticket.
A link lives 24 hours at most; a "control" link is made only with the maker's password (checked by
the route); links open only from the home network or the tailnet; Stop sharing closes the screen
within a second. Every make, open, refusal and stop goes to the security log.

Off until an admin allows console share links (a setting, confirmed). Nothing here touches the pools.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import os
import secrets
import sqlite3
import threading
import time
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, read_json

PREFIX = "zcs_"
MODES = ("view", "control")
MAX_MINUTES = 24 * 60  # the longest a link lives
DEFAULT_MINUTES = 60
COOKIE = "kiboto_cshare"
COOKIE_PATH = "/console-share"
PIN_TRIES = 10  # wrong PINs before the link stops for good
RECHECK_SECS = 30.0  # an open screen asks the database this often whether its link still holds
_REVOKED: set[str] = set()  # stopped in this process: open screens close within a second
_lock = threading.Lock()

_PUBLIC = (
    "id",
    "vm_id",
    "vm_name",
    "mode",
    "created_by_name",
    "created_at",
    "expires_at",
    "opened_at",
    "opened_ip",
    "opened_agent",
    "last_seen_at",
    "opens",
    "revoked_at",
)


class ShareRefused(PermissionError):
    """The link can't be used (wrong, ended, stopped, another browser, wrong PIN, not allowed here)."""

    def __init__(self, why: str, message: str):
        self.why = why
        super().__init__(message)


def _settings_file() -> str:
    return os.path.join(config.DATA_DIR, "console_shares.json")


def allowed() -> bool:
    data = read_json(_settings_file(), {})
    return isinstance(data, dict) and bool(data.get("allowed"))


def set_allowed(on: bool, actor: str = "") -> bool:
    atomic_write_json(_settings_file(), {"allowed": bool(on)})
    audit("console_share.allow" if on else "console_share.disallow", actor=actor)
    if not on:
        revoke_all(actor)
    return bool(on)


def _session(readonly: bool = False):
    from backend.users_db import users_db_session

    return users_db_session(readonly=readonly)


def _ensure(conn: Any) -> None:
    """The table lives in users.db's schema (users_db.py); a database from before it is brought up to date here."""
    from backend.users_db import create_console_shares

    create_console_shares(conn)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _pin_hash(share_id: str, pin: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), share_id.encode("utf-8"), 100_000).hex()


def audit(event: str, status: str = "success", actor: str = "", ip: str = "", agent: str = "", **details: Any) -> None:
    from backend.users_db import log_security_event

    log_security_event(
        event, status, actor_username=actor or None, actor_ip=ip, actor_user_agent=agent, details=details
    )


def _row(row: Any) -> dict[str, Any]:
    d = dict(row)
    return {k: d.get(k) for k in _PUBLIC}


def create(vm_id: str, vm_name: str, mode: str, minutes: int, pin: str, maker: dict[str, str]) -> dict[str, Any]:
    """A new link: {"share": its row, "token": "zcs_…" (shown once)}."""
    if mode not in MODES:
        raise ValueError("mode")
    if pin and not (pin.isdigit() and len(pin) == 6):
        raise ValueError("pin")
    minutes = max(5, min(int(minutes or DEFAULT_MINUTES), MAX_MINUTES))
    share_id = secrets.token_hex(8)
    token = PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    with _session() as conn:
        _ensure(conn)
        conn.execute(
            "INSERT INTO console_shares (id, vm_id, vm_name, token_hash, mode, created_by, created_by_name, "
            "created_at, expires_at, pin_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                share_id,
                vm_id,
                vm_name,
                _hash(token),
                mode,
                maker.get("id", ""),
                maker.get("username", ""),
                now,
                now + minutes * 60,
                _pin_hash(share_id, pin) if pin else "",
            ),
        )
        row = conn.execute("SELECT * FROM console_shares WHERE id = ?", (share_id,)).fetchone()
    audit("console_share.create", actor=maker.get("username", ""), vm=vm_id, mode=mode, minutes=minutes, share=share_id)
    return {"share": _row(row), "token": token}


def list_for(vm_id: str, now: float | None = None) -> list[dict[str, Any]]:
    """The machine's links still in force, newest first."""
    now = time.time() if now is None else now
    with _session() as conn:
        _ensure(conn)
        rows = conn.execute(
            "SELECT * FROM console_shares WHERE vm_id = ? AND revoked_at IS NULL AND expires_at > ? "
            "ORDER BY created_at DESC",
            (vm_id, now),
        ).fetchall()
    return [_row(r) for r in rows]


def live_count(now: float | None = None) -> int:
    now = time.time() if now is None else now
    with _session() as conn:
        _ensure(conn)
        return int(
            conn.execute(
                "SELECT COUNT(*) FROM console_shares WHERE revoked_at IS NULL AND expires_at > ?", (now,)
            ).fetchone()[0]
        )


_OPEN = "SELECT id FROM console_shares WHERE revoked_at IS NULL"


def _stop(conn: Any, ids: list[str]) -> list[str]:
    if ids:
        conn.executemany("UPDATE console_shares SET revoked_at = ? WHERE id = ?", [(time.time(), i) for i in ids])
        with _lock:
            _REVOKED.update(ids)
    return ids


def revoke(vm_id: str, share_id: str, actor: str = "") -> bool:
    with _session() as conn:
        _ensure(conn)
        ids = _stop(conn, [r[0] for r in conn.execute(_OPEN + " AND id = ? AND vm_id = ?", (share_id, vm_id))])
    if ids:
        audit("console_share.revoke", actor=actor, vm=vm_id, share=share_id)
    return bool(ids)


def revoke_vm(vm_id: str, actor: str = "", why: str = "deleted") -> int:
    """Every link of a machine (it was deleted, or its screen is gone)."""
    with _session() as conn:
        _ensure(conn)
        ids = _stop(conn, [r[0] for r in conn.execute(_OPEN + " AND vm_id = ?", (vm_id,))])
    if ids:
        audit("console_share.revoke", actor=actor, vm=vm_id, why=why, count=len(ids))
    return len(ids)


def revoke_all(actor: str = "") -> int:
    with _session() as conn:
        _ensure(conn)
        ids = _stop(conn, [r[0] for r in conn.execute(_OPEN)])
    if ids:
        audit("console_share.revoke", actor=actor, why="not_allowed", count=len(ids))
    return len(ids)


# a request that came through a proxy or a tunnel carries one of these (as casting's check, cast.py)
PROXIED = ("x-forwarded-for", "forwarded", "x-real-ip", "true-client-ip", "x-forwarded-host")
# ...and one of these came from the internet, whoever passed it on (Funnel, Cloudflare)
FROM_INTERNET = ("tailscale-funnel-request", "cf-ray", "cf-connecting-ip")


def on_app_bridge(address: str) -> bool:
    """`address` is on one of this machine's container or VM bridges (Docker's networks, libvirt's)."""
    try:
        ip = ipaddress.ip_address(str(address or "").split("%")[0])
    except ValueError:
        return False
    if ip.is_global or ip.is_loopback:
        return False
    from backend.services import ssrf_guard

    return any(ip.version == n.version and ip in n for n in ssrf_guard.container_networks())


def from_home(ip: str, headers: Any, peer: str = "") -> bool:
    """Home network, a VPN or the tailnet; never the internet: never through Tailscale Funnel or
    Cloudflare, and never through a proxy that is not a trusted one (`peer`, the address that
    connected, must be in TRUSTED_PROXIES, as Tailscale Serve on loopback is). A tunnel in a
    container connects from a private address for every internet visitor, so a forwarded request
    from any other peer is taken as outside; so is one with no proxy header at all from an address
    on a container bridge (a plain TCP tunnel such as frp, rathole, newt or ngrok's tcp mode says
    nothing), unless that address is a trusted proxy. `ip` is the visitor (client_ip)."""
    from backend.auth import is_ip_in_trusted_proxies

    names = {str(k).lower() for k in headers.keys()}
    if any(h in names for h in FROM_INTERNET):
        return False
    if any(h in names for h in PROXIED):
        if not is_ip_in_trusted_proxies(str(peer or "")):
            return False
    else:
        came_from = str(peer or ip or "")
        if on_app_bridge(came_from) and not is_ip_in_trusted_proxies(came_from):
            return False
    try:
        return not ipaddress.ip_address(str(ip or "").split("%")[0]).is_global
    except ValueError:
        return False


def _find(conn: Any, token: str) -> Any:
    if not token.startswith(PREFIX) or len(token) > 128:
        return None
    return conn.execute("SELECT * FROM console_shares WHERE token_hash = ?", (_hash(token),)).fetchone()


def _usable(row: Any, now: float) -> None:
    if row is None:
        raise ShareRefused("unknown", "This link isn't valid.")
    if row["revoked_at"] is not None:
        raise ShareRefused("revoked", "Sharing was stopped.")
    if row["expires_at"] <= now:
        raise ShareRefused("expired", "This link has ended.")
    if not maker_may_share(str(row["created_by"] or "")):
        raise ShareRefused("maker", "The person who shared this screen can no longer share it.")


# who may make a console share link (the routes' scopes); a link holds only while its maker may
MAKER_SCOPES = ("vms:manage", "vms:console", "system:config")


def maker_may_share(user_id: str) -> bool:
    """The link's maker still exists, is active and may still share a screen. A control link gave
    keyboard and mouse for up to 24 hours after its maker was deleted, turned off or lost the
    right (OS10-SEC-14)."""
    from backend.auth import has_scope
    from backend.users_db import get_user_by_id

    try:
        maker = get_user_by_id(user_id) if user_id else None
    except sqlite3.Error:
        return False  # can't tell: the screen closes rather than staying open
    if not maker or maker.get("status", "active") != "active":
        return False
    return any(has_scope(list(maker.get("scopes") or []), s) for s in MAKER_SCOPES)


def _check_pin(conn: Any, row: Any, pin: str) -> None:
    if not row["pin_hash"]:
        return
    if not pin:
        raise ShareRefused("pin_needed", "Type the PIN you were given.")
    if hmac.compare_digest(row["pin_hash"], _pin_hash(row["id"], pin)):
        return
    fails = int(row["pin_fails"] or 0) + 1
    conn.execute("UPDATE console_shares SET pin_fails = ? WHERE id = ?", (fails, row["id"]))
    if fails >= PIN_TRIES:
        _stop(conn, [row["id"]])
    raise ShareRefused("pin_wrong", "The PIN isn't right.")


def open_link(token: str, pin: str, device: str, ip: str, agent: str) -> tuple[dict[str, Any], str]:
    """Opens a link in this browser: (its row, the cookie value). `device` is the browser's cookie
    when it opened the link before: the same browser may open it again, another may not."""
    now = time.time()
    refused: ShareRefused | None = None
    cookie = ""
    with _session() as conn:  # a wrong PIN is counted even though the link is refused
        _ensure(conn)
        row = _find(conn, token)
        share = row["id"] if row is not None else ""
        try:
            _usable(row, now)
            _check_pin(conn, row, pin)
            cookie = _bind(conn, row, device, now, ip, agent)
            row = conn.execute("SELECT * FROM console_shares WHERE id = ?", (share,)).fetchone()
        except ShareRefused as e:
            refused = e
    if refused is not None or row is None:
        why = refused.why if refused is not None else "unknown"
        audit("console_share.open", "failure", ip=ip, agent=agent, share=share, why=why)
        raise refused or ShareRefused("unknown", "This link isn't valid.")
    first = int(row["opens"]) == 1
    audit("console_share.open", ip=ip, agent=agent, share=share, vm=row["vm_id"], first=first)
    if first:
        _tell_maker(row, ip, agent)
    return _row(row), cookie


def _bind(conn: Any, row: Any, device: str, now: float, ip: str, agent: str) -> str:
    """The cookie for this browser; another browser is refused once the link has one."""
    secret = device.split(".", 1)[1] if device.startswith(row["id"] + ".") else ""
    if row["device_hash"]:
        if not (secret and hmac.compare_digest(row["device_hash"], _hash(secret))):
            raise ShareRefused("other_device", "This link is already open in another browser.")
    else:
        secret = secrets.token_urlsafe(32)
        conn.execute(
            "UPDATE console_shares SET device_hash = ?, opened_at = ?, opened_ip = ?, opened_agent = ? WHERE id = ?",
            (_hash(secret), now, ip, agent[:200], row["id"]),
        )
    conn.execute(
        "UPDATE console_shares SET opens = opens + 1, last_seen_at = ? WHERE id = ?",
        (now, row["id"]),
    )
    return f"{row['id']}.{secret}"


def by_cookie(cookie: str, now: float | None = None) -> dict[str, Any]:
    """The link this browser opened, still in force. ShareRefused when it isn't."""
    now = time.time() if now is None else now
    share_id, _, secret = (cookie or "").partition(".")
    if not share_id or not secret:
        raise ShareRefused("no_cookie", "Open the link you were given again.")
    with _session() as conn:
        _ensure(conn)
        row = conn.execute("SELECT * FROM console_shares WHERE id = ?", (share_id,)).fetchone()
        _usable(row, now)
        if not (row["device_hash"] and hmac.compare_digest(row["device_hash"], _hash(secret))):
            raise ShareRefused("other_device", "This link is open in another browser.")
        conn.execute("UPDATE console_shares SET last_seen_at = ? WHERE id = ?", (now, share_id))
    return _row(row)


def still_in_force(share_id: str, now: float | None = None) -> bool:
    now = time.time() if now is None else now
    with _session(readonly=True) as conn:
        _ensure(conn)
        row = conn.execute(
            "SELECT revoked_at, expires_at, created_by FROM console_shares WHERE id = ?", (share_id,)
        ).fetchone()
    if row is None or row["revoked_at"] is not None or row["expires_at"] <= now:
        return False
    return maker_may_share(str(row["created_by"] or ""))  # an open screen closes within RECHECK_SECS


def watcher(share: dict[str, Any]):
    """For an open screen: an async check, asked every second, that is False once the link ended
    or was stopped (in this process at once; elsewhere within RECHECK_SECS)."""
    state = {"checked": time.monotonic()}

    async def live() -> bool:
        if share["id"] in _REVOKED or time.time() >= float(share["expires_at"]):
            return False
        if time.monotonic() - state["checked"] >= RECHECK_SECS:
            state["checked"] = time.monotonic()
            try:
                return await asyncio.to_thread(still_in_force, share["id"])
            except sqlite3.Error:
                logger.warning("[ConsoleShare] could not check link %s; closing its screen", share["id"])
                return False
        return True

    return live


def issue_ticket(share: dict[str, Any]) -> str:
    """A normal single-use screen ticket ("zct_…", 60 seconds) marked with the link it came from."""
    from backend.services import vm_store

    ticket = "zct_" + secrets.token_hex(16)
    now = time.time()
    vm_store._CONSOLE_TICKETS[ticket] = {
        "vm_id": share["vm_id"],
        "user_id": "",
        "username": f"console-share:{share['id']}",
        "created_at": now,
        "expires_at": min(now + 60, float(share["expires_at"])),
        "share": {"id": share["id"], "mode": share["mode"], "expires_at": share["expires_at"]},
    }
    return ticket


def peek_ticket(ticket: str | None) -> dict[str, Any] | None:
    """The link a screen ticket came from (the ticket stays unused), None for a person's own."""
    from backend.services import vm_store

    entry = vm_store._CONSOLE_TICKETS.get(ticket or "") if ticket else None
    share = entry.get("share") if isinstance(entry, dict) else None
    return dict(share) if isinstance(share, dict) else None


def proxy_options(share: dict[str, Any] | None) -> dict[str, Any]:
    """What the console proxy needs for a shared screen: the viewer's filter and the link's watch."""
    if share is None:
        return {}
    from backend.services.rfb_filter import ClientFilter

    return {"client_filter": ClientFilter(share["mode"]).feed, "watch": watcher(share)}


def _tell_maker(row: Any, ip: str, agent: str) -> None:
    from backend.services.known_devices import describe
    from backend.services.notifications import alert_text, send_notification

    name, device = row["vm_name"] or row["vm_id"], describe(agent) or ip or "?"
    try:
        send_notification(
            "A console link was opened",
            f"The screen of {name} was opened from {device}.",
            level="normal",
            event_type="console_share",
            dedup_key=f"console_share:{row['id']}",
            text=alert_text("console_share_opened", name=name, device=device),
        )
    except (OSError, RuntimeError, ValueError):
        logger.warning("[ConsoleShare] could not tell the maker of link %s", row["id"], exc_info=True)


def request_from_home(request: Any, ip: str = "") -> bool:
    """from_home for a request: its visitor (client_ip, or `ip` when the caller knows better) and
    the address that connected."""
    from backend.auth import client_ip

    peer = request.client.host if getattr(request, "client", None) else ""
    return from_home(ip or client_ip(request), request.headers, peer)
