"""pxe-1 (ADR 0032): Install on a PC, the web process's side. Off by default, administrators only,
Kiboto OS only; a PC is answered only after an administrator readied it with their password and a
confirmation, once, for 30 minutes; its menu goes only to its own address and its files only with
the token that menu carried. The root side (the host door) is a recorder here."""

import logging
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import rate_limit, runtime
from backend.services import netboot, netboot_debian, netboot_host
from backend.users_db import create_user, create_user_session, get_user_by_username

PORT = {"interface": "enp3s0", "address": "192.0.2.10", "network": "192.0.2.0/24"}
PC = "52:54:00:12:34:56"
PC_IP = "192.0.2.77"


class Door:
    """The host door's stand-in: what was asked, in order."""

    def __init__(self):
        self.applied = []
        self.packages = 0
        self.seen = []

    def apply(self, port, machines, look):
        self.applied.append((port["interface"], [dict(m) for m in machines], look))
        return {"running": bool(machines or look)}

    def status(self):
        on = bool(self.applied and (self.applied[-1][1] or self.applied[-1][2]))
        return {"running": on, "interface": "enp3s0" if on else "", "seen": list(self.seen), "served": []}

    def install(self):
        self.packages += 1
        return {"installed": True, "added": []}


@pytest.fixture
def nb(tmp_path, monkeypatch):
    monkeypatch.setattr(netboot, "_path", lambda: str(tmp_path / "netboot.json"))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(netboot, "ports", lambda: [dict(PORT)])
    monkeypatch.setattr(netboot, "own_macs", lambda: {"aa:bb:cc:00:00:01"})
    door = Door()
    monkeypatch.setattr(netboot, "_apply", door.apply)
    monkeypatch.setattr(netboot, "_service_status", door.status)
    monkeypatch.setattr(netboot, "_install_packages", door.install)
    monkeypatch.setattr(netboot, "_watch", lambda: None)
    monkeypatch.setattr(netboot, "write_grub_stub", lambda port, data_dir="": None)
    monkeypatch.setattr(netboot, "neighbour_mac", lambda ip, table="": PC if ip == PC_IP else "")
    monkeypatch.setattr(netboot, "web_port", lambda: 8082)
    monkeypatch.setattr(netboot, "extra_initrd", lambda: "/nonexistent/kiboto.cpio.gz")
    monkeypatch.setattr(netboot, "_given", {})
    rate_limit.reset()
    yield door
    rate_limit.reset()


def _ready():
    with netboot.locked_json(netboot._path()):
        st = netboot.state()
        st.update(enabled=True, interface="enp3s0", prepare={"state": "ready"})
        netboot._save(st)


def _pc(name="Den laptop", mac=PC):
    return netboot.add_machine(name, mac, "uefi", "admin")


def _person(role):
    name = f"nb{role.replace('_', '')}"
    user = get_user_by_username(name) or create_user(name, name.title(), "GoodPass123!", role_id=role)
    token = create_user_session(user["id"], user["username"], ip="192.0.2.31", user_agent="Mozilla/5.0 Firefox/133.0")
    return {"Authorization": f"Bearer {token}"}


def _pc_client():
    import app as app_module

    return TestClient(app_module.app, client=(PC_IP, 50000))


# ---- off by default, admins, Kiboto OS -----------------------------------------------------------


def test_off_by_default_and_nothing_is_asked_of_the_machine(client, auth_headers, nb):
    r = client.get("/api/netboot", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["enabled"] is False and body["edition_ok"] is True and body["machines"] == []
    assert body["ports"] == [PORT]
    pc = _pc()
    r = client.post(f"/api/netboot/machines/{pc['id']}/arm", json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_off"
    r = client.post("/api/netboot/look", json={"on": True}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_off"
    assert nb.applied == [] and nb.packages == 0


def test_the_companion_says_not_yet(client, auth_headers, nb, monkeypatch):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    r = client.get("/api/netboot", headers=auth_headers)
    assert r.json()["edition_ok"] is False and "ports" not in r.json()
    r = client.post(
        "/api/netboot/enable", json={"interface": "enp3s0", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 409 and r.json()["error"] == "netboot_edition"
    r = client.post("/api/netboot/machines", json={"name": "x", "mac": PC}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_edition"
    assert nb.applied == [] and nb.packages == 0


@pytest.mark.parametrize("role", ["adult", "kid", "storage_admin"])
def test_only_administrators(client, nb, role):
    h = _person(role)
    for method, url, body in (
        ("get", "/api/netboot", None),
        ("post", "/api/netboot/enable", {"interface": "enp3s0"}),
        ("post", "/api/netboot/disable", None),
        ("post", "/api/netboot/look", {"on": True}),
        ("post", "/api/netboot/machines", {"name": "x", "mac": PC}),
        ("patch", "/api/netboot/machines/m_000000000000", {"name": "y"}),
        ("delete", "/api/netboot/machines/m_000000000000", None),
        ("post", "/api/netboot/machines/m_000000000000/arm", {}),
        ("post", "/api/netboot/machines/m_000000000000/stop", None),
    ):
        kw = {"headers": h} if body is None else {"headers": h, "json": body}
        assert getattr(client, method)(url, **kw).status_code == 403, (method, url)
    assert nb.applied == []


# ---- turning it on -----------------------------------------------------------------------------


def test_turning_on_asks_for_the_password_then_gets_ready_in_the_background(client, auth_headers, nb, monkeypatch):
    started = []
    monkeypatch.setattr(netboot, "enable", lambda iface, start=None: started.append(iface) or {"ok": True})
    r = client.post("/api/netboot/enable", json={"interface": "enp3s0"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_password_needed"
    r = client.post(
        "/api/netboot/enable", json={"interface": "enp3s0", "current_password": "nope"}, headers=auth_headers
    )
    assert r.status_code == 403
    assert started == []
    r = client.post(
        "/api/netboot/enable", json={"interface": "enp3s0", "current_password": "admin"}, headers=auth_headers
    )
    assert r.status_code == 200 and started == ["enp3s0"]


def test_enable_keeps_the_port_and_starts_once(nb):
    runs = []
    netboot.enable("enp3s0", start=lambda: runs.append(1))
    st = netboot.state()
    assert st["enabled"] and st["interface"] == "enp3s0" and st["prepare"]["state"] == "packages"
    netboot.enable("enp3s0", start=lambda: runs.append(1))  # already getting ready: not twice
    assert runs == [1]
    with pytest.raises(ValueError):
        netboot.enable("docker0", start=lambda: None)
    with pytest.raises(netboot.NetbootError):
        netboot.enable("eth9", start=lambda: None)  # not connected


def test_getting_ready(nb, monkeypatch):
    made = []
    monkeypatch.setattr(netboot_debian, "refresh", lambda progress=None: progress("linux") or {"version": "13.8"})
    netboot.prepare(write_tree=lambda: made.append(1))
    assert netboot.state()["prepare"]["state"] == "ready" and netboot.state()["prepare"]["version"] == "13.8"
    assert nb.packages == 1 and made == [1]

    def broken(progress=None):
        raise netboot_debian.Unverified("Debian's release file is not signed with Debian's archive key.")

    monkeypatch.setattr(netboot_debian, "refresh", broken)
    netboot.prepare(write_tree=lambda: None)
    p = netboot.state()["prepare"]
    assert p["state"] == "failed" and "archive key" in p["error"]

    import httpx

    def offline(progress=None):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(netboot_debian, "refresh", offline)
    netboot.prepare(write_tree=lambda: None)
    assert netboot.state()["prepare"]["error"] == "Debian's server could not be reached. Try again later."


# ---- PCs ----------------------------------------------------------------------------------------


def test_pcs_are_named_with_a_checked_address(client, auth_headers, nb):
    r = client.post(
        "/api/netboot/machines", json={"name": "Den laptop", "mac": "52-54-00-12-34-56"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json()["mac"] == PC and r.json()["firmware"] == "unknown"
    mid = r.json()["id"]
    r = client.post("/api/netboot/machines", json={"name": "Again", "mac": PC}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_known_mac"
    r = client.post("/api/netboot/machines", json={"name": "Box", "mac": "aa:bb:cc:00:00:01"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_own_mac"
    r = client.post("/api/netboot/machines", json={"name": "Group", "mac": "01:00:5e:00:00:01"}, headers=auth_headers)
    assert r.status_code == 400
    r = client.post("/api/netboot/machines", json={"name": "x", "mac": "not a mac"}, headers=auth_headers)
    assert r.status_code == 422
    r = client.patch(f"/api/netboot/machines/{mid}", json={"name": " Sam's PC\u0007 "}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["name"] == "Sam's PC"
    assert (
        client.patch("/api/netboot/machines/m_ffffffffffff", json={"name": "y"}, headers=auth_headers).status_code
        == 404
    )
    assert client.delete(f"/api/netboot/machines/{mid}", headers=auth_headers).status_code == 200
    assert netboot.state()["machines"] == []


# ---- readying a PC -----------------------------------------------------------------------------


@pytest.mark.real_confirmations
def test_readying_a_pc_asks_for_the_password_and_a_confirmation(client, auth_headers, nb):
    _ready()
    pc = _pc()
    url = f"/api/netboot/machines/{pc['id']}/arm"
    r = client.post(url, json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "netboot_password_needed"
    r = client.post(url, json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 428 and r.json()["action"] == "netboot.arm" and r.json()["target"] == "Den laptop"
    assert nb.applied == []
    r = client.post("/api/confirmations", json={"action": "netboot.arm", "target": "Den laptop"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    r = client.post(
        url, json={"current_password": "admin"}, headers={**auth_headers, "X-Confirm-Token": r.json()["token"]}
    )
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "armed" and "token_sha256" not in r.json()
    assert nb.applied[-1] == ("enp3s0", [{"mac": PC, "sb": True}], False)
    assert client.post(url.replace("m_", "m_0"), json={}, headers=auth_headers).status_code == 404


def test_one_job_per_pc_and_four_at_a_time(nb):
    _ready()
    pcs = [_pc(f"PC {i}", f"52:54:00:00:00:0{i}") for i in range(1, 6)]
    for pc in pcs[:4]:
        netboot.arm(pc["id"], "kiboto_os", "admin")
    with pytest.raises(netboot.NetbootError, match="already has a job"):
        netboot.arm(pcs[0]["id"], "kiboto_os", "admin")
    with pytest.raises(netboot.NetbootError, match="At most 4"):
        netboot.arm(pcs[4]["id"], "kiboto_os", "admin")
    with pytest.raises(netboot.NetbootError):
        netboot.arm(pcs[4]["id"], "windows", "admin")
    with pytest.raises(netboot.NetbootError, match="Stop this PC"):
        netboot.remove_machine(pcs[0]["id"])


def test_a_job_that_erases_asks_for_the_typed_name(nb, monkeypatch):
    _ready()
    pc = _pc()
    monkeypatch.setattr(netboot, "ERASING", frozenset({"kiboto_os"}))
    with pytest.raises(netboot.NetbootError, match="Type the PC"):
        netboot.arm(pc["id"], "kiboto_os", "admin", typed_name="den laptop")
    assert netboot.arm(pc["id"], "kiboto_os", "admin", typed_name="Den laptop")["state"] == "armed"


def test_a_pc_is_not_readied_when_kiboto_files_cannot_be_had(nb, monkeypatch):
    _ready()
    pc = _pc()

    def no_script():
        raise ValueError("Kiboto's release v2.1.5 could not be reached: ConnectError.")

    monkeypatch.setattr(netboot, "extra_initrd", no_script)
    with pytest.raises(netboot.NetbootError, match="could not be reached"):
        netboot.arm(pc["id"], "kiboto_os", "admin")
    assert netboot.state()["jobs"] == [] and nb.applied == []


def test_a_failed_start_of_the_service_leaves_no_job(nb, monkeypatch):
    _ready()
    pc = _pc()

    def fails(port, machines, look):
        raise RuntimeError("The network starter did not start (port 67 may be in use by another program).")

    monkeypatch.setattr(netboot, "_apply", fails)
    with pytest.raises(RuntimeError):
        netboot.arm(pc["id"], "kiboto_os", "admin")
    assert netboot.state()["jobs"] == []


def test_a_job_nobody_started_ends_after_30_minutes(nb):
    _ready()
    pc = _pc()
    t0 = time.time()
    netboot.arm(pc["id"], "kiboto_os", "admin", now=t0)
    assert netboot.tick(now=t0 + 60) is True and nb.applied[-1][1] == [{"mac": PC, "sb": True}]
    netboot.tick(now=t0 + netboot.ARM_SECS + 1)
    assert netboot.state()["jobs"][0]["state"] == "expired"
    assert nb.applied[-1] == ("enp3s0", [], False)  # answered no more
    assert netboot.menu_for(PC, PC_IP, "ipxe", now=t0 + netboot.ARM_SECS + 2) == ""


def test_stop_and_turning_off(nb):
    _ready()
    pc = _pc()
    netboot.arm(pc["id"], "kiboto_os", "admin")
    netboot.stop(pc["id"])
    assert netboot.state()["jobs"][0]["state"] == "stopped" and nb.applied[-1] == ("enp3s0", [], False)
    netboot.arm(pc["id"], "kiboto_os", "admin")
    netboot.disable()
    st = netboot.state()
    assert st["enabled"] is False and [j["state"] for j in st["jobs"]] == ["stopped", "stopped"]
    assert nb.applied[-1] == ("enp3s0", [], False) and st["machines"]  # the PCs stay named


# ---- one start: the menu, then the files ---------------------------------------------------------


def test_the_menu_goes_once_and_only_to_the_pc_itself(nb, caplog):
    _ready()
    pc = _pc()
    netboot.arm(pc["id"], "kiboto_os", "admin")
    assert netboot.menu_for(PC, "192.0.2.99", "ipxe") == ""  # another address
    assert netboot.menu_for("52:54:00:99:99:99", PC_IP, "ipxe") == ""  # not readied
    assert netboot.menu_for("nonsense", PC_IP, "ipxe") == ""
    with caplog.at_level(logging.INFO, logger="Kiboto"):
        menu = netboot.menu_for(PC.replace(":", "-"), PC_IP, "ipxe")
    assert menu.startswith("#!ipxe") and "item disk Start from this PC's own disk" in menu
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert len(token) == 43 and token not in caplog.text
    job = netboot.state()["jobs"][0]
    assert job["state"] == "started" and job["bound_ip"] == PC_IP and job["token_sha256"] != token
    assert nb.applied[-1] == ("enp3s0", [], False)  # one start: answered no more
    assert netboot.menu_for(PC, PC_IP, "ipxe", now=time.time() + netboot.REFETCH_SECS + 1) == ""  # no second menu
    shown = netboot.status()
    assert token not in str(shown) and "token_sha256" not in str(shown) and "bound_ip" not in str(shown)


def test_the_same_menu_again_to_the_same_pc_for_a_short_while(nb):
    """pxefix-1: GRUB read the menu a second time (with a byte range, 31 s later) and got 404, so
    the menu never showed. The same menu goes again to the same address and loader, briefly, while
    the job is the started one; it starts nothing new."""
    _ready()
    pc = _pc()
    netboot.arm(pc["id"], "kiboto_os", "admin")
    t0 = time.time()
    menu = netboot.menu_for(PC, PC_IP, "grub-colon", now=t0)
    assert menu and netboot.menu_for(PC, PC_IP, "grub-colon", now=t0 + 31) == menu
    applied = len(nb.applied)
    assert netboot.menu_for(PC, PC_IP, "grub-colon", now=t0 + 32) == menu and len(nb.applied) == applied
    assert netboot.menu_for(PC, "192.0.2.99", "grub-colon", now=t0 + 33) == ""  # another address
    assert netboot.menu_for(PC, PC_IP, "ipxe", now=t0 + 33) == ""  # another loader
    assert netboot.menu_for(PC, PC_IP, "grub-colon", now=t0 + netboot.REFETCH_SECS + 1) == ""
    assert [j["state"] for j in netboot.state()["jobs"]] == ["started"]
    netboot.stop(pc["id"])  # a stopped job's menu is not given again
    netboot.arm(pc["id"], "kiboto_os", "admin")
    assert netboot.menu_for(PC, PC_IP, "grub-colon", now=t0)
    netboot.stop(pc["id"])
    assert netboot.menu_for(PC, PC_IP, "grub-colon", now=t0 + 1) == ""


def test_an_older_grub_gets_the_colon_form(nb):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    assert "linux (http,192.0.2.10:8082)/api/netboot/pc/t/" in netboot.menu_for(PC, PC_IP, "grub-colon")


def test_grub_gets_its_own_menu(nb):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    menu = netboot.menu_for(PC, PC_IP, "grub")
    assert menu.startswith("set timeout=30\nset default=0\n")
    assert "linux (http,192.0.2.10,8082)/api/netboot/pc/t/" in menu
    assert netboot.menu_for(PC, PC_IP, "grub-colon") == ""  # one start


def test_the_files_go_only_with_the_token_to_the_address_that_started(nb, monkeypatch, tmp_path):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    t0 = time.time()
    token = netboot.menu_for(PC, PC_IP, "ipxe", now=t0).split("/api/netboot/pc/t/")[1].split("/")[0]
    kernel = tmp_path / "linux"
    kernel.write_bytes(b"k" * 100)
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": str(kernel) if name == "linux" else "")
    monkeypatch.setattr(netboot, "extra_initrd", lambda: str(tmp_path / "x.cpio.gz"))
    assert netboot.file_for(token, "linux", PC_IP, now=t0 + 5) == str(kernel)
    assert netboot.file_for(token, "kiboto.cpio.gz", PC_IP, now=t0 + 6) == str(tmp_path / "x.cpio.gz")
    assert netboot.file_for(token, "linux", "192.0.2.99", now=t0 + 5) == ""
    assert netboot.file_for(token, "../etc/passwd", PC_IP, now=t0 + 5) == ""
    assert netboot.file_for("x" * 43, "linux", PC_IP, now=t0 + 5) == ""
    assert netboot.file_for("short", "linux", PC_IP, now=t0 + 5) == ""
    assert netboot.state()["jobs"][0]["fetched"] == ["linux", "kiboto.cpio.gz"]
    assert netboot.file_for(token, "linux", PC_IP, now=t0 + netboot.TOKEN_SECS + 1) == ""
    assert netboot.state()["jobs"][0]["state"] == "ended"


def test_debians_network_card_firmware_is_one_more_initrd_when_the_set_has_it(nb, monkeypatch, tmp_path):
    """pxefw-1: Debian's netboot initrd carries no non-free firmware; the checked set's firmware.cpio
    goes after it, served like Debian's files, and is not one of the files the page counts."""
    firmware = tmp_path / netboot_debian.FIRMWARE
    firmware.write_bytes(b"070701")
    monkeypatch.setattr(
        netboot_debian, "path_of", lambda name, data_dir="": str(firmware) if name == netboot_debian.FIRMWARE else ""
    )
    _ready()
    pc = _pc()
    netboot.arm(pc["id"], "kiboto_os", "admin")
    menu = netboot.menu_for(PC, PC_IP, "ipxe")
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    base = f"http://192.0.2.10:8082/api/netboot/pc/t/{token}/f"
    assert f"initrd {base}/initrd.gz\ninitrd {base}/kiboto.cpio.gz\ninitrd {base}/firmware.cpio\nboot" in menu
    assert netboot.file_for(token, netboot_debian.FIRMWARE, PC_IP) == str(firmware)
    assert netboot.file_for(token, netboot_debian.FIRMWARE, "192.0.2.99") == ""
    assert netboot.state()["jobs"][0]["fetched"] == [] and netboot.status()["jobs"][0]["total"] == 3
    netboot.stop(pc["id"])
    netboot.arm(pc["id"], "kiboto_os", "admin")
    grub = netboot.menu_for(PC, PC_IP, "grub")
    assert "/f/initrd.gz (http,192.0.2.10,8082)/api/netboot/pc/t/" in grub and "/f/firmware.cpio\n" in grub


def test_a_set_without_firmware_starts_as_before(nb, monkeypatch, tmp_path):
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": "")
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    menu = netboot.menu_for(PC, PC_IP, "ipxe")
    token = menu.split("/api/netboot/pc/t/")[1].split("/")[0]
    assert "firmware" not in menu and "kiboto.cpio.gz\nboot" in menu
    assert netboot.file_for(token, netboot_debian.FIRMWARE, PC_IP) == ""


# ---- the PCs' own routes -------------------------------------------------------------------------


def test_the_pc_routes_answer_the_home_network_only(nb, monkeypatch, tmp_path):
    _ready()
    pc_client = _pc_client()
    assert pc_client.get("/api/netboot/pc/boot.ipxe").status_code == 404  # nothing readied
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    r = pc_client.get("/api/netboot/pc/boot.ipxe")
    assert r.status_code == 200 and "/api/netboot/pc/m/${netX/mac:hexhyp}/boot.ipxe" in r.text
    assert r.headers["cache-control"] == "no-store"
    assert pc_client.get("/api/netboot/pc/boot.ipxe", headers={"X-Forwarded-For": PC_IP}).status_code == 404
    import app as app_module

    outside = TestClient(app_module.app, client=("198.51.100.7", 50000))
    assert outside.get("/api/netboot/pc/boot.ipxe").status_code == 404
    r = pc_client.get(f"/api/netboot/pc/m/{PC.replace(':', '-')}/boot.ipxe")
    assert r.status_code == 200 and r.text.startswith("#!ipxe")
    token = r.text.split("/api/netboot/pc/t/")[1].split("/")[0]
    kernel = tmp_path / "linux"
    kernel.write_bytes(b"0123456789" * 10)
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": str(kernel))
    r = pc_client.get(f"/api/netboot/pc/t/{token}/f/linux", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.content == b"0123456789"
    assert pc_client.get(f"/api/netboot/pc/m/{PC}/grub.cfg").status_code == 404  # one start
    assert pc_client.get(f"/api/netboot/pc/m/{PC}/other").status_code == 404


def test_grub_gets_the_length_line_it_reads(nb, monkeypatch, tmp_path):
    """pxefix-1: GRUB's http matches exactly "Content-Length: "; with the name in small letters it
    waited for the connection to close, read the menu again with a byte range and got 404."""
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    pc_client = _pc_client()
    plain = {"Accept-Encoding": "identity"}
    r = pc_client.get(f"/api/netboot/pc/m/{PC}/grub-colon.cfg", headers=plain)
    assert r.status_code == 200 and r.text.startswith("set timeout=30")
    names = [k for k, _ in r.headers.raw]
    assert b"Content-Length" in names and b"content-length" not in names
    assert dict(r.headers.raw)[b"Content-Length"] == str(len(r.content)).encode()
    again = pc_client.get(f"/api/netboot/pc/m/{PC}/grub-colon.cfg", headers={**plain, "Range": "bytes=0-"})
    assert again.status_code == 200 and again.text == r.text  # GRUB's second read
    token = r.text.split("/api/netboot/pc/t/")[1].split("/")[0]
    kernel = tmp_path / "linux"
    kernel.write_bytes(b"k" * 100)
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": str(kernel))
    for ranged in ({}, {"Range": "bytes=10-19"}):
        f = pc_client.get(f"/api/netboot/pc/t/{token}/f/linux", headers={**plain, **ranged})
        assert f.status_code in (200, 206) and b"Content-Length" in [k for k, _ in f.headers.raw]
    first = pc_client.get("/api/netboot/pc/boot.ipxe", headers=plain)
    assert first.status_code == 404 or b"Content-Length" in [k for k, _ in first.headers.raw]


def test_the_pc_routes_need_no_session_and_stay_plain(nb):
    from backend.auth import is_public_path
    from backend.web_front import EXEMPT_PREFIXES

    assert is_public_path("/api/netboot/pc/boot.ipxe") and not is_public_path("/api/netboot")
    assert "/api/netboot/pc/" in EXEMPT_PREFIXES


def test_unknown_pcs_and_tokens_from_one_address_are_refused_for_an_hour(nb):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    pc_client = _pc_client()
    for _ in range(20):
        assert pc_client.get("/api/netboot/pc/t/" + "x" * 43 + "/f/linux").status_code == 404
    assert pc_client.get("/api/netboot/pc/boot.ipxe").status_code == 429


def test_a_file_that_cannot_be_made_says_not_ready(nb, monkeypatch):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    pc_client = _pc_client()
    token = pc_client.get(f"/api/netboot/pc/m/{PC}/boot.ipxe").text.split("/api/netboot/pc/t/")[1].split("/")[0]

    def no_script():
        raise ValueError("This Kiboto is not a released version, so it has no install script to hand out.")

    monkeypatch.setattr(netboot, "extra_initrd", no_script)
    r = pc_client.get(f"/api/netboot/pc/t/{token}/f/kiboto.cpio.gz")
    assert r.status_code == 503 and token not in r.text


# ---- Look for PCs ---------------------------------------------------------------------------------


def test_look_for_pcs_lists_the_others_that_asked(client, auth_headers, nb):
    _ready()
    r = client.post("/api/netboot/look", json={"on": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["look_until"] > time.time()
    assert nb.applied[-1] == ("enp3s0", [], True)
    now = time.time()
    nb.seen = [
        {"mac": "52:54:00:aa:bb:cc", "firmware": "uefi", "at": now, "armed": False},
        {"mac": PC, "firmware": "bios", "at": now, "armed": True},  # readied: not a new find
        {"mac": "52:54:00:00:00:99", "firmware": "bios", "at": now - 3600, "armed": False},  # before looking
    ]
    seen = client.get("/api/netboot?service=1", headers=auth_headers).json()["seen"]
    assert [s["mac"] for s in seen] == ["52:54:00:aa:bb:cc"] and seen[0]["known"] is False
    client.post("/api/netboot/look", json={"on": False}, headers=auth_headers)
    assert netboot.state()["look_until"] == 0 and nb.applied[-1] == ("enp3s0", [], False)


def test_after_a_restart_jobs_in_time_are_answered_again(nb, monkeypatch):
    _ready()
    netboot.arm(_pc()["id"], "kiboto_os", "admin")
    nb.applied.clear()
    monkeypatch.setattr(netboot, "_spawn", lambda target, name: target())
    netboot.at_start()
    assert nb.applied == [("enp3s0", [{"mac": PC, "sb": True}], False)]


def test_the_root_side_is_asked_with_exact_arguments(nb, monkeypatch):
    asked = []
    monkeypatch.undo()
    monkeypatch.setattr(netboot.door, "via", lambda op, here, **args: asked.append((op, args)) or {"running": True})
    monkeypatch.setattr(netboot, "web_port", lambda: 8082)
    netboot._apply(dict(PORT), [{"mac": PC, "sb": True}], False)
    netboot._service_status()
    netboot._install_packages()
    assert asked == [
        (
            "netboot.apply",
            {
                "interface": "enp3s0",
                "network": "192.0.2.0/24",
                "http": "192.0.2.10:8082",
                "machines": [{"mac": PC, "sb": True}],
                "look": False,
            },
        ),
        ("netboot.status", {}),
        ("packages.netboot", {}),
    ]


def test_neighbour_table(tmp_path):
    table = tmp_path / "arp"
    table.write_text(
        "IP address       HW type     Flags       HW address            Mask     Device\n"
        "192.0.2.77       0x1         0x2         52:54:00:12:34:56     *        enp3s0\n"
        "192.0.2.78       0x1         0x0         00:00:00:00:00:00     *        enp3s0\n"
    )
    assert netboot.neighbour_mac("192.0.2.77", str(table)) == PC
    assert netboot.neighbour_mac("192.0.2.78", str(table)) == ""
    assert netboot.neighbour_mac("192.0.2.77", str(tmp_path / "missing")) == ""


def test_the_tftp_folder_is_written_from_fixed_sources(nb, tmp_path, monkeypatch):
    ipxe = tmp_path / "ipxe"
    ipxe.mkdir()
    for name in ("undionly.kpxe", "snponly.efi"):
        (ipxe / name).write_bytes(name.encode())
    monkeypatch.setattr(netboot_host, "IPXE_DIR", str(ipxe))
    data = tmp_path / "data"
    sets = {}
    for name in ("bootnetx64.efi", "grubx64.efi"):
        p = tmp_path / name
        p.write_bytes(name.encode())
        sets[name] = str(p)
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": sets.get(name, ""))
    top = netboot.write_tftp(str(data))
    assert (Path(top) / "debian-installer/amd64/bootnetx64.efi").read_bytes() == b"bootnetx64.efi"
    assert (Path(top) / "snponly.efi").read_bytes() == b"snponly.efi"
    monkeypatch.undo()
    monkeypatch.setattr(netboot, "web_port", lambda: 8082)
    netboot.write_grub_stub(dict(PORT), str(data))
    with open(os.path.join(top, "debian-installer/amd64/grub/grub.cfg"), encoding="utf-8") as f:
        stub = f.read()
    # pxefix-1: Debian's GRUB 2.12 opens no connection for (http,host,port): the colon form only
    assert "configfile (http,192.0.2.10:8082)/api/netboot/pc/m/${net_default_mac}/grub-colon.cfg" in stub
    assert "(http,192.0.2.10,8082)" not in stub
    monkeypatch.setattr(netboot_host, "IPXE_DIR", str(ipxe))
    monkeypatch.setattr(netboot_debian, "path_of", lambda name, data_dir="": "")
    with pytest.raises(netboot.NetbootError):
        netboot.write_tftp(str(data))
