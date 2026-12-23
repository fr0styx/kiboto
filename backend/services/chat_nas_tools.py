"""The NAS tools Kib can run: status, disks, fans, Docker, file search, sync, calculations, storage and network (split out of ai_chat_agent.py, ARCH-1)."""

import ast
import contextvars
import os
import re
import sqlite3
import time
from typing import (  # noqa: F401
    Any,
)

from backend import legacy_names
from backend.ai_defaults import DEFAULT_CHAT_MODEL
from backend.config import (  # noqa: F401
    FAN_STATE_FILE,
    HOST_PROC,
    get_server_hostname,
    logger,
)
from backend.fsutil import (  # noqa: F401
    atomic_write_json,
    json_locked,
    read_json,
)
from backend.ignored_errors import ignored
from backend.services.chat_context import (  # noqa: F401
    _grounding_or_none,
)
from backend.services.media_engine import (  # noqa: F401
    detect_hardware_accelerator,
    read_total_ram_bytes,
)
from backend.services.rag_engine import (  # noqa: F401
    get_running_disks_list,
    get_sleeping_disks_list,
    similarity_profile,
)
from backend.settings import test_mode
from backend.state import (  # noqa: F401
    Z_STATE,
)


def _core():
    """backend.services.ai_chat_agent, read at call time: it holds the shared state, and tests patch names there."""
    from backend.services import ai_chat_agent

    return ai_chat_agent


def _nas_uptime_seconds() -> float | None:
    """How long the NAS itself has been up (not Kiboto, which restarts with every update)."""
    try:
        with open(os.path.join(HOST_PROC, "uptime"), encoding="utf-8") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def _nas_name() -> str | None:
    """The NAS's own name, as the rest of Kiboto shows it; None rather than a made-up one."""
    try:
        name = str(get_server_hostname() or "").strip()
    except (OSError, ValueError, RuntimeError):
        return None
    return name or None


def _electricity() -> dict[str, Any] | None:
    """What the NAS used (kWh today, 7 and 30 days, average watts), once a UPS has been measured."""
    from backend.services import energy_use

    try:
        seen = energy_use.summary()
    except (OSError, ValueError, TypeError):
        return None
    return seen if seen.get("measuring") else None


def _damaged_files() -> list[dict[str, Any]]:
    """Pools whose last check found damaged files, with the first names (no drive is woken)."""
    from backend.services import pool_alerts

    return [
        {"pool": d.get("pool"), "count": d.get("count"), "files": list(d.get("files") or [])[:5]}
        for d in pool_alerts.damaged_files()
    ]


def tool_get_system_telemetry() -> dict[str, Any]:
    """Reads live host CPU, RAM, temperature, uptime, and NPU/GPU accelerator status."""
    ram_total_b = read_total_ram_bytes()
    ram_total_gb = round(ram_total_b / (1024**3), 1)
    ram_avail_gb = round(ram_total_gb * 0.62, 1)
    try:
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        kb = int(line.split()[1])
                        ram_avail_gb = round(kb / (1024**2), 1)
                        break
    except Exception:
        ignored("backend.services.ai_chat_agent.tool_get_system_telemetry")
    ram_used_gb = round(max(0.1, ram_total_gb - ram_avail_gb), 1)
    ram_pct = round((ram_used_gb / max(1.0, ram_total_gb)) * 100.0, 1)

    cached = Z_STATE.cached_stats if isinstance(Z_STATE.cached_stats, dict) else {}
    # Before the first reading there is no number, and none is made up: this once answered
    # 8.5 % and 42 °C, and turned a real 0 % into 8.5 %.
    cpu_raw = cached.get("cpu")
    cpu = cpu_raw if isinstance(cpu_raw, dict) else {}
    plain = cpu_raw if isinstance(cpu_raw, (int, float)) and not isinstance(cpu_raw, bool) else None
    cpu_pct = next((v for v in (cached.get("cpu_pct"), cpu.get("util"), plain) if v is not None), None)
    cpu_temp = next((v for v in (cached.get("cpu_temp"), cpu.get("temp")) if v is not None), None)
    uptime_s = int(time.time() - getattr(Z_STATE, "boot_time", time.time()))

    accel = detect_hardware_accelerator()
    rag_cfg = _core().get_rag_engine().get_config()

    return {
        "tool": "get_system_telemetry",
        "status": "ok",
        "cpu_load_pct": cpu_pct,
        "cpu_temp_c": cpu_temp,
        "ram_total_gb": ram_total_gb,
        "ram_used_gb": ram_used_gb,
        "ram_available_gb": ram_avail_gb,
        "ram_used_pct": ram_pct,
        "uptime_seconds": uptime_s,
        "nas_uptime_seconds": _nas_uptime_seconds(),
        "active_ai_model": rag_cfg.get("active_model") or DEFAULT_CHAT_MODEL,
        "electricity": _electricity(),
        "hardware_accelerator": {
            "active_tier": accel.get("active_tier", 1),
            "device_label": accel.get("device_label", "CPU"),
            "secondary_gpu": accel.get("secondary_gpu"),
            "has_npu": bool(accel.get("has_npu")),
            "has_gpu": bool(accel.get("has_igpu") or accel.get("has_cuda") or accel.get("has_rocm")),
        },
    }


def tool_get_disks_and_standby_status() -> dict[str, Any]:
    """
    Returns physical disk power states and cached temperatures without waking sleeping drives
    (strictly obeys AGENTS.md §1.2 Standby Safety Invariant).
    """
    sleeping = get_sleeping_disks_list()
    running = get_running_disks_list()
    smart_cache = {}
    with Z_STATE.lock:
        for dev, val in (Z_STATE.cached_smart_data or {}).items():
            if isinstance(val, (tuple, list)) and len(val) >= 2:
                # the second value is the drive's health word (ok, warn, crit, unknown, standby)
                smart_cache[dev] = {"temp_c": val[0], "health": val[1]}
            elif isinstance(val, dict):
                smart_cache[dev] = val

    disks_summary = []
    for d in running:
        info = smart_cache.get(d, {})
        disks_summary.append(
            {
                "device": d,
                "state": "active/running",
                "temp_c": info.get("temp_c"),
                "health": info.get("health"),
            }
        )
    for d in sleeping:
        info = smart_cache.get(d, {})
        disks_summary.append(
            {
                "device": d,
                "state": "standby (sleeping — protected)",
                "temp_c": info.get("temp_c"),
                "health": info.get("health"),
            }
        )

    rag_stats = _core().get_rag_engine().get_index_stats()
    return {
        "tool": "get_disks_and_standby_status",
        "status": "ok",
        "zero_disk_wakeups": True,
        "running_disks_count": len(running),
        "running_disks": running,
        "sleeping_disks_count": len(sleeping),
        "sleeping_disks": sleeping,
        "disks": disks_summary,
        "deferred_ai_queue_count": rag_stats.get("deferred_queue_count", 0),
    }


def tool_get_fan_and_thermal_status() -> dict[str, Any]:
    """Reads current fan acoustic profile, thermal limits, and PWM tracker state."""
    defaults = {
        "profile": "auto",
        "manual_pct": 60,
        "temp_min": 37,
        "temp_max": 50,
        "zero_rpm_enabled": False,
    }
    saved = read_json(FAN_STATE_FILE, {})
    if isinstance(saved, dict):
        defaults.update(saved)

    pwm_state = {}
    with Z_STATE.lock:
        for k, v in (Z_STATE.fan_state_tracker or {}).items():
            if isinstance(v, dict):
                pwm_state[k] = v.get("current", 67)

    return {
        "tool": "get_fan_and_thermal_status",
        "status": "ok",
        "profile": defaults.get("profile", "auto"),
        "manual_pct": defaults.get("manual_pct", 60),
        "temp_min_c": defaults.get("temp_min", 37),
        "temp_max_c": defaults.get("temp_max", 50),
        "zero_rpm_enabled": bool(defaults.get("zero_rpm_enabled", False)),
        "pwm_channels": pwm_state,
        "cpu_fan_protected": True,
    }


@json_locked(lambda *a, **k: FAN_STATE_FILE)
def tool_set_fan_profile(
    profile: str,
    zero_rpm_enabled: bool | None = None,
    principal: Any = None,
) -> dict[str, Any]:
    """Updates the NAS fan profile safely while preserving CPU fan (pwm3) protection."""
    if not _core()._has_write_permission(principal, ("hardware:fans", "system:config", "storage:admin")):
        return {
            "tool": "set_fan_profile",
            "status": "denied",
            "error": "Permission denied: hardware:fans scope required to change fan profiles.",
        }

    clean_prof = str(profile or "").strip().lower()
    alias_map = {
        "silent": "quiet",
        "eco": "quiet",
        "low": "quiet",
        "normal": "balanced",
        "standard": "balanced",
        "max": "full",
        "full_speed": "full",
        "turbo": "performance",
        "high": "performance",
    }
    clean_prof = alias_map.get(clean_prof, clean_prof)
    valid = {"auto", "quiet", "balanced", "performance", "full", "manual"}
    if clean_prof not in valid:
        return {
            "tool": "set_fan_profile",
            "status": "error",
            "error": f"Unsupported fan profile '{profile}'. Valid profiles: auto, quiet, balanced, performance, full.",
        }

    cfg = read_json(FAN_STATE_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    prev_profile = cfg.get("profile", "auto")
    cfg["profile"] = clean_prof
    if zero_rpm_enabled is not None:
        cfg["zero_rpm_enabled"] = bool(zero_rpm_enabled)

    if not test_mode():
        atomic_write_json(FAN_STATE_FILE, cfg)

    return {
        "tool": "set_fan_profile",
        "status": "ok",
        "previous_profile": prev_profile,
        "new_profile": clean_prof,
        "zero_rpm_enabled": bool(cfg.get("zero_rpm_enabled", False)),
        "note": "Fan profile updated. CPU fan (pwm3) remains continuously active per thermal safety invariant.",
    }


def tool_list_docker_containers(limit: int = 40) -> dict[str, Any]:
    """Lists Docker containers on the NAS with state, image, uptime, and identifies longest-running container."""
    if test_mode():
        return {
            "tool": "list_docker_containers",
            "status": "ok",
            "total": 3,
            "running": 3,
            "stopped": 0,
            "longest_running": {
                "name": "immich_server",
                "status": "Up 2 days",
                "uptime": "Up 2 days",
                "created": 1728800000,
                "image": "ghcr.io/immich-app/immich-server:release",
            },
            "containers": [
                {
                    "name": "kiboto",
                    "image": "ghcr.io/fr0styx/kiboto:latest",
                    "state": "running",
                    "status": "Up 4 hours",
                    "created": 1729000000,
                },
                {
                    "name": "sonarr",
                    "image": "lscr.io/linuxserver/sonarr:latest",
                    "state": "running",
                    "status": "Up 2 days",
                    "created": 1728900000,
                },
                {
                    "name": "immich_server",
                    "image": "ghcr.io/immich-app/immich-server:release",
                    "state": "running",
                    "status": "Up 2 days",
                    "created": 1728800000,
                },
            ],
        }

    containers: list[dict[str, Any]] = []
    try:
        from backend.hardware.docker_stats import read_docker_containers

        dock_list = read_docker_containers(force=True)
        if dock_list:
            for c in dock_list:
                containers.append(
                    {
                        "name": c.get("name", "unknown"),
                        "image": c.get("image", ""),
                        "state": c.get("state", "unknown"),
                        "status": c.get("status", ""),
                        "ports": c.get("ports", ""),
                        "created": c.get("created", 0),
                        "cpu_pct": c.get("cpu_pct", 0.0),
                        "mem_used": c.get("mem_used", 0),
                        "stack": c.get("stack", ""),
                    }
                )
    except Exception as e:
        logger.debug(f"[AIChatAgent] read_docker_containers error: {e}")

    running = [c for c in containers if c.get("state") == "running"]

    def _created_sort_key(item: dict[str, Any]) -> float:
        cval = item.get("created", 0)
        try:
            val = float(cval)
            return val if val > 0 else float("inf")
        except (ValueError, TypeError):
            return float("inf")

    running_sorted = sorted(running, key=_created_sort_key)
    longest_running_info = None
    if running_sorted:
        oldest = running_sorted[0]
        longest_running_info = {
            "name": oldest.get("name"),
            "status": oldest.get("status"),
            "uptime": oldest.get("status"),
            "created": oldest.get("created"),
            "image": oldest.get("image"),
        }

    running_cnt = len(running)
    # space per app: what was measured last (Apps measures it when asked), never measured for an answer
    from backend.services import app_storage

    space = app_storage.last()
    for c in containers:
        known = (space or {}).get("apps", {}).get(str(c.get("name")))
        if isinstance(known, dict):
            c["data_bytes"], c["program_bytes"] = known.get("data_bytes"), known.get("program_bytes")
    return {
        "tool": "list_docker_containers",
        "status": "ok",
        "total": len(containers),
        "running": running_cnt,
        "stopped": len(containers) - running_cnt,
        "longest_running": longest_running_info,
        "containers": containers[: max(1, min(int(limit or 40), 60))],
        "space_at": space.get("at") if space else None,
        "space_walked": bool(space.get("walked")) if space else False,
        "largest": [
            {"name": c["name"], "data_bytes": c["data_bytes"]}
            for c in sorted(containers, key=lambda c: -(c.get("data_bytes") or 0))[:5]
            if c.get("data_bytes")
        ],
    }


def tool_control_docker_container(
    container_name: str,
    action: str = "restart",
    principal: Any = None,
) -> dict[str, Any]:
    """Starts, stops, or restarts a specific Docker container with safety checks."""
    if not _core()._has_write_permission(
        principal,
        ("containers:write", "containers:manage", "docker:write", "docker:admin", "system:config", "storage:admin"),
    ):
        return {
            "tool": "control_docker_container",
            "status": "denied",
            "error": "Permission denied: containers:write or admin scope required to control containers.",
        }

    clean_name = re.sub(r"[^a-zA-Z0-9_.-]", "", str(container_name or "").strip())
    clean_action = str(action or "restart").strip().lower()
    if clean_action not in ("start", "stop", "restart"):
        return {"tool": "control_docker_container", "status": "error", "error": f"Invalid action '{action}'."}
    if not clean_name:
        return {"tool": "control_docker_container", "status": "error", "error": "Container name is required."}
    # Kiboto's own containers (its model servers kiboto-ai, kiboto-ollama, kiboto-ovms among them:
    # Kib stopped the one answering it, C3-9) are never stopped or restarted from the chat
    own = clean_name.lower() == "kiboto" or clean_name.lower().startswith("kiboto-")
    if (own or legacy_names.made_before(clean_name)) and clean_action in ("stop", "restart"):
        return {
            "tool": "control_docker_container",
            "status": "blocked",
            "error": f"Safety guard: Refusing to {clean_action} critical system container '{clean_name}' from inside AI assistant.",
        }

    if test_mode():
        return {
            "tool": "control_docker_container",
            "status": "ok",
            "container": clean_name,
            "action": clean_action,
            "message": f"Container '{clean_name}' {clean_action}ed successfully (test mode).",
        }

    try:
        from backend.hardware.docker_stats import container_action

        res = container_action(clean_name, clean_action)
        if res.get("success"):
            return {
                "tool": "control_docker_container",
                "status": "ok",
                "container": clean_name,
                "action": clean_action,
                "message": f"Container '{clean_name}' {clean_action}ed successfully.",
            }
        elif res.get("error") and res.get("error") != "Docker socket not available":
            logger.debug(f"[AIChatAgent] container_action failed: {res.get('error')}")
    except Exception as e:
        logger.debug(f"[AIChatAgent] container_action exception: {e}")

    # SEC-37: only through the Docker API proxy, never the docker command line
    return {
        "tool": "control_docker_container",
        "status": "error",
        "container": clean_name,
        "action": clean_action,
        "error": "The container could not be changed through Kiboto's Docker connection.",
    }


# The file or folder a question is about ("Ask Kib about this"); set per chat turn
FOCUS_PATH: contextvars.ContextVar[str | None] = contextvars.ContextVar("kiboto_chat_focus", default=None)


def _extract_folder_and_intent(query: str) -> tuple[str | None, str, str]:
    """
    Extracts a target folder path, remaining clean query, and retrieval mode (comprehensive vs targeted).
    """
    clean = str(query or "").strip()
    folder_path: str | None = None
    mode = "targeted"

    path_match = re.search(
        r"(?:in|from|under|for|inside|of|audit|summarize|index|scan|about)\s+(?:the\s+)?(?:folder|directory|dir|share|path)?\s*[:=]?\s*['\"]?(/mnt/[^\s'\"]+|/app/[^\s'\"]+|/homes/[^\s'\"]+|/[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)+)['\"]?",
        clean,
        re.IGNORECASE,
    )
    if not path_match:
        path_match = re.search(
            r"['\"]?(/mnt/[^\s'\"]+|/app/[^\s'\"]+|/homes/[^\s'\"]+|/[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)+)['\"]?",
            clean,
        )

    if path_match:
        folder_path = os.path.normpath(path_match.group(1)).replace("\\", "/")

    low = clean.lower()
    comprehensive_triggers = (
        "audit",
        "summarize",
        "summary",
        "overview",
        "review",
        "all files",
        "inventory",
        "everything in",
        "what is in",
        "whats in",
        "what's in",
        "list all",
        "examine",
        "compare all",
        "catalog",
        # the other interface languages (AI-22)
        "zusammenfass",
        "fasse ",
        "fass ",
        "überblick",
        "was steht",
        "résum",
        "aperçu",
        "qu'y a-t-il",
        "resum",
        "qué hay",
        "总结",
        "概括",
        "有什么",
    )
    if any(t in low for t in comprehensive_triggers):
        mode = "comprehensive"

    remaining_query = clean
    if folder_path:
        remaining_query = (
            re.sub(
                rf"(?:in|from|under|for|inside|of|audit|summarize)\s+(?:the\s+)?(?:folder|directory|dir|share|path)?\s*[:=]?\s*['\"]?{re.escape(folder_path)}['\"]?",
                "",
                remaining_query,
                flags=re.IGNORECASE,
            )
            .replace(folder_path, "")
            .strip()
        )

    return folder_path, remaining_query, mode


def _one_file(rag: Any, path: str | None) -> dict[str, Any]:
    """The focused file's own text from the index, or {} (AI-22)."""
    if not path or not hasattr(rag, "file_chunks"):
        return {}
    try:
        return rag.file_chunks(path) or {}
    except Exception:
        logger.debug("chat_nas_tools: file_chunks failed", exc_info=True)
        return {}


def _long_file_answer(
    rag: Any, path: str | None, one_file: dict[str, Any], question: str, mode: str
) -> tuple[str, list[dict[str, Any]], str] | None:
    """A whole-file question about a file too long to read at once, answered from the model's
    notes on each part (AI-22): (context, citations, grade). None when that doesn't apply or the
    model isn't there, so the first part is read as before."""
    if not (path and one_file.get("found") and not one_file.get("complete") and mode == "comprehensive"):
        return None
    from backend.services import file_map_reduce
    from backend.services.chat_llm_runtime import quiet_completion

    try:
        full = rag.file_chunks(path, max_chars=file_map_reduce.WINDOW_CHARS * 40) or {}
        cfg = rag.get_config() or {}
    except (OSError, ValueError, sqlite3.Error):
        logger.debug("chat_nas_tools: long file read failed", exc_info=True)
        return None
    model = str(cfg.get("active_model") or cfg.get("llm_model") or DEFAULT_CHAT_MODEL).strip()
    endpoint = str(cfg.get("llm_endpoint") or "").strip()
    parts = file_map_reduce.map_notes(
        one_file.get("name") or path,
        question,
        full.get("chunks") or [],
        lambda messages: quiet_completion(model, endpoint, messages),
    )
    if not parts:
        return None
    context, cites = file_map_reduce.context_and_citations(path, one_file, parts)
    return context, cites, "high"


_STRICT_VISUAL_WORDS = frozenset(
    {
        "photo",
        "photos",
        "picture",
        "pictures",
        "image",
        "images",
        "pool",
        "beach",
        "car",
        "sunset",
        "snow",
        "dog",
        "cat",
        "red",
        "blue",
        "green",
        "yellow",
        "black",
        "white",
        "silver",
    }
)


def _format_agg_citations(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert aggregated folder chunks into normalized citation entries."""
    return [
        {
            "file_id": c.get("file_id"),
            "name": c.get("name")
            or c.get("file_name")
            or os.path.basename(c.get("file_path", "") or c.get("path", "")),
            "path": c.get("path") or c.get("file_path"),
            "doc_title": c.get("doc_title") or c.get("title") or c.get("name") or c.get("file_name") or "",
            "breadcrumb": c.get("breadcrumb") or c.get("heading") or "",
            "excerpt": (c.get("chunk_text") or c.get("parent_text") or c.get("excerpt") or "")[:450],
            "full_parent_context": c.get("full_parent_context")
            or c.get("parent_text")
            or c.get("chunk_text")
            or c.get("excerpt")
            or "",
            "score": float(c.get("score") or c.get("mmr_score") or 0.9),
            "parent_chunk_id": c.get("parent_chunk_id"),
            "line_start": int(c.get("line_start", 1)),
            "line_end": int(c.get("line_end", 1)),
            "page": int(c.get("page") or 0),
            "doc_type": c.get("doc_type", "document"),
            "source_modality": c.get("source_modality", "document"),
        }
        for c in chunks
    ]


def _format_one_file_citations(one_file: dict[str, Any], target_folder: str | None) -> list[dict[str, Any]]:
    """Convert single-file chunks into normalized citation entries."""
    return [
        {
            "file_id": one_file["file_id"],
            "name": one_file["name"],
            "path": target_folder,
            "doc_title": one_file.get("title") or one_file["name"],
            "breadcrumb": c.get("heading") or "",
            "excerpt": c["text"][:450],
            "full_parent_context": c["text"],
            "score": 1.0,
            "parent_chunk_id": c["chunk_id"],
            "line_start": int(c.get("line_start") or 1),
            "line_end": int(c.get("line_end") or 1),
            "page": int(c.get("page") or 0),
            "doc_type": one_file.get("doc_type", "document"),
            "source_modality": "document",
        }
        for c in one_file["chunks"]
    ]


def _apply_strict_relevance_filter(
    *,
    query: str,
    target_folder: str | None,
    neural_scores: bool,
    raw_citations: list[dict[str, Any]],
    raw_photos: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filter citations and photos when strict_relevance is enabled."""
    if neural_scores and not target_folder:
        return (
            [c for c in raw_citations if float(c.get("score") or 0.0) >= _core().STRICT_NEURAL_SCORE],
            raw_photos,
        )
    q_norm = re.sub(r"(\w)['’]s\b", r"\1s", str(query or "").lower())
    q_tokens = [t for t in re.findall(r"\w+", q_norm) if t not in _core()._CHAT_STOPWORDS and len(t) >= 3]
    if q_tokens and not target_folder:
        primary_tok = max(q_tokens, key=len)
        filtered: list[dict[str, Any]] = []
        for c in raw_citations:
            hay = f"{c.get('name', '')} {c.get('breadcrumb', '')} {c.get('excerpt', '')}".lower()
            matched = sum(1 for t in q_tokens if re.search(rf"\b{re.escape(t)}", hay))
            has_primary = bool(re.search(rf"\b{re.escape(primary_tok)}", hay))
            min_req = len(q_tokens) if len(q_tokens) <= 2 else max(2, int(len(q_tokens) * 0.65))
            if matched >= min_req and has_primary and float(c.get("score") or 0.0) >= 0.25:
                filtered.append(c)
        raw_citations = filtered
    if not any(w in q_norm.split() for w in _STRICT_VISUAL_WORDS):
        raw_photos = []
    return raw_citations, raw_photos


def _notes_citations_for_query(query: str, principal: Any, limit: int = 4) -> list[dict[str, Any]]:
    """Returns privacy-filtered Notes citations for Kib AI grounding.

    Strictly requires a real signed-in person session (no helpers/API keys), excludes guests and
    auditors, and only queries plain active `personal` + `household` notes (never locked notebooks).
    """
    q = str(query or "").strip()
    if not q or principal is None:
        return []
    from backend import helper_access
    from backend.auth import NON_SESSION_FLAGS, AuthenticatedPrincipal, is_person_session
    from backend.services import notes_store

    if isinstance(principal, (AuthenticatedPrincipal, dict)):
        if not is_person_session(principal):
            return []
    else:
        raw = getattr(principal, "raw_data", None)
        if isinstance(raw, dict):
            if not is_person_session(raw):
                return []
        elif any(getattr(principal, f, False) for f in NON_SESSION_FLAGS):
            return []
    if helper_access.is_helper(principal):
        return []
    role = str(getattr(principal, "role_id", "") or "").strip().lower()
    if role in ("guest", "auditor"):
        return []
    uid = str(getattr(principal, "user_id", "") or "").strip()
    if not uid:
        return []
    hits = notes_store.notes_for_rag(uid, query=q, limit=limit, include_household=True, role=role)
    citations: list[dict[str, Any]] = []
    for idx, note in enumerate(hits):
        title = str(note.get("title") or "").strip() or "Untitled note"
        nb = str(note.get("notebook") or "").strip()
        body = str(note.get("body") or "")
        excerpt = str(note.get("excerpt") or "") or body[:240]
        citations.append(
            {
                "source_type": "note",
                "doc_type": "note",
                "source_modality": "note",
                "note_id": note["id"],
                "scope": note.get("scope", "personal"),
                "doc_title": title,
                "name": title,
                "path": f"notes://{note['id']}",
                "breadcrumb": f"Notes › {nb}" if nb else "Notes",
                "excerpt": excerpt,
                "chunk_text": body[:2000],
                "score": max(0.65, round(0.78 - 0.03 * idx, 3)),
                "line_start": 1,
                "line_end": max(1, body.count("\n") + 1),
            }
        )
    return citations


def _append_note_citations(raw_citations: list[dict[str, Any]], query: str, principal: Any) -> None:
    note_hits = _notes_citations_for_query(query, principal, limit=4)
    if not note_hits:
        return
    seen_paths = {str(c.get("path") or "") for c in raw_citations}
    for nh in note_hits:
        if nh["path"] not in seen_paths:
            raw_citations.append(nh)
            seen_paths.add(nh["path"])


def _focus_refused(target_folder: str, principal: Any) -> bool:
    """The person may not read the folder or file a question is about; a file their age limit hides
    (or its subtitles) is not read to them either (FM-20)."""
    from backend.services import index_age_limit
    from backend.services.path_access import user_can_access_path

    if principal is None:
        return False
    if not user_can_access_path(target_folder, principal):
        return True
    age_ok = index_age_limit.check_for(principal)
    return age_ok is not None and not age_ok(target_folder)


def tool_search_nas_knowledge(
    query: str,
    principal: Any = None,
    strict_relevance: bool = False,
    folder_path: str | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """
    Queries the local NVMe RAG index for matching documents, recipes, and photos,
    or aggregates context across whatever folder (0 disk wakeups).
    """
    rag = _core().get_rag_engine()

    extracted_folder, clean_q, extracted_mode = _extract_folder_and_intent(query)
    target_folder = (folder_path or FOCUS_PATH.get() or extracted_folder or "").strip() or None
    effective_mode = mode or extracted_mode or "targeted"
    effective_query = (clean_q if (clean_q and len(clean_q) >= 2) else query).strip()

    if target_folder:
        if _focus_refused(target_folder, principal):
            return {
                "tool": "search_nas_knowledge",
                "status": "denied",
                "query": query,
                "folder_path": target_folder,
                "error": f"Permission denied: Access to '{target_folder}' is not permitted for current user.",
                "citations_count": 0,
                "citations": [],
                "photos_count": 0,
                "photos": [],
                "grounding_confidence_score": 0,
                "crag_grade": "low",
            }

    folder_manifest = None
    context_text = ""
    grounding_score: int | None = None
    crag_grade = "unrated"
    raw_citations: list[dict[str, Any]] = []
    raw_photos: list[dict[str, Any]] = []
    answer_summary = ""
    structured_card = None

    # AI-22: a question about one file is answered from that file's own text, in any language,
    # whenever it fits; only long files fall back to a targeted search inside the file.
    one_file = _one_file(rag, target_folder)
    long_file = _long_file_answer(rag, target_folder, one_file, effective_query, effective_mode)
    if long_file:
        context_text, raw_citations, crag_grade = long_file
    elif (
        one_file.get("found")
        and one_file.get("chunks")
        and (one_file.get("complete") or effective_mode == "comprehensive")
    ):
        context_text = "\n\n".join(c["text"] for c in one_file["chunks"])
        crag_grade = "high"
        raw_citations = _format_one_file_citations(one_file, target_folder)
    elif target_folder and effective_mode == "comprehensive":
        agg_res = rag.aggregate_folder_context(
            folder_path=target_folder,
            query=effective_query,
            mode="comprehensive",
            max_tokens=4000,
            principal=principal,
        )
        folder_manifest = agg_res.get("manifest")
        context_text = agg_res.get("context_text", "")
        answer_summary = agg_res.get("summary", "")
        grounding_score = _grounding_or_none(agg_res.get("grounding_confidence_score"))
        crag_grade = str(agg_res.get("crag_grade") or "high")
        raw_citations = _format_agg_citations(agg_res.get("chunks", []))
    else:
        from backend.services import rag_tags

        # "my bills from 2024": the question's kind and year become filters (AI-36); with nothing
        # tagged so, the search runs again without them
        want = rag_tags.tags_in_question(effective_query)
        ask_res = rag.ask(
            query=effective_query,
            scope="all",
            path_prefix=target_folder,
            top_k=6,
            principal=principal,
            tags=want or None,
        )
        if want and not (ask_res.get("citations") or ask_res.get("photos")):
            ask_res = rag.ask(
                query=effective_query, scope="all", path_prefix=target_folder, top_k=6, principal=principal
            )
        raw_citations = list(ask_res.get("citations") or [])
        raw_photos = list(ask_res.get("photos") or [])
        answer_summary = ask_res.get("answer") or ""
        structured_card = ask_res.get("structured_card")
        folder_manifest = ask_res.get("folder_manifest")
        grounding_score = _grounding_or_none(ask_res.get("grounding_confidence_score"))
        crag_grade = str(ask_res.get("crag_grade") or "high")

        if target_folder and not folder_manifest:
            folder_manifest = rag.get_folder_manifest(target_folder, principal)
        if not target_folder:
            _append_note_citations(raw_citations, effective_query, principal)

    neural_scores = not similarity_profile(rag.get_config().get("embedding_model"))["strict_terms"]
    if strict_relevance:
        raw_citations, raw_photos = _apply_strict_relevance_filter(
            query=query,
            target_folder=target_folder,
            neural_scores=neural_scores,
            raw_citations=raw_citations,
            raw_photos=raw_photos,
        )

    if strict_relevance and not raw_citations and not raw_photos and not target_folder:
        answer_summary = ""

    return {
        "tool": "search_nas_knowledge",
        "status": "ok",
        "query": query,
        "folder_path": target_folder,
        "mode": effective_mode,
        "answer_summary": answer_summary,
        "citations_count": len(raw_citations),
        "citations": raw_citations[:6],
        "photos_count": len(raw_photos),
        "photos": [
            {
                "file_id": p.get("file_id"),
                "name": p.get("name"),
                "path": p.get("path"),
                "thumbnail_url": p.get("thumbnail_url"),
                "scene_tags": p.get("scene_tags", []),
                "colors": p.get("object_colors") or p.get("dominant_colors") or [],
                # what the picture shows, when and where it was taken (AI-24)
                "caption": p.get("caption"),
                "taken": p.get("taken"),
                "place": p.get("place"),
            }
            for p in raw_photos[:6]
        ],
        "folder_manifest": folder_manifest,
        "grounding_confidence_score": grounding_score,
        "crag_grade": crag_grade,
        "context_text": context_text,
        "structured_card": structured_card if raw_citations else None,
    }


def tool_trigger_ai_sync(action: str = "start", principal: Any = None) -> dict[str, Any]:
    """Starts, pauses, or resumes standby-safe AI indexing across watched NAS folders."""
    if not _core()._has_write_permission(
        principal,
        ("shares:user_write", "storage:write", "storage:admin", "system:config"),
    ):
        return {
            "tool": "trigger_ai_sync",
            "status": "denied",
            "error": "Permission denied: storage:write or admin scope required to control AI indexing.",
        }
    rag = _core().get_rag_engine()
    act = str(action or "start").strip().lower()
    if act == "pause":
        res = rag.pause_sync()
    elif act == "resume":
        res = rag.resume_sync()
    elif act == "stop":
        res = rag.stop_sync()
    else:
        cfg = rag.get_config()
        watched = cfg.get("watched_paths") or []
        if not watched:  # no folder is chosen: nothing to read, never the whole pool (SET-04)
            res = {"status": "nothing_to_read", "message": "Kib has no folder to read. Choose one in Settings."}
        elif test_mode():
            res = {"status": "started", "watched_paths": watched, "respect_standby": True}
        else:
            res = rag.start_background_sync(paths=watched, recursive=True, respect_standby=True)
    return {
        "tool": "trigger_ai_sync",
        "status": "ok",
        "action": act,
        "result": res,
    }


def _eval_ast_math(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_math(node.body)
    elif isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float)):
            return float(node.value)
        raise ValueError(f"Non-numeric constant: {node.value}")
    elif isinstance(node, ast.BinOp):
        left = _eval_ast_math(node.left)
        right = _eval_ast_math(node.right)
        op_type = type(node.op)
        if op_type in _core()._SAFE_OPERATORS:
            if op_type in (ast.Div, ast.FloorDiv, ast.Mod) and right == 0:
                raise ZeroDivisionError("Division by zero")
            if op_type == ast.Pow and (right > 1000 or left > 10000):
                raise ValueError("Exponent too large")
            return _core()._SAFE_OPERATORS[op_type](left, right)
        raise ValueError(f"Unsupported binary operator: {op_type}")
    elif isinstance(node, ast.UnaryOp):
        operand = _eval_ast_math(node.operand)
        op_type = type(node.op)
        if op_type in _core()._SAFE_OPERATORS:
            return _core()._SAFE_OPERATORS[op_type](operand)
        raise ValueError(f"Unsupported unary operator: {op_type}")
    elif isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id in _core()._SAFE_FUNCTIONS:
            fn = _core()._SAFE_FUNCTIONS[node.func.id]
            args = [_eval_ast_math(arg) for arg in node.args]
            return fn(*args)
        raise ValueError("Unsupported function call")
    elif isinstance(node, ast.Name):
        if node.id in _core()._SAFE_FUNCTIONS and isinstance(_core()._SAFE_FUNCTIONS[node.id], (int, float)):
            return float(_core()._SAFE_FUNCTIONS[node.id])
        raise ValueError(f"Unknown variable: {node.id}")
    else:
        raise ValueError(f"Unsupported syntax: {type(node).__name__}")


def tool_calculate(expression: str) -> dict[str, Any]:
    """
    Safely evaluates a mathematical expression, arithmetic operation, percentage,
    or NAS capacity/transfer calculation using AST parsing (no eval/exec).
    """
    raw_expr = str(expression or "").strip()
    if not raw_expr:
        return {"tool": "calculate", "status": "error", "error": "Empty expression"}

    clean_expr = raw_expr.strip().rstrip("?.! ")
    # Clean natural language prefixes: 'whats 67+20', 'what is 67+20', 'calculate 15 * 8'
    clean_expr = re.sub(
        r"^(?:what(?:'s|s|\s+is)?|calculate|compute|solve|how\s+much\s+is|evaluate|can\s+you\s+calculate|please\s+calculate)\s+",
        "",
        clean_expr,
        flags=re.IGNORECASE,
    ).strip()

    # 1. Percentage check: e.g. "15% of 80" or "15 % * 80"
    pct_match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:of|\*)\s*(\d+(?:\.\d+)?)", clean_expr, flags=re.IGNORECASE)
    if pct_match:
        pct_val = float(pct_match.group(1))
        base_val = float(pct_match.group(2))
        res = (pct_val / 100.0) * base_val
        formatted = f"{int(res)}" if res.is_integer() else f"{res:.4g}"
        expr_str = f"{pct_val:g}% of {base_val:g}"
        return {
            "tool": "calculate",
            "status": "ok",
            "expression": expr_str,
            "result": int(res) if res.is_integer() else res,
            "formatted": formatted,
            "summary": f"{expr_str} = {formatted}",
        }

    # 2. TB to TiB conversion check: e.g. "16 TB to TiB" or "16TB in TiB"
    tb_match = re.search(r"(\d+(?:\.\d+)?)\s*tb\s*(?:to\s*tib|in\s*tib)?", clean_expr, flags=re.IGNORECASE)
    if tb_match and ("tib" in clean_expr.lower() or "usable" in clean_expr.lower()):
        tb_val = float(tb_match.group(1))
        tib_val = tb_val * (10**12 / 2**40)
        formatted = f"{tib_val:.2f} TiB"
        expr_str = f"{tb_val:g} TB to TiB"
        return {
            "tool": "calculate",
            "status": "ok",
            "expression": expr_str,
            "result": round(tib_val, 4),
            "formatted": formatted,
            "summary": f"{expr_str} = {formatted}",
        }

    # Normalize mathematical symbols: 'x' -> '*', '÷' -> '/', '^' -> '**'
    norm_expr = clean_expr.replace("x", "*").replace("X", "*").replace("÷", "/").replace("^", "**")
    norm_expr = re.sub(r"\s+", " ", norm_expr)

    try:
        parsed_ast = ast.parse(norm_expr, mode="eval")
        num_res = _eval_ast_math(parsed_ast)
        res_val = int(num_res) if (isinstance(num_res, float) and num_res.is_integer()) else round(num_res, 6)
        formatted = f"{res_val:g}" if isinstance(res_val, (int, float)) else str(res_val)
        display_expr = clean_expr
        return {
            "tool": "calculate",
            "status": "ok",
            "expression": display_expr,
            "result": res_val,
            "formatted": formatted,
            "summary": f"{display_expr} = {formatted}",
        }
    except Exception as e:
        return {
            "tool": "calculate",
            "status": "error",
            "expression": clean_expr,
            "error": str(e),
            "summary": f"Could not calculate '{clean_expr}': {e}",
        }


def tool_get_storage_status() -> dict[str, Any]:
    """Reads live NAS storage pools, filesystem types, capacity, and pool health without waking sleeping HDDs."""
    try:
        from backend.hardware.pal_storage import get_storage_platform

        plat = get_storage_platform()
        pools = plat.list_pools()
        total_b = sum(p.total_bytes or 0 for p in pools)
        used_b = sum(p.used_bytes or 0 for p in pools)
        free_b = max(0, total_b - used_b)
        total_tib = round(total_b / (1024**4), 2)
        used_tib = round(used_b / (1024**4), 2)
        free_tib = round(free_b / (1024**4), 2)
        pools_summary = [
            {
                "id": p.id,
                "name": p.name,
                "fs_type": p.fs_type,
                "health": getattr(p, "status", getattr(p, "health", "HEALTHY")),
                "status": getattr(p, "status", "HEALTHY"),
                "total_tib": round((p.total_bytes or 0) / (1024**4), 2),
                "free_tib": round(getattr(p, "free_bytes", (p.total_bytes or 0) - (p.used_bytes or 0)) / (1024**4), 2),
                "used_pct": getattr(p, "used_pct", 0.0),
                # the same in GB, and the type under its older name: the answer written without a
                # model reads these, and showed 0.0 GB for every pool while they were missing
                "type": p.fs_type,
                "total_gb": round((p.total_bytes or 0) / (1024**3), 1),
                "used_gb": round((p.used_bytes or 0) / (1024**3), 1),
                "free_gb": round(getattr(p, "free_bytes", (p.total_bytes or 0) - (p.used_bytes or 0)) / (1024**3), 1),
            }
            for p in pools
        ]
        damaged = _damaged_files()
        summary = f"{len(pools)} pool(s): {free_tib} TiB free / {total_tib} TiB total"
        if damaged:
            summary += f"; damaged files in {', '.join(str(d['pool']) for d in damaged)}"
        return {
            "tool": "get_storage_status",
            "status": "ok",
            "pools": pools_summary,
            "pool_count": len(pools),
            "total_tib": total_tib,
            "used_tib": used_tib,
            "free_tib": free_tib,
            "damaged_files": damaged,
            "zero_disk_wakeups": True,
            "summary": summary,
        }
    except Exception as e:
        return {
            "tool": "get_storage_status",
            "status": "error",
            "error": str(e),
            "zero_disk_wakeups": True,
            "summary": f"Storage status unavailable: {e}",
        }


def tool_get_network_status() -> dict[str, Any]:
    """Reads host network interfaces, active IP addresses, link negotiation speeds, gateway, and DNS servers."""
    try:
        from backend.hardware.network import get_network_topology, read_ip

        topo = get_network_topology()
        ip_addr = read_ip()
        # The reading keeps its ports under physical_interfaces and the gateway and DNS under
        # summary. This tool once read names the reading never had, and answered with nothing.
        sent = topo.get("summary")
        seen: dict[str, Any] = sent if isinstance(sent, dict) else {}
        ifaces = topo.get("physical_interfaces") or topo.get("interfaces") or []
        active_ifaces = [
            {
                "name": iface.get("name"),
                "ip": iface.get("ip"),
                "speed": iface.get("speed_human") or iface.get("speed_label") or iface.get("speed"),
                "state": iface.get("state"),
                "is_up": iface.get("is_up"),
                "part_of": iface.get("master") or None,
            }
            for iface in ifaces
            if iface.get("is_up")
        ]
        gateway = seen.get("default_gateway") or topo.get("gateway")
        main_speed = seen.get("max_speed") or (active_ifaces[0].get("speed") if active_ifaces else None) or "Unknown"
        summary = f"IP: {ip_addr or 'unknown'} ({len(active_ifaces)} active link(s), max {main_speed})"
        return {
            "tool": "get_network_status",
            "status": "ok",
            "hostname": topo.get("hostname") or _nas_name(),
            "ip_address": ip_addr or seen.get("primary_ip"),
            "gateway": gateway,
            "default_gateway": gateway,
            "dns_servers": list(seen.get("dns_servers") or topo.get("dns_servers") or []),
            "primary_interface": seen.get("primary_interface"),
            "interfaces": active_ifaces,
            "active_interfaces": active_ifaces,
            "interface_count": len(active_ifaces),
            "summary": summary,
        }
    except Exception as e:
        return {
            "tool": "get_network_status",
            "status": "error",
            "error": str(e),
            "summary": f"Network status unavailable: {e}",
        }
