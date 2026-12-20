"""Videos drawn to their boards (mediacv-a): each video's picture size and length kept only while
Kib's indexer reads the file anyway (no pass of its own, nothing for a file changed since or in an
encrypted folder), the show page's resolution chip, episode lengths, "New" for the newest batch,
and episodes' air dates and summaries from TMDb's seasons, asked by the household's background
fetch for the seasons the index holds only. Made-up titles, a fake internet and a made-up tree;
no folder is listed and no video of the library is opened."""

import json
import os
import sqlite3
from unittest.mock import patch

import pytest

from backend.services import (
    video_catalog,
    video_library,
    video_meta,
    video_online,
    video_sections,
    video_sizes,
    watch_progress,
)
from tests.media_samples import make_mkv
from tests.test_videos_meta import TMDB_V3, FakeNet, _index, _library, _no_disk

T0 = 1_700_000_000
DAY = 86400


@pytest.fixture()
def tree(monkeypatch, tmp_path):
    """A data folder of its own, fresh caches, every drive asleep and no library video may be opened."""
    from backend import config
    from backend.services import opensubtitles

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
    return f"/mnt/mcv-{os.urandom(4).hex()}"


class SeasonNet(FakeNet):
    """The fake TMDb with a season of Harbour Lights: two episodes, one with a date TMDb got wrong."""

    def tmdb(self, path, q):
        if path == "/3/tv/202/season/1":
            return {
                "episodes": [
                    {
                        "episode_number": 1,
                        "name": "First Light",
                        "air_date": "2019-02-02",
                        "overview": "The keeper arrives.",
                    },
                    {"episode_number": 2, "name": "The Keeper", "air_date": "soon", "overview": ""},
                    {"episode_number": "three"},
                    "not an episode",
                ]
            }
        return super().tmdb(path, q)


def _seasons_asked(net):
    return [p for _h, p, _q, _hd in net.calls if "/season/" in p]


# --- air dates and summaries ------------------------------------------------------------------------------


def test_episodes_get_air_dates_and_summaries_from_the_seasons_the_index_holds(client, auth_headers, tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        video_online.save({"tmdb": {"key": TMDB_V3}})
        net = SeasonNet()
        video_meta.run_once(http=net)
        show = client.get("/api/videos/show", params={"key": "harbourlights"}, headers=auth_headers).json()
        again = SeasonNet()
        video_meta.run_once(http=again)
    assert _seasons_asked(net) == ["/3/tv/202/season/1"]  # only the season the household has
    eps = show["seasons"][0]["episodes"]
    assert [(e["aired"], e["summary"]) for e in eps] == [("2019-02-02", "The keeper arrives."), ("", "")]
    assert [e["ep_title"] for e in eps] == ["First Light", "The Keeper"]  # TMDb's names while TVmaze is off
    assert show["resolution"] == "" and [e["secs"] for e in eps] == [None, None]  # nothing read yet
    assert again.calls == []


def test_a_show_fetched_before_this_is_asked_once_more(tree, tmp_path):
    from backend.services.video_meta import _db_path

    os.makedirs(os.path.dirname(_db_path()), exist_ok=True)
    old = sqlite3.connect(_db_path())  # the table as it was, without the episodes' details
    old.execute(
        "CREATE TABLE titles (qkey TEXT PRIMARY KEY, id TEXT UNIQUE, kind TEXT, found INTEGER, tmdb_id INTEGER,"
        " title TEXT, year INTEGER, plot TEXT, genres TEXT, certs TEXT, poster TEXT, backdrop TEXT, episodes TEXT,"
        " fetched REAL, wanted REAL)"
    )
    old.close()
    engine = _index(tmp_path, _library(tree))
    with patch("backend.services.rag_engine._RAG_ENGINE", engine):
        video_online.save({"tmdb": {"key": TMDB_V3}})
        video_meta.run_once(http=FakeNet())  # TMDb knew no season: kept as "none", not asked again
        conn = sqlite3.connect(_db_path())
        kept = conn.execute("SELECT ep_info FROM titles WHERE kind = 'show'").fetchall()
        conn.execute("UPDATE titles SET ep_info = NULL WHERE kind = 'show'")  # as a row from before
        conn.commit()
        conn.close()
        video_meta.forget_memory()
        once = SeasonNet()
        video_meta.run_once(http=once)
        twice = SeasonNet()
        video_meta.run_once(http=twice)
    assert kept == [("{}",)]
    assert _seasons_asked(once) == ["/3/tv/202/season/1"]
    assert not any("/search/movie" in p for _h, p, _q, _hd in once.calls)  # films are not asked again
    assert twice.calls == []
    assert video_meta.episode_info({"kind": "film"}) == {}


# --- picture sizes ------------------------------------------------------------------------------------------


def test_sizes_are_read_from_the_headers_and_named(tmp_path):
    clip = tmp_path / "clip.mkv"
    make_mkv(clip, seconds=2.0)
    w, h, secs = video_sizes.read(str(clip))
    assert (w, h) == (160, 120) and 1.5 <= secs <= 2.5
    (tmp_path / "not.mkv").write_bytes(b"not a video at all")
    assert video_sizes.read(str(tmp_path / "not.mkv")) is None
    names = [video_sizes.label(*wh) for wh in [(3840, 2160), (2560, 1440), (1920, 800), (1080, 1920), (1280, 720)]]
    assert names == ["4K", "1440p", "1080p", "1080p", "720p"]
    assert [video_sizes.label(720, 576), video_sizes.label(640, 360), video_sizes.label(0, 0)] == ["SD", "", ""]


def test_kept_only_while_the_indexer_reads_and_only_for_the_same_file(tree, tmp_path, monkeypatch):
    from backend import encrypted_places

    assert video_sizes.remember("/mnt/x/a.mkv", 10, 5, reader=lambda p: (1920, 1080, 60.0))
    assert not video_sizes.remember("/mnt/x/b.mkv", 10, 5, reader=lambda p: None)
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda p, resolve=True: p.startswith("/mnt/encrypted/"))
    assert not video_sizes.remember("/mnt/encrypted/box/c.mkv", 10, 5, reader=lambda p: pytest.fail("read"))
    kept = video_sizes.known()
    assert kept == {"/mnt/x/a.mkv": (10, 5, 1920, 1080, 60.0)}
    assert video_sizes.matching({"path": "/mnt/x/a.mkv", "size": 10, "mtime_ns": 5}, kept) == (1920, 1080, 60.0)
    assert video_sizes.matching({"path": "/mnt/x/a.mkv", "size": 10, "mtime_ns": 6}, kept) is None  # changed since
    conn = watch_progress.connect()
    conn.executemany(
        "INSERT INTO video_sizes (path, size, mtime_ns, w, h, secs) VALUES (?, 1, 1, 1, 1, 0)",
        [(f"/mnt/gone/{i}.mkv",) for i in range(1002)],
    )
    conn.commit()
    conn.close()
    assert len(video_sizes.known({"/mnt/x/a.mkv"})) == 1003
    assert list(video_sizes.known()) == ["/mnt/x/a.mkv"]  # the long-gone rows were dropped

    def broken():
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(watch_progress, "connect", broken)
    assert not video_sizes.remember("/mnt/x/a.mkv", 10, 5, reader=lambda p: (1, 1, 1.0))
    assert video_sizes.known() == {}


def test_the_indexer_keeps_the_size_of_a_video_it_reads(tree, tmp_path, monkeypatch):
    from backend.services.rag_engine import RagSearchEngine

    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    cfg = dict(engine.get_config())
    cfg.update({"respect_standby": False})
    monkeypatch.setattr(engine, "get_config", lambda: cfg)
    clip = tmp_path / "Harbour Lights S01E01.mkv"
    make_mkv(clip, seconds=2.0)
    st = os.stat(clip)
    engine._index_single_file(
        str(clip), clip.name, ".mkv", st.st_size, st.st_mtime_ns, None, respect_standby=False, force_wake=True
    )
    size, mtime_ns, w, h, _secs = video_sizes.known()[str(clip)]
    assert (size, mtime_ns, w, h) == (st.st_size, st.st_mtime_ns, 160, 120)


# --- the show page ---------------------------------------------------------------------------------------


def test_the_show_page_has_the_resolution_lengths_and_new_episodes(tree, tmp_path):
    engine = _index(tmp_path, _library(tree))
    e1, e2 = _library(tree)[3:5]
    mtime_ns = T0 * 10**9  # what the made-up index holds for every file
    video_sizes.remember(e1, 10, mtime_ns, reader=lambda p: (1920, 1080, 2880.0))
    video_sizes.remember(e2, 10, mtime_ns + 1, reader=lambda p: (3840, 2160, 3000.0))  # the file changed since
    with patch("backend.services.rag_engine._RAG_ENGINE", engine), _no_disk(tree):
        vis = video_catalog.entries()
        places = {e1: {"path": e1, "position": 2880, "duration": 2880, "finished": True, "updated": T0 + DAY}}
        soon = video_sections.show("harbourlights", vis, places, now=T0 + 3 * DAY)
        later = video_sections.show("harbourlights", vis, places, now=T0 + 30 * DAY)
    eps = soon["seasons"][0]["episodes"]
    assert soon["resolution"] == "1080p"
    assert [e["secs"] for e in eps] == [2880.0, None]
    assert [e["new"] for e in eps] == [False, True]  # the watched one is not New
    assert [e["new"] for e in later["seasons"][0]["episodes"]] == [False, False]  # a month later nothing is
    assert json.dumps(soon)  # it goes out as it is
    assert video_sections._resolution([]) == ""
