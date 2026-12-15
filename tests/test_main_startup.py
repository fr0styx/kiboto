"""Startup and shutdown: supervised daemons, the newer-database guard, the default password warning,
VM autostart, the fan watchdog, the Docker proxy hand-off, the lifespan and signal handling."""

import asyncio
import os
import time

import pytest

from backend import main
from backend.state import Z_STATE


@pytest.fixture
def quiet(monkeypatch):
    """startup_system with every daemon and device recorded instead of started."""
    rec = {"supervised": [], "threads": [], "atexit": [], "events": [], "started": []}
    # nothing that writes the shared test data folder (encryption, permissions, schema stamps)
    noop = lambda *a, **k: None  # noqa: E731
    for target in (
        "backend.db_schema.stamp_versions",
        "backend.services.data_snapshot.snapshot_if_build_changed",
        "backend.db_crypto.prepare",
        "backend.db_crypto.prepare_in_background",
        "backend.services.security_upgrade.run_once",
        "backend.api.auth.retire_admin_password_copy",
        "backend.services.self_updater.report_last_update_result",
        "backend.secret_box.migrate_plaintext_mfa_secrets",
        "backend.services.data_permissions.harden_data_permissions",
        "backend.main.init_db",
        "backend.main._load_security",
        "backend.main.purge_legacy_session_files",
        "backend.main._load_events",
        "backend.main.read_cpu_util",
        "backend.main._nfs_exports_safe_at_start",
        "backend.main._sharing_of_deleted_remotes_at_start",
    ):
        monkeypatch.setattr(target, noop)
    monkeypatch.setattr("backend.db_schema.check_versions", noop)
    monkeypatch.setattr(
        "backend.services.supervisor.supervise", lambda name, fn, *a, **k: rec["supervised"].append(name)
    )
    monkeypatch.setattr(main, "setup_structured_logging", lambda: None)
    monkeypatch.setattr(main, "read_ip", lambda: "10.0.0.2")
    monkeypatch.setattr(main, "detect_chassis_model", lambda: "d6u")
    monkeypatch.setattr(main, "apply_led_state", lambda cfg: None)
    monkeypatch.setattr("backend.services.data_health.check_and_repair", lambda d: {})
    monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", lambda: rec["started"].append("rag"))
    monkeypatch.setattr(main.get_webdav_engine(), "start_if_enabled", lambda: rec["started"].append("webdav"))
    monkeypatch.setattr(main.atexit, "register", lambda fn: rec["atexit"].append(fn))
    monkeypatch.setattr(main, "add_event", lambda level, title, msg, *a, **k: rec["events"].append(title))

    class Thread:
        def __init__(self, target=None, daemon=None, name=None):
            rec["threads"].append((name, target))

        def start(self):
            pass

    monkeypatch.setattr(main.threading, "Thread", Thread)
    return rec


class TestStartup:
    def test_launches_the_supervised_daemons(self, quiet, monkeypatch):
        monkeypatch.setattr("backend.hardware.fans.is_zettlab_appliance", lambda: True)
        main.startup_system()
        assert {"StatsCollector", "SmartPoller", "ButtonListener", "LcdRenderer", "FanWatchdog"} <= set(
            quiet["supervised"]
        )
        assert {"BackupScheduler", "TaskScheduler", "BackupWatch"} <= set(quiet["supervised"])  # ARC-10, REL-18
        dict(quiet["threads"])["RagStart"]()  # the AI index opens in its own thread (PERF-28)
        assert {"rag", "webdav"} <= set(quiet["started"])
        assert "VmAutostart" in [n for n, _ in quiet["threads"]] and quiet["atexit"]

    def test_an_ai_index_that_fails_to_open_does_not_stop_the_start(self, quiet, monkeypatch, caplog):
        def broken():
            raise RuntimeError("index locked")

        monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", broken)
        main.startup_system()
        dict(quiet["threads"])["RagStart"]()  # runs in its own thread (PERF-28): logs, doesn't raise
        assert "rag" not in quiet["started"]

    def test_early_steps_that_fail_are_logged_and_the_start_goes_on(self, quiet, monkeypatch, caplog):
        def boom(*a, **k):
            raise RuntimeError("broken")

        monkeypatch.setattr("backend.services.identity.apply_saved_timezone", boom)
        monkeypatch.setattr("backend.services.backup_engine.apply_staged_restore", boom)
        monkeypatch.setattr("backend.db_crypto.prepare", boom)
        monkeypatch.setattr("backend.services.data_health.check_and_repair", boom)
        main.startup_system()
        text = caplog.text
        assert "Could not apply the saved time zone" in text and "The staged settings restore was NOT applied" in text
        assert "Could not check the data folder" in text
        assert "AI data locked" in quiet["events"]  # the chat history's key problem is shown, not fatal
        assert "StatsCollector" in quiet["supervised"]

    def test_outside_tests_the_idle_daemons_start_too(self, quiet, monkeypatch):
        monkeypatch.setattr(main, "test_mode", lambda: False)
        main.startup_system()
        assert {"VisionCaptioner", "PhotoVectors", "PhotoThumbRedo", "RansomwareGuard", "DataGuard"} <= set(
            quiet["supervised"]
        )

    def test_no_button_listener_on_other_hardware(self, quiet, monkeypatch):
        monkeypatch.setattr("backend.hardware.fans.is_zettlab_appliance", lambda: False)
        main.startup_system()
        assert "ButtonListener" not in quiet["supervised"]

    def test_a_newer_database_stops_the_start(self, quiet, monkeypatch):
        from backend import db_schema

        def newer():
            raise db_schema.NewerDatabaseError("users.db was written by a newer Kiboto")

        monkeypatch.setattr(db_schema, "check_versions", newer)
        with pytest.raises(SystemExit) as exc:
            main.startup_system()
        assert exc.value.code == 3

    def test_default_password_warning(self, quiet, monkeypatch):
        monkeypatch.setattr(main, "is_using_default_password", lambda: True)
        monkeypatch.setattr(main.config, "password_is_admin", lambda: True)
        main.startup_system()
        assert "Default Password In Use" in quiet["events"]

    def test_a_first_time_password_is_not_called_admin(self, quiet, monkeypatch):
        monkeypatch.setattr(main, "is_using_default_password", lambda: True)
        monkeypatch.setattr(main.config, "password_is_admin", lambda: False)
        main.startup_system()
        assert "Default Password In Use" not in quiet["events"]

    def test_failing_services_do_not_stop_the_start(self, quiet, monkeypatch):
        failed = []

        def boom(*_a, **_kw):  # check_and_repair takes the data folder (A11-QA-14): it fails as itself
            failed.append(_a)
            raise RuntimeError("down")

        monkeypatch.setattr("backend.services.data_health.check_and_repair", boom)
        monkeypatch.setattr("backend.services.rag_engine.get_rag_engine", boom)
        monkeypatch.setattr(main.get_webdav_engine(), "start_if_enabled", boom)
        main.startup_system()
        assert "StatsCollector" in quiet["supervised"]
        assert failed  # the services' own failures were met, not a TypeError from the stand-in

    def test_vm_autostart(self, quiet, monkeypatch):
        main.startup_system()
        autostart = dict(quiet["threads"])["VmAutostart"]
        vms = [
            {"id": "a", "name": "A", "autostart": True, "state": "stopped"},
            {"id": "b", "name": "B", "autostart": False, "state": "stopped"},
            {"id": "c", "name": "C", "autostart": True, "state": "stopped"},
            # shut down by Kiboto itself for a restart or an update: comes back once (SET-07)
            {"id": "d", "name": "D", "autostart": False, "state": "stopped", "start_again": True},
            {"id": "e", "name": "E", "autostart": False, "state": "stopped", "start_again": True},
        ]
        saved, started = [], []
        from backend.api import vms as vms_api
        from backend.services import vm_qemu

        monkeypatch.setattr(time, "sleep", lambda s: None)
        monkeypatch.setattr(vms_api, "_load_vms", lambda: vms)
        monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, drop=(): saved.append((vm_id, fields, drop)))
        monkeypatch.setattr(vms_api, "_is_qemu_process_alive", lambda vm_id: vm_id in ("c", "e"))
        monkeypatch.setattr(vms_api, "_get_qemu_vnc_port", lambda v, vm_id: 5901)
        monkeypatch.setattr(vms_api, "_start_qemu", lambda vm, port: (started.append(vm["id"]) or True, None))
        autostart()
        assert started == ["a", "d"]
        assert saved == [
            ("a", {"state": "running"}, ("start_again", "shutdown_asked_at")),
            ("d", {"state": "running"}, ("start_again", "shutdown_asked_at")),
            ("e", {}, ("start_again",)),  # runs already: the wish is forgotten, not kept for the next start
        ]


class TestFanWatchdog:
    def test_releases_the_fans_when_the_collector_stalls(self, monkeypatch):
        released, events = [], []
        monkeypatch.setattr(main, "test_mode", lambda: False)
        monkeypatch.setattr(main, "failsafe_release_fans", lambda reason, **k: released.append(reason))
        monkeypatch.setattr(main, "add_event", lambda *a, **k: events.append(a[1]))
        monkeypatch.setattr(Z_STATE, "collector_heartbeat", time.time() - 3600)
        monkeypatch.setattr(Z_STATE, "fans_locked", False)
        monkeypatch.setattr(Z_STATE, "fans_released", False)
        monkeypatch.setattr(Z_STATE, "shutting_down", False)
        ticks = []

        def sleep(s):
            ticks.append(s)
            if len(ticks) > 1:
                Z_STATE.shutting_down = True

        monkeypatch.setattr(main.time, "sleep", sleep)
        main.fan_watchdog_daemon()
        assert released == ["watchdog"] and events == ["Fan Watchdog Triggered"]

    def test_quiet_while_the_collector_runs(self, monkeypatch):
        released = []
        monkeypatch.setattr(main, "failsafe_release_fans", lambda reason, **k: released.append(reason))
        monkeypatch.setattr(Z_STATE, "collector_heartbeat", time.time())
        monkeypatch.setattr(Z_STATE, "shutting_down", False)

        def sleep(s):
            Z_STATE.shutting_down = True

        monkeypatch.setattr(main.time, "sleep", sleep)
        main.fan_watchdog_daemon()
        assert released == []

    def test_idles_where_kiboto_drives_no_fan(self, monkeypatch):
        released, ticks = [], []
        calls = []

        def clock():  # the start, then always more than a minute later (other threads may ask too)
            calls.append(1)
            return 1000.0 if len(calls) == 1 else 5000.0

        monkeypatch.setattr(main, "failsafe_release_fans", lambda reason, **k: released.append(reason))
        monkeypatch.setattr(main.time, "time", clock)
        monkeypatch.setattr(Z_STATE, "collector_heartbeat", 1.0)  # long stalled
        monkeypatch.setattr(Z_STATE, "fans_locked", False)
        monkeypatch.setattr(Z_STATE, "fans_released", False)
        monkeypatch.setattr(Z_STATE, "fan_driver_mode", "none")
        monkeypatch.setattr(Z_STATE, "shutting_down", False)

        def sleep(s):
            ticks.append(s)
            if len(ticks) > 1:
                Z_STATE.shutting_down = True

        monkeypatch.setattr(main.time, "sleep", sleep)
        main.fan_watchdog_daemon()
        assert ticks[0] == main.FAN_WATCHDOG_IDLE_SECS and released == []

    def test_shutdown_fans_never_raises(self, monkeypatch):
        def boom(reason, lock=False):
            raise OSError("pwm gone")

        monkeypatch.setattr(main, "test_mode", lambda: False)
        monkeypatch.setattr(main, "failsafe_release_fans", boom)
        main._shutdown_fans("exit")

    def test_a_test_server_never_touches_the_fans(self, monkeypatch):
        """FAN-TEST: a throwaway server (TESTING=1) on a real machine leaves its fans to that
        machine's own Kiboto: no failsafe from the watchdog, none at shutdown."""
        released = []
        monkeypatch.setattr(main, "test_mode", lambda: True)
        monkeypatch.setattr(main, "failsafe_release_fans", lambda reason, **k: released.append(reason))
        monkeypatch.setattr(main, "add_event", lambda *a, **k: None)
        monkeypatch.setattr(Z_STATE, "collector_heartbeat", time.time() - 3600)  # stalled
        monkeypatch.setattr(Z_STATE, "fans_locked", False)
        monkeypatch.setattr(Z_STATE, "fans_released", False)
        monkeypatch.setattr(Z_STATE, "shutting_down", False)
        ticks = []

        def sleep(s):
            ticks.append(s)
            if len(ticks) > 1:
                Z_STATE.shutting_down = True

        monkeypatch.setattr(main.time, "sleep", sleep)
        main.fan_watchdog_daemon()
        main._shutdown_fans("exit")
        assert released == []


class TestDockerProxy:
    def test_points_the_app_at_the_proxy(self, tmp_path, monkeypatch):
        raw = tmp_path / "docker.sock"
        raw.write_text("")
        proxy = tmp_path / "proxy.sock"
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.delenv("KIBOTO_TEST_MODE", raising=False)  # both are test mode (ARC-29)
        monkeypatch.setenv("KIBOTO_DOCKER_PROXY_SOCK", str(proxy))
        monkeypatch.delenv("KIBOTO_DOCKER_SOCK", raising=False)
        monkeypatch.setattr("backend.config.RAW_DOCKER_SOCK", str(raw))
        supervised = []

        def supervise(name, fn):
            supervised.append(name)
            proxy.write_text("")  # the proxy comes up

        main._start_docker_proxy(supervise)
        assert supervised == ["DockerProxy"] and os.environ["KIBOTO_DOCKER_SOCK"] == str(proxy)

    def test_falls_back_when_the_proxy_does_not_start(self, tmp_path, monkeypatch):
        raw = tmp_path / "docker.sock"
        raw.write_text("")
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.delenv("KIBOTO_TEST_MODE", raising=False)  # both are test mode (ARC-29)
        monkeypatch.setenv("KIBOTO_DOCKER_PROXY_SOCK", str(tmp_path / "never.sock"))
        monkeypatch.delenv("KIBOTO_DOCKER_SOCK", raising=False)
        monkeypatch.setattr("backend.config.RAW_DOCKER_SOCK", str(raw))
        monkeypatch.setattr(main.time, "sleep", lambda s: None)
        main._start_docker_proxy(lambda name, fn: None)
        assert "KIBOTO_DOCKER_SOCK" not in os.environ

    def test_off_or_without_docker(self, tmp_path, monkeypatch):
        called = []
        monkeypatch.setenv("KIBOTO_DOCKER_PROXY", "off")
        main._start_docker_proxy(lambda name, fn: called.append(name))
        monkeypatch.delenv("KIBOTO_DOCKER_PROXY")
        monkeypatch.delenv("TESTING", raising=False)
        monkeypatch.setattr("backend.config.RAW_DOCKER_SOCK", str(tmp_path / "none.sock"))
        main._start_docker_proxy(lambda name, fn: called.append(name))
        assert called == []


def test_lifespan_starts_and_stops_everything(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "startup_system", lambda: calls.append("start"))
    monkeypatch.setattr(main, "close_notification_client", lambda: calls.append("notify"))
    monkeypatch.setattr(main, "stop_backup_scheduler", lambda: calls.append("backup"))
    monkeypatch.setattr("backend.services.scheduler.stop_scheduler", lambda: calls.append("scheduler"))
    monkeypatch.setattr(main.get_webdav_engine(), "stop", lambda: calls.append("webdav"))
    monkeypatch.setattr(main.broadcaster, "shutdown", lambda: calls.append("broadcast"))
    monkeypatch.setattr(main, "_shutdown_fans", lambda reason: calls.append("fans:" + reason))
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    monkeypatch.setattr(Z_STATE, "fans_locked", False)

    async def run():
        async with main.lifespan(main.app):
            calls.append("serving")

    asyncio.run(run())
    assert calls[:2] == ["start", "serving"] and Z_STATE.shutting_down
    assert {"notify", "backup", "scheduler", "webdav", "broadcast", "fans:shutdown"} <= set(calls)


def test_signal_releases_the_fans(monkeypatch):
    released = []
    monkeypatch.setattr(main, "_shutdown_fans", lambda reason: released.append(reason))
    monkeypatch.setattr(Z_STATE, "fans_locked", False)
    monkeypatch.setattr(Z_STATE, "shutting_down", False)
    monkeypatch.setattr(main.uvicorn.Server, "handle_exit", lambda self, sig, frame: None)
    asked = []
    monkeypatch.setattr(main, "machines_on_exit", lambda: asked.append(True))
    server = main.ZettServer.__new__(main.ZettServer)
    server.handle_exit(15, None)
    assert released == ["signal 15"] and Z_STATE.shutting_down
    assert asked == [True]  # running virtual machines are asked to shut down (SET-07)


def test_machines_are_asked_once_and_main_waits_for_them(monkeypatch):
    from backend.services import vm_qemu

    calls = []
    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", None)
    monkeypatch.setattr(vm_qemu, "shut_down_all", lambda **kw: calls.append(kw))
    main.machines_on_exit()
    main.machines_on_exit()  # a second signal
    main._MACHINES_ON_EXIT.join(5)
    assert calls == [
        {"turn_off": False, "keep_own_units": True}
    ]  # asked and waited for, never killed: Kiboto's end does that
    monkeypatch.setattr(main.ZettServer, "__init__", lambda self, cfg: None)
    monkeypatch.setattr(main.ZettServer, "run", lambda self: None)
    main.main()  # returns: the thread is done


def test_a_stop_signal_waits_for_the_machines_before_the_process_ends(monkeypatch):
    """uvicorn raises the stop signal again as soon as serving ends (Server.capture_signals), which ends the
    process before main() could wait. Found on Companion: docker stop left a saved machine unrecorded and
    cut off machines given time to shut down (vmtrial-save, 14 Dec). The wait happens inside the signal
    capture, before uvicorn hands the signal back."""
    import signal
    import threading

    order = []
    done = threading.Event()

    def machines():
        time.sleep(0.3)
        order.append("machines off")
        done.set()

    monkeypatch.setattr(main, "_MACHINES_ON_EXIT", threading.Thread(target=machines, daemon=True))
    main._MACHINES_ON_EXIT.start()
    before = signal.signal(signal.SIGUSR1, lambda *a: order.append("signal handed back"))
    try:
        server = main.ZettServer.__new__(main.ZettServer)
        server._captured_signals = []
        with server.capture_signals():
            server._captured_signals.append(signal.SIGUSR1)  # as if a stop signal came while serving
    finally:
        signal.signal(signal.SIGUSR1, before)
    assert done.is_set() and order == ["machines off", "signal handed back"]


def test_main_configures_uvicorn(monkeypatch):
    seen = {}
    monkeypatch.setenv("PORT", "9090")
    monkeypatch.setattr(main.ZettServer, "__init__", lambda self, cfg: seen.update(port=cfg.port, host=cfg.host))
    monkeypatch.setattr(main.ZettServer, "run", lambda self: seen.update(ran=True))
    main.main()
    assert seen == {"port": 9090, "host": "0.0.0.0", "ran": True}
