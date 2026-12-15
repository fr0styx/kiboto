"""The replacement guide's last step done by itself: drives that came in after the guide opened,
with their identity and health, read once and never from a sleeping drive; and a drive alert that
asks for a new drive names the drive whose guide its entry opens."""

import pytest

from backend.hardware import disks, power_state
from backend.services import drive_alerts, drive_check, drive_registry, drive_write_pass
from backend.services import drive_replace_guide as rg


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_registry, "SEEN_FILE", str(tmp_path / "drive_seen.json"))
    monkeypatch.setattr(rg, "_PROBE_FAILED", {})  # no failed probe of another test is remembered
    monkeypatch.setattr(disks, "cached_smart_detail", lambda dev, max_age, **_kw: None)  # nothing read yet
    present = [{"dev": "sda", "serial": "OLD1", "model": "Old 8T"}]
    monkeypatch.setattr(disks, "_discover_disks", lambda: present)
    monkeypatch.setattr(drive_write_pass, "identities", lambda: {"sdf": {"serial": "NEW9", "model": "Fresh 8T"}})
    monkeypatch.setattr(drive_check, "size_bytes", lambda dev, **_kw: 8_000_000_000)
    state = {"probe": power_state.ACTIVE, "reads": []}
    monkeypatch.setattr(power_state, "probe", lambda dev, *a, **_kw: state["probe"])

    def read(dev, wake=False, max_age=0.0, **_kw):
        state["reads"].append((dev, wake, max_age))
        return state.get("detail") or {
            "drive_health": {"verdict": "ok", "label_key": "ok", "score": 98},
            "is_standby": False,
        }

    monkeypatch.setattr(disks, "read_smart_detail", read)
    drive_registry.note_present(present, now=1000.0)
    state["present"] = present
    return state


def _arrive(box):
    box["present"].append({"dev": "sdf"})  # discovery knows no serial: its identity does


def test_only_drives_that_came_in_after_the_guide_opened(box):
    assert rg.arrivals(2000.0) == []  # the old drive was there before
    _arrive(box)
    (new,) = rg.arrivals(2000.0)
    assert new["dev"] == "sdf" and new["serial"] == "NEW9" and new["model"] == "Fresh 8T"
    assert new["size_bytes"] == 8_000_000_000 and new["asleep"] is False
    assert new["health"] == {"verdict": "ok", "label_key": "ok", "score": 98}
    assert box["reads"] == [("sdf", False, rg.ARRIVAL_READ_MAX_AGE)]  # never woken, one reading reused
    assert drive_registry.first_seen("NEW9") is not None and drive_registry.first_seen("nope") is None


@pytest.mark.parametrize("probe", [power_state.STANDBY, power_state.UNKNOWN])
def test_a_sleeping_or_unanswering_new_drive_is_not_read(box, probe):
    box["probe"] = probe
    _arrive(box)
    (new,) = rg.arrivals(2000.0)
    assert new["asleep"] is True and new["health"] is None and box["reads"] == []


def test_a_reading_that_fails_or_finds_it_asleep_says_no_health(box):
    _arrive(box)
    box["detail"] = {"error": "RuntimeError: gone"}
    assert rg.arrivals(2000.0)[0]["health"] is None
    box["detail"] = {"is_standby": True, "drive_health": {"verdict": "unknown"}}
    new = rg.arrivals(2000.0)[0]
    assert new["health"] is None and new["asleep"] is True


def test_the_arrivals_api(box, client, auth_headers):
    _arrive(box)
    got = client.get("/api/drives/arrivals?since=2000", headers=auth_headers)
    assert got.status_code == 200, got.text
    assert [d["serial"] for d in got.json()["drives"]] == ["NEW9"]
    assert client.get("/api/drives/arrivals", headers=auth_headers).status_code == 422


@pytest.fixture
def logged(monkeypatch):
    import backend.state

    entries = []
    monkeypatch.setattr(drive_alerts, "_send", lambda **_kw: None)
    monkeypatch.setattr(backend.state, "add_event", lambda *a, **kw: entries.append(kw.get("details") or a[3]))
    return entries


def test_a_replace_verdict_names_the_drive_whose_guide_its_entry_opens(logged):
    v = {"verdict": "now", "label": "Replace now", "label_key": "now_replace", "summary": "Sectors keep failing"}
    assert drive_alerts.on_verdict("sdb", v, key="serial:DH-G1", now=5_000_000.0) == "alert"
    assert logged[-1]["guide"] == "sdb"
    other = {"verdict": "now", "label": "Needs attention now", "label_key": "now_other", "summary": "Too hot"}
    assert drive_alerts.on_verdict("sdc", other, key="serial:DH-G2", now=5_000_000.0) == "alert"
    assert "guide" not in logged[-1]
