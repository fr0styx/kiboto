"""The front panel says what Drive Health says (its label words and score, not FAIL/WARN/OK from the
raw SMART health), and the older temperature checks stop at a drive's rated maximum like the new ones."""

import time

import pytest

from backend import drive_health
from backend.hardware import disks
from backend.hardware.smart_engine import SmartEngine
from backend.services import lcd_pil, status_summary
from backend.state import Z_STATE

C = {"crit": "C", "warn": "W", "ok2": "O", "muted": "M"}


@pytest.mark.parametrize(
    "label,score,words,tone",
    [
        ("ok", 96, "Healthy 96", "O"),
        ("watch", 80, "Keep an eye on it 80", "W"),
        ("soon_replace", 45, "Replace soon 45", "W"),
        ("soon_other", 50, "Needs attention 50", "W"),
        ("now_replace", 12, "Replace now 12", "C"),
        ("now_other", 20, "Needs attention now 20", "C"),
        ("unknown", None, "Not read yet", "M"),
        (None, None, "Not read yet", "M"),
        ("bogus", 3, "Not read yet", "M"),
    ],
)
def test_the_panel_uses_the_drive_health_words(label, score, words, tone):
    assert lcd_pil._disk_state({"health_label": label, "health_score": score}, C) == (words, tone)


def test_raw_health_no_longer_decides():
    # the old panel said FAIL here; Drive Health judged the drive healthy
    assert lcd_pil._disk_state({"health": "failing", "risk": "high", "health_label": "ok"}, C)[0] == "Healthy"


def test_a_sleeping_drive_says_asleep_unless_it_needs_attention():
    assert lcd_pil._disk_state({"standby": True, "health_label": "ok", "health_score": 90}, C) == ("Asleep", "M")
    assert lcd_pil._disk_state({"health": "standby", "health_label": "watch"}, C) == ("Asleep", "M")
    assert lcd_pil._disk_state({"standby": True, "health_label": "now_replace", "health_score": 5}, C)[0] == (
        "Replace now 5"
    )


def test_the_bays_page_counts_what_needs_attention(monkeypatch):
    titles = []
    monkeypatch.setattr(lcd_pil, "_section_title", lambda draw, title, badge, color, c, **_kw: titles.append(badge))
    stats = {
        "disks": [
            {"dev": "sda", "name": "sda", "temp": 40, "health_label": "soon_replace", "health_score": 40},
            {"dev": "sdb", "name": "sdb", "temp": 38, "health_label": "watch", "health_score": 80},
            {"dev": "sdc", "name": "sdc", "temp": 35, "health": "crit", "health_label": "ok", "health_score": 99},
        ]
    }
    assert lcd_pil.render_frame(stats, 1).size == (640, 172)
    assert titles == ["1 need attention"]
    titles.clear()
    lcd_pil.render_frame({"disks": [stats["disks"][1]]}, 1)
    assert titles == ["All drives healthy"]


def test_label_key_for_matches_the_verdict():
    assert drive_health.label_key_for("ok", "") == "ok"
    assert drive_health.label_key_for("watch", "replace") == "watch"
    assert drive_health.label_key_for("soon", "replace") == "soon_replace"
    assert drive_health.label_key_for("now", "cooling") == "now_other"
    assert drive_health.label_key_for("unknown", "") == "unknown"


def test_the_drive_record_carries_the_verdict_words(monkeypatch):
    monkeypatch.setattr(
        disks, "_discover_disks", lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdb", "role": "data"}]
    )
    now = time.time()
    monkeypatch.setattr(Z_STATE, "cached_smart_data", {"sda": (34, "ok"), "sdb": (36, "ok")})
    monkeypatch.setattr(Z_STATE, "cached_smart_time", {"sda": now, "sdb": now})
    monkeypatch.setattr(Z_STATE, "disk_risk", {})
    monkeypatch.setattr(Z_STATE.smart, "verdicts", {})
    monkeypatch.setattr(disks, "_VERDICT_ALERT_HOOK", None)
    monkeypatch.setattr(disks, "_note_timeline", lambda dev, result, **_kw: None)
    disks.remember_verdict(
        "sda",
        {
            "verdict": "soon",
            "label_key": "soon_replace",
            "score": 44,
            "findings": [{"severity": "soon", "kind": "replace"}],
        },
    )
    Z_STATE.smart.set_verdict("sdb", {"verdict": "now", "kind": "cooling", "score": 20})  # saved before label_key
    by_dev = {r["dev"]: r for r in disks.read_disk_temps_and_io()}
    assert (by_dev["sda"]["health_label"], by_dev["sda"]["health_score"]) == ("soon_replace", 44)
    assert by_dev["sdb"]["health_label"] == "now_other"
    assert Z_STATE.smart.verdicts["sda"]["label_key"] == "soon_replace"


def test_raw_health_stops_at_the_rated_maximum():
    doc = {"smart_status": {"passed": True}, "temperature": {"current": 52, "op_limit_max": 50}}
    assert SmartEngine.decode_smart_json(doc, False, "sat")[1] == "crit"
    doc["temperature"]["op_limit_max"] = None
    assert SmartEngine.decode_smart_json(doc, False, "sat")[1] != "crit"


def test_too_hot_on_the_overview_uses_the_rated_maximum(monkeypatch):
    monkeypatch.setattr(drive_health, "_RATED", {"sdb": 50})
    monkeypatch.setattr(
        Z_STATE,
        "cached_stats",
        {"disks": [{"dev": "sdb", "name": "sdb", "temp": 51}, {"dev": "sdc", "name": "sdc", "temp": 51}]},
        raising=False,
    )
    hot = status_summary._hot_parts()
    assert hot["drives"] == [{"name": "sdb", "temp": 51}]


def test_cap_to_rated():
    assert drive_health.cap_to_rated(50, 55, 52) == (47, 52)
    assert drive_health.cap_to_rated(50, 55, 70) == (50, 55)
    assert drive_health.cap_to_rated(50, 55, 7) == (50, 55)  # not believed
