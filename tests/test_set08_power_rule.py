"""SET-08: one reader of the UPS status, one shutdown rule where the first limit reached wins, and
a shutdown sequence in which no single step can cancel the rest. A simulated UPS is stepped
through a power cut; no plug is pulled."""

import threading

import pytest

from backend.hardware import ups, ups_state
from backend.services import ups_watchdog as wd

CFG = {
    "shutdown_policy": "runtime_left",
    "runtime_threshold_min": 5,
    "battery_threshold_pct": 20,
    "shutdown_timer_sec": 300,
}


@pytest.mark.parametrize(
    "status, state, low",
    [
        ("OL", "online", False),
        ("OL CHRG", "online", False),
        ("ONLINE", "online", False),
        ("OL CHRG LB", "online", True),  # back on mains after a long cut: charging, battery still low
        ("OB", "on_battery", False),
        ("OB DISCHRG", "on_battery", False),
        ("OB LB", "on_battery", True),
        ("ONBATT", "on_battery", False),
        ("ON BATTERY", "on_battery", False),
        ("ONBATT LOWBATT", "on_battery", True),
        ("LB", "on_battery", True),  # says nothing about mains: not proven to be on it
        ("OL NOBATT", "online", False),  # "OB" was looked for inside "NOBATT"
        ("NOBATT", "unknown", False),
        ("COMMLOST", "unknown", False),
        ("OL COMMLOST", "unknown", False),
        ("OB STALE", "unknown", False),
        ("ONLINE OFFLINE", "unknown", False),
        ("PERMISSION_REQUIRED", "unknown", False),
        ("", "unknown", False),
        (None, "unknown", False),
    ],
)
def test_one_reading_of_the_status(status, state, low):
    assert ups_state.power_state(status) == state
    assert ups_state.battery_low(status) is low


@pytest.mark.parametrize(
    "policy, status, charge, runtime, elapsed, fires",
    [
        # on mains nothing fires, whatever the battery says
        ("runtime_left", "OL", 5, 1, 9999, False),
        ("runtime_left", "OL CHRG LB", 5, 1, 9999, False),
        ("timer", "OL", 100, 60, 9999, False),
        # the UPS's own signal
        ("runtime_left", "OB LB", 80, 30, 6, True),
        # the first limit reached wins, whichever rule was once chosen
        ("runtime_left", "OB", 80, 5, 6, True),
        ("runtime_left", "OB", 80, 5.1, 6, False),
        ("runtime_left", "OB", 20, 30, 6, True),
        ("battery_pct", "OB", 80, 4, 6, True),
        ("battery_pct", "OB", 21, 30, 6, False),
        ("timer", "OB", 15, 30, 6, True),
        # one figure missing: the other still counts
        ("runtime_left", "OB", 19, None, 6, True),
        ("runtime_left", "OB", None, 4, 6, True),
        ("runtime_left", "OB", 50, None, 9999, False),
        # "after a set time" only where it was chosen ...
        ("timer", "OB", 90, 60, 299, False),
        ("timer", "OB", 90, 60, 300, True),
        ("runtime_left", "OB", 90, 60, 9999, False),
        # ... and always for a UPS that reports neither figure: the rule can not fail to fire
        ("runtime_left", "OB", None, None, 299, False),
        ("runtime_left", "OB", None, None, 300, True),
        ("battery_pct", "ONBATT", None, None, 301, True),
    ],
)
def test_the_first_limit_reached_wins(policy, status, charge, runtime, elapsed, fires):
    reason = ups_state.shutdown_reason(status, charge, runtime, elapsed, {**CFG, "shutdown_policy": policy})
    assert bool(reason) is fires, reason


@pytest.fixture
def nas(monkeypatch):
    """A NAS that switches itself off, with a simulated UPS: every outside effect is recorded."""
    seen = {"steps": [], "events": [], "pushes": [], "restarted": 0, "host_off": 0}
    for name, value in (
        ("_outage_start_ts", None),
        ("_outage_is_drill", False),
        ("_apps_stopped_early", False),
        ("_simulation_end_ts", 0.0),
        ("_outage_start_charge", None),
        ("_outage_start_volts", None),
        ("_failsafe_engaged", False),
        ("_host_shutdown_started", False),
        ("_silent_alerted", False),
        ("_simulation_active", False),
        ("_copy_paused_by_failsafe", False),
    ):
        monkeypatch.setattr(wd, name, value)
    monkeypatch.setattr(wd, "load_ups_config", lambda: dict(CFG))

    def record(**kw):
        seen["events"].append(kw["event_type"] + ":" + kw["status"])
        if kw["event_type"] == "OUTAGE_RECOVERED":
            seen["on_return"] = kw["action_taken"]

    monkeypatch.setattr(wd, "log_ups_event", record)
    monkeypatch.setattr(wd, "add_event", lambda level, title, *a, **k: seen["events"].append(title))
    monkeypatch.setattr(wd, "nut_forced_shutdown", lambda wait: seen["steps"].append("pcs"))
    monkeypatch.setattr(wd, "_machines_first", lambda deadline: seen["steps"].append("machines"))
    monkeypatch.setattr(wd, "graceful_docker_teardown", lambda timeout: seen["steps"].append("apps") or {})
    monkeypatch.setattr(wd.os, "sync", lambda: seen["steps"].append("sync"))
    monkeypatch.setattr(wd, "shutdown_owner", lambda: "kiboto")
    monkeypatch.setattr(wd, "signal_host_powerdown", lambda: seen.__setitem__("host_off", seen["host_off"] + 1) or True)
    monkeypatch.setattr(wd, "_in_background", lambda fn: fn() if fn is wd.restart_stopped_apps else None)
    monkeypatch.setattr(wd, "restart_stopped_apps", lambda: seen.__setitem__("restarted", seen["restarted"] + 1) or [])
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", lambda **kw: seen["pushes"].append(kw["text"]["title_key"]))
    return seen


def reading(status, charge=100.0, runtime=40.0):
    return {
        "available": True,
        "status": status,
        "battery_charge_pct": charge,
        "time_left_min": runtime,
        "line_volts": 230,
    }


@pytest.mark.parametrize(
    "charge,runtime,remaining,minutes",
    [(0, 0, 0, 0), (0, None, 0, "?"), (None, 0, "?", 0), (None, None, "?", "?")],
)
def test_critical_alert_distinguishes_zero_from_missing_values(monkeypatch, charge, runtime, remaining, minutes):
    from backend.services import alert_rules

    sent = []
    monkeypatch.setattr(alert_rules, "_active_alerts", {})
    monkeypatch.setattr(alert_rules, "check_app_memory", lambda *a, **kw: None)
    monkeypatch.setattr(alert_rules, "add_event", lambda *a: None)
    monkeypatch.setattr(wd, "is_simulation_active", lambda: False)
    monkeypatch.setattr(ups, "load_ups_config", lambda: CFG)
    alert_rules.evaluate_system_alerts({}, reading("OB LB", charge, runtime), send=sent.append)
    critical = next(alert for alert in sent if alert["level"] == "critical")
    assert f"({remaining}% remaining, ~{minutes} min)" in critical["message"]
    assert critical["text"]["params"] == {"charge": remaining, "runtime": minutes}


def test_a_power_cut_step_by_step(nas):
    wd.check_ups_power_watchdog(reading("OL"), 0)
    wd.check_ups_power_watchdog(reading("OB DISCHRG", 95, 30), 10)  # the cut begins
    wd.check_ups_power_watchdog(reading("OB DISCHRG", 60, 12), 300)
    assert nas["host_off"] == 0 and nas["steps"] == []
    wd.check_ups_power_watchdog(reading("OB DISCHRG", 30, 5), 600)  # five minutes left: the first limit
    assert nas["steps"] == ["pcs", "machines", "apps", "sync"]
    assert nas["host_off"] == 1
    assert nas["pushes"] == ["alert.ups_shutdown_now.title"]
    wd.check_ups_power_watchdog(reading("OB LB", 10, 1), 660)  # further readings start nothing twice
    assert nas["host_off"] == 1


def test_mains_returning_during_the_shutdown_starts_nothing_again(nas, monkeypatch):
    monkeypatch.setattr(wd.Z_STATE, "copy_active", True)
    monkeypatch.setattr(wd.Z_STATE, "copy_paused", False)
    wd.check_ups_power_watchdog(reading("OB", 30, 4), 0)
    wd.check_ups_power_watchdog(reading("OB", 30, 4), 6)
    assert nas["host_off"] == 1
    assert wd.Z_STATE.copy_paused
    # Only the first "online" reading has an outage record to clear.
    for t in (20, 26, 60):
        wd.check_ups_power_watchdog(reading("OL CHRG", 31, 5), t)
        assert wd.Z_STATE.copy_paused
    assert "shutdown is still in progress" in nas["on_return"]
    assert "Normal operation resumed" not in nas["on_return"]
    assert nas["restarted"] == 0  # apps were started into the shutdown, and their list deleted
    assert wd._failsafe_engaged is True


def test_a_low_battery_on_mains_starts_no_shutdown(nas):
    """After a long cut the UPS says "on mains, charging, battery low". That flag alone started the
    sequence again five seconds after every start, until the battery had recharged."""
    for t in (0, 6, 60, 600):
        wd.check_ups_power_watchdog(reading("OL CHRG LB", 8, 2), t)
    assert nas["host_off"] == 0 and nas["steps"] == [] and nas["pushes"] == []
    for t in (700, 706):
        wd.check_ups_power_watchdog(reading("OL NOBATT", None, None), t)  # battery unplugged: not "on battery"
    assert nas["host_off"] == 0


def test_a_short_flicker_starts_nothing_and_apps_come_back_after_a_handed_over_cut(nas, monkeypatch):
    wd.check_ups_power_watchdog(reading("OB LB", 5, 1), 0)
    wd.check_ups_power_watchdog(reading("OB LB", 5, 1), 4)  # under five seconds
    assert nas["host_off"] == 0
    monkeypatch.setattr(wd.Z_STATE, "copy_active", True)
    monkeypatch.setattr(wd.Z_STATE, "copy_paused", False)
    monkeypatch.setattr(wd, "nut_clear_fsd", lambda: None)
    monkeypatch.setattr(wd, "shutdown_owner", lambda: "unraid")  # the host's own UPS service shuts down
    wd.check_ups_power_watchdog(reading("OB LB", 5, 1), 6)
    assert nas["steps"] == ["pcs", "machines", "apps", "sync"] and nas["host_off"] == 0
    assert wd.Z_STATE.copy_paused
    wd.check_ups_power_watchdog(reading("OL CHRG", 6, 2), 60)  # mains came back before the host went down
    assert "Normal operation resumed" in nas["on_return"]
    assert nas["restarted"] == 1 and wd._failsafe_engaged is False
    assert not wd.Z_STATE.copy_paused


def test_a_failing_step_does_not_cancel_the_shutdown(nas, monkeypatch, caplog):
    def broken(*a, **k):
        raise RuntimeError("no docker")

    monkeypatch.setattr(wd, "nut_forced_shutdown", broken)
    monkeypatch.setattr(wd, "graceful_docker_teardown", broken)
    monkeypatch.setattr(wd, "_machines_first", broken)
    from backend.services import notifications

    monkeypatch.setattr(notifications, "send_notification", broken)
    with caplog.at_level("ERROR"):
        wd.execute_atomic_failsafe_shutdown(15, 3, "test")
    assert nas["steps"] == ["sync"] and nas["host_off"] == 1
    assert sum("failed, going on" in r.message for r in caplog.records) == 4  # said as errors, not at debug level


def test_the_time_rule_also_says_that_the_shutdown_starts(nas, monkeypatch):
    monkeypatch.setattr(wd, "load_ups_config", lambda: {**CFG, "shutdown_policy": "timer", "shutdown_timer_sec": 60})
    wd.check_ups_power_watchdog(reading("OB", 90, 50), 0)
    wd.check_ups_power_watchdog(reading("OB", 90, 50), 61)
    assert nas["host_off"] == 1 and nas["pushes"] == ["alert.ups_shutdown_now.title"]


@pytest.mark.parametrize(
    "silent",
    [
        {"available": False, "unreadable": True},
        {"available": True, "power_state": "unknown", "status": "CHRG"},
        {"available": True, "status": "OL COMMLOST"},
    ],
)
def test_a_ups_that_falls_silent_during_a_cut_is_said_once(nas, silent):
    wd.check_ups_power_watchdog(silent, 0)  # no cut: nothing to say
    assert nas["pushes"] == []
    wd.check_ups_power_watchdog(reading("OB", 80, 30), 10)
    wd.check_ups_power_watchdog(silent, 40)
    wd.check_ups_power_watchdog(silent, 50)
    assert nas["pushes"] == ["alert.ups_silent.title"]
    assert wd._outage_start_ts == 10  # the cut is not taken for over
    wd.check_ups_power_watchdog(reading("OB", 70, 25), 60)  # it answers again, still on battery
    wd.check_ups_power_watchdog(silent, 90)
    assert nas["pushes"] == ["alert.ups_silent.title"] * 2
    assert nas["restarted"] == 0 and nas["host_off"] == 0


def test_an_error_reply_is_no_ups_never_online(monkeypatch):
    assert not ups_state.is_reading({})
    assert not ups_state.is_reading({"UPSNAME": "ups"})  # all that an error reply left behind
    assert ups_state.is_reading({"STATUS": "OL"})
    assert ups_state.is_reading({"PERMISSION_ERROR": True})

    monkeypatch.setattr(
        ups, "load_ups_config", lambda: {"enabled": True, "mode": "nut_client", "host": "10.0.0.9", "port": 3493}
    )
    monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: {"UPSNAME": "ups", "MODEL": "Back-UPS"})
    monkeypatch.setattr(ups, "_query_nut_cli", lambda *a, **k: {})
    monkeypatch.setattr(ups, "_ups_set_up", lambda: True)
    monkeypatch.setattr(ups, "_CACHED_UPS", {})
    got = ups.read_ups_status(force=True)
    assert got["available"] is False and got["unreadable"] is True and got["status"] == "Not readable"

    monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: {"STATUS": "OL CHRG LB", "BCHARGE": "12"})
    got = ups.read_ups_status(force=True)
    assert (
        got["available"]
        and got["power_state"] == "online"
        and got["battery_low"] is True
        and got["on_battery"] is False
    )

    test = ups.test_ups_connection(mode="nut_client", host="10.0.0.9", port=3493)
    assert test["success"] is True
    monkeypatch.setattr(ups, "_query_nut_socket", lambda *a, **k: {"UPSNAME": "ups"})
    test = ups.test_ups_connection(mode="nut_client", host="10.0.0.9", port=3493)
    assert test["success"] is False and "no status" in test["error"]


def test_overview_reports_a_power_cut_on_every_connection_type(monkeypatch):
    from backend.services import status_summary

    for status, cut in (
        ("OB DISCHRG", True),
        ("ONBATT", True),
        ("ON BATTERY", True),
        ("ONLINE", False),
        ("OL NOBATT", False),
    ):
        monkeypatch.setattr(ups, "read_ups_status", lambda status=status: {"available": True, "status": status})
        kinds = [item["kind"] for item in status_summary._power()]
        assert ("on_battery" in kinds) is cut, status


@pytest.mark.parametrize(
    "cfg,answered,unreachable",
    [
        ({"mode": "nut_client", "host": "192.0.2.9", "port": 3493}, False, True),  # its server is down
        ({"mode": "usb_hid", "host": "127.0.0.1"}, False, True),  # its cable is out
        ({"mode": "auto", "host": "192.0.2.9"}, False, True),
        # saving any limit writes these defaults into the settings: that alone names no UPS
        ({"mode": "auto", "host": "127.0.0.1"}, False, False),
        ({"mode": "auto", "host": "127.0.0.1"}, True, True),  # found by itself, and then gone
    ],
)
def test_a_ups_that_is_set_up_and_does_not_answer_is_not_none(monkeypatch, cfg, answered, unreachable):
    said = {"raw": {"STATUS": "OL"} if answered else {}}
    monkeypatch.setattr(ups, "load_ups_config", lambda: {"enabled": True, **cfg})
    monkeypatch.setattr(ups, "_probe_ups_source", lambda *a, **k: ("nut", said["raw"]))
    monkeypatch.setattr(ups, "_CACHED_UPS", {})
    monkeypatch.setattr(ups, "_ANSWERED", {"ever": False})
    if answered:
        assert ups.read_ups_status(force=True)["available"] is True
        said["raw"] = {}
    got = ups.read_ups_status(force=True)
    assert got["available"] is False and got["unreachable"] is unreachable
    # one that answers without a status is unreadable, which is the nearer word
    said["raw"] = {"UPSNAME": "ups"}
    got = ups.read_ups_status(force=True)
    assert got["unreadable"] is True and got["unreachable"] is False
    ups._forget_nothing_found()  # new settings: what answered before says nothing about them
    said["raw"] = {}
    assert ups.read_ups_status(force=True)["unreachable"] is (unreachable and not answered)


def test_a_real_outage_starts_its_own_timer_and_cancels_the_drill(nas, monkeypatch):
    monkeypatch.setattr(wd, "load_ups_config", lambda: {**CFG, "shutdown_policy": "timer", "shutdown_timer_sec": 10})
    monkeypatch.setattr(wd, "_simulation_active", True)
    monkeypatch.setattr(wd, "_simulation_end_ts", float("inf"))
    wd.check_ups_power_watchdog(reading("OL"), 20)
    assert wd.outage_view()["drill"]
    wd.check_ups_power_watchdog(reading("OB", 72), 29)
    assert not wd.is_simulation_active()
    assert wd.outage_view()["since"] == 29 and not wd.outage_view()["drill"]
    assert wd._outage_start_charge == 72
    wd.check_ups_power_watchdog(reading("OB"), 35)
    assert not nas["host_off"]
    wd.check_ups_power_watchdog(reading("OB"), 39)
    assert nas["host_off"] == 1


def test_a_new_drill_cannot_mask_a_real_cut_or_its_recovery(nas, monkeypatch):
    wd.check_ups_power_watchdog(reading("OB"), 10)
    monkeypatch.setattr(wd, "_simulation_active", True)
    monkeypatch.setattr(wd, "_simulation_end_ts", float("inf"))
    wd.check_ups_power_watchdog(reading("OB LB"), 15)
    assert nas["host_off"] == 1 and not wd.is_simulation_active()
    monkeypatch.setattr(wd, "_simulation_active", True)
    wd.check_ups_power_watchdog(reading("OL"), 20)
    assert "OUTAGE_RECOVERED:RESOLVED" in nas["events"]
    assert not wd.is_simulation_active()


@pytest.mark.parametrize("runtime", [0, 0.1, -1, float("nan"), float("inf")])
def test_exhausted_runtime_signals_clients_without_waiting_then_syncs_and_powers_down(nas, monkeypatch, runtime):
    waits = []
    monkeypatch.setattr(wd, "nut_forced_shutdown", waits.append)
    wd.execute_atomic_failsafe_shutdown(5, runtime, "battery low")
    assert waits == [0] and nas["steps"] == ["sync"] and nas["host_off"] == 1


def test_short_runtime_is_shared_and_cannot_be_spent_twice(nas, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(wd, "monotonic", lambda: clock[0])
    monkeypatch.setattr(wd, "load_ups_config", lambda: {"container_shutdown_timeout_sec": 9000})
    waits = []

    def clients(wait):
        waits.append(wait)
        clock[0] += wait

    def machines(deadline):
        waits.append(deadline - clock[0])
        clock[0] = deadline

    monkeypatch.setattr(wd, "nut_forced_shutdown", clients)
    monkeypatch.setattr(wd, "_machines_first", machines)
    monkeypatch.setattr(wd, "graceful_docker_teardown", waits.append)
    wd.execute_atomic_failsafe_shutdown(5, 1, "battery low")
    assert len(waits) == 3 and all(wait > 0 for wait in waits)
    assert sum(waits) <= 60 - wd.POWER_RESERVE_SEC
    assert nas["steps"] == ["sync"] and nas["host_off"] == 1


def test_no_drill_starts_during_a_real_outage(nas, monkeypatch):
    monkeypatch.setattr(wd, "shutdown_path_report", lambda: {})
    monkeypatch.setattr(wd, "last_practice", lambda: {})
    wd.check_ups_power_watchdog(reading("OB"), 5)
    assert wd.trigger_outage_simulation()["simulation_active"] is False
    assert not nas["events"]
    wd.check_ups_power_watchdog(reading("OB LB"), 10)
    assert nas["host_off"] == 1


def test_a_stalled_notification_cannot_hold_up_powerdown(nas, monkeypatch):
    release, entered, done = threading.Event(), threading.Event(), threading.Event()

    def delayed(*args):
        entered.set()
        release.wait(10)
        done.set()

    monkeypatch.setattr(wd, "_say_shutdown_starts", delayed)
    try:
        wd.execute_atomic_failsafe_shutdown(5, None, "battery low")
        assert entered.is_set() and not done.is_set()
        assert nas["steps"][-1] == "sync" and nas["host_off"] == 1
    finally:
        release.set()
        done.wait(2)


def test_invalid_app_timeout_cannot_skip_host_shutdown(nas, monkeypatch):
    monkeypatch.setattr(wd, "load_ups_config", lambda: {"container_shutdown_timeout_sec": "oops"})
    wd.execute_atomic_failsafe_shutdown(5, 3, "battery low")
    assert nas["steps"] == ["pcs", "machines", "apps", "sync"] and nas["host_off"] == 1


@pytest.mark.parametrize(
    "owner,ok,expected",
    [
        ("kiboto", False, "power_nobody"),
        ("unraid", False, "power_unverified"),
        ("truenas", False, "power_unverified"),
        ("truenas", True, None),
        ("kiboto", True, None),
    ],
)
def test_overview_distinguishes_an_unverified_policy_from_a_missing_command(monkeypatch, owner, ok, expected):
    from backend.services import status_summary

    calls = []
    monkeypatch.setattr(ups, "read_ups_status", lambda: reading("OL"))
    monkeypatch.setattr(wd, "ups_went_silent", lambda: False)
    monkeypatch.setattr(status_summary, "_PATH_CACHE", {"at": -1e9})
    monkeypatch.setattr(wd, "shutdown_path_report", lambda: calls.append(owner) or {"by": owner, "ok": ok})
    for _ in range(2):
        items = [item for item in status_summary._power() if item["open"] == "power"]
        assert [item["kind"] for item in items] == ([expected] if expected else [])
    assert calls == [owner]


@pytest.mark.parametrize("blocked", ["marker", "sync"])
def test_stalled_storage_cannot_delay_powerdown_indefinitely(nas, monkeypatch, blocked):
    from backend.services import power_comes_back

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()

    def stall():
        entered.set()
        release.wait(10)
        finished.set()

    monkeypatch.setattr(wd, "_flush_budget", lambda runtime: 0.5)
    monkeypatch.setattr(wd, "_busy_steps", set())
    if blocked == "marker":
        monkeypatch.setattr(power_comes_back, "remember_power_cut", stall)
    else:
        monkeypatch.setattr(wd.os, "sync", stall)
    try:
        wd.execute_atomic_failsafe_shutdown(5, 1, "battery low")
        assert entered.is_set() and not finished.is_set()
        assert nas["host_off"] == 1
        if blocked == "marker":
            assert nas["steps"][-1] == "sync"
    finally:
        release.set()
        assert finished.wait(2)


def test_no_more_than_one_stalled_worker_per_step():
    release, entered = threading.Event(), threading.Event()
    runs = []

    def blocked():
        runs.append(1)
        entered.set()
        release.wait(10)

    try:
        wd._until(wd.monotonic() + 0.25, "test blocked step", blocked)
        assert entered.is_set()
        wd._until(wd.monotonic() + 0.25, "test blocked step", blocked)
        assert runs == [1]
    finally:
        release.set()


def test_collector_cancels_a_drill_before_alerting_and_does_not_wait_for_delivery(nas, monkeypatch):
    from backend.services import alert_rules, stats_collector

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    alerts = []

    def slow_delivery(alert):
        alerts.append(alert["title"])
        entered.set()
        release.wait(10)
        finished.set()

    monkeypatch.setattr(wd, "_simulation_active", True)
    monkeypatch.setattr(wd, "_simulation_end_ts", float("inf"))
    monkeypatch.setattr(alert_rules, "_active_alerts", {})
    monkeypatch.setattr(alert_rules, "check_app_memory", lambda *a, **kw: None)
    monkeypatch.setattr(alert_rules, "add_event", lambda *a, **kw: None)
    monkeypatch.setattr(ups, "load_ups_config", lambda: CFG)
    monkeypatch.setattr(stats_collector, "send_notification", slow_delivery)
    monkeypatch.setattr(stats_collector, "docker_state", lambda: {})
    monkeypatch.setattr(stats_collector, "_note_energy", lambda ups: None)
    monkeypatch.setattr(stats_collector, "_sample_machines", lambda: None)
    monkeypatch.setattr(stats_collector.broadcaster, "get_subscriber_count", lambda: 0)
    monkeypatch.setattr(stats_collector.broadcaster, "broadcast", lambda *a, **kw: None)
    monkeypatch.setattr(stats_collector.stats_collector_daemon, "last_log", float("inf"), raising=False)
    monkeypatch.setattr(wd.Z_STATE, "cached_stats", {})
    monkeypatch.setattr(wd.Z_STATE, "cached_stats_at", 0, raising=False)
    data = {"unraid": {}, "ups": reading("OB"), "cpu": {}, "mem": {}}
    try:
        stats_collector._publish(data, [], [], {}, 10)
        assert entered.wait(2) and alerts == ["UPS On Battery"]
        assert not wd.is_simulation_active() and wd.outage_view()["since"] == 10
        assert not finished.is_set()
    finally:
        release.set()
        assert finished.wait(2)


def test_slow_alert_channel_has_a_bounded_backlog_and_recovers(monkeypatch):
    from concurrent.futures import Future

    from backend.services import stats_collector

    queued = []

    class Channel:
        def submit(self, fn, alert):
            if alert == "closed":
                raise RuntimeError("executor unavailable")
            queued.append(Future())
            return queued[-1]

    monkeypatch.setattr(stats_collector, "_notify_executor", Channel())
    monkeypatch.setattr(stats_collector, "_alert_slots", threading.BoundedSemaphore(1))
    stats_collector._queue_alert("closed")
    stats_collector._queue_alert("first")
    stats_collector._queue_alert("full")
    assert len(queued) == 1
    queued[0].set_exception(OSError("channel down"))
    stats_collector._queue_alert("next")
    assert len(queued) == 2
    queued[1].set_result(None)


@pytest.mark.parametrize("runtime", [0, 0.1, 0.2, 0.5, 1, 5])
def test_flush_and_quiescing_budgets_leave_the_host_the_final_ten_seconds(runtime):
    assert wd._shutdown_budget(runtime) + wd._flush_budget(runtime) <= max(0, runtime * 60 - 10)


def test_disabling_extended_app_wait_still_dispatches_stops(nas, monkeypatch):
    waits = []
    monkeypatch.setattr(wd, "load_ups_config", lambda: {"container_shutdown_timeout_sec": 0})
    monkeypatch.setattr(wd, "graceful_docker_teardown", waits.append)
    wd.execute_atomic_failsafe_shutdown(5, 1, "battery low")
    assert len(waits) == 1 and 0 < waits[0] <= 1
    assert nas["host_off"] == 1


def test_early_app_stops_are_independent_of_disabled_shutdown_wait(nas, monkeypatch):
    waits = []
    monkeypatch.setattr(wd, "_outage_start_ts", 1.0)
    monkeypatch.setattr(wd, "load_ups_config", lambda: {"container_shutdown_timeout_sec": 0})
    monkeypatch.setattr(wd, "graceful_docker_teardown", lambda t: waits.append(t) or {"stopped": [], "timed_out": []})
    wd._stop_apps_early(60)
    assert len(waits) == 1 and waits[0] > 0
