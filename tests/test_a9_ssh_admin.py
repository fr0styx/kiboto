"""A9: SSH keys go on an administrator account of their own (kibadmin), never root's; saving them
asks for the password and the second sign-in step again."""

import os
import pwd
from types import SimpleNamespace

import pytest

from backend import runtime
from backend.services import ssh_admin

KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIKG6+X2gtHXmtlZGvjnELmxq3CJOuJaueYcoMbJUPX2d me@laptop"


def test_a_public_key_is_checked_and_its_fingerprint_read():
    k = ssh_admin.parse_key(KEY)
    assert k["type"] == "ssh-ed25519" and k["comment"] == "me@laptop" and k["fingerprint"].startswith("SHA256:")
    for bad in (
        "",
        "hello",
        'command="rm -rf /" ' + KEY,  # options are refused: plain keys only
        "ssh-ed25519 notbase64!!",
        "ssh-rsa " + KEY.split()[1],  # the blob says ed25519
        KEY + " bad;comment",
    ):
        with pytest.raises(ValueError):
            ssh_admin.parse_key(bad)
    with pytest.raises(ValueError):
        ssh_admin.parse_keys([KEY] * 21)


def test_the_account_is_made_once_with_no_password_and_exactly_these_keys(tmp_path, monkeypatch):
    home = tmp_path / "kibadmin"
    made = {"home": ""}
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "_home", lambda user=ssh_admin.USER: made["home"])
    me = os.getuid(), os.getgid()
    monkeypatch.setattr(pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=me[0], pw_gid=me[1], pw_dir=str(home)))
    monkeypatch.setattr(ssh_admin, "SUDOERS", str(tmp_path / "sudoers"))
    calls = []

    def do(cmd, timeout=30):
        calls.append(cmd)
        if cmd[0] == "useradd":
            home.mkdir()
            made["home"] = str(home)
        return 0, ""

    out = ssh_admin.set_keys_here([KEY, ""], do)
    assert (
        calls[0][:3] == ["useradd", "--system", "--create-home"]  # below the people's range
        and "sudo" in calls[0]
        and calls[0][-3:] == ["--comment", ssh_admin.MARK, "kibadmin"]
        and ["passwd", "--lock", "kibadmin"] in calls
    )
    assert [k["comment"] for k in out["keys"]] == ["me@laptop"]
    auth = home / ".ssh" / "authorized_keys"
    assert oct(auth.stat().st_mode & 0o777) == "0o600" and oct((home / ".ssh").stat().st_mode & 0o777) == "0o700"
    assert (tmp_path / "sudoers").read_text() == "kibadmin ALL=(ALL) NOPASSWD:ALL\n"
    calls.clear()
    out = ssh_admin.set_keys_here([], do)  # no keys: nobody signs in as it
    assert out["keys"] == [] and not any(c[0] == "useradd" for c in calls) and auth.read_text() == ""


def test_a_link_left_in_the_home_is_not_followed(tmp_path, monkeypatch):
    home = tmp_path / "kibadmin"
    (home / ".ssh").mkdir(parents=True)
    target = tmp_path / "elsewhere"
    target.write_text("keep me")
    os.symlink(target, home / ".ssh" / "authorized_keys.kiboto-new")
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "_home", lambda user=ssh_admin.USER: str(home))
    me = os.getuid(), os.getgid()
    monkeypatch.setattr(pwd, "getpwnam", lambda name: SimpleNamespace(pw_uid=me[0], pw_gid=me[1], pw_dir=str(home)))
    monkeypatch.setattr(ssh_admin, "SUDOERS", str(tmp_path / "sudoers"))
    with pytest.raises(OSError):
        ssh_admin.set_keys_here([KEY], lambda cmd, timeout=30: (0, ""))
    assert target.read_text() == "keep me"


def test_off_kiboto_os_nothing_is_written():
    with pytest.raises(ValueError):
        ssh_admin.set_keys_here([KEY], lambda cmd, timeout=30: (0, ""))


def test_the_door_knows_both_operations():
    from backend.services import host_door

    assert "host.ssh_admin_keys" not in host_door.OPERATIONS
    assert set(host_door.OPERATIONS["host.ssh_admin_keys_ticket"].args) == {"lines", "ticket", "user_id"}
    assert host_door.OPERATIONS["host.ssh_admin_status"].args == {}


def test_saving_asks_for_the_password_again(monkeypatch, client, auth_headers):
    saved = []
    monkeypatch.setattr(ssh_admin, "set_keys", lambda lines, *a: saved.append(lines) or {"keys": []})
    monkeypatch.setattr(ssh_admin, "status", lambda: {"user": "kibadmin", "account": False, "keys": []})
    url = "/api/system/machine/ssh-admin"
    assert client.get(url, headers=auth_headers).json()["user"] == "kibadmin"
    bad = client.put(url, json={"keys": [KEY], "current_password": "wrong-password-x"}, headers=auth_headers)
    assert bad.status_code == 403 and saved == []
    good = client.put(url, json={"keys": [KEY], "current_password": "admin"}, headers=auth_headers)
    assert good.status_code == 200 and saved == [[KEY]]


def test_a_bad_key_is_refused_before_the_root_service_hears_of_it(monkeypatch):
    from backend import door

    monkeypatch.setattr(door, "via", lambda *a, **k: pytest.fail("reached the root service"))
    with pytest.raises(ValueError):
        ssh_admin.set_keys(["nonsense"])


def test_a_persons_account_named_kibadmin_gets_no_keys(monkeypatch, tmp_path):
    """A10: a person named kibadmin (made before such names were refused) is not the admin account."""
    import pwd

    from backend import runtime
    from backend.services import ssh_admin

    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(ssh_admin, "_home", lambda user=ssh_admin.USER: str(tmp_path))
    for uid, shell in ((20005, "/bin/bash"), (1001, "/usr/sbin/nologin")):
        monkeypatch.setattr(
            pwd,
            "getpwnam",
            lambda name, u=uid, s=shell: SimpleNamespace(pw_uid=u, pw_gid=100, pw_dir=str(tmp_path), pw_shell=s),
        )
        with pytest.raises(ValueError, match="a person's"):
            ssh_admin.set_keys_here([], do=lambda cmd: (0, ""))


def test_names_of_the_machines_own_accounts_are_refused_on_kiboto_os(monkeypatch):
    import pwd

    from backend import runtime, users_db
    from backend.errors import SaidError

    def getpw(name):
        if name in ("sshd", "backup", "ana2"):
            return SimpleNamespace(pw_uid={"sshd": 105, "backup": 34, "ana2": 20002}[name])
        raise KeyError(name)

    monkeypatch.setattr(pwd, "getpwnam", getpw)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    for name in ("sshd", "Backup", "kibadmin", "kiboto", "root"):
        with pytest.raises(SaidError):
            users_db.checked_username(name)
    assert users_db.checked_username("ana2") == "ana2"  # a person's own account from before
    assert users_db.checked_username("cleo") == "cleo"
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    assert users_db.checked_username("backup") == "backup"  # elsewhere the machine's accounts are not Kiboto's


def test_a_passkey_account_is_asked_for_a_code_and_each_try_is_logged(monkeypatch, client, auth_headers):
    """C3-4: a passkey can't be asked again here, so the password alone set the keys."""
    from backend import users_db
    from backend.services import passkeys

    saved, logged = [], []
    monkeypatch.setattr(ssh_admin, "set_keys", lambda lines, *a: saved.append(lines) or {"keys": []})
    monkeypatch.setattr(users_db, "log_security_event", lambda kind, status, **k: logged.append((kind, status)))
    url = "/api/system/machine/ssh-admin"
    monkeypatch.setattr(passkeys, "has_passkeys", lambda user_id: True)
    r = client.put(url, json={"keys": [KEY], "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.ssh_admin_needs_code" and saved == []
    monkeypatch.setattr(passkeys, "has_passkeys", lambda user_id: False)
    assert client.put(url, json={"keys": [KEY], "current_password": "nope-x"}, headers=auth_headers).status_code == 403
    assert client.put(url, json={"keys": [KEY], "current_password": "admin"}, headers=auth_headers).status_code == 200
    assert logged == [("machine.ssh_admin_keys", s) for s in ("failure", "failure", "success")]
