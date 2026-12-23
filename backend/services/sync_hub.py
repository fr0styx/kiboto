"""Unified Sync Hub service (Wave 3: Sync app).

Aggregates Cloud Sync (rclone two-way sync pairs and configured cloud remotes),
Device Sync (Syncthing paired devices and WebDAV access info), and pending sync
conflicts into one spindown-safe overview.

Spindown & security invariants:
- `get_overview()` reads ONLY system-disk metadata (`DATA_DIR/*.json`, `rclone.conf`,
  `/proc/mounts`) and optional in-memory / Syncthing REST API state. It NEVER stats
  or lists pool/share directories on sleeping drives.
- Overview conflicts, cloud pairs, and Syncthing folders are filtered per user via
  `path_access.indexed_path_checker(principal, write=False)` (zero disk touches).
- Conflict resolution rejects symlinks before canonicalization, validates every path
  through `fsutil.resolve_within`, `path_access.refuse_system_folder`,
  `path_access.refuse_encrypted_mount`, and `path_access.check_user_path_access(..., write=True)`,
  requires source files to exist on disk, uses `owned.make_dirs` / `owned.like_folder`,
  and handles cross-device moves (`EXDEV`) atomically.
- Pausing/resuming/running admin-configured cloud pairs requires cloud-write scopes
  (`system:config`, `storage:admin`, `storage:write`, `backup:write`).
"""

from __future__ import annotations

import errno
import os
import re
import shutil
import tempfile
import threading
import time
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import backend.config as config
from backend import owned
from backend.auth import has_scope
from backend.fsutil import atomic_write_json, json_locked, read_json, resolve_within
from backend.ignored_errors import ignored
from backend.services import cloud_folders, desktop_sync, path_access, remote_guard, sync_speed, two_way_sync

PROVIDER_LABELS: dict[str, str] = {
    "drive": "Google Drive",
    "onedrive": "OneDrive",
    "dropbox": "Dropbox",
    "s3": "S3",
    "b2": "Backblaze B2",
    "webdav": "WebDAV",
    "sftp": "SFTP",
    "smb": "SMB",
    "nfs": "NFS",
    "box": "Box",
    "pcloud": "pCloud",
    "mega": "MEGA",
    "crypt": "Encrypted Cloud",
}

CLOUD_WRITE_SCOPES = ("system:config", "storage:admin", "storage:write", "backup:write")
CLOUD_READ_SCOPES = ("system:config", "storage:admin", "storage:read", "backup:read", *CLOUD_WRITE_SCOPES)
VALID_RESOLUTIONS = ("keep_nas", "keep_device", "keep_both")
_CONFLICT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
_PAIR_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,80}$")


class SyncConflictError(RuntimeError):
    """Raised when a sync operation conflicts with current state (HTTP 409)."""


def _conflicts_file() -> str:
    return os.path.join(config.DATA_DIR, "sync_conflicts.json")


def _state_file() -> str:
    return os.path.join(config.DATA_DIR, "sync_hub_state.json")


def _in_test_mode() -> bool:
    return os.environ.get("TESTING") == "1" or os.environ.get("KIBOTO_TEST_MODE") == "1"


def _load_state() -> dict[str, Any]:
    raw = read_json(_state_file(), {})
    if not isinstance(raw, dict):
        raw = {}
    try:
        bandwidth = two_way_sync.validate_bandwidth_policy(raw.get("bandwidth"))
    except ValueError:
        bandwidth = two_way_sync.validate_bandwidth_policy(None)
    return {
        "paused_pairs": dict(raw.get("paused_pairs") or {}),
        "ignore_filters": dict(raw.get("ignore_filters") or {}),
        "directions": dict(raw.get("directions") or {}),
        "last_triggered": dict(raw.get("last_triggered") or {}),
        "bandwidth": bandwidth,
    }


def rclone_bwlimit_spec() -> str:
    """Return the validated global rclone --bwlimit spec (empty string when unlimited)."""
    return two_way_sync.format_bwlimit_spec(_load_state()["bandwidth"])


def is_pair_paused(pair_id: str) -> bool:
    """Return whether `pair_id` is currently paused in Sync Hub state."""
    return bool(_load_state()["paused_pairs"].get(pair_id, False))


def _load_conflicts_store() -> dict[str, Any]:
    raw = read_json(_conflicts_file(), {})
    if not isinstance(raw, dict):
        raw = {}
    items = raw.get("conflicts")
    return {"conflicts": [c for c in items if isinstance(c, dict)] if isinstance(items, list) else []}


def _provider_for_remote(remote_spec: str, sections: dict[str, dict[str, str]]) -> tuple[str, str]:
    remote_name = (remote_spec or "").split(":", 1)[0].strip()
    sec = sections.get(remote_name) or {}
    rtype = str(sec.get("type") or "").strip().lower()
    if not rtype and remote_name:
        rtype = "cloud"
    label = PROVIDER_LABELS.get(rtype, rtype.upper() if rtype else "Cloud")
    return rtype, label


def _is_admin(principal: Any) -> bool:
    scopes = list(getattr(principal, "scopes", None) or [])
    return has_scope(scopes, "system:config")


def can_manage_cloud(principal: Any) -> bool:
    """Whether `principal` may pause, resume, or trigger admin-configured cloud sync pairs."""
    if getattr(principal, "is_system", False):
        return True
    scopes = list(getattr(principal, "scopes", None) or [])
    return any(has_scope(scopes, s) for s in CLOUD_WRITE_SCOPES)


def _can_view_all_cloud_pairs(principal: Any) -> bool:
    if getattr(principal, "is_system", False):
        return True
    scopes = list(getattr(principal, "scopes", None) or [])
    return any(has_scope(scopes, s) for s in CLOUD_READ_SCOPES)


def _active_rclone_jobs() -> dict[str, dict[str, Any]]:
    """Read in-memory rclone sync jobs without instantiating or touching disk."""
    try:
        from backend.services import rclone_engine

        eng = getattr(rclone_engine, "_rclone_engine", None)
        if eng is None:
            return {}
        out: dict[str, dict[str, Any]] = {}
        for job in eng.get_sync_jobs():
            if isinstance(job, dict) and job.get("id"):
                out[str(job["id"])] = job
        return out
    except (ImportError, AttributeError, RuntimeError, TypeError):
        ignored("sync_hub._active_rclone_jobs")
        return {}


def _syncthing_overview(principal: Any, can_read_path: Any) -> dict[str, Any]:
    """Read Syncthing status without statting any storage pool folders.

    Non-admin adults only see folders mapped to NAS host paths they can read via
    `indexed_path_checker(principal, write=False)` and never see container-internal paths.
    """
    admin = _is_admin(principal)
    who = str(getattr(principal, "username", "") or "").lower()
    cached_cfg = read_json(os.path.join(config.DATA_DIR, "desktop_sync.json"), {})
    if not isinstance(cached_cfg, dict):
        cached_cfg = {}
    kept = cached_cfg.get("computers")
    kept_map: dict[str, dict[str, Any]] = kept if isinstance(kept, dict) else {}

    cached_computers: list[dict[str, Any]] = []
    for did, meta in kept_map.items():
        if not isinstance(meta, dict):
            continue
        owner = str(meta.get("owner") or "").lower()
        if not (admin or (owner and owner == who)):
            continue
        cached_computers.append(
            {
                "id": str(did),
                "name": str(meta.get("name") or str(did)[:7]),
                "owner": owner,
                "state": "offline",
                "folders": [],
            }
        )
    cached_computers.sort(key=lambda item: item["name"].lower())

    out: dict[str, Any] = {
        "installed": False,
        "running": False,
        "connected": bool(cached_cfg.get("key")),
        "device_id": "",
        "web_port": None,
        "problem": "",
        "folders": [],
        "computers": cached_computers,
    }

    if _in_test_mode() and not getattr(desktop_sync.find_server, "_sync_hub_mock", False):
        return out

    try:
        container = desktop_sync.find_server()
    except desktop_sync.SyncError as exc:
        out["problem"] = str(exc)
        return out
    if container is None:
        return out

    out["installed"] = True
    out["running"] = str(container.get("State") or "") == "running"
    out["web_port"] = desktop_sync.published(container)
    if not out["running"] or not out["connected"]:
        return out

    try:
        client = desktop_sync._client(container)
        me = client.call("GET", "/rest/system/status") or {}
        folders_cfg = client.items("/rest/config/folders")
        devices_cfg = client.items("/rest/config/devices")
        links = client.call("GET", "/rest/system/connections") or {}
        online = (links.get("connections") or {}) if isinstance(links, dict) else {}
        mount_table = desktop_sync._mounts(container)

        folder_states: dict[str, str] = {}
        allowed_folder_ids: set[str] = set()
        shown_folders: list[dict[str, Any]] = []
        for folder in folders_cfg:
            fid = str(folder.get("id") or "")
            if not fid:
                continue
            inside = str(folder.get("path") or "")
            nas_path = desktop_sync.on_nas(inside, mount_table)
            if not admin:
                if not nas_path or not can_read_path(nas_path):
                    continue
                exposed_path = nas_path
            else:
                exposed_path = nas_path or inside
            allowed_folder_ids.add(fid)
            st = client.call("GET", "/rest/db/status", {"folder": fid})
            state = desktop_sync._folder_state(st)
            folder_states[fid] = state
            shown_folders.append(
                {
                    "id": fid,
                    "path": exposed_path,
                    "label": str(folder.get("label") or fid),
                    "state": state,
                }
            )

        live_computers: list[dict[str, Any]] = []
        my_id = str(me.get("myID") or "")
        for dev in devices_cfg:
            did = str(dev.get("deviceID") or "")
            if not did or did == my_id:
                continue
            owner = str((kept_map.get(did) or {}).get("owner") or "").lower()
            if not (admin or (owner and owner == who)):
                continue
            theirs = [
                f
                for f in folders_cfg
                if str(f.get("id") or "") in allowed_folder_ids
                and any(e.get("deviceID") == did for e in (f.get("devices") or []))
            ]
            labels = [str(f.get("label") or f.get("id") or "") for f in theirs]
            is_up = bool((online.get(did) or {}).get("connected"))
            completion = client.call("GET", "/rest/db/completion", {"device": did}) if is_up else {}
            f_states = [folder_states[str(f.get("id"))] for f in theirs if str(f.get("id")) in folder_states]
            live_computers.append(
                {
                    "id": did,
                    "name": str(dev.get("name") or (kept_map.get(did) or {}).get("name") or did[:7]),
                    "owner": owner,
                    "state": desktop_sync._device_state(is_up, completion, f_states),
                    "folders": sorted(labels, key=str.lower),
                }
            )
        live_computers.sort(key=lambda item: item["name"].lower())
        out.update(
            connected=True,
            device_id=my_id,
            folders=shown_folders,
            computers=live_computers,
        )
    except desktop_sync.Refused as exc:
        out["connected"] = False
        out["problem"] = str(exc)
    except desktop_sync.SyncError as exc:
        out["problem"] = str(exc)
    return out


def _webdav_overview(principal: Any) -> dict[str, Any]:
    """Read WebDAV configuration & running flag without waking storage disks."""
    cfg = read_json(config.WEBDAV_CONFIG_FILE, {})
    if not isinstance(cfg, dict):
        cfg = {}
    running = False
    try:
        from backend.services import webdav_engine

        eng = getattr(webdav_engine, "_webdav_engine", None)
        if eng is not None:
            running = bool(eng.is_running())
    except (ImportError, AttributeError, RuntimeError):
        ignored("sync_hub._webdav_overview")
    username = str(getattr(principal, "username", "") or cfg.get("username") or "")
    port = int(cfg.get("port") or config.WEBDAV_PORT)
    return {
        "enabled": bool(cfg.get("enabled", False)),
        "running": running,
        "port": port,
        "proxy_url": "/webdav/",
        "username": username,
        "read_only": bool(cfg.get("read_only", False)),
    }


def _normalize_conflict(raw: dict[str, Any]) -> dict[str, Any]:
    raw_nas_v = raw.get("nas_version")
    nas_raw: dict[str, Any] = raw_nas_v if isinstance(raw_nas_v, dict) else {}
    raw_other_v = raw.get("other_version")
    other_raw: dict[str, Any] = raw_other_v if isinstance(raw_other_v, dict) else {}
    path = str(raw.get("path") or nas_raw.get("path") or "")
    filename = str(raw.get("filename") or os.path.basename(path) or "unknown")
    return {
        "id": str(raw.get("id") or ""),
        "pair_id": str(raw.get("pair_id") or ""),
        "pair_name": str(raw.get("pair_name") or raw.get("pair_id") or ""),
        "path": path,
        "filename": filename,
        "source": "device" if str(raw.get("source") or "").lower() == "device" else "cloud",
        "source_label": str(raw.get("source_label") or ("Device" if raw.get("source") == "device" else "Cloud")),
        "nas_version": {
            "path": str(nas_raw.get("path") or path),
            "size": max(0, int(nas_raw.get("size") or 0)),
            "mtime": float(nas_raw.get("mtime") or 0.0),
            "label": str(nas_raw.get("label") or "NAS"),
        },
        "other_version": {
            "path": str(other_raw.get("path") or ""),
            "size": max(0, int(other_raw.get("size") or 0)),
            "mtime": float(other_raw.get("mtime") or 0.0),
            "label": str(other_raw.get("label") or raw.get("source_label") or "Remote"),
        },
        "detected_at": float(raw.get("detected_at") or 0.0),
        "status": str(raw.get("status") or "pending"),
    }


def _conflict_visible_to(conflict: dict[str, Any], can_read_path: Any) -> bool:
    nas_path = str((conflict.get("nas_version") or {}).get("path") or conflict.get("path") or "").strip()
    other_path = str((conflict.get("other_version") or {}).get("path") or "").strip()
    if not nas_path:
        return False
    if not can_read_path(nas_path):
        return False
    return not other_path or bool(can_read_path(other_path))


def get_overview(principal: Any) -> dict[str, Any]:
    """Build the unified, spindown-safe Sync Hub overview for the signed-in user."""
    username = str(getattr(principal, "username", "") or "")
    role_id = str(getattr(principal, "role_id", "") or "").lower()
    scopes = list(getattr(principal, "scopes", None) or [])
    is_admin = has_scope(scopes, "system:config")
    cloud_manage = can_manage_cloud(principal)
    view_all_cloud = _can_view_all_cloud_pairs(principal)
    can_read_path = path_access.indexed_path_checker(principal, write=False)

    state = _load_state()
    paused_map: dict[str, bool] = state["paused_pairs"]
    filters_map: dict[str, list[str]] = state["ignore_filters"]
    dir_map: dict[str, str] = state["directions"]
    sections = remote_guard.conf_sections(config.RCLONE_CONFIG_FILE)
    active_jobs = _active_rclone_jobs()

    cloud_pairs: list[dict[str, Any]] = []
    for pair in two_way_sync.list_pairs():
        pid = str(pair.get("id") or "")
        if not pid:
            continue
        local_path = str(pair.get("local") or "")
        if not view_all_cloud and (not local_path or not can_read_path(local_path)):
            continue
        remote_spec = str(pair.get("remote") or "")
        rtype, provider = _provider_for_remote(remote_spec, sections)
        paused = bool(paused_map.get(pid, False))
        job = active_jobs.get(pid)
        running = bool(pair.get("running")) or bool(job and job.get("status") == "running")
        last_result = str(pair.get("last_result") or "")
        result_code = str(pair.get("last_result_code") or "")
        pair_state = str(pair.get("state") or "new")
        if running:
            status = "syncing"
        elif paused:
            status = "paused"
        elif _is_blocked_result(last_result, result_code):
            status = "waiting_drive"
        elif last_result and last_result != "ok":
            status = "error"
        elif pair_state == "active":
            status = "idle"
        else:
            status = "pending_preview"
        direction = str(pair.get("direction") or dir_map.get(pid) or "two-way")
        if direction not in ("two-way", "push", "pull"):
            direction = "two-way"
        conflict_policy = str(pair.get("conflict_policy") or "keep_both")
        if conflict_policy not in two_way_sync.VALID_CONFLICT_POLICIES:
            conflict_policy = "keep_both"
        every_hours = int(pair.get("every_hours") or 6)
        max_delete = max(1, min(int(pair.get("max_delete") or 25), 100))
        raw_filters = pair["ignore_filters"] if "ignore_filters" in pair else (filters_map.get(pid) or [])
        ignore_filters = [str(x) for x in raw_filters if isinstance(x, str) and x.strip()]
        preview_data = pair.get("preview") if isinstance(pair.get("preview"), dict) else None
        last_summary = pair.get("last_summary") if isinstance(pair.get("last_summary"), dict) else None
        cloud_pairs.append(
            {
                "id": pid,
                "name": str(pair.get("name") or pid),
                "provider": provider,
                "remote_type": rtype,
                "local_path": local_path,
                "remote_path": remote_spec,
                "direction": direction,
                "conflict_policy": conflict_policy,
                "every_hours": every_hours,
                "max_delete": max_delete,
                "last_sync": pair.get("last_run"),
                "ignore_filters": ignore_filters,
                "status": status,
                "state": pair_state,
                "paused": paused,
                "running": running,
                "last_result": last_result,
                "last_result_code": str(pair.get("last_result_code") or ""),
                "preview": preview_data,
                "last_summary": last_summary,
                "can_run": cloud_manage and pair_state == "active" and not paused and not running,
                # while it runs: how fast so far, from the stats rclone writes every few seconds
                "speed": sync_speed.live(pid) if running else None,
            }
        )
    cloud_pairs.sort(key=lambda item: item["name"].lower())

    configured_remotes = [
        {
            "name": str(entry.get("name") or ""),
            "owner": str(entry.get("owner") or ""),
            "kind": str(entry.get("kind") or "cloud"),
            "type": str(entry.get("type") or ""),
            "provider": PROVIDER_LABELS.get(
                str(entry.get("type") or "").lower(), str(entry.get("provider") or entry.get("type") or "Cloud")
            ),
            "is_mounted": bool(entry.get("is_mounted")),
            "state": str(entry.get("state") or ""),
        }
        for entry in cloud_folders.visible(username, role_id, is_admin)
        if entry.get("kind") == "cloud"
    ]

    syncthing = _syncthing_overview(principal, can_read_path)
    webdav = _webdav_overview(principal)

    store = _load_conflicts_store()
    normalized = [_normalize_conflict(c) for c in store["conflicts"]]
    visible_conflicts = [c for c in normalized if _conflict_visible_to(c, can_read_path)]
    pending_conflicts = [c for c in visible_conflicts if c["status"] == "pending"]
    pending_conflicts.sort(key=lambda item: item["detected_at"], reverse=True)
    resolved_count = sum(1 for c in visible_conflicts if c["status"] == "resolved")

    active_cloud = sum(1 for p in cloud_pairs if p["status"] == "syncing")
    active_devices = sum(1 for d in syncthing["computers"] if d.get("state") == "syncing")
    active_count = active_cloud + active_devices

    failed_count = sum(1 for p in cloud_pairs if p["status"] == "error")
    all_paused = bool(cloud_pairs) and all(p["paused"] for p in cloud_pairs)
    can_resolve = is_admin or has_scope(scopes, "shares:manage") or has_scope(scopes, "shares:user_write")
    return {
        "active_count": active_count,
        "is_syncing": active_count > 0,
        "conflict_count": len(pending_conflicts),
        "resolved_count": resolved_count,
        "failed_count": failed_count,
        "all_paused": all_paused,
        "bandwidth": state["bandwidth"],
        "spindown_safe": True,
        "cloud_pairs": cloud_pairs,
        "configured_remotes": configured_remotes,
        "devices": {
            "syncthing": syncthing,
            "webdav": webdav,
        },
        "conflicts": pending_conflicts,
        "capabilities": {
            "can_manage_cloud": cloud_manage,
            "can_manage_devices": can_resolve,
            "can_resolve_conflicts": can_resolve,
            "is_admin": is_admin,
            "webdav_url": webdav["proxy_url"],
        },
    }


def _allowed_roots() -> list[str]:
    roots = [r for r in (getattr(config, "ALLOWED_BROWSE_ROOTS", None) or []) if isinstance(r, str) and r.strip()]
    if not roots and getattr(config, "POOL_PATH", None):
        roots = [config.POOL_PATH]
    return roots


def _reject_symlink(raw_path: str) -> None:
    """Refuse symlinks at the target or any intermediate component inside a browse root."""
    norm = os.path.normpath(raw_path)
    if os.path.islink(norm):
        raise ValueError("Conflict file path must not be a symbolic link.")
    for root in _allowed_roots():
        root_norm = os.path.normpath(root)
        if norm == root_norm or norm.startswith(root_norm.rstrip(os.sep) + os.sep):
            rel = os.path.relpath(norm, root_norm)
            cur = root_norm
            for part in rel.split(os.sep):
                if not part or part == ".":
                    continue
                cur = os.path.join(cur, part)
                if os.path.islink(cur):
                    raise ValueError("Conflict file path must not traverse a symbolic link.")
            break


def _checked_conflict_path(path: str, principal: Any) -> str:
    """Validate a conflict file path strictly inside allowed share roots and user write permissions."""
    if not path or "\x00" in path:
        raise ValueError("Invalid conflict file path.")
    parts = path.replace("\\", "/").split("/")
    if ".." in parts:
        raise ValueError("Conflict file path must not contain parent traversal.")
    _reject_symlink(path)
    resolved = resolve_within(path, _allowed_roots())
    if not resolved:
        raise ValueError("Conflict file path is outside allowed storage folders.")
    path_access.refuse_system_folder(resolved)
    path_access.refuse_encrypted_mount(resolved)
    path_access.check_user_path_access(resolved, principal, write=True)
    return resolved


def _safe_move(src: str, dst: str) -> None:
    """Atomically replace `dst` with `src`, falling back cleanly across mount boundaries (EXDEV)."""
    dst_dir = os.path.dirname(dst)
    owned.make_dirs(dst_dir)
    try:
        os.replace(src, dst)
        owned.like_folder(dst)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    fd, tmp_path = tempfile.mkstemp(prefix=".kb-sync-", dir=dst_dir)
    try:
        with os.fdopen(fd, "wb") as out_f, open(src, "rb") as in_f:
            shutil.copyfileobj(in_f, out_f)
            out_f.flush()
            os.fsync(out_f.fileno())
        os.replace(tmp_path, dst)
        owned.like_folder(dst)
    except OSError:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    os.unlink(src)


def _is_blocked_result(last_result: str, result_code: str = "") -> bool:
    if result_code in two_way_sync.BLOCKED_CODES:
        return True
    low = (last_result or "").lower()
    return "disk is asleep" in low or "encrypted folder and is locked" in low or "frozen by the ransomware guard" in low


def _strip_bisync_path_suffix(path: str) -> tuple[str, bool]:
    """Strip rclone bisync .path1/.path2 (or ..path1/..path2) suffix to restore the original filename."""
    for suffix in ("..path1", "..path2", ".path1", ".path2"):
        if path.endswith(suffix) and len(path) > len(suffix):
            return path[: -len(suffix)], True
    stem, ext = os.path.splitext(path)
    if ext:
        for suffix in ("..path1", "..path2", ".path1", ".path2"):
            if stem.endswith(suffix) and len(stem) > len(suffix):
                return f"{stem[: -len(suffix)]}{ext}", True
    return path, False


def _unique_copy_path(base_path: str) -> str:
    directory, filename = os.path.split(base_path)
    stem, ext = os.path.splitext(filename)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    candidate = os.path.join(directory, f"{stem} (sync copy {stamp}){ext}")
    counter = 2
    while os.path.exists(candidate):
        candidate = os.path.join(directory, f"{stem} (sync copy {stamp}-{counter}){ext}")
        counter += 1
    return candidate


@json_locked(lambda *a, **k: _conflicts_file())
def record_conflict(
    pair_id: str,
    pair_name: str,
    nas_path: str,
    other_path: str,
    *,
    source: str = "cloud",
    source_label: str = "Cloud",
    nas_size: int = 0,
    nas_mtime: float = 0.0,
    other_size: int = 0,
    other_mtime: float = 0.0,
    conflict_id: str | None = None,
    dedupe: bool = False,
) -> dict[str, Any]:
    """Atomically append (or deduplicate) a pending sync conflict in `DATA_DIR/sync_conflicts.json`."""
    store = _load_conflicts_store()
    if dedupe:
        for existing in store["conflicts"]:
            if str(existing.get("status") or "pending") != "pending":
                continue
            e_nas = str((existing.get("nas_version") or {}).get("path") or existing.get("path") or "")
            e_other = str((existing.get("other_version") or {}).get("path") or "")
            if str(existing.get("pair_id") or "") == pair_id and e_nas == nas_path and e_other == other_path:
                existing["nas_version"] = {"path": nas_path, "size": nas_size, "mtime": nas_mtime, "label": "NAS"}
                existing["other_version"] = {
                    "path": other_path,
                    "size": other_size,
                    "mtime": other_mtime,
                    "label": source_label,
                }
                existing["detected_at"] = time.time()
                atomic_write_json(_conflicts_file(), store)
                return _normalize_conflict(existing)
    cid = conflict_id or f"conf-{uuid.uuid4().hex[:12]}"
    if not _CONFLICT_ID_RE.match(cid):
        raise ValueError("Invalid conflict ID.")
    entry = _normalize_conflict(
        {
            "id": cid,
            "pair_id": pair_id,
            "pair_name": pair_name or pair_id,
            "path": nas_path,
            "filename": os.path.basename(nas_path) or "conflict",
            "source": source,
            "source_label": source_label,
            "nas_version": {"path": nas_path, "size": nas_size, "mtime": nas_mtime, "label": "NAS"},
            "other_version": {"path": other_path, "size": other_size, "mtime": other_mtime, "label": source_label},
            "detected_at": time.time(),
            "status": "pending",
        }
    )
    store["conflicts"].append(entry)
    atomic_write_json(_conflicts_file(), store)
    return entry


@json_locked(lambda *a, **k: _conflicts_file())
def resolve_conflict(conflict_id: str, resolution: str, principal: Any) -> dict[str, Any]:
    """Resolve a pending sync conflict with keep_nas, keep_device, or keep_both."""
    if not _CONFLICT_ID_RE.match(conflict_id or ""):
        raise ValueError("Invalid conflict ID.")
    if resolution not in VALID_RESOLUTIONS:
        raise ValueError("Resolution must be keep_nas, keep_device, or keep_both.")

    store = _load_conflicts_store()
    target: dict[str, Any] | None = None
    for item in store["conflicts"]:
        if str(item.get("id") or "") == conflict_id:
            target = item
            break
    if target is None:
        raise KeyError("Conflict not found.")
    if str(target.get("status") or "pending") != "pending":
        raise SyncConflictError("Conflict has already been resolved.")

    raw_nas_info = target.get("nas_version")
    nas_info: dict[str, Any] = raw_nas_info if isinstance(raw_nas_info, dict) else {}
    raw_other_info = target.get("other_version")
    other_info: dict[str, Any] = raw_other_info if isinstance(raw_other_info, dict) else {}
    raw_nas = str(nas_info.get("path") or target.get("path") or "").strip()
    raw_other = str(other_info.get("path") or "").strip()

    nas_real = _checked_conflict_path(raw_nas, principal) if raw_nas else ""
    other_real = _checked_conflict_path(raw_other, principal) if raw_other else ""

    orig_candidate, is_bisync = _strip_bisync_path_suffix(nas_real) if nas_real else ("", False)
    target_real = _checked_conflict_path(orig_candidate, principal) if (is_bisync and orig_candidate) else nas_real

    kept_path = target_real or nas_real or raw_nas
    if resolution == "keep_nas":
        if not nas_real or not os.path.isfile(nas_real):
            raise FileNotFoundError("The NAS file for this conflict no longer exists on disk.")
        if other_real and other_real != nas_real and os.path.isfile(other_real):
            os.unlink(other_real)
        if is_bisync and target_real and target_real != nas_real:
            _safe_move(nas_real, target_real)
            kept_path = target_real
    elif resolution == "keep_device":
        if not other_real or not os.path.isfile(other_real):
            raise FileNotFoundError("The device or cloud conflict copy no longer exists on disk.")
        if not target_real:
            raise ValueError("Conflict is missing a target NAS path.")
        if other_real != target_real:
            _safe_move(other_real, target_real)
        if is_bisync and nas_real and nas_real != target_real and os.path.isfile(nas_real):
            os.unlink(nas_real)
        kept_path = target_real
    elif resolution == "keep_both":
        if not nas_real or not os.path.isfile(nas_real):
            raise FileNotFoundError("The NAS file for this conflict no longer exists on disk.")
        if not other_real or not os.path.isfile(other_real):
            raise FileNotFoundError("The device or cloud conflict copy no longer exists on disk.")
        if is_bisync and target_real and target_real != nas_real:
            _safe_move(nas_real, target_real)
        dest = _unique_copy_path(target_real or nas_real)
        checked_dest = _checked_conflict_path(dest, principal)
        if other_real != checked_dest:
            _safe_move(other_real, checked_dest)
        kept_path = checked_dest

    username = str(getattr(principal, "username", "") or "")
    target["status"] = "resolved"
    target["resolution"] = resolution
    target["resolved_by"] = username
    target["resolved_at"] = time.time()
    target["kept_path"] = kept_path
    atomic_write_json(_conflicts_file(), store)

    can_read_path = path_access.indexed_path_checker(principal, write=False)
    remaining = sum(
        1
        for item in store["conflicts"]
        if str(item.get("status") or "pending") == "pending"
        and _conflict_visible_to(_normalize_conflict(item), can_read_path)
    )
    return {
        "status": "ok",
        "conflict_id": conflict_id,
        "resolution": resolution,
        "kept_path": kept_path,
        "remaining_conflicts": remaining,
    }


def _find_pair_or_404(pair_id: str) -> dict[str, Any]:
    if not _PAIR_ID_RE.match(pair_id or ""):
        raise ValueError("Invalid sync pair ID.")
    return two_way_sync.get_pair(pair_id)


@json_locked(lambda *a, **k: _state_file())
def set_pair_paused(pair_id: str, paused: bool, principal: Any) -> dict[str, Any]:
    """Pause or resume a cloud sync pair atomically (requires cloud-write scopes)."""
    if not can_manage_cloud(principal):
        raise PermissionError("Managing cloud sync pairs requires administrator or storage/backup write permission.")
    pair = _find_pair_or_404(pair_id)
    state = _load_state()
    state["paused_pairs"][pair_id] = bool(paused)
    atomic_write_json(_state_file(), state)

    try:
        from backend.services import rclone_engine

        eng = getattr(rclone_engine, "_rclone_engine", None)
        if eng is not None and eng.get_sync_job(pair_id) is not None:
            eng.pause_sync(pair_id, bool(paused))
    except (ImportError, AttributeError, OSError, RuntimeError):
        ignored("sync_hub.set_pair_paused.rclone")

    running = pair_id in two_way_sync._RUNNING
    pair_status = (
        "syncing"
        if running
        else ("paused" if paused else ("idle" if pair.get("state") == "active" else "pending_preview"))
    )
    return {
        "status": "ok",
        "pair_id": pair_id,
        "paused": bool(paused),
        "pair_status": pair_status,
    }


@json_locked(lambda *a, **k: _state_file())
def _record_trigger(pair_id: str) -> None:
    state = _load_state()
    state["last_triggered"][pair_id] = time.time()
    atomic_write_json(_state_file(), state)


def run_pair(pair_id: str, principal: Any) -> dict[str, Any]:
    """Trigger an on-demand sync run for an approved, unpaused cloud pair (requires cloud-write scopes)."""
    if not can_manage_cloud(principal):
        raise PermissionError("Running cloud sync pairs requires administrator or storage/backup write permission.")
    pair = _find_pair_or_404(pair_id)
    if pair.get("last_result_code") == two_way_sync.FOLDER_MOVED:
        raise SyncConflictError(two_way_sync.MOVED_TEXT)
    state = _load_state()
    if state["paused_pairs"].get(pair_id):
        raise SyncConflictError("This sync pair is paused. Resume it before syncing.")
    if pair.get("state") != "active":
        raise ValueError("Preview and approve this sync pair before running it.")
    if pair_id in two_way_sync._RUNNING:
        raise SyncConflictError("This sync pair is already running.")

    blocked_hit = two_way_sync.blocked_info(pair)
    if blocked_hit:
        code, why = blocked_hit
        two_way_sync.record_blocked(pair, code, why, kind="run")
        raise SyncConflictError(why)

    _record_trigger(pair_id)
    if _in_test_mode():
        return {"status": "queued", "pair_id": pair_id, "simulated": True}
    try:  # its folder here is the one it was set up with, before the run starts in the background
        two_way_sync.check_folder(pair_id)
    except two_way_sync.FolderMoved as exc:
        raise SyncConflictError(str(exc)) from None

    threading.Thread(target=two_way_sync._safe_run, args=(pair_id,), daemon=True, name=f"SyncHub-{pair_id}").start()
    return {"status": "started", "pair_id": pair_id, "simulated": False}


def preview_pair(pair_id: str, principal: Any) -> dict[str, Any]:
    """Run an in-app dry-run preview for a cloud sync pair (requires cloud-write scopes)."""
    if not can_manage_cloud(principal):
        raise PermissionError("Previewing cloud sync pairs requires administrator or storage/backup write permission.")
    _find_pair_or_404(pair_id)
    if pair_id in two_way_sync._RUNNING:
        raise SyncConflictError("This sync pair is currently running.")
    try:
        summary = two_way_sync.preview(pair_id)
    except (two_way_sync.FolderMoved, two_way_sync.SyncBlocked) as exc:
        raise SyncConflictError(str(exc)) from None
    return {"pair_id": pair_id, **summary}


def approve_pair(pair_id: str, principal: Any) -> dict[str, Any]:
    """Approve a previewed cloud sync pair so it becomes active (requires cloud-write scopes)."""
    if not can_manage_cloud(principal):
        raise PermissionError("Approving cloud sync pairs requires administrator or storage/backup write permission.")
    _find_pair_or_404(pair_id)
    pair = two_way_sync.approve(pair_id)
    return {"status": "ok", "pair_id": pair_id, "state": str(pair.get("state") or "active")}


@json_locked(lambda *a, **k: _state_file())
def delete_pair(pair_id: str, principal: Any) -> dict[str, Any]:
    """Delete a cloud sync pair and clean its Sync Hub metadata atomically."""
    if not can_manage_cloud(principal):
        raise PermissionError("Deleting cloud sync pairs requires administrator or storage/backup write permission.")
    if not _PAIR_ID_RE.match(pair_id or ""):
        raise ValueError("Invalid sync pair ID.")
    if pair_id in two_way_sync._RUNNING:
        raise SyncConflictError("Cannot forget a sync pair while it is running.")
    if not two_way_sync.delete_pair(pair_id):
        raise KeyError("No such sync.")
    state = _load_state()
    for bucket in ("paused_pairs", "ignore_filters", "directions", "last_triggered"):
        state[bucket].pop(pair_id, None)
    atomic_write_json(_state_file(), state)
    return {"status": "deleted", "pair_id": pair_id}


@json_locked(lambda *a, **k: _state_file())
def set_bandwidth(policy: dict[str, Any], principal: Any) -> dict[str, Any]:
    """Persist global rclone bandwidth speed limit and quiet-hours schedule (0o600)."""
    if not can_manage_cloud(principal):
        raise PermissionError(
            "Changing sync bandwidth limits requires administrator or storage/backup write permission."
        )
    clean = two_way_sync.validate_bandwidth_policy(policy)
    state = _load_state()
    state["bandwidth"] = clean
    atomic_write_json(_state_file(), state)
    return {
        "status": "ok",
        "bandwidth": clean,
        "spec": two_way_sync.format_bwlimit_spec(clean),
    }


@json_locked(lambda *a, **k: _state_file())
def set_all_pairs_paused(paused: bool, principal: Any) -> dict[str, Any]:
    """Pause or resume all configured cloud sync pairs atomically."""
    if not can_manage_cloud(principal):
        raise PermissionError("Managing cloud sync pairs requires administrator or storage/backup write permission.")
    state = _load_state()
    pair_ids = [str(p.get("id") or "") for p in two_way_sync.list_pairs() if p.get("id")]
    for pid in pair_ids:
        state["paused_pairs"][pid] = bool(paused)
    atomic_write_json(_state_file(), state)

    try:
        from backend.services import rclone_engine

        eng = getattr(rclone_engine, "_rclone_engine", None)
        if eng is not None:
            for pid in pair_ids:
                if eng.get_sync_job(pid) is not None:
                    eng.pause_sync(pid, bool(paused))
    except (ImportError, AttributeError, OSError, RuntimeError):
        ignored("sync_hub.set_all_pairs_paused.rclone")

    return {
        "status": "ok",
        "paused": bool(paused),
        "count": len(pair_ids),
        "pair_ids": pair_ids,
    }


def retry_failed_pairs(principal: Any) -> dict[str, Any]:
    """Trigger an on-demand retry for all active, unpaused, non-running pairs in error state."""
    if not can_manage_cloud(principal):
        raise PermissionError("Retrying cloud sync pairs requires administrator or storage/backup write permission.")
    state = _load_state()
    paused_map = state["paused_pairs"]
    started: list[str] = []
    in_test = _in_test_mode()
    for pair in sorted(two_way_sync.list_pairs(), key=lambda p: str(p.get("id") or "")):
        pid = str(pair.get("id") or "")
        if not pid:
            continue
        last_result = str(pair.get("last_result") or "")
        result_code = str(pair.get("last_result_code") or "")
        if pair.get("state") != "active" or paused_map.get(pid) or pid in two_way_sync._RUNNING:
            continue
        if not last_result or last_result == "ok" or _is_blocked_result(last_result, result_code):
            continue
        _record_trigger(pid)
        started.append(pid)
        if not in_test:
            threading.Thread(
                target=two_way_sync._safe_run,
                args=(pid,),
                daemon=True,
                name=f"SyncHub-{pid}",
            ).start()
    return {
        "status": "ok",
        "started": len(started),
        "pair_ids": started,
        "simulated": bool(in_test),
    }


def get_history(principal: Any, *, pair_id: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Return bounded sync run history filtered by readable share paths (zero pool disk touches)."""
    if pair_id is not None and pair_id != "":
        if not _PAIR_ID_RE.match(pair_id):
            raise ValueError("Invalid sync pair ID.")
    safe_limit = max(1, min(int(limit or 50), two_way_sync.HISTORY_MAX))
    can_read_path = path_access.indexed_path_checker(principal, write=False)
    is_admin = _is_admin(principal)
    filtered: list[dict[str, Any]] = []
    for entry in two_way_sync.list_history():
        if pair_id and str(entry.get("pair_id") or "") != pair_id:
            continue
        lp = str(entry.get("local_path") or "")
        if lp:
            if not can_read_path(lp):
                continue
        elif not is_admin:
            continue
        filtered.append(entry)
    return {"runs": filtered[:safe_limit], "total": len(filtered)}


def _check_remote_spec(remote: str) -> str:
    raw = (remote or "").strip()
    if not raw or raw.startswith("/"):
        raise ValueError("Enter a cloud folder in remote:path format.")
    from backend.services import rclone_engine

    eng = getattr(rclone_engine, "_rclone_engine", None)
    if eng is not None and getattr(eng, "config_file", None) == config.RCLONE_CONFIG_FILE:
        spec = eng.checked_location(raw)
    else:
        proxy = SimpleNamespace(
            config_file=config.RCLONE_CONFIG_FILE,
            _REMOTE_SPEC_RE=rclone_engine.RcloneEngine._REMOTE_SPEC_RE,
        )
        spec = rclone_engine.RcloneEngine.checked_location(proxy, raw)  # type: ignore[arg-type]
    if spec.startswith("/"):
        raise ValueError("Enter a cloud folder in remote:path format.")
    return spec


def _probe_error_tail(res: Any) -> str:
    text = ((getattr(res, "stderr", "") or "") + "\n" + (getattr(res, "stdout", "") or "")).strip()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return f"rclone exited with {getattr(res, 'returncode', 1)}"
    err_lines = [line for line in lines if "ERROR" in line or "Failed" in line or "not found" in line.lower()]
    return (err_lines[-1] if err_lines else lines[-1])[:300]


def test_remote(remote: str, principal: Any, run: Any = None) -> dict[str, Any]:
    """Verify a configured cloud remote and target folder with zero local storage disk access."""
    if not can_manage_cloud(principal):
        raise PermissionError("Testing cloud remotes requires administrator or storage/backup write permission.")
    spec = _check_remote_spec(remote)
    remote_name, subpath = spec.split(":", 1)
    subpath = subpath.strip("/")

    if _in_test_mode() and run is None and not getattr(two_way_sync.run_rclone_probe, "_sync_hub_mock", False):
        return {
            "ok": True,
            "remote_reachable": True,
            "folder_exists": True,
            "will_create": False,
            "sample_dirs": ["Documents", "Photos"],
            "error": "",
        }

    base_args = [
        "lsf",
        "--max-depth",
        "1",
        "--contimeout",
        "6s",
        "--timeout",
        "10s",
        "--retries",
        "1",
        "--config",
        config.RCLONE_CONFIG_FILE,
    ]
    probe_kwargs = {"run": run} if run is not None else {}
    try:
        res = two_way_sync.run_rclone_probe([*base_args, "--", spec], timeout=12, **probe_kwargs)
    except OSError as exc:
        return {
            "ok": False,
            "remote_reachable": False,
            "folder_exists": False,
            "will_create": False,
            "sample_dirs": [],
            "error": str(exc)[:300],
        }
    if getattr(res, "returncode", 1) == 0:
        dirs = [line.rstrip("/") for line in (getattr(res, "stdout", "") or "").splitlines() if line.endswith("/")][:12]
        return {
            "ok": True,
            "remote_reachable": True,
            "folder_exists": True,
            "will_create": False,
            "sample_dirs": dirs,
            "error": "",
        }

    err = _probe_error_tail(res)
    missing_hints = ("not found", "doesn't exist", "does not exist", "directory not found", "no such")
    if subpath and any(h in err.lower() for h in missing_hints):
        try:
            root_res = two_way_sync.run_rclone_probe(
                [*base_args, "--dirs-only", "--", f"{remote_name}:"], timeout=12, **probe_kwargs
            )
        except OSError as exc:
            return {
                "ok": False,
                "remote_reachable": False,
                "folder_exists": False,
                "will_create": False,
                "sample_dirs": [],
                "error": str(exc)[:300],
            }
        if getattr(root_res, "returncode", 1) == 0:
            root_dirs = [
                line.rstrip("/") for line in (getattr(root_res, "stdout", "") or "").splitlines() if line.strip()
            ][:12]
            return {
                "ok": True,
                "remote_reachable": True,
                "folder_exists": False,
                "will_create": True,
                "sample_dirs": root_dirs,
                "error": "",
            }
        return {
            "ok": False,
            "remote_reachable": False,
            "folder_exists": False,
            "will_create": False,
            "sample_dirs": [],
            "error": _probe_error_tail(root_res),
        }

    return {
        "ok": False,
        "remote_reachable": False,
        "folder_exists": False,
        "will_create": False,
        "sample_dirs": [],
        "error": err,
    }


def _record_pair_conflict(
    pair: dict[str, Any],
    nas_path: str,
    other_path: str,
    *,
    nas_size: int = 0,
    nas_mtime: float = 0.0,
    other_size: int = 0,
    other_mtime: float = 0.0,
) -> dict[str, Any]:
    sections = remote_guard.conf_sections(config.RCLONE_CONFIG_FILE)
    _rtype, provider_label = _provider_for_remote(str(pair.get("remote") or ""), sections)
    return record_conflict(
        str(pair.get("id") or ""),
        str(pair.get("name") or pair.get("id") or ""),
        nas_path,
        other_path,
        source="cloud",
        source_label=provider_label,
        nas_size=nas_size,
        nas_mtime=nas_mtime,
        other_size=other_size,
        other_mtime=other_mtime,
        dedupe=True,
    )


two_way_sync.register_conflict_recorder(_record_pair_conflict)
