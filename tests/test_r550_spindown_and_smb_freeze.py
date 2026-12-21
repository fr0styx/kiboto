"""Regression tests for r550 Companion SMB freeze session termination & RAG spindown safety."""

from __future__ import annotations

import os
from types import SimpleNamespace

from backend.services import rag_standby, ransomware_guard, samba_engine


def test_rag_standby_never_calls_realpath_on_array_paths(monkeypatch) -> None:
    realpath_calls: list[str] = []
    real_realpath = os.path.realpath

    def _spy_realpath(p: str) -> str:
        realpath_calls.append(p)
        return real_realpath(p)

    monkeypatch.setattr(rag_standby.os.path, "realpath", _spy_realpath)
    monkeypatch.setattr(
        rag_standby,
        "_get_unraid_disks_and_shares",
        lambda: ({"disk1": {"device": "sdb", "type": "Data", "status": "DISK_OK", "spundown": "1"}}, {}),
    )

    assert rag_standby.resolve_path_backing_dev("/mnt/user/Photos/img.jpg") == "sdb"
    assert rag_standby.resolve_path_backing_dev("/mnt/disk1/Photos/img.jpg") == "sdb"
    assert realpath_calls == []

    # Cache symlink pointing to an array disk still resolves via realpath
    monkeypatch.setattr(
        rag_standby.os.path, "realpath", lambda p: "/mnt/disk1/secret" if p.startswith("/mnt/cache/link") else p
    )
    assert rag_standby.resolve_path_backing_dev("/mnt/cache/link_to_array") == "sdb"
    # Direct NVMe/cache path returns nvme0n1
    assert rag_standby.resolve_path_backing_dev("/mnt/cache/fast.txt") == "nvme0n1"
    # Broken realpath falls back cleanly
    monkeypatch.setattr(rag_standby.os.path, "realpath", lambda p: (_ for _ in ()).throw(OSError("bad")))
    assert rag_standby.resolve_path_backing_dev("/mnt/cache/broken") == "nvme0n1"


def test_samba_reload_closes_shares_on_ransomware_freeze(monkeypatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(samba_engine.samba_host, "active", lambda: False)

    def _fake_run(cmd, **kw):
        calls.append(list(cmd))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(samba_engine.subprocess, "run", _fake_run)
    eng = samba_engine.SambaEngine()
    monkeypatch.setattr(eng, "list_shares", lambda: [SimpleNamespace(name="Photos")])

    assert eng.reload_service(close_sessions=False) is True
    assert calls == [["smbcontrol", "all", "reload-config"]]

    calls.clear()
    assert eng.reload_service(close_sessions=True) is True
    assert ["smbcontrol", "all", "reload-config"] in calls
    assert ["smbcontrol", "all", "close-share", "*"] in calls
    assert ["smbcontrol", "all", "close-share", "Photos"] in calls

    # Verify _apply_share_freeze passes close_sessions=True when frozen
    seen_close: list[bool] = []
    fake_eng = SimpleNamespace(
        generate_and_save_conf=lambda: None,
        reload_service=lambda *, close_sessions=False: seen_close.append(close_sessions),
    )
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: fake_eng)
    # the other file servers too: as root (CI's Debian job) the real ones write /etc/exports, run
    # exportfs and stop SFTP, which can hang the run
    from backend.services import nfs_engine, sftp_engine, webdav_engine

    others: list[str] = []
    monkeypatch.setattr(
        nfs_engine, "get_nfs_engine", lambda: SimpleNamespace(apply_exports=lambda: others.append("nfs"))
    )
    monkeypatch.setattr(
        webdav_engine, "get_webdav_engine", lambda: SimpleNamespace(is_running=lambda: False, restart=lambda: None)
    )
    monkeypatch.setattr(
        sftp_engine,
        "get_sftp_engine",
        lambda: SimpleNamespace(pause=lambda: others.append("sftp"), resume=lambda: None),
    )
    ransomware_guard._apply_share_freeze(True)
    assert seen_close == [True]
    assert others == ["nfs", "sftp"]


def test_rag_file_chunks_skips_realpath_when_found_lexically(tmp_path, monkeypatch) -> None:
    import sqlite3

    from backend.services.rag_engine import RagSearchEngine

    db_path = tmp_path / "rag.db"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        "CREATE TABLE indexed_files (file_id INTEGER PRIMARY KEY, canonical_path TEXT, file_name TEXT, doc_title TEXT, doc_type TEXT)"
    )
    conn.execute(
        "CREATE TABLE document_chunks (chunk_id INT, file_id INT, chunk_index INT, chunk_level TEXT, chunk_text TEXT, heading_context TEXT, line_start INT, line_end INT, page INT)"
    )
    conn.execute("INSERT INTO indexed_files VALUES (1, '/mnt/disk1/notes.txt', 'notes.txt', 'Notes', 'text')")
    conn.execute("INSERT INTO document_chunks VALUES (1, 1, 0, 'child', 'hello world', '', 1, 1, 1)")
    conn.commit()
    conn.close()

    eng = object.__new__(RagSearchEngine)
    eng._get_conn = lambda readonly=True: sqlite3.connect(str(db_path))  # type: ignore[method-assign]

    calls: list[str] = []
    monkeypatch.setattr("backend.services.rag_engine.os.path.realpath", lambda p: calls.append(p) or p)
    res = eng.file_chunks("/mnt/disk1/notes.txt")
    assert res["found"] is True
    assert calls == []

    # When lexical misses on an awake drive, realpath fallback is allowed
    monkeypatch.setattr("backend.services.rag_engine.resolve_path_backing_dev", lambda p: "nvme0n1")
    monkeypatch.setattr("backend.services.rag_engine.is_backing_disk_in_standby", lambda dev: False)
    monkeypatch.setattr("backend.services.rag_engine.os.path.realpath", lambda p: "/mnt/disk1/notes.txt")
    res2 = eng.file_chunks("/mnt/cache/alias_notes.txt")
    assert res2["found"] is True
