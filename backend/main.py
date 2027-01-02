"""
Kiboto - Application Entrypoint
Modular Backend Architecture
"""

import asyncio
import atexit
import contextlib
import glob
import json
import os
import re
import secrets
import signal
import sys
import threading
import time
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.staticfiles import StaticFiles

from backend import __version__, config, legacy_names
from backend.api import api_router
from backend.api.webdav import proxy_router as webdav_proxy_router
from backend.auth import auth_middleware, purge_legacy_session_files
from backend.config import (
    COLLECTOR_WATCHDOG_SECS,
    DATA_DIR,
    LED_STATE_FILE,
    SETTINGS,
    STATIC_DIR,
    _load_security,
    is_using_default_password,
    logger,
)
from backend.db import init_db
from backend.errors import register_error_handlers
from backend.fast_json import FastJSONResponse
from backend.fsutil import read_json
from backend.hardware.cpu import read_cpu_util
from backend.hardware.fans import failsafe_release_fans
from backend.hardware.led import apply_led_state
from backend.hardware.network import read_ip
from backend.hardware.storage import detect_chassis_model
from backend.ignored_errors import ignored
from backend.logging_config import correlation_id_ctx, correlation_id_from, setup_structured_logging
from backend.quiet_server import QuietServer
from backend.services import alert_choices
from backend.services.backup_engine import stop_backup_scheduler
from backend.services.broadcaster import broadcaster
from backend.services.button_listener import button_listener_daemon
from backend.services.lcd_renderer import render_lcd_loop
from backend.services.notifications import close_notification_client
from backend.services.stats_collector import smart_poller_daemon, stats_collector_daemon
from backend.services.webdav_engine import get_webdav_engine
from backend.settings import test_mode
from backend.state import Z_STATE, _load_events, add_event, event_text, place_events

place_events(alert_choices.place_of)  # before anything can write an entry (Notification settings › Alerts)


def _proxy_of_the_door(wait: float = 5.0) -> bool:
    """On a machine Kiboto runs the host door runs the Docker proxy (ADR 0006 step 7): Kiboto uses
    its socket and starts none of its own. False where there is no door, or its proxy is not up."""
    from backend import door, runtime
    from backend.services.native_update import UNIT_DIR

    if not runtime.managed_host() or not os.path.exists(os.path.join(UNIT_DIR, "kiboto-door.service")):
        return False
    end = time.monotonic() + wait
    while not os.path.exists(door.DOCKER_SOCK):
        if time.monotonic() >= end:
            logger.warning("[Main] The host door's Docker proxy is not there; Kiboto starts its own")
            return False
        time.sleep(0.1)
    os.environ["KIBOTO_DOCKER_SOCK"] = door.DOCKER_SOCK
    logger.info("[Main] Docker API calls go through the host door's allow-list proxy at %s", door.DOCKER_SOCK)
    return True


def _proxy_container(wait: float = 10.0) -> bool:
    """The Companion's kiboto-docker container (OSIMAGE-14) holds the Docker socket; Kiboto's own
    container has none and uses that container's allow-list proxy at KIBOTO_DOCKER_SOCK. True when
    that socket is there (waited for a moment: both containers start together)."""
    sock = legacy_names.getenv("KIBOTO_DOCKER_SOCK")
    if not sock:
        return False
    end = time.monotonic() + wait
    while not os.path.exists(sock):
        if time.monotonic() >= end:
            logger.warning(
                "[Main] No Docker: the kiboto-docker container's socket %s is not there; is it running?", sock
            )
            return False
        time.sleep(0.2)
    logger.info("[Main] Docker API calls go through the kiboto-docker container's allow-list proxy at %s", sock)
    from backend.services import docker_box

    docker_box.check(sock, DATA_DIR)  # the same version as Kiboto, or it says so and how to fix it
    return True


def _start_docker_proxy(supervise) -> None:
    """Runs the Docker API allow-list proxy as its own process and points the app at it (SEC-09)."""
    import subprocess
    import sys

    from backend.config import RAW_DOCKER_SOCK

    if legacy_names.getenv("KIBOTO_DOCKER_PROXY", "on") == "off" or test_mode():
        return
    if not os.path.exists(RAW_DOCKER_SOCK):
        _proxy_container()  # the Companion's own: the socket is in kiboto-docker, not here
        return
    if _proxy_of_the_door():
        return
    sock = legacy_names.getenv("KIBOTO_DOCKER_PROXY_SOCK", "/run/kiboto/docker.sock")

    def run() -> None:
        env = {**os.environ, "KIBOTO_DOCKER_PROXY_SOCK": sock}
        env.pop("KIBOTO_DOCKER_SOCK", None)
        env.pop(legacy_names.old_env_name("KIBOTO_DOCKER_SOCK") or "", None)
        rc = subprocess.run([sys.executable, "-m", "backend.docker_proxy"], env=env).returncode  # runs until stopped
        if rc == -signal.SIGTERM:
            time.sleep(3)  # Kiboto being stopped ends this process too before then: that is no crash
        raise RuntimeError(f"docker proxy exited with code {rc}")

    supervise("DockerProxy", run)
    for _ in range(50):
        if os.path.exists(sock):
            os.environ["KIBOTO_DOCKER_SOCK"] = sock
            logger.info("[Main] Docker API calls go through the allow-list proxy at %s", sock)
            return
        time.sleep(0.1)
    logger.warning("[Main] Docker proxy did not start; using the Docker socket directly")


def _photo_vector_daemon() -> None:
    """Photo vectors in the background (B14), after startup and the caption queue."""
    import time as _time

    from backend.services import photo_vectors
    from backend.services.jobs import PassReport
    from backend.services.rag_engine import get_rag_engine
    from backend.services.vision_queue import system_idle

    _time.sleep(90)
    # handed in: the search side imports photo_vectors, and the Jobs centre imports the search side
    report = PassReport("photo_vectors", "Preparing photos for search by meaning", "jobs.t.photo_vectors")
    photo_vectors.get_queue(get_rag_engine(), system_idle, report).run_forever()


def _thumb_backfill_daemon() -> None:
    """Missing photo and video thumbnails made while idle, only on disks that are awake (NPERF-8)."""
    import time as _time

    from backend.services import thumb_prefetch
    from backend.services.rag_engine import get_rag_engine
    from backend.services.vision_queue import system_idle

    thumb_prefetch.restore_queue()  # what opened folders still had waiting before the restart (NPERF-10)
    _time.sleep(180)
    thumb_prefetch.Backfill(get_rag_engine(), system_idle).run_forever()


def _supervise_photo_passes(supervise) -> None:
    """The idle-only photo passes: vectors for search by meaning (B14), thumbnails ready ahead of
    time (NPERF-8), and the index's older 224 px pictures made again upright at 512 px."""
    from backend.services import photo_thumb_redo

    supervise("PhotoVectors", _photo_vector_daemon)
    supervise("ThumbBackfill", _thumb_backfill_daemon)
    supervise("PhotoThumbRedo", photo_thumb_redo.daemon)


def _video_details_daemon() -> None:
    """Films' and shows' details from TMDb, from the index's names only; nothing runs until an
    administrator sets the household's key (Videos P2)."""
    from backend.services import video_meta

    video_meta.daemon()


def _start_network_services() -> None:
    """WebDAV and the NUT server for the family's PCs (FEAT-11), the media server for TVs, when they
    are turned on."""
    try:
        get_webdav_engine().start_if_enabled()
    except Exception as e:
        logger.warning("Could not auto-start WebDAV engine: %s", e)
    from backend.services.nut_server import start_if_enabled as start_nut_server

    start_nut_server()
    from backend.services import ha_takeover

    # NFEAT-8: <name>.local, its container on the app's current image. A first NAS of a pair asks
    # its second one first: if that took over, this box holds the name back (two would answer).
    ha_takeover.name_at_start()
    from backend.services import iscsi_target

    iscsi_target.ensure_soon()  # disks for other computers: its container on the app's current image (off by default)
    from backend.services import tier_merge, tiering

    tier_merge.ensure_soon()  # the merged folders' container, when there are any (none by default)
    tiering.watch_soon()  # listens for file opens in the folders that have tiering on (none by default)
    from backend.services import hw_helper_container

    hw_helper_container.ensure_soon()  # SEC-24 step 2: the hardware helper on the app's current image
    from backend.services import dlna

    dlna.start_soon()  # the media server for TVs at home, as it was left (off by default)
    from backend.services import federation

    federation.start_at_boot()  # Friends' Kiboto's port 8095, only while it is on (off by default)
    from backend.services import netboot

    netboot.at_start()  # install on a PC: PCs still readied in time are answered again (off by default)


def _warn_default_password() -> None:
    logger.warning("=" * 60)
    logger.warning("[SECURITY WARNING] Default password ('admin') is active!")
    logger.warning("[SECURITY WARNING] Change it in Settings, People.")
    logger.warning("=" * 60)
    add_event(
        "warning",
        "Default Password In Use",
        "The system is using the default password 'admin'. Please change it in Settings.",
        event_text("default_login"),
    )


def _seal_plain_settings() -> None:
    """Once: the directory bind password, the sign-in provider's client secret, the alert channels'
    secrets and people's Immich keys saved in plain text before they were sealed are sealed now
    (OS9-SECURITY-11, FM-13)."""
    from backend.services import immich_photos, ldap_auth, notifications, oidc

    for kind in (ldap_auth, oidc, notifications, immich_photos):
        try:
            kind.seal_stored()
        except (OSError, ValueError, RuntimeError) as e:
            logger.error("[Main] Could not encrypt the secrets in %s: %s", kind.__name__, e)
    from backend.services import rclone_conf

    try:  # rclone's settings: their sealed copies made or brought up to date (FM-25b)
        rclone_conf.settle(os.path.dirname(config.RCLONE_CONFIG_FILE))
    except (OSError, ValueError, RuntimeError) as e:
        logger.error("[Main] Could not seal rclone's settings: %s", e)


def _startup_databases(_data_key_problem: Any) -> Any:
    """startup_system: the databases created or migrated, once the checks before them have run."""
    # check, the snapshot, the repair and the encryption check above (ARC-17)
    import backend.config as _config
    from backend import db_crypto
    from backend.db_schema import NewerDatabaseError, check_versions, stamp_versions
    from backend.users_db import init_users_db

    _existing_install = os.path.exists(_config.USERS_DB_PATH)  # before it is created (B11, D1)
    init_users_db()
    try:
        from backend.services import install_defaults

        install_defaults.apply_once(_existing_install)
        install_defaults.apply_steps(_existing_install)
    except Exception as e:
        logger.error(f"[Main] Could not record the install defaults: {e}")
    if not _data_key_problem:
        from backend.services.ai_conversations_db import init_conversations_db

        init_conversations_db()
    init_db()
    _load_security()
    purge_legacy_session_files()
    _load_events()
    try:
        from backend.services import security_upgrade

        security_upgrade.run_once()  # v1.9.2: revoke old credentials, disable unsafe WebDAV
        security_upgrade.run_1_10_2_once()  # v1.10.2: token, role, backup and WebDAV cleanup
        security_upgrade.run_1_12_once()  # 1.12: two-factor accounts get their own SMB password
        security_upgrade.run_passkey_smb_once()  # passkey accounts too (OS10-SEC-5)
        security_upgrade.run_2_0_2_once()  # 2.0.2 (B2): kids and guests open only shared folders
        security_upgrade.run_activity_files_once()  # storage admins: file changes in shared folders only
        security_upgrade.end_forever_tokens_at_start()  # every token ends, at most a year from now
    except Exception as e:
        logger.error(f"[Main] Security upgrade step failed: {e}")
    import sqlite3

    try:
        from backend.services.notif_prefs import migrate_kind_bells_once, migrate_signin_mail_once

        migrate_signin_mail_once()  # Activity's new-device e-mail is the Sign-ins E-mail tick now
        migrate_kind_bells_once()  # each of Files' kinds has its own bell tick (notifcv-c)
        from backend.services.camera_alerts_move import move_once

        move_once()  # camera alerts: from the shared channels to each administrator's own (mkt-n)
    except (OSError, ValueError, sqlite3.Error) as e:
        logger.error("[Main] Could not move the new-device e-mail setting: %s", e)
    try:
        from backend.services.share_link_owners import forget_orphans_once

        forget_orphans_once()  # share links of people deleted before their links went with them
    except (OSError, ValueError, sqlite3.Error) as e:
        logger.error("[Main] Could not remove the share links of deleted people: %s", e)
    try:
        from backend import legacy_names
        from backend.fsutil import atomic_write_json

        legacy_names.rename_at_start(DATA_DIR, atomic_write_json)  # names stored before the rebrand, renamed once
        from backend.services.encrypted_folders import rename_hidden_folders

        rename_hidden_folders()  # before anything opens an encrypted folder
        from backend import runtime

        if not runtime.without_root():  # on Kiboto OS the boot unit does it, as root
            from backend.services.pools_at_boot import adopt_zfs_marks

            adopt_zfs_marks()
    except (OSError, ValueError, RuntimeError) as e:
        logger.error("[Main] Could not rename names stored before the rebrand: %s", e)
    _nfs_exports_safe_at_start()
    _sharing_of_deleted_remotes_at_start()
    try:
        from backend.api.auth import retire_admin_password_copy

        retire_admin_password_copy()  # ARC-9: one copy of the admin password, no SHA-256 hashes
    except Exception as e:
        logger.error(f"[Main] Could not retire the old admin password copy: {e}")
    stamp_versions()
    try:
        from backend.services.self_updater import report_last_update_result

        report_last_update_result(DATA_DIR)  # event + notification if the last update rolled back (OPS-7)
    except Exception as e:
        logger.error(f"[Main] Could not report the last update result: {e}")
    try:
        from backend.services import shared_keys

        shared_keys.report_refused(DATA_DIR)  # a stored key that opened nothing at this start (STORAGE-12)
    except (OSError, ValueError, RuntimeError) as e:
        logger.error("[Main] Could not say which stored keys opened nothing: %s", e)
    from backend.services.rag_engine import RAG_DB_PATH as _rag_db_path

    db_crypto.prepare_in_background(_rag_db_path)
    if not _data_key_problem:
        try:
            from backend.services import key_replace
            from backend.services.ai_conversations_db import get_db_path as _conv_path

            key_replace.finish_in_background([_conv_path(), _rag_db_path])  # E1, when a replacement waits
        except (OSError, RuntimeError, ValueError, ImportError) as e:
            logger.error("[Main] Could not finish replacing the data key: %s", e)
    if _data_key_problem:
        add_event("error", "AI data locked", _data_key_problem, event_text("ai_data_locked", problem=_data_key_problem))
    try:
        from backend.services.key_rotation import reseal_old_values

        reseal_old_values()  # values sealed before the rebrand, sealed again once
    except (OSError, ValueError, RuntimeError) as e:
        logger.error("[Main] Could not seal stored secrets again: %s", e)
    try:
        from backend.secret_box import migrate_plaintext_mfa_secrets

        migrate_plaintext_mfa_secrets()
    except Exception as e:
        logger.error(f"[Main] Could not encrypt stored two-factor secrets: {e}")
    _seal_plain_settings()
    try:
        from backend.services.data_permissions import harden_data_permissions

        harden_data_permissions()
    except Exception as e:
        logger.warning(f"[Main] Could not tighten data permissions: {e}")
    read_ip()  # Pre-populate IP cache at startup
    detect_chassis_model()  # Pre-populate chassis model cache


def _nfs_exports_safe_at_start() -> None:
    """NFS rules saved before that let a client act as root are switched, saved and served now (the
    engine does it when it is made), not when something first reads the shares. Reads one small
    file when nothing needs switching; the exports are applied only when a rule changed."""
    try:
        from backend.services.nfs_engine import get_nfs_engine

        get_nfs_engine()
    except (OSError, ValueError, RuntimeError) as e:
        logger.error("[Main] Could not check the saved NFS exports: %s", e)


def _sharing_of_deleted_remotes_at_start() -> None:
    """A cloud remote deleted before its sharing went with it left the list of who may open it,
    and a new remote with that name was shared with them again: such records are dropped."""
    try:
        from backend.services import remote_meta

        gone = remote_meta.forget_deleted_remotes()
        if gone:
            logger.warning("[Main] Sharing of deleted cloud remotes removed: %s", ", ".join(gone))
    except (OSError, ValueError) as e:
        logger.error("[Main] Could not check the sharing of deleted cloud remotes: %s", e)


def _startup_device_links() -> Any:
    """startup_system: host KVM, vhost-net, USB and hidraw nodes linked into the container."""
    for node, host_node in [
        ("/dev/kvm", "/host/dev/kvm"),
        ("/dev/vhost-net", "/host/dev/vhost-net"),
        ("/dev/mem", "/host/dev/mem"),
        ("/dev/bus/usb", "/host/dev/bus/usb"),
        ("/dev/usb", "/host/dev/usb"),
    ]:
        if not os.path.exists(node) and os.path.exists(host_node):
            try:
                os.symlink(host_node, node)
                logger.info(f"[DEV] Auto-linked {node} -> {host_node}")
            except OSError as e:
                logger.debug(f"[DEV] Could not link {node}: {e}")

    # Auto-link any character hidraw devices (/host/dev/hidraw*) into container /dev
    for h_node in glob.glob("/host/dev/hidraw*"):
        target_node = os.path.join("/dev", os.path.basename(h_node))
        if not os.path.exists(target_node):
            try:
                os.symlink(h_node, target_node)
                logger.info(f"[DEV] Auto-linked {target_node} -> {h_node}")
            except OSError as e:
                logger.debug(f"[DEV] Could not link {target_node}: {e}")

    # A fresh install's first-time password is announced where it is made; only a literal 'admin'
    # left from an older install earns the warning and the lasting event.
    if is_using_default_password() and config.password_is_admin():
        _warn_default_password()

    led_cfg = read_json(LED_STATE_FILE, None)
    if isinstance(led_cfg, dict):
        try:
            apply_led_state(led_cfg)
        except OSError as e:
            logger.warning(f"Failed to apply initial LED state: {e}")


def _startup_schedulers() -> Any:
    """startup_system: the schedulers, supervised and beating once a loop."""
    # once a loop, so one that hangs shows as stalled (REL-18)
    from backend.services.backup_engine import backup_scheduler_daemon, mark_interrupted_jobs
    from backend.services.supervisor import supervise

    try:
        mark_interrupted_jobs()  # cut off by the restart
    except Exception as e:
        logger.warning(f"[Main] Could not mark interrupted backups: {e}")
    try:
        from backend.services.fs_transfer import transfer_manager

        transfer_manager.load_interrupted()  # copies and moves cut off by the restart (REL-25)
    except Exception as e:
        logger.warning(f"[Main] Could not load the saved transfers: {e}")
    try:
        from backend.services.recycle_bin import grace_start

        grace_start()  # D9: what is in a bin now keeps 30 days from this first start
    except Exception as e:
        logger.warning(f"[Main] Could not start the Recycle Bin grace period: {e}")
    try:
        from backend.services import backup_place_move

        backup_place_move.start_in_background()  # backups written on the system disk before (OS10-APPSVM-2)
    except (ImportError, RuntimeError) as e:
        logger.warning("[Main] Could not start moving backups off the system disk: %s", e)
    supervise("BackupScheduler", backup_scheduler_daemon, beat_every=60)

    from backend.services.scheduler import scheduler_daemon

    supervise("TaskScheduler", scheduler_daemon, beat_every=60)  # SMART tests and scrubs on schedule

    from backend.services.protection_jobs import watch_daemon

    supervise("BackupWatch", watch_daemon, beat_every=60)  # backup alerts in their own thread

    from backend.services import remote_mounts

    supervise("CloudFolders", remote_mounts.daemon, beat_every=180)  # ADR 0021: back after a restart, idle let go

    def _start_rag() -> None:
        try:
            from backend.services.rag_engine import get_rag_engine

            get_rag_engine()
            logger.info("[Kib] Spin-up auto-learner & standby guard daemon initialized.")
        except Exception as e:
            logger.warning("Could not auto-start Kib spin-up watcher: %s", e)

    return _start_rag


def start_vm_now(vm: dict, vms: list) -> str:
    """Starts one machine as "start with the NAS" does: '' when it runs, else why not (also told
    in the activity log). Autostart and the shared start order (ADR 0012) both use it."""
    from backend.api import vms as vms_api
    from backend.services import vm_qemu, vm_start_checks

    vm_id = str(vm.get("id"))
    logger.info("[VM Autostart] Starting VM '%s' (ID: %s)...", vm.get("name"), vm_id)
    # the checks the VM page's Start makes: devices in use, real free memory, disk space, a copy
    problem = vm_start_checks.start_problem(vm, vms_api._load_vms(), vms_api._is_qemu_process_alive)
    why = problem["text"] if problem else ""
    with vms_api.VM_START_LOCK:
        if Z_STATE.shutting_down:
            return "Kiboto is shutting down."
        ok, err = (False, why) if why else vms_api._start_qemu(vm, vms_api._get_qemu_vnc_port(vms, vm_id))
        if ok:
            vm_qemu.save_fields(vm_id, {"state": "running"}, ("start_again", "shutdown_asked_at"))
            return ""
    # a failed automatic start was in the server log only (SET-14)
    name = str(vm.get("name") or vm_id)
    logger.warning("[VM Autostart] %s did not start: %s", name, err)
    if problem and problem["slug"] == "vm_device_in_use":
        held = problem["params"]
        add_event(
            "warning",
            "Virtual machine did not start",
            f"{name} was set to start with the NAS and did not start: {held['device']} is in use by "
            f"{held['vm']}, which is running.",
            event_text("vm_autostart_held", name=name, device=held["device"], vm=held["vm"]),
        )
    else:
        add_event(
            "warning",
            "Virtual machine did not start",
            f"{name} was set to start with the NAS and did not start: {err}",
            event_text("vm_autostart_failed", name=name, reason=str(err or "")),
        )
    return str(err or "it did not start")


def start_vm_in_turn(vm_id: str) -> str:
    """The shared start order's turn of a machine (ADR 0012): the same start as autostart."""
    from backend.api import vms as vms_api
    from backend.services import vm_qemu

    vms = vms_api._load_vms()
    vm = next((v for v in vms if str(v.get("id")) == vm_id), None)
    if not vm:
        return "no such machine"
    try:
        why = start_vm_now(vm, vms)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as e:  # the walk goes on to the next
        logger.warning("[Start order] Could not start %s: %s", vm.get("name") or vm_id, e)
        return f"it could not be started: {e}"
    if not why and vm.get("start_again"):
        vm_qemu.save_fields(vm_id, {}, ("start_again",))
    return why


def _autostart_one(vm: dict, vms: list) -> None:
    """One machine of "start with the NAS": started after its wait unless it runs already."""
    import time

    from backend.api import vms as vms_api
    from backend.services import vm_qemu

    vm_id = str(vm.get("id"))
    again = bool(vm.get("start_again"))
    if vm.get("state") != "running" and not vms_api._is_qemu_process_alive(vm_id):
        time.sleep(min(600, max(0, int(vm.get("autostart_delay_s") or 0))))
        if Z_STATE.shutting_down or not start_vm_now(vm, vms):
            return
    if again and not Z_STATE.shutting_down:
        vm_qemu.save_fields(vm_id, {}, ("start_again",))  # asked once, not at every start


def _autostart_guarded(vm: dict, vms: list) -> None:
    try:
        _autostart_one(vm, vms)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as e:  # never keeps the next ones back
        logger.warning("[VM Autostart] Could not start %s: %s", vm.get("name") or vm.get("id"), e)


def autostart_vms():
    """Starts the machines set to start with the NAS, and those Kiboto shut down for a restart.
    Machines in the shared start order (ADR 0012) are left to it: it starts them at their turn."""
    try:
        import time

        from backend.services import vm_backup, vm_backup_test

        vm_backup_test.put_back_interrupted()  # a restore cut off by the restart: the machine's own files
        time.sleep(3.0)  # Brief pause to allow storage and bridge initialization
        from backend.api import vms as vms_api
        from backend.services import start_order, vm_qemu

        vm_qemu.adopt_running()  # machines in their own units ran on while Kiboto was away (A15)
        vm_backup.sweep_interrupted()  # a backup cut off by the restart: its snapshot and folder
        from backend.services import vm_leftovers

        vm_leftovers.sweep_interrupted()  # a disk move or "Free N GB" cut off: its copies settled (A11-REL-16)
        from backend.services import lxc_desktop, lxc_machines, vm_household

        if vm_household.start_none():  # "Don't start any machines": they stay off until it is turned off
            logger.info('[VM Autostart] No machine starts: "Don\'t start any machines" is on')
            lxc_desktop.renew_all()  # running light machines' older desktops: their screen moves to its socket
            return
        vms = vms_api._load_vms()
        # "Start with this Kiboto" in its order and with its wait, and what Kiboto itself shut down: the
        # routers ("starts first") first, each up before the next, then light machines and the rest
        plan = vm_qemu.autostart_plan(vms, skip=start_order.vm_ids())
        routers = [vm for vm in plan if vm.get("starts_first")]
        for vm in routers:
            _autostart_guarded(vm, vms)
            if not vm_qemu.wait_until_up(str(vm.get("id"))):
                logger.warning("[VM Autostart] %s is not up: the machines after it start anyway", vm.get("name"))
        lxc_machines.autostart()  # light machines set to start with the NAS
        lxc_desktop.renew_all()  # light machines' older desktops (just started or running on): screen to its socket
        for vm in (vm for vm in plan if not vm.get("starts_first")):
            _autostart_guarded(vm, vms)
    except Exception as e:
        logger.warning(f"[VM Autostart] Error starting autostart VMs: {e}")


def rejoin_helpers() -> None:
    """Kiboto's helpers that are on (Remote desktop's guacd, ClamAV) are reached again after a new
    Kiboto container was made (tool_network.rejoin)."""
    from backend.services import malware_scan, vm_desktop

    vm_desktop.rejoin()
    malware_scan.rejoin()


def startup_system():
    """System initialization and background services launch."""
    import gc

    gc.set_threshold(50000, 10, 10)
    # Background threads (stats, LCD, pollers) hand the GIL back and forth every 5 ms by default
    # while two of them run; 20 ms cuts those wakeups at no visible cost (PERF-5)
    sys.setswitchinterval(SETTINGS.gil_switch_secs)  # a typo keeps the default (NARC-8)
    setup_structured_logging()
    from backend import users_db

    _door_first()

    users_db.on_status_change(_family_signin_follows_status)  # sign-in to other apps follows a person's status
    from backend.services import smb_hours

    users_db.on_status_change(smb_hours.follow_status)  # a person turned off loses open SMB sessions (OS10-SEC-8)
    users_db.on_people_change(_family_signin_follows_people)  # ... and every other change to the people (SET-19)
    _headscale_people_followed()
    _rights_followed()
    _sign_ins_followed()
    from backend.services.supervisor import install_os_thread_names

    install_os_thread_names()  # threads show their names in top and /proc
    read_cpu_util()
    if DATA_DIR:
        os.makedirs(DATA_DIR, exist_ok=True)

    try:
        from backend.services.identity import apply_saved_timezone

        apply_saved_timezone()  # the time zone chosen in setup (UX-17)
    except Exception as e:
        logger.warning(f"[Main] Could not apply the saved time zone: {e}")

    restored = _apply_staged_restore()
    try:
        from backend.services.pool_copy import drop_index_after_restore

        drop_index_after_restore(DATA_DIR)  # before the pool record is read (it clears the flag)
    except OSError as e:
        logger.error("[Main] The search index of the install before could not be dropped: %s", e)
    try:
        from backend.services import machine_settings

        # the machine's own settings written down for the next settings copy; one a restore brought
        # from another machine becomes an offer on the System page first (A2)
        machine_settings.record()
    except (OSError, ValueError) as e:
        logger.warning("[Main] The machine's own settings could not be written down: %s", e)
    _bring_pools_back()
    if restored:
        _door_after_restore()
    from backend.services import moved_in, offsite_backup

    # settings from another install: shares and off-site backups pointed at this machine's pools
    moved_in.fit_if_pending(DATA_DIR, also=offsite_backup.refit_paths)

    # Refuse databases written by a newer Kiboto before touching them (OPS-03).
    from backend.db_schema import NewerDatabaseError, check_versions, stamp_versions

    try:
        check_versions()
    except NewerDatabaseError as e:
        logger.critical("[Main] %s", e)
        raise SystemExit(3) from e

    # A new build on this data folder without an in-app update (Unraid Docker tab, compose pull):
    # snapshot the data before anything is migrated (OPS-4)
    try:
        from backend.services.data_snapshot import refuse_without_snapshot, snapshot_if_build_changed

        snapshot_if_build_changed(DATA_DIR)
    except Exception as e:
        refuse_without_snapshot(e)  # nothing is migrated without a way back (NREL-19)

    # Damaged databases are found before anything opens them (REL-2)
    try:
        from backend.services.data_health import check_and_repair, check_json_files, install_json_restore

        check_and_repair(DATA_DIR)
        install_json_restore()  # a damaged settings file comes back from the snapshots (REL-21)
        check_json_files(DATA_DIR)
    except Exception as e:
        logger.error("[Main] Could not check the data folder's databases: %s", e)

    # Encryption at rest for the AI chat history (AI-20); the index follows in the background
    from backend import db_crypto
    from backend.services.ai_conversations_db import get_db_path as _conv_db_path

    _data_key_problem = ""
    try:
        _make_machine_key()
        db_crypto.prepare(_conv_db_path())
    except Exception as e:
        _data_key_problem = str(e)
        logger.critical(f"[Encryption] {e}")

    _startup_databases(_data_key_problem)

    _startup_device_links()

    # Supervised: a daemon that crashes is logged and restarted with back-off (ARC-02)
    from backend.services.supervisor import supervise

    _start_docker_proxy(supervise)

    supervise("StatsCollector", stats_collector_daemon, beat_every=10)
    supervise("SmartPoller", smart_poller_daemon, beat_every=30)
    from backend.hardware.fans import is_zettlab_appliance

    if is_zettlab_appliance():
        supervise("ButtonListener", button_listener_daemon)
    else:
        logger.debug("[Main] Non-appliance hardware detected; skipping ButtonListener daemon.")
    supervise("LcdRenderer", render_lcd_loop)
    supervise("FanWatchdog", fan_watchdog_daemon, beat_every=FAN_WATCHDOG_IDLE_SECS)
    if not test_mode():
        from backend.services.vision_queue import vision_daemon

        supervise("VisionCaptioner", vision_daemon)  # AI-14, idle-only
        _supervise_photo_passes(supervise)  # photo vectors, thumbnails ahead of time, older index pictures
        supervise("VideoDetails", _video_details_daemon)  # Videos P2: idle until an admin sets a TMDb key
        from backend.services.ransomware_guard import guard_daemon

        supervise("RansomwareGuard", guard_daemon, beat_every=30)  # M4: guard-file checks
        from backend.services.data_health import data_guard_daemon

        supervise("DataGuard", data_guard_daemon, beat_every=3600)  # REL-2: daily data snapshot
        from backend.services.security_posture_history import posture_schedule_daemon

        supervise("SecurityPostureSchedule", posture_schedule_daemon, beat_every=3600)
        from backend.services.vm_usb import watch_daemon as vm_usb_watch

        supervise("VmUsbWatch", vm_usb_watch, beat_every=30)  # USB plugged in and out of running VMs

    _start_network_services()

    _start_rag = _startup_schedulers()

    # the AI index opens beside startup, so the first page doesn't wait for it (PERF-28); a search
    # that comes first opens it itself (get_rag_engine is locked)
    threading.Thread(target=_start_rag, name="RagStart", daemon=True).start()

    threading.Thread(target=autostart_vms, daemon=True, name="VmAutostart").start()
    _start_the_order()

    # Backup in case the server exits without running the lifespan shutdown.
    # Registered here (not at import) so tooling that imports main.py is inert.
    atexit.register(lambda: Z_STATE.fans_locked or _shutdown_fans("exit"))


def _start_the_order() -> None:
    """One start order for apps and machines (ADR 0012), and the look for changes of apps that
    follow a Git repository (ADR 0011): with nothing set (the default) both only sleep. Kiboto's
    helpers that are on are reached again first (rejoin_helpers)."""
    threading.Thread(target=rejoin_helpers, daemon=True, name="HelperNetwork").start()
    from backend.services import start_order
    from backend.services.supervisor import supervise

    supervise("StartOrder", start_order.keep_watching, start_vm_in_turn)
    from backend.services import git_stacks

    supervise("GitApps", git_stacks.keep_polling)  # apps that follow a repository and asked to be looked after
    from backend.services import share_activity_loop

    supervise("ShareActivity", share_activity_loop.keep_reading, beat_every=share_activity_loop.EVERY_SECS)


def _start_home_assistant() -> None:
    """Home Assistant over MQTT (RES-5): its publisher idles until a broker is set."""
    from backend.services import home_assistant

    home_assistant.start()


def _make_machine_key() -> None:
    """A machine set up for Kiboto makes its data key at the first start and keeps it sealed to
    itself (machine_key.py), so the AI chats and the search index are always encrypted there."""
    from backend import machine_key

    machine_key.ensure()  # also what the settings copy on the pools is encrypted with


def _apply_staged_restore() -> list[str]:
    """A settings restore staged before the restart goes into place first (REL-3). The files it
    moved ([] when there was none or it failed)."""
    from backend.services.backup_engine import RestoreNotApplied, apply_staged_restore

    try:
        return apply_staged_restore(DATA_DIR)
    except RestoreNotApplied:
        return []  # said in the journal, the event log and the Backup card; it waits for the next start
    except Exception:
        # never quiet: the journal gets the whole error, and the Backup card says the restore still waits
        logger.exception("[Main] The staged settings restore was NOT applied")
        return []


def _door_after_restore() -> None:
    """The host door hears that a settings restore was applied, once the pools are back: it takes the
    places its own record misses from the restored files, with its own checks (ADR 0006). A whole-box
    restore on a fresh install brings them back after the door's first start had found none."""
    from backend import door

    if not door.available():
        return
    try:
        done = door.call("restore.applied") or {}
    except (OSError, door.DoorError) as e:  # a door of the version before: its next start takes them
        logger.warning("[Main] The host door was not told about the restore: %s", e)
        return
    if done.get("places"):
        logger.warning("[Main] The host door took the restored places: %s", ", ".join(done["places"]))


def _bring_pools_back() -> None:
    """The pools Kiboto made are imported or mounted again after a restart; nothing else mounts a
    btrfs or ext4 pool. Before shares and apps are looked at, so none of them sees an empty folder."""
    from backend import door
    from backend.hardware.pal import pool_registry
    from backend.services import pools_at_boot

    if not pool_registry.load():
        return
    try:
        door.via("pools.bring_back", pools_at_boot.bring_back)  # root's work (ADR 0006)
        from backend.api.storage import resume_pool_changes

        resume_pool_changes()
    except (OSError, RuntimeError, ValueError) as e:
        logger.error("[Main] The recorded pools could not be brought back: %s", e)


def _resume_sftp() -> None:
    """SFTP that is on serves again after Kiboto (or the machine) started again."""
    try:
        from backend.services.sftp_engine import get_sftp_engine

        get_sftp_engine().resume()
    except (OSError, RuntimeError, ValueError) as e:
        logger.warning("[Main] SFTP could not be started again: %s", e)


def _start_app_names() -> None:
    """On a managed host apps are reached by name through /etc/hosts (services/app_hosts), and a
    trial of network settings that a restart cut short is put back."""
    from backend import runtime

    if runtime.managed_host():
        from backend.hardware.net import managed
        from backend.services import app_hosts
        from backend.services.supervisor import supervise

        supervise("AppNames", app_hosts.keep_in_step)
        from backend.services import smb_signins

        supervise("SmbSignIns", smb_signins.keep_watching)  # failed SMB sign-ins count like the web ones
        from backend.services import machine_screen

        if machine_screen.wanted():
            from backend.api.system import screen_power

            # what the machine's own screen shows, and R there
            supervise("MachineScreen", lambda: machine_screen.serve(screen_power()))
        from backend.services import apps_back, moved_in, pool_copy, pool_places

        try:
            pool_places.settle()  # homes on the first pool, once there is one
            from backend.services import system_disk_move

            # a move from the system disk cut off by a restart (APPSVM-4), beside the start
            threading.Thread(target=system_disk_move.settle, daemon=True, name="system-disk-move").start()
            from backend.services import snapshot_service

            snapshot_service.homes_snapshots()  # and a snapshot of each person's folder, hourly (B8b)
        except (OSError, ValueError, RuntimeError) as e:
            logger.warning("[Main] Where home folders go was not settled: %s", e)
        # the apps' files are there, their containers are not: after settings came back from the copy
        # on the pools, or from a settings backup (a move from the container, a new system disk)
        if pool_copy.restored_at_this_start() or moved_in.restored_at_this_start():
            apps_back.start_soon()
        try:
            from backend import door

            door.via("network.settle", managed.settle)  # through the host door where it runs (ADR 0006)
            door.via("network.ensure_fallback", managed.ensure_fallback)  # reachable after a card moved
        except (OSError, ValueError, RuntimeError) as e:
            logger.error("[Main] A trial of network settings could not be settled: %s", e)
        threading.Thread(target=_machine_at_start, name="MachineTools", daemon=True).start()


def _headscale_people_followed() -> None:
    """The own remote access server's people follow Kiboto's (ADR 0029 H4; nothing while it is off)."""
    from backend import users_db
    from backend.services import headscale_devices

    users_db.on_people_change(headscale_devices.follow_people)
    users_db.on_status_change(headscale_devices.follow_status)


def _rights_followed() -> None:
    """A person's Syncthing computers stop getting a folder they may no longer change (mkt-r): after a
    share's access list, a group, a person's role or status changes (and every hour, scheduler)."""
    from backend import users_db
    from backend.services import desktop_sync, rights_watch

    users_db.on_people_change(rights_watch.changed)
    users_db.on_status_change(rights_watch.status_changed)
    rights_watch.on_change(desktop_sync.tick)


def _sign_ins_followed() -> None:
    """SFTP and WebDAV forget the sign-ins rclone keeps when a person's sign-in changes, and when a
    name is locked after wrong passwords, here or in SFTP's auth proxy (services/file_sign_ins)."""
    from backend import users_db
    from backend.services import file_sign_ins, login_lockout

    users_db.on_sign_in_change(file_sign_ins.forget)
    login_lockout.on_lock(file_sign_ins.locked)
    file_sign_ins.watch_locks()  # the names SFTP's auth proxy locks, in a process of its own


def _door_first() -> None:
    """On a machine Kiboto runs, the host door on this version before anything asks it: the data
    key does, early in startup_system."""
    from backend import runtime

    if runtime.managed_host():
        _door_of_this_version()


def _door_of_this_version() -> None:
    """This version's service files, and the host door started again on this version's code. An
    update switches Kiboto, not the door, and a door of the version before does not know the
    operations this one asks for (ADR 0006)."""
    from backend.services import native_update

    try:
        from backend import door

        native_update.ensure_units(os.path.join(native_update.PREFIX, "current"), door_current=door.current)
    except OSError as e:
        logger.warning("[Main] The service files were not checked: %s", e)
    from backend import door

    if os.path.exists(os.path.join(native_update.UNIT_DIR, "kiboto-door.service")) and not door.wait_open():
        logger.warning("[Main] The host door did not open; what needs root waits for it (door_watch alerts)")


def _confirm_boot_trial() -> None:
    """Clears any armed pre-apt boot-trial watchdog once Kiboto has started cleanly."""
    from backend import door
    from backend.services import boot_environments

    if not door.available():
        return
    try:
        door.via("boot.clear_trial", boot_environments.clear_boot_trial)
    except (OSError, door.DoorError, RuntimeError, ValueError) as e:
        logger.warning("[Main] Boot trial confirmation skipped: %s", e)


def _machine_at_start() -> None:
    """The machine's packages this version needs, then the drive sleep timers. An update is made
    ready by the version that was running, which may not know a package the new one needs; and a
    drive forgets its sleep timer when it loses power."""
    from backend.services import drive_sleep, native_update

    try:
        native_update.add_missing_tools_now()
    except (OSError, native_update.UpdateFailed) as e:
        logger.warning("[Main] The machine's tools were not checked: %s", e)
    from backend.services import host_basics

    host_basics.keys_only_when_pending()  # password sign-in over SSH off, when that is still to do
    _confirm_boot_trial()
    try:
        rows = drive_sleep.at_start()
    except (OSError, ValueError) as e:
        logger.warning("[Main] Drive sleep timers were not set: %s", e)
        return
    if rows:
        logger.info("[Main] Drive sleep timers: %s", rows)


def _reapply_firewall() -> None:
    """The host firewall (audit A13) loads again after a restart, where Kiboto manages it."""
    from backend.services import firewall

    try:
        firewall.reapply_at_start()
    except (OSError, RuntimeError) as e:
        logger.warning("Firewall rules not reloaded: %s", e)
    firewall.watch()  # this thread's own loop: the rules follow a change of the home network


def _reapply_tailscale_options() -> None:
    """The owner's two Tailscale switches again once Tailscale is up: its container starts with
    --reset, which cleared them at every restart (SET-16, network report B7)."""
    import time as _time

    from backend.hardware.net import tailscale

    kept = tailscale.settings()
    if not {"kept_routes", "kept_exit_node"} & set(kept) and tailscale.own_server_args(kept) is None:
        return  # nothing to apply: no polling at all
    for _ in range(10):  # up to five minutes for the container to come up
        _time.sleep(30)
        try:
            if tailscale.installed() and tailscale.reapply_kept():
                return
        except (OSError, ValueError, RuntimeError):
            logger.debug("[Main] Tailscale options not applied yet", exc_info=True)


def _rejoin_app_networks() -> None:
    """Kiboto back on the networks it shares with apps, which an update leaves behind (NSEC-10)."""
    from backend.services.app_networks import rejoin

    rejoin()


def _open_encrypted_folders() -> None:
    """Encrypted folders whose password is kept open when Kiboto starts (FEAT-13)."""
    from backend.services.encrypted_folders import unlock_at_start

    opened = unlock_at_start()
    if opened:
        logger.info("[Main] %d encrypted folder(s) opened", opened)
    from backend.services.encrypted_shares import at_start

    at_start()  # encrypted shared folders an update or a restart closed say so, and stay unserved
    from backend.services.folder_zfs_shares import sync_places

    sync_places()  # encrypted shared folders on ZFS stay registered, open or locked
    from backend.services.ups_watchdog import restart_stopped_apps

    restart_stopped_apps()  # apps stopped for a power cut that shut the server down (NREL-10)
    from backend.services.app_backup import resume_left_paused

    resume_left_paused()  # a backup cut off by a restart left something paused (NREL-17)


FAN_WATCHDOG_IDLE_SECS = 60  # where Kiboto drives no fan, it looks again a minute later (NPERF-6)


def fan_watchdog_daemon():
    """Hand fans back to firmware if the stats collector stops updating.

    The collector is the only thing driving PWM. If it hangs (e.g. a blocked
    smartctl call) the fans would stay frozen at their last value, so after
    COLLECTOR_WATCHDOG_SECS without a heartbeat we engage the failsafe. The
    collector automatically reclaims control once it recovers.

    On a host where Kiboto drives no fan (no PWM in hwmon, no fan registers) there is nothing
    to hand back: after its first minute it looks once a minute instead of every 5 seconds and
    reports no release (NPERF-6).
    """
    from backend.services.supervisor import beat

    started = time.time()
    while not Z_STATE.shutting_down:
        beat("FanWatchdog")
        driving = (
            Z_STATE.fan_driver_mode not in ("none", "host", "bios") or time.time() - started < FAN_WATCHDOG_IDLE_SECS
        )
        time.sleep(5 if driving else FAN_WATCHDOG_IDLE_SECS)
        if Z_STATE.shutting_down:
            break
        hb = Z_STATE.collector_heartbeat
        if not hb or Z_STATE.fans_locked or not driving or test_mode():  # a test server sets no fan (FAN-TEST)
            continue
        stale = time.time() - hb
        if stale > COLLECTOR_WATCHDOG_SECS and not Z_STATE.fans_released:
            logger.error("[WATCHDOG] Stats collector unresponsive for %ss.", int(stale))
            failsafe_release_fans("watchdog")
            add_event(
                "error",
                "Fan Watchdog Triggered",
                f"Stats collector stalled for {int(stale)}s; fans returned to firmware control.",
                event_text("fan_watchdog", secs=int(stale)),
            )


def _shutdown_fans(reason: str):
    if test_mode():  # a test server never set the fans, so it hands nothing back (FAN-TEST)
        return
    try:
        failsafe_release_fans(reason, lock=True)
    except Exception as e:  # never block shutdown
        logger.error("[FANS] Failsafe on %s failed: %s", reason, e)


def configure_thread_limits() -> int:
    """ARC-21: requests to blocking routes run in AnyIO's thread pool; its size is set here
    (SYNC_ROUTE_THREADS), apart from the asyncio pool the services use (KibotoAsyncWorker)."""
    import anyio.to_thread

    from backend import config as _config

    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = _config.SYNC_ROUTE_THREADS
    return limiter.total_tokens


def _family_signin_follows_status(user: dict, active: bool) -> None:
    """A person who is turned off or on: their sign-in to other apps follows at once (SET-10)."""
    from backend.services import family_signin

    if family_signin.config().get("enabled"):
        family_signin.sync(actor="status change")


def _family_signin_follows_people() -> None:
    """Added, renamed, a new role, removed: sign-in to other apps follows (SET-19). It waited for
    "Update people now"."""
    from backend.services import family_signin

    if family_signin.config().get("enabled"):
        family_signin.sync(actor="people change")


def _refresh_share_access() -> None:
    """Network access follows the people and share access as they are now (SET-01): a change an
    older version made without rewriting the Samba settings takes effect at the next start."""
    from backend.services.samba_engine import refresh_access
    from backend.services.share_access import fold_share_lists

    try:
        fold_share_lists()  # Shares R4: a share's own lists join the one table (old lists kept aside)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as e:
        logger.warning("Shares R4: the share lists were not folded: %s", e)
    refresh_access()
    from backend.services import share_homes_fix

    share_homes_fix.warn_at_start()  # shares made before FM-25a that open people's private folders


@asynccontextmanager
async def lifespan(app: FastAPI):
    import concurrent.futures
    import multiprocessing

    from backend import spawns

    spawns.install()  # every process started from here on is counted, by who started it (NPERF-1)
    loop = asyncio.get_running_loop()
    try:
        cpu_cores = multiprocessing.cpu_count()
    except Exception:
        cpu_cores = 4
    worker_count = min(64, max(16, cpu_cores * 4))
    loop.set_default_executor(
        concurrent.futures.ThreadPoolExecutor(max_workers=worker_count, thread_name_prefix="KibotoAsyncWorker")
    )
    configure_thread_limits()
    broadcaster.set_loop(loop)
    startup_system()
    threading.Thread(target=_open_encrypted_folders, name="EncryptedFolders", daemon=True).start()
    threading.Thread(target=_rejoin_app_networks, name="AppNetworks", daemon=True).start()
    threading.Thread(target=_refresh_share_access, name="ShareAccess", daemon=True).start()
    threading.Thread(target=_reapply_tailscale_options, name="TailscaleOptions", daemon=True).start()
    _start_home_assistant()
    _start_app_names()
    threading.Thread(target=_resume_sftp, name="SFTP", daemon=True).start()
    from backend.services import video_gpu

    video_gpu.first_start()  # a GPU that converted before Videos' setting: its test clip, once
    from backend import first_run

    first_run.refresh()  # the first-time code is on the machine's screen while it is waiting
    threading.Thread(target=_reapply_firewall, name="Firewall", daemon=True).start()
    from backend.api.update_watch import watch_loop

    update_task = asyncio.create_task(watch_loop())  # the daily update check (Settings decision 5)
    from backend.api.ddns import ddns_loop

    ddns_task = asyncio.create_task(ddns_loop())  # Dynamic DNS, runs only while it is on (audit A8)
    from backend.api.power_schedule import power_schedule_loop

    power_task = asyncio.create_task(
        power_schedule_loop(start_vm_in_turn)
    )  # and a restart at night; both off by default
    from backend.api.https import renew_loop, start_tls

    start_tls(app)  # HTTPS beside HTTP once a certificate exists (audit A9)
    https_task = asyncio.create_task(renew_loop())
    from backend.services import term_sessions

    term_sessions.resume_at_start()  # Kiboto OS: kept host shells that ran on in their tmux service open again
    from backend.services import power_comes_back, snmp_agent

    try:
        power_comes_back.ask_after_start()  # after Kiboto's own shutdown for a power cut, Power asks once
    except OSError as e:
        logger.warning("Power: the last power cut was not read: %s", e)

    await asyncio.to_thread(snmp_agent.apply)  # the SNMP v3 agent, only while it is on
    from backend.services import activity_watch, change_record

    activity_watch.apply()  # syslog forwarding and activity alerts, only while one is on
    try:
        from backend.services import lcd_splash

        lcd_splash.READY.set()  # Kiboto has started: the front screen's Kib animation may finish
        yield
    finally:
        Z_STATE.shutting_down = True
        update_task.cancel()
        ddns_task.cancel()
        power_task.cancel()
        https_task.cancel()
        snmp_agent.stop()
        change_record.flush()  # what the last requests changed, before its copy goes to syslog
        activity_watch.stop()
        Z_STATE.ui_wake.set()
        broadcaster.shutdown()
        close_notification_client()
        try:
            from backend.services.scheduler import stop_scheduler

            stop_scheduler()
        except Exception:
            ignored("backend.main.lifespan")
        stop_backup_scheduler()
        try:
            get_webdav_engine().stop()
        except Exception:
            ignored("backend.main.lifespan")
        try:
            from backend.services import dlna

            dlna.stop()  # TVs drop the media server from their lists at once (ssdp:byebye)
        except (OSError, RuntimeError):
            logger.warning("The media server did not stop cleanly", exc_info=True)
        try:
            from backend.services.sftp_engine import get_sftp_engine

            get_sftp_engine().shutdown()  # the setting stays; SFTP serves again at the next start
        except Exception:
            ignored("backend.main.lifespan")
        if not Z_STATE.fans_locked:
            _shutdown_fans("shutdown")
        try:
            from backend.state import flush_events

            flush_events()  # events wait up to a few seconds to be written (PERF-27)
            from backend.services.data_health import shutdown_drain_and_checkpoint

            shutdown_drain_and_checkpoint(DATA_DIR)
        except Exception:
            ignored("backend.main.lifespan")


app = FastAPI(
    title="Kiboto",
    version=__version__,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    default_response_class=FastJSONResponse,
)

# Consistent {error, detail, code} error responses
register_error_handlers(app)


# Security headers, authentication and the correlation id run as plain ASGI (NPERF-4): no task
# group and memory stream per body chunk on downloads and streams. Added inner to outer.
from backend.asgi_middleware import CorrelationId, SecurityHeaders, http_function  # noqa: E402


def _current_build() -> str:
    from backend import settings as _settings

    return (_settings.current("build_commit") or "")[:12]


_BUILD_HEADER_PATHS = frozenset(
    {
        "/",
        "/index.html",
        "/api/health",
        "/api/v1/health",
        "/api/auth/me",
        "/api/v1/auth/me",
        "/api/auth/login",
        "/api/v1/auth/login",
    }
)


class _BuildHeaderMiddleware:
    """Adds X-Kiboto-Build to index and boot/health/auth responses so open pages seed the build."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path not in _BUILD_HEADER_PATHS:
            await self.app(scope, receive, send)
            return
        build = _current_build()
        if not build:
            await self.app(scope, receive, send)
            return

        async def send_with_build(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                from starlette.datastructures import MutableHeaders

                h = MutableHeaders(scope=message)
                if "x-kiboto-build" not in h:
                    h["X-Kiboto-Build"] = build
            await send(message)

        await self.app(scope, receive, send_with_build)


app.add_middleware(SecurityHeaders)
app.add_middleware(_BuildHeaderMiddleware)


def _sync_samba_ip_blocks() -> None:
    from backend.services.samba_engine import get_samba_engine

    eng = get_samba_engine()
    eng.generate_and_save_conf()
    eng.reload_service()


def _check_ransomware_write_freeze() -> bool:
    from backend.services import ransomware_guard

    return bool(ransomware_guard.get_guard().frozen)


from backend import auth as _auth_mod  # noqa: E402
from backend import ip_block as _ip_block_mod  # noqa: E402

_auth_mod.register_write_freeze_check(_check_ransomware_write_freeze)
_ip_block_mod.on_block_change(_sync_samba_ip_blocks)
from backend import bridge_peers as _bridge_peers_mod  # noqa: E402
from backend.services import ssrf_guard as _ssrf_guard_mod  # noqa: E402

# looked up at each call, so the reader is always ssrf_guard's own, whatever was in place when main was imported
_bridge_peers_mod.read_networks_with(lambda: _ssrf_guard_mod.container_networks())
from backend.services import change_record as _change_record_wire  # noqa: E402, F401
from backend.services import drive_alerts as _drive_alerts_wire  # noqa: E402, F401
from backend.services import nfs_engine as _nfs_engine_wire  # noqa: E402, F401
from backend.services import notifications as _notifications_wire  # noqa: E402, F401
from backend.services import samba_engine as _samba_engine_wire  # noqa: E402, F401
from backend.services import security_alerts as _security_alerts_wire  # noqa: E402, F401

# every change made through the API, with who made it (Activity log); inner to the sign-in check
app.add_middleware(_change_record_wire.ChangeRecorder)
# a locked desktop's websockets and live streams (backend/session_lock.py); inner to the sign-in check
app.add_middleware(_auth_mod.SessionLockGuard)
app.add_middleware(http_function(auth_middleware))


@app.post("/api/csp-report", include_in_schema=False)
async def csp_report(request: Request):
    """Browsers post CSP violation reports here (report-only mode, FE-06)."""
    from backend.csp import record_report

    body = await request.body()
    if len(body) > 16384:
        return Response(status_code=413)
    with contextlib.suppress(ValueError):
        record_report(json.loads(body or b"{}"))
    return Response(status_code=204)


from backend.incoming import Incoming  # noqa: E402

app.add_middleware(Incoming)  # whether another device sends files now (a restart at night waits)

# Request correlation ID and metrics (outermost of the three)
app.add_middleware(CorrelationId)


# Applies the body size limit to requests sent without a Content-Length (outermost)
from backend.auth import BodySizeLimit, JsonGzip  # noqa: E402

app.add_middleware(JsonGzip)  # JSON answers gzipped; streams and files untouched (PERF-25)
app.add_middleware(BodySizeLimit)

# An app's own name (off until turned on) goes to its sign-in gate; any other Host to Kiboto
from backend.services.app_names import ByName  # noqa: E402

app.add_middleware(ByName)

# A plain request from another machine goes to https:// on the same port (built-in HTTPS; outermost)
from backend.web_front import RedirectToHttps  # noqa: E402

app.add_middleware(RedirectToHttps)

# WebDAV streaming reverse proxy
app.include_router(webdav_proxy_router)

# Phones read the calendars at /dav/ (CalDAV, ADR 0026); off until the household turns it on
from backend.api.caldav import router as caldav_router  # noqa: E402

app.include_router(caldav_router)

# Phone music players at /rest/ (Subsonic, Kiboto's own music server, mkt-s); off until turned on
from backend.api.subsonic import router as subsonic_router  # noqa: E402

app.include_router(subsonic_router)

# Kiboto's own sign-in for apps at /sso (OpenID Connect provider, sso-1); 404 until an admin turns it on
from backend.api.sso_provider import public_router as sso_public_router  # noqa: E402

app.include_router(sso_public_router)

# The family portal: everything under /portal, its own sessions (ADR 0007)
from backend.api.portal import router as portal_router  # noqa: E402

app.include_router(portal_router)

# Console share links: the page and its two routes under /console-share, the link's own cookie (ADR 0016)
from backend.api.console_share import public_router as console_share_public_router  # noqa: E402

app.include_router(console_share_public_router)

# Watch together: the guests' page and its routes under /watch, the session's own cookie
from backend.api.watch_together import public_router as watch_together_public_router  # noqa: E402

app.include_router(watch_together_public_router)

# The phone test of Kiboto's own Headscale server: its page under /port-test (its routes are under /api)
from backend.api.headscale_setup import page_router as port_test_page_router  # noqa: E402

app.include_router(port_test_page_router)

# DMTF Redfish Scalable Platforms Management API
import logging

from backend.api.redfish import router as redfish_router

logger = logging.getLogger("Kiboto")

app.include_router(redfish_router, prefix="/redfish/v1")
app.include_router(redfish_router, prefix="/redfish")

# Register API routers with backwards-compatible /api alias and modern /api/v1 prefix
# /api/v1 is the documented API (tokens, Home Assistant, MCP); /api serves the web UI and is
# not in the OpenAPI document. Token clients on /api get Deprecation/Sunset headers (ARCH-8).
app.include_router(api_router, prefix="/api", include_in_schema=False)
app.include_router(api_router, prefix="/api/v1")

# Paths outside a prefix don't ask its routers (each keeps the state of all its routes once asked)
from backend.route_prefix import ask_only_under_prefix  # noqa: E402

ask_only_under_prefix(app.router)

# Error schema, security schemes and the 401/403/404/429 answers in /openapi.json (ARC-25), and
# the response schemas of the routes without a response_model (ARCH-11), attached when the
# document is first built
from backend.api_docs import install_openapi  # noqa: E402

install_openapi(app)

_OPENAPI_WIRE_CACHE: dict[str, Any] = {"schema": None, "raw": b"", "gz": b"", "etag": ""}


def _openapi_wire_bundle() -> tuple[bytes, bytes, str]:
    import gzip
    import hashlib

    schema = app.openapi()
    if _OPENAPI_WIRE_CACHE["schema"] is not schema:
        raw = json.dumps(schema, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        gz = gzip.compress(raw, compresslevel=6)
        etag = f'W/"{hashlib.blake2b(raw, digest_size=12).hexdigest()}"'
        _OPENAPI_WIRE_CACHE.update(schema=schema, raw=raw, gz=gz, etag=etag)
    return _OPENAPI_WIRE_CACHE["raw"], _OPENAPI_WIRE_CACHE["gz"], _OPENAPI_WIRE_CACHE["etag"]


app.router.routes = [r for r in app.router.routes if getattr(r, "path", None) != app.openapi_url]


@app.get("/openapi.json", include_in_schema=False)
def serve_openapi_json(request: Request):
    from backend.auth import accepts_gzip, etag_matches

    raw, gz, etag = _openapi_wire_bundle()
    headers = {"ETag": etag, "Cache-Control": "private, no-cache", "Vary": "Accept-Encoding"}
    inm = request.headers.get("if-none-match", "")
    if inm and etag_matches(inm.encode("latin-1", "ignore"), etag.encode("ascii")):
        return Response(status_code=304, headers=headers)
    if accepts_gzip(request.headers.get("accept-encoding", "").encode("latin-1", "ignore")):
        return Response(content=gz, media_type="application/json", headers={**headers, "Content-Encoding": "gzip"})
    return Response(content=raw, media_type="application/json", headers=headers)


@app.api_route(
    "/api/{unmatched_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
@app.api_route(
    "/api/v1/{unmatched_path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
    include_in_schema=False,
)
def api_route_not_found(unmatched_path: str):
    raise HTTPException(status_code=404, detail=f"API route '/api/{unmatched_path}' not found.")


_INDEX_CACHE: dict[tuple[str, int, int, bool, str], bytes] = {}
_INDEX_CACHE_MAX = 12


def _read_index_cached(file_path: str, st: os.stat_result, *, is_lcd: bool, encoding: str = "") -> bytes:
    key = (file_path, st.st_mtime_ns, st.st_size, is_lcd, encoding)
    cached = _INDEX_CACHE.get(key)
    if cached is not None:
        return cached
    if is_lcd:
        plain_key = (file_path, st.st_mtime_ns, st.st_size, True, "")
        plain = _INDEX_CACHE.get(plain_key)
        if plain is None:
            with open(file_path, encoding="utf-8") as f:
                plain = (
                    f.read().replace('class="studio-workbench', 'class="studio-workbench lcd-direct').encode("utf-8")
                )
            if len(_INDEX_CACHE) >= _INDEX_CACHE_MAX:
                _INDEX_CACHE.clear()
            _INDEX_CACHE[plain_key] = plain
        if encoding == "gzip":
            import gzip

            data = gzip.compress(plain, compresslevel=5)
        else:
            data = plain
    else:
        with open(file_path, "rb") as f:
            data = f.read()
    if len(_INDEX_CACHE) >= _INDEX_CACHE_MAX:
        _INDEX_CACHE.clear()
    _INDEX_CACHE[key] = data
    return data


@app.get("/")
@app.get("/index.html")
def serve_index(request: Request):
    index_file = os.path.join(STATIC_DIR, "index.html")
    if not os.path.isfile(index_file):
        raise HTTPException(status_code=404, detail="index.html not found")
    is_lcd = request.query_params.get("mode") == "lcd" or "mode=lcd" in str(request.query_params)
    # Revalidated on every load (no-cache), but an unchanged page is answered with 304 (PERF-5)
    headers = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}
    build = _current_build()
    if build:
        headers["X-Kiboto-Build"] = build
    keep = ""
    if not is_lcd:
        from backend.services import start_page

        # The service worker keeps this copy only while the header says 1. A browser merges a 304
        # into the copy it has, so the switch is in the ETag too: turned on or off, the next visit
        # gets the whole page with the new header, never a 304 that leaves the old one in place.
        keep = "1" if start_page.keeps() else "0"
        headers[start_page.KEEP_HEADER] = keep
    picked = None
    lcd_enc = ""
    if not is_lcd:
        # The page is the same for everyone: send the copy the build compressed (FE-01).
        from backend.static_files import pick_precompressed

        picked = pick_precompressed(index_file, request.headers.get("accept-encoding", ""))
    else:
        from backend.auth import accepts_gzip

        if accepts_gzip(request.headers.get("accept-encoding", "").encode("latin-1", "ignore")):
            lcd_enc = "gzip"
    target_path = picked[0] if picked else index_file
    st = os.stat(target_path)
    variant = (f"lcd-{lcd_enc}" if lcd_enc else "lcd") if is_lcd else (picked[1] if picked else "identity")
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}-{variant}{"-keep" if keep == "1" else ""}"'
    headers["ETag"] = etag
    inm_tags = [t.strip().removeprefix("W/") for t in request.headers.get("if-none-match", "").split(",") if t.strip()]
    if etag in inm_tags or "*" in inm_tags:
        return Response(status_code=304, headers=headers)
    body = _read_index_cached(target_path, st, is_lcd=is_lcd, encoding=lcd_enc)
    encoding = picked[1] if picked else lcd_enc
    if encoding:
        return Response(content=body, media_type="text/html", headers={**headers, "Content-Encoding": encoding})
    return Response(content=body, media_type="text/html", headers=headers)


@app.post("/share-target", include_in_schema=False)
def share_target_without_worker():
    """The phone's share sheet posts here and the app's service worker takes it. With no worker (a
    phone dropped it, or the first launch) the files can't be kept here: back to the page, which says
    so, instead of a bare 405 (OS9-UI-22)."""
    from fastapi.responses import RedirectResponse

    return RedirectResponse("/?shared=error", status_code=303)


# Mount static assets using native FastAPI StaticFiles for streaming, proper Range headers, and zero RAM caching
if os.path.isdir(STATIC_DIR):
    from backend.static_files import CompressedStaticFiles

    app.mount("/", CompressedStaticFiles(directory=STATIC_DIR, html=True), name="static")


_MACHINES_ON_EXIT: threading.Thread | None = None


def machines_on_exit() -> None:
    """Kiboto is being stopped from outside (docker stop, an update of the container by hand, the
    NAS going down). Running virtual machines end with it, so they are asked to shut down now, in
    the background, and main() waits for them before it returns. How long Docker lets that take
    is the container's stop time: ten seconds unless it is raised (SET-07)."""
    global _MACHINES_ON_EXIT
    if _MACHINES_ON_EXIT is not None:
        return

    def work() -> None:
        try:
            from backend.api import vms as vms_api
            from backend.services import self_updater, vm_qemu

            if not self_updater.handle_trial_shutdown(DATA_DIR, vms_api.VM_START_LOCK):
                vm_qemu.shut_down_all(turn_off=False, keep_own_units=True)
        except (OSError, RuntimeError, ValueError) as e:
            logger.warning("[VMs] could not shut the virtual machines down: %s", e)

    _MACHINES_ON_EXIT = threading.Thread(target=work, name="VmShutdown", daemon=True)
    _MACHINES_ON_EXIT.start()


class ZettServer(QuietServer):
    """Engage the fan failsafe as soon as a stop signal arrives.

    uvicorn runs the lifespan shutdown only after open connections drain; the
    long-lived SSE streams (incl. the LCD renderer) can keep that from ever
    happening before Docker's SIGKILL, so we don't rely on it alone.
    """

    def handle_exit(self, sig, frame):
        Z_STATE.shutting_down = True
        if not Z_STATE.fans_locked:
            _shutdown_fans(f"signal {sig}")
        machines_on_exit()
        try:  # the front screen's shutdown animation, when one is chosen (at most a few seconds)
            from backend.services import lcd_renderer

            lcd_renderer.splash_at_stop()
        except (ImportError, OSError, RuntimeError, ValueError):  # never let the screen hold up a stop
            logger.debug("[LCD] shutdown animation skipped", exc_info=True)
        super().handle_exit(sig, frame)

    @contextlib.contextmanager
    def capture_signals(self):
        """Wait for the virtual machines before the stop signal is handed back. uvicorn raises a caught
        SIGTERM again as soon as serving ends, which ends the process right there: main()'s own wait came
        too late, so docker stop cut machines off and left a save unrecorded (vmtrial-save, 14 Dec)."""
        with super().capture_signals():
            try:
                yield
            finally:
                if _MACHINES_ON_EXIT is not None:
                    _MACHINES_ON_EXIT.join()  # ends when the machines are off, or after the wait they are given

    async def startup(self, sockets=None):
        """The web port takes HTTPS and plain HTTP (backend/web_front.py): uvicorn's own protocol,
        handed each connection with or without TLS. Without built-in HTTPS, uvicorn's own start; but on
        Kiboto OS never that: it would serve the page to who came to port 80 (ADR 0025)."""
        from backend import runtime, web_front
        from backend.api.https import load_front

        tls = sockets is None and await asyncio.to_thread(load_front)
        kiboto_os = runtime.managed_host()
        if sockets is not None or not (tls or kiboto_os):
            await super().startup(sockets)
            return
        await self.lifespan.startup()
        if self.lifespan.should_exit:
            sys.exit(3)  # uvicorn's STARTUP_FAILURE
        config = self.config
        protocol: Any = config.http_protocol_class  # called as uvicorn's own startup calls it

        def create_protocol(_loop=None):
            return protocol(config=config, server_state=self.server_state, app_state=self.lifespan.state, _loop=_loop)

        try:
            sock = web_front.bind(config.host, config.port, config.backlog)
        except OSError as exc:
            logger.error("The web port %s could not be opened: %s", config.port, exc)
            await self.lifespan.shutdown()
            sys.exit(3)
        from backend.services import short_address, spice_gate

        if kiboto_os:  # also what came to 80 and 443 without a number
            web_front.set_short_address(short_address.busy)
        # Remote Viewer reaches a machine's SPICE through this port (ADR 0031), with HTTPS only
        front = web_front.listen(sock, create_protocol, spice_gate.connect_handler if tls else None)
        self.servers = [front]  # type: ignore[list-item,assignment]
        logger.info("Kiboto answers %s on :%s", "HTTPS and HTTP" if tls else "HTTP only", config.port)
        self.started = True


def server_config(asgi_app: Any, port: int) -> uvicorn.Config:
    """How the web app is served."""
    return uvicorn.Config(
        asgi_app,
        host="0.0.0.0",
        port=port,
        log_level="warning",
        ws="auto",
        ws_max_size=16777216,
        timeout_keep_alive=15,
        timeout_graceful_shutdown=3,
        # off: Kiboto reads X-Forwarded-For / -Proto itself (auth.client_ip, auth.request_is_https), so
        # request.client stays the address that connected, which the trusted-proxy checks need
        proxy_headers=False,
        server_header=False,
        limit_concurrency=256,
    )


def main():
    port = int(os.environ.get("PORT", "8082"))
    logger.info("Kiboto dashboard starting on :%s (version %s)", port, __version__)
    ZettServer(server_config(app, port)).run()
    if _MACHINES_ON_EXIT is not None:  # a stop without a signal; with one, ZettServer.capture_signals waited
        _MACHINES_ON_EXIT.join()


if __name__ == "__main__":
    main()
