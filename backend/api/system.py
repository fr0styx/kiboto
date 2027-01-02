import asyncio
import functools
import io
import json
import os
import platform
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime, timezone
from typing import Any, Optional

import aiofiles
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import backend.config as config
from backend import __version__, legacy_names, runtime
from backend import settings as _settings
from backend.api_tokens import load_tokens, revoke_token
from backend.auth import AuthenticatedPrincipal, get_current_principal, refuse_unless_person, require_scope
from backend.config import (
    ALLOWED_BROWSE_ROOTS,
    BUTTON_CFG_FILE,
    DASH_LAYOUT_FILE,
    EVENTS_FILE,
    FAN_STATE_FILE,
    POOL_PATH,
    docker_sock,
    logger,
)
from backend.confirmations import confirm_or_raise, require_confirmation
from backend.db import query_copy_history
from backend.fsutil import atomic_write_json, json_locked, read_json, resolve_within, root_for
from backend.hardware import usb_mount
from backend.hardware.disks import is_drive_asleep, locate_disk, read_smart_detail, run_disk_smart_test
from backend.hardware.docker_stats import container_action, read_docker_containers
from backend.hardware.memory import read_mem
from backend.hardware.pal_storage import get_storage_platform
from backend.hardware.screen import get_screen_state, idle_after, note_activity, save_screen_state
from backend.hardware.storage import get_current_layout
from backend.hardware.unraid import read_unraid_status
from backend.hardware.ups import read_ups_status
from backend.ignored_errors import ignored
from backend.logging_config import get_recent_logs, in_this_request, sanitize_dict, sanitize_string
from backend.models.schemas import (
    ButtonConfigRequest,
    CopyConfirmRequest,
    DiskSmartTestRequest,
    DockerActionRequest,
    EjectMediaRequest,
    LayoutRequest,
    LcdPageRequest,
    MkdirRequest,
    ScreenConfigRequest,
    StartCopyRequest,
    StateRequest,
    SystemProfileRequest,
)
from backend.paging import PageParams
from backend.services.broadcaster import broadcaster
from backend.services.copy_engine import _do_copy, copy_dest
from backend.services.notifications import DEFAULT_NOTIFICATION_CONFIG, NOTIFICATIONS_FILE
from backend.settings import test_mode
from backend.state import Z_STATE, add_event, event_text

router = APIRouter(tags=["System & Storage"])


_PROCESS_STARTED = time.time()


def _image_variant() -> str:
    from backend.config import IMAGE_VARIANT

    return IMAGE_VARIANT


def _daemon_status() -> dict:
    from backend.services.supervisor import daemon_status

    return daemon_status()


# a new one at every start: an open page tells a Kiboto that restarted from one still running. It says
# nothing about the machine (no time, no process number)
RUN_ID = secrets.token_hex(4)
HEALTH_STARTUP_GRACE_SECS = 60.0
# the users database is opened at most every 5 minutes for the health probe while it is fine;
# a failure is looked at again on every probe (PERF-30)
DB_CHECK_EVERY_SECS = 300.0
_DB_CHECK: dict = {"state": "", "at": 0.0}


def _health_checks() -> dict[str, str]:
    """ok / starting / failed for each part the app can't work without (OPS-21)."""
    checks: dict[str, str] = {}
    hb = Z_STATE.collector_heartbeat
    if hb and time.time() - hb <= config.COLLECTOR_WATCHDOG_SECS:
        checks["collector"] = "ok"
    elif not hb and time.time() - _PROCESS_STARTED < HEALTH_STARTUP_GRACE_SECS:
        checks["collector"] = "starting"
    else:
        checks["collector"] = "failed"
    now = time.time()
    if now - _DB_CHECK["at"] >= DB_CHECK_EVERY_SECS or _DB_CHECK["state"] != "ok":
        try:
            from backend.users_db import users_db_session

            with users_db_session(None, readonly=True) as conn:
                conn.execute("SELECT count(*) FROM users").fetchone()  # a real table, not just a file
            _DB_CHECK.update(state="ok", at=now)
        except Exception:
            _DB_CHECK.update(state="failed", at=now)
    checks["database"] = _DB_CHECK["state"]
    checks["data_dir"] = "ok" if os.access(config.DATA_DIR, os.W_OK) else "failed"
    from backend.services import docker_box

    box = docker_box.health_check()
    if box:  # the kiboto-docker container: "other_version" says so without making Kiboto degraded
        if box == "failed" and now - _PROCESS_STARTED < HEALTH_STARTUP_GRACE_SECS:
            box = "starting"
        checks["docker_box"] = box
    return checks


@router.get("/health")
def health():
    """Public health probe (no secrets) for Docker HEALTHCHECK, the updater and monitoring.

    HTTP 503 when a required part has failed (OPS-21); 200 while starting or healthy.
    """
    checks = _health_checks()
    hb = Z_STATE.collector_heartbeat
    if "failed" in checks.values():
        status = "degraded"
    elif "starting" in checks.values():
        status = "starting"
    else:
        status = "ok"
    body = {
        "status": status,
        "version": __version__,
        # the commit the image was built from: open pages compare it to notice an update
        "build": _settings.current("build_commit")[:12],
        "run": RUN_ID,
        "image_variant": _image_variant(),
        "checks": checks,
        "daemons": {k: {"state": v["state"], "restarts": v["restarts"]} for k, v in _daemon_status().items()},
        "stalled": sorted(k for k, v in _daemon_status().items() if v["state"] == "stalled"),
        "collector_heartbeat_age": round(time.time() - hb, 1) if hb else None,
        "lcd_renderer_active": bool(Z_STATE.lcd_renderer_active),
        "fans_released": bool(Z_STATE.fans_released),
        "critical_temp_active": bool(Z_STATE.critical_temp_active),
    }
    return JSONResponse(body, status_code=503 if status == "degraded" else 200)


# Backward-compatibility re-exports for extracted domain routers
import logging

from backend import legacy_names, product
from backend.api.catalog import router as catalog_router
from backend.api.diagnostics import (
    _build_bundle_sync,
    _build_summary_sync,
)
from backend.api.diagnostics import (
    router as diagnostics_router,
)
from backend.api.docker import router as docker_router
from backend.api.fs import (
    ALLOWED_BROWSE_ROOTS,
    _contained,
    _do_mkdir,
    _safe_fs_target,
    _scan_remote_dir_isolated,
    check_user_path_access,
)
from backend.api.fs import (
    router as fs_router,
)
from backend.hardware.docker_stats import container_action, read_docker_containers

logger = logging.getLogger("Kiboto")


# the drive names Drive Health reads: SATA/SAS (sda), NVMe namespaces (nvme0n1) and virtio disks
# (vda, xvda on Xen), which a Kiboto OS machine in a VM has. No partitions, nothing else.
_DRIVE_NAME = re.compile(r"^(sd[a-z]{1,2}|nvme[0-9]+n[0-9]+|x?vd[a-z]{1,2})$")


def _drive_name(dev: str) -> str:
    """The drive's kernel name from "/dev/sda", "sda" or the short "nv0", else 400."""
    dev = dev.removeprefix("/dev/")
    m = re.fullmatch(r"nv([0-9]+)", dev)
    if m:
        dev = f"nvme{m.group(1)}n1"
    if not _DRIVE_NAME.fullmatch(dev):
        raise HTTPException(status_code=400, detail="Invalid device parameter.")
    return dev


async def _confirm_wake(request: Request, principal: AuthenticatedPrincipal, dev: str) -> None:
    """A sleeping drive is only woken after the person confirms it (428 "disk.wake" until then)."""
    if await asyncio.to_thread(is_drive_asleep, dev):
        confirm_or_raise(request, principal, "disk.wake", dev)


@router.get("/disk_detail", dependencies=[Depends(require_scope("storage:read", "system:view"))])
async def disk_detail(
    request: Request,
    dev: str = "sda",
    wake: bool = False,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
):
    dev = _drive_name(dev)
    if wake:
        await _confirm_wake(request, principal, dev)
    # A reading under 30 s old is reused (Drive Health has usually just taken it); waking reads anew.
    return await asyncio.to_thread(read_smart_detail, dev, wake, 0.0 if wake else 30.0)


@router.post("/disk_wake", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
async def disk_wake(
    payload: dict, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    dev = str(payload.get("dev", "sda"))
    dev = _drive_name(dev)
    await _confirm_wake(request, principal, dev)
    detail = await asyncio.to_thread(read_smart_detail, dev, True)
    return {"success": True, "dev": dev, "detail": detail}


@router.post("/disk/smart_test", dependencies=[Depends(require_scope("storage:admin"))])
async def disk_smart_test(
    req: DiskSmartTestRequest, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    dev = str(req.dev)
    test_type = str(req.test_type)
    dev = _drive_name(dev)
    await _confirm_wake(request, principal, dev)  # a self-test spins a sleeping drive up
    return await asyncio.to_thread(run_disk_smart_test, dev, test_type)


@router.get("/disk/smart_tests", dependencies=[Depends(require_scope("storage:read", "hardware:read", "system:view"))])
async def get_disk_smart_tests(dev: str | None = None, limit: int = Query(20, ge=1, le=500)):
    """Returns persistent historical self-test runs and latest diagnostic report."""
    if dev:
        dev = _drive_name(dev)
    from backend.db import get_latest_smart_test_result, get_smart_test_history

    history = await asyncio.to_thread(get_smart_test_history, dev, limit)
    latest = await asyncio.to_thread(get_latest_smart_test_result, dev) if dev else None
    active = None
    if dev:
        with Z_STATE.lock:
            active = Z_STATE.active_smart_tests.get(dev)
    return {
        "success": True,
        "dev": dev,
        "active_test": active,
        "latest_report": latest,
        "history": history,
    }


@router.post("/disk/locate", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
async def disk_locate_endpoint(
    payload: dict, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    dev = str(payload.get("dev", "sda"))
    duration = int(payload.get("duration", 5))
    if dev.startswith("/dev/"):
        dev = dev.replace("/dev/", "")
    m = re.match(r"^nv([0-9]+)$", dev)
    if m:
        dev = f"nvme{m.group(1)}n1"
    from backend.hardware.disks import VALID_DEV_PATTERN

    if not VALID_DEV_PATTERN.fullmatch(dev):
        raise HTTPException(status_code=400, detail="Invalid device parameter.")
    if not await asyncio.to_thread(is_drive_asleep, dev):
        return await asyncio.to_thread(locate_disk, dev, duration)
    # Asleep: the bay lights do not wake it; reading the disk to blink its activity light does.
    result = await asyncio.to_thread(locate_disk, dev, duration, False)
    if not result.get("needs_wake"):
        return result
    confirm_or_raise(request, principal, "disk.wake", dev)
    return await asyncio.to_thread(locate_disk, dev, duration, True)


def _screen_answer(st: dict) -> dict:
    """The screen's settings with the Front screen app's page list filled in (front_screen.py)."""
    from backend.services import front_screen

    out = {k: v for k, v in st.items() if k != "seen_upto"}
    out.update(
        page_order=front_screen.page_order(st),
        pages_off=front_screen.pages_off(st),
        warnings_front=bool(st.get("warnings_front")),
        cycle_seconds=front_screen.cycle_seconds(st),
        idle_off=idle_after(st),
    )
    return out


@router.get("/screen", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def screen_state():
    return _screen_answer(get_screen_state())


@router.post("/screen", dependencies=[Depends(require_scope("system:config"))])
async def post_screen_state(req: ScreenConfigRequest):
    from backend.services import front_screen

    data = front_screen.settings_update(req.model_dump(exclude_unset=True))
    return _screen_answer(await asyncio.to_thread(save_screen_state, data))


class ScreenSeenAnswer(BaseModel):
    held: str  # what still holds the front screen: "warning", "night" or ""


@router.post(
    "/screen/seen",
    response_model=ScreenSeenAnswer,
    dependencies=[Depends(require_scope("hardware:read", "system:view"))],
)
def post_screen_seen() -> dict[str, Any]:
    """Someone opened the warnings in Kiboto: a warning the front screen held lets go of it."""
    from backend.services import front_screen

    return front_screen.mark_seen()


@router.post(
    "/copy/eject",
    dependencies=[Depends(require_scope("storage:write", "storage:admin"))],
)
def eject_media(req: EjectMediaRequest | None = None):
    from backend.services.copy_engine import eject_media_slot

    slot = req.slot if req and req.slot else "sd"
    return eject_media_slot(slot)


BUTTON_DEFAULTS = {
    "enabled": False,
    "action": "copy",
    "auto_ingest": False,
    "require_confirmation": True,
    "source": "sd",
    "dest": POOL_PATH,
    "use_exif": True,
    "verify_checksum": True,
    "on_collision": "skip",
}


def _load_buttons():
    state = dict(BUTTON_DEFAULTS)
    saved = read_json(BUTTON_CFG_FILE, {})
    if isinstance(saved, dict):
        state.update(saved)
    state["dest"] = copy_dest(state.get("dest"))
    return state


@router.post(
    "/copy/cancel", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def copy_cancel():
    Z_STATE.copy_abort_flag = True
    Z_STATE.copy_overwrite_choice = "cancel"
    Z_STATE.copy_confirm_event.set()
    if not Z_STATE.copy_active:
        Z_STATE.copy_status = "idle"
        Z_STATE.ui_wake.set()
    return {"status": "ok"}


@router.post(
    "/copy/confirm", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def copy_confirm(req: CopyConfirmRequest):
    Z_STATE.copy_overwrite_choice = req.action
    Z_STATE.copy_confirm_event.set()
    return {"status": "ok"}


@router.post(
    "/copy/pause", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def pause_copy():
    Z_STATE.copy_paused = True
    return {"status": "paused"}


@router.post(
    "/copy/resume", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def resume_copy():
    Z_STATE.copy_paused = False
    return {"status": "resumed"}


@router.post(
    "/copy/start", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def start_copy(req: StartCopyRequest | None = None):
    if Z_STATE.copy_active:
        raise HTTPException(status_code=409, detail="Copy operation already in progress")
    cfg = _load_buttons()
    if req:
        if req.source:
            cfg["source"] = req.source
        if req.dest:
            cfg["dest"] = req.dest
        if req.use_exif is not None:
            cfg["use_exif"] = req.use_exif
    Z_STATE.pending_ingest = None
    Z_STATE.copy_active = True
    Z_STATE.copy_status = "copying"
    Z_STATE.ui_wake.set()
    src_label = str(cfg.get("source", "media slot")).upper()
    add_event(
        "info", "Copy Started", f"Starting ingest from {src_label}...", event_text("copy_started", source=src_label)
    )
    threading.Thread(target=in_this_request(lambda c: asyncio.run(_do_copy(c))), args=(cfg,), daemon=True).start()
    return {"status": "started"}


class UsbDiskRequest(BaseModel):
    path: str = Field(..., min_length=2, max_length=1024)
    dest: str | None = Field(default=None, max_length=1024)


class UsbSettingsRequest(BaseModel):
    offer: bool | None = None
    auto_backup: bool | None = None


@router.get("/usb/disks", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def usb_disks():
    """USB disks mounted under /mnt/disks: space, the backups that go to each, camera media (FEAT-07)."""
    from backend.services import usb_copy

    managed = runtime.managed_host()  # there Kiboto opens USB disks itself (hardware/usb_mount.py)
    return {
        "disks": usb_copy.disks(),
        "settings": usb_copy.settings(),
        "can_open": usb_mount.unmounted() if managed else [],
        "opens_disks": managed,
        **usb_copy.capabilities(),
    }


class UsbDeviceRequest(BaseModel):
    device: str = Field(..., min_length=6, max_length=64, pattern=r"^/dev/[A-Za-z0-9/_-]+$")


@router.post("/usb/open", dependencies=[Depends(require_scope("storage:admin"))])
def usb_open(req: UsbDeviceRequest):
    """Mounts a plugged-in USB disk under /mnt/disks, on a machine set up for Kiboto."""
    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="The host opens USB disks here, not Kiboto.")
    try:
        return {"path": usb_mount.open_disk(req.device)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e)) from None


@router.post("/usb/eject", dependencies=[Depends(require_scope("storage:admin"))])
def usb_eject(req: UsbDiskRequest):
    """Unmounts a USB disk Kiboto opened, so it can be unplugged."""
    if not runtime.managed_host():
        raise HTTPException(status_code=409, detail="The host opens USB disks here, not Kiboto.")
    try:
        usb_mount.eject(req.path)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e)) from None
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    return {"status": "ejected"}


@router.put("/usb/settings", dependencies=[Depends(require_scope("system:config"))])
def usb_settings(req: UsbSettingsRequest):
    from backend.services import usb_copy

    try:
        return usb_copy.save_settings(**req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None


@router.post("/usb/import", dependencies=[Depends(require_scope("storage:write", "storage:admin"))])
def usb_import(req: UsbDiskRequest):
    """Copies a USB disk's photos and videos (its DCIM folder, else the whole disk) into dated
    folders, verified file by file like the card reader (FEAT-07)."""
    from backend.services import usb_copy

    try:
        usb_copy.find(req.path)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    if Z_STATE.copy_active:
        raise HTTPException(status_code=409, detail="Copy operation already in progress")
    cfg = {**_load_buttons(), "source": "usb", "source_path": req.path}
    if req.dest:
        cfg["dest"] = req.dest
    Z_STATE.pending_usb = None
    Z_STATE.copy_active = True
    Z_STATE.copy_status = "copying"
    Z_STATE.ui_wake.set()
    add_event(
        "info",
        "Copy Started",
        f"Importing from USB disk {os.path.basename(req.path)}...",
        event_text("usb_import", disk=os.path.basename(req.path)),
    )
    threading.Thread(target=in_this_request(lambda c: asyncio.run(_do_copy(c))), args=(cfg,), daemon=True).start()
    return {"status": "started"}


@router.post("/usb/backup", dependencies=[Depends(require_scope("backup:manage", "system:config"))])
def usb_backup(req: UsbDiskRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Backs the NAS up to this USB disk now: every off-site backup that lives on it (FEAT-07)."""
    from backend.services import usb_copy

    try:
        started = usb_copy.start_backups(req.path, owner=principal.username)
    except KeyError as e:
        raise HTTPException(status_code=404, detail=str(e).strip("'")) from None
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e)) from None
    usb_copy.dismiss()
    return {"status": "started", "backups": started}


@router.post("/usb/dismiss", dependencies=[Depends(require_scope("storage:write", "storage:admin", "backup:manage"))])
def usb_dismiss():
    from backend.services import usb_copy

    usb_copy.dismiss()
    return {"status": "dismissed"}


@router.post(
    "/copy/dismiss-ingest", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def dismiss_pending_ingest():
    Z_STATE.pending_ingest = None
    Z_STATE.ui_wake.set()
    return {"status": "dismissed"}


@router.post(
    "/copy/rescan", dependencies=[Depends(require_scope("storage:write", "shares:user_write", "storage:admin"))]
)
def rescan_media():
    from backend.services.copy_engine import rescan_media_slots

    slots = rescan_media_slots(force_usb_reset=True)
    return {"status": "ok", "slots": slots}


@router.get("/buttons", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def get_buttons():
    return _load_buttons()


@router.post("/buttons", dependencies=[Depends(require_scope("system:config"))])
def post_buttons(req: ButtonConfigRequest):
    data = req.model_dump(exclude_unset=True)
    state = _load_buttons()
    if "dest" in data:
        real = _contained(data["dest"])
        if not os.path.isdir(real):
            raise HTTPException(status_code=400, detail="Destination must be a folder.")
        data["dest"] = real
    if "enabled" in data and "action" not in data:
        data["action"] = "copy" if data["enabled"] else "cycle_lcd"
    state.update(data)
    atomic_write_json(BUTTON_CFG_FILE, state)
    if data.get("auto_ingest") is False:
        with Z_STATE.lock:
            Z_STATE.pending_ingest = None
        Z_STATE.ui_wake.set()
    return state


@router.delete("/events/clear", dependencies=[Depends(require_scope("system:config"))])
def clear_events(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Empties the event log for everyone. The pages no longer offer it (entries leave after 90
    days); a script that still calls it leaves an entry that says who did (SET-13)."""
    from backend.state import clear_events as _clear

    _clear()
    who = str(getattr(principal, "username", "") or "an API token")
    add_event("warning", "Event log cleared", f"{who} cleared the event log.", event_text("log_cleared", who=who))
    return {"status": "ok"}


@json_locked(lambda data: DASH_LAYOUT_FILE)
def _save_layout(data: dict) -> None:
    """Writes the front-screen layout. One that does not bring a preset of its own keeps the one
    saved before, read from the file itself under its lock (the cached layout can be older)."""
    if data.get("my_preset") is None:
        before = read_json(DASH_LAYOUT_FILE, {})
        data["my_preset"] = before.get("my_preset") if isinstance(before, dict) else None
    atomic_write_json(DASH_LAYOUT_FILE, data)


@router.get("/layout")
def get_layout():
    return get_current_layout()


@router.post(
    "/layout",
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
def post_layout(req: LayoutRequest):
    data = req.model_dump()
    data["sizes"] = {k: v for k, v in data["sizes"].items() if v in ("full", "compact")}
    if data.get("my_preset") is not None:
        mine = data["my_preset"]
        mine["sizes"] = {k: v for k, v in mine["sizes"].items() if v in ("full", "compact")}
    data["version"] = int(time.time() * 1000)
    _save_layout(data)
    with Z_STATE.lock:
        if Z_STATE.cached_stats:
            Z_STATE.cached_stats["layout"] = data
            stats_copy = dict(Z_STATE.cached_stats)
        else:
            stats_copy = {"layout": data}
    broadcaster.broadcast({"layout": data}, full_data=stats_copy)
    Z_STATE.ui_wake.set()
    return {"status": "ok", "layout": data}


@router.post(
    "/state",
    dependencies=[Depends(require_scope("system:config", "shares:user_write"))],
)
def post_state(req: StateRequest):
    if req.fb is not None:
        config.ENABLE_FB = bool(req.fb)
    return {"status": "ok"}


@router.get("/lcd/page", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def get_lcd_page():
    from backend.services import front_screen

    return front_screen.lcd_stats()


@router.get("/lcd/preview.png", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def get_lcd_preview(
    page: int | None = Query(None, ge=0, le=4),
    theme: str | None = Query(None, max_length=20),
    look: str | None = Query(None, pattern="^[a-z]{2,12}$"),
):
    """The LCD as the built-in (no-browser) renderer draws it, as a 640x172 PNG: the page now on the
    screen, or the one asked for. The Front panel app's "Showing now" shows it where the screen is
    drawn this way (fpfix-a), and its gallery shows each look (``look``: cards, big, splitflap, retro,
    paper, pet, scope, horizon or swiss, fpstyle-a) on the overview's first part. Drawn from the last
    live readings only (no drive is asked, so none wakes), at most once a second for the same page and
    choices."""
    from backend.services import front_screen, lcd_pil

    with Z_STATE.lock:
        stats = dict(Z_STATE.cached_stats or {})
    with Z_STATE.lcd.lock:
        here, part = Z_STATE.lcd.current_page, Z_STATE.lcd.part
    prefs = dict(stats.get("client_preferences") or {})
    if theme:
        prefs["lcd_theme"] = theme
    if look not in lcd_pil.LOOK_IDS:
        look = None
    shown = look is None and (page is None or page == here)  # the screen's own page: its part now
    png = lcd_pil.cached_preview(stats, page, front_screen.screen_prefs(prefs), part=part if shown else 0, look=look)
    return Response(content=png, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.post("/lcd/page", dependencies=[Depends(require_scope("system:config", "hardware:fans"))])
def post_lcd_page(req: LcdPageRequest):
    from backend.services import front_screen

    note_activity()  # the app's previous / next / pause, like the front button, bring the screen back
    if req.page is not None:
        Z_STATE.set_lcd_page(req.page, count=len(front_screen.PAGES))
    if req.cycle_seconds is not None:
        with Z_STATE.lock:
            Z_STATE.lcd_cycle_seconds = req.cycle_seconds
            Z_STATE.last_lcd_cycle_time = time.time()
        save_screen_state({"cycle_seconds": req.cycle_seconds})  # kept across a restart
        Z_STATE.ui_wake.set()
    if req.hold is not None:
        front_screen.pause(req.hold)
    return {"status": "ok", **front_screen.lcd_stats()}


@router.post("/lcd/cycle", dependencies=[Depends(require_scope("system:config", "hardware:fans"))])
def post_lcd_cycle():
    from backend.services import front_screen

    return {"status": "ok", "page": front_screen.turn_page(1)}


class LcdSplashChoice(BaseModel):
    which: str = Field(..., pattern="^(startup|shutdown)$")
    choice: str = Field(
        ...,
        pattern="^(off|logo|kib|tape_deck|split_flap|cad_cutaway|led_matrix|vector_scope|swiss_ribbon|kib_peek|kib_spark|kib_hello|own)$",
    )


def _splash_said(e: Exception) -> HTTPException:
    return HTTPException(status_code=400, detail=str(e))


@router.get("/lcd/splash", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def get_lcd_splash() -> dict[str, Any]:
    """The front screen's start-up and shutdown animation: each choice and any own animation."""
    from backend.services import lcd_splash

    return lcd_splash.status()


@router.put("/lcd/splash", dependencies=[Depends(require_scope("system:config"))])
def put_lcd_splash(req: LcdSplashChoice) -> dict[str, Any]:
    from backend.services import lcd_splash

    try:
        lcd_splash.set_choice(req.which, req.choice)
    except lcd_splash.SplashError as e:
        raise _splash_said(e) from e
    return lcd_splash.status()


@router.post("/lcd/splash/{which}/own", dependencies=[Depends(require_scope("system:config"))])
async def post_lcd_splash_own(which: str, request: Request) -> dict[str, Any]:
    """Stores an own animation from the uploaded GIF, animated PNG or WebP (the request body)."""
    from backend.services import lcd_splash

    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > lcd_splash.MAX_UPLOAD:
            raise HTTPException(status_code=413, detail="Choose a GIF or animated PNG of at most 12 MB.")
    try:
        await asyncio.to_thread(lcd_splash.save_upload, which, data)
    except lcd_splash.SplashError as e:
        raise _splash_said(e) from e
    return lcd_splash.status()


@router.delete("/lcd/splash/{which}/own", dependencies=[Depends(require_scope("system:config"))])
def delete_lcd_splash_own(which: str) -> dict[str, Any]:
    from backend.services import lcd_splash

    try:
        lcd_splash.remove_own(which)
    except lcd_splash.SplashError as e:
        raise _splash_said(e) from e
    return lcd_splash.status()


@router.get("/lcd/splash/{which}/preview.gif", dependencies=[Depends(require_scope("hardware:read", "system:view"))])
def get_lcd_splash_preview(
    which: str,
    choice: str = Query(
        ...,
        pattern="^(logo|kib|tape_deck|split_flap|cad_cutaway|led_matrix|vector_scope|swiss_ribbon|kib_peek|kib_spark|kib_hello|own)$",
    ),
):
    """What would play, as a GIF for the page (made from the frames that play)."""
    from backend.services import lcd_splash

    if which not in lcd_splash.WHICH:
        raise HTTPException(status_code=404, detail="No such animation.")
    try:
        gif = lcd_splash.preview_gif(which, choice)
    except (lcd_splash.SplashError, OSError, ValueError) as e:
        raise HTTPException(status_code=404, detail="Nothing to show for that choice.") from e
    return Response(content=gif, media_type="image/gif", headers={"Cache-Control": "no-store"})


@router.post("/lcd/splash/{which}/play", dependencies=[Depends(require_scope("system:config"))])
def post_lcd_splash_play(which: str, req: LcdSplashChoice) -> dict[str, Any]:
    """Plays a choice on the front screen now, to see it there; the dashboard comes back after."""
    from backend.hardware.screen import is_auxiliary_lcd_present
    from backend.services import lcd_renderer, lcd_splash

    if which != req.which or req.choice == "off":
        raise HTTPException(status_code=400, detail="Choose the logo or your own animation to play.")
    if not is_auxiliary_lcd_present():
        raise HTTPException(status_code=409, detail="This NAS has no front screen Kiboto can draw on.")
    if lcd_splash.PLAYING.is_set():
        raise HTTPException(status_code=409, detail="An animation is playing already.")
    threading.Thread(target=lcd_renderer.splash_on_panel, args=(which, req.choice), daemon=True).start()
    return {"playing": True}


@router.get("/copy/history", dependencies=[Depends(require_scope("system:view", "storage:read"))])
def get_copy_history(page: PageParams = Depends()):
    # a plain list, as before; limit and offset are validated and applied
    return page.slice(query_copy_history(page.fetch))


@router.get("/unraid", dependencies=[Depends(require_scope("system:view", "storage:read"))])
def get_unraid_telemetry():
    return read_unraid_status(force=True)


@router.post("/system/profile", dependencies=[Depends(require_scope("system:config"))])
@json_locked(lambda *a, **k: FAN_STATE_FILE)
def set_system_profile(req: SystemProfileRequest):
    """The Host tab's cooling mode. It is saved and the fan loop applies it on its next pass (within
    2 s): writing the fans from here raced the loop. The light keeps its own brightness; the mode
    used to set it to 20, 50 or 100 % and never gave it back (SET-15, Hardware decision 4)."""
    profile = req.profile.lower()
    fan_cfg = read_json(FAN_STATE_FILE, {})
    fan_cfg["profile"] = profile if profile in ("auto", "quiet", "performance") else "balanced"
    atomic_write_json(FAN_STATE_FILE, fan_cfg)
    Z_STATE.ui_wake.set()
    return {"status": "ok", "profile": fan_cfg["profile"], "fan": fan_cfg}


class TokenCreateRequest(BaseModel):
    name: str
    scopes: list[str] | None = None
    role_id: str | None = None
    # every token ends: 90 days when none is chosen, at most a year (users_db.TOKEN_MAX_DAYS)
    expires_in_days: int | None = Field(default=None, ge=1, le=365)
    # COMP-06: only these folders (and what is inside them); empty means every folder the account may open
    folders: list[str] | None = None
    # NSEC-2: what the token is for; "full" is everything its creator holds
    preset: str | None = None


# What a token made for an app may do (NSEC-2). A token is handed to another program, so it gets
# the rights that program needs, not its creator's.
TOKEN_PRESETS: dict[str, list[str]] = {
    "files-read": ["shares:read", "files:read"],
    "files-write": ["shares:read", "files:read", "shares:user_write", "files:write"],
    "monitoring": ["system:view", "hardware:read", "storage:read"],
    "mcp": ["ai:knowledge:read", "shares:read", "files:read", "system:view"],
}
# Rights a folder-limited token never carries: they reach past any folder (the Docker API, the
# server's settings, accounts, backups of everything)
BEYOND_FOLDERS = {
    "*",
    "containers:*",
    "containers:manage",
    "containers:exec",
    "system:config",
    "users:write",
    "storage:admin",
    "shares:manage",
}


def token_scopes(req: "TokenCreateRequest", principal: Any) -> list[str]:
    """The scopes a new token gets: a preset, or those asked for, or (none asked) its creator's;
    a folder-limited token only file and read rights."""
    held = list(getattr(principal, "scopes", None) or [])
    if req.preset == "full":
        scopes = held
    elif req.preset:
        if req.preset not in TOKEN_PRESETS:
            raise HTTPException(status_code=400, detail=f"Unknown token kind: {req.preset}")
        wanted = TOKEN_PRESETS[req.preset]
        scopes = wanted if "*" in held else [s for s in wanted if s in held]
    elif req.scopes:
        scopes = list(req.scopes)
    elif req.folders:
        scopes = TOKEN_PRESETS["files-write"] if "*" in held else [s for s in TOKEN_PRESETS["files-write"] if s in held]
    else:
        scopes = held
    if req.folders and BEYOND_FOLDERS & set(scopes):
        raise HTTPException(
            status_code=400,
            detail="A token limited to folders can only have file and read rights: "
            + ", ".join(sorted(BEYOND_FOLDERS & set(scopes)))
            + " reach past any folder.",
        )
    if not scopes:
        raise HTTPException(status_code=400, detail="You don't hold any of the rights this kind of token needs.")
    return scopes


_BUILTIN_ADMIN_ID = "admin-00000000-0000-0000-0000-000000000001"


@router.get("/tokens", dependencies=[Depends(require_scope("users:read", "system:config"))])
def list_tokens(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    try:
        from backend.users_db import list_user_api_tokens

        user_id = principal.user_id if principal else "admin-00000000-0000-0000-0000-000000000001"
        tokens_db = list_user_api_tokens(user_id)
        if tokens_db:
            res = []
            for t in tokens_db:
                scopes_val = t.get("scopes_json")
                if isinstance(scopes_val, str):
                    try:
                        scopes_list = json.loads(scopes_val)
                    except Exception:
                        scopes_list = ["*"]
                else:
                    scopes_list = t.get("scopes", ["*"])
                res.append(
                    {
                        "id": str(t.get("token_id")),
                        "masked_token": t.get("masked_token", "zat_..."),
                        "name": t.get("name"),
                        "scopes": scopes_list,
                        "created": t.get("created_at"),
                        "expires_at": t.get("expires_at"),
                        "last_used_at": t.get("last_used_at"),
                        "last_used_ip": t.get("last_used_ip") or "",
                        "last_client": t.get("last_client") or "",
                        "folders": t.get("folders") or [],
                    }
                )
            return res
    except Exception as e:
        logger.warning("Could not load tokens from users.db: %s", e)

    # the old tokens file holds the built-in administrator's tokens: nobody else's list (OS9-UI-23e)
    if principal and principal.user_id != _BUILTIN_ADMIN_ID:
        return []
    tokens = load_tokens()
    res = []
    for tid, data in tokens.items():
        res.append(
            {
                "id": str(tid),
                "masked_token": data.get("masked_token", "zat_..."),
                "name": data.get("name"),
                "scopes": data.get("scopes", ["*"]),
                "created": data.get("created"),
            }
        )
    return res


def _token_folders_for(folders: list[str] | None, principal: Any) -> list[str]:
    """The folder allow-list for a new token (COMP-06): only folders its creator may read, checked
    from the paths alone so no sleeping drive is woken."""
    from backend.services.path_access import indexed_path_checker
    from backend.users_db import normalize_token_folders

    clean = normalize_token_folders(folders)  # ValueError -> 400
    readable = indexed_path_checker(principal)
    refused = [f for f in clean if not readable(f)]
    if refused:
        raise HTTPException(status_code=403, detail=f"You can't open {refused[0]}, so a token can't either.")
    return clean


@router.post("/tokens", dependencies=[Depends(require_scope("users:write", "system:config"))])
def create_token(req: TokenCreateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    # a token is made by a person signed in: a token making tokens could drop its folder limit and end
    refuse_unless_person(principal)
    if principal and not principal.has_scope("*"):
        caller_scopes = set(principal.scopes or [])
        requested_scopes = set(req.scopes or [])
        if "*" in requested_scopes and "*" not in caller_scopes:
            raise HTTPException(status_code=403, detail="Cannot create wildcard token without wildcard privileges.")
        unheld_scopes = requested_scopes - caller_scopes
        if unheld_scopes:
            raise HTTPException(
                status_code=403,
                detail=f"Cannot grant scopes you do not possess: {', '.join(sorted(unheld_scopes))}",
            )

    user_id = principal.user_id if principal else "admin-00000000-0000-0000-0000-000000000001"
    try:
        from backend.users_db import create_scoped_api_token

        # No scopes chosen: the token gets what its creator holds, never more (SEC-4); see token_scopes
        scopes = token_scopes(req, principal)
        folders = _token_folders_for(req.folders, principal)
        raw_token, meta = create_scoped_api_token(
            user_id=user_id,
            name=req.name,
            scopes=scopes,
            expires_in_days=req.expires_in_days,
            folders=folders,
        )
        add_event(
            "success",
            "Security",
            f"Generated new scoped API token: {req.name}",
            event_text("api_access_added", name=req.name),
        )
        try:
            from backend.users_db import log_security_event

            log_security_event(
                "api_token.created",
                "success",
                actor_id=getattr(principal, "user_id", None),
                actor_username=getattr(principal, "username", None),
                details={"name": req.name, "scopes": meta.get("scopes"), "folders": meta.get("folders")},
            )
        except Exception:
            ignored("backend.api.system.create_token")
        return {
            "token": raw_token,
            "name": req.name,
            "token_id": meta["token_id"],
            "scopes": meta["scopes"],
            "folders": meta.get("folders") or [],
            "masked_token": meta["masked_token"],
            "expires_at": meta.get("expires_at"),
        }
    except HTTPException:
        raise
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except Exception as e:
        logger.error(f"Could not create API token: {e}")
        raise HTTPException(status_code=500, detail="Could not create the API token.") from e


@router.delete("/tokens/{token_id}", dependencies=[Depends(require_scope("users:write", "system:config"))])
def delete_token(token_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    user_id = None
    if principal and not principal.has_scope("*"):
        user_id = principal.user_id

    revoked = False
    try:
        from backend.users_db import revoke_scoped_api_token

        revoked = revoke_scoped_api_token(token_id, user_id=user_id)
    except Exception as e:
        logger.warning(f"Could not revoke token via users_db: {e}")
    if not revoked and (not user_id or (principal and (principal.role_id == "superadmin" or principal.has_scope("*")))):
        revoked = revoke_token(token_id)
    if revoked:
        add_event("info", "Security", "Revoked an API token", event_text("api_access_removed"))
        return {"status": "ok"}
    raise HTTPException(status_code=404, detail="Token not found or unauthorized to revoke.")


def machines_first(come_back: bool = True, keep_own_units: bool = False, save: bool | None = None) -> None:
    """Before Kiboto ends itself or the NAS: running virtual machines are asked to shut down and
    waited for. With come_back they are started again at Kiboto's next start (SET-07);
    keep_own_units leaves the machines in their own units running (A15: Kiboto's own update).
    save: whether "Save them as they are" may save them (None: when they come back; vm_save)."""
    from backend.services import vm_qemu

    vm_qemu.machines_first(come_back, keep_own_units, save=save)


def trigger_power_action(action: str) -> bool:
    """Restarts ("reboot") or switches off ("shutdown") the host with the first command that really
    reaches it, and says whether one started (SET-31, Power stage 4; backend/services/host_power.py)."""
    from backend.services import host_power

    return bool(host_power.run(action)["started"])


def _can_or_refuse(action: str) -> None:
    """Refuses before anything is stopped when nothing can do it here (409 with the reason)."""
    from backend.errors import ApiError
    from backend.services import host_power

    able = host_power.can(action)
    if not able["ok"]:
        raise ApiError(409, able["why"], "power_not_here", text=able.get("text"))


@router.get("/system/power-actions", dependencies=[Depends(require_scope("system:view"))])
def get_power_actions() -> dict[str, Any]:
    """Whether Restart and Shut down can work here, and why not (SET-31, Power stage 4); how many
    virtual machines run, which are closed first; and whether Kiboto alone can be restarted (Kiboto OS)."""
    from backend.services import host_power, vm_qemu

    return {
        "reboot": host_power.can("reboot"),
        "shutdown": host_power.can("shutdown"),
        "kiboto": {"ok": runtime.managed_host()},
        "machines": len(vm_qemu.running_now()),
    }


class PowerIn(BaseModel):
    anyway: bool = Field(default=False, description="Go on although work is still running (409 busy_jobs)")


def _package_work_now(whole_machine: bool = True) -> bool:
    """Kiboto OS: whether the machine is changing its own software now. Only an update of Kiboto itself
    matters to a restart of Kiboto alone; Debian's package work runs on through that."""
    from backend.services import host_basics, package_work

    if not runtime.managed_host():
        return False  # beside another system its packages are not Kiboto's to see
    return package_work.update_at_work() or (whole_machine and bool(package_work.debian_at_work(host_basics.run)))


def _update_busy(detail: str, e: Exception) -> Exception:
    """409: Kiboto's own files or Debian's packages are being changed. Kiboto's own reason also goes in the
    reader's language."""
    from backend.errors import ApiError, said
    from backend.services import package_work

    text = said(package_work.UPDATE_KEY) if str(e) == package_work.UPDATE_SAID else None
    return ApiError(409, detail, "conflict", text=text)


def _update_failed(detail: str, e: Exception) -> Exception:
    """502 with why, or 503 with that sentence alone, in the reader's language, while this machine can't
    open its data key. Never 502 then: from the native bundle that means "try the image"."""
    from backend.errors import ApiError, data_key_text

    if (text := data_key_text(str(e))) is not None:
        return ApiError(503, str(e), "data_key", text=text)
    return HTTPException(status_code=502, detail=detail)


def _data_key_first() -> None:
    """Kiboto OS: asked before a download, and before machines are shut down. The root service asks again."""
    if not runtime.managed_host():
        return
    from backend.services import native_update

    try:
        native_update.data_key_first(config.DATA_DIR)
    except native_update.UpdateFailed as e:
        raise _update_failed(str(e), e) from e


def nothing_in_the_way(anyway: bool = False, whole_machine: bool = True) -> None:
    """For a restart or shutdown a person asks for, before anything is stopped. Refused while packages are
    being changed (409 package_work): turned off in the middle, the machine may come back without its
    kernel or ZFS, so `anyway` does not help there. Refused while other work runs (409 busy_jobs), unless
    `anyway`. The power schedule, the UPS and the heat guard never ask here: they must turn it off."""
    from backend.errors import ApiError, said
    from backend.services import package_work

    if _package_work_now(whole_machine):
        if package_work.update_at_work():  # an update, going back or the clean-up of the system disk
            raise ApiError(409, package_work.UPDATE_SAID, "package_work", text=said(package_work.UPDATE_KEY))
        raise ApiError(
            409,
            "This machine is installing updates or system software. Stopped in the middle, it could come back "
            "without its storage, so this has to wait. Try again in a few minutes.",
            "package_work",
            text=said("power_waits"),
        )
    busy = [] if anyway else busy_work()
    if busy:
        raise _busy_error(busy)


@router.post("/system/restart-kiboto", dependencies=[Depends(require_scope("system:power"))])
async def restart_only_kiboto(
    request: Request,
    req: PowerIn | None = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
) -> dict[str, Any]:
    """Kiboto OS: restarts Kiboto and not the machine. Apps, shared folders (except WebDAV, which Kiboto
    serves itself) and machines in their own units run on. Refused while Kiboto is being updated (409
    package_work) or while work is running (409 busy_jobs), the latter unless `anyway`; confirmed first (428), by name when a virtual machine would be closed and started again."""
    from backend.errors import ApiError
    from backend.services import host_basics, vm_qemu

    if not runtime.managed_host():
        raise ApiError(409, "Here the system Kiboto runs on restarts Kiboto, not Kiboto itself.", "power_not_here")
    await asyncio.to_thread(nothing_in_the_way, bool(req and req.anyway), False)
    closes = ", ".join(m["name"] for m in await asyncio.to_thread(vm_qemu.running_now) if not m["stays"])
    confirm_or_raise(request, principal, "system.restart_kiboto_vms" if closes else "system.restart_kiboto", closes)
    add_event("warning", "System", "Kiboto restart asked for by an authorized user", event_text("restart_kiboto"))
    await asyncio.to_thread(machines_first, True, True)
    if not await asyncio.to_thread(host_basics.restart_kiboto):
        raise HTTPException(status_code=502, detail="Kiboto's restart did not start. The server log says why.")
    return {"status": "ok", "restarting": True}


@router.post(
    "/system/reboot",
    dependencies=[Depends(require_scope("system:power")), Depends(require_confirmation("system.reboot"))],
)
async def system_reboot(req: PowerIn | None = None):
    """Restart the machine (requires system:power scope). Refused while packages are being changed (409
    package_work), and while work is running (409 busy_jobs) unless `anyway`."""
    await asyncio.to_thread(_can_or_refuse, "reboot")
    await asyncio.to_thread(nothing_in_the_way, bool(req and req.anyway))
    add_event("warning", "System", "System reboot sequence initiated by authorized user", event_text("reboot"))
    await asyncio.to_thread(machines_first)
    success = await asyncio.to_thread(trigger_power_action, "reboot")
    if not success:
        raise HTTPException(status_code=502, detail="The restart command did not start. The server log says why.")
    return {"status": "ok", "action_dispatched": True, "message": "System reboot sequence initiated"}


@router.post(
    "/system/shutdown",
    dependencies=[Depends(require_scope("system:power")), Depends(require_confirmation("system.shutdown"))],
)
async def system_shutdown(req: PowerIn | None = None):
    """Turn the machine off (requires system:power scope). Refused as for a restart."""
    await asyncio.to_thread(_can_or_refuse, "shutdown")
    await asyncio.to_thread(nothing_in_the_way, bool(req and req.anyway))
    add_event("warning", "System", "System shutdown sequence initiated by authorized user", event_text("shutdown"))
    # after a shutdown only "Start with this Kiboto" brings one back, and a machine saved as it was
    await asyncio.to_thread(machines_first, False, save=True)
    success = await asyncio.to_thread(trigger_power_action, "shutdown")
    if not success:
        raise HTTPException(status_code=502, detail="The shut-down command did not start. The server log says why.")
    return {"status": "ok", "action_dispatched": True, "message": "System shutdown sequence initiated"}


def screen_power() -> Any:
    """R at the machine's own screen: the steps of Restart above. No address leads here."""
    from backend.services.machine_screen import Power

    return Power(nothing_in_the_way, machines_first, lambda: trigger_power_action("reboot"))


@router.get("/system/disks", dependencies=[Depends(require_scope("storage:read", "system:view"))])
def get_system_disks() -> dict[str, Any]:
    """Compatibility endpoint returning physical disks discovered via HAL."""
    from backend.hardware.hal import DiskDiscoveryHAL

    records = DiskDiscoveryHAL.discover_physical_disks()
    return {
        "disks": [
            {
                "dev": r.dev_name,
                "name": r.dev_name,
                "size": getattr(r, "size_formatted", getattr(r, "size_human", "0 GB")),
                "size_bytes": r.size_bytes,
                "model": r.model,
                "serial": r.serial,
                "role": r.role,
                "transport": r.transport,
            }
            for r in records
        ]
    }


_last_update_check: dict[str, dict[str, Any]] = {
    "stable": {"ts": 0.0, "data": None},
    "preview": {"ts": 0.0, "data": None},
    "edge": {"ts": 0.0, "data": None},
}
CHANNEL_IMAGE_TAG = {"stable": "latest", "preview": "preview", "edge": "edge"}
# the ref each commit channel follows: the branch main for Edge; for Preview the tag preview, which
# .github/workflows/os-nightly.yml moves once a day to main's newest commit that passed every check
CHANNEL_REF = {"preview": "preview", "edge": "main"}
_SHA = re.compile(r"^[0-9a-f]{7,40}$")


def _channel(name: str | None) -> str:
    """stable (promoted releases, :latest), preview (once a day, main's newest commit that passed every
    check, :preview; "beta" from before reads as preview) or edge (every commit on main, :edge).
    Anything else is stable."""
    from backend.services import update_watch

    return update_watch.normal(name) or "stable"


@functools.lru_cache(maxsize=1)
def _get_current_build_info_cached() -> dict[str, Any]:
    return _get_current_build_info_impl()


def _get_current_build_info() -> dict[str, Any]:
    if test_mode():
        return _get_current_build_info_impl()
    return _get_current_build_info_cached()


def _own_container_info() -> dict[str, Any] | None:
    """Kiboto's own container as Docker describes it; None natively, where it runs in none."""
    from backend.services.compose_synthesizer import fetch_container_raw_inspect

    for ref in runtime.own_container_refs():
        info = fetch_container_raw_inspect(ref)
        if info:
            return info
    return None


def _get_current_build_info_impl() -> dict[str, Any]:
    """Returns detected build commit, build date, and container revision."""
    commit = _settings.current("build_commit")
    created = _settings.current("build_date")

    # Try inspecting self container and image for authoritative OCI revision label
    if not commit:
        try:
            from backend.services.container_mutator import _docker_request

            data = _own_container_info()
            if data and isinstance(data, dict):
                # 1. Authoritative check on underlying image metadata
                img_id = data.get("Image")
                if img_id:
                    try:
                        st_img, img_data = _docker_request("GET", f"/images/{img_id}/json")
                        if st_img == 200 and isinstance(img_data, dict):
                            img_labels = img_data.get("Config", {}).get("Labels", {})
                            commit = img_labels.get("org.opencontainers.image.revision", "")
                            if not created:
                                created = img_labels.get("org.opencontainers.image.created", "")
                    except Exception:
                        ignored("backend.api.system._get_current_build_info_impl")

                # 2. Container labels fallback
                if not commit:
                    labels = data.get("Config", {}).get("Labels", {})
                    commit = labels.get("org.opencontainers.image.revision", "")
                    if not created:
                        created = labels.get("org.opencontainers.image.created", "")
        except Exception:
            ignored("backend.api.system._get_current_build_info_impl")

    if not commit:
        for p in ("/app/.git_commit", "data/.git_commit", ".git_commit"):
            if os.path.exists(p):
                try:
                    with open(p) as f:
                        commit = f.read().strip()
                except Exception:
                    ignored("backend.api.system._get_current_build_info_impl")

    if not commit:
        try:
            import subprocess

            res = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=2.0)
            if res.returncode == 0 and res.stdout.strip():
                commit = res.stdout.strip()
        except Exception:
            ignored("backend.api.system._get_current_build_info_impl")

    return {
        "commit": commit[:7] if commit else "",
        "full_commit": commit,
        "build_date": created,
    }


def _parse_version(v_str: str) -> list[int]:
    """Parse version string into integer tuple for comparison."""
    clean = re.sub(r"^[^\d]*", "", str(v_str or "").strip())
    parts = re.findall(r"\d+", clean)
    return [int(p) for p in parts] if parts else [0]


def _is_newer_version(latest_str: str, current_str: str) -> bool:
    try:
        latest = _parse_version(latest_str)
        current = _parse_version(current_str)
        max_len = max(len(latest), len(current))
        latest.extend([0] * (max_len - len(latest)))
        current.extend([0] * (max_len - len(current)))
        return latest > current
    except Exception:
        return latest_str.strip() != current_str.strip()


class IdentityIn(BaseModel):
    server_name: str | None = Field(default=None, max_length=64)
    timezone: str | None = Field(default=None, max_length=64)


@router.get("/system/sun")
def get_sun_times(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Today's and tomorrow's sunrise and sunset where the NAS is, from its time zone: the look's
    "By sunset" mode (APP-D). Nothing is asked of the internet."""
    from backend.services import sun

    return sun.today()


@router.get("/system/identity")
def get_server_identity(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """The server's name and time zone (UX-17)."""
    from backend.services.identity import get_identity

    return get_identity()


class DetectedZoneIn(BaseModel):
    timezone: str = Field(max_length=64)


@router.post("/system/identity/detected-timezone", dependencies=[Depends(require_scope("system:config"))])
def post_detected_timezone(req: DetectedZoneIn):
    """An administrator's browser zone, used only while the server has none. The desktop sends it
    by itself at sign-in: the Activity record has it only the once it sets the zone."""
    from backend.services import change_record
    from backend.services.identity import detect_timezone, get_identity

    before = get_identity()
    try:
        after = detect_timezone(req.timezone)
    except ValueError as e:
        change_record.unchanged()
        raise HTTPException(status_code=400, detail=str(e)) from None
    if after == before:
        change_record.unchanged()
    return after


@router.put("/system/identity", dependencies=[Depends(require_scope("system:config"))])
def put_server_identity(req: IdentityIn):
    from backend.services.identity import set_identity

    try:
        return set_identity(req.server_name, req.timezone)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


class HealthSignalIn(BaseModel):
    enabled: bool | None = Field(default=None, description="The basic weekly report on or off (off forgets the id)")
    details: bool | None = Field(default=None, description="The usage details on or off (only with the report on)")


class RedfishSwitch(BaseModel):
    enabled: bool


@router.get("/system/redfish", dependencies=[Depends(require_scope("system:config"))])
def get_redfish_switch() -> dict[str, Any]:
    """Whether the Redfish interface for monitoring tools answers (off by default, SET-01)."""
    from backend.services import redfish_access

    return {"enabled": redfish_access.enabled()}


@router.put("/system/redfish", dependencies=[Depends(require_scope("system:config"))])
def put_redfish_switch(
    req: RedfishSwitch, request: Request, principal: AuthenticatedPrincipal = Depends(get_current_principal)
) -> dict[str, Any]:
    from backend.auth import client_ip
    from backend.services import redfish_access
    from backend.users_db import log_security_event

    on = redfish_access.set_enabled(req.enabled)
    log_security_event(
        "redfish.enabled" if on else "redfish.disabled",
        "success",
        actor_id=principal.user_id,
        actor_username=principal.username,
        actor_ip=client_ip(request),
    )
    return {"enabled": on}


@router.get("/system/health-signal", dependencies=[Depends(require_scope("system:view"))])
def get_health_signal():
    """The anonymous weekly report (enabled by default, opt out any time): whether it is on, and exactly what it sends."""
    from backend.services.health_signal import status

    return status()


@router.put("/system/health-signal", dependencies=[Depends(require_scope("system:config"))])
def put_health_signal(req: HealthSignalIn):
    """The weekly report's two switches: the basic report, and the usage details beside it."""
    from backend.services.health_signal import endpoint, set_details, set_enabled, status

    if (req.enabled or req.details) and not endpoint():
        raise HTTPException(status_code=409, detail="The health report is not available on this install.")
    if req.enabled is not None:
        set_enabled(req.enabled)
    if req.details is not None:
        set_details(req.details)
    return status()


@router.get("/system/protection", dependencies=[Depends(require_scope("system:view"))])
def get_protection_status():
    """The copies outside this NAS, for the Overview (FEAT-01)."""
    from backend.services.protection_status import status

    return status()


@router.get("/system/protection/folders", dependencies=[Depends(require_scope("backup:read", "backup:manage"))])
def get_protection_folders():
    """Backup 5: each shared folder, the copies outside this NAS that hold it, and the folders left
    out on purpose."""
    from backend.hardware.pal_storage import get_storage_platform
    from backend.services.protection_status import folder_coverage

    shares = [{"name": s.name, "path": s.mountpoint} for s in get_storage_platform().list_shares()]
    return {"folders": folder_coverage([s for s in shares if s["path"]])}


class LeftOutUpdate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128)
    left_out: bool


@router.put("/system/protection/folders/left-out", dependencies=[Depends(require_scope("backup:manage"))])
def put_protection_left_out(req: LeftOutUpdate):
    """Backup 5: marks a folder as left out of backups on purpose, or takes the mark away."""
    from backend.services.protection_status import set_left_out

    return {"left_out": set_left_out(req.name, req.left_out)}


@router.get("/system/protection/verdict", dependencies=[Depends(require_scope("system:view"))])
def get_protection_verdict():
    """Are your files safe? One answer for the top of Backup, with what needs a look (SET-21)."""
    from backend.services.backup_verdict import verdict

    return verdict()


@router.get("/system/status-summary", dependencies=[Depends(require_scope("system:view"))])
def get_status_summary(principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """What needs attention, for the Overview (UX-1), as this person can act on it (NUX-5)."""
    from backend.services.status_summary import summary

    return summary(principal.has_scope)


def _releases_only() -> bool:
    from backend.services.image_signature import releases_only

    return releases_only()


@router.get("/system/about")
def get_system_about():
    """Returns high-level system information, current version, chassis twin, and runtime stats."""
    import platform
    import sys

    from backend.hardware.chassis import machine_names

    machine = machine_names()
    boot_time = getattr(Z_STATE, "boot_time", None) or time.time()
    uptime_secs = round(time.time() - boot_time, 1)
    binfo = _get_current_build_info()

    return {
        "name": "Kiboto Workbench",
        "version": __version__,
        "tag": f"v{__version__}",
        "commit": binfo["commit"],
        "build_date": binfo["build_date"],
        "release_channel": "stable",
        "chassis_model": machine["chassis_label"],
        "chassis_slug": machine["chassis"],
        "chassis_known": machine["chassis_known"],
        "hostname": socket.gethostname(),
        "platform": platform.platform(),
        "python_version": sys.version.split()[0],
        "uptime_secs": uptime_secs,
        "containerized": runtime.in_container(),
        "edition": runtime.edition(),  # Kiboto OS, Kiboto Companion, or neither
        # a machine Kiboto runs installs only releases: the page does not offer Edge there
        "releases_only": _releases_only(),
        # still started from the image's name before the rebrand, which Kiboto 2.2 stops publishing
        "old_image_name": _old_image_name(),
        # Kiboto OS with Secure Boot: "waiting" while the machine's key waits for the step at its screen
        "secure_boot": _secure_boot(),
        "github_repo": "https://github.com/fr0styx/kiboto",
    }


def _secure_boot() -> str:
    """'waiting', 'on' or 'off' on a machine Kiboto runs; '' elsewhere (the host decides there)."""
    if not runtime.managed_host():
        return ""
    from backend.services import secure_boot

    return secure_boot.status()


def _old_image_name() -> str:
    """The image's old name when Kiboto's container was started from it, else "". Kiboto's own updater
    moves to the new name; where Unraid or a Compose file does the updating, the person changes it there."""
    if not runtime.in_container():
        return ""
    image = str(((_own_container_info() or {}).get("Config") or {}).get("Image") or "")
    return "ghcr.io/" + legacy_names.OLD_IMAGE_REPO if legacy_names.OLD_IMAGE_REPO in image else ""


_IMAGE_REPO = "ghcr.io/" + product.IMAGE_REPO
# CI publishes every image under the name from before the rebrand too (until 2.2): installs made
# before find their updates there, and this version accepts both (legacy_names)
_IMAGE_REPOS = (_IMAGE_REPO, "ghcr.io/" + legacy_names.OLD_IMAGE_REPO)
_MANIFEST_ACCEPT = ", ".join(
    [
        "application/vnd.oci.image.index.v1+json",
        "application/vnd.docker.distribution.manifest.list.v2+json",
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    ]
)


_TAG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,127}$")  # Docker's tag grammar


def _repo_of(image_ref: str) -> str:
    """Which of our image names a reference uses (the new one when it is neither)."""
    return next((r for r in _IMAGE_REPOS if image_ref.startswith((r + ":", r + "@"))), _IMAGE_REPO)


async def _registry_digest(tag: str, image_repo: str | None = None) -> str | None:
    """Digest GHCR currently serves for a tag of our image under that name, else under the first of
    our names that has the tag (anonymous pull token)."""
    for name in (image_repo,) if image_repo else _IMAGE_REPOS:
        found = await _registry_digest_in(tag, name)
        if found:
            return found
    return None


async def _image_with_tag(tag: str) -> str:
    """Our image with this tag: under the new name when the registry has it there, else the old name,
    which carries every tag until 2.2 (and is the safe choice when the registry can't be asked)."""
    import httpx

    try:
        if await _registry_digest_in(tag, _IMAGE_REPO):
            return f"{_IMAGE_REPO}:{tag}"
    except (httpx.HTTPError, OSError, ValueError):
        logger.debug("[System Update] Could not ask the registry for %s:%s", _IMAGE_REPO, tag, exc_info=True)
    return f"{_IMAGE_REPOS[1]}:{tag}"


async def _registry_digest_in(tag: str, image_repo: str) -> str | None:
    import httpx

    if not _TAG.match(tag or ""):
        return None  # only a real image tag goes into the registry URL
    repo = image_repo.split("/", 1)[1]
    async with httpx.AsyncClient(timeout=6.0) as client:
        tok = await client.get("https://ghcr.io/token", params={"scope": f"repository:{repo}:pull"})
        token = tok.json().get("token") if tok.status_code == 200 else None
        if not token:
            return None
        res = await client.head(
            f"https://ghcr.io/v2/{repo}/manifests/{tag}",
            headers={"Authorization": f"Bearer {token}", "Accept": _MANIFEST_ACCEPT},
        )
        return res.headers.get("docker-content-digest") if res.status_code == 200 else None


def _running_repo_digests() -> list[str]:
    """Registry digests of the image this container runs (empty for a locally built image)."""
    from backend.services.container_mutator import _docker_request

    info = _own_container_info() or {}
    image_id = info.get("Image")
    if not image_id:
        return []
    st, img = _docker_request("GET", f"/images/{image_id}/json")
    if st != 200 or not isinstance(img, dict):
        return []
    return [d.split("@", 1)[1] for d in img.get("RepoDigests") or [] if d.split("@", 1)[0] in _IMAGE_REPOS]


_IMAGE_REF_RE = re.compile(
    r"^(?:"
    + "|".join(re.escape(r) for r in _IMAGE_REPOS)
    + r")(?::[A-Za-z0-9_][A-Za-z0-9_.-]{0,127})?(?:@sha256:[0-9a-f]{64})?$"
)


def _is_official_image_ref(ref: str) -> bool:
    return bool(_IMAGE_REF_RE.match(str(ref or "").strip()))


def _local_repo_digests(image_ref: str) -> list[str]:
    """Registry digests of a local image that belong to our repository."""
    from backend.services.container_mutator import _docker_request

    st, img = _docker_request("GET", f"/images/{image_ref}/json")
    if st != 200 or not isinstance(img, dict):
        return []
    return [d.split("@", 1)[1] for d in img.get("RepoDigests") or [] if d.split("@", 1)[0] in _IMAGE_REPOS]


async def _check_update_signature(target_img: str, expected_digest: str | None, pulled: list[str]) -> dict:
    """Verifies the CI signature of the image about to be installed (UPDATE_SIGNATURES; always on a
    machine that takes only releases, image_signature.signature_mode)."""
    from backend.services.image_signature import signature_mode

    mode = signature_mode()
    if mode == "off":
        return {"checked": False}
    from backend.services.image_signature import SignatureResult, verify_image

    if "@" in target_img:
        digest = target_img.split("@", 1)[1]
    else:
        digest = expected_digest or (pulled[0] if pulled else "")
    from backend.services.image_signature import releases_only

    tags_only = releases_only()  # a machine Kiboto runs takes only releases
    result = await asyncio.to_thread(verify_image, digest, tags_only) if digest else SignatureResult(False, "no digest")
    if result.ok:
        logger.info("[System Update] Image signature verified.")
        return {"checked": True, **result.as_dict()}
    if mode == "warn":
        logger.warning("[System Update] Signature check failed. Continuing in warning mode.")
        add_event(
            "warning",
            "Update signature not verified",
            result.reason,
            event_text("update_sig_unverified", reason=result.reason),
        )
        return {"checked": True, **result.as_dict()}
    logger.error("[System Update] Installation refused because signature verification failed.")
    if tags_only and "not for a release" in result.reason:  # waiting would not change this
        raise HTTPException(
            status_code=502,
            detail="Not updating: this machine installs only released versions of Kiboto, and this image "
            "was built from the main branch.",
        )
    # where the setting can let it through, say so; on a machine that takes only releases it cannot
    anyway = "" if tags_only else " Try again later; UPDATE_SIGNATURES=warn installs it anyway."
    raise HTTPException(
        status_code=502,
        detail=f"Not updating: the image's signature could not be verified ({result.reason}).{anyway}",
    )


@router.get("/system/updates", dependencies=[Depends(require_scope("system:view"))])
async def check_system_updates(force: bool = False, channel: str = "stable"):
    """Release/commit check, then a registry digest check (OPS-18).

    Version strings and commit hashes say a newer release exists; only the image
    digest says whether the image this channel serves differs from the one running.
    When both digests are known they decide update_available.
    """
    result = await _check_system_updates_by_version(force=force, channel=channel)
    if result.get("digest_checked"):
        return await _with_hold(_offer_update(result))
    from backend.config import variant_tag

    tag = variant_tag(CHANNEL_IMAGE_TAG[_channel(result.get("channel"))])
    try:
        remote = await _registry_digest(tag)
        if remote and result.get("channel") in ("stable", "preview") and result.get("error") is None:
            # During publication a moving tag may already serve the next build. Never
            # describe it with another version's release notes or rollout deadline. Preview:
            # the build CI published for the very commit its branch names (sha-<7 characters>).
            named = result["latest_version"]
            named = f"sha-{named[:7]}" if result.get("channel") == "preview" else named
            version_digest = await _registry_digest(variant_tag(named))
            if remote != version_digest:
                result["error"] = "release_unavailable"
                _last_update_check[_channel(result.get("channel"))] = {"ts": 0.0, "data": None}
    except Exception as e:
        logger.debug(f"[System Update] Registry digest lookup failed: {e}")
        remote = None
    try:
        local = await asyncio.to_thread(_running_repo_digests)
    except Exception as e:
        logger.debug(f"[System Update] Could not read the running image digest: {e}")
        local = []
    result["registry_digest"] = remote
    result["running_digests"] = local
    result["digest_checked"] = True
    # A changed digest cannot identify a build when the release or commit lookup failed.
    if remote and local and result.get("error") is None:
        newer_by_version = bool(result.get("update_available"))
        # a build newer than Preview's (from Edge) is not offered Preview's older one
        result["update_available"] = remote not in local and not result.get("running_newer")
        result["update_basis"] = "digest"
        if newer_by_version and not result["update_available"]:
            result["note"] = "A newer version exists, but its image is not published for this channel yet."
    else:
        result["update_basis"] = "version"
    return await _with_hold(_offer_update(result))


async def _with_hold(offer: dict) -> dict:
    """An offered update says which running light machines hold it (Companion; services/update_held)."""
    from backend.services import update_held

    return await asyncio.to_thread(update_held.held, offer)


def _offer_update(result: dict) -> dict:
    from backend.services import update_watch

    offer = update_watch.offer(result, time.time())
    _note_for_console(offer)
    return offer


def _note_for_console(result: dict) -> None:
    from backend.services import console_screen

    console_screen.note_update_check(result)


async def _running_is_newer(client: Any, headers: dict[str, str], current_commit: str, full_sha: str) -> bool:
    """Preview: whether the running build is a later commit of main than Preview's (it came from Edge).
    Unknown (GitHub has no such commit, no answer): False, and the two are compared as different."""
    import httpx

    try:
        resp = await client.get(
            f"https://api.github.com/repos/fr0styx/kiboto/compare/{full_sha}...{current_commit}", headers=headers
        )
        return resp.status_code == 200 and (resp.json() or {}).get("status") == "ahead"
    except (httpx.HTTPError, OSError, ValueError, AttributeError):  # only decides whether it is offered
        return False


async def _preview_commit(client: Any, headers: dict[str, str]) -> tuple[int, str]:
    """The commit the tag preview names (os-nightly.yml makes it a lightweight tag; an annotated one
    is followed to its commit): (HTTP status, full commit sha or "")."""
    resp = await client.get("https://api.github.com/repos/fr0styx/kiboto/git/ref/tags/preview", headers=headers)
    if resp.status_code != 200:
        return resp.status_code, ""
    target = (resp.json() or {}).get("object") or {}
    if target.get("type") == "tag":
        resp = await client.get(target.get("url") or "", headers=headers)
        if resp.status_code != 200:
            return resp.status_code, ""
        target = (resp.json() or {}).get("object") or {}
    sha = str(target.get("sha") or "")
    if target.get("type") != "commit" or not _SHA.fullmatch(sha):
        return 404, ""
    return 200, sha


async def _check_commit_channel(
    channel: str, headers: dict[str, str], current_commit: str, now: float
) -> dict[str, Any]:
    """Edge: the newest commit on main. Preview: the commit its tag names, main's newest that passed
    every check (os-nightly.yml moves it once a day); no tag yet reads as no build published."""
    import httpx

    branch = CHANNEL_REF[channel]
    url = f"https://api.github.com/repos/fr0styx/kiboto/commits/{branch}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            status = 200
            if channel == "preview":
                status, tagged = await _preview_commit(client, headers)
                url = f"https://api.github.com/repos/fr0styx/kiboto/commits/{tagged}"
            resp = await client.get(url, headers=headers) if status == 200 else None
            if resp is not None and resp.status_code == 200:
                data = resp.json()
                latest_sha = data.get("sha", "")[:7]
                full_sha = data.get("sha", "")
                commit_obj = data.get("commit", {})
                msg = (commit_obj.get("message") or "").split("\n")[0]
                author = commit_obj.get("author", {}).get("name", "fr0styx")
                published_at = commit_obj.get("author", {}).get("date")
                # If current commit is known, compare hashes (support both 7-char prefix and full SHA)
                update_available = bool(
                    current_commit
                    and latest_sha
                    and not (
                        current_commit.lower().startswith(latest_sha[:7].lower())
                        or latest_sha.lower().startswith(current_commit[:7].lower())
                    )
                )
                result = {
                    "channel": channel,
                    "current_version": __version__,
                    "current_commit": current_commit,
                    "latest_version": latest_sha,
                    "latest_tag": f"{branch}@{latest_sha}",
                    "update_available": update_available,
                    "release_name": f"{branch} @ {latest_sha}: {msg}",
                    "release_url": f"https://github.com/fr0styx/kiboto/commit/{full_sha}",
                    "published_at": published_at,
                    "release_notes": f"Author: {author}\nCommit: {latest_sha}\nMessage: {msg}",
                    "checked_at": now,
                    "error": None,
                }
                if channel == "preview":
                    # the page shows when it landed, in the person's own time
                    landed = (commit_obj.get("committer") or {}).get("date") or published_at
                    result.update(
                        release_name=f"Preview @ {latest_sha}: {msg}",
                        published_at=landed,
                        release_notes=f"Commit: {latest_sha}\nMessage: {msg}",
                    )
                    if update_available and _SHA.fullmatch(current_commit.lower()):
                        # the changes since the running build
                        result["release_url"] = (
                            f"https://github.com/fr0styx/kiboto/compare/{current_commit}...{full_sha}"
                        )
                        if await _running_is_newer(client, headers, current_commit, full_sha):
                            result.update(update_available=False, running_newer=True)
                _last_update_check[channel] = {"ts": now, "data": result}
                return result
            # Preview before its first night: GitHub has no such tag yet
            status = resp.status_code if resp is not None else status
            missing = channel == "preview" and status in (404, 422)
            error_msg = "release_unavailable" if missing else f"GitHub API HTTP {status}"
    except Exception:
        error_msg = "GitHub API unavailable"

    fallback = {
        "channel": channel,
        "current_version": __version__,
        "current_commit": current_commit,
        "latest_version": current_commit or "unknown",
        "latest_tag": f"{branch}@{current_commit}" if current_commit else branch,
        "update_available": False,
        "release_name": "Preview" if channel == "preview" else "Edge Channel (Latest Commits)",
        "release_url": f"https://github.com/fr0styx/kiboto/{'tree' if channel == 'preview' else 'commits'}/{branch}",
        "published_at": None,
        "release_notes": "",
        "checked_at": now,
        "error": error_msg,
    }
    return fallback


async def _check_system_updates_by_version(force: bool = False, channel: str = "stable"):
    """Check GitHub Releases (stable: the latest promoted release), the tag preview (the commit that
    passed every check) or the branch main (edge), with in-memory caching."""
    import httpx

    channel_key = _channel(channel)
    now = time.time()
    cache_entry = _last_update_check.get(channel_key, {"ts": 0.0, "data": None})
    if not force and cache_entry.get("data") and (now - cache_entry.get("ts", 0) < 300):
        return cache_entry["data"]

    # A failed refresh must not let the next read replay an earlier success on the machine's screens.
    _last_update_check[channel_key] = {"ts": 0.0, "data": None}
    binfo = _get_current_build_info()
    current_commit = binfo["commit"]

    headers = {
        "Accept": "application/vnd.github.v3+json",
        "User-Agent": f"Kiboto-Workbench/{__version__}",
    }

    if channel_key in CHANNEL_REF:
        return await _check_commit_channel(channel_key, headers, current_commit, now)

    # Stable: GitHub's "latest release" skips pre-releases, so a release only shows up here
    # once it has been promoted, which follows its install checks (OPS-07).
    url = "https://api.github.com/repos/fr0styx/kiboto/releases/latest"

    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url, headers=headers)
            data = None
            if resp.status_code == 200:
                from backend.services import update_watch

                data = update_watch.candidate(resp.json())
            if resp.status_code == 200 and data:
                tag = data.get("tag_name", "").strip()
                clean_tag = tag.lstrip("v")
                update_available = _is_newer_version(clean_tag, __version__)

                result = {
                    "channel": channel_key,
                    "current_version": __version__,
                    "current_commit": current_commit,
                    "latest_version": clean_tag or tag,
                    "latest_tag": tag,
                    "update_available": update_available,
                    "release_name": data.get("name") or tag,
                    "release_url": data.get("html_url") or f"https://github.com/fr0styx/kiboto/releases/tag/{tag}",
                    "published_at": data.get("published_at"),
                    "release_notes": data.get("body", ""),
                    "checked_at": now,
                    "error": None,
                }
                _last_update_check[channel_key] = {"ts": now, "data": result}
                return result
            error_msg = "release_unavailable" if resp.status_code == 200 else f"GitHub API HTTP {resp.status_code}"
    except Exception:
        error_msg = "GitHub API unavailable"

    fallback = {
        "channel": channel_key,
        "current_version": __version__,
        "current_commit": current_commit,
        "latest_version": __version__,
        "latest_tag": f"v{__version__}",
        "update_available": False,
        "release_name": f"Kiboto v{__version__}",
        "release_url": "https://github.com/fr0styx/kiboto/releases",
        "published_at": None,
        "release_notes": "",
        "checked_at": now,
        "error": error_msg,
    }
    return fallback


class ApplySystemUpdateRequest(BaseModel):
    channel: str = "stable"
    target_image: str | None = None
    confirmed_version: str = Field(default="", max_length=128)
    confirmed_digest: str = Field(default="", max_length=80)
    revert: bool = False  # SEC-37: installing an older version must be asked for by name
    anyway: bool = False  # NREL-14: update although work is still running
    # Companion: running light machines hold an update; with this they are shut down first, the way
    # Stop in Machines does, and those set to start with Kiboto start with the new version
    stop_light_machines: bool = False
    # Kiboto OS: an older version only with your own password, checked by the root service (OS10-DOOR-7)
    current_password: str = Field(default="", max_length=256)


_PRIVATE_SYNC = "Cloud sync"


def _busy_error(busy: list[str]):
    """409 busy_jobs: the English sentence, and each item with how it was said, so the page lists
    them in the reader's language (OS9-UI-18)."""
    from backend.errors import ApiError

    items = []
    for b in busy[:8]:
        text = getattr(b, "text", None)
        if b == _PRIVATE_SYNC and not text:
            text = {"msg_key": "jobs.kind_cloud_sync", "params": {}}
        items.append({"name": str(b), **({"text": text} if text else {})})
    return ApiError(409, "Still running: " + "; ".join(busy[:8]) + ".", "busy_jobs", extra={"busy": items})


def busy_work() -> list[str]:
    """What an update would cut off: running jobs (backups, restores, copies, syncs), and open
    encrypted folders that would come back locked (NREL-14)."""
    from backend.services.jobs import job_manager
    from backend.services.rclone_engine import personal_sync_busy

    out = [str(j.get("title") or j.get("kind") or "a job") for j in job_manager.list(everyone=True)["active"]]
    if personal_sync_busy():
        out.append(_PRIVATE_SYNC)
    try:
        from backend.errors import SaidText
        from backend.services import encrypted_folders

        out += [
            SaidText(f"the encrypted folder {f['name']} (it will be locked)", "busy_encrypted", name=f["name"])
            for f in encrypted_folders.listing()
            if f["unlocked"] and not f["unlock_at_start"]
        ]
    except (OSError, ValueError):
        logger.debug("busy_work: encrypted folders unknown", exc_info=True)
    return out


_VERSION_TAG = re.compile(r"^v?\d+(?:\.\d+){1,3}$")


def older_than_running(version: str) -> bool:
    """True for a version string (v1.9.4, 1.9.4) older than the one running now."""
    v = (version or "").strip()
    return bool(_VERSION_TAG.match(v)) and _is_newer_version(__version__, v.lstrip("v"))


def _image_version_label(image_ref: str) -> str:
    from backend.services.container_mutator import _docker_request

    st, img = _docker_request("GET", f"/images/{image_ref}/json")
    if st != 200 or not isinstance(img, dict):
        return ""
    return str(((img.get("Config") or {}).get("Labels") or {}).get("org.opencontainers.image.version") or "")


async def _apply_natively(
    target_img: str, version: str, channel: str, signature: Any, user_id: str = "", password: str = ""
) -> Any:
    from backend.services import native_update, release_floor

    # virtual machines are shut down cleanly before the restart; on Kiboto OS those in their own
    # units run on through it (A15). Going back (start_back) still shuts them down: a version from
    # before A15 would not find them again.
    await asyncio.to_thread(machines_first, True, True)
    since = time.time()
    try:
        await asyncio.to_thread(
            functools.partial(
                native_update.start,
                target_img,
                version,
                config.DATA_DIR,
                config.PORT,
                user_id=user_id,
                password=password,  # gitleaks:allow (the typed password field, not a secret)
            )
        )
    except PermissionError as e:  # the root service checked the password for an older version
        if (asked := release_floor.refused_by_root(e)) is None:
            raise
        return asked
    except native_update.StillGettingReady:
        # the root service goes on making it ready: the page watches for the restart or the result
        return {
            "status": "preparing",
            "since": since,
            "channel": channel,
            "target_image": target_img,
            "auto_restarting": True,
            "signature": signature,
            "message": "Kiboto is still getting the update ready; it restarts by itself once it is.",
        }
    except native_update.UpdateBusy as e:
        raise _update_busy(f"The update was not started: {e}", e) from e
    except native_update.UpdateFailed as e:
        if (asked := release_floor.refused_by_root(e)) is not None:
            return asked
        raise _update_failed(f"The update was not applied: {e}", e) from e
    return {
        "status": "restarting",
        "channel": channel,
        "target_image": target_img,
        "auto_restarting": True,
        "signature": signature,
        "message": "Update downloaded. Kiboto is switching to the new version now and will reconnect shortly.",
    }


async def _release_to_install(target_img: str, channel: str) -> str:
    """The release an update installs, when it is known without downloading the image: a version
    asked for by name, or the newest release Stable's own check found (Preview and Edge follow
    commits of main, which have no releases). "" when it is not known."""
    if "@" in target_img:
        return ""
    tag = target_img.rsplit(":", 1)[1] if ":" in target_img.split("/")[-1] else ""
    if _VERSION_TAG.match(tag):
        return tag.lstrip("v")
    if channel != "stable" or tag != CHANNEL_IMAGE_TAG[channel]:
        return ""
    found = await _check_system_updates_by_version(False, channel)
    if found.get("error") or not found.get("update_available"):
        return ""
    return str(found.get("latest_version") or "")


async def _from_native_bundle(
    req: ApplySystemUpdateRequest, target_img: str, channel: str, principal: AuthenticatedPrincipal
) -> Any:
    """Kiboto OS: an update to a release published with a native bundle is made from that bundle
    (ADR 0027 option 3), so the image, about four times its size, is not downloaded. The root service
    looks the bundle up again itself, downloads it and checks it against the release's checksums,
    signed by Kiboto's build service for that very release, before anything of it is unpacked. None:
    this update takes the image as before (no bundle for that version or this machine, one that was
    refused, or one that could not be made ready)."""
    import httpx

    from backend.services import native_bundle, release_floor

    if config.IMAGE_VARIANT == "core" or not native_bundle.fits_this_machine():  # the full image's, for PCs
        return None
    version = req.confirmed_version if channel == "stable" else ""  # Preview and Edge: a commit
    version = version or await _release_to_install(target_img, channel)
    if not version:
        return None
    newer = _is_newer_version(version, __version__)
    if not newer and not (req.revert and older_than_running(version)):
        return None
    try:
        found = await asyncio.to_thread(native_bundle.published, version)
    except (native_bundle.Refused, OSError, httpx.HTTPError):
        logger.warning("[System Update] Native bundle lookup failed. Falling back to the image.")
        return None
    if found is None:
        return None
    if not newer and not req.current_password:
        return release_floor.password_needed()
    _last_update_check[channel]["data"] = None
    _last_update_check[channel]["ts"] = 0.0
    logger.info("[System Update] Installing from the native bundle.")
    signature = {
        "checked": True,
        "verified": True,
        "reason": "the release's checksums are signed by this project's CI; the root service checks them again",
        "identity": found.identity,
    }
    try:
        return await _apply_natively(
            target_img, version, channel, signature, principal.user_id or "", req.current_password
        )
    except HTTPException as exc:
        if exc.status_code != 502:
            raise
        logger.warning("[System Update] Native bundle installation failed. Falling back to the image.")
        return None


async def _confirmed_image(req: ApplySystemUpdateRequest, channel: str) -> str:
    """Bind the dialog to its original offer, even across a busy-work confirmation."""
    from backend.services.image_ref import DIGEST_RE

    changed = HTTPException(status_code=409, detail="The update offer changed. Check for updates again.")
    if not req.confirmed_version or req.target_image or req.revert:
        raise changed
    offer = await check_system_updates(force=True, channel=channel)
    version = offer.get("latest_version")
    digest = offer.get("registry_digest") or ""
    if (
        offer.get("channel") != channel
        or not offer.get("update_available")
        or offer.get("error")
        or version != req.confirmed_version
        or (channel == "stable" and not _VERSION_TAG.fullmatch(req.confirmed_version))
        or (channel == "preview" and not _SHA.fullmatch(req.confirmed_version))
        or digest != req.confirmed_digest
        or not DIGEST_RE.fullmatch(digest)
    ):
        raise changed
    # Pull and recreate by the exact approved digest, even if the tag moves again.
    tag = config.variant_tag(CHANNEL_IMAGE_TAG[channel])
    image = await _image_with_tag(tag)
    return f"{_repo_of(image)}@{digest}"


async def _update_target(req: ApplySystemUpdateRequest, channel: str) -> Any:
    from backend.services import update_watch

    if req.confirmed_version or req.confirmed_digest:
        target_img = await _confirmed_image(req, channel)
    elif channel == "preview" and not (req.target_image and req.revert):
        # Preview installs only the build its check offered, the one that passed every check:
        # never whatever :preview or a named image serves by then
        raise HTTPException(status_code=409, detail="Check for updates again before installing Preview.")
    elif req.target_image:
        # Only this project's images: an update must never install an arbitrary image
        # with full access to the Docker socket and host devices.
        if not _is_official_image_ref(req.target_image):
            raise HTTPException(status_code=400, detail=f"Updates can only install {_IMAGE_REPO} images.")
        target_img = req.target_image
        tag = target_img.rsplit(":", 1)[1] if ":" in target_img.split("/")[-1] else ""
        if older_than_running(tag) and not req.revert:
            raise HTTPException(
                status_code=409,
                detail=f"{tag} is older than this version ({__version__}). To go back, ask for a revert.",
            )
        if older_than_running(tag) and runtime.managed_host() and not req.current_password:
            from backend.services import release_floor

            return release_floor.password_needed()  # asked before anything is downloaded
    else:
        from backend.config import variant_tag

        # Older clients lack the original offer. Do not let them skip a configured delay.
        if channel == "stable" and update_watch.delay_hours():
            raise HTTPException(status_code=409, detail="Check for updates again before installing a staged release.")
        target_img = await _image_with_tag(variant_tag(CHANNEL_IMAGE_TAG[channel]))
    return target_img


def _watch_companion(token: str, stopped: list[str]) -> None:
    from backend.services import self_updater, update_held, vm_qemu, vm_start_checks, vm_store

    resume: list[str] = []
    self_updater.watch_handoff(config.DATA_DIR, token, vm_store.VM_START_LOCK, resume)
    if Z_STATE.shutting_down:
        return  # the next startup now owns recovery
    update_held.start_again(stopped)
    for vm_id in resume:
        try:
            with vm_store.VM_START_LOCK:
                if Z_STATE.shutting_down:
                    return
                records = vm_qemu._load_vms()
                vm = next((v for v in records if v.get("id") == vm_id), None)
                if not vm or not vm.get("start_again") or vm_qemu._is_qemu_process_alive(vm_id):
                    continue
                problem = vm_start_checks.start_problem(vm, records, vm_qemu._is_qemu_process_alive)
                if problem:
                    raise RuntimeError(problem["text"])
                ok, error = vm_qemu._start_qemu(vm, vm_qemu._get_qemu_vnc_port(records, vm_id))
                if not ok:
                    raise RuntimeError(error)
                vm_qemu.save_fields(vm_id, {"state": "running"}, ("start_again", "shutdown_asked_at"))
        except (OSError, ValueError, RuntimeError, LookupError, TypeError):
            logger.exception("[System Update] Could not resume a virtual machine.")


def _replace_companion(image: str, target: str, restore: str | None = None, stop_machines: bool = False) -> bool:
    from backend.errors import ApiError
    from backend.services import lxc_update, self_updater, update_held

    def check_available() -> None:
        if self_updater.helper_active():
            from backend.errors import said
            from backend.services import package_work

            raise ApiError(409, package_work.UPDATE_SAID, "conflict", text=said(package_work.UPDATE_KEY))

    def launch(data: str | None) -> bool:
        nonlocal conflict
        # The helper must verify the mount before asking the monitor owner
        # to finish any VM. A failed launch leaves those machines running.
        if token:
            began = self_updater.spawn_self_updater(image, target, 2.5, restore, verified_data=data, guest_token=token)
        elif data:
            began = self_updater.spawn_self_updater(image, target, 2.5, restore, verified_data=data)
        elif restore:
            began = self_updater.spawn_self_updater(image, target, 2.5, restore)
        else:
            began = self_updater.spawn_self_updater(image, target, 2.5)
        if not began:
            try:
                check_available()
            except (ApiError, OSError, ValueError, RuntimeError) as exc:
                # A pending start still owns the LXC gate. Report the conflict
                # only once handoff has installed its guard against writes.
                conflict = exc
                return True
        return began

    conflict: Exception | None = None
    stopped: list[str] = []
    token = secrets.token_hex(16) if self_updater.guest_handoff_needed(config.DATA_DIR) else ""
    began = False
    try:
        if stop_machines:
            check_available()
            if not self_updater.persistent_data(target):
                raise lxc_update.DiskSafety("Check the persistent /app/data mount before updating.", "lxc_mount")
            stopped = update_held.stop_for_update()
        began = lxc_update.handoff(launch, lambda: self_updater.persistent_data(target), self_updater.helper_active)
        if conflict is not None:
            raise conflict
        return began
    except (OSError, ValueError, RuntimeError) as exc:
        raise ApiError(409, str(exc), "lxc_update_blocked", text=getattr(exc, "text", None)) from exc
    finally:
        if began and (token or stopped):
            threading.Thread(target=_watch_companion, args=(token, stopped), daemon=True, name="UpdateGuests").start()
        elif not began:
            update_held.start_again(stopped)


@router.post(
    "/system/updates/apply",
    dependencies=[
        Depends(require_scope("system:power", "system:manage")),
        Depends(require_confirmation("updates.apply")),
    ],
)
async def post_apply_system_update(
    req: ApplySystemUpdateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """
    Pulls the latest Kiboto image and initiates a graceful self-update. Kiboto OS: a version older than
    this one only with your own password (409 admin_password_needed until then), checked by the root
    service, which reads the version from the image itself (OS10-DOOR-7).
    """
    from backend.services.container_mutator import pull_container_image

    channel = _channel(req.channel)
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if await asyncio.to_thread(running_from_copy):  # an update made in a copy is gone at the next start (A8)
        from backend.errors import ApiError
        from backend.errors import said as _said

        raise ApiError(409, FROM_COPY_SAID[0], "from_copy", text=_said(FROM_COPY_SAID[1]))
    busy = [] if req.anyway else await asyncio.to_thread(busy_work)
    if busy:
        from backend.errors import ApiError

        raise _busy_error(busy)
    await asyncio.to_thread(_data_key_first)
    target_img = await _update_target(req, channel)
    if not isinstance(target_img, str):
        return target_img
    if runtime.managed_host() and (via := await _from_native_bundle(req, target_img, channel, principal)) is not None:
        return via  # Kiboto OS: the release's native bundle, the image not downloaded (ADR 0027)

    # Invalidate cached update check so immediate post-update checks reflect the new state
    _last_update_check[channel]["data"] = None
    _last_update_check[channel]["ts"] = 0.0

    # Log the operation only. The request also carries password confirmation.
    logger.info("[System Update] Starting image update.")

    # 0. The digest the registry serves for this tag right now: the pulled image must be exactly
    #    that one, so the tag can't move between the check and the download (OPS-1)
    expected_digest = req.confirmed_digest or None
    tag = target_img.rsplit(":", 1)[1] if ":" in target_img.split("/")[-1] else "latest"
    if "@" not in target_img:
        try:
            expected_digest = await _registry_digest(tag, _repo_of(target_img))
        except Exception:
            logger.warning("[System Update] Registry digest lookup failed.")

    # 1. Pull the image
    try:
        await asyncio.to_thread(pull_container_image, target_img, 300.0)
    except Exception as exc:
        logger.error("[System Update] Image pull failed.")
        # 502, not 500: the person is told that the download failed and why, not "something went wrong"
        raise HTTPException(status_code=502, detail=f"The new version could not be downloaded: {exc}") from exc

    # 1b. The pulled image must carry a digest from our registry repository.
    try:
        pulled = await asyncio.to_thread(_local_repo_digests, target_img)
    except Exception:
        pulled = []
        logger.warning("[System Update] Pulled image inspection failed.")
    if not pulled:
        raise HTTPException(status_code=502, detail=f"The downloaded image is not from {_IMAGE_REPO}; not updating.")
    if expected_digest and expected_digest not in pulled:
        raise HTTPException(
            status_code=409,
            detail="The image changed while it was downloading (a new build was published). Check for updates again.",
        )

    # 1b'. Nor an older version under a newer name, unless a revert was asked for (SEC-37)
    try:
        label = await asyncio.to_thread(_image_version_label, target_img)
    except Exception:
        label = ""
    if older_than_running(label) and not req.revert:
        raise HTTPException(
            status_code=409,
            detail=f"The downloaded image is version {label}, older than this one ({__version__}). Not updating.",
        )

    # 1c. The image must be signed by this project's CI (cosign keyless, Sigstore bundle)
    signature = await _check_update_signature(target_img, expected_digest, pulled)

    # 2a. On a machine Kiboto runs on without a container: the new version is made ready beside
    #     this one and a helper switches to it (and back, if it does not hold)
    if runtime.managed_host():
        if older_than_running(label) and not req.current_password:
            from backend.services import release_floor

            return release_floor.password_needed()
        return await _apply_natively(
            target_img,
            label or req.confirmed_version or tag,
            channel,
            signature,
            principal.user_id or "",
            req.current_password,
        )

    # 2. Check if running inside container with docker socket access
    sock_path = docker_sock()
    if os.path.exists(sock_path):
        target_container = product.CONTAINER
        try:
            self_info = _own_container_info()
            if self_info and self_info.get("Name"):
                target_container = self_info["Name"].lstrip("/")
        except Exception:
            ignored("backend.api.system.post_apply_system_update")

        spawned = await asyncio.to_thread(
            _replace_companion, target_img, target_container, None, req.stop_light_machines
        )
        if spawned:
            return {
                "status": "restarting",
                "channel": channel,
                "target_image": target_img,
                "auto_restarting": True,
                "signature": signature,
                "message": "Update downloaded. Kiboto is recreating the container now and will reconnect shortly.",
            }

    return {
        "status": "pulled",
        "channel": channel,
        "target_image": target_img,
        "auto_restarting": False,
        "signature": signature,
        "message": "Latest image downloaded to host. Please restart container via Unraid or Docker Compose to finalize.",
    }


def _previous_versions() -> list[dict[str, Any]]:
    from backend import runtime

    if runtime.managed_host():  # versions are folders beside each other, not images
        from backend.services import native_update

        return native_update.versions_to_go_back_to(config.DATA_DIR)
    from backend.services.container_mutator import _docker_request
    from backend.services.data_snapshot import list_snapshots

    out = []
    for snap in list_snapshots(config.DATA_DIR):
        image = snap.get("from_image") or ""
        if not image or snap.get("kind") == "revert":
            continue
        available = False
        try:
            st, _ = _docker_request("GET", f"/images/{image}/json")
            available = st == 200
        except Exception:
            available = False
        out.append(
            {
                "id": snap["id"],
                "created_at": snap.get("created_at"),
                "version": snap.get("from_version") or "",
                "image": image,
                "tag": snap.get("from_tag") or "",
                "image_available": available,
            }
        )
    return out


@router.get("/system/updates/last-result", dependencies=[Depends(require_scope("system:view", "system:manage"))])
def get_last_update_result():
    """How the last in-app update or revert ended (OPS-7)."""
    from backend.services.self_updater import last_update_result, reason_words

    data = last_update_result(config.DATA_DIR) or {}
    if not data:
        return {"result": None}
    out = {k: data.get(k) for k in ("result", "reason", "at", "to_image")}
    words = reason_words(str(data.get("reason") or ""))
    if isinstance(words, dict):
        out["reason_text"] = words  # the reason in the reader's language
    return out


@router.get("/system/updates/previous", dependencies=[Depends(require_scope("system:power", "system:manage"))])
async def get_previous_versions():
    """Versions this install can go back to: a pre-update snapshot whose image is still on the host."""
    return {"current_version": __version__, "previous": await asyncio.to_thread(_previous_versions)}


class RevertSystemUpdateRequest(BaseModel):
    snapshot_id: str
    current_password: str
    anyway: bool = False  # go back although work is running (a job stuck after a broken update)


@router.post(
    "/system/updates/revert",
    dependencies=[
        Depends(require_scope("system:power", "system:manage")),
        Depends(require_confirmation("updates.revert")),
    ],
)
async def post_revert_system_update(
    req: RevertSystemUpdateRequest, principal: AuthenticatedPrincipal = Depends(get_current_principal)
):
    """Goes back to the version before the last update and restores the data as it was then (OPS-01)."""
    from backend.passwords import verify_password
    from backend.users_db import get_user_by_id

    user = get_user_by_id(principal.user_id) if principal and principal.user_id else None
    if not user or not await asyncio.to_thread(verify_password, req.current_password, user.get("password_hash", "")):
        raise HTTPException(status_code=403, detail="Current password is incorrect.")

    match = next((p for p in await asyncio.to_thread(_previous_versions) if p["id"] == req.snapshot_id), None)
    if not match:
        raise HTTPException(status_code=404, detail="That previous version is not available.")
    # going back restarts Kiboto and its root service, as an update does: a backup, restore or
    # replication running then was cut off without a word (A11). `kiboto revert` at the console
    # goes back regardless.
    from backend.errors import ApiError
    from backend.errors import said as _said
    from backend.services.boot_environments import FROM_COPY_SAID, running_from_copy

    if await asyncio.to_thread(running_from_copy):  # a revert made in a copy is gone at the next start
        raise ApiError(409, FROM_COPY_SAID[0], "from_copy", text=_said(FROM_COPY_SAID[1]))
    busy = [] if req.anyway else await asyncio.to_thread(busy_work)
    if busy:
        raise _busy_error(busy)
    if not match["image_available"]:
        raise HTTPException(status_code=409, detail="The previous image is no longer on this host.")
    from backend import runtime

    if runtime.managed_host():
        from backend.services import native_update

        await asyncio.to_thread(_data_key_first)
        await asyncio.to_thread(machines_first)
        from backend.services import release_floor

        try:  # a release older than the floor: the root service checks this password itself (OS10-DOOR-7)
            await asyncio.to_thread(
                functools.partial(
                    native_update.start_back,
                    match["id"],
                    config.DATA_DIR,
                    config.PORT,
                    user_id=principal.user_id or "",
                    password=req.current_password,  # gitleaks:allow (the typed password field, not a secret)
                )
            )
        except PermissionError as e:
            if (asked := release_floor.refused_by_root(e)) is None:
                raise
            return asked
        except native_update.UpdateBusy as e:
            raise _update_busy(f"Could not go back: {e}", e) from e
        except native_update.UpdateFailed as e:
            if (asked := release_floor.refused_by_root(e)) is not None:
                return asked
            raise _update_failed(f"Could not go back: {e}", e) from e
        add_event(
            "warning",
            "Updates",
            f"Reverting to {match['version'] or 'the previous version'}",
            event_text("update_revert" if match["version"] else "update_revert_prev", version=match["version"] or ""),
        )
        return {
            "status": "restarting",
            "version": match["version"],
            "auto_restarting": True,
            "message": "Reverting. Kiboto is restoring the previous version and its data and will reconnect shortly.",
        }

    target_container = product.CONTAINER
    try:
        self_info = _own_container_info()
        if self_info and self_info.get("Name"):
            target_container = self_info["Name"].lstrip("/")
    except Exception:
        ignored("backend.api.system.post_revert_system_update")

    logger.warning("[System Update] Reverting to %s (snapshot %s)", match["version"] or match["image"], match["id"])
    spawned = await asyncio.to_thread(_replace_companion, match["image"], target_container, match["id"])
    if not spawned:
        raise HTTPException(status_code=500, detail="Could not start the revert.")
    add_event(
        "warning",
        "Updates",
        f"Reverting to {match['version'] or 'the previous version'}",
        event_text("update_revert" if match["version"] else "update_revert_prev", version=match["version"] or ""),
    )
    return {
        "status": "restarting",
        "version": match["version"],
        "auto_restarting": True,
        "message": "Reverting. Kiboto is restoring the previous version and its data and will reconnect shortly.",
    }


@router.get("/system/network-topology", dependencies=[Depends(require_scope("system:view", "system:config"))])
async def system_network_topology():
    """
    Expose complete host networking topology, physical NIC carrier states,
    link negotiation speeds (10GbE / 2.5GbE / 1GbE / 100M), duplex, MTU,
    bonding, bridges, and Docker bridge IP mappings.
    """
    from backend.hardware.net.host import current_host
    from backend.hardware.network import get_network_topology

    def _with_host() -> dict:
        topo = get_network_topology()
        # what this host lets Kiboto change, so the page draws fields or read-only rows (SET-16, D2)
        topo["host"] = current_host().capabilities()
        return topo

    return await asyncio.to_thread(_with_host)


@router.get(
    "/system/security-posture",
    dependencies=[Depends(require_scope("system:view", "system:config", "users:read"))],
)
async def system_security_posture(request: Request):
    """
    Evaluates real-time security posture across authentication, MFA, HTTPS,
    guest network shares, and API credential hygiene.
    Returns security score (0-100), letter grade (A-F), and actionable remediation issues.
    """
    from backend.services.security_advisor import evaluate_security_posture

    return await asyncio.to_thread(evaluate_security_posture, request)


@router.post(
    "/system/security-posture/fix/{fix_id}",
    dependencies=[Depends(require_scope("system:config")), Depends(require_confirmation("security.advisor_fix"))],
)
async def system_security_fix(fix_id: str, principal: AuthenticatedPrincipal = Depends(get_current_principal)):
    """Applies one Security Advisor fix (B11): tightens a setting an upgraded install kept."""
    from backend.services.safe_defaults_advisor import FIXES, apply_fix

    if fix_id not in FIXES:
        raise HTTPException(status_code=404, detail="Unknown fix")
    try:
        message = await asyncio.to_thread(apply_fix, fix_id, principal=principal)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    who = getattr(principal, "username", None) or "admin"
    try:
        from backend.state import add_event, event_text

        how = getattr(message, "text", None)
        change = {"key": how["msg_key"], "default": str(message), "params": how["params"]} if how else str(message)
        details = {**event_text("security_fix_applied", who=who, change=change), "fix": fix_id}
        add_event("info", "Security Advisor fix applied", f"{who}: {message}", details=details)
    except Exception as e:
        logger.debug(f"[SecurityAdvisor] Could not record event: {e}")
    return {"ok": True, "fix": fix_id, "message": str(message), "text": getattr(message, "text", None)}
