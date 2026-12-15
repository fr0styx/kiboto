"""A11-QA-24 (Replace guide arrivals): the page looks for new drives every 15 s. A new drive whose
probe fails (smartctl times out or can't run) is not asked again at every look, and a drive whose
health was read (or failed to read) is not probed again while that reading is kept."""

import pytest

from backend.hardware import disks, power_state
from backend.services import drive_check, drive_registry, drive_write_pass
from backend.services import drive_replace_guide as rg


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(drive_registry, "SEEN_FILE", str(tmp_path / "drive_seen.json"))
    monkeypatch.setattr(rg, "_PROBE_FAILED", {})
    present = [{"dev": "sda", "serial": "OLD1", "model": "Old 8T"}]
    monkeypatch.setattr(disks, "_discover_disks", lambda: present)
    monkeypatch.setattr(drive_write_pass, "identities", lambda: {"sdf": {"serial": "NEW9", "model": "Fresh 8T"}})
    monkeypatch.setattr(drive_check, "size_bytes", lambda dev, **_kw: 8_000_000_000)
    state = {"probe": power_state.UNKNOWN, "probes": 0, "reads": 0, "cached": None, "clock": 100.0}

    def probe(dev, *a, **_kw):
        state["probes"] += 1
        return state["probe"]

    def read(dev, wake=False, max_age=0.0, **_kw):
        state["reads"] += 1
        state["cached"] = {"error": "RuntimeError: no answer"}
        return state["cached"]

    monkeypatch.setattr(power_state, "probe", probe)
    monkeypatch.setattr(disks, "read_smart_detail", read)
    monkeypatch.setattr(disks, "cached_smart_detail", lambda dev, max_age, **_kw: state["cached"])
    monkeypatch.setattr(rg.time, "monotonic", lambda: state["clock"])
    drive_registry.note_present(present, now=1000.0)
    present.append({"dev": "sdf"})
    return state


def test_a_failed_probe_is_not_repeated_at_every_look(box):
    for _ in range(4):  # a minute of looks
        (new,) = rg.arrivals(2000.0)
        assert new["asleep"] is True and new["health"] is None
        box["clock"] += 15
    assert box["probes"] == 1
    box["clock"] += rg.ARRIVAL_PROBE_RETRY_S
    rg.arrivals(2000.0)
    assert box["probes"] == 2  # asked again after a while


def test_a_failed_reading_is_kept_and_the_drive_not_probed_again(box):
    box["probe"] = power_state.ACTIVE
    for _ in range(4):
        (new,) = rg.arrivals(2000.0)
        assert new["health"] is None
    assert (box["probes"], box["reads"]) == (1, 1)
