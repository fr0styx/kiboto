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


def _session_with(after_ready: str, on_open):
    """One session through a fake guacd that answers the handshake and then sends `after_ready`."""

    async def guacd(reader, writer):
        data = ""
        while "7.connect" not in data or not data.endswith(";"):
            data += (await reader.read(4096)).decode()
            if data == "6.select,3.rdp;":
                writer.write(gp.encode("args", "VERSION_1_5_0", "hostname", "password").encode())
                await writer.drain()
        writer.write((gp.encode("ready", "$conn-2") + after_ready).encode())
        await writer.drain()
        writer.close()

    async def run():
        server = await asyncio.start_server(guacd, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        ws = FakeWs([])
        params = {"hostname": "192.168.1.50", "password": GUEST}
        await asyncio.wait_for(guac_tunnel.run(ws, ("127.0.0.1", port), params, {}, on_open=on_open), timeout=5)
        server.close()
        return ws

    return asyncio.run(run())


def test_the_session_counts_as_open_at_the_first_frame_only_once():
    opened = []

    async def on_open():
        opened.append(1)

    ws = _session_with(gp.encode("size", 0, 800, 600) + gp.encode("sync", 1) + gp.encode("sync", 2), on_open)
    assert opened == [1]
    assert gp.encode("sync", 1) in "".join(ws.sent)


def test_a_refused_login_never_counts_as_open():
    opened = []

    async def on_open():
        opened.append(1)

    # guacd's answer to a wrong password (0x0301 is unauthorised), even if a frame follows it
    _session_with(gp.encode("error", "Authentication failure", 769) + gp.encode("sync", 1), on_open)
    _session_with("", on_open)  # guacd hung up without drawing anything
    assert opened == []


def test_the_open_watch_without_a_callback_does_nothing():
    watch = guac_tunnel.OpenWatch(None)
    asyncio.run(watch.see(gp.encode("sync", 1)))
    assert watch.decided is True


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
        "spice_usb": 0,
        "spice_screens": 1,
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


def test_a_failed_login_never_replaces_a_kept_password(data, monkeypatch):
    vm_desktop.remember("vm1", "anna", GUEST)
    other = "-".join(("Dummy", "Wrong", "12"))
    t = vm_desktop.issue_ticket("vm1", "u1", {"username": "bob", "password": other}, {}, remember=True)
    entry = vm_desktop.take_ticket(t, "vm1")
    _session_with(gp.encode("error", "Authentication failure", 769), None)  # what a refusal looks like
    assert vm_desktop.remembered("vm1") == ("anna", GUEST)  # nothing was kept for the refused one
    vm_desktop.remember_session({**entry, "remember": False})  # not ticked: nothing kept either
    assert vm_desktop.remembered("vm1") == ("anna", GUEST)
    vm_desktop.remember_session(entry)  # the session opened: now it replaces the old one
    assert vm_desktop.remembered("vm1") == ("bob", other)

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(vm_desktop, "remember", broken)
    vm_desktop.remember_session(entry)  # logged; the session is not ended by it
    assert vm_desktop.remembered("vm1") == ("bob", other)


def test_the_tunnel_keeps_the_ticked_password_only_after_the_session_opened(
    client, auth_headers, data, vm, monkeypatch
):
    from starlette.websockets import WebSocketDisconnect

    from backend.services import vm_view

    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    monkeypatch.setattr(vm_desktop, "address", lambda: ("127.0.0.1", 9))
    seen = {}

    async def fake_run(ws, address, params, screen, on_open=None):
        seen["kept_before"] = vm_desktop.remembered("vm1")
        if on_open is not None:
            await on_open()
        await ws.close()

    monkeypatch.setattr(guac_tunnel, "run", fake_run)
    url = "/api/vms/vm1/desktop/ticket"
    for remember, kept in ((False, ("", "")), (True, ("anna", GUEST))):
        body = {"username": "anna", "password": GUEST, "remember": remember}
        r = client.post(url, json=body, headers=auth_headers)
        with client.websocket_connect(r.json()["ws_path"], headers={"origin": "http://testserver"}) as ws:
            with pytest.raises(WebSocketDisconnect):  # the fake closes at once
                ws.receive_text()
        assert seen["kept_before"] == ("", "") and vm_desktop.remembered("vm1") == kept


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
    monkeypatch.setattr(vm_desktop, "_self", lambda: {"Id": "me", "HostConfig": {"NetworkMode": "host"}})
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
    assert vm_spice.args("vm1", vm) == []
    vm_desktop.set_machine("vm1", spice=True)
    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    assert vm_spice.module_present((str(module),))
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    out = vm_spice.args("vm1", vm)
    assert out[out.index("-spice") + 1].startswith("unix=on,addr=")  # its own socket (ADR 0031)
    assert "ich9-intel-hda,id=kbhda0" in out and "spicevmc,id=kbspice0,name=vdagent" in out
    assert "password" not in " ".join(out)  # no password at all: QEMU refuses until one is set
    clip = vm_spice.args("vm1", {**vm, "clipboard_channel": True, "machine": "pc"})
    assert "intel-hda,id=kbhda0" in clip and not any("spicevmc" in a for a in clip)
    os.remove(module)
    assert vm_spice.module_present((str(module),)) is False


def test_the_desktop_app_file_and_its_one_minute_password():
    asked = []

    def qmp(command, arguments=None):
        asked.append((command, arguments))
        return {"return": {"enabled": True, "port": 61003}} if command == "query-spice" else {"return": {}}

    assert vm_spice.running_spice(qmp) == {"mode": "tcp", "port": 61003}  # started before ADR 0031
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
    # a machine on the private network hears that first, even with the service off
    vm["network_mode"] = "slirp"
    assert client.post(url, json={}, headers=auth_headers).json()["text"]["msg_key"] == "srv.vmdesk_nat"
    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    assert client.post(url, json={}, headers=auth_headers).json()["text"]["msg_key"] == "srv.vmdesk_nat"
    vm["network_mode"] = "bridge"
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    assert client.post(url, json={}, headers=auth_headers).json()["text"]["msg_key"] == "srv.vmdesk_creds"
    r = client.post(url, json={"username": "anna", "password": GUEST, "remember": True}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["remembered"] is False  # not kept before the machine took it
    entry = vm_desktop.take_ticket(r.json()["ticket"], "vm1")
    assert entry["params"]["hostname"] == "192.168.1.50" and entry["params"]["password"] == GUEST
    assert entry["remember"] is True and vm_desktop.remembered("vm1") == ("", "")
    vm_desktop.remember_session(entry)  # what the tunnel does once the session opened
    r = client.post(url, json={}, headers=auth_headers)  # the remembered account opens it now
    assert vm_desktop.take_ticket(r.json()["ticket"], "vm1")["params"]["username"] == "anna"
    view = client.put("/api/vms/vm1/desktop", json={"forget_password": True, "spice": True}, headers=auth_headers)
    assert view.json()["remembered"] is False and view.json()["spice"] is True


def test_the_desktop_app_file_only_on_the_home_network(client, auth_headers, vm, monkeypatch):
    from backend.services import vm_qemu

    r = client.post("/api/vms/vm1/spice/file", headers=auth_headers)
    assert r.status_code == 403  # the test client's address is not on a home network
    from backend.api import vm_desktop as api

    monkeypatch.setattr(api.console_shares, "from_home", lambda ip, headers, peer="": True)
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


def _asker(*scopes):
    from backend.auth import AuthenticatedPrincipal

    return AuthenticatedPrincipal(user_id="u-" + scopes[0], username="pat", role_id="custom", scopes=list(scopes))


def test_remember_signs_in_with_nla_so_a_refused_password_is_never_kept(data, vm, monkeypatch):
    """SE-7: a guest without NLA draws its own login screen (frames, a sync) before refusing a
    password, so a ticked "Remember" asks guacd for NLA, where the password is checked first."""
    from backend.api import vm_desktop as api
    from backend.services import vm_view

    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    boss = _asker("vms:manage")
    ticked = api.VmDesktopTicket(username="anna", password=GUEST, remember=True)
    res = api.create_desktop_ticket(ticked, "vm1", boss)
    assert res["security"] == "nla"
    params = vm_desktop.take_ticket(res["ticket"], "vm1")["params"]
    assert params["security"] == "nla"
    assert gp.rdp_values(["VERSION_1_5_0", "security", "ignore-cert"], params) == ["VERSION_1_5_0", "nla", "true"]
    plain = api.create_desktop_ticket(api.VmDesktopTicket(username="anna", password=GUEST), "vm1", boss)
    assert plain["security"] == "any" and "security" not in vm_desktop.take_ticket(plain["ticket"], "vm1")["params"]


def test_only_those_who_look_after_the_machine_use_its_remembered_account(data, vm, monkeypatch):
    """SE-8: the remembered guest account is per machine, so someone who may only open its
    desktop (vms:console, vms:write) types the password; vms:manage and system:config use it."""
    from backend.api import vm_desktop as api
    from backend.errors import ApiError
    from backend.services import vm_view

    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    vm_desktop.remember("vm1", "anna", GUEST)
    assert vm_desktop.remembered("vm1") == ("anna", GUEST)
    for scopes in (["vms:console"], ["vms:write", "vms:read"]):
        with pytest.raises(ApiError) as e:
            api.create_desktop_ticket(api.VmDesktopTicket(), "vm1", _asker(*scopes))
        assert e.value.status_code == 400
        assert api.get_machine_desktop("vm1", _asker(*scopes))["remembered_usable"] is False
        typed = api.create_desktop_ticket(api.VmDesktopTicket(username="bo", password="x"), "vm1", _asker(*scopes))
        assert vm_desktop.take_ticket(typed["ticket"], "vm1")["params"]["username"] == "bo"
    for scopes in (["vms:manage"], ["system:config"]):
        res = api.create_desktop_ticket(api.VmDesktopTicket(), "vm1", _asker(*scopes))
        assert vm_desktop.take_ticket(res["ticket"], "vm1")["params"]["password"] == GUEST
        assert api.get_machine_desktop("vm1", _asker(*scopes))["remembered_usable"] is True


# ---- audit 8 (L2, L3, L4) and the trial's Bridge fallback ----


def test_someone_who_may_not_use_the_kept_account_cannot_replace_it(data, vm, monkeypatch):
    from backend.api import vm_desktop as api
    from backend.services import vm_view

    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "192.168.1.50"})
    ticked = api.VmDesktopTicket(username="guest", password="x", remember=True)
    for scopes in (["vms:write", "vms:read"], ["vms:console"]):
        res = api.create_desktop_ticket(ticked, "vm1", _asker(*scopes))
        entry = vm_desktop.take_ticket(res["ticket"], "vm1")
        assert entry["remember"] is False and res["security"] == "any"
    res = api.create_desktop_ticket(ticked, "vm1", _asker("vms:manage"))
    assert vm_desktop.take_ticket(res["ticket"], "vm1")["remember"] is True


def test_an_unused_ticket_and_its_password_go_when_it_runs_out(monkeypatch):
    timers = []

    class FakeTimer:
        def __init__(self, secs, fn):
            self.secs, self.fn, self.daemon = secs, fn, False
            timers.append(self)

        def start(self):
            self.started = True

    monkeypatch.setattr(vm_desktop, "_TICKETS", {})
    monkeypatch.setattr(vm_desktop.threading, "Timer", FakeTimer)
    t = vm_desktop.issue_ticket("vm1", "u1", {"password": GUEST}, {})
    (timer,) = timers
    assert timer.started and timer.daemon and timer.secs > vm_desktop.TICKET_SECS
    timer.fn()  # still in time: kept
    assert t in vm_desktop._TICKETS
    vm_desktop._TICKETS[t]["expires_at"] = 0
    timer.fn()  # its time is up: gone, with nobody opening another remote desktop
    assert vm_desktop._TICKETS == {}
    late = vm_desktop.issue_ticket("vm1", "u1", {"password": GUEST}, {})
    vm_desktop._TICKETS[late]["expires_at"] = 0
    assert vm_desktop.take_ticket("zdt_other", "vm1") is None and vm_desktop._TICKETS == {}


def test_guacd_connects_only_to_a_home_network_address_the_guest_reports(data, vm, monkeypatch):
    from backend.api import vm_desktop as api
    from backend.errors import ApiError
    from backend.services import vm_view

    monkeypatch.setattr(vm_desktop, "enabled", lambda: True)
    typed = api.VmDesktopTicket(username="anna", password=GUEST)
    for odd in ("rdp.example.org", "8.8.8.8", "127.0.0.1", "192.168.1.50; x"):
        monkeypatch.setattr(vm_view, "light", lambda v, running, ip=odd: {"ip": ip})
        with pytest.raises(ApiError) as e:
            api.create_desktop_ticket(typed, "vm1", _asker("vms:manage"))
        assert e.value.status_code == 409 and e.value.text["msg_key"] == "srv.vmdesk_badip"
    monkeypatch.setattr(vm_view, "light", lambda v, running: {"ip": "10.0.0.7"})
    res = api.create_desktop_ticket(typed, "vm1", _asker("vms:manage"))
    assert vm_desktop.take_ticket(res["ticket"], "vm1")["params"]["hostname"] == "10.0.0.7"


def test_a_guest_agent_name_is_not_taken_for_an_address(monkeypatch):
    from backend.services import vm_guest

    answer = {
        "return": [
            {"name": "eth0", "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "rdp.example.org"}]},
            {"name": "eth1", "ip-addresses": [{"ip-address-type": "ipv4", "ip-address": "192.168.1.51"}]},
        ]
    }
    monkeypatch.setattr(vm_guest, "_qga_command", lambda vm_id, cmd: answer)
    assert vm_guest._qga_guest_ipv4("vm1") == "192.168.1.51"


def test_after_a_bridge_fallback_the_desktop_says_the_bridge_is_not_there(client, auth_headers, data, vm):
    vm.update(network_mode="slirp", bridge="br0", network_fell_back=True)
    view = client.get("/api/vms/vm1/desktop", headers=auth_headers).json()
    assert view["bridged"] is False and view["fell_back"] is True and view["chosen"] == "br0"
    vm.update(bridge="nat", network_fell_back=False)
    view = client.get("/api/vms/vm1/desktop", headers=auth_headers).json()
    assert view["fell_back"] is False and view["chosen"] == "nat"


def test_an_error_after_the_joining_sync_keeps_nothing():
    """guacd sends cursor, mouse and a sync while the user joins, and the error after them."""
    opened = []

    async def on_open():
        opened.append(1)

    joining = gp.encode("cursor", 0, 0, -1, 0, 0, 0, 0) + gp.encode("mouse", 0, 0) + gp.encode("sync", 1)
    _session_with(joining + gp.encode("error", "Authentication failure", 769), on_open)
    _session_with(joining + gp.encode("size", 1, 64, 64) + gp.encode("sync", 2), on_open)  # not the screen
    assert opened == []
    _session_with(joining + gp.encode("size", 0, 1024, 768) + gp.encode("sync", 2), on_open)
    assert opened == [1]


def test_a_refusal_after_the_joining_sync_leaves_the_kept_password(data):
    vm_desktop.remember("vm1", "anna", GUEST)
    other = "-".join(("Dummy", "Wrong", "12"))
    t = vm_desktop.issue_ticket("vm1", "u1", {"username": "bob", "password": other}, {}, remember=True)
    entry = vm_desktop.take_ticket(t, "vm1")

    async def on_open():
        vm_desktop.remember_session(entry)

    joining = gp.encode("mouse", 0, 0) + gp.encode("sync", 1)
    _session_with(joining + gp.encode("error", "Authentication failure", 769), on_open)
    assert vm_desktop.remembered("vm1") == ("anna", GUEST)
    _session_with(joining + gp.encode("size", 0, 1024, 768) + gp.encode("sync", 2), on_open)
    assert vm_desktop.remembered("vm1") == ("bob", other)


def test_guacd_is_told_the_session_ended_when_the_browser_leaves():
    heard = []

    async def guacd(reader, writer):
        data = ""
        while "7.connect" not in data or not data.endswith(";"):
            data += (await reader.read(4096)).decode()
            if data == "6.select,3.rdp;":
                writer.write(gp.encode("args", "VERSION_1_5_0", "hostname").encode())
                await writer.drain()
        writer.write(gp.encode("ready", "$conn-3").encode())
        await writer.drain()
        rest = ""
        while "10.disconnect;" not in rest:
            more = (await reader.read(4096)).decode()
            if not more:
                break
            rest += more
        heard.append(rest)
        writer.close()

    async def run():
        server = await asyncio.start_server(guacd, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        ws = FakeWs([])  # the tab closes: the browser's side ends
        await asyncio.wait_for(guac_tunnel.run(ws, ("127.0.0.1", port), {"hostname": "h"}, {}), timeout=5)
        await asyncio.sleep(0)
        server.close()
        await server.wait_closed()

    asyncio.run(run())
    assert heard and heard[0].endswith(gp.encode("disconnect"))


def test_telling_guacd_is_best_effort():
    class Gone:
        def write(self, data):
            raise ConnectionResetError("gone")

    asyncio.run(guac_tunnel._say_disconnect(Gone()))  # logged only


_REFS = ("bus", "chardev", "drive", "netdev", "audiodev", "fsdev")


def _undefined_refs(cmd):
    """Every bus=, chardev=, drive=, netdev=, audiodev= and fsdev= must name an id defined earlier
    in the command (a bus is a device's id plus .N): QEMU refuses the start otherwise."""
    ids, buses, missing = set(), set(), []
    for arg in cmd:
        fields = dict(f.split("=", 1) for f in arg.split(",") if "=" in f)
        for ref in _REFS:
            want = fields.get(ref)
            if want and want not in (buses if ref == "bus" else ids):
                missing.append(f"{ref}={want}")
        if fields.get("id"):
            ids.add(fields["id"])
            buses.update(f"{fields['id']}.{n}" for n in range(4))
    return missing


def _whole_command(tmp_path, monkeypatch, **vm_fields):
    from backend.services import vm_qemu, vm_unit, vm_usb

    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])  # never the real USB bus
    monkeypatch.setattr(vm_unit, "in_units", lambda *_a, **_kw: True)
    monkeypatch.setattr(vm_unit, "stop_socket", lambda vm_id, **_kw: str(tmp_path / f"{vm_id}-stop.sock"))
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = {"id": "vm1", "name": "Den", "machine": "q35", "firmware": "seabios", **vm_fields}
    return vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm1",
        vm_dir=str(tmp_path),
        target_vm=vm,
        ram_mb=1024,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=3,
        sock_path=str(tmp_path / "serial.sock"),
        qmp_path=str(tmp_path / "qmp.sock"),
        qga_path=str(tmp_path / "qga.sock"),
        use_bridge=False,
        bridge_name="br0",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )


def test_the_reference_check_catches_a_port_before_its_bus():
    assert _undefined_refs(["-device", "virtserialport,bus=qga-serial.0,chardev=c0"]) == [
        "bus=qga-serial.0",
        "chardev=c0",
    ]
    assert _undefined_refs(["-chardev", "socket,id=c0", "-device", "virtio-serial-pci,id=qga-serial"]) == []


def test_an_android_machine_gets_a_tablet_pointer_on_the_usb_controller(data, tmp_path, monkeypatch):
    cmd = _whole_command(tmp_path, monkeypatch, tablet_input=True)
    assert "usb-tablet,bus=xhci.0,id=tablet0" in cmd
    assert _undefined_refs(cmd) == []  # the controller comes first
    assert not any("usb-tablet" in a for a in _whole_command(tmp_path, monkeypatch))  # others: none


@pytest.mark.parametrize("clipboard", [False, True])
def test_a_machine_with_spice_on_gets_a_command_qemu_can_start(data, tmp_path, monkeypatch, clipboard):
    vm_desktop.set_machine("vm1", spice=True)
    cmd = _whole_command(tmp_path, monkeypatch, clipboard_channel=clipboard)
    assert "-spice" in cmd
    assert _undefined_refs(cmd) == []  # the SPICE agent port came before the serial bus (8 Dec trial)
    ports = [a for a in cmd if "name=com.redhat.spice.0" in a]
    assert len(ports) == 1  # SPICE and the clipboard channel on together: one port of that name
    assert ("chardev=vdagent0" in ports[0]) is clipboard


def test_a_spice_machine_command_has_one_tablet_after_its_controller(data, tmp_path, monkeypatch):
    vm_desktop.set_machine("vm1", spice=True)
    for fields in ({}, {"tablet_input": True}):
        cmd = _whole_command(tmp_path, monkeypatch, **fields)
        assert sum("usb-tablet" in a for a in cmd) == 1
        assert _undefined_refs(cmd) == []
