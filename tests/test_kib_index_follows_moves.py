"""Kib's index follows a move made in Kiboto (Paperwork's Move there, Files' Move to): the entry keeps
its analysis at the new place when Kib reads that folder and who may see it stays the same, so
Paperwork, Photos and search show the new place at once; otherwise it goes, and the next reading
learns the new place if Kib reads it. Nothing waits for the folders' next reading."""

from __future__ import annotations

import os
import shutil
import time
import uuid

import pytest

from backend.services import kib_paperwork, rag_tags
from backend.services.rag_engine import RagSearchEngine

BILL = "Northwind Energy\nInvoice date: 15.11.2026\nTotal due: EUR 84,20"


def _engine(tmp_path, watched, excluded=()):
    engine = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    engine._ensure_schema()
    cfg = {"watched_paths": list(watched), "excluded_paths": list(excluded)}
    engine.get_config = lambda: cfg  # type: ignore[method-assign]
    return engine


def _add(engine, path, text=BILL, tags=("bill", "year:2026")):
    now = time.time()
    path = os.path.realpath(path)
    name = os.path.basename(path)
    conn = engine._get_conn(readonly=False)
    try:
        cur = conn.execute(
            "INSERT INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality, doc_title,"
            " size_bytes, mtime_ns, sha256_hash, indexed_at, last_verified_at)"
            " VALUES (?, ?, ?, '.pdf', 'document', ?, 10, ?, 'abc', ?, ?)",
            (path, os.path.dirname(path), name, os.path.splitext(name)[0], int(now * 1e9), now, now),
        )
        fid = int(cur.lastrowid or 0)
        conn.execute(
            "INSERT INTO document_chunks (file_id, chunk_index, chunk_level, chunk_text, raw_chunk_text, file_name,"
            " embedding_f32) VALUES (?, 0, 'child', ?, ?, ?, x'')",
            (fid, f"[Folder: x | Doc: y]\n{text}", text, name),
        )
        rag_tags.store(conn, fid, tags)
        conn.commit()
    finally:
        conn.close()
    return fid


def _entries(engine):
    conn = engine._get_conn(readonly=True)
    try:
        return {
            r[0]: (r[1], r[2], r[3])
            for r in conn.execute("SELECT file_id, canonical_path, file_name, doc_title FROM indexed_files")
        }
    finally:
        conn.close()


@pytest.fixture
def home(tmp_path):
    root = tmp_path / "Documents"
    (root / "t5paper").mkdir(parents=True)
    (root / "Paperwork" / "2026" / "utilities").mkdir(parents=True)
    return root


def _move(src, dest_dir):
    dest = os.path.join(dest_dir, os.path.basename(src))
    os.rename(src, dest)
    return dest


def test_a_move_inside_a_folder_kib_reads_keeps_the_entry_at_the_new_place(tmp_path, home):
    engine = _engine(tmp_path, [str(home)])
    src = home / "t5paper" / "power.pdf"
    src.write_text("pdf")
    fid = _add(engine, src)
    new = _move(str(src), str(home / "Paperwork" / "2026" / "utilities"))
    assert engine.follow_moves([(str(src), new)]) == {"moved": 1, "gone": 0}
    assert _entries(engine) == {fid: (os.path.realpath(new), "power.pdf", "power")}

    class Me:
        username = "sam"
        kib_skip = ()

    class Rag:
        _get_conn = engine._get_conn

        @staticmethod
        def _build_rbac_clause(principal, alias="f"):
            return "1 = 1", []

    (item,) = kib_paperwork.listing(Rag(), Me())["items"]
    assert item["path"] == os.path.realpath(new) and item["kind"] == "bill" and item["amount"] == 84.2


def test_a_folder_moved_takes_every_entry_under_it_and_a_rename_renames_the_title(tmp_path, home):
    engine = _engine(tmp_path, [str(home)])
    (home / "t5paper" / "a.pdf").write_text("a")
    (home / "t5paper" / "deep").mkdir()
    (home / "t5paper" / "deep" / "b.pdf").write_text("b")
    a, b = _add(engine, home / "t5paper" / "a.pdf"), _add(engine, home / "t5paper" / "deep" / "b.pdf")
    real = os.path.realpath(home)
    os.rename(home / "t5paper", home / "Bank")
    assert engine.follow_moves([(str(home / "t5paper"), str(home / "Bank"))])["moved"] == 2
    assert _entries(engine) == {a: (f"{real}/Bank/a.pdf", "a.pdf", "a"), b: (f"{real}/Bank/deep/b.pdf", "b.pdf", "b")}
    os.rename(home / "Bank" / "a.pdf", home / "Bank" / "march.pdf")
    engine.follow_moves([(str(home / "Bank" / "a.pdf"), str(home / "Bank" / "march.pdf"))])
    assert _entries(engine)[a] == (f"{real}/Bank/march.pdf", "march.pdf", "march")


def test_moved_out_of_what_kib_reads_or_to_other_readers_the_entry_goes(tmp_path, home, monkeypatch):
    engine = _engine(tmp_path, [str(home / "t5paper")], excluded=[str(home / "t5paper" / "kept-out")])
    for name in ("out.pdf", "excluded.pdf", "private.pdf", "stays.pdf"):
        (home / "t5paper" / name).write_text(name)
        _add(engine, home / "t5paper" / name)
    (home / "t5paper" / "kept-out").mkdir()
    (home / "t5paper" / "private").mkdir()
    # Paperwork's folder is outside the one folder Kib reads here: the entry goes, nothing stale stays
    out = _move(str(home / "t5paper" / "out.pdf"), str(home / "Paperwork" / "2026" / "utilities"))
    assert engine.follow_moves([(str(home / "t5paper" / "out.pdf"), out)]) == {"moved": 0, "gone": 1}
    excl = _move(str(home / "t5paper" / "excluded.pdf"), str(home / "t5paper" / "kept-out"))
    assert engine.follow_moves([(str(home / "t5paper" / "excluded.pdf"), excl)])["gone"] == 1
    # who may see it would change (a person's own folder): read again there, never carried over
    from backend.services import rag_engine

    plain = rag_engine.classify_path_rbac
    monkeypatch.setattr(
        rag_engine,
        "classify_path_rbac",
        lambda p: ("user_home", "sam", "homes", "sam") if "/private/" in p else plain(p),
    )
    priv = _move(str(home / "t5paper" / "private.pdf"), str(home / "t5paper" / "private"))
    assert engine.follow_moves([(str(home / "t5paper" / "private.pdf"), priv)])["gone"] == 1
    assert [p for p, _n, _t in _entries(engine).values()] == [os.path.realpath(home / "t5paper" / "stays.pdf")]
    assert engine.follow_moves([]) == {"moved": 0, "gone": 0}


def test_an_entry_already_at_the_new_place_gives_way(tmp_path, home):
    engine = _engine(tmp_path, [str(home)])
    (home / "t5paper" / "x.pdf").write_text("new")
    fid = _add(engine, home / "t5paper" / "x.pdf")
    old = _add(engine, home / "Paperwork" / "x.pdf")  # a file that was there once, not read since
    new = _move(str(home / "t5paper" / "x.pdf"), str(home / "Paperwork"))
    engine.follow_moves([(str(home / "t5paper" / "x.pdf"), new)])
    assert set(_entries(engine)) == {fid} and old != fid


@pytest.fixture
def work(pool_tree):
    d = os.path.join(pool_tree, "kibmv-" + uuid.uuid4().hex[:8])
    os.makedirs(os.path.join(d, "inbox"))
    os.makedirs(os.path.join(d, "Paperwork"))
    with open(os.path.join(d, "inbox", "power.pdf"), "w") as f:
        f.write("pdf")
    with open(os.path.join(d, "inbox", "receipt.pdf"), "w") as f:
        f.write("pdf")
    with open(os.path.join(d, "Paperwork", "receipt.pdf"), "w") as f:
        f.write("there")
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_files_move_route_updates_the_index_at_once(client, auth_headers, work, tmp_path, monkeypatch):
    from backend.services import rag_engine

    engine = _engine(tmp_path, [work])
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", engine)
    power = _add(engine, os.path.join(work, "inbox", "power.pdf"))
    _add(engine, os.path.join(work, "inbox", "receipt.pdf"))
    res = client.post(
        "/api/fs/transfer",
        json={
            "sources": [os.path.join(work, "inbox", "power.pdf"), os.path.join(work, "inbox", "receipt.pdf")],
            "destination_dir": os.path.join(work, "Paperwork"),
            "action": "move",
            "collision_policy": "keep_both",
        },
        headers=auth_headers,
    )
    assert res.status_code == 200, res.text
    real = os.path.realpath(work)
    # carried whole: the entry moved; kept under another name beside a file already there: it goes
    # (read again at the folder's next reading), never left at the old path
    assert {p for p, _n, _t in _entries(engine).values()} == {f"{real}/Paperwork/power.pdf"}
    assert power in _entries(engine)


def test_a_background_move_updates_the_index_too(tmp_path, monkeypatch):
    from backend.api.files import operations
    from backend.services import fs_transfer, rag_engine

    assert operations._index_follows_move in fs_transfer.MOVED_HOOKS
    seen = []

    class Engine:
        def follow_moves(self, pairs):
            seen.append(pairs)

        def forget_paths(self, paths):
            seen.append(("forget", paths))

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Engine())
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: rag_engine._RAG_ENGINE)
    operations._index_follows_move("/a/x.pdf", "/b/x.pdf", "sam")
    assert seen == [[("/a/x.pdf", "/b/x.pdf")]]
    # a failure leaves it to the next reading and never stops the move
    monkeypatch.setattr(Engine, "follow_moves", lambda self, pairs: (_ for _ in ()).throw(OSError("busy")))
    operations._index_follows_move("/a/y.pdf", "/b/y.pdf", "sam")
