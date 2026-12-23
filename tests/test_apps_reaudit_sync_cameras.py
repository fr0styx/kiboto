"""Regression tests for Sync Hub, two_way_sync, Cameras, Frigate alerts, and camera push URLs."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend import owned
from backend.auth import AuthenticatedPrincipal
from backend.services import cameras, frigate_events, notifications, sync_hub, two_way_sync, web_push


def _admin():
    return AuthenticatedPrincipal(user_id="u1", username="admin", role_id="superadmin", scopes=["*"])


@pytest.fixture()
def sync_env(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    share_dir = tmp_path / "share"
    share_dir.mkdir()
    monkeypatch.setattr(two_way_sync, "PAIRS_FILE", str(data_dir / "two_way_sync.json"))
    monkeypatch.setattr(two_way_sync, "WORKDIR", str(data_dir / "bisync"))
    monkeypatch.setattr(sync_hub, "_state_file", lambda: str(data_dir / "sync_hub_state.json"))
    monkeypatch.setattr(sync_hub, "_conflicts_file", lambda: str(data_dir / "sync_conflicts.json"))
    monkeypatch.setattr(sync_hub, "_in_test_mode", lambda: False)
    monkeypatch.setattr(owned, "like_folder", lambda p: True)
    monkeypatch.setattr(owned, "make_dirs", lambda p: os.makedirs(p, exist_ok=True))
    monkeypatch.setattr(
        sync_hub,
        "_checked_conflict_path",
        lambda raw, principal: os.path.abspath(raw),
    )
    two_way_sync._RUNNING.clear()
    return tmp_path, data_dir, share_dir


def test_bisync_conflict_resolution_restores_original_filenames(sync_env):
    _, _, share = sync_env
    admin = _admin()

    # 1. keep_nas: unlink .path2 and rename <file>.path1 -> <file>
    p1 = share / "report.txt.path1"
    p2 = share / "report.txt.path2"
    p1.write_text("nas-v", encoding="utf-8")
    p2.write_text("cloud-v", encoding="utf-8")
    sync_hub.record_conflict("p1", "Docs", str(p1), str(p2), conflict_id="conf-keep-nas")
    res1 = sync_hub.resolve_conflict("conf-keep-nas", "keep_nas", admin)
    orig1 = share / "report.txt"
    assert res1["kept_path"] == str(orig1)
    assert orig1.read_text(encoding="utf-8") == "nas-v"
    assert not p1.exists()
    assert not p2.exists()

    # 2. keep_device: move .path2 -> <file> and unlink .path1
    p1b = share / "notes.md..path1"
    p2b = share / "notes.md..path2"
    p1b.write_text("nas-old", encoding="utf-8")
    p2b.write_text("cloud-new", encoding="utf-8")
    sync_hub.record_conflict("p1", "Docs", str(p1b), str(p2b), conflict_id="conf-keep-dev")
    res2 = sync_hub.resolve_conflict("conf-keep-dev", "keep_device", admin)
    orig2 = share / "notes.md"
    assert res2["kept_path"] == str(orig2)
    assert orig2.read_text(encoding="utf-8") == "cloud-new"
    assert not p1b.exists()
    assert not p2b.exists()

    # 3. keep_both: rename .path1 -> <file>, move .path2 -> <stem> (sync copy <ts>)<ext> (preserving original ext!)
    p1c = share / "budget.csv.path1"
    p2c = share / "budget.csv.path2"
    p1c.write_text("nas-csv", encoding="utf-8")
    p2c.write_text("cloud-csv", encoding="utf-8")
    sync_hub.record_conflict("p1", "Docs", str(p1c), str(p2c), conflict_id="conf-keep-both")
    res3 = sync_hub.resolve_conflict("conf-keep-both", "keep_both", admin)
    orig3 = share / "budget.csv"
    kept3 = res3["kept_path"]
    assert orig3.read_text(encoding="utf-8") == "nas-csv"
    assert kept3.endswith(".csv") and ".path1" not in kept3 and "(sync copy " in kept3
    assert Path(kept3).read_text(encoding="utf-8") == "cloud-csv"
    assert not p1c.exists()
    assert not p2c.exists()


def test_sleeping_drive_cooldown_coalescing_and_waiting_drive_status(sync_env, monkeypatch):
    _, _, share = sync_env
    pair = two_way_sync.save_pair("sleepy", "Sleepy", str(share), "drive:sleepy", every_hours=1, check=lambda x: x)
    two_way_sync._update(pair["id"], state="active", baseline=True, last_run=0)
    monkeypatch.setattr(
        two_way_sync,
        "_blocked",
        lambda p: "The folder's disk is asleep; the sync waits until it wakes",
    )

    # First run records blocked history and sets last_blocked_at + waiting_drive code
    out1 = two_way_sync.run_now("sleepy")
    assert out1["last_result_code"] == two_way_sync.WAITING_DRIVE
    assert out1["last_blocked_at"] > 0

    # Second identical blocked run coalesces into the single history entry (never floods)
    two_way_sync.run_now("sleepy")
    hist = two_way_sync.list_history()
    assert len(hist) == 1
    assert hist[0]["status"] == "blocked"

    # run_due backs off during cooldown window (e.g. 60s later) and resumes after cooldown
    blocked_at = float(two_way_sync.get_pair("sleepy")["last_blocked_at"])
    started_early: list[str] = []
    assert two_way_sync.run_due(now=blocked_at + 60, start=started_early.append) == []
    started_later: list[str] = []
    assert two_way_sync.run_due(
        now=blocked_at + two_way_sync.BLOCKED_COOLDOWN_SECS + 1, start=started_later.append
    ) == ["sleepy"]

    # sync_hub overview shows status="waiting_drive" (not "error") and failed_count=0
    monkeypatch.setattr(sync_hub, "_syncthing_overview", lambda *a, **k: {"computers": [], "folders": []})
    monkeypatch.setattr(sync_hub, "_webdav_overview", lambda *a, **k: {"proxy_url": "/webdav/"})
    monkeypatch.setattr(sync_hub.cloud_folders, "visible", lambda *a, **k: [])
    monkeypatch.setattr(sync_hub.remote_guard, "conf_sections", lambda *a, **k: {})
    monkeypatch.setattr(sync_hub, "_active_rclone_jobs", lambda: {})
    ov = sync_hub.get_overview(_admin())
    assert ov["failed_count"] == 0
    assert ov["cloud_pairs"][0]["status"] == "waiting_drive"

    # retry_failed_pairs skips healthy waiting_drive pairs
    retried = sync_hub.retry_failed_pairs(_admin())
    assert retried["started"] == 0


def test_run_pair_and_preview_check_blocked_before_hold_or_check_folder(sync_env, monkeypatch):
    _, _, share = sync_env
    pair = two_way_sync.save_pair("locked", "Locked", str(share), "drive:locked", check=lambda x: x)
    two_way_sync._update(pair["id"], state="active", baseline=True)
    monkeypatch.setattr(
        two_way_sync,
        "_blocked",
        lambda p: "The folder is an encrypted folder and is locked; the sync waits until it is unlocked",
    )
    monkeypatch.setattr(
        two_way_sync,
        "check_folder",
        lambda pid: pytest.fail("check_folder must not run on a locked/asleep folder"),
    )
    monkeypatch.setattr(
        two_way_sync,
        "_hold",
        lambda p, k: pytest.fail("_hold must not run on a locked/asleep folder"),
    )

    with pytest.raises(sync_hub.SyncConflictError, match="locked"):
        sync_hub.run_pair("locked", _admin())
    assert two_way_sync.get_pair("locked")["state"] == "active"
    assert two_way_sync.get_pair("locked")["last_result_code"] == two_way_sync.FOLDER_LOCKED

    with pytest.raises(sync_hub.SyncConflictError, match="locked"):
        sync_hub.preview_pair("locked", _admin())
    assert two_way_sync.get_pair("locked")["state"] == "active"


def test_all_conflicts_beyond_20_are_ingested_and_newer_wins_gets_speed_flags(sync_env, monkeypatch):
    _, _, share = sync_env
    pair = two_way_sync.save_pair("many", "Many", str(share), "drive:many", check=lambda x: x)
    two_way_sync._update(pair["id"], state="active", baseline=False)

    # Create 25 conflict pairs on disk
    lines = []
    for i in range(25):
        name = f"doc_{i:02d}.txt"
        (share / f"{name}.path1").write_text("a", encoding="utf-8")
        (share / f"{name}.path2").write_text("b", encoding="utf-8")
        lines.append(f"NOTICE: - New or changed in both paths - {name}")

    ingested: list[str] = []
    monkeypatch.setattr(two_way_sync, "_CONFLICT_RECORDER", lambda p, n, o, **kw: ingested.append(n))
    monkeypatch.setattr(two_way_sync, "_hold", lambda p, k: os.open(str(share), os.O_RDONLY))
    monkeypatch.setattr(two_way_sync.held_folder, "still", lambda fd, path: True)
    monkeypatch.setattr(two_way_sync, "_to_the_folders_people", lambda p: None)
    monkeypatch.setattr(two_way_sync, "_log_finished", lambda p: None)

    seen_cmds: list[list[str]] = []

    def fake_run(cmd, **kwargs):
        seen_cmds.append(list(cmd))
        out = "\n".join(lines) if "bisync" in cmd else ""
        return SimpleNamespace(returncode=0, stdout=out, stderr="")

    two_way_sync.run_now("many", run=fake_run)
    # All 25 conflicts were ingested (not truncated at 20!)
    assert len(ingested) == 25
    # Initial _newer_wins rclone copy commands received sync_speed --log-file / --stats flags
    copy_cmds = [c for c in seen_cmds if "copy" in c]
    assert len(copy_cmds) == 2
    for cmd in copy_cmds:
        assert any(a.startswith("--log-file=") for a in cmd)
        assert any(a.startswith("--stats=") for a in cmd)


def test_cameras_base_cache_event_id_validation_and_push_url(monkeypatch):
    cameras.clear_base_cache()
    find_calls = {"n": 0}

    def fake_find():
        find_calls["n"] += 1
        return {"Id": "c1", "Image": "ghcr.io/blakeblackshear/frigate:stable", "State": "running"}

    monkeypatch.setattr(cameras, "find_frigate", fake_find)
    monkeypatch.setattr("backend.services.app_networks._me", lambda: {})
    monkeypatch.setattr("backend.services.app_wiring_write.api_base", lambda c, port, me: "http://172.30.9.5:5000")

    # Repeated calls within TTL only query Docker once
    assert cameras._base(now=100.0) == "http://172.30.9.5:5000"
    assert cameras._base(now=110.0) == "http://172.30.9.5:5000"
    assert find_calls["n"] == 1

    # Connection error invalidates the cache
    class FailTransport(httpx.BaseTransport):
        def handle_request(self, request):
            raise httpx.ConnectError("down", request=request)

    monkeypatch.setattr(cameras, "TRANSPORT", FailTransport())
    with pytest.raises(cameras.CamerasError):
        cameras._get("/api/config")
    assert cameras._BASE_CACHE["url"] == ""

    # "." and ".." are rejected by _EVENT
    assert cameras.event_row({"id": ".", "camera": "front_door"}) is None
    assert cameras.event_row({"id": "..", "camera": "front_door"}) is None
    with pytest.raises(cameras.NotFound):
        cameras.thumbnail(".")
    with pytest.raises(cameras.NotFound):
        cameras.thumbnail("..")

    # All 7 Frigate labels are supported
    assert set(cameras.LABELS) == {"person", "car", "dog", "cat", "bicycle", "motorcycle", "bird"}

    # _push_camera passes url="/#/cameras"
    pushed: list[dict] = []
    monkeypatch.setattr(web_push, "subscriptions", lambda: [{"user": "admin"}])
    monkeypatch.setattr(notifications, "_may_see_camera", lambda u, c: True)
    monkeypatch.setattr(
        "backend.services.notif_prefs.user_of",
        lambda u: {"username": u, "role_id": "superadmin"},
    )
    monkeypatch.setattr("backend.services.notif_prefs.saved", lambda u: {})
    monkeypatch.setattr(
        web_push,
        "notify",
        lambda title, body, **kw: pushed.append({"title": title, "body": body, **kw}) or {"ep": 201},
    )
    assert notifications._push_camera("front_door", "Person", "Seen", "info") == ["admin"]
    assert pushed[0]["url"] == "/#/cameras"


def test_frigate_check_connection_uses_supplied_url_and_validates():
    seen: list[str] = []

    def fake_get(u: str):
        seen.append(u)
        return {"cameras": {"porch": {}}} if u.endswith("/api/config") else "0.16.3"

    res = frigate_events.check_connection(get=fake_get, url="http://192.168.1.50:5000/")
    assert res == {"ok": True, "version": "0.16.3", "cameras": ["porch"]}
    assert seen == ["http://192.168.1.50:5000/api/config", "http://192.168.1.50:5000/api/version"]

    bad = frigate_events.check_connection(get=fake_get, url="file:///etc/passwd")
    assert bad["ok"] is False
    assert "http://" in bad["error"]
