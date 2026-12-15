"""
Kiboto - Docker Stacks Manager & Setup Editor Subsystem
Provides stack discovery, inspection, live multi-service compose synthesis,
in-place compose.yaml and .env modification, and stack orchestration actions.
Hardware & OS agnostic.
"""

import io
import json
import os
import re
import shlex
import tarfile
import threading
import time
from typing import Any, Optional

import yaml

from backend.config import docker_sock, logger
from backend.errors import SaidError
from backend.fsutil import atomic_write_text
from backend.hardware import docker_condition
from backend.hardware.docker_stats import (
    UnixHTTPConnection,
    _classify_stack,
    _parse_ports_and_webui,
    folder_refusal,
    is_kiboto_itself,
    start_refused,
)
from backend.ignored_errors import ignored
from backend.services.compose_synthesizer import (
    fetch_container_raw_inspect,
    stack_path_ok,
    synthesize_compose_spec,
)


def _stack_dir(stack_name: str) -> str:
    """Where a stack Kiboto makes keeps its files: with the other apps of this system."""
    from backend.services.app_catalog import default_storage_root

    return os.path.join(default_storage_root(), stack_name)


def _docker_request(method: str, path: str, body: bytes | None = None, timeout: float = 6.0) -> tuple[int, bytes]:
    """Raw Docker request (see backend.services.docker_client); 503 when the socket is missing."""
    from backend.services.docker_client import DockerUnavailable, raw_request

    try:
        return raw_request(method, path, body=body or None, timeout=timeout)
    except DockerUnavailable as e:
        logger.debug("[DockerStacks] Request %s %s error: %s", method, path, e)
        return 503, b'{"error": "Docker socket unavailable"}'


def _read_file_from_container(cid: str, container_path: str) -> str | None:
    """Reads a file from inside a container via the Docker socket archive API."""
    try:
        status, tar_bytes = _docker_request("GET", f"/containers/{cid}/archive?path={container_path}", timeout=6.0)
        if status != 200:
            return None
        with tarfile.open(fileobj=io.BytesIO(tar_bytes)) as tar:
            for member in tar.getmembers():
                if member.isfile():
                    f = tar.extractfile(member)
                    if f:
                        return f.read().decode("utf-8", errors="replace")
        return None
    except Exception as e:
        logger.debug("[DockerStacks] Could not read %s from %s: %s", container_path, cid, e)
        return None


def _write_file_to_container(cid: str, dir_path: str, filename: str, content: str) -> bool:
    """Writes a file inside a container via the Docker socket archive API."""
    try:
        tar_stream = io.BytesIO()
        raw_bytes = content.encode("utf-8")
        with tarfile.open(fileobj=tar_stream, mode="w") as tar:
            tarinfo = tarfile.TarInfo(name=filename)
            tarinfo.size = len(raw_bytes)
            tarinfo.mtime = int(time.time())
            tarinfo.mode = 0o644
            tar.addfile(tarinfo, io.BytesIO(raw_bytes))
        tar_bytes = tar_stream.getvalue()

        conn = UnixHTTPConnection(docker_sock(), timeout=10.0)
        conn.request(
            "PUT",
            f"/containers/{cid}/archive?path={dir_path}",
            body=tar_bytes,
            headers={"Content-Type": "application/x-tar"},
        )
        res = conn.getresponse()
        status = res.status
        conn.close()
        return status in (200, 201)
    except Exception as e:
        logger.warning(f"[DockerStacks] Could not write {filename} to {cid}:{dir_path}: {e}")
        return False


def _extract_depends_on_from_labels(labels: dict[str, str]) -> list[str]:
    """
    Extracts service dependency names from Docker Compose labels
    such as com.docker.compose.depends_on.
    Handles JSON format and comma-separated/colon-delimited formats.
    """
    raw = (labels.get("com.docker.compose.depends_on") or "").strip()
    if not raw:
        return []
    if raw.startswith("{") and raw.endswith("}"):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return [str(k) for k in parsed.keys()]
        except Exception:
            ignored("backend.services.docker_stacks._extract_depends_on_from_labels")
    deps: list[str] = []
    for item in raw.split(","):
        part = item.strip().split(":")[0].strip()
        if part and part not in deps:
            deps.append(part)
    return deps


def build_stack_dependency_dag(
    containers: list[dict[str, Any]], compose_yaml: str | None = None
) -> dict[str, set[str]]:
    """
    Builds a directed acyclic graph (DAG) mapping each service to its upstream dependencies.
    Dependencies are extracted from compose.yaml if available, or container labels.
    """
    deps_map: dict[str, set[str]] = {}
    service_names: set[str] = set()

    for c in containers:
        svc = c.get("service") or c.get("name")
        if svc:
            service_names.add(svc)
            if svc not in deps_map:
                deps_map[svc] = set()
            for d in c.get("depends_on", []):
                deps_map[svc].add(d)

    # Augment with compose_yaml if present
    if compose_yaml:
        try:
            parsed = yaml.safe_load(compose_yaml)
            if isinstance(parsed, dict):
                services = parsed.get("services", {})
                if isinstance(services, dict):
                    for svc_name, svc_conf in services.items():
                        if isinstance(svc_conf, dict):
                            service_names.add(svc_name)
                            if svc_name not in deps_map:
                                deps_map[svc_name] = set()
                            raw_deps = svc_conf.get("depends_on")
                            if isinstance(raw_deps, list):
                                for d in raw_deps:
                                    deps_map[svc_name].add(str(d))
                            elif isinstance(raw_deps, dict):
                                for d in raw_deps.keys():
                                    deps_map[svc_name].add(str(d))
        except Exception as e:
            logger.debug(f"[DockerStacks] Could not parse compose_yaml for DAG: {e}")

    # Restrict dependencies to services actually part of this stack
    clean_dag: dict[str, set[str]] = {}
    for svc in service_names:
        clean_dag[svc] = {d for d in deps_map.get(svc, set()) if d in service_names and d != svc}

    return clean_dag


def topological_sort_stack_containers(
    containers: list[dict[str, Any]], compose_yaml: str | None = None, reverse: bool = False
) -> list[dict[str, Any]]:
    """
    Performs topological sort on containers based on service dependencies.
    If reverse=False: upstream dependencies come first (start/restart order).
    If reverse=True: downstream dependents come first (stop order).
    Handles cyclic dependencies gracefully without dropping containers.
    """
    if not containers:
        return []

    dag = build_stack_dependency_dag(containers, compose_yaml)

    # In-degree calculation for Kahn's algorithm
    # u in dag[v] means v depends on u (u -> v). u is upstream, v is downstream.
    in_degree: dict[str, int] = {svc: 0 for svc in dag}
    dependents: dict[str, list[str]] = {svc: [] for svc in dag}

    for v, upstreams in dag.items():
        in_degree[v] = len(upstreams)
        for u in upstreams:
            dependents[u].append(v)

    # Queue contains services with 0 in-degree (no upstream dependencies)
    queue = [svc for svc, deg in in_degree.items() if deg == 0]
    ordered_services: list[str] = []

    while queue:
        curr = queue.pop(0)
        ordered_services.append(curr)
        for downstream in dependents.get(curr, []):
            in_degree[downstream] -= 1
            if in_degree[downstream] == 0:
                queue.append(downstream)

    # Add any remaining services (in case of cyclic dependencies or unlinked nodes)
    for svc in dag:
        if svc not in ordered_services:
            ordered_services.append(svc)

    # Group containers by service
    svc_to_containers: dict[str, list[dict[str, Any]]] = {}
    for c in containers:
        svc = str(c.get("service") or c.get("name") or "")
        svc_to_containers.setdefault(svc, []).append(c)

    ordered_containers: list[dict[str, Any]] = []
    for svc in ordered_services:
        if svc in svc_to_containers:
            ordered_containers.extend(svc_to_containers[svc])

    # Append any container not matched by service
    for c in containers:
        if c not in ordered_containers:
            ordered_containers.append(c)

    if reverse:
        ordered_containers.reverse()

    return ordered_containers


def stack_of(labels: dict[str, Any]) -> str:
    """The app (a Compose project or its like) a container belongs to, by its labels; "" for one on its own."""
    return str(_classify_stack(labels or {})[0] or "")


def list_all_stacks() -> list[dict[str, Any]]:
    """
    Discovers and groups all containers by their Compose / Orchestrator stack.
    """
    status, data = _docker_request("GET", "/containers/json?all=1")
    if status != 200:
        return []

    try:
        containers = json.loads(data.decode("utf-8"))
    except Exception:
        return []

    stacks_map: dict[str, dict[str, Any]] = {}

    for c in containers:
        labels = c.get("Labels", {})
        stack, service, managed_by = _classify_stack(labels)

        if not stack:
            # Standalone container without stack
            continue

        cid = c.get("Id", "")[:12]
        cname = (c.get("Names") or [""])[0].lstrip("/")
        state = c.get("State", "").lower()
        image = c.get("Image", "")
        ports_list = c.get("Ports", [])
        parsed_ports, _, webui_url = _parse_ports_and_webui(ports_list, labels)

        working_dir = labels.get("com.docker.compose.project.working_dir", "")
        config_files = labels.get("com.docker.compose.project.config_files", "")
        environment_file = labels.get("com.docker.compose.project.environment_file", "")

        if stack not in stacks_map:
            stacks_map[stack] = {
                "name": stack,
                "origin": managed_by,
                "working_dir": working_dir,
                "config_files": config_files,
                "environment_file": environment_file,
                "services": [],
                "containers": [],
                "total_count": 0,
                "running_count": 0,
            }

        # Keep the most specific config file/dir if found
        if not stacks_map[stack]["working_dir"] and working_dir:
            stacks_map[stack]["working_dir"] = working_dir
        if not stacks_map[stack]["config_files"] and config_files:
            stacks_map[stack]["config_files"] = config_files
        if not stacks_map[stack]["environment_file"] and environment_file:
            stacks_map[stack]["environment_file"] = environment_file

        stacks_map[stack]["total_count"] += 1
        if state == "running":
            stacks_map[stack]["running_count"] += 1

        service_entry = service or cname
        if service_entry not in stacks_map[stack]["services"]:
            stacks_map[stack]["services"].append(service_entry)

        depends_on = _extract_depends_on_from_labels(labels)
        stacks_map[stack]["containers"].append(
            {
                "id": cid,
                "name": cname,
                "service": service_entry,
                "state": state,
                "status": c.get("Status", ""),
                "image": image,
                "ports": parsed_ports,
                "webui_url": webui_url,
                "labels": labels,
                "depends_on": depends_on,
            }
        )

    # Finalize status string
    results = []
    for s in stacks_map.values():
        if s["running_count"] == s["total_count"] and s["total_count"] > 0:
            s["status"] = "running"
        elif s["running_count"] == 0:
            s["status"] = "stopped"
        else:
            s["status"] = "partial"
        results.append(s)

    results.sort(key=lambda x: x["name"].lower())
    return results


def get_stack_details(stack_name: str) -> dict[str, Any]:
    """
    Returns full details for a stack:
    - Containers list with inspect data
    - Real or synthesized compose.yaml content
    - Real or extracted .env content
    - Working directory & config paths
    """
    stacks = list_all_stacks()
    target_stack = next((s for s in stacks if s["name"] == stack_name), None)

    containers_in_stack = target_stack["containers"] if target_stack else []
    working_dir = target_stack.get("working_dir", "") if target_stack else ""
    config_file = target_stack.get("config_files", "") if target_stack else ""
    env_file = target_stack.get("environment_file", "") if target_stack else ""
    origin = target_stack.get("origin", "compose") if target_stack else "compose"

    compose_yaml = None
    env_content = None
    has_real_file = False
    resolved_location_type = "synthesized"  # "host_fs", "dockhand", "synthesized"

    if config_file and not config_file.startswith("/app/data/") and not stack_path_ok(config_file, "compose"):
        config_file = ""
    if working_dir and not stack_path_ok(working_dir, "dir"):
        working_dir = ""
    if env_file and not stack_path_ok(env_file, "env"):
        env_file = ""

    # 1. Attempt reading from host filesystem (e.g. /mnt/user/... or local path)
    if config_file and os.path.isfile(config_file):
        try:
            with open(config_file, encoding="utf-8") as f:
                compose_yaml = f.read()
            has_real_file = True
            resolved_location_type = "host_fs"
        except Exception as e:
            logger.debug(f"[DockerStacks] Cannot read host config_file {config_file}: {e}")

    if not compose_yaml and working_dir and os.path.isdir(working_dir):
        for candidate in ["docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"]:
            cand_path = os.path.join(working_dir, candidate)
            if os.path.isfile(cand_path):
                try:
                    with open(cand_path, encoding="utf-8") as f:
                        compose_yaml = f.read()
                    config_file = cand_path
                    has_real_file = True
                    resolved_location_type = "host_fs"
                    break
                except Exception:
                    ignored("backend.services.docker_stacks.get_stack_details")

    # Read .env on host filesystem if found
    if resolved_location_type == "host_fs":
        cand_env = env_file if (env_file and os.path.isfile(env_file)) else os.path.join(working_dir, ".env")
        if os.path.isfile(cand_env):
            try:
                with open(cand_env, encoding="utf-8") as f:
                    env_content = f.read()
            except Exception:
                ignored("backend.services.docker_stacks.get_stack_details")

    # 2. Attempt reading from dockhand container volume if dockhand is running
    if not compose_yaml and config_file.startswith("/app/data/"):
        compose_yaml = _read_file_from_container("dockhand", config_file)
        if compose_yaml:
            has_real_file = True
            resolved_location_type = "dockhand"
            if env_file:
                env_content = _read_file_from_container("dockhand", env_file)
            elif working_dir:
                env_content = _read_file_from_container("dockhand", f"{working_dir.rstrip('/')}/.env")

    # 3. Fallback: synthesize multi-service Compose YAML from live containers
    if not compose_yaml:
        synthesized_services = {}
        accumulated_env = {}

        for c_summary in containers_in_stack:
            inspect_data = fetch_container_raw_inspect(c_summary["id"])
            if not inspect_data:
                continue

            svc_name, svc_spec = synthesize_compose_spec(inspect_data, mask_secrets=False)
            # Normalize service key
            service_label = c_summary.get("service") or svc_name
            clean_svc = re.sub(r"[^a-zA-Z0-9_\-]", "_", service_label)
            synthesized_services[clean_svc] = svc_spec

            # Collect env variables
            env_list = inspect_data.get("Config", {}).get("Env", [])
            for item in env_list:
                if "=" in item:
                    k, v = item.split("=", 1)
                    if not k.startswith("PATH") and not k.startswith("HOSTNAME"):
                        accumulated_env[k] = v

        full_compose_dict = {
            "version": "3.8",
            "services": synthesized_services,
        }
        try:
            compose_yaml = yaml.dump(full_compose_dict, sort_keys=False, default_flow_style=False)
        except Exception:
            compose_yaml = json.dumps(full_compose_dict, indent=2)

        if not env_content and accumulated_env:
            env_content = "\n".join(f"{k}={v}" for k, v in accumulated_env.items())

    return {
        "name": stack_name,
        "origin": origin,
        "working_dir": working_dir,
        "config_file": config_file,
        "has_real_file": has_real_file,
        "location_type": resolved_location_type,
        "compose_yaml": compose_yaml or "",
        "env_content": env_content or "",
        "containers": containers_in_stack,
        "total_count": len(containers_in_stack),
        "running_count": sum(1 for c in containers_in_stack if c.get("state") == "running"),
        "status": target_stack.get("status", "unknown") if target_stack else "unknown",
    }


MASK = "••••••••"
_OLD_MASKS = ("********", "******")
_SECRET_WORDS = ("pass", "secret", "token", "key", "auth", "pwd")
_URL_PASSWORD = re.compile(r"://[^/\s:@]*:[^/\s@]+@")


def mask_compose_secrets(yaml_text: str) -> str:
    """The Compose file as the editor shows it: the value of every line with a word that may
    name a secret is replaced by dots. One line in, one line out, so a masked line can be put
    back by its position (unmask_by_position)."""
    if not yaml_text:
        return yaml_text
    masked_lines = []
    for line in yaml_text.splitlines():
        line_s = line.strip()
        if not line_s.startswith("#") and any(sep in line_s for sep in (":", "=")):
            # a word that may name a secret, or a password inside an address (scheme://user:password@host)
            if any(word in line_s.lower() for word in _SECRET_WORDS) or _URL_PASSWORD.search(line_s):
                m = re.search(r"^(\s*-\s*[a-zA-Z0-9_-]+\s*=\s*)(.+)$", line) or re.search(
                    r"^(\s*[a-zA-Z0-9_-]+\s*:\s*)(.+)$", line
                )
                if m:
                    line = f"{m.group(1)}{MASK}"
        masked_lines.append(line)
    return "\n".join(masked_lines)


def mask_env_secrets(env_text: str) -> str:
    """The .env file as the editor shows it: KEY=dots for a key that may name a secret."""
    out = []
    for line in (env_text or "").splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, _v = line.split("=", 1)
            if any(word in k.lower() for word in _SECRET_WORDS) or _URL_PASSWORD.search(_v):
                out.append(f"{k}={MASK}")
                continue
        out.append(line)
    return "\n".join(out)


def _has_mask(text: str) -> bool:
    return MASK in text or any(m in text for m in _OLD_MASKS)


def unmask_by_position(new_text: str, old_text: str, masked_old: str) -> tuple[str, list[int]]:
    """Puts the hidden lines back (SET-07). The editor sends the file with dots where secrets
    were. A line that still holds the dots is restored only where it is, unchanged, the same line
    of the old file: the two texts are lined up, and a masked line that was not touched takes the
    old file's line at that place. Returns the text and the numbers of the lines whose dots
    could not be put back (a line that was edited, or added, with the dots in it).

    The save used to look for the first line of the old file with the same key name and cut its
    value at the first space or "#": a second service received the first service's image and
    password, and "redis-server --requirepass x --appendonly yes" became "redis-server"."""
    import difflib

    new_lines, old_lines, masked_lines = new_text.splitlines(), old_text.splitlines(), masked_old.splitlines()
    restored = list(new_lines)
    if len(old_lines) == len(masked_lines):
        blocks = difflib.SequenceMatcher(a=masked_lines, b=new_lines, autojunk=False).get_matching_blocks()
        for block in blocks:
            for k in range(block.size):
                i, j = block.a + k, block.b + k
                if masked_lines[i] != old_lines[i]:  # this line was hidden: put the real one back
                    restored[j] = old_lines[i]
    own = {line for line in old_lines if _has_mask(line)}  # dots someone wrote into the file itself
    lost = [n + 1 for n, line in enumerate(restored) if _has_mask(line) and line not in own]
    return "\n".join(restored), lost


def _restore_masked_stack_secrets(
    new_compose: str, new_env: str | None, old_compose: str, old_env: str
) -> tuple[str, str | None]:
    """Puts back what the editor hid; raises ValueError where it cannot, so nothing is saved."""
    restored_compose, lost = unmask_by_position(new_compose, old_compose, mask_compose_secrets(old_compose))
    if lost:
        raise ValueError(_cannot_put_back("The Compose file", lost))
    restored_env = new_env
    if new_env is not None:
        restored_env, lost = unmask_by_position(new_env, old_env or "", mask_env_secrets(old_env or ""))
        if lost:
            raise ValueError(_cannot_put_back("The .env file", lost))
    return restored_compose, restored_env


def _cannot_put_back(what: str, lines: list[int]) -> str:
    shown = ", ".join(str(n) for n in lines[:8]) + (" and more" if len(lines) > 8 else "")
    return (
        f"{what} still has hidden text (••••••••) on line {shown} that cannot be put back, because the line "
        "was changed or is new. Nothing was saved. Press “Show secrets”, then edit and save."
    )


def save_stack_config(stack_name: str, compose_yaml: str, env_content: str | None = None) -> dict[str, Any]:
    """
    Validates and saves updated compose.yaml and .env for a stack.
    """
    if not compose_yaml or not compose_yaml.strip():
        return {"success": False, "error": "Compose YAML cannot be empty"}

    # 1. Validate YAML syntax
    try:
        yaml.safe_load(compose_yaml)
    except Exception as e:
        return {"success": False, "error": f"Invalid YAML syntax: {e}"}

    details = get_stack_details(stack_name)
    old_compose = details.get("compose_yaml") or ""
    old_env = details.get("env_content") or ""
    try:
        compose_yaml, env_content = _restore_masked_stack_secrets(compose_yaml, env_content, old_compose, old_env)
    except ValueError as e:
        return {"success": False, "error": str(e)}

    location_type = details.get("location_type")
    config_file = details.get("config_file")
    working_dir = details.get("working_dir")

    # A. Host filesystem
    if location_type == "host_fs" and config_file and not stack_path_ok(config_file, "compose"):
        return {"success": False, "error": "The stack's compose file is outside the storage folders."}
    if location_type == "host_fs" and config_file:
        try:
            # Backup
            bak_path = f"{config_file}.bak.{int(time.time())}"
            if os.path.exists(config_file):
                with open(config_file, encoding="utf-8") as orig:
                    atomic_write_text(bak_path, orig.read(), mode=0o600)  # may carry secrets

            with open(config_file, "w", encoding="utf-8") as f:
                f.write(compose_yaml)

            if env_content is not None and working_dir:
                # the .env holds the stack's passwords: only its owner (root) reads it
                atomic_write_text(os.path.join(working_dir, ".env"), env_content, mode=0o600)

            return {"success": True, "message": "Stack configuration saved to host filesystem"}
        except Exception as e:
            return {"success": False, "error": f"Failed writing to host filesystem: {e}"}

    # B. Dockhand volume
    if location_type == "dockhand" and config_file and working_dir:
        filename = os.path.basename(config_file)
        ok = _write_file_to_container("dockhand", working_dir, filename, compose_yaml)
        if not ok:
            return {"success": False, "error": "Failed writing compose file into Dockhand volume"}

        if env_content is not None:
            _write_file_to_container("dockhand", working_dir, ".env", env_content)

        return {"success": True, "message": "Stack configuration saved into Dockhand volume"}

    # C. Synthesized / new stack on host
    default_dir = _stack_dir(stack_name)
    try:
        os.makedirs(default_dir, exist_ok=True)
        target_file = os.path.join(default_dir, "docker-compose.yml")
        with open(target_file, "w", encoding="utf-8") as f:
            f.write(compose_yaml)
        if env_content is not None:
            atomic_write_text(os.path.join(default_dir, ".env"), env_content, mode=0o600)
        return {"success": True, "message": f"Stack configuration saved to {target_file}"}
    except Exception as e:
        return {"success": False, "error": f"Failed creating stack directory: {e}"}


def deploy_stack(stack_name: str, compose_yaml: str, env_content: str | None = None) -> dict[str, Any]:
    """
    Saves a Compose stack configuration and redeploys it.
    Used by App Backup restore and stack deployments.
    """
    save_res = save_stack_config(stack_name, compose_yaml, env_content)
    if not save_res.get("success"):
        return save_res
    redeploy_res = execute_stack_action(stack_name, "redeploy")
    return {
        "success": redeploy_res.get("success", False),
        "save": save_res,
        "redeploy": redeploy_res,
    }


def execute_dependency_ordered_rolling_update(stack_name: str, wait_timeout: float = 30.0) -> dict[str, Any]:
    """
    Performs a dependency-ordered rolling update of containers in a stack.
    Services are restarted sequentially according to their topological DAG order,
    waiting for each upstream service to reach a running and healthy state before
    initiating the restart of downstream dependents.
    """
    details = get_stack_details(stack_name)
    containers = details.get("containers", [])
    if not containers:
        return {"success": False, "error": f"No containers found for stack '{stack_name}'"}

    compose_yaml = details.get("compose_yaml")
    ordered = topological_sort_stack_containers(containers, compose_yaml, reverse=False)

    results = []
    for c in ordered:
        cid = c["id"]
        cname = c["name"]
        logger.info("[Rolling Update] Restarting container '%s' (%s)...", cname, cid[:12])

        st, _ = _docker_request("POST", f"/containers/{cid}/restart?t=10")
        success = st in (200, 204, 304)

        if success and wait_timeout > 0:
            # Poll for running / healthy
            deadline = time.time() + wait_timeout
            while time.time() < deadline:
                time.sleep(min(0.2, max(0.05, deadline - time.time())))
                c_st, c_data = _docker_request("GET", f"/containers/{cid}/json", timeout=5.0)
                if c_st == 200 and isinstance(c_data, dict):
                    live_state = c_data.get("State", {})
                    running = live_state.get("Running", False)
                    health = live_state.get("Health")
                    if health:
                        h_status = str(health.get("Status", "")).lower()
                        if h_status == "healthy":
                            break
                        elif h_status == "unhealthy":
                            success = False
                            break
                    elif running:
                        break
                elif c_st in (200, 204) and not isinstance(c_data, dict):
                    # Mocked or simple 204 response
                    break

        results.append(
            {
                "id": cid,
                "name": cname,
                "service": c.get("service", cname),
                "success": success,
            }
        )

    all_ok = all(r["success"] for r in results)
    return {
        "success": all_ok,
        "action": "rolling_update",
        "order": [r["name"] for r in results],
        "details": results,
    }


def execute_stack_action(stack_name: str, action: str) -> dict[str, Any]:
    """
    Executes an action across an entire stack:
    - restart: Restarts all containers in the stack in DAG dependency order
    - stop: Stops all containers in the stack in reverse DAG dependency order
    - start: Starts all containers in the stack in DAG dependency order
    - redeploy: Runs docker compose up -d (via dockhand or host)
    - rolling_update: Executes dependency-ordered rolling update waiting for upstream health
    """
    if action == "rolling_update":
        return execute_dependency_ordered_rolling_update(stack_name)

    details = get_stack_details(stack_name)
    containers = details.get("containers", [])
    location_type = details.get("location_type")
    working_dir = details.get("working_dir")
    compose_yaml = details.get("compose_yaml")

    if not containers and action != "redeploy":
        return {"success": False, "error": f"No containers found for stack '{stack_name}'"}

    if action == "redeploy":
        # SEC-25, SEC-37: a redeploy restarts the stack's containers in dependency order through the
        # Docker API proxy. No docker command line, and no `docker compose up` in dockhand: its folder
        # comes from container labels anyone who can create a container can set.
        restarted = []
        ordered = topological_sort_stack_containers(containers, compose_yaml, reverse=False)
        for c in ordered:
            cid = c["id"]
            if is_kiboto_itself(cid, c.get("name", "")):
                continue  # a stack that holds Kiboto restarts the rest of it
            st, _ = _docker_request("POST", f"/containers/{cid}/restart?t=10")
            if st in (204, 200):
                restarted.append(c["name"])
        return {
            "success": len(restarted) > 0,
            "action": "redeploy",
            "output": f"Re-started {len(restarted)} services: {', '.join(restarted)}",
        }

    # Order containers based on DAG dependencies
    if action in ("restart", "start"):
        ordered_containers = topological_sort_stack_containers(containers, compose_yaml, reverse=False)
    elif action == "stop":
        ordered_containers = topological_sort_stack_containers(containers, compose_yaml, reverse=True)
    else:
        return {"success": False, "error": f"Unsupported stack action '{action}'"}

    results = []
    for c in ordered_containers:
        cid = c["id"]
        if action in ("restart", "stop") and is_kiboto_itself(cid, c.get("name", "")):
            results.append({"id": cid, "name": c["name"], "success": True, "skipped": "Kiboto itself"})
            continue
        refused = folder_refusal(cid) if action in ("start", "restart") else None
        if refused:  # a bind folder is gone: Docker would make it empty and start the part on it
            results.append({"id": cid, "name": c["name"], **refused})
            continue
        if action == "start":
            st, body = _docker_request("POST", f"/containers/{cid}/start")
        else:  # restart or stop, with Docker's 10-second grace
            st, body = _docker_request("POST", f"/containers/{cid}/{action}?t=10")
        row: dict[str, Any] = {"id": cid, "name": c["name"], "success": st in (204, 200, 304)}
        if row["success"]:
            # a stack stopped here is "stopped", not "crashed", in the list of apps (SET-14)
            (docker_condition.note_stopped if action == "stop" else docker_condition.note_started)(cid, c["name"])
        elif action in ("start", "restart"):
            # Docker's own words, read like a single app's Start: a taken port or a missing folder (P1-2)
            row.update({k: v for k, v in start_refused(cid, _docker_message(st, body)).items() if k != "success"})
        results.append(row)
    return _stack_result(action, results)


def _docker_message(status: int, body: bytes) -> str:
    """The message of a refused Docker request: its JSON `message`, else the body, else the status."""
    raw = body or b""
    text = (raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)).strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        return text or f"HTTP {status}"
    if isinstance(parsed, dict) and parsed.get("message"):
        return str(parsed["message"])
    return text or f"HTTP {status}"


def _stack_result(action: str, results: list[dict[str, Any]]) -> dict[str, Any]:
    """The stack action's answer; when a part refused, its error (and why, with the part) beside it."""
    out: dict[str, Any] = {"success": all(r["success"] for r in results), "action": action, "details": results}
    failed = next((r for r in results if not r["success"] and r.get("error")), None)
    if failed:
        out["error"] = failed["error"]
        if failed.get("why"):
            out.update(why=failed["why"], part={"id": failed["id"], "name": failed["name"]})
    return out


# ---------------------------------------------------------------- Apply (Apps decision 4b)


def _apply_inputs(stack_name: str, compose_yaml: str, env_content: str | None, base: str = "") -> dict[str, Any]:
    """What preview and apply both need: the file with its secrets put back, where its relative
    folders live, and the stack's containers as Docker describes them. `base`: the app's folder when
    the caller knows it and no container names it (an app restored onto a pool picked for apps)."""
    from backend.services import compose_apply
    from backend.services.container_mutator import docker_request

    details = get_stack_details(stack_name)
    if details.get("location_type") == "dockhand":
        raise compose_apply.ComposeError("This stack's file lives in Dockhand; apply it there.")
    if any(is_kiboto_itself(str(c.get("id") or ""), str(c.get("name") or "")) for c in details.get("containers") or []):
        raise compose_apply.ComposeError("This stack holds Kiboto itself, which never replaces its own container.")
    old_compose = details.get("compose_yaml") or ""
    old_env = details.get("env_content") or ""
    try:
        compose_yaml, env_content = _restore_masked_stack_secrets(compose_yaml, env_content, old_compose, old_env)
    except ValueError as e:
        raise compose_apply.ComposeError(str(e)) from e
    base = details.get("working_dir") or base or _stack_dir(stack_name)
    current = []
    for c in details.get("containers") or []:
        st, info = docker_request("GET", f"/containers/{c.get('id')}/json")
        if st == 200 and isinstance(info, dict):
            current.append(info)
    built = compose_apply.build(compose_yaml, env_content if env_content is not None else old_env, stack_name, base)
    return {
        "built": built,
        "current": current,
        "compose": compose_yaml,
        "env": env_content,
        "old_compose": old_compose,
        "old_env": old_env,
        "had_file": bool(details.get("has_real_file")),
    }


def _elevated(body: dict[str, Any]) -> list[str]:
    from backend import docker_proxy

    return docker_proxy.reasons_here("/containers/create", body)  # Kiboto OS counts NET_ADMIN too


elevated_reasons_for = _elevated  # public: app restore checks a saved file the same way


def preview_stack_apply(stack_name: str, compose_yaml: str, env_content: str | None = None) -> dict[str, Any]:
    """What applying the file would do, service by service; nothing is changed."""
    from backend.services import compose_apply

    inputs = _apply_inputs(stack_name, compose_yaml, env_content)
    return compose_apply.plan(inputs["built"], inputs["current"], _elevated)


def _apply_progress_text(msg: str) -> dict[str, Any]:
    """The Jobs centre's message key for a Compose apply's progress line, so it reads in the
    reader's language (the English stays as the detail)."""
    for prefix, key, param in (("Getting ", "apply_getting", "image"), ("Starting ", "apply_starting", "part")):
        if msg.startswith(prefix):
            return {"detail_id": f"jobs.d.{key}", "detail_params": {param: msg[len(prefix) :]}}
    key = {"Checking that everything runs": "apply_checking", "Done": "apply_done"}.get(msg)
    return {"detail_id": f"jobs.d.{key}", "detail_params": {}} if key else {}


class ApplyRunning(SaidError):
    """Another apply of the same app has not finished: a second one waits (HTTP 409)."""


_APPLYING: set[str] = set()
_APPLYING_LOCK = threading.Lock()


def applying(stack_name: str) -> bool:
    """Whether an apply of this app runs now."""
    with _APPLYING_LOCK:
        return stack_name in _APPLYING


def claim_apply(stack_name: str) -> None:
    """Marks an apply (or a whole-app update) of this app as running; ApplyRunning when one is."""
    with _APPLYING_LOCK:
        if stack_name in _APPLYING:
            raise ApplyRunning(
                f"An apply of {stack_name} is running. Wait until it has finished.", "apply_running", app=stack_name
            )
        _APPLYING.add(stack_name)


def release_apply(stack_name: str) -> None:
    with _APPLYING_LOCK:
        _APPLYING.discard(stack_name)


def start_stack_apply(
    stack_name: str,
    compose_yaml: str,
    env_content: str | None,
    elevated_ok: bool,
    owner: str | None = None,
    reauth: Any = None,
    on_done: Any = None,
    mounts_check: Any = None,
) -> dict[str, Any]:
    """Saves the file (the old one is kept) and applies it as a job; on failure the containers and
    the file go back as they were. `on_done(result)` is called when the job ends (Git-backed apps,
    ADR 0011). On Kiboto OS a part that asks for full control of the machine
    needs an admin's password (`reauth`): the root service allows exactly the containers this file
    makes, before anything is saved (elevation_password.PasswordNeeded / PasswordRefused). One
    apply of an app at a time: a second one while the first runs raises ApplyRunning.
    `mounts_check(bodies)` sees the containers the file makes before anything is saved, and may
    refuse them (operator_mounts.require for someone who is not an administrator)."""
    claim_apply(stack_name)
    started = False
    try:
        out = _start_stack_apply(
            stack_name, compose_yaml, env_content, elevated_ok, owner, reauth, on_done, mounts_check
        )
        started = True
        return out
    finally:
        if not started:
            release_apply(stack_name)


def _start_stack_apply(
    stack_name: str,
    compose_yaml: str,
    env_content: str | None,
    elevated_ok: bool,
    owner: str | None,
    reauth: Any,
    on_done: Any,
    mounts_check: Any = None,
) -> dict[str, Any]:
    from backend.services import compose_apply
    from backend.services.app_catalog import pull_image_blocking
    from backend.services.container_mutator import docker_request
    from backend.services.jobs import job_manager
    from backend.state import add_event, event_text

    inputs = _apply_inputs(stack_name, compose_yaml, env_content)
    preview = compose_apply.plan(inputs["built"], inputs["current"], _elevated)
    if preview["elevated"] and not elevated_ok:
        raise compose_apply.ComposeError("The file asks for host-level access; confirm it first.")
    from backend.services import elevation_password

    todo = {st["service"]: st["action"] for st in preview["steps"]}
    made = [sv["body"] for sv in inputs["built"]["services"] if todo.get(sv["name"]) in ("new", "replace")]
    if mounts_check is not None:
        mounts_check(made)
    elevation_password.allow(made, reauth)  # the same bodies the job sends, so the same digests
    saved = save_stack_config(stack_name, inputs["compose"], inputs["env"])
    if not saved.get("success"):
        raise compose_apply.ComposeError(saved.get("error") or "The file could not be saved.")
    job = job_manager.register(
        "stack_apply",
        f"Apply {stack_name}",
        owner=owner,
        title_id="jobs.t.stack_apply",
        title_params={"name": stack_name},
    )

    def run() -> None:
        # an error none of the ones below (a pull cut off when Docker restarts, a bug) still ends
        # the job, puts the old file back and frees the app for the next apply
        res: dict[str, Any] = {"ok": False, "error": "The apply stopped on an unexpected error."}
        try:
            res = _apply_now()
        finally:
            try:
                _finish_apply(res)
            finally:
                release_apply(stack_name)  # also when finishing failed; before on_done, which may apply again
                if on_done:
                    on_done(res)

    def _apply_now() -> dict[str, Any]:
        try:
            return compose_apply.apply_built(
                inputs["built"],
                inputs["current"],
                compose_apply.Docker(docker_request, pull_image_blocking),
                elevated_ok,
                progress=lambda msg, pct: job_manager.update(
                    job.id, detail=msg, percent=float(pct), **_apply_progress_text(msg)
                ),
                elevated_reasons=_elevated,
            )
        except (
            compose_apply.ComposeError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
        ) as e:  # the job must end and the file go back
            return {"ok": False, "error": f"{e}"}

    def _finish_apply(res: dict[str, Any]) -> None:
        if res["ok"]:
            add_event(
                "success",
                "Stack applied",
                f"{stack_name}: the file is applied.",
                event_text("stack_applied", app=stack_name),
            )
            release_apply(stack_name)  # before the job ends: the next apply may start once it says so
            job_manager.finish(job.id, "done")
            return
        if inputs["had_file"]:
            save_stack_config(stack_name, inputs["old_compose"], inputs["old_env"])  # the old file comes back
        add_event(
            "warning",
            "Stack not applied",
            f"{stack_name}: {res['error']}",
            event_text("stack_not_applied", app=stack_name, error=res["error"]),
        )
        said_how = res.get("text") or {}
        release_apply(stack_name)
        job_manager.finish(
            job.id,
            "error",
            res["error"],
            error_id=said_how.get("msg_key", ""),
            error_params=said_how.get("params") or {},
        )

    threading.Thread(target=run, daemon=True, name=f"stack-apply-{stack_name}").start()
    return {"status": "started", "job": job.id, "steps": preview["steps"]}


def app_details(stack_name: str) -> dict[str, Any]:
    """A whole app (a Compose project) that Kiboto may back up, update or remove as one: it has
    parts, and none of them is Kiboto itself."""
    details = get_stack_details(stack_name)
    parts = details.get("containers") or []
    from backend.errors import SaidError

    if not parts:
        raise SaidError(f"No app named '{stack_name}'.", "app_not_found", name=stack_name)
    if any(is_kiboto_itself(str(c.get("id") or ""), str(c.get("name") or "")) for c in parts):
        raise SaidError(
            "This app holds Kiboto itself, which is never removed or replaced from inside.", "app_is_kiboto"
        )
    details["containers"] = topological_sort_stack_containers(parts, details.get("compose_yaml"), reverse=False)
    return details


NEW_STACK_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")


def new_stack_name_check(stack_name: str) -> tuple[str, str, dict[str, Any]] | None:
    """Why a new app cannot take this name ("Add your own app", Apps decision 3), or None, as
    (English sentence, srv.* key, values) so the page can show it in the reader's language: the
    name is a Compose project name, no stack or container has it, and no app file sits in its folder."""
    if not NEW_STACK_NAME.fullmatch(stack_name or ""):
        return (
            "Use small letters, digits, hyphens and underscores, starting with a letter or digit.",
            "own_app_name_rule",
            {},
        )
    if any(s.get("name") == stack_name for s in list_all_stacks()):
        return (
            f"An app named {stack_name} exists already. Open it from Stacks to change it.",
            "own_app_name_taken",
            {"name": stack_name},
        )
    folder = _stack_dir(stack_name)
    if any(os.path.exists(os.path.join(folder, n)) for n in ("docker-compose.yml", "compose.yaml", "compose.yml")):
        return (
            f"{folder} already holds an app file. Choose another name, or remove that file first.",
            "own_app_folder_has_file",
            {"folder": folder},
        )
    return None


def new_stack_problem(stack_name: str) -> str | None:
    """The English sentence of new_stack_name_check, or None."""
    found = new_stack_name_check(stack_name)
    return found[0] if found else None
