"""Videos online details (P2): the household's TMDb key and OpenSubtitles account (sealed, never
sent back, written to the security log), details fetched in the background from the index's names
alone (no folder listed, no video opened, only the fixed hosts asked, limits kept), the cache and
its cap, age limits per person applied on the server everywhere Videos lists or plays, and
subtitles kept in Kiboto's cache by the video's path. Made-up titles and a fake internet only."""

import json
import os
import sqlite3
import time
import uuid
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

from backend.services import (
    opensubtitles,
    video_catalog,
    video_library,
    video_meta,
    video_online,
    video_ratings,
    watch_progress,
)
from backend.users_db import create_user

JPEG = b"\xff\xd8\xff\xe0" + b"k" * 200
TMDB_V3 = "test-v3-abc"


@pytest.fixture()
def tree(monkeypatch, tmp_path):
    """A data folder of its own, fresh caches, every drive asleep and no video may be opened."""
    from backend import config

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setattr(video_catalog, "_cache", {"key": None, "entries": [], "by_path": {}})
    monkeypatch.setattr(video_meta, "_mem", {"stamp": None, "checked": 0.0, "rows": {}, "by_id": {}})
    monkeypatch.setattr(
        video_meta, "_state", {"running": False, "last_run": None, "error": "", "backoff_until": 0.0, "done": 0}
    )
    monkeypatch.setattr(video_meta, "GAP_S", {"tmdb": 0, "img": 0, "tvmaze": 0})
    monkeypatch.setattr(video_meta, "_http", lambda url, headers: pytest.fail(f"real network: {url}"))
    monkeypatch.setattr(watch_progress, "_ready", set())
    monkeypatch.setattr(video_library, "asleep", lambda p: True)
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: pytest.fail("a video was opened"))
    monkeypatch.setattr(opensubtitles, "movie_hash", lambda p: pytest.fail("a video was read for its hash"))
    return f"/mnt/vm-{uuid.uuid4().hex[:8]}"


def _index(tmp_path, paths):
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
    for p in paths:
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at) VALUES (?, ?, ?, ?, 'video', 10, ?, ?)",
            (p, os.path.dirname(p), os.path.basename(p), os.path.splitext(p)[1], 1_700_000_000 * 10**9, 1_700_000_000),
        )
    conn.commit()
    conn.close()
    return SimpleNamespace(db_path=str(db), _get_conn=lambda readonly=False: sqlite3.connect(db))


def _library(root):
    return [
        f"{root}/Films/Lantern Bay (2017)/Lantern Bay (2017).mkv",
        f"{root}/Films/Saltmarsh (2016)/Saltmarsh.2016.1080p.mkv",
        f"{root}/Films/Amber Coast (2011)/Amber Coast (2011).mkv",
        f"{root}/TV/Harbour Lights/Season 1/Harbour Lights S01E01.mkv",
        f"{root}/TV/Harbour Lights/Season 1/Harbour Lights S01E02.mkv",
        f"{root}/Phone/DCIM/VID_20240512_101500.mp4",
    ]


MOVIES = {
    "Lantern Bay": {"id": 101, "certs": {"US": "PG-13", "DE": "12"}, "genres": ["Drama", "Mystery"]},
    "Saltmarsh": {"id": 102, "certs": {"US": "R", "DE": "16"}, "genres": ["Thriller"]},
}


class FakeNet:
    """TMDb, its pictures and TVmaze, answering from made-up data; every call is kept."""

    def __init__(self):
        self.calls = []
        self.status = {}

    def __call__(self, url, headers):
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        self.calls.append((u.hostname, u.path, q, dict(headers)))
        if (u.hostname, u.path) in self.status:
            return self.status[(u.hostname, u.path)]
        if u.hostname == "image.tmdb.org":
            return 200, {"Content-Type": "image/jpeg"}, JPEG
        if u.hostname == "api.tvmaze.com":
            eps = [{"season": 1, "number": 2, "name": "The Keeper"}]
            return 200, {}, json.dumps({"name": q.get("q"), "_embedded": {"episodes": eps}}).encode()
        assert u.hostname == "api.themoviedb.org" and q.get("api_key") == TMDB_V3
        return 200, {}, json.dumps(self.tmdb(u.path, q)).encode()

    def tmdb(self, path, q):
        if path == "/3/search/movie":
            hit = MOVIES.get(q["query"])
            if not hit:
                return {"results": []}
            other = {"id": 900, "title": f"{q['query']} Returns", "release_date": "2020-01-01"}
            return {
                "results": [other, {"id": hit["id"], "title": q["query"], "release_date": f"{q.get('year')}-05-01"}]
            }
        if path.startswith("/3/movie/"):
            name, hit = next((n, h) for n, h in MOVIES.items() if f"/{h['id']}" in path)
            dates = [
                {"iso_3166_1": c, "release_dates": [{"type": 1, "certification": ""}, {"type": 3, "certification": v}]}
                for c, v in hit["certs"].items()
            ]
            return {
                "id": hit["id"],
                "title": name,
                "release_date": "2017-05-01",
                "overview": f"A made-up plot of {name}.",
                "genres": [{"name": g} for g in hit["genres"]],
                "poster_path": f"/p{hit['id']}.jpg",
                "backdrop_path": f"/b{hit['id']}.jpg",
                "release_dates": {"results": dates},
            }
        if path == "/3/search/tv":
            return {"results": [{"id": 202, "name": "Harbour Lights", "first_air_date": "2019-02-02"}]}
        if path == "/3/tv/202":
            return {
                "id": 202,
                "name": "Harbour Lights",
                "first_air_date": "2019-02-02",
                "overview": "A made-up show about a lighthouse.",
                "genres": [{"name": "Drama"}],
                "poster_path": "/p202.jpg",
                "backdrop_path": None,
                "content_ratings": {"results": [{"iso_3166_1": "US", "rating": "TV-PG"}]},
            }
        return {}


def _no_disk(root):
    real_scandir, real_listdir = os.scandir, os.listdir

    def guard(real):
        def call(path=".", *a, **k):
            if str(path).startswith(root):
                raise AssertionError("a folder was listed")
            return real(path, *a, **k)

        return call

    return patch.multiple(os, scandir=guard(real_scandir), listdir=guard(real_listdir))


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"password": password, "username": username})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _fetched(tmp_path, root, tvmaze=False):
    """An index of the made-up library, a household key and one fetch pass; returns the fake net."""
    video_online.save({"tmdb": {"key": TMDB_V3, "tvmaze": tvmaze}})
    net = FakeNet()
    video_meta.run_once(http=net)
    return net


# --- the household's settings --------------------------------------------------------------------------


def test_secrets_are_sealed_never_shown_and_removable(tree):
    from backend import config

    assert video_online.public()["tmdb"] == {
        "key_set": False,
        "fetch": True,
        "tvmaze": False,
        "country": "US",
        "set_at": None,
    }
    assert not video_online.fetch_on() and video_online.subtitle_creds("nobody") is None
    done = video_online.save(
        {
            "tmdb": {"key": " test-key-123 ", "fetch": True, "country": "DE"},
            "opensubtitles": {"key": "os-key-1", "username": "house", "password": "pw-1"},
        }
    )
    assert done == {"tmdb": ["key_set", "switches"], "opensubtitles": ["account_set", "key_set"]}
    with open(os.path.join(config.DATA_DIR, "videos_online.json")) as fh:
        raw = fh.read()
    assert "test-key-123" not in raw and "os-key-1" not in raw and "pw-1" not in raw and "enc" in raw
    pub = json.dumps(video_online.public())
    assert "test-key-123" not in pub and "pw-1" not in pub
    assert video_online.tmdb_key() == "test-key-123" and video_online.country() == "DE"
    assert video_online.fetch_on() and not video_online.tvmaze_on()
    assert video_online.subtitle_creds("nobody") == {"key": "os-key-1", "username": "house", "password": "pw-1"}
    video_online.save({"tmdb": {"fetch": False}})
    assert not video_online.fetch_on()
    assert video_online.save({"tmdb": {"key": ""}, "opensubtitles": {"key": ""}}) == {
        "tmdb": ["key_removed"],
        "opensubtitles": ["key_removed"],
    }
    pub = video_online.public()
    assert not pub["tmdb"]["key_set"] and pub["opensubtitles"] == {
        "key_set": False,
        "username": "",
        "password_set": False,
    }
    assert video_online.opensubtitles_creds() is None


def test_only_administrators_set_keys_and_each_change_is_logged(client, auth_headers, tree):
    from backend.users_db import users_db_session

    r = client.put("/api/videos/online", json={"tmdb": {"key": "test-key-456"}}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["tmdb"]["key_set"] is True and "test-key-456" not in r.text
    assert "status" in r.json() and r.json()["countries"] == ["US", "GB", "DE", "FR", "ES"]
    got = client.get("/api/videos/online", headers=auth_headers)
    assert "test-key-456" not in got.text and got.json()["tmdb"]["key_set"] is True
    bad = client.put("/api/videos/online", json={"tmdb": {"country": "XX"}}, headers=auth_headers)
    client.put("/api/videos/online", json={"tmdb": {"key": ""}}, headers=auth_headers)
    off = client.post("/api/videos/online/fetch", headers=auth_headers)
    sam = _login(client, f"vm_{uuid.uuid4().hex[:6]}", "share_user")
    refused = client.put("/api/videos/online", json={"tmdb": {"key": "nope-nope-nope"}}, headers=sam)
    refused_get = client.get("/api/videos/online", headers=sam)
    assert bad.status_code == 422 and off.status_code == 409
    assert refused.status_code == 403 and refused_get.status_code == 403
    with users_db_session(None) as conn:
        rows = conn.execute(
            "SELECT event_type, details_json FROM security_audit_log WHERE event_type LIKE 'videos.%' ORDER BY id"
        ).fetchall()
    events = [r["event_type"] for r in rows]
    assert [e.split(".") for e in events[-2:]] == [["videos", "tmdb", "key_set"], ["videos", "tmdb", "key_removed"]]
    assert all("test-key-456" not in (r["details_json"] or "") for r in rows)


# --- fetching ---------------------------------------------------------------------------------------------


def test_details_come_from_the_names_alone_and_only_fixed_hosts_are_asked(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        net = _fetched(tmp_path, tree, tvmaze=True)
        films = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()["items"]
        shows = client.get("/api/videos/section", params={"kind": "shows"}, headers=auth_headers).json()["shows"]
        show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=auth_headers).json()
        lantern = films[1]["path"]
        item = client.get("/api/videos/item", params={"path": lantern}, headers=auth_headers).json()
        art = client.get(item["details"]["poster_url"], headers=auth_headers)
        no_art = client.get("/api/videos/art", params={"id": "0" * 16}, headers=auth_headers)
        bad_id = client.get("/api/videos/art", params={"id": "../x"}, headers=auth_headers)
        status = client.get("/api/videos/online", headers=auth_headers).json()["status"]
    assert {h for h, *_ in net.calls} <= {"api.themoviedb.org", "image.tmdb.org", "api.tvmaze.com"}
    sent = " ".join(json.dumps(q) for _h, _p, q, _hd in net.calls)
    assert tree not in sent and ".mkv" not in sent  # titles and years only, never a path
    asked = [(p, q.get("query"), q.get("year")) for h, p, q, _ in net.calls if p.startswith("/3/search/movie")]
    assert ("/3/search/movie", "Lantern Bay", "2017") in asked and ("/3/search/movie", "Amber Coast", None) in asked
    assert [f["title"] for f in films] == ["Amber Coast", "Lantern Bay", "Saltmarsh"]
    assert [f["rating"] for f in films] == [None, "PG-13", "R"]
    assert films[1]["poster_url"].startswith("/api/videos/art?id=") and "/api/videos/poster" in films[0]["poster_url"]
    det = item["details"]
    assert det["plot"] == "A made-up plot of Lantern Bay." and det["genres"] == ["Drama", "Mystery"]
    assert det["certs"] == {"US": "PG-13", "DE": "12"} and det["source"] == "tmdb" and "backdrop_url" in det
    assert art.status_code == 200 and art.content == JPEG and "immutable" in art.headers["cache-control"]
    assert no_art.status_code == 404 and bad_id.status_code == 404
    assert shows[0]["rating"] == "TV-PG" and shows[0]["poster_url"].startswith("/api/videos/art")
    assert show["plot"] == "A made-up show about a lighthouse." and show["source"] == "tmdb"
    eps = show["seasons"][0]["episodes"]
    assert [e["ep_title"] for e in eps] == ["", "The Keeper"] and eps[1]["title"] == "The Keeper"
    assert status["titles"] == 4 and status["matched"] == 3 and status["not_found"] == 1 and status["waiting"] == 0
    assert status["cache_bytes"] == 5 * len(JPEG)  # three posters and two backdrops, none for home videos


def test_a_second_pass_asks_nothing_new_and_a_week_later_retries_the_misses(tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        _fetched(tmp_path, tree)
        again = FakeNet()
        video_meta.run_once(http=again)
        later = FakeNet()
        video_meta.run_once(http=later, now=time.time() + 8 * 86400)
    assert again.calls == []
    assert {q.get("query") for _h, p, q, _ in later.calls} == {"Amber Coast"}


def test_too_many_requests_pauses_and_a_refused_key_stops(tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        video_online.save({"tmdb": {"key": TMDB_V3}})
        net = FakeNet()
        net.status[("api.themoviedb.org", "/3/search/movie")] = (429, {"Retry-After": "30"}, b"")
        st = video_meta.run_once(http=net)
        assert st["error"] == "rate_limited" and len(net.calls) == 1
        assert st["backoff_until"] and st["backoff_until"] > time.time() + 20
        quiet = FakeNet()
        video_meta.run_once(http=quiet)  # still waiting
        assert quiet.calls == []
        video_meta._state["backoff_until"] = 0.0
        net.status = {("api.themoviedb.org", "/3/search/movie"): (401, {}, b"")}
        assert video_meta.run_once(http=net)["error"] == "key_refused"
        video_meta.kick()
        assert video_meta._state["error"] == ""
        net.status = {("api.themoviedb.org", "/3/search/movie"): (503, {}, b"")}
        assert video_meta.run_once(http=net)["error"] == "unreachable"
        video_online.save({"tmdb": {"fetch": False}})
        off = FakeNet()
        video_meta.run_once(http=off)
        assert off.calls == []


def test_addresses_are_built_on_fixed_hosts_and_redirects_are_refused():
    import urllib.error

    url = video_meta._url("tmdb", "/3/search/movie", {"query": "a b", "year": None})
    assert url == "https://api.themoviedb.org/3/search/movie?query=a+b"
    assert video_meta._url("img", "/t/p/w342/x y.jpg").startswith("https://image.tmdb.org/t/p/w342/x%20y.jpg")
    with pytest.raises(urllib.error.HTTPError):
        video_meta._NoRedirects().redirect_request(None, None, 302, "Found", {}, "https://elsewhere.example/")
    assert video_meta._image("http://evil/x.jpg", "w342", "0" * 16, "p", lambda u, h: pytest.fail("asked")) is None


def test_the_picture_cache_keeps_under_its_cap_and_forgets_gone_titles(tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        _fetched(tmp_path, tree)
        orphan = os.path.join(video_meta.cache_dir(), "img", "ffffffffffffffff-p.jpg")
        with open(orphan, "wb") as fh:
            fh.write(JPEG)
        conn = video_meta._connect()
        try:
            left = video_meta.prune(conn, time.time(), cap=3 * len(JPEG))
            assert left <= 3 * len(JPEG) and not os.path.exists(orphan)
            backdrops = [r[0] for r in conn.execute("SELECT backdrop FROM titles")]
            assert backdrops == [None] * len(backdrops)  # backdrops go before posters
            video_meta.prune(conn, time.time() + 31 * 86400)
            assert conn.execute("SELECT COUNT(*) FROM titles").fetchone()[0] == 0
        finally:
            conn.close()


# --- age limits ---------------------------------------------------------------------------------------------


def test_ratings_read_like_people_expect():
    assert video_ratings.age_of("PG-13", "US") == 13 and video_ratings.age_of("TV-MA", "US") == 17
    assert video_ratings.age_of("12A", "GB") == 12 and video_ratings.age_of("16", "DE") == 16
    assert video_ratings.age_of("NR", "US") is None and video_ratings.age_of("Banned", "US") is None
    assert video_ratings.age_for({"DE": "12", "US": "PG-13"}, "DE") == 12
    assert video_ratings.age_for({"US": "R", "FR": "12"}, "DE") == 17  # the strictest known
    assert video_ratings.age_for({}, "US") is None
    assert video_ratings.shown({"DE": "12", "US": "PG-13"}, "DE") == "12"
    assert video_ratings.shown({"US": "PG-13"}, "GB") == "PG-13" and video_ratings.shown({}, "US") is None
    assert video_ratings.choices()["US"][2] == {"rating": "PG-13", "age": 13}


def test_own_limit_names_the_rating_or_the_age(monkeypatch):
    monkeypatch.setattr(video_ratings, "_all", lambda: {"sam": {"country": "GB", "max_age": 12}})
    assert video_ratings.own_limit("Sam") == {"country": "GB", "max_age": 12, "unrated": False, "rating": "12A"}
    monkeypatch.setattr(video_ratings, "_all", lambda: {"sam": {"country": "US", "max_age": 11}})
    assert video_ratings.own_limit("sam")["rating"] == "11+"
    assert video_ratings.own_limit("nobody") is None


def test_a_limit_hides_and_refuses_everywhere_videos_lists_or_plays(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import media_progress, videos, videos_lists, videos_online

    everyone = lambda p: lambda path: True  # noqa: E731
    for mod in (videos, videos_lists, videos_online, media_progress):
        monkeypatch.setattr(mod, "indexed_path_checker", everyone)
    engine = _index(tmp_path, _library(tree))
    kid = f"vk_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid, "kid")
    lantern, salt = _library(tree)[0], _library(tree)[1]
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        _fetched(tmp_path, tree)
        before = client.get("/api/videos/home", headers=kid_headers).json()["counts"]
        r = client.put(
            f"/api/videos/ratings/{kid}", json={"country": "US", "max_age": 13, "unrated": False}, headers=auth_headers
        )
        assert r.status_code == 200 and r.json()["limit"] == {"country": "US", "max_age": 13, "unrated": False}
        with patch.object(watch_progress, "fingerprint", lambda p: "c1:" + p):
            watch_progress.put(kid, salt, 100, 6000)  # started before the limit
        home = client.get("/api/videos/home?legacy=1", headers=kid_headers).json()
        films = client.get("/api/videos/section", params={"kind": "films"}, headers=kid_headers).json()["items"]
        search = client.get("/api/videos/search", params={"q": "salt"}, headers=kid_headers).json()
        hidden = client.get("/api/videos/item", params={"path": salt}, headers=kid_headers)
        shown = client.get("/api/videos/item", params={"path": lantern}, headers=kid_headers)
        show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=kid_headers)
        cont = client.get("/api/media/continue", headers=kid_headers).json()["items"]
        lists = client.post(
            "/api/videos/lists/mine/items", json={"paths": [salt, lantern], "action": "add"}, headers=kid_headers
        )
        mine = client.get("/api/videos/lists", headers=kid_headers).json()["lists"][0]
        adult = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()["items"]
        people = client.get("/api/videos/ratings", headers=auth_headers).json()
        refused = client.put(f"/api/videos/ratings/{kid}", json={"country": None}, headers=kid_headers)
        unknown = client.put("/api/videos/ratings/nobody-here", json={"country": None}, headers=auth_headers)
        wrong = client.put(f"/api/videos/ratings/{kid}", json={"country": "US", "max_age": 14}, headers=auth_headers)
        client.put(
            f"/api/videos/ratings/{kid}", json={"country": "US", "max_age": 13, "unrated": True}, headers=auth_headers
        )
        unrated_on = client.get("/api/videos/home", headers=kid_headers).json()["counts"]
        own = client.get("/api/videos/library", headers=kid_headers).json()
        admins = client.get("/api/videos/library", headers=auth_headers).json()
    assert own["my_limit"] == {"country": "US", "max_age": 13, "unrated": True, "rating": "PG-13"}
    assert own["adult"] is False and admins["adult"] is True and admins["my_limit"] is None
    assert before == {"films": 3, "shows": 1, "home": 1}
    assert home["counts"] == {"films": 1, "shows": 1, "home": 1}  # unrated films hidden; home videos stay
    assert home["limited"] is True
    assert [f["title"] for f in films] == ["Lantern Bay"] and home["continue"] == []
    assert search["items"] == [] and hidden.status_code == 404 and shown.status_code == 200
    assert show.status_code == 200 and cont == []
    assert lists.status_code == 200 and [i["path"] for i in mine["items"]] == [lantern]
    assert len(adult) == 3  # nobody else changes
    me = next(p for p in people["people"] if p["username"] == kid)
    assert me["limit"]["max_age"] == 13 and people["details_on"] is True and "US" in people["choices"]
    assert me["color"] == ""  # the initial's colour the person picked: none yet
    assert refused.status_code == 403 and unknown.status_code == 404 and wrong.status_code == 422
    assert unrated_on == {"films": 2, "shows": 1, "home": 1}


def test_the_players_routes_refuse_a_video_over_the_limit(tree, tmp_path):
    from backend.api.files import media_player
    from backend.errors import ApiError

    engine = _index(tmp_path, _library(tree))
    lantern, salt = _library(tree)[0], _library(tree)[1]
    kid = SimpleNamespace(is_system=False, username="vk_player")
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        _fetched(tmp_path, tree)
        media_player.check_rating(salt, kid)  # no limit yet
        video_ratings.set_limit("vk_player", "DE", 12)
        media_player.check_rating(lantern, kid)  # DE 12
        media_player.check_rating(_library(tree)[5], kid)  # a home video in the index: always shown
        media_player.check_rating(f"{tree}/notes.txt", kid)  # not a video
        with pytest.raises(ApiError) as e:
            media_player.check_rating(salt, kid)  # DE 16
        assert e.value.status_code == 403
        with pytest.raises(ApiError):
            media_player.check_rating(f"{tree}/Elsewhere/unknown.mkv", kid)  # not in the index: unrated
        from backend.api.files import preview

        with patch.object(preview, "check_user_path_access", lambda p, pr: None), pytest.raises(ApiError) as e:
            preview.video_target(salt, kid)  # the stream, compat, HLS and trickplay routes start here
        assert e.value.status_code == 403
        assert video_ratings.allows_path("someone_else", salt)
        video_ratings.forget_person("vk_player")
        assert video_ratings.limit_for("vk_player") is None
    with pytest.raises(ValueError):
        video_ratings.set_limit("x", "US", 12)


# --- subtitles from a film's page ------------------------------------------------------------------------------


class FakeOs:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if "/subtitles?" in url:
            files = [{"file_id": 7, "file_name": "lb.en.srt"}]
            data = {"data": [{"attributes": {"language": "en", "release": "LB", "download_count": 3, "files": files}}]}
            return 200, {}, json.dumps(data).encode()
        if url.endswith("/download"):
            return 200, {}, json.dumps({"link": "https://dl.opensubtitles.com/x/7.srt", "remaining": 9}).encode()
        if url.startswith("https://dl.opensubtitles.com/"):
            return 200, {}, b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"
        return 404, {}, b""


def test_household_subtitles_are_found_by_name_while_asleep_and_kept_in_the_cache(
    client, auth_headers, tree, tmp_path, monkeypatch
):
    from backend.api import videos, videos_online

    monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: True)
    monkeypatch.setattr(videos_online, "indexed_path_checker", lambda p: lambda path: True)
    fake = FakeOs()
    monkeypatch.setattr(opensubtitles, "_http", fake)
    monkeypatch.setattr(opensubtitles, "MIN_GAP_S", 0)
    engine = _index(tmp_path, _library(tree))
    lantern = _library(tree)[0]
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        off = client.post(
            "/api/videos/subtitles/search", json={"path": lantern, "language": "en"}, headers=auth_headers
        )
        item_off = client.get("/api/videos/item", params={"path": lantern}, headers=auth_headers).json()
        video_online.save({"opensubtitles": {"key": "house-os-1"}})
        item_on = client.get("/api/videos/item", params={"path": lantern}, headers=auth_headers).json()
        found = client.post(
            "/api/videos/subtitles/search", json={"path": lantern, "language": "en"}, headers=auth_headers
        )
        kept = client.post(
            "/api/videos/subtitles/download",
            json={"path": lantern, "file_id": 7, "language": "en"},
            headers=auth_headers,
        )
        nope = client.post("/api/videos/subtitles/search", json={"path": f"{tree}/a.txt"}, headers=auth_headers)
    assert off.status_code == 409 and item_off["subtitles_online"] is False and item_on["subtitles_online"] is True
    assert found.status_code == 200 and found.json()["by_name"] is True
    assert [r["file_id"] for r in found.json()["results"]] == [7] and "moviehash" not in fake.calls[0][1]
    body = kept.json()
    assert kept.status_code == 200 and body["saved"] == "Lantern Bay (2017).en.srt" and body["next_to_video"] is False
    assert opensubtitles.shared_for(lantern) == ["Lantern Bay (2017).en.srt"]
    assert os.path.dirname(opensubtitles.shared_dir(lantern)) == os.path.join(
        os.path.dirname(video_meta.cache_dir()), "subtitles"
    )
    assert not os.path.exists(os.path.dirname(lantern))  # nothing next to the video
    assert nope.status_code == 404


# --- only home videos the household marked skip the age limit ------------------------------------------------

GUESSED = "/mnt/user/Media/Deadpool.mkv"  # no year, no folder hint: the name guess says "home"
CAMERA = "/mnt/user/Downloads/VID_20240512_101500.mp4"  # a camera name outside any home folder
MARKED = "/mnt/user/Family/birthday party.mp4"  # in a folder an administrator marked as home videos
DCIM = "/mnt/user/Phone/DCIM/clip.mp4"  # in a camera folder
UNINDEXED = "/mnt/user/Family/new clip.mp4"  # in the marked folder, but not in Kib's index yet


def test_a_name_guess_never_counts_as_a_home_video_for_an_age_limit(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import media_progress, videos, videos_lists, videos_online
    from backend.api.files import media_player, preview
    from backend.errors import ApiError
    from backend.services import video_sections

    everyone = lambda p: lambda path: True  # noqa: E731
    for mod in (videos, videos_lists, videos_online, media_progress):
        monkeypatch.setattr(mod, "indexed_path_checker", everyone)
    monkeypatch.setattr(video_library, "cached_poster", lambda p: b"RIFF-poster")
    engine = _index(tmp_path, [GUESSED, CAMERA, MARKED, DCIM])
    kid = f"vk_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid, "kid")
    me = SimpleNamespace(is_system=False, username=kid)

    def home(headers):
        r = client.get("/api/videos/section", params={"kind": "home"}, headers=headers)
        return {i["path"] for i in r.json()["items"]}

    def refused(path):
        with pytest.raises(ApiError) as e:
            media_player.check_rating(path, me)
        return e.value.status_code

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk("/mnt/user"):
        video_catalog.set_folder_kind("/mnt/user/Family", "home")
        kinds = {e["path"]: (e["kind"], e.get("home_by"), e["indexed"]) for e in video_catalog.entries()}
        video_ratings.set_limit(kid, "US", 13, False)
        limited = home(kid_headers)
        search = client.get("/api/videos/search", params={"q": "deadpool"}, headers=kid_headers).json()
        guessed_page = client.get("/api/videos/item", params={"path": GUESSED}, headers=kid_headers)
        marked_page = client.get("/api/videos/item", params={"path": MARKED}, headers=kid_headers)
        guessed_poster = client.get("/api/videos/poster", params={"path": GUESSED}, headers=kid_headers)
        marked_poster = client.get("/api/videos/poster", params={"path": MARKED}, headers=kid_headers)
        media_player.check_rating(MARKED, me)  # plays
        media_player.check_rating(DCIM, me)
        stops = (refused(GUESSED), refused(CAMERA), refused(UNINDEXED))
        with patch.object(preview, "check_user_path_access", lambda p, pr: None), pytest.raises(ApiError):
            preview.video_target(GUESSED, me)  # stream, compat, HLS and trickplay
        unindexed = video_sections.item(video_sections.entry_for(UNINDEXED), {})
        listed = videos._list_items(me, lambda p: True, {}, [{"path": UNINDEXED}, {"path": MARKED}])
        adult = home(auth_headers)
        video_ratings.set_limit(kid, "US", 13, True)
        unrated_on = home(kid_headers)
        rated = lambda e: {"US": "R"} if e.get("path") in (GUESSED, MARKED) else {}  # noqa: E731
        with patch.object(video_meta, "certs_for", rated):
            r_rated = home(kid_headers)
            r_stop = refused(GUESSED)
    assert kinds == {
        GUESSED: ("home", "guess", True),
        CAMERA: ("home", "guess", True),
        MARKED: ("home", "folder", True),
        DCIM: ("home", "homedir", True),
    }
    assert limited == {MARKED, DCIM} and search["items"] == []
    assert guessed_page.status_code == 404 and marked_page.status_code == 200
    assert marked_page.json()["item"]["home_by"] == "folder" and marked_page.json()["item"]["indexed"] is True
    assert guessed_poster.status_code == 403 and marked_poster.status_code == 200  # the drive sleeps
    assert stops == (403, 403, 403)
    assert unindexed["indexed"] is False and unindexed["home_by"] == "folder"
    assert [i["path"] for i in listed] == [MARKED]  # a family list's unindexed video stays hidden
    assert adult == {GUESSED, CAMERA, MARKED, DCIM}
    assert unrated_on == {GUESSED, CAMERA, MARKED, DCIM}  # unrated allowed: guessed ones show
    assert r_rated == {CAMERA, MARKED, DCIM} and r_stop == 403  # rated over the limit; marked always shows


def test_files_downloads_and_previews_keep_the_age_limit(client, auth_headers, tree, tmp_path, monkeypatch):
    import io
    import zipfile

    from backend.api.files import preview, uploads

    root = tmp_path / "share"
    media = root / "Media"
    media.mkdir(parents=True)
    film = media / "Deadpool.mkv"
    film.write_bytes(b"\x1a\x45\xdf\xa3" + b"0" * 64)
    (media / "notes.txt").write_text("hello")
    engine = _index(tmp_path, [str(film)])
    kid = f"vk_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid, "kid")
    for mod in (uploads, preview):  # the kid may open the folder; only the age limit is judged here
        monkeypatch.setattr(mod, "check_user_path_access", lambda *a, **k: None)
    got = {}
    with (
        patch("backend.services.rag_engine._RAG_ENGINE", engine),
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
    ):
        video_ratings.set_limit(kid, "US", 13, False)
        for who, headers in (("kid", kid_headers), ("adult", auth_headers)):
            one = {"path": str(film)}
            folder = client.get("/api/fs/download-zip", params={"paths": str(media)}, headers=headers)
            got[who] = (
                client.get("/api/fs/download", params=one, headers=headers).status_code,
                client.get("/api/fs/preview/image", params=one, headers=headers).status_code,
                client.get("/api/fs/download-zip", params={"paths": str(film)}, headers=headers).status_code,
                sorted(zipfile.ZipFile(io.BytesIO(folder.content)).namelist()),
            )
        message = client.get("/api/fs/download", params={"path": str(film)}, headers=kid_headers).text
    assert got["kid"] == (403, 403, 403, ["Media/notes.txt"])
    assert got["adult"] == (200, 200, 200, ["Media/Deadpool.mkv", "Media/notes.txt"])
    assert "age limit" in message


def test_tmdb_pictures_keep_the_age_limit(client, auth_headers, tree, tmp_path, monkeypatch):
    from backend.api import videos

    monkeypatch.setattr(videos, "indexed_path_checker", lambda p: lambda path: True)
    engine = _index(tmp_path, _library(tree))
    kid = f"vk_{uuid.uuid4().hex[:6]}"
    kid_headers = _login(client, kid, "kid")
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        _fetched(tmp_path, tree)
        films = client.get("/api/videos/section", params={"kind": "films"}, headers=auth_headers).json()["items"]
        art = {f["title"]: f["poster_url"] for f in films}
        video_ratings.set_limit(kid, "US", 13, False)
        kid_got = {
            t: client.get(u, headers=kid_headers).status_code for t, u in art.items() if "/videos/art" in (u or "")
        }
        adult_got = {
            t: client.get(u, headers=auth_headers).status_code for t, u in art.items() if "/videos/art" in (u or "")
        }
    assert kid_got == {"Lantern Bay": 200, "Saltmarsh": 404}  # PG-13 and R
    assert adult_got == {"Lantern Bay": 200, "Saltmarsh": 200}


def test_the_catalog_reads_rows_only_when_the_index_changed(tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    sql: list[str] = []

    def traced(readonly=False):
        conn = sqlite3.connect(engine.db_path)
        conn.set_trace_callback(sql.append)
        return conn

    def fetched():
        return [s for s in sql if "ORDER BY file_id" in s or "SELECT canonical_path FROM" in s]

    with patch("backend.services.rag_engine._RAG_ENGINE", SimpleNamespace(db_path=engine.db_path, _get_conn=traced)):
        first = video_catalog.entries()
        assert len(fetched()) == 2 and all(e["indexed"] is True for e in first)
        sql.clear()
        assert video_catalog.entries() is first and video_catalog.by_path(_library(tree)[0]) is not None
        assert fetched() == []  # only the cheap version was read (or, once the files settled, nothing)
        conn = sqlite3.connect(engine.db_path)
        new = f"{tree}/Films/Tidewater (2015)/Tidewater (2015).mkv"
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at) VALUES (?, ?, ?, '.mkv', 'video', 10, 1, 1700000100)",
            (new, os.path.dirname(new), os.path.basename(new)),
        )
        conn.commit()
        conn.close()
        sql.clear()
        again = video_catalog.entries()
    assert len(again) == len(first) + 1 and len(fetched()) == 2


def test_the_catalog_reads_nothing_while_the_index_files_stay_as_they_were(tree, tmp_path, monkeypatch):
    """A11-PERF-1: Videos Home asks the catalogue once per item; with the index's files as they were
    at the last look (and settled), no connection is opened at all."""
    from backend.services import index_stamp

    engine = _index(tmp_path, _library(tree))
    opened: list[int] = []

    def counted(readonly=False):
        opened.append(1)
        return sqlite3.connect(engine.db_path)

    settled = [False]
    monkeypatch.setattr(index_stamp, "settled", lambda stamp, now: settled[0] and stamp is not None)
    with patch("backend.services.rag_engine._RAG_ENGINE", SimpleNamespace(db_path=engine.db_path, _get_conn=counted)):
        first = video_catalog.entries()
        video_catalog.entries()
        assert len(opened) == 2  # not settled yet: the index's version is asked each time
        settled[0] = True
        video_catalog.entries()
        for _ in range(60):
            assert video_catalog.by_path(_library(tree)[0]) is not None
        assert len(opened) == 3 and video_catalog.entries() is first
        conn = sqlite3.connect(engine.db_path)
        new = f"{tree}/Films/Tidewater (2015)/Tidewater (2015).mkv"
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
            " indexed_at) VALUES (?, ?, ?, '.mkv', 'video', 10, 1, 1700000100)",
            (new, os.path.dirname(new), os.path.basename(new)),
        )
        conn.commit()
        conn.close()
        assert len(video_catalog.entries()) == len(first) + 1 and len(opened) == 4
        video_catalog.forget()
        video_catalog.entries()
        assert len(opened) == 5


def test_keyless_tvmaze_fetches_full_show_details_poster_and_episode_summaries(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library(tree))

    class KeylessTvNet:
        def __init__(self):
            self.calls = []

        def __call__(self, url, headers):
            u = urlparse(url)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            self.calls.append((u.hostname, u.path, q))
            if u.hostname == "api.tvmaze.com":
                return (
                    200,
                    {},
                    json.dumps(
                        {
                            "name": "Harbour Lights",
                            "premiered": "2019-02-02",
                            "summary": "<p>A <b>made-up</b> coastal mystery.</p>",
                            "genres": ["Drama", "Mystery"],
                            "image": {
                                "original": "https://static.tvmaze.com/uploads/images/original_portrait/12/12345.jpg"
                            },
                            "_embedded": {
                                "episodes": [
                                    {
                                        "season": 1,
                                        "number": 1,
                                        "name": "First Beacon",
                                        "airdate": "2019-02-02",
                                        "summary": "<p>The lantern lights up.</p>",
                                    },
                                    {
                                        "season": 1,
                                        "number": 2,
                                        "name": "The Keeper",
                                        "airdate": "2019-02-09",
                                        "summary": "<p>Storm arrives at dusk.</p>",
                                    },
                                ]
                            },
                        }
                    ).encode(),
                )
            if u.hostname == "static.tvmaze.com":
                return 200, {"Content-Type": "image/jpeg"}, JPEG
            raise AssertionError(f"Unexpected host: {u.hostname}")

    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        video_online.save({"tmdb": {"tvmaze": True}})
        assert not video_online.fetch_on() and video_online.tvmaze_on() and video_online.any_fetch_on()
        kick_res = client.post("/api/videos/online/fetch", headers=auth_headers)
        assert kick_res.status_code == 200
        net = KeylessTvNet()
        video_meta.run_once(http=net)
        show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=auth_headers).json()
        ep_path = _library(tree)[3]
        item = client.get("/api/videos/item", params={"path": ep_path}, headers=auth_headers).json()
    assert {h for h, _, _ in net.calls} == {"api.tvmaze.com", "static.tvmaze.com"}
    assert show["plot"] == "A made-up coastal mystery."
    assert show["genres"] == ["Drama", "Mystery"]
    assert show["year"] == 2019
    assert show["source"] == "tvmaze"
    assert show["poster_url"].startswith("/api/videos/art?id=")
    eps = show["seasons"][0]["episodes"]
    assert [(e["ep_title"], e["aired"], e["summary"]) for e in eps] == [
        ("First Beacon", "2019-02-02", "The lantern lights up."),
        ("The Keeper", "2019-02-09", "Storm arrives at dusk."),
    ]
    assert item["details"]["aired"] == "2019-02-02"
    assert item["details"]["plot"] == "The lantern lights up."


def test_local_tvshow_and_episode_nfo_and_fanart_populate_show_and_detail_without_touching_disk(
    client, auth_headers, tree, tmp_path
):
    paths = _library(tree)
    show_root = f"{tree}/TV/Harbour Lights"
    s1 = f"{show_root}/Season 1"
    show_xml = (
        "<tvshow><plot>Local lighthouse saga.</plot><premiered>2018-04-10</premiered>"
        "<mpaa>Rated TV-14</mpaa><genre>Drama</genre><genre>Thriller</genre></tvshow>"
    )
    ep_xml = (
        "<episodedetails><title>Pilot Beacon</title><aired>2018-04-10</aired>"
        "<plot>Local episode summary.</plot></episodedetails>"
    )
    extra_files = [
        (f"{show_root}/tvshow.nfo", "document", show_xml),
        (f"{show_root}/fanart.jpg", "image", ""),
        (f"{s1}/Harbour Lights S01E01.nfo", "document", ep_xml),
    ]
    engine = _index(tmp_path, paths)
    conn = sqlite3.connect(engine.db_path)
    for cpath, mod, chunk in extra_files:
        cur = conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality,"
            " size_bytes, mtime_ns, indexed_at) VALUES (?, ?, ?, ?, ?, 10, ?, ?)",
            (
                cpath,
                os.path.dirname(cpath),
                os.path.basename(cpath),
                os.path.splitext(cpath)[1],
                mod,
                1_700_000_000 * 10**9,
                1_700_000_000,
            ),
        )
        if chunk:
            conn.execute(
                "INSERT INTO document_chunks (file_id, chunk_index, chunk_text) VALUES (?, 0, ?)",
                (cur.lastrowid, chunk),
            )
    conn.commit()
    conn.close()
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=auth_headers).json()
        item = client.get("/api/videos/item", params={"path": paths[3]}, headers=auth_headers).json()
    assert show["plot"] == "Local lighthouse saga."
    assert show["genres"] == ["Drama", "Thriller"]
    assert show["year"] == 2018
    assert show["rating"] == "TV-14"
    assert show["backdrop_url"] and "kind=backdrop" in show["backdrop_url"]
    ep0 = show["seasons"][0]["episodes"][0]
    assert ep0["aired"] == "2018-04-10" and ep0["summary"] == "Local episode summary."
    assert item["details"]["plot"] == "Local episode summary."
    assert item["details"]["aired"] == "2018-04-10"
    assert item["details"]["genres"] == ["Drama", "Thriller"]
    assert item["item"]["rating"] == "TV-14"
    assert item["details"]["backdrop_url"] and "kind=backdrop" in item["details"]["backdrop_url"]


def test_tmdb_art_cached_as_webp_and_legacy_jpeg_fallback(client, auth_headers, tree, tmp_path, monkeypatch):
    import io

    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (342, 513), (34, 89, 145))
    img.save(buf, format="JPEG", quality=90)
    real_jpg = buf.getvalue()

    tid = "0123456789abcdef"
    webp_name = video_meta._write_img(real_jpg, tid, "p")
    assert webp_name == f"{tid}-p.webp"
    webp_path = os.path.join(video_meta.cache_dir(), "img", webp_name)
    with open(webp_path, "rb") as f:
        webp_bytes = f.read()
    assert webp_bytes[:4] == b"RIFF" and webp_bytes[8:12] == b"WEBP"
    assert len(webp_bytes) < len(real_jpg)
    assert video_meta.art_media_type(webp_path) == "image/webp"

    # Legacy cached .jpg on disk still serves with image/jpeg Content-Type
    legacy_tid = "fedcba9876543210"
    legacy_name = f"{legacy_tid}-p.jpg"
    legacy_path = os.path.join(video_meta.cache_dir(), "img", legacy_name)
    with open(legacy_path, "wb") as f:
        f.write(real_jpg)
    assert video_meta.art_media_type(legacy_path) == "image/jpeg"

    conn = video_meta._connect()
    try:
        video_meta._save(
            conn,
            "film|webp test|2025",
            "film",
            {"found": True, "title": "WebP Test", "poster_file": webp_name},
            time.time(),
        )
        conn.execute("UPDATE titles SET id = ? WHERE qkey = ?", (tid, "film|webp test|2025"))
        video_meta._save(
            conn,
            "film|legacy test|2025",
            "film",
            {"found": True, "title": "Legacy Test", "poster_file": legacy_name},
            time.time(),
        )
        conn.execute("UPDATE titles SET id = ? WHERE qkey = ?", (legacy_tid, "film|legacy test|2025"))
        conn.commit()
    finally:
        conn.close()
    video_meta.forget_memory()

    r_webp = client.get("/api/videos/art", params={"id": tid, "kind": "poster"}, headers=auth_headers)
    assert r_webp.status_code == 200 and r_webp.headers["content-type"] == "image/webp"
    assert r_webp.content == webp_bytes

    r_jpg = client.get("/api/videos/art", params={"id": legacy_tid, "kind": "poster"}, headers=auth_headers)
    assert r_jpg.status_code == 200 and r_jpg.headers["content-type"] == "image/jpeg"
    assert r_jpg.content == real_jpg

    # Safe fallback when WebP encoder is unavailable
    monkeypatch.setattr("PIL.features.check", lambda name: name != "webp")
    fb_name = video_meta._write_img(real_jpg, "1111222233334444", "b")
    assert fb_name == "1111222233334444-b.jpg"
