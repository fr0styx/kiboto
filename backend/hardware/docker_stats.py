"""
Kiboto - Docker Introspection Subsystem
Queries local Docker daemon Unix socket (/var/run/docker.sock) for container
health, status, image tags, and uptime.
"""

import collections
import concurrent.futures
import http.client
import json
import os
import re
import socket
import threading
import time
from typing import Any, Optional

from backend.config import docker_sock, logger
from backend.hardware import cgroup_stats, docker_condition
from backend.ignored_errors import ignored
from backend.state import Z_STATE

_CACHED_CONTAINERS: list[dict[str, Any]] = []
_LAST_DOCKER_POLL = 0.0
_DOCKER_CACHE_TTL = 3.0  # while someone watches
_DOCKER_IDLE_TTL = 30.0  # PERF-5: nobody watching, so the 2 s loop needn't ask dockerd every other tick
_POLL_LOCK = threading.Lock()
_POLL_INFLIGHT: threading.Event | None = None


# What the list is worth right now (SET-14). With no Docker the list was empty, and when Docker
# stopped answering the last known list was returned: both were drawn as if all was well.
_DOCKER_STATE: dict[str, Any] = {"available": True, "answering": True, "as_of": 0.0, "error": ""}


def docker_state() -> dict[str, Any]:
    """Whether Docker is there, whether it answered the last question, when the list was last
    read, and whether the list the pages hold is therefore an old one."""
    state = dict(_DOCKER_STATE)
    state["stale"] = bool(state["available"] and not state["answering"] and _CACHED_CONTAINERS)
    return state


def _keys_of(container_id: str) -> tuple[str, ...]:
    """Every way the list names this app (short id, full id, name), for the record of stops."""
    for c in _CACHED_CONTAINERS:
        if container_id in (c.get("id"), c.get("full_id"), c.get("name")):
            return (str(c.get("id") or ""), str(c.get("full_id") or ""), str(c.get("name") or ""))
    return (container_id,)


def _docker_ttl() -> float:
    try:
        from backend.broadcaster import broadcaster

        return _DOCKER_CACHE_TTL if broadcaster.get_subscriber_count() else _DOCKER_IDLE_TTL
    except Exception:
        return _DOCKER_CACHE_TTL


_CONTAINER_METRICS: dict[str, dict[str, Any]] = {}
# the last HISTORY_SAMPLES CPU and memory readings of each running app, for the small graphs
HISTORY_SAMPLES = 30
_HISTORY: dict[str, collections.deque[tuple[float, float]]] = {}


def note_sample(short_id: str, telemetry: dict[str, Any]) -> None:
    """Keeps one reading (CPU %, memory %) in the app's small ring of recent ones."""
    ring = _HISTORY.get(short_id)
    if ring is None or ring.maxlen != HISTORY_SAMPLES:
        ring = collections.deque(ring or (), maxlen=HISTORY_SAMPLES)
        _HISTORY[short_id] = ring
    ring.append((round(float(telemetry.get("cpu_pct") or 0.0), 1), round(float(telemetry.get("mem_pct") or 0.0), 1)))


def history_of(short_id: str) -> dict[str, list[float]]:
    """{cpu_history, mem_history}: the app's recent readings, oldest first ([] before the first)."""
    ring = list(_HISTORY.get(short_id) or ())
    return {"cpu_history": [c for c, _ in ring], "mem_history": [m for _, m in ring]}


def forget_history(present: set[str]) -> None:
    for gone in set(_HISTORY) - present:
        _HISTORY.pop(gone, None)


# Container stats refresh often only while someone is looking (PERF-6): a browser on the live
# stats stream, or a request for the container list in the last DEMAND_WINDOW_SECS.
ACTIVE_POLL_SECS = 6.0
IDLE_POLL_SECS = 60.0
DEMAND_WINDOW_SECS = 60.0
_VIEWERS = 0
_LAST_DEMAND = 0.0
_DEMAND_LOCK = threading.Lock()
_DEMAND_WAKE = threading.Event()
BACKOFF_SECS = 5.0  # no Docker socket, or an error
NO_APPS_SECS = 60.0  # no app running: look again a minute later, or as soon as someone looks (NPERF-6)
# container id -> (total CPU usage, system CPU usage) from the previous one-shot sample
_PREV_CPU: dict[str, tuple[int, int]] = {}


def _wait_for_apps() -> None:
    """No app running: look again in NO_APPS_SECS, or at once when someone opens Apps (NPERF-6)."""
    _DEMAND_WAKE.wait(NO_APPS_SECS)
    _DEMAND_WAKE.clear()


def note_container_demand() -> None:
    """Someone wants fresh container stats: poll at the active rate, starting now."""
    global _LAST_DEMAND
    _LAST_DEMAND = time.time()
    _DEMAND_WAKE.set()


def viewer_joined() -> None:
    global _VIEWERS
    with _DEMAND_LOCK:
        _VIEWERS += 1
    note_container_demand()


def viewer_left() -> None:
    global _VIEWERS
    with _DEMAND_LOCK:
        _VIEWERS = max(0, _VIEWERS - 1)


def container_poll_interval(now: float | None = None) -> float:
    now = time.time() if now is None else now
    if _VIEWERS > 0 or now - _LAST_DEMAND < DEMAND_WINDOW_SECS:
        return ACTIVE_POLL_SECS
    return IDLE_POLL_SECS


def _cpu_pct(cid: str, cpu_stats: dict, precpu_stats: dict) -> float:
    """CPU % from Docker's own previous sample when it sends one, else from ours (one-shot stats)."""
    total = cpu_stats.get("cpu_usage", {}).get("total_usage", 0) or 0
    system = cpu_stats.get("system_cpu_usage", 0) or 0
    prev = _PREV_CPU.get(cid)
    _PREV_CPU[cid] = (total, system)
    pre_total = precpu_stats.get("cpu_usage", {}).get("total_usage", 0) or 0
    pre_system = precpu_stats.get("system_cpu_usage", 0) or 0
    if not pre_system and prev:
        pre_total, pre_system = prev
    cpu_delta, sys_delta = total - pre_total, system - pre_system
    online_cpus = cpu_stats.get("online_cpus") or len(cpu_stats.get("cpu_usage", {}).get("percpu_usage", [1]))
    if sys_delta > 0 and cpu_delta > 0 and online_cpus > 0:
        return round((cpu_delta / sys_delta) * online_cpus * 100.0, 1)
    return 0.0


_CONTAINER_INSPECT_CACHE: dict[str, dict[str, Any]] = {}
_TELEMETRY_THREAD_STARTED = False
_TELEMETRY_LOCK = threading.Lock()
_INSPECT_LOCK = threading.Lock()
# A container's inspect data changes only when it is recreated, which gives it a new id (a cache
# miss anyway); refreshed every 10 minutes for the rest (PERF-5: was 60 s)
_INSPECT_CACHE_TTL = 600.0

# Universal well-known HTTP web service ports (prioritized by common NAS services)
WELL_KNOWN_WEB_PORTS = [
    80,
    443,
    8080,
    8096,
    32400,
    2283,
    3000,
    5055,
    7878,
    8989,
    9696,
    8686,
    9000,
    8082,
    8081,
    8888,
    8191,
    6868,
    5000,
    8000,
    8443,
    9443,
    5001,
]


from backend import legacy_names
from backend.docker_client import UnixHTTPConnection  # noqa: E402,F401  (one client, ARCH-3)

# the name responder Kiboto starts (backend/services/nas_name.CONTAINER, which a test keeps equal)
NAME_RESPONDER = "kiboto-name"


def is_kiboto_own(cid: str, name: str) -> bool:
    """Kiboto's own containers: the app itself and the name responder it starts (SET-25: the Apps
    window lists the household's apps; these are part of Kiboto)."""
    clean = (name or "").lstrip("/").lower()
    if clean in (NAME_RESPONDER, f"{legacy_names.OLD_NAS_NAME}-name") or legacy_names.is_app_container(clean):
        return True
    from backend import product

    if product.is_part(clean):  # the Docker proxy and the fan watchdog ship with Kiboto
        return True
    from backend import runtime

    host = runtime.own_container_hostname()
    return bool(host and cid and (cid.startswith(host) or host.startswith(cid)))


# an app's web page on this machine: http(s)://[IP] or [HOST], a port or [PORT:n], then any path
_WEBUI_HERE = re.compile(r"https?://\[(?:IP|HOST)\](?::(?:\d{1,5}|\[PORT:\d{1,5}\]))?(?:[/?#]\S*)?", re.I)


def _parse_ports_and_webui(
    raw_ports: list,
    labels: dict,
    network_mode: str = "",
    exposed_ports: dict | None = None,
) -> tuple[list[dict[str, Any]], int | None, str | None]:
    """
    Parses container port bindings into a deduplicated, sorted list and resolves
    the primary Web UI port and URL template using universal heuristics.
    Supports bridge/NAT published ports and host-network exposed ports.
    """
    parsed = []
    seen = set()
    for p in raw_ports or []:
        pub = p.get("PublicPort")
        priv = p.get("PrivatePort")
        proto = p.get("Type", "tcp").lower()
        key = (pub, priv, proto)
        if key not in seen:
            seen.add(key)
            parsed.append(
                {
                    "public_port": pub,
                    "private_port": priv,
                    "type": proto,
                    "ip": p.get("IP", "0.0.0.0"),
                    "is_host_network": p.get("is_host_network", False),
                }
            )

    is_host = network_mode == "host" or "host" in str(network_mode).lower()
    if not parsed and is_host and exposed_ports:
        for ep in (exposed_ports or {}).keys():
            port_part = ep.split("/")[0] if "/" in ep else ep
            proto_part = ep.split("/")[1] if "/" in ep else "tcp"
            if port_part.isdigit():
                port_num = int(port_part)
                parsed.append(
                    {
                        "public_port": port_num,
                        "private_port": port_num,
                        "type": proto_part.lower(),
                        "ip": "host",
                        "is_host_network": True,
                    }
                )

    # Sort so public ports appear first, ordered by port number
    parsed.sort(key=lambda x: (x["public_port"] is None, x["public_port"] or 0))

    webui_url: str | None = None
    primary_port: int | None = None

    # Heuristic 1: Unraid WebUI label (if present, replace [IP] with [HOST]), only when it points at
    # this machine: a template, a Compose file or a Git commit sets it, and "Open" must not lead to
    # another host's look-alike sign-in page (OS10-APPSVM-12)
    unraid_webui = labels.get("net.unraid.docker.webui")
    if unraid_webui and not _WEBUI_HERE.fullmatch(str(unraid_webui)):
        unraid_webui = None
    if unraid_webui:
        match = re.search(r"\[PORT:(\d+)\]", unraid_webui)
        target_priv = int(match.group(1)) if match else None
        target_pub = target_priv
        if target_priv:
            for p in parsed:
                if p["private_port"] == target_priv and p["public_port"]:
                    target_pub = p["public_port"]
                    break
        webui_url = unraid_webui.replace("[IP]", "[HOST]")
        if target_pub:
            webui_url = re.sub(r"\[PORT:\d+\]", str(target_pub), webui_url or "")
            primary_port = target_pub

    # Heuristic 2: Traefik / Ingress labels (e.g. Host(`example.com`))
    if not webui_url:
        for k, v in labels.items():
            if k.startswith("traefik.http.routers.") and k.endswith(".rule") and "Host(" in v:
                m = re.search(r"Host\(`([^`]+)`\)", v)
                if m:
                    webui_url = f"http://{m.group(1)}/"
                    break

    # Heuristic 3: Well-known HTTP web service ports matching public bindings
    if not webui_url:
        pub_ports = [p["public_port"] for p in parsed if p["public_port"]]
        for wk in WELL_KNOWN_WEB_PORTS:
            if wk in pub_ports:
                primary_port = wk
                break
        if not primary_port and pub_ports:
            # Fallback to the first available public port
            primary_port = pub_ports[0]

        if primary_port:
            proto = "https" if primary_port in (443, 8443, 9443) else "http"
            webui_url = f"{proto}://[HOST]:{primary_port}/"

    return parsed, primary_port, webui_url


def _classify_stack(labels: dict) -> tuple[str | None, str | None, str]:
    """
    Classifies container orchestrator stack origin (Compose, Dockhand, Unraid, Standalone).
    """
    stack = labels.get("com.docker.compose.project") or labels.get("io.portainer.stack.name") or None
    service = labels.get("com.docker.compose.service") or labels.get("org.opencontainers.image.title") or None
    managed = labels.get("net.unraid.docker.managed")

    if stack:
        managed_by = "compose"
    elif managed == "dockerman":
        managed_by = "unraid"
    else:
        managed_by = "standalone"

    return stack, service, managed_by


def _extract_hardware_badges(mounts: list, devices: list, env: list, runtime: str = "") -> list[dict[str, str]]:
    """
    Hardware Abstraction Layer (HAL) badge detector.
    OS-agnostic: discovers DRM/DRI GPUs, AMD ROCm, NVIDIA CUDA, Coral TPUs, and USB serial adapters.
    """
    badges = []

    # 1. GPU / DRI (Intel / AMD / VirtIO / Panfrost render nodes)
    has_dri = any("dri" in (m.get("Source") or "") for m in mounts) or any(
        "dri" in (d.get("PathOnHost") or "") for d in devices
    )
    if has_dri:
        badges.append({"id": "gpu", "label": "GPU", "icon": "zap", "color": "var(--accent-cyan,#00f0ff)"})

    # 2. NVIDIA CUDA Acceleration
    has_nvidia = (
        runtime == "nvidia"
        or any("nvidia" in (d.get("PathOnHost") or "").lower() for d in devices)
        or any(e.startswith("NVIDIA_") or "CUDA_" in e for e in env)
    )
    if has_nvidia:
        badges.append({"id": "nvidia", "label": "NVIDIA", "icon": "cpu", "color": "#22c55e"})

    # 3. AMD ROCm / KFD
    has_rocm = any("kfd" in (m.get("Source") or "") for m in mounts) or any(
        "kfd" in (d.get("PathOnHost") or "") for d in devices
    )
    if has_rocm:
        badges.append({"id": "rocm", "label": "ROCm", "icon": "cpu", "color": "#ef4444"})

    # 4. Google Coral Edge TPU
    has_tpu = any("apex" in (d.get("PathOnHost") or "") for d in devices) or any(
        "coral" in (d.get("PathOnHost") or "").lower() for d in devices
    )
    if has_tpu:
        badges.append({"id": "tpu", "label": "TPU", "icon": "cpu", "color": "#10b981"})

    # 5. Serial / Zigbee / Z-Wave Coordinator Dongles
    has_serial = any(
        ("ttyUSB" in (d.get("PathOnHost") or "") or "ttyACM" in (d.get("PathOnHost") or "")) for d in devices
    )
    if has_serial:
        badges.append({"id": "serial", "label": "Serial", "icon": "radio", "color": "#f59e0b"})

    return badges


def _extract_appdata_path(mounts: list) -> str | None:
    """
    Extracts container application config/data path on the host for File Explorer deep-linking.
    """
    for m in mounts:
        src = m.get("Source", "")
        dst = m.get("Destination", "")
        if "appdata" in src.lower() or dst in ("/config", "/data", "/app/data"):
            return src
    return None


def _fetch_container_inspect(cid_short: str, conn: UnixHTTPConnection | None = None) -> dict[str, Any]:
    """
    Fetches full container inspection JSON with thread-safe in-memory caching.
    """
    now = time.time()
    with _INSPECT_LOCK:
        cached = _CONTAINER_INSPECT_CACHE.get(cid_short)
        if cached and (now - cached.get("_ts", 0)) < _INSPECT_CACHE_TTL:
            return cached

    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        return {}

    should_close = False
    if conn is None:
        try:
            conn = UnixHTTPConnection(sock_path, timeout=2.0)
            should_close = True
        except Exception:
            return {}

    try:
        conn.request("GET", f"/containers/{cid_short}/json")
        res = conn.getresponse()
        if res.status == 200:
            info = json.loads(res.read().decode("utf-8", errors="replace"))
            info["_ts"] = now
            with _INSPECT_LOCK:
                _CONTAINER_INSPECT_CACHE[cid_short] = info
            return info
    except Exception as e:
        logger.debug(f"[Docker] Inspect error for {cid_short}: {e}")
    finally:
        if should_close:
            try:
                conn.close()
            except Exception:
                ignored("backend.hardware.docker_stats._fetch_container_inspect")
    return {}


def _kernel_telemetry(cid: str) -> dict[str, Any] | None:
    """CPU, memory and network from the kernel's files (PERF-4); None when they cannot be read."""
    info = _fetch_container_inspect(cid[:12]) or {}
    pid = int((info.get("State") or {}).get("Pid") or 0)
    if pid and not cgroup_stats.owns(pid, cid):
        # restarted since we last looked: its main process has a new number
        with _INSPECT_LOCK:
            _CONTAINER_INSPECT_CACHE.pop(cid[:12], None)
        info = _fetch_container_inspect(cid[:12]) or {}
        pid = int((info.get("State") or {}).get("Pid") or 0)
    host_net = (info.get("HostConfig") or {}).get("NetworkMode") == "host"
    return cgroup_stats.telemetry(cid, pid, host_net)


def _fetch_container_telemetry(cid: str) -> dict[str, Any]:
    # the kernel's own counters first: no work for dockerd. Its stats answer the rest (a layout
    # we cannot read, and each container's first round, since a CPU % needs two samples).
    try:
        fast = _kernel_telemetry(cid)
        if fast:
            return fast
    except Exception:
        logger.debug("backend.hardware.docker_stats._fetch_container_telemetry: no kernel stats", exc_info=True)
    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        return {}

    try:
        conn = UnixHTTPConnection(sock_path, timeout=2.5)
        # one-shot: Docker answers at once instead of sampling twice a second apart. The first
        # request for a container still takes Docker's two samples, so its CPU % is right at once.
        one_shot = "&one-shot=true" if cid in _PREV_CPU else ""
        conn.request("GET", f"/containers/{cid}/stats?stream=false{one_shot}")
        res = conn.getresponse()
        if res.status != 200:
            return {}

        stats = json.loads(res.read().decode("utf-8", errors="replace"))
        cpu_stats = stats.get("cpu_stats", {})
        precpu_stats = stats.get("precpu_stats", {})
        mem_stats = stats.get("memory_stats", {})
        networks = stats.get("networks", {})

        cpu_pct = _cpu_pct(cid, cpu_stats, precpu_stats)

        # Calculate Memory (excluding kernel buffer/cache)
        mem_usage = mem_stats.get("usage", 0)
        stats_sub = mem_stats.get("stats", {})
        mem_cache = stats_sub.get("cache", 0) or stats_sub.get("inactive_file", 0)
        real_mem = max(0, mem_usage - mem_cache)
        mem_limit = mem_stats.get("limit", 1)
        mem_pct = round((real_mem / mem_limit) * 100.0, 1) if mem_limit > 0 else 0.0

        # Calculate Network I/O
        net_rx = sum(v.get("rx_bytes", 0) for v in networks.values()) if networks else 0
        net_tx = sum(v.get("tx_bytes", 0) for v in networks.values()) if networks else 0

        return {
            "cpu_pct": max(0.0, min(1000.0, cpu_pct)),
            "mem_used": real_mem,
            "mem_limit": mem_limit,
            "mem_pct": max(0.0, min(100.0, mem_pct)),
            "net_rx": net_rx,
            "net_tx": net_tx,
            "updated_at": time.time(),
        }
    except Exception as e:
        logger.debug(f"[Docker] Failed to fetch telemetry for {cid}: {e}")
        return {}


def _docker_telemetry_worker():
    while not Z_STATE.shutting_down:
        try:
            sock_path = docker_sock()
            if not os.path.exists(sock_path):
                time.sleep(BACKOFF_SECS)  # one sleep, not ten slices (PERF-5)
                continue

            conn = None
            running = []
            try:
                conn = UnixHTTPConnection(sock_path, timeout=3.0)
                conn.request("GET", "/containers/json?filters=%7B%22status%22%3A%5B%22running%22%5D%7D")
                res = conn.getresponse()
                if res.status == 200:
                    running = json.loads(res.read().decode("utf-8", errors="replace"))
            finally:
                if conn:
                    try:
                        conn.close()
                    except Exception:
                        ignored("backend.hardware.docker_stats._docker_telemetry_worker")

            if not running:
                _wait_for_apps()
                continue

            # Dynamic worker querying all running containers with adaptive concurrency
            cids = [c["Id"] for c in running if "Id" in c]
            max_parallel = min(8, max(2, len(cids) // 4)) if cids else 2
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_parallel, len(cids))) as pool:
                future_to_cid = {pool.submit(_fetch_container_telemetry, cid): cid for cid in cids}
                for fut in concurrent.futures.as_completed(future_to_cid, timeout=15.0):
                    cid = future_to_cid[fut]
                    try:
                        telemetry = fut.result()
                        if telemetry:
                            short_id = cid[:12]
                            with _TELEMETRY_LOCK:
                                _CONTAINER_METRICS[short_id] = telemetry
                                note_sample(short_id, telemetry)
                    except Exception:
                        ignored("backend.hardware.docker_stats._docker_telemetry_worker")
            for gone in set(_PREV_CPU) - set(cids):
                _PREV_CPU.pop(gone, None)
            forget_history({c[:12] for c in cids})
            cgroup_stats.forget(set(cids))
            _DEMAND_WAKE.clear()
            deadline = time.time() + container_poll_interval()
            while not Z_STATE.shutting_down and time.time() < deadline:
                # one wait until the next round (PERF-5: it used to wake every 0.5 s)
                if _DEMAND_WAKE.wait(max(0.0, deadline - time.time())):
                    break  # someone started looking: refresh now
        except Exception as e:
            logger.debug("[Docker] Telemetry worker error: %s", e)
            time.sleep(BACKOFF_SECS)  # one sleep, not ten slices (PERF-5)


def start_docker_telemetry_collector():
    global _TELEMETRY_THREAD_STARTED
    if not _TELEMETRY_THREAD_STARTED:
        with _TELEMETRY_LOCK:
            if not _TELEMETRY_THREAD_STARTED:
                t = threading.Thread(target=_docker_telemetry_worker, daemon=True, name="DockerTelemetry")
                t.start()
                _TELEMETRY_THREAD_STARTED = True


_INSPECT_POOL: concurrent.futures.ThreadPoolExecutor | None = None


def _inspect_pool() -> concurrent.futures.ThreadPoolExecutor:
    """One small pool for container inspections, kept, instead of a new pool of threads each time."""
    global _INSPECT_POOL
    if _INSPECT_POOL is None:
        _INSPECT_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="DockerInspect")
    return _INSPECT_POOL


def read_docker_containers(force: bool = False) -> list[dict[str, Any]]:
    """Cached container list with single-flight coalescing so concurrent callers share one poll."""
    global _POLL_INFLIGHT
    now = time.time()
    if not force and _CACHED_CONTAINERS and (now - _LAST_DOCKER_POLL) < _docker_ttl():
        return _CACHED_CONTAINERS

    wait_event: threading.Event | None = None
    my_event: threading.Event | None = None
    with _POLL_LOCK:
        now = time.time()
        if not force and _CACHED_CONTAINERS and (now - _LAST_DOCKER_POLL) < _docker_ttl():
            return _CACHED_CONTAINERS
        if _POLL_INFLIGHT is not None and not force:
            wait_event = _POLL_INFLIGHT
        elif _POLL_INFLIGHT is None:
            my_event = threading.Event()
            _POLL_INFLIGHT = my_event
    if wait_event is not None:
        wait_event.wait(timeout=5.0)
        return _CACHED_CONTAINERS

    try:
        return _poll_docker_containers(now)
    finally:
        if my_event is not None:
            with _POLL_LOCK:
                if _POLL_INFLIGHT is my_event:
                    _POLL_INFLIGHT = None
            my_event.set()


def _poll_docker_containers(now: float) -> list[dict[str, Any]]:
    global _CACHED_CONTAINERS, _LAST_DOCKER_POLL
    conn = None
    try:
        sock_path = docker_sock()
        if not os.path.exists(sock_path):
            _DOCKER_STATE.update(available=False, answering=False, error="")
            return []

        start_docker_telemetry_collector()
        conn = UnixHTTPConnection(sock_path, timeout=3.0)
        conn.request("GET", "/containers/json?all=1")
        res = conn.getresponse()
        if res.status != 200:
            _DOCKER_STATE.update(available=True, answering=False, error=f"HTTP {res.status}")
            return _CACHED_CONTAINERS

        raw = json.loads(res.read().decode("utf-8", errors="replace"))

        # Batch concurrent inspection for cache misses / expired inspects
        cids_to_inspect = []
        with _INSPECT_LOCK:
            for c in raw:
                cid_short = c.get("Id", "")[:12]
                cached = _CONTAINER_INSPECT_CACHE.get(cid_short)
                if not cached or (now - cached.get("_ts", 0)) >= _INSPECT_CACHE_TTL:
                    cids_to_inspect.append(cid_short)

        if cids_to_inspect:

            def _inspect_worker(cid: str) -> None:
                _fetch_container_inspect(cid, conn=None)

            list(_inspect_pool().map(_inspect_worker, cids_to_inspect))

        out = []
        for c in raw:
            cid_full = c.get("Id", "")
            cid_short = cid_full[:12]
            names = c.get("Names", [])
            name = names[0].lstrip("/") if names else "unnamed"
            metrics = _CONTAINER_METRICS.get(cid_short, {})
            raw_ports = c.get("Ports", [])
            labels = c.get("Labels", {}) or {}
            raw_mounts = c.get("Mounts", []) or []

            # Stack & Origin classification
            stack, service, managed_by = _classify_stack(labels)

            # Inspect data for hardware badges, networking & exposed ports (fast cached query)
            inspect_info = _fetch_container_inspect(cid_short, conn=conn)
            if (inspect_info.get("State") or {}).get("Status") not in (None, c.get("State")):
                # it stopped, crashed or started since the cached answer: why it ended is in a new one
                with _INSPECT_LOCK:
                    _CONTAINER_INSPECT_CACHE.pop(cid_short, None)
                inspect_info = _fetch_container_inspect(cid_short, conn=conn)
            devices = inspect_info.get("HostConfig", {}).get("Devices", []) or []
            env = inspect_info.get("Config", {}).get("Env", []) or []
            runtime = inspect_info.get("HostConfig", {}).get("Runtime", "")
            net_mode = c.get("HostConfig", {}).get("NetworkMode") or inspect_info.get("HostConfig", {}).get(
                "NetworkMode", ""
            )
            exposed_ports = inspect_info.get("Config", {}).get("ExposedPorts") or {}

            # Ports & Universal WebUI resolution (supports bridge NAT and host-mode exposed ports)
            ports, primary_port, webui_url = _parse_ports_and_webui(
                raw_ports, labels, network_mode=net_mode, exposed_ports=exposed_ports
            )

            # HAL hardware badges (GPU, ROCm, NVIDIA, Coral, Serial)
            badges = _extract_hardware_badges(raw_mounts, devices, env, runtime=runtime)

            # Appdata path for File Explorer deep-linking
            appdata_path = _extract_appdata_path(raw_mounts)

            out.append(
                {
                    "id": cid_short,
                    "full_id": cid_full,
                    "name": name,
                    "image": c.get("Image", ""),
                    "state": c.get("State", "unknown"),
                    "status": c.get("Status", ""),
                    "created": c.get("Created", 0),
                    "cpu_pct": metrics.get("cpu_pct", 0.0),
                    "mem_used": metrics.get("mem_used", 0),
                    "mem_limit": metrics.get("mem_limit", 0),
                    "mem_pct": metrics.get("mem_pct", 0.0),
                    "net_rx": metrics.get("net_rx", 0),
                    "net_tx": metrics.get("net_tx", 0),
                    **history_of(cid_short),  # the last readings, for a small graph per app
                    "stack": stack,
                    "service": service,
                    "managed_by": managed_by,
                    "kiboto_app": legacy_names.is_managed(labels),  # installed by Kiboto (REL-10)
                    "kiboto_own": is_kiboto_own(cid_full, name),  # Kiboto itself: not a household app (SET-25)
                    "network_mode": net_mode,
                    "ports": ports,
                    "primary_port": primary_port,
                    "webui_url": webui_url,
                    "logo_label": str(labels.get("net.unraid.docker.icon") or "")[:500],  # app_logos
                    "hardware_badges": badges,
                    "mounts_count": len(raw_mounts),
                    "appdata_path": appdata_path,
                    # running, unhealthy, crashed, stopped…: one word, and whether to look (SET-14)
                    **docker_condition.describe(
                        c.get("State", "unknown"),
                        c.get("Status", ""),
                        docker_condition.stopped_by_kiboto(cid_short, cid_full, name),
                        inspect_info,
                    ),
                }
            )
        out.sort(key=lambda x: (x["state"] != "running", x["name"]))
        _CACHED_CONTAINERS = out
        _LAST_DOCKER_POLL = now
        _DOCKER_STATE.update(available=True, answering=True, as_of=now, error="")
        docker_condition.forget_missing({k for c in out for k in (c["id"], c["full_id"], c["name"])})
        return out
    except Exception as e:
        logger.debug("[Docker] Failed to introspect containers: %s", e)
        _DOCKER_STATE.update(available=True, answering=False, error=str(e)[:200])
        return _CACHED_CONTAINERS
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                ignored("backend.hardware.docker_stats._poll_docker_containers")


def is_kiboto_itself(container_id: str, name: str = "") -> bool:
    """True for Kiboto's own container: by one of its names, or by its id (a container's hostname
    is the start of its id unless someone set another)."""
    from backend import legacy_names, runtime

    cid, host = str(container_id or ""), runtime.own_container_hostname()
    if legacy_names.is_app_container(name) or legacy_names.is_app_container(cid):
        return True
    return len(host) >= 12 and len(cid) >= 12 and (cid.startswith(host) or host.startswith(cid))


KIBOTO_ITSELF = "This is Kiboto itself. It is restarted from Settings, not from the list of apps."


def is_kiboto_part(container_id: str) -> bool:
    """A container that ships with Kiboto (product.PART_CONTAINERS), named or by an id the list knows."""
    from backend import product

    return any(product.is_part(k) for k in _keys_of(container_id))


def start_refused(container_id: str, err_msg: str) -> dict[str, Any]:
    """A start Docker refused: a taken port or a missing folder said in words, with the app that
    holds the port when it is one of Kiboto's (P1-2); `why` carries the facts for the page."""
    from backend.hardware import docker_start_error

    why = docker_start_error.explain(err_msg)
    if why:  # Docker often keeps no State.Error for it: the details read this instead
        docker_condition.note_refused(why, *_keys_of(container_id))
    if not why or why["kind"] == "other":
        return {"success": False, "error": err_msg}
    # read fresh: the kept list can be up to _DOCKER_IDLE_TTL old and miss the app that took the port
    why = docker_start_error.with_holder(why, read_docker_containers(force=True), _keys_of(container_id))
    return {"success": False, "error": docker_start_error.sentence(why) or err_msg, "why": why}


def bind_sources(inspect: dict[str, Any]) -> list[str]:
    """The host paths a container's bind mounts name (-v binds and bind mounts; no named volumes)."""
    hc = inspect.get("HostConfig") or {}
    found = [str(b).split(":", 1)[0] for b in hc.get("Binds") or []]
    found += [
        str(m.get("Source") or "") for m in hc.get("Mounts") or [] if isinstance(m, dict) and m.get("Type") == "bind"
    ]
    return [s for s in dict.fromkeys(found) if s.startswith("/")]


def _bind_check_root() -> str:
    """The storage root whose bind folders are checked before a start, "" when none is: only where
    Kiboto runs on the machine itself, as in a container it does not see the host's folders by their
    own names."""
    from backend import config, runtime

    root = os.path.normpath(str(config.POOL_PATH or ""))
    if not runtime.native() or root in ("", "/", ".") or not os.path.isdir(root):
        return ""
    return root


def missing_bind_folder(inspect: dict[str, Any]) -> str:
    """The first bind source on the storage that is not there ("" when there is none). Docker makes a
    missing -v folder itself, empty and as root:root 755, and the app "starts" without its data.
    A folder Kiboto may not look into counts as there."""
    root = _bind_check_root()
    if not root:
        return ""
    for src in bind_sources(inspect):
        norm = os.path.normpath(src)
        if not norm.startswith(root + "/"):
            continue
        try:
            os.stat(norm)
        except FileNotFoundError:
            return norm
        except OSError:  # not ours to look into (another app's folder): Docker can still reach it
            continue
    return ""


def forget_answers() -> None:
    """The next list is read fresh from Docker: a change made (its restart policy) shows at once."""
    global _CACHED_CONTAINERS, _LAST_DOCKER_POLL
    _CACHED_CONTAINERS = []
    _LAST_DOCKER_POLL = 0.0
    with _INSPECT_LOCK:
        _CONTAINER_INSPECT_CACHE.clear()


def folder_refusal(container_id: str, info: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """The refused start's answer (as start_refused gives it) when one of the app's bind folders on
    the storage is gone, else None. The refusal is remembered for the details window."""
    from backend.hardware import docker_start_error

    if not _bind_check_root():
        return None
    if info is None:
        info = _fresh_inspect(container_id)
    gone = missing_bind_folder(info)
    if not gone:
        return None
    why = docker_start_error.folder_missing(gone)
    cid = str(info.get("Id") or "")
    docker_condition.note_refused(why, container_id, cid, cid[:12], str(info.get("Name") or "").lstrip("/"))
    logger.info("[Docker] %s was not started: its folder %s is not there", container_id, gone)
    return {"success": False, "error": docker_start_error.sentence(why), "why": why}


def _fresh_inspect(ref: str) -> dict[str, Any]:
    # A rename or a swap can make both the list and a cached inspect stale.
    with _INSPECT_LOCK:
        _CONTAINER_INSPECT_CACHE.pop(ref, None)
    return _fetch_container_inspect(ref)


def _action_refusal(ref: str, action: str) -> dict[str, Any] | None:
    """Only the Headscale lifecycle may resume either server on their shared database."""
    from backend import product

    info = _fresh_inspect(ref)
    name = str(info.get("Name") or "")
    labels = (info.get("Config") or {}).get("Labels")
    if product.is_headscale(ref) or product.is_headscale(name, labels):
        return {"success": False, "error": "Manage the Headscale server in remote access settings."}
    if not name:
        return {"success": False, "error": "Kiboto could not verify which container you selected. Try again."}
    return folder_refusal(ref, info) if action in ("start", "restart") else None


def container_action(container_id: str, action: str) -> dict[str, Any]:
    global _CACHED_CONTAINERS, _LAST_DOCKER_POLL
    # Sanitize container_id or name: alphanumeric, underscore, hyphen, dot, 1-128 chars
    if not container_id or not re.match(r"^[a-zA-Z0-9_.-]{1,128}$", container_id):
        return {"success": False, "error": "Invalid container ID"}

    action = action.lower().strip()
    if action not in ("start", "stop", "restart", "pause", "unpause"):
        return {"success": False, "error": f"Unsupported action: {action}"}
    # Stop, restart and pause had no check for Kiboto's own container, for one app, for a
    # selection ("select all" includes it) or for a stack; a paused Kiboto cannot be resumed from
    # its own page (SET-07). Delete, update and recreate always refused.
    if action in ("stop", "restart", "pause") and is_kiboto_itself(container_id):
        return {"success": False, "error": KIBOTO_ITSELF}
    # Kiboto reaches Docker through kiboto-docker: stopped or paused from here, it cannot be
    # started again from here (OS10-APPSVM-1)
    if action in ("stop", "restart", "pause") and is_kiboto_part(container_id):
        from backend import product

        return {"success": False, "error": product.PART_OF_KIBOTO}

    sock_path = docker_sock()
    if not os.path.exists(sock_path):
        return {"success": False, "error": "Docker socket not available"}

    refused = _action_refusal(container_id, action) if action != "stop" else None
    if refused:
        return refused

    endpoint = f"/containers/{container_id}/{action}"
    if action in ("stop", "restart"):
        endpoint += "?t=10"

    try:
        conn = UnixHTTPConnection(sock_path, timeout=15.0)
        conn.request("POST", endpoint)
        res = conn.getresponse()
        resp_data = res.read().decode("utf-8", errors="replace")

        # 204 No Content, 200 OK, or 304 Not Modified
        if res.status in (200, 204, 304):
            # Kiboto's own stop is remembered: the exit code that follows is not a crash (SET-14)
            if action == "stop":
                docker_condition.note_stopped(*_keys_of(container_id))
            elif action in ("start", "restart"):
                docker_condition.note_started(*_keys_of(container_id))
            _CACHED_CONTAINERS = []
            _LAST_DOCKER_POLL = 0.0
            with _INSPECT_LOCK:
                _CONTAINER_INSPECT_CACHE.clear()
            return {"success": True, "action": action, "id": container_id}

        err_msg = f"HTTP {res.status}"
        try:
            parsed = json.loads(resp_data)
            if "message" in parsed:
                err_msg = parsed["message"]
        except Exception:
            if resp_data:
                err_msg = resp_data
        if action in ("start", "restart"):
            return start_refused(container_id, err_msg)
        return {"success": False, "error": err_msg}
    except Exception as e:
        logger.error("[Docker] Failed to perform %s on %s: %s", action, container_id, e)
        return {"success": False, "error": str(e)}
