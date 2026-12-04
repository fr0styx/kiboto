"""A machine's desktop with sound (ADR 0017): the Guacamole protocol, Kiboto's tunnel to guacd, the
guacd container, guest passwords, and the SPICE desktop app."""

import asyncio
import json
import os

import pytest

from backend import secret_box
from backend.services import guac_protocol as gp
from backend.services import guac_tunnel, vm_desktop, vm_spice

GUEST = "-".join(("Dummy", "Other", "77"))  # a made-up guest password, built here


def test_lengths_count_characters_not_bytes():
    assert gp.encode("key", "ü€", 1) == "3.key,2.ü€,1.1;"
    assert gp.parse("4.size,4.1024,3.768;5.mouse,1.1") == ([["size", "1024", "768"]], 20)
    with pytest.raises(gp.ProtocolError):
        gp.parse("x.size;")
    with pytest.raises(gp.ProtocolError):
        gp.parse("4.sizeX")


def test_guacd_text_is_cut_at_the_last_whole_instruction():
    s = gp.Splitter()
    assert s.feed("4.sync,3.123;4.na") == "4.sync,3.123;"
    assert s.feed("me,1.x;") == "4.name,1.x;"


def test_the_browser_may_send_input_but_never_files_or_new_pipes():
    text = gp.encode("key", 65, 1) + gp.encode("file", 1, "a.exe") + gp.encode("", "ping", 5) + gp.encode("pipe", 2)
    passed, internal = gp.from_browser(text)
    assert passed == gp.encode("key", 65, 1)
    assert internal == [["", "ping", "5"]]
    with pytest.raises(gp.ProtocolError):
        gp.from_browser("3.key,2.65")


def test_rdp_values_follow_guacds_order_and_keep_the_drive_off():
    args = ["VERSION_1_5_0", "hostname", "port", "enable-drive", "recording-path", "password"]
    values = gp.rdp_values(args, {"hostname": "192.168.1.50", "port": "3389", "password": GUEST})
    assert values == ["VERSION_1_5_0", "192.168.1.50", "3389", "false", "", GUEST]


class FakeWs:
    def __init__(self, incoming):
        self.sent = []
        self.closed = None
        self._incoming = list(incoming)

    async def send_text(self, text):
        self.sent.append(text)

    async def receive(self):
        if self._incoming:
            return {"type": "websocket.receive", "text": self._incoming.pop(0)}
        await asyncio.sleep(0.2)
        return {"type": "websocket.disconnect"}

    async def close(self, code=1000, reason=""):
        if self.closed is None:
            self.closed = (code, reason)


def test_the_tunnel_makes_the_handshake_and_carries_whole_instructions():
    got = []

    async def guacd(reader, writer):
        data = ""
        while "7.connect" not in data or not data.endswith(";"):
            data += (await reader.read(4096)).decode()
            if data.startswith("6.select,3.rdp;") and "args" not in got:
                got.append("args")
                writer.write(gp.encode("args", "VERSION_1_5_0", "hostname", "password", "disable-audio").encode())
                await writer.drain()
        got.append(data)
        writer.write((gp.encode("ready", "$conn-1") + gp.encode("sync", 1)).encode())
        await writer.drain()
        got.append((await reader.read(4096)).decode())
        writer.close()

    async def run():
        server = await asyncio.start_server(guacd, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        ws = FakeWs([gp.encode("", "ping", 9) + gp.encode("mouse", 1, 2, 0) + gp.encode("file", 1, "x")])
        params = {"hostname": "192.168.1.50", "password": GUEST, "disable-audio": "false"}
        screen = {"width": 1024, "height": 768, "dpi": 96, "audio": ["audio/L16"], "timezone": "Europe/Berlin"}
        await asyncio.wait_for(guac_tunnel.run(ws, ("127.0.0.1", port), params, screen), timeout=5)
        server.close()
        return ws

    ws = asyncio.run(run())
    handshake = got[1]
    assert "4.size,4.1024,3.768,2.96;" in handshake and "5.audio,9.audio/L16;" in handshake
    assert "8.timezone,13.Europe/Berlin;" in handshake
    assert handshake.endswith(gp.encode("connect", "VERSION_1_5_0", "192.168.1.50", GUEST, "false"))
    assert ws.sent[0] == gp.encode("", "$conn-1")  # the tunnel's id first, as guacamole-common-js expects
    assert gp.encode("sync", 1) in ws.sent and gp.encode("", "ping", 9) in ws.sent
    assert got[2] == gp.encode("mouse", 1, 2, 0)  # the file upload never reached guacd


def test_a_tunnel_to_nothing_closes_with_a_reason():
    ws = FakeWs([])
    asyncio.run(guac_tunnel.run(ws, ("127.0.0.1", 9), {}, {}))
    assert ws.closed[0] == 1011


@pytest.fixture
def data(monkeypatch, tmp_path):
    monkeypatch.setattr(vm_spice.config, "DATA_DIR", str(tmp_path))
    return tmp_path


def test_a_remembered_password_is_kept_sealed_and_can_be_forgotten(data):
    assert vm_desktop.machine("vm1") == {
        "rdp_port": 3389,
        "audio": True,
        "spice": False,
        "remembered": False,
        "user": "",
    }
    vm_desktop.remember("vm1", "anna", GUEST)
    raw = json.loads((data / "vm_desktop.json").read_text())["machines"]["vm1"]
    assert secret_box.is_sealed(raw["secret"]) and GUEST not in json.dumps(raw)
    assert vm_desktop.remembered("vm1") == ("anna", GUEST)
    assert vm_desktop.machine("vm1")["remembered"] is True
    vm_desktop.forget("vm1")
    assert vm_desktop.remembered("vm1") == ("", "")
    vm_desktop.set_machine("vm1", spice=True)
    vm_desktop.forget_machine("vm1")
    assert vm_desktop.machine("vm1")["spice"] is False


def test_desktop_tickets_are_single_use_and_for_one_machine():
    t = vm_desktop.issue_ticket("vm1", "u1", {"password": GUEST}, {})
    assert t.startswith("zdt_")
    assert vm_desktop.take_ticket(t, "vm2") is None
    t = vm_desktop.issue_ticket("vm1", "u1", {}, {})
    assert vm_desktop.take_ticket(t, "vm1")["user_id"] == "u1"
    assert vm_desktop.take_ticket(t, "vm1") is None


def test_guacd_runs_with_nothing_published_and_no_capabilities(monkeypatch, data):
    want = vm_desktop.desired({})
    host = want["HostConfig"]
    assert host["CapDrop"] == ["ALL"] and "no-new-privileges:true" in host["SecurityOpt"]
    assert host["PortBindings"]["4822/tcp"] == [{"HostIp": "127.0.0.1", "HostPort": "4822"}]
    shared = vm_desktop.desired({"HostConfig": {"NetworkMode": "kiboto_default"}})
    assert "PortBindings" not in shared["HostConfig"] and shared["HostConfig"]["NetworkMode"] == "kiboto_default"
    assert vm_desktop.address({"HostConfig": {"NetworkMode": "kiboto_default"}}) == ("kiboto-guacd", 4822)

    calls = []
    monkeypatch.setattr(vm_desktop, "_self", lambda: {"Id": "me"})
    monkeypatch.setattr(vm_desktop, "_docker", lambda m, p, body=None: calls.append((m, p)) or (404, None))
    from backend.services import container_mutator

    monkeypatch.setattr(container_mutator, "pull_container_image", lambda image, **k: None)
    with pytest.raises(vm_desktop.DesktopError):  # create answered 404
        vm_desktop.turn(True, "admin")
    assert ("POST", "/containers/create?name=kiboto-guacd") in calls
    calls.clear()
    off = vm_desktop.turn(False, "admin")
    assert off["enabled"] is False and off["browser_client"] is True  # the pages carry guacamole-common-js
    assert ("DELETE", "/containers/kiboto-guacd?force=true") in calls


def test_spice_is_off_until_turned_on_for_a_machine(data, tmp_path, monkeypatch):
    vm = {"id": "vm1", "machine": "q35"}
    assert vm_spice.args("vm1", vm, 3) == []
    vm_desktop.set_machine("vm1", spice=True)
    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    assert vm_spice.module_present((str(module),))
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    out = vm_spice.args("vm1", vm, 3)
    assert out[out.index("-spice") + 1].startswith("port=61003,")
    assert "ich9-intel-hda,id=kbhda0" in out and "spicevmc,id=kbspice0,name=vdagent" in out
    assert "password" not in " ".join(out)  # no password at all: QEMU refuses until one is set
    clip = vm_spice.args("vm1", {**vm, "clipboard_channel": True, "machine": "pc"}, 3)
    assert "intel-hda,id=kbhda0" in clip and not any("spicevmc" in a for a in clip)
    os.remove(module)
    assert vm_spice.module_present((str(module),)) is False


def test_the_desktop_app_file_and_its_one_minute_password():
    asked = []

    def qmp(command, arguments=None):
        asked.append((command, arguments))
        return {"return": {"enabled": True, "port": 61003}} if command == "query-spice" else {"return": {}}

    assert vm_spice.running_port(qmp) == 61003
    password = vm_spice.one_time_password(qmp)
    assert asked[1] == ("set_password", {"protocol": "spice", "password": password, "connected": "keep"})
    assert asked[2] == ("expire_password", {"protocol": "spice", "time": "+60"})
    with pytest.raises(RuntimeError):
        vm_spice.one_time_password(lambda c, a=None: {"error": {"desc": "no"}})
    vv = vm_spice.vv_file("Box\nevil=1", "nas.local", 61003, password)
    assert "host=nas.local\nport=61003\n" in vv and "delete-this-file=1" in vv and "\nevil=1" not in vv
    assert vm_spice.safe_host("nas.local:8443") == "nas.local"
    assert vm_spice.safe_host("[fd00::5]:8443") == "[fd00::5]"
    assert vm_spice.safe_host("evil.com\nport=1") == ""


@pytest.fixture
def vm(monkeypatch):
    from backend.services import vm_qemu

    box = {"id": "vm1", "name": "Box", "state": "running", "network_mode": "bridge"}
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [box])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    return box


def test_a_session_ticket_needs_the_service_a_bridged_running_machine_and_a_password(
    client, auth_headers, data, vm, monkeypatch
):
    from backend.services import vm_view

    url = "/api/vms/vm1/desktop/ticket"
    r = client.post(url, json={}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text"]["msg_key"] == "srv.vmdesk_off"
    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    vm["network_mode"] = "slirp"
    assert client.post(url, json={}, headers=auth_headers).json()["text"]["msg_key"] == "srv.vmdesk_nat"
    vm["network_mode"] = "bridge"
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    assert client.post(url, json={}, headers=auth_headers).json()["text"]["msg_key"] == "srv.vmdesk_creds"
    r = client.post(url, json={"username": "anna", "password": GUEST, "remember": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["remembered"] is True
    entry = vm_desktop.take_ticket(r.json()["ticket"], "vm1")
    assert entry["params"]["hostname"] == "192.168.1.50" and entry["params"]["password"] == GUEST
    r = client.post(url, json={}, headers=auth_headers)  # the remembered account opens it now
    assert vm_desktop.take_ticket(r.json()["ticket"], "vm1")["params"]["username"] == "anna"
    view = client.put("/api/vms/vm1/desktop", json={"forget_password": True, "spice": True}, headers=auth_headers)
    assert view.json()["remembered"] is False and view.json()["spice"] is True


def test_the_desktop_app_file_only_on_the_home_network(client, auth_headers, vm, monkeypatch):
    from backend.services import vm_qemu

    r = client.post("/api/vms/vm1/spice/file", headers=auth_headers)
    assert r.status_code == 403  # the test client's address is not on a home network
    from backend.api import vm_desktop as api

    monkeypatch.setattr(api.console_shares, "from_home", lambda ip, headers: True)
    monkeypatch.setattr(
        vm_qemu,
        "_qmp_command",
        lambda vm_id, c, a=None: {"return": {"enabled": True, "port": 61003}} if c == "query-spice" else {"return": {}},
    )
    r = client.post("/api/vms/vm1/spice/file", headers=auth_headers)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-virt-viewer")
    assert "port=61003" in r.text and "host=testserver" in r.text and r.headers["cache-control"] == "no-store"


@pytest.mark.real_confirmations
def test_turning_remote_desktop_on_is_confirmed(client, auth_headers):
    assert client.put("/api/vm-desktop", json={"on": True}, headers=auth_headers).status_code == 428
