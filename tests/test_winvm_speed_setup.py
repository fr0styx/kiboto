"""Windows machines: the speed settings (Hyper-V enlightenments, vm_hyperv) and Install Windows for me
(the autounattend.xml setup disc, vm_unattend)."""

import base64
import json
import logging
import os
import xml.etree.ElementTree as ET

import pytest

from backend.services import vm_cloudinit, vm_guest, vm_hyperv, vm_pending, vm_qemu, vm_store, vm_unattend
from tests.vmr_helpers import installer, rec

NS = {"u": "urn:schemas-microsoft-com:unattend"}
SECRET = "Pa55-word&<x>"  # a password with XML's own characters in it
SETUP = {"user": "sam", "password": SECRET, "language": "en-US", "region": "de-DE", "keyboard": "de-DE"}


# ---- the processor ----


def _cpu(argv):
    return argv[argv.index("-cpu") + 1]


@pytest.mark.parametrize("vendor_release", ["6.12.48+deb13-amd64", "6.1.0-ark-intel"])
def test_a_windows_machine_gets_the_whole_set(vendor_release):
    cpu = _cpu(vm_hyperv.cpu_args({"os_family": "windows", "windows_speed": True}, True, vendor_release))
    flags = cpu.split(",")
    assert flags[0] == "host"
    for f in ("hv-relaxed", "hv-vapic", "hv-spinlocks=0x1fff", "hv-vpindex", "hv-runtime", "hv-synic"):
        assert f in flags
    for f in ("hv-stimer", "hv-time", "hv-frequencies", "hv-tlbflush", "hv-ipi"):
        assert f in flags
    # nothing that only one maker's processors have, nothing that breaks a saved machine's load
    for never in ("hv-evmcs", "hv-passthrough", "hv-reenlightenment", "hv-vendor-id"):
        assert not any(f.startswith(never) for f in flags)


def test_the_flags_each_need_what_they_lean_on():
    flags = vm_hyperv.flags("6.12.0")
    # QEMU refuses stimer without synic and time, synic/tlbflush/ipi without vpindex
    for needs, need in (("hv-stimer", "hv-synic"), ("hv-stimer", "hv-time"), ("hv-synic", "hv-vpindex")):
        assert needs in flags and need in flags
    assert "hv-tlbflush" in flags and "hv-ipi" in flags and "hv-vpindex" in flags


def test_an_old_host_kernel_gets_only_what_its_kvm_has():
    assert vm_hyperv.flags("4.4.302+") == ["hv-relaxed", "hv-vapic", "hv-spinlocks=0x1fff", "hv-time"]
    assert vm_hyperv.flags("5.0.0") == vm_hyperv.flags("6.12.0")
    assert vm_hyperv.kernel_version("garbage") == (0, 0) and vm_hyperv.flags("garbage") == list(vm_hyperv.BASE)
    assert vm_hyperv.kernel_version() > (0, 0)  # this machine's own kernel reads


@pytest.mark.parametrize(
    "vm",
    [
        {"os_family": "linux", "windows_speed": True},  # only Windows
        {"os_family": "windows"},  # made before the setting: unchanged on upgrade
        {"os_family": "windows", "windows_speed": False},  # turned off
    ],
)
def test_other_machines_keep_plain_host(vm):
    assert vm_hyperv.cpu_args(vm, True, "6.12.0") == ["-enable-kvm", "-cpu", "host"]


def test_no_kvm_means_no_enlightenments():
    assert vm_hyperv.cpu_args({"os_family": "windows", "windows_speed": True}, False) == [
        "-accel",
        "tcg",
        "-cpu",
        "qemu64",
    ]


def test_new_machines_default_on_for_windows_only():
    assert vm_hyperv.default_for_new("windows", None) is True
    assert vm_hyperv.default_for_new("linux", None) is False
    assert vm_hyperv.default_for_new("windows", False) is False
    assert vm_hyperv.default_for_new("linux", True) is True


def _command(tmp_path, monkeypatch, has_kvm=True, **fields):
    from backend.services import vm_unit, vm_usb

    monkeypatch.setattr(vm_usb, "plugged", lambda *_a, **_kw: [])
    monkeypatch.setattr(vm_unit, "in_units", lambda *_a, **_kw: False)
    monkeypatch.setattr(vm_hyperv.os, "uname", lambda: os.uname_result(("Linux", "nas", "6.12.0", "#1", "x86_64")))
    disk = tmp_path / "disk.qcow2"
    disk.write_bytes(b"q")
    vm = {"id": "vm-win1", "name": "Den PC", "machine": "q35", "firmware": "seabios", **fields}
    return vm_qemu._build_qemu_cmd(
        qemu_bin="/usr/bin/qemu-system-x86_64",
        vm_id="vm-win1",
        vm_dir=str(tmp_path),
        target_vm=vm,
        ram_mb=4096,
        has_kvm=has_kvm,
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


def test_the_whole_command_carries_the_flags(tmp_path, monkeypatch):
    on = _command(tmp_path, monkeypatch, os_family="windows", windows_speed=True)
    assert _cpu(on).startswith("host,hv-relaxed,") and on.count("-cpu") == 1
    assert _cpu(_command(tmp_path, monkeypatch, os_family="windows")) == "host"
    assert _cpu(_command(tmp_path, monkeypatch, has_kvm=False, os_family="windows", windows_speed=True)) == "qemu64"


def test_a_speed_change_drops_a_waiting_memory_restore():
    from backend.api import vms as vms_api

    vm = rec("vm-w", "Den", os_family="windows")
    before = vms_api._hardware(vm)
    vm["windows_speed"] = True
    assert vms_api._hardware(vm) != before  # the processor the saved memory was taken with changed
    assert "windows_speed" in vm_pending.KEYS


def test_a_running_machine_lists_the_change_as_pending():
    vm = rec("vm-w", "Den", os_family="windows", state="running", windows_speed=False)
    vm["started_with"] = vm_pending.started_with(vm)
    vm["windows_speed"] = True
    assert vm_pending.changes(vm) == [{"key": "windows_speed", "was": False, "now": True}]
    old = rec("vm-o", "Old", os_family="windows", state="running")
    old["started_with"] = {k: v for k, v in vm_pending.started_with(old).items() if k != "windows_speed"}
    assert vm_pending.changes(old) == []  # started before the setting existed: nothing to say


# ---- the API: new machines on, old ones unchanged, the switch ----


@pytest.fixture
def roomy(monkeypatch):
    from backend.services import vm_host

    monkeypatch.setattr(vm_host, "_get_host_memory_bytes", lambda: 64 * 1024**3)
    monkeypatch.setattr(vm_host, "disk_free_bytes", lambda *a, **k: 2 * 1024**4)
    monkeypatch.setattr(vm_host, "real_available_bytes", lambda *a, **k: None)


def _windows_body(iso, name="Den PC", **extra):
    return {
        "name": name,
        "os_family": "windows",
        "firmware": "uefi",
        "secure_boot": True,
        "tpm_enabled": True,
        "iso_path": iso,
        "driver_iso_path": iso,
        "vcpus": 2,
        "ram_gb": 4,
        "disk_size_gb": 64,
        **extra,
    }


def test_new_windows_machines_get_speed_settings(client, auth_headers, roomy):
    iso = installer(client, auth_headers)
    win = client.post("/api/vms", json=_windows_body(iso), headers=auth_headers)
    assert win.status_code == 200, win.text
    assert win.json()["windows_speed"] is True and "unattend" not in win.json()
    lin = client.post("/api/vms", json={"name": "web", "os_family": "linux", "iso_path": iso}, headers=auth_headers)
    assert lin.json()["windows_speed"] is False
    off = client.post("/api/vms", json=_windows_body(iso, "Lab", windows_speed=False), headers=auth_headers)
    assert off.json()["windows_speed"] is False


def test_an_existing_machine_stays_off_until_turned_on(client, auth_headers):
    old = rec("vm-old1", "Old PC", os_family="windows", loadvm_next_start="kiboto-saved", secure_boot=False)
    vm_qemu._save_vms([{**old, "autostart_order": 0, "autostart_delay_s": 0, "clipboard_channel": False}])
    keep = client.put("/api/vms/vm-old1", json={"windows_speed": False}, headers=auth_headers)
    assert keep.status_code == 200, keep.text
    stored = vm_qemu._load_vms()[0]
    assert "windows_speed" not in stored and stored["loadvm_next_start"] == "kiboto-saved"
    on = client.put("/api/vms/vm-old1", json={"windows_speed": True}, headers=auth_headers)
    assert on.status_code == 200, on.text
    stored = vm_qemu._load_vms()[0]
    assert stored["windows_speed"] is True and not stored["loadvm_next_start"]


# ---- Install Windows for me: the answer file ----


def test_checked_refuses_what_would_break_the_file():
    for bad, key in (
        ({**SETUP, "user": "sam</Name><Group>Administrators"}, "srv.vmwin_user_bad"),
        ({**SETUP, "user": "Administrator"}, "srv.vmwin_user_bad"),
        ({**SETUP, "user": "sam."}, "srv.vmwin_user_bad"),
        ({**SETUP, "password": "short"}, "srv.vmwin_password"),
        ({**SETUP, "password": "eight\nchars"}, "srv.vmwin_password"),
        ({**SETUP, "language": "en-US<x/>"}, "srv.vmwin_locale_bad"),
        ({**SETUP, "keyboard": "de-DE&"}, "srv.vmwin_keyboard_bad"),
        ({**SETUP, "edition": "enterprise"}, "srv.vmwin_edition_bad"),
        ({**SETUP, "product_key": "not-a-key"}, "srv.vmwin_key_bad"),
    ):
        with pytest.raises(vm_unattend.SetupError) as e:
            vm_unattend.checked(bad)
        assert e.value.text_key == key, bad
    ok = vm_unattend.checked({"user": "Sam Lee", "password": SECRET, "keyboard": "0407:00000407"})
    assert ok["language"] == "en-US" and ok["region"] == "en-US" and ok["keyboard"] == "0407:00000407"
    assert ok["edition"] == "pro" and "product_key" not in ok


def _parse(xml):
    return ET.fromstring(xml.encode("utf-8"))


def _pass(root, name):
    return root.find(f"u:settings[@pass='{name}']", NS)


def test_values_are_escaped_into_the_xml():
    tricky = {
        **vm_unattend.checked(SETUP),
        "user": 'a&b<c>"d',
        "region": "x</UserLocale><Evil/>",
    }  # past checked(): the escape alone must hold
    root = _parse(vm_unattend.autounattend(tricky, "Den & <PC>"))
    oobe = _pass(root, "oobeSystem")
    assert oobe.find(".//u:LocalAccount/u:Name", NS).text == 'a&b<c>"d'
    assert oobe.find(".//u:UserLocale", NS).text == "x</UserLocale><Evil/>"
    assert root.find(".//u:Evil", NS) is None
    assert _pass(root, "specialize").find(".//u:ComputerName", NS).text == "Den----PC"


def test_the_drivers_come_from_the_virtio_win_layout():
    root = _parse(vm_unattend.autounattend(vm_unattend.checked(SETUP), "Den"))
    pe = _pass(root, "windowsPE")
    paths = [p.text for p in pe.findall(".//u:DriverPaths/u:PathAndCredentials/u:Path", NS)]
    for letter in "DEFGHI":
        assert f"{letter}:\\viostor\\w11\\amd64" in paths  # virtio-win: <driver>\<Windows>\<arch>
        assert f"{letter}:\\NetKVM\\w11\\amd64" in paths
    keys = [p.get("{http://schemas.microsoft.com/WMIConfig/2002/State}keyValue") for p in pe.iter() if p.get(
        "{http://schemas.microsoft.com/WMIConfig/2002/State}keyValue")]  # fmt: skip
    assert len(keys) == len(set(keys)) == len(paths)
    logon = [c.text for c in _pass(root, "oobeSystem").findall(".//u:FirstLogonCommands//u:CommandLine", NS)]
    assert "virtio-win-guest-tools.exe /install /quiet /norestart" in logon[0]
    assert "guest-agent\\qemu-ga-x86_64.msi /qn" in logon[1]
    # the disk wiped and laid out for UEFI; Windows on partition 3
    assert pe.find(".//u:InstallTo/u:PartitionID", NS).text == "3"
    assert [t.text for t in pe.findall(".//u:CreatePartition/u:Type", NS)] == ["EFI", "MSR", "Primary"]
    modify = pe.findall(".//u:ModifyPartition", NS)
    assert [(m.find("u:Order", NS).text, m.find("u:PartitionID", NS).text) for m in modify] == [("1", "1"), ("2", "3")]


def test_the_account_and_locale_screens():
    root = _parse(vm_unattend.autounattend(vm_unattend.checked(SETUP), "Den"))
    pe, oobe = _pass(root, "windowsPE"), _pass(root, "oobeSystem")
    assert pe.find(".//u:SetupUILanguage/u:UILanguage", NS).text == "en-US"
    assert oobe.find(".//u:InputLocale", NS).text == "de-DE" and oobe.find(".//u:SystemLocale", NS).text == "de-DE"
    assert oobe.find(".//u:HideOnlineAccountScreens", NS).text == "true"
    assert oobe.find(".//u:LocalAccount/u:Group", NS).text == "Administrators"
    assert oobe.find(".//u:AutoLogon/u:LogonCount", NS).text == "1"
    bypass = _pass(root, "specialize").find(".//u:RunSynchronousCommand/u:Path", NS).text
    assert "BypassNRO" in bypass


def test_the_password_is_hidden_the_windows_way_and_no_key_is_made_up():
    xml = vm_unattend.autounattend(vm_unattend.checked(SETUP), "Den")
    assert SECRET not in xml and "Pa55" not in xml
    root = _parse(xml)
    values = [v.text for v in root.findall(".//u:Password/u:Value", NS)]
    assert len(values) == 2 and all(base64.b64decode(v).decode("utf-16-le") == SECRET + "Password" for v in values)
    assert {p.text for p in root.findall(".//u:Password/u:PlainText", NS)} == {"false"}
    pe = _pass(root, "windowsPE")
    assert (pe.find(".//u:ProductKey/u:Key", NS).text or "") == ""  # generic install: Kiboto knows no key
    assert pe.find(".//u:MetaData/u:Value", NS).text == "Windows 11 Pro"
    keyed = _parse(
        vm_unattend.autounattend(vm_unattend.checked({**SETUP, "product_key": "abcde-12345-fghij-67890-klmno"}), "x")
    )
    assert _pass(keyed, "windowsPE").find(".//u:ProductKey/u:Key", NS).text == "ABCDE-12345-FGHIJ-67890-KLMNO"
    assert keyed.find(".//u:InstallFrom", NS) is None  # the key names its edition


def test_computer_names_windows_takes():
    assert vm_unattend.computer_name("Kids' gaming PC 2026") == "Kids--gaming-PC"
    assert vm_unattend.computer_name("12345") == "KIBOTO-PC" and vm_unattend.computer_name("!!!") == "KIBOTO-PC"


# ---- the disc and the API ----


def test_the_disc_holds_the_answer_file(tmp_path, monkeypatch):
    from backend.services import vm_tools

    monkeypatch.setattr(vm_tools, "iso_maker", lambda: [])
    monkeypatch.setattr(vm_store, "vm_file", lambda vm_id, name: str(tmp_path / vm_id / name))
    path = vm_unattend.write({"id": "vm-w1", "name": "Den"}, vm_unattend.checked(SETUP))
    with open(path, "rb") as f:
        image = f.read()
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    assert "autounattend.xml".encode("utf-16-be") in image  # its Joliet name, which Windows reads
    assert image[16 * 2048 + 40 : 16 * 2048 + 47] == b"KBSETUP" and b"<unattend" in image
    ran = []
    monkeypatch.setattr(vm_tools, "iso_maker", lambda: ["/usr/bin/genisoimage"])

    def run(argv, timeout):
        ran.append(argv)
        open(argv[argv.index("-output") + 1], "wb").close()

    vm_cloudinit.write_seed(str(tmp_path / "s.iso"), {"autounattend.xml": b"x"}, run=run, label="KBSETUP")
    assert ran[0][ran[0].index("-volid") + 1] == "KBSETUP"


def test_the_setup_drive_stays_when_the_disc_goes(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_unattend, "seed_path", lambda vm_id: str(tmp_path / "unattend.iso"))
    monkeypatch.setattr(vm_store, "_vm_iso_roots", lambda: [str(tmp_path)])
    vm = {"unattend": True}
    assert vm_unattend.disc_args("vm-w1", {}, ",bus=ide.3") == []
    (tmp_path / "unattend.iso").write_bytes(b"x")
    with_disc = vm_unattend.disc_args("vm-w1", vm, ",bus=ide.3")
    assert (
        with_disc[1].startswith(f"file={tmp_path}/unattend.iso,") and with_disc[3] == "ide-cd,drive=setupcd,bus=ide.3"
    )
    assert vm_unattend.setup_done("vm-w1") is True and vm_unattend.setup_done("vm-w1") is False
    empty = vm_unattend.disc_args("vm-w1", vm, ",bus=ide.3")
    assert empty[1] == "media=cdrom,readonly=on,if=none,id=setupcd" and empty[3] == with_disc[3]


def test_the_setup_drive_has_its_own_place(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_unattend, "seed_path", lambda vm_id: str(tmp_path / "unattend.iso"))
    extra = tmp_path / "data.qcow2"
    extra.write_bytes(b"q")
    monkeypatch.setattr(vm_store, "_vm_disk_roots", lambda: [str(tmp_path)])
    monkeypatch.setattr(vm_store, "reads_other_file", lambda *a, **k: False)
    argv = _command(
        tmp_path, monkeypatch, os_family="windows", unattend=True, disk_bus="sata",
        secondary_disks=[{"path": str(extra), "bus": "sata", "format": "qcow2"}],
    )  # fmt: skip
    assert "ide-cd,drive=setupcd,bus=ide.3" in argv
    extra_dev = next(a for a in argv if a.startswith("ide-hd,drive=sdisk0"))
    assert not extra_dev.endswith("bus=ide.3")  # never on the setup drive's port


def test_the_agent_answering_takes_the_disc_out(tmp_path, monkeypatch):
    monkeypatch.setattr(vm_unattend, "seed_path", lambda vm_id: str(tmp_path / f"{vm_id}.iso"))
    monkeypatch.setattr(vm_guest, "_AGENT_CACHE", {})
    seed = tmp_path / "vm-w2.iso"
    seed.write_bytes(b"x")
    vm_guest._ask_agent("vm-w2", lambda *a: {"error": "no agent"})
    assert seed.exists()  # Setup still running
    vm_guest._ask_agent("vm-w2", lambda *a: {"return": {"version": "9.2", "supported_commands": []}})
    assert not seed.exists()


def test_create_with_install_windows_for_me(client, auth_headers, roomy, caplog):
    iso = installer(client, auth_headers)
    caplog.set_level(logging.DEBUG)
    logging.getLogger("Kiboto").addHandler(caplog.handler)
    try:
        res = client.post("/api/vms", json=_windows_body(iso, windows_setup=SETUP), headers=auth_headers)
    finally:
        logging.getLogger("Kiboto").removeHandler(caplog.handler)
    assert res.status_code == 200, res.text
    vm = res.json()
    assert vm["unattend"] is True and vm["windows_setup_user"] == "sam" and vm["windows_speed"] is True
    seed = vm_unattend.seed_path(vm["id"])
    assert os.path.exists(seed) and oct(os.stat(seed).st_mode & 0o777) == "0o600"
    # the password is on the disc (hidden) and nowhere else: not logged, not kept, not answered
    stored = json.dumps(vm_qemu._load_vms())
    for text in (caplog.text, res.text, stored):
        assert SECRET not in text and "Pa55" not in text
    from backend.state import Z_STATE

    assert not any("Pa55" in json.dumps(e) for e in Z_STATE.event_log)


def test_install_windows_for_me_refusals(client, auth_headers, roomy):
    iso = installer(client, auth_headers)
    bad = client.post(
        "/api/vms", json=_windows_body(iso, windows_setup={**SETUP, "user": "root<x>"}), headers=auth_headers
    )
    assert bad.status_code == 400 and bad.json()["text"]["msg_key"] == "srv.vmwin_user_bad"
    assert SECRET not in bad.text
    no_drivers = _windows_body(iso, "Den 2", windows_setup=SETUP, driver_iso_path=None)
    res = client.post("/api/vms", json=no_drivers, headers=auth_headers)
    assert res.status_code == 400 and res.json()["text"]["msg_key"] == "srv.vmwin_needs_drivers"
    bios = _windows_body(iso, "Den 3", windows_setup=SETUP, firmware="seabios")
    res = client.post("/api/vms", json=bios, headers=auth_headers)
    assert res.status_code == 400 and res.json()["text"]["msg_key"] == "srv.vmwin_needs_uefi"
    assert not [v for v in vm_qemu._load_vms() if v["name"].startswith("Den")]
