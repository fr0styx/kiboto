"""filescv-f: Files' Home (the boards FilesHome and FilesPhone): a video's length and whether the
person may change each recent file, and how many photos, videos and documents they may open. All of
it from what Kiboto already keeps: no file is opened, no folder is listed, no drive wakes."""

import os
import sqlite3
import uuid
from types import SimpleNamespace

import pytest

from backend import db
from backend.api.files import recent
from backend.auth import AuthenticatedPrincipal
from backend.services import file_activity, kind_counts, rag_engine, video_library, video_sizes, watch_progress

T_NS = 1_700_000_000 * 10**9


@pytest.fixture(autouse=True)
def _fresh(monkeypatch, tmp_path):
    from backend import config, places

    db.init_db()
    with db.db_session() as conn:
        conn.execute("DELETE FROM file_activity")
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    monkeypatch.setattr(watch_progress, "_ready", set())
    monkeypatch.setattr(recent, "_OPENED", recent.collections.OrderedDict())
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    monkeypatch.setattr(places, "homes_root", lambda: "/mnt/user/homes")
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    # nothing here may open a file or ask a drive
    monkeypatch.setattr(watch_progress, "fingerprint", lambda p: pytest.fail("a video was opened"))
    monkeypatch.setattr(video_sizes, "read", lambda p: pytest.fail("a video's headers were read"))


def _person(name, folders=None):
    p = AuthenticatedPrincipal(username=name, role_id="share_user", scopes=["shares:read"], is_admin=False)
    if folders:
        p.folders = folders
    return p


def _admin():
    return AuthenticatedPrincipal(username="admin", role_id="superadmin", scopes=["*"], is_admin=True)


def _index(tmp_path, files, read=(), watched=("/mnt/user",)):
    """Kib's index with these (path, size) files, rollups for the folders in `read`, and an engine
    that reads `watched`."""
    path = tmp_path / f"index-{uuid.uuid4().hex[:6]}.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT UNIQUE, parent_dir TEXT,"
        " file_name TEXT, file_ext TEXT, size_bytes INTEGER, mtime_ns INTEGER)"
    )
    conn.execute("CREATE TABLE folder_manifests (folder_path TEXT UNIQUE)")
    for p, size in files:
        conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, size_bytes, mtime_ns)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (p, os.path.dirname(p), os.path.basename(p), os.path.splitext(p)[1], size, T_NS),
        )
    for folder in read:
        conn.execute("INSERT INTO folder_manifests (folder_path) VALUES (?)", (folder,))
    conn.commit()
    conn.close()
    cfg = {"watched_paths": list(watched), "excluded_paths": ["/mnt/user/forgotten"]}
    return SimpleNamespace(
        db_path=str(path), _get_conn=lambda readonly=False: sqlite3.connect(path), get_config=lambda: dict(cfg)
    )


# --- a video's length on a recent card -------------------------------------------------------------


def _kept(path, size, secs):
    conn = watch_progress.connect()
    conn.execute(
        "INSERT INTO video_sizes (path, size, mtime_ns, w, h, secs) VALUES (?, ?, ?, 1920, 1080, ?)",
        (path, size, T_NS, secs),
    )
    conn.commit()
    conn.close()


def test_a_videos_length_comes_only_from_what_kiboto_keeps(monkeypatch, tmp_path):
    sam = _person("sam")
    home = "/mnt/user/homes/sam"
    ferry, harbour, changed, played, unknown = (
        f"{home}/{n}" for n in ("Ferry.mov", "h.mkv", "c.mp4", "p.mp4", "u.mp4")
    )
    for p in (ferry, harbour, changed, played, unknown, f"{home}/Tickets.pdf"):
        file_activity.record("upload", p, sam)
    _kept(ferry, 10, 48.0)  # the indexer read it, and the index still holds that very file
    _kept(harbour, 10, 0.0)  # read, but no length in its headers
    _kept(changed, 10, 300.0)  # the file changed since (the index holds another size)
    monkeypatch.setattr(
        rag_engine, "_RAG_ENGINE", _index(tmp_path, [(ferry, 10), (harbour, 10), (changed, 99), (played, 5)])
    )
    conn = watch_progress.connect()
    conn.execute(
        "INSERT INTO progress (user, file_id, path, position, duration, finished, updated) VALUES (?, ?, ?, 30, 612.44, 0, 1)",
        ("sam", "c1:x", played),
    )
    conn.commit()
    conn.close()
    items = {i["name"]: i for i in recent.recent_for(sam, 50)}
    assert items["Ferry.mov"]["secs"] == 48.0
    assert items["p.mp4"]["secs"] == 612.4  # the player's length of the person's own place
    for name in ("h.mkv", "c.mp4", "u.mp4", "Tickets.pdf"):
        assert "secs" not in items[name], name  # no badge when it is not known


def test_no_index_keeps_no_kept_length_but_the_players(monkeypatch):
    sam = _person("sam")
    clip = "/mnt/user/homes/sam/clip.mp4"
    file_activity.record("upload", clip, sam)
    _kept(clip, 10, 48.0)  # the index is not open: nothing says it is still the same file
    assert "secs" not in recent.recent_for(sam, 5)[0]
    assert recent._lengths(["/mnt/user/homes/sam/a.txt"], "sam") == {}  # no video: no database asked
    assert video_sizes.kept_for([]) == {} and video_library.index_facts([]) == {}


def test_each_recent_file_says_whether_the_person_may_change_it(monkeypatch):
    sam = _person("sam")
    file_activity.record("upload", "/mnt/user/homes/sam/mine.jpg", sam)
    file_activity.record("upload", "/mnt/user/family/look.jpg", sam)
    monkeypatch.setattr("backend.services.share_access.grants_for", lambda _u: [("/mnt/user/family", "read")])
    items = {i["name"]: i["can_write"] for i in recent.recent_for(sam, 5)}
    assert items == {"mine.jpg": True, "look.jpg": False}


def test_the_recent_route_carries_both(client, auth_headers, monkeypatch, tmp_path):
    clip = "/mnt/user/Films/clip.mkv"
    recent.note_opened("admin", clip)
    _kept(clip, 7, 3725.0)
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, [(clip, 7)]))
    got = client.get("/api/fs/recent?limit=5", headers=auth_headers).json()["items"][0]
    assert (got["path"], got["secs"], got["can_write"]) == (clip, 3725.0, True)


# --- how many of each kind ------------------------------------------------------------------------


FILES = [
    ("/mnt/user/Photos/a.jpg", 1),
    ("/mnt/user/Photos/b.HEIC", 1),
    ("/mnt/user/Photos/trip/c.png", 1),
    ("/mnt/user/Photos/.hidden/d.jpg", 1),  # a hidden folder: a search leaves it out
    ("/mnt/user/Photos/.e.jpg", 1),  # a hidden file
    ("/mnt/user/Films/f.mkv", 1),
    ("/mnt/user/Films/notes.pdf", 1),
    ("/mnt/user/homes/sam/g.mp4", 1),
    ("/mnt/user/homes/alex/h.mp4", 1),  # another person's home
    ("/mnt/user/Photos/song.mp3", 1),  # not one of the three kinds
    ("/mnt/user/appdata/kiboto/i.jpg", 1),  # an app folder
    ("/elsewhere/j.jpg", 1),  # outside every place a search starts from
]


def test_counts_follow_the_persons_rights_like_a_search(monkeypatch, tmp_path):
    from backend import fsutil

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user"]))
    monkeypatch.setattr(fsutil, "protected_dirs", lambda: ["/mnt/user/appdata"])
    monkeypatch.setattr("backend.services.share_access.grants_for", lambda _u: [("/mnt/user/Photos", "read")])
    roots = ["/mnt/user"]
    assert kind_counts.for_person(_admin(), roots) == {"photo": 3, "video": 3, "document": 1}
    assert kind_counts.for_person(_person("sam"), roots) == {"photo": 3, "video": 1, "document": 0}
    # a key limited to one folder counts only that folder, never its owner's numbers
    assert kind_counts.for_person(_person("sam", folders=["/mnt/user/Photos/trip"]), roots) == {
        "photo": 1,
        "video": 0,
        "document": 0,
    }


def test_no_count_until_the_index_has_read_every_folder(monkeypatch, tmp_path):
    roots = ["/mnt/user"]
    assert kind_counts.for_person(_admin(), roots) == {"photo": None, "video": None, "document": None}  # no index
    watched = ("/mnt/user/Photos", "/mnt/user/Films", "/mnt/user/forgotten")
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user/Photos"], watched=watched))
    assert kind_counts.for_person(_admin(), roots) == {"photo": None, "video": None, "document": None}  # Films not yet
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    monkeypatch.setattr(
        rag_engine,
        "_RAG_ENGINE",
        _index(tmp_path, FILES, read=["/mnt/user/Photos", "/mnt/user/Films"], watched=watched),
    )
    assert kind_counts.for_person(_admin(), roots)["video"] == 3  # the forgotten folder is not waited for
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user"], watched=()))
    monkeypatch.setattr(kind_counts, "_KEPT", {})
    assert kind_counts.for_person(_admin(), roots)["photo"] is None  # Kib reads no folder


def test_counts_are_kept_a_minute(monkeypatch, tmp_path):
    clock = [100.0]
    monkeypatch.setattr(kind_counts.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user"]))
    first = kind_counts.for_person(_admin(), ["/mnt/user"])
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES[:1], read=["/mnt/user"]))
    clock[0] += 30
    assert kind_counts.for_person(_admin(), ["/mnt/user"]) == first
    clock[0] += 31
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] == 1
    monkeypatch.setattr(kind_counts, "KEEP_PEOPLE", 1)
    kind_counts.for_person(_person("sam"), ["/mnt/user"])
    assert len(kind_counts._KEPT) == 1  # bounded


def test_a_broken_index_gives_no_count(monkeypatch, tmp_path):
    engine = _index(tmp_path, FILES, read=["/mnt/user"])

    def broken(readonly=False):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", SimpleNamespace(db_path=engine.db_path, _get_conn=broken))
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] is None
    bad = sqlite3.connect(":memory:")
    monkeypatch.setattr(
        rag_engine,
        "_RAG_ENGINE",
        SimpleNamespace(db_path=engine.db_path, _get_conn=lambda readonly=False: bad, get_config=engine.get_config),
    )
    assert kind_counts.for_person(_admin(), ["/mnt/user"])["photo"] is None  # no tables: no count


def test_the_kinds_route_reads_no_folder(client, auth_headers, monkeypatch, tmp_path):
    from backend import fsutil
    from backend.api.files import search

    monkeypatch.setattr(fsutil, "protected_dirs", lambda: ["/mnt/user/appdata"])
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", _index(tmp_path, FILES, read=["/mnt/user"]))
    monkeypatch.setattr(search, "everywhere", lambda _p: ["/mnt/user"])
    real = os.scandir
    monkeypatch.setattr(
        os,
        "scandir",
        lambda p=".", *a, **k: pytest.fail("a folder was listed") if str(p).startswith("/mnt") else real(p),
    )
    got = client.get("/api/fs/kinds", headers=auth_headers)
    assert got.status_code == 200
    # signed in, an administrator's count leaves out the homes of others until a password was given
    # for them (FM-25a), as a search does
    assert got.json() == {"photo": 3, "video": 1, "document": 1}
