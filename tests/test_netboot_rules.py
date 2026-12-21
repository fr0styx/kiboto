"""pxe-1 (ADR 0032): the checked values and the texts the network starter reads. Proxy-DHCP only,
answers only readied PCs, every menu starts from the PC's own disk by itself."""

import ipaddress
import os
import shutil

import pytest

from backend.services import firewall
from backend.services import netboot_rules as rules

NET = ipaddress.IPv4Network("192.0.2.0/24")
HTTP = ("192.0.2.10", 8082)


@pytest.mark.parametrize(
    "raw,want",
    [
        ("3C:7C:3F:12:34:56", "3c:7c:3f:12:34:56"),
        ("3c-7c-3f-12-34-56", "3c:7c:3f:12:34:56"),
        ("3c7c3f123456", "3c:7c:3f:12:34:56"),
        (" 52:54:00:00:00:01 ", "52:54:00:00:00:01"),
    ],
)
def test_a_network_card_address_is_written_one_way(raw, want):
    assert rules.mac(raw) == want
    assert rules.hyphens(raw) == want.replace(":", "-")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        None,
        "01:00:5e:00:00:01",  # a group (multicast) address
        "ff:ff:ff:ff:ff:ff",
        "00:00:00:00:00:00",
        "3c:7c:3f:12:34",
        "3c:7c-3f:12:34:56",  # mixed separators
        "3c:7c:3f:12:34:5g",
        "3c:7c:3f:12:34:56\nx",
        "3c:7c:3f:12:34:56,set:sb",
    ],
)
def test_anything_else_is_refused(raw):
    with pytest.raises(rules.Refused):
        rules.mac(raw)


def test_only_a_home_port_is_a_port():
    assert rules.interface("enp3s0", firewall.NOT_LAN) == "enp3s0"
    assert rules.interface("br0", firewall.NOT_LAN) == "br0"  # the machines' bridge is a home port
    for bad in ("docker0", "br-1a2b", "tailscale0", "wg0", "vnet3", "tap1", "lo", "a" * 16, "en p3", "-x", ""):
        with pytest.raises(rules.Refused):
            rules.interface(bad, firewall.NOT_LAN)


def test_the_home_network_is_ipv4_from_16_to_30():
    assert str(rules.network("192.168.1.0/24")) == "192.168.1.0/24"
    for bad in ("10.0.0.0/8", "192.168.1.0/31", "192.168.1.5/24", "fd00::/64", "nonsense", ""):
        with pytest.raises(rules.Refused):
            rules.network(bad)


def test_the_box_address_is_in_the_home_network():
    assert rules.http_address("192.0.2.10:8082", NET) == HTTP
    for bad in ("198.51.100.1:8082", "192.0.2.0:8082", "192.0.2.255:8082", "192.0.2.10:0", "192.0.2.10:65536"):
        with pytest.raises(rules.Refused):
            rules.http_address(bad, NET)
    for bad in ("192.0.2.10:08082", "192.0.2.10", "host:80", "192.0.2.10:80 x"):
        with pytest.raises(rules.Refused):
            rules.http_address(bad, NET)


def test_at_most_four_pcs_each_once():
    ok = [{"mac": f"52:54:00:00:00:0{i}", "sb": i % 2 == 0} for i in range(1, 5)]
    assert rules.machines(ok)[0] == ("52:54:00:00:00:01", False)
    with pytest.raises(rules.Refused):
        rules.machines([*ok, {"mac": "52:54:00:00:00:09", "sb": True}])
    with pytest.raises(rules.Refused):
        rules.machines([ok[0], {"mac": "52-54-00-00-00-01", "sb": True}])
    for bad in ([{"mac": "52:54:00:00:00:01"}], [{"mac": "52:54:00:00:00:01", "sb": 1}], ["x"], "nope"):
        with pytest.raises(rules.Refused):
            rules.machines(bad)


def test_dnsmasq_answers_in_proxy_mode_only_and_only_readied_pcs():
    text = rules.dnsmasq_conf("enp3s0", NET, HTTP, "/run/kiboto-netboot", "/var/lib/kiboto/netboot/tftp")
    lines = text.splitlines()
    ranges = [ln for ln in lines if ln.startswith("dhcp-range")]
    assert ranges == ["dhcp-range=192.0.2.0,proxy,255.255.255.0"]  # never addresses
    for line in (
        "port=0",
        "interface=enp3s0",
        "bind-interfaces",
        "dhcp-ignore=tag:!known",
        "dhcp-hostsfile=/run/kiboto-netboot/armed",
        "tftp-secure",
        "tftp-max=8",
    ):
        assert line in lines
    assert not any(ln.startswith(("dhcp-option", "dhcp-host=", "dhcp-boot", "address=", "server=")) for ln in lines)
    first = "http://192.0.2.10:8082/api/netboot/pc/boot.ipxe"
    assert f'pxe-service=tag:bios,tag:ipxe,x86PC,"Kiboto",{first}' in lines
    assert 'pxe-service=tag:efi64,tag:sb,X86-64_EFI,"Kiboto",debian-installer/amd64/bootnetx64.efi' in lines
    # iPXE asks again as iPXE and gets the script, not iPXE again: no loop
    assert 'pxe-service=tag:bios,tag:!ipxe,x86PC,"Kiboto",undionly.kpxe' in lines
    with pytest.raises(rules.Refused):
        rules.dnsmasq_conf("enp3s0", NET, HTTP, "/run/x\nport=53", "/t")


def test_the_readied_list():
    assert rules.hosts_file([("52:54:00:00:00:01", True), ("52:54:00:00:00:02", False)]) == (
        "52:54:00:00:00:01,set:sb\n52:54:00:00:00:02,set:nosb\n"
    )
    with pytest.raises(rules.Refused):
        rules.hosts_file([("52:54:00:00:00:01\ndhcp-range=x", True)])


def test_every_menu_starts_from_the_pc_own_disk_by_itself():
    ipxe = rules.ipxe_menu("http://192.0.2.10:8082/api/netboot/pc/t/TOK/f", "Install Kiboto OS", rules.KIBOTO_OS_ARGS)
    assert "item disk Start from this PC's own disk" in ipxe
    assert "choose --default disk --timeout 30000 target" in ipxe
    assert ipxe.index("item disk") < ipxe.index("item go")
    assert "kernel http://192.0.2.10:8082/api/netboot/pc/t/TOK/f/linux auto=true" in ipxe
    grub = rules.grub_menu(HTTP, "/api/netboot/pc/t/TOK/f", "Install Kiboto OS", rules.KIBOTO_OS_ARGS)
    entries = [ln for ln in grub.splitlines() if ln.startswith("menuentry")]
    assert entries[0] == 'menuentry "Start from this PC\'s own disk" {' and "set default=0" in grub
    assert "set timeout=30" in grub
    assert "(http,192.0.2.10,8082)/api/netboot/pc/t/TOK/f/kiboto.cpio.gz" in grub
    older = rules.grub_menu(HTTP, "/p", "Install Kiboto OS", "", ":")
    assert "linux (http,192.0.2.10:8082)/p/linux" in older
    with pytest.raises(rules.Refused):
        rules.grub_device(HTTP, ";")
    assert '"$' not in rules.grub_menu(HTTP, "/p", 'x" ; reboot ; "$(y)', "")  # no words reach GRUB's syntax


def test_the_first_scripts():
    assert rules.ipxe_first(HTTP) == (
        "#!ipxe\nchain --autofree http://192.0.2.10:8082/api/netboot/pc/m/${netX/mac:hexhyp}/boot.ipxe || exit 0\n"
    )
    stub = rules.grub_stub(HTTP)
    lines = stub.splitlines()
    # pxefix-1: the colon form only (Debian's GRUB 2.12 opens no connection for the comma form)
    assert lines[1:] == [
        "configfile (http,192.0.2.10:8082)/api/netboot/pc/m/${net_default_mac}/grub-colon.cfg",
        "exit",
    ]
    assert stub.rstrip().endswith("exit")


def test_tokens():
    import secrets

    t = secrets.token_urlsafe(32)
    assert rules.token(t) == t
    for bad in ("", "short", t + "x", t[:-1] + "/"):
        with pytest.raises(rules.Refused):
            rules.token(bad)


def test_the_firewall_block():
    lines = rules.firewall_lines("enp3s0")
    assert lines[0].startswith('    iifname "enp3s0" udp sport 68 udp dport { 67, 4011 } accept')
    assert "drop" in lines[1] and "tailscale" in lines[1]
    with pytest.raises(rules.Refused):
        rules.firewall_lines('enp3s0" accept #')


def test_the_mark_counts_only_as_roots_own_file(tmp_path, monkeypatch):
    assert rules.interface_on(str(tmp_path)) == ""
    mark = tmp_path / rules.MARK
    mark.write_text("enp3s0\n")
    os.chmod(mark, 0o644)
    real = os.lstat

    def as_root(path, *a, **k):
        st = real(path, *a, **k)
        return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, 0, 0, *st[6:10]))

    if os.geteuid() != 0:
        assert rules.interface_on(str(tmp_path)) == ""  # not root's own file
    monkeypatch.setattr(rules.os, "lstat", as_root)
    assert rules.interface_on(str(tmp_path)) == "enp3s0"
    os.chmod(mark, 0o666)
    assert rules.interface_on(str(tmp_path)) == ""  # others may change it
    os.chmod(mark, 0o644)
    mark.write_text("docker0; drop\n")
    assert rules.interface_on(str(tmp_path)) == ""


@pytest.mark.skipif(not (shutil.which("dnsmasq") or os.path.exists("/usr/sbin/dnsmasq")), reason="dnsmasq not here")
def test_dnsmasq_itself_reads_the_settings(tmp_path):
    """Where dnsmasq is installed (Kiboto OS's test machines, the NAS's test image), its own check of
    the settings file Kiboto writes."""
    import subprocess

    (tmp_path / "tftp").mkdir()
    (tmp_path / rules.ARMED).write_text(rules.hosts_file([("52:54:00:12:34:56", True)]))
    conf = tmp_path / rules.CONF
    conf.write_text(rules.dnsmasq_conf("lo", NET, HTTP, str(tmp_path), str(tmp_path / "tftp")))
    exe = shutil.which("dnsmasq") or "/usr/sbin/dnsmasq"
    done = subprocess.run([exe, "--test", f"--conf-file={conf}"], capture_output=True, text=True, timeout=20)
    assert done.returncode == 0, done.stderr
    assert "syntax check OK" in (done.stdout + done.stderr)
