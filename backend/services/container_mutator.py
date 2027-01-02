"""
Kiboto - Container Mutation & Zero-Downtime Resource Tuning Subsystem
Supports:
1. Live zero-downtime CPU and Memory limit tuning via POST /containers/{id}/update.
2. Atomic Clone-and-Recreate port reconfiguration with automatic rollback.
3. Host socket port pre-flight conflict detection.
100% OS-agnostic and hardware-agnostic.
"""

import json
import os
import socket
import time
import urllib.parse
from collections.abc import Callable, Iterator
from typing import Any, Optional

from backend import legacy_names, product, runtime
from backend.config import docker_sock, logger
from backend.ignored_errors import ignored
from backend.services import app_update_journal as update_journal
from backend.services.compose_synthesizer import fetch_container_raw_inspect
from backend.services.docker_client import UnixHTTPConnection  # noqa: F401

# Sent with container creates the user confirmed; the Docker proxy refuses
# privileged settings without it (SEC-09).
ELEVATED = {"X-Kiboto-Elevated": "1"}


def _docker_request(
    method: str,
    path: str,
    body: dict | None = None,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Docker API request: status and decoded body (see backend.docker_client)."""
    from backend.docker_client import docker_request as _core_docker_request

    return _core_docker_request(method, path, body=body, timeout=timeout, headers=headers)


docker_request = _docker_request  # shared with the name service (NFEAT-8)


def check_port_available_detailed(port: int, proto: str = "tcp", host: str = "0.0.0.0") -> tuple[bool, str | None]:
    """
    Checks if a local port is available to bind without conflicts.
    1. Inspects active Docker containers via Docker Unix socket.
    2. Inspects host procfs sockets (/host/proc/1/net/tcp, etc.) where PID 1
       operates in the host network namespace.
    3. Inspects container socket bind fallback.
    Returns (True, None) if free, or (False, "<owner>") if busy.
    """
    if not (1 <= port <= 65535):
        return False, "invalid port range"

    proto_lower = proto.lower()

    # 1. Inspect Docker containers via Docker engine API
    try:
        st, containers = _docker_request("GET", "/containers/json", timeout=2.0)
        if st == 200 and isinstance(containers, list):
            for c in containers:
                c_name = (c.get("Names") or [""])[0].lstrip("/")
                for p in c.get("Ports", []):
                    pub = p.get("PublicPort")
                    p_type = p.get("Type", "tcp").lower()
                    if pub == port and p_type == proto_lower:
                        return False, f"container '{c_name}'"
    except Exception:
        ignored("backend.services.container_mutator.check_port_available_detailed")

    # 2. Inspect host and container procfs network tables
    hex_port = f"{port:04X}"
    proc_paths = (
        (
            "/host/proc/1/net/tcp",
            "/host/proc/1/net/tcp6",
            "/proc/1/net/tcp",
            "/proc/1/net/tcp6",
            "/host/proc/net/tcp",
            "/host/proc/net/tcp6",
            "/proc/net/tcp",
            "/proc/net/tcp6",
        )
        if proto_lower == "tcp"
        else (
            "/host/proc/1/net/udp",
            "/host/proc/1/net/udp6",
            "/proc/1/net/udp",
            "/proc/1/net/udp6",
            "/host/proc/net/udp",
            "/host/proc/net/udp6",
            "/proc/net/udp",
            "/proc/net/udp6",
        )
    )

    for proc_path in proc_paths:
        if os.path.exists(proc_path):
            try:
                with open(proc_path) as f:
                    for line in f:
                        fields = line.strip().split()
                        if proto_lower == "tcp":
                            if len(fields) >= 4 and fields[3] == "0A":  # TCP_LISTEN
                                if fields[1].endswith(f":{hex_port}"):
                                    return False, "host service"
                        else:
                            if len(fields) >= 2 and fields[1].endswith(f":{hex_port}"):
                                return False, "host service"
            except Exception:
                ignored("backend.services.container_mutator.check_port_available_detailed")

    # 3. Direct socket bind attempt
    sock_type = socket.SOCK_STREAM if proto_lower == "tcp" else socket.SOCK_DGRAM
    try:
        with socket.socket(socket.AF_INET, sock_type) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((host, port))
            return True, None
    except OSError:
        return False, "local service"


def check_port_available(port: int, proto: str = "tcp", host: str = "0.0.0.0") -> bool:
    """
    Backwards-compatible boolean wrapper for check_port_available_detailed.
    """
    avail, _ = check_port_available_detailed(port, proto, host)
    return avail


ON_FAILURE_TRIES = 5  # an app that keeps failing stops after this many starts and is told about


def update_container_resources(
    cid: str,
    memory_mb: int | None = None,
    nano_cpus: float | None = None,
    cpu_shares: int | None = None,
    restart_policy: str | None = None,
) -> dict[str, Any]:
    """
    Applies zero-downtime resource changes (Memory, CPU quota, Restart Policy)
    via official Docker Engine API: POST /containers/{id}/update.
    """
    payload: dict[str, Any] = {}
    if memory_mb is not None:
        if memory_mb < 0:
            raise ValueError("memory_mb must be >= 0 (0 for unlimited)")
        payload["Memory"] = int(memory_mb * 1024 * 1024)
        if memory_mb > 0:
            # Docker requires MemorySwap >= Memory when updating memory
            payload["MemorySwap"] = int(memory_mb * 1024 * 1024 * 2)

    if nano_cpus is not None:
        if nano_cpus < 0:
            raise ValueError("nano_cpus must be >= 0")
        payload["NanoCPUs"] = int(nano_cpus * 1e9)

    if cpu_shares is not None:
        payload["CpuShares"] = int(cpu_shares)

    if restart_policy:
        valid_policies = ["no", "always", "unless-stopped", "on-failure"]
        if restart_policy not in valid_policies:
            raise ValueError(f"restart_policy must be one of {valid_policies}")
        policy: dict[str, Any] = {"Name": restart_policy}
        if restart_policy == "on-failure":  # App Center: "After 5 tries it stops and tells you"
            policy["MaximumRetryCount"] = ON_FAILURE_TRIES
        payload["RestartPolicy"] = policy

    if not payload:
        return {"status": "no_changes", "message": "No resource limits specified to update."}

    status, resp = _docker_request("POST", f"/containers/{cid}/update", body=payload)
    if status == 200:
        from backend.hardware.docker_stats import forget_answers

        forget_answers()
        return {
            "status": "success",
            "message": "Container resource limits updated successfully with zero downtime.",
            "updated_fields": list(payload.keys()),
            "warnings": resp.get("Warnings", []),
        }
    else:
        err_msg = resp.get("message") or resp.get("raw") or f"HTTP {status}"
        raise RuntimeError(f"Docker API resource update failed: {err_msg}")


def pull_events(res: Any) -> Iterator[dict[str, Any]]:
    """Read through EOF. A 200 response can still end in a registry error or an incomplete pull."""
    complete = False
    while chunk := res.readline():
        if not chunk.strip():
            continue
        event = json.loads(chunk)
        if not isinstance(event, dict) or "error" in event or "errorDetail" in event:
            raise RuntimeError("Docker reported an error while downloading the image.")
        # A layer finishing, or even every layer being cached, does not mean
        # the daemon has installed the image. Read through any trailing error.
        status = event.get("status")
        if not isinstance(status, str):
            raise RuntimeError("Docker returned an invalid download status.")
        complete = status.rstrip().startswith(
            ("Status: Downloaded newer image for ", "Status: Image is up to date for ")
        )
        yield event
    if not complete:
        raise RuntimeError("Docker closed the download without confirming the image was ready.")


def _read_pull(res: Any, progress: Callable[[int], None] | None) -> None:
    """Docker can return a registry error inside a successful HTTP response. Count only
    actual download bytes, once per layer. Extraction is a different unit of work."""
    layers: dict[str, int] = {}
    total = 0
    last = -1.0
    for event in pull_events(res):
        status = event["status"]
        if progress is None or status != "Downloading":
            continue
        layer = event.get("id")
        current = (event.get("progressDetail") or {}).get("current")
        if not isinstance(layer, str) or not isinstance(current, int) or current <= layers.get(layer, 0):
            continue
        total += current - layers.get(layer, 0)
        layers[layer] = current
        now = time.monotonic()
        if now - last >= 0.5:
            progress(total)
            last = now


def pull_container_image(image: str, timeout: float = 180.0, *, progress: Callable[[int], None] | None = None) -> bool:
    """
    Pulls a Docker image using Docker Engine Unix socket API:
    POST /images/create?fromImage={repo}&tag={tag}.
    Streams pull progress chunks until complete.
    """
    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        raise RuntimeError("Docker socket /var/run/docker.sock not found")

    from backend.services.image_ref import pull_params

    repo, tag = pull_params(image)

    url_path = f"/images/create?fromImage={urllib.parse.quote(repo)}&tag={urllib.parse.quote(tag)}"
    conn = UnixHTTPConnection(sock_path, timeout=timeout)
    try:
        conn.request("POST", url_path)
        res = conn.getresponse()
        if res.status != 200:
            raw = res.read().decode("utf-8", errors="replace")
            logger.error(f"[Docker Pull] Pull failed for '{image}' (HTTP {res.status}): {raw}")
            raise RuntimeError(f"Docker API pull failed for '{image}': {raw[:200]}")

        _read_pull(res, progress)
        logger.info(f"[Docker Pull] Successfully pulled image '{image}'")
        return True
    except Exception as exc:
        logger.error(f"[Docker Pull] Exception pulling '{image}': {exc}")
        raise RuntimeError(f"Failed to pull image '{image}': {exc}") from exc
    finally:
        try:
            conn.close()
        except Exception:
            ignored("backend.services.container_mutator.pull_container_image")


class ElevationNeeded(Exception):
    """A recreate would give the container more access to the host than it has now (SEC-2)."""

    def __init__(self, reasons: list[str]):
        self.reasons = reasons
        super().__init__(", ".join(reasons))


def admin_needed_errors() -> tuple[type[Exception], ...]:
    """What an update raises when only an administrator can make it: full control of the machine
    (PasswordNeeded, Kiboto OS) or more access to the host than before (ElevationNeeded).
    Unattended updates catch these, skip the app and tell the person instead of failing (or
    dying in a thread)."""
    from backend.services.elevation_password import PasswordNeeded

    return (PasswordNeeded, ElevationNeeded)


def _image_repo(image: str) -> str:
    """'registry:5000/team/app:1.2@sha256:..' -> 'registry:5000/team/app' (a tag change keeps the repo)."""
    ref = (image or "").split("@", 1)[0]
    head, _, tail = ref.rpartition(":")
    return head if head and "/" not in tail else ref


def recreate_elevation(
    host_config: dict[str, Any], create_body: dict[str, Any], old_image: str, new_image: str
) -> list[str]:
    """What a recreate would add: host access the container doesn't have yet, or a different image
    running with the host access it has (empty = nothing new, safe to apply)."""
    from backend import docker_proxy

    old = set(docker_proxy.reasons_here("/containers/create", {"HostConfig": host_config or {}}))
    new = docker_proxy.reasons_here("/containers/create", create_body)
    added = [r for r in new if r not in old]
    if new and _image_repo(old_image) != _image_repo(new_image):
        added.append(f"image {new_image} would run with host access")
    return added


def _recreate_ports(config: Any, host_config: Any, port_bindings: Any) -> Any:
    """recreate_container: port bindings and exposed ports."""
    cloned_port_bindings: dict[str, Any] = dict(host_config.get("PortBindings") or {})
    cloned_exposed_ports: dict[str, Any] = dict(config.get("ExposedPorts") or {})

    if port_bindings is not None:
        cloned_port_bindings = {}
        cloned_exposed_ports = {}
        current_ports = host_config.get("PortBindings", {})

        for pb in port_bindings:
            cp = pb.get("container_port")
            hp = pb.get("host_port")
            proto = pb.get("proto", "tcp").lower()
            host_ip = pb.get("host_ip", "")

            if not cp:
                continue

            port_key = f"{cp}/{proto}"
            cloned_exposed_ports[port_key] = {}

            if hp is not None and int(hp) > 0:
                hp_int = int(hp)
                if not check_port_available(hp_int, proto=proto):
                    already_bound_by_self = any(
                        any(int(b.get("HostPort", 0)) == hp_int for b in binds_list)
                        for binds_list in current_ports.values()
                    )
                    if not already_bound_by_self:
                        raise ValueError(
                            f"Port collision: Host port {hp_int}/{proto} is already in use by another service."
                        )
                cloned_port_bindings[port_key] = [{"HostIp": host_ip, "HostPort": str(hp_int)}]
    return cloned_exposed_ports, cloned_port_bindings


HIDDEN = "••••••••"


def _refuse_hidden_text(env: list[str] | None, current: list[str]) -> None:
    """A value that still holds the dots the details view shows is never written into a container
    (SET-07). A whole value of dots is put back from the container as it is (the key is known
    there). Dots inside a longer value cannot be: "postgres://app:••••••••@db/app" was written
    into the new container as shown. The save is refused before anything is touched."""
    known = {item.split("=", 1)[0] for item in current if "=" in item}
    bad = []
    for item in env or []:
        key, _, value = str(item).strip().partition("=")
        if HIDDEN in value and not (value == HIDDEN and key in known):
            bad.append(key)
    if bad:
        raise ValueError(
            f"{', '.join(bad[:6])} still {'holds' if len(bad) == 1 else 'hold'} hidden text (••••••••), which would "
            "be written into the app as it is. Nothing was changed. Open Edit again: it shows the real values."
        )


# What an image sets for its containers: copied into a new container on a new image, the old
# image's PATH, entrypoint or working folder overrode the new image's (self_updater does the same
# for Kiboto itself)
_IMAGE_DEFAULTS = ("Cmd", "Entrypoint", "WorkingDir", "User")
# What a container's own run or Compose file sets and recreate dropped: a healthcheck from Compose
# or the catalog was gone after the first update
_CARRIED_OVER = ("Healthcheck", "Tty", "OpenStdin", "Domainname")


def _old_image_config(inspect_data: dict[str, Any]) -> dict[str, Any]:
    """The image the container was made from: its own Config ({} when Docker can't say)."""
    ref = str(inspect_data.get("Image") or "")
    if not ref:
        return {}
    try:
        st, info = _docker_request("GET", f"/images/{urllib.parse.quote(ref, safe=':@')}/json", timeout=10.0)
    except OSError:
        return {}
    return dict(info.get("Config") or {}) if st == 200 and isinstance(info, dict) else {}


def _without_image_defaults(
    create_body: dict[str, Any], config: dict[str, Any], image_cfg: dict[str, Any], container_id: str
) -> dict[str, Any]:
    """Only what the container itself set: the new image brings its own defaults."""
    if not image_cfg:
        return create_body
    for key in _IMAGE_DEFAULTS:
        if key in create_body and create_body[key] == image_cfg.get(key):
            create_body.pop(key)
    image_env = set(image_cfg.get("Env") or [])
    create_body["Env"] = [e for e in create_body.get("Env") or [] if e not in image_env]
    image_labels = image_cfg.get("Labels") or {}
    create_body["Labels"] = {k: v for k, v in (create_body.get("Labels") or {}).items() if image_labels.get(k) != v}
    for key in _CARRIED_OVER:
        if config.get(key) not in (None, "", False) and config.get(key) != image_cfg.get(key):
            create_body[key] = config[key]
    hostname = str(config.get("Hostname") or "")
    if hostname and not container_id.startswith(hostname):  # Docker's default is the id's start
        create_body["Hostname"] = hostname
    return create_body


def _anonymous_volumes(inspect_data: dict[str, Any], host_config: dict[str, Any]) -> list[str]:
    """Binds for the volumes Docker made for the image's VOLUMEs (no name given): a new container
    got new empty ones, and the old, left behind, could be pruned with the data (docker run mysql
    with no -v, then Update: an empty database)."""
    taken = {str(b).split(":")[1] for b in host_config.get("Binds") or [] if str(b).count(":") >= 1}
    taken |= {str(m.get("Target") or "") for m in host_config.get("Mounts") or [] if isinstance(m, dict)}
    out = []
    for m in inspect_data.get("Mounts") or []:
        if not isinstance(m, dict) or m.get("Type") != "volume":
            continue
        name, dest = str(m.get("Name") or ""), str(m.get("Destination") or "")
        if len(name) == 64 and all(c in "0123456789abcdef" for c in name) and dest and dest not in taken:
            out.append(f"{name}:{dest}")
    return out


def _recreate_payload(cloned_exposed_ports: Any, config: Any, env: Any, new_host_config: Any, target_image: Any) -> Any:
    """recreate_container: the create payload from the current inspect."""
    orig_env_list = config.get("Env", []) or []
    orig_env_map = {}
    for item in orig_env_list:
        if "=" in item:
            k, v = item.split("=", 1)
            orig_env_map[k] = v

    if env is not None:
        target_env = []
        for e in env:
            if not e or not e.strip():
                continue
            item = e.strip()
            if "=" in item:
                k, v = item.split("=", 1)
                if v == "••••••••" and k in orig_env_map:
                    target_env.append(f"{k}={orig_env_map[k]}")
                    continue
            target_env.append(item)
    else:
        target_env = orig_env_list
    create_body: dict[str, Any] = {
        "Image": target_image,
        "Env": target_env,
        "Cmd": config.get("Cmd"),
        "Entrypoint": config.get("Entrypoint"),
        "WorkingDir": config.get("WorkingDir"),
        "User": config.get("User"),
        "Labels": legacy_names.relabeled(config.get("Labels")),  # a container made before: the new names
        "ExposedPorts": cloned_exposed_ports,
        "StopSignal": config.get("StopSignal"),
        "StopTimeout": config.get("StopTimeout"),
        "HostConfig": new_host_config,
    }
    return create_body


def _verify_live(
    new_id: str, target_name: str, grace_period_seconds: float, timeout: float, was_running: bool, starting_ok: bool
) -> None:
    """Two-tier liveness and healthcheck verification over the grace period, before the old
    container is removed. Raises RuntimeError when the new container does not hold up."""
    logger.info(
        "[Container Recreate] Verifying container '%s' liveness for %ss grace period...",
        target_name,
        grace_period_seconds,
    )
    deadline = time.time() + grace_period_seconds
    health_verified = False
    has_healthcheck = False
    last_health_status = ""

    while time.time() < deadline:
        time.sleep(min(0.5, max(0.05, deadline - time.time())))
        st_code, inspect_live = _docker_request("GET", f"/containers/{new_id}/json", timeout=timeout)
        if st_code == 200 and isinstance(inspect_live, dict):
            live_state = inspect_live.get("State", {})
            is_running = live_state.get("Running", False)
            exit_code = live_state.get("ExitCode", 0)
            error_msg = live_state.get("Error", "")
            if not is_running and exit_code != 0:
                raise RuntimeError(
                    f"Container '{target_name}' crashed immediately after launch with exit code {exit_code}: {error_msg or 'Abnormal termination'}"
                )
            if not is_running and was_running and not live_state.get("Restarting", False):
                raise RuntimeError(f"Container '{target_name}' stopped right after it started (exit code 0)")
            if live_state.get("Dead", False) or live_state.get("OOMKilled", False):
                raise RuntimeError(
                    f"Container '{target_name}' failed liveness check: OOMKilled={live_state.get('OOMKilled')}, Dead={live_state.get('Dead')}"
                )
            restart_count = inspect_live.get("RestartCount", 0)
            if restart_count > 0:
                raise RuntimeError(
                    f"Container '{target_name}' crashed and restarted {restart_count} times during grace period"
                )

            # Two-tier healthcheck evaluator:
            # Tier 1: Check Docker HEALTHCHECK if defined on image or container
            cfg_health = inspect_live.get("Config", {}).get("Healthcheck")
            health_info = live_state.get("Health")
            if (cfg_health and cfg_health.get("Test")) or health_info is not None:
                has_healthcheck = True
                if health_info:
                    last_health_status = str(health_info.get("Status", "")).lower()
                    if last_health_status == "unhealthy":
                        streak = health_info.get("FailingStreak", 0)
                        raise RuntimeError(
                            f"Container '{target_name}' failed healthcheck: status is unhealthy (failing streak: {streak})"
                        )
                    elif last_health_status == "healthy":
                        logger.info(
                            "[Container Recreate] Container '%s' passed healthcheck (Status: healthy).",
                            target_name,
                        )
                        health_verified = True
                        break
                    # If still 'starting', continue polling until deadline or state transition

    # If a Docker HEALTHCHECK was defined, require 'healthy' status before decommissioning backup container
    if has_healthcheck and not health_verified and not (starting_ok and last_health_status != "unhealthy"):
        raise RuntimeError(
            f"Container '{target_name}' failed healthcheck evaluation: expected 'healthy', but status remained '{last_health_status or 'starting'}' after {grace_period_seconds}s grace period"
        )


def _build_recreate_create_body(
    *,
    inspect_data: dict[str, Any],
    config: dict[str, Any],
    host_config: dict[str, Any],
    env: list[str] | None,
    binds: list[str] | None,
    port_bindings: list[dict[str, Any]] | None,
    network_mode: str | None,
    restart_policy: str | None,
    target_image: str,
    extra_hosts: list[str] | None = None,
) -> dict[str, Any]:
    """Assemble Docker /containers/create payload preserving ports, mounts, and custom networks."""
    cloned_exposed_ports, cloned_port_bindings = _recreate_ports(config, host_config, port_bindings)
    new_host_config = dict(host_config)
    new_host_config["PortBindings"] = cloned_port_bindings
    if extra_hosts is not None:  # names the app's container resolves itself (sign-in with Kiboto, sso-3)
        new_host_config["ExtraHosts"] = [h for h in extra_hosts if h] or None

    if binds is not None:
        new_host_config["Binds"] = [b.strip() for b in binds if b and b.strip()]
    if network_mode is not None and network_mode.strip():
        new_host_config["NetworkMode"] = network_mode.strip()
    if restart_policy is not None and restart_policy.strip():
        pol = restart_policy.strip()
        if pol in ("no", "always", "unless-stopped", "on-failure"):
            new_host_config["RestartPolicy"] = {"Name": pol}

    anonymous = _anonymous_volumes(inspect_data, new_host_config)
    if anonymous:
        new_host_config["Binds"] = [*(new_host_config.get("Binds") or []), *anonymous]
    create_body = _recreate_payload(cloned_exposed_ports, config, env, new_host_config, target_image)
    create_body = _without_image_defaults(
        create_body, config, _old_image_config(inspect_data), str(inspect_data.get("Id") or "")
    )
    if new_host_config.get("NetworkMode", "") not in ("host", "none"):
        networks = inspect_data.get("NetworkSettings", {}).get("Networks", {})
        if networks:
            create_body["NetworkingConfig"] = {"EndpointsConfig": networks}
    return create_body


def _rollback_recreate_container(
    new_id: str | None,
    backup_id: str,
    backup_name: str,
    orig_name: str,
    exc: Exception,
    was_running: bool = True,
    rename_attempted: bool = True,
) -> None:
    """Delete a failed replacement container, restore the original name, and restart the backup."""
    logger.error("[Container Recreate] Error occurred during recreation: %s. Initiating automatic rollback!", exc)
    try:
        if new_id:
            status, _ = _docker_request("DELETE", f"/containers/{new_id}?v=false&force=true")
            if status not in (204, 404):
                raise RuntimeError(f"Removing the failed container returned {status}")
        if rename_attempted:
            status, _ = _docker_request("POST", f"/containers/{backup_id}/rename?name={orig_name}")
            if status != 204:
                insp_status, insp = _docker_request("GET", f"/containers/{backup_id}/json")
                if not (
                    insp_status == 200
                    and isinstance(insp, dict)
                    and str(insp.get("Name") or "").lstrip("/") == orig_name
                ):
                    raise RuntimeError(f"Restoring the original name returned {status}")
        if was_running:
            status, _ = _docker_request("POST", f"/containers/{backup_id}/start")
            if status not in (204, 304):
                raise RuntimeError(f"Restarting the original returned {status}")
    except Exception as error:
        update_journal.mark_recovery(orig_name)
        raise update_journal.RecoveryPending(
            f"The update of {orig_name} failed and still needs recovery. {error}"
        ) from error
    update_journal.end(orig_name)


def _note_stop(orig_name: str, target_name: str, backup_id: str, backup_name: str, was_running: bool) -> None:
    """Noted before anything is stopped: an update cut off by a restart while the old container is
    stopped or renamed is settled at the next start (app_update_settle, A11-REL-9)."""
    update_journal.note(
        orig_name, backup_id=backup_id, backup_name=backup_name, target_name=target_name, was_running=was_running
    )


def _no_check(_bodies: list[dict[str, Any]]) -> None:
    """No check of the containers' folders (an administrator's own change, Kiboto's own)."""


def _check_recreation(cid: str, orig_name: str, target_name: str, labels: object) -> None:
    """Keep Kiboto's own containers under their respective lifecycle controls."""
    self_hostname = runtime.own_container_hostname()
    if (self_hostname and cid.startswith(self_hostname)) or legacy_names.is_app_container(orig_name):
        raise ValueError(
            "Cannot recreate the active Kiboto container from within the app. "
            "Container modifications must be configured in Docker Compose or your host template."
        )
    if product.is_part(orig_name):
        raise ValueError(product.PART_OF_KIBOTO)
    if product.is_headscale(orig_name, labels) or product.is_headscale(target_name):
        raise ValueError("Manage the Headscale server in remote access settings.")


def recreate_container(
    cid: str,
    name: str | None = None,
    image: str | None = None,
    env: list[str] | None = None,
    binds: list[str] | None = None,
    port_bindings: list[dict[str, Any]] | None = None,
    network_mode: str | None = None,
    restart_policy: str | None = None,
    pull_image: bool = False,
    keep_backup: bool = False,
    timeout: float = 45.0,
    grace_period_seconds: float = 0.0,
    approve_elevated: bool = False,
    starting_ok: bool = False,
    reauth: Any = None,
    mounts_check: Any = None,
    extra_hosts: list[str] | None = None,
) -> dict[str, Any]:
    """
    With starting_ok, a health check still "starting" when the grace period ends is accepted
    (only "unhealthy" fails): an update must not go back because an app takes a minute to warm up.
    `reauth` (elevation_password.Reauth): the person's password, when the container asks for full
    control of the machine on Kiboto OS; `mounts_check(bodies)` may refuse the new one first.
    Changes a container's name, image, environment, mounts, network, ports or restart policy by
    clone-and-recreate; the old one comes back if the new one fails to be made, start or stay up.
    """
    inspect_data = fetch_container_raw_inspect(cid)
    if not inspect_data:
        raise ValueError(f"Container '{cid}' not found or Docker socket unavailable.")
    config = inspect_data.get("Config", {})
    _refuse_hidden_text(env, config.get("Env") or [])
    host_config = inspect_data.get("HostConfig", {})
    orig_name = inspect_data.get("Name", "").lstrip("/")
    if not orig_name:
        raise ValueError(f"Could not determine container name for '{cid}'.")
    # a one-shot container may end with exit code 0; one that was running must keep running
    was_running = bool((inspect_data.get("State") or {}).get("Running"))

    target_name = name.strip().lstrip("/") if (name and name.strip()) else orig_name
    _check_recreation(cid, orig_name, target_name, config.get("Labels"))
    target_image = image.strip() if (image and image.strip()) else config.get("Image", "")

    if pull_image and target_image:
        logger.info(f"[Container Recreate] Pulling image '{target_image}' before recreate...")
        pull_container_image(target_image, timeout=120.0)

    create_body = _build_recreate_create_body(
        inspect_data=inspect_data,
        config=config,
        host_config=host_config,
        env=env,
        binds=binds,
        port_bindings=port_bindings,
        network_mode=network_mode,
        restart_policy=restart_policy,
        target_image=target_image,
        extra_hosts=extra_hosts,
    )

    # Host access: what the container already had stays; anything new needs approval (SEC-2)
    added = recreate_elevation(host_config, create_body, config.get("Image", ""), target_image)
    if added and not approve_elevated:
        raise ElevationNeeded(added)
    from backend import docker_proxy
    from backend.services import elevation_password

    (mounts_check or _no_check)([create_body])  # operator_mounts: before anything is stopped
    # Kiboto OS: full control of the machine only with an admin's password, asked before anything
    # is stopped (PasswordNeeded / PermissionError leave the container as it is)
    elevation_password.allow([create_body], reauth)

    create_headers = ELEVATED if docker_proxy.reasons_here("/containers/create", create_body) else None

    ts_suffix = int(time.time())
    backup_name = f"{orig_name}.backup.{ts_suffix}"
    backup_id = inspect_data.get("Id", cid)
    new_id = None

    logger.info(
        "[Container Recreate] Starting atomic reconfiguration for '%s' -> '%s' (ID: %s)",
        orig_name,
        target_name,
        backup_id[:12],
    )

    with update_journal.reserve_recreation(orig_name, target_name, backup_id):
        current = fetch_container_raw_inspect(cid)
        if current.get("Id") != backup_id or str(current.get("Name") or "").lstrip("/") != orig_name:
            raise RuntimeError("The container changed while preparing this edit. Try again.")
        _note_stop(orig_name, target_name, backup_id, backup_name, was_running)
        rename_attempted = False
        try:
            # Step 6: Stop old container gracefully
            logger.info("[Container Recreate] Stopping old container '%s'...", orig_name)
            _docker_request("POST", f"/containers/{backup_id}/stop?t=10", timeout=timeout)

            # Step 7: Temporarily rename old container to free the original name
            logger.info("[Container Recreate] Renaming '%s' -> '%s'...", orig_name, backup_name)
            rename_attempted = True
            status, rename_resp = _docker_request("POST", f"/containers/{backup_id}/rename?name={backup_name}")
            if status != 204:
                raise RuntimeError(f"Failed to rename old container: {rename_resp}")

            new_id = _create_replacement(target_name, create_body, timeout, create_headers)
            update_journal.note(orig_name, new_id=new_id)  # Step 9: start the new container, its id noted first
            logger.info("[Container Recreate] Starting new container '%s' (ID: %s)...", target_name, new_id[:12])
            status, start_resp = _docker_request("POST", f"/containers/{new_id}/start", timeout=timeout)
            if status != 204:
                raise RuntimeError(f"Failed to start newly created container: {start_resp}")

            # Step 9b: liveness and health check over the grace period before removing the backup
            if grace_period_seconds > 0:
                _verify_live(new_id, target_name, grace_period_seconds, timeout, was_running, starting_ok)

            # Step 10: Success! Cleanup or retain backup
            if not keep_backup:
                logger.info("[Container Recreate] Removing backup container '%s'...", backup_name)
                _docker_request("DELETE", f"/containers/{backup_id}?v=false&force=true")
                update_journal.end(orig_name)  # with it kept, the caller ends it (the way back)

            return {
                "status": "success",
                "message": f"Container '{target_name}' successfully recreated with updated configuration.",
                "old_id": backup_id[:12],
                "new_id": new_id[:12],
                "target_name": target_name,
                "target_image": target_image,
                "retained_backup": keep_backup,
                "backup_name": backup_name if keep_backup else None,
            }

        except Exception as exc:
            _rollback_recreate_container(new_id, backup_id, backup_name, orig_name, exc, was_running, rename_attempted)
            raise RuntimeError(
                f"Container mutation aborted. Automatic rollback restored original state. Reason: {exc}"
            ) from exc


def _create_replacement(
    target_name: str, create_body: dict[str, Any], timeout: float, create_headers: dict[str, str] | None
) -> str:
    # Step 8: Create new container with target name and updated configuration
    logger.info("[Container Recreate] Creating new container '%s' with updated config...", target_name)
    status, create_resp = _docker_request(
        "POST",
        f"/containers/create?name={target_name}",
        body=create_body,
        timeout=timeout,
        headers=create_headers,
    )
    if status != 201:
        raise RuntimeError(f"Failed to create new container: {create_resp}")

    new_id = create_resp.get("Id")
    if not new_id:
        raise RuntimeError(f"Docker did not return ID for created container: {create_resp}")
    return new_id


def recreate_container_ports(
    cid: str,
    new_port_bindings: list[dict[str, Any]],
    keep_backup: bool = False,
    timeout: float = 30.0,
    grace_period_seconds: float = 0.0,
) -> dict[str, Any]:
    """
    Backwards-compatible convenience wrapper around recreate_container.
    """
    return recreate_container(
        cid=cid,
        port_bindings=new_port_bindings,
        keep_backup=keep_backup,
        timeout=timeout,
        grace_period_seconds=grace_period_seconds,
    )


# shared with the stack apply (Apps decision 4b)
docker_request = _docker_request
