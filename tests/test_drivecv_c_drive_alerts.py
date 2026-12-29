"""Drive Health's two more alert kinds (drivecv-c): an SSD with less than 10 % of its life left
(from the wear its verdict already carries, once per crossing) and a drive that goes missing or a
new one that appears (from the drive list the health loop keeps; a sleeping drive is listed, so it
is never missing). Each has its switch under "All drive alerts"; nothing here reads a drive."""

import pytest

from backend import drive_health
from backend.hardware import disks
from backend.hardware.pal.base import PoolMember, StoragePool
from backend.services import drive_alerts, notifications, pool_alerts, scheduler
from backend.services.notifications import drive_alert_off, load_notification_config, save_notification_config


@pytest.fixture(autouse=True)
def _fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_alerts, "_state_file", lambda: str(tmp_path / "drive_alerts.json"))
    monkeypatch.setattr(notifications, "_alert_history", {})
    monkeypatch.setattr(notifications, "NOTIFICATIONS_FILE", str(tmp_path / "notifications.json"))
    # no test reaches the real drives or pools
    monkeypatch.setattr(disks, "_discover_disks", lambda: [])
    monkeypatch.setattr(pool_alerts, "current", lambda *a, **_kw: [])


def _nvme(used):
    doc = {"device": {"protocol": "NVMe"}, "nvme_smart_health_information_log": {"percentage_used": used}}
    return drive_health.assess(drive_health.read_smartctl(doc), [], [], careful=False)


def _sata(left):
    readings = {
        "protocol": "ata",
        "rotation_rpm": 0,
        "attributes": {231: {"name": "SSD_Life_Left", "value": left, "raw": left}},
        "self_tests": [],
        "failing_attributes": [],
    }
    return drive_health.assess(readings, [], [], careful=False)


# --- an SSD with less than 10 % life left ------------------------------------------------------


def test_life_left_comes_from_the_wear_the_verdict_carries():
    assert drive_alerts.life_left(_nvme(93)) == 7
    assert drive_alerts.life_left(_nvme(130)) == 0  # past its rated life
    assert drive_alerts.life_left(_sata(8)) == 8
    # no wear finding: a young SSD, a hard drive, a drive judged on a reading without its wear
    assert drive_alerts.life_left(_nvme(20)) is None
    assert drive_alerts.life_left({"findings": []}) is None


def test_the_wear_alert_comes_once_per_crossing():
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    assert drive_alerts.on_wear("nvme0n1", _nvme(90), key="serial:N1", now=1.0, send=send) == ""  # 10 % left: not under
    assert drive_alerts.on_wear("nvme0n1", _nvme(91), key="serial:N1", now=2.0, send=send) == "alert"
    assert drive_alerts.on_wear("nvme0n1", _nvme(93), key="serial:N1", now=3.0, send=send) == ""  # not every check
    assert drive_alerts.on_wear("nvme0n1", _nvme(89), key="serial:N1", now=4.0, send=send) == ""  # 11 %: too near
    assert len(sent) == 1
    assert sent[0]["title"] == "Drive nvme0n1 has 9 % of its life left"
    assert sent[0]["dedup_key"] == "drive_life_serial:N1" and sent[0]["event_type"] == "smart"
    assert sent[0]["text"]["title_key"] == "alert.drive_life.title" and sent[0]["text"]["params"]["left"] == 9
    # a figure well back above the line (a new reading of the same drive) lets the next crossing tell again
    assert drive_alerts.on_wear("nvme0n1", _nvme(88), key="serial:N1", now=5.0, send=send) == "rearmed"
    assert drive_alerts.on_wear("nvme0n1", _nvme(95), key="serial:N1", now=6.0, send=send) == "alert"
    assert len(sent) == 2
    # another drive has its own crossing
    assert drive_alerts.on_wear("sdb", _sata(6), key="serial:S2", now=7.0, send=send) == "alert"


def test_a_verdict_judged_is_checked_for_wear_too(monkeypatch):
    got = []
    monkeypatch.setattr(drive_alerts, "_send", lambda **kw: got.append(kw["dedup_key"]))
    monkeypatch.setattr(drive_alerts, "on_verdict", lambda *a, **_kw: "")
    drive_alerts._dispatch_drive_verdict("nvme1n1", _nvme(97), key="serial:N9")
    assert got == ["drive_life_serial:N9"]
    # a wear check that cannot keep its state leaves the verdict alert as it was
    monkeypatch.setattr(drive_alerts, "on_wear", lambda *a, **_kw: (_ for _ in ()).throw(OSError("read-only")))
    monkeypatch.setattr(drive_alerts, "on_verdict", lambda *a, **_kw: "alert")
    assert drive_alerts._dispatch_drive_verdict("nvme1n1", _nvme(97), key="serial:N9") == "alert"


# --- a drive that goes missing, or a new one --------------------------------------------------


def _d(dev, serial=""):
    return {"dev": dev, "serial": serial}


def test_the_first_look_only_learns_the_drives():
    sent = []
    got = drive_alerts.check_drive_list(now=0.0, send=lambda **kw: sent.append(kw), drives=[_d("sda", "A1")])
    assert got == {"gone": [], "new": []} and sent == []


def test_a_drive_gone_is_told_once_after_two_looks_and_again_after_it_came_back():
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    both = [_d("sda", "A1"), _d("sdb", "B2")]
    drive_alerts.check_drive_list(now=0.0, send=send, drives=both)
    # a link reset that is back by the next look is no alert
    assert drive_alerts.check_drive_list(now=60.0, send=send, drives=[_d("sda", "A1")])["gone"] == []
    assert drive_alerts.check_drive_list(now=120.0, send=send, drives=both)["gone"] == []
    assert drive_alerts.check_drive_list(now=180.0, send=send, drives=[_d("sda", "A1")])["gone"] == []
    assert drive_alerts.check_drive_list(now=270.0, send=send, drives=[_d("sda", "A1")])["gone"] == ["serial:B2"]
    assert drive_alerts.check_drive_list(now=330.0, send=send, drives=[_d("sda", "A1")])["gone"] == []  # once
    assert len(sent) == 1
    assert sent[0]["title"] == "Drive sdb is missing"
    assert sent[0]["message"] == "It is no longer listed. Check its cable and power."
    assert sent[0]["dedup_key"].startswith("drive_list_serial:B2_gone_") and sent[0]["level"] == "warning"
    # back (under another name after a restart), then gone again: told again
    assert drive_alerts.check_drive_list(now=400.0, send=send, drives=[_d("sda", "A1"), _d("sdc", "B2")]) == {
        "gone": [],
        "new": [],
    }
    drive_alerts.check_drive_list(now=500.0, send=send, drives=[_d("sda", "A1")])
    assert drive_alerts.check_drive_list(now=600.0, send=send, drives=[_d("sda", "A1")])["gone"] == ["serial:B2"]
    assert sent[-1]["title"] == "Drive sdc is missing"


def test_a_sleeping_drive_is_never_missing():
    """Discovery lists a sleeping drive like an awake one; one that hides its serial while asleep
    is the known drive at its name, neither missing nor new."""
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    drive_alerts.check_drive_list(now=0.0, send=send, drives=[_d("sda", "A1"), _d("sdb", "B2")])
    asleep = [_d("sda", "A1"), _d("sdb", "")]
    for now in (100.0, 200.0, 300.0):
        assert drive_alerts.check_drive_list(now=now, send=send, drives=asleep) == {"gone": [], "new": []}
    assert sent == []


def test_the_list_is_read_from_discovery_without_usb_drives_or_a_serial_hidden_in_standby(monkeypatch):
    from backend.state import Z_STATE

    Z_STATE.cached_smart_data["sdb"] = (None, "standby")  # asleep: discovery still lists it
    listed = [
        {"dev": "sda", "serial": "A1", "transport": "sata"},
        {"dev": "sdb", "serial": "Hidden while in standby", "transport": "sata"},
        {"dev": "sdc", "serial": "U3", "transport": "usb"},
        {"dev": "sda1", "serial": "A1"},
        {"dev": "nvme0n1", "serial": "N1", "transport": "nvme"},
    ]
    monkeypatch.setattr(disks, "_discover_disks", lambda: listed)
    assert disks.drive_list() == [_d("sda", "A1"), _d("sdb", ""), _d("nvme0n1", "N1")]
    drive_alerts.check_drive_list(now=0.0, send=lambda **kw: None)
    assert drive_alerts.check_drive_list(now=200.0, send=lambda **kw: None) == {"gone": [], "new": []}


def test_an_unreadable_list_says_nothing():
    sent = []
    drive_alerts.check_drive_list(now=0.0, send=lambda **kw: sent.append(kw), drives=[_d("sda", "A1")])
    for now in (100.0, 200.0):
        assert drive_alerts.check_drive_list(now=now, send=lambda **kw: sent.append(kw), drives=[]) == {
            "gone": [],
            "new": [],
        }
    assert sent == []


def test_a_new_drive_is_told_once():
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    drive_alerts.check_drive_list(now=0.0, send=send, drives=[_d("sda", "A1")])
    two = [_d("sda", "A1"), _d("sdd", "D4")]
    assert drive_alerts.check_drive_list(now=60.0, send=send, drives=two)["new"] == ["serial:D4"]
    assert drive_alerts.check_drive_list(now=120.0, send=send, drives=two)["new"] == []
    assert [(s["title"], s["level"], s["dedup_key"]) for s in sent] == [
        ("A new drive appeared: sdd", "info", "drive_list_serial:D4_new")
    ]
    assert sent[0]["text"]["title_key"] == "alert.drive_new.title"


def test_a_drive_first_seen_without_a_serial_keeps_its_place_when_one_shows():
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    drive_alerts.check_drive_list(now=0.0, send=send, drives=[_d("vda")])
    got = [drive_alerts.check_drive_list(now=t, send=send, drives=[_d("vda", "V1")]) for t in (100.0, 200.0, 300.0)]
    assert got == [{"gone": [], "new": []}] * 3 and sent == []


def test_a_drive_its_pool_already_alerts_about_says_so():
    """The pool's own missing-disk alert stays the storage alert: the drive's says the pool tells."""
    pool = StoragePool(
        id="tank",
        name="tank",
        pool_type="zfs_pool",
        fs_type="zfs",
        members=[PoolMember(name="disk2", device="", id="B2", status="DISK_NP_MISSING")],
    )
    items = pool_alerts.problems([pool])
    assert [(i["kind"], i["pool"], i["serial"]) for i in items if i["kind"] == "disk_disabled"] == [
        ("disk_disabled", "tank", "B2")
    ]
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    drive_alerts.check_drive_list(now=0.0, send=send, drives=[_d("sda", "A1"), _d("sdb", "B2")])
    drive_alerts.check_drive_list(now=60.0, send=send, drives=[_d("sda", "A1")], pool_items=items)
    drive_alerts.check_drive_list(now=160.0, send=send, drives=[_d("sda", "A1")], pool_items=items)
    assert [s["message"] for s in sent] == ["It is no longer listed. Storage pool tank has its own alert about it."]
    assert sent[0]["text"]["msg_key"] == "alert.drive_gone.pool" and sent[0]["text"]["params"]["pool"] == "tank"


def test_the_pools_are_read_for_a_missing_drive_by_its_name(monkeypatch):
    item = {"kind": "disk_disabled", "pool": "array", "device": "/dev/sdb", "serial": ""}
    monkeypatch.setattr(pool_alerts, "current", lambda *a, **_kw: [item])
    sent = []
    send = lambda **kw: sent.append(kw)  # noqa: E731
    drive_alerts.check_drive_list(now=0.0, send=send, drives=[_d("sda", "A1"), _d("sdb", "B2")])
    drive_alerts.check_drive_list(now=60.0, send=send, drives=[_d("sda", "A1")])
    drive_alerts.check_drive_list(now=160.0, send=send, drives=[_d("sda", "A1")])
    assert sent[0]["text"]["params"] == {"dev": "sdb", "pool": "array", "serial": "B2"}

    def unreadable(*_a, **_kw):
        raise OSError("zpool")

    monkeypatch.setattr(pool_alerts, "current", unreadable)
    drive_alerts.check_drive_list(now=200.0, send=send, drives=[_d("sda", "A1"), _d("sdb", "B2")])
    drive_alerts.check_drive_list(now=300.0, send=send, drives=[_d("sda", "A1")])
    drive_alerts.check_drive_list(now=400.0, send=send, drives=[_d("sda", "A1")])
    assert sent[-1]["text"]["msg_key"] == "alert.drive_gone.msg"


def test_the_scheduler_looks_at_the_drive_list_each_minute(monkeypatch):
    looked = []
    monkeypatch.setattr(drive_alerts, "check_warranties", lambda now: [])
    monkeypatch.setattr("backend.services.drive_digest.send_monthly_if_due", lambda now: None)
    monkeypatch.setattr("backend.services.spare_copy.tick", lambda now: None)
    monkeypatch.setattr(drive_alerts, "check_drive_list", lambda now: looked.append(now))
    scheduler._run_drive_notes(60.0)
    assert looked == [60.0]

    def broken(now):
        raise OSError("state")

    monkeypatch.setattr(drive_alerts, "check_drive_list", broken)
    scheduler._run_drive_notes(120.0)  # said in the log; the rest of the minute goes on


# --- their switches ----------------------------------------------------------------------------


def test_the_wear_kind_is_on_and_the_drive_list_kind_off_until_turned_on():
    cfg = load_notification_config()
    assert (cfg["drive_alert_life"], cfg["drive_alert_list"]) == (True, False)
    assert drive_alert_off(cfg, "drive_life_serial:N1") == ""
    assert drive_alert_off(cfg, "drive_list_serial:B2_new") == "drive_alert_list_disabled"
    assert drive_alert_off({}, "drive_list_serial:B2_new") == "drive_alert_list_disabled"  # an older file


@pytest.mark.parametrize(
    ("key", "dedup"), [("drive_alert_life", "drive_life_serial:N1"), ("drive_alert_list", "drive_list_dev:sdb_new")]
)
def test_each_new_kind_has_its_switch(key, dedup):
    save_notification_config({key: True})
    on = notifications.send_notification("t", "m", level="warning", event_type="smart", dedup_key=dedup)
    assert on["reason"] == "disabled"  # it goes on; no channel is set up here
    save_notification_config({key: False})
    off = notifications.send_notification("t", "m", level="warning", event_type="smart", dedup_key=dedup + "_2")
    assert off == {"dispatched": False, "reason": f"{key}_disabled"}
    save_notification_config({key: True, "notify_on_smart": False})
    assert drive_alert_off(load_notification_config(), dedup) == "smart_disabled"


def test_the_switches_save_through_the_notification_settings(client, auth_headers):
    cfg = client.get("/api/notifications/config", headers=auth_headers).json()
    assert (cfg["drive_alert_life"], cfg["drive_alert_list"]) == (True, False)
    r = client.post("/api/notifications/config", json={**cfg, "drive_alert_list": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert client.get("/api/notifications/config", headers=auth_headers).json()["drive_alert_list"] is True
