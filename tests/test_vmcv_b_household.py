"""vmcv-b: the Virtual Machines Settings page's household settings (vm_household) and what they do:
the memory the NAS keeps, the network and copy and paste a new machine gets, "don't start any
machines", how long machines get to shut down, and the backup plan and snapshots for new machines.
Every default leaves things as they were."""

import json

import pytest

from backend import main
from backend.api import vm_household as house_api
from backend.api import vms as vms_api
from backend.services import (
    start_order,
    vm_backup_plans,
    vm_host,
    vm_household,
    vm_net,
    vm_pci,
    vm_places,
    vm_qemu,
    vm_snapshots,
    vm_store,
    vm_uplink,
)


@pytest.fixture(autouse=True)
def own_file(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_household, "PATH", str(tmp_path / "vm_household.json"))
    return tmp_path / "vm_household.json"


# ---- the store ----


def test_the_defaults_leave_everything_as_it_was(own_file):
    assert vm_household.read() == vm_household.DEFAULTS
    assert vm_household.kept_gb(32) is None
    assert vm_household.wants_home() is False
    assert vm_household.start_none() is False
    assert vm_household.shutdown_wait() == vm_qemu.SHUTDOWN_GRACE == 120
    assert not own_file.exists()  # reading writes nothing


def test_changes_are_checked_and_kept(own_file):
    got = vm_household.update({"network": "home", "start_none": True, "shutdown_wait_s": 300})
    assert got["network"] == "home" and got["start_none"] is True and got["shutdown_wait_s"] == 300
    assert json.loads(own_file.read_text()) == {"network": "home", "start_none": True, "shutdown_wait_s": 300}
    for bad in (
        {"network": "wifi"},
        {"start_none": "yes"},
        {"shutdown_wait_s": 45},
        {"shutdown_wait_s": True},
        {"memory": "lots"},
        {"memory_gb": 0.2},
        {"memory_gb": True},
        {"backup_plan": "../x"},
        {"colour": "red"},
    ):
        with pytest.raises(vm_household.Refused):
            vm_household.update(bad)
    with pytest.raises(vm_household.Refused, match="how much"):
        vm_household.update({"memory": "fixed"})
    assert vm_household.read()["shutdown_wait_s"] == 300  # a refusal changes nothing


def test_a_damaged_file_reads_as_the_defaults_value_by_value(own_file):
    own_file.write_text(json.dumps({"network": "moon", "clipboard": True, "junk": 1}))
    s = vm_household.read()
    assert s["network"] == "private" and s["clipboard"] is True and "junk" not in s
    own_file.write_text("[1, 2]")
    assert vm_household.read() == vm_household.DEFAULTS


def test_a_fixed_amount_replaces_the_automatic_reserve():
    total = 32 * 1024**3
    auto = vm_host.calculate_vm_budget(total, [])
    assert auto["host_reserve_gb"] == 3.2 and auto["reserve_mode"] == "auto" and auto["host_reserve_pct"] == 10.0
    vm_household.update({"memory": "fixed", "memory_gb": 6})
    fixed = vm_host.calculate_vm_budget(total, [{"state": "running", "ram_gb": 4}])
    assert fixed["host_reserve_gb"] == 6.0 and fixed["reserve_mode"] == "fixed"
    assert fixed["safe_max_vm_ram_gb"] == 26.0 and fixed["safe_headroom_gb"] == 22.0
    assert fixed["host_reserve_pct"] == 18.8
    vm_household.update({"memory_gb": 100})  # never all of it: 1 GB stays for the machines
    assert vm_household.kept_gb(8) == 7.0
    assert vm_host.calculate_vm_budget(8 * 1024**3, [])["host_reserve_gb"] == 7.0
    vm_household.update({"memory": "auto"})
    assert vm_host.calculate_vm_budget(total, [])["host_reserve_gb"] == 3.2


# ---- what they do ----


def test_dont_start_any_machines_keeps_every_machine_off_at_start(monkeypatch):
    from backend.services import vm_backup, vm_backup_test

    started = []
    monkeypatch.setattr(vm_backup_test, "put_back_interrupted", lambda: None)
    monkeypatch.setattr(vm_backup, "sweep_interrupted", lambda: None)
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: None)
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(start_order, "vm_ids", lambda: set())
    monkeypatch.setattr(vms_api, "_load_vms", lambda: [{"id": "vm-a", "name": "Den", "autostart": True}])
    monkeypatch.setattr(main, "_autostart_one", lambda vm, vms: started.append(vm["id"]))
    main.autostart_vms()
    assert started == ["vm-a"]
    vm_household.update({"start_none": True})
    started.clear()
    main.autostart_vms()
    assert started == []
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [{"id": "vm-a", "autostart": True}])
    assert start_order.Machines().wants_start("vm-a") is False
    vm_household.update({"start_none": False})
    assert start_order.Machines().wants_start("vm-a") is True


def test_machines_get_the_chosen_time_to_shut_down(monkeypatch):
    events = []
    monkeypatch.setattr(vm_qemu, "_load_vms", lambda **kw: [{"id": "vm-a", "name": "Den", "state": "running"}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: True)
    monkeypatch.setattr(vm_qemu, "ask_to_shut_down", lambda vm_id, **kw: False)  # nothing to wait for
    monkeypatch.setattr(vm_qemu, "save_fields", lambda *a, **k: None)
    monkeypatch.setattr(vm_qemu, "_sync_cleanup_qemu_process", lambda vm_id, force=False, **kw: True)
    monkeypatch.setattr(vm_qemu, "add_event", lambda *a, **k: events.append(a[2]))
    vm_household.update({"shutdown_wait_s": 300})
    assert vm_qemu.shut_down_all(come_back=False)["turned_off"] == ["Den"]
    assert events == ["VM 'Den' did not shut down within 300 seconds and was turned off."]
    vm_qemu.shut_down_all(wait_secs=45, come_back=False)  # the UPS keeps its own short wait
    assert events[-1].endswith("within 45 seconds and was turned off.")


@pytest.fixture
def made(tmp_path, monkeypatch):
    """Making a machine through the API, with nothing of the real host."""
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 10**13)
    monkeypatch.setattr(vm_host, "budget_now", lambda vms: {"safe_headroom_gb": 64})
    monkeypatch.setattr(vm_places, "make_own", lambda vm_id: None)
    monkeypatch.setattr(vm_places, "link_in_place", lambda: None)
    monkeypatch.setattr(vm_net, "home_network", lambda nets=None: "br0")
    (tmp_path / "vms.json").write_text("[]")
    return lambda: {v["name"]: v for v in json.loads((tmp_path / "vms.json").read_text())}


def test_a_new_machine_follows_the_household(client, auth_headers, made, monkeypatch):
    joined, scheduled = [], []
    monkeypatch.setattr(vm_backup_plans, "add_machine", lambda plan, vm_id: joined.append((plan, vm_id)) or True)
    monkeypatch.setattr(vm_snapshots, "save_schedule", lambda vm_id, **kw: scheduled.append((vm_id, kw)) or {})
    assert client.post("/api/vms", json={"name": "Plain", "ram_gb": 1}, headers=auth_headers).status_code == 200
    plain = made()["Plain"]
    assert plain["bridge"] == "nat" and plain["clipboard_channel"] is False
    assert joined == [] and scheduled == []
    vm_household.update({"network": "home", "clipboard": True, "backup_plan": "abcdef012345", "auto_snapshots": True})
    assert client.post("/api/vms", json={"name": "Second", "ram_gb": 1}, headers=auth_headers).status_code == 200
    second = made()["Second"]
    assert second["bridge"] == "br0" and second["clipboard_channel"] is True
    assert joined == [("abcdef012345", second["id"])]
    assert scheduled == [(second["id"], {"enabled": True, "cadence": "daily", "keep": 3})]
    # what the person chose on the form wins over the household
    body = {"name": "Third", "ram_gb": 1, "bridge": "nat", "clipboard_channel": False}
    assert client.post("/api/vms", json=body, headers=auth_headers).status_code == 200
    third = made()["Third"]
    assert third["bridge"] == "nat" and third["clipboard_channel"] is False


def test_a_snapshot_schedule_that_fails_leaves_the_machine_made(monkeypatch):
    def broken(vm_id, **kw):
        raise ValueError("no")

    monkeypatch.setattr(vm_snapshots, "save_schedule", broken)
    vm_household.update({"auto_snapshots": True})
    assert house_api.for_new_machine("vm-x") == []


def test_a_plan_takes_a_new_machine_once(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_backup_plans, "PLANS_FILE", str(tmp_path / "plans.json"))
    (tmp_path / "plans.json").write_text(json.dumps([{"id": "abcdef012345", "name": "Nightly", "vms": ["vm-a"]}]))
    assert vm_backup_plans.add_machine("abcdef012345", "vm-b") is True
    assert vm_backup_plans.add_machine("abcdef012345", "vm-b") is True
    plan = vm_backup_plans.get_plan("abcdef012345")
    assert plan is not None and plan["vms"] == ["vm-a", "vm-b"]
    assert set(plan["machines"]) == {"vm-b"} and plan["machines"]["vm-b"]["job_id"]
    assert vm_backup_plans.add_machine("000000000000", "vm-b") is False


# ---- the page's answer ----


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(tmp_path / "vms.json"))
    monkeypatch.setattr(vm_backup_plans, "PLANS_FILE", str(tmp_path / "plans.json"))
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 32 * 1024**3)
    monkeypatch.setattr(vm_host, "scan_bridges", lambda **k: ["br0"])
    monkeypatch.setattr(
        vm_net, "networks", lambda *a, **k: [{"id": "nat", "kind": "nat"}, {"id": "br0", "kind": "home"}]
    )
    monkeypatch.setattr(vm_uplink, "uplink_ports", lambda *a, **k: ["eth0"])
    monkeypatch.setattr(vm_pci, "reserved_slots", lambda *a, **k: ["0000:01:00.0"])
    monkeypatch.setattr(start_order, "load", lambda: [{"kind": "vm", "name": "vm-c", "wait": "healthy"}])
    vms = [
        {"id": "vm-a", "name": "Den", "autostart": True, "autostart_order": 1},
        {"id": "vm-b", "name": "Office PC", "autostart": True, "autostart_order": 2, "autostart_delay_s": 30},
        {"id": "vm-c", "name": "Home Assistant"},
        {"id": "vm-d", "name": "Spare", "start_again": True},
    ]
    (tmp_path / "vms.json").write_text(json.dumps(vms))
    (tmp_path / "plans.json").write_text(json.dumps([{"id": "abcdef012345", "name": "Nightly", "vms": ["vm-a"]}]))


def test_the_page_reads_every_value_from_the_server(client, auth_headers, host):
    r = client.get("/api/vms/household", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["settings"] == vm_household.DEFAULTS
    assert body["choices"]["shutdown_wait_s"] == [60, 120, 180, 300, 600]
    assert body["choices"]["keyboard_layout"][0] == "" and body["choices"]["host_threads"] >= 1
    assert body["memory"] == {
        "total_gb": 32.0,
        "kept_gb": 3.2,
        "auto_kept_gb": 3.2,
        "machines_gb": 28.8,
        "mode": "auto",
    }
    assert body["home_network"] is True
    assert body["places"]["machines"].endswith("vms") and body["places"]["images"]
    assert body["starts"] == [
        {"id": "vm-c", "name": "Home Assistant", "then_wait_s": 0, "ready": True},
        {"id": "vm-a", "name": "Den", "then_wait_s": 30, "ready": False},
        {"id": "vm-b", "name": "Office PC", "then_wait_s": 0, "ready": False},
    ]  # the shared order first; a machine Kiboto only brings back after a restart is not listed
    assert {"id": "superadmin", "name": "SuperAdmin"} in body["makers"]
    assert all(r["id"] not in ("kid", "guest") for r in body["makers"] + body["users"])
    assert body["plans"] == [{"id": "abcdef012345", "name": "Nightly"}]
    assert body["advanced"] == {"uplinks": ["eth0"], "bridges": ["br0"], "cards_kept": 1}


def test_only_an_administrator_changes_them(client, auth_headers, host):
    r = client.put("/api/vms/household", json={"memory": "fixed", "memory_gb": 6}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["memory"]["kept_gb"] == 6.0 and r.json()["settings"]["memory"] == "fixed"
    assert client.put("/api/vms/household", json={"network": "wifi"}, headers=auth_headers).status_code == 422
    assert client.put("/api/vms/household", json={"colour": "red"}, headers=auth_headers).status_code == 422
    gone = client.put("/api/vms/household", json={"backup_plan": "000000000000"}, headers=auth_headers)
    assert gone.status_code == 404 and gone.json()["error"] == "vm_plan_gone"
    ok = client.put("/api/vms/household", json={"backup_plan": "abcdef012345"}, headers=auth_headers)
    assert ok.json()["settings"]["backup_plan"] == "abcdef012345"
    assert client.put("/api/vms/household", json={"backup_plan": ""}, headers=auth_headers).status_code == 200


def test_no_one_signed_out_reads_or_changes_them(client, host):
    assert client.put("/api/vms/household", json={"start_none": True}).status_code in (401, 403)
    assert client.get("/api/vms/household").status_code in (401, 403)
    assert vm_household.read()["start_none"] is False


def test_a_refused_value_from_the_store_is_said(client, auth_headers, host, monkeypatch):
    def refuse(changes):
        raise vm_household.Refused("Say how much memory the NAS keeps.")

    monkeypatch.setattr(vm_household, "update", refuse)
    r = client.put("/api/vms/household", json={"memory": "fixed"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "vm_household_refused"


def test_no_port_is_named_when_the_host_does_not_say(monkeypatch):
    def broken(*a, **k):
        raise OSError("no ip")

    monkeypatch.setattr(vm_uplink, "uplink_ports", broken)
    monkeypatch.setattr(vm_pci, "reserved_slots", lambda *a, **k: [])
    assert house_api._advanced([]) == {"uplinks": [], "bridges": [], "cards_kept": 0}
