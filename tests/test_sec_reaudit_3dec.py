"""Security re-audit, 3 Dec 2026: what the root service and the Docker proxy now refuse.

A bind is judged by where it really leads (a link in a shared folder can point at /etc, and dockerd
follows it), /lib64, /opt and the like count as the host's, a container's binds are judged again at
start (a real folder swapped for a link in between), and SYS_MODULE (kernel code) is never signed
without an admin's password: the WireGuard app's module is loaded by the root service instead."""

import asyncio
import json
import os
import tempfile

import pytest

from backend import docker_proxy as dp

SYSTEM = "/usr"  # a system folder that is no link on Linux or macOS (/etc is /private/etc there)


def create(binds=None, mounts=None, caps=None):
    hc = {}
    if binds:
        hc["Binds"] = binds
    if mounts:
        hc["Mounts"] = mounts
    if caps:
        hc["CapAdd"] = caps
    return {"Image": "alpine", "HostConfig": hc}


@pytest.fixture
def pool(tmp_path, monkeypatch):
    from backend import config

    root = tmp_path / "storage"
    (root / "share").mkdir(parents=True)
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(dp, "STORAGE_ROOTS_EXTRA", ())
    return root


@pytest.mark.parametrize("src", ["/lib64", "/lib32", "/opt", "/home", "/srv", "/usr/lib", "/boot", "/root"])
def test_system_folders_count_as_the_hosts(pool, src):
    reasons = dp.elevated_reasons("/containers/create", create(binds=[f"{src}:/x"]))
    assert reasons and reasons[0].startswith("bind ")
    assert dp.password_reasons("/containers/create", create(binds=[f"{src}:/x"]))


def test_a_link_in_a_shared_folder_is_judged_by_where_it_leads(pool):
    link = pool / "share" / "link"
    os.symlink(SYSTEM, link)
    body = create(binds=[f"{link}:/h"])
    reasons = dp.elevated_reasons("/containers/create", body)
    assert reasons and f"leads to {SYSTEM}" in reasons[0]
    ok, why, _ = dp.check_request("POST", "/containers/create", {}, json.dumps(body).encode(), require_ticket=True)
    assert ok is False and f"leads to {SYSTEM}" in why
    mount = create(mounts=[{"Type": "bind", "Source": str(link), "Target": "/h"}])
    assert dp.elevated_reasons("/containers/create", mount)


def test_shared_folders_and_root_owned_safe_files_stay_allowed(pool):
    real = pool / "share" / "photos"
    real.mkdir()
    for body in (
        create(binds=[f"{real}:/photos", "/etc/localtime:/etc/localtime:ro"]),
        create(binds=[f"{pool}/share:/data"]),
    ):
        assert dp.elevated_reasons("/containers/create", body) == []


def test_a_pool_kept_under_srv_is_still_a_storage_root(tmp_path, monkeypatch):
    from backend import config

    monkeypatch.setattr(config, "POOL_PATH", "/srv/storage")
    monkeypatch.setattr(dp, "STORAGE_ROOTS_EXTRA", ())
    monkeypatch.setattr(dp.os.path, "realpath", lambda p: p)
    assert dp.elevated_reasons("/containers/create", create(binds=["/srv/storage/films:/films"])) == []
    assert dp.elevated_reasons("/containers/create", create(binds=["/srv/other:/x"]))


def test_a_folder_swapped_for_a_link_before_start_is_refused(pool):
    folder = pool / "share" / "data"
    folder.mkdir()
    host_config = {"Binds": [f"{folder}:/data"]}
    assert dp.swapped_bind_reasons(host_config) == []  # what create saw
    folder.rmdir()
    os.symlink(SYSTEM, folder)
    swapped = dp.swapped_bind_reasons(host_config)
    assert swapped and f"leads to {SYSTEM}" in swapped[0]
    # a bind that was the host's by name was judged (signed or refused) at create, not again here
    assert dp.swapped_bind_reasons({"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}) == []


def test_the_proxy_asks_docker_for_the_binds_at_start_and_refuses_a_swap(pool, tmp_path):
    folder = pool / "share" / "data"
    os.symlink(SYSTEM, folder)
    inspect = {"HostConfig": {"Binds": [f"{folder}:/data"]}, "Mounts": []}
    seen = []

    async def scenario():
        async def docker(reader, writer):
            head = await reader.readuntil(b"\r\n\r\n")
            seen.append(head.split(b"\r\n", 1)[0].decode())
            body = json.dumps(inspect).encode()
            writer.write(b"HTTP/1.0 200 OK\r\nContent-Type: application/json\r\n\r\n" + body)
            await writer.drain()
            writer.close()

        sock = os.path.join(tempfile.mkdtemp(dir="/tmp"), "d.sock")  # AF_UNIX paths are short
        server = await asyncio.start_unix_server(docker, path=sock)
        async with server:
            return await dp._inspect_host_config(sock, "abc123")

    hc = asyncio.run(scenario())
    assert seen == ["GET /containers/abc123/json HTTP/1.0"]
    assert dp.swapped_bind_reasons(hc)


def test_sys_module_is_never_signed_without_a_password():
    body = create(caps=["NET_ADMIN", "SYS_MODULE"])
    assert "cap SYS_MODULE" in dp.password_reasons("/containers/create", body)
    # NET_ADMIN alone asks for a password too now (decision 16), SYS_MODULE stays never without one
    assert dp.password_reasons("/containers/create", create(caps=["NET_ADMIN"])) == ["cap NET_ADMIN"]


def test_the_wireguard_app_gets_no_sys_module_on_kiboto_os(monkeypatch):
    from backend import runtime
    from backend.services import app_catalog, host_basics
    from backend.services.catalog_templates import CURATED_APP_CATALOG, MORE_APPS

    wg = next(t for t in [*CURATED_APP_CATALOG, *MORE_APPS] if t["id"] == "wg-easy")
    loaded = []
    monkeypatch.setattr(host_basics, "load_wireguard", lambda: loaded.append(True) or True)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    body = {"HostConfig": {}}
    app_catalog._apply_runtime_options(body, wg)
    assert body["HostConfig"]["CapAdd"] == ["NET_ADMIN"] and loaded == [True]
    # beside another system (no root service) the app loads the module itself, as before
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    body = {"HostConfig": {}}
    app_catalog._apply_runtime_options(body, wg)
    assert set(body["HostConfig"]["CapAdd"]) == {"NET_ADMIN", "SYS_MODULE"}


def test_the_door_loads_wireguard_by_its_fixed_name(monkeypatch):
    from backend import runtime
    from backend.services import host_basics, host_door

    assert host_door.OPERATIONS["host.load_wireguard"].args == {}
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    ran = []
    assert host_basics.load_wireguard(do=lambda cmd: ran.append(cmd) or (0, "")) is True
    assert ran == [["modprobe", "wireguard"]]


# --- passkeys: adding or removing one asks for the password (and code) again -------------------

PK_PASSWORD = "a-long-password-1"


@pytest.fixture
def pk_person(client):
    """A person signed in (no passkey, no code yet) and their session's headers."""
    from backend.services import passkeys
    from backend.users_db import create_user, disable_user_mfa, get_user_by_username

    if not get_user_by_username("pk_reauth"):
        create_user("pk_reauth", "Reauth", PK_PASSWORD, role_id="share_user")
    user = get_user_by_username("pk_reauth")
    passkeys.forget_user(user["id"])
    disable_user_mfa(user["id"])
    res = client.post("/api/auth/login", json={"username": "pk_reauth", "password": PK_PASSWORD})
    assert res.status_code == 200, res.text
    return user, {"Authorization": f"Bearer {res.json()['token']}"}


def _with_code(monkeypatch, user):
    from backend.users_db import enable_user_mfa

    enable_user_mfa(user["id"], "JBSWY3DPEHPK3PXP", [])
    monkeypatch.setattr("backend.totp.verify_totp_code", lambda secret, code, user_id=None: code == "123456")


def test_making_a_passkey_needs_the_password(client, pk_person):
    from tests.test_passkeys import HOST

    user, h = pk_person
    h = {**h, "host": HOST}
    for body in ({}, {"password": "wrong-password-xx"}):
        res = client.post("/api/auth/passkeys/options", json=body, headers=h)
        assert res.status_code == 403 and res.json()["error"] == "invalid_credentials", res.text
    res = client.post("/api/auth/passkeys/options", json={"password": PK_PASSWORD}, headers=h)
    assert res.status_code == 200 and res.json()["ticket"], res.text


def test_with_two_step_on_the_code_is_needed_too(client, pk_person, monkeypatch):
    from tests.test_passkeys import HOST

    user, h = pk_person
    h = {**h, "host": HOST}
    _with_code(monkeypatch, user)
    res = client.post("/api/auth/passkeys/options", json={"password": PK_PASSWORD}, headers=h)
    assert res.status_code == 403 and res.json()["code_needed"] is True
    res = client.post("/api/auth/passkeys/options", json={"password": PK_PASSWORD, "code": "000000"}, headers=h)
    assert res.status_code == 403
    res = client.post("/api/auth/passkeys/options", json={"password": PK_PASSWORD, "code": "123456"}, headers=h)
    assert res.status_code == 200, res.text


def test_removing_a_passkey_needs_the_password_and_code(client, pk_person, monkeypatch):
    from backend.services import passkeys
    from tests.test_passkeys import FakeAuthenticator, _add

    user, h = pk_person
    pk = _add(user, FakeAuthenticator())
    _with_code(monkeypatch, user)
    url = f"/api/auth/passkeys/{pk['id']}"
    assert client.delete(url, headers=h).status_code == 403
    assert client.request("DELETE", url, json={"password": PK_PASSWORD}, headers=h).status_code == 403
    assert passkeys.has_passkeys(user["id"])
    res = client.request("DELETE", url, json={"password": PK_PASSWORD, "code": "123456"}, headers=h)
    assert res.status_code == 200 and res.json()["passkeys"] == [], res.text


def test_wrong_passwords_lock_the_passkey_routes(client, pk_person):
    from tests.test_passkeys import HOST

    user, h = pk_person
    h = {**h, "host": HOST}
    codes = [
        client.post("/api/auth/passkeys/options", json={"password": "wrong-password-xx"}, headers=h).status_code
        for _ in range(12)
    ]
    assert codes[0] == 403 and codes[-1] == 429


def test_an_administrators_reset_removes_the_passkeys(client, auth_headers, pk_person):
    from backend.services import passkeys
    from tests.test_passkeys import FakeAuthenticator, _add

    user, _h = pk_person
    _add(user, FakeAuthenticator())
    res = client.post(
        f"/api/users/{user['id']}/password", json={"new_password": "Dummy-Other-77"}, headers=auth_headers
    )
    assert res.status_code == 200, res.text
    assert not passkeys.has_passkeys(user["id"])
    # put the password back for the next test
    from backend.users_db import update_user_password

    update_user_password(user["id"], PK_PASSWORD, revoke_tokens=True)


def test_changing_your_own_password_keeps_your_passkeys(client, pk_person):
    from backend.services import passkeys
    from backend.users_db import update_user_password
    from tests.test_passkeys import FakeAuthenticator, _add

    user, h = pk_person
    _add(user, FakeAuthenticator())
    res = client.post(
        f"/api/users/{user['id']}/password",
        json={"current_password": PK_PASSWORD, "new_password": "Dummy-Other-77"},
        headers=h,
    )
    assert res.status_code == 200, res.text
    assert passkeys.has_passkeys(user["id"])
    update_user_password(user["id"], PK_PASSWORD, revoke_tokens=True)


# --- the machine's own certificate authority never permits a bare one-label name -----------------


def _verify(ca, leaf, name, now):
    from cryptography.x509 import DNSName
    from cryptography.x509.verification import PolicyBuilder, Store

    verifier = PolicyBuilder().store(Store([ca])).time(now).build_server_verifier(DNSName(name))
    return verifier.verify(leaf, [])


def test_the_authority_leaves_out_a_machine_named_like_a_top_level_domain(tmp_path, monkeypatch):
    import datetime as dt

    from cryptography import x509
    from cryptography.x509.verification import VerificationError

    from backend.services import local_tls

    monkeypatch.setattr(local_tls, "_host_label", lambda: "dev")  # a machine called "dev"
    names, _ips = local_tls.wanted_names()
    assert "dev" not in names and "dev.local" in names
    base = str(tmp_path / "local")
    local_tls.ensure(base, wanted=(names, ["127.0.0.1"]))
    with open(os.path.join(base, "ca.crt"), "rb") as f:
        ca = x509.load_pem_x509_certificate(f.read())
    with open(os.path.join(base, "server.crt"), "rb") as f:
        leaf = x509.load_pem_x509_certificate(f.read())
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints).value
    assert "dev" not in {g.value for g in nc.permitted_subtrees if isinstance(g, x509.DNSName)}
    now = dt.datetime.now(dt.UTC)
    # the certificate it issued verifies under its own constraints
    assert _verify(ca, leaf, "dev.local", now) and _verify(ca, leaf, "kiboto.local", now)
    # and its key could not stand in for a site under .dev
    with open(os.path.join(base, "ca.key"), "rb") as f:
        from cryptography.hazmat.primitives import serialization

        ca_key = serialization.load_pem_private_key(f.read(), password=None)
    os.makedirs(tmp_path / "forged")
    forged = local_tls._make_server(str(tmp_path / "forged"), ca_key, ca, ["bank.dev"], [], now)
    with pytest.raises(VerificationError, match="name constraints"):
        _verify(ca, forged, "bank.dev", now)


def test_an_authority_that_permitted_the_bare_name_is_made_again(tmp_path, monkeypatch):
    from cryptography import x509

    from backend.services import local_tls

    base = str(tmp_path / "local")
    monkeypatch.setattr(local_tls, "PERMITTED_DNS", (*local_tls.PERMITTED_DNS, "dev"))  # as before 3 Dec
    local_tls.ensure(base, wanted=(["kiboto.local"], []))
    monkeypatch.undo()
    out = local_tls.ensure(base, wanted=(["kiboto.local"], []))
    assert out["changed"] is True
    with open(os.path.join(base, "ca.crt"), "rb") as f:
        ca = x509.load_pem_x509_certificate(f.read())
    assert not local_tls._permits_more(ca)
    assert local_tls.ensure(base, wanted=(["kiboto.local"], []))["changed"] is False


def test_a_plain_request_to_the_bare_machine_name_is_not_sent_to_https(monkeypatch):
    from backend import web_front

    monkeypatch.setattr(web_front, "_redirect", [True])
    monkeypatch.setattr(web_front, "serving_tls", lambda: True)

    def scope(host):
        return {
            "type": "http",
            "scheme": "http",
            "method": "GET",
            "path": "/",
            "client": ("192.168.1.30", 5000),
            "headers": [(b"host", host.encode()), (b"accept", b"text/html")],
        }

    assert web_front.redirect_target(scope("nas:8082")) == ""
    assert web_front.redirect_target(scope("nas.local:8082")) == "https://nas.local:8082/"
    assert web_front.redirect_target(scope("[fe80::1]:8082")) == "https://[fe80::1]:8082/"


# --- a USB enclosure holding a pool's drives is never handed to a virtual machine ----------------


def _usb_disk(sys_root, dev_root, name, vid, pid, num, disk):
    """A USB enclosure as sysfs has it: its folder under /sys/devices, linked from bus/usb/devices,
    with its drive (and the drive's first partition) under it."""
    real = os.path.join(sys_root, "devices", "pci0000:00", "0000:00:14.0", "usb1", name)
    for k, v in {"idVendor": vid, "idProduct": pid, "busnum": "1", "devnum": str(num), "bDeviceClass": "00"}.items():
        os.makedirs(real, exist_ok=True)
        with open(os.path.join(real, k), "w") as f:
            f.write(v + "\n")
    os.makedirs(os.path.join(real, f"{name}:1.0"))
    with open(os.path.join(real, f"{name}:1.0", "bInterfaceClass"), "w") as f:
        f.write("08\n")
    links = os.path.join(sys_root, "bus", "usb", "devices")
    os.makedirs(links, exist_ok=True)
    os.symlink(real, os.path.join(links, name))
    block = os.path.join(real, f"{name}:1.0", "host6", "target6:0:0", "6:0:0:0", "block", disk)
    os.makedirs(os.path.join(block, f"{disk}1"))
    os.makedirs(os.path.join(sys_root, "class", "block"), exist_ok=True)
    os.symlink(block, os.path.join(sys_root, "class", "block", disk))
    os.symlink(os.path.join(block, f"{disk}1"), os.path.join(sys_root, "class", "block", f"{disk}1"))
    node = os.path.join(dev_root, "bus", "usb", "001", f"{num:03d}")
    os.makedirs(os.path.dirname(node), exist_ok=True)
    open(node, "w").close()


def test_a_usb_disk_holding_a_pools_drives_is_refused(tmp_path, monkeypatch):
    import subprocess

    from backend.errors import SaidError
    from backend.hardware.pal import pool_registry
    from backend.services import vm_passthrough as vp

    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    _usb_disk(sys_root, dev_root, "1-2", "152d", "0578", 4, "sdb")  # the pool's enclosure
    _usb_disk(sys_root, dev_root, "1-3", "0781", "5581", 5, "sdc")  # a stick for the machine
    member = tmp_path / "by-id-sdb-part1"
    (tmp_path / "sdb1").write_text("")
    member.symlink_to(tmp_path / "sdb1")
    monkeypatch.setattr(pool_registry, "load", lambda: [{"name": "tank", "members": [str(member)]}])
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(SaidError, match="152d:0578 holds drives of a storage pool"):
        vp.grant_here(["0781:5581", "152d:0578"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run)
    assert not any(c[0].endswith("setfacl") for c in calls)  # nothing was handed over
    out = vp.grant_here(["0781:5581"], [], user="kiboto", sys_root=sys_root, dev_root=dev_root, run=run)
    assert out["usb"] == [os.path.join(dev_root, "bus", "usb", "001", "005")]


# --- a part's folder swapped for a link can't send root's read or write elsewhere ----------------


@pytest.fixture
def backups(tmp_path, monkeypatch):
    from backend.services import app_backup

    base = tmp_path / "backups"
    (base / "nextcloud").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(app_backup, "get_app_backup_base_dir", lambda: str(base))
    return base, outside


def test_a_link_in_the_parts_folder_at_the_check_is_refused(backups, monkeypatch):
    """The folder is resolved, then swapped for a link before it is used: simulated by a realpath
    that sees the old folder while the link is already there."""
    from backend.services import app_folders_root as afr

    base, outside = backups
    os.symlink(outside, base / "swapped")
    seen = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p: os.path.normpath(p) if "swapped" in str(p) else seen(p))
    with pytest.raises(PermissionError):
        afr._part_path(str(base / "swapped" / "x.root.tar"))


def test_a_part_path_still_works_and_is_kept_in_the_backups_folder(backups):
    from backend.services import app_folders_root as afr

    base, outside = backups
    path = afr._part_path(str(base / "nextcloud" / "x.root.tar"))
    with open(path, "w") as f:
        f.write("part")
    assert (base / "nextcloud" / "x.root.tar").read_text() == "part"
    with pytest.raises(PermissionError):
        afr._part_path(str(outside / "x.root.tar"))
    with pytest.raises(PermissionError):
        afr._part_path(str(base / "nextcloud" / "x.tar"))


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="pinning a folder by its fd needs Linux's /proc")
def test_the_part_folder_stays_pinned_when_swapped_after_the_check(backups):
    from backend.services import app_folders_root as afr

    base, outside = backups
    path = afr._part_path(str(base / "nextcloud" / "x.root.tar"))
    os.rename(base / "nextcloud", base / "moved")
    os.symlink(outside, base / "nextcloud")  # the web user swaps in a link
    with open(path, "w") as f:
        f.write("part")
    assert not (outside / "x.root.tar").exists() and (base / "moved" / "x.root.tar").read_text() == "part"
