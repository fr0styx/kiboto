"""Kiboto's DLNA media server (owner's decision, 4 Dec 2026): smart TVs and consoles at home browse
and play the films in the folders an administrator picked, with no app.

Off by default, and no folder is picked by default. DLNA has no sign-in: every device on the home
network sees and plays what it serves, guests' phones and children's TVs included, which the
Settings card says before anything is picked. Turning it on and adding a folder are confirmed.

Home network only: the server answers addresses the firewall counts as home (its private ranges
and the networks recorded at the first start of a machine installed from Kiboto's image; IPv4,
never a mesh VPN peer, never loopback, never through a proxy or a tunnel), it listens and
announces on the machine's home network ports only (not containers, VMs, Tailscale or other VPNs),
on a port of its own (dlna_ssdp.HTTP_PORT, and SSDP's 1900), never on Kiboto's web port, so no
public link, Funnel or reverse proxy leads to it. With Kiboto's firewall on, mesh VPN peers are
kept off both ports (firewall.ruleset); DLNA is never one of the services opened to the outside.

How it runs (as the name service and casting do): where Kiboto shares the host's network (Kiboto
OS, where the web process is not root: both ports are above 1024 and joining a multicast group
needs no privilege; or a container on the host network) the app runs the announcer and the server
itself, one of each per home network address, and looks every minute whether the addresses
changed. In a container on Docker's own network a small container of Kiboto's image on the host's
network announces it and passes the TVs' connections on (dlna_ssdp.py, dlna_relay.py: nothing
mounted, as nobody, every capability dropped). Turned off, or when Kiboto stops, it says goodbye
(ssdp:byebye) so TVs drop it from their lists at once.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

from backend import product, runtime
from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json, read_json_cached
from backend.services import dlna_server, dlna_ssdp
from backend.services.dlna_content import MAX_FOLDERS, Library, left_out

STATE_FILE = os.path.join(DATA_DIR, "dlna.json")
HTTP_PORT = dlna_ssdp.HTTP_PORT
SSDP_PORT = dlna_ssdp.PORT
HELPER = "kiboto-dlna"
HELPER_SCRIPT = "/app/backend/services/dlna_ssdp.py"
ELEVATED = {"X-Kiboto-Elevated": "1"}
RECENT_S = 24 * 3600
MAX_DEVICES = 64
CHECK_PORTS_S = 60.0
NO_DOCKER = "Docker is not reachable, so the media server can't be announced."

_lock = threading.RLock()
_seen: dict[str, float] = {}
_run: dict[str, Any] = {"mode": "", "ips": [], "servers": [], "links": [], "threads": [], "stop": None, "error": ""}
GOODBYE_S = 3.0  # how long stopping waits for the announcers' goodbye
_secret: dict[str, str] = {}  # what the helper names on its first line, made once per start of Kiboto


# --- what is kept -----------------------------------------------------------------------------------
def settings() -> dict[str, Any]:
    """{enabled, folders, uuid, update}: off and nothing picked until an administrator says so."""
    data = read_json_cached(STATE_FILE, {}, max_age=3.0)
    data = data if isinstance(data, dict) else {}
    folders = [str(f) for f in data.get("folders") or [] if isinstance(f, str)][:MAX_FOLDERS]
    return {
        "enabled": data.get("enabled") is True,
        "folders": folders,
        "uuid": str(data.get("uuid") or ""),
        "update": int(data.get("update") or 1) if str(data.get("update") or "1").isdigit() else 1,
    }


def checked_folders(paths: list[str]) -> list[str]:
    """The folders as kept: each one's real path inside the storage folders, never an app folder,
    a hidden, encrypted or private one; raises ValueError for one that isn't."""
    from backend import places
    from backend.fsutil import in_storage

    out: list[str] = []
    for p in paths[: MAX_FOLDERS + 1]:
        real = in_storage(str(p)) if isinstance(p, str) and p.startswith("/") else None
        private = real is not None and places.home_owner(real) is not None  # a person's folder (FM-25a)
        if not real or private or left_out(real) or not os.path.isdir(real):
            raise ValueError(f"{p} is not a storage folder Kiboto can share with TVs.")
        if real not in out:
            out.append(real)
    if len(out) > MAX_FOLDERS:
        raise ValueError(f"Pick up to {MAX_FOLDERS} folders.")
    return out


def added(folders: list[str]) -> list[str]:
    """The folders in `folders` that are not shared yet (they need a confirmation)."""
    have = settings()["folders"]
    return [f for f in folders if os.path.normpath(f) not in have]


def save(enabled: bool | None = None, folders: list[str] | None = None) -> dict[str, Any]:
    """Changes the setting and makes the server match it. Raises ValueError for a folder it can't share."""
    picked = checked_folders(folders) if folders is not None else None
    with locked_json(STATE_FILE):
        data = read_json(STATE_FILE, {})
        data = data if isinstance(data, dict) else {}
        if enabled is not None:
            data["enabled"] = bool(enabled)
        if picked is not None and picked != data.get("folders"):
            data["folders"] = picked
            data["update"] = int(data.get("update") or 1) + 1  # TVs read the lists again
        if not data.get("uuid"):
            data["uuid"] = str(uuid.uuid4())
        atomic_write_json(STATE_FILE, data)
    return apply()


# --- who may ask ----------------------------------------------------------------------------------
def home_networks() -> list[str]:
    """The IPv4 networks the firewall counts as home (private ranges, and those recorded at the
    first start of a machine installed from Kiboto's image)."""
    from backend.services import firewall

    v4, _v6 = firewall.home(onlink=())
    return [str(n) for n in v4]


def allowed(address: str) -> bool:
    """A device on the home network: an IPv4 address in a home network, not this machine's loopback,
    not a mesh VPN peer (unless its range was recorded as home)."""
    return dlna_ssdp.home_check(home_networks())(address)


def client_check(ttl: float = 60.0) -> Callable[[str], bool]:
    """Who may use the server and be answered: a device at home (allowed), never this machine
    itself nor an address on one of its container or VM bridges, where an app or a tunnel app would
    read every picked folder without a sign-in. Decided once a minute per address (a TV asks for
    many ranges, and the bridges are read from the system)."""
    held: dict[str, tuple[float, bool]] = {}

    def ok(address: str) -> bool:
        if not allowed(address):
            return False
        now = time.monotonic()
        seen = held.get(address)
        if seen is not None and now - seen[0] < ttl:
            return seen[1]
        from backend.services import console_shares, mdns_responder

        verdict = address not in mdns_responder.lan_ips() and not console_shares.on_app_bridge(address)
        if len(held) >= 256:
            held.clear()
        held[address] = (now, verdict)
        return verdict

    return ok


def saw(address: str) -> None:
    now = time.time()
    with _lock:
        _seen[address] = now
        if len(_seen) > MAX_DEVICES:
            for old in sorted(_seen, key=_seen.__getitem__)[: len(_seen) - MAX_DEVICES]:
                del _seen[old]


def recent_devices(now: float | None = None) -> int:
    now = time.time() if now is None else now
    with _lock:
        return sum(1 for t in _seen.values() if now - t <= RECENT_S)


def friendly_name() -> str:
    """How TVs list the server: "Kiboto (<the machine's name>)"; "Kiboto" while it has the default name."""
    from backend.services import nas_name

    name = nas_name.config()["name"]
    return product.NAME if name == nas_name.DEFAULT_NAME else f"{product.NAME} ({name})"


def current() -> dlna_server.Current:
    st = settings()
    return dlna_server.Current(friendly_name(), st["uuid"], st["folders"], st["update"])


# --- where it runs ------------------------------------------------------------------------------------
def _self() -> dict[str, Any]:
    from backend.services import nas_name

    return nas_name._self()


def on_host_network() -> bool:
    if runtime.native():
        return True
    return ((_self().get("HostConfig") or {}).get("NetworkMode") or "") == "host"


def lan_ips() -> list[str]:
    return [ip for ip in dlna_ssdp.lan_ips() if allowed(ip)]


def _app(check: Callable[[str], bool] | None = None) -> dlna_server.App:
    return dlna_server.App(current, check or client_check(), saw)


def _start_here(ips: list[str]) -> None:
    """The announcer and the server on each home network address of the machine."""
    stop = threading.Event()
    servers: list[dlna_server.Server] = []
    links: list[Any] = []
    threads: list[threading.Thread] = []
    errors: list[str] = []
    uid = settings()["uuid"]
    check = client_check()
    for ip in ips:
        try:
            server = dlna_server.Server((ip, HTTP_PORT), _app(check))
        except OSError as e:
            errors.append(f"Port {HTTP_PORT} on {ip} is taken by another program.")
            logger.warning("[DLNA] not serving on %s: %s", ip, e)
            continue
        servers.append(server)
        dlna_server.serve(server)
        try:
            link = dlna_ssdp.Link(ip)
        except OSError as e:
            errors.append(f"Port {SSDP_PORT} on {ip} is taken, so TVs may not find the server.")
            logger.warning("[DLNA] not announcing on %s: %s", ip, e)
            continue
        links.append(link)
        a = dlna_ssdp.Announcer(ip, uid, link, check, HTTP_PORT, on_ask=saw)
        t = threading.Thread(target=a.serve, args=(stop,), daemon=True, name=f"dlna-ssdp-{ip}")
        t.start()
        threads.append(t)
    if not ips:
        errors.append("No home network port with an address was found.")
    _run.update(mode="self", ips=[str(s.server_address[0]) for s in servers], servers=servers, links=links)
    _run.update(threads=threads, stop=stop)
    _run["error"] = " ".join(errors)
    threading.Thread(target=_watch_ports, args=(stop, sorted(ips)), daemon=True, name="dlna-ports").start()
    logger.info("[DLNA] serving %s on %s", friendly_name(), ", ".join(_run["ips"]) or "no address")


def _watch_ports(stop: threading.Event, ips: list[str]) -> None:
    """Starts again on the new addresses when the machine's home network addresses change."""
    while not stop.wait(CHECK_PORTS_S):
        if sorted(lan_ips()) != ips:
            logger.info("[DLNA] the machine's addresses changed; starting again")
            threading.Thread(target=apply, args=(True,), daemon=True, name="dlna-restart").start()
            return


def _stop_here() -> None:
    stop = _run.get("stop")
    if stop is not None:
        stop.set()
    for t in _run.get("threads") or []:
        t.join(GOODBYE_S)  # each announcer says goodbye before its port closes
    for server in _run.get("servers") or []:
        dlna_server.close(server)
    for link in _run.get("links") or []:
        link.close()
    _run.update(mode="", ips=[], servers=[], links=[], threads=[], stop=None, error="")


# --- the helper on the host's network (a Companion on Docker's own network) ---------------------------
def _docker(method: str, path: str, body: Any = None, headers: dict[str, str] | None = None) -> tuple[int, Any]:
    from backend import docker_client

    try:
        return docker_client.request(method, path, body, headers=headers)
    except docker_client.DockerUnavailable:
        return 0, None


def own_address(me: dict[str, Any]) -> str:
    """Kiboto's own address on Docker's network, where the helper passes connections to."""
    for net in ((me.get("NetworkSettings") or {}).get("Networks") or {}).values():
        ip = str((net or {}).get("IPAddress") or "")
        if ip:
            return ip
    return ""


def helper_spec(image: str, uid: str, target: str, secret: str, nets: list[str]) -> dict[str, Any]:
    cmd = [HELPER_SCRIPT, "--uuid", uid, "--http-port", str(HTTP_PORT), "--relay-to", f"{target}:{HTTP_PORT}"]
    for n in nets:
        cmd += ["--home", n]
    want: dict[str, Any] = {
        "Image": image,
        "Entrypoint": ["python3"],
        "Cmd": cmd,
        "Env": [f"{dlna_ssdp.RELAY_ENV}={secret}"],
        "User": "65534:65534",
        "Healthcheck": {"Test": ["NONE"]},
        "HostConfig": {
            "NetworkMode": "host",
            "ReadonlyRootfs": True,
            "CapDrop": ["ALL"],
            "SecurityOpt": ["no-new-privileges:true"],
            "Memory": 96 * 1024 * 1024,
            "PidsLimit": 128,
            "RestartPolicy": {"Name": "unless-stopped"},
        },
    }
    fingerprint = hashlib.sha256(json.dumps(want, sort_keys=True).encode()).hexdigest()[:16]
    want["Labels"] = {"app": HELPER, "managed-by": product.CONTAINER, "kiboto.config": fingerprint}
    return want


def _remove_helper() -> None:
    code, _ = _docker("GET", f"/containers/{HELPER}/json")
    if code == 200:
        _docker("POST", f"/containers/{HELPER}/stop?t=3")  # it says goodbye first
        _docker("DELETE", f"/containers/{HELPER}?force=true")


def _start_helper() -> None:
    """The server inside Kiboto's container (relay connections only), and the helper outside."""
    me = _self()
    target = own_address(me)
    if not me or not target:
        _run.update(mode="helper", error=NO_DOCKER)
        return
    secret = _secret.get("value") or secrets.token_urlsafe(24)
    try:
        server = dlna_server.Server(("0.0.0.0", HTTP_PORT), _app(), secret=secret)  # noqa: S104 (unpublished)
    except OSError as e:
        logger.warning("[DLNA] the media server could not listen: %s", e)
        _run.update(mode="helper", error=f"Port {HTTP_PORT} is taken inside Kiboto's container.")
        return
    dlna_server.serve(server)
    image = (me.get("Config") or {}).get("Image") or product.IMAGE + ":latest"
    want = helper_spec(image, settings()["uuid"], target, secret, home_networks())
    _remove_helper()
    created, resp = _docker("POST", f"/containers/create?name={HELPER}", want, ELEVATED)
    started = _docker("POST", f"/containers/{HELPER}/start")[0] if created in (200, 201) else 0
    error = "" if started in (204, 304) else "The helper on the host's network could not be started."
    if error:
        logger.warning("[DLNA] the helper could not be started: %s %s", created, str(resp)[:200])
    _run.update(mode="helper", ips=[], servers=[server], links=[], threads=[], stop=None, error=error)
    _secret["value"] = secret


# --- turning it on and off ----------------------------------------------------------------------------
def apply(restart: bool = False) -> dict[str, Any]:
    """Makes the server match the setting: started, started again (new addresses), or stopped."""
    with _lock:
        st = settings()
        if restart or not st["enabled"]:
            stop()
        if st["enabled"] and not _run["mode"]:
            if on_host_network():
                _start_here(lan_ips())
            else:
                _start_helper()
    return status()


def stop() -> None:
    """Goodbye to the TVs, and the ports closed (turned off, or Kiboto stopping)."""
    with _lock:
        mode = _run["mode"]
        _stop_here()
        if mode == "helper":
            _remove_helper()


def start_soon() -> None:
    """At startup, on a thread: brought back as it was left (nothing happens while it is off)."""

    def run() -> None:
        try:
            if settings()["enabled"]:
                apply()
        except (OSError, ValueError, KeyError, TypeError):
            logger.warning("[DLNA] the media server could not be started", exc_info=True)

    threading.Thread(target=run, name="dlna", daemon=True).start()


def suggested() -> list[dict[str, Any]]:
    """Folders worth offering: the folders Kib reads (only folders in Kib's index show files on a TV),
    then other folders the index knows that hold videos. Nothing is listed on a drive."""
    try:
        from backend.services import rag_engine

        engine = rag_engine._RAG_ENGINE
        watched = [os.path.normpath(str(p)) for p in (engine.get_config().get("watched_paths") or [])] if engine else []
    except (OSError, ValueError, AttributeError) as e:
        logger.info("[DLNA] Kib's folders could not be read: %s", e)
        watched = []
    return Library([]).suggested([w for w in watched if not left_out(w)])


def status() -> dict[str, Any]:
    st = settings()
    folders = [{"path": f, "name": os.path.basename(f) or f} for f in st["folders"]]
    return {
        "enabled": st["enabled"],
        "folders": folders,
        "name": friendly_name(),
        "running": bool(_run["mode"]) and not (_run["mode"] == "helper" and _run["error"]),
        "how": _run["mode"] or ("self" if st["enabled"] else ""),
        "addresses": list(_run["ips"]),
        "port": HTTP_PORT,
        "devices_recent": recent_devices(),
        "error": _run["error"],
    }
