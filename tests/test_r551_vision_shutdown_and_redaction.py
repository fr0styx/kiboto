"""Regression tests for r551 VisionQueue lock isolation, WAL shutdown, DATA_DIR ENOSPC guard & bundle redaction."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from types import SimpleNamespace

from backend.api import diagnostics
from backend.services import data_health, vision_queue


def test_check_data_dir_space_levels(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        data_health.shutil, "disk_usage", lambda p: SimpleNamespace(free=2 * 1024**3, total=10 * 1024**3)
    )
    assert data_health.check_data_dir_space(str(tmp_path))["status"] == "ok"

    monkeypatch.setattr(
        data_health.shutil, "disk_usage", lambda p: SimpleNamespace(free=250 * 1024**2, total=10 * 1024**3)
    )
    assert data_health.check_data_dir_space(str(tmp_path))["status"] == "low"

    monkeypatch.setattr(
        data_health.shutil, "disk_usage", lambda p: SimpleNamespace(free=20 * 1024**2, total=10 * 1024**3)
    )
    assert data_health.check_data_dir_space(str(tmp_path))["status"] == "critical"

    def _boom(_p):
        raise OSError("no mount")

    monkeypatch.setattr(data_health.shutil, "disk_usage", _boom)
    assert data_health.check_data_dir_space(str(tmp_path))["status"] == "unknown"


def test_checkpoint_all_dbs_and_shutdown_drain(tmp_path: Path) -> None:
    db_file = tmp_path / "sample.db"
    conn = sqlite3.connect(str(db_file))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (x INT)")
    conn.execute("INSERT INTO t VALUES (1)")
    conn.commit()
    conn.close()
    # Ensure a -wal marker exists for checkpointing plus a non-db file and a brief worker thread
    (tmp_path / "sample.db-wal").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("ignore", encoding="utf-8")
    (tmp_path / "no_wal.db").write_bytes(b"")
    ev = threading.Event()
    worker = threading.Thread(target=lambda: ev.wait(0.05), name="VisionQueue", daemon=True)
    worker.start()

    done = data_health.shutdown_drain_and_checkpoint(str(tmp_path), join_budget_secs=0.5)
    assert "sample.db" in done
    assert not worker.is_alive()
    assert data_health.checkpoint_all_dbs(str(tmp_path / "missing")) == []


def test_vision_queue_releases_sqlite_connection_during_http_describe(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "rag.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, sha256_hash TEXT, file_ext TEXT, mtime_ns INT, size_bytes INT)"
    )
    conn.execute("CREATE TABLE photo_assets (file_id INTEGER PRIMARY KEY, caption_text TEXT, ocr_text TEXT)")
    conn.execute(
        "CREATE TABLE photo_vision (content_key TEXT PRIMARY KEY, model TEXT, caption TEXT, ocr_text TEXT, status TEXT, error TEXT, attempts INT, updated_at REAL)"
    )
    conn.execute(
        "CREATE TABLE pdf_ocr (path TEXT PRIMARY KEY, mtime_ns INT, pages INT, text TEXT, status TEXT, updated_at REAL)"
    )
    conn.execute("CREATE TABLE document_chunks (chunk_id INT, file_id INT, chunk_text TEXT)")
    conn.execute("INSERT INTO indexed_files VALUES (1, '/mnt/cache/a.jpg', 'abc123', '.jpg', 1, 100)")
    conn.execute("INSERT INTO photo_assets VALUES (1, '', '')")
    conn.commit()
    conn.close()

    open_conns = {"count": 0}
    lock = threading.Lock()
    lock_events: list[str] = []

    class TrackingLock:
        def __enter__(self):
            lock_events.append("enter")
            lock.acquire()
            return self

        def __exit__(self, *a):
            lock.release()
            lock_events.append("exit")

    class TrackingConn:
        def __init__(self, real):
            self._real = real
            open_conns["count"] += 1

        def __getattr__(self, name):
            return getattr(self._real, name)

        def close(self):
            open_conns["count"] -= 1
            return self._real.close()

    def _get_conn(readonly: bool = False):
        c = sqlite3.connect(str(db_path))
        c.row_factory = sqlite3.Row
        return TrackingConn(c)

    engine = SimpleNamespace(
        db_path=str(db_path),
        _write_lock=TrackingLock(),
        get_config=lambda: {"enabled": True, "vision_captions": "auto"},
        is_within_learning_schedule=lambda: (True, ""),
        _get_conn=_get_conn,
    )

    observed_open_during_http = []

    def _fake_describe(path, model, host):
        observed_open_during_http.append(open_conns["count"])
        return ("a sunny beach", "BEACH")

    monkeypatch.setattr(vision_queue, "_asleep", lambda p: False)
    q = vision_queue.VisionQueue(
        engine,
        describe=_fake_describe,
        model_picker=lambda cfg, host: "llava:latest",
        idle=lambda: True,
    )
    monkeypatch.setattr(q, "_reapply", lambda c: 0)
    monkeypatch.setattr(q, "_apply", lambda *a: None)
    assert q.process_one() == "done"
    assert observed_open_during_http == [0]
    assert open_conns["count"] == 0
    assert lock_events.count("enter") >= 2

    # Also verify _process_scanned_pdf closes SQLite before OCR HTTP call
    conn = sqlite3.connect(str(db_path))
    conn.execute("INSERT INTO indexed_files VALUES (2, '/mnt/cache/scan.pdf', 'pdf123', '.pdf', 10, 500)")
    conn.commit()
    conn.close()
    observed_pdf_open = []
    indexed_calls = []
    engine._index_single_file = lambda *a, **kw: indexed_calls.append(a[0])  # type: ignore[attr-defined]
    monkeypatch.setattr(vision_queue, "pdf_page_images", lambda p: [b"png1"])
    q.ocr = lambda page, model, host: observed_pdf_open.append(open_conns["count"]) or "Scanned invoice text"
    assert q._process_scanned_pdf(engine.get_config()) == "done"
    assert observed_pdf_open == [0]
    assert open_conns["count"] == 0
    assert indexed_calls == ["/mnt/cache/scan.pdf"]


def test_diagnostics_sanitize_dict_redacts_secrets_in_bundle_sections() -> None:
    sample = {
        "docker": {"env": {"API_KEY": "super-secret-value", "HOST": "ok"}},
        "vm": {"password": "my-vm-password"},
        "events": [{"token": "zat_1234567890"}],
    }
    cleaned = diagnostics.sanitize_dict(sample)
    assert "super-secret-value" not in str(cleaned)
    assert "my-vm-password" not in str(cleaned)
    assert "zat_1234567890" not in str(cleaned)
