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
    # its 3 lifetime errors it could not correct were there when Kiboto first read it: Home watches
    assert home["verdict"] == "watch" and "unreadable_sectors" not in codes and "reallocated_stable" in codes
    assert codes["sas_uncorrected_old"]["severity"] == "watch" and codes["sas_uncorrected_old"]["params"] == {"n": 3}
    assert codes["scsi_nonmedium"]["severity"] == "ok"  # nothing counted lately
    assert "start_stop" not in codes  # 85% of its rating: only Careful says so
    careful = dh.assess(dh.read_smartctl(load("sas_hdd_x.json")), [], RECENT_TEST, now=NOW, careful=True)
    assert careful["verdict"] == "soon"  # Careful counts every one, as before
    assert {f["code"] for f in careful["findings"]} >= {"unreadable_sectors"}
    assert "sas_uncorrected_old" not in {f["code"] for f in careful["findings"]}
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


# --- Home weighs a SAS drive's uncorrected errors: read and verify only, since Kiboto first saw it ---
def sas_with(read=2, write=0, verify=1, kept=None):
    doc = load("sas_hdd_x.json")
    log = doc["scsi_error_counter_log"]
    log["read"]["total_uncorrected_errors"] = read
    log["write"]["total_uncorrected_errors"] = write
    log["verify"]["total_uncorrected_errors"] = verify
    r = dh.read_smartctl(doc)
    if kept is not None:
        r["sas_media"] = kept
    return r


def _sectors(r, careful=False, hist=()):
    found = dh.assess(r, list(hist), RECENT_TEST, now=NOW, careful=careful)["findings"]
    return {f["code"]: f for f in found if f["code"] in ("unreadable_sectors", "sas_uncorrected_old")}


def test_sas_write_errors_never_count_as_unreadable_at_home():
    first = {"base": 3, "count": 3, "grew_at": None}
    found = _sectors(sas_with(write=5, kept=first))  # five new write errors, read and verify the same
    assert list(found) == ["sas_uncorrected_old"] and found["sas_uncorrected_old"]["params"] == {"n": 8}
    hist = [{"ts": NOW - 20 * DAY, "offline_uncorrectable": 3}, {"ts": NOW - DAY, "offline_uncorrectable": 8}]
    careful = _sectors(sas_with(write=5, kept=first), careful=True, hist=hist)
    f = careful["unreadable_sectors"]
    assert f["severity"] == "now" and f["key"] == "unreadable_sectors_worse"  # Careful: today's rule


def test_new_sas_read_or_verify_errors_since_first_seen_are_unreadable_sectors():
    long_ago = {"base": 3, "count": 4, "grew_at": NOW - 40 * DAY}
    f = _sectors(sas_with(read=3, kept=long_ago))["unreadable_sectors"]
    assert f["severity"] == "soon" and f["params"] == {"n": 1}  # one new, not lately
    lately = {"base": 3, "count": 5, "grew_at": NOW - DAY}
    f = _sectors(sas_with(read=3, verify=2, kept=lately))["unreadable_sectors"]
    assert f["severity"] == "now" and f["key"] == "unreadable_sectors_worse" and f["params"] == {"n": 2}


def test_a_sleeping_sas_drive_is_judged_on_the_count_kept_for_it():
    sample = {"ts": NOW - 3600, "offline_uncorrectable": 9, "nonmedium_errors": 0, "temp": 30}
    asleep = dh.from_history(sample)
    asleep["sas_media"] = {"base": 6, "count": 6, "grew_at": None}
    assert list(_sectors(asleep)) == ["sas_uncorrected_old"]
    asleep["sas_media"] = {"base": 6, "count": 7, "grew_at": NOW - 2 * DAY}
    assert _sectors(asleep)["unreadable_sectors"]["severity"] == "now"
    plain = dh.from_history(sample)  # nothing kept yet (asleep since before): the usual rule
    assert _sectors(plain)["unreadable_sectors"]["params"] == {"n": 9}


def test_the_count_kept_is_the_first_reading_and_follows_the_drive(monkeypatch, tmp_path):
    from backend import drive_baseline as base

    monkeypatch.setattr(base, "BASELINE_FILE", str(tmp_path / "baseline.json"))
    assert base.sas_count({"read_uncorrected": 2, "write_uncorrected": 7, "verify_uncorrected": 1}) == 3
    assert base.sas_count({"write_uncorrected": 7}) is None and base.sas_count(None) is None
    assert base.sas_media("SAS-1", None) is None  # nothing kept, nothing recorded
    assert base.sas_media("SAS-1", 3, now=100) == {"base": 3, "count": 3, "grew_at": None}
    assert base.sas_media("sas-1", 3, now=200) == {"base": 3, "count": 3, "grew_at": None}  # unchanged
    assert base.sas_media("SAS-1", 5, now=300) == {"base": 3, "count": 5, "grew_at": 300}
    assert base.sas_media("SAS-1", None) == {"base": 3, "count": 5, "grew_at": 300}
    assert base.sas_media("SAS-1", 1, now=400) == {"base": 1, "count": 1, "grew_at": 300}  # its log was cleared
    assert base.sas_media("", 4) is None and base.sas_media("Unknown", 4) is None
    monkeypatch.setattr(base, "MAX_DRIVES", 1)
    assert base.sas_media("SAS-2", 2) == {"base": 2, "count": 2, "grew_at": None}  # judged, not kept: full
    assert base.sas_media("SAS-2", None) is None
    monkeypatch.setattr(base, "atomic_write_json", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    assert base.sas_media("SAS-1", 6, now=500)["count"] == 6  # a write that fails still judges it


def test_drive_health_keeps_the_sas_count_beside_the_readings(monkeypatch, tmp_path):
    from backend import drive_baseline as base

    monkeypatch.setattr(base, "BASELINE_FILE", str(tmp_path / "baseline.json"))
    live = dh.read_smartctl(load("sas_hdd_x.json"))
    disks._note_sas_media(live, ("", "SAS-9"))
    assert live["sas_media"] == {"base": 3, "count": 3, "grew_at": None}
    asleep = dh.from_history({"ts": NOW, "offline_uncorrectable": 3})
    disks._note_sas_media(asleep, ("SAS-9",))
    assert asleep["sas_media"]["base"] == 3
    other = dh.from_history({"ts": NOW})
    disks._note_sas_media(other, ("ATA-1",))
    assert "sas_media" not in other  # nothing kept for it
    ata = {"protocol": "ata", "attributes": {}}
    disks._note_sas_media(ata, ("ATA-1",))
    disks._note_sas_media(None, ("ATA-1",))
    disks._note_sas_media(live, ("",))
    assert "sas_media" not in ata and base.sas_media("ATA-1", None) is None
