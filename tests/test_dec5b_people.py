"""A removed person leaves nothing a new person of the same name could use (STORAGE-1, FM-13), and
cloud sign-ins and Immich keys are kept sealed with the data key (FM-13, FM-25b)."""

import configparser
import os
import zipfile
from pathlib import Path

import pytest

from backend import config, secret_box
from backend.services import backup_engine, homes_versions, icloud_photos, rclone_conf, user_spaces
from backend.services import immich_photos as im


class FakePal:
    """Snapshots as a btrfs pool lists them: folders in <pool>/@snapshots, or ZFS ones by dataset."""

    def __init__(self, snaps_dir, zfs=()):
        self.snaps_dir, self.zfs, self.deleted = snaps_dir, list(zfs), []

    def list_pools(self):
        return []

    def list_snapshots(self, pool_id):
        found = [
            {"name": n, "path": os.path.join(self.snaps_dir, n), "pool_id": "default"}
            for n in sorted(os.listdir(self.snaps_dir))
        ]
        return found + [dict(z) for z in self.zfs]

    def delete_snapshot(self, pool_id, name, **_kw):
        if name.endswith("locked"):
            return {"status": "error", "message": "locked"}
        os.rmdir(os.path.join(self.snaps_dir, name))
        self.deleted.append(name)
        return {"status": "deleted"}


@pytest.fixture
def homes(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "pool"))
    monkeypatch.setattr(user_spaces.fs_quota, "mount_for", lambda path, mounts=None: None)
    monkeypatch.setattr(user_spaces, "_through_door", lambda: False)
    monkeypatch.setattr(user_spaces, "_btrfs", lambda args: False)
    snaps = tmp_path / "pool" / "@snapshots"
    snaps.mkdir(parents=True)
    for name in ("homes.sam@auto-20261201-1000", "homes.sam@auto-20261202-1000", "homes.samuel@auto-20261202-1000"):
        (snaps / name).mkdir()
    pal = FakePal(str(snaps))
    monkeypatch.setattr(homes_versions, "_pal", lambda: pal)
    home = os.path.join(user_spaces.homes_root(), "sam")
    os.makedirs(home)
    return pal, snaps, home


def test_deleted_or_given_files_take_their_snapshots_with_them(homes):
    pal, snaps, home = homes
    done = user_spaces.retire_home("sam", "delete", home=home)
    assert done == {"files": "deleted", "snapshots": 2}
    assert sorted(os.listdir(snaps)) == ["homes.samuel@auto-20261202-1000"]  # another person's stay
    assert homes_versions.person_snapshots("sam") == []


def test_kept_files_keep_their_snapshots_under_the_new_name(homes):
    _pal, snaps, home = homes
    done = user_spaces.retire_home("sam", "keep", home=home)
    new = os.path.basename(done["where"])
    assert new.startswith("sam-former-") and done["snapshots"] == 2
    assert sorted(os.listdir(snaps)) == [
        f"homes.{new}@auto-20261201-1000",
        f"homes.{new}@auto-20261202-1000",
        "homes.samuel@auto-20261202-1000",
    ]


def test_a_locked_snapshot_stays_and_no_folder_still_clears_the_name(homes):
    pal, snaps, home = homes
    os.rmdir(home)
    (snaps / "homes.sam@auto-locked").mkdir()
    done = user_spaces.retire_home("sam", "give", give_to="ann", home=home)
    assert done == {"files": "none", "snapshots": 2}
    assert "homes.sam@auto-locked" in os.listdir(snaps)
    assert homes_versions.drop_person_snapshots("nobody") == 0
    assert homes_versions.person_snapshots("a/b") == [] and homes_versions.rename_person_snapshots("sam", "sam") == 0


def test_zfs_snapshots_are_renamed_with_kiboto_s_own_name(homes):
    pal, snaps, _home = homes
    for name in os.listdir(snaps):
        os.rmdir(snaps / name)
    pal.zfs = [
        {"name": "homes.sam@auto-20261201-1000", "zfs": "tank/homes/sam-former-x@homes.sam-auto-20261201-1000"},
        {"name": "homes.sam@auto-20261202-1000", "zfs": "tank/homes/sam-former-x@homes.sam-auto-20261202-1000"},
    ]
    calls = []
    assert (
        homes_versions.rename_person_snapshots("sam", "sam-former-x", run=lambda c: calls.append(c) or c[1] != "set")
        == 0
    )
    assert calls[0] == [
        "zfs",
        "rename",
        pal.zfs[0]["zfs"],
        "tank/homes/sam-former-x@homes.sam-former-x-auto-20261201-1000",
    ]
    calls.clear()
    assert homes_versions.rename_person_snapshots("sam", "sam-former-x", run=lambda c: calls.append(c) or True) == 2
    assert calls[1][:3] == ["zfs", "set", "org.kiboto:name=homes.sam-former-x@auto-20261201-1000"]


def test_snapshots_that_cant_be_listed_are_left_and_said(homes, monkeypatch):
    pal, _snaps, _home = homes

    def broken(pool_id):
        raise OSError("no pool")

    monkeypatch.setattr(pal, "list_snapshots", broken)
    assert homes_versions.person_snapshots("sam") == []
    assert user_spaces.retire_home("sam", "delete", home=os.path.join(user_spaces.homes_root(), "sam")) == {
        "files": "deleted"
    }


# --- Immich and iCloud (FM-13) -------------------------------------------------------------------------


@pytest.fixture
def photos(monkeypatch, tmp_path):
    monkeypatch.setattr(im, "CONFIG_FILE", str(tmp_path / "immich.json"))
    monkeypatch.setattr(icloud_photos, "ROOT", str(tmp_path / "icloud"))
    monkeypatch.setattr(icloud_photos, "_pending", {})
    monkeypatch.setattr(im, "_get", lambda base, key, path: {"name": "Sam"})
    im.set_url("http://192.0.2.10:2283")
    return tmp_path


def test_an_immich_key_is_kept_sealed_and_still_used(photos, monkeypatch):
    im.connect("sam", "key-for-sam-0123456789abcdef")
    stored = im._cfg()["keys"]["sam"]
    assert secret_box.is_sealed(stored) and "key-for-sam" not in Path(im.CONFIG_FILE).read_text()
    assert im._key_of(im._cfg(), "sam") == "key-for-sam-0123456789abcdef" and im.status("sam")["connected"]
    c = im._cfg()
    c["keys"]["old"] = "plain-key-from-before-0123"
    c["keys"]["broken"] = "enc2:AAAA"
    im._save(c)
    assert im.seal_stored() == 1 and im.seal_stored() == 0
    assert im._key_of(im._cfg(), "old") == "plain-key-from-before-0123"
    assert im._key_of(im._cfg(), "broken") == "" and im._key_of(im._cfg(), "nobody") == ""
    os.remove(im.CONFIG_FILE)
    assert im.seal_stored() == 0


def test_a_removed_person_s_photo_sign_ins_go(photos, client, auth_headers):
    from backend.api import auth as auth_api

    im.connect("gone_sam", "key-for-sam-0123456789abcdef")
    im.set_phone_done("gone_sam", True)
    session = icloud_photos._home("gone_sam")
    open(os.path.join(session, "session", "cookies"), "w").close()
    icloud_photos._pending["gone_sam"] = object()
    auth_api._forget_photo_sign_ins("gone_sam")
    assert not im.status("gone_sam")["connected"] and not im.phone_done("gone_sam")
    assert not os.path.exists(session) and "gone_sam" not in icloud_photos._pending
    assert im.forget_person("gone_sam") is False and icloud_photos.forget_person("gone_sam") is False


def test_a_failed_forget_never_stops_the_removal(photos, monkeypatch):
    from backend.api import auth as auth_api

    def broken(username):
        raise OSError("read-only")

    monkeypatch.setattr(icloud_photos, "forget_person", broken)
    auth_api._forget_photo_sign_ins("sam")  # logged, not raised


def test_the_icloud_session_stays_out_of_a_settings_backup(tmp_path, monkeypatch):
    data = tmp_path / "data"
    person = data / "icloud" / "0123456789abcdef"
    (person / "session").mkdir(parents=True)
    (person / "session" / "cookies").write_text("apple")
    (person / "account.json").write_text("{}")
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    with zipfile.ZipFile(backup_engine.generate_backup_zip_stream(), "r") as z:
        names = set(z.namelist())
    assert "icloud/0123456789abcdef/account.json" in names
    assert not [n for n in names if "/session/" in n]


# --- rclone's settings (FM-25b) --------------------------------------------------------------------------


def _conf(path, token="tok-123"):
    cfg = configparser.RawConfigParser()
    cfg["drive"] = {"type": "drive", "token": token}
    rclone_conf.write(str(path), cfg)


def test_rclone_settings_get_a_sealed_copy_and_a_missing_plain_file_comes_back(tmp_path):
    conf = tmp_path / "rclone" / "rclone.conf"
    _conf(conf)
    sealed = Path(str(conf) + rclone_conf.SEALED).read_text()
    assert secret_box.is_sealed(sealed) and "tok-123" not in sealed
    assert oct(os.stat(str(conf) + rclone_conf.SEALED).st_mode & 0o777) == "0o600"
    os.remove(conf)
    assert rclone_conf.read(str(conf))["drive"]["token"] == "tok-123"
    assert conf.read_text().count("tok-123") == 1  # made again for rclone
    os.remove(conf)
    os.remove(str(conf) + rclone_conf.SEALED)
    assert rclone_conf.read(str(conf)).sections() == []


def test_a_sealed_copy_that_cant_be_opened_is_never_written_over_empty(tmp_path):
    conf = tmp_path / "rclone.conf"
    (tmp_path / "rclone.conf.sealed").write_text("enc2:AAAA")
    with pytest.raises(rclone_conf.ConfError):
        rclone_conf.read(str(conf))
    assert rclone_conf.opened(str(tmp_path / "other.conf")) is None
    (tmp_path / "bad.conf.sealed").write_text(secret_box.seal("not [ an ini"))
    with pytest.raises(rclone_conf.ConfError):
        rclone_conf.read(str(tmp_path / "bad.conf"))


def test_settle_seals_a_renewed_sign_in_and_opens_a_restored_copy(tmp_path):
    root = tmp_path / "rclone"
    conf, person = root / "rclone.conf", root / "people" / "u1.conf"
    _conf(conf)
    person.parent.mkdir()
    person.write_text("[box]\ntype = box\ntoken = before\n")  # saved before sealing
    assert rclone_conf.settle(str(root)) == {"opened": 0, "sealed": 1}
    conf.write_text("[drive]\ntype = drive\ntoken = renewed\n")  # rclone renewed it
    os.utime(conf, ns=(os.stat(conf).st_mtime_ns + 10**9,) * 2)
    assert rclone_conf.settle(str(root)) == {"opened": 0, "sealed": 1}
    assert rclone_conf.opened(str(conf)).count("renewed") == 1
    assert rclone_conf.plain_with_sealed(str(conf)) and not rclone_conf.plain_with_sealed(str(root / "x.conf"))
    # a restore brings back an older sealed copy, newer on disk than the plain file
    (root / "rclone.conf.sealed").write_text(secret_box.seal("[drive]\ntype = drive\ntoken = restored\n"))
    os.utime(str(conf) + ".sealed", ns=(os.stat(conf).st_mtime_ns + 10**9,) * 2)
    (root / "people" / "gone.conf.sealed").write_text("enc2:AAAA")  # another install's: left
    assert rclone_conf.settle(str(root)) == {"opened": 1, "sealed": 0}
    assert "restored" in conf.read_text()
    assert rclone_conf.reseal(str(root)) == 2


def test_a_backup_carries_the_sealed_copy_and_a_restore_opens_it(tmp_path, monkeypatch):
    data = tmp_path / "data"
    _conf(data / "rclone" / "rclone.conf", token="secret-token")
    (data / "rclone" / "people").mkdir()
    (data / "rclone" / "people" / "u1.conf").write_text("[box]\ntype = box\ntoken = plain-before\n")
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    with zipfile.ZipFile(backup_engine.generate_backup_zip_stream(), "r") as z:
        names = set(z.namelist())
        body = b"".join(z.read(n) for n in names if n.startswith("rclone/"))
    assert {"rclone/rclone.conf.sealed", "rclone/people/u1.conf.sealed"} <= names
    assert "rclone/rclone.conf" not in names and b"secret-token" not in body and b"plain-before" not in body
    os.remove(data / "rclone" / "rclone.conf")
    backup_engine._settle_rclone(["rclone/rclone.conf.sealed"], str(data))
    assert "secret-token" in (data / "rclone" / "rclone.conf").read_text()
    backup_engine._settle_rclone(["settings.json"], str(data))  # nothing of rclone's: nothing to do


def test_a_backup_falls_back_to_the_plain_files_when_sealing_fails(tmp_path, monkeypatch):
    def broken(root):
        raise OSError("read-only")

    monkeypatch.setattr(rclone_conf, "settle", broken)
    assert backup_engine._seal_rclone() is False
    backup_engine._settle_rclone(["rclone/rclone.conf.sealed"], str(tmp_path))  # logged, not raised


# --- what a removed person leaves behind ------------------------------------------------------------------


@pytest.fixture
def clouds(monkeypatch, tmp_path):
    from backend.services import remote_meta

    root = tmp_path / "rclone"
    (root / "people").mkdir(parents=True)
    monkeypatch.setattr(config, "RCLONE_CONFIG_FILE", str(root / "rclone.conf"))
    monkeypatch.setattr(config, "RCLONE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(remote_meta, "meta_file", lambda: str(tmp_path / "remotes.json"))
    return root


def test_a_removed_person_s_cloud_settings_dont_come_back_at_the_next_start(clouds):
    from backend.services import remote_meta

    uid = "0f6d2c1e-1111-2222-3333-444455556666"
    conf = clouds / "people" / f"{uid}.conf"
    _conf(conf)
    (clouds / "people" / f"{uid}.conf.lock").write_text("")
    assert os.path.exists(str(conf) + rclone_conf.SEALED)
    remote_meta.forget_person("sam", uid)
    rclone_conf.settle(str(clouds))  # what a restart does
    assert sorted(os.listdir(clouds / "people")) == []


def test_files_named_by_username_take_their_sealed_copy_along(clouds):
    from backend.services import remote_meta

    folder = str(clouds / "people")
    _conf(clouds / "people" / "sam.conf")
    _conf(clouds / "people" / "gone.conf")
    remote_meta._move_or_drop(folder, "sam", "0f6d2c1e-1111-2222-3333-444455556666")
    remote_meta._move_or_drop(folder, "gone", "")
    assert sorted(os.listdir(folder)) == [
        "0f6d2c1e-1111-2222-3333-444455556666.conf",
        "0f6d2c1e-1111-2222-3333-444455556666.conf.sealed",
    ]


def test_a_removed_person_s_entries_leave_the_settings_files(tmp_path, monkeypatch):
    from backend.api import auth as auth_api
    from backend.services import content_search, smb_accounts
    from backend.services import rag_engine as rag_mod

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    home = str(tmp_path / "homes" / "sam")
    first = smb_accounts.uid_of("sam")
    smb_accounts.uid_of("alex")
    user_spaces._record(home, {"enforced": True, "quota_bytes": 5})
    user_spaces._record("/elsewhere", {"enforced": False, "quota_bytes": 0})

    class Rag:
        cfg = {"watched_paths": [home, home + "/Docs", "/srv/media"], "excluded_paths": [home + "/tmp"]}
        dropped: list[str] = []

        def get_config(self):
            return dict(self.cfg)

        def update_config(self, changes):
            self.cfg.update(changes)

        def remove_deferred_path(self, path):
            self.dropped.append(path)

    rag = Rag()
    monkeypatch.setattr(rag_mod, "get_rag_engine", lambda: rag)
    auth_api._forget_settings("Sam", home)
    assert user_spaces.enforcement(home) is None and user_spaces.enforcement("/elsewhere") is not None
    assert rag.cfg == {"watched_paths": ["/srv/media"], "excluded_paths": []} and rag.dropped == [home]
    assert smb_accounts.forget("sam") is False and smb_accounts.uid_of("alex") == first + 1
    assert smb_accounts.uid_of("sam") == first + 2  # a new person of that name: a new number
    assert user_spaces.forget_enforcement(home) is False and content_search.forget_home("/") == 0


def test_a_setting_that_cant_be_cleared_never_stops_the_removal(tmp_path, monkeypatch):
    from backend.api import auth as auth_api
    from backend.services import smb_accounts

    def broken(username):
        raise OSError("read-only")

    monkeypatch.setattr(smb_accounts, "forget", broken)
    auth_api._forget_settings("sam", "")  # logged, not raised
