"""smallfix-2: a helper is never asked to set up two-step sign-in and gets no Getting started list
(the server refuses helpers both); an empty folder Kib reads counts as read for Files' kind counts;
the replace guide's swap time comes only from the pool's own last rebuild or full check, never a
guess. Nothing here reads or wakes a drive."""

import json
import sqlite3
import time
from types import SimpleNamespace

import pytest

from backend import mfa_policy, users_db
from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal.base import PlatformCapabilityError, PoolMember, StoragePool
from backend.hardware.pal.scrub_parse import parse_btrfs_scrub, parse_zpool_last_rebuild, parse_zpool_scan, took_secs
from backend.services import drive_check as dc
from backend.services import drive_replace_guide as rg
from backend.services import getting_started, helper_accounts, kind_counts, rag_engine

DAY = 86400
FROZEN = 1_797_200_000  # a fixed "now" (December 2026)
ENDED = "Sun Dec 14 03:00:01 2026"


# --- a helper and two-step sign-in ----------------------------------------------------------------


@pytest.fixture
def policy(tmp_path, monkeypatch):
    monkeypatch.setattr(mfa_policy, "POLICY_FILE", str(tmp_path / "mfa_policy.json"))
    monkeypatch.setattr(mfa_policy, "CACHE_SECS", 0.0)  # every look reads the file
    mfa_policy.set_required_roles([])
    yield mfa_policy
    mfa_policy.set_required_roles([])


@pytest.fixture
def helper():
    made = helper_accounts.add("Den Fixer", "24h", note="router trouble", made_by="admin")
    row = made["helper"]
    tok = users_db.create_user_session(row["id"], row["username"], ip="192.0.2.41")
    return {**row, "h": {"Authorization": f"Bearer {tok}"}}


def test_the_helper_role_is_never_required_to_use_two_step_sign_in(client, auth_headers, policy):
    assert policy.set_required_roles(["helper", "kid"]) == ["kid"]
    r = client.put("/api/security/mfa-policy", json={"required_roles": ["helper"]}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["required_roles"] == []
    # a rule file written before names the helper role: it is left out all the same
    with open(policy.POLICY_FILE, "w", encoding="utf-8") as fh:
        json.dump({"required_roles": ["helper", "share_user"]}, fh)
    assert policy.required_roles() == frozenset({"share_user"})


def test_a_helper_is_not_held_at_two_step_set_up(client, policy, helper):
    with open(policy.POLICY_FILE, "w", encoding="utf-8") as fh:
        json.dump({"required_roles": ["helper"]}, fh)
    me = client.get("/api/auth/me", headers=helper["h"])
    assert me.status_code == 200 and me.json()["mfa_setup_required"] is False
    assert client.get("/api/system/info", headers=helper["h"]).json().get("error") != "mfa_setup_required"
    assert not policy.account_needs_setup({"role_id": "helper", "mfa_enabled": 0, "password_hash": "x"})
    assert not policy.setup_pending({"role_id": "helper", "user_id": helper["id"]}, users_db.get_user_by_id)


def test_a_helper_gets_no_getting_started_list(client, helper):
    r = client.get("/api/setup/checklist", headers=helper["h"])
    assert r.status_code == 200
    assert r.json() == {"items": [], "done": 0, "total": 0, "complete": True}
    # everyone else's list is as before: their own password is on it
    others = getting_started.checklist("sam", scopes=["shares:read"], role="share_user")["items"]
    assert "password" in [i["id"] for i in others]


# --- Files' kind counts: an empty folder Kib reads is read ----------------------------------------


@pytest.fixture
def files_home(monkeypatch, tmp_path):
    from backend import config, fsutil, places

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/user/homes")
    monkeypatch.setattr(fsutil, "protected_dirs", lambda: ["/mnt/user/appdata"])
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)


def test_an_empty_folder_kib_reads_does_not_hold_the_counts_back(files_home, monkeypatch, tmp_path):
    from tests.test_filescv_f_home import FILES, _admin, _index

    watched = ("/mnt/user/Photos", "/mnt/user/Films", "/mnt/user/Empty")
    engine = _index(tmp_path, FILES, read=["/mnt/user/Photos", "/mnt/user/Films"], watched=watched)
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", engine)
    # an index from before the mark (no table yet): no count, as before
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] is None
    conn = sqlite3.connect(engine.db_path)
    conn.execute("CREATE TABLE folders_read_empty (folder_path TEXT PRIMARY KEY, read_at REAL NOT NULL)")
    conn.commit()
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] is None  # Empty not read through yet
    conn.execute("INSERT INTO folders_read_empty (folder_path, read_at) VALUES ('/mnt/user/Empty', 1)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] == 3


def test_a_full_pass_marks_an_empty_folder_and_forgetting_clears_it(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_engine, "RAG_CONFIG_PATH", str(tmp_path / "rag_config.json"))
    engine = rag_engine.RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    empty, docs = tmp_path / "Empty", tmp_path / "Docs"
    empty.mkdir()
    docs.mkdir()
    (docs / "notes.txt").write_text("Bins go out on Tuesday.\n")
    cfg = dict(engine.get_config(), embedding_model="kiboto_lexical_384d", respect_standby=False)
    monkeypatch.setattr(engine, "get_config", lambda: cfg)

    def marks():
        conn = sqlite3.connect(tmp_path / "rag.db")
        try:
            return {r[0] for r in conn.execute("SELECT folder_path FROM folders_read_empty")}
        finally:
            conn.close()

    try:
        engine.index_directory(str(empty), respect_standby=False, max_files=0)
        engine.index_directory(str(docs), respect_standby=False, max_files=0)
        assert marks() == {str(empty)}  # Docs has its rollup instead
        conn = sqlite3.connect(tmp_path / "rag.db")
        try:
            assert kind_counts._all_read(conn, [str(empty), str(docs)])
            assert not kind_counts._all_read(conn, [str(tmp_path / "Never")])
        finally:
            conn.close()
        # a folder that is no longer empty loses its mark at its next pass
        (empty / "list.txt").write_text("Milk, eggs.\n")
        engine.index_directory(str(empty), respect_standby=False, max_files=0)
        assert marks() == set()
        (empty / "list.txt").unlink()
        engine.index_directory(str(empty), respect_standby=False, max_files=0)
        assert marks() == {str(empty)}
        engine.forget_folder(str(empty))
        assert marks() == set()
        engine.note_folder_read(str(tmp_path / "Never"))  # nothing of it in the index
        assert marks() == {str(tmp_path / "Never")}
        engine.flush_index()
        assert marks() == set()
    finally:
        engine.close()


# --- the swap time: how long the pool's last rebuild and full check took -------------------------


def test_how_long_the_last_scan_took():
    assert took_secs(f"scan: scrub repaired 0B in 05:12:33 with 0 errors on {ENDED}") == 18753
    assert took_secs(f"scan: resilvered 1.21T in 1 days 02:03:04 with 0 errors on {ENDED}") == 93784
    assert took_secs(f"scan: resilvered 1.21T in 5h12m with 0 errors on {ENDED}") == 18720
    assert took_secs("scan: none requested") is None
    scrub = parse_zpool_scan(f"  scan: scrub repaired 0B in 05:12:33 with 0 errors on {ENDED}\n")
    assert scrub["state"] == "finished" and scrub["took_s"] == 18753


def test_the_last_rebuild_as_zfs_keeps_it():
    got = parse_zpool_last_rebuild(f"  pool: tank\n  scan: resilvered 1.50T in 06:00:00 with 0 errors on {ENDED}\n")
    assert got == {"bytes": int(1.5 * 1024**4), "took_s": 21600, "finished_at": got["finished_at"]}
    assert got["finished_at"] > 0
    assert parse_zpool_last_rebuild(f"  scan: resilvered 512M in 00:00:40 with 0 errors on {ENDED}\n")["bytes"] == (
        512 * 1024**2
    )
    for other in (
        "  scan: resilver in progress since Sun Dec 14 03:00:01 2026\n",
        f"  scan: scrub repaired 0B in 05:12:33 with 0 errors on {ENDED}\n",
        "  scan: resilvered 2G in 00:01:00 with 0 errors on someday\n",  # a date it can't read
        "  scan: none requested\n",
        "no scan line\n",
    ):
        assert parse_zpool_last_rebuild(other) is None


def test_btrfs_says_how_long_its_check_took_and_what_it_read():
    report = (
        f"Scrub started:    {ENDED}\nStatus:           %s\nDuration:         5:00:00\n"
        "\tdata_bytes_scrubbed: 4000000000000\n\ttree_bytes_scrubbed: 1000000\n"
    )
    done = parse_btrfs_scrub(report % "finished")
    assert done["took_s"] == 18000 and done["bytes"] == 4_000_001_000_000
    assert "took_s" not in parse_btrfs_scrub(report % "running")
    plain = parse_btrfs_scrub(f"Scrub started: {ENDED}\nStatus: finished\nDuration: 1:00:00\n")
    assert plain["took_s"] == 3600 and plain["bytes"] is None


def test_the_zfs_plan_carries_the_pools_last_rebuild():
    from tests.test_drive_replace import MIRROR, ZFS_POOL, Machine

    done = MIRROR.replace("config:", f"  scan: resilvered 1.50T in 06:00:00 with 0 errors on {ENDED}\nconfig:")
    assert dr.plan(ZFS_POOL, Machine(zpool=done))["last_rebuild"]["took_s"] == 21600
    assert dr.plan(ZFS_POOL, Machine())["last_rebuild"] is None


def _pool(profile, kind="zfs_pool", fs="zfs", devices=("sda", "sdb"), used=0):
    return StoragePool(
        id="tank",
        name="Tank",
        pool_type=kind,
        fs_type=fs,
        fs_profile=profile,
        used_bytes=used,
        members=[PoolMember(name=d, device=d) for d in devices],
    )


def _scrub(**kw):
    return SimpleNamespace(scrub_result=lambda _pool: {"state": "finished", "errors": 0, **kw})


@pytest.fixture
def frozen(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: float(FROZEN))


def test_the_swap_time_from_the_pools_own_last_rebuild(frozen):
    pool = _pool("mirror", used=4e12)
    plan = {"last_rebuild": {"bytes": 2_000_000_000_000, "took_s": 20000, "finished_at": FROZEN - 30 * DAY}}
    record = rg._pool_record(SimpleNamespace(), pool, plan)
    assert record == {"kind": "rebuild", "took_s": 20000, "bytes": 2_000_000_000_000, "at": FROZEN - 30 * DAY}
    # 4 TB at the 100 MB/s the last rebuild went: 40000 s, said from 0.8 to 1.25 times that
    assert rg.swap_estimate(pool, record, 8_000_000_000_000) == {
        "low_s": 32000,
        "high_s": 50000,
        "bytes": 4_000_000_000_000,
        "basis": "pool_rebuild",
        "took_s": 20000,
        "done_bytes": 2_000_000_000_000,
        "at": FROZEN - 30 * DAY,
    }


def test_the_swap_time_from_the_pools_own_last_full_check(frozen):
    # ZFS says only how long its check took: every drive read its share in that time
    pool = _pool("mirror", used=4e12)
    record = rg._pool_record(_scrub(finished_at=FROZEN - DAY, took_s=30000), pool, {})
    assert record == {"kind": "check", "took_s": 30000, "bytes": None, "at": FROZEN - DAY}
    est = rg.swap_estimate(pool, record, 8e12)
    assert (est["low_s"], est["high_s"], est["basis"]) == (30000, 60000, "pool_check")
    # btrfs also says what it read (both copies): 6 TB over two drives in 30000 s is 100 MB/s a drive,
    # and the new drive gets 3 TB
    btrfs = _pool("raid1", "btrfs_raid", "btrfs", used=3e12)
    record = rg._pool_record(_scrub(finished_at=FROZEN - DAY, took_s=30000, bytes=6e12), btrfs, None)
    est = rg.swap_estimate(btrfs, record, 8e12)
    assert (est["low_s"], est["high_s"], est["done_bytes"]) == (30000, 60000, 6_000_000_000_000)


def test_no_swap_time_without_a_record_that_says_something(frozen):
    pool = _pool("mirror", used=4e12)
    short = {"last_rebuild": {"bytes": 2e9, "took_s": 40, "finished_at": FROZEN - DAY}}  # a catch-up
    assert rg._pool_record(SimpleNamespace(), pool, short) is None  # a platform that keeps no check
    assert rg._pool_record(_scrub(finished_at=FROZEN - DAY, took_s=600), pool, short) is None  # too short
    assert rg._pool_record(_scrub(finished_at=FROZEN - 400 * DAY, took_s=30000), pool, None) is None  # too old
    assert rg._pool_record(_scrub(finished_at=FROZEN + DAY, took_s=30000), pool, None) is None  # clock went back
    running = SimpleNamespace(scrub_result=lambda _p: {"state": "running", "percent": 40.0})
    assert rg._pool_record(running, pool, None) is None
    assert rg._pool_record(SimpleNamespace(scrub_result=lambda _p: None), pool, None) is None

    def broken(_pool):
        raise PlatformCapabilityError("not here")

    assert rg._pool_record(SimpleNamespace(scrub_result=broken), pool, None) is None
    # a rebuild record of no size falls back to the check
    empty = {"last_rebuild": {"bytes": 0, "took_s": 20000, "finished_at": FROZEN - DAY}}
    assert rg._pool_record(_scrub(finished_at=FROZEN - DAY, took_s=30000), pool, empty)["kind"] == "check"
    record = {"kind": "check", "took_s": 30000, "bytes": None, "at": FROZEN}
    assert rg.swap_estimate(None, record, 8e12) is None
    assert rg.swap_estimate(pool, None, 8e12) is None
    assert rg.swap_estimate(_pool("single", "single", devices=("sda",), used=1e12), record, 8e12) is None  # no copy
    assert rg.swap_estimate(_pool("raid1", "md_raid1", "xfs", used=1e12), record, 0) is None  # nothing to copy
    assert rg.swap_estimate(pool, {**record, "took_s": 0}, 8e12) is None


def _guide(monkeypatch, adapter):
    from backend.hardware import pal_storage

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(dc, "kernel_name", lambda dev, *_a, **_kw: dev)
    monkeypatch.setattr(dc, "size_bytes", lambda dev: 8_000_000_000_000)
    monkeypatch.setattr(dc, "in_use", lambda dev: "pool")
    monkeypatch.setattr(dc, "parts", lambda dev: [dev])
    monkeypatch.setattr(dc, "drives", lambda: [{"dev": "sda", "role": "data"}, {"dev": "sdb", "role": "data"}])
    monkeypatch.setattr(rg.drive_write_pass, "identity", lambda dev: {"serial": "S-A", "model": "Old"})
    monkeypatch.setattr(rg, "bay_of", lambda dev: {"kind": "bay", "slot": 2, "label": "", "mapped": True})
    monkeypatch.setattr(rg, "hot_swap_said", lambda dev: True)
    monkeypatch.setattr(rg, "_measured_rate", lambda devs: None)
    monkeypatch.setattr(rg, "_kind", lambda name: "hdd")
    return rg.build("sda")


def test_the_guide_says_the_swap_time_and_the_rebuild_follows_it(monkeypatch, frozen):
    from backend.hardware.pal.base import PlatformType

    pool = _pool("mirror", used=4e12)
    caps = SimpleNamespace(platform=PlatformType.GENERIC_LINUX, can_destroy_pools=True, is_observer_mode=False)
    last = {"bytes": 2_000_000_000_000, "took_s": 20000, "finished_at": FROZEN - DAY}
    adapter = SimpleNamespace(
        get_capabilities=lambda: caps,
        list_pools=lambda: [pool],
        replace_plan=lambda _pid: {"drives": [], "progress": {}, "used": [], "last_rebuild": last},
        scrub_result=lambda _p: None,
    )
    guide = _guide(monkeypatch, adapter)
    assert guide["swap"]["basis"] == "pool_rebuild" and guide["swap"]["high_s"] == 50000
    assert guide["rebuild"] == guide["swap"]  # one time on every step
    # without a record of the pool's own: no swap time, and the rebuild as before (the drives' usual speed)
    adapter.replace_plan = lambda _pid: {"drives": [], "progress": {}, "used": []}
    guide = _guide(monkeypatch, adapter)
    assert guide["swap"] is None and guide["rebuild"]["basis"] == "usual"
