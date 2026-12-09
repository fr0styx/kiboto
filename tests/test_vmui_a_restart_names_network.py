"""vmui-a (VM redesign): a clean Restart (the guest tools or the power button, a wait, then Force
restart offered), names with spaces beside a safe id, the private network by default, the real
installer folder in the telemetry, and the readings a machine's page draws its graphs from."""

import asyncio
import json
import os

import pytest

from backend.api import vms as vms_api
from backend.services import vm_backup, vm_catalog, vm_clone, vm_names, vm_qemu, vm_restart, vm_stats, vm_store, vm_view


@pytest.fixture
def machines(tmp_path, monkeypatch):
    path = tmp_path / "vms.json"
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    state = {"alive": {"vm-a"}, "qmp": [], "reply": {"return": {}}, "begun": []}
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in state["alive"])
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, cmd, *a, **k: state["qmp"].append(cmd) or state["reply"])
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    monkeypatch.setattr(vm_restart, "agent_answers", lambda vm_id: state.get("agent", False))

    async def no_wait(vm_id, token, how, start, **_kw):  # the endpoint's own answer only
        state["begun"].append((vm_id, how))
        return "back"

    monkeypatch.setattr(vm_restart, "run", no_wait)
    path.write_text(
        json.dumps(
            [{"id": "vm-a", "name": "alpha", "state": "running"}, {"id": "vm-b", "name": "beta", "state": "stopped"}]
        )
    )
    state["read"] = lambda: {v["id"]: v for v in json.loads(path.read_text())}
    return state


# ---- clean restart ----


def test_clean_restart_answers_at_once_and_the_list_says_restarting(client, auth_headers, machines):
    r = client.post("/api/vms/vm-a/clean-restart", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body == {"status": "ok", "state": "running", "restarting": True, "how": "power_button", "wait_seconds": 120}
    assert machines["begun"] == [("vm-a", "power_button")]
    assert machines["qmp"] == []  # no reset button: the restart itself runs in the background
    view = vm_view.restart_view("vm-a")
    assert view == {"restarting": True, "restart_how": "power_button", "restart_late": False}
    asked = vm_store.RESTARTING["vm-a"]["asked_at"]
    assert vm_view.restart_view("vm-a", now=asked + 121)["restart_late"] is True  # Force restart offered


def test_clean_restart_goes_through_the_guest_tools_when_they_answer(client, auth_headers, machines):
    machines["agent"] = True
    assert client.post("/api/vms/vm-a/clean-restart", headers=auth_headers).json()["how"] == "agent"
    assert machines["begun"] == [("vm-a", "agent")]


def test_clean_restart_refuses_a_machine_that_is_not_running(client, auth_headers, machines):
    r = client.post("/api/vms/vm-b/clean-restart", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text_key"] == "srv.vmx_restart_not_running"
    assert client.post("/api/vms/vm-x/clean-restart", headers=auth_headers).status_code == 404
    assert machines["begun"] == []


def test_force_restart_is_the_reset_button_and_ends_the_wait(client, auth_headers, machines, monkeypatch):
    monkeypatch.setattr(vm_store, "RESTARTING", {"vm-a": {"token": "t", "how": "agent", "asked_at": 0, "late": True}})
    r = client.post("/api/vms/vm-a/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 200 and machines["qmp"] == ["system_reset"]
    assert "vm-a" not in vm_store.RESTARTING and vm_view.restart_view("vm-a") == {}


def test_clean_restart_needs_the_manage_right(client, machines):
    assert client.post("/api/vms/vm-a/clean-restart").status_code in (401, 403)


def _clock():
    now = [0.0]

    async def sleep(s):
        now[0] += s

    return now, sleep, lambda: now[0]


def test_the_guest_tools_reboot_it_and_kiboto_waits_for_them_to_answer_again(monkeypatch):
    sent, answers = [], iter([True, False, False, True])
    monkeypatch.setattr(vm_restart, "ask_agent_reboot", lambda vm_id: sent.append(vm_id) or True)
    monkeypatch.setattr(vm_restart, "agent_answers", lambda vm_id: next(answers))
    monkeypatch.setattr(vm_store, "RESTARTING", {"vm-a": {"token": "t1", "how": "agent", "asked_at": 0, "late": False}})
    now, sleep, clock = _clock()

    async def start():
        raise AssertionError("the machine kept running: nothing is started")

    assert asyncio.run(vm_restart.run("vm-a", "t1", "agent", start, sleep=sleep, clock=clock)) == "back"
    assert sent == ["vm-a"] and "vm-a" not in vm_store.RESTARTING


def test_without_guest_tools_the_power_button_is_pressed_and_the_machine_started_again(monkeypatch):
    alive, steps = {"vm-a"}, []

    def press(vm_id):
        steps.append("powerdown")
        return True

    def is_alive(vm_id):
        steps.append("alive?")
        if steps.count("alive?") >= 3:
            alive.discard(vm_id)  # the system inside shut down after a few seconds
        return vm_id in alive

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", press)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", is_alive)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: steps.append("forget"))
    monkeypatch.setattr(
        vm_store, "RESTARTING", {"vm-a": {"token": "t2", "how": "power_button", "asked_at": 0, "late": False}}
    )
    now, sleep, clock = _clock()

    async def start():
        steps.append("start")

    assert asyncio.run(vm_restart.run("vm-a", "t2", "power_button", start, sleep=sleep, clock=clock)) == "back"
    assert steps[0] == "powerdown" and steps[-2:] == ["forget", "start"]
    assert "vm-a" in vm_store._STOP_ASKED and "vm-a" not in vm_store.RESTARTING
    vm_store._STOP_ASKED.discard("vm-a")


def test_guest_tools_that_never_go_away_fall_back_to_the_power_button(monkeypatch):
    monkeypatch.setattr(vm_restart, "ask_agent_reboot", lambda vm_id: True)
    monkeypatch.setattr(vm_restart, "agent_answers", lambda vm_id: True)
    pressed = []
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: pressed.append(vm_id) or True)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    monkeypatch.setattr(vm_store, "RESTARTING", {"vm-a": {"token": "t3", "how": "agent", "asked_at": 0, "late": False}})
    now, sleep, clock = _clock()
    started = []

    async def start():
        started.append(vm_store.RESTARTING["vm-a"]["how"])

    assert asyncio.run(vm_restart.run("vm-a", "t3", "agent", start, sleep=sleep, clock=clock)) == "back"
    assert pressed == ["vm-a"] and started == ["power_button"] and now[0] >= vm_restart.AGENT_WAIT
    vm_store._STOP_ASKED.discard("vm-a")


def test_a_machine_that_does_not_come_back_in_time_offers_force_restart(monkeypatch):
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)  # it never shuts down
    monkeypatch.setattr(
        vm_store, "RESTARTING", {"vm-a": {"token": "t4", "how": "power_button", "asked_at": 0, "late": False}}
    )
    now, sleep, clock = _clock()

    async def start():
        raise AssertionError("never started while it still runs")

    assert asyncio.run(vm_restart.run("vm-a", "t4", "power_button", start, sleep=sleep, clock=clock)) == "late"
    assert vm_store.RESTARTING["vm-a"]["late"] is True and now[0] >= vm_store.RESTART_GRACE
    assert vm_view.restart_view("vm-a", now=1.0)["restart_late"] is True
    vm_store._STOP_ASKED.discard("vm-a")


def test_another_power_action_ends_the_wait_and_nothing_is_started(monkeypatch):
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: True)
    calls = []

    def is_alive(vm_id):
        calls.append(1)
        if len(calls) == 2:
            vm_restart.end(vm_id)  # someone pressed "Turn off now" meanwhile
        return len(calls) < 3

    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", is_alive)
    monkeypatch.setattr(
        vm_store, "RESTARTING", {"vm-a": {"token": "t5", "how": "power_button", "asked_at": 0, "late": False}}
    )
    now, sleep, clock = _clock()

    async def start():
        raise AssertionError("a machine turned off meanwhile is not started again")

    assert asyncio.run(vm_restart.run("vm-a", "t5", "power_button", start, sleep=sleep, clock=clock)) == "gone"
    vm_store._STOP_ASKED.discard("vm-a")


def test_a_start_that_is_refused_after_the_power_button_ends_the_wait(monkeypatch):
    from backend.errors import ShownServerError

    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    monkeypatch.setattr(
        vm_store, "RESTARTING", {"vm-a": {"token": "t6", "how": "power_button", "asked_at": 0, "late": False}}
    )
    now, sleep, clock = _clock()

    async def start():
        raise ShownServerError("no room", error="vm_start_failed")

    assert asyncio.run(vm_restart.run("vm-a", "t6", "power_button", start, sleep=sleep, clock=clock)) == "failed"
    assert "vm-a" not in vm_store.RESTARTING
    vm_store._STOP_ASKED.discard("vm-a")


def test_begin_runs_the_wait_as_a_task_and_a_second_press_changes_nothing(monkeypatch):
    ran = []

    async def fake_run(vm_id, token, how, start, **_kw):
        ran.append((vm_id, how))
        return "back"

    monkeypatch.setattr(vm_restart, "run", fake_run)

    async def go():
        first = vm_restart.begin("vm-a", False, None, now=5.0)
        second = vm_restart.begin("vm-a", True, None)
        assert second is first and first["how"] == "power_button" and first["asked_at"] == 5.0
        await vm_restart._TASKS["vm-a"]

    asyncio.run(go())
    assert ran == [("vm-a", "power_button")]
    vm_restart.end("vm-a")
    assert "vm-a" not in vm_store.RESTARTING and "vm-a" not in vm_restart._TASKS


def test_the_reboot_request_counts_as_sent_unless_there_are_no_guest_tools(monkeypatch):
    from backend.services import vm_guest

    replies = iter([{"error": "timed out"}, {"error": "guest agent socket not found"}, {"return": {}}])
    sent = []
    monkeypatch.setattr(
        vm_guest,
        "qga_command",
        lambda vm_id, cmd, timeout=1.0, arguments=None: sent.append((cmd, arguments)) or next(replies),
    )
    assert vm_restart.ask_agent_reboot("vm-a") is True  # the guest tools send no answer when they take it
    assert vm_restart.ask_agent_reboot("vm-a") is False
    assert vm_restart.agent_answers("vm-a") is True
    assert sent[0] == ("guest-shutdown", {"mode": "reboot"}) and sent[2] == ("guest-ping", None)


# ---- names with spaces, safe ids ----


def test_the_name_rule_allows_spaces_and_refuses_what_breaks_files_or_commands():
    assert vm_names.checked("  Mum's Windows  ") == "Mum's Windows"
    assert vm_names.checked("Home Assistant") == "Home Assistant"
    for bad in ("x", "a" * 65, "a/b", "a\\b", 'a"b', "a<b", "a`b", "a\nb", "   "):
        with pytest.raises(vm_names.NameRefused):
            vm_names.checked(bad)
    assert vm_names.file_stem("Mum's Windows 11") == "Mum-s-Windows-11"
    assert vm_names.file_stem("...", "vm-1") == "vm-1"
    assert vm_names.qemu_name("Den, upstairs") == "guest=Den,, upstairs"


def test_a_new_machine_with_spaces_gets_a_safe_id_and_old_ids_stay(client, auth_headers, monkeypatch, tmp_path):
    from backend.services import vm_host, vm_places

    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 10**13)
    monkeypatch.setattr(vm_host, "budget_now", lambda vms: {"safe_headroom_gb": 64})
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: None)
    monkeypatch.setattr(vm_places, "link_in_place", lambda: None)
    (tmp_path / "vms.json").write_text(json.dumps([{"id": "alpha", "name": "alpha", "state": "stopped"}]))
    r = client.post("/api/vms", json={"name": " Mum's Windows ", "ram_gb": 1}, headers=auth_headers)
    assert r.status_code == 200, r.text
    made = r.json()
    assert made["name"] == "Mum's Windows" and made["id"].startswith("vm-") and " " not in made["id"]
    saved = {v["id"]: v for v in json.loads((tmp_path / "vms.json").read_text())}
    assert saved["alpha"]["name"] == "alpha"  # a machine made before keeps its id = its old name
    for bad in ("a/b", "x"):
        assert client.post("/api/vms", json={"name": bad, "ram_gb": 1}, headers=auth_headers).status_code == 422
    taken = client.post("/api/vms", json={"name": "mum's windows", "ram_gb": 1}, headers=auth_headers)
    assert taken.status_code == 400


def test_the_start_command_carries_a_name_with_spaces_and_commas_safely(tmp_path):
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    cmd = vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm-1a2b3c4d",
        vm_dir=str(tmp_path),
        target_vm={"name": "Den PC, upstairs", "vcpus": 1, "firmware": "seabios", "video_adapter": "none"},
        ram_mb=1024,
        has_kvm=False,
        disk_path=str(disk),
        vnc_display=1,
        sock_path="/tmp/vm1-serial.sock",
        qmp_path="/tmp/vm1-qmp.sock",
        qga_path="/tmp/vm1-qga.sock",
        use_bridge=False,
        bridge_name="br0",
        bridge_helper="/usr/lib/qemu/qemu-bridge-helper",
        tap="",
        mac="52:54:00:12:34:56",
    )
    assert cmd[cmd.index("-name") + 1] == "guest=Den PC,, upstairs"


def test_copies_and_restores_take_names_with_spaces():
    assert vm_clone._unique("Copy of Den", [{"name": "Den"}]) == "Copy of Den"
    with pytest.raises(vm_clone.CopyRefused) as e:
        vm_clone._unique("a/b", [])
    assert e.value.text_key == "srv.vmx_name_bad"
    out = vm_backup._new_identity({"id": "vm-old", "name": "Den"}, "Den again", set())
    assert out["name"] == "Den again" and out["id"] != "vm-old"
    assert vm_backup._new_identity({"id": "vm-old", "name": "Den"}, None, set())["name"] == "Den-restored"
    with pytest.raises(vm_backup.RestoreRefused):
        vm_backup._new_identity({"id": "vm-old", "name": "Den"}, "a\\b", set())


def test_an_export_file_is_named_from_a_safe_stem(monkeypatch, tmp_path):
    from backend.services import vm_tools

    seen = {}
    monkeypatch.setattr(vm_clone, "export_dir", lambda: str(tmp_path))
    monkeypatch.setattr(vm_clone, "_disks", lambda vm: [{"path": str(tmp_path / "d.qcow2"), "format": "qcow2"}])
    monkeypatch.setattr(vm_clone, "_job", lambda kind, title, name, owner, work: seen.setdefault("job", "j1"))
    monkeypatch.setattr(vm_tools, "convert", lambda *a, **k: None)
    res = vm_clone.export({"id": "vm-1", "name": "Den PC / upstairs"}, "qcow2", False, None)
    assert os.path.dirname(res["path"]) == str(tmp_path)
    assert os.path.basename(res["path"]).startswith("Den-PC-upstairs-")


# ---- network, installer folder, graphs ----


def test_home_assistant_in_the_catalog_asks_for_the_home_network():
    assert vm_catalog.entry("haos")["network"] == "home"
    assert all(e.get("network", "nat") == "nat" for e in vm_catalog.CATALOG if e["id"] != "haos")
    assert vms_api._wants_home(vms_api.VmCreateRequest(name="hub", catalog_id="haos")) is True
    assert vms_api._wants_home(vms_api.VmCreateRequest(name="hub", preset="home_assistant")) is True
    assert vms_api._wants_home(vms_api.VmCreateRequest(name="plain", catalog_id="debian-13")) is False


def test_the_telemetry_names_the_real_installer_folder(client, auth_headers, monkeypatch, tmp_path):
    from backend.services import pool_places, vm_host

    monkeypatch.setattr(vm_host, "get_kvm_status", lambda: {"state": "active"})
    monkeypatch.setattr(vm_host, "scan_bridges", lambda fallback=False: [])
    monkeypatch.setattr(pool_places, "iso_dir", lambda data: "/mnt/fast/vms/isos")
    body = client.get("/api/vms/telemetry", headers=auth_headers).json()
    assert body["iso_dir"] == "/mnt/fast/vms/isos"
    monkeypatch.setattr(pool_places, "iso_dir", lambda data: "")
    monkeypatch.setattr(vm_host, "VM_ISO_DIR", str(tmp_path / "isos"))
    assert vm_host.iso_folder() == str(tmp_path / "isos")
    assert not os.path.exists(tmp_path / "isos")  # named, never made


def test_a_machine_keeps_its_recent_readings_for_the_graphs(monkeypatch):
    clock = [100.0]
    ticks = iter([0, 50, 100, 150, 200])
    monkeypatch.setattr(vm_stats, "machine_pid", lambda vm_id: 4242)
    monkeypatch.setattr(vm_stats, "_ticks", lambda pid: next(ticks))
    monkeypatch.setattr(vm_stats, "rss_bytes", lambda pid: 512 * 1024**2)
    monkeypatch.setattr(vm_stats.time, "monotonic", lambda: clock[0])
    vm = {"id": "vm-g", "vcpus": 1, "ram_gb": 1}
    vm_stats.stats(vm)  # the first reading has no CPU figure yet: not kept
    assert vm_stats.history("vm-g") == {"cpu": [], "ram": []}
    for step in (5.0, 5.0, 10.0):
        clock[0] += step
        vm_stats.stats(vm)
    kept = vm_stats.history("vm-g")
    assert len(kept["cpu"]) == 2 and kept["ram"] == [50.0, 50.0]  # one reading per 10 s at most
    from backend.services import vm_guest

    monkeypatch.setattr(vm_guest, "agent_info", lambda vm_id, running, qga=None: {"connected": False})
    monkeypatch.setattr(vm_view, "_ip", lambda vm, running: None)  # no ARP table or guest tools read
    full = vm_view.full({"id": "vm-g", "name": "g", "state": "running"}, True)
    assert full["stats_history"]["ram"] == [50.0, 50.0]
    assert vm_view.full({"id": "vm-g", "name": "g"}, False)["stats_history"] is None
    vm_stats.forget("vm-g")
    assert vm_stats.history("vm-g") == {"cpu": [], "ram": []}
