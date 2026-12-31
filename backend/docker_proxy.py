"""
Docker API proxy with an allow-list (SEC-09).

The web process no longer talks to /var/run/docker.sock directly. It talks to this
proxy, which runs as its own process and forwards only the Docker API calls the app
uses. Everything else (swarm, plugins, secrets, image build/load/import, commit,
container export, …) is refused with 403. One image may be exported by name (GET
/images/{name}/get): the app image scan reads it into Kiboto's data folder for Trivy,
which itself never gets a Docker socket (ADR 0009); several at once (/images/get) are not.

Creating a container (or an exec) that could take over the host needs the request
header `X-Kiboto-Elevated: 1`. Only flows the user confirms send it (installing an
app after its security review, recreating an existing container, the self-updater),
and Kiboto's own helpers (the tier mover, the app image scan's Trivy run).
Every elevated request is written to data/docker-proxy-audit.log.

Elevated means any of: privileged, host PID/IPC/user namespace, dangerous
capabilities, seccomp/AppArmor disabled, raw block devices, or bind mounts of the
Docker socket, "/", /etc, /boot, /root, /proc, /sys, /dev, /var/lib/docker, /usr.

Run with `python -m backend.docker_proxy`. backend.main starts it under the
supervisor and points the app at it via KIBOTO_DOCKER_SOCK.

In the Companion's install files it runs in a container of its own, kiboto-docker
(OSIMAGE-14): that container holds the Docker socket, Kiboto's own container has
none and reaches Docker only through this proxy's socket in a folder both share. The
audit log then goes to that container's own folder (AUDIT_DIR), which Kiboto can't
write, and each elevated request is printed to its log (`docker logs kiboto-docker`).
It answers VERSION_PATH itself with the build it runs: Kiboto asks at start and says so when
the two containers differ (backend/services/docker_box.py).
"""

import asyncio
import contextlib
import grp
import hashlib
import hmac
import json
import logging
import os
import pwd
import re
import secrets
import socket
import stat
import struct
import time
import urllib.parse
from collections.abc import Callable
from typing import Any

from backend import legacy_names

logger = logging.getLogger("Kiboto.docker_proxy")
USER = "kiboto"
UPSTREAM = legacy_names.getenv("KIBOTO_DOCKER_UPSTREAM", "/var/run/docker.sock")
LISTEN = legacy_names.getenv("KIBOTO_DOCKER_PROXY_SOCK", "/run/kiboto/docker.sock")
ELEVATED_HEADER = "x-kiboto-elevated"
ELEVATION_TICKET_HEADER = "x-kiboto-elevation-ticket"
TICKET_KEY_PATH = "/run/kiboto-door/docker-ticket.key"
# the kiboto-docker container's own folder for the audit log; where it is missing (the proxy runs
# beside Kiboto, in its container or under the host door) the log goes to Kiboto's data folder
AUDIT_DIR = "/var/log/kiboto-docker"
# answered by the proxy itself, never passed to Docker: the build it runs, so Kiboto can tell at start
# whether the kiboto-docker container is the same version as itself (backend/services/docker_box.py)
VERSION_PATH = "/_kiboto/version"
_EPHEMERAL_TICKET_KEY = secrets.token_bytes(32)
_USED_TICKET_NONCES: dict[str, float] = {}
_BUILTIN_ELEVATED_IMAGES = (
    "ghcr.io/fr0styx/kiboto",
    "openvino/model_server",
    "docker.io/openvino/model_server",
    "ollama/ollama",
    "docker.io/ollama/ollama",
    "tailscale/tailscale",
    "docker.io/tailscale/tailscale",
    "netbirdio/netbird",
    "docker.io/netbirdio/netbird",
)
MAX_HEAD = 64 * 1024
MAX_POLICY_BODY = 4 * 1024 * 1024

_ID = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_IMG = r"[A-Za-z0-9][A-Za-z0-9_./:@-]*"
ALLOW: dict[str, list[str]] = {
    "GET": [
        r"/_ping",
        r"/version",
        r"/info",
        r"/events",
        r"/system/df",
        r"/containers/json",
        rf"/containers/{_ID}/(json|logs|stats|top|changes|archive)",
        r"/images/json",
        rf"/images/{_IMG}/(json|history|get)",
        rf"/distribution/{_IMG}/json",
        r"/networks",
        rf"/networks/{_ID}",
        r"/volumes",
        rf"/volumes/{_ID}",
        rf"/exec/{_ID}/json",
    ],
    "HEAD": [r"/_ping", rf"/containers/{_ID}/archive"],
    "POST": [
        r"/containers/create",
        r"/containers/prune",
        rf"/containers/{_ID}/(start|stop|restart|kill|pause|unpause|update|rename|wait|resize|exec|attach)",
        rf"/exec/{_ID}/(start|resize)",
        r"/images/create",
        r"/images/prune",
        rf"/images/{_IMG}/tag",
        r"/networks/create",
        r"/networks/prune",
        rf"/networks/{_ID}/(connect|disconnect)",
        r"/volumes/create",
        r"/volumes/prune",
        r"/build/prune",
    ],
    # Writing files into a container (compose stack files)
    "PUT": [rf"/containers/{_ID}/archive"],
    "DELETE": [rf"/containers/{_ID}", rf"/images/{_IMG}", rf"/networks/{_ID}", rf"/volumes/{_ID}"],
}
_ALLOW_RE = {m: re.compile("^(?:" + "|".join(p) + ")$") for m, p in ALLOW.items()}
_VERSION_PREFIX = re.compile(r"^/v\d+\.\d+(?=/)")

DANGEROUS_CAPS = {
    "ALL",
    "SYS_ADMIN",
    "SYS_MODULE",
    "SYS_PTRACE",
    "SYS_RAWIO",
    "SYS_BOOT",
    "DAC_READ_SEARCH",
    "BPF",
    "PERFMON",
    "MAC_ADMIN",
}
HOST_PATHS = (
    "/etc",
    "/boot",
    "/root",
    "/proc",
    "/sys",
    "/dev",
    "/var",
    "/usr",
    "/bin",
    "/sbin",
    "/lib",
    "/lib32",
    "/lib64",
    "/libx32",
    "/opt",
    "/home",
    "/srv",
    "/var/run",
    "/run",
)
# Where shared folders and apps' folders live: a bind under one of these is judged by where it
# really leads (a link left in a shared folder can point at /etc), not by its name; /home or /srv
# holding a storage root (a plain Linux machine's pool) stays allowed through this list.
STORAGE_ROOTS_EXTRA = ("/mnt", "/media")
SAFE_HOST_PATHS = (
    "/etc/localtime",
    "/etc/timezone",
    "/dev/dri",
    "/dev/net/tun",
    "/dev/snd",
    "/dev/bus/usb",
    "/dev/serial",
    "/dev/fuse",
)
SAFE_DEVICE_RE = re.compile(
    r"^/dev/(dri(/.*)?|net/tun|snd(/.*)?|bus/usb(/.*)?|serial/.*|ttyUSB\d+|ttyACM\d+|video\d+|fuse|hidraw\d+|apex_\d+|kfd)$"
)


def normalize_path(target: str) -> tuple[str, str] | None:
    """Splits a request target into (path, query); None if it's unsafe to route."""
    parts = urllib.parse.urlsplit(target)
    path = parts.path
    if not path.startswith("/") or "%" in path or "//" in path or "\\" in path:
        return None
    if any(seg in (".", "..") for seg in path.split("/")):
        return None
    return _VERSION_PREFIX.sub("", path), parts.query


def ticket_target(target: str) -> str:
    """What an elevation ticket is bound to: the path without the API version, with its query (a
    create's ?name=). The root service mints on it and the proxy verifies on it, so both sides bind
    the same text; "" for a target the proxy would refuse anyway."""
    norm = normalize_path(target)
    if norm is None:
        return ""
    path, query = norm
    return f"{path}?{query}" if query else path


def endpoint_allowed(method: str, path: str) -> bool:
    rx = _ALLOW_RE.get(method.upper())
    return bool(rx and rx.match(path))


# Docker reads a body's keys the way Go does: a key names a field whatever its case, and two
# Unicode letters fold to s and k. The proxy reads only Docker's own spelling, so before a body is
# judged every key it reads is renamed to that spelling, an object naming one field twice (in any
# case) is refused, and what is forwarded is the body that was judged, written out again (OS9-1).
class BodyRefused(ValueError):
    """A request body the proxy will not judge, so never forwards."""


_FOLD = str.maketrans({"ſ": "s", "K": "k"})
_DRIVER_OPTS: dict[str, Any] = {"type": None, "o": None, "device": None, "size": None}
_DEVICE: dict[str, Any] = {"PathOnHost": None, "PathInContainer": None, "CgroupPermissions": None}
_MOUNT: dict[str, Any] = {
    "Type": None,
    "Source": None,
    "Target": None,
    "VolumeOptions": {"DriverConfig": {"Name": None, "Options": _DRIVER_OPTS}},
}
_HOST_CONFIG: dict[str, Any] = {
    **dict.fromkeys(("Privileged", "PidMode", "IpcMode", "UsernsMode", "UTSMode", "NetworkMode", "CgroupnsMode")),
    **dict.fromkeys(("VolumesFrom", "CapAdd", "SecurityOpt", "Binds", "DeviceCgroupRules")),
    "Mounts": [_MOUNT],
    "Devices": [_DEVICE],
}
_CREATE: dict[str, Any] = {"Image": None, "Entrypoint": None, "Cmd": None, "User": None, "HostConfig": _HOST_CONFIG}
_BODY_SCHEMAS: tuple[tuple[re.Pattern[str], dict[str, Any]], ...] = (
    (re.compile(r"^/containers/create$"), _CREATE),
    (re.compile(rf"^/containers/{_ID}/exec$"), {"Privileged": None, "User": None, "Cmd": None}),
    (re.compile(rf"^/containers/{_ID}/update$"), {"Devices": [_DEVICE], "DeviceCgroupRules": None}),
    (re.compile(r"^/volumes/create$"), {"Name": None, "Driver": None, "DriverOpts": _DRIVER_OPTS}),
)


def _fold(key: str) -> str:
    return key.translate(_FOLD).lower()


def body_schema(path: str) -> dict[str, Any] | None:
    """The fields the proxy judges in this request's body; None for a request it forwards unread."""
    return next((schema for rx, schema in _BODY_SCHEMAS if rx.match(path)), None)


def _once_each(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise BodyRefused("the request body names one setting twice")
        out[key] = value
    return out


def _not_a_number(_word: str) -> Any:
    raise BodyRefused("request body is not JSON")


def _canon_value(value: Any, child: Any, where: str) -> Any:
    if child is None or value is None:
        return value
    if isinstance(child, list):
        if not isinstance(value, list):
            raise BodyRefused(f"{where} must be a list")
        return [_canon(v, child[0], where) if isinstance(v, dict) else v for v in value]
    if not isinstance(value, dict):
        raise BodyRefused(f"{where} must be an object")
    return _canon(value, child, where)


def _canon(obj: dict[str, Any], schema: dict[str, Any], where: str) -> dict[str, Any]:
    names = {_fold(n): n for n in schema}
    seen: set[str] = set()
    out: dict[str, Any] = {}
    for key, value in obj.items():
        folded = _fold(key)
        if folded in seen:
            raise BodyRefused(f"{where or 'the request body'} names one setting twice")
        seen.add(folded)
        name = names.get(folded, key)
        out[name] = _canon_value(value, schema.get(name), f"{where}.{name}" if where else name)
    return out


def canonical_body(path: str, body: bytes | None) -> tuple[dict[str, Any], bytes]:
    """(the body as Docker will read it, the bytes to forward). Raises BodyRefused for a body that
    isn't one JSON object, names a setting twice, or puts container settings outside HostConfig
    (older Docker reads those there too)."""
    schema = body_schema(path) or {}
    try:
        parsed = json.loads(body or b"{}", object_pairs_hook=_once_each, parse_constant=_not_a_number)
        if not isinstance(parsed, dict):
            raise BodyRefused("request body is not a JSON object")
        out = _canon(parsed, schema, "")
        if schema is _CREATE and any(_fold(k) in {_fold(n) for n in _HOST_CONFIG} for k in out):
            raise BodyRefused("container settings belong in HostConfig")
        forward = json.dumps(out, separators=(",", ":")).encode() if body and body.strip() else b""
    except RecursionError:
        raise BodyRefused("request body is nested too deeply") from None
    except BodyRefused:
        raise
    except ValueError:
        raise BodyRefused("request body is not JSON") from None
    return out, forward


def _bind_source(bind: str) -> str:
    return bind.split(":", 1)[0] if ":" in bind else bind


def _app_folders() -> list[str]:
    """Kiboto's own data and install folders (users.db, secret.key): never mounted into apps."""
    try:
        from backend.fsutil import protected_dirs

        return protected_dirs()
    except Exception:
        logger.debug("docker_proxy: app folders unknown", exc_info=True)
        return []


def _storage_roots() -> tuple[str, ...]:
    from backend import config

    roots = [str(getattr(config, "POOL_PATH", "") or ""), *STORAGE_ROOTS_EXTRA]
    out: list[str] = []
    for r in roots:
        if not r.startswith("/"):
            continue
        for p in (os.path.normpath(r), os.path.realpath(r)):  # a pool path that is itself a link
            if p != "/" and p not in out:
                out.append(p)
    return tuple(out)


def _under(path: str, roots: tuple[str, ...] | list[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def _risky_host_path(src: str) -> str | None:
    """What a bind source reaches that is the host's (None when nothing). Judged by the name it is
    given and by where it really leads: dockerd follows links, so "share/link" -> /etc, or a real
    folder swapped for such a link, is /etc (security re-audit, 3 Dec)."""
    if not src.startswith("/"):
        return None  # a named volume
    norm = os.path.normpath(src)
    if any(norm == s or norm.startswith(s + "/") for s in SAFE_HOST_PATHS):
        return None  # root's own files (/etc/localtime leads into /usr/share/zoneinfo)
    hit = _risky_named(norm)
    if hit:
        return hit
    try:
        real = os.path.realpath(norm)
    except (OSError, ValueError):
        return norm
    if real != norm and _risky_named(real):
        return f"{norm} (leads to {real})"
    return None


def _risky_named(src: str) -> str | None:
    if src == "/":
        return "/"
    if src.endswith(("docker.sock", "containerd.sock", "podman.sock")):
        return src
    if any(src == d or src.startswith(d.rstrip("/") + "/") for d in _app_folders()):
        return src
    if any(d.startswith(src.rstrip("/") + "/") for d in _app_folders()):
        return src  # a folder that contains Kiboto's data (NSEC-9)
    if _under(src, _storage_roots()):
        return None  # a shared folder or an app's folder (its real target is judged too)
    for p in HOST_PATHS:
        if src == p or src.startswith(p + "/"):
            return src
    return None


def swapped_bind_reasons(host_config: dict[str, Any]) -> list[str]:
    """At a container's start: binds whose own name was not the host's when it was created but now
    lead there (a folder swapped for a link between create and start). Binds that were the host's
    by name were judged, and signed or refused, when the container was created."""
    out: list[str] = []
    sources = [_bind_source(str(b)) for b in host_config.get("Binds") or []]
    sources += [
        str(m.get("Source") or "")
        for m in host_config.get("Mounts") or []
        if isinstance(m, dict) and m.get("Type", "bind") == "bind"
    ]
    for src in sources:
        if not src.startswith("/"):
            continue
        norm = os.path.normpath(src)
        if _risky_named(norm) or any(norm == s or norm.startswith(s + "/") for s in SAFE_HOST_PATHS):
            continue
        hit = _risky_host_path(norm)
        if hit:
            out.append(f"bind {hit}")
    return out


def volume_reasons(body: dict[str, Any]) -> list[str]:
    """A local volume with o=bind is a bind mount in disguise: check its device path too."""
    opts = body.get("DriverOpts") or {}
    if not isinstance(opts, dict):
        return []
    if "bind" not in str(opts.get("o") or "") and not opts.get("device"):
        return []
    device = str(opts.get("device") or "")
    hit = _risky_host_path(device) if device else None
    return [f"volume bind {hit}"] if hit else []


def elevated_reasons(path: str, body: dict[str, Any]) -> list[str]:
    """Why a create/exec request could take over the host (empty list = it can't)."""
    reasons: list[str] = []
    if path.endswith("/exec"):
        if body.get("Privileged"):
            reasons.append("privileged exec")
        return reasons
    if path != "/containers/create":
        return reasons
    hc = body.get("HostConfig") or {}
    if hc.get("Privileged"):
        reasons.append("privileged")
    for key in ("PidMode", "IpcMode", "UsernsMode", "UTSMode", "NetworkMode"):
        mode = str(hc.get(key) or "").lower()
        if mode == "host":
            reasons.append(f"{key}=host")
        elif mode.startswith("container:"):
            # SEC-25: joining another container's namespaces reaches whatever that one can
            reasons.append(f"{key}={mode}")
    if str(hc.get("CgroupnsMode") or "").lower() == "host":
        reasons.append("CgroupnsMode=host")
    if hc.get("VolumesFrom"):
        # SEC-25: every mount of another container, e.g. Kiboto's own docker.sock and data folder
        reasons.append("volumes-from " + ", ".join(str(v) for v in hc.get("VolumesFrom") or []))
    caps = {str(c).upper().removeprefix("CAP_") for c in hc.get("CapAdd") or []}
    for c in sorted(caps & DANGEROUS_CAPS):
        reasons.append(f"cap {c}")
    for opt in hc.get("SecurityOpt") or []:
        o = str(opt).replace(":", "=").lower()
        if o in ("seccomp=unconfined", "apparmor=unconfined", "label=disable", "systempaths=unconfined"):
            reasons.append(f"security-opt {opt}")
        elif o.startswith("seccomp=") and o not in ("seccomp=default", "seccomp=builtin"):
            reasons.append("security-opt custom seccomp profile")  # SEC-25: can allow any syscall
    for b in hc.get("Binds") or []:
        hit = _risky_host_path(_bind_source(str(b)))
        if hit:
            reasons.append(f"bind {hit}")
    for m in hc.get("Mounts") or []:
        if isinstance(m, dict) and m.get("Type", "bind") == "bind":
            hit = _risky_host_path(str(m.get("Source") or ""))
            if hit:
                reasons.append(f"mount {hit}")
        elif isinstance(m, dict) and m.get("Type") == "volume":
            # SEC-25: an inline local volume with o=bind is a bind mount of any host path
            opts = ((m.get("VolumeOptions") or {}).get("DriverConfig") or {}).get("Options") or {}
            reasons += [r.replace("volume bind", "mount volume bind") for r in volume_reasons({"DriverOpts": opts})]
    for d in hc.get("Devices") or []:
        host = str(d.get("PathOnHost") if isinstance(d, dict) else d).split(":", 1)[0]
        if not SAFE_DEVICE_RE.match(host):
            reasons.append(f"device {host}")
    if hc.get("DeviceCgroupRules"):
        reasons.append("device cgroup rules")
    return reasons


def _ticket_key() -> bytes:
    try:
        if os.path.exists(TICKET_KEY_PATH):
            with open(TICKET_KEY_PATH, "rb") as f:
                raw = f.read(64)
            if len(raw) >= 32:
                return raw[:32]
        parent = os.path.dirname(TICKET_KEY_PATH)
        if os.path.isdir(parent) and os.access(parent, os.W_OK):
            key = secrets.token_bytes(32)
            fd = os.open(TICKET_KEY_PATH, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, key)
            finally:
                os.close(fd)
            return key
    except OSError:
        logger.debug("docker_proxy: ticket key unavailable", exc_info=True)
    return _EPHEMERAL_TICKET_KEY


def mint_elevation_ticket(
    method: str, path: str, body: bytes | None = None, *, body_sha256: str = "", ttl_s: int = 60
) -> str:
    """Root: mints a single-use HMAC-SHA256 elevation ticket bound to method, path, and body hash."""
    digest = body_sha256 or hashlib.sha256(body or b"").hexdigest()
    exp = int(time.time()) + max(5, min(int(ttl_s), 300))
    nonce = secrets.token_hex(12)
    payload = f"{method.upper()}:{path}:{digest}:{exp}:{nonce}"
    sig = hmac.new(_ticket_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{exp}.{nonce}.{sig}"


def verify_elevation_ticket(ticket: str, method: str, path: str, body: bytes | None) -> bool:
    """Verifies and consumes a single-use root-issued elevation ticket."""
    if not ticket or "." not in ticket:
        return False
    parts = ticket.strip().split(".")
    if len(parts) != 3:
        return False
    exp_s, nonce, sig = parts
    try:
        exp = int(exp_s)
    except ValueError:
        return False
    now = time.time()
    if exp < now or len(nonce) < 8:
        return False
    for old_n, old_exp in list(_USED_TICKET_NONCES.items()):
        if old_exp < now:
            _USED_TICKET_NONCES.pop(old_n, None)
    if nonce in _USED_TICKET_NONCES:
        return False
    digest = hashlib.sha256(body or b"").hexdigest()
    payload = f"{method.upper()}:{path}:{digest}:{exp}:{nonce}"
    expected = hmac.new(_ticket_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    _USED_TICKET_NONCES[nonce] = float(exp)
    return True


def _is_builtin_image_name(image: str) -> bool:
    img = str(image or "").strip().lower()
    return any(img == p or img.startswith(p + ":") or img.startswith(p + "@") for p in _BUILTIN_ELEVATED_IMAGES)


def _is_builtin_elevated_profile(path: str, parsed: dict[str, Any], reasons: list[str]) -> bool:
    """Allow only minimal built-in GPU/VPN sidecars (no Privileged, PidMode=host, SYS_ADMIN,
    custom Entrypoint, host root mounts, or docker.sock)."""
    if path != "/containers/create":
        return False
    if not _is_builtin_image_name(str(parsed.get("Image") or "")):
        return False
    if parsed.get("Entrypoint"):
        return False
    allowed_dev_prefixes = (
        "device /dev/dri",
        "device /dev/accel",
        "device /dev/kfd",
        "device /dev/nvidia",
        "device /dev/net/tun",
    )
    for r in reasons:  # the host's network is no longer among them (decision 16: a password)
        if any(r.startswith(pfx) for pfx in allowed_dev_prefixes):
            continue
        return False
    return True


# What no elevation ticket is ever given for without an admin's password, whatever the image: each
# of these is the host's root (all its processes, its files, the Docker socket, its kernel), or its
# whole network: the host's own network stack and NET_ADMIN, which changes the host's firewall and
# routes (decision 16). Kiboto OS's web process runs without root (ADR 0006), so the root service
# never signs one of these for it on its own. What a ticket can still be had for: the GPU and other
# listed devices, PERFMON.
PASSWORD_NETWORK = ("NetworkMode=host", "cap NET_ADMIN")
# the tier mover (services/tiering), Kiboto's one helper container on Kiboto OS: its file in the
# image and what it may do as root; tiering takes them from here (no upward import)
TIER_MOVER = "/app/backend/services/tier_mover.py"
TIER_MOVER_CAPS = ("CHOWN", "DAC_OVERRIDE", "DAC_READ_SEARCH", "FOWNER", "FSETID", "LEASE")
# SYS_MODULE loads kernel code (Docker's seccomp lets finit_module through with it): never signed
# without a password; wg-easy's WireGuard module is loaded by the root service instead
TICKET_NEVER_CAPS = {
    "ALL",
    "SYS_ADMIN",
    "SYS_MODULE",
    "SYS_PTRACE",
    "SYS_RAWIO",
    "SYS_BOOT",
    "DAC_READ_SEARCH",
    "BPF",
    "MAC_ADMIN",
}
TICKET_DEVICES = ("device /dev/dri", "device /dev/accel", "device /dev/kfd", "device /dev/nvidia")
_ELEVATED_PATH = re.compile(rf"^/containers/(create|{_ID}/exec)$")


def _never_with_ticket(reason: str) -> bool:
    if reason in ("privileged", "privileged exec", "device cgroup rules", "CgroupnsMode=host"):
        return True
    if reason in PASSWORD_NETWORK:
        return True
    if reason.startswith(("PidMode=", "IpcMode=", "UsernsMode=", "volumes-from", "security-opt")):
        return True
    if reason.startswith(("NetworkMode=container:", "UTSMode=container:")):
        return True  # another container's namespaces reach whatever that one can
    if reason.startswith(("bind ", "mount ", "volume bind ")):
        return True  # "/", /etc, /proc, the Docker socket, Kiboto's own data…
    if reason.startswith("cap "):
        return reason[4:] in TICKET_NEVER_CAPS
    if reason.startswith("device "):
        return not reason.startswith(TICKET_DEVICES)
    return False


def _kiboto_helper(path: str, parsed: dict[str, Any], never: list[str]) -> bool:
    """Kiboto's own helper container that still runs on Kiboto OS: the tier mover (services/tiering),
    Kiboto's image running its own mover file, no network, its own capabilities, and no bind but
    the job folder Kiboto keeps in its data (the folder's two sides are pool folders)."""
    if path != "/containers/create" or not _is_kiboto_image(str(parsed.get("Image") or "")):
        return False
    hc = parsed.get("HostConfig") or {}
    if parsed.get("Entrypoint") != ["python3"] or parsed.get("Cmd") != [TIER_MOVER, "/job/job.json"]:
        return False
    if str(hc.get("NetworkMode") or "") != "none" or hc.get("Privileged"):
        return False
    if not set(hc.get("CapAdd") or []) <= set(TIER_MOVER_CAPS):
        return False
    job_binds = [b for b in hc.get("Binds") or [] if str(b).endswith(":/job")]
    allowed = {"cap DAC_READ_SEARCH", *(f"bind {_risky_host_path(_bind_source(str(b)))}" for b in job_binds)}
    return all(r in allowed for r in never) and not hc.get("Mounts") and not hc.get("Devices")


def _is_kiboto_image(image: str) -> bool:
    img = image.strip().lower()
    return img == "ghcr.io/fr0styx/kiboto" or img.startswith(("ghcr.io/fr0styx/kiboto:", "ghcr.io/fr0styx/kiboto@"))


# Kiboto's own Trivy run (services/app_scan_trivy, ADR 0009): its image, pinned to the digest this
# version shipped with, and the folder in Kiboto's data it keeps its files in; app_scan_trivy takes
# both from here (no upward import)
TRIVY_IMAGE = "aquasec/trivy:0.69.3"
TRIVY_FOLDER = "trivy"
_UID_GID = re.compile(r"^(\d+):(\d+)$")
_TRIVY_SECURITY_OPTS = ("no-new-privileges", "no-new-privileges:true", "no-new-privileges=true")
# the digests recorded at release (services/image_ref reads the same file); read here too, as the
# proxy and the root service import nothing from services
DIGESTS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "services", "catalog_digests.json")
_DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def trivy_ref() -> str:
    """Trivy's image at the digest recorded for this version (unchanged, no digest, when none was)."""
    try:
        with open(DIGESTS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    digest = data.get(TRIVY_IMAGE) if isinstance(data, dict) else None
    return f"{TRIVY_IMAGE}@{digest}" if isinstance(digest, str) and _DIGEST.match(digest) else TRIVY_IMAGE


def _in_trivy_folder(src: str) -> bool:
    """A bind source inside <Kiboto's data folder>/trivy, by its name and by where it really leads (a
    link left inside that leads out is not in it)."""
    return _in_data_folder(src, TRIVY_FOLDER)


def _in_data_folder(src: str, folder: str) -> bool:
    """A bind source inside <Kiboto's data folder>/<folder>, by its name and by where it really leads."""
    from backend import config

    data = str(getattr(config, "DATA_DIR", "") or "")
    if not data.startswith("/") or not src.startswith("/"):
        return False
    real_folder = os.path.join(os.path.realpath(data), folder)
    names = (os.path.join(os.path.normpath(data), folder), real_folder)
    try:
        real = os.path.realpath(src)
    except (OSError, ValueError):
        return False
    return _under(os.path.normpath(src), names) and _under(real, (real_folder,))


def _trivy_shape(parsed: dict[str, Any], hc: dict[str, Any]) -> bool:
    """The locked-down container app_scan_trivy.spec makes, and nothing more."""
    ref = trivy_ref()
    if "@sha256:" not in ref or parsed.get("Image") != ref or parsed.get("Entrypoint") is not None:
        return False
    user = _UID_GID.match(str(parsed.get("User") or ""))
    if not user or int(user.group(1)) == 0 or int(user.group(2)) == 0:
        return False  # neither root nor root's group
    if hc.get("CapDrop") != ["ALL"] or hc.get("ReadonlyRootfs") is not True:
        return False
    if str(hc.get("NetworkMode") or "") not in ("none", "bridge"):
        return False
    shut = ("CapAdd", "Privileged", "Devices", "Mounts", "VolumesFrom", "PidMode", "IpcMode", "UsernsMode")
    if any(hc.get(k) for k in (*shut, "UTSMode", "CgroupnsMode", "DeviceCgroupRules")):
        return False
    return all(str(o).lower() in _TRIVY_SECURITY_OPTS for o in hc.get("SecurityOpt") or [])


def _kiboto_trivy(path: str, parsed: dict[str, Any], never: list[str]) -> bool:
    """Kiboto's own Trivy run (app image scan): the pinned Trivy image, locked down (_trivy_shape),
    and no bind but the scan's own folder in Kiboto's data; those binds are all it needs a ticket for."""
    hc = parsed.get("HostConfig") or {}
    if path != "/containers/create" or not isinstance(hc, dict) or not _trivy_shape(parsed, hc):
        return False
    binds = hc.get("Binds") or []
    if not isinstance(binds, list) or not all(isinstance(b, str) and _in_trivy_folder(_bind_source(b)) for b in binds):
        return False
    allowed = {f"bind {_risky_host_path(_bind_source(b))}" for b in binds}
    return all(r in allowed for r in never)


# A friend's backup space (services/fed_backup_server, ADR 0028 F4): the restic REST server's image,
# pinned by digest in this release, its network, and the folder in Kiboto's data that holds each
# account's password file (one folder per account, mounted read only); fed_backup_server takes them
# from here (no upward import)
FED_BACKUP_IMAGE = "restic/rest-server@sha256:5922067eb6f1ed8a632bc56101677ab4968a3b88a28806423e95ebb5eeecdebb"
FED_BACKUP_NETWORK = "kiboto-fedbk"
FED_BACKUP_KEYS = os.path.join("federation", "backup-keys")  # gitleaks:allow (a folder path)
FED_BACKUP_SECRETS = "/etc/kiboto-rest"


def _fed_backup_shape(parsed: dict[str, Any], hc: dict[str, Any]) -> bool:
    """The locked-down server fed_backup_server.create_body makes, and nothing more."""
    cmd = parsed.get("Cmd")
    if parsed.get("Image") != FED_BACKUP_IMAGE or parsed.get("Entrypoint") is not None:
        return False
    if not isinstance(cmd, list) or not cmd or cmd[0] != "rest-server":
        return False
    if parsed.get("User") is not None and not _UID_GID.match(str(parsed.get("User"))):
        return False
    if hc.get("CapDrop") != ["ALL"] or hc.get("ReadonlyRootfs") is not True:
        return False
    if str(hc.get("NetworkMode") or "") != FED_BACKUP_NETWORK:
        return False
    shut = ("CapAdd", "Privileged", "Devices", "Binds", "VolumesFrom", "PidMode", "IpcMode", "UsernsMode")
    if any(hc.get(k) for k in (*shut, "UTSMode", "CgroupnsMode", "DeviceCgroupRules")):
        return False
    return all(str(o).lower() in _TRIVY_SECURITY_OPTS for o in hc.get("SecurityOpt") or [])


def _kiboto_fed_backup(path: str, parsed: dict[str, Any], never: list[str]) -> bool:
    """A friend's backup space's server: the pinned image, locked down (_fed_backup_shape), whose only
    mount in Kiboto's data is one account's password folder, read only, where the server reads it."""
    hc = parsed.get("HostConfig") or {}
    if path != "/containers/create" or not isinstance(hc, dict) or not _fed_backup_shape(parsed, hc):
        return False
    mounts = hc.get("Mounts") or []
    if not isinstance(mounts, list) or not all(isinstance(m, dict) for m in mounts):
        return False
    keys = [m for m in mounts if m.get("Target") == FED_BACKUP_SECRETS]
    if len(keys) != 1 or keys[0].get("Type") != "bind" or keys[0].get("ReadOnly") is not True:
        return False
    from backend import config

    src = str(keys[0].get("Source") or "")
    every = os.path.realpath(os.path.join(str(config.DATA_DIR), FED_BACKUP_KEYS))
    if not _in_data_folder(src, FED_BACKUP_KEYS) or os.path.realpath(src) == every:
        return False  # one account's folder, never the folder of them all
    return all(r == f"mount {_risky_host_path(src)}" for r in never)


# A friend's tunnel (services/fed_tunnel, ADR 0028 F3): Tailscale's image, pinned by digest in this
# release, on a network of its own (kiboto-fed-<8 hex>), and the folder in Kiboto's data that holds
# each tunnel's sign-in key and serve settings (one folder per tunnel, mounted read only); fed_tunnel
# takes them from here (no upward import)
FED_TUNNEL_IMAGE = "tailscale/tailscale@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45"
FED_TUNNEL_FILES = os.path.join("federation", "tunnel-files")
FED_TUNNEL_MOUNT = "/etc/kiboto-fed"
_FED_TUNNEL_NET = re.compile(r"^kiboto-fed-([a-f0-9]{8})$")


def _fed_tunnel_shape(parsed: dict[str, Any], hc: dict[str, Any]) -> str:
    """The locked-down tunnel fed_tunnel.create_body makes, and nothing more: its 8 hex ("" if not)."""
    if parsed.get("Image") != FED_TUNNEL_IMAGE or parsed.get("Entrypoint") is not None:
        return ""
    if parsed.get("User") is not None and not _UID_GID.match(str(parsed.get("User"))):
        return ""
    if hc.get("CapDrop") != ["ALL"] or hc.get("ReadonlyRootfs") is not True:
        return ""
    net = _FED_TUNNEL_NET.match(str(hc.get("NetworkMode") or ""))
    shut = ("CapAdd", "Privileged", "Devices", "Binds", "VolumesFrom", "PidMode", "IpcMode", "UsernsMode")
    if not net or any(hc.get(k) for k in (*shut, "UTSMode", "CgroupnsMode", "DeviceCgroupRules")):
        return ""
    if not all(str(o).lower() in _TRIVY_SECURITY_OPTS for o in hc.get("SecurityOpt") or []):
        return ""
    return net.group(1)


def _kiboto_fed_tunnel(path: str, parsed: dict[str, Any], never: list[str]) -> bool:
    """A friend's tunnel: the pinned image, locked down (_fed_tunnel_shape), its own state volume, and
    one mount in Kiboto's data: that tunnel's own folder of files, read only, where it reads them."""
    hc = parsed.get("HostConfig") or {}
    short = _fed_tunnel_shape(parsed, hc) if path == "/containers/create" and isinstance(hc, dict) else ""
    mounts = (hc.get("Mounts") or []) if short else []
    if not short or not isinstance(mounts, list) or not all(isinstance(m, dict) for m in mounts):
        return False
    binds = [m for m in mounts if m.get("Type", "bind") != "volume"]
    volumes = [m for m in mounts if m.get("Type", "bind") == "volume"]
    if any(m.get("Source") != f"kiboto-fed-{short}" or m.get("VolumeOptions") for m in volumes):
        return False  # its own state volume and no other
    if len(binds) != 1 or binds[0].get("Type") != "bind" or binds[0].get("ReadOnly") is not True:
        return False
    if binds[0].get("Target") != FED_TUNNEL_MOUNT:
        return False
    from backend import config

    src = str(binds[0].get("Source") or "")
    own = os.path.join(os.path.realpath(str(config.DATA_DIR)), FED_TUNNEL_FILES, short)
    if not _in_data_folder(src, FED_TUNNEL_FILES) or os.path.realpath(src) != own:
        return False  # this tunnel's folder, never another's or the folder of them all
    return all(r == f"mount {_risky_host_path(src)}" for r in never)


def os_reasons(path: str, parsed: dict[str, Any]) -> list[str]:
    """elevated_reasons, and on Kiboto OS NET_ADMIN too (decision 16): with it a container changes
    the host's firewall and routes. Elsewhere it is not one (the Companion stays as it was)."""
    reasons = elevated_reasons(path, parsed)
    if path == "/containers/create":
        caps = {str(c).upper().removeprefix("CAP_") for c in (parsed.get("HostConfig") or {}).get("CapAdd") or []}
        if "NET_ADMIN" in caps:
            reasons.append("cap NET_ADMIN")
    return reasons


def reasons_here(path: str, parsed: dict[str, Any]) -> list[str]:
    """What this machine's Docker proxy will want a confirmation (or a ticket) for: os_reasons on
    Kiboto OS with its root service, elevated_reasons elsewhere. Callers send the elevated header
    by it, so a request with NET_ADMIN asks the root service for its ticket on Kiboto OS."""
    return os_reasons(path, parsed) if _enforced(None) else elevated_reasons(path, parsed)


def password_reasons(path: str, parsed: dict[str, Any]) -> list[str]:
    """What in a create/exec body is the host's root or its whole network (see _never_with_ticket),
    unless it is Kiboto's own helper: on Kiboto OS such a request is signed only after an admin's
    password. Kiboto's own helpers: the tier mover, the app image scan's Trivy run, a friend's
    backup space's server and a friend's tunnel."""
    never = [r for r in os_reasons(path, parsed) if _never_with_ticket(r)]
    helpers = (_kiboto_helper, _kiboto_trivy, _kiboto_fed_backup, _kiboto_fed_tunnel)
    if not never or any(helper(path, parsed, never) for helper in helpers):
        return []
    return never


def judge_elevation(method: str, target: str, body: bytes | None = None) -> tuple[bool, str, list[str]]:
    """(may be signed at all, why not, what in it needs an admin's password). Only a container
    create or an exec, judged by its own body, which must be there."""
    norm = normalize_path(target)
    if norm is None:
        return False, "path not allowed", []
    path, _ = norm
    if not endpoint_allowed(method, path):
        return False, f"{method.upper()} {path} is not allowed", []
    if method.upper() != "POST" or not _ELEVATED_PATH.match(path):
        return False, "only creating a container or an exec is ever elevated", []
    if body is None or not body.strip():
        return False, "the request itself is needed to judge it", []
    try:
        parsed, _ = canonical_body(path, body)  # judged as Docker reads it (OS9-1)
    except BodyRefused as e:
        return False, str(e), []
    return True, "", password_reasons(path, parsed)


def validate_elevation_payload(method: str, target: str, body: bytes | None = None) -> tuple[bool, str]:
    """Policy check run by host_door before minting an elevation ticket without a password: only a
    container create or an exec, and never for what is the host's root."""
    ok, why, needs = judge_elevation(method, target, body)
    if not ok:
        return False, why
    if needs:
        return False, "it would be the host's root or its whole network (" + ", ".join(needs)[:300] + ")"
    return True, ""


def _enforced(require_ticket: bool | None) -> bool:
    """Kiboto OS with its root service: elevated requests need its tickets."""
    return os.path.exists("/etc/kiboto/require-elevation-ticket") if require_ticket is None else bool(require_ticket)


def _elevation_authorized(
    method: str,
    path: str,
    headers: dict[str, str],
    body: bytes | None,
    *,
    parsed: dict[str, Any] | None = None,
    reasons: list[str] | None = None,
    require_ticket: bool | None = None,
    bound: str = "",
) -> bool:
    enforce = _enforced(require_ticket)
    ticket = headers.get(ELEVATION_TICKET_HEADER, "")
    if ticket:
        # bound: the path with its query, as the root service minted it (ticket_target)
        return verify_elevation_ticket(ticket, method, bound or path, body)
    if enforce:
        if parsed is not None and reasons is not None and headers.get(ELEVATED_HEADER) == "1":
            return _is_builtin_elevated_profile(path, parsed, reasons)
        return False
    return headers.get(ELEVATED_HEADER) == "1"


def check_request(
    method: str,
    target: str,
    headers: dict[str, str],
    body: bytes | None,
    *,
    require_ticket: bool | None = None,
) -> tuple[bool, str, list[str]]:
    """Returns (allowed, refusal message, elevated reasons)."""
    ok, msg, reasons, _forward = judge_request(method, target, headers, body, require_ticket=require_ticket)
    return ok, msg, reasons


def _body_reasons(path: str, parsed: dict[str, Any], enforce: bool) -> list[str]:
    if path == "/volumes/create":
        return volume_reasons(parsed)
    if path.endswith("/update"):  # an update's devices are a create's (Docker leaves them today)
        hc = {k: parsed.get(k) for k in ("Devices", "DeviceCgroupRules")}
        return elevated_reasons("/containers/create", {"HostConfig": hc})
    return os_reasons(path, parsed) if enforce else elevated_reasons(path, parsed)


def judge_request(
    method: str,
    target: str,
    headers: dict[str, str],
    body: bytes | None,
    *,
    require_ticket: bool | None = None,
) -> tuple[bool, str, list[str], bytes | None]:
    """(allowed, refusal message, elevated reasons, the body to forward). A body the proxy judges is
    read as Docker reads it and forwarded as judged; any other body (None) is passed through."""
    norm = normalize_path(target)
    if norm is None:
        return False, "path not allowed", [], None
    path, query = norm
    bound = ticket_target(target)  # what a ticket for this request was minted on, its ?name= included
    if not endpoint_allowed(method, path):
        return False, f"{method} {path} is not allowed by the Kiboto Docker proxy", [], None
    if method.upper() == "POST" and path.startswith("/images/") and path.endswith("/tag"):
        repos = urllib.parse.parse_qs(query).get("repo") or []
        if any(_is_builtin_image_name(r) for r in repos):
            return (
                False,
                "re-tagging an image onto a built-in system repository is not allowed",
                ["builtin image tag"],
                None,
            )
    if method.upper() == "POST" and body_schema(path) is not None:
        try:
            parsed, forward = canonical_body(path, body)
        except BodyRefused as e:
            return False, str(e), [], None
        reasons = _body_reasons(path, parsed, _enforced(require_ticket))
        # a ticket is minted on the bytes the root service judged; the same bytes are judged here
        if reasons and not _elevation_authorized(
            method, path, headers, body, parsed=parsed, reasons=reasons, require_ticket=require_ticket, bound=bound
        ):
            what = "volume" if path == "/volumes/create" else "container"
            return False, f"elevated {what} settings need confirmation: " + ", ".join(reasons), reasons, None
        return True, "", reasons, forward
    if method.upper() == "PUT" and path.startswith("/containers/") and path.endswith("/archive"):
        # SEC-25: writing files into a container (Kiboto's own included) is never needed by the app
        if not _elevation_authorized(method, path, headers, body, require_ticket=require_ticket, bound=bound):
            return False, "writing files into a container needs confirmation", ["archive write"], None
        return True, "", ["archive write"], None
    return True, "", [], None


def own_version() -> str:
    """This build as both containers of one image say it: the version and the image's commit."""
    from backend import __version__

    commit = os.environ.get("BUILD_COMMIT", "").strip()[:12]
    return f"{__version__}+{commit}" if commit else __version__


def _version_answer() -> bytes:
    body = json.dumps({"version": own_version()}).encode()
    return (
        f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode("latin-1") + body


def _audit_dir() -> str:
    if os.path.isdir(AUDIT_DIR):
        return AUDIT_DIR
    return os.environ.get("DATA_DIR", "/app/data")


def _audit(method: str, target: str, reasons: list[str], body: bytes | None) -> None:
    data_dir = _audit_dir()
    try:
        parsed = json.loads(body or b"{}")
    except ValueError:
        parsed = {}
    entry = {"ts": time.time(), "method": method, "target": target, "image": parsed.get("Image"), "reasons": reasons}
    if data_dir == AUDIT_DIR:  # its own container: its log is a second record Kiboto can't change
        print(f"[DockerProxy] elevated {json.dumps(entry)}", flush=True)
    try:
        # root appends to a file in the web user's folder: never through a link left in its place,
        # never blocked by a FIFO, and only to its own plain file (one the web user put there instead
        # is not root's record)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(os.path.join(data_dir, "docker-proxy-audit.log"), flags, 0o600)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
            os.close(fd)
            logger.warning("docker_proxy: the audit log is not this process's own plain file: %s", entry)
            return
        with os.fdopen(fd, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        logger.debug("docker_proxy: connection closed early", exc_info=True)


# Kiboto OS keeps Docker's images on the system disk (a 64 GB disk is the minimum): a download is
# refused while less than this is free, so an app's image never fills the disk Debian runs from (C9)
DOCKER_ROOT = "/var/lib/docker"
MIN_FREE_FOR_IMAGES = 4 * 1024**3


MIN_FREE_DURING_PULL = 2 * 1024**3
PULL_CHECK_EVERY = 5.0


def free_for_images(statvfs: Any = None) -> int | None:
    """Bytes free on the disk Docker keeps images on; None when it can't be told."""
    statvfs = statvfs or os.statvfs
    for path in (DOCKER_ROOT, os.path.dirname(DOCKER_ROOT)):
        try:
            st = statvfs(path)
            return st.f_bavail * st.f_frsize
        except OSError:
            continue
    return None


async def watch_room(up_w: Any, every: float = PULL_CHECK_EVERY, statvfs: Any = None) -> bool:
    """While a download runs: the room is checked again every few seconds, as one large image (an AI
    pack) could fill the system disk after the check before it began (C3-5). Below 2 GB the download
    is cut off (Docker cancels a pull whose connection closes). True when it was."""
    while True:
        await asyncio.sleep(every)
        free = free_for_images(statvfs)
        if free is not None and free < MIN_FREE_DURING_PULL:
            logger.warning("[DockerProxy] a download was stopped: %.1f GB left on the system disk", free / 1024**3)
            up_w.close()
            return True


def room_for_images(statvfs: Any = None) -> str:
    """ "" when an image may be downloaded, else why not. Only on Kiboto OS: elsewhere Docker's disk
    belongs to the host. Docker's own folder may not be readable here: its parent is the same disk."""
    from backend import runtime

    if not runtime.managed_host():
        return ""
    free = free_for_images(statvfs)
    if free is None:
        return ""
    if free >= MIN_FREE_FOR_IMAGES:
        return ""
    return (
        f"Only {free / 1024**3:.1f} GB is free on the system disk, where apps' images are kept, and at least "
        f"{MIN_FREE_FOR_IMAGES // 1024**3} GB must be free to download one. Remove apps or images you no "
        "longer use (Apps, Clean up), then try again."
    )


def _refusal(status: int, message: str) -> bytes:
    body = json.dumps({"message": message}).encode()
    reason = {
        400: "Bad Request",
        403: "Forbidden",
        411: "Length Required",
        413: "Payload Too Large",
        502: "Bad Gateway",
        507: "Insufficient Storage",
    }.get(status, "Error")
    return (
        f"HTTP/1.1 {status} {reason}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    ).encode() + body


async def _pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, seen: Callable[[bytes], None] | None = None
) -> None:
    try:
        while True:
            chunk = await reader.read(65536)
            if not chunk:
                break
            if seen is not None:
                seen(chunk)  # before the client has it: its next request may depend on it
            writer.write(chunk)
            await writer.drain()
    except (ConnectionError, OSError):
        logger.debug("docker_proxy: connection closed early", exc_info=True)
    finally:
        try:
            if writer.can_write_eof():
                writer.write_eof()
        except (OSError, RuntimeError):
            logger.debug("docker_proxy: connection closed early", exc_info=True)


_HIJACK_RE = re.compile(rf"^/(containers/{_ID}/attach|exec/{_ID}/start)$")
_START_RE = re.compile(rf"^/containers/({_ID})/(?:start|restart)$")
_CREATED_ID = re.compile(rb'"Id"\s*:\s*"([0-9a-f]{64})"')
# What each container this proxy created was allowed at its create (its id -> the reasons judged
# then). Its start is judged again on what Docker really holds, and refused when that needs more.
_GRANTED: dict[str, frozenset[str]] = {}
_GRANTED_MAX = 4096
# Docker fills these in by itself (cgroup v1's default namespace; SELinux labels off for a privileged
# container): never asked for, so never held against a start
_DOCKER_FILLS = ("CgroupnsMode=host", "security-opt label=disable")


def _reason_kind(reason: str) -> str:
    """A reason as both sides spell it: Docker may store another container by its id, not its name."""
    key, sep, value = reason.partition("=")
    return f"{key}=container" if sep and value.startswith("container:") else reason


def _grant(container_id: str, reasons: list[str]) -> None:
    _GRANTED.pop(container_id, None)
    _GRANTED[container_id] = frozenset(_reason_kind(r) for r in reasons)
    while len(_GRANTED) > _GRANTED_MAX:
        _GRANTED.pop(next(iter(_GRANTED)))


def ungranted_reasons(info: dict[str, Any]) -> list[str]:
    """At a start: what the container's real settings (Docker's inspect answer) need that its create
    was not allowed. Empty for a container this proxy did not create (it was judged before)."""
    granted = _GRANTED.get(str(info.get("Id") or ""))
    hc = info.get("HostConfig")
    if granted is None or not isinstance(hc, dict):
        return []
    image = (info.get("Config") or {}).get("Image") if isinstance(info.get("Config"), dict) else None
    body = {"Image": image, "HostConfig": hc}
    real = os_reasons("/containers/create", body) if _enforced(None) else elevated_reasons("/containers/create", body)
    return [r for r in real if r not in _DOCKER_FILLS and _reason_kind(r) not in granted]


async def _inspect(upstream: str, ref: str) -> dict[str, Any]:
    """Docker's inspect answer for a container (HTTP/1.0: no chunked answer); {} when unknown."""
    try:
        r, w = await asyncio.open_unix_connection(upstream)
    except OSError:
        return {}
    raw = b""
    try:
        w.write(f"GET /containers/{ref}/json HTTP/1.0\r\nHost: docker\r\n\r\n".encode("latin-1"))
        await w.drain()
        while len(raw) < 4 * 1024 * 1024:
            chunk = await asyncio.wait_for(r.read(65536), timeout=10)
            if not chunk:
                break
            raw += chunk
    except (TimeoutError, OSError):
        return {}
    finally:
        with contextlib.suppress(OSError, RuntimeError):
            w.close()
    _head, _, payload = raw.partition(b"\r\n\r\n")
    try:
        data = json.loads(payload or b"{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _host_config_of(data: dict[str, Any]) -> dict[str, Any]:
    hc = data.get("HostConfig")
    out = dict(hc) if isinstance(hc, dict) else {}
    if isinstance(data.get("Mounts"), list):
        out.setdefault(
            "Mounts",
            [{"Type": m.get("Type"), "Source": m.get("Source")} for m in data["Mounts"] if isinstance(m, dict)],
        )
    return out


async def _inspect_host_config(upstream: str, ref: str) -> dict[str, Any]:
    """The container's HostConfig as Docker has it, its mounts included; {} when unknown."""
    return _host_config_of(await _inspect(upstream, ref))


async def _start_refusal(upstream: str, ref: str) -> str:
    """Why a container may not be started now ("" when it may)."""
    info = await _inspect(upstream, ref)
    swapped = swapped_bind_reasons(_host_config_of(info))
    if swapped:
        return "a bind of this container now leads to the host's files: " + ", ".join(swapped)
    extra = ungranted_reasons(info)
    if extra:
        return "this container holds elevated settings it was never allowed: " + ", ".join(extra)
    return ""


def _grant_seen(reasons: list[str]) -> Callable[[bytes], None]:
    """Reads a create's answer as it passes: the new container's id, kept with what it was allowed."""
    head = bytearray()

    def seen(chunk: bytes) -> None:
        if len(head) < 65536:
            head.extend(chunk)
            m = _CREATED_ID.search(head)
            if m:
                _grant(m.group(1).decode("ascii"), reasons)

    return seen


def _forward_head(out_lines: list[str], forward: bytes | None) -> list[str]:
    """The request's head with its length set to the body that is forwarded."""
    if forward is None:
        return out_lines
    kept = [
        ln
        for ln in out_lines[1:]
        if ln.partition(":")[0].strip().lower() not in ("content-length", "transfer-encoding")
    ]
    return [out_lines[0], *kept, f"Content-Length: {len(forward)}"]


def allowed_uids() -> set[int]:
    """UIDs permitted to connect: root, the kiboto web user, and this process's own euid."""
    uids = {0, os.geteuid()}
    try:
        uids.add(pwd.getpwnam(USER).pw_uid)
    except KeyError:
        logger.debug("docker_proxy: no %s user yet", USER)
    return uids


def peer_uid(sock: socket.socket) -> int | None:
    """Peer UID via SO_PEERCRED on Unix sockets, or None when unsupported by the OS."""
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    creds = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("iII"))
    _pid, uid, _gid = struct.unpack("iII", creds)
    return uid


async def handle(
    client_r: asyncio.StreamReader,
    client_w: asyncio.StreamWriter,
    upstream: str = UPSTREAM,
    allowed: set[int] | None = None,
) -> None:
    up_w = None
    try:
        sock = client_w.get_extra_info("socket")
        if sock is not None and hasattr(sock, "getsockopt"):
            uid = peer_uid(sock)
            if uid is not None:
                uids = allowed if allowed is not None else allowed_uids()
                if uid not in uids:
                    uids = allowed_uids()
                if uid not in uids:
                    logger.warning("docker_proxy: refused connection from uid %s", uid)
                    client_w.write(_refusal(403, "peer uid not allowed"))
                    await client_w.drain()
                    return
        try:
            head = await client_r.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            return
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _version = lines[0].split(" ", 2)
        except ValueError:
            client_w.write(_refusal(400, "bad request line"))
            return
        method = method.upper()
        if method == "GET" and target == VERSION_PATH:
            client_w.write(_version_answer())
            return
        headers: dict[str, str] = {}
        out_lines = [lines[0]]
        for line in lines[1:]:
            if not line:
                continue
            k, _, v = line.partition(":")
            key = k.strip().lower()
            headers[key] = v.strip()
            if key not in ("connection", "keep-alive", "proxy-connection", ELEVATED_HEADER, ELEVATION_TICKET_HEADER):
                out_lines.append(line)
        norm = normalize_path(target)
        if norm is None:
            client_w.write(_refusal(403, "path not allowed"))
            return
        path, query = norm
        body = b""
        needs_body = method == "POST" and body_schema(path) is not None  # create, exec, update, volume
        if needs_body:
            if "chunked" in headers.get("transfer-encoding", "").lower():
                client_w.write(_refusal(411, "send a Content-Length body"))
                return
            n = int(headers.get("content-length") or 0)
            if n > MAX_POLICY_BODY:
                client_w.write(_refusal(413, "body too large"))
                return
            body = await client_r.readexactly(n) if n else b""
        ok, msg, reasons, forward = judge_request(method, target, headers, body if needs_body else None)
        start = _START_RE.match(path) if method == "POST" else None
        if ok and start:
            msg = await _start_refusal(upstream, start.group(1))
            ok = not msg
        if ok and path == "/images/create" and "fromSrc" in urllib.parse.parse_qs(query):
            ok, msg = False, "importing images from a request body is not allowed"
        if not ok:
            client_w.write(_refusal(403, msg))
            return
        pull = path == "/images/create" and "fromImage" in urllib.parse.parse_qs(query)
        if pull:
            why = room_for_images()
            if why:
                client_w.write(_refusal(507, why))
                return
        if reasons:
            _audit(method, target, reasons, forward)
        # One request per connection, so every request passes the check above. Only
        # attach and exec start may switch the connection to a raw stream.
        upgrade = "upgrade" in headers.get("connection", "").lower() and bool(_HIJACK_RE.match(path))
        out_lines.append("Connection: Upgrade" if upgrade else "Connection: close")
        try:
            up_r, up_w = await asyncio.open_unix_connection(upstream)
        except OSError as e:
            client_w.write(_refusal(502, f"docker daemon unreachable: {e}"))
            return
        # what Docker reads is the body that was judged, never the bytes as they came (OS9-1)
        out_lines = _forward_head(out_lines, forward)
        up_w.write(("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1") + (body if forward is None else forward))
        await up_w.drain()
        to_upstream = asyncio.ensure_future(_pipe(client_r, up_w))
        from backend import runtime

        watcher = asyncio.ensure_future(watch_room(up_w)) if pull and runtime.managed_host() else None
        await _pipe(up_r, client_w, _grant_seen(reasons) if path == "/containers/create" else None)
        to_upstream.cancel()
        if watcher is not None:
            watcher.cancel()
    except (ConnectionError, OSError, asyncio.IncompleteReadError, ValueError):
        logger.debug("docker_proxy: connection closed early", exc_info=True)
    finally:
        for w in (up_w, client_w):
            if w is None:
                continue
            try:
                w.close()
            except (ConnectionError, OSError, RuntimeError):
                logger.debug("docker_proxy: connection closed early", exc_info=True)


def _ensure_socket_dir(parent: str) -> None:
    """Ensures the socket's parent directory exists with 0750 root:kiboto permissions (skips shared dirs)."""
    if not parent:
        return
    os.makedirs(parent, mode=0o750, exist_ok=True)
    norm = os.path.normpath(parent)
    if norm in ("/", "/tmp", "/var/tmp", "/run"):
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(norm, flags)
    except OSError:
        logger.debug("docker_proxy: socket parent directory unchanged: %s", norm)
        return
    try:
        if os.fstat(fd).st_mode & stat.S_ISVTX:
            return
        try:
            gid: int | None = grp.getgrnam(USER).gr_gid
        except KeyError:
            gid = None
        if gid is not None:
            with contextlib.suppress(PermissionError, OSError):
                os.fchown(fd, 0, gid)
        with contextlib.suppress(PermissionError, OSError):
            os.fchmod(fd, 0o750)
    finally:
        os.close(fd)


async def serve(listen: str = LISTEN, upstream: str = UPSTREAM) -> asyncio.AbstractServer:
    _ensure_socket_dir(os.path.dirname(listen))
    if os.path.exists(listen):
        os.unlink(listen)
    uids = allowed_uids()
    old_umask = os.umask(0o117)
    try:
        server = await asyncio.start_unix_server(lambda r, w: handle(r, w, upstream, uids), path=listen, limit=MAX_HEAD)
    finally:
        os.umask(old_umask)
    try:
        os.lchown(listen, -1, grp.getgrnam(USER).gr_gid)
    except (KeyError, PermissionError, OSError):
        logger.debug("docker_proxy: socket group unchanged")
    os.chmod(listen, 0o660)
    return server


async def _main() -> None:
    server = await serve()
    print(f"[DockerProxy] {LISTEN} -> {UPSTREAM}", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(_main())
