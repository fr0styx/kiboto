"""The backend's speed and memory fixes of the eleventh audit (A11-PERF): the same answers as before,
with less work for them. Each test names the finding it covers."""

import datetime
import json
import os
import sqlite3
import subprocess
import sys
import time
from collections import OrderedDict

import pytest

from backend import db, fast_json
from backend.auth import AuthenticatedPrincipal
from backend.services import (
    file_activity,
    index_stamp,
    photo_faces,
    photo_thumb,
    photo_timeline,
    rag_engine_indexing,
    rag_engine_search,
    rag_schema,
    thread_priority,
    thumb_prefetch,
    thumbs,
    video_intros,
)


def _plan(conn, sql, params=()):
    return " | ".join(r[-1] for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))


@pytest.fixture
def index_db(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "rag.db"))
    conn.row_factory = sqlite3.Row
    conn.executescript(rag_schema.META + ";" + rag_schema.INDEX)
    yield conn
    conn.close()


def _add(conn, path, modality="image", mtime_ns=1, size=10):
    now = time.time()
    conn.execute(
        "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
        " sha256_hash, indexed_at, last_verified_at) VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, ?)",
        (
            path,
            os.path.dirname(path),
            os.path.basename(path),
            os.path.splitext(path)[1],
            modality,
            size,
            mtime_ns,
            now,
            now,
        ),
    )


# A11-PERF-13: JSON answers


def test_an_answer_with_nothing_to_clean_is_not_copied_first(monkeypatch):
    copies = []
    real = fast_json._clean
    monkeypatch.setattr(fast_json, "_clean", lambda o: copies.append(1) or real(o))
    answer = {"a": [1, 2.5, "Sam"], 3: "three", True: None, "u": "ä"}
    assert json.loads(fast_json.dumps_bytes(answer)) == {"a": [1, 2.5, "Sam"], "3": "three", "true": None, "u": "ä"}
    assert copies == []
    when = {"n": float("nan"), "d": datetime.date(2026, 1, 2), datetime.date(2026, 1, 3): float("inf")}
    assert json.loads(fast_json.dumps(when)) == {"n": None, "d": "2026-01-02", "2026-01-03": None}
    assert copies  # NaN, Infinity and a date as a key: cleaned as always


# A11-PERF-15 and -16: path ranges and the activity log's own index


def test_recent_files_read_one_persons_rows_through_an_index(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "users.db"))
    db._create_file_activity(conn)
    db._create_file_activity(conn)  # again on an install that has it: nothing changes
    plan = _plan(conn, file_activity._FOR_USER_SQL, ("Sam", 10))
    assert "idx_file_activity_user_lower" in plan and "SCAN file_activity" not in plan
    conn.close()


def test_path_prefix_lookups_search_the_path_index(index_db, monkeypatch):
    from backend.api.files import search
    from backend.services import photo_index, rag_engine

    for path in ("/mnt/user/p/a.jpg", "/mnt/user/p/sub/b.jpg", "/mnt/user/p2/c.jpg", "/mnt/user/p-old/d.jpg"):
        _add(index_db, path)
    index_db.commit()
    asked = []

    class Spy:
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=()):
            asked.append((sql, params))
            return self.conn.execute(sql, params)

        def close(self):
            """The test's connection stays open."""

    class Engine:
        db_path = index_db.execute("PRAGMA database_list").fetchone()[2]

        def _get_conn(self, readonly=False):
            return Spy(index_db)

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Engine())
    monkeypatch.setattr(search, "indexed_path_checker", lambda principal: lambda path: True)
    hits = search._index_hits("/mnt/user/p", "", True, None)
    assert sorted(h["path"] for h in hits) == ["/mnt/user/p/a.jpg", "/mnt/user/p/sub/b.jpg"]
    sql, params = asked[-1]
    assert "SCAN indexed_files" not in _plan(index_db, sql, params)

    taken = []
    monkeypatch.setattr(photo_index, "_query", lambda sql, params, principal: taken.append((sql, params)) or [])
    photo_index.folder_rows("/mnt/user/p/", True, None)
    sql, params = taken[-1]
    plan = _plan(index_db, sql.replace("{rbac}", "1"), params)
    assert "SCAN f" not in plan and "SCAN indexed_files" not in plan


def test_the_videos_side_files_have_an_index_of_their_own(index_db):
    plan = _plan(index_db, f"SELECT COUNT(*), MAX(file_id) FROM indexed_files WHERE {rag_schema.SIDE_FILES}")
    assert "idx_files_side" in plan
    plan = _plan(index_db, f"SELECT canonical_path FROM indexed_files WHERE {rag_schema.SIDE_FILES} LIMIT 5")
    assert "idx_files_side" in plan


# A11-PERF-1: one look at the index's files instead of a scan per lookup


def test_an_index_look_changes_with_every_write_and_settles(tmp_path):
    path = str(tmp_path / "rag.db")
    assert index_stamp.look(path) is None
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x)")
    conn.commit()
    first = index_stamp.look(path)
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    assert index_stamp.look(path) != first
    conn.close()
    newest = max(p[0] for p in index_stamp.look(path) if p) / 1e9
    assert not index_stamp.settled(index_stamp.look(path), newest + 1.0)
    assert index_stamp.settled(index_stamp.look(path), newest + index_stamp.SETTLED_S + 0.1)
    assert not index_stamp.settled(None, newest + 100)


# A11-PERF-5: the indexer's walk


def test_gone_subfolders_are_found_without_reading_every_row(index_db):
    for path in (
        "/r/a/1.jpg",
        "/r/a/deep/2.jpg",
        "/r/b/3.jpg",
        "/r/b/x/y/4.jpg",
        "/r/c/5.jpg",
        "/r/top.jpg",
        "/r2/6.jpg",
        "/r-other/7.jpg",
    ):
        _add(index_db, path)
    ids = {r["canonical_path"]: r["file_id"] for r in index_db.execute("SELECT * FROM indexed_files")}
    gone = rag_engine_indexing.gone_below(index_db, "/r/", {"a", "c"})
    assert gone == {ids["/r/b/3.jpg"], ids["/r/b/x/y/4.jpg"]}
    assert rag_engine_indexing.gone_below(index_db, "/r/", {"a", "b", "c"}) == set()
    assert set(rag_engine_indexing.known_in(index_db, "/r")) == {"/r/top.jpg"}
    assert rag_engine_indexing.known_at(index_db, "/r/a/deep/2.jpg", "/r")["file_id"] == ids["/r/a/deep/2.jpg"]
    assert rag_engine_indexing.known_at(index_db, "/r2/6.jpg", "/r") is None  # outside the run's root
    assert rag_engine_indexing.known_at(index_db, "/r/top.jpg", "/r/top.jpg") is not None


_MEMORY_RUN = """
import os, sqlite3, sys, time, tracemalloc
root, db_path = sys.argv[1], sys.argv[2]
from backend.services.rag_engine import RagSearchEngine
engine = RagSearchEngine(db_path=db_path)
engine.index_directory(root, respect_standby=False, max_files=0)
conn = sqlite3.connect(db_path)
now = time.time()
rows = [(f"{root}/.kept/{i // 1000}/f{i}.txt", f"{root}/.kept/{i // 1000}", f"f{i}.txt") for i in range(40000)]
conn.executemany(
    "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, size_bytes, mtime_ns,"
    " sha256_hash, indexed_at, last_verified_at) VALUES (?, ?, ?, '.txt', 'document', 1, 1, '', ?, ?)",
    [(p, d, n, now, now) for p, d, n in rows],
)
conn.commit()
conn.close()
engine.refresh_folder_manifest = lambda *a, **k: None  # the folder's summary after the walk reads its own rows
tracemalloc.start()
engine.index_directory(root, respect_standby=False, max_files=0)
peak = tracemalloc.get_traced_memory()[1]
kept = sqlite3.connect(db_path).execute("SELECT COUNT(*) FROM indexed_files WHERE parent_dir LIKE ?", (root + "/.kept/%",))
print(peak, kept.fetchone()[0])
"""


def test_a_second_reading_of_a_big_folder_keeps_its_rows_out_of_memory(tmp_path):
    """40,000 entries the walk keeps (a hidden folder it does not read): before, all of them were
    loaded into memory for the walk (about 16 MB); now only one folder's at a time."""
    root = tmp_path / "share"
    (root / "docs").mkdir(parents=True)
    (root / "docs" / "note.txt").write_text("a note about the garden")
    (root / ".kept").mkdir()
    env = {**os.environ, "PYTHONPATH": os.getcwd(), "KIBOTO_DATA_DIR": str(tmp_path / "data")}
    out = subprocess.run(
        [sys.executable, "-c", _MEMORY_RUN, str(root), str(tmp_path / "rag.db")],
        capture_output=True,
        text=True,
        env=env,
        timeout=240,
        check=True,
    )
    peak, kept = (int(x) for x in out.stdout.split()[-2:])
    assert kept == 40000  # a folder the walk does not read keeps its entries
    assert peak < 2 * 1024 * 1024, peak


# A11-PERF-6: the indexer reads a photo smaller and gives way


def test_a_big_jpeg_is_decoded_smaller_and_keeps_its_own_size(tmp_path):
    from PIL import Image

    from backend.services import rag_engine

    path = tmp_path / "big.jpg"
    img = Image.new("RGB", (4000, 3000), (200, 120, 40))
    exif = Image.Exif()
    exif[0x0112] = 6  # turned: seen upright as 3000 x 4000
    img.save(path, "JPEG", exif=exif, quality=80)
    with Image.open(path) as opened:
        assert photo_thumb.reduced_decode(opened) == (4000, 3000)
        opened.load()
        assert max(opened.size) < 4000 and max(opened.size) >= photo_thumb.DECODE_EDGE
    out = rag_engine.analyze_photo_asset(str(path), "big.jpg")
    assert (out["width"], out["height"]) == (3000, 4000)
    assert out["thumb_edge"] == photo_thumb.EDGE and out["phash_hex"]
    small = Image.new("RGB", (300, 200))
    assert photo_thumb.reduced_decode(small) == (300, 200)
    assert photo_thumb.upright_size((4, 3), 8) == (3, 4) and photo_thumb.upright_size((4, 3), 3) == (4, 3)


def test_the_background_reading_lowers_its_own_threads_priority(monkeypatch):
    asked, ioprio = [], []
    monkeypatch.setattr(os, "setpriority", lambda which, who, value: asked.append((which, who, value)), raising=False)
    monkeypatch.setattr(thread_priority.threading, "get_native_id", lambda: 4242)
    monkeypatch.setattr(thread_priority.sys, "platform", "linux")
    monkeypatch.setattr(thread_priority.platform, "machine", lambda: "x86_64")

    class Libc:
        def syscall(self, *args):
            ioprio.append(args)
            return 0

    monkeypatch.setattr(thread_priority.ctypes, "CDLL", lambda *a, **k: Libc())
    thread_priority.lower_this_thread(10)
    assert asked == [(os.PRIO_PROCESS, 4242, 10)]
    assert ioprio == [(251, 1, 4242, (2 << 13) | 7)]  # best effort, its lowest level: never the idle class
    ioprio.clear()
    monkeypatch.setattr(thread_priority.platform, "machine", lambda: "riscv64")
    thread_priority.lower_this_thread(10)
    assert not ioprio  # a processor whose call number is not known here: the disk priority stays

    def refused(*_a):
        raise PermissionError("not allowed")

    monkeypatch.setattr(os, "setpriority", refused, raising=False)
    thread_priority.lower_this_thread(10)  # said in the log, never raised


# A11-PERF-7: face reading waits for a quiet NAS


def test_face_reading_waits_while_the_nas_is_busy(monkeypatch):
    monkeypatch.setattr(photo_faces, "settings", lambda *a: {"enabled": True, "kids_allowed": []})
    answers = iter([False, False])
    slept = []
    monkeypatch.setattr(photo_faces, "_idle", lambda: next(answers, True))
    monkeypatch.setattr(photo_faces.time, "sleep", slept.append)
    monkeypatch.setattr(photo_faces, "pending", lambda name: False)
    monkeypatch.setattr(photo_faces, "_reader_name", lambda: "m")
    photo_faces._worker("faces-test")
    assert slept == [photo_faces.BUSY_PAUSE_S, photo_faces.BUSY_PAUSE_S]


def test_the_face_pass_reads_on_below_its_last_batch_and_once_more_from_the_top(monkeypatch):
    monkeypatch.setattr(photo_faces, "settings", lambda *a: {"enabled": True, "kids_allowed": []})
    monkeypatch.setattr(photo_faces, "pending", lambda name: True)
    monkeypatch.setattr(photo_faces, "_reader_name", lambda: "m")
    monkeypatch.setattr(photo_faces.face_model, "current", lambda: object())
    monkeypatch.setattr(photo_faces.time, "sleep", lambda s: None)
    seen = []
    results = iter([2, 2, 0, 1, 0, 0])

    def batch(model, limit=16, walk=None):
        seen.append(dict(walk))
        got = next(results)
        walk["after"] = 100 - len(seen) if got or walk["after"] is None else walk["after"]
        return got

    monkeypatch.setattr(photo_faces, "run_batch", batch)
    photo_faces._worker("faces-test")
    assert seen[0]["after"] is None and seen[1]["after"] == 99
    assert seen[3]["after"] is None  # the end of the pass: once more from the newest photo
    assert seen[4]["after"] == 96 and seen[5]["after"] is None and len(seen) == 6


# A11-PERF-14: one set of access rules for a page of thumbnails


def test_a_page_of_thumbnails_builds_the_access_rules_once(monkeypatch):
    built = []
    monkeypatch.setattr(
        rag_engine_search.RagSearchMixin,
        "_post_rbac_checker",
        staticmethod(lambda principal: built.append(principal) or (lambda path: True)),
    )
    clock = [1000.0]
    monkeypatch.setattr(rag_engine_search.time, "monotonic", lambda: clock[0])
    sam = AuthenticatedPrincipal({"username": "sam", "role_id": "share_user", "scopes": ["shares:read"]})
    alex = AuthenticatedPrincipal({"username": "alex", "role_id": "share_user", "scopes": ["shares:read"]})
    narrow = AuthenticatedPrincipal({"username": "sam", "role_id": "share_user", "folders": ["/mnt/user/a"]})
    for _ in range(50):
        rag_engine_search.thumb_checker(sam)
    assert len(built) == 1
    rag_engine_search.thumb_checker(alex)
    rag_engine_search.thumb_checker(narrow)  # a token held to some folders is someone else here
    assert len(built) == 3
    clock[0] += rag_engine_search.THUMB_CHECKER_S
    rag_engine_search.thumb_checker(sam)
    assert len(built) == 4  # built again once its time is up
    rag_engine_search.thumb_checker(None)
    rag_engine_search.thumb_checker(None)
    assert len(built) == 6  # nobody's rules are never kept


def test_who_a_view_is_kept_for_follows_private_folders_opened(monkeypatch):
    from backend.services import path_access, private_pass

    sam = AuthenticatedPrincipal({"username": "sam", "role_id": "admin", "scopes": ["*"], "session_id": "s1"})
    before = path_access.who_key(sam)
    monkeypatch.setattr(private_pass, "open_owners", lambda principal: {"alex"})
    assert path_access.who_key(sam) != before
    other = AuthenticatedPrincipal({"username": "sam", "role_id": "admin", "scopes": ["*"], "session_id": "s2"})
    assert path_access.who_key(other) != path_access.who_key(sam)


# A11-PERF-15: a folder's scan is parsed once per state of its file


def test_a_folders_kept_scan_is_parsed_once_per_state(tmp_path, monkeypatch):
    from backend import fsutil

    path = str(tmp_path / "scan.json")
    fsutil.atomic_write_json(path, {"items": [["/a.jpg", 1.0, "exif"]], "built_at": 1})
    reads = []
    real = fsutil.read_json
    monkeypatch.setattr(fsutil, "read_json", lambda p, d=None: reads.append(p) or real(p, d))
    first = photo_timeline._read_kept(path)
    assert photo_timeline._read_kept(path) is first and len(reads) == 1
    fsutil.atomic_write_json(path, {"items": [], "built_at": 2})
    assert photo_timeline._read_kept(path)["built_at"] == 2 and len(reads) == 2
    for i in range(photo_timeline._PARSED_MAX + 1):
        other = str(tmp_path / f"o{i}.json")
        fsutil.atomic_write_json(other, {"items": []})
        photo_timeline._read_kept(other)
    assert len(photo_timeline._PARSED) == photo_timeline._PARSED_MAX
    assert photo_timeline._read_kept(str(tmp_path / "none.json")) is None


# A11-PERF-17: Skip intro reads at night


def test_intros_are_found_only_at_night(monkeypatch):
    at_night = video_intros.real_at_night
    night = time.mktime((2026, 12, 15, 3, 0, 0, 0, 0, -1))
    day = time.mktime((2026, 12, 15, 14, 0, 0, 0, 0, -1))
    assert at_night(night) and not at_night(day)
    assert at_night(time.mktime((2026, 12, 15, 1, 0, 0, 0, 0, -1)))
    assert not at_night(time.mktime((2026, 12, 15, 6, 0, 0, 0, 0, -1)))
    monkeypatch.setattr(video_intros, "at_night", at_night)
    monkeypatch.setattr(video_intros, "is_on", lambda: True)
    monkeypatch.setattr(video_intros, "ready", lambda: True)
    monkeypatch.setattr(video_intros, "seasons", lambda: pytest.fail("read by day"))
    assert video_intros.tick(day) is None and video_intros._LAST["at"] == 0.0
    monkeypatch.setattr(video_intros.time, "time", lambda: day)
    assert video_intros.due() is False
    monkeypatch.setattr(video_intros.time, "time", lambda: night)
    assert video_intros.due() is True


# A11-PERF-4: the thumbnail backfill


def _engine(tmp_path, rows, pictured=()):
    path = str(tmp_path / "idx.db")
    conn = sqlite3.connect(path)
    conn.executescript(rag_schema.INDEX)
    for fid, p, modality in rows:
        _add(conn, p, modality, mtime_ns=1_700_000_000_000_000_000 + fid, size=1000 + fid)
    for p in pictured:
        conn.execute(
            "INSERT INTO photo_assets (file_id, thumb_webp, file_name, vision_embedding_f32) SELECT file_id, x'52', file_name,"
            " x'' FROM indexed_files WHERE canonical_path = ?",
            (p,),
        )
    conn.commit()
    conn.close()

    class Engine:
        def _get_conn(self):
            return sqlite3.connect(path)

    return Engine()


def test_the_backfill_skips_what_the_index_pictures_and_what_is_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(thumbs, "_approx_bytes", 0)
    rows = [(1, "/mnt/user/p/a.jpg", "image"), (2, "/mnt/user/p/b.jpg", "image"), (3, "/mnt/user/p/c.mov", "video")]
    engine = _engine(tmp_path, rows, pictured=["/mnt/user/p/a.jpg"])
    cached = thumbs._paths(thumbs._key_of("/mnt/user/p/b.jpg", 1002, 1_700_000_000_000_000_002, thumbs.THUMB_SIZE))[0]
    os.makedirs(os.path.dirname(cached))
    open(cached, "wb").close()
    made = []
    monkeypatch.setattr(thumb_prefetch, "make", lambda p: made.append(p) or True)
    looked = []
    real_stat = os.stat
    monkeypatch.setattr(thumbs.os, "stat", lambda p, *a, **k: looked.append(str(p)) or real_stat(p, *a, **k))
    bf = thumb_prefetch.Backfill(engine, lambda: True, asleep=lambda dev: False, workers=1)
    assert bf.step() == "more"
    assert made == ["/mnt/user/p/c.mov"]  # the photo the index pictures and the cached one are left
    assert not [p for p in looked if p.startswith("/mnt/user/")]  # no original was looked at


def test_the_backfill_stops_once_the_cache_is_mostly_full(tmp_path, monkeypatch):
    engine = _engine(tmp_path, [(1, "/mnt/user/p/a.mov", "video")])
    made = []
    monkeypatch.setattr(thumb_prefetch, "make", lambda p: made.append(p) or True)
    monkeypatch.setattr(thumbs, "cache_limit_bytes", lambda: 1000)
    monkeypatch.setattr(thumbs, "cache_bytes", lambda: 700)
    bf = thumb_prefetch.Backfill(engine, lambda: True, asleep=lambda dev: False, workers=1)
    assert bf.step() == "done" and made == []
    monkeypatch.setattr(thumbs, "cache_bytes", lambda: 699)
    assert bf.step() == "more" and made == ["/mnt/user/p/a.mov"]


def test_the_cache_is_counted_once_then_kept_up_to_date(tmp_path, monkeypatch):
    monkeypatch.setenv("KIBOTO_THUMB_CACHE_DIR", str(tmp_path / "cache"))
    (tmp_path / "cache" / "ab").mkdir(parents=True)
    (tmp_path / "cache" / "ab" / "x.webp").write_bytes(b"x" * 300)
    monkeypatch.setattr(thumbs, "_approx_bytes", None)
    assert thumbs.cache_bytes() == 300
    (tmp_path / "cache" / "ab" / "y.webp").write_bytes(b"y" * 300)
    assert thumbs.cache_bytes() == 300  # not walked again: writes keep the count
    assert thumbs.cached_as("/mnt/user/none.jpg", 1, 1) is False


# A11-PERF-8: look-alike hashes kept while the index is as it was


def test_lookalike_hashes_are_read_once_while_the_index_stays(tmp_path, monkeypatch):
    from backend.services import photo_index

    path = str(tmp_path / "rag.db")
    conn = sqlite3.connect(path)
    conn.executescript(rag_schema.INDEX)
    for i, h in enumerate(("00000000000000ff", "00000000000000fe", "ffffffffffffffff", "zz")):
        _add(conn, f"/mnt/user/p/{i}.jpg")
        conn.execute(
            "INSERT INTO photo_assets (file_id, thumb_webp, file_name, phash_hex, vision_embedding_f32) VALUES (?, NULL, ?, ?, x'')",
            (i + 1, f"{i}.jpg", h),
        )
    conn.commit()
    conn.close()

    class Engine:
        db_path = path

    opened = []
    monkeypatch.setattr(photo_index, "_engine", lambda: Engine())
    monkeypatch.setattr(photo_index, "_conn", lambda engine: opened.append(1) or sqlite3.connect(path))
    monkeypatch.setattr(index_stamp, "settled", lambda stamp, now: stamp is not None)
    assert sorted(photo_index._near("00000000000000ff")) == [1, 2]
    assert sorted(photo_index._near("00000000000000ff")) == [1, 2] and len(opened) == 1
    assert photo_index._near("not hex") == []
    conn = sqlite3.connect(path)
    conn.execute("UPDATE photo_assets SET phash_hex = '00000000000000ff' WHERE file_id = 3")
    conn.commit()
    conn.close()
    assert sorted(photo_index._near("00000000000000ff")) == [1, 2, 3] and len(opened) == 2


def test_new_stores_start_empty_for_each_test():
    from backend.services import photo_index, photo_library

    assert OrderedDict() == photo_library._SNAPSHOTS and OrderedDict() == photo_timeline._PARSED
    assert OrderedDict() == rag_engine_search._THUMB_CHECKERS and len(photo_index._HASHES["ids"]) == 0
