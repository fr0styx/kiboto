"""Bugs a real trial in a test machine found (20 Dec): "Type this text" dropped keys past QEMU's
input queue and left Shift held; a backup plan took a target pool its machine can't be copied to
and failed every night; a plan that never ran had no copies to list (502); a machine restored over
its deleted original came back as a plain folder and without its SPICE setting; a raw .img disk
was listed with the installer discs."""

import json
import os
import types
from collections import deque

import pytest

from backend.services import vm_keys

# ---- "Type this text": paced presses, modifiers let go ----

MODS = set(vm_keys.MODIFIERS) if hasattr(vm_keys, "MODIFIERS") else {"shift", "alt_r"}


class FakeQemu:
    """QEMU's keyboard input as QMP sees it: send-key presses its keys down, queues a delay of
    hold-time (100 ms when none is given) and the key-ups behind it. While anything is queued, new
    events queue too, and the queue is bounded: what comes past it is dropped (key-ups included).
    The guest sees what comes out, in order, as time passes."""

    CAP = 24

    def __init__(self, fail_at=0):
        self.now = 0.0
        self.queue = deque()
        self.delay_until = None
        self.held = set()
        self.typed = []
        self.dropped = 0
        self.calls = 0
        self.fail_at = fail_at  # the send-key that answers an error once its keys are down

    def _deliver(self, key, down):
        if key in MODS:
            (self.held.add if down else self.held.discard)(key)
        elif down:
            self.typed.append((*sorted(self.held), key))

    def _run(self):
        while self.queue:
            kind, *rest = self.queue[0]
            if kind == "delay":
                if self.delay_until is None:
                    self.delay_until = self.now + rest[0] / 1000
                if self.now < self.delay_until:
                    return
                self.delay_until = None
                self.queue.popleft()
                continue
            self.queue.popleft()
            self._deliver(*rest)

    def _event(self, ev):
        if not self.queue and ev[0] != "delay":
            self._deliver(*ev[1:])
        elif len(self.queue) >= self.CAP:
            self.dropped += 1
        else:
            self.queue.append(ev)
            self._run()

    def sleep(self, seconds):
        self.now += seconds
        self._run()

    def drain(self):
        while self.queue:
            self.sleep(0.01)

    def qmp(self, vm_id, cmd, args, timeout=2.5):
        self.calls += 1
        if cmd == "input-send-event":
            for e in args["events"]:
                self._event(("key", e["data"]["key"]["data"], e["data"]["down"]))
            return {"return": {}}
        assert cmd == "send-key"
        keys = [k["data"] for k in args["keys"]]
        for k in keys:
            self._event(("key", k, True))
        if self.calls == self.fail_at:
            return {"error": {"class": "GenericError", "desc": "the monitor went away"}}
        self._event(("delay", args.get("hold-time", 100)))
        for k in reversed(keys):
            self._event(("key", k, False))
        return {"return": {}}


@pytest.fixture
def qemu(monkeypatch):
    fake = FakeQemu()
    monkeypatch.setattr(vm_keys, "time", types.SimpleNamespace(sleep=fake.sleep), raising=False)
    return fake


def _long_text():
    words = " ".join(f"w{i:02d}" for i in range(60))
    return f"echo {words} 'Paste-Test: (a|b) \"q\" ^ ~ @ # % * + {{ }} < > ? Done'\n"


def test_long_text_arrives_whole_and_shift_is_let_go(qemu):
    text = _long_text()
    want = vm_keys.presses(text, "en-us")
    assert len(want) > 245
    sent = vm_keys.type_text("vm-1", text, "en-us", "linux", qemu.qmp)
    qemu.drain()
    assert sent == len(want) and qemu.dropped == 0
    assert qemu.typed == [tuple(sorted(p[:-1])) + (p[-1],) for p in want]
    assert qemu.typed[-1] == ("ret",) and qemu.held == set()


def test_presses_are_paced_and_long_text_pauses_in_chunks(qemu):
    text = "a" * (vm_keys.CHUNK * 2 + 1)
    vm_keys.type_text("vm-1", text, "en-us", "linux", qemu.qmp)
    each = vm_keys.HOLD_MS / 1000 + vm_keys.GAP_S
    assert each * 1000 > vm_keys.HOLD_MS  # a press is waited out before the next is sent
    assert qemu.now == pytest.approx(len(text) * each + 2 * vm_keys.CHUNK_PAUSE_S)


def test_modifiers_are_let_go_when_typing_stops_on_an_error(monkeypatch):
    fake = FakeQemu(fail_at=3)
    monkeypatch.setattr(vm_keys, "time", types.SimpleNamespace(sleep=fake.sleep), raising=False)
    with pytest.raises(RuntimeError, match="monitor went away"):
        vm_keys.type_text("vm-1", "abC@d", "en-us", "linux", fake.qmp)
    fake.drain()
    assert fake.typed[-1] == ("shift", "c") and fake.held == set()


def test_modifiers_are_let_go_when_the_monitor_raises(monkeypatch):
    fake = FakeQemu()
    monkeypatch.setattr(vm_keys, "time", types.SimpleNamespace(sleep=fake.sleep), raising=False)
    released = []

    def qmp(vm_id, cmd, args, timeout=2.5):
        if cmd == "input-send-event":
            released.append([e["data"]["key"]["data"] for e in args["events"] if not e["data"]["down"]])
            raise OSError("the release failed too")
        raise OSError("socket closed")

    with pytest.raises(OSError, match="socket closed"):  # the typing's own error, not the release's
        vm_keys.type_text("vm-1", "A", "en-us", "linux", qmp)
    assert released and {"shift", "alt_r", "ctrl"} <= set(released[0])


# ---- a plan's target pool must take the machines' copies ----

from backend.services import vm_backup_plans as plans  # noqa: E402
from backend.services import vm_places  # noqa: E402
from tests.test_vm3_backup_plans import _plan, machines  # noqa: E402,F401  (the plans fixture)
from tests.test_vm3_backup_plans_more import Adapter  # noqa: E402


@pytest.fixture
def kinds(machines, monkeypatch):  # noqa: F811
    from backend.hardware import pal_storage
    from backend.services import replication_engine, sleep_wait

    pools = {"tank": ("/t", "zfs"), "media": ("/m", "btrfs"), "usb": ("/u", "zfs"), "old": ("/o", "ext4")}
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: Adapter(pools))
    monkeypatch.setattr(vm_places, "managed", lambda: True)
    monkeypatch.setattr(replication_engine, "get_replication_engine", lambda: types.SimpleNamespace(list_jobs=list))
    monkeypatch.setattr(sleep_wait, "hold", lambda *a, **k: False)
    return pools


def test_a_plan_to_a_pool_of_another_kind_is_refused_with_a_plain_reason(kinds):
    with pytest.raises(plans.PlanRefused) as e:
        _plan(target={"type": "local", "pool": "media"})
    assert str(e.value) == (
        "media is a btrfs pool and the machines are on tank, a ZFS pool: their copies can go only to a ZFS "
        "pool. Pick a ZFS pool or another NAS for this plan."
    )
    assert _plan(target={"type": "local", "pool": "usb"})["target"]["pool"] == "usb"
    assert [p["id"] for p in plans.targets()["pools"]] == ["usb"]  # only pools of the machines' kind


def test_an_existing_plan_to_such_a_pool_says_why_and_is_not_run_each_night(kinds, monkeypatch):
    import time

    with monkeypatch.context() as m:
        m.setattr(plans, "pool_kinds", lambda: {})
        broken = _plan(target={"type": "local", "pool": "media"}, hour=3)
    good = _plan(target={"type": "local", "pool": "usb"}, hour=3)
    at3 = time.mktime((2026, 12, 3, 3, 0, 0, 0, 0, -1))
    assert plans.due(good, at3) and not plans.due(broken, at3)
    note = plans.view(plans.get_plan(broken["id"]))["notes"][0]
    assert note.startswith("media is a btrfs pool and the machines are on tank, a ZFS pool")
    assert plans.view(plans.get_plan(good["id"]))["notes"] == []
    with pytest.raises(plans.PlanRefused, match="media is a btrfs pool"):
        plans.run_async(broken["id"])


def test_a_remote_target_and_unknown_kinds_are_not_refused(kinds, monkeypatch):
    assert plans.target_mismatch({"target": {"type": "remote_ssh", "pool": "media"}}) == ""
    assert plans.target_mismatch({"target": {"type": "local", "pool": "media"}}, {}) == ""
    assert plans.target_mismatch({"target": {"type": "local", "pool": "gone"}}) == ""


# ---- the copies of a plan that never ran ----


def test_a_plan_that_never_ran_has_no_copies_yet(client, auth_headers, machines, monkeypatch):  # noqa: F811
    monkeypatch.setattr(plans, "availability", lambda: (True, ""))
    asked = []

    def repl(op, job, **kw):
        asked.append(op)
        raise RuntimeError("cannot open 'usb/kiboto-vm-aaa-x': dataset does not exist")

    monkeypatch.setattr(plans, "repl", repl)
    p = _plan(vms=["vm-aaa"])
    res = client.get(f"/api/vms/backup-plans/{p['id']}/copies?vm_id=vm-aaa", headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"copies": []} and asked == []
    plans._set_machine(p["id"], "vm-aaa", last_snapshot="kiboto-repl-x-20261203-010000")
    res = client.get(f"/api/vms/backup-plans/{p['id']}/copies?vm_id=vm-aaa", headers=auth_headers)
    assert res.status_code == 502 and asked == ["replication.copies"]  # a copy made, then gone: said


# ---- a restore over a deleted machine: its own dataset, its SPICE setting ----


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    from backend.services import vm_desktop

    monkeypatch.setattr(vm_desktop, "_file", lambda: str(tmp_path / "vm_desktop.json"))
    return vm_desktop


@pytest.fixture
def backup_env(monkeypatch, tmp_path, desktop):
    from backend.services import app_backup, vm_backup, vm_qemu, vm_store

    root = tmp_path / "pool" / "vms"
    root.mkdir(parents=True)
    backup = tmp_path / "backups" / "vmb_1"
    (backup / "vm_data").mkdir(parents=True)
    (backup / "vm_data" / "disk.qcow2").write_bytes(b"from the backup")
    record = {"id": "vmb_1", "type": "vm", "vm_id": "vm-a", "filepath": str(backup)}
    manifest = {
        "vm_config": {"id": "vm-a", "name": "Office PC", "secondary_disks": []},
        "disks": [{"role": "main", "index": 0, "format": "qcow2", "file": "disk.qcow2"}],
        "desktop": {"spice": True, "audio": False, "rdp_port": 3390},
    }
    saved = []
    made = []

    def make_own(vm_id):
        made.append(vm_id)
        (root / vm_id).mkdir()
        return "dataset"

    monkeypatch.setattr(app_backup, "get_app_backups_registry", lambda: [record])
    monkeypatch.setattr(vm_backup, "_manifest", lambda r: json.loads(json.dumps(manifest)))
    monkeypatch.setattr(vm_backup, "_check", lambda cfg: None)
    monkeypatch.setattr(vm_backup, "_check_room", lambda *a: None)
    monkeypatch.setattr(vm_backup, "_new_identity", lambda cfg, name, taken: {**cfg, "id": "vm-new", "name": name})
    monkeypatch.setattr(vm_qemu, "is_machine_running", lambda vm_id: False)
    monkeypatch.setattr(vm_qemu, "load_vms", lambda: [v for s in saved[-1:] for v in s])
    monkeypatch.setattr(vm_qemu, "save_vms", lambda vms: saved.append(vms))
    monkeypatch.setattr(vm_places, "hold", lambda vm_id, said: True)
    monkeypatch.setattr(vm_places, "release", lambda vm_id: None)
    monkeypatch.setattr(vm_places, "make_own", make_own)
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(root / vm_id))
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(root / vm_id / name))
    return types.SimpleNamespace(root=root, made=made, manifest=manifest, restore=vm_backup.restore)


def test_a_restore_over_a_deleted_machine_makes_its_own_dataset_again(backup_env, desktop):
    backup_env.restore("vmb_1")  # the machine and its folder were deleted
    assert backup_env.made == ["vm-a"]
    assert (backup_env.root / "vm-a" / "disk.qcow2").read_bytes() == b"from the backup"
    assert desktop.machine("vm-a")["spice"] is True and desktop.machine("vm-a")["rdp_port"] == 3390
    backup_env.restore("vmb_1", as_new=True, name="Office PC 2")
    assert backup_env.made == ["vm-a", "vm-new"] and desktop.machine("vm-new")["audio"] is False


def test_a_restore_over_a_machine_still_there_keeps_its_folder_and_settings(backup_env, desktop):
    (backup_env.root / "vm-a").mkdir()
    desktop.set_machine("vm-a", spice=False)
    backup_env.restore("vmb_1")
    assert backup_env.made == [] and desktop.machine("vm-a")["spice"] is False


def test_an_older_backup_without_desktop_settings_restores_as_before(backup_env, desktop):
    del backup_env.manifest["desktop"]
    res = backup_env.restore("vmb_1")
    assert res["success"] and desktop.machine("vm-a") == desktop.machine("never-kept")
    desktop.from_backup("vm-b", {"spice": "yes", "rdp_port": 99999})  # nothing sane in it: nothing kept
    assert "vm-b" not in (desktop._data().get("machines") or {})


def test_a_backup_carries_the_desktop_settings_but_never_a_password(desktop, monkeypatch):
    from backend import secret_box

    monkeypatch.setattr(secret_box, "seal", lambda text: "sealed")
    desktop.set_machine("vm-a", spice=True)
    desktop.remember("vm-a", "sam", "pw")
    assert desktop.for_backup("vm-a") == {"spice": True}
    assert desktop.for_backup("vm-none") == {}


def test_backups_write_the_desktop_settings(desktop, monkeypatch, tmp_path):
    from backend.services import vm_backup

    desktop.set_machine("vm-a", spice=True)
    vm_backup._write_manifest({"id": "vm-a", "name": "Office PC"}, "vmb_2", str(tmp_path), "manual", "crash", [])
    assert json.loads((tmp_path / "manifest.json").read_text())["desktop"] == {"spice": True}
    home = tmp_path / "vms" / "vm-a"
    home.mkdir(parents=True)
    monkeypatch.setattr(vm_places, "path_of", lambda vm_id: str(home))
    plans._write_machine_file({"id": "vm-a", "name": "Office PC"})
    assert json.loads((home / plans.MACHINE_FILE).read_text())["desktop"] == {"spice": True}


def _plan_copy(tmp_path, desktop_saved):
    from backend.services import vm_backup_test

    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "disk.qcow2").write_text("d")
    vm = {"id": "vm-a", "name": "web", "disk_path": "/p/vms/vm-a/disk.qcow2", "secondary_disks": []}
    rec = {"vm": vm, "vm_dir": "/p/vms/vm-a", **({"desktop": desktop_saved} if desktop_saved else {})}
    (copy / vm_backup_test.MACHINE_FILE).write_text(json.dumps(rec))
    return copy


@pytest.mark.parametrize("as_new", [False, True])
def test_a_plan_copy_restored_over_a_deleted_machine_or_as_new_gets_its_own_dataset(
    backup_env, desktop, tmp_path, monkeypatch, as_new
):
    from backend.services import vm_backup_test

    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: "")
    copy = _plan_copy(tmp_path, {"spice": True})
    got = vm_backup_test.restore_copy(
        {}, {"target_type": "local"}, "vm-a", "s1", as_new, "web-2", lambda op, job, **kw: str(copy)
    )
    assert backup_env.made == [got["vm_id"]] and desktop.machine(got["vm_id"])["spice"] is True


def test_a_plan_copy_restored_over_a_machine_still_there_keeps_its_folder(backup_env, desktop, tmp_path, monkeypatch):
    from backend.services import vm_backup_test

    monkeypatch.setattr(vm_backup_test.vm_tools, "run", lambda argv, timeout=0: "")
    (backup_env.root / "vm-a").mkdir()
    copy = _plan_copy(tmp_path, None)  # an older copy: no desktop settings in it
    vm_backup_test.restore_copy(
        {}, {"target_type": "local"}, "vm-a", "s1", False, None, lambda op, job, **kw: str(copy)
    )
    assert backup_env.made == [] and desktop.machine("vm-a")["spice"] is False


# ---- a raw .img: a ready-made disk unless it is an installer disc ----


def test_a_raw_disk_img_is_a_disk_image_and_an_iso_hybrid_img_an_installer(tmp_path, monkeypatch):
    from backend.services import vm_host

    (tmp_path / "openwrt-x86-64-combined-efi.img").write_bytes(b"\xeb\x63\x90" + b"\0" * 40000)  # an MBR disk
    hybrid = bytearray(40000)
    hybrid[32769:32774] = b"CD001"  # an ISO 9660 volume, named .img
    (tmp_path / "installer-hybrid.img").write_bytes(bytes(hybrid))
    (tmp_path / "a.iso").write_bytes(b"1")
    (tmp_path / "haos.qcow2").write_bytes(b"22")
    monkeypatch.setattr(vm_host, "iso_dirs", lambda: [str(tmp_path)])
    awake = lambda d: False  # noqa: E731
    assert [d["name"] for d in vm_host.scan_disk_images(awake)] == ["haos.qcow2", "openwrt-x86-64-combined-efi.img"]
    assert [d["name"] for d in vm_host.scan_isos(awake)] == ["a.iso", "installer-hybrid.img"]
