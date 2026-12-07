"""Addresses that are never blocked by hand (the reader's own, the reverse proxy's, the NAS's), what a
lost phone takes with it (passkeys, alerts), what "This wasn't me" lists, failed sign-ins in My
activity, and the root password over SSH from the machine's own IPv6 network before setup is done."""

import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from starlette.requests import Request

from backend.users_db import create_user, get_user_by_username, users_db_session

ROOT = Path(__file__).resolve().parents[1]


def _request(peer: str, forwarded: str = "") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "method": "GET", "path": "/", "client": (peer, 1234), "headers": headers})


@pytest.fixture
def nas(monkeypatch):
    from backend.services import ssrf_guard

    monkeypatch.setattr(ssrf_guard, "own_addresses", lambda *a, **_kw: {"192.0.2.5", "2001:db8::5"})


def test_own_proxy_and_nas_addresses_are_told_apart(nas, monkeypatch):
    from backend.api.security import own_address_judge

    judge = own_address_judge(_request("192.0.2.10"))
    assert judge("192.0.2.10") == "self" and judge("192.0.2.5") == "nas" and judge("2001:db8:0::5") == "nas"
    assert judge("192.0.2.11") == "" and judge("not an address") == ""
    monkeypatch.setattr("backend.auth.is_ip_in_trusted_proxies", lambda ip, *a, **_kw: ip == "192.0.2.30")
    behind = own_address_judge(_request("192.0.2.30", "192.0.2.40"))
    assert behind("192.0.2.40") == "self" and behind("192.0.2.30") == "proxy" and behind("192.0.2.10") == ""


def test_the_server_refuses_to_block_the_nas_and_the_activity_hides_the_button(client, auth_headers, nas, monkeypatch):
    from backend.services import activity_timeline, ip_block

    r = client.post("/api/security/ip-blocks", json={"ip": "192.0.2.5"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "block_own_address" and r.json()["kind"] == "nas"
    assert r.json()["text"]["msg_key"] == "srv.block_own_nas"
    assert not ip_block.is_blocked("192.0.2.5")
    r = client.post("/api/security/ip-blocks", json={"ip": "192.0.2.77", "hours": 1}, headers=auth_headers)
    assert r.status_code == 200 and ip_block.is_blocked("192.0.2.77")
    ip_block.unblock("192.0.2.77")
    rows = {"items": [{"address": "192.0.2.5"}, {"address": "192.0.2.9"}, {"address": ""}], "next": None}
    monkeypatch.setattr(activity_timeline, "page", lambda *a, **_kw: rows)
    items = client.get("/api/activity", headers=auth_headers).json()["items"]
    assert items[0]["no_block"] == "nas" and "no_block" not in items[1] and "no_block" not in items[2]


# --- a lost phone ------------------------------------------------------------------------------


def _person(client, name):
    user = get_user_by_username(name) or create_user(name, name, "Kid-Pass-123!", role_id="share_user")
    token = client.post("/api/auth/login", json={"username": name, "password": "Kid-Pass-123!"}).json()["token"]
    return user, {"Authorization": f"Bearer {token}"}


def _passkey(user_id: str, name: str = "Phone") -> None:
    with users_db_session() as conn:
        conn.execute(
            "INSERT INTO passkeys (id, user_id, credential_id, credential, rp_id, name, created_at, portal_only) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (secrets.token_hex(8), user_id, secrets.token_bytes(16), b"x", "localhost", name, time.time(), 0),
        )


@pytest.fixture
def subs(tmp_path, monkeypatch):
    from backend.services import web_push as wp

    monkeypatch.setattr(wp, "SUBS_FILE", str(tmp_path / "subs.json"))
    return wp


def test_a_lost_phone_takes_its_passkeys_and_alerts_with_it(client, auth_headers, subs, monkeypatch):
    from backend.services import passkeys

    told = []
    monkeypatch.setattr(
        "backend.services.notifications.notify_person", lambda who, title, msg, **_kw: told.append(msg) or True
    )
    user, _ = _person(client, "d5_lost")
    _passkey(user["id"])
    subs._save_subs({"https://push.example/1": {"user": "d5_lost"}, "https://push.example/2": {"user": "sam"}})
    r = client.post(
        f"/api/users/{user['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False, "remove_passkeys": True},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["passkeys_removed"] == 1 and r.json()["alert_devices_removed"] == 1
    assert passkeys.list_for(user["id"]) == [] and list(subs._load_subs()) == ["https://push.example/2"]
    assert "Your passkeys were removed" in told[-1] and "Alerts to your devices were stopped" in told[-1]
    nothing = client.post(
        f"/api/users/{user['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False},
        headers=auth_headers,
    )
    assert nothing.status_code == 400 and nothing.json()["error"] == "nothing_chosen"


def test_this_wasnt_me_lists_what_else_signs_in(client, auth_headers):
    from backend.users_db import create_scoped_api_token, enable_user_mfa

    user, headers = _person(client, "d5_ways")
    _passkey(user["id"], "Laptop")
    create_scoped_api_token(user["id"], "Backup script", ["shares:read"])
    ways = client.get("/api/auth/me/ways-in", headers=headers).json()
    assert [k["name"] for k in ways["passkeys"]] == ["Laptop"] and ways["smb"] == "account"
    assert [t["name"] for t in ways["tokens"]] == ["Backup script"]
    assert all(set(t) == {"id", "name", "created_at", "last_used_at"} for t in ways["tokens"])
    enable_user_mfa(user["id"], "JBSWY3DPEHPK3PXP", [])
    assert client.get("/api/auth/me/ways-in", headers=headers).json()["smb"] == "own"


def test_failed_sign_ins_show_in_my_activity(client):
    user, headers = _person(client, "d5_fail")
    assert client.post("/api/auth/login", json={"username": "d5_fail", "password": "wrong"}).status_code == 401
    items = client.get("/api/activity/mine?category=signins", headers=headers).json()["items"]
    assert any(i["kind"] == "auth.login.failure" and i["result"] == "refused" for i in items), items


def test_failed_smb_sign_ins_name_the_account(monkeypatch):
    from backend.services import smb_signins

    user = get_user_by_username("d5_smb") or create_user("d5_smb", "S", "Kid-Pass-123!", role_id="share_user")
    logged = []
    monkeypatch.setattr(smb_signins, "new_failures", lambda path: [{"ip": "192.0.2.8", "user": "d5_smb"}])
    monkeypatch.setattr("backend.services.ip_block.record_auth_failure", lambda *a, **_kw: False)
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **kw: logged.append(kw))
    assert smb_signins.check_once("/nowhere") == 1
    assert logged[-1]["actor_id"] == user["id"]


# --- SSH from the machine's own IPv6 network -----------------------------------------------------

LATE = (ROOT / "packaging" / "image" / "late.sh").read_text(encoding="utf-8")
SCRIPT = LATE[LATE.index("<<'LANSSH'\n") + 11 : LATE.index("\nLANSSH\n")]
ROUTES = """2001:db8:1::/64 dev enp1s0 proto ra metric 100 pref medium
2001:db8:2::/64 dev enp2s0 proto kernel metric 256 pref medium
2001:db8:9::/64 via fe80::1 dev enp1s0 metric 1024
2001:db8:d0::/64 dev docker0 proto kernel metric 256
2001:db8:e0::/64 dev wg0 proto kernel metric 256
2000::/3 dev enp1s0 metric 1024
fd00:1::/64 dev enp1s0 proto kernel metric 256
fe80::/64 dev enp1s0 proto kernel metric 256
default via fe80::1 dev enp1s0 proto ra metric 100
"""
BASE = "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16,::1,fe80::/10,fc00::/7"


def _run(tmp_path, done=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (tmp_path / "routes").write_text(ROUTES, encoding="utf-8")
    (bin_dir / "ip").write_text(f'#!/bin/sh\ncat "{tmp_path}/routes"\n', encoding="utf-8")
    (bin_dir / "systemctl").write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/systemctl.log"\n', encoding="utf-8")
    for f in ("ip", "systemctl"):
        os.chmod(bin_dir / f, 0o755)  # noqa: S103 - a test's own fake commands
    conf = tmp_path / "kiboto.conf"
    if not conf.exists():
        conf.write_text(
            f"PermitRootLogin prohibit-password\nMatch Address {BASE}\n\tPermitRootLogin yes\nMatch all\n",
            encoding="utf-8",
        )
    if done:
        (tmp_path / "00-sign-in.conf").write_text("x", encoding="utf-8")
    env = {
        "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
        "KIBOTO_SSH_CONF": str(conf),
        "KIBOTO_SSH_DONE": str(tmp_path / "00-sign-in.conf"),
    }
    subprocess.run(["sh", "-c", SCRIPT], check=True, env=env)  # noqa: S603,S607
    log = tmp_path / "systemctl.log"
    return conf.read_text(encoding="utf-8").splitlines(), (log.read_text(encoding="utf-8") if log.exists() else "")


@pytest.mark.skipif(not shutil.which("sh") or not shutil.which("paste"), reason="no shell")
def test_the_machines_own_global_ipv6_prefixes_are_home_before_setup(tmp_path):
    lines, log = _run(tmp_path)
    assert lines[1] == f"Match Address {BASE},2001:db8:1::/64,2001:db8:2::/64"  # not routed, bridged or tunnelled
    assert lines[0] == "PermitRootLogin prohibit-password" and lines[2] == "\tPermitRootLogin yes"
    assert "try-reload-or-restart ssh.service" in log
    again, log2 = _run(tmp_path)
    assert again == lines and log2 == log  # nothing changed: sshd is left alone
    after, log3 = _run(tmp_path, done=True)
    assert after[1] == f"Match Address {BASE}" and "disable --now kiboto-ssh-lan.timer" in log3


def test_the_helper_is_installed_with_a_timer_and_taken_off_at_uninstall():
    assert "in-target systemctl enable kiboto-ssh-lan.timer" in LATE and "OnUnitActiveSec=5min" in LATE
    install = (ROOT / "packaging" / "install.sh").read_text(encoding="utf-8")
    assert "/usr/local/sbin/kiboto-ssh-lan" in install and "kiboto-ssh-lan.timer" in install
