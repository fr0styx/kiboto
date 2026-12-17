"""Tests for backend.services.sync_hub, backend.api.sync_hub, and two_way_sync pause gating (Wave 3: Sync app)."""

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException

import backend.config as config
from backend import helper_access, owned
from backend.api import sync_hub as api
from backend.auth import AuthenticatedPrincipal
from backend.fsutil import atomic_write_json
from backend.services import change_labels, cloud_folders, desktop_sync, path_access, sync_hub, two_way_sync


def _person(uid: str, *, role: str = "share_user", scopes: list[str] | None = None) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
        }
    )


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    data_dir = tmp_path / "data"
    share_root = tmp_path / "pool"
    data_dir.mkdir()
    share_root.mkdir()
    (share_root / "homes" / "alice").mkdir(parents=True)
    (share_root / "homes" / "bob").mkdir(parents=True)
    (share_root / "admin-only").mkdir(parents=True)
    rclone_conf = data_dir / "rclone.conf"
    rclone_conf.write_text(
        "[gdrive]\ntype = drive\n\n[work-od]\ntype = onedrive\n\n[bucket]\ntype = b2\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(config, "DATA_DIR", str(data_dir))
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(rclone_conf))
    monkeypatch.setattr(config, "WEBDAV_CONFIG_FILE", str(data_dir / "webdav_config.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(share_root))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(share_root)])
    monkeypatch.setattr(two_way_sync, "PAIRS_FILE", str(data_dir / "two_way_sync.json"))
    monkeypatch.setattr(two_way_sync, "_RUNNING", set())
    monkeypatch.setattr(
        cloud_folders,
        "visible",
        lambda u, r, a: [
            {
                "name": "gdrive",
                "owner": "",
                "kind": "cloud",
                "type": "drive",
                "is_mounted": True,
                "state": "connected",
            }
        ],
    )

    # Deterministic per-user path authorization for isolated tmp_path shares
    alice_home = str((share_root / "homes" / "alice").resolve())

    def _fake_checker(principal: Any, write: bool = False):
        if principal and "*" in (getattr(principal, "scopes", None) or []):
            return lambda _p: True
        uname = str(getattr(principal, "username", "") or "").lower()
        if uname == "alice":
            return lambda p: str(p).startswith(alice_home)
        return lambda _p: False

    def _fake_check(req_path: str, principal: Any, write: bool = False, allow_list: bool = False):
        if not _fake_checker(principal, write=write)(req_path):
            raise HTTPException(status_code=403, detail="Access denied to this folder.")

    monkeypatch.setattr(path_access, "indexed_path_checker", _fake_checker)
    monkeypatch.setattr(path_access, "check_user_path_access", _fake_check)
    return {
        "data": data_dir,
        "share": share_root,
        "alice_home": share_root / "homes" / "alice",
        "bob_home": share_root / "homes" / "bob",
    }


def _seed_pairs(data_dir: Path, pairs: dict[str, dict[str, Any]]) -> None:
    atomic_write_json(str(data_dir / "two_way_sync.json"), {"pairs": pairs})


def test_helper_access_and_change_labels():
    assert "/api/sync-hub" in helper_access.NEVER
    assert change_labels.SEGMENTS["sync-hub"] == "files"
    assert change_labels.area_of("/api/sync-hub/overview") == "files"


@pytest.mark.asyncio
async def test_roles_kid_and_guest_refused(env: dict[str, Path]):
    kid = _person("u-kid", role="kid", scopes=["shares:user_write"])
    guest = _person("u-guest", role="guest", scopes=["shares:user_write"])

    for principal in (kid, guest):
        with pytest.raises(HTTPException) as exc:
            await api.get_sync_overview(principal=principal)
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc:
            await api.resolve_sync_conflict(
                api.ResolveConflictIn(conflict_id="c1", resolution="keep_nas"),
                principal=principal,
            )
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc:
            await api.run_sync_pair("pair-1", principal=principal)
        assert exc.value.status_code == 403

        with pytest.raises(HTTPException) as exc:
            await api.pause_sync_pair(api.PausePairIn(paused=True), "pair-1", principal=principal)
        assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_overview_aggregation_per_user_filtering_and_zero_hdd_wakes(
    env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
):
    admin = _person("admin", role="admin", scopes=["*"])
    alice = _person("alice", role="share_user")
    pool_dir = "/mnt/sleeping-pool/Documents"
    alice_dir = str(env["alice_home"])
    bob_dir = str(env["bob_home"])

    _seed_pairs(
        env["data"],
        {
            "docs-drive": {
                "id": "docs-drive",
                "name": "Documents",
                "local": pool_dir,
                "remote": "gdrive:Docs",
                "every_hours": 4,
                "state": "active",
                "last_run": 1700000000.0,
                "last_result": "ok",
            },
            "photos-od": {
                "id": "photos-od",
                "name": "Photos",
                "local": "/mnt/sleeping-pool/Photos",
                "remote": "work-od:Photos",
                "every_hours": 6,
                "state": "active",
                "last_run": 1700000100.0,
                "last_result": "network timeout",
            },
            "alice-b2": {
                "id": "alice-b2",
                "name": "Alice Archive",
                "local": alice_dir,
                "remote": "bucket:Alice",
                "every_hours": 12,
                "state": "new",
                "last_run": None,
                "last_result": "",
            },
        },
    )
    atomic_write_json(
        str(env["data"] / "sync_hub_state.json"),
        {
            "paused_pairs": {"alice-b2": True},
            "ignore_filters": {"docs-drive": ["*.tmp", ".DS_Store"]},
            "directions": {"docs-drive": "two-way", "photos-od": "push"},
        },
    )
    atomic_write_json(
        str(env["data"] / "desktop_sync.json"),
        {
            "key": "sealed",
            "computers": {
                "DEV-1": {"owner": "admin", "name": "Work Laptop", "added_at": 1700000000.0},
                "DEV-2": {"owner": "alice", "name": "Alice Phone", "added_at": 1700000000.0},
            },
        },
    )
    atomic_write_json(
        str(env["data"] / "webdav_config.json"),
        {"enabled": True, "port": 8084, "read_only": False, "username": "admin"},
    )
    sync_hub.record_conflict(
        "docs-drive",
        "Documents",
        f"{pool_dir}/report.md",
        f"{pool_dir}/report.md.path2",
        source="cloud",
        source_label="Google Drive",
        nas_size=2048,
        nas_mtime=1700000500.0,
        other_size=2200,
        other_mtime=1700000600.0,
        conflict_id="conf-admin",
    )
    sync_hub.record_conflict(
        "alice-b2",
        "Alice Archive",
        f"{alice_dir}/notes.md",
        f"{alice_dir}/notes.md.path2",
        source="cloud",
        source_label="Backblaze B2",
        conflict_id="conf-alice",
    )
    sync_hub.record_conflict(
        "bob-pair",
        "Bob Secret",
        f"{bob_dir}/secret.md",
        f"{bob_dir}/secret.md.path2",
        source="device",
        source_label="Bob Laptop",
        conflict_id="conf-bob",
    )
    two_way_sync._RUNNING.add("docs-drive")

    # Guard against ANY filesystem probe touching the sleeping pool
    real_stat = os.stat
    real_lstat = os.lstat
    real_isdir = os.path.isdir
    real_listdir = os.listdir

    def _guard(fn):
        def wrapped(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)) and "/mnt/sleeping-pool" in os.fspath(path):
                raise AssertionError(f"HDD wake detected on {path}")
            return fn(path, *args, **kwargs)

        return wrapped

    monkeypatch.setattr(os, "stat", _guard(real_stat))
    monkeypatch.setattr(os, "lstat", _guard(real_lstat))
    monkeypatch.setattr(os.path, "isdir", _guard(real_isdir))
    monkeypatch.setattr(os, "listdir", _guard(real_listdir))

    ov = await api.get_sync_overview(principal=admin)
    assert ov["spindown_safe"] is True
    assert ov["is_syncing"] is True
    assert ov["active_count"] == 1
    assert ov["conflict_count"] == 3
    assert ov["capabilities"]["webdav_url"] == "/webdav/"
    assert ov["capabilities"]["can_manage_cloud"] is True
    assert ov["capabilities"]["can_resolve_conflicts"] is True

    by_id = {p["id"]: p for p in ov["cloud_pairs"]}
    assert by_id["docs-drive"]["provider"] == "Google Drive"
    assert by_id["docs-drive"]["status"] == "syncing"
    assert by_id["docs-drive"]["ignore_filters"] == ["*.tmp", ".DS_Store"]
    assert by_id["photos-od"]["provider"] == "OneDrive"
    assert by_id["photos-od"]["status"] == "error"
    assert by_id["photos-od"]["direction"] == "push"
    assert by_id["alice-b2"]["provider"] == "Backblaze B2"
    assert by_id["alice-b2"]["status"] == "paused"

    # Non-admin adult ONLY sees her own conflicts, her own readable cloud pairs, and her own devices
    alice_ov = await api.get_sync_overview(principal=alice)
    assert alice_ov["capabilities"]["can_manage_cloud"] is False
    assert [c["id"] for c in alice_ov["conflicts"]] == ["conf-alice"]
    assert [p["id"] for p in alice_ov["cloud_pairs"]] == ["alice-b2"]
    assert alice_ov["cloud_pairs"][0]["can_run"] is False
    assert [c["name"] for c in alice_ov["devices"]["syncthing"]["computers"]] == ["Alice Phone"]


@pytest.mark.asyncio
async def test_overview_live_syncthing_filters_folders_for_non_admins(
    env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
):
    admin = _person("admin", role="admin", scopes=["*"])
    alice = _person("alice", role="share_user")
    atomic_write_json(
        str(env["data"] / "desktop_sync.json"),
        {
            "key": "sealed",
            "computers": {
                "DEV-1": {"owner": "admin", "name": "Studio Mac"},
                "DEV-2": {"owner": "alice", "name": "Alice Book"},
            },
        },
    )

    class FakeClient:
        def call(self, method: str, path: str, params=None, body=None):
            if path == "/rest/system/status":
                return {"myID": "NAS-ID"}
            if path == "/rest/db/status":
                return {"state": "syncing", "needTotalItems": 3}
            if path == "/rest/system/connections":
                return {"connections": {"DEV-1": {"connected": True}, "DEV-2": {"connected": True}}}
            if path == "/rest/db/completion":
                return {"completion": 65}
            return {}

        def items(self, path: str):
            if path == "/rest/config/folders":
                return [
                    {
                        "id": "f-alice",
                        "label": "Alice Docs",
                        "path": "/data/homes/alice",
                        "devices": [{"deviceID": "DEV-2"}],
                    },
                    {
                        "id": "f-bob",
                        "label": "Bob Private",
                        "path": "/data/homes/bob",
                        "devices": [{"deviceID": "DEV-1"}, {"deviceID": "DEV-2"}],
                    },
                    {
                        "id": "f-internal",
                        "label": "Container Internal",
                        "path": "/unmapped/secret",
                        "devices": [{"deviceID": "DEV-2"}],
                    },
                ]
            if path == "/rest/config/devices":
                return [
                    {"deviceID": "NAS-ID", "name": "NAS"},
                    {"deviceID": "DEV-1", "name": "Studio Mac"},
                    {"deviceID": "DEV-2", "name": "Alice Book"},
                ]
            return []

    def fake_find():
        return {
            "Id": "cid1",
            "State": "running",
            "HostConfig": {"NetworkMode": "host"},
            "Mounts": [{"Type": "bind", "Source": str(env["share"]), "Destination": "/data", "RW": True}],
        }

    fake_find._sync_hub_mock = True  # type: ignore[attr-defined]
    monkeypatch.setattr(desktop_sync, "find_server", fake_find)
    monkeypatch.setattr(desktop_sync, "_client", lambda c: FakeClient())

    # Admin sees all 3 folders (mapped NAS path or container path)
    ov_admin = await api.get_sync_overview(principal=admin)
    assert len(ov_admin["devices"]["syncthing"]["folders"]) == 3

    # Non-admin adult (alice) ONLY sees her mapped NAS folder — never Bob's or /unmapped/secret
    ov_alice = await api.get_sync_overview(principal=alice)
    st = ov_alice["devices"]["syncthing"]
    assert len(st["folders"]) == 1
    assert st["folders"][0]["label"] == "Alice Docs"
    assert st["folders"][0]["path"] == str(env["alice_home"])
    assert len(st["computers"]) == 1
    assert st["computers"][0]["folders"] == ["Alice Docs"]

    # Refused error marks disconnected cleanly
    def fail_refused(c):
        raise desktop_sync.Refused("Key rejected")

    monkeypatch.setattr(desktop_sync, "_client", fail_refused)
    ov_ref = await api.get_sync_overview(principal=admin)
    assert ov_ref["devices"]["syncthing"]["connected"] is False
    assert "Key rejected" in ov_ref["devices"]["syncthing"]["problem"]

    # SyncError on find_server populates problem cleanly
    def fail_find():
        raise desktop_sync.SyncError("Docker offline")

    fail_find._sync_hub_mock = True  # type: ignore[attr-defined]
    monkeypatch.setattr(desktop_sync, "find_server", fail_find)
    ov_err = await api.get_sync_overview(principal=admin)
    assert "Docker offline" in ov_err["devices"]["syncthing"]["problem"]


@pytest.mark.asyncio
async def test_conflict_resolution_auth_symlinks_missing_and_exdev(
    env: dict[str, Path], monkeypatch: pytest.MonkeyPatch
):
    alice = _person("alice", role="share_user")
    alice_dir = env["alice_home"]
    bob_dir = env["bob_home"]
    like_calls: list[str] = []
    mkdir_calls: list[str] = []
    monkeypatch.setattr(owned, "like_folder", lambda p: like_calls.append(p) or True)
    real_make_dirs = owned.make_dirs
    monkeypatch.setattr(owned, "make_dirs", lambda p: mkdir_calls.append(p) or real_make_dirs(p))

    # 1. keep_nas removes conflict copy, keeps NAS file
    f_nas = alice_dir / "notes.txt"
    f_other = alice_dir / "notes.txt.path2"
    f_nas.write_text("nas-content", encoding="utf-8")
    f_other.write_text("cloud-content", encoding="utf-8")
    sync_hub.record_conflict("p1", "Notes", str(f_nas), str(f_other), conflict_id="c-nas")

    res1 = await api.resolve_sync_conflict(
        api.ResolveConflictIn(conflict_id="c-nas", resolution="keep_nas"),
        principal=alice,
    )
    assert res1["status"] == "ok"
    assert f_nas.read_text(encoding="utf-8") == "nas-content"
    assert not f_other.exists()

    # Re-resolving returns 409
    with pytest.raises(HTTPException) as exc_dup:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-nas", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_dup.value.status_code == 409

    # 2. keep_device replaces NAS file with other file & preserves ownership via owned.make_dirs/like_folder
    f_nas2 = alice_dir / "budget.csv"
    f_other2 = alice_dir / "budget.csv.sync-conflict"
    f_nas2.write_text("old-nas", encoding="utf-8")
    f_other2.write_text("new-device", encoding="utf-8")
    sync_hub.record_conflict(
        "p1", "Budget", str(f_nas2), str(f_other2), source="device", source_label="Laptop", conflict_id="c-dev"
    )

    res2 = await api.resolve_sync_conflict(
        api.ResolveConflictIn(conflict_id="c-dev", resolution="keep_device"),
        principal=alice,
    )
    assert res2["resolution"] == "keep_device"
    assert f_nas2.read_text(encoding="utf-8") == "new-device"
    assert not f_other2.exists()
    assert str(f_nas2) in like_calls
    assert str(alice_dir) in mkdir_calls

    # 3. keep_both keeps NAS file and handles EXDEV cross-device move cleanly
    f_nas3 = alice_dir / "plan.md"
    f_other3 = alice_dir / "plan.md.path2"
    f_nas3.write_text("nas-plan", encoding="utf-8")
    f_other3.write_text("cloud-plan", encoding="utf-8")
    sync_hub.record_conflict("p1", "Plan", str(f_nas3), str(f_other3), conflict_id="c-both")

    real_replace = os.replace
    exdev_calls = {"n": 0}

    def fake_exdev_replace(src: str, dst: str):
        if exdev_calls["n"] == 0 and src == str(f_other3):
            exdev_calls["n"] += 1
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(src, dst)

    with monkeypatch.context() as mp:
        mp.setattr(os, "replace", fake_exdev_replace)
        res3 = await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-both", resolution="keep_both"),
            principal=alice,
        )
    assert exdev_calls["n"] == 1
    assert f_nas3.read_text(encoding="utf-8") == "nas-plan"
    assert not f_other3.exists()
    kept = Path(res3["kept_path"])
    assert kept.exists()
    assert kept.read_text(encoding="utf-8") == "cloud-plan"
    assert "(sync copy " in kept.name

    # 4. Non-admin adult gets 403 on another user's home / restricted share
    bob_nas = bob_dir / "secret.txt"
    bob_other = bob_dir / "secret.txt.path2"
    bob_nas.write_text("bob-nas", encoding="utf-8")
    bob_other.write_text("bob-other", encoding="utf-8")
    sync_hub.record_conflict("p1", "Bob", str(bob_nas), str(bob_other), conflict_id="c-bob-sec")
    with pytest.raises(HTTPException) as exc_403:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-bob-sec", resolution="keep_device"),
            principal=alice,
        )
    assert exc_403.value.status_code == 403
    assert bob_nas.read_text(encoding="utf-8") == "bob-nas"

    # 5. Symlink target & symlink parent inside share are rejected with 400
    sym_file = alice_dir / "link.txt"
    sym_file.symlink_to(f_nas)
    sync_hub.record_conflict("p1", "Sym", str(sym_file), str(f_nas), conflict_id="c-sym")
    with pytest.raises(HTTPException) as exc_sym:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-sym", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_sym.value.status_code == 400

    sym_dir = alice_dir / "symdir"
    sym_dir.symlink_to(bob_dir)
    sync_hub.record_conflict("p1", "SymDir", str(sym_dir / "secret.txt"), str(f_nas), conflict_id="c-symdir")
    with pytest.raises(HTTPException) as exc_symd:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-symdir", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_symd.value.status_code == 400

    # 6. Missing source files return 404 instead of silently marking resolved
    sync_hub.record_conflict(
        "p1", "Missing", str(alice_dir / "gone.txt"), str(alice_dir / "gone.path2"), conflict_id="c-miss"
    )
    for mode in ("keep_nas", "keep_device", "keep_both"):
        with pytest.raises(HTTPException) as exc_miss:
            await api.resolve_sync_conflict(
                api.ResolveConflictIn(conflict_id="c-miss", resolution=mode),
                principal=alice,
            )
        assert exc_miss.value.status_code == 404

    # 7. Path traversal & outside-root rejection
    sync_hub.record_conflict("p1", "Bad", f"{alice_dir}/../../../etc/passwd", str(f_nas), conflict_id="c-trav")
    with pytest.raises(HTTPException) as exc_t:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-trav", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_t.value.status_code == 400

    sync_hub.record_conflict("p1", "Outside", "/etc/hostname", "/etc/hosts", conflict_id="c-out")
    with pytest.raises(HTTPException) as exc_o:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="c-out", resolution="keep_device"),
            principal=alice,
        )
    assert exc_o.value.status_code == 400

    # 8. Unknown conflict returns 404; invalid ID returns 400
    with pytest.raises(HTTPException) as exc_404:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="missing-id", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_404.value.status_code == 404

    with pytest.raises(HTTPException) as exc_bad:
        await api.resolve_sync_conflict(
            api.ResolveConflictIn(conflict_id="bad/id", resolution="keep_nas"),
            principal=alice,
        )
    assert exc_bad.value.status_code == 400


@pytest.mark.asyncio
async def test_pause_resume_run_pair_auth_and_scheduler_skip(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    admin = _person("admin", role="admin", scopes=["*"])
    alice = _person("alice", role="share_user", scopes=["shares:read", "shares:user_write"])
    backup_writer = _person("ops", role="share_user", scopes=["backup:write"])

    _seed_pairs(
        env["data"],
        {
            "docs": {
                "id": "docs",
                "name": "Documents",
                "local": str(env["share"]),
                "remote": "gdrive:Docs",
                "every_hours": 6,
                "state": "active",
                "last_run": 0.0,
            },
            "draft": {
                "id": "draft",
                "name": "Draft",
                "local": str(env["share"]),
                "remote": "gdrive:Draft",
                "every_hours": 6,
                "state": "new",
            },
        },
    )

    # Regular share_user adult CANNOT pause, resume, or trigger admin cloud pairs (403)
    with pytest.raises(HTTPException) as exc_ap:
        await api.pause_sync_pair(api.PausePairIn(paused=True), "docs", principal=alice)
    assert exc_ap.value.status_code == 403

    with pytest.raises(HTTPException) as exc_ar:
        await api.run_sync_pair("docs", principal=alice)
    assert exc_ar.value.status_code == 403

    # Admin or backup:write CAN pause pair -> two_way_sync.run_due() & run_now() MUST skip it!
    p1 = await api.pause_sync_pair(api.PausePairIn(paused=True), "docs", principal=backup_writer)
    assert p1["paused"] is True
    assert p1["pair_status"] == "paused"
    assert sync_hub.is_pair_paused("docs") is True
    assert two_way_sync.is_paused("docs") is True

    scheduled: list[str] = []
    assert two_way_sync.run_due(now=9999999999.0, start=scheduled.append) == []
    assert scheduled == []
    with pytest.raises(ValueError, match="paused"):
        two_way_sync.run_now("docs")

    # Running paused pair via Sync Hub returns 409
    with pytest.raises(HTTPException) as exc_p:
        await api.run_sync_pair("docs", principal=admin)
    assert exc_p.value.status_code == 409

    # Resume pair -> two_way_sync.run_due() schedules it again
    p2 = await api.pause_sync_pair(api.PausePairIn(paused=False), "docs", principal=admin)
    assert p2["paused"] is False
    assert p2["pair_status"] == "idle"
    assert two_way_sync.run_due(now=9999999999.0, start=scheduled.append) == ["docs"]
    assert scheduled == ["docs"]

    # Run in test mode returns simulated=True without spawning shell
    r1 = await api.run_sync_pair("docs", principal=admin)
    assert r1 == {"status": "queued", "pair_id": "docs", "simulated": True}

    # Unapproved pair returns 400
    with pytest.raises(HTTPException) as exc_u:
        await api.run_sync_pair("draft", principal=admin)
    assert exc_u.value.status_code == 400

    # Already running pair returns 409
    two_way_sync._RUNNING.add("docs")
    with pytest.raises(HTTPException) as exc_r:
        await api.run_sync_pair("docs", principal=admin)
    assert exc_r.value.status_code == 409
    two_way_sync._RUNNING.discard("docs")

    # Non-test mode starts background thread cleanly
    started_threads: list[str] = []

    class FakeThread:
        def __init__(self, target, args, daemon, name):
            self._name = name

        def start(self):
            started_threads.append(self._name)

    with monkeypatch.context() as mp:
        mp.setattr(sync_hub, "_in_test_mode", lambda: False)
        mp.setattr(sync_hub.threading, "Thread", FakeThread)
        r2 = await api.run_sync_pair("docs", principal=admin)
    assert r2 == {"status": "started", "pair_id": "docs", "simulated": False}
    assert started_threads == ["SyncHub-docs"]

    # Missing pair returns 404; invalid ID returns 400
    with pytest.raises(HTTPException) as exc_m:
        await api.run_sync_pair("unknown-pair", principal=admin)
    assert exc_m.value.status_code == 404

    with pytest.raises(HTTPException) as exc_mp:
        await api.pause_sync_pair(api.PausePairIn(paused=True), "unknown-pair", principal=admin)
    assert exc_mp.value.status_code == 404

    with pytest.raises(HTTPException) as exc_iv:
        await api.run_sync_pair("bad/pair", principal=admin)
    assert exc_iv.value.status_code == 400


@pytest.mark.asyncio
async def test_edge_cases_and_integrations(env: dict[str, Path], monkeypatch: pytest.MonkeyPatch):
    admin = _person("admin", role="admin", scopes=["*"])
    share = env["share"]

    # Corrupt JSON state/conflicts recover gracefully
    (env["data"] / "sync_hub_state.json").write_text("[]", encoding="utf-8")
    (env["data"] / "sync_conflicts.json").write_text("[]", encoding="utf-8")
    (env["data"] / "desktop_sync.json").write_text("[]", encoding="utf-8")
    (env["data"] / "webdav_config.json").write_text("[]", encoding="utf-8")

    paused_jobs: list[tuple[str, bool]] = []

    class FakeRclone:
        def get_sync_jobs(self):
            return [{"id": "job-pair", "status": "running"}]

        def get_sync_job(self, jid: str):
            return {"id": jid, "status": "running"} if jid == "job-pair" else None

        def pause_sync(self, jid: str, on: bool):
            paused_jobs.append((jid, on))
            return True

    class FakeWebdav:
        def is_running(self):
            return True

    from backend.services import rclone_engine, webdav_engine

    monkeypatch.setattr(rclone_engine, "_rclone_engine", FakeRclone())
    monkeypatch.setattr(webdav_engine, "_webdav_engine", FakeWebdav())

    _seed_pairs(
        env["data"],
        {
            "job-pair": {
                "id": "job-pair",
                "name": "Media",
                "local": str(share),
                "remote": "unknownremote:Media",
                "every_hours": 2,
                "state": "active",
                "direction": "invalid-dir",
            },
            "new-pair": {
                "id": "new-pair",
                "name": "Pending",
                "local": str(share),
                "remote": "gdrive:Pending",
                "every_hours": 6,
                "state": "new",
            },
        },
    )

    ov = await api.get_sync_overview(principal=admin)
    assert ov["devices"]["webdav"]["running"] is True
    by_id = {p["id"]: p for p in ov["cloud_pairs"]}
    assert by_id["job-pair"]["status"] == "syncing"
    assert by_id["job-pair"]["direction"] == "two-way"
    assert by_id["new-pair"]["status"] == "pending_preview"

    res_p = await api.pause_sync_pair(api.PausePairIn(paused=True), "job-pair", principal=admin)
    assert res_p["paused"] is True
    assert paused_jobs == [("job-pair", True)]

    with pytest.raises(HTTPException) as exc_bad_p:
        await api.pause_sync_pair(api.PausePairIn(paused=True), "bad/id", principal=admin)
    assert exc_bad_p.value.status_code == 400

    with pytest.raises(ValueError):
        sync_hub.record_conflict("p1", "Bad", str(share / "a.txt"), str(share / "b.txt"), conflict_id="bad/id")
    with pytest.raises(ValueError):
        sync_hub.resolve_conflict("c1", "invalid_mode", admin)

    f_nas = env["alice_home"] / "doc.txt"
    f_nas.write_text("v1", encoding="utf-8")
    first_copy = Path(sync_hub._unique_copy_path(str(f_nas)))
    first_copy.write_text("existing-copy", encoding="utf-8")
    second_copy = Path(sync_hub._unique_copy_path(str(f_nas)))
    assert second_copy.name.endswith("-2).txt")

    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    assert sync_hub._allowed_roots() == [str(share)]

    with pytest.raises(ValueError):
        sync_hub._checked_conflict_path(str(share / "bad\x00name"), admin)
