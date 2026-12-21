"""A machine's remote desktop with sound, through guacd (ADR 0017), and what each machine keeps
for it and for the SPICE desktop app (services/vm_spice.py).

guacd, Apache Guacamole's RDP gateway, runs in a container of its own, kiboto-guacd, only while an
admin has turned Remote desktop on (confirmed): no published port, all capabilities dropped,
reachable only from Kiboto (its Docker network, or the host's loopback address, the way ClamAV is).
Kiboto speaks to it through its own tunnel (services/guac_tunnel.py); the browser never does.

Guest passwords are typed for each session. A person may tick "Remember for this machine": the
account name and the password are then kept sealed (secret_box) in vm_desktop.json, used only by
Kiboto to open the machine's remote desktop, and forgotten on request or with the machine. They are
sealed only once the session has opened (guac_tunnel's first frame), so a password the machine
refused never replaces a kept one. A session ticket ("zdt_…", single use, 60 seconds) holds the
password in memory only until guacd has it, or until it runs out unused. Nothing here wakes a drive or touches the pools.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
import time
from typing import Any

from backend import product, runtime, secret_box
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import vm_spice

CONTAINER = "kiboto-guacd"
# Apache-2.0; the release of the vendored browser client (guacamole-common-js 1.6.0). Pinned to its
# digest by image_ref.pinned once scripts/pin_catalog_images.py has listed it (it lists this image)
IMAGE = "guacamole/guacd:1.6.0"
PORT = 4822
RDP_PORT = 3389
TICKET_PREFIX = "zdt_"
TICKET_SECS = 60
_TICKETS: dict[str, dict[str, Any]] = {}
_tickets_lock = threading.Lock()


class DesktopError(RuntimeError):
    """Remote desktop can't be started or opened (said to the person as it is)."""


def _file() -> str:
    return vm_spice.settings_file()


def _data() -> dict[str, Any]:
    data = read_json(_file(), {})
    return data if isinstance(data, dict) else {}


def enabled() -> bool:
    return bool(_data().get("guacd"))


def machine(vm_id: str) -> dict[str, Any]:
    """What a machine keeps: its RDP port, sound, the SPICE desktop app, a remembered account."""
    raw = (_data().get("machines") or {}).get(vm_id)
    m = raw if isinstance(raw, dict) else {}
    return {
        "rdp_port": int(m.get("rdp_port") or RDP_PORT),
        "audio": m.get("audio") is not False,
        "spice": bool(m.get("spice")),
        "spice_usb": vm_spice.kept_usb(m),
        "spice_screens": vm_spice.kept_screens(m),
        "remembered": bool(m.get("secret")),
        "user": str(m.get("user") or "") if m.get("secret") else "",
    }


def _change(vm_id: str, changes: dict[str, Any], drop: tuple[str, ...] = ()) -> dict[str, Any]:
    with locked_json(_file()):
        data = _data()
        machines = data.setdefault("machines", {})
        m = machines.get(vm_id) if isinstance(machines.get(vm_id), dict) else {}
        m.update(changes)
        for k in drop:
            m.pop(k, None)
        machines[vm_id] = m
        atomic_write_json(_file(), data)
    return machine(vm_id)


def set_machine(
    vm_id: str,
    rdp_port: int | None = None,
    audio: bool | None = None,
    spice: bool | None = None,
    spice_usb: int | None = None,
    spice_screens: int | None = None,
):
    """Changes what is given; SPICE's USB slots and screens (ADR 0031 B4) only to values it takes."""
    given = (("rdp_port", rdp_port), ("audio", audio), ("spice", spice))
    changes = {k: v for k, v in given if v is not None}
    if spice_usb is not None:
        changes["spice_usb"] = vm_spice.kept_usb({"spice_usb": spice_usb})
    if spice_screens is not None:
        changes["spice_screens"] = vm_spice.kept_screens({"spice_screens": spice_screens})
    return _change(vm_id, changes)


def remember(vm_id: str, user: str, password: str) -> None:
    _change(vm_id, {"user": user, "secret": secret_box.seal(password)})


def remember_session(entry: dict[str, Any]) -> None:
    """A ticket's session has opened: keep its account when the person ticked "Remember"."""
    params = entry.get("params") or {}
    if not (entry.get("remember") and params.get("password")):
        return
    try:
        remember(str(entry["vm_id"]), str(params.get("username") or ""), str(params["password"]))
    except (OSError, secret_box.SecretBoxError):  # the session goes on; only the keeping failed
        logger.warning("[Desktop] the password for machine %s could not be kept", entry.get("vm_id"), exc_info=True)


def forget(vm_id: str) -> dict[str, Any]:
    return _change(vm_id, {}, drop=("user", "secret"))


def forget_machine(vm_id: str) -> None:
    """The machine was deleted: everything kept for it goes."""
    with locked_json(_file()):
        data = _data()
        if vm_id in (data.get("machines") or {}):
            data["machines"].pop(vm_id, None)
            atomic_write_json(_file(), data)


# what a machine's backup carries of it: its settings, never a remembered account
IN_BACKUP = ("rdp_port", "audio", "spice", "spice_usb", "spice_screens")


def for_backup(vm_id: str) -> dict[str, Any]:
    """The machine's own settings, for its backup ({} when it has none kept)."""
    raw = (_data().get("machines") or {}).get(vm_id)
    return {k: raw[k] for k in IN_BACKUP if k in raw} if isinstance(raw, dict) else {}


def from_backup(vm_id: str, saved: Any) -> None:
    """A restored machine gets the settings its backup carried, when nothing is kept for it now (it
    was deleted, or is restored as a new machine). An older backup carries none: nothing changes."""
    if not isinstance(saved, dict) or vm_id in (_data().get("machines") or {}):
        return
    port = saved.get("rdp_port")
    changes = {k: saved[k] for k in ("audio", "spice") if isinstance(saved.get(k), bool)}
    if type(port) is int and 1 <= port <= 65535:
        changes["rdp_port"] = port
    if "spice_usb" in saved:
        changes["spice_usb"] = vm_spice.kept_usb(saved)
    if "spice_screens" in saved:
        changes["spice_screens"] = vm_spice.kept_screens(saved)
    if changes:
        _change(vm_id, changes)


def remembered(vm_id: str) -> tuple[str, str]:
    raw = (_data().get("machines") or {}).get(vm_id) or {}
    if not isinstance(raw, dict) or not raw.get("secret"):
        return "", ""
    try:
        return str(raw.get("user") or ""), secret_box.unseal(str(raw["secret"]))
    except secret_box.SecretBoxError:
        logger.warning("[Desktop] the remembered password of machine %s can't be unsealed", vm_id)
        return "", ""


# ---- session tickets ----


def _prune(now: float) -> None:
    """Drops every ticket past its time (with its password). Call with _tickets_lock held."""
    for k in [k for k, v in _TICKETS.items() if v["expires_at"] <= now]:
        _TICKETS.pop(k, None)


def _drop_expired() -> None:
    with _tickets_lock:
        _prune(time.time())


def _expire_later() -> None:
    """A ticket nobody takes (the window closed while it was on its way, a tunnel that never
    connected) is dropped when it runs out, not when the next ticket is made."""
    timer = threading.Timer(TICKET_SECS + 1, _drop_expired)
    timer.daemon = True
    timer.start()


def issue_ticket(
    vm_id: str, user_id: str, params: dict[str, str], screen: dict[str, Any], remember: bool = False
) -> str:
    ticket = TICKET_PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    with _tickets_lock:
        _prune(now)
        _TICKETS[ticket] = {
            "vm_id": vm_id,
            "user_id": user_id,
            "params": params,
            "screen": screen,
            "remember": remember,
            "expires_at": now + TICKET_SECS,
        }
    _expire_later()
    return ticket


def take_ticket(ticket: str | None, vm_id: str) -> dict[str, Any] | None:
    """The session a ticket was made for (used up now), or None."""
    if not ticket or not ticket.startswith(TICKET_PREFIX):
        return None
    with _tickets_lock:
        entry = _TICKETS.pop(ticket, None)
        _prune(time.time())
    if not entry or entry["vm_id"] != vm_id or entry["expires_at"] <= time.time():
        return None
    return entry


# ---- the guacd container ----


def _docker(method: str, path: str, body: dict | None = None) -> tuple[int, Any]:
    from backend.services.container_mutator import docker_request

    try:
        return docker_request(method, path, body=body)
    except (OSError, RuntimeError):
        logger.debug("[Desktop] Docker did not answer %s %s", method, path, exc_info=True)
        return 0, None


def _self() -> dict[str, Any]:
    from backend.services import nas_name

    return nas_name._self()


def _network(me: dict[str, Any]) -> str:
    from backend.services import tool_network

    return tool_network.network_for(me)


def address(me: dict[str, Any] | None = None) -> tuple[str, int]:
    """Where Kiboto reaches guacd: on a shared Docker network (tool_network: by name, or by its
    address on Kiboto's helper network when Kiboto is on Docker's default bridge), else the host's
    loopback."""
    from backend.services import tool_network

    me = me if me is not None else _self()
    return tool_network.address(me, CONTAINER, PORT, _docker)


def desired(me: dict[str, Any]) -> dict[str, Any]:
    from backend.services.image_ref import pinned

    want: dict[str, Any] = {
        "Image": pinned(IMAGE),
        "Env": ["GUACD_LOG_LEVEL=info"],
        "HostConfig": {
            "RestartPolicy": {"Name": "unless-stopped"},
            "SecurityOpt": ["no-new-privileges:true"],
            "CapDrop": ["ALL"],
            "Memory": 1024 * 1024 * 1024,
            "Tmpfs": {"/tmp": "rw,noexec,nosuid,size=64m"},
        },
    }
    net = _network(me)
    if net:
        want["HostConfig"]["NetworkMode"] = net
    else:  # no shared network: guacd answers on the host's loopback only, never the LAN
        want["ExposedPorts"] = {f"{PORT}/tcp": {}}
        want["HostConfig"]["PortBindings"] = {f"{PORT}/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(PORT)}]}
    fingerprint = hashlib.sha256(json.dumps(want, sort_keys=True).encode()).hexdigest()[:16]
    want["Labels"] = {"app": CONTAINER, "managed-by": product.CONTAINER, "kiboto.config": fingerprint}
    return want


def _ensure_container() -> None:
    from backend.services import tool_network
    from backend.services.container_mutator import pull_container_image

    me = _self()
    if not me and not runtime.native():
        raise DesktopError("Docker didn't answer, so the remote desktop service can't be started.")
    try:
        tool_network.ensure_joined(me, _docker)  # Docker's default bridge: a network for Kiboto and guacd
    except RuntimeError as e:
        raise DesktopError(f"The remote desktop service can't be reached from Kiboto: {e}") from None
    want = desired(me)
    code, info = _docker("GET", f"/containers/{CONTAINER}/json")
    if code == 200 and isinstance(info, dict):
        if (info.get("Config") or {}).get("Labels", {}).get("kiboto.config") == want["Labels"]["kiboto.config"]:
            if not (info.get("State") or {}).get("Running"):
                _docker("POST", f"/containers/{CONTAINER}/start")
            return
        _remove_container()
    try:
        pull_container_image(want["Image"])
    except RuntimeError as e:
        raise DesktopError(f"The remote desktop service couldn't be downloaded: {e}") from None
    created, resp = _docker("POST", f"/containers/create?name={CONTAINER}", want)
    if created not in (200, 201):
        logger.warning("[Desktop] Could not create %s: %s %s", CONTAINER, created, resp)
        raise DesktopError("The remote desktop service could not be created.")
    _docker("POST", f"/containers/{CONTAINER}/start")


def rejoin() -> None:
    """At Kiboto's start: when Remote desktop is on, Kiboto joins guacd's network again (tool_network)."""
    from backend.services import tool_network

    if enabled():
        tool_network.rejoin(_self(), _docker, "The remote desktop service")


def _remove_container() -> None:
    _docker("POST", f"/containers/{CONTAINER}/stop?t=5")
    _docker("DELETE", f"/containers/{CONTAINER}?force=true")


def turn(on: bool, actor: str = "") -> dict[str, Any]:
    """Starts guacd (on) or removes it (off); the setting is kept either way."""
    with locked_json(_file()):
        data = _data()
        data["guacd"] = bool(on)
        atomic_write_json(_file(), data)
    if on:
        _ensure_container()
    else:
        _remove_container()
    from backend.users_db import log_security_event

    log_security_event("vm_desktop.enable" if on else "vm_desktop.disable", "success", actor_username=actor or None)
    return status()


def status() -> dict[str, Any]:
    """Says running only when Kiboto can open a connection to guacd: a container that runs where
    Kiboto can't reach it is "not reachable", not running."""
    from backend.services import tool_network

    running = reachable = False
    if enabled():
        code, info = _docker("GET", f"/containers/{CONTAINER}/json")
        up = code == 200 and isinstance(info, dict) and bool((info.get("State") or {}).get("Running"))
        reachable = up and tool_network.reachable(address())
        running = reachable
    # the browser's side is Apache Guacamole's guacamole-common-js, vendored in frontend/vendor/
    return {"enabled": enabled(), "running": running, "reachable": reachable, "image": IMAGE, "browser_client": True}
