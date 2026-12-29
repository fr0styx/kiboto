"""The host door at three more places the web process could redirect (ADR 0006): going back to an
earlier version (OS9-DOOR-11), NFS exports (OS9-DOOR-15) and locked (WORM) snapshots (OS9-DOOR-21)."""

import json
import os
import time

import pytest

from backend import config, door
from backend.hardware.pal import generic_linux, worm_locks
from backend.hardware.pal_storage import GenericLinuxStorageAdapter, PlatformCapabilityError
from backend.services import data_snapshot, nfs_engine
from backend.services import native_update as nu


# --- update.back ---------------------------------------------------------------------------------------
def test_handing_back_never_follows_a_link_put_in_the_snapshots(tmp_path, monkeypatch):
    data = tmp_path / "data"
    snaps = data / "backups" / "pre-update"
    (snaps / "s1" / "sub").mkdir(parents=True)
    (snaps / "s1" / "sub" / "a.json").write_text("{}")
    (tmp_path / "system").mkdir()
    (tmp_path / "system" / "passwd").write_text("root")
    (snaps / "s1" / "away").symlink_to(tmp_path / "system")  # a folder swapped for a link
    given = []
    real_stat = os.stat

    def chown(p, u, g, dir_fd=None, follow_symlinks=True):
        assert isinstance(p, int) or (dir_fd is not None and follow_symlinks is False)
        given.append(p if isinstance(p, str) else "<top>")

    monkeypatch.setattr(nu.os, "chown", chown)
    monkeypatch.setattr(
        nu.os,
        "stat",
        lambda p, *a, **k: (
            os.stat_result((0o40700, 0, 0, 1, 999, 987, 0, 0, 0, 0)) if str(p) == str(data) else real_stat(p, *a, **k)
        ),
    )
    nu._hand_back(str(data))
    assert sorted(given) == ["<top>", "a.json", "away", "s1", "sub"]  # the link itself, never what it leads to
    assert "passwd" not in given


def test_going_back_only_to_a_kept_release_that_is_not_running(tmp_path, monkeypatch):
    rel = tmp_path / "releases"
    (rel / "2.1.2-a").mkdir(parents=True)
    (rel / "2.1.2-a" / "venv").symlink_to(tmp_path)
    (rel / "2.1.3-b").mkdir()
    (tmp_path / "current").symlink_to(rel / "2.1.3-b")
    snaps = [
        {"id": "old", "path": "/d/old", "kind": "update", "from_release": "2.1.2-a"},
        {"id": "now", "path": "/d/now", "kind": "update", "from_release": "2.1.3-b"},
        {"id": "gone", "path": "/d/gone", "kind": "update", "from_release": "2.0.1-x"},
    ]
    monkeypatch.setattr(data_snapshot, "list_snapshots", lambda d: snaps)
    monkeypatch.setattr(nu, "_code_for_going_back", lambda snap, prefix: str(rel / "2.1.2-a"))
    ran = []
    for refused in ("now", "gone", "nope"):
        with pytest.raises(nu.UpdateFailed, match="not available"):
            nu._start_back_here(refused, "/d", 8082, str(tmp_path), lambda c, timeout=30: ran.append(c) or (0, ""))
    assert not [c for c in ran if c[0] == "systemd-run"]
    nu._start_back_here("old", "/d", 8082, str(tmp_path), lambda c, timeout=30: ran.append(c) or (0, ""))
    assert [c for c in ran if c[0] == "systemd-run"][0][-3:] == ["/d/old", "/d", "8082"]


def test_a_snapshot_list_reads_no_pipe_or_link(tmp_path, monkeypatch):
    root = tmp_path / "backups" / "pre-update"
    (root / "a").mkdir(parents=True)
    (root / "a" / data_snapshot.MANIFEST).write_text(json.dumps({"kind": "update"}))
    (root / "b").mkdir()
    (root / "b" / data_snapshot.MANIFEST).symlink_to(root / "a" / data_snapshot.MANIFEST)
    (root / "c").mkdir()
    os.mkfifo(root / "c" / data_snapshot.MANIFEST)
    (root / "d").mkdir()
    (root / "d" / data_snapshot.MANIFEST).write_text("[1]")
    assert [s["id"] for s in data_snapshot.list_snapshots(str(tmp_path))] == ["a"]
    snap = root / "b"
    assert nu.back(str(snap), str(tmp_path), 8082, str(tmp_path), lambda *a, **k: (0, "")) == "not_reverted"


# --- nfs.apply -------------------------------------------------------------------------------------------
@pytest.fixture
def storage(tmp_path, monkeypatch):
    pool = tmp_path / "storage" / "tank"
    (pool / "media").mkdir(parents=True)
    (pool / "elsewhere").symlink_to("/etc")
    (pool / "via").symlink_to(pool)
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "storage"), raising=False)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [], raising=False)
    return pool


def test_the_door_exports_the_folder_it_checked_by_its_real_path(storage):
    media = str(storage / "media")
    assert nfs_engine.held_path(media) == media and nfs_engine.held_path(media + "/") == media
    for path in (
        str(storage / "elsewhere"),  # a link out of the storage folders
        str(storage / "via" / "media"),  # a link on the way, even one that stays inside
        str(storage / "media" / ".." / "media"),
        str(storage / "missing"),
        "/etc",
        "media",
    ):
        assert nfs_engine.held_path(path) == "", path
    eng = nfs_engine.NfsEngine.__new__(nfs_engine.NfsEngine)
    rule = nfs_engine.NfsExportRule(name="media", path=str(storage / "via" / "media"), clients="192.0.2.0/24")
    eng._exports = {"a": rule, "b": rule.model_copy(update={"path": media})}
    text = eng.generate_exports_file_content(inside_storage_only=True)
    exported = [line for line in text.splitlines() if line.startswith('"')]
    assert exported == [line for line in exported if line.startswith(f'"{media}" 192.0.2.0/24(')] and len(exported) == 1
    assert '"' + str(storage / "via" / "media") in eng.generate_exports_file_content()  # the web process's own view


def _record():
    with open(worm_locks.PATH) as f:
        return json.load(f)


# --- locked snapshots ----------------------------------------------------------------------------------
@pytest.fixture
def locked(tmp_path, monkeypatch):
    pool = tmp_path / "tank"
    (pool / "@shares" / "docs").mkdir(parents=True)
    monkeypatch.setattr(worm_locks, "FOLDER", str(tmp_path / "door-worm"))
    monkeypatch.setattr(worm_locks, "PATH", str(tmp_path / "door-worm" / "locks.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))  # the pools' folders are inside it
    monkeypatch.setenv(door.IN_DOOR, "1")
    adapter = GenericLinuxStorageAdapter()
    adapter._pool_path = str(pool)
    calls = []

    def run(cmd):
        calls.append(cmd)
        if "snapshot" in cmd:
            os.makedirs(cmd[-1], exist_ok=True)
        elif "delete" in cmd and os.path.exists(cmd[-1]):
            os.rmdir(cmd[-1])
        return 0, "", ""

    adapter._run_cmd = run
    return adapter, pool, calls


def test_a_compliance_lock_holds_when_its_file_is_removed(locked, monkeypatch):
    adapter, pool, calls = locked
    adapter._create_snapshot_here("tank", "docs", "keep", worm_mode="compliance", retention_days=99999)
    held = worm_locks.lock_for("tank", str(pool), "keep")
    assert held["mode"] == "compliance" and held["retention_until"] <= time.time() + 3650 * 86400 + 5
    assert oct(os.stat(worm_locks.PATH).st_mode & 0o777) == "0o600"
    os.remove(pool / "@snapshots" / ".keep.worm.json")  # the web process can write that folder
    monkeypatch.setattr(
        adapter, "_zfs_snapshots", lambda pool_id: [{"name": "keep", "zfs": "tank/docs@keep", "path": "/x"}]
    )
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        adapter._delete_snapshot_here("tank", "keep", break_glass=True, reason="tidying up")
    assert not [c for c in calls if c[:2] in (["zfs", "release"], ["zfs", "destroy"])]  # the hold stays


def test_a_lock_is_dropped_only_with_its_snapshot(locked):
    adapter, pool, calls = locked
    adapter._create_snapshot_here("tank", "docs", "gov", worm_mode="governance", retention_days=5)
    with pytest.raises(PlatformCapabilityError, match="Governance"):
        adapter._delete_snapshot_here("tank", "gov")
    assert worm_locks.lock_for("tank", str(pool), "gov")
    assert (
        adapter._delete_snapshot_here("tank", "gov", break_glass=True, reason="space for a restore")["status"]
        == "deleted"
    )
    assert worm_locks.lock_for("tank", str(pool), "gov") is None and _record()["locks"] == []


def test_a_lock_file_beside_the_snapshots_can_only_add_a_lock(locked):
    adapter, pool, calls = locked
    adapter._create_snapshot_here("tank", "docs", "plain")
    meta = {"snapshot_name": "plain", "worm_mode": "compliance", "retention_until": time.time() + 60}
    (pool / "@snapshots" / ".plain.worm.json").write_text(json.dumps(meta))
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        adapter._delete_snapshot_here("tank", "plain", break_glass=True, reason="tidying up")


def test_the_door_never_reads_a_lock_file_through_a_link(locked, tmp_path):
    adapter, pool, calls = locked
    adapter._create_snapshot_here("tank", "docs", "plain")
    elsewhere = tmp_path / "elsewhere.json"
    lock = {"snapshot_name": "other", "worm_mode": "compliance", "retention_until": time.time() + 60}
    elsewhere.write_text(json.dumps(lock) + " " * (1 << 20))  # big, and not this snapshot's own file
    (pool / "@snapshots" / ".plain.worm.json").symlink_to(elsewhere)
    assert adapter._delete_snapshot_here("tank", "plain")["status"] == "deleted"  # nothing read through it
    assert elsewhere.read_text().startswith(json.dumps(lock))  # the file it led to stays as it was
    assert not os.path.lexists(pool / "@snapshots" / ".plain.worm.json")  # the link itself went


def test_a_lock_file_that_is_not_json_does_not_stop_a_delete(locked):
    adapter, pool, calls = locked
    adapter._create_snapshot_here("tank", "docs", "plain")
    (pool / "@snapshots" / ".plain.worm.json").write_text("[1, 2]")
    assert adapter._delete_snapshot_here("tank", "plain")["status"] == "deleted"


def test_lock_files_are_taken_into_the_door_record_once(tmp_path, monkeypatch):
    monkeypatch.setattr(worm_locks, "FOLDER", str(tmp_path / "door-worm"))
    monkeypatch.setattr(worm_locks, "PATH", str(tmp_path / "door-worm" / "locks.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))  # the pools' folders are inside it
    snaps = tmp_path / "tank" / "@snapshots"
    snaps.mkdir(parents=True)
    far = time.time() + 10**9
    (snaps / ".a.worm.json").write_text(
        json.dumps({"snapshot_name": "a", "worm_mode": "compliance", "retention_until": far})
    )
    (snaps / ".b.worm.json").write_text(
        json.dumps({"snapshot_name": "other", "worm_mode": "compliance", "retention_until": far})
    )
    (snaps / ".c.worm.json").write_text("not json")
    (snaps / ".d.worm.json").symlink_to(snaps / ".a.worm.json")
    assert worm_locks.adopt_at_start([str(tmp_path / "tank"), str(tmp_path / "missing")]) == 1
    held = worm_locks.lock_for("tank", "", "a")
    assert held["retention_until"] <= time.time() + 3650 * 86400 + 5  # never longer than the page offers
    (snaps / ".a.worm.json").unlink()
    assert worm_locks.adopt_at_start([str(tmp_path / "tank")]) == 0 and worm_locks.lock_for("tank", "", "a")
    worm_locks.drop("tank", "", "a")
    assert worm_locks.lock_for("tank", "", "a") is None


def test_outside_the_door_nothing_of_roots_record_is_read(locked, monkeypatch):
    adapter, pool, calls = locked
    monkeypatch.delenv(door.IN_DOOR)
    adapter._create_snapshot_here("tank", "docs", "x", worm_mode="compliance", retention_days=3)
    assert not os.path.exists(worm_locks.PATH) and worm_locks.in_door("tank", "", "x", "/none") is None


def test_the_door_takes_the_lock_files_in_at_its_start(tmp_path, monkeypatch):
    from backend import door_places, runtime
    from backend.services import host_door

    monkeypatch.setattr(worm_locks, "FOLDER", str(tmp_path / "door-worm"))
    monkeypatch.setattr(worm_locks, "PATH", str(tmp_path / "door-worm" / "locks.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))  # the pools' folders are inside it
    monkeypatch.setattr(door_places, "live_pools", lambda mountinfo="": [])
    monkeypatch.setattr(runtime, "native", lambda: False)
    host_door._worm_at_start()
    assert not os.path.exists(worm_locks.PATH)  # never in a container
    monkeypatch.setattr(runtime, "native", lambda: True)
    host_door._worm_at_start()
    assert _record() == {"locks": []}
    monkeypatch.setattr(worm_locks, "adopt_at_start", lambda tops, **_kw: (_ for _ in ()).throw(OSError("read-only")))
    host_door._worm_at_start()  # said in the log; tried again at the next start


# --- OS10-STORAGE-6: a lock keyed to the snapshot's own identity -----------------------------------------
def _with_ids(adapter, calls):
    """btrfs answers each subvolume's UUID from a file inside it, so the UUID moves with a rename."""
    base = adapter._run_cmd

    def run(cmd):
        if cmd[:3] == ["btrfs", "subvolume", "show"]:
            calls.append(cmd)
            idf = os.path.join(cmd[3], ".id")
            if not os.path.isfile(idf):
                return 1, "", "not a subvolume"
            with open(idf) as f:
                return 0, f"x\n\tName: x\n\tUUID: {f.read()}\n\tParent UUID: -\n", ""
        if cmd[:2] == ["btrfs", "subvolume"] and "snapshot" in cmd:
            res = base(cmd)
            with open(os.path.join(cmd[-1], ".id"), "w") as f:
                f.write(f"uuid-{os.path.basename(cmd[-1])}")
            return res
        if cmd[:2] == ["btrfs", "subvolume"] and "delete" in cmd and os.path.isdir(cmd[-1]):
            calls.append(cmd)
            for n in os.listdir(cmd[-1]):
                os.remove(os.path.join(cmd[-1], n))
            os.rmdir(cmd[-1])
            return 0, "", ""
        return base(cmd)

    adapter._run_cmd = run


def test_a_locked_snapshot_renamed_first_is_still_refused(locked):
    adapter, pool, calls = locked
    _with_ids(adapter, calls)
    adapter._create_snapshot_here("tank", "docs", "keep", worm_mode="compliance", retention_days=30)
    assert worm_locks.lock_for("tank", str(pool), "keep")["ident"] == "uuid-keep"
    snaps = pool / "@snapshots"
    os.rename(snaps / "keep", snaps / "x")  # the web process can write that folder
    os.remove(snaps / ".keep.worm.json")
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        adapter._delete_snapshot_here("tank", "x", break_glass=True, reason="tidying up")
    assert os.path.isdir(snaps / "x") and not [c for c in calls if "delete" in c]
    adapter._create_snapshot_here("tank", "docs", "plain")  # an unlocked one still goes
    assert adapter._delete_snapshot_here("tank", "plain")["status"] == "deleted"


def test_an_older_lock_gets_its_snapshots_identity_at_the_doors_start_only(locked):
    adapter, pool, calls = locked
    _with_ids(adapter, calls)
    adapter._create_snapshot_here("tank", "docs", "old", worm_mode="compliance", retention_days=30)
    adapter._create_snapshot_here("tank", "docs", "other")
    worm_locks._save([{k: v for k, v in x.items() if k != "ident"} for x in worm_locks._load()])  # from before
    snaps = pool / "@snapshots"
    worm_locks.in_door("tank", str(pool), "other", str(snaps / ".other.worm.json"))  # a delete: names untrusted
    assert "ident" not in worm_locks.lock_for("tank", str(pool), "old")
    assert worm_locks.adopt_at_start([str(pool)], run=adapter._run_cmd) == 0
    assert worm_locks.lock_for("tank", str(pool), "old")["ident"] == "uuid-old"
    os.rename(snaps / "old", snaps / "y")
    with pytest.raises(PlatformCapabilityError, match="is locked until"):
        adapter._delete_snapshot_here("tank", "y")


def test_a_pools_lock_files_are_taken_in_when_the_pool_first_appears(tmp_path, monkeypatch):
    """A pool still locked (encrypted) at the door's first start is not missed for good."""
    monkeypatch.setattr(worm_locks, "FOLDER", str(tmp_path / "door-worm"))
    monkeypatch.setattr(worm_locks, "PATH", str(tmp_path / "door-worm" / "locks.json"))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))  # the pools' folders are inside it
    monkeypatch.setenv(door.IN_DOOR, "1")
    assert worm_locks.adopt_at_start([]) == 0 and _record() == {"locks": []}
    top = tmp_path / "vault"
    (top / "@snapshots").mkdir(parents=True)
    meta = {"snapshot_name": "a", "worm_mode": "compliance", "retention_until": time.time() + 600}
    (top / "@snapshots" / ".a.worm.json").write_text(json.dumps(meta))
    meta_b = dict(meta, snapshot_name="b")
    (top / "@snapshots" / ".b.worm.json").write_text(json.dumps(meta_b))
    assert worm_locks.in_door("vault", str(top), "a", str(top / "@snapshots" / ".a.worm.json"))  # first seen here
    os.remove(top / "@snapshots" / ".b.worm.json")
    assert (
        worm_locks.in_door("vault", str(top), "b", str(top / "@snapshots" / ".b.worm.json"))["worm_mode"]
        == "compliance"
    )
    assert _record()["pools"] == [str(top)]
    assert worm_locks.adopt_at_start([str(top)]) == 0  # once per pool


def test_a_lock_follows_a_renamed_pool(locked, monkeypatch):
    adapter, pool, calls = locked
    from backend.hardware.pal import pool_encryption, pool_registry

    worm_locks.add("tank", str(pool), "keep", "compliance", time.time() + 600, ident="1234")
    monkeypatch.setattr(adapter, "_rename_pool", lambda pool_id, new_name: {"status": "renamed", "name": new_name})
    monkeypatch.setattr(pool_registry, "rename", lambda old, new: None)
    monkeypatch.setattr(pool_encryption, "move_key", lambda old, new, **_kw: None)
    monkeypatch.setattr("backend.hardware.pal.generic_linux._not_for_luks", lambda *a, **_kw: None)
    adapter._rename_pool_here("tank", "vault")
    held = worm_locks.lock_for("vault", os.path.realpath(adapter.get_pool_path("vault")), "keep")
    assert held and held["pool_id"] == "vault"
    assert worm_locks.lock_for("elsewhere", "/none", "renamed", ident="1234")  # by its guid alone
    worm_locks.rename_pool("nothing", "else", "/none")  # no lock on that pool: nothing written


def test_a_zfs_snapshots_guid_is_its_identity(locked, monkeypatch):
    adapter, pool, calls = locked
    base = adapter._run_cmd
    adapter._run_cmd = lambda cmd: (0, "987654321\n", "") if cmd[:2] == ["zfs", "get"] else base(cmd)
    assert generic_linux._snapshot_ident(adapter._run_cmd, "tank/docs@keep", "") == "987654321"
    adapter._run_cmd = lambda cmd: (1, "", "no such snapshot") if cmd[:2] == ["zfs", "get"] else base(cmd)
    assert generic_linux._snapshot_ident(adapter._run_cmd, "tank/docs@keep", "") == ""
    assert generic_linux._snapshot_ident(adapter._run_cmd, "", str(pool / "nothing-here")) == ""


@pytest.mark.parametrize(
    "out,code,want",
    [
        ("s\n\tName: s\n\tUUID: \t\tab-12\n\tParent UUID: \tcd-34\n", 0, "ab-12"),
        ("s\n\tParent UUID: cd-34\n\tUUID: -\n", 0, ""),
        ("", 1, ""),
    ],
)
def test_a_btrfs_subvolumes_uuid_is_read_from_its_own_line(out, code, want):
    assert worm_locks.btrfs_ident("/p", lambda cmd: (code, out, "")) == want
