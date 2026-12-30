"""Drive Health rebuild, backend: the 0-100 score, fleet risk, model notes, signals beyond
S.M.A.R.T., SSD forecasts, warranty, the timeline, one temperature limit, the retired velocity
estimate, the weekly self-test day and the monthly drive report."""

import datetime as dt
import json
import time

import pytest

from backend import drive_health, drive_models, drive_notes, drive_prediction, drive_risk, drive_timeline
from backend.hardware import drive_signals
from backend.state import Z_STATE

DAY = 86400
NOW = 1_800_000_000.0


def _ata(**raws):
    """smartctl JSON of a SATA hard drive with these raw counters (by attribute id)."""
    table = [{"id": int(aid[1:]), "name": aid, "value": 100, "raw": {"value": v}} for aid, v in raws.items()]
    return {
        "device": {"protocol": "ATA"},
        "model_name": "WDC  WUH721816ALE6L4",
        "serial_number": "SER-1",
        "smart_status": {"passed": True},
        "temperature": {"current": 35},
        "power_on_time": {"hours": 1000},
        "rotation_rate": 7200,
        "ata_smart_attributes": {"table": table},
    }


def _finding(severity, key="k", **extra):
    return {"code": key, "key": key, "severity": severity, "kind": "replace", "title": key, "params": {}, **extra}


# --- score ----------------------------------------------------------------------------------------
class TestScore:
    def test_a_healthy_drive_with_nothing_to_say_is_100(self):
        assert drive_health.score_for([], "ok") == {"score": 100, "score_reasons": []}

    def test_small_notes_take_a_little_off(self):
        got = drive_health.score_for([_finding("ok", "no_recent_test")], "ok")
        assert got["score"] == 98
        assert got["score_reasons"] == [
            {
                "key": "no_recent_test",
                "points": 2,
                "text": "no_recent_test",
                "text_key": "dh.f.no_recent_test.title",  # gitleaks:allow
                "params": {},
            }
        ]

    @pytest.mark.parametrize(("verdict", "top"), [("watch", 85), ("soon", 60), ("now", 30)])
    def test_one_finding_lands_on_the_top_of_its_band(self, verdict, top):
        got = drive_health.score_for([_finding(verdict)], verdict)
        assert got["score"] == top and [r["key"] for r in got["score_reasons"]] == ["k"]

    def test_the_verdict_keeps_the_score_in_its_band_and_says_so(self):
        got = drive_health.score_for([_finding("soon", "a"), _finding("ok", "b")], "now")  # e.g. after acks
        assert got["score"] == 30
        cap = got["score_reasons"][-1]
        assert cap["key"] == "verdict" and cap["text_key"] == "dh.score.cap" and cap["params"]["max"] == 30
        assert sum(r["points"] for r in got["score_reasons"]) == 100 - 30
        assert drive_health.score_for([_finding("now")] * 3, "now")["score"] == 0

    def test_an_acknowledged_finding_still_costs_a_little(self):
        f = _finding("ok", acknowledged={"at": 1, "severity": "watch"})
        assert drive_health.score_for([f], "ok")["score"] == 97

    def test_assess_and_acks_carry_the_score(self):
        r = drive_health.read_smartctl(_ata(a5=8))
        result = drive_health.assess(r, [], [{"ts": NOW}], now=NOW)
        assert result["verdict"] == "watch" and result["score"] == 85
        assert drive_health.assess(None)["score"] is None


# --- risk -----------------------------------------------------------------------------------------
class TestRisk:
    def test_clean_counters_are_typical(self):
        risk = drive_risk.risk_for(drive_health.read_smartctl(_ata(a5=0, a197=0)))
        assert risk == {"band": "typical", "times": 1.0, "reasons": [], "source": "Backblaze drive stats"}

    def test_counters_map_to_backblaze_buckets(self):
        assert drive_risk.ratio(5, 3) == 1.1 and drive_risk.ratio(5, 24) == 9.4 and drive_risk.ratio(5, 5000) == 60.0
        assert drive_risk.ratio(188, 99) == 1.0 and drive_risk.ratio(188, 100) == 4.0
        assert drive_risk.ratio(197, 1) == 13.4

    def test_the_strongest_counter_sets_the_band(self):
        risk = drive_risk.risk_for(drive_health.read_smartctl(_ata(a5=24, a197=1, a188=150)))
        assert risk["band"] == "very_high" and risk["times"] == 13.4
        assert [r["key"] for r in risk["reasons"]] == ["pending", "reallocated", "command_timeouts"]
        assert risk["reasons"][0]["text_key"] == "dh.risk.pending" and risk["reasons"][0]["params"] == {
            "n": 1,
            "times": "13",
        }
        assert drive_risk.rate_pct(risk) == round(1.36 * 13.4, 2)

    def test_bands(self):
        assert [drive_risk.band(x) for x in (1.0, 1.5, 4.0, 9.9, 10.0)] == [
            "typical",
            "raised",
            "high",
            "high",
            "very_high",
        ]

    def test_nvme_and_nothing_read_have_no_band(self):
        assert drive_risk.risk_for(None) is None
        assert drive_risk.risk_for({"protocol": "nvme", "attributes": {5: {"raw": 9}}}) is None

    def test_a_sleeping_drive_is_judged_on_its_history(self):
        r = drive_health.from_history({"ts": NOW, "reallocated_sectors": 20, "pending_sectors": 0})
        assert drive_risk.risk_for(r)["band"] == "high"


# --- model notes ----------------------------------------------------------------------------------
class TestModels:
    def test_names_are_normalised(self):
        assert drive_models.normalise("WDC  WUH721816ALE6L4") == "WUH721816ALE6L4"
        assert drive_models.normalise("TOSHIBA MG08ACA16TE") == "MG08ACA16TE"
        assert drive_models.normalise("hgst huh721212ale604") == "HUH721212ALE604"

    def test_a_known_model_has_its_rate_period_and_source(self):
        note = drive_models.model_note("WDC  WUH721816ALE6L4")
        assert note == {
            "afr_pct": 0.66,
            "drive_days": 9671421,
            "period": "2025",
            "source_url": "https://www.backblaze.com/blog/backblaze-drive-stats-for-2025/",
        }
        assert drive_models.model_note("ST16000NM001G-2KK103")["afr_pct"] == 0.54  # build suffix

    def test_unknown_models_have_none(self):
        assert drive_models.model_note("Samsung SSD 990 PRO 2TB") is None
        assert drive_models.model_note("") is None
        assert drive_models.rated_tbw_tb("WUH721816ALE6L4") is None

    def test_the_table_is_what_it_says(self):
        with open(drive_models.TABLE, encoding="utf-8") as f:
            doc = json.load(f)
        assert doc["period"] == "2025" and doc["source_url"].startswith("https://www.backblaze.com/")
        assert doc["models"] and all(m["drive_days"] >= doc["min_drive_days"] for m in doc["models"])
        for m in doc["models"]:  # each rate is its failures over its drive years
            assert abs(m["failures"] / (m["drive_days"] / 365) * 100 - m["afr_pct"]) < 0.006, m["model"]


# --- signals --------------------------------------------------------------------------------------
class TestSignals:
    LINES = [
        "[Tue Dec  1 10:00:00 2026] I/O error, dev sdb, sector 1234 op 0x0:(READ) flags 0x0",
        "[Tue Dec  1 10:00:01 2026] blk_update_request: I/O error, dev sdb, sector 99",
        "[Tue Dec  1 10:00:02 2026] Buffer I/O error on dev sdc1, logical block 0, async page read",
        "[Tue Dec  1 10:00:03 2026] nvme0n1: I/O Cmd(0x2) @ LBA 5, 8 blocks, I/O Error (sct 0x2 / sc 0x81)",
        "[Tue Dec  1 10:00:04 2026] critical medium error, dev sdd, sector 7",
        "[Tue Dec  1 10:00:05 2026] usb 1-1: new device",
    ]

    def test_kernel_lines_are_counted_per_whole_drive(self):
        assert drive_signals.count_kernel_errors(self.LINES) == {"sdb": 2, "sdc": 1, "nvme0n1": 1, "sdd": 1}

    def test_pool_counts_by_kind(self):
        class M:
            def __init__(self, device, reads=0, writes=0, errors=0):
                self.device, self.num_reads, self.num_writes, self.num_errors = device, reads, writes, errors

        class P:
            def __init__(self, fs_type, pool_type, members):
                self.fs_type, self.pool_type, self.members = fs_type, pool_type, members

        drive_signals.note_pools(
            [
                P("zfs", "zfs_mirror", [M("sda", reads=1, writes=2, errors=5)]),
                P("unraid", "unraid_array", [M("sdb", reads=900, writes=900, errors=3)]),
                P("btrfs", "btrfs_raid", [M("sdc", errors=7)]),
            ]
        )
        assert drive_signals.signals_for("sda")["pool_checksum_errors"] == 5
        assert drive_signals.signals_for("sda")["kernel_io_errors"] == 3
        assert drive_signals.signals_for("/dev/sdb")["kernel_io_errors"] == 3  # Unraid's errors, not its reads
        assert drive_signals.signals_for("sdc") == {
            "kernel_io_errors": 0,
            "pool_checksum_errors": 0,
            "slow": False,
            "notes": [],
        }

    def test_slow_needs_enough_requests(self):
        def st(r, rms, w=0, wms=0):
            return {"reads_completed": r, "read_ms": rms, "writes_completed": w, "write_ms": wms}

        before = {"sda": st(0, 0), "sdb": st(0, 0), "nvme0n1": st(0, 0)}
        after = {"sda": st(1000, 300_000), "sdb": st(10, 50_000), "nvme0n1": st(600, 60_000)}
        assert drive_signals.slow_devices(before, after) == {"sda": 300.0, "nvme0n1": 100.0}

    def test_refresh_reads_the_log_once_and_compares_counters(self, monkeypatch):
        from backend.hardware import disk_io, kernel_telemetry

        reads = []
        monkeypatch.setattr(
            kernel_telemetry,
            "get_categorized_dmesg",
            lambda max_lines: reads.append(max_lines) or {"available": True, "recent_lines": self.LINES},
        )
        stats = iter(
            [
                {"sdb": {"reads_completed": 0, "read_ms": 0, "writes_completed": 0, "write_ms": 0}},
                {"sdb": {"reads_completed": 800, "read_ms": 400_000, "writes_completed": 0, "write_ms": 0}},
            ]
        )
        monkeypatch.setattr(disk_io, "read_diskstats", lambda: next(stats))
        drive_signals.refresh(now=NOW)
        drive_signals.refresh(now=NOW + 1800)
        got = drive_signals.signals_for("sdb")
        assert reads == [drive_signals.KERNEL_LINES] * 2
        assert got["kernel_io_errors"] == 2 and got["slow"] is True
        assert [n["text_key"] for n in got["notes"]] == ["dh.sig.io_errors", "dh.sig.slow"]
        assert got["notes"][1]["params"] == {"ms": "500"}

    def test_an_unreadable_log_keeps_what_was_known(self, monkeypatch):
        from backend.hardware import disk_io, kernel_telemetry

        monkeypatch.setattr(kernel_telemetry, "get_categorized_dmesg", lambda max_lines: {"available": False})
        monkeypatch.setattr(disk_io, "read_diskstats", lambda: {})
        drive_signals.refresh(now=NOW)
        assert drive_signals.signals_for("sdb")["kernel_io_errors"] == 0


# --- forecast -------------------------------------------------------------------------------------
class TestForecast:
    def test_wear_needs_two_weeks_and_movement(self):
        assert drive_health.wear_forecast([(NOW - 10 * DAY, 10), (NOW, 12)], NOW) is None
        assert drive_health.wear_forecast([(NOW - 60 * DAY, 12), (NOW, 12)], NOW) is None
        got = drive_health.wear_forecast([(NOW - 365.25 * DAY, 10), (NOW, 20)], NOW)
        assert got == {
            "years_left": 8.0,
            "replace_by": time.strftime("%Y-%m", time.localtime(NOW + 8 * 365.25 * DAY)),
            "basis": "wear",
        }

    def test_far_futures_are_capped(self):
        got = drive_health.wear_forecast([(NOW - 365.25 * DAY, 1), (NOW, 2)], NOW)
        assert got["years_left"] == drive_health.FORECAST_MAX_YEARS and got["capped"] is True

    def test_tbw_needs_a_rating(self):
        assert drive_health.tbw_forecast(100e12, 8766, None, NOW) is None
        assert drive_health.tbw_forecast(100e12, 8766, 600.0, NOW)["years_left"] == 5.0

    def test_only_ssds_get_one(self):
        from backend import drive_record

        nvme = [{"ts": NOW - 30 * DAY, "nvme_pct_used": 4}, {"ts": NOW, "nvme_pct_used": 5}]
        assert drive_record.forecast_for({"protocol": "nvme"}, nvme, "", "", NOW)["basis"] == "wear"
        assert drive_record.forecast_for({"protocol": "ata", "rotation_rpm": 7200}, [], "", "", NOW) is None

    def test_a_sata_ssd_uses_its_life_left_values(self, monkeypatch):
        from backend import db, drive_record

        monkeypatch.setattr(
            db,
            "get_smart_attribute_history",
            lambda serial, days: {"231": {"values": [(NOW - 100 * DAY, 90), (NOW, 88)]}},
        )
        got = drive_record.forecast_for({"protocol": "ata", "rotation_rpm": 0}, [], "", "SSD-1", NOW)
        assert got["basis"] == "wear" and got["years_left"] == round(88 / (2 / (100 / 365.25)), 1)


# --- warranty -------------------------------------------------------------------------------------
@pytest.fixture
def notes_file(tmp_path, monkeypatch):
    path = tmp_path / "drive_notes.json"
    monkeypatch.setattr(drive_notes, "NOTES_FILE", str(path))
    return path


class TestWarranty:
    def test_days_left_from_the_owner_details(self, notes_file):
        drive_notes.save("SER-1", "2024-01-02", "2027-01-01", "")
        got = drive_notes.warranty_for("ser-1", today=dt.date(2026, 12, 2))
        assert got == {"ends": "2027-01-01", "days_left": 30, "bought": "2024-01-02"}
        assert drive_notes.warranty_for("SER-1", today=dt.date(2027, 1, 3))["days_left"] == -2
        assert drive_notes.warranty_for("OTHER") is None

    def test_the_alert_is_sent_once(self, notes_file, tmp_path, monkeypatch):
        from backend import config
        from backend.services import drive_alerts

        monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
        drive_notes.save("SER-1", "", "2027-01-01", "")
        drive_notes.save("SER-2", "", "2027-06-01", "")
        sent = []
        when = time.mktime(dt.date(2026, 12, 10).timetuple())
        drives = {"sda": "SER-1", "sdb": "SER-2"}
        assert drive_alerts.check_warranties(when, lambda **k: sent.append(k), drives) == ["SER-1"]
        assert "sda" in sent[0]["title"] and "22" in sent[0]["title"] and "2027-01-01" in sent[0]["message"]
        assert drive_alerts.check_warranties(when + DAY, lambda **k: sent.append(k), drives) == []
        assert len(sent) == 1
        drive_notes.save("SER-1", "", "2027-01-05", "")  # a new end date is told again
        assert drive_alerts.check_warranties(when + DAY, lambda **k: sent.append(k), drives) == ["SER-1"]


# --- timeline -------------------------------------------------------------------------------------
class TestTimeline:
    @pytest.fixture(autouse=True)
    def _data(self, tmp_path, monkeypatch):
        from backend import config

        monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
        self.file = tmp_path / "drive_timeline.json"

    def test_changes_are_written_down_once(self):
        seen = {"dev": "sda", "verdict": "ok", "label_key": "ok", "firmware": "A1"}
        assert [e["text_key"] for e in drive_timeline.note("SER-1", seen, now=NOW)] == ["dh.tl.first_seen"]
        assert drive_timeline.note("SER-1", seen, now=NOW + 60) == []
        stamp = self.file.stat().st_mtime_ns
        drive_timeline._last.clear()  # a restart: read back from the file, nothing new
        assert drive_timeline.note("SER-1", seen, now=NOW + 120) == [] and self.file.stat().st_mtime_ns == stamp
        new = drive_timeline.note(
            "SER-1", {"dev": "sdc", "verdict": "soon", "label_key": "soon_replace", "firmware": "A2"}, now=NOW + 180
        )
        assert [(e["kind"], e["text_key"]) for e in new] == [
            ("verdict", "dh.tl.verdict.soon_replace"),
            ("firmware", "dh.tl.firmware"),
            ("bay", "dh.tl.bay"),
        ]
        assert new[2]["params"] == {"dev": "sdc", "was": "sda"}

    def test_a_sleeping_drive_keeps_its_verdict_and_firmware(self):
        drive_timeline.note(
            "SER-1", {"dev": "sda", "verdict": "watch", "label_key": "watch", "firmware": "A1"}, now=NOW
        )
        assert (
            drive_timeline.note("SER-1", {"dev": "sda", "verdict": "unknown", "label_key": "unknown", "firmware": ""})
            == []
        )

    def test_first_errors_hot_days_and_tests(self):
        samples = [
            {"ts": NOW - 3 * DAY, "temp": 40, "pending_sectors": 0, "crc_errors": 2},
            {"ts": NOW - 2 * DAY, "temp": 52, "pending_sectors": 0, "crc_errors": 3},
            {"ts": NOW - DAY, "temp": 51, "pending_sectors": 4, "crc_errors": 3},
        ]
        errs = drive_timeline.first_errors(samples)
        assert [(e["text_key"], e["params"]) for e in errs] == [("dh.tl.err.pending", {"n": 4})]  # crc was there
        hot = drive_timeline.hot_days(samples, 50)
        assert [e["params"]["temp"] for e in hot] == ["51", "52"]
        rows = [
            {"ts": NOW - DAY, "test_type": "extended", "passed": False},
            {"ts": NOW - 99 * DAY, "test_type": "short"},
        ]
        assert [e["text_key"] for e in drive_timeline.tests(rows, NOW - 90 * DAY)] == ["dh.tl.test_long_failed"]

    def test_the_endpoint(self, client, auth_headers, monkeypatch, notes_file):
        from backend import db
        from backend.hardware import disks

        monkeypatch.setattr(disks, "drive_serials_by_dev", lambda: {"sdb": "SER-9"})
        monkeypatch.setattr(db, "get_smart_history_samples", lambda dev, days, bucket_secs: [])
        monkeypatch.setattr(
            db,
            "get_smart_test_history",
            lambda dev, limit: [{"ts": time.time() - DAY, "test_type": "short", "passed": True}],
        )
        drive_timeline.note("SER-9", {"dev": "sdb", "verdict": "ok", "label_key": "ok"}, now=time.time() - 2 * DAY)
        res = client.get("/api/drives/SER-9/timeline?days=500", headers=auth_headers)
        assert res.status_code == 200
        body = res.json()
        assert body["dev"] == "sdb" and body["days"] == 90
        assert [e["kind"] for e in body["events"]] == ["test", "note"]  # newest first
        assert client.get("/api/drives/sdb/timeline", headers=auth_headers).json()["serial"] == "SER-9"
        assert client.get("/api/drives/bad%20$/timeline", headers=auth_headers).status_code == 400


# --- one temperature limit ------------------------------------------------------------------------
class TestTemperatureLimit:
    def test_rated_maximum_only_lowers_too_hot(self):
        warm, hot = drive_health.usual_limits(False)
        assert drive_health.limits_for(False, None, hot + 10) == (warm, hot)
        assert drive_health.limits_for(False, None, 48) == (min(warm, 43), 48)
        assert drive_health.limits_for(False, None, 500) == (warm, hot)  # not believed
        assert drive_health.limits_for(False, 45, None) == (45, 55)

    def test_the_notifications_level_is_the_verdicts(self):
        drive_health.set_hdd_warn(44)
        assert drive_health.usual_limits(False)[0] == 44
        r = drive_health.read_smartctl(_ata())
        r["temp_c"] = 45
        assert [f["code"] for f in drive_health.findings_for(r, now=NOW) if f["kind"] == "cooling"] == ["warm"]

    def test_fans_never_wait_for_an_owner_limit(self):
        drive_health.note_rated_max("sda", 50)
        assert drive_health.critical_for("sda", False) == 50
        assert drive_health.critical_for("sdx", False) == drive_health.usual_limits(False)[1]

    def test_alerts_say_too_hot_where_the_fans_do(self):
        from backend.services import drive_alerts

        crit = drive_health.usual_limits(False)[1]
        sent = []
        drive_alerts._hot.clear()
        drive_alerts.check_temperatures([{"dev": "sdq", "temp": crit}], 50, lambda **k: sent.append(k))
        assert sent and sent[0]["level"] == "critical"  # it was 60 °C here while fans said 55
        drive_alerts._hot.clear()


# --- the retired velocity estimate ----------------------------------------------------------------
class TestPrediction:
    def test_the_answer_comes_from_the_verdict_and_risk(self, monkeypatch):
        monkeypatch.setitem(
            Z_STATE.smart.verdicts,
            "sdz",
            {
                "verdict": "now",
                "kind": "replace",
                "summary": "Parts of the disk could not be read",
                "score": 12,
                "risk_band": "raised",
                "risk_times": 3.0,
            },
        )
        p = drive_prediction.prediction("sdz")
        assert p["status"] == "critical" and p["failure_risk"] == "critical"  # the verdict's floor
        assert p["failure_probability"] == round(1.36 * 3 / 100, 4)
        assert p["recommendation"] == "Parts of the disk could not be read" and p["score"] == 12
        assert p["predictive_velocity"]["is_accelerating"] is False
        assert drive_prediction.prediction("nothing")["status"] == "insufficient_data"

    def test_the_desktop_and_front_screen_follow_the_verdict(self, monkeypatch):
        from backend.hardware import disks

        monkeypatch.setattr(disks, "_VERDICT_ALERT_HOOK", None)
        monkeypatch.setattr(disks, "_drive_serials", lambda dev: [])
        top = {"severity": "now", "kind": "replace"}
        disks.remember_verdict("sdy", {"verdict": "now", "findings": [top], "summary": "Failing", "score": 0})
        assert Z_STATE.disk_risk["sdy"]["risk"] == "critical" and Z_STATE.disk_risk["sdy"]["advice"] == "Failing"
        disks.remember_verdict("sdy", {"verdict": "watch", "findings": [], "summary": ""})
        assert Z_STATE.disk_risk["sdy"]["risk"] == "low"

    def test_the_route_keeps_its_shape(self, client, auth_headers, monkeypatch):
        from backend.hardware import disks

        monkeypatch.setattr(disks, "_discover_disks", lambda: [{"dev": "sdz", "model": "M", "serial": "S"}])
        rows = client.get("/api/storage/smart/failure-predictions", headers=auth_headers).json()
        assert rows[0]["dev"] == "sdz" and {"failure_probability", "failure_risk", "key_attributes"} <= set(rows[0])


# --- the self-test schedule -----------------------------------------------------------------------
class TestSchedule:
    def test_days_are_kept_in_range_for_their_interval(self):
        from backend.services.scheduler import run_day

        assert [run_day("weekly", d) for d in (0, 6, 7, 15, None)] == [0, 6, 0, 0, 0]
        assert [run_day("monthly", d) for d in (0, 1, 28, 31, "x")] == [1, 1, 28, 28, 1]

    def test_weekly_runs_on_its_weekday(self):
        from backend.services.scheduler import short_test_due

        monday_2am = time.struct_time((2026, 11, 30, 2, 0, 0, 0, 334, 0))
        tuesday_2am = time.struct_time((2026, 12, 1, 2, 0, 0, 1, 335, 0))
        cfg = {"short_test_interval": "weekly", "short_test_day": 0, "short_test_hour": 2, "last_short_run": 0}
        assert short_test_due(cfg, monday_2am, NOW) and not short_test_due(cfg, tuesday_2am, NOW)
        cfg["short_test_day"] = 7  # was 7 % 7 = Monday before; out of range is Monday now too
        assert short_test_due(cfg, monday_2am, NOW)
        cfg["last_short_run"] = NOW - 3600
        assert not short_test_due(cfg, monday_2am, NOW)
        monthly = {"short_test_interval": "monthly", "short_test_day": 1, "short_test_hour": 2, "last_short_run": 0}
        assert short_test_due(monthly, tuesday_2am, NOW)

    def test_a_new_interval_starts_on_its_first_day(self, tmp_path, monkeypatch):
        from backend.services import scheduler

        monkeypatch.setattr(scheduler, "SMART_SCHEDULE_FILE", str(tmp_path / "s.json"))
        assert scheduler.save_smart_schedule({"short_test_interval": "weekly"})["short_test_day"] == 0
        assert scheduler.save_smart_schedule({"short_test_day": 4})["short_test_day"] == 4
        assert scheduler.save_smart_schedule({"short_test_interval": "monthly"})["short_test_day"] == 1

    def test_the_api_says_when(self, client, auth_headers, tmp_path, monkeypatch):
        from backend.services import scheduler

        monkeypatch.setattr(scheduler, "SMART_SCHEDULE_FILE", str(tmp_path / "s.json"))
        got = client.post(
            "/api/storage/smart/schedule",
            headers=auth_headers,
            json={"short_test_interval": "weekly", "short_test_day": 6, "short_test_hour": 1},
        ).json()
        assert got["short_test_when"] == {"every": "weekly", "day": 6, "day_kind": "weekday", "hour": 1}
        got = client.get("/api/storage/smart/schedule", headers=auth_headers).json()
        assert got["extended_test_when"] == {"every": "monthly", "day": 15, "day_kind": "month_day", "hour": 3}


# --- the monthly drive report ---------------------------------------------------------------------
class TestDigest:
    @pytest.fixture
    def setup(self, tmp_path, monkeypatch):
        from backend import config, db
        from backend.services import drive_digest, notifications

        monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
        cfg = {"drive_digest": False}
        monkeypatch.setattr(notifications, "load_notification_config", lambda: dict(cfg))
        monkeypatch.setattr(notifications, "alert_language", lambda: "en")
        monkeypatch.setattr(
            db,
            "get_smart_test_history",
            lambda dev, limit: [{"ts": NOW - DAY, "passed": True}, {"ts": NOW - 2 * DAY, "passed": False}],
        )
        monkeypatch.setattr(
            db,
            "get_smart_history_samples",
            lambda dev, days: [
                {"ts": NOW - 20 * DAY, "temp": 31, "nvme_pct_used": 4},
                {"ts": NOW, "temp": 44, "nvme_pct_used": 5},
            ],
        )
        monkeypatch.setitem(Z_STATE.smart.verdicts, "nvme0n1", {"verdict": "soon", "kind": "replace", "score": 55})
        return drive_digest, cfg

    def test_off_by_default(self, setup):
        from backend.services.notifications import DEFAULT_NOTIFICATION_CONFIG

        drive_digest, _cfg = setup
        assert DEFAULT_NOTIFICATION_CONFIG["drive_digest"] is False
        first_9am = time.mktime((2027, 1, 1, 9, 5, 0, 0, 0, -1))
        assert drive_digest.send_monthly_if_due(first_9am, send=lambda **k: None) is False

    def test_sent_on_the_first_once(self, setup):
        drive_digest, cfg = setup
        cfg["drive_digest"] = True
        sent = []
        first_9am = time.mktime((2027, 1, 1, 9, 5, 0, 0, 0, -1))
        assert drive_digest.send_monthly_if_due(first_9am - 3600, send=lambda **k: sent.append(k)) is False
        assert drive_digest.send_monthly_if_due(first_9am, send=lambda **k: sent.append(k)) is True
        assert drive_digest.send_monthly_if_due(first_9am + 600, send=lambda **k: sent.append(k)) is False
        assert len(sent) == 1 and sent[0]["event_type"] == "health" and sent[0]["dedup_key"] == "drive_digest_2027-01"

    def test_what_it_says(self, setup):
        drive_digest, _cfg = setup
        title, message = drive_digest.report(NOW, "en", drives={"nvme0n1": "SER-N"})
        assert title == "Kiboto monthly drive report"
        assert message.startswith("1 drive needs attention: nvme0n1.")
        assert (
            "- nvme0n1: Replace soon, score 55; 2 self-tests, 1 failed; 31–44 °C; 5% of its rated writes used (+1 this month)"
            in message
        )
        _t, de = drive_digest.report(NOW, "de", drives={"nvme0n1": "SER-N"})
        assert "Bald austauschen" in de


# --- the drive record -----------------------------------------------------------------------------
def test_the_list_carries_the_new_fields(monkeypatch, notes_file):
    from backend.api import drives

    drive_notes.save("SER-1", "", "2030-01-01", "")
    health = drive_health.assess(drive_health.read_smartctl(_ata(a5=24)), [], [{"ts": NOW}], now=NOW)
    health.update(
        {"risk": drive_risk.risk_for(drive_health.read_smartctl(_ata(a5=24))), "model_note": None, "forecast": None}
    )
    row = drives._summary({"dev": "sda", "serial": "SER-1"}, {"drive_health": health, "serial": "SER-1", "model": "M"})
    assert row["score"] == 85 and row["score_reasons"][0]["key"] == "reallocated_stable"
    assert row["risk"]["band"] == "high" and row["model_note"] is None and row["forecast"] is None
    assert row["signals"] == {"kernel_io_errors": 0, "pool_checksum_errors": 0, "slow": False, "notes": []}
    assert row["warranty"]["ends"] == "2030-01-01"


def test_drive_health_for_fills_the_record(monkeypatch, notes_file):
    from backend.hardware import disks

    monkeypatch.setattr(
        disks, "_discover_disks", lambda: [{"dev": "sda", "serial": "SER-1", "model": "WDC WUH721816ALE6L4"}]
    )
    monkeypatch.setattr(disks, "get_smart_history_samples", lambda dev: [])
    monkeypatch.setattr(disks, "get_smart_test_history", lambda dev, n: [])
    monkeypatch.setattr(disks, "log_smart_attributes", lambda *a: True)
    monkeypatch.setattr(disks, "_VERDICT_ALERT_HOOK", None)
    doc = _ata(a5=0)
    doc["temperature"]["op_limit_max"] = 52
    got = disks.drive_health_for("sda", doc)
    assert {"score", "score_reasons", "risk", "model_note", "forecast", "warranty", "signals"} <= set(got)
    assert got["model_note"]["afr_pct"] == 0.66 and got["risk"]["band"] == "typical" and got["forecast"] is None
    assert drive_health.critical_for("sda", False) == 52
    assert Z_STATE.smart.verdicts["sda"]["score"] == got["score"]


def test_with_acks_keeps_stored_verdict_on_apply_error(monkeypatch):
    from backend import drive_acks
    from backend.hardware import disks

    detail = {"serial": "SER-1", "drive_health": {"verdict": "warn", "findings": [{"kind": "temp"}]}}
    monkeypatch.setattr(disks, "_drive_serials", lambda _dev: [])
    monkeypatch.setattr(drive_acks, "apply_acks", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    assert disks._with_acks("sda", detail) is detail
