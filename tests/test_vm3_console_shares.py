"""Console share links (ADR 0016): what a viewer may send, the links' life, and the routes."""

import asyncio
import struct
import time

import pytest

from backend.services import console_shares as cs
from backend.services import rfb_filter as rf
from backend.services import vm_store


@pytest.fixture(autouse=True)
def _no_bridges_here(monkeypatch):
    """This machine's container and VM bridges are stubbed: never the test machine's own."""
    from backend.services import ssrf_guard

    monkeypatch.setattr(ssrf_guard, "container_networks", lambda: [])


HANDSHAKE = b"RFB 003.008\n" + b"\x01" + b"\x00"  # version, security "none", exclusive ClientInit


def _filter(mode):
    f = rf.ClientFilter(mode)
    out = f.feed(HANDSHAKE)
    assert out == b"RFB 003.008\n\x01\x01"  # the viewer's ClientInit is always made shared
    return f


def _encodings(*encs):
    return struct.pack(">BxH", 2, len(encs)) + b"".join(struct.pack(">i", e) for e in encs)


KEY = struct.pack(">BBxxI", 4, 1, 0x61)
POINTER = struct.pack(">BBHH", 5, 1, 10, 10)
UPDATE = struct.pack(">BBHHHH", 3, 1, 0, 0, 640, 480)
CUT = struct.pack(">BxxxI", 6, 5) + b"hello"
XVP_REBOOT = bytes([250, 0, 1, 3])
EXT_KEY = struct.pack(">BBHII", 255, 0, 1, 0x61, 30)


def test_view_passes_screen_requests_and_drops_every_input():
    f = _filter("view")
    assert f.feed(UPDATE) == UPDATE
    assert f.feed(KEY + POINTER + CUT + XVP_REBOOT + EXT_KEY) == b""
    assert f.feed(struct.pack(">BxHHBx", 251, 800, 600, 0)) == b""  # the guest's screen size too


def test_view_never_offers_the_clipboard_and_no_link_offers_power_or_sound():
    f = _filter("view")
    out = f.feed(_encodings(7, rf.EXTENDED_CLIPBOARD, rf.XVP, rf.QEMU_AUDIO, -223))
    assert out == _encodings(7, -223)
    c = _filter("control")
    assert c.feed(_encodings(7, rf.EXTENDED_CLIPBOARD, rf.XVP)) == _encodings(7, rf.EXTENDED_CLIPBOARD)


def test_control_passes_keys_and_pointer_but_not_the_viewers_clipboard_or_power():
    f = _filter("control")
    assert f.feed(KEY + POINTER + EXT_KEY) == KEY + POINTER + EXT_KEY
    assert f.feed(CUT + XVP_REBOOT) == b""
    provide = struct.pack(">BxxxiI", 6, -8, 1 << 28 | 1) + b"\x00\x00\x00\x00"
    request = struct.pack(">BxxxiI", 6, -4, 1 << 25 | 1)
    assert f.feed(provide) == b""
    assert f.feed(request) == request  # asking for the machine's text is fine


def test_messages_split_across_frames_are_put_together():
    f = _filter("control")
    data = KEY + POINTER
    out = b"".join(f.feed(data[i : i + 3]) for i in range(0, len(data), 3))
    assert out == data


def test_unknown_messages_old_protocols_and_passwords_close_the_connection():
    with pytest.raises(rf.RfbRefused):
        _filter("view").feed(bytes([99, 0, 0, 0]))
    with pytest.raises(rf.RfbRefused):
        rf.ClientFilter("view").feed(b"RFB 003.003\n")
    with pytest.raises(rf.RfbRefused):
        rf.ClientFilter("control").feed(b"RFB 003.008\n\x02")
    with pytest.raises(rf.RfbRefused):
        _filter("control").feed(struct.pack(">BxxxI", 6, rf.MAX_MESSAGE + 1))
    with pytest.raises(ValueError):
        rf.ClientFilter("admin")


@pytest.fixture
def allowed(monkeypatch, tmp_path):
    monkeypatch.setattr(cs.config, "DATA_DIR", str(tmp_path))
    told = []
    monkeypatch.setattr(cs, "_tell_maker", lambda row, ip, agent: told.append(row["id"]))
    cs.set_allowed(True, "admin")
    yield told
    cs._REVOKED.clear()


MAKER = {
    "id": "admin-00000000-0000-0000-0000-000000000001",
    "username": "admin",
}  # a real maker: links hold while it may share


def test_links_are_off_until_allowed_and_turning_them_off_stops_them(monkeypatch, tmp_path):
    monkeypatch.setattr(cs.config, "DATA_DIR", str(tmp_path))
    assert cs.allowed() is False
    cs.set_allowed(True)
    made = cs.create("vm1", "Box", "view", 60, "", MAKER)
    assert cs.list_for("vm1")[0]["id"] == made["share"]["id"]
    cs.set_allowed(False)
    assert cs.list_for("vm1") == [] and made["share"]["id"] in cs._REVOKED


def test_a_link_opens_in_one_browser_only(allowed):
    made = cs.create("vm1", "Box", "view", 60, "", MAKER)
    token = made["token"]
    assert token.startswith("zcs_") and "token" not in made["share"]
    share, cookie = cs.open_link(token, "", "", "192.168.1.20", "Firefox")
    assert share["opened_ip"] == "192.168.1.20" and allowed == [share["id"]]  # the maker is told once
    again, cookie2 = cs.open_link(token, "", cookie, "192.168.1.20", "Firefox")  # the same browser
    assert cookie2 == cookie and again["opens"] == 2 and allowed == [share["id"]]
    with pytest.raises(cs.ShareRefused) as e:
        cs.open_link(token, "", "", "192.168.1.30", "Chrome")
    assert e.value.why == "other_device"
    assert cs.by_cookie(cookie)["id"] == share["id"]
    with pytest.raises(cs.ShareRefused):
        cs.by_cookie(f"{share['id']}.Dummy-Other-77")


def test_pins_wrong_tokens_and_the_life_of_a_link(allowed):
    made = cs.create("vm1", "Box", "control", 30, "123456", MAKER)
    for pin, why in (("", "pin_needed"), ("654321", "pin_wrong")):
        with pytest.raises(cs.ShareRefused) as e:
            cs.open_link(made["token"], pin, "", "10.0.0.2", "")
        assert e.value.why == why
    assert cs.open_link(made["token"], "123456", "", "10.0.0.2", "")[0]["mode"] == "control"
    with pytest.raises(cs.ShareRefused) as e:
        cs.open_link("zcs_" + "x" * 43, "", "", "10.0.0.2", "")
    assert e.value.why == "unknown"
    long = cs.create("vm1", "Box", "view", 10_000, "", MAKER)["share"]
    assert long["expires_at"] - long["created_at"] <= cs.MAX_MINUTES * 60 + 1  # 24 hours at most
    with pytest.raises(ValueError):
        cs.create("vm1", "Box", "view", 60, "12ab", MAKER)


def test_too_many_wrong_pins_stop_the_link(allowed):
    made = cs.create("vm1", "Box", "view", 60, "123456", MAKER)
    for _ in range(cs.PIN_TRIES):
        with pytest.raises(cs.ShareRefused):
            cs.open_link(made["token"], "000000", "", "10.0.0.2", "")
    with pytest.raises(cs.ShareRefused) as e:
        cs.open_link(made["token"], "123456", "", "10.0.0.2", "")
    assert e.value.why == "revoked"


def test_stopping_closes_an_open_screen_at_once(allowed):
    made = cs.create("vm1", "Box", "view", 60, "", MAKER)
    live = cs.watcher(made["share"])
    assert asyncio.run(live()) is True
    assert cs.revoke("vm1", made["share"]["id"], "admin") is True
    assert asyncio.run(live()) is False
    assert cs.revoke("vm1", made["share"]["id"]) is False
    ended = dict(cs.create("vm1", "Box", "view", 60, "", MAKER)["share"], expires_at=time.time() - 1)
    assert asyncio.run(cs.watcher(ended)()) is False
    other = cs.create("vm2", "Two", "view", 60, "", MAKER)["share"]
    assert cs.revoke_vm("vm2") == 1 and cs.still_in_force(other["id"]) is False


def test_only_the_home_network_and_the_tailnet():
    assert cs.from_home("192.168.1.5", {}) and cs.from_home("100.101.102.103", {}) and cs.from_home("::1", {})
    assert not cs.from_home("8.8.8.8", {})
    assert not cs.from_home("192.168.1.5", {"tailscale-funnel-request": "?1"})
    assert not cs.from_home("testclient", {})


def test_a_links_ticket_is_marked_and_the_proxy_gets_a_filter_and_a_watch(allowed):
    share = cs.create("vm1", "Box", "view", 60, "", MAKER)["share"]
    ticket = cs.issue_ticket(share)
    try:
        assert cs.peek_ticket(ticket) == {"id": share["id"], "mode": "view", "expires_at": share["expires_at"]}
        assert ticket in vm_store._CONSOLE_TICKETS  # peeking leaves it unused
        opts = cs.proxy_options(cs.peek_ticket(ticket))
        assert set(opts) == {"client_filter", "watch"}
        assert cs.proxy_options(None) == {} and cs.peek_ticket("zct_other") is None
    finally:
        vm_store._CONSOLE_TICKETS.pop(ticket, None)


def test_share_tokens_are_never_a_session():
    from backend.auth import get_current_session

    for token in ("zcs_" + "a" * 43, "zdt_" + "b" * 43):
        assert get_current_session(token) is None


# ---- the routes ----


@pytest.fixture
def vm(monkeypatch):
    from backend.services import vm_qemu

    monkeypatch.setattr(vm_qemu, "_load_vms", lambda: [{"id": "vm1", "name": "Box", "state": "running"}])


def test_making_links_needs_them_allowed_and_control_needs_the_password(client, auth_headers, allowed, vm):
    cs.set_allowed(False)
    r = client.post("/api/vms/vm1/console-shares", json={"mode": "view"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["text"]["msg_key"] == "srv.vmshare_off"
    assert client.put("/api/console-share/settings", json={"allowed": True}, headers=auth_headers).json()["allowed"]
    r = client.post("/api/vms/vm1/console-shares", json={"mode": "control"}, headers=auth_headers)
    assert r.status_code == 403 and r.json()["error"] == "reauth_failed"
    r = client.post(
        "/api/vms/vm1/console-shares",
        json={"mode": "control", "current_password": "admin", "minutes": 15},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["path"] == f"/console-share/#{body['token']}" and body["share"]["mode"] == "control"
    links = client.get("/api/vms/vm1/console-shares", headers=auth_headers).json()["links"]
    assert [lk["id"] for lk in links] == [body["share"]["id"]] and "token_hash" not in links[0]
    gone = client.delete(f"/api/vms/vm1/console-shares/{body['share']['id']}", headers=auth_headers)
    assert gone.status_code == 200
    assert client.delete(f"/api/vms/vm1/console-shares/{body['share']['id']}", headers=auth_headers).status_code == 404


@pytest.mark.real_confirmations
def test_allowing_links_is_confirmed(client, auth_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(cs.config, "DATA_DIR", str(tmp_path))
    assert client.put("/api/console-share/settings", json={"allowed": True}, headers=auth_headers).status_code == 428
    assert client.put("/api/console-share/settings", json={"allowed": False}, headers=auth_headers).status_code == 200


def test_opening_a_link_sets_a_cookie_limited_to_the_share_page(client, allowed, vm, monkeypatch):
    from backend.api import console_share as api

    made = cs.create("vm1", "Box", "view", 60, "", MAKER)
    same = {"origin": "http://testserver"}
    assert client.post("/console-share/open", json={"token": made["token"]}, headers=same).json()["why"] == "outside"
    monkeypatch.setattr(api, "_ip", lambda request: "192.168.1.9")
    assert client.post("/console-share/open", json={"token": made["token"]}).json()["why"] == "cross_site"
    r = client.post("/console-share/open", json={"token": made["token"]}, headers=same)
    assert r.status_code == 200, r.text
    cookie = r.headers["set-cookie"]
    assert "Path=/console-share" in cookie and "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    t = client.post("/console-share/ticket", headers=same)
    assert t.status_code == 200 and t.json()["mode"] == "view"
    ticket = t.json()["ws_path"].split("ticket=")[1]
    assert cs.peek_ticket(ticket)["id"] == made["share"]["id"]
    vm_store._CONSOLE_TICKETS.pop(ticket, None)
    client.cookies.clear()
    assert client.post("/console-share/ticket", headers=same).json()["why"] == "no_cookie"
    cs.set_allowed(False)
    assert client.post("/console-share/open", json={"token": made["token"]}, headers=same).status_code == 404


def test_a_link_never_opens_the_serial_console_and_its_screen_is_filtered(client, allowed, vm, monkeypatch):
    from backend.services import console_proxy, vm_qemu

    share = cs.create("vm1", "Box", "view", 60, "", MAKER)["share"]
    ticket = cs.issue_ticket(share)
    with pytest.raises(Exception), client.websocket_connect(f"/api/vms/vm1/serial/ws?ticket={ticket}"):  # noqa: B017
        pass
    vm_store._CONSOLE_TICKETS.pop(ticket, None)

    seen = {}

    async def proxy(ws, host, port, **kw):
        seen.update(kw)
        await ws.close()

    started = []
    alive = {"v": True}
    monkeypatch.setattr(console_proxy, "stream_socket_to_websocket", proxy)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: alive["v"])
    monkeypatch.setattr(vm_qemu, "_start_qemu", lambda *a, **_kw: started.append(a) or (True, ""))
    ticket = cs.issue_ticket(share)
    with client.websocket_connect(f"/api/vms/vm1/console/ws?ticket={ticket}") as ws:
        with pytest.raises(Exception):  # noqa: B017
            ws.receive_bytes()
    assert callable(seen["client_filter"]) and callable(seen["watch"])
    alive["v"] = False  # saved as running, its process gone: closed, never started
    ticket = cs.issue_ticket(share)
    with client.websocket_connect(f"/api/vms/vm1/console/ws?ticket={ticket}") as ws:
        with pytest.raises(Exception):  # noqa: B017
            ws.receive_bytes()
    assert started == []  # a link's viewer never starts the machine


def test_proxy_closes_a_shared_screen_when_its_link_ends(tmp_path):
    from unittest.mock import AsyncMock

    from backend.services.console_proxy import stream_socket_to_websocket

    async def run():
        async def serve(reader, writer):
            await reader.read(100)

        server = await asyncio.start_server(serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        ws = AsyncMock()

        async def never():
            await asyncio.sleep(10)
            return {"type": "websocket.disconnect"}

        ws.receive = never
        answers = iter([True, False])

        async def watch():
            return next(answers)

        await asyncio.wait_for(stream_socket_to_websocket(ws, "127.0.0.1", port, watch=watch), timeout=5)
        server.close()
        return ws

    ws = asyncio.run(run())
    assert ws.close.call_args.kwargs["reason"] == "Sharing ended"


def test_deleting_a_machine_stops_its_links_and_forgets_its_guest_password(allowed):
    from backend.api import vms
    from backend.services import vm_desktop

    share = cs.create("vm9", "Gone", "view", 60, "", MAKER)["share"]
    vm_desktop.remember("vm9", "anna", "Dummy-Other-77")
    vms._forget_desktops("vm9", "admin")
    assert cs.still_in_force(share["id"]) is False and vm_desktop.remembered("vm9") == ("", "")
