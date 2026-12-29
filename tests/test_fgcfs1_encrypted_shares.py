"""Shared folders encrypted as a whole with gocryptfs (fgcfs-1): checks, the engine with a stand-in for
gocryptfs and the mounts, and the guards that keep Samba, NFS, snapshots, backups, syncs and restores
away from a locked folder's empty place. A real gocryptfs run is at the end, where gocryptfs and FUSE
exist (never on the Mac)."""

from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import config, encrypted_places
from backend.services import encrypted_share_state as st
from backend.services import encrypted_shares as es
from backend.services import folder_keyslots as fk

KEYHEX = "0123abcd" * 8
PASSWORD = "correct horse battery staple"


class Fake:
    """gocryptfs, gocryptfs-xray, umount and chattr as stand-ins; the mounts in a mountinfo file."""

    def __init__(self, mountinfo: Path):
        self.mountinfo = mountinfo
        self.mountinfo.write_text("")
        self.busy = False
        self.keys: dict[str, str] = {}
        self.calls: list[tuple[str, list[str]]] = []

    def _mounts(self) -> list[str]:
        return [ln for ln in self.mountinfo.read_text().splitlines() if ln]

    def mount(self, plain: str, cipher: str = "/x") -> None:
        esc = plain.replace(" ", "\\040")
        with self.mountinfo.open("a") as f:
            f.write(f"36 35 0:50 / {esc} rw,nosuid - fuse.gocryptfs {cipher} rw\n")

    def unmount(self, plain: str) -> None:
        esc = plain.replace(" ", "\\040")
        self.mountinfo.write_text("".join(ln + "\n" for ln in self._mounts() if f" {esc} " not in ln))

    def gocryptfs(self, args, feed, tool="gocryptfs"):
        self.calls.append((tool, list(args)))
        if tool == "gocryptfs-xray":
            return 0, KEYHEX
        if "-init" in args:
            data = args[-1]
            Path(data, "gocryptfs.conf").write_text("{}")
            Path(data, "gocryptfs.diriv").write_bytes(b"0" * 16)
            return 0, ""
        cipher, plain = args[-2], args[-1]
        assert "-masterkey=stdin" in args and feed not in args  # the key only on stdin
        self.keys[plain] = feed
        self.mount(plain, cipher)
        return 0, ""

    def host_run(self, cmd, timeout=20):
        self.calls.append((cmd[0], list(cmd)))
        if cmd[0] == "umount":
            if self.busy and "-l" not in cmd:
                return 32, "target is busy"
            self.unmount(cmd[-1])
        return 0, ""


@pytest.fixture
def pool(tmp_path, monkeypatch):
    top = Path(os.path.realpath(config.POOL_PATH)) / f"fgcfs-{uuid.uuid4().hex[:8]}"
    top.mkdir(parents=True)
    monkeypatch.setattr(st, "RECORD_FILE", str(tmp_path / "encrypted_shares.json"))
    monkeypatch.setattr(st, "MOUNTINFO", str(tmp_path / "mountinfo"))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})  # fast stand-in settings for tests
    fake = Fake(tmp_path / "mountinfo")
    monkeypatch.setattr(es, "_gocryptfs", fake.gocryptfs)
    monkeypatch.setattr("backend.services.host_basics.run", fake.host_run)
    served: list[bool] = []
    monkeypatch.setattr(es, "_serve", lambda close_sessions=False: served.append(close_sessions))
    monkeypatch.setattr(es, "_through_door", lambda: False)
    monkeypatch.setattr(es, "protect", lambda path: True)

    def make_share_folder(path, quota_bytes=0):
        os.makedirs(path, exist_ok=True)
        return {"made": "folder", "quota": None}

    from backend.hardware import pal_storage

    monkeypatch.setattr(
        pal_storage, "get_storage_platform", lambda: SimpleNamespace(make_share_folder=make_share_folder)
    )
    fake.top, fake.served = top, served
    yield fake
    shutil.rmtree(top, ignore_errors=True)


def _made(fake, name="Secret"):
    path = str(fake.top / name)
    es.prepare(name, path, ["sam"])
    os.makedirs(path)  # what the storage adapter makes for a new shared folder
    return path, es.create(name, PASSWORD)


# --- where things are, and what the kernel says -----------------------------------------------------
def test_places_beside_the_shared_folder():
    assert st.cipher_root("/mnt/p/@shares/Secret/") == "/mnt/p/@shares/.kiboto-crypt/Secret"
    assert st.cipher_dir("/mnt/p/Secret") == "/mnt/p/.kiboto-crypt/Secret/data"
    assert st.box_path("/mnt/p/Secret") == "/mnt/p/.kiboto-crypt/Secret/folder.box"


def test_mountinfo_names_with_spaces_and_dead_mounts(pool):
    place = pool.top / "Den files"
    place.mkdir()
    assert st.mount_type(str(place)) == "" and not st.is_open(str(place))
    pool.mount(str(place))
    assert st.mount_type(str(place)) == st.FS_TYPE and st.is_open(str(place)) and not st.is_dead(str(place))
    place.rmdir()  # a gocryptfs that ended: listed, and every look at it fails
    assert st.is_dead(str(place)) and not st.is_open(str(place))


def test_unreadable_mountinfo_means_nothing_is_open(pool, monkeypatch):
    monkeypatch.setattr(st, "MOUNTINFO", str(pool.top / "missing"))
    assert st.mount_type("/") == "" and not st.is_dead("/")


# --- making one ----------------------------------------------------------------------------------------
def test_new_folder_checks(pool, monkeypatch):
    monkeypatch.setattr(es, "why_not_here", lambda: "")
    new = str(pool.top / "New")
    es.refuse_new(new)  # a new, empty folder on a pool that is not ZFS: fine

    def key_of(**kw):
        with pytest.raises(ValueError) as e:
            es.refuse_new(kw.pop("path", new), **kw)
        return e.value.key

    assert key_of(nfs=True) == "no_nfs"
    assert key_of(timemachine=True) == "no_timemachine"
    assert key_of(path="relative") == "bad_path"
    assert key_of(path=str(pool.top / ".kiboto-crypt" / "x")) == "bad_path"
    assert key_of(path=str(pool.top / ".." / ".." / ".." / "etc")) == "bad_path"
    full = pool.top / "Full"
    full.mkdir()
    (full / "a.txt").write_text("x")
    assert key_of(path=str(full)) == "not_empty"
    (pool.top / ".kiboto-crypt" / "Old").mkdir(parents=True)
    es.refuse_new(str(pool.top / "Old"))  # an empty one, left by a failed making (encfix-1): made again
    (pool.top / ".kiboto-crypt" / "Old" / "data").mkdir()
    assert key_of(path=str(pool.top / "Old")) == "taken"
    from backend.hardware.pal import generic_linux

    monkeypatch.setattr(generic_linux, "fs_of", lambda p, *a: "zfs")
    assert key_of() == "zfs"
    monkeypatch.setattr(generic_linux, "fs_of", lambda p, *a: "btrfs")
    from backend import merged_folders

    monkeypatch.setattr(merged_folders, "of", lambda p: {"path": p})
    assert key_of() == "merged"
    monkeypatch.setattr(merged_folders, "of", lambda p: None)
    monkeypatch.setattr(encrypted_places, "inside_encrypted", lambda p, resolve=True: True)
    assert key_of() == "inside"
    monkeypatch.setattr(es, "why_not_here", lambda: "no_fuse")
    assert key_of() == "no_fuse"


def test_tools_missing(monkeypatch):
    from backend.hardware import pal_storage

    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace())
    assert es.why_not_here() == "not_here"  # beside another NAS system, its file server shares the folders
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(make_share_folder=print))
    monkeypatch.setattr(shutil, "which", lambda t: None)
    assert es.why_not_here() == "no_tool"
    monkeypatch.setattr(shutil, "which", lambda t: "/usr/bin/" + t)
    monkeypatch.setattr(os.path, "exists", lambda p: False)
    assert es.why_not_here() == "no_fuse"


def test_passwords_are_checked():
    with pytest.raises(ValueError):
        es.check_password("short")
    with pytest.raises(ValueError):
        es.check_password("Admin")  # the default
    es.check_password(PASSWORD)


def test_make_registers_first_then_opens_with_the_key_on_stdin(pool):
    path, made = _made(pool)
    assert made["unlocked"] and fk.tidy_recovery_key(made["recovery_key"])
    assert encrypted_places.places()[path]["engine"] == "gocryptfs"
    assert encrypted_places.places()[path]["people"] == ["sam"]
    assert st.is_open(path) and pool.keys[path] == fk.as_gocryptfs(bytes.fromhex(KEYHEX))
    box = Path(st.box_path(path)).read_text()
    rec = st.record()["Secret"]
    assert rec["box"] == box and "making" not in rec and rec["opened_in"]
    assert fk.unwrap(box, rec["id"], PASSWORD) == bytes.fromhex(KEYHEX)
    assert fk.unwrap(box, rec["id"], made["recovery_key"]) == bytes.fromhex(KEYHEX)
    assert es.state("Secret") == {
        "engine": "gocryptfs",
        "unlocked": True,
        "reason": "",
        "people": ["sam"],
        "nfs": False,
        "snapshots": False,
        "open_at_start": False,
    }
    assert es.states() == {"Secret": es.state("Secret")} and es.state("Other") is None
    init = next(a for t, a in pool.calls if t == "gocryptfs" and "-init" in a)
    assert PASSWORD not in init  # gocryptfs.conf's own password is a throwaway, never the folder's


def test_a_name_is_taken_once(pool):
    es.prepare("Secret", str(pool.top / "Secret"), None)
    with pytest.raises(ValueError):
        es.prepare("Secret", str(pool.top / "Secret2"), None)
    with pytest.raises(KeyError):
        es.create("Nope", PASSWORD)


def test_a_failed_making_is_tidied_and_taken_off(pool, monkeypatch):
    path = str(pool.top / "Broken")
    es.prepare("Broken", path, None)
    os.makedirs(path)
    monkeypatch.setattr(es, "_gocryptfs", lambda args, feed, tool="gocryptfs": (1, "no"))
    with pytest.raises(es.EncryptedShareError):
        es.create("Broken", PASSWORD)
    assert not os.path.exists(st.cipher_root(path))
    es.abandon("Broken")
    assert "Broken" not in st.record() and path not in encrypted_places.places()
    es.abandon("Broken")  # twice: nothing left to do


def test_made_but_not_opened_still_shows_its_key(pool, monkeypatch):
    def no_mount(name, path, key):
        raise es.EncryptedShareError("mount failed")

    monkeypatch.setattr(es, "_open", no_mount)
    _path, made = _made(pool)
    assert made["unlocked"] is False and made["recovery_key"] and made["error"] == "mount failed"
    es.abandon("Secret")  # made for good: never taken off as a failed making
    assert "Secret" in st.record()


def test_unreadable_master_key_stops_the_making(pool, monkeypatch):
    real = pool.gocryptfs
    monkeypatch.setattr(
        es, "_gocryptfs", lambda a, f, tool="gocryptfs": (0, "nonsense") if tool != "gocryptfs" else real(a, f, tool)
    )
    es.prepare("K", str(pool.top / "K"), None)
    os.makedirs(pool.top / "K")
    with pytest.raises(es.EncryptedShareError):
        es.create("K", PASSWORD)


# --- opening, locking, passwords ---------------------------------------------------------------------
def test_lock_stops_serving_first_then_unlock_with_password_or_key(pool):
    path, made = _made(pool)
    pool.served.clear()
    assert es.lock("Secret") == {"name": "Secret", "unlocked": False}
    assert pool.served[0] is True  # Samba was told (closing its sessions) before the unmount
    assert not st.is_open(path) and "opened_in" not in st.record()["Secret"]
    assert es.state("Secret")["unlocked"] is False
    es.unlock("Secret", PASSWORD)
    assert st.is_open(path)
    es.lock("Secret")
    es.unlock("Secret", made["recovery_key"].lower().replace("-", " "))  # as written down
    assert st.is_open(path)
    assert es.unlock("Secret", "wrong but long enough") == {"name": "Secret", "unlocked": True}  # open: nothing to do


def test_lock_refused_while_busy_and_served_again(pool, monkeypatch):
    path, _ = _made(pool)
    monkeypatch.setattr("time.sleep", lambda s: None)
    pool.busy = True
    with pytest.raises(es.EncryptedShareError) as e:
        es.lock("Secret")
    assert e.value.key == "busy" and st.is_open(path)
    assert "locking" not in st.record()["Secret"]  # Samba serves it again
    pool.busy = False
    es.lock("Secret")
    es.lock("Secret")  # locked already: fine


def test_wrong_secrets_count_and_stop(pool):
    _made(pool)
    es.lock("Secret")
    for _ in range(es.GUESS_LIMIT):
        with pytest.raises(es.EncryptedShareError) as e:
            es.unlock("Secret", "not the password at all")
        assert e.value.key == "wrong_secret"
    with pytest.raises(es.EncryptedShareError) as e:
        es.unlock("Secret", PASSWORD)
    assert e.value.key == "rate_limited"


def test_change_password_rewraps_the_box_only(pool):
    path, made = _made(pool)
    with pytest.raises(es.EncryptedShareError):
        es.change_password("Secret", "not the password at all", "a brand new passphrase here")
    es.change_password("Secret", made["recovery_key"], "a brand new passphrase here")
    es.lock("Secret")
    with pytest.raises(es.EncryptedShareError):
        es.unlock("Secret", PASSWORD)
    es.unlock("Secret", "a brand new passphrase here")
    assert st.record()["Secret"]["box"] == Path(st.box_path(path)).read_text()
    with pytest.raises(KeyError):
        es.change_password("Nope", PASSWORD, "a brand new passphrase here")


def test_a_deleted_box_beside_the_files_is_found_in_the_record(pool):
    path, _ = _made(pool)
    es.lock("Secret")
    os.remove(st.box_path(path))
    es.unlock("Secret", PASSWORD)
    es.lock("Secret")
    es._update("Secret", box=None)
    with pytest.raises(es.EncryptedShareError) as e:
        es.unlock("Secret", PASSWORD)
    assert e.value.key == "no_box"


def test_unknown_folders(pool):
    for fn in (es.unlock, lambda n, *a: es.lock(n)):
        with pytest.raises(KeyError):
            fn("Nope", PASSWORD)


def test_stop_sharing_only_while_locked(pool):
    path, _ = _made(pool)
    with pytest.raises(ValueError):
        es.refuse_while_open("Secret")
    with pytest.raises(ValueError):
        es.forget("Secret")
    es.lock("Secret")
    es.refuse_while_open("Secret")
    assert es.forget("Secret") and not es.forget("Secret")
    assert path not in encrypted_places.places()


# --- after an update or a restart --------------------------------------------------------------------
def test_locked_after_update(pool, monkeypatch):
    path, _ = _made(pool)
    es._update("Secret", opened_in="1.0.0")  # opened under an older version
    pool.unmount(path)
    pool.mount(path)
    os.rmdir(path)  # its gocryptfs ended with the door: a dead mount
    os.makedirs(path, exist_ok=True)
    monkeypatch.setattr(st, "is_open", lambda p: False)
    monkeypatch.setattr(st, "is_dead", lambda p: True)
    pool.served.clear()
    assert es.at_start() == 1
    assert st.record()["Secret"]["reason"] == "update" and pool.served == [False]
    assert any(c[0] == "umount" and "-l" in c[1] for c in pool.calls)  # the dead mount let go
    assert es.state("Secret")["reason"] == "update"


def test_locked_after_restart_and_registered_at_start(pool):
    path, _ = _made(pool)
    pool.unmount(path)
    os.remove(encrypted_places._file())  # a lost register comes back from the engine's own record
    assert es.at_start() == 1
    assert st.record()["Secret"]["reason"] == "restart"
    assert encrypted_places.places()[path]["id"] == st.record()["Secret"]["id"]
    es.unlock("Secret", PASSWORD)
    assert "reason" not in st.record()["Secret"]
    assert es.at_start() == 0  # open and answering: left as it is


# --- the work as root (here, or in the host door) ----------------------------------------------------
def test_door_pair_from_the_shape_only(pool, monkeypatch):
    path, _ = _made(pool)
    cipher = st.cipher_dir(path)
    assert es.pair_checked(cipher, path) == (cipher, path)
    assert es.is_whole_share(path) and not es.is_whole_share(str(pool.top))
    for c, p in (
        (cipher, str(pool.top / "Other")),  # not the files beside it
        (cipher, "relative/Secret"),
        (cipher.replace("data", "x"), path),
        ("/etc/.kiboto-crypt/passwd/data", "/etc/passwd"),
    ):
        with pytest.raises(ValueError):
            es.pair_checked(c, p)
    link = pool.top / "Link"
    link.symlink_to(path)
    with pytest.raises(ValueError):
        es.pair_checked(st.cipher_dir(str(link)), str(link))
    with pytest.raises(ValueError):
        es.unmount_in_door(str(pool.top / "Plain"))


def test_door_mounts_only_onto_its_empty_place(pool):
    path, _ = _made(pool)
    es.lock("Secret")
    Path(path, "planted.txt").write_text("x")
    with pytest.raises(RuntimeError):
        es.mount_in_door(st.cipher_dir(path), path, fk.as_gocryptfs(bytes.fromhex(KEYHEX)), False)
    os.remove(Path(path, "planted.txt"))
    with pytest.raises(es.EncryptedShareError):
        es.mount_here(st.cipher_dir(path), path, "not a key")
    assert es.mount_in_door(st.cipher_dir(path), path, fk.as_gocryptfs(bytes.fromhex(KEYHEX)), False)
    es.mount_here(st.cipher_dir(path), path, fk.as_gocryptfs(bytes.fromhex(KEYHEX)))  # open: nothing more
    assert es.unmount_in_door(path) and not st.is_open(path)


def test_unmount_busy_and_dead(pool, monkeypatch):
    path, _ = _made(pool)
    pool.busy = True
    with pytest.raises(RuntimeError):
        es.unmount_here(path)
    monkeypatch.setattr(st, "is_dead", lambda p: True)
    assert es.unmount_here(path)  # a dead mount is let go lazily
    assert not st.mount_type(path)


def test_through_the_door(pool, monkeypatch):
    calls = []

    def call(op, **kw):
        calls.append((op, kw))
        from backend.services import encrypted_folders

        if op == "crypt.unmount":
            return encrypted_folders.unmount_in_door(kw["path"])
        return es.mount_in_door(kw["cipher"], kw["plain"], kw["master_key"], kw["read_only"])

    from backend import door

    monkeypatch.setattr(door, "call", call)
    path, _ = _made(pool)
    monkeypatch.setattr(es, "_through_door", lambda: True)
    es.lock("Secret")
    es.unlock("Secret", PASSWORD)
    assert [c[0] for c in calls] == ["crypt.unmount", "crypt.unmount", "crypt.mount_key"]
    assert PASSWORD not in str(calls)

    def refuse(op, **kw):
        raise door.DoorError("refused")

    monkeypatch.setattr(door, "call", refuse)
    assert not es._unmount(path)
    with pytest.raises(es.EncryptedShareError):
        es._open("Secret", path, bytes.fromhex(KEYHEX))


def test_protect_closes_an_empty_place_only(tmp_path, monkeypatch):
    from backend.services import encrypted_shares as fresh

    monkeypatch.undo()
    monkeypatch.setattr(st, "MOUNTINFO", str(tmp_path / "none"))
    place = tmp_path / "Secret"
    place.mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert not fresh.protect(str(place))  # only root
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    changed = []
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: changed.append((u, g)))
    monkeypatch.setattr(os, "fchmod", lambda fd, m: changed.append(m))
    ran = []
    monkeypatch.setattr("backend.services.host_basics.run", lambda cmd, timeout=20: ran.append(cmd) or (0, ""))
    monkeypatch.setattr(shutil, "which", lambda t: "/usr/bin/chattr")
    assert fresh.protect(str(place))
    assert changed == [(0, 0), 0] and ran[0][:2] == ["chattr", "+i"]
    (place / "x").write_text("x")
    assert not fresh.protect(str(place))  # something in it: left as it is
    assert not fresh.protect(str(tmp_path / "missing"))


# --- what the rest of Kiboto asks ---------------------------------------------------------------------
def test_guards_for_samba_backups_syncs_and_restores(pool):
    from backend.services import samba_engine

    path, _ = _made(pool)
    assert not st.samba_hold(path) and not st.locked_place(path + "/a")
    st.refuse_locked(path + "/a")
    es._update("Secret", locking=True)
    assert st.samba_hold(path)  # being locked: Samba lets go first
    es._update("Secret", locking=None)
    es.lock("Secret")
    assert st.samba_hold(path) and st.locked_place(path + "/a/b") == path
    with pytest.raises(ValueError):
        st.refuse_locked(path + "/a")
    assert not st.samba_hold(str(pool.top))
    root = st.cipher_root(path)
    assert st.backup_source(path) == root and st.backup_source(path + "/a") == root
    assert st.backup_source(str(pool.top)) == ""
    assert st.backup_paths([path, path + "/a", str(pool.top)]) == [root, str(pool.top)]
    assert st.inside_paths([str(pool.top)]) == [path] and st.inside_paths([path]) == []
    assert samba_engine.shares_veto_names(str(pool.top))[-1] == st.HIDDEN  # never shown over SMB
    with pytest.raises(ValueError):
        st.refuse_snapshots("Secret")
    st.refuse_snapshots("Other")
    with pytest.raises(ValueError):
        st.refuse_nfs(path)
    with pytest.raises(ValueError):
        st.refuse_nfs(path + "/sub")
    st.refuse_nfs(str(pool.top))


def test_samba_serves_no_locked_folder_and_keeps_to_its_people(pool, monkeypatch):
    from backend.services import samba_engine

    path, _ = _made(pool)
    es.lock("Secret")
    eng = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    eng._shares = {"Secret": samba_engine.SambaShareConfig(name="Secret", path=path)}
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(pool.top / "smb.conf"))
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    monkeypatch.setattr(samba_engine, "_away_test", lambda: lambda p: False)
    monkeypatch.setattr(samba_engine, "_audited", lambda shares=None: set())
    conf = eng.generate_and_save_conf()
    section = conf.split("[Secret]")[1]
    assert "available = no" in section and "valid users" not in section.split("\n\n")[0]
    lines = ["   valid users = admin sam Den", "   read list = Den", "   browseable = yes"]
    assert samba_engine.encrypted_people(path, lines) == ["   valid users = sam", "   browseable = yes"]
    encrypted_places.set_people(path, ["Nobody"])
    assert samba_engine.encrypted_people(path, lines) == ["   available = no"]
    encrypted_places.set_people(path, None)
    assert samba_engine.encrypted_people(path, lines) == lines
    assert samba_engine.encrypted_people(str(pool.top), lines) == lines


def test_nfs_never_exports_one(pool, monkeypatch):
    from backend.services import nfs_engine

    path, _ = _made(pool)
    eng = nfs_engine.NfsEngine.__new__(nfs_engine.NfsEngine)
    eng._exports = {}
    eng._read_failed = False  # stand-in for a successfully read, empty export list
    rule = nfs_engine.NfsExportRule(name="Secret", path=path, clients="192.0.2.0/24")
    with pytest.raises(ValueError):
        eng.add_or_update_export(rule)
    eng._exports = {"Secret": rule}
    assert path not in eng.generate_exports_file_content()


def test_snapshot_schedules_refused(pool, monkeypatch):
    from backend.services import snapshot_service

    _made(pool)
    monkeypatch.setattr(snapshot_service, "availability", lambda: (True, ""))
    monkeypatch.setattr(snapshot_service, "_keeps_snapshots", lambda share, pool_id: None)
    with pytest.raises(ValueError):
        snapshot_service.save_schedule("Secret", "hourly", 24)


def test_two_way_sync_waits_for_a_locked_folder(pool):
    from backend.services import two_way_sync

    path, _ = _made(pool)
    es.lock("Secret")
    assert "locked" in two_way_sync._blocked({"local": path + "/docs", "remote": "r:x"})


def test_backup_jobs_copy_the_encrypted_files(pool, monkeypatch):
    from backend.services import backup_engine

    path, _ = _made(pool)
    pal = SimpleNamespace(get_pool_path=lambda pool_id: str(pool.top))
    assert backup_engine._encrypted_source(pal, "p", "Secret") == st.cipher_root(path)
    assert backup_engine._encrypted_source(pal, "p", "") == ""
    assert backup_engine._encrypted_source(pal, "p", "Plain") == ""
    monkeypatch.setattr(backup_engine, "get_storage_platform", lambda: pal)
    monkeypatch.setattr(backup_engine, "_writes_frozen", lambda: False)
    monkeypatch.setattr(backup_engine, "_update_job_status", lambda *a, **k: None)
    kept = []
    monkeypatch.setattr(backup_engine, "record_backup_history", kept.append)
    out = backup_engine._execute_backup_job(
        {"id": "j1", "source_subvolume": "Secret", "source_pool": "p", "destination_type": "local"}
    )
    assert out["status"] == "skipped" and "encrypted" in out["error"]
    seen = {}

    def to_remote(**kw):
        seen.update(kw)
        return "remote:x"

    monkeypatch.setattr(backup_engine, "_sync_backup_to_remote", to_remote)
    monkeypatch.setattr(backup_engine, "_dump_databases", lambda *a: [])
    monkeypatch.setattr(backup_engine, "_job_snapshot", lambda *a, **k: pytest.fail("no snapshot of its empty place"))
    monkeypatch.setattr(backup_engine, "_forget_skipped", lambda job_id: None)
    job = {"id": "j2", "source_subvolume": "Secret", "source_pool": "p", "destination_type": "remote"}
    out = backup_engine._execute_backup_job({**job, "remote_name": "r"})
    assert out["status"] == "success" and seen["snap_result"] == {"path": st.cipher_root(path)}
    assert backup_engine._resolve_backup_source_dir(pal, "p", "Secret", seen["snap_result"]) == st.cipher_root(path)


def test_restores_never_go_into_a_locked_place(pool, monkeypatch):
    from backend.hardware.pal import pool_registry, system_disk
    from backend.services import offsite_backup

    path, _ = _made(pool)
    es.lock("Secret")
    monkeypatch.setattr(pool_registry, "away_pool_of", lambda p, rows=None: "")
    monkeypatch.setattr(system_disk, "on_it", lambda p, rows=None: False)
    with pytest.raises(ValueError):
        offsite_backup._target_fits(path + "/restored")
    offsite_backup._target_fits(str(pool.top / "elsewhere"))


# --- the routes -------------------------------------------------------------------------------------------
def _principal(**kw):
    from backend.auth import AuthenticatedPrincipal

    return AuthenticatedPrincipal(**kw)


def test_route_rights_and_errors(pool):
    from starlette.exceptions import HTTPException

    from backend.api import encrypted_shares as api

    _made(pool)
    api._may(_principal(scopes=["shares:manage"], username="admin"), "Secret")
    api._may(_principal(scopes=["files:write"], username="SAM"), "Secret")  # on its list
    with pytest.raises(HTTPException) as e:
        api._may(_principal(scopes=["files:write"], username="Den"), "Secret")
    assert e.value.status_code == 403
    with pytest.raises(HTTPException) as e:
        api._may(_principal(scopes=["*"]), "Nope")
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        api._errors(es.unlock, "Nope", PASSWORD)
    assert e.value.status_code == 404
    with pytest.raises(HTTPException) as e:
        api._errors(es.check_password, "short")
    assert e.value.status_code == 400
    es.lock("Secret")
    with pytest.raises(HTTPException) as e:
        api._errors(es.unlock, "Secret", "not the password at all")
    assert e.value.status_code == 403 and e.value.error == "encshare_wrong_secret"
    assert api._errors(es.unlock, "Secret", PASSWORD)["unlocked"]


def _req(**kw):
    base = dict(
        name="Vault",
        path="",
        security="private",
        export_nfs=False,
        timemachine=False,
        encrypt=True,
        encrypt_password=PASSWORD,
        quota_gb=2,
        user_permissions={"Den": "rw", "kid": "deny"},
    )
    return SimpleNamespace(**{**base, **kw})


def test_a_folder_outside_the_storage_folders_is_never_looked_at(pool, monkeypatch, tmp_path):
    """A path from the request outside the storage folders is refused before anything there is
    read: a full folder elsewhere says bad_path, never not_empty (CodeQL py/path-injection)."""
    from backend.api import encrypted_shares as api
    from backend.errors import ApiError

    monkeypatch.setattr(es, "why_not_here", lambda: "")
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "a.txt").write_text("x")
    looked: list[str] = []
    real_lexists = os.path.lexists
    monkeypatch.setattr(es.os.path, "lexists", lambda p: looked.append(str(p)) or real_lexists(p))
    for outside in (str(elsewhere), "/etc", "/", str(pool.top / ".." / ".." / "x")):
        with pytest.raises(ValueError) as e:
            es.refuse_new(outside)
        assert e.value.key == "bad_path"
    assert looked == []
    with pytest.raises(ApiError) as e:
        api.ready(SimpleNamespace(), _req(path=str(elsewhere)), "sam")
    assert e.value.error == "encshare_bad_path" and "Vault" not in st.record()
    es.refuse_new(str(pool.top / "Fine"))  # inside: checked as before
    assert looked


def test_new_shared_folder_route_parts(pool, monkeypatch):
    from backend.api import encrypted_shares as api
    from backend.errors import ApiError

    monkeypatch.setattr(es, "why_not_here", lambda: "")
    deleted = []
    adapter = SimpleNamespace(
        _default_share_folder=lambda name: str(pool.top / name), delete_share=lambda name: deleted.append(name)
    )
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(security="public"), "sam")
    assert e.value.error == "encshare_guests"
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(export_nfs=True), "sam")
    assert e.value.error == "encshare_no_nfs"
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(encrypt_password="short"), "sam")
    assert e.value.error == "encshare_invalid"
    with pytest.raises(ApiError):
        api.ready(SimpleNamespace(), _req(), "sam")  # no folder to put it in
    enc = api.ready(adapter, _req(), "sam")
    assert enc["path"] == str(pool.top / "Vault") and enc["quota_bytes"] == 2 << 30
    assert encrypted_places.places()[enc["path"]]["people"] == ["sam", "Den"]
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(), "sam")
    assert e.value.error == "encshare_inside"  # registered already
    with pytest.raises(ApiError) as e:
        api.ready(adapter, _req(path=str(pool.top / "Vault2")), "sam")
    assert e.value.error == "encshare_taken"  # the name
    os.makedirs(enc["path"])
    out = api.finish(adapter, enc)
    assert out["recovery_key"] and out["encryption"]["unlocked"]
    api.abandon(None)
    enc2 = api.ready(adapter, _req(name="Broken"), "sam")
    monkeypatch.setattr(es, "_gocryptfs", lambda a, f, tool="gocryptfs": (1, "no"))
    os.makedirs(enc2["path"])
    with pytest.raises(ApiError) as e:
        api.finish(adapter, enc2)
    assert e.value.error == "encshare_failed" and deleted == ["Broken"] and "Broken" not in st.record()
    api.abandon(enc)  # made for good: stays


def test_storage_routes_carry_the_lock_state(pool, monkeypatch):
    from backend.api import storage

    path, _ = _made(pool)
    shares = [
        SimpleNamespace(name="Secret", model_dump=lambda: {"name": "Secret"}),
        SimpleNamespace(name="Plain", model_dump=lambda: {"name": "Plain"}),
    ]
    adapter = SimpleNamespace(
        list_shares=lambda: shares,
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=True),
        get_platform_type=lambda: SimpleNamespace(value="generic_linux"),
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    rows = storage.get_storage_shares(_principal(scopes=["shares:read"]))["shares"]
    assert rows[0]["encryption"]["unlocked"] and "encryption" not in rows[1]


def test_delete_route_only_while_locked(pool, monkeypatch):
    from backend.api import storage
    from backend.errors import ApiError

    path, _ = _made(pool)
    adapter = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        delete_share=lambda name: {"status": "deleted", "name": name},
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    with pytest.raises(ApiError) as e:
        storage.delete_storage_share("Secret")
    assert e.value.status_code == 409
    es.lock("Secret")
    assert storage.delete_storage_share("Secret")["status"] == "deleted"
    assert "Secret" not in st.record() and path not in encrypted_places.places()


# --- a real gocryptfs, where there is one -----------------------------------------------------------------
REAL = bool(shutil.which("gocryptfs") and shutil.which("gocryptfs-xray") and os.path.exists("/dev/fuse"))


@pytest.mark.skipif(not REAL or os.geteuid() != 0, reason="needs gocryptfs, gocryptfs-xray, FUSE and root")
def test_real_gocryptfs_round_trip(tmp_path, monkeypatch):
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})
    plain = tmp_path / "Secret"
    data = Path(st.cipher_dir(str(plain)))
    data.mkdir(parents=True)
    plain.mkdir()
    code, _ = es._gocryptfs(["-init", "-q", str(data)], "throwaway-password")
    assert code == 0
    code, raw = es._gocryptfs(["-dumpmasterkey", str(data / st.CONF)], "throwaway-password", tool="gocryptfs-xray")
    key = fk.as_gocryptfs(bytes.fromhex(raw.strip()))
    monkeypatch.setattr(st, "is_whole_share", lambda p: True)
    try:
        es.mount_here(str(data), str(plain), key)
        (plain / "note.txt").write_text("hello")
        assert es.unmount_here(str(plain))
        assert not (plain / "note.txt").exists()
        es.mount_here(str(data), str(plain), key)
        assert (plain / "note.txt").read_text() == "hello"
    finally:
        subprocess.run(["chattr", "-i", str(plain)], check=False)
        subprocess.run(["umount", "-l", str(plain)], check=False)


def test_route_handlers(pool):
    import asyncio

    from backend.api import encrypted_shares as api

    _made(pool)
    admin = _principal(scopes=["shares:manage"], username="admin")
    asked = SimpleNamespace(client=SimpleNamespace(host="192.0.2.7"), headers={})  # the request
    assert asyncio.run(api.post_lock("Secret", asked, admin))["unlocked"] is False
    secret = api.EncryptedShareSecretIn(secret=PASSWORD)
    assert asyncio.run(api.post_unlock("Secret", secret, asked, admin))["unlocked"]
    req = api.EncryptedSharePasswordIn(secret=PASSWORD, new_password="a brand new passphrase here")
    assert asyncio.run(api.post_password("Secret", req, asked, admin))["changed"]


def test_samba_is_told_and_a_failing_one_is_said(pool, monkeypatch):
    from backend.services import samba_engine

    monkeypatch.undo()
    told = []
    eng = SimpleNamespace(
        generate_and_save_conf=lambda: told.append("conf"), reload_service=lambda **kw: told.append(kw)
    )
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: eng)
    es._serve(close_sessions=True)
    assert told == ["conf", {"close_sessions": True}]

    def broken():
        raise OSError("no samba")

    eng.generate_and_save_conf = broken
    es._serve()  # said in the log, never raised


def test_a_failed_making_that_cannot_unshare_is_said(pool, monkeypatch):
    from backend.api import encrypted_shares as api
    from backend.errors import ApiError

    monkeypatch.setattr(es, "why_not_here", lambda: "")

    def cannot(name):
        raise OSError("busy")

    adapter = SimpleNamespace(_default_share_folder=lambda name: str(pool.top / name), delete_share=cannot)
    enc = api.ready(adapter, _req(name="Broken"), "sam")
    os.makedirs(enc["path"])
    monkeypatch.setattr(es, "_gocryptfs", lambda a, f, tool="gocryptfs": (1, "no"))
    with pytest.raises(ApiError):
        api.finish(adapter, enc)


def test_rclone_serves_and_files_never_show_them(pool):
    from backend import fsutil

    path, _ = _made(pool)
    flags = fsutil.protected_rclone_excludes(str(pool.top), encrypted_places.roots())
    assert f"/{os.path.basename(path)}/**" in flags  # the open files: one serve answers everyone
    assert f"**/{st.HIDDEN}/**" in flags  # the encrypted files and the key box
    assert fsutil.protected_rclone_excludes(path, encrypted_places.roots()).count(f"/{os.path.basename(path)}") == 0
    assert fsutil.resolve_within(st.box_path(path), [str(pool.top)]) is None  # Files never reaches the box
    assert fsutil.resolve_within(path, [str(pool.top)]) == path


def test_remote_copies_and_syncs_leave_them_out(pool, monkeypatch):
    from backend.api import remotes
    from backend.services import two_way_sync

    path, _ = _made(pool)
    flags = two_way_sync._exclude_flags({"local": str(pool.top)})
    assert f"/{os.path.basename(path)}/**" in flags
    out = remotes._local_sides(str(pool.top), "r:x", "copy")
    assert f"/{os.path.basename(path)}/**" in out


def test_gocryptfs_gets_its_secret_on_stdin_only(monkeypatch):
    from backend import machine_key

    seen = {}

    def run(cmd, feed=None, timeout=60):
        seen.update(cmd=cmd, feed=feed)
        return 0, "out", "err"

    monkeypatch.setattr(machine_key, "run", run)
    monkeypatch.setattr(shutil, "which", lambda t: "/usr/bin/" + t)
    assert es._gocryptfs(["-init", "-q", "/x"], "s3cret-feed") == (0, "outerr")
    assert seen["feed"] == "s3cret-feed\n" and "s3cret-feed" not in seen["cmd"]
    monkeypatch.setattr(shutil, "which", lambda t: None)
    with pytest.raises(es.EncryptedShareError):
        es._gocryptfs(["-init"], "x")
