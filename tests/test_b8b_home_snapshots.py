"""B8b: each person's private folder is snapshotted like a shared folder: one snapshot per folder
(each is its own subvolume or dataset), from one "homes" schedule set once; a whole folder is never
rolled back, and only someone who may open a folder restores out of its snapshot."""

import os

import pytest

from backend import places
from backend.services import snapshot_service as ss


class Pal:
    def __init__(self, homes):
        self.homes, self.made, self.deleted = homes, [], []
        self.snaps = []

    def create_snapshot(self, pool_id, share, name, readonly=True, **kw):
        self.made.append((share, name))
        self.snaps.append({"name": name})
        return {"status": "ok" if share != "homes.broken" else "error", "error": "is a folder"}

    def list_snapshots(self, pool_id):
        return list(self.snaps)

    def delete_snapshot(self, pool_id, name):
        self.deleted.append(name)

    def snapshot_pool_of(self, share):
        return "tank"


@pytest.fixture
def homes(tmp_path, monkeypatch):
    root = tmp_path / "tank" / "homes"
    for person in ("anna", "ben", ".recycle"):
        (root / person).mkdir(parents=True)
    monkeypatch.setattr(places, "recorded", lambda key: str(root) if key == "homes" else "")
    monkeypatch.setattr(ss, "_own_unit", lambda path: not path.endswith("plain"))
    return root


def test_each_person_gets_a_snapshot_of_their_own_folder(homes):
    pal = Pal(homes)
    out = ss.take("homes", {"keep": 24, "keep_daily": 30}, pal=pal)
    assert [s for s, _ in pal.made] == ["homes.anna", "homes.ben"]
    assert all(n.startswith(f"{s}{ss.AUTO_TAG}") for s, n in pal.made)
    assert out["ok"] and out["taken"] == ["anna", "ben"]


def test_old_snapshots_of_one_person_are_pruned_without_touching_anothers(homes):
    pal = Pal(homes)
    pal.snaps = [{"name": f"homes.anna{ss.AUTO_TAG}2026010{i}-0000"} for i in range(1, 6)] + [
        {"name": f"homes.annabel{ss.AUTO_TAG}20260101-0000"}
    ]
    ss.take_homes({"keep": 2, "keep_daily": 0}, pal=pal)
    assert all(n.startswith(f"homes.anna{ss.AUTO_TAG}") for n in pal.deleted) and len(pal.deleted) >= 3


def test_a_plain_folder_is_left_out_rather_than_failing_every_hour(homes):
    (homes / "plain").mkdir()
    (homes / "odd@name").mkdir()
    assert ss._homes(None) == ["anna", "ben"]


def test_names_of_private_folder_snapshots_are_not_share_names(monkeypatch):
    monkeypatch.setattr(ss, "availability", lambda pal=None: (True, ""))
    with pytest.raises(ValueError):
        ss.save_schedule("Homes.bob", "hourly", 24)


def test_the_schedule_is_set_once(homes, tmp_path, monkeypatch):
    from backend import config
    from backend.hardware.pal import system_disk

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(system_disk, "on_it", lambda path, rows=None: False)
    made = []
    monkeypatch.setattr(ss, "ensure_default", lambda share: made.append(share) or True)
    monkeypatch.setattr(ss, "list_schedules", lambda: [{"share": "homes"}] if made else [])
    assert ss.homes_snapshots() is True and made == ["homes"]
    assert ss.homes_snapshots() is False and made == ["homes"]  # removed later: it stays removed


def test_a_private_folder_is_never_rolled_back_whole():
    for name in (f"homes.anna{ss.AUTO_TAG}20260101-0000", f"homes{ss.AUTO_TAG}20260101-0000"):
        with pytest.raises(ValueError, match="restore its files"):
            ss.rollback(name, pal=Pal(None))


def test_a_persons_snapshot_lives_in_their_folder(homes):
    assert ss._live_root(f"homes.anna{ss.AUTO_TAG}x", Pal(homes), "tank") == str(homes / "anna")
    with pytest.raises(FileNotFoundError):
        ss._live_root(f"homes.zed{ss.AUTO_TAG}x", Pal(homes), "tank")
    with pytest.raises(ValueError):
        ss._live_root(f"homes...{ss.AUTO_TAG}x", Pal(homes), "tank")


def test_restoring_out_of_someones_folder_needs_access_to_it(homes, monkeypatch):
    from backend.services import path_access

    monkeypatch.setattr(ss, "_pal", lambda: Pal(homes))
    from fastapi import HTTPException

    def check(path, principal, write=False, **_kw):
        assert write  # a restore changes the folder: it needs write
        if principal != "anna":
            raise HTTPException(status_code=403, detail="You don't have access to this folder.")

    monkeypatch.setattr(path_access, "check_user_path_access", check)
    ss.may_restore_into(f"homes.anna{ss.AUTO_TAG}x", "notes/a.txt", "anna")
    with pytest.raises(PermissionError):
        ss.may_restore_into(f"homes.anna{ss.AUTO_TAG}x", "notes/a.txt", "operator")
    with pytest.raises(PermissionError):
        ss.may_restore_into(f"homes.anna{ss.AUTO_TAG}x", "../ben/b.txt", "anna")


def test_only_a_subvolume_or_a_dataset_counts_as_a_persons_own(tmp_path, monkeypatch):
    from backend.hardware.pal import generic_linux

    (tmp_path / "plain").mkdir()
    real_stat = os.stat
    monkeypatch.setattr(generic_linux, "zfs_dataset_at", lambda path, mounts="/proc/mounts": "")
    assert ss._own_unit(str(tmp_path / "plain")) is False
    assert ss._own_unit(str(tmp_path / "missing")) is False

    class St:
        st_ino, st_dev = 256, 1

    monkeypatch.setattr(os, "stat", lambda p: St() if str(p).endswith("plain") else real_stat(p))
    assert ss._own_unit(str(tmp_path / "plain")) is True  # a btrfs subvolume's root


def test_the_hourly_run_waits_while_the_private_folders_drives_sleep(homes, monkeypatch):
    from backend.hardware import power_state
    from backend.services import rag_standby

    pal = Pal(homes)
    pal.list_shares = lambda: []
    monkeypatch.setattr(rag_standby, "is_backing_disk_in_standby", lambda where, unknown=None: where == str(homes))
    assert ss.drives_asleep("homes", pal) is True and ss.drives_asleep("homes.anna", pal) is True
    assert ss.drives_asleep("photos", pal) is False
    assert power_state.CHECK is not None


def test_a_share_may_not_be_named_like_a_private_folder_snapshot():
    from backend.errors import SaidError
    from backend.services.samba_engine import SambaShareConfig, get_samba_engine

    for name in ("homes", "Homes.anna"):
        with pytest.raises(SaidError):
            get_samba_engine().add_or_update_share(SambaShareConfig(name=name, path="/tmp/x"))
