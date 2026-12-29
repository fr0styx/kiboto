"""Monitor alert levels (later-monitor): an administrator's own warning and critical levels per reading,
off by default with Kiboto's own levels, told once after N minutes and once back to normal, and the
built-in alert for the same reading stepping aside while they are on."""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.monitor import router as monitor_router
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import monitor_alerts as ma
from backend.services import monitor_levels
from backend.state import Z_STATE


@pytest.fixture
def levels_file(tmp_path, monkeypatch):
    path = tmp_path / "monitor_alerts.json"
    monkeypatch.setattr(monitor_levels, "settings_file", lambda: str(path))
    monkeypatch.setattr(ma, "_drive_ids", lambda: ({"sda": "SER-A"}, {}))
    monkeypatch.setattr(ma, "kiboto_levels", lambda: {**_KIBOTO})
    ma.reset_state()
    return path


_KIBOTO = {
    "cpu_temp": (75.0, 85.0),
    "drive_temp": (None, None),
    "cpu_load": (65, 85),
    "memory": (78, 90),
    "pool_full": (85, 95),
    "fan": (None, None),
}


def _write(path, data):
    path.write_text(json.dumps(data))
    from backend import fsutil

    fsutil.clear_json_cache()


class Sent:
    def __init__(self):
        self.calls = []

    def __call__(self, **kw):
        self.calls.append(kw)

    def titles(self):
        return [c["title"] for c in self.calls]


def _stats(cpu_temp=40, util=10, mem=30, disks=None, fans=None):
    return {"cpu": {"temp": cpu_temp, "util": util}, "mem": {"pct": mem}, "disks": disks or [], "fans": fans or []}


def test_nothing_is_on_and_nothing_is_told_until_an_admin_turns_a_reading_on(levels_file):
    send = Sent()
    assert ma.check(_stats(cpu_temp=99, util=100, mem=100), now=0, send=send, pools=[], force=True) == []
    assert send.calls == [] and not levels_file.exists()
    assert not monitor_levels.owns("cpu_temp")
    page = ma.page(_stats())
    assert [r["id"] for r in page["readings"]] == list(monitor_levels.READINGS)
    cpu = page["readings"][0]
    assert cpu == {
        "id": "cpu_temp",
        "on": False,
        "off": False,
        "history": False,
        "warn": 75.0,
        "crit": 85.0,
        "minutes": 5,
        "kiboto": {"warn": 75.0, "crit": 85.0},
        "unit": "°C",
        "below": False,
        "lo": 30,
        "hi": 110,
    }


def test_kiboto_levels_are_the_ones_the_built_in_alerts_use(monkeypatch, tmp_path):
    from backend.services import notifications, pool_alerts

    f = tmp_path / "notifications.json"
    monkeypatch.setattr(notifications, "NOTIFICATIONS_FILE", str(f))
    levels = ma.kiboto_levels()
    # the collector's CPU check: the Notifications level (85 when none is saved) and 10 °C under it
    assert levels["cpu_temp"] == (75.0, 85.0)
    assert levels["pool_full"] == (pool_alerts.FULL_WARN_PCT, pool_alerts.FULL_CRIT_PCT) == (85, 95)
    assert levels["cpu_load"] == (65, 85) and levels["memory"] == (78, 90) and levels["fan"] == (None, None)
    _write(f, {"cpu_temp_threshold": 55})
    assert ma.kiboto_levels()["cpu_temp"] == (50.0, 55.0)  # the warning never under 50, like the collector's


def test_a_reading_is_told_once_after_its_minutes_and_once_back_to_normal(levels_file):
    _write(levels_file, {"readings": {"cpu_temp": {"on": True, "warn": 70, "crit": 80, "minutes": 5}}})
    send = Sent()
    hot = _stats(cpu_temp=72)
    assert ma.check(hot, now=0, send=send, force=True) == []
    assert ma.check(hot, now=299, send=send, force=True) == []  # not yet 5 minutes
    assert ma.check(hot, now=300, send=send, force=True) == [("cpu_temp", "warn")]
    assert ma.check(hot, now=900, send=send, force=True) == []  # told once
    c = send.calls[0]
    assert c["title"] == "CPU temperature is over its warning level" and c["level"] == "warning"
    assert c["event_type"] == "temp" and c["dedup_key"] == "monlevel:cpu_temp:warn"
    assert c["message"] == "It has been at 72 °C for 5 min; the level is 70 °C."
    assert c["text"]["title_key"] == "alert.monlevel.cpu_temp.warn" and c["text"]["msg_key"] == "alert.monlevel.msg"
    # critical climbs at once after its own minutes; dropping back to warning is not told
    assert ma.check(_stats(cpu_temp=81), now=1000, send=send, force=True) == []
    assert ma.check(_stats(cpu_temp=81), now=1300, send=send, force=True) == [("cpu_temp", "crit")]
    assert send.calls[-1]["level"] == "critical"
    assert ma.check(_stats(cpu_temp=75), now=1400, send=send, force=True) == []
    assert ma.check(_stats(cpu_temp=75), now=1700, send=send, force=True) == []
    # back under the warning level for 5 minutes: "back to normal", once
    assert ma.check(_stats(cpu_temp=60), now=1800, send=send, force=True) == []
    assert ma.check(_stats(cpu_temp=60), now=2100, send=send, force=True) == [("cpu_temp", "ok")]
    assert ma.check(_stats(cpu_temp=60), now=3000, send=send, force=True) == []
    ok = send.calls[-1]
    assert ok["title"] == "CPU temperature is back to normal" and ok["level"] == "info"
    assert ok["text"]["msg_key"] == "alert.monlevel.ok_msg" and ok["dedup_key"] == "monlevel:cpu_temp:ok"
    assert len(send.calls) == 3


def test_a_short_spike_is_not_told(levels_file):
    _write(levels_file, {"readings": {"cpu_load": {"on": True, "warn": 50, "crit": 90, "minutes": 2}}})
    send = Sent()
    for at, util in ((0, 95), (60, 20), (100, 95), (200, 30)):
        ma.check(_stats(util=util), now=at, send=send, force=True)
    assert send.calls == []


def test_the_check_runs_at_most_every_few_seconds_from_the_stats_loop(levels_file):
    _write(levels_file, {"readings": {"memory": {"on": True, "warn": 50, "crit": 90, "minutes": 1}}})
    send = Sent()
    ma.check(_stats(mem=60), now=1000, send=send)
    ma.check(_stats(mem=60), now=1000 + ma.CHECK_EVERY_S - 1, send=send)  # skipped: too soon
    assert ma._track["memory"]["since"] == 1000
    ma.check(_stats(mem=60), now=1070, send=send)
    assert send.titles() == ["Memory use is over its warning level"]


def test_drives_pools_and_fans_each_have_their_own_reading(levels_file, monkeypatch):
    _write(
        levels_file,
        {
            "readings": {
                "drive_temp": {"on": True, "minutes": 1},
                "pool_full": {"on": True, "warn": 80, "crit": 95, "minutes": 1},
                "fan": {"on": True, "warn": 600, "crit": 300, "minutes": 1},
            },
            "drives": {"SER-A": {"warn": 40, "crit": 45}},
        },
    )
    monkeypatch.setattr(ma, "_drive_kiboto", lambda dev, nvme, limits: (50, 55))
    monkeypatch.setattr(Z_STATE.fans, "known_active", {0, 1, 2})
    monkeypatch.setattr(Z_STATE.fans, "tracker", {"pwm2": {"current": 0}})
    disks = [
        {"dev": "sda", "name": "sda", "temp": 42},  # its own levels (by serial): warning at 40
        {"dev": "sdb", "name": "sdb", "temp": 52},  # Kiboto's: warning at 50
        {"dev": "sdc", "name": "sdc", "temp": None, "standby": True},  # asleep: no reading, nothing woken
    ]
    pools = [{"name": "tank", "size": 1000, "used": 820}, {"name": "empty", "size": 0, "used": 0}]
    fans = [500, 0, 1200]  # fan 2 is set to stand still (Zero RPM): not slow
    send = Sent()
    for at in (0, 60):
        ma.check(_stats(disks=disks, fans=fans), now=at, send=send, pools=pools, force=True)
    assert sorted(send.titles()) == [
        "Drive sda is over its warning temperature",
        "Drive sdb is over its warning temperature",
        "Fan 1 is slower than its warning speed",
        "Pool tank is fuller than its warning level",
    ]
    by_key = {c["dedup_key"]: c for c in send.calls}
    assert by_key["monlevel:drive_temp:sda:warn"]["message"].endswith("the level is 40 °C.")
    assert by_key["monlevel:fan:1:warn"]["message"] == "It has been at 500 RPM for 1 min; the level is 600 RPM."
    assert by_key["monlevel:pool_full:tank:warn"]["event_type"] == "storage"
    assert by_key["monlevel:fan:1:warn"]["event_type"] == "fan"


def test_switching_a_reading_off_forgets_what_it_told(levels_file):
    _write(levels_file, {"readings": {"memory": {"on": True, "warn": 50, "crit": 90, "minutes": 1}}})
    send = Sent()
    ma.check(_stats(mem=60), now=0, send=send, force=True)
    ma.check(_stats(mem=60), now=60, send=send, force=True)
    assert "memory" in ma._track
    _write(levels_file, {"readings": {"memory": {"on": False, "warn": 50, "crit": 90, "minutes": 1}}})
    assert ma.check(_stats(mem=60), now=120, send=send, force=True) == []
    assert ma._track == {}


def test_page_lists_drives_with_their_own_or_kibotos_levels(levels_file, monkeypatch):
    _write(levels_file, {"drives": {"SER-A": {"warn": 41, "crit": 49}}})
    monkeypatch.setattr(ma, "_drive_kiboto", lambda dev, nvme, limits: (70, 75) if nvme else (50, 55))
    page = ma.page(
        _stats(
            disks=[
                {"dev": "sda", "name": "sda", "temp": 30},
                {"dev": "nvme0n1", "name": "nvme0", "temp": 44, "is_nvme": True},
                {"dev": "sdc", "name": "sdc", "standby": True},
                {"name": ""},
            ]
        )
    )
    assert page["drives"] == [
        {
            "id": "SER-A",
            "dev": "sda",
            "name": "sda",
            "asleep": False,
            "warn": 41.0,
            "crit": 49.0,
            "kiboto": {"warn": 50, "crit": 55},
        },
        {
            "id": "nvme0n1",
            "dev": "nvme0n1",
            "name": "nvme0",
            "asleep": False,
            "warn": 70,
            "crit": 75,
            "kiboto": {"warn": 70, "crit": 75},
        },
        {
            "id": "sdc",
            "dev": "sdc",
            "name": "sdc",
            "asleep": True,
            "warn": 50,
            "crit": 55,
            "kiboto": {"warn": 50, "crit": 55},
        },
    ]
    assert page["minutes_default"] == 5 and page["minutes_max"] == 120


def test_page_reads_the_live_stats_by_default(levels_file, monkeypatch):
    monkeypatch.setattr(ma, "_drive_kiboto", lambda dev, nvme, limits: (50, 55))
    with Z_STATE.lock:
        old = Z_STATE.cached_stats
        Z_STATE.cached_stats = _stats(disks=[{"dev": "sdz", "name": "sdz", "temp": 30}])
    try:
        assert [d["dev"] for d in ma.page()["drives"]] == ["sdz"]
    finally:
        with Z_STATE.lock:
            Z_STATE.cached_stats = old


def test_saving_checks_the_levels(levels_file):
    ma.save(
        {
            "readings": {"cpu_temp": {"on": True, "warn": 72, "crit": 82, "minutes": 10}},
            "drives": {"sda": {"warn": 45, "crit": 50}},
        }
    )
    saved = json.loads(levels_file.read_text())
    assert saved == {
        "readings": {"cpu_temp": {"on": True, "warn": 72, "crit": 82, "minutes": 10}},
        "drives": {"sda": {"warn": 45, "crit": 50}},
    }
    assert monitor_levels.owns("cpu_temp")
    ma.save({"readings": {"memory": {"on": False, "warn": 60, "crit": None, "minutes": 5}}, "drives": {"sda": None}})
    saved = json.loads(levels_file.read_text())
    assert set(saved["readings"]) == {"cpu_temp", "memory"} and saved["drives"] == {}
    for bad, why in (
        ({"readings": {"nope": {}}}, "no reading called nope"),
        ({"readings": {"cpu_temp": {"warn": 200}}}, "between 30 and 110"),
        ({"readings": {"cpu_temp": {"warn": 90, "crit": 80}}}, "warning level must be under"),
        ({"readings": {"fan": {"warn": 300, "crit": 600}}}, "warning level must be over"),
        ({"readings": {"fan": {"on": True}}}, "before turning it on"),
        ({"readings": {"memory": {"minutes": 0}}}, "Minutes must be"),
        ({"readings": {"memory": {"warn": True}}}, "between 1 and 100"),
        ({"drives": {"x" * 65: {"warn": 40}}}, "drive's name"),
        ({"drives": {"sdb": "hot"}}, "drive's levels"),
        ({"drives": {f"d{i}": {"warn": 40} for i in range(ma.MAX_DRIVES + 1)}}, "at most"),
    ):
        with pytest.raises(ma.LevelError, match=why):
            ma.save(bad)
    ma.save({"readings": {"drive_temp": {"on": True}}})  # a drive reading's levels are each drive's
    ma.save({"reset": True})
    assert json.loads(levels_file.read_text()) == {} and not monitor_levels.owns("cpu_temp")


def test_levels_of_a_reading_saved_without_them_are_kibotos(levels_file):
    assert ma._levels({}, (70, 80)) == (70, 80)
    assert ma._levels({"warn": None, "crit": 90}, (70, 80)) == (None, 90)
    assert ma._minutes({"minutes": 500}) == 5 and ma._minutes({"minutes": True}) == 5
    assert ma.level_of(100, None, None, False) == ""
    assert ma._shown(None, "%") == "-" and ma._shown(71.25, "°C") == "71.2 °C"


def test_the_pools_come_from_the_pool_checks_last_read(levels_file, monkeypatch):
    from backend.services import pool_alerts

    seen = []
    monkeypatch.setattr(
        pool_alerts, "sizes", lambda max_age=0: seen.append(max_age) or [{"name": "p", "size": 10, "used": 1}]
    )
    assert ma._pools(None) == [{"name": "p", "size": 10, "used": 1}]
    assert seen == [float("inf")]  # nothing more is read for it


# --- the built-in alerts step aside while a reading is on ------------------------------------


def test_the_built_in_cpu_and_drive_alerts_leave_a_reading_that_is_on(levels_file, monkeypatch):
    from backend.services import drive_alerts, stats_collector

    sent, drives = [], []
    monkeypatch.setattr(stats_collector, "_async_notify", lambda **kw: sent.append(kw["dedup_key"]))
    monkeypatch.setattr(stats_collector, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(drive_alerts, "check_temperatures", lambda *a, **k: drives.append(a) or [])

    def hot_for(start):
        for s in (0, 30, 60):
            stats_collector._check_health([], 99, False, [], False, start + s, [])

    hot_for(1000)
    assert sent == ["cpu_temp_crit"] and len(drives) == 3
    _write(levels_file, {"readings": {"cpu_temp": {"on": True}, "drive_temp": {"on": True}}})
    monkeypatch.setitem(stats_collector._alerted, "cpu", "")
    hot_for(2000)
    assert sent == ["cpu_temp_crit"] and len(drives) == 3  # left to Monitor's own levels


def test_the_stats_loop_hands_its_readings_to_the_check(monkeypatch):
    from backend.services import stats_collector

    seen = []
    monkeypatch.setattr(ma, "check", lambda data, send: seen.append((data, send)))
    stats_collector._check_alert_levels({"cpu": {}})
    assert seen == [({"cpu": {}}, stats_collector._async_notify)]
    monkeypatch.setattr(ma, "check", lambda data, send: (_ for _ in ()).throw(KeyError("x")))
    stats_collector._check_alert_levels({})  # a failed check never stops the loop


def test_the_built_in_full_pool_alert_leaves_it_to_monitor(levels_file, monkeypatch, tmp_path):
    from backend.services import pool_alerts

    full = {"id": "pool:tank:full", "level": "warning", "kind": "pool_full", "subject": "tank", "detail": "90%"}
    other = {"id": "pool:tank:degraded", "level": "critical", "kind": "pool_degraded", "subject": "tank", "detail": ""}
    monkeypatch.setattr(pool_alerts, "_state_file", lambda: str(tmp_path / "pool_alerts.json"))
    monkeypatch.setattr(pool_alerts, "current", lambda max_age=0, now=None: [dict(full), dict(other)])
    monkeypatch.setitem(pool_alerts._cache, "ok", True)
    sent = []
    send = lambda **kw: sent.append(kw["dedup_key"])  # noqa: E731
    pool_alerts.check_and_alert(now=1000, send=send)
    assert sorted(sent) == ["pool:tank:degraded", "pool:tank:full"]
    _write(levels_file, {"readings": {"pool_full": {"on": True}}})
    sent.clear()
    pool_alerts.check_and_alert(now=2000, send=send)
    assert sent == []  # no "fixed" for the full pool: Monitor tells it now
    assert "pool:tank:full" not in json.loads((tmp_path / "pool_alerts.json").read_text())


# --- the API ----------------------------------------------------------------------------------


def _client(role: str, scopes: set[str]) -> TestClient:
    app = FastAPI()
    app.include_router(monitor_router, prefix="/api")
    p = AuthenticatedPrincipal(user_id=f"u-{role}", username=role, role_id=role, scopes=list(scopes), is_system=False)
    app.dependency_overrides[get_current_principal] = lambda: p
    return TestClient(app)


def test_api_shows_every_adult_the_levels_and_lets_only_an_admin_change_them(levels_file, monkeypatch):
    monkeypatch.setattr(ma, "_drive_kiboto", lambda dev, nvme, limits: (50, 55))
    admin, adult = _client("admin", {"*"}), _client("adult", {"system:view"})
    got = adult.get("/api/monitor/alert-levels")
    assert got.status_code == 200 and got.json()["can_change"] is False
    assert admin.get("/api/monitor/alert-levels").json()["can_change"] is True
    assert _client("kid", {"system:view"}).get("/api/monitor/alert-levels").status_code == 403
    body = {"readings": {"memory": {"on": True, "warn": 70, "crit": 90, "minutes": 3}}}
    assert adult.put("/api/monitor/alert-levels", json=body).status_code == 403
    res = admin.put("/api/monitor/alert-levels", json=body)
    assert res.status_code == 200
    mem = next(r for r in res.json()["readings"] if r["id"] == "memory")
    assert (mem["on"], mem["warn"], mem["crit"], mem["minutes"]) == (True, 70, 90, 3)
    bad = admin.put("/api/monitor/alert-levels", json={"readings": {"memory": {"warn": 95, "crit": 90}}})
    assert bad.status_code == 400 and "under the critical" in bad.json()["detail"]
    assert admin.put("/api/monitor/alert-levels", json={"readings": {"memory": {"minutes": 500}}}).status_code == 422
    assert admin.put("/api/monitor/alert-levels", json={"drives": {"sda": None}}).status_code == 200
    res = admin.put("/api/monitor/alert-levels", json={"reset": True})
    assert all(not r["on"] for r in res.json()["readings"])


def test_alert_levels_api_includes_active_channels_for_admins_only(levels_file, monkeypatch):
    from backend.services import notifications

    monkeypatch.setattr(
        notifications,
        "load_notification_config",
        lambda: {
            "discord_enabled": True,
            "discord_webhook_url": "https://example.invalid/hook",
            "ntfy_enabled": True,
            "ntfy_topic": "alerts",
            "unraid_notify": False,
        },
    )
    app = FastAPI()
    app.include_router(monitor_router, prefix="/api")

    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id="u1", username="admin", role_id="admin", scopes={"system:view", "system:config"}, is_system=False
    )
    admin_res = TestClient(app).get("/api/monitor/alert-levels").json()
    assert admin_res["can_change"] is True
    assert admin_res["channels"] == ["Discord", "ntfy"]

    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        user_id="u2", username="viewer", role_id="family", scopes={"system:view"}, is_system=False
    )
    viewer_res = TestClient(app).get("/api/monitor/alert-levels").json()
    assert viewer_res["can_change"] is False
    assert "channels" not in viewer_res
