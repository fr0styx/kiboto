"""smallgap: a machine's guest tools. Shut down asks the system inside through them first and presses
the power button only when they don't answer or refuse; the machine's page offers the one line that
installs them for its family of Linux systems, or for Windows puts the guest tools disc in. No
machine is touched: the guest agent, QEMU's monitor and the ISO folders are stand-ins."""

import asyncio
import json

import pytest

from backend.api import vm_page
from backend.api import vms as vms_api
from backend.services import vm_guest, vm_guest_tools, vm_host, vm_qemu, vm_store


class Agent:
    """The guest agent of one machine: answers a ping or not, and takes guest-shutdown or refuses it."""

    def __init__(self, answers=True, shutdown=None):
        self.answers = answers
        self.shutdown = {"error": "timed out"} if shutdown is None else shutdown  # it says nothing when it takes it
        self.sent = []

    def __call__(self, vm_id, command, timeout=1.0, arguments=None):
        self.sent.append((command, arguments))
        if not self.answers:
            return {"error": "guest agent socket not found"}
        if command == "guest-ping":
            return {"return": {}}
        return self.shutdown


# ---- shut down: the guest tools first, the power button as the way back ----


def test_with_guest_tools_the_system_inside_is_asked_to_power_off(monkeypatch):
    agent = Agent()
    monkeypatch.setattr(vm_guest, "qga_command", agent)
    assert vm_guest_tools.ask_shutdown("vm-a") is True
    assert agent.sent == [("guest-ping", None), ("guest-shutdown", {"mode": "powerdown"})]


def test_without_an_answer_or_with_a_refusal_the_power_button_is_left_to_the_caller(monkeypatch):
    quiet = Agent(answers=False)
    monkeypatch.setattr(vm_guest, "qga_command", quiet)
    assert vm_guest_tools.ask_shutdown("vm-a") is False
    assert quiet.sent == [("guest-ping", None)]  # nothing asked of tools that are not there
    monkeypatch.setattr(vm_guest, "qga_command", Agent(shutdown={"error": {"class": "CommandDisabled", "desc": "no"}}))
    assert vm_guest_tools.ask_shutdown("vm-a") is False
    monkeypatch.setattr(vm_guest, "qga_command", Agent(shutdown={"error": "guest agent socket not found"}))
    assert vm_guest_tools.ask_shutdown("vm-a") is False


@pytest.fixture
def running(monkeypatch):
    pressed, alive = [], {"vm-a"}
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in alive)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: pressed.append(vm_id) or True)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    real_sleep = asyncio.sleep
    monkeypatch.setattr(vms_api.asyncio, "sleep", lambda s: real_sleep(0))
    return pressed, alive


def test_shut_down_takes_the_guest_tools_and_never_presses_the_button_then(monkeypatch, running):
    pressed, _alive = running
    agent = Agent()
    monkeypatch.setattr(vm_guest, "qga_command", agent)
    fields = asyncio.run(vms_api._shut_down("vm-a", {"id": "vm-a", "name": "Office PC", "state": "running"}))
    assert ("guest-shutdown", {"mode": "powerdown"}) in agent.sent and pressed == []
    assert fields["state"] == "shutting_down" and fields["shutdown_asked_at"] > 0  # the same answer as before


def test_shut_down_without_guest_tools_presses_the_power_button_as_before(monkeypatch, running):
    pressed, alive = running
    monkeypatch.setattr(vm_guest, "qga_command", Agent(answers=False))
    fields = asyncio.run(vms_api._shut_down("vm-a", {"id": "vm-a", "name": "Office PC", "state": "running"}))
    assert pressed == ["vm-a"] and fields["state"] == "shutting_down"
    monkeypatch.setattr(vm_guest, "qga_command", Agent(shutdown={"error": {"class": "GenericError", "desc": "x"}}))
    alive.clear()  # gone at once: "stopped"
    assert asyncio.run(vms_api._shut_down("vm-a", {"id": "vm-a", "state": "running"}))["state"] == "stopped"


def test_neither_way_taken_is_said_and_the_machine_keeps_running(monkeypatch, running):
    monkeypatch.setattr(vm_guest, "qga_command", Agent(answers=False))
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: False)
    with pytest.raises(vms_api.HTTPException) as e:
        asyncio.run(vms_api._shut_down("vm-a", {"id": "vm-a", "name": "Office PC", "state": "running"}))
    assert e.value.status_code == 409


# ---- the install line for each family of Linux systems ----


@pytest.mark.parametrize(
    ("vm", "family"),
    [
        ({"catalog_id": "debian-13"}, "apt"),
        ({"catalog_id": "ubuntu-2404"}, "apt"),
        ({"cloud_image_id": "ubuntu-2404-cloud"}, "apt"),
        ({"catalog_id": "fedora-45"}, "dnf"),
        ({"iso_path": "/isos/Rocky-9.5-x86_64-minimal.iso"}, "dnf"),
        ({"iso_path": "/isos/openSUSE-Tumbleweed-DVD-x86_64-Current.iso"}, "zypper"),
        ({"catalog_id": "alpine-324"}, "apk"),
        ({"catalog_id": "omarchy"}, "pacman"),
        ({"catalog_id": "endeavouros"}, "pacman"),
        ({"catalog_id": "popos-2404"}, "apt"),
        ({"catalog_id": "zorin-18-core"}, "apt"),
        ({"catalog_id": "rocky-10"}, "dnf"),
        ({"catalog_id": "opensuse-leap-161"}, "zypper"),
        ({"name": "Den", "description": "Debian for the printer"}, "apt"),
        ({"name": "Den", "description": ""}, ""),
        ({"name": "Mintaka"}, ""),  # a word that only starts like a system's name
        ({"os_family": "windows", "name": "Ubuntu look-alike"}, ""),
    ],
)
def test_the_family_comes_from_what_the_machine_was_made_from(vm, family):
    assert vm_guest_tools.family_of({"os_family": "linux", **vm}) == family


def test_a_known_family_gets_its_one_line_and_an_unknown_one_every_line():
    known = vm_guest_tools.how({"os_family": "linux", "catalog_id": "debian-13"}, lambda: pytest.fail("no ISO scan"))
    assert known["family"] == "apt" and known["commands"] == []
    assert known["command"] == "sudo apt install -y qemu-guest-agent && sudo systemctl start qemu-guest-agent"
    fedora = vm_guest_tools.how({"os_family": "linux", "catalog_id": "fedora-45"}, list)
    assert fedora["command"].endswith("sudo systemctl enable --now qemu-guest-agent")
    alpine = vm_guest_tools.command("apk")
    assert alpine.startswith("apk add qemu-guest-agent && rc-update add qemu-guest-agent")
    unknown = vm_guest_tools.how({"os_family": "linux", "name": "Den"}, list)
    assert unknown["command"] == "" and len(unknown["commands"]) == 5
    assert any("zypper install -y qemu-guest-agent" in c for c in unknown["commands"])


def test_windows_gets_the_disc_and_the_file_to_run():
    isos = [
        {"name": "virtio-win-0.1.240.iso", "path": "/isos/virtio-win-0.1.240.iso", "mtime": 5},
        {"name": "virtio-win-0.1.262.iso", "path": "/isos/virtio-win-0.1.262.iso", "mtime": 1},
    ]
    vm = {"os_family": "windows", "driver_iso_path": "/isos/virtio-win-0.1.262.iso"}
    got = vm_guest_tools.how(vm, lambda: isos)
    assert got["disc"] == "virtio-win-0.1.262.iso" and got["disc_in"] is True  # the catalog's own copy first
    assert got["exe"] == "virtio-win-guest-tools.exe" and got["command"] == ""
    assert vm_guest_tools.disc_file(isos[:1]) == "/isos/virtio-win-0.1.240.iso"  # one saved by hand
    assert vm_guest_tools.disc_file([{"name": "Win11.iso", "path": "/isos/Win11.iso"}]) == ""
    assert vm_guest_tools.how({"os_family": "windows"}, list)["disc"] == ""


def test_the_disc_goes_into_the_driver_drive_or_an_empty_installer_drive_of_a_running_machine():
    sent = []

    def qmp(blocks):
        def run(vm_id, cmd, args=None, timeout=1.0):
            sent.append((cmd, args))
            return {"return": blocks} if cmd == "query-block" else {"return": {}}

        return run

    assert vm_guest_tools.insert_now("vm-a", "/isos/v.iso", qmp([{"device": "drivercd", "inserted": {}}])) is True
    assert sent[-1] == (
        "blockdev-change-medium",
        {"device": "drivercd", "filename": "/isos/v.iso", "format": "raw", "read-only-mode": "read-only"},
    )
    empty = [{"device": "ide2-cd0", "removable": True}]
    assert vm_guest_tools.insert_now("vm-a", "/isos/v.iso", qmp(empty)) is True
    assert sent[-1][1]["device"] == "ide2-cd0"
    busy = [{"device": "ide2-cd0", "removable": True, "inserted": {"file": "/isos/Win11.iso"}}]
    sent.clear()
    assert vm_guest_tools.insert_now("vm-a", "/isos/v.iso", qmp(busy)) is False  # the installer stays in
    assert [c for c, _ in sent] == ["query-block"]


# ---- the routes ----


@pytest.fixture
def machines(tmp_path, monkeypatch):
    path = tmp_path / "vms.json"
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vm_page, "add_event", lambda *a, **k: None)
    isos = tmp_path / "isos"
    isos.mkdir()
    disc = isos / "virtio-win-0.1.262.iso"
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(isos)])
    found = []
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: list(found))
    alive = {"vm-w"}
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in alive)
    sent = []

    def qmp(vm_id, cmd, args=None, timeout=1.0):
        sent.append(cmd)
        return {"return": [{"device": "drivercd"}]} if cmd == "query-block" else {"return": {}}

    monkeypatch.setattr(vm_qemu.qmp_engine, "execute", qmp)
    path.write_text(
        json.dumps(
            [
                {"id": "vm-w", "name": "Office PC", "os_family": "windows", "state": "running"},
                {"id": "vm-l", "name": "Den", "os_family": "linux", "catalog_id": "fedora-45", "state": "running"},
            ]
        )
    )

    def have_disc():
        disc.write_bytes(b"iso")
        found.append({"name": disc.name, "path": str(disc), "mtime": 1})

    return {"read": lambda: {v["id"]: v for v in json.loads(path.read_text())}, "disc": have_disc, "sent": sent}


def test_the_page_reads_how_the_tools_go_in(client, auth_headers, machines):
    r = client.get("/api/vms/vm-l/guest-tools", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["family"] == "dnf" and "dnf install -y qemu-guest-agent" in r.json()["command"]
    win = client.get("/api/vms/vm-w/guest-tools", headers=auth_headers).json()
    assert win["system"] == "windows" and win["disc"] == "" and win["exe"] == "virtio-win-guest-tools.exe"
    assert client.get("/api/vms/vm-x/guest-tools", headers=auth_headers).status_code == 404


def test_the_disc_missing_is_said_with_the_catalog_entry_to_download(client, auth_headers, machines):
    r = client.post("/api/vms/vm-w/guest-tools/disc", headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "vm_tools_disc_missing"
    assert r.json()["catalog_id"] == "virtio-win"
    assert "driver_iso_path" not in machines["read"]()["vm-w"]
    assert client.post("/api/vms/vm-l/guest-tools/disc", headers=auth_headers).status_code == 400


def test_the_disc_goes_in_now_and_for_every_start_after(client, auth_headers, machines):
    machines["disc"]()
    r = client.post("/api/vms/vm-w/guest-tools/disc", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"disc": "virtio-win-0.1.262.iso", "inserted_now": True, "exe": "virtio-win-guest-tools.exe"}
    assert machines["read"]()["vm-w"]["driver_iso_path"].endswith("isos/virtio-win-0.1.262.iso")
    assert machines["sent"] == ["query-block", "blockdev-change-medium"]
    assert client.get("/api/vms/vm-w/guest-tools", headers=auth_headers).json()["disc_in"] is True
