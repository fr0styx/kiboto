"""The ransomware guard's emergency snapshots hold the shares, failures are said, and SFTP stops
while writes are frozen (on Kiboto OS it is a service of the machine, not a container)."""

import json
from types import SimpleNamespace

import pytest

from backend.services import ransomware_guard as rg
from backend.services import sftp_engine


class FakePal:
    def __init__(self, where=True, fail=()):
        self.calls = []
        self.fail = set(fail)
        if where:
            self.snapshot_pool_of = lambda share: {"photos": "tank", "old": "media"}.get(share, "")

    def get_capabilities(self):
        return SimpleNamespace(is_observer_mode=False)

    def list_pools(self):
        return [SimpleNamespace(id="tank", fs_type="btrfs"), SimpleNamespace(id="media", fs_type="ext4")]

    def list_shares(self):
        return [SimpleNamespace(name=n) for n in ("photos", "docs", "old")]

    def create_snapshot(self, pool_id, share, name, **kw):
        self.calls.append((pool_id, share, name, kw.get("retention_days")))
        if share in self.fail:
            return {"status": "error", "output": "no space left"}
        return {"status": "created"}


def _use(monkeypatch, pal):
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: pal)


def test_each_share_on_a_pool_with_snapshots_gets_a_locked_snapshot(monkeypatch):
    pal = FakePal(fail={"docs"})
    _use(monkeypatch, pal)
    out = rg._snapshot_pools()
    assert [(c[0], c[1], c[3]) for c in pal.calls] == [("tank", "photos", 7), ("tank", "docs", 7)]
    assert all(c[2].startswith(f"{c[1]}@ransomware-guard-") for c in pal.calls)  # in the share's own list
    assert [r["ok"] for r in out] == [True, False]
    assert out[1]["error"] == "no space left"  # said, not counted as made
    assert all(r["share"] != "old" for r in out)  # ext4 keeps no snapshots


def test_a_platform_that_cannot_place_shares_snapshots_its_pools(monkeypatch):
    pal = FakePal(where=False)
    _use(monkeypatch, pal)
    out = rg._snapshot_pools()
    assert [(c[0], c[1]) for c in pal.calls] == [("tank", "")]
    assert out[0]["ok"] and out[0]["name"].startswith("ransomware-guard-")


def test_no_snapshots_where_nothing_keeps_them_and_errors_never_escape(monkeypatch):
    pal = FakePal()
    pal.list_pools = lambda: [SimpleNamespace(id="media", fs_type="ext4")]
    _use(monkeypatch, pal)
    assert rg._snapshot_pools() == [] and pal.calls == []
    pal2 = FakePal()
    pal2.create_snapshot = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("door says no"))
    _use(monkeypatch, pal2)
    assert {r["error"] for r in rg._snapshot_pools()} == {"door says no"}


def test_freezing_stops_sftp_and_lifting_it_starts_it_again(monkeypatch):
    said = []
    eng = SimpleNamespace(pause=lambda: said.append("pause") or True, resume=lambda: said.append("resume") or True)
    monkeypatch.setattr(sftp_engine, "get_sftp_engine", lambda: eng)
    rg._freeze_sftp(True)
    rg._freeze_sftp(False)
    assert said == ["pause", "resume"]
    eng.pause = lambda: (_ for _ in ()).throw(OSError("door down"))
    rg._freeze_sftp(True)  # logged, never raised


@pytest.fixture
def sftp(tmp_path, monkeypatch):
    monkeypatch.setattr(sftp_engine, "DATA_DIR", str(tmp_path))
    eng = sftp_engine.SFTPEngine.__new__(sftp_engine.SFTPEngine)
    cfg = {"enabled": True, "port": 2222}
    monkeypatch.setattr(eng, "get_config", lambda: dict(cfg), raising=False)
    halted, started = [], []
    monkeypatch.setattr(eng, "_halt", lambda: halted.append(1), raising=False)
    monkeypatch.setattr(eng, "_check_port", lambda port: False, raising=False)
    monkeypatch.setattr(eng, "start", lambda: started.append(1), raising=False)
    return SimpleNamespace(eng=eng, cfg=cfg, halted=halted, started=started, dir=tmp_path)


def test_a_pause_keeps_the_setting_and_a_frozen_machine_does_not_start_sftp(sftp):
    assert sftp.eng.pause() is True and sftp.halted == [1]
    assert sftp.cfg["enabled"] is True  # the setting stays on
    (sftp.dir / "ransomware_guard.json").write_text(json.dumps({"frozen": True}))
    assert sftp.eng.resume() is False and sftp.started == []  # not at Kiboto's start either
    (sftp.dir / "ransomware_guard.json").write_text(json.dumps({"frozen": False}))
    assert sftp.eng.resume() is True and sftp.started == [1]
    sftp.cfg["enabled"] = False
    assert sftp.eng.pause() is False and sftp.halted == [1]
