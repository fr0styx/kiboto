"""PC backup on the catalog's UrBackup app (mkt-f): the computers UrBackup backs up, read from its own
server API, on Backup › Computers; a late or failed one raises the usual Backup notice.

Kiboto writes no backup agent of its own. The household installs UrBackup from the catalog (its backups
on a shared folder the administrator picks), each computer runs UrBackup's client, and restores happen
in UrBackup's own web page. Kiboto only reads.

How Kiboto reaches UrBackup: the container made from UrBackup's image is found through Docker, and its
web API (port 55414 inside the container, POST /x?a=<action>, form fields) is dialled where Kiboto can
reach it: on a network the two share, on its own address when Kiboto runs on the machine, else through
the port it publishes (app_wiring_write.api_base, as Connect does for other apps). Nothing leaves the
machine.

Kiboto's account there: "Connect" makes an UrBackup account of Kiboto's own ("kiboto") that may only
read the computers' status. Its password is made here, kept sealed in the data folder
(pc_backup.json; a key rotation seals it again) and never shown, sent to the page or logged. While
UrBackup has no account yet its web page is open to anyone at home: Connect then also makes the
administrator account the person chose, first, so the page is closed and they can still sign in to it.
When UrBackup has accounts, an administrator's name and password are asked once, used to make Kiboto's
account and forgotten.

Sign-in follows UrBackup's own web page: salt (with a session) -> md5(salt + password), PBKDF2-SHA256
when the account has rounds, md5(rnd + that) -> login.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import time
from typing import Any
from urllib.parse import urlencode

import httpx

from backend import config, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

IMAGE = "uroni/urbackup-server"
WEB_PORT = 55414  # UrBackup's web page and API, inside its container
CLIENT_PORT = 55415  # where an Internet-mode client connects
OWN_ACCOUNT = "kiboto"
LATE_DAYS = 3
LATE_RANGE = (1, 30)
DAY = 86400
TIMEOUT_S = 8.0
MAX_ANSWER = 4_000_000
# rights of Kiboto's own account: the computers' status, nothing else (UrBackup's rights format)
READ_ONLY = "0_domain=status&0_right=all&idx=0"
ADMIN = "0_domain=all&0_right=all&idx=0"
SHARE_NAMES = ("backup", "backups", "pc backups", "pc-backups", "computers")
# tests put an httpx.MockTransport here: UrBackup is never reached for real in tests
TRANSPORT: httpx.BaseTransport | None = None


class UrBackupError(RuntimeError):
    """UrBackup could not be read or changed; the text says why, for the person."""


class Refused(UrBackupError):
    """UrBackup did not accept a name and password."""


def _file() -> str:
    return os.path.join(config.DATA_DIR, "pc_backup.json")


def _settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def late_days() -> int:
    """Days without a backup after which a computer is late (owner: 3, changeable)."""
    try:
        days = int(_settings().get("late_days") or LATE_DAYS)
    except (TypeError, ValueError):
        return LATE_DAYS
    return min(max(days, LATE_RANGE[0]), LATE_RANGE[1])


@json_locked(lambda *a, **k: _file())
def set_late_days(days: int) -> int:
    if not LATE_RANGE[0] <= int(days) <= LATE_RANGE[1]:
        raise ValueError(f"Choose between {LATE_RANGE[0]} and {LATE_RANGE[1]} days.")
    data = _settings()
    data["late_days"] = int(days)
    atomic_write_json(_file(), data)
    return int(days)


@json_locked(lambda *a, **k: _file())
def _keep_account(password: str) -> None:
    data = _settings()
    data.update({"account": OWN_ACCOUNT, "sealed": secret_box.seal(password), "connected_at": time.time()})
    atomic_write_json(_file(), data)


def _own_password() -> str:
    """Kiboto's own UrBackup password, opened; "" when there is none or it can't be opened."""
    value = _settings().get("sealed")
    if not isinstance(value, str) or not value:
        return ""
    try:
        return secret_box.unseal(value)
    except secret_box.SecretBoxError:
        logger.warning("[PC backup] Kiboto's UrBackup password could not be opened (was the secret key changed?)")
        return ""


# --- finding UrBackup ------------------------------------------------------------------------------


def _is_urbackup(c: dict[str, Any]) -> bool:
    from backend.services.image_ref import split_ref

    image = str(c.get("Image") or "")
    return bool(image) and split_ref(image)[:2] == split_ref(IMAGE)[:2]


def _published(c: dict[str, Any], port: int) -> int | None:
    for p in c.get("Ports") or []:
        if p.get("PrivatePort") == port and p.get("PublicPort") and str(p.get("Type") or "tcp") == "tcp":
            return int(p["PublicPort"])
    return None


def _containers() -> list[dict[str, Any]]:
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError as e:
        raise UrBackupError("Docker does not answer, so UrBackup can't be found.") from e
    if status != 200 or not isinstance(listed, list):
        raise UrBackupError("Docker does not answer, so UrBackup can't be found.")
    return listed


def find_server() -> dict[str, Any] | None:
    """UrBackup's container (the first made from its image), or None when it isn't installed."""
    return next((c for c in _containers() if isinstance(c, dict) and _is_urbackup(c)), None)


def _me() -> dict[str, Any] | None:
    from backend.services import app_networks

    return app_networks._me()


def _base(c: dict[str, Any]) -> str:
    from backend.services.app_wiring_write import api_base

    base = api_base(c, WEB_PORT, _me())
    if not base:
        raise UrBackupError("Kiboto can't reach UrBackup's page: it publishes no port and shares no network.")
    return base


# --- talking to UrBackup ---------------------------------------------------------------------------


class Session:
    """One conversation with UrBackup's API: form posts to /x?a=<action>, the session in "ses"."""

    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.ses = ""

    def call(self, action: str, fields: dict[str, Any] | None = None) -> dict[str, Any]:
        body = dict(fields or {})
        if self.ses:
            body["ses"] = self.ses
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
                r = client.post(
                    f"{self.base}/x?{urlencode({'a': action})}",
                    content=urlencode(body),
                    headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                )
        except httpx.HTTPError as e:
            raise UrBackupError("UrBackup does not answer. Is it running?") from e
        if r.status_code != 200 or len(r.content) > MAX_ANSWER:
            raise UrBackupError(f"UrBackup answered {r.status_code}.")
        try:
            data = r.json()
        except ValueError as e:
            raise UrBackupError("UrBackup's answer could not be read.") from e
        if not isinstance(data, dict):
            raise UrBackupError("UrBackup's answer could not be read.")
        if data.get("error") == 1:
            raise UrBackupError("UrBackup ended the session; try again.")
        return data

    def open_door(self) -> bool:
        """Signs in without a password: works only while UrBackup has no account (its page is open)."""
        data = self.call("login")
        if data.get("success") is True:
            self.ses = str(data.get("session") or self.ses)
            return True
        return False

    def sign_in(self, name: str, password: str) -> None:
        salt = self.call("salt", {"username": name})
        if salt.get("ses"):
            self.ses = str(salt["ses"])
        if not salt.get("salt") or not salt.get("rnd"):
            raise Refused("UrBackup did not accept that name and password.")
        answer = self.call("login", {"username": name, "password": login_hash(password, salt)})
        if answer.get("success") is not True:
            raise Refused("UrBackup did not accept that name and password.")

    def add_account(self, name: str, password: str, rights: str) -> bool:
        """Makes an account; False when one of that name is there already."""
        salt = secrets.token_hex(16)
        fields = {"sa": "useradd", "name": name, "pwmd5": _md5(salt + password), "salt": salt, "rights": rights}
        data = self.call("settings", fields)
        if data.get("add_ok") is True:
            return True
        if data.get("alread_exists") or data.get("already_exists"):  # UrBackup's own spelling first
            return False
        raise UrBackupError("UrBackup did not make the account. Does this name have administrator rights?")

    def set_password(self, name: str, password: str) -> None:
        """A new password for an account that is there (Kiboto's own, after its kept one was lost)."""
        users = self.call("settings", {"sa": "listusers"}).get("users")
        found = next((u for u in users or [] if isinstance(u, dict) and str(u.get("name")) == name), None)
        if not found:
            raise UrBackupError("UrBackup did not list its accounts. Does this name have administrator rights?")
        salt = secrets.token_hex(16)
        fields = {"sa": "changepw", "userid": found.get("id"), "pwmd5": _md5(salt + password), "salt": salt}
        data = self.call("settings", fields)
        if data.get("change_ok") is not True:
            raise UrBackupError("UrBackup did not change the password of Kiboto's account.")
        self.call("settings", {"sa": "updaterights", "userid": found.get("id"), "rights": READ_ONLY})


def _md5(text: str) -> str:
    return hashlib.md5(text.encode(), usedforsecurity=False).hexdigest()


def login_hash(password: str, salt: dict[str, Any]) -> str:
    """What UrBackup's login takes for a password, from its salt answer (as its own web page does)."""
    raw = hashlib.md5((str(salt["salt"]) + password).encode(), usedforsecurity=False).digest()
    rounds = int(salt.get("pbkdf2_rounds") or 0)
    inner = hashlib.pbkdf2_hmac("sha256", raw, str(salt["salt"]).encode(), rounds).hex() if rounds > 0 else raw.hex()
    return _md5(str(salt["rnd"]) + inner)


# --- what the page shows ---------------------------------------------------------------------------


def _os(item: dict[str, Any]) -> str:
    simple = str(item.get("os_simple") or "").lower()
    return {"osx": "mac", "mac": "mac", "macos": "mac", "windows": "windows", "linux": "linux"}.get(simple, "")


def _when(value: Any) -> int:
    try:
        return max(int(value or 0), 0)
    except (TypeError, ValueError):
        return 0


def verdict(item: dict[str, Any], now: float, days: int) -> str:
    """ok, late, failed or never for one computer of UrBackup's status list.

    never: neither kind of backup ever ran. late: the newest backup is older than `days` (a computer
    that is off counts too). failed: the computer is on and UrBackup's own check says its backups are
    not good (they fail, or don't finish in time)."""
    files_on = not item.get("file_disabled")
    images_on = not (item.get("image_disabled") or item.get("image_not_supported"))
    last_file, last_image = _when(item.get("lastbackup")), _when(item.get("lastbackup_image"))
    newest = max(last_file if files_on else 0, last_image if images_on else 0)
    if newest == 0:
        return "never"
    if now - newest > days * DAY:
        return "late"
    bad_files = files_on and last_file > 0 and item.get("file_ok") is False
    bad_images = images_on and last_image > 0 and item.get("image_ok") is False
    return "failed" if item.get("online") and (bad_files or bad_images) else "ok"


def computers_of(status: list[Any], now: float, days: int) -> list[dict[str, Any]]:
    """The computers of UrBackup's status answer, as the page shows them (ones being removed left out)."""
    out = []
    for item in status or []:
        if not isinstance(item, dict) or not isinstance(item.get("id"), int):
            continue  # a computer UrBackup has not taken in ("-") or a damaged row
        if str(item.get("delete_pending") or "0") not in ("", "0"):
            continue
        out.append(
            {
                "id": item["id"],
                "name": str(item.get("name") or ""),
                "os": _os(item),
                "os_version": str(item.get("os_version_string") or "")[:120],
                "last_file": _when(item.get("lastbackup")),
                "last_image": _when(item.get("lastbackup_image")),
                "online": bool(item.get("online")),
                "issues": _when(item.get("last_filebackup_issues")),
                "status": verdict(item, now, days),
            }
        )
    return sorted(out, key=lambda c: c["name"].lower())


def _signed_in(c: dict[str, Any]) -> Session:
    password = _own_password()
    if not password:
        raise Refused("Kiboto has no account in UrBackup yet.")
    s = Session(_base(c))
    s.sign_in(str(_settings().get("account") or OWN_ACCOUNT), password)
    return s


def _suggested_share() -> str:
    """A shared folder named for backups, to pick first in the install dialog ("" when none)."""
    from backend.hardware.pal_storage import get_storage_platform

    try:
        names = [str(getattr(s, "name", "") or "") for s in get_storage_platform().list_shares()]
    except (OSError, RuntimeError, ValueError, AttributeError):
        logger.debug("[PC backup] shares unreadable", exc_info=True)
        return ""
    return next((n for n in names if n.lower() in SHARE_NAMES), "")


def _nas_address() -> str:
    from backend.hardware.network import read_ip

    return str(read_ip() or "")


def _open_now(c: dict[str, Any]) -> bool:
    try:
        return Session(_base(c)).open_door()
    except UrBackupError:
        return False


def status(now: float | None = None) -> dict[str, Any]:
    """Everything Backup › Computers shows. Never raises for UrBackup's sake: `problem` says why."""
    now = now or time.time()
    days = late_days()
    out: dict[str, Any] = {
        "installed": False,
        "running": False,
        "connected": False,
        "open": False,
        "web_port": None,
        "client_port": None,
        "address": "",
        "late_days": days,
        "suggested_share": "",
        "computers": [],
        "problem": "",
    }
    try:
        c = find_server()
    except UrBackupError as e:
        out["problem"] = str(e)
        return out
    if c is None:
        out["suggested_share"] = _suggested_share()
        return out
    out.update(
        installed=True,
        running=str(c.get("State") or "") == "running",
        web_port=_published(c, WEB_PORT),
        client_port=_published(c, CLIENT_PORT),
        address=_nas_address(),
    )
    if not out["running"]:
        return out
    try:
        if not _own_password():
            out["open"] = Session(_base(c)).open_door()
            return out
        listed = _signed_in(c).call("status").get("status")
        out["connected"] = True
        out["computers"] = computers_of(listed if isinstance(listed, list) else [], now, days)
    except Refused:
        # a new UrBackup (installed again) or an account someone removed: Connect again
        out["problem"] = "Kiboto's account in UrBackup no longer works. Connect again."
        out["open"] = _open_now(c)
    except UrBackupError as e:
        out["connected"] = bool(_own_password())
        out["problem"] = str(e)
    return out


def connect(name: str, password: str) -> dict[str, Any]:
    """Makes Kiboto's own read-only account in UrBackup and keeps its password sealed.

    While UrBackup has no account, the person's administrator account (`name`, `password`) is made
    first, so its page stops being open to everyone at home. Otherwise `name` and `password` are an
    UrBackup administrator's, used once and not kept."""
    name = (name or "").strip()
    if not name or not password:
        raise ValueError("Type an UrBackup administrator's name and password.")
    if name.lower() == OWN_ACCOUNT:
        raise ValueError(f"The name {OWN_ACCOUNT} is Kiboto's own account in UrBackup; choose another.")
    c = find_server()
    if c is None or str(c.get("State") or "") != "running":
        raise UrBackupError("UrBackup is not running. Start it in App Center first.")
    s = Session(_base(c))
    if s.open_door():
        if len(password) < 8:
            raise ValueError("Choose a password of at least 8 characters for UrBackup's administrator.")
        if not s.add_account(name, password, ADMIN):
            raise UrBackupError(f"UrBackup already has an account called {name}.")
    else:
        s.sign_in(name, password)
    own = secrets.token_urlsafe(24)
    if not s.add_account(OWN_ACCOUNT, own, READ_ONLY):
        s.set_password(OWN_ACCOUNT, own)
    _keep_account(own)
    logger.info("[PC backup] Kiboto's own UrBackup account is ready")
    return status()


def overdue(now: float | None = None) -> list[dict[str, Any]]:
    """Computers whose backup is late or failed, for backup_watch's usual notice. Nothing while
    UrBackup isn't connected; a UrBackup that doesn't answer gives no notice (its page says so)."""
    if not _own_password():
        return []
    now = now or time.time()
    try:
        c = find_server()
        if c is None or str(c.get("State") or "") != "running":
            return []
        listed = _signed_in(c).call("status").get("status")
    except UrBackupError as e:
        logger.debug("[PC backup] UrBackup unreadable for the late check: %s", e)
        return []
    why = {"late": "it hasn't run lately", "failed": "its last run failed"}
    return [
        {"id": pc["id"], "name": pc["name"], "kind": "pc", "why": why[pc["status"]]}
        for pc in computers_of(listed if isinstance(listed, list) else [], now, late_days())
        if pc["status"] in why
    ]
