"""At a fresh Kiboto OS install's first start the host door built smb.conf, which made the ransomware
guard, which saved its state: /var/lib/kiboto/ransomware_guard.json became root's, the web process
could no longer read it, and every settings copy (on the pools and off-site) failed with Errno 13.
Reading the guard's state in the door writes nothing now; what the door writes in the data folder
is the web user's; a root-owned file there is given back at the door's start; and the settings copy
names a file it could not read."""

import json
import os
import zipfile

import pytest

from backend import door, fsutil
from backend.services import backup_engine, host_door, web_user
from backend.services import ransomware_guard as rg
from tests.fd_names import fd_name

WEB_UID, WEB_GID = 4321, 4322  # made-up numbers: the test never looks up a real user


@pytest.fixture
def in_door(monkeypatch):
    monkeypatch.setenv(door.IN_DOOR, "1")


@pytest.fixture
def chowns(monkeypatch):
    """os.chown and os.fchown recorded, never run (the tests also pass as root, and as a user)."""
    seen = []
    monkeypatch.setattr(os, "chown", lambda path, uid, gid, **_kw: seen.append((os.path.basename(path), uid, gid)))
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: seen.append((os.path.basename(fd_name(fd)), uid, gid)))
    return seen


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(web_user, "_web_uid", lambda: WEB_UID)
    monkeypatch.setattr(web_user, "_web_gid", lambda: WEB_GID)
    monkeypatch.setattr(web_user, "is_on", lambda *a, **_kw: True)


# --- (a) reading the guard's state in the door writes nothing ----------------------------------------
def test_the_guards_first_load_in_the_door_writes_nothing(tmp_path, in_door, monkeypatch):
    monkeypatch.setattr(rg, "_fresh_install", lambda: True)
    state = tmp_path / "ransomware_guard.json"
    guard = rg.RansomwareGuard(state_file=str(state))
    assert guard.state["canaries"] is True and not state.exists()


def test_the_guards_first_load_in_the_web_process_writes_its_choice(tmp_path, monkeypatch):
    monkeypatch.delenv(door.IN_DOOR, raising=False)
    monkeypatch.setattr(rg, "_fresh_install", lambda: True)
    state = tmp_path / "ransomware_guard.json"
    rg.RansomwareGuard(state_file=str(state))
    assert json.loads(state.read_text())["canaries"] is True


def test_the_door_builds_smb_conf_from_the_guards_file_without_writing_it(tmp_path, in_door, monkeypatch, paths):
    from backend.services import ip_block, samba_engine

    monkeypatch.setattr(ip_block, "STORE", str(tmp_path / "ip_blocks.json"))
    ip_block._reset_for_tests()
    state = tmp_path / "ransomware_guard.json"
    monkeypatch.setattr(rg, "STATE_FILE", str(state))
    monkeypatch.setattr(rg, "_GUARD", None)
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    eng = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    eng._shares = {"docs": samba_engine.SambaShareConfig(name="docs", path=paths["pool"])}
    assert "read only = no" in eng.generate_and_save_conf()
    assert not state.exists() and rg._GUARD is None  # no guard made, nothing saved
    state.write_text(json.dumps({"frozen": True}))  # the web process's guard froze writes since
    assert "read only = yes" in eng.generate_and_save_conf()
    assert rg.writes_frozen() is True and rg._GUARD is None
    ip_block._reset_for_tests()


# --- (b) what the door writes in the data folder is the web user's -------------------------------------
def test_a_file_the_door_writes_in_the_data_folder_is_the_web_users(tmp_path, web, chowns, monkeypatch):
    data = tmp_path / "data"
    (data / "samba" / "private").mkdir(parents=True)
    monkeypatch.setattr("backend.config.DATA_DIR", str(data))
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", None)
    assert host_door.data_files_to_web_user() is True
    assert fsutil.NEW_FILE_OWNER is web_user.data_file_owner
    fsutil.atomic_write_json(str(data / "ransomware_guard.json"), {"frozen": False})
    fsutil.atomic_write_text(str(data / "samba" / "smb.conf"), "[global]\n")
    assert [(uid, gid) for _n, uid, gid in chowns] == [(WEB_UID, WEB_GID)] * 2
    assert all(name.startswith(".tmp-") for name, _u, _g in chowns)  # the new file, before it takes the name
    chowns.clear()
    for roots in (data / "door-audit.log", data / "samba" / "private" / "secrets.json", tmp_path / "etc.json"):
        fsutil.atomic_write_json(str(roots), {})  # root's own, and outside the data folder
    assert chowns == []
    assert json.loads((data / "ransomware_guard.json").read_text()) == {"frozen": False}


def test_off_step_nine_the_door_writes_as_before(monkeypatch):
    monkeypatch.setattr(web_user, "is_on", lambda *a, **_kw: False)
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", None)
    assert host_door.data_files_to_web_user() is False and fsutil.NEW_FILE_OWNER is None


def test_without_a_web_user_nothing_is_handed_over(tmp_path, monkeypatch):
    monkeypatch.setattr(web_user, "_web_uid", lambda: None)
    assert web_user.data_file_owner(str(tmp_path / "x.json"), str(tmp_path)) is None


def test_a_file_that_cannot_be_handed_over_is_still_written(tmp_path, monkeypatch, caplog):
    def refuse(*_a, **_kw):
        raise PermissionError("not root")

    monkeypatch.setattr(os, "fchown", refuse)
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", lambda path: (WEB_UID, WEB_GID))
    fsutil.atomic_write_json(str(tmp_path / "a.json"), {"a": 1})
    assert json.loads((tmp_path / "a.json").read_text()) == {"a": 1} and "stays its writer's" in caplog.text


def test_a_link_put_in_the_new_files_place_changes_nobody_elses_file(tmp_path, monkeypatch):
    """The data folder's owner may swap any name in it at any moment: the owner and the rights change on the open
    file only."""
    other = tmp_path / "other"
    other.write_text("not Kiboto's")
    before, given, by_name = other.stat().st_mode, [], []
    monkeypatch.setattr(os, "chown", lambda p, *_a, **_kw: by_name.append(p))
    monkeypatch.setattr(os, "fchown", lambda fd, *_a: given.append(os.fstat(fd).st_ino))
    real_chmod = os.chmod
    monkeypatch.setattr(os, "chmod", lambda p, *a, **kw: (by_name.append(p), real_chmod(p, *a, **kw)))

    def owner(_path):
        for new in (tmp_path / "data").glob(".tmp-*"):
            new.unlink()
            new.symlink_to(other)
        return WEB_UID, WEB_GID

    (tmp_path / "data").mkdir()
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", owner)
    fsutil.atomic_write_text(str(tmp_path / "data" / "a.conf"), "x", mode=0o644)
    fsutil.atomic_write_json(str(tmp_path / "data" / "b.json"), {})
    assert by_name == [] and len(given) == 2 and other.lstat().st_ino not in given
    assert other.stat().st_mode == before and other.read_text() == "not Kiboto's"


# --- (c) a root-owned file in the data folder goes back to the web user at the door's start ----------
def _owned_by_root(monkeypatch, names, web_owned=()):
    """os.fstat answers root for the files named (by their real path) and the web user for web_owned,
    whoever really made them (CI runs the suite as root, so every file it writes is root's)."""
    real_fstat = os.fstat
    inodes = {os.stat(n).st_ino for n in names}
    web_inodes = {os.stat(n).st_ino for n in web_owned}

    def fstat(fd):
        st = real_fstat(fd)
        if st.st_ino in inodes:
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, 0, 0, *st[6:10]))
        if st.st_ino in web_inodes:
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, WEB_UID, WEB_GID, *st[6:10]))
        return st

    monkeypatch.setattr(os, "fstat", fstat)


def test_a_root_owned_guard_file_goes_back_to_the_web_user(tmp_path, web, chowns, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    guard, log, mine = data / "ransomware_guard.json", data / "door-audit.log", data / "users.db"
    for f in (guard, log, mine):
        f.write_text("{}")
    _owned_by_root(monkeypatch, [guard, log], web_owned=[mine])
    top = os.open(str(data), os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert web_user._data_files_to_web(top) == ["ransomware_guard.json"]
    finally:
        os.close(top)
    assert [(uid, gid) for _fd, uid, gid in chowns] == [(WEB_UID, WEB_GID)]


def test_the_repair_never_follows_a_link_or_a_second_name(tmp_path, web, chowns, monkeypatch):
    data, outside = tmp_path / "data", tmp_path / "shadow"
    data.mkdir()
    outside.write_text("root's")
    os.symlink(outside, data / "ransomware_guard.json")  # what a taken-over web process could plant
    os.link(outside, data / "hard.json")
    (data / "folder").mkdir()
    _owned_by_root(monkeypatch, [outside, data / "folder"])
    top = os.open(str(data), os.O_RDONLY | os.O_DIRECTORY)
    try:
        assert web_user._data_files_to_web(top) == []
    finally:
        os.close(top)
    assert chowns == []


def test_the_repair_runs_at_the_doors_start(tmp_path, web, chowns, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "ransomware_guard.json").write_text("{}")
    _owned_by_root(monkeypatch, [data / "ransomware_guard.json"])
    assert "ransomware_guard.json" in web_user.keep_roots_own(str(data))
    monkeypatch.setattr(web_user, "is_on", lambda *a, **_kw: False)  # Kiboto runs as root: nothing moves
    chowns.clear()
    assert web_user.keep_roots_own(str(data)) == [] and chowns == []


# --- (d) the settings copy names the file it could not read --------------------------------------------
def test_the_settings_copy_names_a_file_it_could_not_read(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "settings.json").write_text("{}")
    (data / "ransomware_guard.json").write_text("{}")
    monkeypatch.setattr(backup_engine, "DATA_DIR", str(data))
    monkeypatch.setattr(backup_engine, "_seal_rclone", lambda: False)
    monkeypatch.setattr("backend.services.machine_settings.record", lambda: None)
    real_write = zipfile.ZipFile.write

    def write(self, filename, arcname=None, *a, **kw):
        if str(filename).endswith("ransomware_guard.json"):
            raise PermissionError(13, "Permission denied", str(filename))
        return real_write(self, filename, arcname, *a, **kw)

    monkeypatch.setattr(zipfile.ZipFile, "write", write)
    with pytest.raises(OSError) as err:
        backup_engine.generate_backup_zip_stream(passphrase="pass-phrase-1")
    assert isinstance(err.value, backup_engine.UnreadableSetting) and err.value.errno == 13
    assert "ransomware_guard.json" in str(err.value) and "Permission denied" in str(err.value)
