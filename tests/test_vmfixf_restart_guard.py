"""vmfixf: Force restart (and restart, reboot) is the reset button of a machine that runs. On a
stopped machine it started the machine past the memory check a start makes; when the button did not
answer, the machine was started again without the start's checks."""

import json

import pytest

from backend.api import vms as vms_api
from backend.services import vm_qemu, vm_restart, vm_view


@pytest.fixture
def machines(tmp_path, monkeypatch):
    path = tmp_path / "vms.json"
    monkeypatch.setattr(vm_qemu.vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    state = {"alive": {"vm-a", "vm-p"}, "qmp": [], "reply": {"return": {}}, "stops": [], "starts": [], "checks": []}
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in state["alive"])
    monkeypatch.setattr(
        vm_qemu, "_qmp_command", lambda vm_id, cmd, *a, **k: state["qmp"].append(cmd) or dict(state["reply"])
    )

    async def stop(vm_id, force=False):
        state["stops"].append((vm_id, force))
        state["alive"].discard(vm_id)
        return True

    def start_qemu(vm, port):
        state["starts"].append(vm["id"])
        state["alive"].add(vm["id"])
        return True, None

    def checks(vm_id, vm):
        state["checks"].append(vm_id)
        if state.get("refuse"):
            raise vm_view.refusal(409, "There is not enough free memory.", "vm_start_refused", "", {})

    monkeypatch.setattr(vm_qemu, "async_stop_qemu", stop)
    monkeypatch.setattr(vm_qemu, "_start_qemu", start_qemu)
    monkeypatch.setattr(vms_api, "_start_checks", checks)
    monkeypatch.setattr(vm_restart, "end", lambda vm_id: None)
    path.write_text(
        json.dumps(
            [
                {"id": "vm-a", "name": "alpha", "state": "running"},
                {"id": "vm-b", "name": "beta", "state": "stopped"},
                {"id": "vm-p", "name": "paused one", "state": "paused"},
                {"id": "vm-d", "name": "gone", "state": "running"},
            ]
        )
    )
    state["read"] = lambda: {v["id"]: v for v in json.loads(path.read_text())}
    return state


@pytest.mark.parametrize("action", ["force_restart", "restart", "reboot"])
def test_a_stopped_machine_is_refused_and_never_started(client, auth_headers, machines, action):
    r = client.post("/api/vms/vm-b/action", json={"action": action}, headers=auth_headers)
    assert r.status_code == 409, r.text
    assert r.json()["text_key"] == "srv.vmx_restart_not_running"
    assert machines["qmp"] == [] and machines["starts"] == [] and machines["stops"] == []
    assert machines["read"]()["vm-b"]["state"] == "stopped"


def test_a_machine_marked_running_without_its_process_is_refused(client, auth_headers, machines):
    r = client.post("/api/vms/vm-d/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text_key"] == "srv.vmx_restart_not_running"
    assert machines["starts"] == []


def test_the_restart_route_is_refused_on_a_stopped_machine_too(client, auth_headers, machines):
    assert client.post("/api/vms/vm-b/restart", headers=auth_headers).status_code == 409
    assert machines["starts"] == []


def test_a_running_machine_is_reset_in_place(client, auth_headers, machines):
    r = client.post("/api/vms/vm-a/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert machines["qmp"] == ["system_reset"]
    assert machines["stops"] == [] and machines["starts"] == []  # the same process: no new QEMU


def test_a_paused_machine_is_reset_and_runs(client, auth_headers, machines):
    r = client.post("/api/vms/vm-p/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert machines["qmp"] == ["system_reset", "cont"]
    assert machines["read"]()["vm-p"]["state"] == "running"


def test_a_reset_that_fails_restarts_through_the_usual_start(client, auth_headers, machines):
    machines["reply"] = {"error": "QMP command 'system_reset' timed out after 2.5s"}
    r = client.post("/api/vms/vm-a/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert machines["stops"] == [("vm-a", False)]
    assert machines["checks"] == ["vm-a"] and machines["starts"] == ["vm-a"]


def test_a_refused_start_after_a_failed_reset_leaves_it_stopped(client, auth_headers, machines):
    machines["reply"] = {"error": "QMP connection closed"}
    machines["refuse"] = True
    r = client.post("/api/vms/vm-a/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 409, r.text
    assert machines["starts"] == []
    assert machines["read"]()["vm-a"]["state"] == "stopped"


def test_a_paused_machine_whose_reset_fails_is_not_turned_off(client, auth_headers, machines):
    machines["reply"] = {"error": "QMP connection closed"}
    r = client.post("/api/vms/vm-p/action", json={"action": "force_restart"}, headers=auth_headers)
    assert r.status_code == 500 and machines["stops"] == [] and machines["starts"] == []
