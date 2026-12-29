"""A whole-box restore on a fresh Kiboto OS install, tried in a VM:

1. the host door's first start made Samba's folder in the data folder as root, and the restore the web
   process applied at the next start stopped half way (Errno 13) without a word: the folders a restore
   writes into are the web user's now, the restore goes in whole or not at all, and a failure is said
   in the journal, the event log and on the Backup card;
2. the SSH admin account was made in the people's range and then refused as a person's;
3. settings from an off-site backup could not come back on another machine: their AI databases are
   encrypted with the data key of the machine they come from, which now goes with them, opened with
   that machine's recovery key;
4. a refused password left a pre-restore copy behind, and a copy taken in the same second failed.
"""

import json
import os
import threading
import types
from contextlib import contextmanager

import pytest

from backend import config, door, fsutil, machine_key, runtime
from backend.services import backup_engine, box_restore, data_snapshot, host_door, ssh_admin, web_user
from backend.services import offsite_backup as ob
from tests.fd_names import fd_name

WEB_UID, WEB_GID = 4321, 4322  # made-up numbers: the test never looks up a real user
RECOVERY = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ"  # gitleaks:allow (a made-up recovery key)
DATA_KEY = "d" * 64


@pytest.fixture
def chowns(monkeypatch):
    """os.chown and os.fchown recorded, never run (the tests also pass as root, and as a user)."""
    seen = []
    monkeypatch.setattr(os, "chown", lambda path, uid, gid, **_kw: seen.append((str(path), uid, gid)))
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: seen.append((fd_name(fd), uid, gid)))
    return seen


@pytest.fixture
def web(monkeypatch, tmp_path):
    data = tmp_path.resolve() / "data"
    data.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(web_user, "_web_uid", lambda: WEB_UID)
    monkeypatch.setattr(web_user, "_web_gid", lambda: WEB_GID)
    monkeypatch.setattr(web_user, "is_on", lambda *a, **_kw: True)
    monkeypatch.setattr(fsutil, "NEW_FILE_OWNER", web_user.data_file_owner)
    return data


# --- 1a. what the door makes in the data folder is the web user's ------------------------------------
def test_each_folder_the_door_makes_in_the_data_folder_is_the_web_users(web, chowns):
    fsutil.make_dirs(str(web / "samba" / "sub"))
    assert chowns == [(str(web / "samba"), WEB_UID, WEB_GID), (str(web / "samba" / "sub"), WEB_UID, WEB_GID)]
    chowns.clear()
    fsutil.make_dirs(str(web / "samba" / "sub"))  # there already: left as it is
    fsutil.make_dirs(str(web / "samba" / "private"))  # Samba's private folder stays root's
    assert chowns == []


def test_samba_s_folder_and_its_marker_made_by_the_door_are_the_web_users(web, chowns, monkeypatch):
    from backend.services import samba_engine, samba_host

    samba = web / "samba"
    monkeypatch.setattr(samba_engine, "SAMBA_DIR", str(samba))
    monkeypatch.setattr(samba_engine.SambaEngine, "_load_shares", lambda self: None)
    monkeypatch.setattr(samba_engine.SambaEngine, "_ensure_default_conf", lambda self: None)
    monkeypatch.setattr(samba_engine.SambaEngine, "can_run_sidecar", lambda self: (False, "served by the machine"))
    monkeypatch.setattr(samba_host, "active", lambda: False)
    samba_engine.SambaEngine()
    owners = {os.path.dirname(p) if os.path.basename(p) != "samba" else p for p, *_ in chowns}
    assert owners == {str(samba)}  # the folder, and the marker's new file inside it
    assert all((uid, gid) == (WEB_UID, WEB_GID) for _p, uid, gid in chowns) and len(chowns) == 2
    assert (samba / "disable_sidecar").read_text() == "disabled: served by the machine\n"
    assert not any(str(p).startswith(str(samba / "private")) for p, *_ in chowns)


def _owned_by(monkeypatch, root_owned):
    """os.fstat answers root for the folders named, another user for every other one."""
    real_fstat = os.fstat
    inodes = {os.stat(n).st_ino for n in root_owned}

    def fstat(fd):
        st = real_fstat(fd)
        uid = 0 if st.st_ino in inodes else 999
        return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, uid, uid, *st[6:10]))

    monkeypatch.setattr(os, "fstat", fstat)


def test_the_door_gives_back_root_s_folders_on_the_restores_way_and_nothing_else(web, chowns, monkeypatch, tmp_path):
    for d in ("samba/sub", "samba/private", "apps"):
        (web / d).mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, web / "link")
    _owned_by(monkeypatch, [web / "samba", web / "samba" / "sub", web / "samba" / "private", outside])
    rels = ["samba/sub/a.conf", "samba/private/passdb.tdb", "apps/y.json", "../outside/z", "link/q", "/etc/x/y"]
    assert web_user.restore_folders_to_web(str(web), rels) == ["samba", "samba/sub"]
    assert [(uid, gid) for _fd, uid, gid in chowns] == [(WEB_UID, WEB_GID)] * 2


def test_restore_prepare_reads_the_staged_list_itself(web, chowns, monkeypatch):
    staged = web / backup_engine.STAGED_RESTORE_DIR
    staged.mkdir()
    (staged / backup_engine.STAGED_MANIFEST).write_text(json.dumps(["samba/smb.conf", 7]))
    (web / "samba").mkdir()
    _owned_by(monkeypatch, [web / "samba"])
    monkeypatch.setattr(web_user, "keep_roots_own", lambda d: ["samba/private"])
    assert host_door.OPERATIONS["restore.prepare"].args == {}
    out = host_door.handle({"op": "restore.prepare", "args": {}}, 0)
    assert out["ok"] and out["result"] == {"given": ["samba/private", "samba"]}


# --- 1b. the restore goes in whole or not at all, and says so ----------------------------------------
def _staged(data, files):
    staged = data / backup_engine.STAGED_RESTORE_DIR
    for rel, text in files.items():
        (staged / rel).parent.mkdir(parents=True, exist_ok=True)
        (staged / rel).write_text(text)
    (staged / backup_engine.STAGED_MANIFEST).write_text(json.dumps(list(files)))
    return staged


@pytest.fixture
def events(monkeypatch):
    from backend import state

    seen = []
    monkeypatch.setattr(state, "add_event", lambda level, title, message, details=None: seen.append((level, title)))
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    return seen


def test_a_file_that_cant_be_moved_puts_back_every_file_moved_before_it(tmp_path, events, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "users.db").write_text("today's people")
    (data / "users.db-wal").write_text("today's wal")
    staged = _staged(data, {"users.db": "restored people", "smb/x.json": "restored share"})
    real_replace = os.replace

    def replace(src, dst):
        if str(dst) == str(data / "smb" / "x.json"):
            raise PermissionError(13, "Permission denied")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    with pytest.raises(backup_engine.RestoreNotApplied, match="smb/x.json"):
        backup_engine.apply_staged_restore(str(data))
    assert (data / "users.db").read_text() == "today's people" and (data / "users.db-wal").read_text() == "today's wal"
    assert (staged / "users.db").read_text() == "restored people"  # still waits for the next start
    info = backup_engine.staged_restore_info(str(data))
    assert info["staged"] and "smb/x.json" in info["error"]
    assert ("error", "Settings restore not applied") in events

    monkeypatch.setattr(os, "replace", real_replace)  # the next start: it all goes in
    assert sorted(backup_engine.apply_staged_restore(str(data))) == ["smb/x.json", "users.db"]
    assert (data / "users.db").read_text() == "restored people" and not (data / "users.db-wal").exists()
    assert not staged.exists() and backup_engine.staged_restore_info(str(data)) == {"staged": False}


def test_a_place_that_cant_be_written_stops_it_before_anything_moves(tmp_path, events, monkeypatch):
    data = tmp_path / "data"
    (data / "samba").mkdir(parents=True)
    (data / "identity.json").write_text("today")
    _staged(data, {"identity.json": "restored", "samba/disable_sidecar": "x"})
    real_access = os.access
    monkeypatch.setattr(os, "access", lambda p, m: False if str(p) == str(data / "samba") else real_access(p, m))
    moved, real_replace = [], os.replace
    note = backup_engine.STAGED_FAILED
    monkeypatch.setattr(os, "replace", lambda s, d: real_replace(s, d) if str(d).endswith(note) else moved.append(d))
    with pytest.raises(backup_engine.RestoreNotApplied, match="samba/disable_sidecar"):
        backup_engine.apply_staged_restore(str(data))
    assert moved == [] and (data / "identity.json").read_text() == "today"
    assert "may not write in" in backup_engine.staged_restore_info(str(data))["error"]


def test_on_kiboto_os_samba_s_private_folder_is_left_out(tmp_path, events, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    _staged(data, {"samba/private/passdb.tdb": "accounts", "samba/smb.conf": "[global]"})
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(door, "available", lambda *a: False)
    assert backup_engine.apply_staged_restore(str(data)) == ["samba/smb.conf"]
    assert not (data / "samba" / "private").exists()


def test_the_door_prepares_the_data_folder_before_the_restore_is_applied(tmp_path, events, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    _staged(data, {"identity.json": "restored"})
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(door, "available", lambda *a: True)
    order = []
    monkeypatch.setattr(door, "call", lambda op, **kw: order.append(op) or {"given": ["samba"]})
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda s, d: order.append("moved") or real_replace(s, d))
    assert backup_engine.apply_staged_restore(str(data)) == ["identity.json"]
    assert order[:2] == ["restore.prepare", "moved"]


def test_a_restore_not_applied_is_never_quiet_at_start(monkeypatch, caplog):
    from backend import main

    def refused(data_dir):
        raise backup_engine.RestoreNotApplied("samba/x could not be put in place")

    monkeypatch.setattr(backup_engine, "apply_staged_restore", refused)
    assert main._apply_staged_restore() == []

    def broken(data_dir):
        raise OSError("disk gone")

    monkeypatch.setattr(backup_engine, "apply_staged_restore", broken)
    with caplog.at_level("ERROR"):
        assert main._apply_staged_restore() == []
    assert any("NOT applied" in r.getMessage() and r.exc_info for r in caplog.records)


# --- 2. the SSH admin account is a system account; a leftover one is taken only if it is ours ------
def _account(monkeypatch, uid=20001, gecos="", shell="/bin/bash", group="kibadmin", sudo=("kibadmin",), listed=None):
    import grp

    from backend.services import machine_accounts

    monkeypatch.setattr(grp, "getgrgid", lambda gid: types.SimpleNamespace(gr_name=group))
    monkeypatch.setattr(grp, "getgrnam", lambda name: types.SimpleNamespace(gr_mem=list(sudo)))
    monkeypatch.setattr(machine_accounts, "listed", lambda: dict(listed or {}))
    return types.SimpleNamespace(pw_uid=uid, pw_gid=uid, pw_gecos=gecos, pw_shell=shell, pw_dir="/home/kibadmin")


def test_a_kibadmin_an_earlier_kiboto_made_in_the_peoples_range_is_taken_and_marked(monkeypatch):
    calls = []
    pw = _account(monkeypatch)
    assert ssh_admin._ours(pw, lambda cmd, timeout=30: calls.append(cmd) or (0, "")) is True
    assert calls == [["usermod", "--comment", ssh_admin.MARK, "kibadmin"]]


@pytest.mark.parametrize(
    "who",
    [
        {"group": "users"},  # a person's group
        {"gecos": "Ana Example"},  # a person's name in it
        {"sudo": ()},  # not an administrator account
        {"listed": {"kibadmin": 20001}},  # in the record of the accounts made for people
        {"shell": "/usr/sbin/nologin"},
        {"uid": 1001, "gecos": "Kiboto person"},  # machine_accounts.MARK
    ],
)
def test_a_persons_account_named_kibadmin_is_never_taken(monkeypatch, who):
    calls = []
    pw = _account(monkeypatch, **who)
    assert ssh_admin._ours(pw, lambda cmd, timeout=30: calls.append(cmd) or (0, "")) is False
    assert calls == []


def test_a_marked_or_system_kibadmin_is_ours_without_a_change(monkeypatch):
    calls = []
    do = lambda cmd, timeout=30: calls.append(cmd) or (0, "")  # noqa: E731
    assert ssh_admin._ours(_account(monkeypatch, gecos=ssh_admin.MARK), do) is True
    assert ssh_admin._ours(_account(monkeypatch, uid=998, group="nogroup", sudo=()), do) is True
    assert calls == []


def test_the_leftover_account_gets_its_keys(monkeypatch, tmp_path, chowns):
    import pwd

    home = tmp_path / "kibadmin"
    home.mkdir()
    pw = _account(monkeypatch)
    pw.pw_dir = str(home)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "_home", lambda user=ssh_admin.USER: str(home))
    monkeypatch.setattr(pwd, "getpwnam", lambda name: pw)
    monkeypatch.setattr(ssh_admin, "SUDOERS", str(tmp_path / "sudoers"))
    key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKG6+X2gtHXmtlZGvjnELmxq3CJOuJaueYcoMbJUPX2d me@laptop"
    calls = []
    out = ssh_admin.set_keys_here([key], lambda cmd, timeout=30: calls.append(cmd) or (0, ""))
    assert [k["comment"] for k in out["keys"]] == ["me@laptop"]
    assert (home / ".ssh" / "authorized_keys").read_text().startswith("ssh-ed25519 ")
    assert ["usermod", "--comment", ssh_admin.MARK, "kibadmin"] in calls


# --- 3. settings from an off-site backup carry their machine's data key -----------------------------
@pytest.fixture
def offsite(monkeypatch, tmp_path):
    folder = "/var/lib/kiboto/backups/offsite-settings/r1"
    seen = {"staged": [], "adopt": [], "discarded": 0, "order": []}
    held: dict = {"box": None}

    def run_restic(repo, args, timeout=0):
        target = os.path.join(args[args.index("--target") + 1], folder.lstrip("/"))
        os.makedirs(target)
        with open(os.path.join(target, ob.SETTINGS_FILE), "wb") as f:
            f.write(b"KIBAK the settings")
        if held["box"] is not None:
            with open(os.path.join(target, "data-key.recovery"), "w", encoding="utf-8") as f:
                json.dump(held["box"], f)
        return ""

    @contextmanager
    def keyed(text):
        seen["order"].append(("key", text))
        yield

    def restore_archive(f, passphrase="", snapshot=True, staged=False):
        seen["order"].append("staged")
        seen["staged"].append((f.read(), passphrase, staged))
        return {"restored": 12}

    from backend import db_crypto
    from backend.services import box_restore_apps

    monkeypatch.setattr(ob, "get_repo", lambda rid: {"id": rid, "location": "/mnt/usb/r"})
    monkeypatch.setattr(ob, "settings_copies", lambda rid: [{"id": "abcd1234", "time": 5.0, "paths": [folder]}])
    monkeypatch.setattr(ob, "run_restic", run_restic)
    monkeypatch.setattr(ob, "recovery_key", lambda rid: "repo-passphrase")
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(machine_key, "_stretched", lambda key, salt: (key.encode() + salt + b"0" * 32)[:32])
    monkeypatch.setattr(
        machine_key,
        "adopt",
        lambda key, wrapped, do=None, user_id="", password="": seen["adopt"].append((key, user_id)),
    )
    monkeypatch.setattr(db_crypto, "key_for_this_thread", keyed)
    monkeypatch.setattr(backup_engine, "restore_backup_archive", restore_archive)
    monkeypatch.setattr(backup_engine, "discard_staged_restore", lambda d: seen.__setitem__("discarded", 1))
    monkeypatch.setattr(box_restore_apps, "begin", lambda *a: None)
    monkeypatch.setattr(box_restore, "restart_to_apply", lambda: {"restarting": False})
    seen["held"] = held
    held["box"] = machine_key.wrap(DATA_KEY, RECOVERY)  # under the quick stretch above
    return seen


def test_the_settings_wait_for_their_machines_recovery_key(offsite):
    checked = []
    with pytest.raises(box_restore.RecoveryKeyNeeded):
        box_restore.restore_settings("r1", before_staging=lambda: checked.append(1))
    with pytest.raises(ValueError, match="not the recovery key"):
        box_restore.restore_settings("r1", recovery_key="BBBB-CCCC-DDDD-EEEE-FFFF-GGGG")
    assert offsite["staged"] == [] and offsite["adopt"] == [] and checked == []


def test_with_the_recovery_key_the_copy_is_read_with_its_own_data_key_and_the_key_taken(offsite):
    order = offsite["order"]
    out = box_restore.restore_settings(
        "r1",
        recovery_key=RECOVERY.lower().replace("-", " "),
        user_id="u1",
        password="typed",  # gitleaks:allow (a made-up password)
        before_staging=lambda: order.append("password checked"),
    )
    assert out["restored"] == 12
    assert order == ["password checked", ("key", DATA_KEY), "staged"]
    assert offsite["staged"] == [(b"KIBAK the settings", "repo-passphrase", True)]
    assert offsite["adopt"] == [(DATA_KEY, "u1")]


def test_a_password_the_root_service_refuses_stages_nothing(offsite, monkeypatch):
    def refuses(*a, **_kw):
        raise PermissionError("That is not your password.")

    monkeypatch.setattr(machine_key, "adopt", refuses)
    with pytest.raises(PermissionError):
        box_restore.restore_settings("r1", recovery_key=RECOVERY)
    assert offsite["discarded"] == 1


def test_a_copy_from_before_carries_no_key_and_comes_back_as_it_did(offsite):
    offsite["held"]["box"] = None
    box_restore.restore_settings("r1")
    assert offsite["order"] == ["staged"] and offsite["adopt"] == []


def test_the_route_asks_for_the_recovery_key(monkeypatch, client, auth_headers):
    def needs(*a, **_kw):
        raise box_restore.RecoveryKeyNeeded(box_restore.KEY_NEEDED)

    monkeypatch.setattr(box_restore, "restore_settings", needs)
    r = client.post("/api/offsite/repos/r1/restore-settings", json={"snapshot": "latest"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "recovery_key_needed"


def test_the_settings_copy_takes_the_data_key_with_it(monkeypatch, tmp_path):
    monkeypatch.setattr(machine_key, "_stretched", lambda key, salt: (key.encode() + salt + b"0" * 32)[:32])
    wrapped = json.dumps({**machine_key.wrap(DATA_KEY, RECOVERY), "id": machine_key.key_id(DATA_KEY)})
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(machine_key, "wrapped_text", lambda: wrapped)
    monkeypatch.setattr(machine_key, "key_text", lambda do=None: DATA_KEY)
    assert ob.keep_data_key(str(tmp_path)) is True
    kept = tmp_path / "data-key.recovery"
    assert machine_key.unwrap(json.loads(kept.read_text()), RECOVERY) == DATA_KEY
    assert oct(kept.stat().st_mode & 0o777) == "0o600"
    monkeypatch.setattr(machine_key, "key_text", lambda do=None: "e" * 64)  # a box of another key: never stored
    assert ob.keep_data_key(str(tmp_path)) is False and not kept.exists()
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert ob.keep_data_key(str(tmp_path)) is False


# --- 4. the password first; a copy taken in the same second gets its own name ----------------------
def test_a_refused_password_leaves_no_pre_restore_copy(tmp_path, monkeypatch):
    from backend.services import pool_copy, restore_permit

    folder = tmp_path / "found" / "feedfacefeedface-media"
    folder.mkdir(parents=True)
    (folder / pool_copy.WRAPPED).write_text(json.dumps({"v": 1}))
    monkeypatch.setattr(pool_copy, "FOUND", str(tmp_path / "found"))
    monkeypatch.setattr(pool_copy, "_about", lambda f: {"name": "attic", "pool": "x"})
    monkeypatch.setattr(machine_key, "unwrap", lambda box, key: DATA_KEY)
    taken = []
    monkeypatch.setattr(data_snapshot, "take_snapshot", lambda *a, **_kw: taken.append(1) or "/snap")

    def refuses(user_id, password):
        raise PermissionError("That is not your password.")

    monkeypatch.setattr(restore_permit, "ask", refuses)
    with pytest.raises(PermissionError):
        pool_copy.restore("feedfacefeedface-media", RECOVERY, "u1", "wrong")
    assert taken == []


def test_two_copies_in_the_same_second_get_names_of_their_own(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    (data / "identity.json").write_text("{}")
    monkeypatch.setattr(data_snapshot.time, "strftime", lambda fmt, *a: "20261208-101500")
    root = tmp_path / "snaps"
    first = data_snapshot.take_snapshot(str(data), label="pre-restore", root=str(root))
    second = data_snapshot.take_snapshot(str(data), label="pre-restore", root=str(root))
    assert first != second and os.path.basename(second) == "20261208-101500-pre-restore-2"
    assert sorted(os.listdir(root)) == ["20261208-101500-pre-restore", "20261208-101500-pre-restore-2"]


# --- 5. the door's first start: two writers of Samba's checked settings no longer race ---------------
def test_two_writers_of_the_checked_settings_take_turns(tmp_path, monkeypatch):
    from backend.services import samba_trusted

    dest = tmp_path / "kiboto.conf"
    monkeypatch.setattr(samba_trusted, "_read", lambda src: "")
    texts = iter(["[global]\n# one\n", "[global]\n# two\n"])
    lock = threading.Lock()

    def build(*a, **_kw):
        with lock:
            return next(texts), []

    monkeypatch.setattr(samba_trusted, "build", build)
    inside = threading.Event()
    real_open = os.open

    def slow_open(path, *a, **kw):
        fd = real_open(path, *a, **kw)
        if str(path).endswith(".part") and not inside.is_set():
            inside.set()
            other.start()
            other.join(0.3)  # the second writer waits for the first one's turn
        return fd

    monkeypatch.setattr(os, "open", slow_open)
    errors = []

    def write():
        try:
            samba_trusted.write("src", str(dest))
        except OSError as e:
            errors.append(e)

    other = threading.Thread(target=write)
    write()
    other.join(5)
    assert errors == [] and dest.read_text() in ("[global]\n# one\n", "[global]\n# two\n")
