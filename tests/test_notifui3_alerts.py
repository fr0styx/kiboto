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
from backend.fsutil import clear_json_cache
from backend.services import (
    alert_choices,
    alert_counts,
    alert_page,
    app_center_prefs,
    monitor_levels,
    notif_prefs,
    notifications,
    pool_alerts,
    web_push,
)
from backend.services import monitor_alerts as ma
from backend.services.notifications import alert_text
from tests.test_set13_event_store import log  # noqa: F401  (the event log on a store of its own)

ROOT = pathlib.Path(__file__).resolve().parents[1]
API = "/api/notifications/alerts"
MONITOR = "/api/monitor/alert-levels"
NOTIFY = web_push.notify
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
    # whose phone it is: an administrator's
    monkeypatch.setattr(notif_prefs, "user_of", lambda name: {"username": name, "role_id": "superadmin", "status": "active"})  # fmt: skip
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


# --- what the reviews of the page found (notifui-3b) ---------------------------------------------
def _run(house, *stretches, **more):
    """Checks every 15 s; a stretch is (minutes, processor temperature)."""
    for minutes, temp in stretches:
        for _ in range(int(minutes * 4)):
            ma.check(stats(cpu_temp=temp), now=house.clock["t"], pools=[], force=True, **more)
            house.clock["t"] += 15


def pushed(house):
    return [title for way, title in house.sent if way == "push"]


@pytest.mark.parametrize("own", [True, False])
def test_hot_again_within_the_wait_between_two_alerts_is_told_once_that_is_over(house, own):
    """The second time was taken for told although nothing had been written or sent, and never came."""
    if own:
        make(minutes=5)
    else:
        alert_page.change("cpu_temp", {"levels": {"warn": 80, "crit": None, "minutes": 5}})
    start = house.clock["t"]
    _run(house, (6, 85), (6, 50), (18, 85))
    assert len(pushed(house)) == 2  # hot, and back to normal
    _run(house, (120, 85))
    assert len(pushed(house)) == 3
    again = next(e for e in state.events_snapshot() if e["level"] == "warning")
    assert again["count"] == 2 and 1800 <= again["last_ts"] - start <= 1800 + 6 * 60


def test_the_number_that_would_have_been_told_waits_the_same_way(house):
    now = house.clock["t"]
    day = [50] * 288
    day[10:12], day[14:40] = [90] * 2, [90] * 26  # hot, cool for ten minutes, then hot for two hours
    _metrics(day, now - 86400)
    assert alert_counts.would_tell("cpu_temp", 80, None, 5, now=now) == 2


def test_what_the_page_says_about_a_drives_heat_is_what_is_sent(house):
    """Drive Health's switches count for the same alert at levels of the household's own too."""
    alert_page.change("drive_temp", {"levels": {"minutes": 1}})
    hot = [{**DISKS[0], "temp": 99}]
    for i, off in enumerate(("drive_alert_hot", "notify_on_smart", "")):
        notifications.save_notification_config({"drive_alert_hot": True, "notify_on_smart": True} | ({off: False} if off else {}))  # fmt: skip
        row = next(a for a in alert_page.page()["alerts"] if a["id"] == "drive_temp")
        ma.reset_state()
        house.clock["t"] += 3600
        for at in (0, 60):
            ma.check(stats(disks=hot), now=house.clock["t"] + at, pools=[], force=True)
        assert row["send"] is bool(pushed(house)) is (i == 2), off


def test_a_clock_that_is_set_back_does_not_stop_the_alerts(house):
    make(minutes=1)
    t = house.clock["t"]
    ma.check(stats(cpu_temp=50), now=t, pools=[])
    house.clock["t"] = t - 7200
    told_at = None
    for i in range(0, 20):
        house.clock["t"] = t - 7200 + i * 15
        if ma.check(stats(cpu_temp=95), now=house.clock["t"], pools=[]):
            told_at = told_at or i * 15
    assert told_at == 60
    # nor does a choice read "later" stay the one gone by, where another process (the root service) wrote the new one
    house.levels.write_text(json.dumps({"rules": {"cpu_temp": {"off": True}}}))
    house.clock["t"] -= 7200
    assert alert_choices.place_of(alert_text("cpu_hot.crit")) == "off"
    # nor does an alert like it from "later" hold the next one back
    assert notifications.held_back("k", "warning", 1800, t) is False
    notifications._logged["k"] = {"at": t + 7200, "urgent": False}
    assert notifications.held_back("k", "warning", 1800, t) is False


@pytest.mark.parametrize(
    "broken", [lambda d: d["x"]["y"], lambda d: pathlib.Path("/no/such/choices").read_text(), lambda d: d > None]
)
def test_a_choice_that_cannot_be_read_loses_no_alert(house, monkeypatch, broken):
    monkeypatch.setattr(state, "_event_place", broken)
    monkeypatch.setattr(alert_choices, "place_of", broken)
    assert state.add_event("critical", "Pool lost a copy", "m", alert_text("pool.pool_degraded"))
    told("pool.pool_degraded", title="Again", level="critical")
    assert [title for title, _ in entries()] == ["Again", "Pool lost a copy"] and pushed(house) == ["Again"]


def test_an_entry_in_the_file_that_is_no_alert_stops_no_other(house):
    make(minutes=1)
    cfg = json.loads(house.levels.read_text())
    broken = {**cfg["own"][0], "reading": ["cpu_temp"]}
    house.levels.write_text(json.dumps({**cfg, "own": [broken, *cfg["own"]]}))
    clear_json_cache()
    assert len(alert_page.page()["own"]) == 1
    _run(house, (2, 95))
    assert pushed(house) == ["Stays hot"]


def test_a_drive_that_is_hot_when_its_alert_is_turned_on_again_is_told(house, monkeypatch):
    from backend.services import drive_alerts, stats_collector

    monkeypatch.setattr(drive_alerts, "_hot", {})
    monkeypatch.setattr(stats_collector, "_async_notify", lambda **k: notifications.send_notification(**k))
    hot = [{"dev": "sda", "temp": 57}]
    look = lambda: stats_collector._check_health(hot, 40, False, [], False, house.clock["t"], hot)  # noqa: E731
    look()
    assert drive_alerts._hot == {"sda": "warn"} or drive_alerts._hot == {"sda": "crit"}
    alert_page.change("drive_temp", {"on": False})
    look()
    alert_page.change("drive_temp", {"on": True})
    before, house.clock["t"] = len(pushed(house)), house.clock["t"] + 3600
    look()
    assert len(pushed(house)) == before + 1


def test_from_history_only_to_needs_you_tells_what_still_stands(house, monkeypatch, tmp_path):
    monkeypatch.setattr(pool_alerts, "_state_file", lambda: str(tmp_path / "pools.json"))
    full = {"id": "pool:media:full", "kind": "pool_full", "subject": "media", "level": "warning", "detail": "88%"}
    monkeypatch.setattr(pool_alerts, "current", lambda **k: [dict(full)])
    monkeypatch.setitem(pool_alerts._cache, "ok", True)
    look = lambda: pool_alerts.check_and_alert(now=house.clock["t"], send=notifications.send_notification)  # noqa: E731
    own = make(where="history", minutes=1)
    alert_page.change("pool_full", {"where": "history"})
    alert_page.change("cpu_temp", {"levels": {"warn": 80, "minutes": 1}, "where": "history"})
    look()
    _run(house, (3, 85))
    assert pushed(house) == [] and all(level == "info" for _, level in entries()) and len(entries()) == 3
    alert_page.change("pool_full", {"where": "tell"})
    alert_page.change("cpu_temp", {"where": "tell"})
    ma.save_own(own, {"where": "tell"})
    look()
    _run(house, (1, 85))
    assert len(pushed(house)) == 3 and "info" not in [level for _, level in entries()][:3]
    look()
    _run(house, (60, 85))
    assert len(pushed(house)) == 3  # and once


def test_kibotos_own_processor_and_drive_alerts_are_due_again_too(house, monkeypatch):
    from backend.services import drive_alerts, stats_collector

    monkeypatch.setattr(drive_alerts, "_hot", {"sda": "warn"})
    monkeypatch.setitem(stats_collector._alerted, "cpu", "warn")
    for alert in ("cpu_temp", "drive_temp"):
        alert_page.change(alert, {"where": "tell"})  # nothing changed: nothing is told a second time
    assert drive_alerts._hot and stats_collector._alerted["cpu"] == "warn"
    for alert in ("cpu_temp", "drive_temp"):
        alert_page.change(alert, {"where": "history"})
        alert_page.change(alert, {"where": "tell"})
    assert not drive_alerts._hot and stats_collector._alerted["cpu"] == ""


def test_a_full_pool_at_own_levels_is_reminded_daily_and_remembered_over_a_restart(house, monkeypatch, tmp_path):
    monkeypatch.setattr(ma, "_told_file", lambda: str(tmp_path / "told.json"))
    alert_page.change("pool_full", {"levels": {"warn": 70, "crit": 80, "minutes": 1}})

    def look(used, hours=0.0):
        house.clock["t"] += int(hours * 3600)
        pools = [{"name": "media", "size": 100, "used": used}]
        for _ in range(3):
            ma.check(stats(), now=house.clock["t"], pools=pools, force=True)
            house.clock["t"] += 60
        return len(pushed(house))

    def restart():
        ma._track.clear()
        ma._last.update(at=0.0, kept=None)
        notifications._alert_history.clear()
        notifications._logged.clear()

    assert look(85) == 1 and look(85, 23) == 1 and look(85, 1) == 2
    restart()
    assert look(85, 1) == 2 and look(85, 23) == 3
    assert look(75, 1) == 3 and look(75, 30) == 3  # at its warning level: told once, not every day
    restart()
    assert look(75) == 3 and look(50, 1) == 4 and entries()[0][1] == "info"  # back to normal, also after a restart
    assert json.loads((tmp_path / "told.json").read_text()) == {}


# "Send alerts" and the phones
@pytest.fixture
def config_client(house):
    from backend.api.notifications import router

    app = FastAPI()
    app.include_router(router, prefix="/api")
    who = AuthenticatedPrincipal(user_id="u1", username="u1", role_id="superadmin", scopes=["*"], is_system=False)
    app.dependency_overrides[get_current_principal] = lambda: who
    return TestClient(app)


CONFIG = "/api/notifications/config"


def _reaches(house):
    house.sent.clear()
    house.clock["t"] += 7200
    told("drive_verdict", title="Failing", level="critical", event_type="smart", dedup_key="f")
    return [way for way, _ in house.sent]


def test_send_alerts_turned_off_by_hand_stops_the_pushes_and_on_brings_them_back(house, config_client):
    c = config_client
    form = c.get(CONFIG).json()
    assert form["told"] == {"services": True, "phones": True, "people": False} and _reaches(house) == ["push", "ntfy"]
    answer = c.post(CONFIG, json={**form, "enabled": False, "switched_by_hand": True}).json()["config"]
    assert answer["told"] == {"services": False, "phones": False, "people": False} == alert_page.page()["sending"]
    seen = len(entries())
    assert _reaches(house) == [] and len(entries()) == seen + 1  # still in Needs you
    answer = c.post(CONFIG, json={**answer, "enabled": True, "switched_by_hand": True}).json()["config"]
    assert answer["told"]["phones"] and _reaches(house) == ["push", "ntfy"]


def test_turned_off_by_hand_nothing_goes_to_a_persons_own_address_either(house, config_client, monkeypatch):
    own = []
    monkeypatch.setattr(notifications, "_route_to_people", lambda *a, **k: own.append(a[1]) or [])
    form = config_client.get(CONFIG).json()
    notifications.save_notification_config({"enabled": False})
    _reaches(house)
    assert own == ["Failing"]  # as before the update
    notifications.save_notification_config({"enabled": True})
    config_client.post(CONFIG, json={**form, "enabled": False, "switched_by_hand": True})
    _reaches(house)
    assert own == ["Failing"]


def test_a_saved_page_with_the_switch_off_already_stops_no_push(house, config_client):
    notifications.save_notification_config({"enabled": False})  # as on every Kiboto that set up no service
    form = config_client.get(CONFIG).json()
    assert form["told"] == {"services": False, "phones": True, "people": False}
    for hand in (False, True):
        config_client.post(CONFIG, json={**form, "language": "de", "switched_by_hand": hand})
        assert _reaches(house) == ["push"]


def test_a_whole_form_sent_back_stops_no_push(house, config_client):
    """An API caller or an older page: they know nothing of the phones, also when what they send says off."""
    form = config_client.get(CONFIG).json()
    assert "switched_by_hand" not in form
    config_client.post(CONFIG, json={**form, "enabled": False})
    assert _reaches(house) == ["push"]
    config_client.post(CONFIG, json={**form, "enabled": True, "push_enabled": False})
    assert _reaches(house) == ["push", "ntfy"]


def test_a_new_kiboto_and_one_from_before_the_update_send_what_they_sent(house):
    os.unlink(notifications.NOTIFICATIONS_FILE)
    assert _reaches(house) == ["push"]
    pathlib.Path(notifications.NOTIFICATIONS_FILE).write_text(json.dumps({"enabled": False, "ntfy_enabled": True}))
    assert _reaches(house) == ["push"]


def test_a_kinds_switch_that_was_not_sent_stays_as_it_is(house, config_client):
    """Household no longer sends them: they are on Alerts, and a save there must not turn them on again."""
    notifications.save_notification_config({"notify_on_ups": False})
    form = {k: v for k, v in config_client.get(CONFIG).json().items() if not k.startswith("notify_on_")}
    config_client.post(CONFIG, json={**form, "language": "fr"})
    cfg = notifications.load_notification_config()
    assert cfg["language"] == "fr" and cfg["notify_on_ups"] is False and cfg["notify_on_fan"] is True


# --- what the second review of the page found (notifui-3c) ----------------------------------------
def _collector(house, minutes, temp):
    """Kiboto's own check of the processor, every 5 s."""
    from backend.services import stats_collector

    for _ in range(int(minutes * 12)):
        house.clock["t"] += 5
        stats_collector._check_health([], temp, 30, [], False, house.clock["t"])


@pytest.fixture
def collector(monkeypatch):
    from backend.services import stats_collector

    monkeypatch.setattr(stats_collector, "_async_notify", lambda **k: notifications.send_notification(**k))
    monkeypatch.setitem(stats_collector._alerted, "cpu", "")
    stats_collector._forget_cpu_hold()
    yield
    stats_collector._forget_cpu_hold()


def test_a_processor_that_is_hot_when_its_alert_is_turned_on_again_is_told(house, collector):
    _collector(house, 3, 95)
    alert_page.change("cpu_temp", {"on": False})
    _collector(house, 40, 95)
    assert len(pushed(house)) == 1
    alert_page.change("cpu_temp", {"on": True})
    _collector(house, 120, 95)
    assert len(pushed(house)) == 2  # and once


def test_a_processor_that_cooled_down_while_its_alert_was_off_is_not_told(house, collector):
    _collector(house, 3, 95)
    alert_page.change("cpu_temp", {"on": False})
    _collector(house, 40, 50)
    alert_page.change("cpu_temp", {"on": True})
    _collector(house, 40, 50)
    assert len(pushed(house)) == 1


def test_the_word_that_the_switch_was_set_by_hand_is_not_kept(house, config_client):
    """Kept, a form that is sent back whole would turn the phones off as if somebody had used the switch."""
    c = config_client
    form = c.get(CONFIG).json()
    answer = c.post(CONFIG, json={**form, "enabled": True, "switched_by_hand": True}).json()["config"]
    for said in (answer, c.get(CONFIG).json(), json.loads(pathlib.Path(notifications.NOTIFICATIONS_FILE).read_text())):
        assert "switched_by_hand" not in said
    c.post(CONFIG, json={**answer, "enabled": False})
    assert _reaches(house) == ["push"]


# --- the smaller points of that review (notifui-4) ------------------------------------------------
@pytest.fixture
def docker(monkeypatch):
    """Looks at an app that crashed, or at a Docker that does not answer."""
    from backend.services import app_watch

    monkeypatch.setattr(app_watch, "_TOLD", {})
    monkeypatch.setattr(app_watch, "_DOCKER", {"misses": 0, "told": False})

    def look(what, times=3):
        for _ in range(times):
            app_watch.look(
                [{"name": "jellyfin", "condition": "crashed", "needs_look": True}],
                {"available": True, "answering": what == "app_trouble"},
            )

    return look


@pytest.mark.parametrize("alert", ["app_trouble", "docker_down"])
def test_an_app_or_docker_still_down_is_told_when_its_alert_is_wanted_again(house, docker, alert):
    alert_page.change(alert, {"where": "history"})
    docker(alert)
    assert pushed(house) == [] and [level for _, level in entries()] == ["info"]
    alert_page.change(alert, {"where": "tell"})
    docker(alert)
    assert len(pushed(house)) == 1  # and once
    alert_page.change(alert, {"on": False})
    house.clock["t"] += 3600
    docker(alert)
    assert len(pushed(house)) == 1
    alert_page.change(alert, {"on": True})
    docker(alert)
    assert len(pushed(house)) == 2


def test_saving_on_brings_the_phones_back_also_when_it_was_on(house, config_client):
    """A Kiboto from before the update that turned "Send alerts" on again left the phones off."""
    notifications.save_notification_config({"enabled": True, "push_enabled": False})
    form = config_client.get(CONFIG).json()
    config_client.post(CONFIG, json={**form, "enabled": True, "switched_by_hand": True})
    assert _reaches(house) == ["push", "ntfy"]


WHAT = {
    "drive_failing": ("drive_verdict", "smart", "critical"),
    "pool_trouble": ("pool.degraded", "storage", "critical"),
    "signin": ("security", "security", "warning"),
    "power_cut": ("ups_shutdown_now", "ups", "critical"),
    "too_hot": ("heat_warn", "temp", "critical"),
}
TICKED = {"apps": {app: {"phone": False, "email": True} for app in ("drives", "power", "signins")}}
NIGHT = {"quiet": {"on": True, "start": "00:00", "end": "23:59"}, "apps": {"power": {"phone": True}}}
FIVE = set(WHAT)


@pytest.fixture
def people(house, monkeypatch):
    """A household of three (an administrator, a member, a kid) with the real choices, and what got to them."""
    from backend.services import silences

    who = {"sam": ("superadmin", None), "mia": ("member", None), "kim": ("kid", None)}
    phones, routes, got = [], {}, []

    def user_of(name):
        role, notif = who.get(name, ("", None))
        account = {"username": name, "role_id": role, "email": f"{name}@example.org", "status": "active"}
        return {**account, "preferences": {"notif": notif}} if role else None

    monkeypatch.setattr(web_push, "notify", NOTIFY)
    monkeypatch.setattr(web_push, "subscriptions", lambda username=None: [dict(p) for p in phones])
    monkeypatch.setattr(web_push, "roles", lambda: {name: role for name, (role, _) in who.items()})
    monkeypatch.setattr(web_push, "send", lambda sub, msg, **k: got.append(f"phone:{sub['user']}") or 201)
    monkeypatch.setattr(notifications, "_dispatch_ntfy", lambda c, *a: c["ntfy_topic"] and got.append("ntfy") or True)
    monkeypatch.setattr(notifications, "_dispatch_apprise", lambda c, *a: got.append(f"mail:{c['email_to']}") or True)
    monkeypatch.setattr(notif_prefs, "user_of", user_of)
    monkeypatch.setattr(notif_prefs, "hold", lambda name, item: got.append(f"later:{name}"))
    monkeypatch.setattr(notif_prefs, "people_with_choices", lambda: [n for n, (_, notif) in who.items() if notif])
    monkeypatch.setattr(notif_prefs, "may_get", lambda user, kind: (user or {}).get("role_id") == "superadmin")
    monkeypatch.setattr(notifications, "may_receive", lambda name, kind: who[name][0] == "superadmin")
    monkeypatch.setattr(notifications, "get_routes", lambda: routes)
    monkeypatch.setattr(silences, "quiet_for", lambda name, mark: False)
    notifications.save_notification_config({"enabled": False, "ntfy_topic": "", "smtp_host": "mail.example.org"})
    return type("People", (), {"who": who, "phones": phones, "routes": routes, "got": got})


def _phone(name, **more):
    return {"user": name, "endpoint": f"https://p.test/{name}", **more}


def _own_address(*kinds, **more):
    return {"email": "sam@own.example.org", "events": list(kinds), "min_level": "warning", **more}


@pytest.mark.parametrize(
    "phones, route, choices, saved, reached",
    [
        ([], None, None, {}, set()),
        ([_phone("sam")], None, None, {}, FIVE),
        ([_phone("sam", paused=True)], None, None, {}, set()),
        ([_phone("kim", linked_by="sam")], None, None, {}, set()),
        ([_phone("mia")], None, None, {}, set()),
        ([_phone("sam")], None, None, {"push_enabled": False}, set()),
        ([_phone("sam")], None, {"apps": {"drives": {"phone": False}}}, {}, {"signin", "power_cut", "too_hot"}),
        ([_phone("sam")], None, NIGHT, {}, FIVE),  # the heat waits for the end of the quiet time, and comes
        ([], _own_address("ups", "security", "backup"), None, {}, {"signin", "power_cut"}),
        ([], _own_address("ups", "security", min_level="critical"), None, {}, {"power_cut"}),
        ([], _own_address("smart", "storage", "ups", "temp", "security"), None, {}, FIVE),
        ([], _own_address("smart", "ups"), None, {"smtp_host": ""}, set()),
        ([], _own_address("smart", "ups"), {"apps": {}}, {}, set()),  # choices saved, and E-mail not ticked
        ([], None, TICKED, {}, FIVE),  # at the account's address
        ([], None, TICKED, {"push_enabled": False}, set()),
        ([], None, None, {"enabled": True}, set()),  # "Send alerts" is on, and there is nowhere to send to
        ([], None, None, {"enabled": True, "ntfy_topic": "house"}, FIVE),
    ],
)
def test_the_page_says_of_each_of_the_five_what_is_sent(house, people, phones, route, choices, saved, reached):
    """The page's word and the sending, side by side."""
    people.phones[:] = phones
    if route:
        people.routes["sam"] = route
    people.who["sam"] = ("superadmin", choices)
    notifications.save_notification_config({"push_enabled": True, **saved})
    page = alert_page.page()
    assert {w["id"] for w in page["always"] if w["reaches"]} == reached
    assert not people.got  # to ask sends nothing and keeps nothing for later
    arrived = set()
    for i, (name, kind, level) in WHAT.items():
        people.got.clear()
        told(name, title=i, level=level, event_type=kind, dedup_key=i)
        arrived |= {i} if people.got else set()
    assert arrived == reached
    assert any(page["sending"].values()) or not reached
    assert set(page["always"][0]) == {"id", "send", "reaches"}  # who it is stays on the server


def test_what_is_told_to_somebody_at_all_is_not_nobody(house, people):
    """An own address that only gets backups: somebody is told, and none of the five gets there."""
    people.routes["sam"] = _own_address("backup")
    page = alert_page.page()
    assert page["sending"] == {"services": False, "phones": False, "people": True}
    assert not any(w["reaches"] for w in page["always"])


def test_the_five_are_asked_about_as_they_are_sent():
    assert {i: (kind, level) for i, (_, kind, level) in WHAT.items()} == alert_choices.ALWAYS_SENT
    assert set(alert_choices.ALWAYS_SENT) == set(alert_choices.ALWAYS)


def test_sending_is_on_and_no_service_is_set_up(house, monkeypatch):
    monkeypatch.setattr(notifications, "_find_unraid_notify", lambda: None)
    services = lambda: notifications.who_is_told(notifications.load_notification_config())["services"]  # noqa: E731
    assert services() is True
    notifications.save_notification_config({"ntfy_topic": ""})
    assert services() is False
    notifications.save_notification_config({"email_enabled": True, "smtp_host": "mail.example.org"})
    assert services() is True
    notifications.save_notification_config({"email_enabled": False, "unraid_notify": True})
    assert services() is False
    monkeypatch.setattr(notifications, "_find_unraid_notify", lambda: "/usr/local/emhttp/webGui/scripts/notify")
    assert services() is True


def test_a_clock_that_is_set_back_starts_a_readings_minutes_afresh():
    track = {}
    assert ma.step("r", "warn", 10_000, 60, track) == "" and ma.step("r", "warn", 1000, 60, track) == ""
    assert ma.step("r", "warn", 1030, 60, track) == "" and ma.step("r", "warn", 1060, 60, track) == "warn"


def test_a_reminder_does_not_wait_for_a_time_that_was_never_there():
    track = {}
    at = lambda now: ma.step("r", "crit", now, 0, track, remind_s=600)  # noqa: E731
    assert at(10_000) == "crit" and at(10_300) == ""
    assert at(1000) == "crit" and at(1300) == "" and at(1600) == "crit"


def test_only_a_full_pool_is_told_again_every_day(house):
    alert_page.change("cpu_temp", {"levels": {"warn": 80, "crit": 90, "minutes": 1}})
    make(level=90, minutes=1)
    _run(house, (3, 95))
    assert len(pushed(house)) == 2
    house.clock["t"] += 3 * 86400
    _run(house, (3, 95))
    assert len(pushed(house)) == 2


def test_what_was_told_about_the_pools_is_written_when_it_changes_only(house, monkeypatch, tmp_path):
    monkeypatch.setattr(ma, "_told_file", lambda: str(tmp_path / "told.json"))
    alert_page.change("pool_full", {"levels": {"warn": 70, "crit": 80, "minutes": 1}})
    written, write = [], ma.atomic_write_json
    monkeypatch.setattr(ma, "atomic_write_json", lambda path, data: written.append(data) or write(path, data))
    for used in [85] * 20 + [50] * 20:
        ma.check(stats(), now=house.clock["t"], pools=[{"name": "media", "size": 100, "used": used}], force=True)
        house.clock["t"] += 30
    assert [len(kept) for kept in written] == [1, 0]


def test_a_time_ahead_of_the_clock_holds_no_alert_back(house):
    now = house.clock["t"]
    later = {"last_sent": now + 7200, "last_level": "warning"}
    notifications._alert_history.update(k=dict(later), f=dict(later))
    assert notifications.held_back("k", "warning", 1800, now) is False
    notifications._logged["f"] = {"at": now + 7200, "urgent": False}
    assert notifications._again_too_soon(notifications._logged["f"], False, 1800, now) is False
    told("drive_verdict", title="Failing", event_type="smart", dedup_key="f")
    assert pushed(house) == ["Failing"] and len(entries()) == 1


def test_an_alert_waiting_to_be_sent_does_not_wait_for_a_time_far_ahead(house):
    now = house.clock["t"]
    item = {"message": "m", "level": "warning", "event_type": "smart", "attempts": 1}
    waits = [{**item, "title": "due soon", "next_try": now + 3600}, {**item, "title": "far", "next_try": now + 9e6}]
    pathlib.Path(notifications.OUTBOX_FILE).write_text(json.dumps({"items": waits}))
    assert notifications.retry_outbox(now)["sent"] == ["far"]
    assert [i["title"] for i in notifications._outbox()] == ["due soon"]


def test_words_in_a_file_changed_by_hand_turn_nothing_off(house):
    by_hand = {"rules": {"drive_hot": {"history": "false"}, "cpu_temp": {"off": "false"}, "fan_stop": "off"}}
    house.levels.write_text(json.dumps(by_hand))
    config = json.loads(pathlib.Path(notifications.NOTIFICATIONS_FILE).read_text())
    pathlib.Path(notifications.NOTIFICATIONS_FILE).write_text(
        json.dumps({**config, "cooldown_seconds": "half an hour"})
    )
    assert not monitor_levels.turned_off(monitor_levels.saved(), "cpu_temp")
    assert alert_choices.place_of(alert_text("cpu_hot.crit")) == "tell"
    for _ in range(2):
        told("cpu_hot.crit", title="Hot", event_type="temp", dedup_key="f")
        house.clock["t"] += 7200
    assert pushed(house) == ["Hot"] * 2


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


@pytest.mark.parametrize("prefs", [None, {"seeded": True}, {"apps": {}}])
def test_a_linked_phone_of_a_disabled_admin_is_not_a_destination(people, monkeypatch, prefs):
    people.phones.append(_phone("sam"))
    people.who["sam"] = ("superadmin", prefs)
    notifications.save_notification_config({"push_enabled": True})
    lookup = notif_prefs.user_of
    monkeypatch.setattr(notif_prefs, "user_of", lambda name: {**lookup(name), "status": "disabled"})
    assert not any(row["reaches"] for row in alert_page.page()["always"])
    for _, kind, level in WHAT.values():
        assert not web_push.notify("Test", "Test", kind=kind, level=level)
    assert not people.got
    monkeypatch.setattr(notif_prefs, "user_of", lookup)
    assert web_push.reaches_a_phone("security", "warning")
