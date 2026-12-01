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


class _Side:
    remote = True

    def __init__(self):
        self.calls = []

    def run(self, argv):
        self.calls.append(argv)
        return ""

    def ok(self, argv):
        return False

    def cmd(self, argv):
        return argv


def test_a_zfs_source_with_datasets_of_its_own_is_refused(monkeypatch):
    """B3-4: a copy of a dataset leaves out its children; every run said it worked."""
    import pytest

    job = {
        "id": "abcdef1234",
        "source_pool": "tank",
        "source_dataset": "",
        "target_pool": "bak",
        "target_dataset": "nas",
    }
    listing = {"v": "tank\ntank/photos\ntank/homes\n"}
    ran = []

    def run(argv, timeout=600):
        ran.append(argv)
        return listing["v"] if argv[:2] == ["zfs", "list"] else ""

    monkeypatch.setattr(replication_engine, "_run", run)
    monkeypatch.setattr(replication_engine, "_pipe", lambda send, recv, limit=None: 5)
    engine = replication_engine._Zfs(job, _Side())
    with pytest.raises(replication_engine.ReplicationError, match="2 dataset"):
        engine.replicate("kiboto-repl-abcdef12-1")
    assert not any(a[1] == "snapshot" for a in ran)
    listing["v"] = engine.src + "\n"  # a share's own dataset: copied
    assert engine.replicate("kiboto-repl-abcdef12-2") == 5


def test_a_btrfs_source_with_subvolumes_of_its_own_is_refused(monkeypatch, tmp_path):
    from types import SimpleNamespace

    import pytest

    job = {"id": "abcdef1234", "source_pool": "p", "target_pool": "/backup", "target_dataset": "nas"}
    out = {"v": "ID 257 gen 9 top level 5 path @shares\nID 300 gen 9 top level 5 path .kiboto-repl/abcdef12/x\n"}

    def run(argv, timeout=600):
        if argv[:3] == ["btrfs", "subvolume", "list"]:
            if out["v"] is None:
                raise replication_engine.ReplicationError("not btrfs")
            return out["v"]
        return ""

    monkeypatch.setattr(replication_engine, "_run", run)
    monkeypatch.setattr(replication_engine, "_pipe", lambda send, recv, limit=None: 7)
    engine = replication_engine._Btrfs(job, _Side(), SimpleNamespace(get_pool_path=lambda pid: str(tmp_path)))
    with pytest.raises(replication_engine.ReplicationError, match="1 subvolume"):
        engine.replicate("kiboto-repl-abcdef12-1")
    out["v"] = "ID 300 gen 9 top level 5 path .kiboto-repl/abcdef12/x\n"  # only this job's own snapshots
    assert engine.replicate("kiboto-repl-abcdef12-2") == 7
    out["v"] = None  # btrfs can't say: a plain folder copies whole
    assert engine._nested() == []
