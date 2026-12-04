"""Drive Health's one machine-wide setting: Home (the usual thresholds) or Careful (earlier
warnings). Each threshold is checked both ways: what Home says and what Careful says."""

import pytest

from backend import drive_strictness
from backend.services import drive_alerts
from backend.services import drive_health as dh
from tests.test_drive_health import NOW, RECENT_TEST, ata, history, nvme


def judge(doc, careful, hist=None):
    return dh.assess(dh.read_smartctl(doc), hist or [], RECENT_TEST, now=NOW, careful=careful)


def finding(v, code):
    return next(f for f in v["findings"] if f["code"] == code)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return tmp_path


def test_home_is_the_default_and_careful_is_kept(data_dir):
    assert drive_strictness.mode() == "home" and not drive_strictness.careful()
    assert drive_strictness.set_mode("Careful") == "careful"
    assert drive_strictness.mode() == "careful" and (data_dir / "drive_strictness.json").exists()
    with pytest.raises(ValueError):
        drive_strictness.set_mode("paranoid")
    assert drive_strictness.mode() == "careful"
    (data_dir / "drive_strictness.json").write_text('{"mode": "strange"}')
    assert drive_strictness.mode() == "home"


def test_an_unreadable_file_means_home(data_dir, monkeypatch):
    def broken(*_a, **_k):
        raise OSError("disk went away")

    monkeypatch.setattr(drive_strictness, "read_json", broken)
    assert drive_strictness.mode() == "home"


def test_assess_follows_the_saved_setting(data_dir):
    doc = ata({5: ("Reallocated_Sector_Ct", 3, 100)})
    assert dh.assess(dh.read_smartctl(doc), [], RECENT_TEST, now=NOW)["verdict"] == "watch"
    drive_strictness.set_mode("careful")
    v = dh.assess(dh.read_smartctl(doc), [], RECENT_TEST, now=NOW)
    assert v["verdict"] == "soon" and v["strictness"] == "careful"
    assert dh.assess(None)["strictness"] == "careful"


def test_any_replaced_sector():
    doc = ata({5: ("Reallocated_Sector_Ct", 3, 100)})
    home, careful = judge(doc, False), judge(doc, True)
    assert home["verdict"] == "watch" and finding(home, "reallocated_stable")["key"] == "reallocated_stable"
    f = finding(careful, "reallocated_stable")
    assert careful["verdict"] == "soon" and f["key"] == "reallocated_careful" and f["careful"] is True
    assert f["detail"].startswith("3 sectors were replaced. With careful checks on")
    assert careful["score"] < home["score"]
    # growing ones are already "Replace soon" at home: unchanged
    grew = history(reallocated_sectors=(1, 3))
    assert judge(doc, False, grew)["verdict"] == judge(doc, True, grew)["verdict"] == "soon"


def test_nvme_media_errors():
    doc = nvme(media_errors=2)
    assert judge(doc, False)["verdict"] == "watch"
    v = judge(doc, True)
    assert v["verdict"] == "soon" and v["findings"][0]["key"] == "nvme_media_errors_careful"
    grew = history(nvme_media_errors=(1, 2))
    assert judge(doc, False, grew)["verdict"] == "soon"
    assert judge(doc, True, grew)["verdict"] == "now"


def test_wear_past_80_percent():
    assert judge(nvme(percentage_used=79), True)["verdict"] == "ok"
    assert judge(nvme(percentage_used=85), False)["verdict"] == "watch"
    assert judge(nvme(percentage_used=85), True)["verdict"] == "soon"
    sata = ata({231: ("SSD_Life_Left", 0, 18)}, rpm=0)
    assert judge(sata, False)["verdict"] == "watch" and judge(sata, True)["verdict"] == "soon"


def test_nvme_temperature_warning():
    assert judge(nvme(critical_warning=0x02), False)["verdict"] == "watch"
    assert judge(nvme(critical_warning=0x02), True)["verdict"] == "soon"


def test_what_careful_leaves_alone():
    # unreadable sectors are "Replace soon" from the first one in both; heat limits are the fans'
    pending = ata({197: ("Current_Pending_Sector", 1, 100)})
    assert judge(pending, False)["verdict"] == judge(pending, True)["verdict"] == "soon"
    warm = ata(temp=52)
    assert judge(warm, False)["verdict"] == judge(warm, True)["verdict"] == "watch"
    old_cable = ata({199: ("UDMA_CRC_Error_Count", 5, 200)})
    assert judge(old_cable, False)["verdict"] == judge(old_cable, True)["verdict"] == "ok"


def test_alerts_home_and_careful(data_dir, monkeypatch):
    monkeypatch.setattr("backend.state.add_event", lambda *a, **k: None)
    monkeypatch.setattr("backend.services.notifications.alert_language", lambda: "en")
    sent = []

    def send(**kw):
        sent.append(kw)

    watch = {"verdict": "watch", "label": "Keep an eye on it", "summary": "x", "strictness": "home"}
    assert drive_alerts.on_verdict("sda", watch, key="serial:A", now=NOW, send=send) == "first"
    careful = {**watch, "strictness": "careful"}
    assert drive_alerts.on_verdict("sdb", careful, key="serial:B", now=NOW, send=send) == "alert"
    assert len(sent) == 1
    # "Replace soon" is reminded daily only when careful
    soon = {"verdict": "soon", "label": "Replace soon", "summary": "y", "strictness": "home"}
    assert drive_alerts.on_verdict("sdc", soon, key="serial:C", now=NOW, send=send) == "alert"
    assert drive_alerts.on_verdict("sdc", soon, key="serial:C", now=NOW + 90000, send=send) == ""
    soon_c = {**soon, "strictness": "careful"}
    assert drive_alerts.on_verdict("sdd", soon_c, key="serial:D", now=NOW, send=send) == "alert"
    assert drive_alerts.on_verdict("sdd", soon_c, key="serial:D", now=NOW + 3600, send=send) == ""
    assert drive_alerts.on_verdict("sdd", soon_c, key="serial:D", now=NOW + 90000, send=send) == "reminder"


def test_the_setting_over_the_api(client, auth_headers, data_dir, monkeypatch):
    from backend.api import drives
    from backend.hardware import disks

    forgotten = []
    monkeypatch.setattr(drives, "_discover_disks", lambda: [{"dev": "sda"}, {"dev": "nvme0n1"}])
    monkeypatch.setattr(disks, "forget_smart_detail", forgotten.append)
    r = client.get("/api/drives/strictness", headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"mode": "home"}
    r = client.put("/api/drives/strictness", json={"mode": "careful"}, headers=auth_headers)
    assert r.status_code == 200 and r.json() == {"mode": "careful"}
    assert drive_strictness.mode() == "careful" and forgotten == ["sda", "nvme0n1"]
    assert client.put("/api/drives/strictness", json={"mode": "loud"}, headers=auth_headers).status_code == 422


def test_only_an_admin_scope_may_change_it(client):
    from backend.api import drives

    assert client.get("/api/drives/strictness").status_code in (401, 403)
    assert client.put("/api/drives/strictness", json={"mode": "home"}).status_code in (401, 403)
    scopes = {}
    for route in drives.router.routes:
        if getattr(route, "path", "") == "/drives/strictness":
            for dep in route.dependant.dependencies:
                req = getattr(dep.call, "required_scopes", None)
                if req:
                    scopes[next(iter(route.methods))] = set(req)
    assert scopes["PUT"] == {"storage:admin"}
    assert scopes["GET"] == {"storage:read", "system:view"}
