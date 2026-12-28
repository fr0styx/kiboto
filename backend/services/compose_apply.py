"""Applying a Compose file safely (Apps decision 4b, owner 16 Nov 2026).

"Save and restart" only restarts the containers a stack already has, so a stack Kib writes cannot
start and an app backup cannot be brought back. Apply turns the file into containers itself, through
Kiboto's Docker access and its guard, without a Docker CLI:

- plan(): the file is read with its .env (never Kiboto's own environment), every service becomes a
  Docker create request, and the result says per service what happens: new, replaced (and why), kept
  as it is, or removed. Keys Kiboto does not apply yet are named and refused, never dropped quietly.
  Host-level access (privileged, host network, risky folders, …) is listed; applying it needs the
  person's confirmation.
- apply(): the old file is kept (save_stack_config writes a .bak), images are pulled before anything
  stops, a service that changes is set aside (stopped and renamed) before its successor starts, and
  only when every started container runs (and is healthy, where it has a health check) are the old
  ones removed. Otherwise everything goes back: new containers removed, old ones renamed back and
  started, the old file restored. A service whose depends_on asks for a condition waits for it
  first (ADR 0012): service_healthy for the part's health check, service_completed_successfully for
  a one-shot part to exit with 0; one that never gets there makes the apply go back, with that reason.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import time
from collections.abc import Callable
from typing import Any

import yaml

from backend import legacy_names
from backend.config import logger
from backend.fsutil import new_folders

HASH_LABEL = "kiboto.compose.hash"
ASIDE_SUFFIX = "-kiboto-previous"

SERVICE_KEYS = {
    "image",
    "container_name",
    "environment",
    "env_file",
    "ports",
    "volumes",
    "restart",
    "command",
    "entrypoint",
    "labels",
    "networks",
    "network_mode",
    "cap_add",
    "cap_drop",
    "devices",
    "privileged",
    "user",
    "working_dir",
    "hostname",
    "depends_on",
    "healthcheck",
    "shm_size",
    "tmpfs",
    "extra_hosts",
    "dns",
    "security_opt",
    "stop_grace_period",
    "mem_limit",
    "cpus",
    "init",
    "tty",
    "stdin_open",
    "group_add",
    "expose",
    "logging",
    "pull_policy",
}
TOP_KEYS = {"services", "volumes", "networks", "name", "version"}
RESTARTS = {"no", "always", "unless-stopped", "on-failure"}
_VAR = re.compile(r"\$\$|\$\{([A-Za-z_][A-Za-z0-9_]*)(?:(:?[-?])([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)")


class ComposeError(ValueError):
    """The file cannot be applied; the message says why, in words."""


# ---------------------------------------------------------------- reading the file


def parse_env(text: str | None) -> dict[str, str]:
    """KEY=value lines of a .env file; quotes around a value are taken off."""
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            out[key] = value
    return out


def interpolate(value: Any, env: dict[str, str]) -> Any:
    """${VAR}, ${VAR:-default}, ${VAR-default}, ${VAR:?error}, $VAR and $$, as Compose does, from the
    stack's .env only."""
    if isinstance(value, dict):
        return {k: interpolate(v, env) for k, v in value.items()}
    if isinstance(value, list):
        return [interpolate(v, env) for v in value]
    if not isinstance(value, str):
        return value

    def sub(m: re.Match[str]) -> str:
        if m.group(0) == "$$":
            return "$"
        name = m.group(1) or m.group(4)
        op, arg = m.group(2), m.group(3) or ""
        have = name in env
        val = env.get(name, "")
        if op in (":-", "-"):
            return val if (have and (val or op == "-")) else arg
        if op in (":?", "?"):
            if not have or (op == ":?" and not val):
                raise ComposeError(arg or f"{name} is not set in the stack's .env")
            return val
        return val

    return _VAR.sub(sub, value)


def _list_of(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value]
    return [str(value)]


def _env_list(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [f"{k}={'' if v is None else v}" for k, v in value.items()]
    return [str(v) for v in value or []]


# Labels Compose and Kiboto write themselves, and read back as their own: what a Compose file sets
# under them is dropped. A file labelled com.docker.compose.project.working_dir with another app's
# folder made "remove without a copy" (whole_app) remove that app's folder (OS10-APPSVM-11).
RESERVED_LABELS = (
    "com.docker.compose.",
    "com.kiboto.",
    "kiboto.",
    f"com.{legacy_names.OLD_NAME_START}.",
    f"{legacy_names.OLD_NAME_START}.",
)


def _own_labels(value: Any) -> dict[str, str]:
    """A service's labels without the ones Compose and Kiboto keep for themselves (RESERVED_LABELS)."""
    return {k: v for k, v in _labels(value).items() if not k.lower().startswith(RESERVED_LABELS)}


def _labels(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {str(k): "" if v is None else str(v) for k, v in value.items()}
    out = {}
    for item in value or []:
        k, _, v = str(item).partition("=")
        out[k] = v
    return out


def _duration_ns(value: Any) -> int:
    """'30s', '1m30s', '500ms' or a number of seconds, in nanoseconds."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value * 1e9)
    total = 0.0
    for num, unit in re.findall(r"([0-9.]+)\s*(ms|us|ns|h|m|s)?", str(value)):
        total += float(num) * {"h": 3600, "m": 60, "s": 1, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "": 1}[unit or "s"]
    return int(total * 1e9)


def _bytes(value: Any) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    m = re.match(r"^\s*([0-9.]+)\s*([kmgt]?)b?\s*$", str(value or ""), re.I)
    if not m:
        raise ComposeError(f"'{value}' is not a size")
    return int(float(m.group(1)) * 1024 ** "_kmgt".index(m.group(2).lower() or "_"))


def _ports(service: str, value: Any) -> tuple[dict[str, Any], dict[str, list[dict[str, str]]]]:
    exposed: dict[str, Any] = {}
    bindings: dict[str, list[dict[str, str]]] = {}
    for item in value or []:
        if isinstance(item, dict):
            target = str(item.get("target") or "")
            proto = str(item.get("protocol") or "tcp")
            published = str(item.get("published") or "")
            host_ip = str(item.get("host_ip") or "")
        else:
            spec, _, proto = str(item).partition("/")
            proto = proto or "tcp"
            parts = spec.rsplit(":", 2) if spec.count(":") >= 2 else spec.split(":")
            host_ip = parts[0] if len(parts) == 3 else ""
            published = parts[-2] if len(parts) >= 2 else ""
            target = parts[-1]
        if not re.match(r"^[0-9]+$", target) or (published and not re.match(r"^[0-9]+$", published)):
            raise ComposeError(f"{service}: the port '{item}' cannot be applied (ranges are not supported yet)")
        key = f"{target}/{proto}"
        exposed[key] = {}
        if published:
            bindings.setdefault(key, []).append({"HostIp": host_ip, "HostPort": published})
    return exposed, bindings


def _volumes(service: str, value: Any, project: str, base: str, named: set[str]) -> tuple[list[str], list[str]]:
    """Binds for host folders and named volumes; returns (binds, volumes this service uses)."""
    binds: list[str] = []
    used: list[str] = []
    for item in value or []:
        if isinstance(item, dict):
            kind = str(item.get("type") or "volume")
            src, dst = str(item.get("source") or ""), str(item.get("target") or "")
            mode = "ro" if item.get("read_only") else "rw"
            if kind not in ("bind", "volume"):
                raise ComposeError(f"{service}: a volume of type '{kind}' cannot be applied yet")
        else:
            parts = str(item).split(":")
            if len(parts) == 1:
                raise ComposeError(f"{service}: an anonymous volume ('{item}') cannot be applied; give it a name")
            src, dst = parts[0], parts[1]
            mode = parts[2] if len(parts) > 2 else "rw"
            kind = "bind" if src.startswith(("/", ".", "~")) else "volume"
        if not dst.startswith("/"):
            raise ComposeError(f"{service}: the volume target '{dst}' must be an absolute path")
        if kind == "bind":
            if src.startswith("~"):
                raise ComposeError(f"{service}: a folder in a home directory ('{src}') cannot be used")
            host = os.path.normpath(src if src.startswith("/") else os.path.join(base, src))
            binds.append(f"{host}:{dst}:{'ro' if 'ro' in mode.split(',') else 'rw'}")
        else:
            if src not in named:
                raise ComposeError(f"{service}: the volume '{src}' is not listed under volumes at the top of the file")
            binds.append(f"{project}_{src}:{dst}:{'ro' if 'ro' in mode.split(',') else 'rw'}")
            used.append(src)
    return binds, used


def _healthcheck(service: str, value: Any) -> dict[str, Any] | None:
    if not value:
        return None
    if value.get("disable"):
        return {"Test": ["NONE"]}
    test = value.get("test")
    if isinstance(test, str):
        test = ["CMD-SHELL", test]
    if not isinstance(test, list) or not test:
        raise ComposeError(f"{service}: the health check has no test")
    return {
        "Test": [str(t) for t in test],
        "Interval": _duration_ns(value.get("interval")),
        "Timeout": _duration_ns(value.get("timeout")),
        "Retries": int(value.get("retries") or 0),
        "StartPeriod": _duration_ns(value.get("start_period")),
    }


def _order(services: dict[str, Any]) -> list[str]:
    """Services in start order: each after what it depends on; a loop is refused."""
    done: list[str] = []
    seen: set[str] = set()

    def visit(name: str, path: tuple[str, ...]) -> None:
        if name in done:
            return
        if name in path:
            raise ComposeError(f"The services depend on each other in a loop: {' → '.join((*path, name))}")
        deps = services[name].get("depends_on") or []
        for dep in deps if isinstance(deps, list) else list(deps):
            if dep not in services:
                raise ComposeError(f"{name} depends on '{dep}', which is not in the file")
            visit(dep, (*path, name))
        if name not in seen:
            seen.add(name)
            done.append(name)

    for name in services:
        visit(name, ())
    return done


CONDITIONS = ("service_started", "service_healthy", "service_completed_successfully")


def _after(name: str, svc: dict[str, Any]) -> list[dict[str, Any]]:
    """What a service waits for before it starts (ADR 0012): the long form of depends_on with its
    condition and `required`; the short list form only starts after."""
    deps = svc.get("depends_on") or []
    if isinstance(deps, list):
        return [{"service": str(d), "condition": "service_started", "required": True} for d in deps]
    out = []
    for dep, spec in deps.items():
        spec = spec if isinstance(spec, dict) else {}
        cond = str(spec.get("condition") or "service_started")
        if cond not in CONDITIONS:
            raise ComposeError(f"{name}: the condition '{cond}' for {dep} is not one Compose knows")
        out.append({"service": str(dep), "condition": cond, "required": spec.get("required") is not False})
    return out


def fingerprint(body: dict[str, Any]) -> str:
    """What a container was created from: the same file gives the same fingerprint, so an unchanged
    service is kept as it is."""
    clean = {k: v for k, v in body.items() if k != "Labels"}
    clean["Labels"] = {k: v for k, v in (body.get("Labels") or {}).items() if k != HASH_LABEL}
    return hashlib.sha256(json.dumps(clean, sort_keys=True).encode()).hexdigest()[:16]


def build(compose_yaml: str, env_text: str | None, project: str, base: str) -> dict[str, Any]:
    """The file as Docker create requests: {project, network, volumes, services: [{name, container,
    body, after}]} in start order. Raises ComposeError with every reason it cannot be applied."""
    try:
        doc = yaml.safe_load(compose_yaml)
    except yaml.YAMLError as e:
        raise ComposeError(f"The file is not valid YAML: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("services"), dict) or not doc["services"]:
        raise ComposeError("The file has no services.")
    env = parse_env(env_text)
    doc = interpolate(doc, env)
    problems = [f"'{k}' at the top of the file" for k in doc if k not in TOP_KEYS and not str(k).startswith("x-")]
    project = re.sub(r"[^a-z0-9_-]", "", str(doc.get("name") or project).lower()) or "stack"
    named_vols = doc.get("volumes") or {}
    for vname, vdef in named_vols.items():
        if vdef and (vdef.get("driver") not in (None, "local") or vdef.get("external") or vdef.get("driver_opts")):
            problems.append(f"the volume '{vname}' (only plain local volumes are applied)")
    nets = doc.get("networks") or {}
    for nname, ndef in nets.items():
        if ndef and (ndef.get("driver") not in (None, "bridge") or ndef.get("ipam")):
            problems.append(f"the network '{nname}' (only plain bridge networks are applied)")
    services = doc["services"]
    for name, svc in services.items():
        if not isinstance(svc, dict):
            problems.append(f"the service '{name}' is empty")
            continue
        problems += [f"'{k}' in {name}" for k in svc if k not in SERVICE_KEYS and not str(k).startswith("x-")]
        if not svc.get("image"):
            problems.append(f"{name} has no image (building an image is not supported)")
    if problems:
        raise ComposeError("Kiboto cannot apply " + "; ".join(problems) + " yet.")
    default_net = f"{project}_default"
    out = []
    for name in _order(services):
        svc = services[name]
        exposed, bindings = _ports(name, svc.get("ports"))
        for e in _list_of(svc.get("expose")):
            exposed.setdefault(e if "/" in e else f"{e}/tcp", {})
        binds, _used = _volumes(name, svc.get("volumes"), project, base, set(named_vols))
        restart = str(svc.get("restart") or "no").split(":")[0]
        if restart not in RESTARTS:
            raise ComposeError(f"{name}: restart '{restart}' is not one Docker knows")
        env_list = _env_list(svc.get("environment"))
        for f in _list_of(svc.get("env_file")):
            path = os.path.normpath(os.path.join(base, f))
            if not path.startswith(base.rstrip("/") + "/") or not os.path.isfile(path):
                raise ComposeError(f"{name}: the env_file '{f}' must be a file in the stack's folder")
            with open(path, encoding="utf-8") as fh:
                env_list = [f"{k}={v}" for k, v in parse_env(fh.read()).items()] + env_list
        net_mode = svc.get("network_mode")
        host: dict[str, Any] = {
            "Binds": binds,
            "PortBindings": bindings,
            "RestartPolicy": {"Name": restart},
            "NetworkMode": net_mode or default_net,
        }
        optional = {
            "Privileged": bool(svc.get("privileged")) or None,
            "CapAdd": _list_of(svc.get("cap_add")) or None,
            "CapDrop": _list_of(svc.get("cap_drop")) or None,
            "SecurityOpt": _list_of(svc.get("security_opt")) or None,
            "ExtraHosts": _list_of(svc.get("extra_hosts")) or None,
            "Dns": _list_of(svc.get("dns")) or None,
            "GroupAdd": _list_of(svc.get("group_add")) or None,
            "Init": bool(svc.get("init")) or None,
            "ShmSize": _bytes(svc["shm_size"]) if svc.get("shm_size") else None,
            "Memory": _bytes(svc["mem_limit"]) if svc.get("mem_limit") else None,
            "NanoCpus": int(float(svc["cpus"]) * 1e9) if svc.get("cpus") else None,
            "Tmpfs": {str(t).split(":")[0]: (str(t).split(":", 1) + [""])[1] for t in _list_of(svc.get("tmpfs"))}
            or None,
            "Devices": [
                {
                    "PathOnHost": d.split(":")[0],
                    "PathInContainer": (d.split(":") + [d.split(":")[0]])[1],
                    "CgroupPermissions": "rwm",
                }
                for d in _list_of(svc.get("devices"))
            ]
            or None,
        }
        host.update({k: v for k, v in optional.items() if v is not None})
        cname = str(svc.get("container_name") or f"{project}-{name}-1")
        body: dict[str, Any] = {
            "Image": str(svc["image"]),
            "Env": env_list,
            "ExposedPorts": exposed,
            "HostConfig": host,
            "Labels": {
                **_own_labels(svc.get("labels")),
                "com.docker.compose.project": project,
                "com.docker.compose.service": name,
            },
        }
        if not net_mode:
            body["NetworkingConfig"] = {"EndpointsConfig": {default_net: {"Aliases": [name]}}}
        for key, field in (("hostname", "Hostname"), ("user", "User"), ("working_dir", "WorkingDir")):
            if svc.get(key):
                body[field] = str(svc[key])
        for key, field in (("command", "Cmd"), ("entrypoint", "Entrypoint")):
            if svc.get(key) is not None:
                v = svc[key]
                body[field] = [str(x) for x in v] if isinstance(v, list) else shlex.split(str(v))
        if svc.get("tty"):
            body["Tty"] = True
        if svc.get("stdin_open"):
            body["OpenStdin"] = True
        if svc.get("stop_grace_period"):
            body["StopTimeout"] = int(_duration_ns(svc["stop_grace_period"]) / 1e9)
        hc = _healthcheck(name, svc.get("healthcheck"))
        if hc:
            body["Healthcheck"] = hc
        body["Labels"][HASH_LABEL] = fingerprint(body)
        healthy = bool(hc and hc["Test"] != ["NONE"])
        out.append({"name": name, "container": cname, "body": body, "healthcheck": healthy, "after": _after(name, svc)})
    once = {d["service"] for s in out for d in s["after"] if d["condition"] == "service_completed_successfully"}
    for s in out:
        s["oneshot"] = s["name"] in once
    return {
        "project": project,
        "network": default_net,
        "volumes": list(named_vols),
        "volume_dir": volume_dir(base),
        "services": out,
    }


# ---------------------------------------------------------------- what would change


def _why_replaced(current: dict[str, Any], body: dict[str, Any]) -> list[str]:
    """What differs, in words, between a running container and its new definition."""
    why = []
    cfg = current.get("Config") or {}
    hc = current.get("HostConfig") or {}
    if cfg.get("Image") != body["Image"]:
        why.append(f"image {cfg.get('Image')} → {body['Image']}")
    if set(cfg.get("Env") or []) - set(body.get("Env") or []) or (
        set(body.get("Env") or []) - set(cfg.get("Env") or [])
    ):
        why.append("settings (environment)")
    if (hc.get("PortBindings") or {}) != (body["HostConfig"].get("PortBindings") or {}):
        why.append("ports")
    if sorted(hc.get("Binds") or []) != sorted(body["HostConfig"].get("Binds") or []):
        why.append("folders")
    return why or ["its definition changed"]


def _reach(body: dict[str, Any]) -> dict[str, list[str]]:
    """The host ports a part opens and the host folders it keeps its data in (named volumes are
    Docker's own and not listed)."""
    hc = body.get("HostConfig") or {}
    ports = sorted(
        {
            str(b.get("HostPort"))
            for bs in (hc.get("PortBindings") or {}).values()
            for b in bs or []
            if b.get("HostPort")
        },
        key=lambda p: (len(p), p),
    )
    folders = [str(b).split(":", 1)[0] for b in hc.get("Binds") or [] if str(b).startswith("/")]
    return {"ports": ports, "folders": folders}


def plan(
    built: dict[str, Any], current: list[dict[str, Any]], elevated_reasons: Callable[[dict[str, Any]], list[str]]
) -> dict[str, Any]:
    """Per service: new, replace (with why), keep; containers of the stack no longer in the file:
    remove. Host-level access is listed per service."""
    by_service = {}
    for c in current:
        svc = ((c.get("Config") or {}).get("Labels") or {}).get("com.docker.compose.service")
        if svc:
            by_service[svc] = c
    steps = []
    elevated = []
    for s in built["services"]:
        reasons = elevated_reasons(s["body"])
        if reasons:
            elevated.append({"service": s["name"], "reasons": reasons})
        old = by_service.get(s["name"])
        # the ports it opens and the folders it keeps, for the "Checked. It will:" list (appcv-e)
        step = {"service": s["name"], "image": s["body"]["Image"], **_reach(s["body"])}
        if not old:
            steps.append({**step, "action": "new"})
            continue
        old_hash = ((old.get("Config") or {}).get("Labels") or {}).get(HASH_LABEL)
        if old_hash == s["body"]["Labels"][HASH_LABEL]:
            steps.append({**step, "action": "keep"})
        else:
            steps.append({**step, "action": "replace", "why": _why_replaced(old, s["body"])})
    names = {s["name"] for s in built["services"]}
    for svc, c in by_service.items():
        if svc not in names:
            steps.append({"service": svc, "action": "remove", "image": (c.get("Config") or {}).get("Image")})
    return {"project": built["project"], "steps": steps, "elevated": elevated}


# ---------------------------------------------------------------- applying it


class Docker:
    """The few Docker calls apply needs; tests pass a fake."""

    def __init__(self, request: Callable[..., tuple[int, Any]], pull: Callable[[str], tuple[bool, str]]):
        self.request = request
        self.pull = pull


VOLUME_LABEL = "kiboto.volume.folder"


def volume_dir(base: str) -> str:
    """Where named volumes keep their files (C2): on Kiboto OS a folder of the app's own on its
    pool (<app folder>/volumes), so pool snapshots, backups and a new system disk keep them; Docker's
    own folder on the system disk kept them before. "" elsewhere, or for an app folder that is on
    the system disk itself."""
    from backend import runtime
    from backend.hardware.pal import system_disk

    if not base or not os.path.isabs(base) or base == "/" or not runtime.managed_host():
        return ""
    return "" if system_disk.on_it(base) else os.path.join(base, "volumes")


def _volume_body(built: dict[str, Any], v: str) -> dict[str, Any]:
    """The create request of one named volume: a plain local volume, or one whose files are in a
    folder of the app's (a local volume bound to it: Docker still fills it from the image at first
    use, as it does a volume of its own)."""
    labels = {"com.docker.compose.project": built["project"], "com.docker.compose.volume": v}
    body: dict[str, Any] = {"Name": f"{built['project']}_{v}", "Labels": labels}
    if built.get("volume_dir"):
        folder = os.path.join(built["volume_dir"], re.sub(r"[^A-Za-z0-9_.-]", "_", v))
        new_folders(folder)
        body["Driver"] = "local"
        body["DriverOpts"] = {"type": "none", "o": "bind", "device": folder}
        labels[VOLUME_LABEL] = folder
    return body


def _ensure_network(docker: Docker, built: dict[str, Any]) -> None:
    st, _ = docker.request("GET", f"/networks/{built['network']}")
    if st != 200:
        labels = {"com.docker.compose.project": built["project"], "com.docker.compose.network": "default"}
        from backend.services.docker_range import with_range

        body = with_range({"Name": built["network"], "Driver": "bridge", "Labels": labels}, docker.request)
        st, resp = docker.request("POST", "/networks/create", body=body)
        if st not in (200, 201):
            raise ComposeError(f"The network {built['network']} could not be made: {resp}")
    for v in built["volumes"]:
        name = f"{built['project']}_{v}"
        st, _ = docker.request("GET", f"/volumes/{name}")
        if st != 200:  # a volume that is there already keeps its files where they are
            st, resp = docker.request("POST", "/volumes/create", body=_volume_body(built, v))
            if st not in (200, 201):
                raise ComposeError(f"The volume {name} could not be made: {resp}")


SETTLE_SECS = 5  # without a health check, a part must keep running this long


def _wait_running(
    docker: Docker, cid: str, healthcheck: bool, wait: Callable[[float], Any], limit: float, settle: float = SETTLE_SECS
) -> str:
    """'' once it runs and keeps running (or is healthy where it has a check), else why not. Tried
    on a real Docker engine: a container that exits a moment after its start was "running" at the
    first look, so a broken file replaced a working app instead of going back."""
    waited = steady = 0.0
    restarts = None
    while True:
        st, info = docker.request("GET", f"/containers/{cid}/json")
        state = (info or {}).get("State") or {} if st == 200 else {}
        if st == 200 and not state.get("Running") and state.get("Status") in ("exited", "dead"):
            return f"stopped (exit code {state.get('ExitCode')})"
        count = (info or {}).get("RestartCount", 0) if st == 200 else 0
        if state.get("Restarting") or (restarts is not None and count > restarts):
            return f"keeps restarting (exit code {state.get('ExitCode')})"
        restarts = count if restarts is None else restarts
        health = (state.get("Health") or {}).get("Status")
        if health == "unhealthy":
            return "its health check failed"
        if state.get("Running") and healthcheck and health == "healthy":
            return ""
        if state.get("Running") and not healthcheck:
            if steady >= settle:
                return ""
            steady += 1.0
        else:
            steady = 0.0
        if waited >= limit + settle:
            return "did not become healthy in time" if healthcheck else "did not start in time"
        wait(1.0)
        waited += 1.0


def _wait_done(docker: Docker, cid: str, wait: Callable[[float], Any], limit: float) -> str:
    """'' once a one-shot part (an init or migration step) has exited with 0, else why not."""
    waited = 0.0
    while True:
        st, info = docker.request("GET", f"/containers/{cid}/json")
        state = (info or {}).get("State") or {} if st == 200 else {}
        if state.get("Status") in ("exited", "dead") and not state.get("Running"):
            code = state.get("ExitCode")
            return "" if code == 0 else f"stopped (exit code {code})"
        if waited >= limit:
            return "did not finish in time"
        wait(1.0)
        waited += 1.0


def _deps_ready(
    s: dict[str, Any],
    ids: dict[str, str],
    hcs: dict[str, bool],
    docker: Docker,
    wait: Callable[[float], Any],
    limit: float,
) -> tuple[str, str]:
    """('', '') when every part this one waits for is there as its depends_on condition asks, else
    (the part, why not). A dependency marked required: false never holds it back."""
    for dep in s.get("after") or []:
        cid = ids.get(dep["service"])
        if dep["condition"] == "service_started" or not cid:
            continue
        if dep["condition"] == "service_completed_successfully":
            why = _wait_done(docker, cid, wait, limit)
        else:
            why = _wait_running(docker, cid, hcs.get(dep["service"], False), wait, limit)
        if why and dep["required"]:
            return dep["service"], why
    return "", ""


def why_text(part: str, why: str) -> dict[str, Any]:
    """The message key and values of a part's failure (from _wait_running or a Docker answer), so
    the Jobs centre says it in the reader's language; the English stays in the error."""
    code = re.search(r"exit code (-?\d+)", why)
    for prefix, key in (
        ("stopped", "apply_part_stopped"),
        ("keeps restarting", "apply_part_restarting"),
        ("its health check failed", "apply_part_unhealthy"),
        ("did not", "apply_part_slow"),
    ):
        if why.startswith(prefix):
            params = {"part": part, "code": code.group(1) if code else ""}
            return {"msg_key": f"srv.{key}", "params": params}  # gitleaks:allow (a text key)
    return {"msg_key": "srv.apply_part_failed", "params": {"part": part, "error": why}}  # gitleaks:allow (a text key)


def apply_built(
    built: dict[str, Any],
    current: list[dict[str, Any]],
    docker: Docker,
    elevated_ok: bool,
    progress: Callable[[str, int], Any] = lambda msg, pct: None,
    wait: Callable[[float], Any] = time.sleep,
    elevated_reasons: Callable[[dict[str, Any]], list[str]] = lambda body: [],
    limit: float = 60.0,
) -> dict[str, Any]:
    """Applies a built file; on any failure everything goes back. Returns {ok, steps, error}."""
    the_plan = plan(built, current, elevated_reasons)
    if the_plan["elevated"] and not elevated_ok:
        raise ComposeError("The file asks for host-level access; confirm it first.")
    by_service = {((c.get("Config") or {}).get("Labels") or {}).get("com.docker.compose.service"): c for c in current}
    todo = {s["service"]: s["action"] for s in the_plan["steps"]}
    images = sorted({s["body"]["Image"] for s in built["services"] if todo[s["name"]] in ("new", "replace")})
    for i, image in enumerate(images):
        progress(f"Getting {image}", 5 + int(40 * i / max(len(images), 1)))
        ok, err = docker.pull(image)
        if not ok:
            return {
                "ok": False,
                "steps": the_plan["steps"],
                "error": f"{image} could not be downloaded: {err}. Nothing was changed.",
                "text": {
                    "msg_key": "srv.apply_pull_failed",  # gitleaks:allow (a text key)
                    "params": {"image": image, "error": f"{err}"},
                },
            }
    _ensure_network(docker, built)
    started: list[tuple[str, str, bool]] = []  # (service, container id, health check)
    aside: list[dict[str, Any]] = []

    def go_back(error: str, text: dict[str, Any] | None = None) -> dict[str, Any]:
        for _svc, cid, _hc in started:
            docker.request("DELETE", f"/containers/{cid}?force=true&v=false")
        for a in reversed(aside):
            docker.request("POST", f"/containers/{a['aside']}/rename?name={a['name']}")
            if a["was_running"]:
                docker.request("POST", f"/containers/{a['name']}/start")
        logger.warning("compose_apply: %s went back: %s", built["project"], error)
        out = {"ok": False, "steps": the_plan["steps"], "error": error + " Everything is back as it was."}
        if text:
            out["text"] = text
        return out

    def set_aside(c: dict[str, Any]) -> None:
        name = str(c.get("Name") or "").lstrip("/")
        was_running = bool((c.get("State") or {}).get("Running"))
        if was_running:
            docker.request("POST", f"/containers/{name}/stop?t=10")
        st, resp = docker.request("POST", f"/containers/{name}/rename?name={name}{ASIDE_SUFFIX}")
        if st not in (200, 204):
            if was_running:
                docker.request("POST", f"/containers/{name}/start")
            raise ComposeError(f"{name} could not be set aside: {resp}")
        aside.append({"name": name, "aside": name + ASIDE_SUFFIX, "was_running": was_running})

    n = len(built["services"])
    hcs = {s["name"]: s["healthcheck"] for s in built["services"]}
    ids = {svc: str(c.get("Id") or c.get("Name") or "").lstrip("/") for svc, c in by_service.items() if svc}
    for i, s in enumerate(built["services"]):
        action = todo[s["name"]]
        if action == "keep":
            continue
        dep, why = _deps_ready(s, ids, hcs, docker, wait, limit)
        if dep:
            return go_back(f"{s['name']} waited for {dep}, which {why}.", why_text(dep, why))
        progress(f"Starting {s['name']}", 50 + int(40 * i / max(n, 1)))
        try:
            if action == "replace":
                set_aside(by_service[s["name"]])
        except ComposeError as e:
            return go_back(str(e))
        headers = {"X-Kiboto-Elevated": "1"} if elevated_ok and elevated_reasons(s["body"]) else {}
        st, resp = docker.request("POST", f"/containers/create?name={s['container']}", body=s["body"], headers=headers)
        cid = resp.get("Id") if st == 201 and isinstance(resp, dict) else None
        if not cid:
            return go_back(f"{s['name']} could not be created: {resp}.", why_text(s["name"], f"{resp}"))
        started.append((s["name"], cid, s["healthcheck"]))
        ids[s["name"]] = cid
        st, resp = docker.request("POST", f"/containers/{cid}/start")
        if st not in (204, 304):
            return go_back(f"{s['name']} could not be started: {resp}.", why_text(s["name"], f"{resp}"))
    progress("Checking that everything runs", 92)
    once = {s["name"] for s in built["services"] if s.get("oneshot")}
    for svc, cid, hc in started:
        why = _wait_done(docker, cid, wait, limit) if svc in once else _wait_running(docker, cid, hc, wait, limit)
        if why:
            return go_back(f"{svc} {why}.", why_text(svc, why))
    for svc, action in todo.items():
        if action == "remove":
            c = by_service[svc]
            name = str(c.get("Name") or "").lstrip("/")
            docker.request("POST", f"/containers/{name}/stop?t=10")
            docker.request("DELETE", f"/containers/{name}?v=false")
    for a in aside:
        docker.request("DELETE", f"/containers/{a['aside']}?v=false")
    progress("Done", 100)
    return {"ok": True, "steps": the_plan["steps"], "error": ""}


def create_stopped(
    built: dict[str, Any],
    docker: Docker,
    elevated_reasons: Callable[[dict[str, Any]], list[str]] = lambda body: [],
) -> dict[str, Any]:
    """The containers of a built file made but not started: an app restored as a copy waits for a
    person to start it (mkt-a). Never a part that asks for host-level access: that waits for a
    person's look at the file. An image that is not here is pulled first; when a part can't be
    made, the parts made before it are removed again. {ok, made, error, elevated}."""
    elevated = sorted(s["name"] for s in built["services"] if elevated_reasons(s["body"]))
    if elevated:
        return {"ok": False, "made": [], "elevated": elevated, "error": "The file asks for host-level access."}
    for image in sorted({s["body"]["Image"] for s in built["services"]}):
        st, _ = docker.request("GET", f"/images/{image}/json")
        if st != 200:
            ok, err = docker.pull(image)
            if not ok:
                return {"ok": False, "made": [], "elevated": [], "error": f"{image} could not be downloaded: {err}"}
    _ensure_network(docker, built)
    made: list[str] = []
    for s in built["services"]:
        st, resp = docker.request("POST", f"/containers/create?name={s['container']}", body=s["body"])
        if st != 201 or not isinstance(resp, dict) or not resp.get("Id"):
            for cid in made:
                docker.request("DELETE", f"/containers/{cid}?force=true&v=false")
            return {"ok": False, "made": [], "elevated": [], "error": f"{s['name']} could not be made: {resp}"}
        made.append(str(resp["Id"]))
    return {"ok": True, "made": [s["container"] for s in built["services"]], "elevated": [], "error": ""}
