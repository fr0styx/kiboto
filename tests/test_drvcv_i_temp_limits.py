"""drvcv-i: Drive Health's temperature limits per kind of drive (hard drives, SATA SSDs, NVMe), each
a Warning and a Too hot level kept on the server and used by the verdicts, the alerts and the fans;
the defaults are the values used before. Also the monthly report's example (read-only)."""

import json
import os

import pytest

from backend import config, drive_health, drive_temp_limits


@pytest.fixture
def store(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    drive_temp_limits._SEEN.update(key=None, limits={})
    return tmp_path


def test_the_defaults_are_todays_values_and_an_ssd_starts_with_the_hard_drives_pair(store):
    hdd = drive_health.usual_limits("hdd")
    assert drive_health.usual_limits(False) == hdd
    assert drive_health.usual_limits("ssd") == hdd
    nvme = drive_health.usual_limits("nvme")
    assert drive_health.usual_limits(True) == nvme
    assert nvme == (int(config.SETTINGS.nvme_warn_temp), int(config.SETTINGS.nvme_critical_temp))
    assert drive_health.usual_limits("tape") == hdd  # anything else is judged as a hard drive


def test_a_saved_pair_is_used_per_kind_and_forgetting_it_goes_back(store):
    before = drive_health.usual_limits("hdd")
    drive_temp_limits.save("ssd", 60, 70)
    assert drive_health.usual_limits("ssd") == (60, 70)
    assert drive_health.usual_limits("hdd") == before
    assert json.loads((store / "drive_temp_limits.json").read_text()) == {"ssd": [60, 70]}
    drive_temp_limits.save("nvme", 72, 85)
    assert drive_temp_limits.saved() == {"ssd": (60, 70), "nvme": (72, 85)}
    assert drive_temp_limits.forget("ssd") == {"nvme": (72, 85)}
    assert drive_health.usual_limits("ssd") == before
    drive_temp_limits.forget("ssd")  # twice is fine


@pytest.mark.parametrize(
    ("kind", "warn", "hot"),
    [
        ("hdd", 50, 66),  # above the hard drives' top: the fans would wait too long
        ("ssd", 60, 81),
        ("nvme", 70, 91),
        ("hdd", 29, 40),  # a warning below 30 °C
        ("hdd", 55, 55),  # too hot not above the warning
        ("hdd", 55.5, 60),
        ("hdd", True, 60),
        ("hdd", "50", 60),
        ("floppy", 50, 60),
    ],
)
def test_out_of_bounds_is_refused(store, kind, warn, hot):
    with pytest.raises(ValueError):
        drive_temp_limits.save(kind, warn, hot)
    assert not os.path.exists(store / "drive_temp_limits.json")


def test_a_damaged_or_hand_edited_file_is_ignored_per_kind(store):
    (store / "drive_temp_limits.json").write_text(json.dumps({"hdd": [50, 99], "ssd": [60, 70], "x": [1, 2]}))
    assert drive_temp_limits.saved() == {"ssd": (60, 70)}
    (store / "drive_temp_limits.json").write_text("{not json")
    assert drive_temp_limits.saved() == {}
    (store / "drive_temp_limits.json").write_text("[1, 2]")
    assert drive_temp_limits.saved() == {}


def test_the_kind_of_a_drive_comes_from_its_last_reading(store):
    assert drive_health.kind_of("sdc", False) == "hdd"  # not read yet
    drive_health.note_kind("sdc", False, 0)
    drive_health.note_kind("sda", False, 7200)
    drive_health.note_kind("", False, 0)
    assert [drive_health.kind_of("sdc", False), drive_health.kind_of("sda", False)] == ["ssd", "hdd"]
    assert drive_health.kind_of("nvme0n1", True) == "nvme"
    assert drive_health.kind_from(False, None) == "hdd"
    assert drive_health.kind_from(False, False) == "hdd"
    assert drive_health.kind_from("nvme", 0) == "nvme"


def test_the_verdict_alerts_and_fans_use_the_ssd_pair(store):
    drive_temp_limits.save("ssd", 60, 70)
    drive_health.note_kind("sdc", False, 0)
    assert drive_health.critical_for("sdc", False) == 70  # the fans
    assert drive_health.temp_limits({"rotation_rpm": 0}, False) == (60, 70)  # the verdict
    assert drive_health.temp_limits({"rotation_rpm": 0, "temp_limit": 45}, False) == (45, 55)  # its own limit
    assert drive_health.temp_limits({"rotation_rpm": 0, "temp_rated_max": 65}, False) == (60, 65)
    assert drive_health.critical_for("sda", False) == drive_health.usual_limits("hdd")[1]


def test_the_smart_engine_judges_an_ssd_on_its_pair(store):
    from backend.hardware import smart_engine

    drive_temp_limits.save("ssd", 61, 71)
    assert smart_engine.SmartTelemetryEngine._temp_limits({"rotation_rate": 0}, False) == (61, 71)
    assert smart_engine.SmartTelemetryEngine._temp_limits({"rotation_rate": 7200}, False) == drive_health.usual_limits(
        "hdd"
    )


def _as(monkeypatch, scopes):
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_ana", "username": "ana", "role_id": "viewer", "scopes": scopes},
    )
    return {"Authorization": "Bearer x"}


def test_the_routes(client, auth_headers, store, monkeypatch):
    monkeypatch.setattr("backend.api.drives._disks", lambda: [])
    view = client.get("/api/drives/temp-limits", headers=auth_headers).json()
    assert set(view["limits"]) == {"hdd", "ssd", "nvme"} and view["saved"] == []
    assert view["hot_max"] == {"hdd": 65, "ssd": 80, "nvme": 90}
    assert view["usual"]["ssd"] == view["usual"]["hdd"]
    res = client.put("/api/drives/temp-limits", headers=auth_headers, json={"kind": "ssd", "warn": 60, "hot": 70})
    assert res.status_code == 200 and res.json()["limits"]["ssd"] == [60, 70] and res.json()["saved"] == ["ssd"]
    bad = client.put("/api/drives/temp-limits", headers=auth_headers, json={"kind": "hdd", "warn": 50, "hot": 70})
    assert bad.status_code == 400 and "65" in bad.json()["detail"]
    assert (
        client.put(
            "/api/drives/temp-limits", headers=auth_headers, json={"kind": "x", "warn": 50, "hot": 60}
        ).status_code
        == 422
    )
    back = client.put("/api/drives/temp-limits", headers=auth_headers, json={"kind": "ssd", "warn": None, "hot": None})
    assert back.json()["saved"] == [] and back.json()["limits"]["ssd"] == view["usual"]["ssd"]
    # a viewer reads them and may not change them
    h = _as(monkeypatch, ["storage:read", "system:view"])
    assert client.get("/api/drives/temp-limits", headers=h).status_code == 200
    assert (
        client.put("/api/drives/temp-limits", headers=h, json={"kind": "ssd", "warn": 60, "hot": 70}).status_code == 403
    )
    assert drive_temp_limits.saved() == {}


def test_the_report_example_is_read_only_and_for_who_may_turn_it_on(client, auth_headers, monkeypatch):
    sent = []
    monkeypatch.setattr(
        "backend.services.drive_digest.report", lambda: ("Monthly drive report", "All drives look fine.")
    )
    monkeypatch.setattr("backend.services.drive_digest.send_monthly_if_due", lambda *a, **k: sent.append(1))
    res = client.get("/api/drives/report-example", headers=auth_headers)
    assert res.json() == {"title": "Monthly drive report", "message": "All drives look fine."} and sent == []
    h = _as(monkeypatch, ["storage:read", "system:view"])
    assert client.get("/api/drives/report-example", headers=h).status_code == 403
