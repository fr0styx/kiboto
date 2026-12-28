"""Regression tests for Batch 1.3 (r556): idle CPU, DRM sysfs cache, WAL cache, event_store & scheduler."""

from __future__ import annotations

import glob
import time

from backend import db, event_store, sqlite_conn
from backend.hardware import host_telemetry
from backend.services import scheduler, stats_collector


def test_drm_sysfs_paths_cached_across_samples(monkeypatch, tmp_path) -> None:
    act = tmp_path / "rps_act_freq_mhz"
    mx = tmp_path / "rps_max_freq_mhz"
    rc6 = tmp_path / "rc6_residency_ms"
    act.write_text("450")
    mx.write_text("2600")
    rc6.write_text("1000")

    calls = {"n": 0}

    def fake_glob(pattern: str) -> list[str]:
        calls["n"] += 1
        if "rps_act_freq" in pattern:
            return [str(act)]
        if "rps_max_freq" in pattern:
            return [str(mx)]
        if "rc6_residency" in pattern:
            return [str(rc6)]
        return []

    monkeypatch.setattr(host_telemetry, "_DRM_SYSFS_PATHS", None)
    monkeypatch.setattr(host_telemetry, "_DRM_SYSFS_HOST", None)
    monkeypatch.setattr(host_telemetry, "_GPU_LAST_SAMPLE", {"ts": 0.0, "util_pct": 0.0, "rc6_by_path": {}})
    monkeypatch.setattr(glob, "glob", fake_glob)

    first = host_telemetry._sample_gpu_dynamic()
    first_globs = calls["n"]
    assert first["cur_freq_mhz"] == 450
    assert first["max_freq_mhz"] == 2600
    assert first_globs > 0

    second = host_telemetry._sample_gpu_dynamic()
    assert calls["n"] == first_globs  # zero additional glob.glob() calls on subsequent ticks
    assert second["cur_freq_mhz"] == 450


def test_sqlite_conn_wal_pragma_cached_per_file(tmp_path) -> None:
    db_file = str(tmp_path / "cache_test.db")
    sqlite_conn._WAL_READY.clear()

    c1 = sqlite_conn.connect("ai_conversations", db_file)
    mode = c1.execute("PRAGMA journal_mode;").fetchone()[0]
    c1.close()
    assert str(mode).lower() == "wal"
    assert any(p == db_file for p, _ in sqlite_conn._WAL_READY)

    # Second connect hits the cache and still works cleanly
    c2 = sqlite_conn.connect("ai_conversations", db_file)
    assert c2.execute("SELECT 1").fetchone()[0] == 1
    c2.close()


def test_event_store_uses_history_session(monkeypatch, tmp_path) -> None:
    used = {"history": 0}
    real_history = db.history_session

    def spy_history():
        used["history"] += 1
        return real_history()

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "ev.db"))
    db.close_history_connection()
    monkeypatch.setattr(event_store, "_state", {"table_in": "", "pruned": 0.0, "said": 0.0})
    monkeypatch.setattr(db, "history_session", spy_history)

    assert event_store.save([{"id": 1, "ts": int(time.time()), "level": "info", "title": "Test", "message": "Hi"}])
    assert used["history"] >= 1
    db.close_history_connection()


def test_stats_collector_reuses_heavy_ui_fields_when_idle(monkeypatch) -> None:
    calls = {"docker": 0, "storage": 0}
    monkeypatch.setattr(
        stats_collector.ChassisEngine,
        "detect_hardware_features",
        lambda: {
            "has_lcd": False,
            "has_mcu": False,
            "has_ir": False,
            "has_button": False,
            "has_custom_hardware": False,
            "has_lightbar": False,
            "has_sdcard": False,
        },
    )
    monkeypatch.setattr(stats_collector.broadcaster, "get_subscriber_count", lambda: 0)
    monkeypatch.setattr(stats_collector, "events_snapshot", lambda: [{"id": 1}])
    monkeypatch.setattr(
        stats_collector,
        "read_docker_containers",
        lambda: calls.__setitem__("docker", calls["docker"] + 1) or [{"name": "app"}],
    )
    monkeypatch.setattr(
        stats_collector, "read_storage", lambda: calls.__setitem__("storage", calls["storage"] + 1) or {"pools": []}
    )
    monkeypatch.setattr(stats_collector, "get_cpu_telemetry", lambda: {"util": 5})
    monkeypatch.setattr(stats_collector, "get_dmi_telemetry", lambda: {"board": "x"})
    monkeypatch.setattr(stats_collector, "get_os_telemetry", lambda: {"os": "linux"})
    monkeypatch.setattr(stats_collector, "get_gpu_telemetry", lambda: {"name": "igpu"})
    monkeypatch.setattr(stats_collector, "get_npu_telemetry", lambda: {"name": "npu"})
    monkeypatch.setattr(stats_collector, "get_ai_reindex_status", lambda: {"running": False})
    monkeypatch.setattr(stats_collector, "read_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(stats_collector, "read_mem", lambda: {"pct": 10})
    monkeypatch.setattr(stats_collector, "read_media_slots", lambda: [])
    monkeypatch.setattr(stats_collector, "check_media_slot_transitions", lambda s: None)
    monkeypatch.setattr(stats_collector, "read_uptime", lambda: 100)
    monkeypatch.setattr(stats_collector, "drive_bays", lambda: [])
    monkeypatch.setattr(stats_collector, "read_unraid_status", lambda: {})
    monkeypatch.setattr(stats_collector, "read_ups_status", lambda: {})

    stats_collector._IDLE_POLL_STATE["last_full"] = 0.0
    stats_collector.Z_STATE.cached_stats = {}

    args = (
        0,
        0,
        0,
        0,
        40.0,
        False,
        0,
        [],
        {},
        [],
        {},
        False,
        "auto",
        "0 OK",
        False,
        35.0,
        35.0,
        35.0,
        50,
        30,
        True,
        False,
        0,
        True,
        False,
        0,
        False,
        60,
        45,
        60,
        38,
    )
    first = stats_collector._build_payload(*args)
    stats_collector.Z_STATE.cached_stats = first["data"]
    assert calls["docker"] == 1 and calls["storage"] == 1
    assert {"chassis", "chassis_label", "chassis_known"} <= first["data"].keys()  # the desktop and the setup read them

    # Second tick immediately while idle reuses cached docker/storage
    second = stats_collector._build_payload(*args)
    assert calls["docker"] == 1 and calls["storage"] == 1
    assert second["data"]["docker"] == [{"name": "app"}]

    # Connecting a browser immediately forces a fresh read
    monkeypatch.setattr(stats_collector.broadcaster, "get_subscriber_count", lambda: 1)
    stats_collector._build_payload(*args)
    assert calls["docker"] == 2 and calls["storage"] == 2


def test_opportunistic_short_smart_never_wakes_standby(monkeypatch) -> None:
    called = []
    monkeypatch.setattr(scheduler, "_OPP_SMART_CHECK", {"at": 0.0})
    monkeypatch.setattr(scheduler, "read_unraid_status", lambda: {"parity_check_running": False})
    monkeypatch.setattr(scheduler, "_discover_disks", lambda: [{"dev": "/dev/sda"}, {"dev": "/dev/sdb"}])

    def fake_smart(dev: str, test_type: str, skip_if_standby: bool = True):
        called.append((dev, test_type, skip_if_standby))
        # the shapes run_disk_smart_test really answers with
        if dev == "/dev/sda":
            return {"success": False, "skipped": True, "dev": dev}
        return {"success": True, "dev": dev, "test_type": "short", "polling_minutes": 1}

    saved = {}
    monkeypatch.setattr(scheduler, "run_disk_smart_test", fake_smart)
    monkeypatch.setattr(scheduler, "save_smart_schedule", lambda c: saved.update(c) or c)

    now = 1_800_000_000.0
    cfg: dict = {}
    started = scheduler._opportunistic_short_smart(cfg, now)
    assert started == ["/dev/sdb"]
    assert all(skip is True for _, _, skip in called)
    assert saved["last_short_by_disk"]["/dev/sdb"] == now
    assert "/dev/sda" not in saved["last_short_by_disk"]


def test_scheduler_usb_disks_and_weakness_feed_prechecks(monkeypatch) -> None:
    from backend.services import frigate_events, two_way_sync, usb_copy, weakness_feed

    spawned: list[str] = []
    monkeypatch.setattr(usb_copy, "tick", lambda: None)
    monkeypatch.setattr(scheduler, "on_its_own", lambda name, fn, *a: spawned.append(name) or True)

    # Idle: no active sync pairs, Frigate off -> 0 threads spawned
    monkeypatch.setattr(two_way_sync, "list_pairs", lambda: [{"state": "paused"}])
    monkeypatch.setattr(frigate_events, "settings", lambda: {"enabled": False})
    scheduler._run_usb_disks()
    assert spawned == []

    # Active sync pair & Frigate enabled -> both spawned
    monkeypatch.setattr(two_way_sync, "list_pairs", lambda: [{"state": "active"}])
    monkeypatch.setattr(frigate_events, "settings", lambda: {"enabled": True})
    scheduler._run_usb_disks()
    assert spawned == ["two-way sync", "Frigate"]

    # Pre-check errors fall back safely to spawning
    spawned.clear()
    monkeypatch.setattr(two_way_sync, "list_pairs", lambda: (_ for _ in ()).throw(OSError("boom")))
    monkeypatch.setattr(frigate_events, "settings", lambda: (_ for _ in ()).throw(ValueError("bad")))
    scheduler._run_usb_disks()
    assert spawned == ["two-way sync", "Frigate"]

    # Weakness feed: not due -> no spawn; due -> spawn; error -> swallowed
    spawned.clear()
    monkeypatch.setattr(weakness_feed, "due", lambda now: False)
    scheduler._maybe_run_weakness_feed(1000.0)
    assert spawned == []

    monkeypatch.setattr(weakness_feed, "due", lambda now: True)
    scheduler._maybe_run_weakness_feed(1000.0)
    assert spawned == ["weakness feed"]

    monkeypatch.setattr(weakness_feed, "due", lambda now: (_ for _ in ()).throw(RuntimeError("err")))
    scheduler._maybe_run_weakness_feed(1000.0)


def test_opportunistic_short_smart_notes_each_test_so_the_next_waits_30_days(monkeypatch) -> None:
    """A real start answers {"success": True}: it is noted, and the next hourly look starts nothing.
    Reading a "status" key it never sets ran a short test on every awake drive every hour."""
    calls = []
    monkeypatch.setattr(scheduler, "read_unraid_status", lambda: {"parity_check_running": False})
    monkeypatch.setattr(scheduler, "_discover_disks", lambda: [{"dev": "/dev/nvme0n1"}, {"dev": "/dev/sdc"}])

    def real_shape(dev: str, test_type: str, skip_if_standby: bool = True):
        calls.append(dev)
        if dev == "/dev/sdc":
            return {"success": False, "error": "SMART not supported", "dev": dev}
        return {"success": True, "dev": dev, "test_type": test_type, "polling_minutes": 1}

    saved: dict = {}
    monkeypatch.setattr(scheduler, "run_disk_smart_test", real_shape)
    monkeypatch.setattr(scheduler, "save_smart_schedule", lambda c: saved.update(c) or c)
    cfg: dict = {}
    t0 = 1_800_000_000.0
    monkeypatch.setattr(scheduler, "_OPP_SMART_CHECK", {"at": 0.0})
    assert scheduler._opportunistic_short_smart(cfg, t0) == ["/dev/nvme0n1"]
    assert saved["last_short_by_disk"] == {"/dev/nvme0n1": t0, "/dev/sdc": t0}  # the refusal waits too
    calls.clear()
    for hour in range(1, 25):  # a day of hourly looks
        assert scheduler._opportunistic_short_smart(cfg, t0 + hour * 3600 + 1) == []
    assert calls == []
    assert scheduler._opportunistic_short_smart(cfg, t0 + scheduler.OPPORTUNISTIC_SMART_INTERVAL_SECS + 3601) == [
        "/dev/nvme0n1"
    ]


def test_the_schedule_file_keeps_the_per_drive_notes(monkeypatch, tmp_path) -> None:
    """save_smart_schedule kept only its own keys: the note of each drive's monthly short test and
    the long tests owed to sleeping drives were dropped, so both re-ran or never ran."""
    monkeypatch.setattr(scheduler, "SMART_SCHEDULE_FILE", str(tmp_path / "smart_schedule.json"))
    cfg = scheduler.get_smart_schedule()
    cfg["last_short_by_disk"] = {"/dev/nvme0n1": 1_800_000_000, "/dev/sda": "bad"}
    cfg["long_owed"] = {"/dev/sdb": 1_799_000_000.5}
    scheduler.save_smart_schedule(cfg)
    again = scheduler.get_smart_schedule()
    assert again["last_short_by_disk"] == {"/dev/nvme0n1": 1_800_000_000.0}
    assert again["long_owed"] == {"/dev/sdb": 1_799_000_000.5}
    scheduler.save_smart_schedule({"short_test_hour": 4})  # a change from the page keeps them
    assert scheduler.get_smart_schedule()["long_owed"] == {"/dev/sdb": 1_799_000_000.5}


def test_opportunistic_short_smart_cooldown_and_parity_guards(monkeypatch) -> None:
    monkeypatch.setattr(scheduler, "_OPP_SMART_CHECK", {"at": 1000.0})
    assert scheduler._opportunistic_short_smart({}, 1050.0) == []

    monkeypatch.setattr(scheduler, "_OPP_SMART_CHECK", {"at": 0.0})
    monkeypatch.setattr(scheduler, "read_unraid_status", lambda: {"parity_check_running": True})
    assert scheduler._opportunistic_short_smart({}, 5000.0) == []

    monkeypatch.setattr(scheduler, "_OPP_SMART_CHECK", {"at": 0.0})
    monkeypatch.setattr(scheduler, "read_unraid_status", lambda: {"parity_check_running": False})
    monkeypatch.setattr(scheduler, "_discover_disks", lambda: [{"dev": ""}, {"dev": "/dev/sda"}])
    assert scheduler._opportunistic_short_smart({"last_short_by_disk": {"/dev/sda": 4999.0}}, 5000.0) == []
