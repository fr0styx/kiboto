"""vmcv-f: a machine's page says who has its screen open ("used by Ana and Sam") and how much of its
disk is used ("41 of 128 GB used"), as the VMDetail board draws them.

The screen, the text console and the remote desktop each count their account while their websocket
is open (vm_viewers); a share link counts no one. The disk's used space is read only while the
machine runs, so a page of a stopped machine never wakes its pool."""

import os

import pytest

from backend import auth, users_db
from backend.api import vm_desktop as desktop_api
from backend.api import vms
from backend.services import console_proxy, console_shares, guac_tunnel, vm_desktop, vm_view, vm_viewers


def test_viewers_are_named_once_in_order_while_they_watch():
    with vm_viewers.watching("vm-1", "Sam"), vm_viewers.watching("vm-1", "ana"):
        with vm_viewers.watching("vm-1", "Sam"), vm_viewers.watching("vm-2", "Den"):
            assert vm_viewers.names("vm-1") == ["ana", "Sam"]
            assert vm_viewers.names("vm-2") == ["Den"]
        assert vm_viewers.names("vm-1") == ["ana", "Sam"]  # Sam's other screen is still open
        assert vm_viewers.names("vm-2") == []
    assert vm_viewers.names("vm-1") == [] and vm_viewers._OPEN == {}


def test_a_viewer_without_a_name_is_not_counted_and_a_failure_still_lets_go():
    with vm_viewers.watching("vm-1", ""):
        assert vm_viewers.names("vm-1") == []
    with pytest.raises(RuntimeError), vm_viewers.watching("vm-1", "Ana"):
        raise RuntimeError("the screen closed badly")
    assert vm_viewers._OPEN == {}


def test_at_most_a_few_names_are_listed():
    names = [f"Person {i}" for i in range(vm_viewers.LISTED + 3)]
    from contextlib import ExitStack

    with ExitStack() as stack:
        for n in names:
            stack.enter_context(vm_viewers.watching("vm-1", n))
        assert len(vm_viewers.names("vm-1")) == vm_viewers.LISTED


def test_the_shown_name_is_the_display_name_else_the_sign_in_name(monkeypatch):
    seen = []

    def user(user_id, **_kw):
        seen.append(user_id)
        return {"u1": {"username": "ana", "display_name": "Ana"}, "u2": {"username": "sam", "display_name": ""}}.get(
            user_id
        )

    monkeypatch.setattr(users_db, "get_user_by_id", user)
    assert vm_viewers.shown_name("u1", "ana") == "Ana"
    assert vm_viewers.shown_name("u2", "sam") == "sam"
    assert vm_viewers.shown_name("u3", "den") == "den"  # an account removed meanwhile
    assert vm_viewers.shown_name(None, "api") == "api" and vm_viewers.shown_name(None) == ""
    assert seen == ["u1", "u2", "u3"]

    def broken(user_id, **_kw):
        raise OSError("the accounts file is busy")

    monkeypatch.setattr(users_db, "get_user_by_id", broken)
    assert vm_viewers.shown_name("u1", "ana") == "ana"


def test_the_list_carries_the_viewers_of_a_running_machine_only(monkeypatch):
    monkeypatch.setattr(vm_view.vm_net, "view", lambda vm, running, **_kw: {"mode": "nat"})
    monkeypatch.setattr(vm_view.vm_stats, "stats", lambda vm, **_kw: None)
    monkeypatch.setattr(vm_view.vm_pending, "changes", lambda vm, **_kw: [])
    monkeypatch.setattr(vm_view.vm_guest, "_cached_vm_ip", lambda vm, **_kw: None)
    with vm_viewers.watching("vm-1", "Ana"):
        assert vm_view.light({"id": "vm-1", "state": "running"}, True)["viewers"] == ["Ana"]
        assert vm_view.light({"id": "vm-1", "state": "stopped"}, False)["viewers"] == []


def test_the_disk_used_is_what_its_file_holds_while_it_runs(tmp_path):
    disk = tmp_path / "disk.qcow2"
    with open(disk, "wb") as f:
        f.write(b"\x01" * 65536)
        f.truncate(64 * 1024 * 1024)  # sparse beyond the first 64 KiB
    vm = {"id": "vm-1", "disk_path": str(disk)}
    used = vm_view.disk_used(vm, True)
    assert used == os.stat(disk).st_blocks * 512
    assert 0 < used < 64 * 1024 * 1024
    assert vm_view.disk_used(vm, False) is None  # off: its pool may sleep
    assert vm_view.disk_used({"disk_path": str(tmp_path / "gone.qcow2")}, True) is None
    assert vm_view.disk_used({"disk_path": str(tmp_path)}, True) is None  # not a plain file
    assert vm_view.disk_used({}, True) is None


def test_the_full_record_says_the_disk_used(monkeypatch, tmp_path):
    disk = tmp_path / "d.img"
    disk.write_bytes(b"\x02" * 8192)
    monkeypatch.setattr(vm_view, "light", lambda vm, running, **_kw: {"ip": None})
    monkeypatch.setattr(vm_view.vm_guest, "agent_info", lambda vm_id, running, **_kw: {})
    monkeypatch.setattr(vm_view.vm_stats, "history", lambda vm_id, **_kw: None)
    out = vm_view.full({"id": "vm-1", "state": "running", "disk_path": str(disk)}, True)
    assert out["disk_used_bytes"] == os.stat(disk).st_blocks * 512
    assert vm_view.full({"id": "vm-1", "state": "stopped", "disk_path": str(disk)}, False)["disk_used_bytes"] is None


@pytest.fixture
def screen(monkeypatch, tmp_path):
    seen = {"names": []}
    monkeypatch.setattr(vms, "_console_credential", lambda ticket, vm_id, **_kw: {"user_id": "u1", "username": "ana"})
    monkeypatch.setattr(vms, "_viewer_name", lambda who, **_kw: "Ana" if who.get("user_id") == "u1" else "")
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda ws, is_cookie_auth=False, **_kw: True)
    monkeypatch.setattr(vms.vm_qemu, "_load_vms", lambda: [{"id": "vm-1", "name": "Den", "state": "running"}])
    monkeypatch.setattr(vms.vm_qemu, "_get_qemu_vnc_port", lambda v, vm_id, **_kw: 5901)
    monkeypatch.setattr(vms.vm_qemu, "_is_qemu_process_alive", lambda vm_id, **_kw: True)
    monkeypatch.setattr(vms.vm_qemu, "vnc_socket", lambda vm_id, **_kw: str(tmp_path / "vnc.sock"))

    async def fake_stream(ws, *a, **_kw):
        seen["names"].append(vm_viewers.names("vm-1"))
        await ws.close()

    monkeypatch.setattr(console_proxy, "stream_socket_to_websocket", fake_stream)
    monkeypatch.setattr(console_proxy, "stream_unix_socket_to_websocket", fake_stream)
    return seen


@pytest.mark.parametrize("kind", ["console", "serial"])
def test_the_screen_and_the_text_console_count_their_account_while_open(client, screen, kind):
    with client.websocket_connect(f"/api/vms/vm-1/{kind}/ws?ticket=t") as ws:
        ws.receive()
    assert screen["names"] == [["Ana"]]
    assert vm_viewers.names("vm-1") == []  # closed: no longer counted


def test_a_share_link_counts_no_one(client, screen, monkeypatch):
    monkeypatch.setattr(console_shares, "peek_ticket", lambda ticket, **_kw: {"id": "s1"})
    monkeypatch.setattr(console_shares, "proxy_options", lambda share, **_kw: {})
    with client.websocket_connect("/api/vms/vm-1/console/ws?ticket=t") as ws:
        ws.receive()
    assert screen["names"] == [[]]


def test_the_viewer_name_comes_from_the_account(monkeypatch):
    monkeypatch.setattr(vm_viewers, "shown_name", lambda user_id, username="", **_kw: f"{user_id}:{username}")
    assert vms._viewer_name({"user_id": "u1", "username": "ana"}) == "u1:ana"


def test_the_remote_desktop_counts_its_account_while_open(client, monkeypatch):
    seen = []
    monkeypatch.setattr(
        vm_desktop, "take_ticket", lambda ticket, vm_id, **_kw: {"user_id": "u2", "params": {}, "screen": {}}
    )
    monkeypatch.setattr(auth, "validate_websocket_origin", lambda ws, is_cookie_auth=False, **_kw: True)
    monkeypatch.setattr(vm_desktop, "address", lambda **_kw: ("127.0.0.1", 9))
    monkeypatch.setattr(desktop_api.vm_viewers, "shown_name", lambda user_id, username="", **_kw: f"Sam {user_id}")

    async def fake_run(ws, address, params, screen, on_open=None, **_kw):
        seen.append(vm_viewers.names("vm-1"))
        await ws.close()

    monkeypatch.setattr(guac_tunnel, "run", fake_run)
    with client.websocket_connect("/api/vms/vm-1/desktop/ws?ticket=zdt_x") as ws:
        ws.receive()
    assert seen == [["Sam u2"]] and vm_viewers.names("vm-1") == []
