"""Sync with your computer (mkt-k): folders on this NAS kept the same on a person's Windows, Mac or
Linux computer by the catalog's Syncthing app, set up and watched from Settings › Shared folders ›
Ways to connect.

Kiboto writes no sync program of its own. The household installs Syncthing from the catalog (its
"Synced folders" and "Home folders" on shared folders the administrator picks, plus the shared folders
offered at install), each computer runs Syncthing, and Kiboto tells Syncthing which computer gets
which folder.

How Kiboto reaches Syncthing: the container made from Syncthing's image is found through Docker, and
its REST API (port 8384 inside the container, header X-API-Key) is dialled where Kiboto can reach it:
on a network the two share, on its own address when Kiboto runs on the machine, else through the port
it publishes (app_wiring_write.api_base, as for UrBackup and Jellyfin). Nothing leaves the machine.

What Kiboto keeps (data/desktop_sync.json): Syncthing's own API key, read once from Syncthing's
config.xml inside its container through Docker's archive API when an administrator clicks Connect,
sealed like the other app secrets (a key rotation seals it again) and never shown, sent to the page or
logged; and, per computer, whose it is. Nothing changes in Syncthing until an administrator connects.

People: each person adds their own computers and picks among the folders Syncthing can see that they
may write in Kiboto: their own home folder (never another person's) and shared folders they may
change. A person sees only their own computers; administrators see everyone's.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import sqlite3
import tarfile
import time
from typing import Any
from urllib.parse import quote

import httpx

from backend import config, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, json_locked, read_json

IMAGES = ("linuxserver/syncthing", "syncthing/syncthing")  # the catalog's image, and Syncthing's own
WEB_PORT = 8384  # Syncthing's web page and REST API, inside its container
CONFIGS = ("/config/config.xml", "/var/syncthing/config/config.xml", "/var/syncthing/config.xml")
OWN_MOUNTS = ("/config", "/var/syncthing")  # Syncthing's own settings: never offered as a folder
TIMEOUT_S = 8.0
MAX_ANSWER = 8_000_000
MAX_CONFIG = 2_000_000
MAX_FOLDERS = 20
_DEVICE = re.compile(r"^[A-Z2-7]{7}(-[A-Z2-7]{7}){7}$")
_IN_CONFIG = re.compile(r"<apikey>\s*([A-Za-z0-9_.-]{8,128})\s*</apikey>")
# tests put an httpx.MockTransport here: Syncthing is never reached for real in tests
TRANSPORT: httpx.BaseTransport | None = None


class SyncError(RuntimeError):
    """Syncthing could not be read or changed; the text says why, for the person."""


class Refused(SyncError):
    """Syncthing did not accept Kiboto's key."""


def _file() -> str:
    return os.path.join(config.DATA_DIR, "desktop_sync.json")


def _settings() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


@json_locked(lambda *a, **k: _file())
def _update(changes: dict[str, Any]) -> None:
    atomic_write_json(_file(), {**_settings(), **changes})


def _key() -> str:
    """Syncthing's API key, opened; "" when there is none or it can't be opened."""
    value = _settings().get("key")
    if not isinstance(value, str) or not value:
        return ""
    try:
        return secret_box.unseal(value)
    except secret_box.SecretBoxError:
        logger.warning("[Desktop sync] Syncthing's key could not be opened (was the secret key changed?)")
        return ""


def _computers() -> dict[str, dict[str, Any]]:
    rec = _settings().get("computers")
    return {k: v for k, v in rec.items() if isinstance(v, dict)} if isinstance(rec, dict) else {}


# --- finding Syncthing ------------------------------------------------------------------------------


def _is_syncthing(c: dict[str, Any]) -> bool:
    from backend.services.image_ref import split_ref

    image = str(c.get("Image") or "")
    repo = split_ref(image)[1] if image else ""
    return any(repo == name or repo.endswith("/" + name) for name in IMAGES)


def find_server() -> dict[str, Any] | None:
    """Syncthing's container (the first made from its image), or None when it isn't installed."""
    from backend.docker_client import docker_request

    try:
        status, listed = docker_request("GET", "/containers/json?all=1")
    except RuntimeError as e:
        raise SyncError("Docker does not answer, so Syncthing can't be found.") from e
    if status != 200 or not isinstance(listed, list):
        raise SyncError("Docker does not answer, so Syncthing can't be found.")
    return next((c for c in listed if isinstance(c, dict) and _is_syncthing(c)), None)


def _running() -> dict[str, Any]:
    c = find_server()
    if c is None or str(c.get("State") or "") != "running":
        raise SyncError("Syncthing is not running. Start it in App Center first.")
    return c


def _base(c: dict[str, Any]) -> str:
    from backend.services import app_networks
    from backend.services.app_wiring_write import api_base

    base = api_base(c, WEB_PORT, app_networks._me())
    if not base:
        raise SyncError("Kiboto can't reach Syncthing: it publishes no port and shares no network.")
    return base


def published(c: dict[str, Any]) -> int | None:
    """The port Syncthing's own page has on this NAS, or None."""
    if str((c.get("HostConfig") or {}).get("NetworkMode") or "") == "host":
        return WEB_PORT
    for p in c.get("Ports") or []:
        if p.get("PrivatePort") == WEB_PORT and p.get("PublicPort") and str(p.get("Type") or "tcp") == "tcp":
            return int(p["PublicPort"])
    return None


def key_from_config(text: str) -> str:
    """The API key in Syncthing's config.xml ("" when it has none yet)."""
    found = _IN_CONFIG.search(text or "")
    return found.group(1) if found else ""


def _read_key(c: dict[str, Any]) -> str:
    """Syncthing's API key, read from its config.xml inside its container (Docker's archive API)."""
    from backend.docker_client import DockerUnavailable, raw_request

    cid = str(c.get("Id") or "")
    for path in CONFIGS:
        try:
            status, body = raw_request("GET", f"/containers/{quote(cid)}/archive?path={quote(path)}", timeout=6.0)
        except DockerUnavailable as e:
            raise SyncError("Docker does not answer, so Syncthing's settings can't be read.") from e
        if status != 200 or len(body) > MAX_CONFIG:
            continue
        try:
            with tarfile.open(fileobj=io.BytesIO(body)) as tar:
                member = next((m for m in tar.getmembers() if m.isfile() and m.size <= MAX_CONFIG), None)
                f = tar.extractfile(member) if member else None
                key = key_from_config(f.read().decode("utf-8", "replace")) if f else ""
        except (tarfile.TarError, OSError, EOFError):
            continue
        if key:
            return key
    raise SyncError("Syncthing has no API key yet. Open its page once, then connect again.")


# --- talking to Syncthing ---------------------------------------------------------------------------


class Client:
    """Syncthing's REST API with its key."""

    def __init__(self, base: str, key: str):
        self.base = base.rstrip("/")
        self.key = key

    def call(self, method: str, path: str, params: dict[str, Any] | None = None, body: Any = None) -> Any:
        try:
            with httpx.Client(timeout=TIMEOUT_S, transport=TRANSPORT, follow_redirects=False) as client:
                r = client.request(method, self.base + path, params=params, json=body, headers={"X-API-Key": self.key})
        except httpx.HTTPError as e:
            raise SyncError("Syncthing does not answer. Is it running?") from e
        if r.status_code in (401, 403):
            raise Refused("Syncthing did not accept Kiboto's key. Connect again.")
        if r.status_code not in (200, 204) or len(r.content) > MAX_ANSWER:
            raise SyncError(f"Syncthing answered {r.status_code}.")
        if not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:
            raise SyncError("Syncthing's answer could not be read.") from e

    def items(self, path: str) -> list[dict[str, Any]]:
        listed = self.call("GET", path)
        return [x for x in listed if isinstance(x, dict)] if isinstance(listed, list) else []


def _client(c: dict[str, Any]) -> Client:
    key = _key()
    if not key:
        raise Refused("Kiboto is not connected to Syncthing yet.")
    return Client(_base(c), key)


def connect(actor: str = "") -> None:
    """Reads Syncthing's API key from its own settings, checks it works and keeps it sealed."""
    c = _running()
    key = _read_key(c)
    me = Client(_base(c), key).call("GET", "/rest/system/status") or {}
    if not isinstance(me, dict) or not me.get("myID"):
        raise SyncError("Syncthing's answer could not be read.")
    _update({"key": secret_box.seal(key), "connected_at": time.time()})
    _audit("desktop_sync.connect", actor, {})
    logger.info("[Desktop sync] Kiboto is connected to Syncthing")


def disconnect(actor: str = "") -> None:
    """Forgets Syncthing's key. Syncthing's computers and folders stay as they are."""
    _update({"key": ""})
    _audit("desktop_sync.disconnect", actor, {})


def _audit(event: str, actor: str, details: dict[str, Any]) -> None:
    from backend.users_db import log_security_event

    try:
        log_security_event(event, "success", actor_username=actor or None, details=details)
    except (OSError, ValueError, TypeError, sqlite3.Error):  # the log never stops the change itself
        logger.debug("[Desktop sync] could not write the security log", exc_info=True)


# --- what a person may sync -------------------------------------------------------------------------


def device_id(text: str) -> str:
    """A computer's Syncthing ID as Syncthing writes it, or ValueError."""
    raw = re.sub(r"[\s-]", "", str(text or "")).upper()
    dashed = "-".join(raw[i : i + 7] for i in range(0, len(raw), 7))
    if not _DEVICE.match(dashed):
        raise ValueError("That is not a Syncthing ID. In Syncthing on the computer, choose Actions › Show ID.")
    return dashed


def offered(c: dict[str, Any], principal: Any) -> list[dict[str, str]]:
    """The folders Syncthing can write that this person may change in Kiboto: {path (on this NAS),
    inside (as Syncthing sees it), label}. From a mount of the homes folder only their own home."""
    from backend import places
    from backend.services.path_access import indexed_path_checker

    may_write = indexed_path_checker(principal, write=True)
    me = str(getattr(principal, "username", "") or "").lower()
    homes = {os.path.normpath(h) for h in places.homes_roots(resolve=False)}
    out: list[dict[str, str]] = []
    for m in c.get("Mounts") or []:
        dest, src = os.path.normpath(str(m.get("Destination") or "")), os.path.normpath(str(m.get("Source") or ""))
        if m.get("Type", "bind") != "bind" or not m.get("RW", True) or not src.startswith("/"):
            continue
        if any(dest == o or dest.startswith(o + "/") for o in OWN_MOUNTS):
            continue
        if src in homes or os.path.basename(src) == "homes":
            if not me or not os.path.isdir(os.path.join(src, me)):
                continue
            src, dest = os.path.join(src, me), os.path.join(dest, me)
        if may_write(src) and len(out) < MAX_FOLDERS:
            out.append({"path": src, "inside": dest, "label": os.path.basename(src) or src})
    return sorted(out, key=lambda f: f["label"].lower())


def _folder_state(st: Any) -> str:
    if not isinstance(st, dict):
        return "error"
    if st.get("state") == "error" or int(st.get("errors") or 0) or int(st.get("pullErrors") or 0):
        return "error"
    if st.get("state") == "idle" and not int(st.get("needTotalItems") or 0):
        return "up_to_date"
    return "syncing"


def _device_state(online: bool, completion: Any, folder_states: list[str]) -> str:
    if "error" in folder_states:
        return "error"
    if not online:
        return "offline"
    try:
        done = float((completion or {}).get("completion", 0))
    except (TypeError, ValueError, AttributeError):
        done = 0.0
    return "up_to_date" if done >= 100 else "syncing"


def _is_admin(principal: Any) -> bool:
    from backend.auth import has_scope

    return has_scope(list(getattr(principal, "scopes", None) or []), "system:config")


def _view(c: dict[str, Any], principal: Any) -> dict[str, Any]:
    client = _client(c)
    me = client.call("GET", "/rest/system/status") or {}
    folders = client.items("/rest/config/folders")
    mine = offered(c, principal)
    inside = {f["inside"]: f for f in mine}
    states: dict[str, str] = {}
    shown = []
    for f in mine:
        st_folder = next((x for x in folders if os.path.normpath(str(x.get("path") or "")) == f["inside"]), None)
        state = "not_shared"
        if st_folder:
            fid = str(st_folder.get("id") or "")
            state = states[fid] = _folder_state(client.call("GET", "/rest/db/status", {"folder": fid}))
        shown.append({"path": f["path"], "label": f["label"], "state": state})
    links = client.call("GET", "/rest/system/connections") or {}
    online = (links.get("connections") or {}) if isinstance(links, dict) else {}
    admin, who = _is_admin(principal), str(getattr(principal, "username", "") or "").lower()
    kept = _computers()
    computers = []
    for d in client.items("/rest/config/devices"):
        did = str(d.get("deviceID") or "")
        owner = str((kept.get(did) or {}).get("owner") or "")
        if did == me.get("myID") or not (admin or (owner and owner == who)):
            continue
        theirs = [x for x in folders if any(e.get("deviceID") == did for e in x.get("devices") or [])]
        labels = [inside[p]["label"] for x in theirs if (p := os.path.normpath(str(x.get("path") or ""))) in inside]
        up = bool((online.get(did) or {}).get("connected"))
        done = client.call("GET", "/rest/db/completion", {"device": did}) if up else {}
        f_states = [states[str(x.get("id"))] for x in theirs if str(x.get("id")) in states]
        computers.append(
            {
                "id": did,
                "name": str(d.get("name") or (kept.get(did) or {}).get("name") or did[:7]),
                "owner": owner,
                "state": _device_state(up, done, f_states),
                "folders": sorted(labels, key=str.lower),
            }
        )
    computers.sort(key=lambda x: x["name"].lower())
    return {"connected": True, "device_id": str(me.get("myID") or ""), "folders": shown, "computers": computers}


def status(principal: Any) -> dict[str, Any]:
    """Everything the card shows for this person. Never raises for Syncthing's sake: `problem` says why."""
    out: dict[str, Any] = {
        "installed": False,
        "running": False,
        "connected": False,
        "admin": _is_admin(principal),
        "web_port": None,
        "device_id": "",
        "folders": [],
        "computers": [],
        "problem": "",
    }
    try:
        c = find_server()
    except SyncError as e:
        out["problem"] = str(e)
        return out
    if c is None:
        return out
    out.update(installed=True, running=str(c.get("State") or "") == "running", web_port=published(c))
    if not out["running"] or not _key():
        return out
    try:
        out.update(_view(c, principal))
    except Refused as e:
        out["problem"] = str(e)
    except SyncError as e:
        out.update(connected=True, problem=str(e))
    return out


def add_computer(principal: Any, did: str, name: str, paths: list[str]) -> None:
    """Adds a person's computer to Syncthing and shares the folders they picked with it. Only folders
    offered to that person; a computer someone else added only by an administrator."""
    did = device_id(did)
    name = " ".join(str(name or "").split())[:64] or did[:7]
    c = _running()
    picks = {f["path"]: f for f in offered(c, principal)}
    wrong = [p for p in paths if p not in picks]
    if wrong or not paths:
        raise ValueError("Pick at least one of the folders listed.")
    who = str(getattr(principal, "username", "") or "").lower()
    owner = str((_computers().get(did) or {}).get("owner") or "")
    if owner and owner != who and not _is_admin(principal):
        raise PermissionError("Someone else added this computer.")
    client = _client(c)
    if did == str((client.call("GET", "/rest/system/status") or {}).get("myID") or ""):
        raise ValueError("That is this NAS's own ID. Type the computer's ID.")
    client.call("PUT", f"/rest/config/devices/{did}", body={"deviceID": did, "name": name})
    folders = client.items("/rest/config/folders")
    for p in paths:
        inside = picks[p]["inside"]
        found = next((x for x in folders if os.path.normpath(str(x.get("path") or "")) == inside), None)
        if found is None:
            fid = "kb-" + hashlib.sha256(inside.encode()).hexdigest()[:12]
            folder = {"id": fid, "label": picks[p]["label"], "path": inside, "type": "sendreceive"}
            client.call("PUT", f"/rest/config/folders/{fid}", body={**folder, "devices": [{"deviceID": did}]})
            continue
        devices = [e for e in found.get("devices") or [] if isinstance(e, dict)]
        if not any(e.get("deviceID") == did for e in devices):
            fid = quote(str(found.get("id") or ""), safe="")
            client.call("PATCH", f"/rest/config/folders/{fid}", body={"devices": [*devices, {"deviceID": did}]})
    _keep_computer(did, owner or who, name)
    _audit("desktop_sync.computer_added", who, {"computer": name, "folders": len(paths)})


@json_locked(lambda *a, **k: _file())
def _keep_computer(did: str, owner: str, name: str) -> None:
    data = _settings()
    found = data.get("computers")
    kept: dict[str, Any] = found if isinstance(found, dict) else {}
    data["computers"] = {**kept, did: {"owner": owner, "name": name, "added_at": time.time()}}
    atomic_write_json(_file(), data)


def remove_computer(principal: Any, did: str) -> None:
    """Takes a computer out of Syncthing: it stops syncing; the files on both sides stay."""
    did = device_id(did)
    who = str(getattr(principal, "username", "") or "").lower()
    owner = str((_computers().get(did) or {}).get("owner") or "")
    if owner != who and not _is_admin(principal):
        raise PermissionError("Only the person who added this computer, or an administrator, can remove it.")
    _client(_running()).call("DELETE", f"/rest/config/devices/{did}")
    _forget_computer(did)
    _audit("desktop_sync.computer_removed", who, {"computer": did[:7]})


@json_locked(lambda *a, **k: _file())
def _forget_computer(did: str) -> None:
    data = _settings()
    found = data.get("computers")
    kept: dict[str, Any] = found if isinstance(found, dict) else {}
    data["computers"] = {k: v for k, v in kept.items() if k != did}
    atomic_write_json(_file(), data)
