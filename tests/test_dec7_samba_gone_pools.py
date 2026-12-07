"""After every pool was erased, Samba's settings still named the gone pool's folders. A share on a
pool that was erased or exported is now left out of smb.conf (Kiboto keeps its record, so it comes
back with its pool), and erasing, exporting or taking in a pool writes Samba's settings again."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend import config
from backend.api import storage as storage_api
from backend.hardware.pal import pool_registry, system_disk
from backend.services import places_gone, samba_engine, samba_host
from backend.services.samba_engine import SambaShareConfig


@pytest.fixture
def box(tmp_path, monkeypatch):
    data, main = tmp_path / "data", tmp_path / "storage"
    data.mkdir()
    (main / "tank" / "Films").mkdir(parents=True)
    (main / "away").mkdir()  # an exported pool's folder stays, empty
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "POOL_PATH", str(main))
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    pools = tmp_path / "pools.json"
    monkeypatch.setattr(pool_registry, "_file", lambda: str(pools))

    def pools_are(*rows):
        pools.write_text(json.dumps(list(rows)), encoding="utf-8")

    pools_are(
        {"name": "tank", "fs_type": "btrfs", "mountpoint": str(main / "tank")},
        {"name": "away", "fs_type": "zfs", "mountpoint": str(main / "away"), "ejected": True},
        {"name": "locked", "fs_type": "zfs", "mountpoint": str(main / "locked")},
    )
    return SimpleNamespace(main=main, data=data, pools=pools, pools_are=pools_are)


def test_which_share_folders_are_on_a_pool_that_is_not_here(box):
    away = places_gone.away_test()
    assert not away(str(box.main / "tank" / "Films"))  # here
    assert not away(str(box.main / "tank" / "Missing"))  # the pool is here: its share stays
    assert away(str(box.main / "gone" / "Films"))  # erased: no longer in the record
    assert away(str(box.main / "away" / "Films"))  # exported
    assert not away(str(box.main / "locked" / "Films"))  # locked or not mounted yet: its shares stay
    assert not away(str(box.data / "x"))  # the data folder is never a pool's
    assert not away("/srv/elsewhere")  # outside the storage folder
    assert not away(str(box.main))


def test_nothing_is_left_out_when_it_cannot_be_told(box, monkeypatch):
    gone = str(box.main / "gone" / "Films")
    box.pools.write_text("{not json", encoding="utf-8")
    assert not places_gone.away_test()(gone)
    box.pools_are({"name": "x", "fs_type": "zfs", "mountpoint": ""})  # a pool without its folder
    assert not places_gone.away_test()(gone)
    box.pools.unlink()  # no pool ever made: whatever names a pool names a gone one
    assert places_gone.away_test()(gone) and places_gone._pool_folders() == []
    monkeypatch.setattr(system_disk, "applies", lambda: False)  # a host Kiboto does not manage
    assert not places_gone.away_test()(gone)


def test_the_samba_engine_leaves_out_shares_whose_pool_is_gone(box, tmp_path, monkeypatch):
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda s: None)
    monkeypatch.setattr(samba_engine, "access_lines", lambda share: ["   valid users = ana"])
    monkeypatch.setattr(samba_engine, "protected_veto_names", lambda *a, **_kw: [])
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    monkeypatch.setattr(samba_host, "active", lambda: False)
    engine = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    engine._shares = {
        "Films": SambaShareConfig(name="Films", path=str(box.main / "tank" / "Films")),
        "Old": SambaShareConfig(name="Old", path=str(box.main / "gone" / "Old")),
    }
    sections = samba_engine.conf_sections(engine.generate_and_save_conf())
    assert "Films" in sections and "Old" not in sections
    assert str(box.main / "gone") not in (tmp_path / "smb.conf").read_text()
    assert "Old" in engine._shares  # still in Kiboto's record
    (box.main / "gone" / "Old").mkdir(parents=True)  # the pool is back
    box.pools_are(
        {"name": "tank", "fs_type": "btrfs", "mountpoint": str(box.main / "tank")},
        {"name": "gone", "fs_type": "btrfs", "mountpoint": str(box.main / "gone")},
    )
    assert "Old" in samba_engine.conf_sections(engine.generate_and_save_conf())


def test_a_failed_look_at_the_pools_writes_every_share(monkeypatch):
    def broken():
        raise OSError("no")

    monkeypatch.setattr(places_gone, "away_test", broken)
    assert samba_engine._away_test()("/anything") is False


@pytest.fixture
def refreshed(monkeypatch):
    calls = []
    monkeypatch.setattr(samba_engine, "refresh_access", lambda **_kw: calls.append(1))
    monkeypatch.setattr(places_gone, "repair", lambda *a, **_kw: {})
    return calls


def _adapter():
    a = MagicMock()
    a.get_capabilities.return_value = SimpleNamespace(
        can_export_pools=True, can_import_pools=True, is_observer_mode=False
    )
    a.erase_pool.return_value = {"status": "erased"}
    a.export_pool.return_value = {"status": "exported"}
    a.import_pool.return_value = {"status": "imported"}
    return a


def test_erase_export_and_import_write_samba_again(refreshed, monkeypatch):
    a = _adapter()
    monkeypatch.setattr(storage_api, "_erase_guard", lambda *a_, **_kw: a)
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: a)
    from backend.services import moved_in

    monkeypatch.setattr(moved_in, "fit_if_pending", lambda *a_, **_kw: None)
    principal = SimpleNamespace(username="admin")
    assert storage_api.erase_storage_pool("tank", storage_api.PoolEraseRequest(), principal)["status"] == "erased"
    assert refreshed == [1]
    assert storage_api.export_storage_pool("tank")["status"] == "exported"
    assert refreshed == [1, 1]
    req = storage_api.StoragePoolImportRequest(pool_id="tank")
    assert storage_api.import_storage_pool(req)["status"] == "imported"
    assert refreshed == [1, 1, 1]
