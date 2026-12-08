"""Kib's index forgets an item Kiboto deletes or puts in a Recycle Bin at once (Photos, look-alikes
and search showed a deleted photo until its folder was read again), without excluding the folder."""

import os
import sqlite3
import time

import pytest

from backend import config
from backend.api.files import operations
from backend.services import rag_engine
from backend.services.rag_engine import RagSearchEngine


@pytest.fixture
def index(tmp_path, monkeypatch):
    """An index of its own, open as Kiboto's."""
    engine = RagSearchEngine(str(tmp_path / "rag.db"))
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", engine)
    return engine


def _learn(engine, *paths):
    conn = engine._get_conn(readonly=False)
    try:
        for path in paths:
            conn.execute(
                "INSERT OR REPLACE INTO indexed_files (canonical_path, parent_dir, file_name, file_ext, modality,"
                " size_bytes, mtime_ns, sha256_hash, indexed_at, last_verified_at)"
                " VALUES (?, ?, ?, '.jpg', 'image', 1, 1, 'x', ?, ?)",
                (path, os.path.dirname(path), os.path.basename(path), time.time(), time.time()),
            )
        conn.commit()
    finally:
        conn.close()


def _known(engine, under):
    conn = engine._get_conn(readonly=True)
    try:
        rows = conn.execute("SELECT canonical_path FROM indexed_files WHERE canonical_path LIKE ?", (under + "%",))
        return sorted(r[0] for r in rows)
    finally:
        conn.close()


def test_a_file_or_a_folder_is_forgotten_and_its_folder_stays_learned(index):
    _learn(index, "/pool/Photos/a.jpg", "/pool/Photos/sub/b.jpg", "/pool/Photos/sub/c.jpg", "/pool/Photosmore/d.jpg")
    assert index.forget_paths(["/pool/Photos/a.jpg"]) == 1
    assert index.forget_paths(["/pool/Photos/sub/"]) == 2  # a folder: everything under it
    assert _known(index, "/pool/Photos") == ["/pool/Photosmore/d.jpg"]  # same start of name, kept
    assert index.forget_paths(["/", "", "."]) == 0  # never everything
    assert "/pool/Photos" not in (index.get_config().get("excluded_paths") or [])


def test_nothing_to_forget_when_there_is_no_index(tmp_path):
    engine = RagSearchEngine(str(tmp_path / "rag.db"))
    os.remove(engine.db_path)
    assert engine.forget_paths(["/pool/a.jpg"]) == 0 and not os.path.exists(engine.db_path)


def test_a_photo_put_in_the_recycle_bin_leaves_the_index(client, auth_headers, index, monkeypatch):
    from backend.services import recycle_bin

    monkeypatch.setattr(recycle_bin, "asleep", lambda _b: False)  # the test machine's temporary folder
    root = config.ALLOWED_BROWSE_ROOTS[0]
    folder = os.path.realpath(os.path.join(root, f"forget{int(time.time() * 1000) % 10**8}", "Photos"))
    os.makedirs(folder)
    photo, kept = os.path.join(folder, "IMG_1.jpg"), os.path.join(folder, "IMG_2.jpg")
    for p in (photo, kept):
        with open(p, "w") as f:
            f.write("x")
    _learn(index, photo, kept)
    assert client.post("/api/fs/delete", json={"path": photo}, headers=auth_headers).status_code == 200
    assert _known(index, folder) == [kept]
    # deleted for good from the bin: nothing of it is left to forget, and nothing fails
    items = client.get("/api/fs/trash", headers=auth_headers).json()["items"]
    binned = next(i for i in items if i["original_path"] == photo)
    assert client.post("/api/fs/delete", json={"path": binned["path"]}, headers=auth_headers).status_code == 200


def test_no_index_is_made_for_a_delete_and_a_failure_does_not_stop_it(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", None)
    monkeypatch.setattr(rag_engine, "RAG_DB_PATH", str(tmp_path / "none.db"))
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: pytest.fail("an index was made for a delete"))
    operations.forget_in_index(["/pool/a.jpg"])

    class Broken:
        def forget_paths(self, paths, **_kw):
            raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(rag_engine, "_RAG_ENGINE", Broken())
    monkeypatch.setattr(rag_engine, "get_rag_engine", lambda: rag_engine._RAG_ENGINE)
    operations.forget_in_index(["/pool/a.jpg"])
    assert "still lists 1 deleted item(s)" in caplog.text
