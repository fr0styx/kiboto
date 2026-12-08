"""A replica that can't be read (a changed host key) says so: listing its copies or bringing one back
must not turn that into "That copy is not on the replica." (VM trial 31, D4)."""

from types import SimpleNamespace

import pytest

from backend.services import replication_engine as re_
from tests.test_b12b_replication import _job

WHY = "The other machine's identity changed since the last run."


def _cannot_read(cmd, timeout=600):
    raise re_.ReplicationError(WHY)


def test_btrfs_copies_says_why_the_replica_could_not_be_read(monkeypatch, tmp_path):
    monkeypatch.setattr(re_, "_run", _cannot_read)
    adapter = SimpleNamespace(get_pool_path=lambda p: str(tmp_path / p))
    (tmp_path / "data" / "family").mkdir(parents=True)
    job = _job(source_pool="data", target_pool="backup")
    engine = re_._Btrfs(job, re_._Side(job), adapter)
    with pytest.raises(re_.ReplicationError, match="identity changed"):
        engine.copies()


def test_zfs_copies_says_why_the_replica_could_not_be_read(monkeypatch):
    monkeypatch.setattr(re_, "_run", _cannot_read)
    engine = re_._Zfs(_job(), re_._Side(_job()))
    with pytest.raises(re_.ReplicationError, match="identity changed"):
        engine.copies()


def test_bring_back_reports_the_read_failure_not_a_missing_copy(monkeypatch):
    monkeypatch.setattr(re_, "_run", _cannot_read)
    engine = re_._Zfs(_job(), re_._Side(_job()))
    monkeypatch.setattr(re_, "_engine", lambda job, adapter, key, *_a, **_kw: engine)
    with pytest.raises(re_.ReplicationError, match="identity changed"):
        re_.bring_back(_job(), "kiboto-x-1", adapter=object())
