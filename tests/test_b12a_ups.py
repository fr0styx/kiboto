"""B12a (REL-10, D10): one UPS engine; on Unraid and TrueNAS the host's own UPS service shuts the
server down; only Kiboto's apps are stopped, in parallel, within the timeout; the drill says
what will shut the server down, or that nothing will."""

import io
import json
import threading
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

from backend.services import ups_watchdog as uw
from backend.state import Z_STATE


def _containers():
    return [
        {"id": "a1", "name": "immich", "state": "running", "kiboto_app": True},
        {"id": "b1", "name": "jellyfin", "state": "running", "stack": "jellyfin"},
        {"id": "c1", "name": "someone-elses", "state": "running", "stack": "their-project"},
        {"id": "d1", "name": "kiboto-ollama", "state": "running", "kiboto_app": True},
        {"id": "e1", "name": "paperless", "state": "exited", "kiboto_app": True},
    ]


def test_only_kiboto_apps_are_stopped(monkeypatch):
    monkeypatch.setattr(uw, "_catalog_ids", lambda: {"jellyfin", "immich"})
    assert [c["name"] for c in uw.kiboto_containers(_containers())] == ["immich", "jellyfin"]


def test_emergency_inventory_recognizes_catalog_stacks_by_docker_labels(monkeypatch):
    from backend import docker_client

    def row(name, labels):
        return {"Id": name, "Names": ["/" + name], "State": "running", "Labels": labels}

    rows = [
        row("server", {"com.docker.compose.project": "jellyfin"}),
        row("photos", {"io.portainer.stack.name": "immich"}),
        row("other", {"com.docker.compose.project": "their-project"}),
        row("standalone", None),
    ]
    monkeypatch.setattr(docker_client, "request", lambda *a, **kw: (200, rows))
    monkeypatch.setattr(uw, "_catalog_ids", lambda: {"jellyfin", "immich"})
    apps = uw._emergency_apps(1)
    assert [app["name"] for app in uw.kiboto_containers(apps)] == ["server", "photos"]
    assert apps[-1]["stack"] is None


def test_they_stop_in_parallel_and_the_wait_is_bounded(monkeypatch):
    import backend.hardware.docker_stats as ds

    monkeypatch.setattr(uw, "_catalog_ids", lambda: {"jellyfin"})
    monkeypatch.setattr(ds, "read_docker_containers", _containers)

    release = threading.Event()

    def stop(cid, action, **_kw):
        if cid == "b1":
            release.wait(10)  # jellyfin's stop hangs until the test ends
        return {"success": True}

    monkeypatch.setattr(ds, "container_action", stop)
    try:
        # it came back while jellyfin's stop still hangs, and immich stopped meanwhile: they ran side
        # by side and the wait has an end, with no stopwatch a loaded runner could miss (A11-QA-23)
        res = uw.graceful_docker_teardown(timeout_sec=1)
        assert res["stopped"] == ["immich"] and res["timed_out"] == ["jellyfin"]
        assert not release.is_set()
    finally:
        release.set()


@pytest.fixture
def failsafe(monkeypatch):
    calls = {"powerdown": 0, "cut": 0, "events": []}
    monkeypatch.setattr(uw, "load_ups_config", lambda: {"poweroff_ups": True})
    monkeypatch.setattr(uw, "graceful_docker_teardown", lambda timeout_sec=30: {"stopped": []})
    monkeypatch.setattr(uw, "log_ups_event", lambda **kw: None)
    monkeypatch.setattr(uw, "add_event", lambda *a, **k: calls["events"].append(a[1]))
    monkeypatch.setattr(
        uw, "signal_host_powerdown", lambda: calls.__setitem__("powerdown", calls["powerdown"] + 1) or True
    )
    monkeypatch.setattr(uw, "send_ups_cut_power", lambda: calls.__setitem__("cut", calls["cut"] + 1))
    monkeypatch.setattr(uw.os, "sync", lambda: None)
    monkeypatch.setattr(uw, "_failsafe_engaged", False)
    return calls


@pytest.mark.parametrize("host", ["unraid", "truenas"])
def test_on_unraid_and_truenas_the_host_shuts_down(failsafe, monkeypatch, host):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: host)
    uw.execute_atomic_failsafe_shutdown(5, 2, "battery low")
    assert failsafe["powerdown"] == 0 and failsafe["cut"] == 0  # never powered off, never cut
    assert "UPS: handed to the host" in failsafe["events"]


def test_elsewhere_kiboto_shuts_down_and_only_then_cuts(failsafe, monkeypatch):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "kiboto")
    uw.execute_atomic_failsafe_shutdown(5, 2, "battery low")
    assert failsafe["powerdown"] == 1 and failsafe["cut"] == 1


def test_the_drill_reports_the_host_s_ups_service(monkeypatch):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "unraid")
    monkeypatch.setattr(uw, "host_ups_service", lambda: {"kind": "apcupsd", "battery_pct": "10", "minutes": "10"})
    rep = uw.shutdown_path_report()
    assert rep["ok"] is False and "10% battery or 10 minutes" in rep["detail"] and "Unraid" in rep["detail"]
    monkeypatch.setattr(uw, "host_ups_service", lambda: None)
    rep = uw.shutdown_path_report()
    assert rep["ok"] is False and "cannot verify" in rep["detail"]


def test_the_drill_reports_kibotos_own_shutdown_command(monkeypatch):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "kiboto")
    monkeypatch.setattr(uw, "host_shutdown_paths", lambda: ["/host/powerdown"])
    assert uw.shutdown_path_report() == {
        "by": "kiboto",
        "ok": True,
        "detail": "Kiboto shuts the server down with /host/powerdown.",
        "text": {"msg_key": "srv.power_kiboto_shuts", "params": {}},  # the page translates it (SET-15)
    }
    monkeypatch.setattr(uw, "host_shutdown_paths", lambda: [])
    assert uw.shutdown_path_report()["ok"] is False


def test_the_host_s_apcupsd_is_found_through_the_gateway(monkeypatch):
    import backend.hardware.ups as ups

    monkeypatch.setattr(uw, "_gateway", lambda: "172.30.0.1")
    seen = []

    def query(host, port, timeout):
        seen.append(host)
        return {"STATUS": "ONLINE", "MBATTCHG": "15 Percent", "MINTIMEL": "7 Minutes"} if host == "172.30.0.1" else {}

    monkeypatch.setattr(ups, "_query_apcupsd_socket", query)
    assert uw.host_ups_service() == {"kind": "apcupsd", "battery_pct": "15", "minutes": "7"}
    assert seen[0] == "172.30.0.1"


def test_a_drill_returns_the_shutdown_path(monkeypatch):
    monkeypatch.setattr(uw, "shutdown_path_report", lambda: {"by": "unraid", "ok": True, "detail": "x"})
    monkeypatch.setattr(uw, "log_ups_event", lambda **kw: None)
    res = uw.trigger_outage_simulation(5)
    uw.end_simulation_drill()
    assert res["shutdown_path"]["ok"] is True


def test_a_copy_paused_by_the_failsafe_carries_on_when_power_returns(failsafe, monkeypatch):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "unraid")
    Z_STATE.copy_active, Z_STATE.copy_paused = True, False
    try:
        uw.execute_atomic_failsafe_shutdown(5, 2, "battery low")
        assert Z_STATE.copy_paused is True
        assert uw.resume_copy_after_outage() is True and Z_STATE.copy_paused is False
        assert uw.resume_copy_after_outage() is False  # only once
    finally:
        Z_STATE.copy_active = False
        Z_STATE.copy_paused = False


def test_the_shutdown_owner_follows_the_platform(monkeypatch):
    from types import SimpleNamespace

    from backend.hardware.pal.base import PlatformType

    for platform, owner in (
        (PlatformType.UNRAID, "unraid"),
        (PlatformType.TRUENAS, "truenas"),
        (PlatformType.GENERIC_LINUX, "kiboto"),
    ):
        adapter = SimpleNamespace(get_platform_type=lambda p=platform: p)
        monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda a=adapter: a)
        assert uw.shutdown_owner() == owner


def test_the_gateway_is_read_from_the_routing_table(tmp_path):
    route = tmp_path / "route"
    route.write_text(
        "Iface\tDestination\tGateway \tFlags\neth0\t0015A8C0\t00000000\t0001\neth0\t00000000\t0100A8C0\t0003\n"
    )
    assert uw._gateway(str(route)) == "192.168.0.1"
    assert uw._gateway(str(tmp_path / "missing")) is None


def test_the_teardown_survives_a_broken_docker(monkeypatch):
    import backend.hardware.docker_stats as ds

    monkeypatch.setattr(ds, "read_docker_containers", lambda: 1 / 0)
    assert uw.graceful_docker_teardown(1) == {"stopped": [], "failed": [], "timed_out": []}
    monkeypatch.setattr(ds, "read_docker_containers", lambda: [])
    assert uw.graceful_docker_teardown(1)["stopped"] == []


def test_a_container_that_fails_to_stop_is_reported(monkeypatch):
    import backend.hardware.docker_stats as ds

    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())
    monkeypatch.setattr(
        ds, "read_docker_containers", lambda: [{"id": "x", "name": "app", "state": "running", "kiboto_app": True}]
    )
    monkeypatch.setattr(ds, "container_action", lambda cid, action: 1 / 0)
    assert uw.graceful_docker_teardown(1)["failed"] == ["app"]
    monkeypatch.setattr(ds, "container_action", lambda cid, action: {"success": False})
    assert uw.graceful_docker_teardown(1)["failed"] == ["app"]


def test_an_unknown_platform_or_catalog_falls_back_safely(monkeypatch):
    def broken():
        raise RuntimeError("no platform")

    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", broken)
    assert uw.shutdown_owner() == "kiboto"
    monkeypatch.setattr("backend.services.app_catalog.get_all_catalog_apps", broken)
    assert uw._catalog_ids() == set()


def test_nut_on_the_host_counts_as_its_ups_service(monkeypatch):
    import backend.hardware.ups as ups

    monkeypatch.setattr(uw, "_gateway", lambda: "10.9.0.1")
    monkeypatch.setattr(ups, "_query_apcupsd_socket", lambda host, port, timeout: {})
    monkeypatch.setattr(uw, "_nut_answers", lambda host, timeout=1.5: host == "10.9.0.1")
    assert uw.host_ups_service() == {"kind": "nut", "battery_pct": "", "minutes": ""}
    monkeypatch.setattr(uw, "_nut_answers", lambda host, timeout=1.5: False)
    assert uw.host_ups_service() is None


def test_a_nut_server_does_not_prove_the_host_has_a_shutdown_monitor(monkeypatch):
    monkeypatch.setattr(uw, "shutdown_owner", lambda: "truenas")
    monkeypatch.setattr(uw, "host_ups_service", lambda: {"kind": "nut"})
    report = uw.shutdown_path_report()
    assert not report["ok"] and "cannot verify" in report["detail"]
    assert report["text"]["params"] == {"host": "TrueNAS", "kind": "nut"}


def test_zero_timeout_never_asks_docker_to_stop_apps(monkeypatch):
    from backend.hardware import docker_stats

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: pytest.fail("Docker was queried"))
    assert uw.graceful_docker_teardown(0) == {"stopped": [], "failed": [], "timed_out": []}


@pytest.mark.parametrize("version, expected", [("Network UPS Tools upsd 2.8", True), ("", False), ("relay", False)])
def test_nut_probe_excludes_our_own_relay(monkeypatch, version, expected):
    from backend.services import nut_server

    if version == "relay":
        version = nut_server.VERSION
    conn = MagicMock()
    conn.__enter__.return_value = conn
    conn.makefile.return_value = io.BytesIO(f'{version}\nBEGIN LIST UPS\nUPS primary "UPS"\n'.encode())
    monkeypatch.setattr(uw.socket, "create_connection", lambda *a, **kw: conn)
    assert uw._nut_answers("127.0.0.1") is expected


@pytest.mark.parametrize("blocked_by", ["deadline", "recovery", "failsafe"])
def test_slow_docker_inventory_cannot_launch_a_late_stop(monkeypatch, blocked_by):
    from backend.hardware import docker_stats

    clock = [0.0]
    monkeypatch.setattr(uw, "monotonic", lambda: clock[0])
    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())

    monkeypatch.setattr(uw, "_outage_start_ts", 1.0)
    monkeypatch.setattr(uw, "_failsafe_engaged", False)

    def inventory():
        if blocked_by == "deadline":
            clock[0] += 4
        elif blocked_by == "recovery":
            uw._outage_start_ts = None
        else:
            uw._failsafe_engaged = True
        return _containers()

    monkeypatch.setattr(docker_stats, "read_docker_containers", inventory)
    monkeypatch.setattr(docker_stats, "container_action", lambda *a: pytest.fail("late stop"))
    assert not uw.graceful_docker_teardown(2)["stopped"]


def test_a_stalled_guest_does_not_trigger_a_late_stop_or_kill(monkeypatch):
    from backend.services import vm_qemu

    clock, requests = [uw.monotonic()], []
    end = clock[0] + 10
    monkeypatch.setattr(uw, "monotonic", lambda: clock[0])
    guests = [{"id": "a", "state": "running"}, {"id": "b", "state": "running"}]
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: guests)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: vm_id == "a" or pytest.fail("late probe"))
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda *a: requests.append(a))
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda *a, **kw: pytest.fail("late kill"))

    def slow_guest(vm_id):
        requests.append(vm_id)
        clock[0] = end
        return True

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", slow_guest)
    uw._machines_first(end)
    assert requests == ["a"]


def test_only_running_guests_get_the_shutdown_request_with_the_watchdogs_deadline(monkeypatch):
    from backend.services import vm_qemu

    requests = []

    def resume(vm_id, command, *, deadline=None):
        requests.append((vm_id, command, deadline))

    def shutdown(vm_id, *, deadline=None):
        requests.append((vm_id, "shutdown", deadline))
        return False

    end = uw.monotonic() + 10
    guests = [{"id": "a", "state": "paused"}, {"id": "b", "state": "running"}]
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: guests)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_qmp_command", resume)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", shutdown)
    uw._machines_first(end)
    assert requests == [("b", "shutdown", end)]


def test_stalled_app_journal_does_not_block_the_shutdown(monkeypatch):
    from backend.hardware import docker_stats

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def stalled(names):
        entered.set()
        release.wait(10)
        finished.set()

    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())
    monkeypatch.setattr(uw, "_remember_stopped", stalled)
    monkeypatch.setattr(docker_stats, "read_docker_containers", _containers)
    monkeypatch.setattr(docker_stats, "container_action", lambda *args: {"success": True})
    try:
        assert uw.graceful_docker_teardown(1)["stopped"] == ["immich"]
        assert entered.is_set() and not finished.is_set()
    finally:
        release.set()
        assert finished.wait(2)


@pytest.mark.parametrize("after_recovery", ["online", "new_outage", "shutdown"])
def test_recovery_rechecks_delayed_and_overlapping_stop_records(monkeypatch, tmp_path, after_recovery):
    from contextlib import nullcontext

    from backend.hardware import docker_stats
    from backend.services import backup_engine, box_restore_flag

    journal = tmp_path / "stopped.json"
    entered, release = threading.Event(), threading.Event()
    writers, starts = [], []
    remember = uw._remember_stopped
    batches = iter([_containers()[:1], _containers()[1:2]])

    def delayed(names):
        writers.append(threading.current_thread())
        entered.set()
        release.wait(10)
        remember(names)

    def action(name, command):
        if command == "start":
            starts.append(name)
        return {"success": True}

    monkeypatch.setattr(uw, "_stopped_file", lambda: str(journal))
    monkeypatch.setattr(uw, "_remember_stopped", delayed)
    monkeypatch.setattr(uw, "_catalog_ids", lambda: {"jellyfin"})
    monkeypatch.setattr(uw, "_outage_start_ts", 100.0)
    monkeypatch.setattr(uw, "_outage_is_drill", False)
    monkeypatch.setattr(uw, "_simulation_active", False)
    monkeypatch.setattr(uw, "_host_shutdown_started", False)
    monkeypatch.setattr(uw, "_failsafe_engaged", False)
    monkeypatch.setattr(uw, "_in_background", lambda fn: fn())
    monkeypatch.setattr(uw, "nut_clear_fsd", lambda: None)
    monkeypatch.setattr(uw, "add_event", lambda *args: None)
    monkeypatch.setattr(backup_engine, "one_restore", nullcontext)
    monkeypatch.setattr(box_restore_flag, "holds_apps", lambda: False)
    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: next(batches))
    monkeypatch.setattr(uw, "_emergency_apps", lambda timeout: next(batches))
    monkeypatch.setattr(docker_stats, "container_action", action)
    try:
        assert uw.graceful_docker_teardown(0.3)["stopped"] == ["immich"]
        assert entered.wait(2)
        # The failsafe stops another app while the grace-period write is still blocked.
        uw._failsafe_engaged = True
        assert uw.graceful_docker_teardown(0.3)["stopped"] == ["jellyfin"]
        uw.check_ups_power_watchdog({"available": True, "status": "OL"}, 101.0)
        assert uw._outage_start_ts is None and not journal.exists() and not starts
        if after_recovery == "new_outage":
            uw._outage_start_ts = 102.0
        elif after_recovery == "shutdown":
            uw._host_shutdown_started = True
    finally:
        release.set()
        for writer in set(writers):
            writer.join(3)
            assert not writer.is_alive()
    if after_recovery == "online":
        assert starts == ["immich", "jellyfin"]
        assert not journal.exists()
    else:
        assert not starts
        assert json.loads(journal.read_text())["apps"] == ["immich", "jellyfin"]


@pytest.mark.parametrize("legacy", [False, True])
@pytest.mark.parametrize("blocked_at", ["inventory", "save", "expired", "none"])
def test_guest_inventory_and_save_are_guarded_but_the_monitor_is_not(monkeypatch, legacy, blocked_at):
    from backend.services import vm_qemu, vm_store

    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"a": {"pid": 123}, "b": {"pid": 456}})

    lock = threading.Lock()
    clock = [uw.monotonic()]
    end = clock[0] + 10
    calls = []
    deadlines = []

    @contextmanager
    def guard(deadline):
        deadlines.append(deadline)
        acquired = lock.acquire(blocking=False)
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()

    def inventory():
        assert lock.locked()
        calls.append("inventory")
        return [{"id": "a", "state": "running"}]

    def request(vm_id):
        assert not lock.locked()
        calls.append("request")
        if blocked_at == "save":
            lock.acquire()
        return True

    def running(vm_id):
        if "request" in calls:
            if "checked" in calls:
                return False
            calls.append("checked")
            if blocked_at == "expired":
                clock[0] = end
        return True

    def save(vm_id, fields):
        assert lock.locked() and fields["state"] == "shutting_down"
        calls.append("save")

    monkeypatch.setattr(uw, "monotonic", lambda: clock[0])
    monkeypatch.setattr(vm_qemu, "VMS_LOCK", lock)
    if legacy:
        monkeypatch.delattr(vm_qemu, "shutdown_lock", raising=False)
    else:
        monkeypatch.setattr(vm_qemu, "shutdown_lock", guard, raising=False)
    monkeypatch.setattr(vm_qemu, "_load_vms", inventory)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "is_machine_running", running)
    monkeypatch.setattr(vm_qemu, "save_fields", save)
    if blocked_at == "inventory":
        lock.acquire()
    uw._machines_first(end)
    if blocked_at == "inventory":
        assert not calls
    else:
        assert calls[:2] == ["inventory", "request"]
        assert ("save" in calls) == (blocked_at == "none")
    if not legacy:
        assert deadlines == [end] * (1 if blocked_at == "inventory" else 2)
    assert lock.locked() == (blocked_at in {"inventory", "save"})


def test_slow_inventory_write_does_not_cost_other_guests_their_shutdown_request(monkeypatch):
    from backend.services import vm_qemu, vm_store

    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", {"a": {"pid": 123}, "b": {"pid": 456}})

    clock = [uw.monotonic()]
    end = clock[0] + 10
    guests = [{"id": "a", "state": "running"}, {"id": "b", "state": "running"}]
    requests, writes = [], []

    def request(vm_id, *, deadline):
        assert clock[0] < deadline <= end
        requests.append(vm_id)
        return True

    def slow_write(vm_id, fields):
        writes.append(vm_id)
        clock[0] = end

    monkeypatch.setattr(uw, "monotonic", lambda: clock[0])
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: guests)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "save_fields", slow_write)
    uw._machines_first(end)
    assert requests == ["a", "b"]
    assert writes == ["a"]


def test_emergency_can_list_apps_while_early_inventory_is_stuck(monkeypatch):
    from backend.hardware import docker_stats

    entered, release = threading.Event(), threading.Event()
    monkeypatch.setattr(uw, "_outage_start_ts", 1.0)
    monkeypatch.setattr(uw, "_failsafe_engaged", False)
    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())
    monkeypatch.setattr(uw, "_queue_stopped", lambda *a: None)
    actions = []

    def inventory(now):
        if not entered.is_set():
            entered.set()
            release.wait(10)
        return _containers()

    monkeypatch.setattr(docker_stats, "_CACHED_CONTAINERS", [])
    monkeypatch.setattr(docker_stats, "_POLL_INFLIGHT", None)
    monkeypatch.setattr(docker_stats, "_poll_docker_containers", inventory)
    monkeypatch.setattr(uw, "_emergency_apps", lambda timeout: _containers())
    monkeypatch.setattr(docker_stats, "container_action", lambda *args: actions.append(args) or {"success": True})
    early = threading.Thread(target=uw.graceful_docker_teardown, args=(5,))
    early.start()
    try:
        assert entered.wait(3)
        uw._failsafe_engaged = True
        assert uw.graceful_docker_teardown(2)["stopped"] == ["immich"]
    finally:
        release.set()
        early.join(5)
    assert actions == [("a1", "stop")]


def test_emergency_inventory_and_liveness_are_read_only(monkeypatch):
    from backend.services import vm_qemu

    events = []

    def inventory(*, read_only=False):
        events.append(("inventory", read_only))
        return [{"id": "a"}]

    def alive(vm_id, deadline):
        events.append(("probe", vm_id, deadline))
        return True

    monkeypatch.setattr(vm_qemu, "_load_vms", inventory)
    monkeypatch.setattr(vm_qemu, "_shutdown_alive", alive, raising=False)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: pytest.fail("mutating probe"))
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id, **kw: False)
    end = uw.monotonic() + 5
    uw._machines_first(end)
    assert events == [("inventory", True), ("probe", "a", end)]


def test_short_app_budget_dispatches_beyond_eight_busy_stops(monkeypatch):
    from backend.hardware import docker_stats

    release = threading.Event()
    actions = []
    apps = [{"id": str(n), "state": "running", "kiboto_app": True} for n in range(10)]

    def slow_stop(cid, action):
        actions.append(cid)
        release.wait(5)
        return {"success": True}

    monkeypatch.setattr(uw, "_outage_start_ts", 1.0)
    monkeypatch.setattr(uw, "_failsafe_engaged", True)
    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())
    monkeypatch.setattr(uw, "_queue_stopped", lambda *a: None)
    monkeypatch.setattr(uw, "_emergency_apps", lambda timeout: apps)
    monkeypatch.setattr(docker_stats, "container_action", slow_stop)
    try:
        result = uw.graceful_docker_teardown(1)
        assert sorted(actions) == sorted(a["id"] for a in apps)
        assert sorted(result["timed_out"]) == sorted(actions)
    finally:
        release.set()


def test_saturated_inspection_pool_cannot_block_emergency_stops(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from backend import docker_client, product
    from backend.hardware import docker_stats

    release = threading.Event()
    ready = threading.Barrier(5)

    def stalled():
        ready.wait(4)
        release.wait(6)

    rows = [{"Id": "a1", "Names": ["/photos"], "State": "running", "Labels": {product.MANAGED_LABEL: "1"}}]
    monkeypatch.setattr(uw, "_failsafe_engaged", True)
    monkeypatch.setattr(uw, "_catalog_ids", lambda: set())
    monkeypatch.setattr(uw, "_queue_stopped", lambda *a: None)
    monkeypatch.setattr(docker_client, "request", lambda *a, **kw: (200, rows))
    monkeypatch.setattr(docker_stats, "container_action", lambda *a: {"success": True})
    monkeypatch.setattr(docker_stats, "docker_sock", lambda: "/")
    monkeypatch.setattr(docker_stats, "start_docker_telemetry_collector", lambda: None)
    monkeypatch.setattr(docker_stats, "_CONTAINER_INSPECT_CACHE", {})
    monkeypatch.setattr(docker_stats, "_fetch_container_inspect", lambda *a, **kw: {})
    conn = MagicMock()
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.return_value = json.dumps(rows).encode()
    monkeypatch.setattr(docker_stats, "UnixHTTPConnection", lambda *a, **kw: conn)
    with ThreadPoolExecutor(max_workers=4) as pool:
        monkeypatch.setattr(docker_stats, "_INSPECT_POOL", pool)
        for _ in range(4):
            pool.submit(stalled)
        try:
            ready.wait(4)
            assert uw.graceful_docker_teardown(1)["stopped"] == ["photos"]
        finally:
            release.set()


def test_later_request_does_not_mark_a_replacement_guest_as_stopping(monkeypatch):
    from backend.services import vm_qemu, vm_store

    runs = {"a": {"pid": 123}, "b": {"pid": 456}}
    writes = []
    guests = [{"id": name, "state": "running"} for name in runs]

    def request(vm_id):
        if vm_id == "b":
            runs["a"] = {"pid": 789}
        return vm_id == "a"

    monkeypatch.setattr(vm_store, "_RUNNING_QEMU_PROCS", runs)
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: guests)
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", request)
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields: writes.append(vm_id))
    uw._machines_first(uw.monotonic() + 0.2)
    assert writes == []


def test_guarded_vm_requests_claim_each_run_and_record_only_acknowledgements(monkeypatch):
    from backend.services import vm_qemu

    end = uw.monotonic() + 5
    events = []
    claimed = set()

    @contextmanager
    def claim(vm_id):
        claimed.add(vm_id)
        try:
            yield vm_id != "busy"
        finally:
            claimed.remove(vm_id)

    def request(vm, request_by, keep_own_units, come_back, saving, done):
        vm_id = vm["id"]
        assert claimed == {vm_id} and request_by <= end
        assert not (keep_own_units or come_back or saving)
        events.append(("ask", vm_id))
        run = MagicMock()
        run.alive.side_effect = [True, False]
        run.record.side_effect = lambda fields, deadline: events.append(("record", vm_id)) or True
        return {"id": vm_id, "run": run, "fields": {"state": "shutting_down"}, "took": vm_id == "a"}

    guests = [{"id": vm_id, "state": "running"} for vm_id in ("a", "busy", "b")]
    guests.append({"id": "backup", "state": "paused"})
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda *, read_only: guests)
    monkeypatch.setattr(vm_qemu, "_claim_machine", claim, raising=False)
    monkeypatch.setattr(vm_qemu, "_request_shutdown", request, raising=False)
    monkeypatch.setattr(vm_qemu, "_shutdown_alive", lambda *args: False, raising=False)
    uw._machines_first(end)
    assert events == [("ask", "a"), ("ask", "b"), ("record", "a")]
