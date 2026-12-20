"""Machine templates (vm_templates): making one (a copy by default, or the machine itself), the
rules that keep it as it is (no start, no disk changes, no delete while linked machines use it),
new machines from one (linked or full) with fresh identifiers, and who sees them. qemu-img is
faked: it copies files."""

import json
import os
import shutil
import time

import pytest
from fastapi import HTTPException

from backend.auth import AuthenticatedPrincipal
from backend.services import vm_cloudinit, vm_qemu, vm_start_checks, vm_store, vm_templates, vm_tools
from tests.vmr_helpers import rec

READER = AuthenticatedPrincipal(user_id="r", username="sam", scopes=["vms:read"])
MANAGER = AuthenticatedPrincipal(user_id="m", username="den", scopes=["vms:read", "vms:manage"])


@pytest.fixture
def tools(monkeypatch):
    def convert(src, dst, fmt="qcow2", **kw):
        if kw.get("on_progress"):
            kw["on_progress"](100.0)
        shutil.copyfile(src, dst)

    def run(argv, timeout=60, **kw):
        if argv[1] == "create":
            with open(argv[-1], "w") as f:
                f.write("overlay of " + argv[argv.index("-b") + 1])
        return ""

    monkeypatch.setattr(vm_tools, "convert", convert)
    monkeypatch.setattr(vm_tools, "run", run)

    def info(path, runner=None):
        with open(path) as f:
            text = f.read()
        backing = text[len("overlay of ") :] if text.startswith("overlay of ") else None
        return {"format": "qcow2", **({"backing-filename": backing} if backing else {})}

    monkeypatch.setattr(vm_tools, "image_info", info)


@pytest.fixture
def seeds(monkeypatch):
    """The seed discs written: {path: files}; no ISO maker is run."""
    made = {}

    def write(path, files, run=None):
        made[path] = files
        with open(path, "wb") as f:
            f.write(b"SEED")
        return path

    monkeypatch.setattr(vm_cloudinit, "write_seed", write)
    return made


def _wait(job_id):
    from backend.services.jobs import job_manager

    for _ in range(500):
        jobs = job_manager.list(everyone=True)
        hit = next((j for j in jobs["history"] if j["id"] == job_id), None)
        if hit:
            return hit
        time.sleep(0.01)
    raise AssertionError("the job did not end")


def _machine(vm_id="vm-tsrc", **kw):
    vm_dir = os.path.dirname(vm_store.vm_file(vm_id, "x"))
    os.makedirs(vm_dir, exist_ok=True)
    disk = os.path.join(vm_dir, "disk.qcow2")
    with open(disk, "w") as f:
        f.write("SYSTEM")
    vm = rec(vm_id, kw.pop("name", "golden"), disk_path=disk, autostart=True, **kw)
    vm_qemu._save_vms([vm])
    return vm


def _add(new):
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), new])


def _byid():
    return {v["id"]: v for v in vm_qemu.load_vms()}


def _text(path):
    with open(path) as f:
        return f.read()


# ---- making a template ----


def test_a_template_copy_keeps_the_original_as_it_was(tools):
    src = _machine()
    res = vm_templates.make(src, vm_qemu.load_vms(), True, "golden template", False, "den", _add)
    assert _wait(res["job_id"])["status"] == "done"
    vms = _byid()
    tpl, orig = vms[res["vm_id"]], vms[src["id"]]
    assert tpl["template"] is True and tpl["autostart"] is False and tpl["name"] == "golden template"
    assert _text(tpl["disk_path"]) == "SYSTEM" and tpl["disk_path"] != src["disk_path"]
    assert "template" not in orig and orig["autostart"] is True and _text(orig["disk_path"]) == "SYSTEM"


def test_the_machine_itself_becomes_the_template(tools, monkeypatch):
    from backend.services import vm_snapshots

    dropped = []
    monkeypatch.setattr(vm_snapshots, "delete_schedule", lambda vm_id: dropped.append(vm_id) or True)
    src = _machine()
    res = vm_templates.make(src, vm_qemu.load_vms(), False, "unused", False, "den", _add)
    assert res == {"vm_id": src["id"], "job_id": None}
    tpl = _byid()[src["id"]]
    assert tpl["template"] is True and tpl["autostart"] is False and tpl["template_at"] > 0
    assert dropped == [src["id"]] and len(vm_qemu.load_vms()) == 1


@pytest.mark.parametrize("keep", [True, False])
def test_a_running_machine_is_refused(tools, keep):
    src = _machine()
    with pytest.raises(vm_templates.CopyRefused) as e:
        vm_templates.make(src, [src], keep, "golden template", True, None, _add)
    assert e.value.text_key == "srv.vmx_must_be_off"
    assert "template" not in _byid()[src["id"]] and len(vm_qemu.load_vms()) == 1


def test_a_machine_on_a_shared_base_is_made_as_a_copy_only(tools):
    src = _machine(disk_base="/data/vms/_bases/vm-x.qcow2")
    with pytest.raises(vm_templates.CopyRefused) as e:
        vm_templates.make(src, [src], False, "x", False, None, _add)
    assert e.value.text_key == "srv.vmtpl_on_base" and "template" not in _byid()[src["id"]]


def test_a_template_and_a_machine_being_copied_are_refused(tools, monkeypatch):
    from backend.services import vm_clone

    tpl = _machine(template=True)
    with pytest.raises(vm_templates.CopyRefused):
        vm_templates.make(tpl, [tpl], True, "again", False, None, _add)
    monkeypatch.setattr(vm_clone, "still_copying", lambda vm: vm.get("cloning") == "job-1")
    busy = _machine("vm-busy", cloning="job-1")
    with pytest.raises(vm_templates.CopyRefused) as e:
        vm_templates.make(busy, [busy], False, "x", False, None, _add)
    assert e.value.text_key == "srv.vmx_still_copying"


def test_the_template_route(client, auth_headers, tools):
    _machine("vm-troute", name="route")
    r = client.post("/api/vms/vm-troute/template", json={"keep_original": False}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "ok" and _byid()["vm-troute"]["template"] is True
    r = client.post("/api/vms/vm-troute/template", json={}, headers=auth_headers)
    assert r.status_code == 409  # a template already
    _machine("vm-troute2", name="second")
    r = client.post("/api/vms/vm-troute2/template", json={"name": "second tpl"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["status"] == "started", r.text
    _wait(r.json()["job_id"])
    made = _byid()[r.json()["vm_id"]]
    assert made["template"] is True and made["name"] == "second tpl" and "template" not in _byid()["vm-troute2"]


def test_the_template_route_refuses_a_running_machine(client, auth_headers, tools, monkeypatch):
    _machine("vm-trun", name="runs")
    monkeypatch.setattr(vm_qemu, "is_qemu_process_alive", lambda vm_id: True)
    r = client.post("/api/vms/vm-trun/template", json={"name": "runs template"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["text_key"] == "srv.vmx_must_be_off"


# ---- a template stays as it is ----


def test_a_template_never_starts(client, auth_headers, tools):
    tpl = _machine("vm-tnostart", template=True)
    problem = vm_start_checks.start_problem(tpl, [tpl], lambda _id: False)
    assert problem and problem["slug"] == "vm_is_template" and problem["text_key"] == "srv.vmtpl_no_start"
    assert vm_qemu._running_or_held("vm-tnostart", tpl) == (False, vm_store.TEMPLATE_START_SAID)
    assert vm_start_checks.is_held_text(vm_store.TEMPLATE_START_SAID)
    r = client.post("/api/vms/vm-tnostart/start", headers=auth_headers)
    assert r.status_code == 409 and r.json()["text_key"] == "srv.vmtpl_no_start"
    assert _byid()["vm-tnostart"]["state"] == "stopped"


def test_a_templates_disks_dont_change(client, auth_headers, tools):
    _machine("vm-tfixed", template=True)
    for url, body in (
        ("/api/vms/vm-tfixed/snapshots", {"name": "s1"}),
        ("/api/vms/vm-tfixed/snapshots/s1/revert", {}),
        ("/api/vms/vm-tfixed/resize-disk", {"new_size_gb": 40}),
    ):
        r = client.post(url, json=body, headers=auth_headers)
        assert r.status_code == 409, (url, r.text)
        assert r.json()["text_key"] == "srv.vmtpl_fixed"
    assert _text(_byid()["vm-tfixed"]["disk_path"]) == "SYSTEM"


# ---- new machines from a template ----


def test_a_linked_machine_from_a_template_shares_its_disk_as_a_read_only_base(tools):
    tpl = _machine(template=True, template_at=1)
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "web1", True, "den", _add)
    assert res["job_id"] is None and res["fresh"] == "" and res["warning"] == ""
    vms = _byid()
    new, tpl_now = vms[res["vm_id"]], vms[tpl["id"]]
    base = tpl_now["disk_base"]
    assert "_bases" in base and _text(base) == "SYSTEM" and not os.stat(base).st_mode & 0o222
    assert _text(new["disk_path"]) == f"overlay of {base}" and new["template_link"] is True
    assert "template" not in new and "template_at" not in new and new["cloned_from"] == tpl["id"]
    assert new["mac"] != tpl["mac"] and new["name"] == "web1" and new["autostart"] is False
    res2 = vm_templates.new_from(tpl_now, vm_qemu.load_vms(), "web2", True, "den", _add)
    assert _byid()[res2["vm_id"]]["disk_base"] == base  # every linked machine shares the one base
    assert _text(base) == "SYSTEM" and len(os.listdir(os.path.dirname(base))) == 1
    assert _byid()[tpl["id"]]["template"] is True


def test_a_full_machine_from_a_template_has_disks_of_its_own(tools):
    tpl = _machine(template=True)
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "full1", False, "den", _add)
    assert _wait(res["job_id"])["status"] == "done"
    new = _byid()[res["vm_id"]]
    assert _text(new["disk_path"]) == "SYSTEM" and "template_link" not in new and "disk_base" not in new
    assert "template" not in new and vm_templates.linked_machines(tpl["id"], vm_qemu.load_vms()) == []


def test_only_a_template_makes_new_machines(tools):
    src = _machine()
    with pytest.raises(vm_templates.CopyRefused):
        vm_templates.new_from(src, [src], "x1", True, None, _add)


def test_a_copy_of_a_linked_machine_is_not_tied_to_the_template(tools):
    from backend.services import vm_clone

    tpl = _machine(template=True)
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "web1", True, None, _add)
    linked = _byid()[res["vm_id"]]
    again = vm_clone.clone(linked, vm_qemu.load_vms(), "web1-copy", False, False, None, _add)
    _wait(again["job_id"])
    assert "template_link" not in _byid()[again["vm_id"]]
    assert vm_templates.linked_machines(tpl["id"], vm_qemu.load_vms()) == ["web1"]


def test_clone_route_on_a_template_makes_a_new_machine(client, auth_headers, tools, seeds):
    _machine("vm-tclone", template=True, cloud_init_user="sam", preset="cloud")
    r = client.post("/api/vms/vm-tclone/clone", json={"name": "from route", "linked": True}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["fresh"] == "cloud-init" and body["warning"] == ""
    new = _byid()[body["vm_id"]]
    assert "template" not in new and new["template_link"] is True


# ---- fresh identifiers ----


def test_a_cloud_init_machine_gets_a_new_identity(tools, seeds):
    tpl = _machine(template=True, cloud_init_user="sam", preset="cloud", iso_path="/old/seed.iso")
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "Web Two", True, None, _add)
    new = _byid()[res["vm_id"]]
    seed = vm_store.vm_file(new["id"], "seed.iso")
    assert new["iso_path"] == seed and res["fresh"] == "cloud-init" and seed in seeds
    files = {k: v.decode() for k, v in seeds[seed].items()}
    assert f"instance-id: kiboto-{new['id']}-" in files["meta-data"] and "local-hostname: web-two" in files["meta-data"]
    user = json.loads(files["user-data"].split("\n", 1)[1])
    assert user["hostname"] == "web-two" and user["users"] == [] and "machine-id" in json.dumps(user["runcmd"])
    nic = json.loads(files["network-config"])["ethernets"]["nic0"]
    assert nic["match"]["macaddress"] == new["mac"].lower() != tpl["mac"].lower()
    assert nic["dhcp4"] is True and nic["dhcp-identifier"] == "mac" and "addresses" not in nic


def test_two_machines_get_different_instance_ids():
    one = vm_cloudinit.fresh_files({"id": "vm-a", "name": "a", "mac": "52:54:00:00:00:01"})["meta-data"]
    two = vm_cloudinit.fresh_files({"id": "vm-b", "name": "b", "mac": "52:54:00:00:00:02"})["meta-data"]
    assert one != two and b"kiboto-vm-a-" in one and b"kiboto-vm-b-" in two


def test_a_seed_disc_that_was_not_made_is_said_and_taken_out(tools, monkeypatch):
    def broken(path, files, run=None):
        raise OSError("No space left on device")

    monkeypatch.setattr(vm_cloudinit, "write_seed", broken)
    tpl = _machine(template=True, cloud_init_user="sam")
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "web3", True, None, _add)
    assert "No space left" in res["warning"] and _byid()[res["vm_id"]]["iso_path"] is None


def test_windows_asks_for_sysprep_and_gets_no_seed(tools, seeds):
    tpl = _machine(template=True, os_family="windows", cloud_init_user="sam")
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "win2", True, None, _add)
    assert res["fresh"] == "sysprep" and seeds == {}


# ---- deleting ----


def test_a_template_with_linked_machines_is_not_deleted(tools):
    from backend.api import vms as vms_api

    tpl = _machine("vm-tdel", template=True)
    res = vm_templates.new_from(tpl, vm_qemu.load_vms(), "kid-pc", True, None, _add)
    held = vms_api.delete_hold(_byid()["vm-tdel"], vm_qemu.load_vms())
    assert "kid-pc" in held and "Delete those first" in held
    with pytest.raises(HTTPException) as e:
        vms_api.delete_vm("vm-tdel", True, MANAGER)
    assert e.value.status_code == 409 and "kid-pc" in str(e.value.detail)
    vms_api.delete_vm(res["vm_id"], True, MANAGER)
    assert vms_api.delete_hold(_byid()["vm-tdel"], vm_qemu.load_vms()) == ""
    vms_api.delete_vm("vm-tdel", True, MANAGER)
    assert "vm-tdel" not in _byid()


# ---- who sees templates ----


def test_templates_are_shown_to_those_who_may_make_machines(tools):
    from backend.api import vms as vms_api

    _machine("vm-tseen", template=True)
    with vm_qemu.VMS_LOCK:
        vm_qemu.save_vms([*vm_qemu.load_vms(), rec("vm-plain", "plain")])
    ids = lambda who, **kw: [v["id"] for v in vms_api.list_vms(principal=who, **kw)]  # noqa: E731
    assert ids(MANAGER) == ["vm-tseen", "vm-plain"] and ids(MANAGER, light=True) == ["vm-tseen", "vm-plain"]
    assert ids(READER) == ["vm-plain"] and ids(READER, light=True) == ["vm-plain"]
    assert ids(MANAGER, launcher=True) == ["vm-plain"]  # a template never starts: no launcher shows it
    assert vms_api.list_vms(light=True, principal=MANAGER)[0]["template"] is True
    assert vms_api.get_vm_detail("vm-tseen", MANAGER)["template"] is True
    with pytest.raises(HTTPException) as e:
        vms_api.get_vm_detail("vm-tseen", READER)
    assert e.value.status_code == 404


def test_making_a_template_needs_the_manage_right(client, tools):
    from backend.api.auth import ADMIN_USER_ID
    from backend.users_db import create_scoped_api_token

    _machine("vm-tperm", name="perm")
    raw, _ = create_scoped_api_token(ADMIN_USER_ID, "vm reader", ["vms:read"])
    bearer = {"Authorization": f"Bearer {raw}"}
    r = client.post("/api/vms/vm-tperm/template", json={"keep_original": False}, headers=bearer)
    assert r.status_code == 403 and "template" not in _byid()["vm-tperm"]
    r = client.post("/api/vms/vm-tperm/clone", json={"name": "perm copy"}, headers=bearer)
    assert r.status_code == 403
