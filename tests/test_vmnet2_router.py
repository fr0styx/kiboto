"""vmnet-2: the router and firewall one-click (OPNsense from the catalog, or pfSense from the
person's own disc): two networks, first in the start order, and the page's create request."""

import pytest

from backend.services import vm_catalog, vm_host, vm_nics, vm_presets, vm_qemu

OPN = {"name": "OPNsense-26.7-dvd-amd64.iso", "path": "/isos/OPNsense-26.7-dvd-amd64.iso"}
PF = {"name": "netgate-installer-amd64.iso", "path": "/isos/netgate-installer-amd64.iso"}


@pytest.fixture
def opnsense_found(monkeypatch):
    """The catalog's OPNsense entry finds its unpacked installer among the files."""
    asked = []

    def find_local(catalog_id, files):
        asked.append(catalog_id)
        return next((f["path"] for f in files if f["name"].startswith("OPNsense")), None)

    monkeypatch.setattr(vm_catalog, "find_local", find_local)
    return asked


def two_nets(**extra):
    out = {"bridge": "br0", "mac": "52:54:00:aa:bb:01", **extra}
    vm_nics.apply(out, [{"bridge": "br0"}, {"bridge": "br0", "vlan": 10}])
    return out


def test_router_recipe_takes_opnsense_and_starts_first(opnsense_found):
    out = vm_presets.apply("router", two_nets(vcpus=1, ram_gb=1, disk_size_gb=8), set(), [OPN], [])
    assert opnsense_found == ["opnsense"]  # the catalog's entry, not a file name of its own
    assert out["iso_path"] == OPN["path"] and out["boot_order"] == "iso"
    assert (out["os_family"], out["firmware"], out["disk_bus"], out["video_adapter"]) == (
        "bsd",
        "seabios",
        "virtio",
        "vga",
    )
    assert (out["vcpus"], out["ram_gb"], out["disk_size_gb"]) == (2, 4.0, 20)  # the minimums
    assert out["autostart"] is True and out["autostart_order"] == 0 and out["autostart_delay_s"] == 0
    assert out["starts_first"] is True and out["preset"] == "router"


def test_router_finds_the_catalogs_opnsense_once_unpacked():
    """The catalog's own entry (vm_catalog "opnsense", a .iso.bz2 unpacked on download)."""
    assert vm_catalog.entry("opnsense")["unpack"] == "bz2"
    out = vm_presets.apply("router", two_nets(), set(), [PF, OPN], [])
    assert out["iso_path"] == OPN["path"]
    with pytest.raises(vm_presets.PresetError):
        vm_presets.apply("router", two_nets(), set(), [{"name": "OPNsense-26.7-dvd-amd64.iso.bz2", "path": "/x"}], [])


def test_router_keeps_a_disc_the_person_chose_pfsense(opnsense_found):
    out = vm_presets.apply("router", two_nets(iso_path=PF["path"]), {"iso_path"}, [OPN, PF], [])
    assert out["iso_path"] == PF["path"] and opnsense_found == []


def test_router_keeps_what_the_page_sent():
    sent = {"iso_path", "autostart", "vcpus"}
    out = vm_presets.apply("router", two_nets(iso_path=PF["path"], autostart=False, vcpus=4), sent, [], [])
    assert out["autostart"] is False and out["vcpus"] == 4 and out["starts_first"] is True


def test_router_without_its_installer_says_download_opnsense(opnsense_found):
    with pytest.raises(vm_presets.PresetError) as e:
        vm_presets.apply("router", two_nets(), set(), [PF], [])
    assert e.value.text_key == "srv.vmx_preset_no_image" and e.value.params == {"name": "OPNsense"}


def test_router_needs_two_networks(opnsense_found):
    with pytest.raises(vm_presets.PresetError) as e:
        vm_presets.apply("router", {"bridge": "br0"}, set(), [OPN], [])
    assert e.value.text_key == "srv.vmx_preset_router_two"
    # one adapter and a network card of its own for the WAN is two networks
    card = {"bridge": "br0", "pci_passthrough": [{"slot": "0000:03:00.0", "name": ""}]}
    assert vm_presets.apply("router", card, set(), [OPN], [])["starts_first"] is True
    junk = {"bridge": "br0", "pci_passthrough": [{"name": "no slot"}, "x"]}
    with pytest.raises(vm_presets.PresetError):
        vm_presets.apply("router", junk, set(), [OPN], [])


def test_the_router_starts_before_every_other_machine():
    vms = [
        {"id": "vm-a", "name": "Apps", "autostart": True, "autostart_order": 0},
        {"id": "vm-b", "name": "Backup", "autostart": True, "autostart_order": 1},
        {"id": "vm-r", "name": "Wall", "autostart": True, "autostart_order": 5, "starts_first": True},
        {"id": "vm-off", "name": "Off", "autostart": False, "starts_first": True},
    ]
    assert [v["id"] for v in vm_qemu.autostart_plan(vms)] == ["vm-r", "vm-a", "vm-b"]
    # the shared start order of apps and machines (ADR 0012) still takes the ones it starts
    assert [v["id"] for v in vm_qemu.autostart_plan(vms, skip={"vm-r"})] == ["vm-a", "vm-b"]


def _roomy(monkeypatch):
    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda vms, total, rss_of=None: None)


def test_create_a_router_from_the_page(client, auth_headers, monkeypatch, opnsense_found):
    _roomy(monkeypatch)
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [OPN])
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [])
    body = {
        "name": "Wall",
        "preset": "router",
        "os_family": "bsd",
        "bridge": "br0",
        "adapters": [{"bridge": "br0"}, {"bridge": "br0", "vlan": 20, "model": "virtio"}],
    }
    res = client.post("/api/vms", json=body, headers=auth_headers)
    assert res.status_code in (200, 201), res.text
    vm = next(v for v in vm_qemu._load_vms() if v["name"] == "Wall")
    assert vm["starts_first"] is True and vm["iso_path"] == OPN["path"]
    nics = vm_nics.adapters(vm)
    assert [(n["bridge"], n["vlan"]) for n in nics] == [("br0", None), ("br0", 20)]
    assert len({n["mac"] for n in nics}) == 2


def test_create_refuses_a_bad_adapter(client, auth_headers, monkeypatch, opnsense_found):
    _roomy(monkeypatch)
    monkeypatch.setattr(vm_host, "scan_isos", lambda *a, **k: [OPN])
    monkeypatch.setattr(vm_host, "scan_disk_images", lambda *a, **k: [])
    body = {"name": "Wall", "preset": "router", "adapters": [{"bridge": "br0"}, {"bridge": "nat", "vlan": 20}]}
    assert client.post("/api/vms", json=body, headers=auth_headers).status_code == 400
    one = {"name": "Wall", "preset": "router", "adapters": [{"bridge": "br0"}]}
    res = client.post("/api/vms", json=one, headers=auth_headers)
    assert res.status_code == 409 and res.json()["text"]["msg_key"] == "srv.vmx_preset_router_two"
    assert not any(v["name"] == "Wall" for v in vm_qemu._load_vms())


def test_light_machines_start_after_the_router_is_up(monkeypatch):
    """At the NAS's start: the router ("starts first") and its QEMU up, then light machines, then the
    other machines."""
    from backend import main
    from backend.api import vms as vms_api
    from backend.services import lxc_machines, start_order, vm_backup, vm_backup_test, vm_household, vm_leftovers

    order = []
    for mod, fn in ((vm_backup_test, "put_back_interrupted"), (vm_backup, "sweep_interrupted")):
        monkeypatch.setattr(mod, fn, lambda: None)
    monkeypatch.setattr(vm_leftovers, "sweep_interrupted", lambda: None)
    monkeypatch.setattr(vm_qemu, "adopt_running", lambda: None)
    monkeypatch.setattr("time.sleep", lambda s: None)
    monkeypatch.setattr(start_order, "vm_ids", lambda: set())
    monkeypatch.setattr(vm_household, "start_none", lambda: False)
    monkeypatch.setattr(
        vms_api,
        "_load_vms",
        lambda: [
            {"id": "vm-a", "name": "Apps", "autostart": True},
            {"id": "vm-r", "name": "Wall", "autostart": True, "starts_first": True},
        ],
    )
    monkeypatch.setattr(main, "_autostart_one", lambda vm, vms: order.append(("start", vm["id"])))
    monkeypatch.setattr(vm_qemu, "wait_until_up", lambda vm_id: order.append(("up", vm_id)) or False)
    monkeypatch.setattr(lxc_machines, "autostart", lambda: order.append(("light", "")))
    main.autostart_vms()
    assert order == [("start", "vm-r"), ("up", "vm-r"), ("light", ""), ("start", "vm-a")]


def test_waiting_for_a_routers_qemu_ends_when_it_answers_or_is_gone(monkeypatch):
    answers = iter([{"error": "QMP connect failed"}, {"return": {"status": "running"}}])
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: True)
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, cmd: next(answers))
    monkeypatch.setattr(vm_qemu.time, "sleep", lambda s: None)
    assert vm_qemu.wait_until_up("vm-r") is True
    monkeypatch.setattr(vm_qemu, "_qmp_command", lambda vm_id, cmd: {"error": "QMP connect failed"})
    assert vm_qemu.wait_until_up("vm-r", secs=0) is False  # it never answered: the rest start anyway
    monkeypatch.setattr(vm_qemu, "_is_qemu_process_alive", lambda vm_id: False)
    assert vm_qemu.wait_until_up("vm-r") is False  # it did not start: no waiting
