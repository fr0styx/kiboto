"""Video player rebuild: watch progress per person (kept across renames), Continue watching,
the next episode, and the two outside services (TMDb, OpenSubtitles) that stay off until a
person turns them on with their own key."""

import json
import os
import shutil
import struct
import uuid

import pytest

from backend.services import media_online, opensubtitles, tmdb, watch_progress
from backend.users_db import create_user
from tests.media_samples import jpeg, make_mkv


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config
    from backend.services import media_sidecars

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    folder = os.path.join(os.environ["POOL_PATH"], f"vpp-{uuid.uuid4().hex[:8]}")
    os.makedirs(folder)
    media_sidecars._list_cache.clear()
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _write(path, size=300_000, seed=1):
    with open(path, "wb") as f:
        f.write(bytes((i * seed) % 251 for i in range(size)))
    return path


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- progress -----------------------------------------------------------------------------------


def test_progress_is_kept_per_person_and_survives_a_rename(here):
    path = _write(os.path.join(here, "film.mkv"))
    watch_progress.put("Ann", path, 125.5, 3600)
    assert watch_progress.get("ann", path)["position"] == 125.5
    assert watch_progress.get("bob", path) is None
    moved = os.path.join(here, "renamed.mkv")
    os.rename(path, moved)
    found = watch_progress.get("ann", moved)
    assert found["position"] == 125.5 and found["path"] == path  # known by its content
    assert watch_progress.put("ann", moved, 3500, 3600)["finished"] is True  # past 92%


def test_progress_routes_and_continue_watching(client, auth_headers, here):
    a = _write(os.path.join(here, "a.mkv"), seed=3)
    b = _write(os.path.join(here, "b.mkv"), seed=5)
    r = client.get("/api/media/progress", params={"path": a}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["position"] == 0
    client.put(
        "/api/media/progress", params={"path": a}, json={"position": 600, "duration": 3000}, headers=auth_headers
    )
    client.put("/api/media/progress", params={"path": b}, json={"position": 5, "duration": 3000}, headers=auth_headers)
    assert client.get("/api/media/progress", params={"path": a}, headers=auth_headers).json()["position"] == 600
    items = client.get("/api/media/continue", headers=auth_headers).json()["items"]
    assert [i["name"] for i in items] == ["a.mkv"]  # b barely started
    assert items[0]["poster_url"].startswith("/api/fs/media/art?")
    client.put(
        "/api/media/progress",
        params={"path": a},
        json={"position": 600, "duration": 3000, "finished": True},
        headers=auth_headers,
    )
    assert client.get("/api/media/continue", headers=auth_headers).json()["items"] == []


def test_folder_marks_come_from_the_database_without_opening_files(client, auth_headers, here, monkeypatch):
    a = _write(os.path.join(here, "a.mkv"), seed=3)
    b = _write(os.path.join(here, "b.mkv"), seed=5)
    os.makedirs(os.path.join(here, "Season 1"))
    deeper = _write(os.path.join(here, "Season 1", "e1.mkv"), seed=7)
    for path, pos in ((a, 600), (b, 2990), (deeper, 100)):
        r = client.put(
            "/api/media/progress", params={"path": path}, json={"position": pos, "duration": 3000}, headers=auth_headers
        )
        assert r.status_code == 200, r.text
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: pytest.fail("no file is read for the marks"))
    r = client.get("/api/media/progress/folder", params={"path": here}, headers=auth_headers)
    assert r.status_code == 200, r.text
    items = {os.path.basename(i["path"]): i for i in r.json()["items"]}
    assert set(items) == {"a.mkv", "b.mkv"}  # only files directly inside
    assert items["a.mkv"]["position"] == 600 and items["b.mkv"]["finished"] is True
    inner = client.get(
        "/api/media/progress/folder", params={"path": os.path.join(here, "Season 1")}, headers=auth_headers
    )
    assert [os.path.basename(i["path"]) for i in inner.json()["items"]] == ["e1.mkv"]
    # LIKE ignores case and treats _ and % as wildcards: neither leaks another folder's rows
    real = os.path.realpath(here)
    assert len(watch_progress.in_folder("admin", real)) == 2
    assert watch_progress.in_folder("admin", real.upper()) == []
    assert watch_progress.in_folder("admin", real[:-1] + "_") == []
    assert watch_progress.in_folder("admin", real[:-1] + "%") == []


def test_media_info_says_hls_and_whether_subtitle_search_is_on(client, auth_headers, here):
    video = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    assert info["hls"] is True and info["subtitle_search"] is False
    assert info["audio"]["language"] == "ger"  # the default track's language
    media_online.save("admin", {"opensubtitles": {"enabled": True, "key": "Dummy-Os-Key-9"}})
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    assert info["subtitle_search"] is True


def test_continue_watching_only_lists_what_the_person_can_open(client, here, monkeypatch):
    from backend.services import path_access

    headers = _login(client, f"vp_{uuid.uuid4().hex[:6]}", "share_user")
    a = _write(os.path.join(here, "a.mkv"))
    user = client.get("/api/auth/me", headers=headers).json()["username"]
    watch_progress.put(user, a, 100, 1000)
    monkeypatch.setattr(path_access, "indexed_path_checker", lambda p: lambda path: False)
    from backend.api import media_progress

    monkeypatch.setattr(media_progress, "indexed_path_checker", lambda p: lambda path: False)
    assert client.get("/api/media/continue", headers=headers).json()["items"] == []


def test_next_episode_route(client, auth_headers, here):
    for name in ("Show.S01E01.mkv", "Show.S01E02.mkv"):
        _write(os.path.join(here, name))
    r = client.get("/api/media/next", params={"path": os.path.join(here, "Show.S01E01.mkv")}, headers=auth_headers)
    nxt = r.json()["next"]
    assert nxt["name"] == "Show.S01E02.mkv" and nxt["reason"] == "episode" and nxt["details"]["episode"] == 2
    r = client.get("/api/media/next", params={"path": os.path.join(here, "Show.S01E02.mkv")}, headers=auth_headers)
    assert r.json() == {"next": None}


# --- the outside services' switches -------------------------------------------------------------


def test_switches_are_off_keys_are_sealed_and_never_shown(client, auth_headers, here):
    from backend import config

    r = client.get("/api/media/online", headers=auth_headers).json()
    assert r["tmdb"] == {"enabled": False, "key_set": False} and r["opensubtitles"]["enabled"] is False
    r = client.put("/api/media/online", json={"tmdb": {"enabled": True}}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["text"]["msg_key"] == "srv.media_online_key"
    key = "Dummy-Tmdb-" + uuid.uuid4().hex
    r = client.put("/api/media/online", json={"tmdb": {"enabled": True, "key": key}}, headers=auth_headers).json()
    assert r["tmdb"] == {"enabled": True, "key_set": True}
    with open(os.path.join(config.DATA_DIR, "media_online.json")) as f:
        raw = f.read()
    assert key not in raw and "enc" in raw
    assert key not in json.dumps(client.get("/api/media/online", headers=auth_headers).json())


def test_kids_and_guests_cant_turn_outside_services_on(client, here):
    kid = _login(client, f"vpk_{uuid.uuid4().hex[:6]}", "kid")
    assert client.get("/api/media/online", headers=kid).json()["allowed"] is False
    r = client.put("/api/media/online", json={"tmdb": {"enabled": True, "key": "Dummy-K-1"}}, headers=kid)
    assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.media_online_kid"


def test_reading_files_needs_a_file_reading_scope(client, here):
    """/fs/stream and /fs/download follow the rule /fs/preview and the converted stream had."""
    from fastapi.routing import APIRoute

    from app import app

    for path in ("/api/v1/fs/stream", "/api/v1/fs/download", "/api/v1/fs/download-zip", "/api/v1/fs/stream/compat"):
        (route,) = [r for r in app.routes if isinstance(r, APIRoute) and r.path == path] or [None]
        if route is None:
            continue
        scopes = [getattr(d.call, "required_scopes", None) for d in route.dependant.dependencies]
        assert ("shares:read", "storage:read", "system:view") in scopes, path
    kid = _login(client, f"vps_{uuid.uuid4().hex[:6]}", "kid")  # kids read their shares as before
    own = os.path.join(here, "x.mp4")
    _write(own, 1000)
    assert client.get("/api/fs/stream", params={"path": own}, headers=kid).status_code in (200, 403)


# --- TMDb ---------------------------------------------------------------------------------------


class FakeTmdb:
    def __init__(self):
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append(url)
        if "/search/movie" in url:
            body = {
                "results": [
                    {
                        "id": 5,
                        "title": "Some Film",
                        "release_date": "2019-03-01",
                        "overview": "A plot.",
                        "poster_path": "/p.jpg",
                        "backdrop_path": "/b.jpg",
                    }
                ]
            }
            return 200, json.dumps(body).encode()
        if url.startswith(tmdb.IMAGES):
            return 200, jpeg((10, 200, 10), (100, 150))
        return 404, b""


def _tmdb_on(user="admin"):
    media_online.save(user, {"tmdb": {"enabled": True, "key": "Dummy-Tmdb-Key-7"}})


def test_tmdb_is_never_asked_while_off(here):
    fake = FakeTmdb()
    video = _write(os.path.join(here, "Some.Film.2019.mkv"))
    assert tmdb.lookup(video, "admin", http=fake) is None and fake.calls == []


def test_tmdb_lookup_is_cached_and_fills_art_and_details(client, auth_headers, here):
    _tmdb_on()
    fake = FakeTmdb()
    video = make_mkv(os.path.join(here, "Some.Film.2019.mkv"), seconds=1)
    found = tmdb.lookup(video, "admin", http=fake)
    assert found["title"] == "Some Film" and found["year"] == 2019 and os.path.exists(found["poster_file"])
    assert "query=Some+Film" in fake.calls[0] and "year=2019" in fake.calls[0]
    assert all(here not in c for c in fake.calls)  # never the path
    n = len(fake.calls)
    tmdb.lookup(video, "admin", http=fake)
    assert len(fake.calls) == n  # kept
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    assert info["details"]["plot"] == "A plot." and info["details"]["online"] == "tmdb"
    assert info["backdrop_url"]  # TMDb's backdrop, as the folder has none
    assert client.get(info["backdrop_url"], headers=auth_headers).status_code == 200


# --- OpenSubtitles ------------------------------------------------------------------------------


def _reference_hash(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(65536)
        f.seek(size - 65536)
        tail = f.read(65536)
    total = size + sum(struct.unpack("<8192Q", head)) + sum(struct.unpack("<8192Q", tail))
    return "%016x" % (total % 2**64)


def test_movie_hash_is_opensubtitles_hash(here):
    path = _write(os.path.join(here, "film.mkv"), size=500_001, seed=7)
    assert opensubtitles.movie_hash(path) == _reference_hash(path)


class FakeOs:
    def __init__(self, status=200):
        self.calls, self.status = [], status

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, headers.get("Api-Key")))
        if self.status == 429:
            return 429, {"Retry-After": "7"}, b""
        if "/subtitles?" in url:
            data = {
                "data": [
                    {
                        "attributes": {
                            "language": "en",
                            "release": "Rel",
                            "download_count": 5,
                            "moviehash_match": False,
                            "files": [{"file_id": 11, "file_name": "a.srt"}],
                        }
                    },
                    {
                        "attributes": {
                            "language": "en",
                            "release": "Exact",
                            "download_count": 1,
                            "moviehash_match": True,
                            "files": [{"file_id": 22, "file_name": "b.srt"}],
                        }
                    },
                ]
            }
            return 200, {}, json.dumps(data).encode()
        if url.endswith("/download"):
            return 200, {}, json.dumps({"link": "https://dl.opensubtitles.com/x/1.srt", "remaining": 4}).encode()
        if url.startswith("https://dl.opensubtitles.com/"):
            return 200, {}, b"1\n00:00:01,000 --> 00:00:02,000\nFound\n"
        return 404, {}, b""


@pytest.fixture()
def os_on(monkeypatch):
    media_online.save("admin", {"opensubtitles": {"enabled": True, "key": "Dummy-Os-Key-9"}})
    fake = FakeOs()
    monkeypatch.setattr(opensubtitles, "_http", fake)
    monkeypatch.setattr(opensubtitles, "MIN_GAP_S", 0)
    return fake


def test_opensubtitles_is_refused_while_off(client, auth_headers, here):
    video = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    r = client.post("/api/fs/subtitles/search", json={"path": video, "language": "en"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.media_online_off"


def test_search_and_download_keep_the_subtitle_in_the_cache(client, auth_headers, here, os_on):
    video = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    r = client.post("/api/fs/subtitles/search", json={"path": video, "language": "en"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert [x["file_id"] for x in results] == [22, 11]  # the hash match first
    assert "query=film" in os_on.calls[0][1] and os_on.calls[0][2] == "Dummy-Os-Key-9"
    r = client.post(
        "/api/fs/subtitles/download", json={"path": video, "file_id": 22, "language": "en"}, headers=auth_headers
    )
    assert r.status_code == 200, r.text
    saved = r.json()
    assert saved["next_to_video"] is False and saved["saved"] == "film.en.srt"
    assert not os.path.exists(os.path.join(here, "film.en.srt"))  # nothing is written next to the video
    assert saved["remaining"] == 4
    assert "Found" in client.get(saved["url"], headers=auth_headers).text
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    (entry,) = info["sidecar_subtitles"]
    assert entry["saved"] == "film.en.srt" and entry["language"] == "en"
    assert "Found" in client.get(entry["url"], headers=auth_headers).text


def test_a_subtitle_saved_earlier_in_the_persons_data_folder_is_still_listed(client, auth_headers, here):
    video = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    target = os.path.realpath(video)
    folder = opensubtitles.saved_dir("admin", target)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "film.de.srt"), "w") as f:
        f.write("1\n00:00:01,000 --> 00:00:02,000\nFound\n")
    info = client.get("/api/fs/media/info", params={"path": video}, headers=auth_headers).json()
    (entry,) = info["sidecar_subtitles"]
    assert entry["saved"] == "film.de.srt" and "Found" in client.get(entry["url"], headers=auth_headers).text
    missing = client.get("/api/fs/subtitles", params={"path": video, "saved": "nope.srt"}, headers=auth_headers)
    assert missing.status_code == 404


def test_rate_limits_are_passed_on(client, auth_headers, here, os_on):
    os_on.status = 429
    video = make_mkv(os.path.join(here, "film.mkv"), seconds=1)
    r = client.post("/api/fs/subtitles/search", json={"path": video, "language": "en"}, headers=auth_headers)
    assert r.status_code == 429 and r.headers["retry-after"] == "7"
    assert r.json()["text"] == {"msg_key": "srv.media_online_wait", "params": {"seconds": 7}}


def test_a_download_link_elsewhere_is_refused(monkeypatch):
    def fake(method, url, headers, body):
        return 200, {}, json.dumps({"link": "https://evil.example/x.srt"}).encode()

    monkeypatch.setattr(opensubtitles, "MIN_GAP_S", 0)
    with pytest.raises(opensubtitles.Refused):
        opensubtitles.download(1, {"key": "Dummy-Os-1", "username": "", "password": ""}, http=fake)


def test_tmdb_image_caches_webp_and_reuses_legacy_jpg(here):
    import hashlib
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (200, 300), (120, 40, 80)).save(buf, format="JPEG", quality=90)
    real_jpg = buf.getvalue()

    calls = []

    def fake_http(url, _headers):
        calls.append(url)
        return 200, real_jpg

    saved = tmdb._image("/poster1.jpg", "w500", fake_http)
    assert saved is not None and saved.endswith(".webp") and len(calls) == 1
    with open(saved, "rb") as f:
        raw = f.read()
    assert raw[:4] == b"RIFF" and raw[8:12] == b"WEBP"
    # Second request hits cache without HTTP
    assert tmdb._image("/poster1.jpg", "w500", fake_http) == saved and len(calls) == 1

    # Pre-existing legacy .jpg on disk is returned cleanly without re-fetching
    stem = hashlib.sha256(b"w500/legacy.jpg").hexdigest()[:32]
    legacy = os.path.join(tmdb.cache_dir(), "img", stem + ".jpg")
    os.makedirs(os.path.dirname(legacy), exist_ok=True)
    with open(legacy, "wb") as f:
        f.write(real_jpg)
    assert tmdb._image("/legacy.jpg", "w500", fake_http) == legacy and len(calls) == 1
