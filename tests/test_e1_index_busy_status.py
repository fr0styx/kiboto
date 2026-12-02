"""E1 trial finding: while the AI index was being encrypted again under a replaced key, the stats
collector crashed reading the re-index status. The status now reads as idle for those seconds."""

import sqlite3

from backend.services import rag_reindex_status as rs


def test_an_index_being_encrypted_reads_as_idle(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    monkeypatch.setattr(rs, "_REINDEX_CACHE", {})
    monkeypatch.setattr(rs, "_REINDEX_CACHE_TIME", 0.0)
    monkeypatch.setattr(rs, "REINDEX_STATUS", {"status": "idle"})

    def busy():
        raise sqlite3.OperationalError("The AI index is being encrypted; try again in a few minutes.")

    monkeypatch.setattr(rs, "get_rag_engine", busy)
    assert rs.get_reindex_status()["status"] == "idle"
