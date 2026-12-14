"""vmcv-c: a machine's page and the Virtual Machines settings, part 3. Disk and network readings and
the 1 h / 24 h / 7 days ranges kept on the system disk; settings changed while a machine runs that
wait for its next start (with Undo changes and Shut down and apply); the paused and off times on a
card; "Make new machines" for adults too, without touching anyone's role; and Show advanced's CPU
threads kept for the NAS and the screen scaling and keyboard layout new machines get. No machine,
drive or pool is touched: /proc, /sys and QEMU are stand-ins."""

import json
import secrets

import pytest

from backend import users_db, vm_makers
from backend.api import vm_page
from backend.api import vms as vms_api
from backend.services import stats_collector, vm_household, vm_pending, vm_qemu, vm_restart, vm_stats, vm_store, vm_view

GOOD = "GoodPass123!"


@pytest.fixture(autouse=True)
def own_files(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_household, "PATH", str(tmp_path / "vm_household.json"))
    monkeypatch.setattr(vm_makers, "PATH", vm_household.PATH)  # the same file, read below the services
    monkeypatch.setattr(vm_stats, "USAGE_FILE", str(tmp_path / "vm_usage.json"))
    return tmp_path


@pytest.fixture
def machines(tmp_path, monkeypatch):
    path = tmp_path / "vms.json"
    monkeypatch.setattr(vm_store, "VMS_CONFIG_FILE", str(path))
    monkeypatch.setattr(vms_api, "add_event", lambda *a, **k: None)
    monkeypatch.setattr(vm_page, "add_event", lambda *a, **k: None)
    state = {"alive": {"vm-a"}, "qmp": [], "begun": []}
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: vm_id in state["alive"])
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, cmd, *a, **k: state["qmp"].append(cmd) or {})
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    monkeypatch.setattr(vm_restart, "agent_answers", lambda vm_id: True)

    async def no_wait(vm_id, token, how, start, **_kw):
        state["begun"].append((vm_id, how))
        return "back"

    monkeypatch.setattr(vm_restart, "run", no_wait)
    kept = {
        "vcpus": 2,
        "ram_gb": 4,
        "usb_passthrough": [],
        "pci_passthrough": [],
        "host_shares": [],
        "secondary_disks": [],
        "video_adapter": "vga",
        "machine": "q35",
        "firmware": "ovmf",
        "secure_boot": False,
        "tpm_enabled": False,
        "disk_bus": "virtio",
        "boot_order": "cd",
        "bridge": "br0",
        "clipboard_channel": False,
    }
    record = {  # the rest of a machine as the list keeps it
        "description": "",
        "os_family": "windows",
        "disk_format": "qcow2",
        "disk_size_gb": 64,
        "mac": "52:54:00:12:34:56",
        "created_at": 1,
        "autostart_order": 0,
        "autostart_delay_s": 0,
        "ip_address": "",
        "uptime_seconds": 0,
        "override_active": False,
    }
    path.write_text(
        json.dumps(
            [
                {
                    "id": "vm-a",
                    "name": "Office PC",
                    "state": "running",
                    **record,
                    **kept,
                    "started_with": vm_pending.started_with(kept),
                },
                {"id": "vm-b", "name": "Den", "state": "stopped", "vcpus": 1, "ram_gb": 2},
            ]
        )
    )
    state["read"] = lambda: {v["id"]: v for v in json.loads(path.read_text())}
    return state


# ---- disk and network, and the ranges ----


def _proc(tmp_path, ticks, io, rss_kb=1048576):
    proc = tmp_path / "proc" / "4242"
    proc.mkdir(parents=True, exist_ok=True)
    (proc / "stat").write_text("4242 (qemu) S " + " ".join(["0"] * 10) + f" {ticks} 0 0 0")
    (proc / "status").write_text(f"Name: qemu\nVmRSS:  {rss_kb} kB\n")
    (proc / "io").write_text(f"rchar: 1\nwchar: 1\nread_bytes: {io[0]}\nwrite_bytes: {io[1]}\n")


def _tap(tmp_path, vm_id, down, up):
    import hashlib

    base = tmp_path / "net" / ("kbt" + hashlib.sha256(vm_id.encode()).hexdigest()[:8]) / "statistics"
    base.mkdir(parents=True, exist_ok=True)
    (base / "tx_bytes").write_text(str(down))
    (base / "rx_bytes").write_text(str(up))


def test_disk_and_network_rates_come_from_the_process_and_its_tap(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_stats, "PROC_ROOT", str(tmp_path / "proc"))
    monkeypatch.setattr(vm_stats, "SYS_NET", str(tmp_path / "net"))
    monkeypatch.setattr(vm_stats, "STATS_TTL", 0.0)
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm-s", {"pid": 4242, "started_at": 1.0})
    clock = [100.0]
    monkeypatch.setattr(vm_stats.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(vm_stats.time, "time", lambda: 1_800_000_000.0 + clock[0])
    vm = {"id": "vm-s", "vcpus": 1, "ram_gb": 2}
    _proc(tmp_path, 0, (0, 0))
    _tap(tmp_path, "vm-s", 1000, 100)
    first = vm_stats.stats(vm)
    assert first["disk_bps"] is None and first["net_down_bps"] is None  # nothing to compare with yet
    clock[0] += 10
    _proc(tmp_path, 100, (40_000, 60_000))
    _tap(tmp_path, "vm-s", 51_000, 5_100)
    s = vm_stats.stats(vm)
    assert s["disk_bps"] == 10_000.0 and s["net_down_bps"] == 5_000.0 and s["net_up_bps"] == 500.0
    got = vm_stats.usage("vm-s", "1h", now=1_800_000_000.0 + clock[0])
    assert got["range"] == "1h" and got["step_s"] == 60
    assert got["disk"] == [10_000.0] and got["down"] == [5_000.0] and got["up"] == [500.0]
    # a counter that went backwards (a new process, a tap made again) is no reading
    clock[0] += 10
    _proc(tmp_path, 200, (0, 0))
    assert vm_stats.stats(vm)["disk_bps"] is None
    # the private network has no tap: not measured
    import shutil

    shutil.rmtree(tmp_path / "net")
    clock[0] += 10
    assert vm_stats.stats(vm)["net_down_bps"] is None


def test_readings_are_averaged_per_step_and_kept_per_range():
    out = {"cpu_pct": 10.0, "ram_pct": 50.0, "disk_bps": 100.0, "net_down_bps": None, "net_up_bps": None}
    t0 = 1_800_000_000.0 - 1_800_000_000.0 % 7200
    vm_stats._note_usage("vm-r", out, t0)
    vm_stats._note_usage("vm-r", {**out, "cpu_pct": 30.0, "disk_bps": None}, t0 + 30)
    vm_stats._note_usage("vm-r", {**out, "cpu_pct": 50.0}, t0 + 90)
    hour = vm_stats.usage("vm-r", "1h", now=t0 + 100)
    assert hour["cpu"] == [20.0, 50.0]  # two minutes: (10 + 30) / 2, then 50
    assert hour["disk"] == [100.0, 100.0]  # a step without a figure keeps the one it had
    assert hour["down"] == [None, None]
    assert vm_stats.usage("vm-r", "24h", now=t0 + 100)["cpu"] == [30.0]
    assert vm_stats.usage("vm-r", "7d", now=t0 + 100)["t"] == [int(t0)]
    # an hour later the first hour's points are out of the 1 h range, still in the others
    later = t0 + 3 * 3600
    assert vm_stats.usage("vm-r", "1h", now=later)["t"] == []
    assert len(vm_stats.usage("vm-r", "24h", now=later)["t"]) == 1
    # only the points a range keeps
    for i in range(70):
        vm_stats._note_usage("vm-k", out, t0 + 60 * i)
    assert len(vm_stats._USAGE["vm-k"]["1h"]) == 60
    vm_stats.drop_usage("vm-k")
    assert "vm-k" not in vm_stats._USAGE
    assert vm_stats.usage("vm-none", "7d")["cpu"] == []


def test_the_ranges_are_written_to_the_data_folder_now_and_then_and_read_back(own_files):
    path = own_files / "vm_usage.json"
    assert vm_stats.save_usage(now=10_000.0) is False and not path.exists()  # nothing read yet: no empty file
    out = {"cpu_pct": 5.0, "ram_pct": 6.0, "disk_bps": None, "net_down_bps": None, "net_up_bps": None}
    vm_stats._note_usage("vm-w", out, 1_800_000_000.0)
    assert vm_stats.save_usage(now=10_100.0) is False  # within SAVE_EVERY of the last try
    assert vm_stats.save_usage(now=11_000.0) is True and path.exists()
    assert json.loads(path.read_text())["vm-w"]["1h"][0][1:3] == [5.0, 6.0]
    # a new process reads them back; damaged entries are left out
    data = json.loads(path.read_text())
    data["vm-w"]["1h"].append([1, 2])
    data["vm-w"]["junk"] = []
    data["vm-x"] = "nonsense"
    path.write_text(json.dumps(data))
    vm_stats._USAGE.clear()
    vm_stats._USAGE_STATE.update(loaded=0.0, saved_at=0.0)
    assert vm_stats.usage("vm-w", "1h", now=1_800_000_000.0)["cpu"] == [5.0]
    assert set(vm_stats._USAGE) == {"vm-w"} and set(vm_stats._USAGE["vm-w"]) == {"1h", "24h", "7d"}
    path.write_text("[1]")
    vm_stats._USAGE.clear()
    vm_stats._USAGE_STATE.update(loaded=0.0)
    assert vm_stats.usage("vm-w", "1h")["t"] == []


def test_a_failed_write_is_said_and_kept_for_later(own_files, monkeypatch):
    vm_stats._note_usage("vm-w", {"cpu_pct": 1.0, "ram_pct": 1.0}, 1_800_000_000.0)

    def refuse(path, data):
        raise OSError("read-only file system")

    monkeypatch.setattr(vm_stats, "atomic_write_json", refuse)
    assert vm_stats.save_usage(force=True) is False
    assert "vm-w" in vm_stats._USAGE


def test_the_collector_samples_running_machines_only_now_and_then(monkeypatch):
    read = []
    monkeypatch.setattr(vm_stats, "stats", lambda vm: read.append(vm["id"]) or {})
    monkeypatch.setattr(vm_stats, "save_usage", lambda force=False, now=None: False)
    vms = lambda: [{"id": "vm-a"}, {"id": "vm-b"}, "junk"]  # noqa: E731
    assert vm_stats.sample_running(vms, now=0.0) == 0  # nothing runs: nothing read
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm-a", {"pid": 1})
    assert vm_stats.sample_running(vms, now=100.0) == 1 and read == ["vm-a"]
    assert vm_stats.sample_running(vms, now=105.0) == 0  # within SAMPLE_EVERY
    assert vm_stats.sample_running(vms, now=111.0) == 1


def test_the_stats_collector_never_fails_on_the_machines(monkeypatch):
    def broken(read_vms=None, now=None):
        raise ValueError("bad list")

    monkeypatch.setattr(vm_stats, "sample_running", broken)
    stats_collector._sample_machines()  # said in the debug log, never raised


# ---- the usage route ----


def test_the_usage_route_answers_a_range_and_refuses_others(client, auth_headers, machines):
    vm_stats._note_usage("vm-a", {"cpu_pct": 12.0, "ram_pct": 40.0}, __import__("time").time())
    r = client.get("/api/vms/vm-a/usage?range=24h", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["range"] == "24h" and r.json()["cpu"] == [12.0] and r.json()["step_s"] == 1200
    assert client.get("/api/vms/vm-a/usage?range=1y", headers=auth_headers).status_code == 422
    assert client.get("/api/vms/vm-x/usage", headers=auth_headers).status_code == 404
    client.cookies.clear()  # the sign-in's cookie
    assert client.get("/api/vms/vm-a/usage").status_code == 401


# ---- settings that wait for a restart ----


def test_pending_changes_are_what_differs_from_the_start():
    kept = {
        "vcpus": 2,
        "ram_gb": 4,
        "secure_boot": False,
        "usb_passthrough": [{"vendor_id": "0BDA", "product_id": "8153", "description": "USB Ethernet"}],
        "host_shares": None,
    }
    vm = {"state": "running", **kept, "started_with": vm_pending.started_with(kept)}
    assert vm_pending.changes(vm) == []
    vm.update(
        ram_gb=8,
        vcpus=2.0,  # the same number
        secure_boot=None,  # off either way
        usb_passthrough=[
            {"vendor_id": "0bda", "product_id": "8153", "port": "1-2"},  # the start's tidy-up: the same device
            {"vendor_id": "1234", "product_id": "5678", "label": "Label printer"},
        ],
        host_shares=[{"tag": "media", "path": "/mnt/pool/media"}],
        video_adapter="virtio-gpu",
    )
    got = {c["key"]: c for c in vm_pending.changes(vm)}
    assert set(got) == {"ram_gb", "usb_passthrough", "host_shares", "video_adapter"}
    assert got["ram_gb"] == {"key": "ram_gb", "was": 4, "now": 8}
    assert got["usb_passthrough"]["added"] == ["Label printer"] and got["usb_passthrough"]["removed"] == []
    assert got["host_shares"]["added"] == ["media"]
    assert got["video_adapter"]["was"] is None
    undo = vm_pending.undo_fields(vm)
    assert undo["ram_gb"] == 4 and undo["host_shares"] is None and undo["video_adapter"] is None
    assert vm_pending.changes({**vm, "state": "stopped"}) == []  # off: it starts with them anyway
    assert vm_pending.changes({"state": "running", "ram_gb": 8}) == []  # started before this was kept
    assert vm_pending.undo_fields({"state": "running"}) == {}
    assert vm_pending._label("pci_passthrough", "0000:01:00.0") == "0000:01:00.0"
    assert vm_pending._entry_id("pci_passthrough", {"slot": "0000:01:00.0"}) == "0000:01:00.0"
    assert vm_pending._entry_id("secondary_disks", {"name": "data", "size_gb": 10}) == "data|virtio|10"
    assert vm_pending._same("vcpus", "x", "x") and not vm_pending._same("vcpus", "x", "y")


def test_a_running_machine_may_change_memory_and_the_page_says_it_waits(client, auth_headers, machines):
    r = client.put("/api/vms/vm-a", json={"ram_gb": 6, "vcpus": 4}, headers=auth_headers)
    assert r.status_code == 200, r.text
    stored = machines["read"]()["vm-a"]
    assert stored["ram_gb"] == 6 and stored["vcpus"] == 4
    light = vm_view.light(stored, True)
    assert {c["key"] for c in light["pending"]} == {"ram_gb", "vcpus"}
    assert "pending" not in vm_view.strip_for_store(light)
    assert vm_view.light(machines["read"]()["vm-b"], False)["pending"] == []


def test_undo_changes_puts_back_what_it_started_with(client, auth_headers, machines):
    assert client.put("/api/vms/vm-a", json={"ram_gb": 6}, headers=auth_headers).status_code == 200
    r = client.post("/api/vms/vm-a/undo-changes", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["undone"] == ["ram_gb"] and r.json()["vm"]["pending"] == []
    assert machines["read"]()["vm-a"]["ram_gb"] == 4
    again = client.post("/api/vms/vm-a/undo-changes", headers=auth_headers)
    assert again.status_code == 200 and again.json()["undone"] == []
    assert client.post("/api/vms/vm-x/undo-changes", headers=auth_headers).status_code == 404


def test_shut_down_and_apply_takes_the_power_button_not_a_reboot_inside(client, auth_headers, machines):
    r = client.post("/api/vms/vm-a/clean-restart?apply=true", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert machines["begun"] == [("vm-a", "power_button")]


def test_a_plain_restart_still_asks_the_guest_tools(client, auth_headers, machines):
    assert client.post("/api/vms/vm-a/clean-restart", headers=auth_headers).status_code == 200
    assert machines["begun"] == [("vm-a", "agent")]


def test_a_start_keeps_what_the_machine_started_with(monkeypatch, machines):
    saved = []
    monkeypatch.setattr(vm_qemu, "save_fields", lambda vm_id, fields, drop=(): saved.append((vm_id, fields, drop)))
    vm = {"id": "vm-b", "vcpus": 1, "ram_gb": 2}
    vm_qemu._keep_started_with("vm-b", vm)
    assert vm["started_with"]["ram_gb"] == 2 and saved[0][2] == ("paused_at",)


# ---- paused and off times on a card ----


def test_pause_keeps_when_and_off_keeps_the_last_time_on(client, auth_headers, machines):
    before = int(__import__("time").time())
    r = client.post("/api/vms/vm-a/action", json={"action": "pause"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert before <= machines["read"]()["vm-a"]["paused_at"] <= before + 5
    r = client.post("/api/vms/vm-a/action", json={"action": "resume"}, headers=auth_headers)
    assert "paused_at" not in machines["read"]()["vm-a"]
    light = vm_view.light({**machines["read"]()["vm-a"], "paused_at": 5, "last_on_at": 6}, False)
    assert light["paused_at"] == 5 and light["last_on_at"] == 6


def test_a_machine_found_stopped_keeps_when_it_was_last_on(monkeypatch):
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id, *a, **k: False)
    monkeypatch.setattr(vm_qemu, "_forget_process", lambda vm_id: None)
    monkeypatch.setattr(vm_qemu.time, "time", lambda: 1_800_000_000.0)
    vms = [{"id": "vm-z", "state": "running", "started_with": {}, "paused_at": 3}]
    assert vm_qemu._reconcile_vm_states(vms) is True
    assert vms[0]["state"] == "stopped" and vms[0]["last_on_at"] == 1_800_000_000
    assert "started_with" not in vms[0] and "paused_at" not in vms[0]


# ---- Make new machines: adults too ----


def test_adults_get_the_makers_rights_only_while_the_switch_says_so():
    adult = {"role_id": "share_user", "scopes": ["shares:read"]}
    assert vm_makers.widen(adult) is adult  # Administrators (the default): as it was
    vm_household.update({"makers": "adults"})
    vm_makers.forget()
    assert vm_makers.widen(adult)["scopes"] == ["shares:read", "vms:read", "vms:manage"]
    assert adult["scopes"] == ["shares:read"]  # the stored session is not changed
    for kept in (
        {"role_id": "kid", "scopes": ["shares:read"]},
        {"role_id": "guest", "scopes": []},
        {"role_id": "auditor", "scopes": ["system:view"]},
        {"role_id": "share_user", "scopes": ["x"], "is_api_token": True},
        {"role_id": "share_user", "scopes": ["x"], "is_system": True},
        {"role_id": "superadmin", "scopes": ["*"]},
        {"role_id": "share_user", "scopes": ["vms:read", "vms:manage"]},
        None,
    ):
        assert vm_makers.widen(kept) is kept
    # read at most once a second
    vm_household.update({"makers": "admins"})
    assert vm_makers.adults_make(now=vm_makers._CACHE["at"] + 0.5) is True
    assert vm_makers.adults_make(now=vm_makers._CACHE["at"] + 2.0) is False


def test_an_adult_signed_in_may_make_machines_once_adults_may(client, auth_headers, machines):
    name = f"a{secrets.token_hex(3)}"
    users_db.create_user(name, name, GOOD, role_id="share_user")
    res = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    adult = {"Authorization": f"Bearer {res.json()['token']}"}
    assert client.get("/api/vms/vm-a/usage", headers=adult).status_code == 403
    r = client.put("/api/vms/household", json={"makers": "adults"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["settings"]["makers"] == "adults"
    assert client.get("/api/vms/vm-a/usage", headers=adult).status_code == 200
    assert users_db.get_user_by_username(name)["role_id"] == "share_user"  # nobody's role changes
    kid = f"k{secrets.token_hex(3)}"
    users_db.create_user(kid, kid, GOOD, role_id="kid")
    res = client.post("/api/auth/login", json={"username": kid, "password": GOOD})
    assert (
        client.get("/api/vms/vm-a/usage", headers={"Authorization": f"Bearer {res.json()['token']}"}).status_code == 403
    )
    assert client.put("/api/vms/household", json={"makers": "everyone"}, headers=auth_headers).status_code == 422


# ---- Show advanced: CPU kept for the NAS, and what new machines get ----


def test_show_advanced_settings_are_checked_and_default_to_as_before(own_files):
    assert vm_household.cpu_kept() == 0 and vm_household.machine_threads(8) == []
    assert vm_household.for_new_screen() == {"screen_scale": "fit"}
    vm_household.update({"cpu_kept": 2, "screen_scale": "actual", "keyboard_layout": "de"})
    assert vm_household.machine_threads(8) == [2, 3, 4, 5, 6, 7]
    assert vm_household.machine_threads(2) == []  # the NAS would keep them all: no limit
    assert vm_household.for_new_screen() == {"screen_scale": "actual", "keyboard_layout": "de"}
    for bad in (
        {"cpu_kept": -1},
        {"cpu_kept": 65},
        {"cpu_kept": True},
        {"cpu_kept": "2"},
        {"makers": "kids"},
        {"makers": 1},
        {"screen_scale": "zoom"},
        {"keyboard_layout": "xx"},
    ):
        with pytest.raises(vm_household.Refused):
            vm_household.update(bad)


def test_a_new_machine_gets_the_households_screen_settings(monkeypatch):
    vm_household.update({"screen_scale": "actual", "keyboard_layout": "fr"})
    assert vms_api._new_screen() == {"screen_scale": "actual", "keyboard_layout": "fr"}


def test_a_machine_without_its_own_threads_runs_off_the_ones_the_nas_keeps(monkeypatch, tmp_path):
    vm_household.update({"cpu_kept": 2})
    monkeypatch.setattr(vm_qemu.vm_host, "host_threads", lambda: 6)
    taskset = tmp_path / "taskset"
    taskset.write_text("")
    real_which = vm_qemu.shutil.which
    monkeypatch.setattr(
        vm_qemu.shutil, "which", lambda n, *a, **k: str(taskset) if n == "taskset" else real_which(n, *a, **k)
    )
    cmd = _cmd(tmp_path, monkeypatch)
    assert "2,3,4,5" in cmd[: cmd.index("/usr/bin/qemu-system-x86_64")]
    own = _cmd(tmp_path, monkeypatch, cpu_affinity=[0, 1])
    assert "0,1" in own[: own.index("/usr/bin/qemu-system-x86_64")]  # a machine's own choice stays
    vm_household.update({"cpu_kept": 0})
    plain = _cmd(tmp_path, monkeypatch)
    assert plain.index("/usr/bin/qemu-system-x86_64") == 0  # automatic: no limit, as before


def _cmd(tmp_path, monkeypatch, **vm_fields):
    """The QEMU command of a small machine, with everything that reads the host stood in (as
    tests/test_vm3_desktop.py builds it)."""
    from backend.services import vm_spice, vm_unit, vm_usb

    module = tmp_path / "ui-spice-core.so"
    module.write_text("")
    monkeypatch.setattr(vm_spice, "MODULE_GLOBS", (str(module),))
    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])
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


def test_the_switch_is_read_from_the_households_own_file(monkeypatch):
    monkeypatch.undo()  # the real paths, not this file's stand-ins
    assert vm_makers.PATH == vm_household.PATH
