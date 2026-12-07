"""The host door and accounts (ADR 0006): Samba's own accounts kept in root's folder (OS9-DOOR-24),
files of the data folder read by root without following a link and long operations capped
(OS9-DOOR-26), and a new recovery key only on an administrator's password that the door checks
itself, told on the machine's screen and to the household (OS9-DOOR-28)."""

import json
import os
import time

import pytest

from backend import door, fsutil, machine_key, runtime
from backend.passwords import hash_password
from backend.services import admin_verifiers as av
from backend.services import console_screen, host_door, samba_host

RIGHT = "Right-Pass-41"


@pytest.fixture
def copy(tmp_path, monkeypatch):
    monkeypatch.setattr(av, "PATH", str(tmp_path / "etc" / "admin-verifiers.json"))
    monkeypatch.setattr(av, "SEEDED", str(tmp_path / "etc" / "admin-verifiers.seeded"))
    (tmp_path / "etc").mkdir()
    (tmp_path / "etc" / "admin-verifiers.seeded").write_text("1\n")
    av.clear()
    av.record_here("add", "u1", "admin", hash_password(RIGHT), "", "")
    yield tmp_path
    av.clear()


@pytest.fixture
def keys(copy, tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(machine_key, "DIR", str(tmp_path / "keys"))
    done, drawn = [], []
    monkeypatch.setattr(machine_key, "_renew_here", lambda do=None: done.append("renew") or True)
    monkeypatch.setattr(machine_key, "_adopt_here", lambda key, box, do=None: done.append("adopt") or "chip")
    monkeypatch.setattr(host_door, "_replace_key", lambda: done.append("replace") or {"ok": True, "pools": {}})
    monkeypatch.setattr(console_screen, "refresh_here", lambda: drawn.append(1) or True)
    return done, drawn


def _call(op, **args):
    return host_door.handle({"op": op, "args": args}, 0)


# --- DOOR-28: the recovery key ---------------------------------------------------------------------------
def test_the_door_makes_a_new_recovery_key_only_on_an_administrators_password(keys):
    done, drawn = keys
    for who, password in (("u1", "wrong"), ("u1", ""), ("u2", RIGHT), ("", RIGHT)):
        reply = _call("keys.renew", user_id=who, password=password)
        assert reply["ok"] is False and reply["kind"] == "permission", (who, reply)
    assert _call("keys.replace", user_id="u1", password="wrong")["ok"] is False
    box = {"v": 1}
    assert _call("keys.adopt", data_key="a" * 64, box=box, user_id="u1", password="nope")["ok"] is False
    assert done == [] and drawn == [] and machine_key.recovery_changed_at() == 0.0
    assert _call("keys.renew", user_id="u1", password=RIGHT) == {"ok": True, "result": True}
    assert _call("keys.replace", user_id="u1", password=RIGHT)["ok"] is True
    assert _call("keys.adopt", data_key="a" * 64, box=box, user_id="u1", password=RIGHT)["ok"] is True
    assert done == ["renew", "replace", "adopt"] and len(drawn) == 3
    assert time.time() - machine_key.recovery_changed_at() < 60


def test_wrong_passwords_for_the_key_make_the_account_wait(keys):
    for _ in range(av.TRIES):
        _call("keys.renew", user_id="u1", password="wrong")
    reply = _call("keys.renew", user_id="u1", password=RIGHT)
    assert reply["ok"] is False and "Too many" in reply["error"] and keys[0] == []


def test_a_copy_never_filled_takes_no_word_for_the_key(keys, monkeypatch):
    os.remove(av.PATH)
    os.remove(av.SEEDED)
    monkeypatch.setattr(av, "_from_database", lambda: {})
    reply = _call("keys.renew", user_id="u1", password=RIGHT)
    assert reply["ok"] is False and "not ready" in reply["error"] and keys[0] == []


def test_the_machines_screen_says_the_key_changed_for_two_weeks(keys, monkeypatch):
    assert console_screen.recovery_line() == ""
    machine_key.note_recovery_changed()
    assert "changed" in console_screen.recovery_line() and "if nobody here did that" in console_screen.recovery_line()
    old = time.time() - (machine_key.RECOVERY_SHOWN_DAYS + 1) * 86400
    monkeypatch.setattr(machine_key, "_state", lambda: {"recovery_changed_at": old})
    assert machine_key.recovery_changed_at() == 0.0 and console_screen.recovery_line() == ""
    monkeypatch.setattr(machine_key, "recovery_changed_at", lambda: (_ for _ in ()).throw(OSError("gone")))
    assert console_screen.recovery_line() == ""


def test_a_drawing_that_fails_never_undoes_the_new_key(keys, monkeypatch):
    monkeypatch.setattr(console_screen, "refresh_here", lambda: (_ for _ in ()).throw(OSError("no tty")))
    assert _call("keys.renew", user_id="u1", password=RIGHT)["ok"] is True and keys[0] == ["renew"]


@pytest.fixture
def page(monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr("backend.api.machine.confirm_or_raise", lambda *a, **k: None)
    monkeypatch.setattr(machine_key, "status", lambda do=None: {"managed": True, "to_write_down": True})
    monkeypatch.setattr("backend.services.pool_copy.refresh_key_boxes", lambda: None)
    told = []
    monkeypatch.setattr("backend.services.notifications.send_notification", lambda *a, **k: told.append((a, k)) or {})
    return told


def test_the_page_asks_for_your_password_and_the_door_decides(page, client, auth_headers, monkeypatch):
    sent = []

    def renew(do=None, user_id="", password=""):
        sent.append((user_id, password))
        if password != RIGHT:
            raise PermissionError("The password is not right.")
        return True

    monkeypatch.setattr(machine_key, "renew_recovery_key", renew)
    url = "/api/system/machine/key/new-recovery-key"
    r = client.post(url, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "admin_password_needed" and sent == []
    r = client.post(url, headers=auth_headers, json={"current_password": "wrong"})
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed" and page == []
    r = client.post(url, headers=auth_headers, json={"current_password": RIGHT})
    assert r.status_code == 200 and sent[-1][1] == RIGHT and sent[-1][0]
    ((args, kw),) = page
    assert args[0] == "Recovery key changed" and kw["text"]["title_key"] == "alert.recovery_key_changed.title"


def test_replacing_the_key_takes_your_password_too(page, client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        machine_key,
        "replace_data_key",
        lambda do=None, user_id="", password="": (_ for _ in ()).throw(
            PermissionError("Too many wrong passwords: wait a few minutes, then try again.")
        ),
    )
    url = "/api/system/machine/key/replace"
    assert client.post(url, headers=auth_headers).status_code == 409
    r = client.post(url, headers=auth_headers, json={"current_password": "x"})
    assert r.status_code == 429 and page == []


def test_settings_brought_back_with_a_refused_password_are_dropped(page, client, auth_headers, monkeypatch, tmp_path):
    from backend.services import backup_engine, pool_copy

    monkeypatch.setattr(machine_key, "active", lambda: True)
    data = tmp_path / "data"
    (data / backup_engine.STAGED_RESTORE_DIR).mkdir(parents=True)
    monkeypatch.setattr(pool_copy, "DATA_DIR", str(data))

    def restore(key, typed, user_id="", password=""):
        if password != RIGHT:
            try:
                raise PermissionError("The password is not right.")
            finally:
                backup_engine.discard_staged_restore(str(data))
        return {"restored": 1, "name": "attic", "pool": "tank"}

    monkeypatch.setattr(pool_copy, "restore", restore)
    url = "/api/system/settings-copy/restore"
    r = client.post(url, headers=auth_headers, json={"key": "abc-tank", "recovery_key": "K", "current_password": "x"})
    assert r.status_code == 403 and not (data / backup_engine.STAGED_RESTORE_DIR).exists() and page == []


def test_restore_drops_what_it_staged_when_the_door_refuses(tmp_path, monkeypatch):
    from backend.services import backup_engine, pool_copy

    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(pool_copy, "DATA_DIR", str(data))
    monkeypatch.setattr(pool_copy, "FOUND", str(tmp_path / "found"))
    folder = tmp_path / "found" / "feedfacefeedface-tank"
    folder.mkdir(parents=True)
    (folder / pool_copy.ARCHIVE).write_bytes(b"archive")
    (folder / pool_copy.WRAPPED).write_text(json.dumps({"v": 1}))
    monkeypatch.setattr(pool_copy, "_about", lambda f: {"name": "attic", "pool": "tank", "install": "x"})
    monkeypatch.setattr(machine_key, "tidy", lambda typed: "K")
    monkeypatch.setattr(machine_key, "unwrap", lambda box, key: "k" * 64)
    monkeypatch.setattr("backend.services.data_snapshot.take_snapshot", lambda *a, **k: "/snap")

    def staged(f, **kw):
        (data / backup_engine.STAGED_RESTORE_DIR).mkdir()
        return {"restored": 1}

    monkeypatch.setattr(backup_engine, "restore_backup_archive", staged)

    def refused(key, box, do=None, user_id="", password=""):
        raise PermissionError("The password is not right.")

    monkeypatch.setattr(machine_key, "adopt", refused)
    with pytest.raises(PermissionError):
        pool_copy.restore("feedfacefeedface-tank", "typed", "u1", "wrong")
    assert not (data / backup_engine.STAGED_RESTORE_DIR).exists()
    assert not (data / pool_copy.ADOPT_FLAG).exists()


# --- DOOR-24: Samba's private folder -------------------------------------------------------------------
@pytest.fixture
def samba(tmp_path, monkeypatch):
    monkeypatch.setattr(samba_host, "PRIVATE_DIR", str(tmp_path / "var" / "kiboto-samba" / "private"))
    src = tmp_path / "data" / "samba" / "private"
    src.mkdir(parents=True)
    (src / "passdb.tdb").write_bytes(b"accounts")
    (src / "secrets.tdb").write_bytes(b"secrets")
    (tmp_path / "elsewhere").write_text("someone else's")
    (src / "linked.tdb").symlink_to(tmp_path / "elsewhere")
    os.link(tmp_path / "elsewhere", src / "second-name.tdb")
    os.mkfifo(src / "pipe.tdb")
    (src / "msg.sock").mkdir()
    pointed = []
    monkeypatch.setattr(
        samba_host, "point_samba_here", lambda conf, door_ok=True, **_kw: pointed.append((conf, door_ok))
    )
    return tmp_path / "data" / "samba", pointed


def test_sambas_accounts_move_once_into_roots_own_folder(samba):
    samba_dir, pointed = samba
    ran = []
    assert samba_host.move_private_once(str(samba_dir), lambda cmd, **k: ran.append(cmd) or (0, "", "")) is True
    dest = samba_host.PRIVATE_DIR
    assert sorted(os.listdir(dest)) == ["passdb.tdb", "secrets.tdb"]  # never a link, a pipe or a second name
    with open(os.path.join(dest, "passdb.tdb"), "rb") as f:
        assert f.read() == b"accounts"
    assert oct(os.stat(dest).st_mode & 0o777) == "0o700"
    assert oct(os.stat(os.path.join(dest, "secrets.tdb")).st_mode & 0o777) == "0o600"
    assert ["systemctl", "stop", "smbd"] in ran and ran[-1] == ["systemctl", "start", "smbd"]
    assert pointed == [(str(samba_dir / "smb.conf"), False)]
    assert (samba_dir / "private" / "passdb.tdb").exists()  # kept for a version gone back to
    assert samba_host.move_private_once(str(samba_dir), lambda cmd, **k: (0, "", "")) is False


def test_a_link_in_place_of_sambas_folder_moves_nothing(samba, tmp_path):
    samba_dir, _ = samba
    os.rename(samba_dir / "private", tmp_path / "real")
    (samba_dir / "private").symlink_to(tmp_path / "real")
    (tmp_path / "var" / "kiboto-samba").mkdir(parents=True)
    os.mkdir(samba_host.PRIVATE_DIR + ".new")  # an earlier start's, half made
    assert samba_host.move_private_once(str(samba_dir), lambda cmd, **k: (3, "", "")) is True
    assert os.listdir(samba_host.PRIVATE_DIR) == []


def test_smbd_is_told_roots_folder_only_by_the_door(samba, monkeypatch):
    samba_dir, _ = samba
    assert f"private dir = {samba_dir / 'private'}" in samba_host.global_lines(str(samba_dir))[0]
    monkeypatch.setenv(door.IN_DOOR, "1")
    assert samba_host.private_dir(str(samba_dir)) == str(samba_dir / "private")  # not moved yet
    os.makedirs(samba_host.PRIVATE_DIR)
    assert samba_host.global_lines(str(samba_dir))[0].endswith(samba_host.PRIVATE_DIR)


def test_the_door_moves_sambas_accounts_at_its_start(monkeypatch):
    monkeypatch.setattr(samba_host, "active", lambda: False)
    assert host_door.samba_private_at_start() is False
    monkeypatch.setattr(samba_host, "active", lambda: True)
    monkeypatch.setattr(samba_host, "move_private_once", lambda d: (_ for _ in ()).throw(OSError("read-only")))
    assert host_door.samba_private_at_start() is False
    monkeypatch.setattr(samba_host, "move_private_once", lambda d: d.endswith("samba"))
    assert host_door.samba_private_at_start() is True


# --- DOOR-26: root's reads, and long operations ------------------------------------------------------------
def test_root_reads_a_settings_file_never_through_a_link_or_a_pipe(tmp_path, monkeypatch):
    monkeypatch.setenv(door.IN_DOOR, "1")
    good = tmp_path / "good.json"
    good.write_text('{"a": 1}')
    (tmp_path / "secret").write_text('{"root": true}')
    (tmp_path / "link.json").symlink_to(tmp_path / "secret")
    os.mkfifo(tmp_path / "pipe.json")
    (tmp_path / "broken.json").write_text("{nope")
    assert fsutil.read_json(str(good), {}) == {"a": 1}
    for name in ("link.json", "pipe.json", "broken.json", "missing.json"):
        assert fsutil.read_json(str(tmp_path / name), "dflt") == "dflt", name
    assert (tmp_path / "broken.json").exists()  # root moves nothing of the web process's
    monkeypatch.setattr(fsutil, "READ_JSON_MAX", 4)
    assert fsutil.read_json(str(good), "big") == "big"


def test_other_files_root_reads_are_read_the_same_way(tmp_path, monkeypatch):
    from backend.services import nas_name, security_updates

    os.mkfifo(tmp_path / console_screen.UPDATES_NOTE)
    assert "not checked yet" in console_screen.updates_line(str(tmp_path))
    (tmp_path / "choice.json").symlink_to(tmp_path / "missing")
    monkeypatch.setattr(security_updates, "_choice_file", lambda: str(tmp_path / "choice.json"))
    monkeypatch.setenv("KIBOTO_SECURITY_UPDATES", "1")
    assert isinstance(security_updates.on(), bool)
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    monkeypatch.setattr(nas_name.legacy_names, "moved", lambda d, new, old: str(tmp_path / "pipe-marker"))
    os.mkfifo(tmp_path / "pipe-marker")
    assert nas_name.device_seed() == ""


def test_a_long_operation_never_takes_every_place_of_the_door(monkeypatch):
    started = []
    op = host_door.Operation(
        lambda seconds: started.append(seconds) or "done", {"seconds": host_door.NUMBER}, at_once=1
    )
    monkeypatch.setitem(host_door.OPERATIONS, "test.wait", op)
    assert op.gate.acquire(blocking=False)  # one runs now
    reply = _call("test.wait", seconds=5)
    assert reply["ok"] is False and "at once" in reply["error"] and started == []
    op.gate.release()
    assert _call("test.wait", seconds=5) == {"ok": True, "result": "done"}
    failing = host_door.Operation(lambda: (_ for _ in ()).throw(OSError("no")), {}, at_once=1)
    monkeypatch.setitem(host_door.OPERATIONS, "test.fails", failing)
    assert _call("test.fails")["ok"] is False and _call("test.fails")["error"] == "no"  # its place given back
    for name, most in (("update.back", 1), ("merge.add", 1), ("tier.move", 2), ("button.wait", 2)):
        assert host_door.OPERATIONS[name].at_once == most
