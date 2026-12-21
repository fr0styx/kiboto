"""Encrypted shared folders on ZFS, the web side (fzfs-1): made registered, locked and unlocked, and
what a locked one means for Samba, NFS, backups, syncs and replicas."""

import os

import pytest

from backend import config, encrypted_places
from backend.services import (
    backup_engine,
    folder_keyslots,
    folder_zfs,
    folder_zfs_shares,
    folder_zfs_state,
    nfs_engine,
    offsite_backup,
    replication_engine,
    samba_engine,
    two_way_sync,
)
from backend.services.encrypted_shares import EncryptedShareError
from backend.services.nfs_engine import NfsExportRule
from backend.services.samba_engine import SambaShareConfig
from tests.fzfs1_fake import FakeZfs

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def quick_keys(monkeypatch):
    monkeypatch.setattr(folder_keyslots, "ARGON2", {"t": 1, "m": 8, "p": 1})
    monkeypatch.setattr(folder_zfs_shares, "_wrong", {})


@pytest.fixture
def zfs(tmp_path, monkeypatch):
    pools = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    fake = FakeZfs(tmp_path / "mountinfo", "tank", pools / "tank")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", fake.mountinfo)
    monkeypatch.setattr(folder_zfs, "run", fake)
    monkeypatch.setattr(folder_zfs_state, "RECORD_FILE", str(tmp_path / "encrypted_shares_zfs.json"))
    served = []
    monkeypatch.setattr(folder_zfs_shares, "_serve_again", lambda path: served.append(path))
    fake.served = served
    return fake


def made(zfs, name="Vault", maker="sam"):
    return folder_zfs_shares.make("tank", name, PASSWORD, [maker])


def locked(path):
    return folder_zfs_state.locked(path)


# --- making one ---------------------------------------------------------------------------------


def test_a_new_folder_is_registered_before_it_is_made_and_opens_for_its_maker(zfs, monkeypatch):
    seen = {}
    real_create = folder_zfs.create

    def create(*a):
        seen["registered"] = encrypted_places.inside_encrypted(os.path.join(zfs.top, "Vault"), resolve=False)
        return real_create(*a)

    monkeypatch.setattr(folder_zfs, "create", create)
    done = made(zfs)
    path = os.path.join(zfs.top, "Vault")
    assert seen["registered"] is True  # nothing can index its first file
    assert done["path"] == path and done["recovery_key"]
    assert encrypted_places.places()[path]["engine"] == "zfs"
    assert encrypted_places.places()[path]["people"] == ["sam"]
    assert folder_zfs_shares.path_of("Vault") == path and folder_zfs_shares.path_of("Other") == ""


def test_a_folder_that_was_not_made_is_forgotten_again(zfs):
    zfs.fail_mount = True
    with pytest.raises(RuntimeError):
        made(zfs)
    path = os.path.join(zfs.top, "Vault")
    assert path not in folder_zfs_state.folders() and path not in encrypted_places.places()


def test_a_lost_door_keeps_the_folder_registered(zfs, monkeypatch):
    from backend import door

    def lost(*a):
        raise door.DoorLost("no answer")

    monkeypatch.setattr(folder_zfs, "create", lost)
    with pytest.raises(door.DoorLost):
        made(zfs)
    assert os.path.join(zfs.top, "Vault") in encrypted_places.places()


def test_only_a_zfs_pool_open_here_takes_one(zfs):
    assert folder_zfs_shares.pools() == [{"name": "tank", "path": zfs.top}]
    with pytest.raises(ValueError, match="ZFS pool"):
        folder_zfs_shares.make("data", "Vault", PASSWORD, ["sam"])
    with pytest.raises(ValueError):
        folder_zfs_shares.make("tank", "../x", PASSWORD, ["sam"])
    made(zfs)
    with pytest.raises(ValueError, match="already"):
        made(zfs)


def test_a_new_shared_folder_finds_its_zfs_pool(zfs, monkeypatch):
    from backend.hardware.pal import generic_linux

    assert folder_zfs_shares.pool_for(os.path.join(zfs.top, "Vault")) == "tank"
    monkeypatch.setattr(generic_linux, "fs_of", lambda path: "zfs")
    with pytest.raises(ValueError, match="pool's own folder"):
        folder_zfs_shares.pool_for(os.path.join(zfs.top, "deeper", "Vault"))
    monkeypatch.setattr(generic_linux, "fs_of", lambda path: "btrfs")
    assert folder_zfs_shares.pool_for("/mnt/data/Vault") == ""  # gocryptfs's then


def test_start_registers_the_record_again_with_its_people(zfs):
    path = made(zfs)["path"]
    encrypted_places.unregister(path)
    folder_zfs_shares.sync_places()
    assert encrypted_places.places()[path]["people"] == ["sam"]


# --- locked and open ----------------------------------------------------------------------------


def test_lock_and_unlock(zfs):
    path = made(zfs)["path"]
    assert locked(path) is False
    assert folder_zfs_shares.lock("Vault")["unlocked"] is False
    assert locked(path) and locked(os.path.join(path, "sub", "file"))
    assert not folder_zfs_state.folders()[path]["closing"]
    assert path in encrypted_places.places()  # a locked folder stays registered
    assert zfs.served == [path]
    with pytest.raises(EncryptedShareError) as e:
        folder_zfs_shares.unlock("Vault", "not it")
    assert e.value.key == "wrong_secret"
    assert folder_zfs_shares.unlock("Vault", PASSWORD)["unlocked"] is True
    assert locked(path) is False
    with pytest.raises(KeyError):
        folder_zfs_shares.unlock("Other", PASSWORD)


def test_a_folder_being_locked_is_shut_before_its_key_goes(zfs, monkeypatch):
    path = made(zfs)["path"]
    seen = []
    real_lock = folder_zfs.lock

    def lock(*a):
        seen.append(locked(path))  # Samba and NFS saw it shut already
        return real_lock(*a)

    monkeypatch.setattr(folder_zfs, "lock", lock)
    folder_zfs_shares.lock("Vault")
    assert seen == [True]


def test_a_folder_still_in_use_stays_open_and_served(zfs, monkeypatch):
    path = made(zfs)["path"]
    monkeypatch.setattr(folder_zfs_shares.time, "sleep", lambda s: None)
    zfs.busy = True
    with pytest.raises(EncryptedShareError) as e:
        folder_zfs_shares.lock("Vault")
    assert e.value.key == "busy"
    assert locked(path) is False and zfs.served == [path, path]
    assert sum(1 for c in zfs.calls if c[1:2] == ["unmount"]) == 2  # tried again once


def test_too_many_wrong_passwords_hold_it_shut(zfs, monkeypatch):
    made(zfs)
    folder_zfs_shares.lock("Vault")
    monkeypatch.setattr(folder_zfs_shares, "GUESS_LIMIT", 3)
    for _ in range(3):
        with pytest.raises(EncryptedShareError):
            folder_zfs_shares.unlock("Vault", "guess")
    with pytest.raises(EncryptedShareError, match="Too many") as e:
        folder_zfs_shares.unlock("Vault", PASSWORD)
    assert e.value.key == "rate_limited"


def test_password_and_recovery_key(zfs):
    made(zfs)
    assert folder_zfs_shares.change_password("Vault", PASSWORD, "another long password")["changed"] is True
    new = folder_zfs_shares.new_recovery("Vault", "another long password")["recovery_key"]
    folder_zfs_shares.lock("Vault")
    folder_zfs_shares.unlock("Vault", new)
    with pytest.raises(ValueError, match="12"):
        folder_zfs_shares.change_password("Vault", new, "short")


def test_the_share_list_says_locked_like_the_other_engine(zfs):
    made(zfs)
    state = {"engine": "zfs", "unlocked": True, "reason": "", "people": ["sam"], "nfs": True, "snapshots": True}
    assert folder_zfs_shares.states() == {"Vault": {**state, "recovery": True, "open_at_start": False}}
    folder_zfs_shares.lock("Vault")
    assert folder_zfs_shares.states()["Vault"]["unlocked"] is False


def test_a_shared_folder_is_deleted_only_while_locked_and_its_dataset_stays(zfs):
    path = made(zfs)["path"]
    with pytest.raises(ValueError, match="Lock"):
        folder_zfs_shares.refuse_while_open("Vault")
    folder_zfs_shares.lock("Vault")
    folder_zfs_shares.refuse_while_open("Vault")
    assert folder_zfs_shares.forget("Vault") is True and folder_zfs_shares.forget("Vault") is False
    assert path not in encrypted_places.places() and "tank/Vault" in zfs.ds
    assert not any(c[1:2] == ["destroy"] for c in zfs.calls)


# --- people -------------------------------------------------------------------------------------


def test_people_leave_with_their_accounts(zfs):
    path = made(zfs)["path"]
    folder_zfs_shares.make("tank", "Den", PASSWORD, ["sam", "Den"])
    den = os.path.join(zfs.top, "Den")
    assert folder_zfs_shares.forget_person("DEN") == [den]
    assert encrypted_places.places()[den]["people"] == ["sam"]
    folder_zfs_shares.forget_person("sam")
    assert encrypted_places.places()[path]["people"] == []  # nobody, never "everyone"
    assert folder_zfs_shares.states()["Vault"]["people"] == []


# --- Samba and NFS ------------------------------------------------------------------------------


def _samba(tmp_path, monkeypatch, shares):
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda share: None)
    monkeypatch.setattr(samba_engine, "access_lines", samba_engine.access_lines)
    engine = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    engine._shares = {s.name: s for s in shares}
    return engine


def _section(conf, name):
    part = conf.split(f"[{name}]", 1)[1]
    return part.split("\n[", 1)[0]


def test_samba_serves_a_locked_folder_to_nobody(zfs, tmp_path, monkeypatch):
    path = made(zfs)["path"]
    share = SambaShareConfig(name="Vault", path=path, valid_users="sam")
    engine = _samba(tmp_path, monkeypatch, [share])
    assert "available = no" not in _section(engine.generate_and_save_conf(), "Vault")
    folder_zfs_shares.lock("Vault")
    shut = _section(engine.generate_and_save_conf(), "Vault")
    assert "available = no" in shut and "valid users" not in shut and f"path = {path}" in shut


def test_samba_lets_in_only_the_folders_people_admins_too(zfs, tmp_path, monkeypatch):
    path = made(zfs)["path"]
    lines = ["   valid users = boss den sam", "   write list = boss den sam"]
    assert samba_engine.encrypted_people(path, lines) == ["   valid users = sam", "   write list = sam"]
    encrypted_places.set_people(path, ["sam", "boss"])
    assert samba_engine.encrypted_people(path, lines)[0] == "   valid users = boss sam"
    plain = os.path.join(zfs.top, "Plain")
    assert samba_engine.encrypted_people(plain, lines) == lines
    # the share's own lists name nobody who may use it: its people only, never everyone
    assert samba_engine.encrypted_people(path, ["   read list = den"]) == ["   valid users = boss sam"]
    encrypted_places.set_people(path, [])
    assert samba_engine.encrypted_people(path, ["   write list = sam"]) == ["   available = no"]
    # and in the written settings, a share with its own lists
    encrypted_places.set_people(path, ["sam"])
    engine = _samba(tmp_path, monkeypatch, [SambaShareConfig(name="Vault", path=path, valid_users="den boss sam")])
    section = _section(engine.generate_and_save_conf(), "Vault")
    assert "valid users = sam" in section and "boss" not in section and "den" not in section


def test_samba_and_nfs_never_fail_open_on_a_broken_record(monkeypatch):
    def broken():
        raise OSError("disk gone")

    monkeypatch.setattr(folder_zfs_state, "locked_test", broken)
    assert samba_engine._locked_test()("/x") is False and nfs_engine._locked_test()("/x") is False


def test_nfs_leaves_a_locked_folder_out(zfs, monkeypatch):
    path = made(zfs)["path"]
    plain = os.path.join(zfs.top, "Plain")
    os.makedirs(plain)
    engine = nfs_engine.NfsEngine.__new__(nfs_engine.NfsEngine)
    engine._exports = {
        "a": NfsExportRule(name="Vault", path=path, clients="192.0.2.0/24"),
        "b": NfsExportRule(name="Plain", path=plain, clients="192.0.2.0/24"),
    }
    assert path in engine.generate_exports_file_content()
    folder_zfs_shares.lock("Vault")
    text = engine.generate_exports_file_content()
    assert path + " " not in text and plain in text


# --- backups, syncs and replicas ----------------------------------------------------------------


def test_a_scheduled_upload_of_a_locked_folder_is_skipped(zfs, monkeypatch):
    path = made(zfs)["path"]
    monkeypatch.setattr(backup_engine, "_writes_frozen", lambda: False)

    class Platform:
        def get_pool_path(self, pool_id):
            return zfs.top

    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: Platform())
    job = {"kind": "files", "destination_type": "remote"}
    assert backup_engine._skip_reason(job, "tank", "Vault") == ""
    folder_zfs_shares.lock("Vault")
    assert "locked" in backup_engine._skip_reason(job, "tank", "Vault")
    assert backup_engine._skip_reason({**job, "destination_type": "local"}, "tank", "Vault") == ""  # snapshots go on
    assert backup_engine._skip_reason({"kind": "config"}, "tank", "Vault") == ""
    assert backup_engine._skip_reason(job, "tank", "Plain") == ""


def test_an_offsite_backup_leaves_a_locked_folder_out(zfs):
    path = made(zfs)["path"]
    plain = os.path.join(zfs.top, "Plain")
    assert offsite_backup._without_locked([path, plain]) == ([path, plain], [])
    folder_zfs_shares.lock("Vault")
    assert offsite_backup._without_locked([path, plain]) == ([plain], [path])


def test_a_two_way_sync_waits_for_a_locked_folder(zfs, monkeypatch):
    path = made(zfs)["path"]
    folder_zfs_shares.lock("Vault")
    assert "locked" in (two_way_sync._blocked({"local": os.path.join(path, "docs")}) or "")


def test_a_replica_of_an_encrypted_folder_gets_its_key_box(monkeypatch):
    box = '{"token":"kiboto-folderbox"}'
    ran = []

    def run(cmd, timeout=600):
        assert cmd[:2] == ["zfs", "get"] and cmd[-1] == "tank/Vault"
        return f"{box}\nfz-1\n"

    class Side:
        def run(self, cmd):
            ran.append(cmd)

    monkeypatch.setattr(replication_engine, "_run", run)
    engine = replication_engine._Zfs.__new__(replication_engine._Zfs)
    engine.src, engine.tgt, engine.side = "tank/Vault", "backup/Vault", Side()
    engine.carry_box()
    assert ran == [["zfs", "set", f"{folder_zfs.BOX_PROP}={box}", f"{folder_zfs.ID_PROP}=fz-1", "backup/Vault"]]
    ran.clear()
    monkeypatch.setattr(replication_engine, "_run", lambda cmd, timeout=600: "-\n-\n")
    engine.carry_box()
    assert not any(c[:2] == ["zfs", "set"] for c in ran)  # not an encrypted shared folder


def test_a_replica_of_an_encrypted_dataset_is_sent_raw():
    """The existing rule (B12b) that keeps a copy of an encrypted folder encrypted."""
    import inspect

    src = inspect.getsource(replication_engine._Zfs)
    assert '"-w"' in src and "self.raw" in src


def test_rclone_serves_and_syncs_leave_the_encrypted_folders_out(zfs, monkeypatch):
    from backend import fsutil

    path = made(zfs)["path"]
    flags = fsutil.protected_rclone_excludes(zfs.top, encrypted_places.roots())
    assert "/Vault/**" in flags and "/Vault" in flags
    assert "/Vault/**" not in fsutil.protected_rclone_excludes(zfs.top)
    assert "/Vault/**" in two_way_sync._exclude_flags({"local": zfs.top})
    assert "/Vault/**" not in two_way_sync._exclude_flags({"local": path})  # the folder itself: its own choice
