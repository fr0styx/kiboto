"""Milestone 2: Cinema (videos) backend caching, stamp invalidation, RBAC isolation & single-pass meta."""

from __future__ import annotations

import os
import sqlite3
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.api import videos
from backend.services import (
    media_folders,
    people_groups,
    share_access,
    video_catalog,
    video_library,
    video_lists,
    video_meta,
    video_online,
    video_ratings,
    video_sections,
    watch_progress,
)
from backend.users_db import create_user


@pytest.fixture()
def vtree(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setattr(video_catalog, "_cache", {"key": None, "entries": [], "by_path": {}, "stamp": None})
    monkeypatch.setattr(video_meta, "_mem", {"stamp": None, "checked": 0.0, "rows": {}, "by_id": {}})
    monkeypatch.setattr(watch_progress, "_ready", set())
    monkeypatch.setattr(video_library, "asleep", lambda p: True)
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: pytest.fail("a video was opened"))
    videos.forget_response_cache()
    yield f"/mnt/vfast-{uuid.uuid4().hex[:8]}"
    videos.forget_response_cache()


def _index(tmp_path, rows):
    db = tmp_path / f"index-{uuid.uuid4().hex[:6]}.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT UNIQUE, parent_dir TEXT,"
        " file_name TEXT, file_ext TEXT, modality TEXT, size_bytes INTEGER, mtime_ns INTEGER, indexed_at REAL,"
        " parse_status TEXT DEFAULT 'ok', visibility_tier TEXT DEFAULT 'public_share', owner_username TEXT DEFAULT '',"
        " share_name TEXT DEFAULT '', allowed_users_csv TEXT DEFAULT '*')"
    )
    conn.execute(
        "CREATE TABLE document_chunks (chunk_id INTEGER PRIMARY KEY, file_id INTEGER, chunk_index INTEGER, chunk_text TEXT)"
    )
    for path, size, mtime, read_at in rows:
        ext = os.path.splitext(path)[1].lower()
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at, parse_status) VALUES (?, ?, ?, ?, 'video', ?, ?, ?, 'ok')",
            (path, os.path.dirname(path), os.path.basename(path), ext, size, int(mtime * 1e9), read_at),
        )
    conn.commit()
    conn.close()
    return SimpleNamespace(db_path=str(db), _get_conn=lambda readonly=False: sqlite3.connect(db))


def _no_disk(root):
    real_scandir, real_listdir = os.scandir, os.listdir

    def guard(real):
        def call(path=".", *a, **k):
            if str(path).startswith(root):
                raise AssertionError("a folder was listed")
            return real(path, *a, **k)

        return call

    return patch.multiple(os, scandir=guard(real_scandir), listdir=guard(real_listdir))


def _login(client, username, role_id="share_user", password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200
    tok = r.json()["token"]
    return {"Authorization": f"Bearer {tok}"}


def _seed_library(root):
    return [
        (f"{root}/Films/Alien (1979).mkv", 100, 1_700_000_000, 1_700_000_100),
        (f"{root}/Films/Heat (1995).mkv", 100, 1_700_000_000, 1_700_000_200),
        (f"{root}/TV/Harbour Lights/Season 1/Harbour Lights S01E01.mkv", 100, 1_700_000_000, 1_700_000_300),
        (f"{root}/TV/Harbour Lights/Season 1/Harbour Lights S01E02.mkv", 100, 1_700_000_000, 1_700_000_400),
        (f"{root}/Phone/VID_20240512_101500.mp4", 100, 1_700_000_000, 1_700_000_500),
    ]


def test_home_and_section_cache_hits_and_clone_safety(client, auth_headers, vtree, tmp_path, monkeypatch):
    engine = _index(tmp_path, _seed_library(vtree))
    up_calls = 0
    films_calls = 0
    real_up = video_sections.up_next
    real_films = video_sections.films

    def count_up(*a, **k):
        nonlocal up_calls
        up_calls += 1
        return real_up(*a, **k)

    def count_films(*a, **k):
        nonlocal films_calls
        films_calls += 1
        return real_films(*a, **k)

    monkeypatch.setattr(video_sections, "up_next", count_up)
    monkeypatch.setattr(video_sections, "films", count_films)

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(vtree):
        h1 = client.get("/api/videos/home", headers=auth_headers).json()
        # Mutating caller dict must not corrupt cached dict
        h1["new_films"].append({"title": "Mutated"})
        h2 = client.get("/api/videos/home", headers=auth_headers).json()

        f1 = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        f1["items"].append({"title": "MutatedFilm"})
        f2 = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        f_paged = client.get(
            "/api/videos/section", params={"kind": "films", "offset": 1, "limit": 1}, headers=auth_headers
        ).json()

    assert up_calls == 1
    assert films_calls == 1
    assert all(x.get("title") != "Mutated" for x in h2["new_films"])
    assert len(f2["items"]) == 2
    assert len(f_paged["items"]) == 1 and f_paged["total"] == 2 and f_paged["next_offset"] is None


def test_cache_invalidates_on_progress_lists_folders_ratings_meta_and_apps(client, auth_headers, vtree, tmp_path):
    engine = _index(tmp_path, _seed_library(vtree))
    film_alien = f"{vtree}/Films/Alien (1979).mkv"

    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p),
        _no_disk(vtree),
    ):
        base = client.get("/api/videos/home", headers=auth_headers).json()
        assert base["up_next"] == []

        # 1. watch_progress invalidates home cache
        watch_progress.put("admin", film_alien, 300, 6000)
        after_prog = client.get("/api/videos/home", headers=auth_headers).json()
        assert [i["path"] for i in after_prog["up_next"]] == [film_alien]

        # 2. video_lists invalidates home cache
        lst = video_lists.create("admin", "admin", "Weekend")
        video_lists.change("admin", "admin", lst["id"], [film_alien], "add")
        after_list = client.get("/api/videos/home", headers=auth_headers).json()
        assert any(row["name"] == "Weekend" and len(row["items"]) == 1 for row in after_list["lists"])

        # 3. videos_folders override invalidates cache
        video_catalog.set_folder_kind(f"{vtree}/Phone", "films")
        after_kind = client.get("/api/videos/home", headers=auth_headers).json()
        assert after_kind["counts"]["films"] == 3 and after_kind["counts"]["home"] == 0
        video_catalog.set_folder_kind(f"{vtree}/Phone", "auto")

        # 4. media_folder_apps ("photos" only) invalidates cache
        media_folders.set_apps(f"{vtree}/Films", "photos")
        after_apps = client.get("/api/videos/home", headers=auth_headers).json()
        assert after_apps["counts"]["films"] == 0
        media_folders.set_apps(f"{vtree}/Films", "both")

        # 5. video_meta DB update invalidates cache
        conn = video_meta._connect()
        try:
            qkey = video_meta.qkey_of({"kind": "film", "title": "Alien", "year": 1979})
            conn.execute(
                "INSERT OR REPLACE INTO titles (qkey, id, kind, found, tmdb_id, title, year, plot, genres, certs,"
                " poster, backdrop, episodes, fetched, wanted) VALUES (?, ?, 'film', 1, 999, 'Alien', 1979,"
                " 'In space...', '[\"Sci-Fi\"]', '{\"US\": \"R\"}', '/p.jpg', NULL, '{}', 1000, 0)",
                (qkey, video_meta.title_id(qkey)),
            )
            conn.commit()
        finally:
            conn.close()
        video_meta.forget_memory()
        after_meta = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        alien_item = next(i for i in after_meta["items"] if i["title"] == "Alien")
        assert alien_item["genres"] == ["Sci-Fi"] and alien_item["rating"] == "R"


def test_rbac_and_age_limit_isolation_never_leaks_between_users(client, auth_headers, vtree, tmp_path, monkeypatch):
    engine = _index(tmp_path, _seed_library(vtree))
    kid_name = f"kid_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid_name, role_id="kid")
    restricted_name = f"share_{uuid.uuid4().hex[:6]}"
    restricted_headers = _login(client, restricted_name, role_id="share_user")

    conn = video_meta._connect()
    try:
        qkey = video_meta.qkey_of({"kind": "film", "title": "Alien", "year": 1979})
        conn.execute(
            "INSERT OR REPLACE INTO titles (qkey, id, kind, found, tmdb_id, title, year, plot, genres, certs,"
            " poster, backdrop, episodes, fetched, wanted) VALUES (?, ?, 'film', 1, 999, 'Alien', 1979,"
            " 'In space...', '[\"Sci-Fi\"]', '{\"US\": \"R\"}', NULL, NULL, '{}', 1000, 0)",
            (qkey, video_meta.title_id(qkey)),
        )
        conn.commit()
    finally:
        conn.close()
    video_meta.forget_memory()

    # Admin sees all films; restricted user only sees /Phone; kid has age limit 13
    monkeypatch.setattr(
        videos,
        "indexed_path_checker",
        lambda p: (
            (lambda path: "/Phone/" in path) if (p.username or "").lower() == restricted_name else (lambda path: True)
        ),
    )
    video_ratings.set_limit(kid_name, "US", 13, True)

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(vtree):
        admin_home = client.get("/api/videos/home", headers=auth_headers).json()
        kid_films = client.get("/api/videos/section", params={"kind": "films"}, headers=kid_headers).json()
        restricted_home = client.get("/api/videos/home", headers=restricted_headers).json()

    assert admin_home["counts"] == {"films": 2, "shows": 1, "home": 1}
    assert [i["title"] for i in kid_films["items"]] == ["Heat"] and kid_films["limited"] is True
    assert restricted_home["counts"] == {"films": 0, "shows": 0, "home": 1}


def test_reading_active_status_stays_live_across_cache_hits(client, auth_headers, vtree, tmp_path):
    engine = _index(tmp_path, _seed_library(vtree))
    progress = {"state": "running", "current_path": f"{vtree}/Films/Alien (1979).mkv", "indexed_files": 3}
    engine.get_sync_progress = lambda: dict(progress)
    engine.get_deferred_queue = lambda: []
    engine.get_config = lambda: {"enabled": True, "watched_paths": [f"{vtree}/Films", f"{vtree}/TV"]}

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(vtree):
        first = client.get("/api/videos/home", headers=auth_headers).json()
        progress["indexed_files"] = 42
        progress["current_path"] = f"{vtree}/TV/Harbour Lights/Season 1/Harbour Lights S01E01.mkv"
        second = client.get("/api/videos/home", headers=auth_headers).json()

    assert first["status"]["reading"] == {"active": True, "files": 3, "folder": "Films"}
    assert second["status"]["reading"] == {"active": True, "files": 42, "folder": "TV"}


def test_home_cache_lru_is_bounded(vtree):
    for i in range(videos._HOME_CACHE_MAX + 5):
        videos._cache_put(videos._HOME_CACHE, ("k", i), {"payload": {"i": i}, "vis_len": i}, videos._HOME_CACHE_MAX)
    assert len(videos._HOME_CACHE) == videos._HOME_CACHE_MAX
    assert ("k", 0) not in videos._HOME_CACHE
    assert ("k", videos._HOME_CACHE_MAX + 4) in videos._HOME_CACHE


def test_video_sections_looks_up_meta_and_country_once_per_item_and_request(vtree, monkeypatch):
    for_entry_calls = 0
    country_calls = 0
    real_for_entry = video_meta.for_entry
    real_country = video_online.country

    def count_for_entry(e):
        nonlocal for_entry_calls
        for_entry_calls += 1
        return real_for_entry(e)

    def count_country():
        nonlocal country_calls
        country_calls += 1
        return real_country()

    monkeypatch.setattr(video_meta, "for_entry", count_for_entry)
    monkeypatch.setattr(video_online, "country", count_country)

    vis = [
        {
            "path": f"{vtree}/Films/One (2020).mkv",
            "name": "One (2020).mkv",
            "kind": "film",
            "title": "One",
            "year": 2020,
        },
        {
            "path": f"{vtree}/Films/Two (2021).mkv",
            "name": "Two (2021).mkv",
            "kind": "film",
            "title": "Two",
            "year": 2021,
        },
        {
            "path": f"{vtree}/Films/Three (2022).mkv",
            "name": "Three (2022).mkv",
            "kind": "film",
            "title": "Three",
            "year": 2022,
        },
    ]
    out = video_sections.films(vis, {})
    assert len(out) == 3
    assert for_entry_calls == 3  # once per film instead of 2x across _online + _genres
    assert country_calls == 1  # once per films() call instead of 2x per item


def test_people_groups_change_invalidates_home_and_section_cache(client, monkeypatch, vtree, tmp_path):
    share_name = f"VideosGrp-{uuid.uuid4().hex[:8]}"
    share_root = f"/mnt/user/{share_name}"
    engine = _index(tmp_path, [(f"{share_root}/Films/Alien (1979).mkv", 100, 1_700_000_000, 1_700_000_100)])
    bob_name = f"bob_grp_{uuid.uuid4().hex[:6]}"
    bob_headers = _login(client, bob_name, role_id="share_user")

    monkeypatch.setattr(share_access, "known_shares", lambda: [{"name": share_name, "path": share_root, "samba": ""}])
    share_access.save_config(
        {"default_level": "none", "shares": {share_name: {"users": {}, "groups": {"family": "read"}}}}
    )
    people_groups.save_group("family", [], {bob_name})

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(share_root):
        h1 = client.get("/api/videos/home", headers=bob_headers).json()
        s1 = client.get("/api/videos/section", params={"kind": "films"}, headers=bob_headers).json()
        assert h1["counts"]["films"] == 0 and s1["items"] == []

        # Adding user to group (groups.json) must invalidate cached home & section immediately
        people_groups.save_group("family", [bob_name], {bob_name})
        h2 = client.get("/api/videos/home", headers=bob_headers).json()
        s2 = client.get("/api/videos/section", params={"kind": "films"}, headers=bob_headers).json()
        assert h2["counts"]["films"] == 1
        assert [i["title"] for i in s2["items"]] == ["Alien"]

        # Removing user from group must revoke cached access immediately
        people_groups.save_group("family", [], {bob_name})
        h3 = client.get("/api/videos/home", headers=bob_headers).json()
        s3 = client.get("/api/videos/section", params={"kind": "films"}, headers=bob_headers).json()
        assert h3["counts"]["films"] == 0 and s3["items"] == []


def test_encrypted_places_change_invalidates_home_and_section_cache(client, auth_headers, vtree, tmp_path, monkeypatch):
    from backend import encrypted_places

    enc_root = f"{vtree}/Secret"
    engine = _index(
        tmp_path,
        [
            (f"{vtree}/Films/Alien (1979).mkv", 100, 1_700_000_000, 1_700_000_100),
            (f"{enc_root}/Hidden (2020).mkv", 100, 1_700_000_000, 1_700_000_200),
        ],
    )
    places_path = tmp_path / "data" / "encrypted_places.json"
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(places_path))

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(vtree):
        h1 = client.get("/api/videos/home", headers=auth_headers).json()
        s1 = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        assert h1["counts"]["films"] == 2
        assert {i["title"] for i in s1["items"]} == {"Alien", "Hidden"}

        # Registering an encrypted place updates encrypted_places.json and MUST invalidate Cinema caches immediately
        encrypted_places.register(enc_root, "gocryptfs", "enc-1", ["admin"])
        h2 = client.get("/api/videos/home", headers=auth_headers).json()
        s2 = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        assert h2["counts"]["films"] == 1
        assert [i["title"] for i in s2["items"]] == ["Alien"]

        # Unregistering must also invalidate cached responses immediately
        encrypted_places.unregister(enc_root)
        h3 = client.get("/api/videos/home", headers=auth_headers).json()
        s3 = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()
        assert h3["counts"]["films"] == 2
        assert {i["title"] for i in s3["items"]} == {"Alien", "Hidden"}


def test_progress_stamp_keeps_nanoseconds_for_large_timestamps(vtree, monkeypatch):
    # A few ordinary files already exceed SQLite's signed 64-bit sum. Hold the
    # file stamps fixed to prove the query itself notices the smallest change.
    monkeypatch.setattr(videos, "_stat_stamp", lambda _path: (1, 1))
    monkeypatch.setattr(videos, "ignored", lambda where: pytest.fail(where))
    conn = watch_progress.connect()
    try:
        conn.executemany(
            "INSERT INTO video_sizes (path, size, mtime_ns, w, h) VALUES (?, 1, ?, 1, 1)",
            [(str(i), 1_700_000_000_000_000_000 + i) for i in range(10)],
        )
        conn.commit()
        before = videos._progress_stamp()
        assert before == videos._progress_stamp()
        conn.execute("UPDATE video_sizes SET mtime_ns = mtime_ns + 1 WHERE path = '0'")
        conn.commit()
        changed = videos._progress_stamp()
        assert before != changed == videos._progress_stamp()
        conn.execute("UPDATE video_sizes SET mtime_ns = mtime_ns + 1000000000 WHERE path = '0'")
        conn.commit()
        assert changed != videos._progress_stamp()
    finally:
        conn.close()
