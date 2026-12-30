"""
Kiboto - Smart Media, Multi-Modal Local RAG & Visual Search API Router
Exposes hardware-accelerated (NPU -> GPU -> CPU) document/recipe RAG,
12-color perceptual + scene photo search, spindown-safe incremental indexing,
cached NVMe WebP thumbnails, and FileBot-style automated media organizing.
"""

import asyncio
import hashlib
import io
import ipaddress
import json
import logging
import os
import threading
import time
import urllib.parse
from collections import OrderedDict
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from backend.ai_defaults import DEFAULT_CHAT_MODEL
from backend.ignored_errors import ignored

logger = logging.getLogger(__name__)

from backend.api.system import check_user_path_access
from backend.auth import KIB_MANAGE, AuthenticatedPrincipal, get_current_principal, require_scope
from backend.config import ALLOWED_BROWSE_ROOTS, POOL_PATH
from backend.confirmations import confirm_or_raise, require_confirmation
from backend.fsutil import resolve_within
from backend.rate_limit import rate_limit
from backend.services import ai_access, media_folders
from backend.services.ai_access import require_ai_access, require_ai_search
from backend.services.ai_chat_agent import (
    AVAILABLE_NAS_TOOLS,
    build_llm_execution_telemetry,
    resolve_model_runtime_accelerator,
    run_agentic_chat,
    stream_agentic_chat,
)
from backend.services.media_engine import (
    get_media_engine,
    is_embedding_only_model,
    pull_huggingface_model,
    search_huggingface_models,
)
from backend.services.media_organizer import apply_organize, preview_organize
from backend.services.rag_engine import (
    get_rag_engine,
    get_running_disks_list,
    get_sleeping_disks_list,
    is_backing_disk_in_standby,
)
from backend.settings import test_mode
from backend.state import Z_STATE

router = APIRouter(tags=["Smart Media & AI RAG Engine"])


def _validate_media_path(path: str, principal: AuthenticatedPrincipal | None, must_exist: bool = True) -> str:
    path = str(path or "").strip()
    if not path or "\x00" in path:
        raise HTTPException(status_code=400, detail="Invalid path")
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    if ".." in parts:
        raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
    norm = os.path.normpath(os.path.abspath(path))
    if not must_exist and is_backing_disk_in_standby(norm):
        parent_dir = os.path.dirname(norm)
        if os.path.exists(parent_dir):
            real_parent = resolve_within(parent_dir, ALLOWED_BROWSE_ROOTS)
            if real_parent is None:
                raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
            norm = os.path.join(real_parent, os.path.basename(norm))
        else:
            in_allowed = False
            for root in ALLOWED_BROWSE_ROOTS:
                if not root:
                    continue
                r_norm = os.path.normpath(os.path.abspath(root))
                if norm == r_norm or norm.startswith(r_norm + os.sep):
                    in_allowed = True
                    break
            if not in_allowed:
                raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
        check_user_path_access(norm, principal)
        return norm
    real = resolve_within(path, ALLOWED_BROWSE_ROOTS)
    if real is None:
        raise HTTPException(status_code=403, detail="Path is outside the allowed storage folders.")
    if must_exist and not os.path.exists(real):
        raise HTTPException(status_code=404, detail="Path does not exist.")
    check_user_path_access(real, principal)
    return real


validate_media_path = _validate_media_path  # shared with the photo import (NFEAT-3)


class MediaScanRequest(BaseModel):
    media_path: str | None = Field(default="/mnt/storage/media", max_length=512)


class RagIndexSyncRequest(BaseModel):
    path: str | None = Field(default=None, max_length=512)
    media_path: str | None = Field(default=None, max_length=512)
    paths: list[str] | None = None
    recursive: bool = True
    respect_standby: bool = True
    force_wake: bool = False
    background: bool = False
    max_files: int = Field(default=100000, ge=0, le=500000)


class RagSyncControlRequest(BaseModel):
    action: str = Field(..., pattern="^(pause|resume|stop|status|flush|clear)$")


class RagWatchedFoldersRequest(BaseModel):
    action: str = Field(default="set", pattern="^(add|remove|set|apps)$")
    target: str = Field(default="watched", pattern="^(watched|excluded)$")
    path: str | None = Field(default=None, max_length=512)
    paths: list[str] | None = None
    # which app shows the folder (one list for Photos and Videos): with "add" or "apps"
    apps: str | None = Field(default=None, pattern="^(both|photos|videos)$")


class MultimodalSearchRequest(BaseModel):
    query: str = Field(default="", max_length=500)
    q: str | None = Field(default=None, max_length=500)
    mode: str = Field(default="all", max_length=32)
    modality: str | None = Field(default=None, max_length=32)
    file_type: str | None = Field(default=None, max_length=32)
    match_tab: str = Field(default="semantic", max_length=32)
    sort_by: str = Field(default="relevance", max_length=32)
    colors: list[str] | None = None
    color: str | None = Field(default=None, max_length=64)
    scenes: list[str] | None = None
    scene: str | None = Field(default=None, max_length=64)
    path_prefix: str | None = Field(default=None, max_length=512)
    limit: int = Field(default=24, ge=1, le=100)
    tags: list[str] | None = Field(default=None, max_length=6)  # auto-tag filters (B8)
    taken: str | None = Field(default=None, max_length=7)  # photos from "2023" or "2023-06" (AI-24)
    place: str | None = Field(default=None, max_length=120)  # photos taken there (AI-24)


class RagAskRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    scope: str = Field(default="all", max_length=32)
    path_prefix: str | None = Field(default=None, max_length=512)
    top_k: int = Field(default=5, ge=1, le=12)
    limit: int | None = Field(default=None, ge=1, le=20)


class RagConfigUpdateRequest(BaseModel):
    enabled: bool | None = None
    scope_mode: str | None = None
    respect_standby: bool | None = None
    auto_learn_on_spinup: bool | None = None
    compute_preference: str | None = None
    watched_paths: list[str] | None = None
    excluded_paths: list[str] | None = None
    schedule_enabled: bool | None = None
    schedule_start: str | None = None
    schedule_end: str | None = None
    active_model: str | None = None
    embedding_model: str | None = None
    embedding_dim: int | None = None
    embedding_provider: str | None = None
    llm_endpoint: str | None = None
    llm_model: str | None = None
    llm_fallback_model: str | None = Field(default=None, max_length=128)
    idle_unload_minutes: int | None = None
    conversation_retention_days: int | None = Field(default=None, ge=0, le=3650)
    vision_captions: str | None = Field(default=None, pattern="^(auto|off)$")
    caption_language: str | None = Field(default=None, pattern="^(auto|en|de|fr|es|zh)$")  # AI-13
    vision_model: str | None = Field(default=None, max_length=128)
    embedding_host: str | None = Field(default=None, max_length=512)
    rerank_endpoint: str | None = Field(default=None, max_length=512)
    rerank_model: str | None = Field(default=None, max_length=128)
    rerank_top_n: int | None = Field(default=None, ge=2, le=100)
    transcribe_endpoint: str | None = Field(default=None, max_length=512)  # COMP-03
    transcribe_model: str | None = Field(default=None, max_length=128)
    transcribe_video: bool | None = None
    transcribe_audio: bool | None = None  # voice memos to text (Kib's settings, kibcv-a)
    transcribe_max_minutes: int | None = Field(default=None, ge=1, le=600)
    photo_vector_host: str | None = Field(default=None, max_length=512)  # B14: photo search by meaning
    photo_vector_model: str | None = Field(default=None, max_length=128)
    # older index pictures made again upright at 512 px in the background (photo_thumb_redo)
    photo_thumb_redo: str | None = Field(default=None, pattern="^(on|off)$")


def _only_folders_kib_reads(paths: list[str], principal: Any, cfg: dict[str, Any]) -> None:
    """The list of folders is a limit (SET-04). Anyone who may write to a share could have Kib
    read any folder they can open, on the list or not, forgotten or not. A folder Kib was told to
    forget is refused for everyone; a folder outside the list only an administrator may add."""
    from backend.services.rag_engine_indexing import folder_inside

    for path in paths:
        forgotten = folder_inside(path, cfg.get("excluded_paths") or [])
        if forgotten:
            raise HTTPException(
                status_code=400,
                detail=f"Kib was told to forget {forgotten} and does not read it. Add the folder again first.",
            )
    if principal.is_system or principal.has_any_scope("storage:admin", "system:config"):
        return
    for path in paths:
        if not folder_inside(path, cfg.get("watched_paths") or []):
            raise HTTPException(
                status_code=403,
                detail="Kib reads only the folders chosen in its settings. An administrator can add this one.",
            )


def _unforget(rag: Any, cfg: dict[str, Any], path: str) -> str:
    """Adding a folder again that Kib was told to forget takes it off the forgotten list, so the
    two lists never disagree (the folder was read at once, skipped by the next pass, and wiped
    again by a watched parent). Inside a forgotten parent it is refused, naming the parent."""
    from backend.services.rag_engine_indexing import folder_inside

    excluded = [os.path.normpath(str(p)) for p in (cfg.get("excluded_paths") or []) if str(p).strip()]
    parent = folder_inside(path, [p for p in excluded if p != path])
    if parent:
        raise HTTPException(
            status_code=400,
            detail=f"Kib was told to forget {parent}, which holds this folder. Add {parent} again first.",
        )
    if path in excluded:
        rag.update_config({"excluded_paths": [p for p in excluded if p != path]})
    return path


def _checked_folder_list(paths: list[str], principal: Any) -> list[str]:
    """A folder list sent to the settings route: each one passes the same check as a folder
    added on the page (inside the storage folders, one the sender may open), once."""
    out: list[str] = []
    for raw in paths:
        if not str(raw or "").strip():
            continue
        vp = _validate_media_path(str(raw).strip(), principal, must_exist=False)
        if vp not in out:
            out.append(vp)
    return out


def _reading_without_the_sleep_check(http_request: Request, principal: Any, rag: Any, target: str) -> None:
    """Reading with the sleep check off walks sleeping drives, so it is a deliberate wake (SET-04):
    an administrator, and the same kind of confirmation. Nothing is asked where an administrator
    has already turned the check off in the settings; that was confirmed then."""
    if not rag.get_config().get("respect_standby", True):
        return
    if not principal.has_any_scope("storage:admin", "system:config", "*"):
        raise HTTPException(
            status_code=403, detail="Reading folders on sleeping drives needs an administrator. Nothing was read."
        )
    from backend.confirmations import confirm_or_raise

    confirm_or_raise(http_request, principal, "ai.read_sleeping", target)


class ModelSelectRequest(BaseModel):
    model: str | None = Field(default=None, max_length=256)
    model_id: str | None = Field(default=None, max_length=256)


class ModelRemoveRequest(BaseModel):
    model: str | None = Field(default=None, max_length=256)
    model_id: str | None = Field(default=None, max_length=256)


class HuggingFacePullRequest(BaseModel):
    repo_id: str = Field(..., min_length=1, max_length=256)
    # AI finding 18: adding a model to the list never makes it Kib's model unless asked
    activate: bool = False


class AiChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[dict[str, Any]] | None = None
    allow_web_search: bool = False  # web search and weather leave the NAS (AI-06)
    allow_nas_tools: bool = True
    model: str | None = Field(default=None, max_length=256)
    conversation_id: str | None = Field(default=None, max_length=64)
    # a chat that has no conversation yet: start one for it, so it is saved (SET-04)
    new_conversation: bool = False
    # "Ask Kib about this" in File Explorer: answer from this file or folder (missing feature 6)
    focus_path: str | None = Field(default=None, max_length=4096)
    # Optional @Scope focus chip ('files', 'notes', 'papers', 'calendar', 'contacts')
    scope: str | None = Field(default=None, pattern=r"^(files|notes|papers|calendar|contacts)$")
    # the web search text the person approved after Kib asked (status "web_query_confirm"); this
    # request is that same question again
    web_query: str | None = Field(default=None, max_length=300)


def _saved_history(req: "AiChatRequest", uid: str, read_history, append_message) -> list[dict[str, Any]]:
    """The saved conversation as history, and this question saved into it. A request that carries
    an approved web search repeats the question Kib asked about: it is saved already, and is not
    history of itself."""
    from backend.services.chat_web_confirm import drop_asked_turn

    history = read_history(req.conversation_id, uid, model_name=req.model)
    if req.web_query:
        return drop_asked_turn(history, req.message)
    append_message(req.conversation_id, uid, "user", req.message)
    return history


def _earlier_from_files(req: "AiChatRequest", uid: str) -> bool | None:
    """Whether the saved answer before this question drew on the person's files (None: no saved
    conversation, or it can't be read): a web search carrying its words asks first."""
    if not req.conversation_id:
        return None
    from backend.db_crypto import sqlite3
    from backend.services.ai_conversations_db import last_answer_from_files

    try:
        return last_answer_from_files(req.conversation_id, uid)
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        logger.warning("[AI Chat] Could not read the answer before this question", exc_info=True)
        return None


def _checked_focus(req: "AiChatRequest", principal: AuthenticatedPrincipal) -> str | None:
    """The file or folder the question is about, when the user may read it."""
    if not req.focus_path:
        return None
    from backend.fsutil import resolve_within
    from backend.services.path_access import ALLOWED_BROWSE_ROOTS, user_can_access_path

    target = resolve_within(req.focus_path, ALLOWED_BROWSE_ROOTS)
    if target is None or not user_can_access_path(target, principal):
        raise HTTPException(status_code=403, detail="You can't ask about that file.")
    return target


def _start_conversation_if_asked(req: "AiChatRequest", uid: str) -> None:
    """A chat typed without "+ New Chat" had no conversation, so it was never saved: the list said
    "No conversations yet" beside the exchange, and "Clear Chat" destroyed the only copy. The page
    now asks for one with new_conversation; the answer carries its id (SET-04). Callers that send
    neither (a widget, a script) are not given saved chats they did not ask for."""
    if req.conversation_id or not req.new_conversation:
        return
    import sqlite3

    try:
        from backend.services.ai_conversations_db import create_conversation

        req.conversation_id = create_conversation(uid, model=req.model or "")["id"]
    except (sqlite3.Error, OSError, RuntimeError) as e:
        logger.warning("[AI Chat] Could not start a conversation, the chat is not saved: %s", e)


class FavoriteToggleRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=512)


class MediaOrganizePreviewRequest(BaseModel):
    source_dir: str = Field(..., min_length=1)
    target_dir: str | None = None
    media_type: str = "auto"  # "auto", "tv", "movie"


class MediaOrganizeApplyRequest(BaseModel):
    items: list[dict[str, Any]] = Field(..., min_length=1)
    action: str = Field("move", pattern="^(move|copy)$")
    hardlink: bool = False


class FolderAuditRequest(BaseModel):
    folder_path: str = Field(..., min_length=1, max_length=1024)
    query: str | None = Field(default=None, max_length=1000)
    mode: str = Field("comprehensive", pattern="^(comprehensive|targeted)$")
    max_tokens: int = Field(default=4000, ge=500, le=16000)


@router.get("/media/status", dependencies=[Depends(require_scope("system:read", "shares:read", "storage:read"))])
@router.get("/ai/status", dependencies=[Depends(require_scope("system:read", "shares:read", "storage:read"))])
def get_media_status(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    engine = get_media_engine()
    status = engine.get_status(principal=principal)
    status["config"] = get_rag_engine().get_config()
    status["reindex_status"] = get_ai_reindex_status()
    return _status_for(principal, status)


# What everyone who may use Kib gets from the status: whether it is on and busy, and counts.
_STATUS_FOR_EVERYONE = (
    "status",
    "enabled",
    "kib_status",
    "is_gated",
    "gate_reason",
    "learning_results",  # already only the files the person may open
    "sync_state",
    "is_scanning",
    "is_paused",
    "indexed_count",
    "last_scan_timestamp",
    "categories",
    "reindex_status",
)
_PROGRESS_FOR_EVERYONE = ("state", "indexed_files", "skipped_unchanged", "deferred_standby", "errors")
_GUARD_FOR_EVERYONE = ("active", "respect_standby", "sleeping_disks_count", "running_disks_count")


def _status_for(principal: AuthenticatedPrincipal, status: dict[str, Any]) -> dict[str, Any]:
    """The status answer for the person who asks (SET-04). People who manage Kib get all of it.
    Everyone else got it too: every watched folder's name, the drives' names, the memory size, the
    whole settings (addresses of other servers, the household's shared favourites with other
    people's file paths) and the path being read. They now get what Ask Kib and AI search need."""
    if principal.is_system or principal.has_any_scope("system:config", "storage:admin"):
        return status
    cfg = status.get("config") or {}
    model = cfg.get("active_model") or cfg.get("llm_model") or ""
    out: dict[str, Any] = {k: status[k] for k in _STATUS_FOR_EVERYONE if k in status}
    out["active_model"] = model
    out["config"] = {"enabled": bool(cfg.get("enabled", True)), "active_model": model, "llm_model": model}
    progress = status.get("sync_progress") or {}
    out["sync_progress"] = {k: progress[k] for k in _PROGRESS_FOR_EVERYONE if k in progress}
    guard = status.get("standby_guard") or {}
    out["standby_guard"] = {k: guard[k] for k in _GUARD_FOR_EVERYONE if k in guard}
    if principal.has_any_scope("system:view", "hardware:read"):  # the rule of the stats route
        out["acceleration"] = out["hardware"] = status.get("acceleration")
    return out


@router.post("/media/scan", dependencies=[Depends(require_scope("system:config"))])
def trigger_media_scan(
    req: MediaScanRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    engine = get_media_engine()
    raw_target = req.media_path or "/mnt/storage/media"
    if raw_target == "/mnt/storage/media" and not os.path.exists(raw_target) and os.path.exists(POOL_PATH):
        raw_target = POOL_PATH
    validated_path = _validate_media_path(raw_target, principal, must_exist=True)
    try:
        return engine.trigger_scan(media_path=validated_path)
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


@router.post(
    "/media/index",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/index",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/index/sync",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def sync_rag_index(
    req: RagIndexSyncRequest,
    http_request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """
    Runs incremental, spindown-safe multi-modal indexing on the requested directory or watched folders.
    Respects `smartctl -n standby` / `Z_STATE.cached_smart_data` / Unraid `disks.ini` by default so sleeping HDDs are never woken.
    Supports synchronous or background execution with Pause/Resume/Stop controls.
    """
    if req.force_wake and not principal.has_any_scope("storage:admin", "system:config", "*"):
        raise HTTPException(status_code=403, detail="Forcing wake on sleeping disks requires storage:admin scope.")
    if req.force_wake:  # it wakes sleeping drives on purpose: the person confirms that first
        from backend.confirmations import confirm_or_raise

        confirm_or_raise(http_request, principal, "disk.wake", "indexing")

    rag = get_rag_engine()
    if not req.respect_standby and not req.force_wake:
        _reading_without_the_sleep_check(http_request, principal, rag, "indexing")
    raw_targets: list[str] = []
    if req.paths and len(req.paths) > 0:
        raw_targets = [str(p).strip() for p in req.paths if str(p).strip()]
    elif req.path or req.media_path:
        raw_targets = [str(req.path or req.media_path).strip()]
    else:
        cfg_watched = rag.get_config().get("watched_paths") or []
        raw_targets = [str(p).strip() for p in cfg_watched if str(p).strip()]
        if not raw_targets:
            # no folder is chosen: Kib reads nothing. It used to read the whole pool here (SET-04)
            raise HTTPException(status_code=400, detail="Kib has no folder to read. Choose a folder first.")

    validated_paths: list[str] = []
    for raw_t in raw_targets:
        t = raw_t
        if t == "/mnt/storage/media" and not os.path.exists(t) and os.path.exists(POOL_PATH):
            t = POOL_PATH
        vp = _validate_media_path(t, principal, must_exist=False)
        if vp not in validated_paths:
            validated_paths.append(vp)
    _only_folders_kib_reads(validated_paths, principal, rag.get_config())

    if req.background:
        res = rag.start_background_sync(
            paths=validated_paths,
            recursive=req.recursive,
            respect_standby=req.respect_standby,
            force_wake=req.force_wake,
            max_files=req.max_files,
        )
        res["acceleration"] = get_media_engine().get_status()["acceleration"]
        res["stats"] = rag.get_index_stats()
        return res

    if rag.get_sync_progress().get("can_stop"):
        # AI finding 22: one reading job at a time; a second run inside the request read the same
        # folders beside it and then said "Indexed N files"
        return {"status": "already_running", **rag.get_sync_progress(), "stats": rag.get_index_stats()}

    if len(validated_paths) == 1:
        res = await asyncio.to_thread(
            rag.index_directory,
            validated_paths[0],
            req.respect_standby,
            req.force_wake,
            req.max_files,
            req.recursive,
        )
    else:
        res = await asyncio.to_thread(
            rag.index_paths,
            validated_paths,
            req.respect_standby,
            req.force_wake,
            req.max_files,
            req.recursive,
        )
    res["indexed"] = res.get("indexed_files", 0)
    res["acceleration"] = get_media_engine().get_status()["acceleration"]
    res["stats"] = rag.get_index_stats()
    res["sync_progress"] = rag.get_sync_progress()
    return res


@router.post(
    "/media/index/control",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/index/control",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def control_rag_index(
    req: RagSyncControlRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Pause, resume, stop, query, or flush the active RAG & Visual Search indexing sync job."""
    rag = get_rag_engine()
    act = req.action.strip().lower()
    if act in ("flush", "clear"):
        confirm_or_raise(request, principal, "ai.index.flush")  # as the flush route (AI finding 28)
    if act == "pause":
        res = rag.pause_sync()
    elif act == "resume":
        res = rag.resume_sync()
    elif act == "stop":
        res = rag.stop_sync()
    elif act in ("flush", "clear"):
        res = rag.flush_index()
    else:
        res = {"status": "ok", "sync_state": rag.get_sync_progress().get("state", "idle")}
    res["sync_progress"] = rag.get_sync_progress()
    res["stats"] = rag.get_index_stats()
    return res


@router.post(
    "/media/index/flush",
    dependencies=[Depends(require_scope(KIB_MANAGE)), Depends(require_confirmation("ai.index.flush"))],
)
@router.post(
    "/ai/index/flush",
    dependencies=[Depends(require_scope(KIB_MANAGE)), Depends(require_confirmation("ai.index.flush"))],
)
async def flush_rag_index(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Flushes all indexed files, vector embeddings, chunks, and manifests from rag_index.db to start fresh.

    Confirmed on the server like forgetting one folder (AI finding 28): a script or a stale page cannot
    empty the index without the person agreeing."""
    rag = get_rag_engine()
    res = await asyncio.to_thread(rag.flush_index)
    res["acceleration"] = get_media_engine().get_status()["acceleration"]
    return res


class ForgetFolderRequest(BaseModel):
    path: str = Field(..., min_length=1, max_length=4096)


@router.post(
    "/ai/index/forget",
    dependencies=[
        Depends(require_scope(KIB_MANAGE)),
        Depends(require_confirmation("ai.index.forget")),
    ],
)
async def forget_rag_folder(
    req: ForgetFolderRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Deletes what the index learned from a folder and stops learning it (AI-20)."""
    path = _validate_media_path(req.path, principal, must_exist=False)
    try:
        return await asyncio.to_thread(get_rag_engine().forget_folder, path)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


def _not_a_cloud(path: str, list_key: str) -> None:
    """A cloud folder or server is never watched by Kib: it would be downloaded whole (ADR 0021)."""
    from backend.services.remote_guard import under_remotes

    if list_key == "watched_paths" and under_remotes(path):  # the folder of remotes itself too
        raise HTTPException(
            status_code=400, detail="Cloud folders can't be read by Kib: they would be downloaded whole."
        )


@router.get(
    "/media/folders",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.get(
    "/ai/folders",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def get_watched_folders() -> dict[str, Any]:
    """Returns configured watched/excluded RAG folders and discovered NAS shares with live disk standby state."""
    rag = get_rag_engine()
    cfg = rag.get_config()
    return {
        "status": "ok",
        "scope_mode": cfg.get("scope_mode", "include"),
        "watched_paths": cfg.get("watched_paths", []),
        "excluded_paths": cfg.get("excluded_paths", []),
        "folder_apps": media_folders.table(),  # a folder not named shows in Photos and Videos
        "available_folders": rag.discover_available_folders(),
        "sleeping_disks": get_sleeping_disks_list(),
        "running_disks": get_running_disks_list(),
    }


@router.post(
    "/media/folders",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/folders",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def update_watched_folders(
    req: RagWatchedFoldersRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Adds, removes, or sets watched or excluded folders/shares for Kib RAG."""
    rag = get_rag_engine()
    cfg = rag.get_config()
    list_key = "excluded_paths" if req.target == "excluded" else "watched_paths"
    current: list[str] = [os.path.normpath(str(p)) for p in (cfg.get(list_key) or []) if str(p).strip()]
    act = req.action.strip().lower()
    added_vp: str | None = None

    if act == "apps":
        target_norm = os.path.normpath(str(req.path or "").strip())
        if list_key != "watched_paths" or not req.apps or target_norm not in current:
            raise HTTPException(status_code=400, detail="Choose a folder on the list, and Photos, Videos or both.")
        media_folders.set_apps(target_norm, req.apps)
        return {"status": "ok", "watched_paths": current, "folder_apps": media_folders.table()}
    if act == "add":
        if not req.path or not str(req.path).strip():
            raise HTTPException(status_code=400, detail="Folder path is required for 'add'.")
        vp = _validate_media_path(req.path, principal, must_exist=False)
        _not_a_cloud(vp, list_key)
        if vp not in current:
            current.append(vp)
        added_vp = vp
        if list_key == "watched_paths":
            added_vp = _unforget(rag, cfg, vp)
            if req.apps:
                media_folders.set_apps(vp, req.apps)
    elif act == "remove":
        if not req.path or not str(req.path).strip():
            raise HTTPException(status_code=400, detail="Folder path is required for 'remove'.")
        target_norm = os.path.normpath(str(req.path).strip())
        current = [p for p in current if p != target_norm]
        rag.remove_deferred_path(target_norm)
        if list_key == "watched_paths":
            media_folders.forget(target_norm)
    elif act == "set":
        raw_list = req.paths if req.paths is not None else ([req.path] if req.path else [])
        validated_list: list[str] = []
        for p in raw_list:
            if not str(p).strip():
                continue
            vp = _validate_media_path(str(p).strip(), principal, must_exist=False)
            _not_a_cloud(vp, list_key)
            if vp not in validated_list:
                validated_list.append(vp)
        if list_key == "watched_paths":  # folders that leave the list lose their app tick (FM-22)
            for gone in sorted(set(current) - set(validated_list)):
                media_folders.forget(gone)
        current = validated_list  # an empty list is allowed: Kib then reads nothing

    updated_cfg = rag.update_config({list_key: current})

    if added_vp and list_key == "watched_paths":
        if is_backing_disk_in_standby(added_vp):
            rag.enqueue_deferred_path(added_vp, reason="disk_standby", priority=1)
        elif (
            not test_mode()  # ARC-29, NARC-6: nothing in the released image
            and updated_cfg.get("enabled", True)
            and updated_cfg.get("auto_learn_on_spinup", True)
            and rag.is_within_learning_schedule()[0]  # AI finding 28: outside the hours it waits for them
        ):
            rag.start_background_sync(
                paths=[added_vp],
                respect_standby=bool(updated_cfg.get("respect_standby", True)),
                force_wake=False,
            )

    return {
        "status": "ok",
        "scope_mode": updated_cfg.get("scope_mode", "include"),
        "watched_paths": updated_cfg.get("watched_paths", []),
        "excluded_paths": updated_cfg.get("excluded_paths", []),
        "folder_apps": media_folders.table(),
        "available_folders": rag.discover_available_folders(),
        "deferred_queue": rag.get_deferred_queue(),
        "sync_progress": rag.get_sync_progress(),
        "config": updated_cfg,
    }


@router.get(
    "/media/duplicates",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
async def get_duplicates(
    limit: int = Query(default=200, ge=1, le=1000),
    kind: Literal["photo", "file"] | None = None,
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Files kept more than once, photos that look the same included, that this person may open (AI-35).
    `kind=photo`: only photos that look the same (Photos' Look-alikes, D3), a page from `offset`,
    without the sets the person said are not look-alikes; each photo also says its pixel size,
    camera date, small picture and whether the person may move it, and each set the one to keep."""
    if kind == "photo":
        from backend.services import photo_alike

        return await asyncio.to_thread(photo_alike.page, get_rag_engine(), principal, offset, limit)
    return await asyncio.to_thread(get_rag_engine().duplicates, principal, limit, kind)


@router.get(
    "/media/models/recommendations",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.get(
    "/ai/models/recommendations",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def get_model_recommendations(
    sort_by: str = Query(default="date", max_length=32),
    min_year: int | None = Query(default=None),
) -> dict[str, Any]:
    """Returns hardware-aware LLM & Multi-Modal model recommendations based on onboard NPU, GPU, and RAM."""
    status = get_media_engine().get_status()
    accel = status["acceleration"]
    ram_gb = status["total_ram_gb"]
    rag_cfg = get_rag_engine().get_config()
    from backend.services.media_engine import build_llm_recommendations

    recs = build_llm_recommendations(
        accel=accel,
        ram_gb=ram_gb,
        active_model=rag_cfg.get("active_model") or DEFAULT_CHAT_MODEL,
        custom_models=rag_cfg.get("custom_hf_models", []),
        sort_by=sort_by,
        min_release_year=min_year,
    )
    # Say which catalog models are actually installed in the runtime (AI-03)
    try:
        from backend.services.model_installer import installed_models, is_installed

        inst = await asyncio.to_thread(installed_models)
        if inst.get("reachable"):
            for m in recs.get("models", []):
                tag = str(m.get("ollama_tag") or m.get("id") or "")
                m["installed"] = is_installed(tag, inst["models"])
        recs["runtime_reachable"] = bool(inst.get("reachable"))
    except Exception:
        ignored("backend.api.media.get_model_recommendations")
    return {
        "status": "ok",
        "acceleration": status["acceleration"],
        "llm_recommendations": recs,
    }


@router.post(
    "/media/models/select",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/models/select",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def select_recommended_model(req: ModelSelectRequest) -> dict[str, Any]:
    """Selects and applies an LLM / multi-modal model for Kib, returning any hardware fit warnings."""
    rag = get_rag_engine()
    model_tag = str(req.model or req.model_id or "").strip()
    if not model_tag:
        raise HTTPException(status_code=400, detail="Model identifier is required.")

    status = get_media_engine().get_status()
    recs = status["llm_recommendations"]
    selected_entry = next(
        (
            m
            for m in recs.get("models", [])
            if str(m.get("id", "")).lower() == model_tag.lower()
            or str(m.get("model_key", "")).lower() == model_tag.lower()
            or str(m.get("hf_repo", "")).lower() == model_tag.lower()
        ),
        None,
    )

    if is_embedding_only_model(model_tag) or (selected_entry and is_embedding_only_model(selected_entry)):
        updated_cfg = rag.update_config({"embedding_model": model_tag})
        current_active = updated_cfg.get("active_model") or DEFAULT_CHAT_MODEL
        return {
            "status": "ok",
            "active_model": current_active,
            "embedding_model": model_tag,
            "is_embedding": True,
            "fits_hardware": True,
            "hardware_warning": False,
            "warning_message": (
                f"'{model_tag}' is a dedicated vector embedding model. It has been activated as the embedding engine "
                f"for semantic search and RAG. Conversational chat remains '{current_active}'."
            ),
            "config": updated_cfg,
            "llm_recommendations": recs,
        }

    # a model picked by name is kept: speed tests no longer move it (AI decision 6)
    updated_cfg = rag.update_config({"active_model": model_tag, "llm_model": model_tag, "model_choice": "manual"})
    return {
        "status": "ok",
        "active_model": updated_cfg.get("active_model"),
        "fits_hardware": bool(selected_entry.get("fits_hardware", True)) if selected_entry else True,
        "hardware_warning": bool(selected_entry.get("hardware_warning", False)) if selected_entry else False,
        "warning_message": selected_entry.get("warning_message") if selected_entry else None,
        "config": updated_cfg,
        "llm_recommendations": recs,
    }


@router.get(
    "/media/models/huggingface/search",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.get(
    "/ai/models/huggingface/search",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def search_hf_release_models(
    q: str = Query(default="", max_length=200),
    limit: int = Query(default=12, ge=1, le=30),
    sort_by: str = Query(default="date", max_length=32),
    min_year: int | None = Query(default=None),
) -> dict[str, Any]:
    """Searches https://huggingface.co release models and evaluates hardware fit against NAS NPU/GPU/RAM."""
    return search_huggingface_models(query=q, limit=limit, sort_by=sort_by, min_release_year=min_year)


@router.post(
    "/media/models/huggingface/pull",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/models/huggingface/pull",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def pull_hf_release_model(req: HuggingFacePullRequest) -> dict[str, Any]:
    """Pulls/registers a release model from https://huggingface.co and flags hardware fit warnings."""
    try:
        return pull_huggingface_model(repo_id=req.repo_id, activate=req.activate)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


class ModelInstallRequest(BaseModel):
    model: str = Field(..., min_length=1, max_length=200)


@router.get("/ai/models/installed", dependencies=[Depends(require_scope(KIB_MANAGE))])
async def list_installed_models() -> dict[str, Any]:
    """Models the Ollama runtime has installed, and copies of one model under another name (AI-16)."""
    from backend.services.model_installer import installed_models

    return await asyncio.to_thread(installed_models)


class BenchmarkApplyRequest(BaseModel):
    tier: str = Field(..., pattern="^(auto|fast|balanced|best)$")


@router.get("/ai/models/benchmark", dependencies=[Depends(require_scope(KIB_MANAGE))])
def get_model_benchmark() -> dict[str, Any]:
    """Last benchmark results, the recommended tiers and a running job (D2)."""
    from backend.services import model_benchmark

    return model_benchmark.status()


@router.post("/ai/models/benchmark", dependencies=[Depends(require_scope(KIB_MANAGE))])
def start_model_benchmark() -> dict[str, Any]:
    from backend.services import model_benchmark

    return model_benchmark.start()


@router.post("/ai/models/benchmark/apply", dependencies=[Depends(require_scope(KIB_MANAGE))])
def apply_model_tier(req: BenchmarkApplyRequest) -> dict[str, Any]:
    """AI decision 6: Kib answers with Automatic (recommended), Fast, Balanced or Best. The choice is
    kept, so a later speed test moves it to the model that fits; Automatic works before any test."""
    from backend.services import model_benchmark

    rag = get_rag_engine()
    name = model_benchmark.model_for(req.tier, model_benchmark.load_results().get("recommended") or {})
    if not name and req.tier != "auto":
        from backend.errors import ApiError

        raise ApiError(409, "Run a benchmark first.", "not_ready")
    updates: dict[str, Any] = {"model_choice": req.tier}
    if name:
        updates["active_model"] = name
    cfg = rag.update_config(updates)
    return {"active_model": cfg.get("active_model"), "tier": req.tier, "model_choice": req.tier}


@router.post("/ai/models/install", dependencies=[Depends(require_scope(KIB_MANAGE))])
async def install_model(
    req: ModelInstallRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Downloads a model into Ollama in the background; poll the job for progress (AI-03)."""
    from backend.services.model_installer import start_install

    try:
        return start_install(req.model, requested_by=principal.username or "")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/ai/models/install/{job_id}", dependencies=[Depends(require_scope(KIB_MANAGE))])
def get_install_job(job_id: str) -> dict[str, Any]:
    from backend.services.model_installer import get_job

    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="No such install job.")
    return job


@router.post("/ai/models/install/{job_id}/cancel", dependencies=[Depends(require_scope(KIB_MANAGE))])
def cancel_install_job(job_id: str) -> dict[str, Any]:
    from backend.services.model_installer import cancel_job

    return {"cancelled": cancel_job(job_id)}


@router.post(
    "/media/models/remove",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/models/remove",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def remove_model_post_endpoint(req: ModelRemoveRequest) -> dict[str, Any]:
    """Removes a model from the Kib catalog and local storage."""
    from backend.services.media_engine import remove_llm_model

    model_tag = str(req.model or req.model_id or "").strip()
    if not model_tag:
        raise HTTPException(status_code=400, detail="Model identifier is required.")
    try:
        return remove_llm_model(model_tag)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete(
    "/media/models/remove",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.delete(
    "/ai/models/remove",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def remove_model_delete_explicit_endpoint(
    model: str | None = Query(default=None),
    model_id: str | None = Query(default=None),
    req: ModelRemoveRequest | None = None,
) -> dict[str, Any]:
    """Removes a model from the Kib catalog and local storage via DELETE /remove."""
    from backend.services.media_engine import remove_llm_model

    model_tag = str((req.model if req else None) or (req.model_id if req else None) or model or model_id or "").strip()
    if not model_tag:
        raise HTTPException(status_code=400, detail="Model identifier is required.")
    try:
        return remove_llm_model(model_tag)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.delete(
    "/media/models/{model_id:path}",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.delete(
    "/ai/models/{model_id:path}",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def delete_model_endpoint(model_id: str) -> dict[str, Any]:
    """Removes a model from the Kib catalog and local storage."""
    from backend.services.media_engine import remove_llm_model

    clean_id = str(model_id or "").strip()
    if not clean_id:
        raise HTTPException(status_code=400, detail="Model identifier is required.")
    try:
        return remove_llm_model(clean_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get(
    "/media/learning/results",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.get(
    "/ai/learning/results",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
def get_kib_learning_results(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Returns Kib 6-state learning status, succeeded/failed counts, and failed file list."""
    return {"status": "ok", **get_rag_engine().get_learning_results(principal=principal)}


@router.post(
    "/media/learning/relearn-failed",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/learning/relearn-failed",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def relearn_failed_items() -> dict[str, Any]:
    """Retries indexing failed files without waking sleeping drives."""
    rag = get_rag_engine()
    res = await asyncio.to_thread(rag.relearn_failed_files)
    return {"status": "ok", **res}


@router.post(
    "/media/favorites",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
@router.post(
    "/ai/favorites",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
def toggle_favorite_item(
    req: FavoriteToggleRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Adds or removes a file path from Kib favorites."""
    vp = _validate_media_path(req.path, principal, must_exist=False)
    try:
        return get_rag_engine().toggle_favorite(vp, principal)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


async def _with_immich(res: Any, q: str | None, mode: str | None, principal: Any, limit: int) -> Any:
    """Adds this person's Immich photos to a photo search when they connected Immich (Batch 6)."""
    if (
        not isinstance(res, dict)
        or not (q or "").strip()
        or (mode or "all") not in ("all", "photos", "photo", "images")
    ):
        return res
    from backend.services import kib_person
    from backend.services.immich_photos import smart_search

    if not kib_person.searches_immich(principal.username if principal else ""):
        return res  # the person turned it off in Find (kibcv-d)

    try:
        res["immich_results"] = await asyncio.to_thread(
            smart_search, principal.username if principal else "", q or "", min(limit, 24)
        )
    except Exception:
        logger.debug("immich search skipped", exc_info=True)
    return res


@router.get(
    "/media/search",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
@router.get(
    "/ai/search",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
async def search_multimodal_get(
    q: str = Query(default="", max_length=500),
    query: str | None = Query(default=None, max_length=500),
    mode: str = Query(default="all", max_length=32),
    modality: str | None = Query(default=None, max_length=32),
    match_tab: str = Query(default="semantic", max_length=32),
    sort_by: str = Query(default="relevance", max_length=32),
    colors: str | None = Query(default=None, max_length=256),
    color: str | None = Query(default=None, max_length=64),
    scenes: str | None = Query(default=None, max_length=256),
    scene: str | None = Query(default=None, max_length=64),
    path_prefix: str | None = Query(default=None, max_length=512),
    limit: int = Query(default=24, ge=1, le=100),
    tags: str | None = Query(default=None, max_length=128),
    taken: str | None = Query(default=None, max_length=7),
    place: str | None = Query(default=None, max_length=120),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Zero-Disk-Touch Cross-Modal Visual & Document Search (GET)."""
    effective_q = query if query is not None else q
    effective_mode = modality if modality else mode
    raw_colors = colors or color
    raw_scenes = scenes or scene
    color_list = [c.strip() for c in raw_colors.split(",") if c.strip()] if raw_colors else None
    scene_list = [s.strip() for s in raw_scenes.split(",") if s.strip()] if raw_scenes else None

    validated_prefix = None
    if path_prefix and path_prefix.strip():
        validated_prefix = _validate_media_path(path_prefix, principal, must_exist=False)

    rag = get_rag_engine()
    res = await asyncio.to_thread(
        rag.search,
        effective_q,
        effective_mode,
        color_list,
        scene_list,
        validated_prefix,
        limit,
        principal,
        match_tab,
        sort_by,
        tags=[t for t in (tags or "").split(",") if t.strip()] or None,
        taken=taken,
        place=place,
    )
    ai_access.log_request(principal, "search", "", False, "answered")
    return await _with_immich(res, effective_q, effective_mode, principal, limit)


@router.post(
    "/media/search",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
@router.post(
    "/ai/search",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
async def search_multimodal_post(
    req: MultimodalSearchRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Zero-Disk-Touch Cross-Modal Visual & Document Search (POST)."""
    effective_q = req.q if req.q is not None else req.query
    if req.file_type and req.file_type.strip():
        effective_mode = req.file_type.strip().lower()
    else:
        effective_mode = req.modality if req.modality else req.mode
    color_list = list(req.colors) if req.colors else ([req.color] if req.color else None)

    scene_list = list(req.scenes) if req.scenes else ([req.scene] if req.scene else None)

    validated_prefix = None
    if req.path_prefix and req.path_prefix.strip():
        validated_prefix = _validate_media_path(req.path_prefix, principal, must_exist=False)

    rag = get_rag_engine()
    res = await asyncio.to_thread(
        rag.search,
        effective_q,
        effective_mode,
        color_list,
        scene_list,
        validated_prefix,
        req.limit,
        principal,
        req.match_tab,
        req.sort_by,
        tags=req.tags,
        taken=req.taken,
        place=req.place,
    )
    ai_access.log_request(principal, "search", "", False, "answered")
    return await _with_immich(res, effective_q, effective_mode, principal, req.limit)


@router.get("/ai/tags", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))])
def get_search_tags(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The document filters: each auto-tag with how many files this person may see carry it (B8)."""
    from backend.services import rag_tags

    counts = get_rag_engine().tag_counts(principal)
    kinds = [{"tag": t, "count": counts[t]} for t in rag_tags.TAGS if counts.get(t)]
    years = sorted(
        ({"tag": t, "count": n} for t, n in counts.items() if t.startswith("year:")),
        key=lambda x: x["tag"],
        reverse=True,
    )
    return {"kinds": kinds, "years": years}


@router.get("/ai/photo-facets", dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))])
def get_photo_facets(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """The photo filters: the years and places of the photos this person may see (AI-24)."""
    return get_rag_engine().photo_facets(principal)


@router.post(
    "/media/ask",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
    ],
)
@router.post(
    "/ai/ask",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
    ],
)
async def ask_knowledge_base(
    req: RagAskRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Grounded Conversational RAG & Structured Recipe/Document Synthesis."""
    validated_prefix = None
    if req.path_prefix and req.path_prefix.strip():
        validated_prefix = _validate_media_path(req.path_prefix, principal, must_exist=False)

    effective_top_k = min(12, max(1, int(req.limit if req.limit is not None else req.top_k)))
    rag = get_rag_engine()
    cfg = rag.get_config()
    active_model = str(cfg.get("active_model") or cfg.get("llm_model") or DEFAULT_CHAT_MODEL)

    status = get_media_engine().get_status()
    accel = status["acceleration"]
    runtime_accel = resolve_model_runtime_accelerator(active_model, host_accel=accel)
    target_accel = (
        "npu" if runtime_accel.get("active_tier") == 1 else ("gpu" if runtime_accel.get("active_tier") == 2 else "cpu")
    )

    with Z_STATE.lock:
        Z_STATE.ai_active = True
        Z_STATE.ai_accelerator = target_accel
        Z_STATE.ai_model = active_model

    started = time.monotonic()
    try:
        res = await asyncio.to_thread(
            rag.ask,
            req.query,
            req.scope,
            validated_prefix,
            effective_top_k,
            principal,
        )
    except Exception:
        ai_access.log_request(principal, "ask", active_model, False, "failed")
        raise
    else:
        ai_access.log_request(
            principal, "ask", active_model, False, "answered", int((time.monotonic() - started) * 1000)
        )
    finally:
        with Z_STATE.lock:
            Z_STATE.ai_active = False
            Z_STATE.ai_accelerator = ""
            Z_STATE.ai_model = ""

    res["hardware"] = runtime_accel
    res["active_model"] = active_model
    res["llm_telemetry"] = build_llm_execution_telemetry(
        active_model=active_model,
        accel=runtime_accel,
        elapsed_ms=float(res.get("elapsed_ms") or 12.0),
        answer_text=str(res.get("answer") or ""),
        tools_called=["search_nas_knowledge"],
    )
    return res


@router.get(
    "/media/folder/manifest",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
@router.get(
    "/ai/folder/manifest",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
async def get_folder_manifest_endpoint(
    folder_path: str = Query(..., min_length=1),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Retrieves the recursive structure outline and topic inventory for a folder from NVMe SQLite WAL."""
    validated_path = _validate_media_path(folder_path, principal, must_exist=False)
    rag = get_rag_engine()
    manifest = await asyncio.to_thread(rag.get_folder_manifest, validated_path, principal)
    if not manifest:
        return {"status": "not_indexed", "folder_path": validated_path, "manifest": None}
    return {"status": "ok", "folder_path": validated_path, "manifest": manifest}


@router.get(
    "/media/manifests",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
@router.get(
    "/ai/manifests",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
async def list_folder_manifests_endpoint(
    limit: int = Query(50, ge=1, le=500),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Lists all indexed folder manifests and tree summaries across watched storage shares."""
    rag = get_rag_engine()
    # the search answers only for someone (SEC-37): without the person this list was always empty
    manifests = await asyncio.to_thread(rag.list_folder_manifests, principal=principal, limit=limit)
    from backend.api.fs import user_can_access_path

    accessible = [m for m in manifests if user_can_access_path(m.get("folder_path", ""), principal)]
    return {"status": "ok", "count": len(accessible), "manifests": accessible}


@router.post(
    "/media/folder/audit",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
@router.post(
    "/ai/folder/audit",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_search),
    ],
)
async def audit_folder_endpoint(
    req: FolderAuditRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """
    Executes hierarchical folder context aggregation (Mode A: targeted fact retrieval;
    Mode B: comprehensive folder audit with MMR diversification) with 0 disk wakeups.
    """
    validated_path = _validate_media_path(req.folder_path, principal, must_exist=False)
    rag = get_rag_engine()
    ai_access.log_request(principal, "search", "", False, "answered")
    res = await asyncio.to_thread(
        rag.aggregate_folder_context,
        folder_path=validated_path,
        query=req.query or "",
        mode=req.mode,
        max_tokens=int(req.max_tokens or 4000),
        principal=principal,
    )
    return res


@router.get(
    "/media/chat/tools",
    dependencies=[Depends(require_scope("system:read", "shares:read", "storage:read"))],
)
@router.get(
    "/ai/chat/tools",
    dependencies=[Depends(require_scope("system:read", "shares:read", "storage:read"))],
)
def get_ai_chat_tools(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """The server and web search tools Ask Kib can use."""
    from backend.services.ai_chat_agent import TOOL_REGISTRY

    rag_cfg = get_rag_engine().get_config()
    allowed = [t for t in AVAILABLE_NAS_TOOLS if TOOL_REGISTRY.allowed(str(t.get("name") or ""), principal)]
    return {
        "status": "ok",
        "active_model": rag_cfg.get("active_model") or DEFAULT_CHAT_MODEL,
        "tools": allowed,
    }


@router.post(
    "/media/chat",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
        Depends(rate_limit("ai.chat", 20, 60)),
    ],
)
@router.post(
    "/ai/chat",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
        Depends(rate_limit("ai.chat", 20, 60)),
    ],
)
async def chat_with_kib_agent(
    req: AiChatRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Ask Kib: answers about your files and your server, with web search and the server tools."""
    history = req.history
    uid = (principal.user_id or principal.username or "admin").strip().lower()
    focus = _checked_focus(req, principal)
    _start_conversation_if_asked(req, uid)

    if req.conversation_id:
        try:
            from backend.services.ai_conversations_db import append_message, get_token_budgeted_history

            # The stored conversation is the only history trusted for a saved chat (AI-19).
            history = _saved_history(req, uid, get_token_budgeted_history, append_message)
        except Exception as _db_ex:
            history = []
            logger.warning(f"[AI Chat] Failed persisting user prompt: {_db_ex}")

    started = time.monotonic()
    try:
        scope_kw = {"scope": req.scope} if req.scope else {}
        res = await asyncio.to_thread(
            run_agentic_chat,
            req.message,
            history,
            req.allow_web_search,
            req.allow_nas_tools,
            req.model,
            principal,
            focus,
            req.web_query,
            _earlier_from_files(req, uid),
            **scope_kw,
        )

        if req.conversation_id and res.get("status") == "web_query_confirm":
            res["conversation_id"] = req.conversation_id  # nothing answered yet: nothing saved
        elif req.conversation_id:
            res["conversation_id"] = req.conversation_id
            try:
                from backend.services.ai_conversations_db import append_message, update_auto_title_if_not_customized

                append_message(
                    conv_id=req.conversation_id,
                    user_id=uid,
                    role="assistant",
                    content=res.get("reply", ""),
                    telemetry=res.get("llm_telemetry"),
                    tools_called=res.get("tools_called"),
                    web_sources=res.get("web_sources"),
                    citations=res.get("citations"),
                    photos=res.get("photos"),
                )
                new_title = update_auto_title_if_not_customized(req.conversation_id, uid, req.message)
                if new_title:
                    res["conversation_title"] = new_title
            except Exception as _db_ex2:
                logger.warning(f"[AI Chat] Failed persisting assistant reply: {_db_ex2}")

        ai_access.log_request(
            principal,
            "chat",
            str(res.get("active_model") or req.model or ""),
            bool(req.allow_web_search),
            "answered",
            int((time.monotonic() - started) * 1000),
        )
        return res
    except ValueError as e:
        ai_access.log_request(principal, "chat", req.model or "", bool(req.allow_web_search), "failed")
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post(
    "/media/chat/stream",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
        Depends(rate_limit("ai.chat", 20, 60)),
    ],
)
@router.post(
    "/ai/chat/stream",
    dependencies=[
        Depends(require_scope("shares:read", "storage:read", "system:read")),
        Depends(require_ai_access),
        Depends(rate_limit("ai.chat", 20, 60)),
    ],
)
async def chat_with_kib_agent_stream(
    req: AiChatRequest,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Streams real-time Server-Sent Events (SSE) tokens, tool activity traces, and thought chains from Kib."""
    from fastapi.responses import StreamingResponse

    history = req.history
    uid = (principal.user_id or principal.username or "admin").strip().lower()
    focus = _checked_focus(req, principal)
    _start_conversation_if_asked(req, uid)

    if req.conversation_id:
        try:
            from backend.services.ai_conversations_db import append_message, get_token_budgeted_history

            # The stored conversation is the only history trusted for a saved chat (AI-19).
            history = _saved_history(req, uid, get_token_budgeted_history, append_message)
        except Exception as _stream_db_ex:
            history = []
            logger.warning(f"[AI Chat Stream] Failed user message prep: {_stream_db_ex}")

    scope_kw = {"scope": req.scope} if req.scope else {}
    generator = stream_agentic_chat(
        message=req.message,
        history=history,
        allow_web_search=req.allow_web_search,
        allow_nas_tools=req.allow_nas_tools,
        model_override=req.model,
        principal=principal,
        conversation_id=req.conversation_id,
        focus_path=focus,
        web_query=req.web_query,
        earlier_from_files=_earlier_from_files(req, uid),
        **scope_kw,
    )
    return StreamingResponse(
        _logged_stream(generator, principal, req, time.monotonic()),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _stream_outcome(chunk: str, outcome: str, model: str) -> tuple[str, str]:
    """How a streamed answer ended, read from its last events: "streamed" with the model that
    answered, or "failed" when the stream reported an error."""
    if chunk.startswith("event: done"):
        try:
            payload = json.loads(chunk.split("data: ", 1)[1])
        except (IndexError, ValueError):
            payload = {}
        return "streamed", str(payload.get("active_model") or model)
    if chunk.startswith("event: error"):
        return "failed", model
    return outcome, model


async def _logged_stream(generator, principal, req, started: float):
    """Writes the chat to "Who asked Kib" once the answer is done, with the model that answered and
    how it ended. It was written before the answer, with an empty model and "streamed" even when
    the answer failed (SET-15, AI 2)."""
    outcome, model = "failed", str(req.model or "")
    try:
        async for chunk in generator:
            outcome, model = _stream_outcome(str(chunk), outcome, model)
            yield chunk
    finally:
        ai_access.log_request(
            principal, "chat", model, bool(req.allow_web_search), outcome, int((time.monotonic() - started) * 1000)
        )


@router.get("/ai/actions/{action_id}")
async def get_pending_ai_action(action_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    from backend.services.ai_actions import pending_summary

    res = pending_summary(action_id, principal)
    if not res:
        raise HTTPException(status_code=404, detail="This action has expired or isn't yours.")
    return res


@router.post(
    "/ai/actions/{action_id}/confirm",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
async def confirm_ai_action(
    action_id: str,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Runs an action Kib proposed, after the user clicked Confirm (AI-01)."""
    from backend.services.ai_actions import confirm_action

    res = await asyncio.to_thread(confirm_action, action_id, principal)
    if res.get("status") == "not_found":
        raise HTTPException(status_code=410, detail=res.get("error"))
    return res


_THUMB_256_LOCK = threading.Lock()
_THUMB_256_CACHE: OrderedDict[tuple[int, str], tuple[bytes, str]] = OrderedDict()
_THUMB_256_MAX = 512


def _thumbnail_meta_etag(
    rag: Any,
    file_id: int,
    target_w: int | None,
    principal: AuthenticatedPrincipal,
) -> str | None:
    """Computes a metadata-only ETag from indexed_files/photo_assets without reading thumb_webp BLOB."""
    if not (
        hasattr(rag, "_search_conn") and hasattr(rag, "_private_folders_clause") and hasattr(rag, "_ensure_schema")
    ):
        return None
    from backend.services.rag_engine_search import thumb_checker

    rag._ensure_schema()
    rbac_sql, rbac_params = rag._private_folders_clause(principal, "f")
    conn = rag._search_conn(need_vec=False)
    try:
        row = conn.execute(
            f"""
            SELECT f.mtime_ns, f.size_bytes, f.canonical_path, p.thumb_edge, COALESCE(length(p.thumb_webp), 0) AS thumb_len, ({rbac_sql}) AS allowed
            FROM photo_assets p
            JOIN indexed_files f ON f.file_id = p.file_id
            WHERE p.file_id = ?
            """,
            (*rbac_params, int(file_id)),
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise KeyError(f"Asset {file_id} not found")
    if not row["allowed"] or not thumb_checker(principal)(row["canonical_path"]):
        raise PermissionError("Access denied to this file path")
    seed = (
        f"{file_id}:{row['mtime_ns']}:{row['size_bytes']}:{row['thumb_edge'] or 0}:{row['thumb_len']}:{target_w or 0}"
    )
    return f'"{hashlib.blake2b(seed.encode(), digest_size=12).hexdigest()}"'


def _downscale_thumb_256(file_id: int, cache_key: str, blob: bytes, media_type: str) -> tuple[bytes, str]:
    """Downscales an indexed 512px WebP/JPEG thumbnail to 256px WebP q=78 in RAM (zero array I/O)."""
    key = (file_id, cache_key)
    with _THUMB_256_LOCK:
        hit = _THUMB_256_CACHE.get(key)
        if hit is not None:
            _THUMB_256_CACHE.move_to_end(key)
            return hit
    try:
        from PIL import Image

        with Image.open(io.BytesIO(blob)) as img:
            if max(img.size) <= 256:
                return blob, media_type
            has_alpha = img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info)
            work = img.convert("RGBA" if has_alpha else "RGB")
            work.thumbnail((256, 256), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            work.save(out, format="WEBP", quality=78, method=4)
            smaller = out.getvalue()
            if smaller and len(smaller) < len(blob):
                res = (smaller, "image/webp")
            else:
                res = (blob, media_type)
    except (OSError, ValueError, ImportError):
        return blob, media_type
    with _THUMB_256_LOCK:
        _THUMB_256_CACHE[key] = res
        _THUMB_256_CACHE.move_to_end(key)
        while len(_THUMB_256_CACHE) > _THUMB_256_MAX:
            _THUMB_256_CACHE.popitem(last=False)
    return res


@router.get(
    "/media/thumbnail/{file_id}",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
@router.get(
    "/ai/thumbnail/{file_id}",
    dependencies=[Depends(require_scope("shares:read", "storage:read", "system:read"))],
)
def get_cached_thumbnail(
    file_id: int,
    request: Request,
    hdr: int | None = None,
    w: int | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> Response:
    """Streams the NVMe-cached WebP micro-thumbnail from rag_index.db with zero array disk I/O.
    Pass `w=256` for downscaled grid tiles (bucketed to 256 or 512) and `If-None-Match` for
    pre-BLOB `304 Not Modified`. `hdr` (Photos on a screen that shows HDR): a photo with a gain
    map comes as an Ultra HDR JPEG of the same size, made once while its drive is awake."""
    rag = get_rag_engine()
    target_w = (256 if w <= 256 else 512) if (w is not None and w > 0) else None
    version = request.query_params.get("v") or request.query_params.get("e") or ""
    if_none_match = request.headers.get("if-none-match") or ""
    default_cache = "private, max-age=31536000, immutable" if version else "private, max-age=86400"
    try:
        meta_etag = None if hdr else _thumbnail_meta_etag(rag, file_id, target_w, principal)
        if meta_etag and meta_etag in if_none_match:
            return Response(status_code=304, headers={"ETag": meta_etag, "Cache-Control": default_cache})
        blob, media_type = rag.get_thumbnail(file_id, principal=principal)
        hdr_served = False
        hdr_pending = False
        if hdr:
            from backend.services import photo_hdr

            made, final = photo_hdr.index_picture(file_id, principal)
            if made is not None:
                blob, media_type = made, "image/jpeg"
                hdr_served = True
            elif not final:
                hdr_pending = True
        if target_w == 256 and not hdr_served and media_type in ("image/webp", "image/jpeg", "image/png"):
            cache_key = meta_etag or hashlib.blake2b(blob, digest_size=8).hexdigest()
            blob, media_type = _downscale_thumb_256(file_id, cache_key, blob, media_type)
        if meta_etag and not hdr_served:
            etag = meta_etag
        else:
            digest = hashlib.blake2b(blob, digest_size=12).hexdigest()
            if hdr_served:
                etag = f'"{digest}:hdr"'
            elif target_w:
                etag = f'"{digest}:w{target_w}"'
            else:
                etag = f'"{digest}"'
        cache = "private, max-age=300" if hdr_pending else default_cache
        if etag in if_none_match:
            return Response(status_code=304, headers={"ETag": etag, "Cache-Control": cache})
        return Response(content=blob, media_type=media_type, headers={"Cache-Control": cache, "ETag": etag})
    except KeyError:
        raise HTTPException(status_code=404, detail="Thumbnail not found") from None
    except PermissionError:
        raise HTTPException(status_code=403, detail="Access denied to this file") from None


@router.get(
    "/media/config",
    dependencies=[Depends(require_scope("system:read", "storage:read"))],
)
@router.get(
    "/ai/config",
    dependencies=[Depends(require_scope("system:read", "storage:read"))],
)
def get_rag_config() -> dict[str, Any]:
    cfg = get_rag_engine().get_config()
    return {**cfg, "at_rest": encryption_at_rest(), "captions": captions_server(cfg)}


def captions_server(cfg: dict[str, Any]) -> str:
    """Whether films can get captions from Kib's speech server (P1): "" yes, "no_server", or
    "not_here" (it is not on this NAS, so captions are off; transcripts still use it)."""
    from backend.services import auto_captions

    return auto_captions.why_not(cfg)


def encryption_at_rest() -> str:
    """Whether chats and the index are encrypted on this NAS, as one word for Kib's Privacy section
    (AI decision 11): "encrypted", "encrypting", "locked" (key missing or wrong) or "off"."""
    from backend import db_crypto
    from backend.services.ai_conversations_db import get_db_path
    from backend.services.rag_engine import RAG_DB_PATH

    states = {db_crypto.status(RAG_DB_PATH), db_crypto.status(get_db_path())}
    if "locked" in states:
        return "locked"
    if "encrypting" in states or ("plain" in states and db_crypto.enabled()):
        return "encrypting"
    return "encrypted" if states == {"encrypted"} else "off"


class AiAccessUpdate(BaseModel):
    roles: dict[str, bool] = Field(default_factory=dict)  # Ask Kib
    search_roles: dict[str, bool] = Field(default_factory=dict)  # AI search (B11, AI-26)
    # one switch per person (kibcv-a): account id -> may use Kib, over their role's switches
    people: dict[str, bool] = Field(default_factory=dict)


@router.get("/ai/access", dependencies=[Depends(require_scope(KIB_MANAGE))])
def get_ai_access() -> dict[str, Any]:
    """Who may ask Kib, per role (B8) and person by person (kibcv-a)."""
    return {
        "roles": ai_access.roles_with_access(),
        "people": ai_access.people_with_access(get_rag_engine().get_config()),
        "log_days": ai_access.LOG_DAYS,
    }


@router.put("/ai/access", dependencies=[Depends(require_scope(KIB_MANAGE))])
def put_ai_access(req: AiAccessUpdate) -> dict[str, Any]:
    from backend.users_db import list_users

    try:
        changes: dict[str, Any] = {
            "ai_role_access": ai_access.clean_switches(req.roles),
            "ai_search_role_access": ai_access.clean_switches(req.search_roles),
        }
        if req.people:
            changes[ai_access.PEOPLE] = ai_access.clean_people(req.people, {u["id"] for u in list_users()})
        get_rag_engine().update_config(changes)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return get_ai_access()


@router.get("/ai/access/me")
def get_my_ai_access(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    return {"allowed": ai_access.allowed(principal), "search": ai_access.allowed(principal, feature="search")}


class KibSees(BaseModel):
    """What Kib reads for the signed-in person (the line above Kib's chat, kibcv-a)."""

    own: bool = Field(description="Kib reads files in the person's own folder.")
    shared: int = Field(description="How many shared folders Kib reads that the person may open.")
    photos: bool = Field(description="Kib reads photos the person may see.")
    others: list[str] = Field(description="Whose own folders Kib never shows this person (display names).")
    asleep: int = Field(description="How many of the folders Kib reads are on a sleeping drive now.")
    web: bool = Field(description="Whether this person may ever turn Web on (kids and guests never).")
    reads_own: bool = Field(description="The person's own switch: Kib reads my own files.")
    skipped: list[str] = Field(description="The person's own folders Kib leaves out of their answers.")
    own_folders: list[str] = Field(description="The top folders of the person's own folder that Kib has read.")
    keep: int = Field(description="Days the person's unused chats are kept (their choice within the household's).")
    cap: int = Field(description="The household's longest time a chat is kept, in days (at most a year).")


@router.get("/ai/sees", response_model=KibSees, dependencies=[Depends(require_ai_access)])
def get_kib_sees(principal: AuthenticatedPrincipal = Depends(get_current_principal)) -> dict[str, Any]:
    """What Kib can see for the signed-in person, read from the index alone (no drive wakes)."""
    from backend.services import kib_person
    from backend.users_db import get_user_by_id

    rag = get_rag_engine()
    user = get_user_by_id(principal.user_id) if principal.user_id else None
    return kib_person.sees(principal, user, rag, rag.get_config())


@router.get("/ai/requests", dependencies=[Depends(require_scope(KIB_MANAGE))])
def get_ai_requests(
    limit: int = Query(100, ge=1, le=500), user: str | None = Query(None, max_length=64)
) -> dict[str, Any]:
    """The assistant's request log: who asked when, the model, web search, the outcome; no text."""
    return {"requests": ai_access.recent(limit, user), "log_days": ai_access.LOG_DAYS}


@router.put(
    "/media/config",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.put(
    "/ai/config",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/config",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def update_rag_config(
    req: RagConfigUpdateRequest,
    http_request: Request,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    # the two fields are one switch (update_config ties them): either one, sent as false, turns
    # the sleep check off for every later reading
    turns_check_off = req.respect_standby is False or (
        req.respect_standby is None and req.auto_learn_on_spinup is False
    )
    if turns_check_off:
        _reading_without_the_sleep_check(http_request, principal, get_rag_engine(), "settings")
    if req.llm_endpoint is not None and req.llm_endpoint.strip():
        parsed = urllib.parse.urlparse(req.llm_endpoint.strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise HTTPException(status_code=400, detail="Invalid LLM endpoint URL scheme. Must be http or https.")
        try:
            ip = ipaddress.ip_address(parsed.hostname)
            if ip.is_link_local:
                raise HTTPException(
                    status_code=400, detail="Probing link-local or cloud metadata addresses is forbidden."
                )
        except ValueError:
            if parsed.hostname.lower() in ("metadata.google.internal",):
                raise HTTPException(status_code=400, detail="Cloud metadata endpoints are forbidden.") from None
    if req.rerank_endpoint:
        from backend.services.rag_rerank import endpoint_ok

        if not endpoint_ok(req.rerank_endpoint):
            raise HTTPException(status_code=400, detail="The reranker must be an http(s) URL.")
    if req.embedding_host:
        from backend.services.rag_rerank import endpoint_ok

        if not endpoint_ok(req.embedding_host):
            raise HTTPException(status_code=400, detail="The embedding host must be an http(s) URL.")
    if req.transcribe_endpoint:
        from backend.services.rag_rerank import endpoint_ok

        if not endpoint_ok(req.transcribe_endpoint):
            raise HTTPException(status_code=400, detail="The speech server must be an http(s) URL.")
    if req.photo_vector_host:
        from backend.services.rag_rerank import endpoint_ok

        if not endpoint_ok(req.photo_vector_host):
            raise HTTPException(status_code=400, detail="The photo vector server must be an http(s) URL.")
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    for key in ("watched_paths", "excluded_paths"):  # they were stored as sent, with no check
        if key in updates:
            updates[key] = _checked_folder_list(updates[key], principal)
    rag = get_rag_engine()
    reindex = await _reader_change_as_one_step(rag, updates)
    res = await asyncio.to_thread(rag.update_config, updates) if updates else rag.get_config()
    if "transcribe_endpoint" in updates:
        res = {**res, "captions": await asyncio.to_thread(captions_server, res)}
    return {**res, "reindex": reindex} if reindex else res


_READER_KEYS = ("embedding_model", "embedding_dim", "embedding_host")


async def _reader_change_as_one_step(rag: Any, updates: dict[str, Any]) -> dict[str, Any] | None:
    """AI finding 23: a new reader model (or index size) was saved at once and search fell back to
    exact words until a re-index nobody was told about. Such a change now starts the rebuild, and
    the settings switch when it is done. Takes the three keys out of `updates`."""
    if not any(k in updates for k in _READER_KEYS):
        return None
    cfg = rag.get_config()
    model = updates.pop("embedding_model", None)
    dim = updates.pop("embedding_dim", None)
    host = updates.pop("embedding_host", None)
    same = (
        (model or cfg.get("embedding_model")) == cfg.get("embedding_model")
        and int(dim or cfg.get("embedding_dim") or 0) == int(cfg.get("embedding_dim") or 0)
        and ((host if host is not None else cfg.get("embedding_host")) or None) == (cfg.get("embedding_host") or None)
    )
    if same:
        return None
    return await _begin_reindex(model, dim, host)


@router.get("/ai/photo-vectors/status", dependencies=[Depends(require_scope("system:read", "storage:read"))])
def get_photo_vector_status() -> dict[str, Any]:
    """How many photos can be found by meaning (B14)."""
    from backend.services.photo_vectors import get_queue
    from backend.services.vision_queue import system_idle

    return get_queue(get_rag_engine(), system_idle).status()


@router.get("/ai/vision/status", dependencies=[Depends(require_scope("system:read", "storage:read"))])
def get_vision_status() -> dict[str, Any]:
    """Photo captioning progress (AI-14)."""
    from backend.services.vision_queue import get_vision_queue

    return get_vision_queue().status()


_REINDEX_TASK: asyncio.Task | None = None
from backend.services.rag_reindex_status import REINDEX_STATUS as _REINDEX_STATUS  # noqa: E402
from backend.services.rag_reindex_status import get_reindex_status  # noqa: E402


@router.get("/ai/reindex/status", dependencies=[Depends(require_scope("system:read", "storage:read"))])
@router.get("/media/ai/reindex/status", dependencies=[Depends(require_scope("system:read", "storage:read"))])
def get_ai_reindex_status() -> dict[str, Any]:
    return get_reindex_status()


@router.post(
    "/media/ai/benchmark",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/benchmark",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def run_ai_benchmark() -> dict[str, Any]:
    """
    Executes a zero-disk synthetic embedding benchmark over 3 in-memory reference strings.
    Measures latency per chunk, throughput, tokens/sec, and detects active accelerator.
    Strictly zero-disk-touch on sleeping hard drives (AGENTS.md §1.2).
    """
    import time

    from backend.services.media_engine import detect_hardware_accelerator
    from backend.services.rag_embeddings import embedding_host
    from backend.services.rag_engine import compute_neural_embedding_via_ollama

    rag = get_rag_engine()
    cfg = rag.get_config()
    model = cfg.get("embedding_model") or "embeddinggemma"
    target_dim = cfg.get("embedding_dim") or 768

    test_strings = [
        "Kiboto zero-spindown storage architecture with Btrfs RAID and ZFS topology.",
        "Container mutator performs atomic image recreation with automatic health check rollback.",
        "High performance hardware telemetry and acoustic fan curve management on Intel N100.",
    ]
    start_t = time.perf_counter()
    total_tokens = 0
    successful_runs = 0
    for s in test_strings:
        total_tokens += len(s.split())
        res = await asyncio.to_thread(
            compute_neural_embedding_via_ollama,
            text=s,
            model=model,
            host=embedding_host(cfg),
            target_dim=target_dim,
            is_query=False,
        )
        if res is not None:
            successful_runs += 1

    total_time = max(0.001, time.perf_counter() - start_t)
    count = max(1, successful_runs)
    latency_ms = round((total_time / count) * 1000.0, 2)
    throughput = round(count / total_time, 2)
    tok_sec = round(total_tokens / total_time, 2)

    accel_info = detect_hardware_accelerator()
    accel_name = accel_info.get("active_tier_name") or "CPU (AVX2)"
    if accel_info.get("has_npu"):
        accel_name = "NPU (Intel AI Boost / Hailo)"
    elif accel_info.get("has_gpu"):
        accel_name = "GPU (Intel Arc / iGPU)"

    return {
        "status": "ok",
        "latency_ms": latency_ms,
        "throughput_chunks_sec": throughput,
        "tokens_per_sec": tok_sec,
        "accelerator": accel_name,
        "model": model,
        "dimension": target_dim,
        "zero_disk_wakeups": True,
    }


@router.post(
    "/media/ai/reindex",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
@router.post(
    "/ai/reindex",
    dependencies=[Depends(require_scope(KIB_MANAGE))],
)
async def trigger_ai_reindex(
    req: RagConfigUpdateRequest | None = None,
) -> dict[str, Any]:
    """Triggers background in-place re-embedding without waking sleeping hard drives."""
    return await _begin_reindex(
        req.embedding_model if req else None,
        req.embedding_dim if req else None,
        req.embedding_host if req else None,
    )


async def _begin_reindex(model: str | None, dim: int | None, host: str | None) -> dict[str, Any]:
    """Starts the in-place re-embedding (or says it is running). Search keeps the old vectors until
    every chunk is done, then index and settings switch together (in_place_reembed_collection)."""
    global _REINDEX_TASK, _REINDEX_STATUS
    if _REINDEX_TASK and not _REINDEX_TASK.done():
        return {
            "status": "in_progress",
            "detail": "Re-indexing is already running",
            "progress": _REINDEX_STATUS,
        }

    rag = get_rag_engine()
    cfg = rag.get_config()
    target_model = model or (cfg.get("embedding_model") or "embeddinggemma")
    target_dim = dim or (cfg.get("embedding_dim") or 768)
    target_host = host if host is not None else cfg.get("embedding_host")
    if target_host:
        from backend.services.rag_rerank import endpoint_ok

        if not endpoint_ok(target_host):
            raise HTTPException(status_code=400, detail="The embedding host must be an http(s) URL.")

    _REINDEX_STATUS.clear()  # shared with the status service: update in place
    _REINDEX_STATUS.update(
        {"status": "running", "completed": 0, "total": 0, "speed": 0.0, "eta_sec": 0.0, "percentage": 0.0}
    )

    def _on_progress(data: dict[str, Any]):
        global _REINDEX_STATUS
        _REINDEX_STATUS.update(data)

    async def _worker():
        global _REINDEX_STATUS
        try:
            res = await rag.in_place_reembed_collection(
                target_model=target_model,
                target_dim=target_dim,
                progress_callback=_on_progress,
                target_host=target_host or None,
            )
            _REINDEX_STATUS.update(res)
            _REINDEX_STATUS["status"] = {"paused": "paused", "busy": "busy"}.get(str(res.get("status")), "complete")
        except Exception as e:
            logger.error("In-place re-index worker error: %s", e)
            _REINDEX_STATUS["status"] = "error"
            _REINDEX_STATUS["error"] = str(e)

    _REINDEX_TASK = asyncio.create_task(_worker())
    return {"status": "started", "model": target_model, "dimension": target_dim, "embedding_host": target_host or ""}


@router.post(
    "/media/organize/preview",
    dependencies=[Depends(require_scope("storage:read", "storage:admin"))],
)
async def preview_media_organization(
    req: MediaOrganizePreviewRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Analyzes source media files and calculates dry-run proposed Plex/Jellyfin renames."""
    src = _validate_media_path(req.source_dir, principal, must_exist=True)
    dst = _validate_media_path(req.target_dir, principal, must_exist=False) if req.target_dir else None
    try:
        return await asyncio.to_thread(
            preview_organize,
            src,
            dst,
            req.media_type,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e


def _organize_stays_in_shares(items: list[dict[str, Any]], action: str, hardlink: bool) -> bool:
    """Every film goes into a shared folder, and one that is moved comes out of one: run on
    /mnt/user, the preview also listed videos in appdata (an app's recordings and trailers), and
    moving them broke the app."""
    from backend.services.shared_folders import in_a_shared_folder

    moves = action == "move" and not hardlink
    return all(
        in_a_shared_folder(it["destination_path"]) and (not moves or in_a_shared_folder(it["source_path"]))
        for it in items
    )


@router.post(
    "/media/organize/apply",
    dependencies=[Depends(require_scope("storage:write", "storage:admin"))],
)
async def apply_media_organization(
    req: MediaOrganizeApplyRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    """Applies media renames and folder restructuring (move, copy, or hardlink)."""
    validated_items = []
    for it in req.items:
        clean_it = dict(it)
        src = clean_it.get("source_path") or clean_it.get("source")
        dst = clean_it.get("destination_path") or clean_it.get("target")
        if not src or not dst:
            raise HTTPException(status_code=400, detail="Missing source or destination path in organize item")
        clean_it["source_path"] = _validate_media_path(src, principal, must_exist=True)
        clean_it["destination_path"] = _validate_media_path(dst, principal, must_exist=False)
        validated_items.append(clean_it)
    if not await asyncio.to_thread(_organize_stays_in_shares, validated_items, req.action, req.hardlink):
        raise HTTPException(
            status_code=403, detail="Tidy films inside shared folders: a film is moved from one and put into one."
        )

    try:
        return await asyncio.to_thread(
            apply_organize,
            validated_items,
            req.action,
            req.hardlink,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e)) from e
