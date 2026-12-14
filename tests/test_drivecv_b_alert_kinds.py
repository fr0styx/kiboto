"""Drive Health Settings part 2 (drivecv-b), server side: one household switch per kind of drive
alert the alert code tells apart (a verdict gets worse, a check fails, a drive gets too hot) under
"All drive alerts" (notify_on_smart), and the person's own Drive Health settings (°C or °F,
Technical details open, the charts' starting range) kept with their account."""

import pytest

from backend import drive_health
from backend.hardware import disks
from backend.services import drive_alerts, notifications
from backend.services.notifications import (
    DRIVE_ALERT_KINDS,
    drive_alert_off,
    load_notification_config,
    save_notification_config,
    send_notification,
)
from backend.users_db import create_user, create_user_session, get_user_by_username


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(notifications, "_alert_history", {})
    monkeypatch.setattr(notifications, "NOTIFICATIONS_FILE", str(tmp_path / "notifications.json"))
    monkeypatch.setattr(drive_alerts, "_hot", {})
    monkeypatch.setattr(drive_health, "rated_max", lambda *_a, **_kw: None)


def test_every_kind_is_on_until_turned_off():
    cfg = load_notification_config()
    # the drive-list kind (drivecv-c) is the one off until turned on, as its board
    assert [cfg[key] for _prefix, key in DRIVE_ALERT_KINDS] == [True, True, True, True, False]
    assert drive_alert_off(cfg, "drive_temp_sda_warn") == ""


def test_a_kind_turned_off_stops_only_its_own_alerts():
    save_notification_config({"drive_alert_hot": False})
    res = send_notification("Hot", "sda 56 °C", level="warning", event_type="temp", dedup_key="drive_temp_sda_warn")
    assert res == {"dispatched": False, "reason": "drive_alert_hot_disabled"}
    # a CPU running hot is no drive alert: it goes on as before (to no channel: none is on here)
    cpu = send_notification("CPU", "90 °C", level="warning", event_type="temp", dedup_key="cpu_temp_warn")
    assert cpu["reason"] == "disabled"
    failed = send_notification(
        "Check", "sda failed", level="critical", event_type="smart", dedup_key="smart_failure_sda"
    )
    assert failed["reason"] == "disabled"


@pytest.mark.parametrize(
    ("key", "dedup", "event"),
    [
        ("drive_alert_verdict", "drive_verdict_serial:ZXA1_soon_0", "smart"),
        ("drive_alert_check", "smart_failure_sdb", "smart"),
        ("drive_alert_hot", "drive_temp_sdb_crit", "temp"),
    ],
)
def test_each_kind_has_its_switch(key, dedup, event):
    save_notification_config({key: False})
    assert (
        send_notification("t", "m", level="critical", event_type=event, dedup_key=dedup)["reason"] == f"{key}_disabled"
    )


def test_all_drive_alerts_off_stops_a_drives_heat_too():
    save_notification_config({"notify_on_smart": False})
    res = send_notification("Hot", "m", level="critical", event_type="temp", dedup_key="drive_temp_sdb_crit")
    assert res == {"dispatched": False, "reason": "smart_disabled"}
    assert drive_alert_off(load_notification_config(), "cpu_temp_crit") == ""


def test_the_senders_use_the_keys_the_switches_know():
    """The switches tell the kinds apart by the key each sender gives: these are the real senders."""
    got = []
    drive_alerts.check_temperatures([{"dev": "sdb", "temp": 60}], 50, lambda **kw: got.append(kw["dedup_key"]))
    drive_alerts.on_verdict(
        "sdb",
        {"verdict": "now", "label": "Replace now", "summary": "x"},
        key="serial:K1",
        send=lambda **kw: got.append(kw["dedup_key"]),
    )
    old, old_text = disks._SEND_NOTIFICATION_HOOK, disks._ALERT_TEXT_HOOK
    try:
        disks.register_notification_hooks(lambda *a, **kw: got.append(kw["dedup_key"]), None)
        disks._alert_smart_failed("sdb", "Model", "SER", "short", 12)
    finally:
        disks.register_notification_hooks(old, old_text)  # both as they were: later tests read the text hook
    prefixes = [p for p, _key in DRIVE_ALERT_KINDS]
    assert [next(p for p in prefixes if k.startswith(p)) for k in got] == [
        "drive_temp_",
        "drive_verdict_",
        "smart_failure_",
    ]


def test_the_switches_save_through_the_notification_settings(client, auth_headers):
    cfg = client.get("/api/notifications/config", headers=auth_headers).json()
    assert cfg["drive_alert_check"] is True
    r = client.post("/api/notifications/config", json={**cfg, "drive_alert_check": False}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["config"]["drive_alert_check"] is False
    assert client.get("/api/notifications/config", headers=auth_headers).json()["drive_alert_check"] is False


def _signed_in(name):
    user = get_user_by_username(name) or create_user(name, name, "GoodPass123!", role_id="share_user")
    token = create_user_session(user["id"], user["username"], ip="192.0.2.31", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}


def test_drive_health_for_me_follows_the_account(client):
    headers = _signed_in("dh_pref")
    r = client.put(
        "/api/auth/me/preferences", json={"drives": {"unit": "f", "technical": True, "range": 30}}, headers=headers
    )
    assert r.status_code == 200, r.text
    assert r.json()["preferences"]["drives"] == {"unit": "f", "technical": True, "range": 30}
    # only the choices the page offers: Today, 30, 90 days and a year (drivecv-d)
    year = client.put("/api/auth/me/preferences", json={"drives": {"range": 365}}, headers=headers)
    assert year.status_code == 200 and year.json()["preferences"]["drives"]["range"] == 365
    bad = client.put("/api/auth/me/preferences", json={"drives": {"range": 180}}, headers=headers)
    assert bad.status_code == 422
    assert client.put("/api/auth/me/preferences", json={"drives": {"unit": "k"}}, headers=headers).status_code == 422
