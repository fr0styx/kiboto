"""The full new-drive check (burn-in): only on a drive nothing uses, erasing only on Kiboto OS for an
empty drive with its serial typed, a result from fixed rules, a certificate, and pause/resume."""

import json
import os
import struct
import time
import types
from pathlib import Path

import pytest

from backend.services import drive_burn_in as bi
from backend.services import drive_check as dc
from backend.services import drive_write_pass as wp
from backend.state import Z_STATE

MIB = 1024 * 1024
SIZE = 16 * MIB


def _snap(serial="SER9", **counts):
    base = {"5": 0, "187": 0, "197": 0, "198": 0, "199": 1}
    return {"serial": serial, "model": "Test", "smart_passed": True, "counts": {**base, **counts}, "test_minutes": 1}


@pytest.fixture
def box(tmp_path, monkeypatch):
    """sda in a pool, sdb mounted, sdc free and empty (16 MiB), sdd free with a partition, an OS drive."""
    sys_block, dev_dir, proc = tmp_path / "sys" / "block", tmp_path / "dev", tmp_path / "proc"
    (proc / "1").mkdir(parents=True)
    dev_dir.mkdir()
    for name, sectors in (("sda", 1000), ("sdb", 1000), ("sdc", SIZE // 512), ("sdd", 1000), ("nvme0n1", 1000)):
        (sys_block / name / "holders").mkdir(parents=True)
        (sys_block / name / "size").write_text(str(sectors))
        (dev_dir / name).write_bytes(b"\x01" * (sectors * 512) if name == "sdc" else b"")
    (sys_block / "sdb" / "sdb1" / "holders").mkdir(parents=True)
    (sys_block / "sdd" / "sdd1" / "holders").mkdir(parents=True)
    (proc / "1" / "mounts").write_text("/dev/sdb1 /mnt/old ext4 rw 0 0\n")
    (proc / "mounts").write_text("overlay / overlay rw 0 0\n")
    monkeypatch.setattr(dc, "HOST_SYS", str(tmp_path / "sys"))
    monkeypatch.setattr(dc, "HOST_PROC", str(proc))
    monkeypatch.setattr(dc, "DEV_DIR", str(dev_dir))
    monkeypatch.setattr(dc, "RESULTS_FILE", str(tmp_path / "checks.json"))
    monkeypatch.setattr(dc, "CHUNK", MIB)
    monkeypatch.setattr(dc, "SPEED_WINDOW_SECS", 0.0)
    monkeypatch.setattr(bi, "RUNS_FILE", str(tmp_path / "runs.json"))
    monkeypatch.setattr(bi, "CERTS_FILE", str(tmp_path / "certs.json"))
    monkeypatch.setattr(bi, "POLL_SECS", 0.01)
    monkeypatch.setattr(wp, "SPAN", 4 * MIB)
    monkeypatch.setattr(wp, "CHUNK", MIB)
    pool = types.SimpleNamespace(members=[types.SimpleNamespace(device="sda")])
    monkeypatch.setattr(
        "backend.hardware.pal_storage.get_storage_platform", lambda: types.SimpleNamespace(list_pools=lambda: [pool])
    )
    disks = [{"dev": d, "role": "os" if d == "nvme0n1" else "data"} for d in ("sda", "sdb", "sdc", "sdd", "nvme0n1")]
    monkeypatch.setattr(Z_STATE, "cached_stats", {"disks": disks})
    monkeypatch.setattr(Z_STATE, "cached_smart_data", {"sdc": (31, "ok")})
    idents = {d: {"serial": f"SER-{d}", "model": "Test 16M", "fstype": "", "pttype": ""} for d in ("sda", "sdb", "sdd")}
    idents["sdc"] = {"serial": "SER9", "model": "Test 16M", "fstype": "", "pttype": ""}
    monkeypatch.setattr(wp, "identities", lambda: idents)
    monkeypatch.setattr(wp, "signatures", lambda dev: "")
    monkeypatch.setattr(wp, "edition_allows", lambda: True)
    snaps = []
    monkeypatch.setattr(bi, "snapshot", lambda dev: snaps.pop(0) if snaps else _snap())
    tests = {"result": "PASSED", "started": []}

    def self_test(dev, kind):
        tests["started"].append((dev, kind))
        return {"success": tests["result"] != "refuse"}

    monkeypatch.setattr("backend.hardware.disks.run_disk_smart_test", self_test)
    monkeypatch.setattr(
        "backend.hardware.disks.read_smart_detail", lambda dev, wake: {"self_test_progress": {"in_progress": False}}
    )
    monkeypatch.setattr(
        "backend.db.get_latest_smart_test_result",
        lambda dev: (
            {"ts": time.time() + 1, "test_type": "long", "status": tests["result"], "lba_first_error": "77"}
            if tests["started"]
            else None
        ),
    )
    events = []
    monkeypatch.setattr(
        "backend.state.add_event", lambda level, title, msg, details=None: events.append((level, details))
    )
    monkeypatch.setattr("backend.services.edition_features.column", lambda: "os")
    dc.reset_for_tests()
    wp.reset_for_tests()
    bi.reset_for_tests()
    yield types.SimpleNamespace(
        tmp=tmp_path, events=events, sys=sys_block, dev=dev_dir, idents=idents, snaps=snaps, tests=tests
    )
    bi.reset_for_tests()
    dc.reset_for_tests()
    wp.reset_for_tests()


def _wait(seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        if bi.running_count() == 0:
            return
        time.sleep(0.02)
    raise AssertionError("the check did not end")


def _refused(fn, *a, **k):
    with pytest.raises(ValueError) as e:
        fn(*a, **k)
    return wp.refusal_key(e.value)


# --- who may be checked, who may be erased ---------------------------------------------------------
def test_never_on_a_drive_in_a_pool_mounted_or_the_systems(box):
    assert _refused(bi.start, "sda") == "in_use_pool"
    assert _refused(bi.start, "sdb") == "in_use_mounted"
    assert _refused(bi.start, "nvme0n1") == "in_use_os"
    assert _refused(bi.start, "sdz") == "no_drive"
    assert _refused(bi.start, "../sdc") == "no_drive"
    (box.sys / "sdc" / "holders" / "md0").mkdir()
    assert _refused(bi.start, "sdc") == "in_use_held"
    assert bi.running_count() == 0 and bi.stored() == {}


def test_erasing_needs_kiboto_os_an_empty_drive_and_the_serial_typed(box, monkeypatch):
    assert _refused(wp.check, "sdd", "SER-sdd") == "partitions"  # free, but holds a partition
    assert _refused(wp.check, "sda", "SER-sda") == "in_use_pool"
    assert _refused(wp.check, "sdc", "ser9") == "confirm"  # exactly as the drive says it
    assert _refused(wp.check, "sdc", "") == "confirm"
    assert _refused(wp.check, "sdc", "Test 16M") == "confirm"  # the model only when there is no serial
    assert wp.check("sdc", " SER9 ") == "sdc"
    box.idents["sdc"]["fstype"] = "zfs_member"  # udev's record of a pool's label
    assert _refused(wp.check, "sdc", "SER9") == "signatures"
    box.idents["sdc"]["fstype"] = ""
    monkeypatch.setattr(wp, "signatures", lambda dev: "dos")  # found on the drive itself
    assert _refused(wp.check, "sdc", "SER9") == "signatures"
    assert wp.check("sdc", "SER9", probe=False) == "sdc"  # what the screen offers reads no drive
    monkeypatch.setattr(wp, "signatures", lambda dev: "")
    box.idents["sdc"]["serial"] = ""
    assert wp.check("sdc", "Test 16M") == "sdc"
    box.idents["sdc"]["model"] = ""
    assert _refused(wp.check, "sdc", "") == "no_identity"
    box.idents["sdc"].update(serial="SER9", model="Test 16M")
    monkeypatch.setattr(wp, "edition_allows", lambda: False)  # Companion: the read-only parts only
    assert _refused(wp.check, "sdc", "SER9") == "edition"
    assert _refused(bi.start, "sdc", erase=True, confirm="SER9") == "edition"
    assert bi.running_count() == 0


def test_the_edition_rule_reads_the_feature_tables_column(monkeypatch):
    from backend.services import edition_features

    for column, allowed in (("os", True), ("linux", False), ("beside", False)):
        monkeypatch.setattr(edition_features, "column", lambda c=column: c)
        assert wp.edition_allows() is allowed


def test_signatures_are_what_blkid_says(monkeypatch, tmp_path):
    import subprocess

    from backend.services import drive_write_pass

    monkeypatch.setattr(dc, "DEV_DIR", str(tmp_path))
    answers = iter(
        [
            subprocess.CompletedProcess([], 2, "", ""),
            subprocess.CompletedProcess([], 0, "PTTYPE=gpt\n", ""),
            subprocess.CompletedProcess([], 0, "UUID=1\nTYPE=zfs_member\n", ""),
            subprocess.CompletedProcess([], 8, "", "cannot open"),
        ]
    )
    monkeypatch.setattr(drive_write_pass, "run_bounded", lambda cmd, **kw: next(answers))
    assert [drive_write_pass.signatures("sdc") for _ in range(4)] == ["", "gpt", "zfs_member", "unknown"]

    def missing(cmd, **kw):
        raise FileNotFoundError("blkid")

    monkeypatch.setattr(drive_write_pass, "run_bounded", missing)
    assert drive_write_pass.signatures("sdc") == "unknown"
    assert drive_write_pass.identities() == {}


# --- the result ------------------------------------------------------------------------------------
def _finished(**over):
    run = {
        "before": _snap(),
        "after": _snap(),
        "tests": [{"step": "test_1", "result": "passed", "lba": "-"}],
        "read": {"unreadable": 0},
        "write": {"errors": 0},
        "verify": {"errors": 0, "mismatched": 0},
    }
    run.update(over)
    return run


@pytest.mark.parametrize("attr", ["5", "187", "197", "198"])
def test_any_growth_in_the_deciding_counters_means_return(attr):
    verdict, reasons, _ = bi.result(_finished(after=_snap(**{attr: 1})))
    assert verdict == "return" and reasons == [{"key": f"grew_{attr}", "params": {"before": 0, "after": 1}}]


def test_the_other_rules():
    assert bi.result(_finished()) == ("ready", [], [])
    for over, key in (
        ({"read": {"unreadable": 2}}, "unreadable"),
        ({"write": {"errors": 1}}, "write_errors"),
        ({"verify": {"errors": 0, "mismatched": 3}}, "verify_errors"),
        ({"tests": [{"step": "test_2", "result": "failed", "lba": "9"}]}, "test_failed"),
        ({"after": {**_snap(), "smart_passed": False}}, "smart_failed"),
        ({"before": {"counts": {"media_errors": 0}}, "after": {"counts": {"media_errors": 4}}}, "grew_media_errors"),
        ({"after": {"counts": {"critical_warning": 4}}}, "nvme_warning"),
    ):
        verdict, reasons, _ = bi.result(_finished(**over))
        assert verdict == "return" and [r["key"] for r in reasons] == [key], over
    # damaged transfers point at the cable: said, but the drive itself is not sent back for it
    verdict, reasons, notes = bi.result(_finished(after=_snap(**{"199": 5})))
    assert verdict == "ready" and reasons == [] and notes == [{"key": "cable", "params": {"count": 4}}]
    # a self-test the drive would not run is no reason to return it, and nothing missing is growth
    assert bi.result(_finished(tests=[{"step": "test_1", "result": "not_run", "lba": "-"}]))[0] == "ready"
    assert bi.result(_finished(before={"counts": {}}, after=_snap(**{"5": 9})))[0] == "ready"


def test_snapshot_reads_the_deciding_counters_from_smartctl():
    doc = {
        "serial_number": "S1",
        "model_name": "M",
        "smart_status": {"passed": True},
        "ata_smart_attributes": {
            "table": [
                {"id": i, "name": str(i), "raw": {"value": v}}
                for i, v in ((5, 1), (187, 2), (197, 3), (198, 4), (199, 5), (9, 99))
            ]
        },
        "ata_smart_data": {"self_test": {"polling_minutes": {"extended": 1200}}},
    }
    snap = bi.snapshot_from(doc)
    assert snap["counts"] == {"5": 1, "187": 2, "197": 3, "198": 4, "199": 5} and snap["test_minutes"] == 1200
    nvme = bi.snapshot_from({"nvme_smart_health_information_log": {"media_errors": 2, "critical_warning": 0}})
    assert nvme["counts"] == {"media_errors": 2, "critical_warning": 0} and nvme["test_minutes"] is None


# --- whole runs ------------------------------------------------------------------------------------
def test_a_good_drive_runs_every_step_and_gets_a_certificate(box):
    run = bi.start("sdc", "ana")
    assert run["steps"] == bi.STEPS_READ and run["state"] == "running" and "stop" not in run and not run["erase"]
    _wait()
    certs = bi.certificates()["SER9"]
    cert = certs[0]
    assert cert["result"] == "ready" and cert["reasons"] == [] and cert["who"] == "ana"
    assert [t["result"] for t in cert["tests"]] == ["passed", "passed"]
    assert cert["read"]["unreadable"] == 0 and "READY TO USE" in cert["text"] and "SER9" in cert["text"]
    assert box.tests["started"] == [("sdc", "long"), ("sdc", "long")]
    assert bi.stored() == {}  # nothing left going or paused
    assert (box.dev / "sdc").read_bytes()[:4] == b"\x01" * 4  # nothing was written
    assert box.events[-1][0] == "info" and box.events[-1][1]["msg_key"] == "ev.burn_in_ready.msg"
    assert bi.timeline_events("SER9")[0]["text_key"] == "bi.timeline_ready"
    view = bi.view()
    sdc = next(d for d in view["drives"] if d["dev"] == "sdc")
    assert sdc["certificates"][0]["id"] == cert["id"] and sdc["burn_in"] is None and sdc["serial"] == "SER9"
    assert sdc["erase"] == {"ok": True, "why": "", "confirm": "SER9", "confirm_kind": "serial"}
    sdd = next(d for d in view["drives"] if d["dev"] == "sdd")
    assert sdd["erase"] == {"ok": False, "why": "partitions"}
    assert next(d for d in view["drives"] if d["dev"] == "sda")["erase"]["why"] == "in_use_pool"


def test_erasing_writes_the_pattern_reads_it_back_and_goes_through_the_door(box, monkeypatch):
    from backend import door

    calls = []
    real_via = door.via
    monkeypatch.setattr(door, "via", lambda op, here, **a: calls.append((op, a)) or real_via(op, here, **a))
    bi.start("sdc", erase=True, confirm="SER9")
    _wait()
    cert = bi.certificates()["SER9"][0]
    assert cert["result"] == "ready" and cert["steps"] == bi.STEPS_ERASE and cert["erase"] is True
    assert cert["write"]["errors"] == 0 and cert["verify"]["mismatched"] == 0
    spans = [a for op, a in calls if op == "drive_check.write_span"]
    assert [(a["phase"], a["start"]) for a in spans] == [
        (p, s) for p in ("write", "verify") for s in range(0, SIZE, 4 * MIB)
    ]
    assert all(a["confirm"] == "SER9" and a["dev"] == "sdc" for a in spans)
    data = (box.dev / "sdc").read_bytes()
    assert data[: len(wp.MARK)] == wp.MARK and data == wp.pattern(0, SIZE)
    assert struct.unpack(">Q", data[5 * wp.BLOCK + len(wp.MARK) : 5 * wp.BLOCK + len(wp.MARK) + 8])[0] == 5 * wp.BLOCK
    from backend.services import host_door

    for op, args in calls:
        if op == "drive_check.write_span":
            host_door._checked({"op": op, "args": args})


def test_a_place_that_reads_back_different_is_found(box, tmp_path):
    path = tmp_path / "disk"
    path.write_bytes(wp.pattern(0, 4 * MIB))
    with open(path, "r+b") as f:
        f.seek(3 * wp.BLOCK + 100)
        f.write(b"\x00")
    got = wp.work(str(path), 4 * MIB, 0, 4 * MIB, "verify")
    assert got == {"done": 4 * MIB, "errors": 0, "mismatched": 1, "bad": [0]}
    # a block written where another should be is caught by its position
    misplaced = wp.pattern(0, 2 * MIB) + wp.pattern(0, 2 * MIB)
    path.write_bytes(misplaced)
    got = wp.work(str(path), 4 * MIB, 0, 4 * MIB, "verify")  # pieces of 1 MiB here: the second half
    assert got["mismatched"] == 2 and got["bad"] == [2 * MIB, 3 * MIB]


def test_the_door_refuses_a_drive_whose_name_now_belongs_to_another(box):
    box.idents["sdc"]["serial"] = "SOMEONE-ELSE"  # after a restart sdc is another drive
    assert _refused(wp.span, "sdc", 0, 4 * MIB, "write", "SER9") == "confirm"
    assert (box.dev / "sdc").read_bytes()[:4] == b"\x01" * 4
    for bad in (
        (-4096, 4096, "write"),
        (0, 0, "write"),
        (0, wp.SPAN_MAX + 1, "write"),
        (100, 4096, "write"),
        (0, 4096, "erase"),
    ):
        with pytest.raises(ValueError):
            wp.span("sdc", bad[0], bad[1], bad[2], "SER9")


def test_the_door_operation_takes_exactly_its_arguments(box, monkeypatch, tmp_path):
    from backend.services import host_door

    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "audit.log"))
    good = {"dev": "sdc", "start": 0, "length": 4 * MIB, "phase": "write", "confirm": "SER9"}
    assert host_door.handle({"op": "drive_check.write_span", "args": good}, 0)["ok"] is True
    for bad in ({**good, "start": "0"}, {**good, "length": True}, {k: v for k, v in good.items() if k != "confirm"}):
        assert host_door.handle({"op": "drive_check.write_span", "args": bad}, 0)["ok"] is False
    reply = host_door.handle({"op": "drive_check.write_span", "args": {**good, "dev": "sda", "confirm": "SER-sda"}}, 0)
    assert reply["ok"] is False and reply["text"]["msg_key"] == "srv.burn_in_in_use_pool"


def test_a_failed_self_test_means_return_and_skips_the_hours_left(box):
    box.tests["result"] = "FAILED"
    bi.start("sdc", erase=True, confirm="SER9")
    _wait()
    cert = bi.certificates()["SER9"][0]
    assert cert["result"] == "return" and cert["reasons"][0] == {"key": "test_failed", "params": {"lba": "77"}}
    assert cert["skipped"] == ["read", "write", "verify", "test_2"]
    assert (box.dev / "sdc").read_bytes()[:4] == b"\x01" * 4  # not erased for nothing
    assert box.events[-1][0] == "warning" and box.events[-1][1]["msg_key"] == "ev.burn_in_return.msg"
    assert "RETURN IT" in cert["text"]


def test_a_drive_that_will_not_run_a_self_test_is_still_checked(box):
    box.tests["result"] = "refuse"
    bi.start("sdc")
    _wait()
    cert = bi.certificates()["SER9"][0]
    assert cert["result"] == "ready" and [t["result"] for t in cert["tests"]] == ["not_run", "not_run"]


def test_counters_that_grew_mean_return(box):
    box.snaps[:] = [_snap(), _snap(**{"197": 2})]
    bi.start("sdc")
    _wait()
    assert bi.certificates()["SER9"][0]["reasons"] == [{"key": "grew_197", "params": {"before": 0, "after": 2}}]


# --- pause, resume, restart -------------------------------------------------------------------------
def _paused_run(**over):
    run = {
        "key": "SER9",
        "dev": "sdc",
        "serial": "SER9",
        "model": "Test 16M",
        "size_bytes": SIZE,
        "who": "ana",
        "erase": False,
        "confirm": "",
        "steps": list(bi.STEPS_READ),
        "step": 2,
        "offset": 8 * MIB,
        "step_pct": 50,
        "state": "running",
        "why": "",
        "started": time.time() - 60,
        "before": _snap(),
        "tests": [{"step": "test_1", "result": "passed", "lba": "-"}],
        "read": {"unreadable": 0, "bad_places": [], "slowest_bps": None},
    }
    run.update(over)
    return run


def test_a_check_a_restart_interrupted_is_paused_and_resumes_where_it_was(box, monkeypatch):
    with open(bi.RUNS_FILE, "w") as f:
        json.dump({"SER9": _paused_run()}, f)
    paused = bi.stored()["SER9"]
    assert paused["state"] == "paused" and paused["why"] == "restart"
    assert next(d for d in bi.view()["drives"] if d["dev"] == "sdc")["burn_in"]["why"] == "restart"
    assert _refused(bi.start, "sdc") == "paused"  # not started over by accident
    starts = []
    real = dc.read_surface
    monkeypatch.setattr(
        dc, "read_surface", lambda live, path, tick=None: starts.append(live["read_bytes"]) or real(live, path, tick)
    )
    bi.resume("sdc", "ben")
    _wait()
    cert = bi.certificates()["SER9"][0]
    assert starts == [8 * MIB] and cert["result"] == "ready"
    assert [t["step"] for t in cert["tests"]] == ["test_1", "test_2"]  # the first test was not run again
    assert box.tests["started"] == [("sdc", "long")]
    assert _refused(bi.resume, "sdc") == "nothing_paused"


def test_stopping_pauses_and_resuming_with_erasing_ahead_needs_the_serial_again(box, monkeypatch):
    real = os.preadv

    def slow(fd, bufs, offset):
        time.sleep(0.03)
        return real(fd, bufs, offset)

    monkeypatch.setattr(dc.os, "preadv", slow)
    bi.start("sdc", erase=True, confirm="SER9")
    assert _refused(bi.start, "sdc") == "running"
    with pytest.raises(dc.NotNow):
        dc.start("sdc", also_running=bi.running_devs)  # the plain check does not run beside it
    deadline = time.time() + 10
    while (bi.stored()["SER9"]["step"] < 2 or bi.stored()["SER9"].get("offset", 0) == 0) and time.time() < deadline:
        time.sleep(0.01)
    assert bi.stop("sdc") is True
    _wait()
    paused = bi.stored()["SER9"]
    assert paused["state"] == "paused" and paused["why"] == "stopped" and paused["steps"][paused["step"]] == "read"
    assert 0 < paused["offset"] < SIZE and bi.stop("sdc") is False
    assert not any(e[1] and e[1].get("msg_key") == "ev.burn_in_paused.msg" for e in box.events)  # stopped by hand
    assert _refused(bi.resume, "sdc", confirm="nope") == "confirm"
    assert bi.stored()["SER9"]["state"] == "paused"
    monkeypatch.setattr(dc.os, "preadv", real)
    bi.resume("sdc", confirm="SER9")
    _wait()
    assert bi.certificates()["SER9"][0]["result"] == "ready"


def test_a_hot_drive_pauses_itself_and_it_is_said(box, monkeypatch):
    monkeypatch.setattr(Z_STATE, "cached_smart_data", {"sdc": (dc.heat_limit("sdc") + 1, "ok")})
    bi.start("sdc")
    _wait()
    paused = bi.stored()["SER9"]
    assert paused["state"] == "paused" and paused["why"] == "too_hot"
    assert box.events[-1][0] == "warning" and box.events[-1][1]["msg_key"] == "ev.burn_in_paused.msg"
    assert bi.discard("SER9") is True and bi.stored() == {} and bi.discard("SER9") is False


def test_a_drive_that_stops_answering_pauses(box, monkeypatch):
    import errno

    def gone(fd, bufs, offset):
        raise OSError(errno.ENODEV, "No such device")

    monkeypatch.setattr(dc.os, "preadv", gone)
    bi.start("sdc")
    _wait()
    paused = bi.stored()["SER9"]
    assert paused["why"] == "stopped_answering" and "No such device" in paused["why_params"]["error"]


def test_a_paused_check_of_a_drive_that_is_gone_can_be_discarded(box):
    with open(bi.RUNS_FILE, "w") as f:
        json.dump({"OLD1": _paused_run(key="OLD1", serial="OLD1", state="paused", why="stopped")}, f)
    orphans = bi.view()["orphans"]
    assert [o["key"] for o in orphans] == ["OLD1"] and "confirm" not in orphans[0]
    assert bi.discard("OLD1") is True and bi.view()["orphans"] == []


def test_checks_of_both_kinds_share_the_limit(box, monkeypatch):
    monkeypatch.setattr(dc, "MAX_AT_ONCE", 0)
    assert _refused(bi.start, "sdc") == "busy"


def test_the_time_estimate_follows_the_steps():
    run = _paused_run(step=0, step_pct=0, speeds={"read": 100e6}, size_bytes=int(1e12))
    run["before"] = {"test_minutes": 600}
    secs = bi.estimate(run)
    assert secs == pytest.approx(30 + 600 * 60 + 1e12 / 100e6 + 600 * 60 + 30)
    run.update(step=2, step_pct=50)
    assert bi.estimate(run) == pytest.approx(0.5e12 / 100e6 + 600 * 60 + 30)


# --- the API ---------------------------------------------------------------------------------------
def test_the_api(box, client, auth_headers):
    refused = client.post("/api/drives/sda/burn-in", headers=auth_headers)
    assert refused.status_code == 409 and refused.json()["error"] == "burn_in_in_use_pool"
    assert refused.json()["text"]["msg_key"] == "srv.burn_in_in_use_pool"
    wrong = client.post("/api/drives/sdc/burn-in/erase", json={"confirm": "x"}, headers=auth_headers)
    assert wrong.status_code == 409 and wrong.json()["error"] == "burn_in_confirm"
    started = client.post("/api/drives/sdc/burn-in", headers=auth_headers).json()
    assert started["status"] == "started" and started["run"]["who"] == "admin"
    _wait()
    assert client.post("/api/drives/sdc/burn-in/stop", headers=auth_headers).json() == {"stopped": False}
    assert client.post("/api/drives/burn-in/discard", json={"key": "SER9"}, headers=auth_headers).json() == {
        "discarded": False
    }
    sdc = next(d for d in client.get("/api/drives/check", headers=auth_headers).json()["drives"] if d["dev"] == "sdc")
    assert sdc["certificates"][0]["result"] == "ready"
    assert (
        client.post("/api/drives/sdc/burn-in/resume", json={}, headers=auth_headers).json()["error"]
        == "burn_in_nothing_paused"
    )


@pytest.mark.real_confirmations
def test_starting_is_confirmed_and_erasing_is_its_own_question(box, client, auth_headers):
    ask = client.post("/api/drives/sdc/burn-in", headers=auth_headers)
    assert ask.status_code == 428 and ask.json()["action"] == "disk.burn_in" and ask.json()["target"] == "sdc"
    ask = client.post("/api/drives/sdc/burn-in/erase", json={"confirm": "SER9"}, headers=auth_headers)
    assert ask.status_code == 428 and ask.json()["action"] == "disk.burn_in_erase"
    assert bi.running_count() == 0


@pytest.mark.real_confirmations
def test_resuming_asks_the_erasing_question_while_the_write_pass_is_ahead(box, client, auth_headers):
    """A paused erasing check is confirmed with the erasing words, not "Nothing is written to it"."""
    erasing = _paused_run(erase=True, steps=list(bi.STEPS_ERASE), step=1, state="paused", why="hot")
    with open(bi.RUNS_FILE, "w") as f:
        json.dump({"SER9": erasing}, f)
    assert bi.erasing_ahead("sdc") is True
    ask = client.post("/api/drives/sdc/burn-in/resume", json={"confirm": "SER9"}, headers=auth_headers)
    assert ask.status_code == 428 and ask.json()["action"] == "disk.burn_in_erase" and ask.json()["target"] == "sdc"
    past = {**erasing, "step": erasing["steps"].index("verify") + 1}
    with open(bi.RUNS_FILE, "w") as f:
        json.dump({"SER9": past}, f)
    assert bi.erasing_ahead("sdc") is False
    ask = client.post("/api/drives/sdc/burn-in/resume", json={}, headers=auth_headers)
    assert ask.status_code == 428 and ask.json()["action"] == "disk.burn_in"
    with open(bi.RUNS_FILE, "w") as f:
        json.dump({"SER9": _paused_run(state="paused")}, f)
    assert bi.erasing_ahead("sdc") is False and bi.erasing_ahead("sdzz") is False
    assert client.post("/api/drives/sdc/burn-in/resume", json={}, headers=auth_headers).json()["action"] == (
        "disk.burn_in"
    )
    assert bi.running_count() == 0


def test_the_storage_guide_says_what_the_code_does():
    """docs/STORAGE.md, "The full check of a new drive": its rules and numbers are the code's."""
    text = (Path(__file__).resolve().parents[1] / "docs" / "STORAGE.md").read_text(encoding="utf-8")
    for attr in bi.GROWTH_RETURNS[:4]:
        assert f"({attr})" in text, attr
    assert bi.CABLE == "199" and "Damaged transfers (199)" in text
    assert f"the last {bi.CERTS_KEPT} of each drive" in text
    assert wp.SPAN == 512 * 1024**2 and "before every\n512 MiB it writes" in text
    assert "**Ready to use**" in text and "**Return it**" in text


def test_where_the_door_runs_the_erase_check_and_the_spans_go_through_it(box, monkeypatch):
    from backend import door
    from backend.services import host_door

    calls = []
    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", lambda op, **a: calls.append((op, a)) or "sdc")
    bi._may_erase("sdc", "SER9")
    assert calls == [("drive_check.may_erase", {"dev": "sdc", "confirm": "SER9"})]
    host_door._checked({"op": calls[0][0], "args": calls[0][1]})
    monkeypatch.setattr(host_door, "AUDIT", str(box.tmp / "audit.log"))
    refused = host_door.handle({"op": "drive_check.may_erase", "args": {"dev": "sdd", "confirm": "SER-sdd"}}, 0)
    assert refused["ok"] is False and refused["text"]["msg_key"] == "srv.burn_in_partitions"


# --- the erase through the host door: a drive that drops out, a span that outlasts its answer -------
@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("[Errno 19] No such device", "other"),  # the drive dropped out in the door (ENODEV: kind "other")
        ("the door did not finish answering (TimeoutError)", "runtime"),  # the span outlasted its answer
    ],
)
def test_a_span_that_fails_in_the_door_pauses_and_tells(box, monkeypatch, message, kind):
    from backend import door

    def call(op, **a):
        if op == "drive_check.write_span":
            raise door.DoorError(message, kind)
        return "sdc"

    monkeypatch.setattr(door, "available", lambda sock=None: True)
    monkeypatch.setattr(door, "call", call)
    bi.start("sdc", erase=True, confirm="SER9")
    _wait()
    paused = bi.stored()["SER9"]
    assert paused["state"] == "paused" and paused["why"] == "stopped_answering"
    assert paused["steps"][paused["step"]] == "write" and message[:20] in paused["why_params"]["error"]
    assert json.loads(Path(bi.RUNS_FILE).read_text())["SER9"]["state"] == "paused"  # not left "running"
    assert box.events[-1][0] == "warning" and box.events[-1][1]["msg_key"] == "ev.burn_in_paused.msg"
    assert bi.running_count() == 0


def test_a_span_waits_for_the_one_still_writing_the_drive_and_ends_it(box, monkeypatch):
    """After an answer that did not come in time the door may still be writing: the next span asks
    it to end and waits for it, so two never write one drive at once."""
    import threading

    real = os.pwritev
    inside, most = [0], [0]
    held, release = threading.Event(), threading.Event()

    def pwritev(fd, bufs, offset):
        inside[0] += 1
        most[0] = max(most[0], inside[0])
        try:
            if offset == 0 and not held.is_set():
                held.set()
                release.wait(10)  # the first span hangs on a slow piece of the drive
            return real(fd, bufs, offset)
        finally:
            inside[0] -= 1

    monkeypatch.setattr(wp.os, "pwritev", pwritev)
    got = {}
    first = threading.Thread(target=lambda: got.setdefault("first", wp.span("sdc", 0, 4 * MIB, "write", "SER9")))
    first.start()
    assert held.wait(10)
    second = threading.Thread(target=lambda: got.setdefault("second", wp.span("sdc", 0, 4 * MIB, "write", "SER9")))
    second.start()
    deadline = time.time() + 10
    while not wp._writer("sdc").cancel.is_set() and time.time() < deadline:
        time.sleep(0.01)
    assert wp._writer("sdc").cancel.is_set() and "second" not in got
    release.set()
    first.join(10)
    second.join(10)
    assert got["first"]["done"] == MIB  # it ended after the piece it was on
    assert got["second"]["done"] == 4 * MIB and most[0] == 1
    assert (box.dev / "sdc").read_bytes()[: 4 * MIB] == wp.pattern(0, 4 * MIB)


def test_a_span_that_will_not_end_refuses_the_next_and_the_check_pauses(box, monkeypatch):
    monkeypatch.setattr(wp, "WAIT_SECS", 0.05)
    w = wp._writer("sdc")
    w.lock.acquire()  # a span that does not end (a drive stuck retrying a sector)
    try:
        assert _refused(wp.span, "sdc", 0, 4 * MIB, "write", "SER9") == "still_writing"
        assert w.cancel.is_set() and (box.dev / "sdc").read_bytes()[:4] == b"\x01" * 4
        bi.start("sdc", erase=True, confirm="SER9")
        _wait()
        paused = bi.stored()["SER9"]
        assert paused["why"] == "still_writing" and paused["steps"][paused["step"]] == "write"
        assert box.events[-1][1]["msg_key"] == "ev.burn_in_paused.msg"
    finally:
        w.lock.release()
    bi.resume("sdc", confirm="SER9")  # once it let go
    _wait()
    assert bi.certificates()["SER9"][0]["result"] == "ready"


def test_a_span_that_wrote_nothing_pauses_instead_of_going_round(box, monkeypatch):
    from backend import door

    real_via = door.via

    def via(op, here, **a):
        if op == "drive_check.write_span":
            return {"done": 0, "errors": 0, "mismatched": 0, "bad": []}
        return real_via(op, here, **a)

    monkeypatch.setattr(door, "via", via)
    bi.start("sdc", erase=True, confirm="SER9")
    _wait()
    assert bi.stored()["SER9"]["why"] == "still_writing"
