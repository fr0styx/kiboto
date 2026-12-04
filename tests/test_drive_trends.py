"""Drive Health trend warnings (backend/drive_trends.py): what is getting worse in the stored
history, in one plain line, lowering the score and raising the risk; never a failure date.

The histories are synthetic: one sample every 6 hours (the bucket Drive Health reads), so a
counter's rises are as the collector would have stored them."""

import json
import pathlib
import re

from backend import drive_trends as tr
from backend.services import drive_health as dh
from tests.test_drive_health import NOW, ata
from tests.test_drive_health_i18n import fill

DAY = 86400
STEP = 6 * 3600


def samples(days=30, **cols):
    """`days` of samples ending at NOW; each column is a function of the sample's age in days."""
    out = []
    t = NOW - days * DAY
    while t <= NOW:
        age = (NOW - t) / DAY
        row = {"ts": t, "temp": 35.0}
        for k, fn in cols.items():
            row[k] = fn(age)
        out.append(row)
        t += STEP
    return out


def steady(v):
    return lambda age: v


def keys(found):
    return [r["key"] for r in found]


def test_a_steady_counter_says_nothing():
    hist = samples(pending_sectors=steady(8), reallocated_sectors=steady(3), crc_errors=steady(40))
    assert tr.trends(hist, NOW) == []
    assert tr.trends(hist, NOW, careful=True) == []


def test_a_growing_counter_is_one_line_with_points():
    # 0 for weeks, then 4, 10 and 24 within the last week
    def pending(age):
        return 0 if age > 6 else 4 if age > 4 else 10 if age > 2 else 24

    found = tr.trends(samples(pending_sectors=pending), NOW)
    assert keys(found) == ["trend_pending"]
    r = found[0]
    assert r["text"] == "Sectors waiting to be replaced grew from 0 to 24 this week"
    assert r["text_key"] == "dh.tr.pending.week" and r["params"] == {"from": 0, "to": 24}
    assert r["points"] == 10 and r["kind"] == "growing"
    assert not re.search(r"\b(19|20)\d\d\b|fail(s|ure)? (by|on|in)", r["text"])  # no failure date


def test_growth_before_this_week_is_said_over_the_window():
    def realloc(age):
        return 2 if age > 20 else 5 if age > 12 else 9

    r = tr.trends(samples(reallocated_sectors=realloc), NOW)[0]
    assert r["text"] == "Replaced sectors grew from 2 to 9 in the last 30 days"
    assert r["params"] == {"from": 2, "to": 9, "days": 30}


def test_a_one_off_jump_counts_only_when_careful():
    hist = samples(crc_errors=lambda age: 3 if age > 10 else 4)
    assert tr.trends(hist, NOW) == []
    r = tr.trends(hist, NOW, careful=True)[0]
    assert r["key"] == "trend_crc" and r["kind"] == "jump" and r["points"] == 2
    assert r["text"] == "Cable transfer errors grew from 3 to 4 in the last 30 days"


def test_nothing_before_a_week_of_records():
    def pending(age):
        return 0 if age > 3 else 2 if age > 1 else 6

    assert tr.trends(samples(days=5, pending_sectors=pending), NOW) == []
    assert tr.trends(samples(days=8, pending_sectors=pending), NOW)


def test_rises_older_than_the_window_do_not_count():
    hist = samples(days=45, nvme_media_errors=lambda age: 0 if age > 40 else 1 if age > 35 else 2)
    assert tr.trends(hist, NOW, careful=True) == []


def test_columns_older_rows_lack_start_at_their_first_value():
    # rows before the column existed are None: not a rise from 0
    def entries(age):
        return None if age > 15 else 1200 if age > 3 else 1210

    hist = samples(nvme_err_entries=entries)
    assert tr.trends(hist, NOW) == []  # the error log's own count is for Careful only
    r = tr.trends(hist, NOW, careful=True)[0]
    assert r["key"] == "trend_errlog" and r["params"]["from"] == 1200


def test_a_warmer_week():
    hist = samples(days=30)
    for row in hist:
        row["temp"] = 34.0 if NOW - row["ts"] > 7 * DAY else 40.0
    r = tr.trends(hist, NOW)[0]
    assert r["key"] == "trend_temp" and r["params"] == {"d": "6", "from": "34", "to": "40"}
    assert r["text"] == "It runs 6 °C warmer this week than before (34 → 40 °C on average)"
    for row in hist:  # 4 °C: only Careful says so
        row["temp"] = 34.0 if NOW - row["ts"] > 7 * DAY else 38.0
    assert tr.trends(hist, NOW) == [] and keys(tr.trends(hist, NOW, careful=True)) == ["trend_temp"]
    assert tr.temp_trend(samples(days=10), NOW, False) is None  # too little before the week


def test_an_ssd_that_wears_fast():
    hist = samples(nvme_pct_used=lambda age: 40 + round((30 - age) / 10))  # 40 -> 43 in 30 days
    r = tr.trends(hist, NOW)[0]
    assert r["key"] == "trend_wear" and r["params"] == {"from": 40, "to": 43, "days": 30}
    slow = samples(nvme_pct_used=lambda age: 40 if age > 15 else 42)
    assert tr.trends(slow, NOW) == [] and tr.trends(slow, NOW, careful=True)
    assert tr.wear_trend(samples(nvme_pct_used=steady(0)), NOW, True) is None


def test_every_trend_line_reads_the_same_as_its_english_message():
    en = {}
    path = pathlib.Path(__file__).resolve().parent.parent / "frontend" / "src" / "locales" / "en.js"
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r'\s*"(dh\.tr\.[\w.]+)":\s*(".*"),?\s*$', line)
        if m:
            en[m.group(1)] = json.loads(m.group(2))
    seen = set()
    shapes = (
        lambda age: 0 if age > 6 else 2 if age > 3 else 5,
        lambda age: 1 if age > 20 else 2 if age > 12 else 3,
    )
    for col in tr.TRACKED:
        for shape in shapes:
            r = tr.counter_trend(samples(**{col: shape}), col, NOW, True)
            assert fill(en[r["text_key"]], r["params"]) == r["text"], r["text_key"]
            seen.add(r["text_key"])
    hot = samples()
    for row in hot:
        row["temp"] = 30.0 if NOW - row["ts"] > 7 * DAY else 37.5
    worn = samples(nvme_pct_used=lambda age: 10 if age > 20 else 15)
    for r in tr.trends(hot, NOW) + tr.trends(worn, NOW):
        assert fill(en[r["text_key"]], r["params"]) == r["text"], r["text_key"]
        seen.add(r["text_key"])
    assert seen == set(en), set(en) ^ seen


def test_trends_lower_the_score_and_stay_after_acknowledging():
    from backend import drive_acks

    hist = samples(crc_errors=lambda age: 0 if age > 9 else 3 if age > 5 else 6)
    readings = dh.read_smartctl(ata({199: ("UDMA_CRC_Error_Count", 6, 200)}))
    v = dh.assess(readings, hist, [{"ts": NOW - DAY}], now=NOW, careful=False)
    assert keys(v["trends"]) == ["trend_crc"] and v["strictness"] == "home"
    assert any(r["key"] == "trend_crc" and r["points"] == 5 for r in v["score_reasons"])
    before = v["score"]
    # set aside the cable finding: the score is worked out again, the trend still counts
    again = dh.summarize(
        [{**f, "severity": "ok", "acknowledged": {"severity": f["severity"]}} for f in v["findings"]], v["trends"]
    )
    assert any(r["key"] == "trend_crc" for r in again["score_reasons"])
    assert again["score"] >= before
    assert drive_acks.apply_acks(v, "NOSUCH") is v  # nothing acknowledged: unchanged


def test_a_growing_failure_count_raises_the_risk_a_step():
    risk = {"band": "raised", "times": 3.0, "reasons": [{"key": "reallocated", "points": 0}], "source": "x"}
    grow = tr.trends(samples(reallocated_sectors=lambda age: 4 if age > 6 else 6 if age > 3 else 9), NOW)
    out = tr.raise_risk(risk, grow)
    assert out["band"] == "high" and out["times"] == 3.0 and out["growing"] is True
    assert out["reasons"][0]["text_key"] == "dh.tr.reallocated.week" and out["reasons"][0]["points"] == 0
    # cable errors are not the drive failing: no change
    cable = tr.trends(samples(crc_errors=lambda age: 0 if age > 6 else 2 if age > 3 else 5), NOW)
    assert tr.raise_risk(risk, cable) is risk
    assert tr.raise_risk(None, grow) is None
    assert tr.raise_risk({**risk, "band": "very_high"}, grow)["band"] == "very_high"


def test_the_drive_record_carries_the_raised_risk():
    from backend import drive_record

    readings = dh.read_smartctl(ata({5: ("Reallocated_Sector_Ct", 9, 100)}))
    grow = tr.trends(samples(reallocated_sectors=lambda age: 4 if age > 6 else 6 if age > 3 else 9), NOW)
    plain = drive_record.extras(readings, [], "Example HDD 8TB", (), now=NOW)
    raised = drive_record.extras(readings, [], "Example HDD 8TB", (), now=NOW, trends=grow)
    assert plain["risk"]["band"] == "raised" and raised["risk"]["band"] == "high"
