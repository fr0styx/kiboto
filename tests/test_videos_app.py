"""The Videos app: a home read only from Kib's index and the watch-progress database (no folder
listed, no video opened, no sleeping drive woken), posters that come from the cache while a drive
sleeps, and captions Kib makes only when a person asks (P1)."""

import io
import ipaddress
import json
import os
import shutil
import sqlite3
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.services import auto_captions, thumbs, transcribe, video_catalog, video_library, watch_progress
from backend.users_db import create_user


@pytest.fixture()
def here(monkeypatch, tmp_path):
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    folder = os.path.realpath(os.path.join(os.environ["POOL_PATH"], f"vapp-{uuid.uuid4().hex[:8]}"))
    os.makedirs(folder)
    auto_captions._jobs.clear()
    yield folder
    auto_captions._jobs.clear()
    while not auto_captions._queue.empty():
        auto_captions._queue.get_nowait()
    shutil.rmtree(folder, ignore_errors=True)


def _index(tmp_path, rows, tiers=None):
    """A Kib index holding (path, size, mtime_ns, modality) rows; `tiers` gives some paths their
    (visibility_tier, owner_username) as the indexer records them (else a public share)."""
    db = tmp_path / "index.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT UNIQUE,"
        " parent_dir TEXT, file_name TEXT, modality TEXT, size_bytes INTEGER, mtime_ns INTEGER,"
        " visibility_tier TEXT DEFAULT 'public_share', owner_username TEXT DEFAULT '', share_name TEXT DEFAULT '',"
        " allowed_users_csv TEXT DEFAULT '')"
    )
    tiers = tiers or {}
    conn.executemany(
        "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, modality, size_bytes, mtime_ns,"
        " visibility_tier, owner_username) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (p, os.path.dirname(p), os.path.basename(p), m, size, mt, *tiers.get(p, ("public_share", "")))
            for p, size, mt, m in rows
        ],
    )
    conn.commit()
    conn.close()
    return SimpleNamespace(db_path=str(db), _get_conn=lambda readonly=False: sqlite3.connect(db))


def _no_disk(here):
    """os.scandir/os.listdir that fail for anything under the test's folder (its 'drive')."""
    real_scandir, real_listdir = os.scandir, os.listdir

    def guard(real):
        def call(path=".", *a, **k):
            if str(path).startswith(here):
                raise AssertionError("a folder was listed or a video opened")
            return real(path, *a, **k)

        return call

    return patch.multiple(os, scandir=guard(real_scandir), listdir=guard(real_listdir))


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"password": password, "username": username})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


# --- the home -----------------------------------------------------------------------------------


def test_home_comes_from_the_index_and_places_without_touching_the_disks(client, auth_headers, here, tmp_path):
    films, show = f"{here}/Films", f"{here}/Show/Season 1"
    engine = _index(
        tmp_path,
        [
            (f"{films}/Old.mkv", 10, 1_000, "video"),
            (f"{films}/New.mkv", 20, 9_000, "video"),
            (f"{show}/Show.S01E02.mkv", 30, 5_000, "video"),
            (f"{show}/Show.S01E01.mkv", 30, 4_000, "video"),
            (f"{here}/.hidden/Secret.mkv", 1, 99_000, "video"),
            (f"{here}/notes.txt", 1, 99_000, "document"),
        ],
    )
    watched = f"{here}/Elsewhere/Home movie.mp4"
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", watched, 120, 600)
        watch_progress.put("admin", f"{films}/Old.mkv", 590, 600)  # watched to the end
    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        _no_disk(here),
    ):
        r = client.get("/api/videos/home?legacy=1", headers=auth_headers)
    assert r.status_code == 200, r.text
    home = r.json()
    assert home["indexed"] is True
    assert [i["name"] for i in home["continue"]] == ["Home movie.mp4"]
    assert home["continue"][0]["poster_url"].startswith("/api/videos/poster?")
    assert [i["name"] for i in home["recent"]] == ["New.mkv", "Show.S01E02.mkv", "Show.S01E01.mkv", "Old.mkv"]
    old = next(i for i in home["recent"] if i["name"] == "Old.mkv")
    assert old["progress"]["finished"] is True and "v=3e8" in old["poster_url"]
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(here):
        tops = client.get("/api/videos/folder", headers=auth_headers).json()["folders"]
    folders = {f["name"]: f for f in tops}
    assert list(folders) == ["Elsewhere", "Films", "Season 1"]  # by name; watched-only ones too
    assert folders["Films"]["count"] == 2 and "New.mkv" in folders["Films"]["poster_url"]
    assert folders["Season 1"]["parent"] == "Show" and folders["Elsewhere"]["count"] == 1


def test_without_an_index_the_home_says_so(client, auth_headers, here):
    with patch("backend.services.rag_engine._RAG_ENGINE", None):
        home = client.get("/api/videos/home?legacy=1", headers=auth_headers).json()
    assert home["indexed"] is False and home["recent"] == [] and home["next_up"] == []


def test_the_home_lists_only_what_the_person_may_open(client, here, tmp_path, monkeypatch):
    from backend.api import videos

    engine = _index(tmp_path, [(f"{here}/Mine/a.mkv", 1, 5, "video"), (f"{here}/Theirs/b.mkv", 1, 6, "video")])
    headers = _login(client, f"va_{uuid.uuid4().hex[:6]}", "share_user")
    monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: "/Mine" in path)
    monkeypatch.setattr(
        video_library, "access_clause", lambda p, alias="": video_library.EVERYONE
    )  # the per-path check alone
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        home = client.get("/api/videos/home?legacy=1", headers=headers).json()
        found = client.get("/api/videos/search", params={"q": "b"}, headers=headers).json()
        refused = client.get("/api/videos/folder", params={"path": f"{here}/Theirs"}, headers=headers)
        tops = client.get("/api/videos/folder", headers=headers).json()["folders"]
    assert [i["name"] for i in home["recent"]] == ["a.mkv"]
    assert [f["name"] for f in tops] == ["Mine"]
    assert found["items"] == [] and refused.status_code == 404


def test_people_who_see_few_folders_still_get_their_videos(client, here, tmp_path, monkeypatch):
    """The index's access rule is applied in the query: 700 newer videos the person may not open
    don't push theirs out of Recently added, folders and search (FM-7)."""
    from backend import places

    monkeypatch.setattr(places, "homes_root", lambda: f"{here}/homes")  # only the real homes count
    user = f"vk_{uuid.uuid4().hex[:6]}"
    headers = _login(client, user, "kid")
    mine = f"{here}/homes/{user}/Cartoons/Toon.mkv"
    others = [f"{here}/homes/someone/Clips/clip{n:03d}.mkv" for n in range(700)]
    rows = [(mine, 1, 1, "video")] + [(p, 1, 1_000 + n, "video") for n, p in enumerate(others)]
    tiers = {mine: ("user_home", user), **{p: ("user_home", "someone") for p in others}}
    engine = _index(tmp_path, rows, tiers)
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(here):
        home = client.get("/api/videos/home?legacy=1", headers=headers).json()
        found = client.get("/api/videos/search", params={"q": "toon"}, headers=headers).json()
        clips = client.get("/api/videos/search", params={"q": "clip"}, headers=headers).json()
        tops = client.get("/api/videos/folder", headers=headers).json()["folders"]
    assert [i["name"] for i in home["recent"]] == ["Toon.mkv"]
    assert [f["name"] for f in tops] == ["Cartoons"]
    assert [i["name"] for i in found["items"]] == ["Toon.mkv"] and clips["items"] == []


def test_a_folder_and_a_search_come_from_records_only(client, auth_headers, here, tmp_path):
    show = f"{here}/Show"
    engine = _index(
        tmp_path,
        [
            (f"{show}/Show.S01E10.mkv", 1, 3, "video"),
            (f"{show}/Show.S01E2.mkv", 1, 2, "video"),
            (f"{show}/Deeper/Other.mkv", 1, 4, "video"),
        ],
    )
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("admin", f"{show}/Show.S01E01.mkv", 30, 600)
    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        _no_disk(here),
    ):
        folder = client.get("/api/videos/folder", params={"path": show + "/"}, headers=auth_headers).json()
        found = client.get("/api/videos/search", params={"q": "  SHOW.s01 "}, headers=auth_headers).json()
        nothing = client.get("/api/videos/search", params={"q": " "}, headers=auth_headers).json()
    assert folder["name"] == "Show"
    assert [i["name"] for i in folder["items"]] == ["Show.S01E01.mkv", "Show.S01E2.mkv", "Show.S01E10.mkv"]
    assert folder["items"][0]["size"] is None and folder["items"][0]["progress"]["position"] == 30
    assert sorted(i["name"] for i in found["items"]) == ["Show.S01E01.mkv", "Show.S01E10.mkv", "Show.S01E2.mkv"]
    assert nothing["items"] == []
    assert client.get("/api/videos/folder", params={"path": "relative"}, headers=auth_headers).status_code == 400


def test_a_broken_index_gives_nothing_rather_than_an_error(here, tmp_path):
    db = tmp_path / "broken.db"
    sqlite3.connect(db).close()  # no table
    engine = SimpleNamespace(db_path=str(db), _get_conn=lambda readonly=False: sqlite3.connect(db))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        assert video_catalog.entries() == []
        assert video_library.cached_poster(f"{here}/x.mkv") is None


# --- posters ------------------------------------------------------------------------------------


def test_a_sleeping_drive_gives_only_a_cached_poster(client, auth_headers, here, tmp_path, monkeypatch):
    from backend.services import media_art

    film = f"{here}/Films/New.mkv"
    engine = _index(tmp_path, [(film, 20, 9_000, "video")])
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path / "thumbs"))
    monkeypatch.setattr(media_art, "render", lambda *a, **k: pytest.fail("nothing is made for a sleeping drive"))
    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        patch.object(video_library, "asleep", lambda p: True),
    ):
        miss = client.get("/api/videos/poster", params={"path": film}, headers=auth_headers)
        unknown = client.get("/api/videos/poster", params={"path": f"{here}/nope.mkv"}, headers=auth_headers)
        hit_file = thumbs._paths(thumbs._key_of(film, 20, 9_000, 256))[0]
        os.makedirs(os.path.dirname(hit_file), exist_ok=True)
        with open(hit_file, "wb") as f:
            f.write(b"RIFFwebp")
        hit = client.get("/api/videos/poster", params={"path": film}, headers=auth_headers)
        again = client.get(
            "/api/videos/poster", params={"path": film}, headers={**auth_headers, "If-None-Match": hit.headers["etag"]}
        )
    assert miss.status_code == 404 and unknown.status_code == 404
    assert hit.status_code == 200 and hit.content == b"RIFFwebp" and hit.headers["content-type"] == "image/webp"
    assert again.status_code == 304


def test_an_awake_drive_makes_the_poster(client, auth_headers, here, monkeypatch):
    from backend.services import media_art

    film = os.path.join(here, "film.mkv")
    with open(film, "wb") as f:
        f.write(b"x" * 100)
    made = []
    monkeypatch.setattr(media_art, "render", lambda path, kind, size, user: made.append((kind, size)) or b"WEBP")
    with patch.object(video_library, "asleep", lambda p: False):
        r = client.get("/api/videos/poster", params={"path": film, "v": "1"}, headers=auth_headers)
    assert r.status_code == 200 and r.content == b"WEBP" and "immutable" in r.headers["cache-control"]
    assert made == [("poster", video_library.POSTER_SIZE)]


def test_a_poster_the_person_may_not_open_is_not_found(client, here, monkeypatch):
    from backend.api import videos

    headers = _login(client, f"vb_{uuid.uuid4().hex[:6]}", "share_user")
    monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: False)
    r = client.get("/api/videos/poster", params={"path": f"{here}/a.mkv"}, headers=headers)
    assert r.status_code == 404


def test_cached_for_reads_the_cache_by_the_index_facts(tmp_path, monkeypatch):
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path))
    path = "/mnt/user/Films/a.mkv"
    assert thumbs.cached_for(path, 5, 7, 256) is None
    hit = thumbs._paths(thumbs._key_of(path, 5, 7, 256))[0]
    os.makedirs(os.path.dirname(hit))
    with open(hit, "wb") as f:
        f.write(b"pic")
    assert thumbs.cached_for(path, 5, 7, 256) == b"pic"
    st = SimpleNamespace(st_size=5, st_mtime_ns=7)
    assert thumbs._key(path, st, 256) == thumbs._key_of(path, 5, 7, 256)  # the same key as a real stat


def test_places_newest_first(here):
    with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
        watch_progress.put("ann", f"{here}/a.mkv", 20, 100)
        watch_progress.put("ann", f"{here}/b.mkv", 30, 100)
    assert [os.path.basename(p["path"]) for p in watch_progress.places("Ann")] == ["b.mkv", "a.mkv"]
    assert list(video_library.places("ann")) == [f"{here}/b.mkv", f"{here}/a.mkv"]


# --- captions by Kib ----------------------------------------------------------------------------

CFG = {"transcribe_endpoint": "http://speech:8000/v1", "transcribe_model": "whisper"}


def test_cues_and_srt():
    long_text = "word " * 40
    cues = auto_captions.split_cue(0.0, 10.0, long_text)
    assert len(cues) == 3 and cues[0][0] == 0.0 and cues[-1][1] == pytest.approx(10.0)
    assert all(len(line) <= auto_captions.LINE_CHARS for _a, _b, text in cues for line in text.split("\n"))
    answer = {"segments": [{"start": 1.5, "end": 3.0, "text": " Hello there "}, {"start": 4, "end": 3, "text": "x"}]}
    assert auto_captions.cues_from(answer, 600.0, 600.0) == [(601.5, 603.0, "Hello there")]
    assert auto_captions.cues_from({"text": "Only text"}, 0.0, 8.0) == [(0.0, 8.0, "Only text")]
    assert auto_captions.cues_from({"segments": ["bad", {"start": "x", "end": 1, "text": "y"}]}, 0, 5) == []
    assert auto_captions.cues_from({}, 0.0, 8.0) == []
    srt = auto_captions.to_srt([(0.0, 1.25, "Hi"), (3661.5, 3662.0, "Later")])
    assert srt == "1\n00:00:00,000 --> 00:00:01,250\nHi\n\n2\n01:01:01,500 --> 01:01:02,000\nLater\n\n"
    assert auto_captions.lang_code("English") == "en" and auto_captions.lang_code("de") == "de"
    assert auto_captions.lang_code("") == "und" and auto_captions.lang_code("x1") == "und"


def test_the_timed_request_asks_for_segments_and_the_language(monkeypatch):
    sent = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        sent.append(req.data)
        return Resp(json.dumps({"text": "hi", "segments": []}).encode())

    monkeypatch.setattr(transcribe.urllib.request, "urlopen", fake)
    assert transcribe.send_piece_timed("http://s/audio/transcriptions", "whisper", b"RIFF", "de")["text"] == "hi"
    assert b"verbose_json" in sent[0] and b'name="language"\r\n\r\nde' in sent[0]
    monkeypatch.setattr(transcribe.urllib.request, "urlopen", lambda req, timeout=None: Resp(b"plain words"))
    assert transcribe.send_piece_timed("http://s/x", "whisper", b"RIFF") == {"text": "plain words"}
    monkeypatch.setattr(transcribe.urllib.request, "urlopen", lambda req, timeout=None: Resp(b"[1, 2]"))
    assert transcribe.send_piece_timed("http://s/x", "whisper", b"RIFF") == {}


def _film(here, name="film.mkv"):
    from tests.media_samples import make_mkv

    return make_mkv(os.path.join(here, name), seconds=2)


@pytest.fixture()
def speech_here(monkeypatch):
    """The speech server `speech` is an app on this machine's Docker network (172.18.0.0/16) and
    `elsewhere` a computer on the home network; nothing reads the machine's own interfaces."""
    from backend.services import ssrf_guard

    names = {"speech": "172.18.0.5", "elsewhere": "192.168.1.50"}
    monkeypatch.setattr(
        ssrf_guard, "_resolve_host_ips", lambda name: [ipaddress.ip_address(names[name])] if name in names else []
    )
    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda run=None: {"192.168.1.10"})
    monkeypatch.setattr(ssrf_guard, "_host_addresses", lambda run=None: set())
    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [ipaddress.ip_network("172.18.0.0/16")])
    return names


@pytest.fixture()
def speech(monkeypatch, speech_here):
    """Kib with a speech server on this NAS that hears two lines in English."""
    monkeypatch.setattr(auto_captions, "_rag_config", lambda: CFG)
    monkeypatch.setattr(auto_captions, "_ensure_worker", lambda: None)  # the test runs the queue itself
    calls = []

    def hear(url, model, wav, language=""):
        calls.append((url, model, language))
        return {"language": "english", "segments": [{"start": 0.2, "end": 1.0, "text": "Hello"}]}

    monkeypatch.setattr(transcribe, "send_piece_timed", hear)
    return calls


def test_captions_are_made_on_request_and_saved_next_to_the_film(client, auth_headers, here, speech):
    film = _film(here)
    state = client.get("/api/videos/captions", params={"path": film}, headers=auth_headers).json()
    assert state == {"available": True, "why": "", "job": None}
    assert speech == []  # nothing runs by itself
    r = client.post("/api/videos/captions", json={"path": film}, headers=auth_headers)
    assert r.status_code == 202, r.text
    assert r.json()["job"]["status"] == "queued"
    again = client.post("/api/videos/captions", json={"path": film}, headers=auth_headers).json()
    assert again["job"]["id"] == r.json()["job"]["id"]  # the same film's job, not a second one
    assert auto_captions.run_next() is True
    job = client.get("/api/videos/captions", params={"path": film}, headers=auth_headers).json()["job"]
    assert job["status"] == "done" and job["percent"] == 100.0 and job["language"] == "en"
    srt = os.path.join(here, "film.en.srt")
    assert job["sidecar"]["path"] == srt and job["sidecar"]["url"].startswith("/api/fs/subtitles?")
    with open(srt, encoding="utf-8") as f:
        assert f.read() == "1\n00:00:00,200 --> 00:00:01,000\nHello\n\n"
    assert speech == [("http://speech:8000/v1/audio/transcriptions", "whisper", "")]
    assert auto_captions.run_next() is False


def test_a_read_only_folder_keeps_the_captions_in_the_persons_data_folder(client, auth_headers, here, speech):
    film = _film(here)
    with patch("backend.api.files.media_player.os.access", lambda p, mode: False):
        client.post("/api/videos/captions", json={"path": film, "language": "de"}, headers=auth_headers)
        auto_captions.run_next()
    job = auto_captions.state(film, "admin")
    assert job["status"] == "done" and job["language"] == "de" and job["sidecar"]["saved"] == "film.de.srt"
    assert not os.path.exists(os.path.join(here, "film.de.srt"))
    info = client.get("/api/fs/media/info", params={"path": film}, headers=auth_headers).json()
    assert any(s.get("saved") == "film.de.srt" for s in info["sidecar_subtitles"])  # in the subtitles menu


def test_captions_respect_who_may_use_kib(client, here, speech, monkeypatch):
    from backend.services import ai_access

    film = _film(here)
    headers = _login(client, f"vk_{uuid.uuid4().hex[:6]}", "kid")  # kids start with Kib off
    monkeypatch.setattr(ai_access, "role_access", lambda cfg=None, feature="ask": {"kid": False})
    monkeypatch.setattr("backend.api.files.media_player.readable_file", lambda path, principal: path)  # their share
    state = client.get("/api/videos/captions", params={"path": film}, headers=headers).json()
    assert state["available"] is False and state["why"] == "off_for_you"
    r = client.post("/api/videos/captions", json={"path": film}, headers=headers)
    assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.captions_kib_off"
    assert auto_captions._queue.empty()


def test_no_speech_model_no_captions(client, auth_headers, here, monkeypatch):
    film = _film(here)
    monkeypatch.setattr(auto_captions, "_rag_config", lambda: {})
    state = client.get("/api/videos/captions", params={"path": film}, headers=auth_headers).json()
    assert state["available"] is False and state["why"] == "no_server"
    r = client.post("/api/videos/captions", json={"path": film}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.captions_no_server"


def test_only_videos_get_captions(client, auth_headers, here, speech):
    doc = os.path.join(here, "notes.txt")
    with open(doc, "w") as f:
        f.write("x")
    r = client.get("/api/videos/captions", params={"path": doc}, headers=auth_headers)
    assert r.status_code == 415 and r.json()["text"]["msg_key"] == "srv.captions_not_video"


def test_a_queued_job_can_be_cancelled_and_three_wait_at_most(client, auth_headers, here, speech):
    films = [_film(here, f"f{i}.mkv") for i in range(4)]
    for f in films[:3]:
        assert client.post("/api/videos/captions", json={"path": f}, headers=auth_headers).status_code == 202
    r = client.post("/api/videos/captions", json={"path": films[3]}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.captions_busy"
    assert client.delete("/api/videos/captions", params={"path": films[0]}, headers=auth_headers).status_code == 200
    assert auto_captions.state(films[0], "admin")["status"] == "cancelled"
    assert client.delete("/api/videos/captions", params={"path": films[0]}, headers=auth_headers).status_code == 404
    assert auto_captions.run_next() is True  # the cancelled one is skipped
    assert auto_captions.state(films[0], "admin")["status"] == "cancelled"


def test_a_running_job_stops_at_the_next_piece(here, speech):
    film = _film(here)
    job = {"id": "job:x", "path": film, "owner": "ann", "status": "running", "language": "", "cancel": True}
    auto_captions.make(job, CFG)
    assert job["status"] == "cancelled" and speech == []


def test_failures_are_said(here, speech, monkeypatch):
    film = _film(here)

    def job():
        return {"id": "job:y", "path": film, "owner": "ann", "status": "running", "language": "", "save": None}

    monkeypatch.setattr(transcribe, "duration_secs", lambda p: None)
    j = job()
    auto_captions.make(j, CFG)
    assert j["status"] == "error" and j["error_key"] == "captions_no_sound"
    monkeypatch.setattr(transcribe, "duration_secs", lambda p: auto_captions.MAX_SECS + 1)
    j = job()
    auto_captions.make(j, CFG)
    assert j["error_key"] == "captions_too_long"
    monkeypatch.setattr(transcribe, "duration_secs", lambda p: 2.0)
    monkeypatch.setattr(transcribe, "send_piece_timed", lambda *a, **k: {"text": ""})
    j = job()
    auto_captions.make(j, CFG)
    assert j["error_key"] == "captions_none_heard"

    def down(*a, **k):
        raise OSError("refused")

    monkeypatch.setattr(transcribe, "send_piece_timed", down)
    j = job()
    auto_captions.make(j, CFG)
    assert j["error_key"] == "captions_server_failed"


def test_one_failing_film_never_stops_the_queue(here, speech, monkeypatch):
    film = _film(here)
    auto_captions.start(film, "ann", "", lambda data, lang: {"path": film}, CFG)

    def broken(job, cfg=None):
        raise RuntimeError("the decoder stopped")

    monkeypatch.setattr(auto_captions, "make", broken)
    assert auto_captions.run_next() is True
    assert auto_captions.state(film, "ann")["error_key"] == "captions_failed"


def test_another_persons_job_is_neither_shown_nor_doubled(here, speech):
    film = _film(here)
    auto_captions.start(film, "ann", "", lambda data, lang: {"path": film}, CFG)
    assert auto_captions.state(film, "bob") is None
    with pytest.raises(auto_captions.Refused) as e:
        auto_captions.start(film, "bob", "", lambda data, lang: {"path": film}, CFG)
    assert e.value.key == "captions_other"
    assert auto_captions.cancel(film, "bob") is False and auto_captions.cancel(film, "bob", everyone=True) is True


def test_the_worker_runs_the_queue_and_ends_when_it_is_empty(here, monkeypatch):
    monkeypatch.setattr(auto_captions, "run_next", lambda timeout=0.0: False)
    auto_captions._worker["thread"] = SimpleNamespace(is_alive=lambda: True)
    auto_captions._run()
    assert auto_captions._worker["thread"] is None


# --- captions only from a speech server on this NAS (P1) ----------------------------------------

ELSEWHERE = {"transcribe_endpoint": "http://elsewhere:9000/v1", "transcribe_model": "whisper"}


def test_a_speech_server_elsewhere_gets_no_sound(client, auth_headers, here, speech, monkeypatch):
    film = _film(here)
    monkeypatch.setattr(auto_captions, "_rag_config", lambda: ELSEWHERE)
    state = client.get("/api/videos/captions", params={"path": film}, headers=auth_headers).json()
    assert state["available"] is False and state["why"] == "not_here"
    r = client.post("/api/videos/captions", json={"path": film}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.captions_not_here"
    assert auto_captions._queue.empty() and speech == []


def test_a_name_that_moves_away_stops_the_job_before_any_sound_is_sent(here, speech, speech_here):
    film = _film(here)
    auto_captions.start(film, "ann", "", lambda data, lang: {"path": film}, CFG)
    speech_here["speech"] = "203.0.113.7"  # the name now points somewhere else
    assert auto_captions.run_next() is True
    job = auto_captions.state(film, "ann")
    assert job["status"] == "error" and job["error_key"] == "captions_not_here"
    assert speech == []


def test_kibs_settings_say_when_films_get_no_captions(client, auth_headers, speech_here, monkeypatch):
    from backend.api import media

    cfg = dict(ELSEWHERE)
    engine = SimpleNamespace(get_config=lambda: cfg, update_config=lambda u: {**cfg, **u})
    monkeypatch.setattr(media, "get_rag_engine", lambda: engine)
    monkeypatch.setattr(media, "encryption_at_rest", lambda: "off")
    assert client.get("/api/ai/config", headers=auth_headers).json()["captions"] == "not_here"
    cfg["transcribe_endpoint"] = "http://speech:8000/v1"
    assert client.get("/api/ai/config", headers=auth_headers).json()["captions"] == ""
    assert media.captions_server({}) == "no_server"
    saved = client.post(
        "/api/ai/config", json={"transcribe_endpoint": "http://elsewhere:9000/v1"}, headers=auth_headers
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["captions"] == "not_here"  # saved for transcripts, and the card says films get none
