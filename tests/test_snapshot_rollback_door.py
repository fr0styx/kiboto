"""Kiboto OS: a share rolled back to a snapshot, or made snapshot-ready, by the root service
(snapshots.rollback, snapshots.convert): the web user can't swap subvolumes or move people's files."""

import time

import pytest

from backend import door
from backend.services import host_door
from backend.services import snapshot_service as ss


@pytest.fixture
def via_door(monkeypatch):
    asked = []
    monkeypatch.setattr(ss, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", lambda op, **kw: asked.append((op, kw)) or {"share": "media", "method": "swap"})
    return asked


def _wait_job(job_id):
    from backend.services.jobs import job_manager

    for _ in range(200):
        done = [j for j in job_manager.list(everyone=True)["history"] if j["id"] == job_id]
        if done:
            return done[0]
        time.sleep(0.02)
    raise AssertionError("the job did not finish")


def test_a_rollback_is_the_door_s_work(via_door):
    assert ss.rollback("media@auto-1") == {"share": "media", "method": "swap"}
    ((op, args),) = via_door
    assert op == "snapshots.rollback" and args["name"] == "media@auto-1" and args["pool_id"] == ""
    assert args["safety"].startswith("media@before-rollback-")
    with pytest.raises(ValueError):
        ss.rollback("media")  # not a share's snapshot: refused before asking


def test_a_rollback_in_the_background_follows_the_door_in_a_job(via_door):
    out = ss.rollback("media@auto-1", pool_id="tank", owner="ana", background=True)
    assert out["share"] == "media" and out["snapshot"] == "media@auto-1"
    assert out["safety_snapshot"].startswith("media@before-rollback-")  # the toast names it
    assert _wait_job(out["job_id"])["status"] == "done"
    assert via_door == [
        ("snapshots.rollback", {"name": "media@auto-1", "pool_id": "tank", "safety": out["safety_snapshot"]})
    ]


def test_the_door_takes_only_a_before_rollback_name(monkeypatch):
    seen = []
    monkeypatch.setattr(ss, "rollback", lambda name, **kw: seen.append(kw["safety"]) or {})
    monkeypatch.setattr(ss, "_pal", lambda: object())
    for bad in ("other@before-rollback-20261130-1200", "media@auto-1", "media@before-rollback-x"):
        with pytest.raises(ValueError):
            ss.rollback_here("media@auto-1", safety=bad)
    ss.rollback_here("media@auto-1", safety="media@before-rollback-20261130-1200")
    ss.rollback_here("media@auto-1")
    assert seen == ["media@before-rollback-20261130-1200", ""]


def test_a_door_failure_fails_the_job(monkeypatch):
    def refuse(op, **kw):
        raise door.DoorError("no room", kind="value")

    monkeypatch.setattr(ss, "_through_door", lambda: True)
    monkeypatch.setattr(door, "call", refuse)
    out = ss.rollback("media@auto-1", background=True)
    job = _wait_job(out["job_id"])
    assert job["status"] == "error"


def test_a_conversion_is_checked_here_then_done_by_the_door(monkeypatch, via_door, tmp_path):
    class Pal:
        def can_convert(self, path):
            return True

        def convert_to_subvolume(self, path):
            raise AssertionError("the web process converts nothing on the OS")

    monkeypatch.setattr(ss, "_pal", Pal)
    monkeypatch.setattr(ss, "share_root", lambda share, pal=None, pool_id=None: str(tmp_path / share))
    monkeypatch.setattr(ss, "_refuse_open_encrypted", lambda share: None)
    out = ss.convert("media", owner="ana")
    assert _wait_job(out["job_id"])["status"] == "done"
    assert via_door == [("snapshots.convert", {"share": "media"})]


def test_the_door_checks_the_share_again_and_keeps_the_old_folder(monkeypatch, tmp_path):
    old = tmp_path / "media.before-subvolume-1"
    old.mkdir()
    (old / "f").write_text("x")
    ok = {"convert": True}

    class Pal:
        def can_convert(self, path):
            return ok["convert"]

        def convert_to_subvolume(self, path, before_swap=None):
            return str(old)

    monkeypatch.setattr(ss, "_pal", Pal)
    monkeypatch.setattr(ss, "share_root", lambda share, pal=None, pool_id=None: str(tmp_path / share))
    monkeypatch.setattr("backend.services.share_quiet.apps_on", lambda root: [])
    res = ss.convert_here("media")
    assert res["share"] == "media" and res["kept"] == str(old) and str(old) in res["detail"]
    assert (old / "f").read_text() == "x"  # kept, never removed by the conversion
    ok["convert"] = False
    with pytest.raises(ValueError):
        ss.convert_here("media")


def test_the_operations_are_registered_with_room_to_finish():
    assert host_door.OPERATIONS["snapshots.rollback"].args == {
        "name": host_door.TEXT,
        "pool_id": host_door.TEXT,
        "safety": host_door.TEXT,
    }
    assert host_door.OPERATIONS["snapshots.convert"].args == {"share": host_door.TEXT}
    assert door.LONG["snapshots.rollback"] >= 3600 and door.LONG["snapshots.convert"] >= 3600
