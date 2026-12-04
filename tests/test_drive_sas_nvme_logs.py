"""SAS drives and NVMe error logs in Drive Health, from smartctl -x -j as smartctl 7.5 prints it
(tests/fixtures/smartctl; made-up models and serials). smartctl 7.5 prints a SAS drive's
non-medium error count as text only: it is read when a JSON key for it is there, else left out."""

import json
import pathlib
import time

from backend import db, drive_logs
from backend.hardware import disks
from backend.hardware.smart_engine import SmartTelemetryEngine
from backend.services import drive_health as dh
from tests.test_drive_health import NOW, RECENT_TEST

FIX = pathlib.Path(__file__).resolve().parent / "fixtures" / "smartctl"
DAY = 86400


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def with_nonmedium(n):
    doc = load("sas_hdd_x.json")
    doc["scsi_nonmedium_error"] = {"count": n}
    return doc


def test_sas_counters_are_read():
    s = drive_logs.scsi_readings(load("sas_hdd_x.json"))
    assert s["grown_defects"] == 12
    assert (s["read_uncorrected"], s["write_uncorrected"], s["verify_uncorrected"], s["uncorrected"]) == (2, 0, 1, 3)
    assert s["read_corrected"] == 1940854
    assert "nonmedium_errors" not in s  # smartctl 7.5: text only
    assert (s["start_stop_cycles"], s["start_stop_rated"], s["load_cycles"], s["load_rated"]) == (
        42500,
        50000,
        1830,
        600000,
    )
    assert s["trip_temp"] == 60
    assert drive_logs.cycles_used_pct(s) == (85, 42500, 50000)
    assert drive_logs.cycles_used_pct({}) is None
    assert drive_logs.scsi_readings({"device": {"protocol": "ATA"}}) is None


def test_the_non_medium_count_is_read_when_the_json_has_it():
    assert drive_logs.scsi_readings(with_nonmedium(7))["nonmedium_errors"] == 7
    doc = load("sas_hdd_x.json")
    doc["scsi_nonmedium_error_count"] = 4
    assert drive_logs.scsi_readings(doc)["nonmedium_errors"] == 4
    doc = load("sas_hdd_x.json")
    doc["scsi_non_medium_error"] = 5
    assert drive_logs.scsi_readings(doc)["nonmedium_errors"] == 5


def test_both_smartctl_readers_count_errors_it_could_not_correct():
    _t, health, m = disks._parse_smart_json(load("sas_hdd_x.json"), False)
    assert (m["realloc"], m["offline"], health) == (12, 3, "crit")
    _t, health, metrics, _model, _serial, _ = SmartTelemetryEngine.decode_smart_json(
        load("sas_hdd_x.json"), is_nvme=False, protocol="scsi"
    )
    assert metrics["offline"] == 3 and metrics["realloc"] == 12 and health == "crit"


def test_sas_findings_and_values():
    r = dh.read_smartctl(with_nonmedium(7))
    assert r["protocol"] == "scsi" and r["temp_rated_max"] == 60 and r["model"] == "EXAMPLE XS8000SAS"
    assert r["attributes"][5]["raw"] == 12 and r["attributes"][198]["raw"] == 3
    rows = {row["attr"]: row["raw"] for row in dh.attribute_rows(r)}
    assert rows["scsi.nonmedium_errors"] == 7 and rows["scsi.start_stop_cycles"] == 42500
    home = dh.assess(r, [], RECENT_TEST, now=NOW, careful=False)
    codes = {f["code"]: f for f in home["findings"]}
    assert home["verdict"] == "soon" and "unreadable_sectors" in codes and "reallocated_stable" in codes
    assert codes["scsi_nonmedium"]["severity"] == "ok"  # nothing counted lately
    assert "start_stop" not in codes  # 85% of its rating: only Careful says so
    careful = dh.assess(dh.read_smartctl(load("sas_hdd_x.json")), [], RECENT_TEST, now=NOW, careful=True)
    f = next(f for f in careful["findings"] if f["code"] == "start_stop")
    assert f["severity"] == "watch" and f["title"] == "It has used 85% of the start and stop cycles it is rated for"
    assert not any(f["code"].startswith("scsi") for f in careful["findings"])  # no count, no finding


def test_sas_non_medium_errors_that_keep_coming_point_at_the_cable():
    r = dh.read_smartctl(with_nonmedium(7))
    hist = [{"ts": NOW - 20 * DAY, "nonmedium_errors": 2}, {"ts": NOW - DAY, "nonmedium_errors": 7}]
    found = dh.assess(r, hist, RECENT_TEST, now=NOW, careful=False)["findings"]
    f = next(f for f in found if f["code"].startswith("scsi"))
    assert f["key"] == "scsi_nonmedium_growing" and f["severity"] == "watch" and f["kind"] == "cable"
    assert f["params"] == {"rising": 5, "total": 7, "days": 30}


def test_sas_metrics_for_the_history():
    temp, _health, m = disks._parse_smart_json(with_nonmedium(7), False)
    assert temp == 38 and m["nonmedium"] == 7
    _t, _h, plain = disks._parse_smart_json(load("sas_hdd_x.json"), False)
    assert "nonmedium" not in plain and "nvme_err_entries" not in plain and "reported_uncorrect" not in plain


def test_nvme_error_log_is_read_and_harmless_entries_marked():
    log = drive_logs.nvme_error_log(load("nvme_error_log_x.json"))
    assert log["total"] == 1204 and [e["count"] for e in log["entries"]] == [1204, 1203, 1202, 1190]
    first, refused, internal = log["entries"][:3]
    assert (first["sct"], first["sc"], first["media"], first["harmless"], first["lba"]) == (
        2,
        0x81,
        True,
        False,
        734003200,
    )
    assert refused["harmless"] and not refused["media"]
    assert (internal["sct"], internal["sc"], internal["harmless"]) == (0, 6, False)
    # the status codes come from the value when smartctl leaves them out; the count from the entries
    bare = {"nvme_error_information_log": {"table": [{"error_count": 5, "status_field": {"value": 0x281}, "lba": 9}]}}
    got = drive_logs.nvme_error_log(bare)
    assert got["entries"][0]["media"] is True and got["entries"][0]["lba"] == 9 and got["total"] == 5
    assert drive_logs.nvme_error_log({"device": {"protocol": "NVMe"}}) is None


def test_new_errors_since_the_window_began_are_a_finding():
    doc = load("nvme_error_log_x.json")
    hist = [{"ts": NOW - 40 * DAY, "nvme_err_entries": 1180}, {"ts": NOW - 20 * DAY, "nvme_err_entries": 1195}]
    v = dh.assess(dh.read_smartctl(doc), hist, RECENT_TEST, now=NOW, careful=False)
    log = v["nvme_error_log"]
    assert [e["count"] for e in log["new"]] == [1204, 1202]  # 1203 was a refused request
    f = next(f for f in v["findings"] if f["code"] == "nvme_error_log_media")
    assert f["severity"] == "watch" and f["params"] == {"n": 1, "days": 30}
    careful = dh.assess(dh.read_smartctl(doc), hist, RECENT_TEST, now=NOW, careful=True)
    assert next(f for f in careful["findings"] if f["code"] == "nvme_error_log_media")["severity"] == "soon"


def test_only_command_errors_are_information_at_home():
    doc = load("nvme_error_log_x.json")
    hist = [{"ts": NOW - 20 * DAY, "nvme_err_entries": 1203}, {"ts": NOW - DAY, "nvme_err_entries": 1203}]
    doc["nvme_error_information_log"]["table"][0]["status_field"] = {
        "value": 6,
        "status_code_type": 0,
        "status_code": 6,
    }
    home = dh.assess(dh.read_smartctl(doc), hist, RECENT_TEST, now=NOW, careful=False)
    f = next(f for f in home["findings"] if f["code"] == "nvme_error_log")
    assert f["severity"] == "ok" and f["params"]["n"] == 1
    careful = dh.assess(dh.read_smartctl(doc), hist, RECENT_TEST, now=NOW, careful=True)
    assert next(f for f in careful["findings"] if f["code"] == "nvme_error_log")["severity"] == "watch"


def test_no_history_means_nothing_new():
    v = dh.assess(dh.read_smartctl(load("nvme_error_log_x.json")), [], RECENT_TEST, now=NOW, careful=True)
    assert v["nvme_error_log"]["new"] == [] and not any(f["code"].startswith("nvme_error_log") for f in v["findings"])
    assert v["nvme_error_log"]["total"] == 1204 and len(v["nvme_error_log"]["entries"]) == 4
    assert drive_logs.new_entries(None, 3) == []


def test_nvme_metrics_keep_the_error_log_count():
    _temp, _health, m = disks._parse_smart_json(load("nvme_error_log_x.json"), True)
    assert m["nvme_err_entries"] == 1204 and m["nvme_media_err"] == 2


def test_ata_187_is_kept_for_the_history():
    doc = {"ata_smart_attributes": {"table": [{"id": 187, "raw": {"value": (5 << 32) | 3}}]}}
    _t, _h, m = disks._parse_smart_json(doc, False)
    assert m["reported_uncorrect"] == 3


def test_the_history_keeps_the_new_counters_and_none_for_other_drives():
    db.init_db()
    t0 = int(time.time()) - 3600
    db.log_smart_metrics(t0, "hist_sas", 38.0, {"realloc": 12, "offline": 3, "nonmedium": 7})
    db.log_smart_metrics(t0 + 30, "hist_sas", 38.0, {"realloc": 12, "offline": 3, "nonmedium": 9})  # moved
    db.log_smart_metrics(t0, "hist_ata", 33.0, {"reported_uncorrect": 1})
    db.log_smart_metrics(t0, "hist_nvme", 41.0, {"nvme_err_entries": 1204, "nvme_used": 4})
    sas = db.get_smart_history_samples("hist_sas", days=1, bucket_secs=10)
    assert [r["nonmedium_errors"] for r in sas] == [7, 9] and sas[-1]["nvme_err_entries"] is None
    ata = db.get_smart_history_samples("hist_ata", days=1, bucket_secs=10)[-1]
    assert ata["reported_uncorrectable"] == 1 and ata["nonmedium_errors"] is None
    nv = db.get_smart_history_samples("hist_nvme", days=1, bucket_secs=10)[-1]
    assert nv["nvme_err_entries"] == 1204
    # a sleeping drive is judged on them too, as the kind of drive they come from
    assert dh.from_history(sas[-1])["protocol"] == "scsi" and dh.from_history(sas[-1])["scsi"]["nonmedium_errors"] == 9
    assert dh.from_history(ata)["attributes"][187]["raw"] == 1 and dh.from_history(ata)["protocol"] == "ata"
    assert dh.from_history(nv)["protocol"] == "nvme"
    view = dh.history_view(sas)
    assert view["counters"]["nonmedium_errors"]["first"] == 7 and "nvme_err_entries" not in view["counters"]


def test_growth_skips_a_column_older_rows_lack():
    hist = [
        {"ts": NOW - 40 * DAY, "pending_sectors": 0},
        {"ts": NOW - 20 * DAY, "pending_sectors": 0, "nvme_err_entries": 1200},
        {"ts": NOW - DAY, "pending_sectors": 0, "nvme_err_entries": 1210},
    ]
    assert dh.growth(hist, NOW)["nvme_err_entries"] == 10
    assert dh.bases(hist, NOW)["nvme_err_entries"] == 1200
    assert dh.bases([{"ts": NOW - 90 * DAY}], NOW) == {}
