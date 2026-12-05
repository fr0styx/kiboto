"""A thumbnail from Kib's index is served without touching the drive the photo is on, also for a
signed-in person whose access is checked: the check uses the index's own rule, never the array
(opening the Photos app while a drive slept woke it, one lookup per thumbnail)."""

import os
import sqlite3
import types

import pytest

from backend.services import path_access
from backend.services.rag_engine import RagSearchEngine


@pytest.fixture
def engine(tmp_path):
    eng = RagSearchEngine(db_path=str(tmp_path / "rag.db"))
    eng._ensure_schema()
    conn = sqlite3.connect(eng.db_path)
    for fid, path in ((1, "/mnt/user/photos/a.jpg"), (2, "/mnt/user/homes/bob/b.jpg")):
        conn.execute(
            "INSERT INTO indexed_files (file_id, canonical_path, parent_dir, file_name, file_ext, modality,"
            " size_bytes, mtime_ns, sha256_hash, indexed_at, last_verified_at)"
            " VALUES (?, ?, ?, ?, '.jpg', 'image', 1, 1, ?, 1, 1)",
            (fid, path, os.path.dirname(path), os.path.basename(path), f"h{fid}"),
        )
        conn.execute(
            "INSERT INTO photo_assets (file_id, file_name, thumb_webp, vision_embedding_f32) VALUES (?, ?, ?, ?)",
            (fid, os.path.basename(path), b"RIFF0000WEBPVP8 ", b"\0" * 4),
        )
    conn.commit()
    conn.close()
    return eng


@pytest.fixture
def no_disk(monkeypatch):
    def guarded(real):
        def call(path, *a, **k):
            if str(path).startswith("/mnt/"):
                raise AssertionError(f"the drive was touched: {path}")
            return real(path, *a, **k)

        return call

    for name in ("realpath", "exists", "isdir", "isfile", "lexists"):
        monkeypatch.setattr(os.path, name, guarded(getattr(os.path, name)))
    monkeypatch.setattr(os, "stat", guarded(os.stat))


def _person(monkeypatch, name):
    monkeypatch.setattr(path_access, "token_folders", lambda p: None)
    monkeypatch.setattr(path_access, "_is_files_admin", lambda p: False)
    monkeypatch.setattr("backend.services.share_access.grants_for", lambda u: [])
    monkeypatch.setattr(
        "backend.services.share_access.file_level", lambda u, path, grants, *_: "read" if "/photos/" in path else "none"
    )
    return types.SimpleNamespace(username=name, role_id="user")


def test_a_persons_thumbnail_comes_from_the_index_alone(engine, monkeypatch, no_disk):
    blob, kind = engine.get_thumbnail(1, principal=_person(monkeypatch, "sam"))
    assert kind == "image/webp" and blob.startswith(b"RIFF")


def test_the_index_rule_still_refuses_what_the_person_may_not_open(engine, monkeypatch, no_disk):
    with pytest.raises(PermissionError):
        engine.get_thumbnail(2, principal=_person(monkeypatch, "sam"))
