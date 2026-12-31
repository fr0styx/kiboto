"""Unit tests for Perf Batch 4: backend event-loop safety, SQLite pooling/pragmas,
caching, single-flight coalescing, spindown-safe roots, and HTTP ETags/JsonGzip."""

from __future__ import annotations

import asyncio
import gzip
import hashlib
import ipaddress
import json
import os
import shutil
import sqlite3
import threading
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import auth, bridge_peers, db_crypto, sqlite_conn, users_db, vm_makers
from backend.api import app_use, avatars, catalog, media, security_hub
from backend.api.files import browse
from backend.auth import AuthenticatedPrincipal, JsonGzip, _accepts_gzip, get_current_principal
from backend.hardware import docker_stats, pal_storage
from backend.services import (
    calendar_store,
    cameras,
    music_library,
    rag_engine,
    rag_reindex_status,
    security_advisor,
    security_policy,
)

# ---------------------------------------------------------------------------
# P0-1: bridge_peers SWR + non-blocking event loop, users_db throttle + fast path
# ---------------------------------------------------------------------------


def test_bridge_peers_swr_does_not_block_event_loop(monkeypatch):
    calls = {"n": 0}
    gate = threading.Event()
    net = ipaddress.ip_network("172.31.0.0/16")

    def slow_tunnels():
        calls["n"] += 1
        gate.wait(timeout=2.0)
        return frozenset({"172.31.0.5"})

    monkeypatch.setattr(bridge_peers, "_networks", [lambda: (net,)])
    monkeypatch.setattr(bridge_peers, "_tunnel_addresses", slow_tunnels)
    bridge_peers._reset_for_tests()

    # Cold start inside a running asyncio event loop returns immediately without waiting for Docker
    async def probe():
        t0 = time.monotonic()
        snap = bridge_peers._state()
        return snap, time.monotonic() - t0

    snap, elapsed = asyncio.run(probe())
    assert elapsed < 0.2
    assert snap["tunnels"] == frozenset()
    gate.set()
    # Wait briefly for daemon refresh thread to populate cache
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and bridge_peers._cache["at"] <= -1e8:
        time.sleep(0.01)
    assert bridge_peers._state()["tunnels"] == frozenset({"172.31.0.5"})
    assert calls["n"] == 1

    # Stale cache returns cached snapshot immediately (SWR) and schedules single-flight refresh
    gate.clear()
    with bridge_peers._lock:
        bridge_peers._cache["at"] = time.monotonic() - bridge_peers.CACHE_S - 5.0
    t0 = time.monotonic()
    stale = bridge_peers._state()
    assert time.monotonic() - t0 < 0.2
    assert stale["tunnels"] == frozenset({"172.31.0.5"})
    # Second caller while refresh is in-flight coalesces (single-flight)
    bridge_peers._state()
    gate.set()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and bridge_peers._refresh_state["running"]:
        time.sleep(0.01)
    assert calls["n"] == 2
    bridge_peers._reset_for_tests()


def test_users_db_ended_elsewhere_throttled_and_fast_session_hit(monkeypatch, tmp_path):
    stat_calls = {"n": 0}
    orig_stat = os.stat

    def counting_stat(p, *a, **k):
        if str(p).endswith(users_db.ENDED_ELSEWHERE):
            stat_calls["n"] += 1
        return orig_stat(p, *a, **k)

    monkeypatch.setattr(users_db.config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(users_db.os, "stat", counting_stat)
    monkeypatch.setattr(users_db, "_ended_checked_at", -1e9)
    monkeypatch.setattr(users_db, "_ended_checked_path", "")

    # First call stats once; subsequent calls within 1.0 s skip os.stat
    users_db._drop_if_ended_elsewhere()
    users_db._drop_if_ended_elsewhere()
    users_db._drop_if_ended_elsewhere()
    assert stat_calls["n"] == 1

    # note_sessions_ended resets throttle immediately so next check sees the change
    users_db.note_sessions_ended()
    stat_calls["n"] = 0
    users_db._drop_if_ended_elsewhere()
    assert stat_calls["n"] == 1

    # Warm fast path returns session without DB lookup when _ended_check_fresh & vm_makers warm
    raw_tok = "fast_session_token_test_123"
    tok_hash = hashlib.sha256(raw_tok.encode("utf-8")).hexdigest()
    now = time.time()
    monkeypatch.setitem(
        users_db._SESSION_CACHE,
        tok_hash,
        {
            "user_id": "u-fast",
            "username": "alice",
            "role_id": "admin",
            "scopes": ["*"],
            "expires_at": now + 3600,
            "last_active_at": now,
            "is_remembered": False,
        },
    )
    monkeypatch.setitem(vm_makers._CACHE, "at", time.monotonic())
    monkeypatch.setitem(vm_makers._CACHE, "adults", False)
    hit = auth.get_cached_session_fast(raw_tok)
    assert hit is not None and hit["username"] == "alice"
    assert auth.get_cached_session_fast("zat_api_token") is None
    assert auth.get_cached_session_fast("") is None
    sys_hit = auth.get_cached_session_fast(auth.config.LCD_INTERNAL_TOKEN)
    assert sys_hit is not None and sys_hit["is_system"] is True

    # Stale vm_makers cache falls back to None (threadpool path)
    monkeypatch.setitem(vm_makers._CACHE, "at", -1e9)
    assert auth.get_cached_session_fast(raw_tok) is None


# ---------------------------------------------------------------------------
# P0-2: Security Hub badge SWR/single-flight cache, app_scan dedup, docker reuse
# ---------------------------------------------------------------------------


def test_security_hub_badge_cache_single_flight_and_dedup(monkeypatch):
    security_hub.invalidate_badge_cache()
    calls = {"advisor": 0, "serious": 0}
    barrier = threading.Event()

    def fake_posture(req=None):
        calls["advisor"] += 1
        barrier.wait(timeout=2.0)
        return {
            "score": 95,
            "grade": "A",
            "status": "secure",
            "baseline": "home",
            "suppressed_count": 0,
            "checks": [{"id": "app_scan", "passed": False, "params": {"count": 2, "apps": "a, b"}}],
            "issues": [],
            "evaluated_at": time.time(),
        }

    def fake_serious():
        calls["serious"] += 1
        return ["should-not-be-called"]

    monkeypatch.setattr(security_hub.security_advisor, "evaluate_security_posture", fake_posture)
    monkeypatch.setattr(security_hub.app_scan, "serious_apps", fake_serious)
    monkeypatch.setattr(
        security_hub.ransomware_guard,
        "get_guard",
        lambda: SimpleNamespace(status=lambda: {"enabled": True, "frozen": False}),
    )
    monkeypatch.setattr(security_hub.malware_scan, "quarantined", lambda: [])
    monkeypatch.setattr(security_hub.security_updates, "status", lambda: {"on": True, "failed": False})
    monkeypatch.setattr(security_hub.security_updates, "restart_needs", lambda: None)
    monkeypatch.setattr(security_hub.secure_boot, "status", lambda: "on")
    monkeypatch.setattr(security_hub.firewall, "trial", lambda: None)

    results: list[dict[str, Any]] = []
    threads = [threading.Thread(target=lambda: results.append(security_hub._collect_badge(None))) for _ in range(4)]
    for t in threads:
        t.start()
    time.sleep(0.05)
    barrier.set()
    for t in threads:
        t.join(timeout=3.0)

    # All 4 concurrent callers coalesced into 1 posture evaluation, and app_scan.serious_apps() was deduped!
    assert len(results) == 4
    assert calls["advisor"] == 1
    assert calls["serious"] == 0
    assert results[0]["attention_count"] == 1  # app_serious_count=2 counted once

    # Cache hit within 20 s
    security_hub._collect_badge(None)
    assert calls["advisor"] == 1

    # Mutation invalidates immediately
    security_policy.note_badge_change()
    security_hub._collect_badge(None)
    assert calls["advisor"] == 2
    security_hub.invalidate_badge_cache()


def test_exposed_ai_runtimes_and_cameras_reuse_docker_stats(monkeypatch):
    containers = [
        {
            "name": "kiboto-ollama",
            "image": "ollama/ollama:latest",
            "state": "running",
            "ports": [{"public_port": 11434, "ip": "0.0.0.0"}],
        },
        {
            "name": "stopped-vllm",
            "image": "vllm/vllm-openai:latest",
            "state": "exited",
            "ports": [{"public_port": 8000, "ip": "0.0.0.0"}],
        },
        {
            "name": "frigate",
            "image": "ghcr.io/blakeblackshear/frigate:stable",
            "state": "running",
            "ports": [],
        },
    ]
    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda force=False: containers)
    monkeypatch.setattr(docker_stats, "docker_state", lambda: {"available": True, "answering": True, "stale": False})

    assert security_advisor.exposed_ai_runtimes() == ["kiboto-ollama:11434"]

    monkeypatch.setitem(cameras._FOUND, "at", -1e9)
    assert cameras.installed_now() is True


# ---------------------------------------------------------------------------
# P0-3 & P0-4: _WarmReader pool, db_crypto header cache, thumbnail ETag, reindex status
# ---------------------------------------------------------------------------


def test_warm_reader_pool_skips_vec_for_lightweight_and_expires_idle(tmp_path, monkeypatch):
    db_file = tmp_path / "rag_index.db"
    c = sqlite3.connect(str(db_file))
    c.execute("CREATE TABLE document_chunks (chunk_id INTEGER PRIMARY KEY)")
    c.commit()
    c.close()

    vec_loads = {"n": 0}
    monkeypatch.setattr(
        rag_engine, "load_sqlite_vec_extension", lambda conn: vec_loads.__setitem__("n", vec_loads["n"] + 1)
    )

    class StubEngine:
        db_path = str(db_file)
        _vec_table_dim = 768

        def _open_ro(self, *, need_vec: bool = True):
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, check_same_thread=False)
            if need_vec:
                rag_engine.load_sqlite_vec_extension(conn)
            return conn

    eng = StubEngine()
    pool = rag_engine._WarmReader(max_size=4)
    try:
        # Lightweight readers skip sqlite-vec
        l1 = pool.lend(eng, need_vec=False)
        l2 = pool.lend(eng, need_vec=False)
        assert l1 is not None and l2 is not None
        assert vec_loads["n"] == 0
        l1.close()
        l2.close()

        # Vector search upgrades an idle lightweight connection
        v1 = pool.lend(eng, need_vec=True)
        assert v1 is not None
        assert vec_loads["n"] == 1
        v1.close()

        # Idle expiration closes pooled connections
        assert pool.close_if_idle(now=time.time() + rag_engine.WARM_IDLE_SECS + 10) is True
        assert pool.close_if_idle(now=time.time() + rag_engine.WARM_IDLE_SECS + 20) is False
    finally:
        pool.close()


def test_db_crypto_header_cache_avoids_repeated_file_opens(tmp_path, monkeypatch):
    db_file = tmp_path / "rag_index.db"
    c = sqlite3.connect(str(db_file))
    c.execute("CREATE TABLE t (x INT)")
    c.commit()
    c.close()

    db_crypto.clear_header_cache()
    opens = {"n": 0}
    real_open = open

    def counting_open(p, *a, **k):
        if os.path.abspath(str(p)) == os.path.abspath(str(db_file)):
            opens["n"] += 1
        return real_open(p, *a, **k)

    monkeypatch.setattr("builtins.open", counting_open)
    assert db_crypto._header_state(str(db_file))[0] is True
    assert db_crypto._header_state(str(db_file))[0] is True
    assert db_crypto._header_state(str(db_file))[0] is True
    assert opens["n"] == 1

    # Replacing file (new inode) invalidates cache automatically
    copy_file = tmp_path / "rag_copy.db"
    shutil.copy(db_file, copy_file)
    os.replace(copy_file, db_file)
    opens["n"] = 0
    assert db_crypto._header_state(str(db_file))[0] is True
    assert db_crypto._header_state(str(db_file))[0] is True
    assert opens["n"] == 1
    db_crypto.clear_header_cache()


def test_media_thumbnail_etag_304_and_immutable_cache(monkeypatch):
    blob = b"RIFFxxxxWEBPthumbnail-bytes"
    monkeypatch.setattr(
        media,
        "get_rag_engine",
        lambda: SimpleNamespace(get_thumbnail=lambda fid, principal=None: (blob, "image/webp")),
    )
    app = FastAPI()
    app.include_router(media.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        {"user_id": "u1", "username": "alice", "role_id": "admin", "scopes": ["*"]}
    )
    client = TestClient(app)

    r1 = client.get("/api/media/thumbnail/42?v=512")
    assert r1.status_code == 200
    assert r1.headers["etag"].startswith('"')
    assert "immutable" in r1.headers["cache-control"]
    assert r1.content == blob

    r2 = client.get("/api/media/thumbnail/42?v=512", headers={"If-None-Match": r1.headers["etag"]})
    assert r2.status_code == 304
    assert r2.content == b""

    r3 = client.get("/api/media/thumbnail/42")
    assert r3.status_code == 200
    assert "immutable" not in r3.headers["cache-control"]


def test_rag_reindex_status_no_write_lock_no_fd_leak_and_stamp_skip(tmp_path, monkeypatch):
    db_file = tmp_path / "rag_index.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("CREATE TABLE vec_chunks_768_i8 (id INT)")
    conn.execute("CREATE TABLE document_chunks (id INT)")
    conn.executemany("INSERT INTO document_chunks VALUES (?)", [(1,), (2,), (3,)])
    conn.execute("INSERT INTO vec_chunks_768_i8 VALUES (1)")
    conn.commit()
    conn.close()

    closed = {"n": 0}
    opened = {"n": 0}

    class TrackedConn:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, *a, **k):
            return self._inner.execute(*a, **k)

        def close(self):
            closed["n"] += 1
            self._inner.close()

    class BadLock:
        def __enter__(self):
            raise AssertionError("get_reindex_status must not acquire _write_lock")

        def __exit__(self, *a):
            return False

    class StubRag:
        db_path = str(db_file)
        _vec_table_dim = 768
        _write_lock = BadLock()
        text_upgrade_progress = None

        def open_ro_pooled(self, *, need_vec: bool = True):
            opened["n"] += 1
            return TrackedConn(sqlite3.connect(str(db_file)))

    monkeypatch.setattr(rag_reindex_status, "get_rag_engine", lambda: StubRag())
    monkeypatch.setattr(rag_reindex_status, "_REINDEX_CACHE", {"status": "idle"})
    monkeypatch.setattr(rag_reindex_status, "_REINDEX_CACHE_TIME", 0.0)
    monkeypatch.setattr(rag_reindex_status, "_LAST_DB_STAMP", None)

    # Running detection: returns early AND still closes connection (FD leak fixed!)
    res = rag_reindex_status.get_reindex_status()
    assert res["status"] == "running" and res["completed"] == 1 and res["total"] == 3
    assert opened["n"] == 1 and closed["n"] == 1

    # Complete the vector rows so DB becomes idle; second idle check with unchanged stamp skips SQLite!
    conn = sqlite3.connect(str(db_file))
    conn.executemany("INSERT INTO vec_chunks_768_i8 VALUES (?)", [(2,), (3,)])
    conn.commit()
    conn.close()

    rag_reindex_status._REINDEX_CACHE = {"status": "idle"}
    rag_reindex_status._REINDEX_CACHE_TIME = 0.0
    assert rag_reindex_status.get_reindex_status()["status"] == "idle"
    assert opened["n"] == 2 and closed["n"] == 2

    # Force cache expiry without touching DB file -> stamp matches -> skips SQLite COUNT(*)
    rag_reindex_status._REINDEX_CACHE_TIME = 0.0
    assert rag_reindex_status.get_reindex_status()["status"] == "idle"
    assert opened["n"] == 2


# ---------------------------------------------------------------------------
# P1: SQLite RO pool, Music batching, Calendar stamp cache, PAL cache, Spindown roots
# ---------------------------------------------------------------------------


def test_sqlite_pooled_readonly_reuses_and_invalidates_on_inode_change(tmp_path):
    db_file = tmp_path / "users.db"
    c = sqlite3.connect(str(db_file))
    c.execute("CREATE TABLE t (v TEXT)")
    c.execute("INSERT INTO t VALUES ('one')")
    c.commit()
    c.close()

    sqlite_conn.close_ro_pools()
    with sqlite_conn.pooled_readonly("users", str(db_file)) as c1:
        id1 = id(c1)
        assert c1.execute("SELECT v FROM t").fetchone()[0] == "one"
    with sqlite_conn.pooled_readonly("users", str(db_file)) as c2:
        assert id(c2) == id1  # reused pooled connection

    # Replace file with new inode -> old connection not reused
    alt = tmp_path / "users_new.db"
    c = sqlite3.connect(str(alt))
    c.execute("CREATE TABLE t (v TEXT)")
    c.execute("INSERT INTO t VALUES ('two')")
    c.commit()
    c.close()
    os.replace(alt, db_file)
    with sqlite_conn.pooled_readonly("users", str(db_file)) as c3:
        assert id(c3) != id1
        assert c3.execute("SELECT v FROM t").fetchone()[0] == "two"
    sqlite_conn.close_ro_pools()


def test_music_with_songs_batches_playlists_in_one_query(tmp_path, monkeypatch):
    monkeypatch.setattr(music_library, "DB_FILE", str(tmp_path / "music.db"))
    monkeypatch.setattr(music_library, "_MIGRATED", set())
    with music_library.db(write=True) as conn:
        now = time.time()
        for pid, songs in (("p1", ["s1", "s2"]), ("p2", ["s3"]), ("p3", [])):
            conn.execute(
                "INSERT INTO playlists (id, user, name, comment, created, changed, public) VALUES (?, 'u', ?, '', ?, ?, 0)",
                (pid, pid, now, now),
            )
            for pos, sid in enumerate(songs):
                conn.execute("INSERT INTO playlist_songs (playlist, pos, song) VALUES (?, ?, ?)", (pid, pos, sid))

    with music_library.db(write=False) as conn:
        rows = conn.execute("SELECT * FROM playlists ORDER BY id").fetchall()
        out = music_library._with_songs(conn, rows)
    assert [(p["id"], p["songs"]) for p in out] == [("p1", ["s1", "s2"]), ("p2", ["s3"]), ("p3", [])]


def test_calendar_store_read_cache_by_file_stamp(tmp_path, monkeypatch):
    cal_file = tmp_path / "calendar_data.json"
    cal_file.write_text(json.dumps({"notes": [], "feeds": [], "feed_events": [], "marker": 1}), encoding="utf-8")
    monkeypatch.setattr(calendar_store, "DATA_FILE", str(cal_file))
    calendar_store.clear_read_cache()

    reads = {"n": 0}
    orig_read_json = calendar_store.read_json

    def counting_read(p, default=None):
        reads["n"] += 1
        return orig_read_json(p, default)

    monkeypatch.setattr(calendar_store, "read_json", counting_read)
    d1 = calendar_store._read()
    d1["marker"] = 999  # caller mutation must not corrupt cached copy
    d2 = calendar_store._read()
    assert d2["marker"] == 1
    assert reads["n"] == 1


def test_pal_storage_single_flight_cache_and_invalidation():
    pal_storage.invalidate_storage_cache()
    calls = {"pools": 0, "shares": 0}
    gate = threading.Event()

    class FakeAdapter:
        def list_pools(self):
            calls["pools"] += 1
            gate.wait(timeout=2.0)
            return [SimpleNamespace(id="pool1")]

        def list_shares(self):
            calls["shares"] += 1
            return [SimpleNamespace(name="media")]

    adapter = FakeAdapter()
    got: list[Any] = []
    threads = [threading.Thread(target=lambda: got.append(pal_storage.cached_list_pools(adapter))) for _ in range(3)]  # type: ignore[arg-type]
    for t in threads:
        t.start()
    time.sleep(0.05)
    gate.set()
    for t in threads:
        t.join(timeout=3.0)

    assert len(got) == 3 and calls["pools"] == 1
    assert len(pal_storage.cached_list_shares(adapter)) == 1  # type: ignore[arg-type]
    assert len(pal_storage.cached_list_shares(adapter)) == 1  # type: ignore[arg-type]
    assert calls["shares"] == 1

    pal_storage.invalidate_storage_cache()
    pal_storage.cached_list_pools(adapter)  # type: ignore[arg-type]
    assert calls["pools"] == 2
    pal_storage.invalidate_storage_cache()


def test_fs_roots_special_folders_never_stat_sleeping_unraid_shares(monkeypatch):
    statted: list[str] = []

    def bad_exists(p):
        statted.append(str(p))
        return True

    monkeypatch.setattr(browse.os.path, "exists", bad_exists)
    monkeypatch.setattr(browse, "asleep_by_words", lambda p: "/mnt/user/media" in str(p))

    # Known share -> True without os.path.exists
    assert browse._special_folder_present("Downloads", "/mnt/user/downloads", {"/mnt/user/downloads"}) is True
    # Sleeping drive -> False without os.path.exists
    assert browse._special_folder_present("Media", "/mnt/user/media", set()) is False
    # Recycle Bin -> True without os.path.exists
    assert browse._special_folder_present("Recycle Bin", "/mnt/user/.RecycleBin", set()) is True
    assert statted == []


# ---------------------------------------------------------------------------
# P2: ETags on catalog, app logo, avatar preset + JsonGzip q=0 & 32 KiB threshold
# ---------------------------------------------------------------------------


def test_json_gzip_honors_q0_and_compresses_valid_gzip():
    assert _accepts_gzip(b"gzip, deflate") is True
    assert _accepts_gzip(b"gzip;q=0") is False
    assert _accepts_gzip(b"br, gzip; q=0.0, deflate") is False
    assert _accepts_gzip(b"gzip;q=0.5") is True
    assert auth.GZIP_IN_THREAD == 32 * 1024

    app = FastAPI()
    app.add_middleware(JsonGzip)

    @app.get("/big")
    def big():
        return {"data": "x" * 2048}

    client = TestClient(app)
    r_no = client.get("/big", headers={"Accept-Encoding": "gzip;q=0"})
    assert r_no.status_code == 200
    assert r_no.headers.get("content-encoding") is None

    r_yes = client.get("/big", headers={"Accept-Encoding": "gzip"})
    assert r_yes.status_code == 200
    assert r_yes.headers.get("content-encoding") == "gzip"


def test_catalog_logo_and_avatar_preset_etags_return_304(monkeypatch):
    # 1. Catalog ETag + 304 + invalidation
    catalog.invalidate_catalog_cache()
    built = {"n": 0}
    monkeypatch.setattr(
        "backend.services.app_catalog.get_all_catalog_apps",
        lambda: built.__setitem__("n", built["n"] + 1) or [{"id": "demo", "name": "Demo"}],
    )
    monkeypatch.setattr("backend.services.catalog_trust.with_trust", lambda apps: apps)
    monkeypatch.setattr("backend.services.app_wiring.with_wires", lambda apps: apps)

    app = FastAPI()
    app.include_router(catalog.router, prefix="/api")
    app.include_router(app_use.router, prefix="/api")
    app.include_router(avatars.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: AuthenticatedPrincipal(
        {"user_id": "u1", "username": "alice", "role_id": "admin", "scopes": ["*"]}
    )
    client = TestClient(app)

    r1 = client.get("/api/docker/catalog")
    assert r1.status_code == 200 and r1.json() == [{"id": "demo", "name": "Demo"}]
    etag = r1.headers["etag"]
    r2 = client.get("/api/docker/catalog", headers={"If-None-Match": etag})
    assert r2.status_code == 304 and built["n"] == 1
    catalog.invalidate_catalog_cache()

    # 2. App logo ETag + 304
    monkeypatch.setattr(app_use.app_use, "logo", lambda person, name: (b"\x89PNGlogo", "image/png"))
    l1 = client.get("/api/apps/jellyfin/logo")
    assert l1.status_code == 200 and l1.headers.get("etag")
    l2 = client.get("/api/apps/jellyfin/logo", headers={"If-None-Match": l1.headers["etag"]})
    assert l2.status_code == 304

    # 3. Avatar preset ETag + 304
    preset_id = next(iter(avatars.avatar_presets.PRESETS))
    a1 = client.get(f"/api/auth/avatar-presets/{preset_id}")
    assert a1.status_code == 200 and a1.headers.get("etag")
    a2 = client.get(f"/api/auth/avatar-presets/{preset_id}", headers={"If-None-Match": a1.headers["etag"]})
    assert a2.status_code == 304


def test_sqlite_sweep_idle_ro_pools_closes_expired(tmp_path):
    db_file = tmp_path / "history.db"
    c = sqlite3.connect(str(db_file))
    c.execute("CREATE TABLE m (v INT)")
    c.commit()
    c.close()

    sqlite_conn.close_ro_pools()
    with sqlite_conn.pooled_readonly("history", str(db_file)) as conn:
        assert conn.execute("PRAGMA mmap_size;").fetchone()[0] == 0
        assert conn.execute("PRAGMA cache_size;").fetchone()[0] == -4000
    assert sqlite_conn.sweep_idle_ro_pools(now=time.monotonic() + sqlite_conn.RO_POOL_IDLE_SECS + 5) == 1
    assert sqlite_conn.sweep_idle_ro_pools(now=time.monotonic() + sqlite_conn.RO_POOL_IDLE_SECS + 10) == 0
