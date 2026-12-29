"""notifui-3: Notification settings › Alerts. Which of Kiboto's alerts tell the household, from which level and
where, is one set of data with Monitor › Alert levels; the household's own alerts are checked beside them. As long
as nobody changes anything everything is told as before, and nothing here is asked by what protects the machine."""

import inspect
import json
import os
import pathlib
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import db, state
from backend.api.monitor import router as monitor_router
from backend.api.notification_alerts import router as alerts_router
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import (
    alert_choices,
    alert_counts,
    alert_page,
    app_center_prefs,
    monitor_levels,
    notif_prefs,
    notifications,
    web_push,
)
from backend.services import monitor_alerts as ma
from backend.services.notifications import alert_text
from tests.test_set13_event_store import log  # noqa: F401  (the event log on a store of its own)

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = "/api/notifications/alerts"
MONITOR = "/api/monitor/alert-levels"
DISKS = [{"dev": "sda", "name": "HDD 1", "temp": 40}, {"dev": "sdb", "name": "HDD 2", "temp": 41}]


@pytest.fixture
def house(monkeypatch, tmp_path, log):  # noqa: F811
    """An empty household with a push and an ntfy topic, and what was sent."""
    from backend import fsutil

    levels = tmp_path / "monitor_alerts.json"
    monkeypatch.setattr(monitor_levels, "settings_file", lambda: str(levels))
    monkeypatch.setattr(app_center_prefs, "_path", lambda: str(tmp_path / "app_center.json"))
    for name, where in [
        ("NOTIFICATIONS_FILE", notifications),
        ("OUTBOX_FILE", notifications),
        ("DIGEST_FILE", notifications),
        ("ROUTES_FILE", notifications),
        ("HELD_FILE", notif_prefs),
    ]:
        monkeypatch.setattr(where, name, str(tmp_path / f"{name}.json"))
    monkeypatch.setattr(notifications, "_alert_history", {})
    monkeypatch.setattr(notifications, "_logged", {})
    monkeypatch.setattr(state, "_event_place", alert_choices.place_of)  # as backend.main sets it, see below
    monkeypatch.setattr(notifications, "alert_language", lambda: "en")
    monkeypatch.setattr(ma, "_drive_ids", lambda: ({"sda": "SER-A", "sdb": "SER-B"}, {}))
    sent = []
    monkeypatch.setattr(notifications, "_dispatch_ntfy", lambda c, title, *a: sent.append(("ntfy", title)) or True)
    monkeypatch.setattr(
        web_push, "subscriptions", lambda username=None: [{"user": "sam", "endpoint": "https://p.test/1"}]
    )
    monkeypatch.setattr(web_push, "notify", lambda title, *a, **k: sent.append(("push", title)) or {"sam": 201})
    settings = {"enabled": True, "unraid_notify": False, "ntfy_enabled": True, "ntfy_topic": "house"}
    (tmp_path / "NOTIFICATIONS_FILE.json").write_text(json.dumps(settings))
    ma.reset_state()
    fsutil.clear_json_cache()
    yield type("House", (), {"sent": sent, "levels": levels, "clock": log})
    ma.reset_state()


def signed_in(role="superadmin", scopes=("*",)):
    app = FastAPI()
    app.include_router(monitor_router, prefix="/api")
    app.include_router(alerts_router, prefix="/api")
    who = AuthenticatedPrincipal(user_id="u1", username="u1", role_id=role, scopes=list(scopes), is_system=False)
    app.dependency_overrides[get_current_principal] = lambda: who
    return TestClient(app)


@pytest.fixture
def superadmin_client(house):
    return signed_in()


def stats(cpu_temp=40, util=10, mem=30, disks=None):
    return {"cpu": {"temp": cpu_temp, "util": util}, "mem": {"pct": mem}, "disks": disks or [], "fans": []}


def told(kind, title="t", level="warning", **more):
    notifications.send_notification(title=title, message="m", level=level, text=alert_text(kind), **more)


def entries():
    return [(e["title"], e["level"]) for e in state.events_snapshot()]


def test_nothing_changes_until_somebody_changes_it(house):
    page = alert_page.page()
    assert not house.levels.exists()
    rows = {a["id"]: a for a in page["alerts"]}
    assert [i for i, a in rows.items() if not a["on"]] == ["memory", "cpu_load", "fan_slow"]
    assert all(a["send"] and a["where"] == "tell" for a in rows.values()) and all(w["send"] for w in page["always"])
    assert rows["cpu_temp"]["levels"] == {"warn": 75.0, "crit": 85.0, "minutes": 1, "own": False}
    assert rows["pool_full"]["levels"]["minutes"] == 0 and page["own"] == []
    for kind in ("cpu_hot.crit", "backup_failed", "copy_done"):
        told(kind, title=kind, dedup_key=kind)
    assert [t for way, t in house.sent if way == "push"] == ["cpu_hot.crit", "backup_failed", "copy_done"]
    assert len(entries()) == 3


def test_every_alert_the_server_can_tell_with_these_names_has_a_text(house):
    """A kind that no longer exists would be a row that turns nothing off."""
    words = json.loads((ROOT / "backend/locales/en.json").read_text(encoding="utf-8"))
    for alert in alert_choices.ALERTS:
        for kind in alert.kinds:
            assert any(k.startswith((f"alert.{kind}.", f"ev.{kind}.")) for k in words) or kind in (
                "cpu_hot",
                "pool.pool_full",
            ), kind


def test_off_is_neither_told_nor_written_and_history_only_is_written_and_not_counted(house):
    alert_page.change("docker_down", {"on": False})
    told("docker_down", dedup_key="a")
    told("docker_back", level="info", dedup_key="b")
    assert house.sent == [] and entries() == []
    alert_page.change("docker_down", {"on": True, "where": "history"})
    told("docker_down", title="Docker", level="critical", dedup_key="c")
    assert house.sent == [] and entries() == [("Docker", "info")]
    # an alert that writes its own entry and sends beside it (record=False) is held the same way
    state.add_event("error", "Docker 2", "m", alert_text("docker_down"))
    told("docker_down", record=False, entry={"level": "error", "details": alert_text("docker_down")}, dedup_key="d")
    assert house.sent == [] and entries()[0] == ("Docker 2", "info")
    alert_page.change("docker_down", {"where": "tell"})
    assert json.loads(house.levels.read_text()) == {}  # nothing of a choice taken back stays behind


@pytest.mark.parametrize("alert, kind", [("backup_failed", "backup_failed"), ("copy_failed", "copy_failed")])
def test_a_failed_backup_stays_in_history_when_it_is_off(house, alert, kind):
    alert_page.change(alert, {"on": False})
    told(kind, title="It failed", level="critical")
    assert house.sent == [] and entries() == [("It failed", "info")]
    with pytest.raises(alert_page.ChoiceError, match="stays in History"):
        alert_page.change(alert, {"where": "history"})


def test_what_matters_for_data_cannot_be_turned_off_for_everybody(house):
    for alert in alert_choices.ALWAYS:
        for body in ({"on": False}, {"where": "history"}, {"send": False}, {"send": True, "on": False}):
            with pytest.raises(alert_page.ChoiceError, match="always tells you"):
                alert_page.change(alert, body)
    # nor by a rule written into the file by hand, and none of them belongs to a row that can be off
    house.levels.write_text(json.dumps({"rules": {a: {"off": True} for a in (*alert_choices.ALWAYS, "power")}}))
    for kind in ("ups_on_battery", "drive_verdict", "pool.degraded", "pool.missing", "heat_warn.cpu", "signin_blocked"):
        assert alert_choices.alert_of(alert_text(kind)) is None and alert_choices.place_of(alert_text(kind)) == "tell"
    assert alert_choices.alert_of({"title_key": "alert.pool.fixed.title", "params": {"id": "pool:x:degraded"}}) is None
    assert (
        alert_choices.alert_of({"title_key": "alert.pool.fixed.title", "params": {"id": "pool:x:full"}}).id
        == "pool_full"
    )


def test_a_push_switched_off_before_the_update_stays_off_and_the_page_says_so(house):
    notifications.save_notification_config({"notify_on_ups": False, "notify_on_temp": False})
    page = alert_page.page()
    assert [w["id"] for w in page["always"] if not w["send"]] == ["power_cut", "too_hot"]
    rows = {a["id"]: a for a in page["alerts"]}
    assert not rows["cpu_temp"]["send"] and rows["cpu_temp"]["on"]
    alert_page.change("too_hot", {"send": True})
    cfg = notifications.load_notification_config()
    assert cfg["notify_on_temp"] and not cfg["notify_on_ups"]
    # the alerts the same switch kept quiet did not come back with it
    rows = {a["id"]: a for a in alert_page.page()["alerts"]}
    assert not rows["cpu_temp"]["send"] and not rows["drive_temp"]["send"]
    told("cpu_hot.crit", level="critical", event_type="temp")
    assert house.sent == [] and entries() == [("t", "critical")]
    alert_page.change("cpu_temp", {"send": True})
    told("cpu_hot.crit", level="critical", event_type="temp", dedup_key="again")
    assert ("push", "t") in house.sent


def test_news_is_told_or_only_written(house):
    alert_page.change("backup_ok", {"where": "history"})
    told("offsite_ok", level="info", event_type="backup")
    told("offsite_failed", title="Failed", level="critical", event_type="backup")
    assert [t for way, t in house.sent if way == "push"] == ["Failed"]
    notifications.save_notification_config({"notify_on_copy": False})
    rows = {a["id"]: a for a in alert_page.page()["alerts"]}
    assert rows["copy_ok"]["where"] == "history" and rows["copy_failed"]["where"] == "tell"
    before = ma.kiboto_levels()["cpu_temp"]
    alert_page.change("copy_ok", {"where": "tell"})
    assert ma.kiboto_levels()["cpu_temp"] == before
    rows = {a["id"]: a for a in alert_page.page()["alerts"]}
    assert rows["copy_ok"]["where"] == "tell" and not rows["copy_failed"]["send"]


def test_the_apps_switch_is_app_centers_own(house):
    alert_page.change("app_trouble", {"on": False})
    assert app_center_prefs.alert_on("crash") is False and app_center_prefs.alert_on("updates") is True
    app_center_prefs.save({"alerts": {"crash": True, "updates": False}})
    rows = {a["id"]: a["on"] for a in alert_page.page()["alerts"]}
    assert rows["app_trouble"] and not rows["app_updates"]


def test_the_page_and_monitors_levels_are_one_set_of_data(house, superadmin_client):
    c = superadmin_client
    page = c.put(f"{API}/cpu_temp", json={"levels": {"warn": 70, "crit": 90, "minutes": 10}}).json()
    cpu = next(a for a in page["alerts"] if a["id"] == "cpu_temp")
    assert cpu["levels"] == {"warn": 70.0, "crit": 90.0, "minutes": 10, "own": True}
    shown = c.get(MONITOR).json()["readings"][0]
    assert (shown["on"], shown["warn"], shown["crit"], shown["minutes"]) == (True, 70.0, 90.0, 10)
    assert monitor_levels.owns("cpu_temp")
    # off: Monitor shows it off, the levels stay, and neither side tells anything
    c.put(f"{API}/cpu_temp", json={"on": False})
    shown = c.get(MONITOR).json()["readings"][0]
    assert (shown["on"], shown["off"], shown["warn"]) == (False, True, 70.0) and monitor_levels.owns("cpu_temp")
    assert ma.check(stats(cpu_temp=99), now=1e6, send=None, pools=[], force=True) == []
    # an older Monitor page saves what it shows: that turns nothing on and loses nothing
    old = {k: shown[k] for k in ("on", "warn", "crit", "minutes")}
    c.put(MONITOR, json={"readings": {"cpu_temp": old}})
    assert not c.get(MONITOR).json()["readings"][0]["on"]
    page = c.put(f"{API}/cpu_temp", json={"on": True}).json()
    assert next(a for a in page["alerts"] if a["id"] == "cpu_temp")["levels"]["own"]
    # turned on in Monitor, it is on again here too
    c.put(f"{API}/cpu_temp", json={"on": False})
    c.put(MONITOR, json={"readings": {"cpu_temp": {**old, "on": True, "warn": 71}}})
    cpu = next(a for a in c.get(API).json()["alerts"] if a["id"] == "cpu_temp")
    assert cpu["on"] and cpu["levels"]["warn"] == 71.0
    page = c.put(f"{API}/cpu_temp", json={"kiboto": True}).json()
    assert next(a for a in page["alerts"] if a["id"] == "cpu_temp")["levels"] == {
        "warn": 75.0, "crit": 85.0, "minutes": 1, "own": False,
    }  # fmt: skip
    assert not monitor_levels.owns("cpu_temp")


def test_monitors_reset_forgets_levels_and_keeps_what_the_page_holds(house, superadmin_client):
    c = superadmin_client
    c.post(f"{API}/own", json={"name": "Mine", "reading": "memory", "level": 80, "minutes": 5})
    c.put(f"{API}/backup_ok", json={"where": "history"})
    c.put(f"{API}/memory", json={"levels": {"warn": 60, "crit": 70}, "on": True})
    assert c.put(MONITOR, json={"reset": True}).status_code == 200
    kept = json.loads(house.levels.read_text())
    assert set(kept) == {"own", "rules"} and kept["rules"] == {"backup_ok": {"history": True}}
    page = c.get(API).json()
    assert [o["name"] for o in page["own"]] == ["Mine"]


def test_levels_from_before_the_update_count_as_they_did(house):
    house.levels.write_text(json.dumps({"readings": {"cpu_temp": {"on": True, "warn": 60, "crit": 65, "minutes": 3}}}))
    cpu = alert_page.page()["alerts"][0]
    assert cpu["on"] and cpu["levels"] == {"warn": 60.0, "crit": 65.0, "minutes": 3, "own": True}


def test_a_drives_own_levels_and_bad_levels(house, superadmin_client, monkeypatch):
    monkeypatch.setattr(state.Z_STATE, "cached_stats", stats(disks=DISKS))
    c = superadmin_client
    page = c.put(f"{API}/drive_temp", json={"drives": {"SER-A": {"warn": 44, "crit": 48}}}).json()
    assert [(d["name"], d["warn"], d["crit"]) for d in page["drives"]][0] == ("HDD 1", 44.0, 48.0)
    row = next(a for a in page["alerts"] if a["id"] == "drive_temp")
    assert row["levels"]["own"] and row["levels"]["minutes"] == 1
    for path, body, why in (
        ("cpu_temp", {"levels": {"warn": 90, "crit": 80}}, "must be under"),
        ("cpu_temp", {"levels": {"warn": 500}}, "between 30 and 110"),
        ("cpu_temp", {"levels": {"warn": None, "crit": None}}, "before turning it on"),
        ("fan_slow", {"on": True}, "before turning it on"),
        ("backup_ok", {"levels": {"warn": 5}}, "has no level"),
        ("cpu_temp", {"drives": {"x": {"warn": 40}}}, "Only the drives"),
        ("nope", {"on": False}, "no such alert"),
    ):
        r = c.put(f"{API}/{path}", json=body)
        assert r.status_code == 400 and why in r.text, (path, body, r.text)
    page = c.put(f"{API}/drive_temp", json={"kiboto": True}).json()
    assert json.loads(house.levels.read_text())["drives"] == {} and page["drives"][0]["warn"] != 44.0


def test_only_administrators_may_read_or_change_it(house):
    client = signed_in("family", ("system:view",))
    for method, path in (("get", ""), ("put", "/cpu_temp"), ("post", "/own"), ("put", "/own/x"), ("delete", "/own/x"), ("post", "/would-tell")):  # fmt: skip
        r = client.request(method, f"{API}{path}", json={} if method != "get" else None)
        assert r.status_code in (401, 403), (method, path, r.status_code)


# --- the household's own alerts ------------------------------------------------------------------
def make(**body):
    return ma.save_own("", {"name": "Stays hot", "reading": "cpu_temp", "level": 80, "minutes": 2, **body})


def test_an_own_alert_tells_once_after_its_minutes_and_once_when_it_is_back(house):
    own = make()
    t = house.clock["t"]
    for at, temp in ((0, 81), (60, 82), (119, 90)):
        ma.check(stats(cpu_temp=temp), now=t + at, pools=[], force=True)
    assert house.sent == []
    ma.check(stats(cpu_temp=83), now=t + 120, pools=[], force=True)
    ma.check(stats(cpu_temp=99), now=t + 500, pools=[], force=True)
    assert [s for s in house.sent if s[0] == "push"] == [("push", "Stays hot")]
    assert ("ntfy", "Stays hot") not in house.sent  # e-mail and the other services: off unless asked for
    ma.check(stats(cpu_temp=50), now=t + 600, pools=[], force=True)
    ma.check(stats(cpu_temp=50), now=t + 720, pools=[], force=True)
    assert [s[1] for s in house.sent if s[0] == "push"] == ["Stays hot", "Stays hot: back to normal"]
    assert entries() == [("Stays hot: back to normal", "info"), ("Stays hot", "warning")]
    assert alert_counts.told()["own"] == {own: 1}


def test_an_own_alert_goes_only_where_it_should(house):
    notifications.save_notification_config({"notify_on_temp": False})  # its own switches decide, not the kind's
    make(name="Mail", push=False, email=True, minutes=1)
    make(name="Quiet", where="history", push=True, email=True, minutes=1)
    t = house.clock["t"]
    ma.check(stats(cpu_temp=90), now=t, pools=[], force=True)
    ma.check(stats(cpu_temp=90), now=t + 60, pools=[], force=True)
    assert house.sent == [("ntfy", "Mail")]
    assert sorted(entries()) == [("Mail", "warning"), ("Quiet", "info")]


def test_own_alerts_know_under_one_pool_each_drive_and_at_once(house):
    make(name="Full", reading="pool_full", target="media", target_name="media", level=80, minutes=0)
    make(name="Hot", reading="drive_temp", level=45, minutes=0)
    make(name="One", reading="drive_temp", target="SER-B", target_name="HDD 2", level=45, minutes=0)
    make(name="Idle", reading="cpu_load", below=True, level=5, minutes=1)
    pools = [{"name": "media", "size": 100, "used": 85}, {"name": "other", "size": 100, "used": 99}]
    hot = [{**d, "temp": 50} for d in DISKS]
    t = house.clock["t"]
    for at in (0, 60):
        ma.check(stats(util=2, disks=hot), now=t + at, pools=pools, force=True)
    assert sorted(s[1] for s in house.sent) == ["Full", "Hot: HDD 1", "Hot: HDD 2", "Idle", "One"]
    groups = [e["group"] for e in state.events_snapshot()]
    assert len(set(groups)) == 5  # two drives, two alerts: never one card


def test_an_own_alert_changed_or_deleted_starts_afresh(house):
    own = make(minutes=1)
    t = house.clock["t"]
    for at in (0, 60):
        ma.check(stats(cpu_temp=82), now=t + at, pools=[], force=True)
    ma.save_own(own, {"level": 90})
    ma.check(stats(cpu_temp=82), now=t + 120, pools=[], force=True)
    ma.check(stats(cpu_temp=82), now=t + 240, pools=[], force=True)
    assert len(house.sent) == 1  # no "back to normal" for a level that was changed
    ma.save_own(own, {"on": False})
    ma.check(stats(cpu_temp=99), now=t + 300, pools=[], force=True)
    assert not ma._track
    ma.delete_own(own)
    assert json.loads(house.levels.read_text()) == {}
    with pytest.raises(ma.LevelError, match="not there any more"):
        ma.save_own(own, {"on": True})


def test_what_an_own_alert_may_be(house, superadmin_client):
    c = superadmin_client
    good = {"name": "  A <b>name</b>  ", "reading": "memory", "level": 80, "minutes": 5}
    own = c.post(f"{API}/own", json=good).json()["own"][0]
    assert own["name"] == "A <b>name</b>" and own["push"] and not own["email"] and own["where"] == "tell"
    for bad in (
        {"name": " "},
        {"name": "a\u202eb"},
        {"level": None},
        {"level": 101},
        {"minutes": 0},
        {"reading": "fan", "level": -1},
    ):
        r = c.post(f"{API}/own", json={**good, **bad})
        assert r.status_code == 400, (bad, r.text)
    for bad in ({"name": "x" * 61}, {"minutes": 121}, {"reading": "gpu"}, {"target": "x" * 129}):
        assert c.post(f"{API}/own", json={**good, **bad}).status_code == 422, bad
    for _ in range(ma.OWN_MAX - 1):
        assert c.post(f"{API}/own", json=good).status_code == 200
    r = c.post(f"{API}/own", json=good)
    assert r.status_code == 400 and "20" in r.text
    assert c.delete(f"{API}/own/{own['id']}").status_code == 200


def test_a_reading_that_goes_to_and_fro_between_its_levels_is_told(house):
    track = {}
    out = [ma.step("r", "crit" if i % 2 else "warn", i * 15.0, 60, track) for i in range(12)]
    assert out.count("warn") == 1 and "crit" not in out
    assert ma.step("r", "crit", 200, 60, track) == "" and ma.step("r", "crit", 260, 60, track) == "crit"
    assert ma.step("r", "warn", 400, 60, track) == "" and ma.step("r", "warn", 900, 60, track) == ""


# --- counting ------------------------------------------------------------------------------------
def test_the_number_on_the_page_is_the_one_on_the_card(house):
    for i in range(4):
        told("docker_down", title="Docker", dedup_key=f"k{i}")
        house.clock["t"] += 20 if i < 2 else 600
    told("docker_back", title="Docker is back", level="info")
    row = next(a for a in alert_page.page()["alerts"] if a["id"] == "docker_down")
    cards = [e for e in state.events_snapshot() if e["level"] == "warning"]
    assert row["told"] == 4 == sum(e.get("count") or 1 for e in cards)
    house.clock["t"] += 86400
    assert next(a for a in alert_page.page()["alerts"] if a["id"] == "docker_down")["told"] == 0


def _metrics(values, start, step=300):
    db.init_db()
    with db.history_session() as conn:
        conn.execute("DELETE FROM metrics")
        for i, v in enumerate(values):
            disks = json.dumps([{"name": "HDD 1", "temp": v}, {"name": "HDD 2", "temp": 30}])
            conn.execute(
                "INSERT INTO metrics (ts, cpu_temp, cpu_util, mem_pct, disks_json) VALUES (?, ?, ?, ?, ?)",
                (int(start + i * step), v, v, v, disks),
            )


def test_what_would_have_been_told_comes_from_the_stored_readings_only(house):
    now = house.clock["t"]
    day = [50] * 288
    day[50:54] = [90] * 4  # 15 minutes
    day[100] = 90  # one reading alone
    day[200:203] = [90] * 3
    _metrics(day, now - 86400)
    ask = lambda minutes, **k: alert_counts.would_tell("cpu_temp", 80, None, minutes, now=now, **k)  # noqa: E731
    assert ask(10) == 2 and ask(15) == 1 and ask(60) == 0
    assert ask(1) is None  # shorter than the readings are apart
    assert ask(10, days=7) is None  # the readings do not go back that far
    assert alert_counts.would_tell("pool_full", 80, None, 10, now=now) is None
    assert alert_counts.would_tell("drive_temp", 80, None, 10, now=now) == 2
    assert alert_counts.would_tell("drive_temp", 80, None, 10, now=now, target="HDD 2") == 0
    _metrics([], now)
    assert ask(10) is None


def test_the_protection_does_not_ask_the_choices():
    """Fans, switching off when too hot, the light bar and the safe shutdown go by the readings alone."""
    from backend.services import heat_guard, stats_collector, ups_watchdog

    for source in (inspect.getsource(heat_guard), inspect.getsource(ups_watchdog)):
        assert "monitor_levels" not in source and "alert_choices" not in source and "monitor_alerts" not in source
    health = inspect.getsource(stats_collector._check_health)
    lights = health[: health.index("monitor_levels")]
    assert "is_crit" in lights and "is_warn" in lights


def test_the_app_goes_by_the_choices_from_its_first_entry(tmp_path):
    """backend.state asks a hook, for it knows no services. The real app, only imported and not started yet, has it."""
    (tmp_path / "monitor_alerts.json").write_text(json.dumps({"rules": {"cpu_temp": {"off": True}}}))
    code = (
        "import backend.main\n"
        "from backend import state\n"
        "from backend.services.notifications import alert_text\n"
        "put = lambda kind: state.add_event('error', kind, 'm', alert_text(kind))\n"
        "print('ANSWER', put('cpu_hot.warn') == 0, put('fan_stopped') > 0, len(state.events_snapshot()))\n"
    )
    env = {**os.environ, "DATA_DIR": str(tmp_path), "TESTING": "1", "PYTHONPATH": str(ROOT)}
    ran = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert "ANSWER True True 1" in ran.stdout, ran.stdout[-500:] + ran.stderr[-1500:]


def test_the_root_service_goes_by_them_before_it_does_anything(monkeypatch):
    from backend import door
    from backend.services import host_door, web_user

    class Reached(Exception):
        pass

    def first(**_):
        raise Reached

    monkeypatch.setenv(door.IN_DOOR, "")
    monkeypatch.setattr(state, "_event_place", state._told)
    monkeypatch.setattr(web_user, "ensure_ptrace_scope", first)
    with pytest.raises(Reached):
        host_door.main()
    assert state._event_place is alert_choices.place_of
