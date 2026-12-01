"""B3-3: while the guard has frozen writes, no snapshot or replica made before the attack is pruned."""

from __future__ import annotations

from unittest.mock import MagicMock

from backend.services import ransomware_guard, replication_engine, snapshot_service


def test_scheduled_snapshots_are_not_pruned_while_frozen(monkeypatch):
    pal = MagicMock()
    monkeypatch.setattr(ransomware_guard, "writes_frozen", lambda: True)
    assert snapshot_service.prune("photos", 1, "tank", pal) == []
    pal.list_snapshots.assert_not_called()
    pal.delete_snapshot.assert_not_called()


def test_a_replication_run_keeps_every_old_copy_while_frozen(monkeypatch):
    engine = MagicMock()
    engine.replicate.return_value = 10
    monkeypatch.setattr(replication_engine, "validate", lambda job: None)
    monkeypatch.setattr(replication_engine, "_Side", lambda job, key: MagicMock())
    monkeypatch.setattr(replication_engine, "_fs_type", lambda adapter, pool: "zfs")
    monkeypatch.setattr(replication_engine, "_Zfs", lambda job, side: engine)
    monkeypatch.setattr(ransomware_guard, "frozen_on_disk", lambda: True)
    job = {"name": "nightly", "source_pool": "tank", "retention_count": 2}
    out = replication_engine.replicate(job, MagicMock(), "key")
    assert out["pruned"] == 0 and out["bytes"] == 10
    engine.prune.assert_not_called()


def test_the_root_service_reads_the_freeze_from_the_file_each_time(tmp_path):
    state = tmp_path / "guard.json"
    assert ransomware_guard.frozen_on_disk(str(state)) is False  # no file yet
    state.write_text('{"frozen": false}')
    assert ransomware_guard.frozen_on_disk(str(state)) is False
    state.write_text('{"frozen": true}')
    assert ransomware_guard.frozen_on_disk(str(state)) is True
    state.write_text("not json")
    assert ransomware_guard.frozen_on_disk(str(state)) is False
