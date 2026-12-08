"""E11: SFTP's port and ways to sign in, set from the SFTP dialog.

The password and key switches were saved but nothing read them: the rclone auth proxy took both
always. The SFTP front now tells the proxy it serves SFTP, and the proxy follows the setting, so
passwords can be turned off and only keys sign in. WebDAV, which shares the proxy, is unchanged.
"""

import io
import json
import sys

import pytest

from backend.services import rclone_auth_proxy as proxy
from backend.services import sftp_engine, sftp_front

LINE = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyDataForTheTestOnly e11@laptop"
BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyDataForTheTestOnly"


@pytest.fixture
def sftp_home(tmp_path, monkeypatch):
    from backend import config
    from backend.services import login_lockout

    data = tmp_path / "data"
    (data / "sftp").mkdir(parents=True)
    (tmp_path / "storage" / "docs").mkdir(parents=True)
    (data / "sftp" / "users.json").write_text(
        json.dumps([{"username": "e11", "password": "e11-Secret-1", "pubkey": LINE, "shares": ["docs"]}])
    )
    monkeypatch.setattr(config, "DATA_DIR", str(data))
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "storage"))
    monkeypatch.setattr(proxy, "safe_serve_root", lambda path, pool: path)
    monkeypatch.setattr(login_lockout, "remaining", lambda key, **_kw: 0)
    monkeypatch.setattr(login_lockout, "register_failure", lambda key, **_kw: None)
    monkeypatch.setattr(login_lockout, "clear", lambda key: None)
    monkeypatch.setattr(proxy, "_note_failure", lambda: None)
    return data


def _sign_in(monkeypatch, argv, **req):
    monkeypatch.setattr(sys, "argv", argv)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"user": "e11", **req})))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    with pytest.raises(SystemExit) as end:
        proxy.main()
    return end.value.code in (0, None)


def test_the_sftp_front_tells_the_proxy_it_serves_sftp():
    cmd = sftp_front.rclone_command(2223, "/tmp/cache")
    assert cmd[cmd.index("--auth-proxy") + 1].endswith("rclone_auth_proxy.py sftp")


def test_with_passwords_off_only_keys_sign_in_over_sftp(sftp_home, monkeypatch):
    (sftp_home / "sftp" / "config.json").write_text(json.dumps({"allow_password_auth": False}))
    sftp = ["rclone_auth_proxy.py", "sftp"]
    assert not _sign_in(monkeypatch, sftp, **{"pass": "e11-Secret-1"})
    assert _sign_in(monkeypatch, sftp, public_key=BLOB)
    # WebDAV shares the proxy and keeps its passwords
    assert _sign_in(monkeypatch, ["rclone_auth_proxy.py"], **{"pass": "e11-Secret-1"})


def test_with_keys_off_only_passwords_sign_in_over_sftp(sftp_home, monkeypatch):
    (sftp_home / "sftp" / "config.json").write_text(json.dumps({"allow_pubkey_auth": False}))
    sftp = ["rclone_auth_proxy.py", "sftp"]
    assert not _sign_in(monkeypatch, sftp, public_key=BLOB)
    assert _sign_in(monkeypatch, sftp, **{"pass": "e11-Secret-1"})


def test_a_missing_or_broken_setting_keeps_both_ways(sftp_home):
    assert proxy.sign_in_ways(["p", "sftp"]) == (True, True)
    (sftp_home / "sftp" / "config.json").write_text("{not json")
    assert proxy.sign_in_ways(["p", "sftp"]) == (True, True)
    (sftp_home / "sftp" / "config.json").write_text("[1]")
    assert proxy.sign_in_ways(["p", "sftp"]) == (True, True)


def test_the_dialog_reads_and_saves_the_settings(client, auth_headers, tmp_path, monkeypatch):
    monkeypatch.setattr(sftp_engine, "SFTP_DIR", str(tmp_path))
    monkeypatch.setattr(sftp_engine, "SFTP_CONFIG_FILE", str(tmp_path / "config.json"))
    monkeypatch.setattr(sftp_engine, "SFTP_CONF_FILE", str(tmp_path / "sshd_config"))
    restarts = []
    engine = sftp_engine.get_sftp_engine()
    monkeypatch.setattr(engine, "forget_sign_ins", lambda: restarts.append(1) or True)
    assert client.get("/api/sftp/config", headers=auth_headers).json() == {
        "port": 2222,
        "allow_password_auth": True,
        "allow_pubkey_auth": True,
    }
    r = client.post("/api/sftp/config", json={"port": 2300, "allow_password_auth": False}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["restarted"] is True and restarts == [1]
    assert r.json()["config"] == {"port": 2300, "allow_password_auth": False, "allow_pubkey_auth": True}
    # with passwords already off, keys off too would leave nobody a way in
    r = client.post("/api/sftp/config", json={"allow_pubkey_auth": False}, headers=auth_headers)
    assert r.status_code == 400 and "nobody could sign in" in r.text
    assert client.get("/api/sftp/config", headers=auth_headers).json()["allow_pubkey_auth"] is True
    assert client.post("/api/sftp/config", json={"port": 80}, headers=auth_headers).status_code in (400, 422)
    # the setting the dialog cannot change: turning SFTP on and off stays with its own switch
    client.post("/api/sftp/config", json={"enabled": True}, headers=auth_headers)
    assert json.loads((tmp_path / "config.json").read_text()).get("enabled") in (None, False)
