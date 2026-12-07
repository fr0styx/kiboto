"""Age limits can't be got round by a copy, move or new name (FM-9); private folders are never sent
to TMDb and a year alone doesn't make a film (FM-10); DLNA never serves private folders (FM-15)."""

import os
import sqlite3
import threading
from types import SimpleNamespace

import pytest

from backend import config, places
from backend.api.files import media_player
from backend.errors import ApiError
from backend.services import (
    dlna,
    dlna_content,
    dlna_server,
    file_activity,
    tmdb,
    video_catalog,
    video_meta,
    video_names,
    video_ratings,
)

KID = SimpleNamespace(is_system=False, username="kid")


@pytest.fixture
def limited(monkeypatch, tmp_path):
    """A person whose limit refuses every video with "Rated" in its name; a catalogue of one."""
    monkeypatch.setattr(video_ratings, "path_check", lambda u: (lambda p: "Rated" not in p) if u == "kid" else None)
    films = tmp_path / "Films"
    (films / "Kids").mkdir(parents=True)
    for name in ("Rated.mkv", "Kids/Cars.mkv", "Kids/notes.txt"):
        (films / name).write_text("x")
    indexed = [{"path": str(films / "Kids" / "Rated Two.mkv")}]
    monkeypatch.setattr(video_catalog, "entries", lambda: indexed)
    return films, indexed


def test_a_refused_video_is_not_copied_moved_or_renamed(limited):
    films, indexed = limited
    with pytest.raises(ApiError) as e:
        media_player.refuse_rated_copies([str(films / "Rated.mkv")], KID)
    assert e.value.status_code == 403 and e.value.error == "video_rating_limit_move"
    with pytest.raises(ApiError):
        media_player.refuse_rated_copies([str(films)], KID)  # a folder holding one, on disk
    with pytest.raises(ApiError):
        media_player.refuse_rated_copies([str(films / "Kids")], KID)  # one only the index knows
    indexed.clear()
    media_player.refuse_rated_copies([str(films / "Kids"), str(films / "Kids" / "notes.txt")], KID)


def test_everyone_else_and_the_system_are_never_checked(limited):
    films, _indexed = limited
    media_player.refuse_rated_copies([str(films / "Rated.mkv")], SimpleNamespace(is_system=False, username="mum"))
    media_player.refuse_rated_copies([str(films / "Rated.mkv")], SimpleNamespace(is_system=True, username="kid"))


def test_a_huge_folder_is_checked_by_the_index_past_the_cap(limited, monkeypatch):
    films, indexed = limited
    indexed.clear()
    monkeypatch.setattr(media_player, "MAX_CHECKED", 1)
    found = media_player._videos_in(str(films))
    assert len(found) <= 1


def test_rename_and_transfer_ask_the_check(monkeypatch):
    from backend.api.files import operations

    asked = []
    monkeypatch.setattr(media_player, "refuse_rated_copies", lambda paths, principal: asked.append(list(paths)))
    operations._refuse_rated(["/mnt/user/Films/Rated.mkv"], KID)
    assert asked == [["/mnt/user/Films/Rated.mkv"]]


# --- FM-10 --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("/m/clips/Emma birthday 2019.mp4", "home"),
        ("/m/clips/Emma_birthday_2019.mp4", "home"),
        ("/m/clips/Heat 1995.mkv", "home"),
        ("/m/clips/Heat (1995).mkv", "film"),
        ("/m/clips/Heat 1995 1080p.mkv", "film"),
        ("/m/clips/Some.Film.2019.mkv", "film"),
        ("/m/Heat (1995)/heat 1995.mkv", "film"),
        ("/m/Films/Emma birthday 2019.mp4", "film"),  # a Films folder still says so
    ],
)
def test_a_year_alone_doesnt_make_a_film(path, kind):
    assert video_names.classify(path)["kind"] == kind


@pytest.fixture
def homes(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "pool"))
    monkeypatch.setattr(places, "recorded", lambda kind: str(tmp_path / "pool" / "homes") if kind == "homes" else "")
    monkeypatch.setattr(file_activity, "_other_homes", {})
    return str(tmp_path / "pool")


def test_private_folders_are_never_looked_up_online(homes):
    private = {"path": f"{homes}/homes/sam/Heat (1995).mkv", "kind": "film", "title": "Heat", "year": 1995}
    shared = {"path": f"{homes}/Films/Alien (1979).mkv", "kind": "film", "title": "Alien", "year": 1979}
    assert [q["title"] for q in video_meta.wanted([private, shared]).values()] == ["Alien"]
    assert tmdb.query_for(private["path"]) == {"kind": "movie", "title": "", "year": None}
    assert tmdb.query_for(shared["path"])["title"] == "Alien"


def test_a_private_video_starts_no_background_lookup(homes, monkeypatch):
    from backend.services import media_online

    monkeypatch.setattr(media_online, "credentials", lambda user, kind: {"key": "k"})
    monkeypatch.setattr(tmdb, "_cached", lambda q: {"found": True})
    assert tmdb.lookup_later(f"{homes}/homes/sam/Heat (1995).mkv", "sam") is False
    assert tmdb.lookup(f"{homes}/homes/sam/Heat (1995).mkv", "sam") is None


# --- FM-15 --------------------------------------------------------------------------------------------


@pytest.fixture
def index():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, parent_dir TEXT,"
        " file_name TEXT, size_bytes INTEGER, mtime_ns INTEGER, modality TEXT)"
    )
    lock = threading.Lock()

    def add(path):
        parent, name = path.rsplit("/", 1)
        with lock:
            return db.execute(
                "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, size_bytes, mtime_ns, modality)"
                " VALUES (?, ?, ?, 1000, 1700000000000000000, 'video')",
                (path, parent, name),
            ).lastrowid

    def rows(sql, params):
        with lock:
            return db.execute(sql, params).fetchall()

    add.rows = rows
    return add


def test_dlna_leaves_private_folders_out_even_under_the_whole_pool(homes, index):
    index(f"{homes}/Films/Heat (1995).mkv")
    secret = index(f"{homes}/homes/sam/Birthday.mp4")
    lib = dlna_content.Library([homes], rows=index.rows, duration=lambda *a: None)
    result, _n, _total = lib.browse("d0", "BrowseDirectChildren", 0, 0, "http://192.0.2.5:8200")
    assert "Films" in result and "homes" not in result
    assert lib.video(secret) is None and [v.name for v in lib.videos_below(homes)] == ["Heat (1995).mkv"]
    with pytest.raises(dlna_content.NoSuchObject):
        lib.folder_of(lib.folder_id(0, f"{homes}/homes/sam"))
    assert [o["path"] for o in lib.suggested([])] == [f"{homes}/Films"]
    assert dlna_content.left_out(f"{homes}/homes") and not dlna_content.left_out(f"{homes}/Films")


def test_a_private_folder_cant_be_picked_or_reached_by_a_link(homes, monkeypatch):
    from backend import fsutil

    os.makedirs(f"{homes}/homes/sam")
    os.makedirs(f"{homes}/Films")
    with open(f"{homes}/homes/sam/Birthday.mp4", "w") as f:
        f.write("x")
    os.symlink(f"{homes}/homes/sam/Birthday.mp4", f"{homes}/Films/link.mp4")
    monkeypatch.setattr(fsutil, "in_storage", lambda p: os.path.realpath(p))
    with pytest.raises(ValueError):
        dlna.checked_folders([f"{homes}/homes/sam"])
    assert dlna.checked_folders([homes]) == [os.path.realpath(homes)]
    monkeypatch.setattr(fsutil, "resolve_within", lambda path, roots: os.path.realpath(path))
    assert dlna_server.resolve(f"{homes}/Films/link.mp4", [homes]) is None
