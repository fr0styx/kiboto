"""VMs rebuild: the networks a machine may join (Docker's bridges left out), the network a machine
really got, and the machine as the page sees it (address only while running, stats, agent, error,
boot and start-order fields), built on a copy and never written back."""

import os

import pytest

from backend.services import vm_guest, vm_host, vm_net, vm_qemu, vm_stats, vm_store, vm_view


def _bridge(net, name, members=(), port=False):
    os.makedirs(net / name / "bridge", exist_ok=True)
    os.makedirs(net / name / "brif", exist_ok=True)
    for m in members:
        (net / name / "brif" / m).write_text("")
        os.makedirs(net / m, exist_ok=True)
        if port:
            os.makedirs(net / m / "device", exist_ok=True)


@pytest.fixture
def net(tmp_path):
    root = tmp_path / "net"
    _bridge(root, "br0", ["enp1s0"], port=True)
    _bridge(root, "docker0", ["veth1a2b"])
    _bridge(root, "br-0123456789ab", ["veth9"])
    _bridge(root, "br-lab", ["vethx", "vethy"])  # a bridge of container ends only
    _bridge(root, "virbr0")
    os.makedirs(root / "eth9", exist_ok=True)
    return root


def test_docker_bridges_are_never_offered(net):
    assert vm_net.bridges_in(str(net)) == ["br0", "virbr0"]
    assert vm_net.is_container_bridge("docker0", str(net))
    assert vm_net.is_container_bridge("br-0123456789ab", str(net))
    assert vm_net.is_container_bridge("br-lab", str(net))
    assert not vm_net.is_container_bridge("br0", str(net))


def test_networks_put_the_home_bridge_first_and_default_to_it(net):
    nets = vm_net.networks(str(net), route_iface="", own_dir=str(net), tun_ok=True)
    assert nets[0] == {"id": "nat", "kind": "nat"}
    assert nets[1] == {"id": "br0", "kind": "home", "vlan": True}
    assert {"id": "virbr0", "kind": "other", "vlan": False} in nets  # no port to carry a VLAN tag
    assert vm_net.home_network(nets) == "br0"
    assert vm_net.default_network(nets) == "nat"  # a new machine is private unless it needs home
    assert vm_net.default_network(nets, wants_home=True) == "br0"
    assert vm_net.home_network([{"id": "nat", "kind": "nat"}, {"id": "virbr0", "kind": "other"}]) == "nat"


def test_a_bridge_kiboto_cannot_join_here_says_why(net, tmp_path, monkeypatch):
    own = tmp_path / "own"  # Kiboto's own namespace (a container on Docker's network): no br0 there
    os.makedirs(own / "virbr0")
    nets = vm_net.networks(str(net), route_iface="", own_dir=str(own), tun_ok=True)
    assert nets[1] == {"id": "br0", "kind": "home", "vlan": True, "usable": False, "why": "not_here"}
    assert {"id": "virbr0", "kind": "other", "vlan": False} in nets
    no_tun = vm_net.networks(str(net), route_iface="", own_dir=str(net), tun_ok=False)
    assert all(n.get("why") == "no_tun" for n in no_tun[1:]) and no_tun[0] == {"id": "nat", "kind": "nat"}
    assert vm_net.default_network(nets, wants_home=True) == "br0"  # still what it is set to; the form says why
    tun = tmp_path / "tun"
    assert vm_net.tun_usable(str(tun)) is False
    tun.write_text("")
    assert vm_net.tun_usable(str(tun)) is True
    monkeypatch.setattr(vm_net, "tun_usable", lambda tun=vm_net.TUN: False)
    monkeypatch.setattr(vm_net, "_default_route_iface", lambda proc_root="/proc": "")
    assert vm_net.networks(str(net))[1]["why"] == "no_tun"


def test_the_bridge_scan_sorts_br_dash_after_nothing(net, monkeypatch):
    """br-<hash> sorted before br0 and was picked first."""
    monkeypatch.setattr(vm_net, "NET_DIRS", (str(net),))
    vm_host.clear_host_caches()
    assert vm_host.scan_bridges(fallback=False, use_cache=False) == ["br0", "virbr0"]


def test_the_host_door_refuses_a_container_bridge(monkeypatch):
    from backend.services import host_door

    monkeypatch.setattr(host_door.os.path, "isdir", lambda p: True)
    with pytest.raises(ValueError, match="container network"):
        host_door._vm_tap("kbt0123abcd", "docker0")


def test_network_view_says_a_fall_back():
    vm = {"bridge": "br0", "network_mode": "slirp"}
    view = vm_net.view(vm, running=True)
    assert view["mode"] == "nat" and view["fell_back"] is True and view["note_key"] == "srv.vmx_net_fell_back"
    assert view["note_params"] == {"bridge": "br0"} and view["bridge"] is None
    assert vm_net.view(vm, running=False)["mode"] == "bridge"  # what was chosen, while off
    assert vm_net.view({"bridge": "nat"}, running=True)["fell_back"] is False
    assert vm_net.view({"bridge": "br0", "network_mode": "bridge"}, True)["bridge"] == "br0"


def test_view_has_no_address_when_stopped_and_one_source_when_running(monkeypatch):
    monkeypatch.setattr(vm_guest, "_cached_vm_ip", lambda vm: "192.0.2.7")
    stopped = vm_view.full(
        {"id": "vm-a", "state": "stopped", "ip_address": "10.0.0.9", "mac": "52:54:00:00:00:01"}, False
    )
    assert stopped["ip"] is None and stopped["ip_address"] == "" and stopped["ssh_command"] == ""
    running = vm_view.full({"id": "vm-a", "state": "running", "mac": "52:54:00:00:00:01"}, True)
    assert running["ip"] == "192.0.2.7" and running["ssh_command"] == "ssh 192.0.2.7"  # no root@ assumed
    user = vm_view.full({"id": "vm-a", "state": "running", "cloud_init_user": "anna"}, True)
    assert user["ssh_command"] == "ssh anna@192.0.2.7"


def test_view_shapes(monkeypatch):
    monkeypatch.setattr(vm_host, "_swtpm_binary", lambda: None)
    monkeypatch.setattr(vm_guest, "_AGENT_BACKGROUND", False)
    monkeypatch.setattr(
        vm_guest, "_qga_command", lambda *a, **k: {"return": {"version": "8.2.0", "supported_commands": []}}
    )
    vm = {
        "id": "vm-b",
        "state": "running",
        "firmware": "uefi",
        "machine": "q35",
        "tpm_enabled": True,
        "autostart": True,
        "autostart_order": 2,
        "autostart_delay_s": 30,
        "iso_path": "/x.iso",
    }
    v = vm_view.full(vm, True)
    assert v["boot"] == {
        "order": "iso",
        "firmware": "uefi",
        "secure_boot": True,  # an older UEFI machine on q35 booted with Secure Boot: kept
        "tpm": "missing",
        "machine": "q35",
        "iso_attached": True,
        "loadvm_next_start": None,
    }
    assert v["autostart"] == {"on": True, "order": 2, "delay_s": 30}
    assert v["agent"] == {"connected": True, "version": "8.2.0"}
    vm_guest.forget_agent("vm-b")
    assert vm_view.boot_view({**vm, "secure_boot": False})["secure_boot"] is False
    assert vm_view.boot_view({"tpm_enabled": False})["tpm"] == "off"


def test_error_view_from_the_log(tmp_path, monkeypatch):
    vm_id = "vm-err1"
    os.makedirs(os.path.dirname(vm_store.vm_file(vm_id, "x")), exist_ok=True)
    with open(vm_store.vm_file(vm_id, "qemu_last_error.log"), "w") as f:
        f.write("[2026-12-03] QEMU process exited abnormally with return code -9.\n")
    v = vm_view.error_view({"id": vm_id, "last_error": "QEMU process exited abnormally with return code -9."})
    assert v["text_key"] == "srv.vmx_err_exit" and v["params"] == {"code": "-9"} and len(v["log_tail"]) == 1
    other = vm_view.error_view({"id": "vm-none", "last_error": "something odd\nmore"})
    assert other["text_key"] == "srv.vmx_err_other" and other["params"]["text"] == "something odd"
    assert vm_view.error_view({"id": "vm-none"}) is None


def test_error_view_skips_the_logs_timestamp_header():
    """The start-failure log opens with "[date] QEMU start failure:"; the reason is the line after it."""
    logged = (
        "[2026-12-07 23:12:46] QEMU start failure:\n"
        "qemu-system-x86_64: -drive file=/mnt/vms/den/disk.qcow2: Could not open the disk\n"
        "second line"
    )
    v = vm_view.error_view({"id": "vm-none", "last_error": logged})
    assert v["text_key"] == "srv.vmx_err_other"
    assert v["params"]["text"] == "qemu-system-x86_64: -drive file=/mnt/vms/den/disk.qcow2: Could not open the disk"
    one = vm_view.error_view({"id": "vm-none", "last_error": "[2026-12-07 23:12:46] The machine has no disk"})
    assert one["params"]["text"] == "The machine has no disk"
    only_header = vm_view.error_view({"id": "vm-none", "last_error": "[2026-12-07 23:12:46] QEMU start failure:"})
    assert only_header["params"]["text"] == "QEMU start failure:"


def test_stats_from_the_process(tmp_path, monkeypatch):
    proc = tmp_path / "proc" / "4242"
    proc.mkdir(parents=True)
    (proc / "stat").write_text("4242 (qemu) S " + " ".join(["0"] * 10) + " 100 50 0 0")
    (proc / "status").write_text("Name: qemu\nVmRSS:  1048576 kB\n")
    monkeypatch.setattr(vm_stats, "PROC_ROOT", str(tmp_path / "proc"))
    monkeypatch.setitem(vm_store._RUNNING_QEMU_PROCS, "vm-s", {"pid": 4242, "started_at": 1.0})
    vm_stats.forget("vm-s")
    s = vm_stats.stats({"id": "vm-s", "vcpus": 2, "ram_gb": 2})
    assert s["ram_pct"] == 50.0 and s["cpu_pct"] == 0.0 and s["uptime_s"] > 0
    monkeypatch.setattr(vm_stats, "STATS_TTL", 0.0)
    (proc / "stat").write_text("4242 (qemu) S " + " ".join(["0"] * 10) + " 10100 50 0 0")
    assert vm_stats.stats({"id": "vm-s", "vcpus": 2, "ram_gb": 2})["cpu_pct"] > 0
    vm_stats.forget("vm-s")
    assert vm_stats.stats({"id": "vm-nothing"}) is None


def test_the_store_never_keeps_the_view(monkeypatch):
    vm_qemu._save_vms(
        [
            {
                "id": "vm-v",
                "name": "v",
                "state": "stopped",
                "autostart": {"on": True, "order": 1, "delay_s": 0},
                "network": {},
                "stats": {},
                "agent": {},
                "boot": {},
                "ip": "1.2.3.4",
                "last_error": {"text": "x"},
            }
        ]
    )
    from backend.fsutil import read_json

    stored = read_json(vm_store.VMS_CONFIG_FILE, [])[0]
    assert stored["autostart"] is True and stored["last_error"] == "x"
    assert not {"network", "stats", "agent", "boot", "ip"} & set(stored)


def test_autostart_plan_order():
    vms = [
        {"id": "a", "name": "b-late", "autostart": True, "autostart_order": 5},
        {"id": "b", "name": "a-first", "autostart": True, "autostart_order": 1},
        {"id": "c", "name": "off", "autostart": False},
        {"id": "d", "name": "again", "start_again": True},
    ]
    assert [v["id"] for v in vm_qemu.autostart_plan(vms)] == ["d", "b", "a"]


def test_memory_budget_follows_what_is_free(tmp_path, monkeypatch):
    arc = tmp_path / "arcstats"
    arc.write_text("name type data\nsize 4 6442450944\nc_min 4 1073741824\n")
    assert vm_host.arc_reclaimable_bytes(str(arc)) == 5 * 1024**3
    static = vm_host.calculate_vm_budget(32 * 1024**3, [])
    busy = vm_host.calculate_vm_budget(32 * 1024**3, [], available_bytes=8 * 1024**3)
    assert static["budget_basis"] == "static" and static["safe_headroom_gb"] == 28.8
    assert busy["budget_basis"] == "available" and busy["safe_headroom_gb"] == round(8 - 3.2, 2)
    roomy = vm_host.calculate_vm_budget(32 * 1024**3, [], available_bytes=32 * 1024**3)
    assert roomy["safe_headroom_gb"] == 28.8  # the old figure stays the most
    why = vm_host.start_refusal({"name": "big", "ram_gb": 6}, [], 32 * 1024**3, 10**12, 8 * 1024**3)
    assert "right now" in why


def test_real_available_ignores_a_total_from_another_machine(monkeypatch):
    monkeypatch.setattr(
        vm_host, "_meminfo_field", lambda name: {"MemAvailable": 4 * 1024**3, "MemTotal": 8 * 1024**3}[name]
    )
    assert vm_host.real_available_bytes([], 64 * 1024**3) is None
    monkeypatch.setattr(vm_host, "arc_reclaimable_bytes", lambda path="": 0)
    running = [{"id": "x", "state": "running", "ram_gb": 2}]
    got = vm_host.real_available_bytes(running, 8 * 1024**3, rss_of=lambda vm: 1024**3)
    assert got == 3 * 1024**3  # the untouched GB the running machine was given is not free


def test_list_light_and_networks_route(client, auth_headers, monkeypatch):
    vm_qemu._save_vms([{"id": "vm-l", "name": "light", "state": "stopped", "bridge": "nat", "vcpus": 1, "ram_gb": 1}])
    light = client.get("/api/vms?light=1", headers=auth_headers).json()
    assert light[0]["id"] == "vm-l" and light[0]["network"]["mode"] == "nat" and light[0]["stats"] is None
    assert "boot" not in light[0]
    full = client.get("/api/vms", headers=auth_headers).json()
    assert full[0]["autostart"] == {"on": False, "order": 0, "delay_s": 0} and full[0]["last_error"] is None
    monkeypatch.setattr(vm_net, "networks", lambda: [{"id": "nat", "kind": "nat"}, {"id": "br0", "kind": "home"}])
    assert client.get("/api/vms/networks", headers=auth_headers).json()[1] == {"id": "br0", "kind": "home"}


def test_listing_does_not_rewrite_the_store(client, auth_headers):
    vm_qemu._save_vms([{"id": "vm-w", "name": "w", "state": "stopped"}])
    before = os.stat(vm_store.VMS_CONFIG_FILE).st_mtime_ns
    client.get("/api/vms", headers=auth_headers)
    client.get("/api/vms?light=1", headers=auth_headers)
    assert os.stat(vm_store.VMS_CONFIG_FILE).st_mtime_ns == before
