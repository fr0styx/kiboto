"""pxe-1 (ADR 0032): the root side (host door ops netboot.apply, netboot.status, packages.netboot),
Debian's chain of checks for the netboot files, Kiboto's extra initrd and the firewall block that
exists only while the network starter runs. Commands go to a recorder; nothing real is started."""

import gzip
import hashlib
import io
import os

import pytest

from backend.services import firewall, host_door, netboot_debian, netboot_host, netboot_initrd
from backend.services import netboot_rules as rules

PORTS = [{"interface": "enp3s0", "address": "192.0.2.10", "network": "192.0.2.0/24"}]
ARGS = {
    "interface": "enp3s0",
    "network": "192.0.2.0/24",
    "http": "192.0.2.10:8082",
    "machines": [{"mac": "52:54:00:12:34:56", "sb": True}],
    "look": False,
}


class Run:
    """Commands as asked; answers by the command's first words."""

    def __init__(self):
        self.calls, self.answers = [], []

    def answer(self, prefix, rc=0, out=""):
        self.answers.append((prefix, rc, out))

    def __call__(self, cmd, timeout=60):
        self.calls.append(list(cmd))
        for prefix, rc, out in reversed(self.answers):
            if cmd[: len(prefix)] == prefix:
                return rc, out
        return 0, ""

    def named(self, *words):
        return [c for c in self.calls if c[: len(words)] == list(words)]


@pytest.fixture
def host(tmp_path, monkeypatch):
    run = Run()
    run.answer(["systemctl", "is-active"], rc=3)
    run.answer(["systemctl", "show", "--property=ActiveState"], out="active\n")
    monkeypatch.setattr(netboot_host, "_settle", lambda secs: None)
    dnsmasq = tmp_path / "dnsmasq"
    dnsmasq.write_text("")
    monkeypatch.setattr(netboot_host, "DNSMASQ", str(dnsmasq))
    tftp = tmp_path / "data" / "netboot" / "tftp"
    tftp.mkdir(parents=True)
    monkeypatch.setattr(netboot_host, "tftp_dir", lambda data_dir="": str(tftp))
    fw = []
    monkeypatch.setattr(netboot_host, "_firewall", lambda: fw.append(1))
    return {"run": run, "dir": tmp_path / "run", "tftp": str(tftp), "fw": fw}


def _apply(host, **kw):
    return netboot_host.apply_here(**{**ARGS, **kw}, do=host["run"], run_dir=str(host["dir"]), ports=PORTS)


def test_apply_writes_the_settings_and_starts_the_unit(host):
    got = _apply(host)
    assert got == {"running": True, "armed": ["52:54:00:12:34:56"], "look": False}
    conf = (host["dir"] / rules.CONF).read_text()
    assert "dhcp-range=192.0.2.0,proxy,255.255.255.0" in conf and f"tftp-root={host['tftp']}" in conf
    assert (host["dir"] / rules.ARMED).read_text() == "52:54:00:12:34:56,set:sb\n"
    assert (host["dir"] / rules.MARK).read_text() == "enp3s0"
    (start,) = host["run"].named("systemd-run")
    assert start[:3] == ["systemd-run", "--unit", "kiboto-netboot"]
    assert "--property=RuntimeMaxSec=7200" in start and "--property=NoNewPrivileges=yes" in start
    assert "--user=kiboto" in start and f"--conf-file={host['dir']}/{rules.CONF}" in start
    assert host["fw"] == [1]


def test_a_new_pc_on_the_same_port_is_a_reload_not_a_restart(host):
    _apply(host)
    host["run"].answer(["systemctl", "is-active"], rc=0)
    host["run"].calls.clear()
    _apply(host, machines=[*ARGS["machines"], {"mac": "52:54:00:00:00:02", "sb": False}])
    assert host["run"].named("systemctl", "kill", "--signal=HUP") and not host["run"].named("systemd-run")
    assert "52:54:00:00:00:02,set:nosb" in (host["dir"] / rules.ARMED).read_text()


def test_none_readied_and_nobody_looking_stops_it_and_removes_the_mark(host):
    _apply(host)
    assert _apply(host, machines=[]) == {"running": False}
    assert host["run"].named("systemctl", "stop", "kiboto-netboot")
    assert not (host["dir"] / rules.MARK).exists() and not (host["dir"] / rules.CONF).exists()


def test_looking_runs_it_answering_none(host):
    got = _apply(host, machines=[], look=True)
    assert got["running"] and got["armed"] == [] and (host["dir"] / rules.ARMED).read_text() == ""


def test_a_failed_start_says_so_and_leaves_nothing(host):
    host["run"].answer(["systemd-run"], rc=1, out="Failed to bind DHCP server socket: Address in use")
    with pytest.raises(RuntimeError, match="did not start"):
        _apply(host)
    assert not (host["dir"] / rules.MARK).exists()


def test_a_unit_that_stops_right_after_starting_is_a_failure_not_armed(host):
    """pxefix-1: dnsmasq stopped a moment after systemd-run returned (its lease file on a read-only
    file system); the PC was shown as readied while nothing answered."""
    host["run"].answer(["systemctl", "show", "--property=ActiveState"], out="failed\n")
    host["run"].answer(["journalctl"], out="dnsmasq: cannot open or create lease file: Read-only file system")
    with pytest.raises(RuntimeError, match="stopped right after it started"):
        _apply(host)
    assert host["run"].named("systemctl", "stop", "kiboto-netboot") and not (host["dir"] / rules.MARK).exists()
    assert host["fw"] == [1]  # the firewall loaded again, without the starter's ports


def test_the_service_keeps_no_lease_file(host):
    """pxefix-1: proxy-DHCP leases nothing; a lease file under /var/lib/misc is refused by the unit."""
    _apply(host)
    lines = (host["dir"] / rules.CONF).read_text().splitlines()
    assert "leasefile-ro" in lines and not any(line.startswith("dhcp-leasefile") for line in lines)


def test_lxc_bridges_are_not_home_ports():
    """pxefix-1: the light machines' bridge (lxcbr0) was offered as a home port."""
    addresses = {"lxcbr0": ("10.0.3.1", 24), "enp3s0": ("192.0.2.10", 24)}
    got = netboot_host.home_ports(["lxcbr0", "enp3s0"], addresses.get)
    assert [p["interface"] for p in got] == ["enp3s0"]
    with pytest.raises(ValueError):
        rules.interface("lxcbr0", firewall.NOT_LAN)


@pytest.mark.parametrize(
    "bad",
    [
        {"interface": "docker0"},
        {"interface": "enp4s0"},  # not a port of this box
        {"network": "198.51.100.0/24"},  # not the port's network
        {"http": "192.0.2.11:8082"},  # not the port's own address
        {"http": "192.0.2.10:8082\nport=53"},
        {"machines": [{"mac": "52:54:00:12:34:56\ndhcp-range=x", "sb": True}]},
        {"machines": [{"mac": f"52:54:00:00:00:0{i}", "sb": True} for i in range(5)]},
    ],
)
def test_every_argument_is_checked_again_here(host, bad):
    with pytest.raises(ValueError):
        _apply(host, **bad)
    assert host["run"].calls == [] and not host["dir"].exists()


def test_it_needs_its_programs_and_folder(host, monkeypatch):
    monkeypatch.setattr(netboot_host, "DNSMASQ", "/nonexistent/dnsmasq")
    with pytest.raises(ValueError, match="not installed"):
        _apply(host)


def test_home_ports():
    addresses = {"enp3s0": ("192.0.2.10", 24), "br0": ("198.51.100.1", 24), "eth1": ("203.0.113.5", 8), "eth2": None}
    got = netboot_host.home_ports(["lo", "docker0", "enp3s0", "br0", "eth1", "eth2", "tailscale0"], addresses.get)
    assert got == [
        {"interface": "enp3s0", "address": "192.0.2.10", "network": "192.0.2.0/24"},
        {"interface": "br0", "address": "198.51.100.1", "network": "198.51.100.0/24"},
    ]


LOG = """\
1797799999.0 kb dnsmasq[42]: Dec 21 04:44:53 dnsmasq-dhcp[42]: 99 vendor class: PXEClient:Arch:00000:UNDI:002001
1797799999.1 kb dnsmasq[42]: Dec 21 04:44:53 dnsmasq-dhcp[42]: 99 PXE(enp3s0) 52:54:00:00:00:09 proxy-ignored
1797799999.2 kb dnsmasq[42]: Dec 21 04:44:57 dnsmasq-dhcp[42]: 0 vendor class: PXEClient
1797799999.3 kb dnsmasq[42]: Dec 21 04:44:57 dnsmasq-dhcp[42]: 0 PXE(enp3s0) 192.0.2.100 52:54:00:00:00:08 http://x
1797800000.1 kb dnsmasq-dhcp[42]: 1234 available DHCP subnet: 192.0.2.0/255.255.255.0
1797800000.2 kb dnsmasq-dhcp[42]: 1234 vendor class: PXEClient:Arch:00007:UNDI:003016
1797800000.3 kb dnsmasq-dhcp[42]: 1234 PXE(enp3s0) 52:54:00:aa:bb:cc ignored
1797800001.0 kb dnsmasq-dhcp[42]: 1235 vendor class: PXEClient:Arch:00000:UNDI:002001
1797800001.1 kb dnsmasq-dhcp[42]: 1235 PXE(enp3s0) 52:54:00:12:34:56 proxy
1797800002.0 kb dnsmasq-tftp[42]: sent /var/lib/kiboto/netboot/tftp/undionly.kpxe to 192.0.2.77
a line that is not dnsmasq's
"""


def test_the_log_says_which_pcs_asked():
    got = netboot_host.parse_log(LOG.splitlines(), {"52:54:00:12:34:56"})
    assert got["seen"] == [
        {"mac": "52:54:00:12:34:56", "firmware": "bios", "at": 1797800001.1, "armed": True},
        {"mac": "52:54:00:aa:bb:cc", "firmware": "uefi", "at": 1797800000.3, "armed": False},
        {"mac": "52:54:00:00:00:09", "firmware": "bios", "at": 1797799999.1, "armed": False},
    ]
    assert got["served"] == [{"file": "undionly.kpxe", "to": "192.0.2.77", "at": 1797800002.0}]


def test_status_reads_only_this_runs_lines(host):
    _apply(host)
    host["run"].answer(["systemctl", "is-active"], rc=0)
    host["run"].answer(["systemctl", "show"], out="0123456789abcdef0123456789abcdef\n")
    host["run"].answer(["journalctl"], out=LOG)
    got = netboot_host.status_here(do=host["run"], run_dir=str(host["dir"]))
    assert got["running"] and got["armed"] == ["52:54:00:12:34:56"] and len(got["seen"]) == 3
    (journal,) = host["run"].named("journalctl")
    assert journal[1] == "_SYSTEMD_INVOCATION_ID=0123456789abcdef0123456789abcdef"
    host["run"].answer(["systemctl", "show"], out="--all\n")  # never passed on
    host["run"].calls.clear()
    assert netboot_host.status_here(do=host["run"], run_dir=str(host["dir"]))["seen"] == []
    assert not host["run"].named("journalctl")


def test_packages_only_its_own_two(monkeypatch):
    from backend.services import package_work

    monkeypatch.setattr(package_work, "refuse_while_updating", lambda: None)
    monkeypatch.setattr(package_work, "debian_at_work", lambda do: "")
    run = Run()
    run.answer(["dpkg-query"], out="install ok installed")
    assert netboot_host.packages_here(run) == {"installed": True, "added": []}
    run = Run()
    run.answer(["dpkg-query", "-W", "-f=${Status}", "ipxe"], rc=1)
    assert netboot_host.packages_here(run)["added"] == ["dnsmasq-base", "ipxe"]
    (install,) = run.named("apt-get", "install")
    assert install[-2:] == ["dnsmasq-base", "ipxe"]
    run.answer(["apt-get", "install"], rc=100, out="E: broken")
    with pytest.raises(RuntimeError):
        netboot_host.packages_here(run)


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))


def test_the_door_takes_exactly_typed_arguments(audit, monkeypatch):
    seen = []
    monkeypatch.setattr(netboot_host, "apply_here", lambda **kw: seen.append(kw) or {"running": True})
    monkeypatch.setattr(netboot_host, "status_here", lambda: {"running": False})
    assert host_door.handle({"op": "netboot.apply", "args": dict(ARGS)}, 0)["ok"] is True
    assert host_door.handle({"op": "netboot.status", "args": {}}, 0)["ok"] is True
    for bad in (
        {"op": "netboot.apply", "args": {**ARGS, "look": 1}},
        {"op": "netboot.apply", "args": {**ARGS, "machines": "52:54:00:12:34:56"}},
        {"op": "netboot.apply", "args": {**ARGS, "interface": "x" * 33}},
        {"op": "netboot.apply", "args": {**ARGS, "conf": "port=53"}},
        {"op": "netboot.status", "args": {"run_dir": "/etc"}},
        {"op": "packages.netboot", "args": {"packages": ["nmap"]}},
    ):
        assert host_door.handle(bad, 0)["ok"] is False, bad
    assert seen == [ARGS]


# ---- the firewall --------------------------------------------------------------------------------


@pytest.fixture
def fw(tmp_path, monkeypatch):
    monkeypatch.setattr(firewall, "STATE_FILE", str(tmp_path / "firewall.json"))
    monkeypatch.setattr(firewall, "IF_INET6", str(tmp_path / "no-if_inet6"))


def test_while_off_the_firewall_rules_are_the_same_text(fw, monkeypatch):
    st = {**firewall.state(), "enabled": True}
    off = firewall.ruleset(st)
    monkeypatch.setattr(firewall, "_network_install", lambda: [])
    assert firewall.ruleset(st) == off
    assert "4011" not in off


def test_while_on_only_the_marked_home_port_reaches_the_starter(fw, monkeypatch):
    st = {**firewall.state(), "enabled": True}
    monkeypatch.setattr(rules, "interface_on", lambda run_dir=rules.RUN_DIR: "enp3s0")
    text = firewall.ruleset(st)
    assert 'iifname "enp3s0" udp sport 68 udp dport { 67, 4011 } accept' in text
    assert text.index("dport { 67, 4011 }") < text.index("the home network")


# ---- Debian's chain --------------------------------------------------------------------------------


def _clearsigned(body):
    escaped = "\n".join("- " + ln if ln.startswith("-") else ln for ln in body.rstrip("\n").split("\n"))
    return (
        "-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\n"
        + escaped
        + "\n-----BEGIN PGP SIGNATURE-----\n\nabc\n-----END PGP SIGNATURE-----\n"
    )


GOOD = "[GNUPG:] NEWSIG\n[GNUPG:] GOODSIG 6ED0E7B82643E131 Debian\n[GNUPG:] VALIDSIG 4CB5\n"


def test_signed_text_and_signatures():
    assert netboot_debian.signed_text(_clearsigned("Codename: trixie\n-x\n")) == "Codename: trixie\n-x\n"
    for bad in (
        "Codename: trixie\n",
        "junk\n" + _clearsigned("a"),
        _clearsigned("a") + _clearsigned("b"),
        _clearsigned("a").replace("Hash: SHA512", "Codename: evil"),
    ):
        with pytest.raises(netboot_debian.Unverified):
            netboot_debian.signed_text(bad)
    assert netboot_debian.signature_ok(GOOD)
    assert not netboot_debian.signature_ok(GOOD + "[GNUPG:] EXPKEYSIG 1 x\n")
    assert not netboot_debian.signature_ok("[GNUPG:] GOODSIG 1 x\n")
    assert not netboot_debian.signature_ok("")


POOL = "pool/non-free-firmware/f/firmware-nonfree"
DEBS = {"firmware-realtek": b"!<arch>\nrealtek", "firmware-bnx2": b"!<arch>\nbnx2"}
CONTENTS = (
    "usr/lib/firmware/rtl_nic/rtl8168h-2.fw                  non-free-firmware/kernel/firmware-realtek\n"
    "usr/lib/firmware/bnx2/bnx2-mips-09-6.2.1b.fw            non-free-firmware/kernel/firmware-bnx2\n"
    "usr/lib/firmware/iwlwifi-9000-pu-b0-jf-b0-46.ucode      non-free-firmware/kernel/firmware-iwlwifi\n"
    "usr/share/doc/firmware-realtek/copyright                non-free-firmware/kernel/firmware-realtek\n"
)


def _packages(debs):
    return "".join(
        f"Package: {n}\nVersion: 20250410-2\nSection: non-free-firmware/kernel\n"
        f"Filename: {POOL}/{n}_20250410-2_all.deb\nSize: {len(d)}\nSHA256: {hashlib.sha256(d).hexdigest()}\n\n"
        for n, d in debs.items()
    )


class Mirror:
    """Debian's server as files in memory: the installer's files and the firmware section."""

    def __init__(self, files, sums_extra="", debs=None, packages=None, contents=CONTENTS):
        self.files = {f"./netboot/debian-installer/amd64/{n}": data for n, data in files.items()}
        sums = "".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in self.files.items()) + sums_extra
        self.sums = sums.encode()
        self.debs = dict(DEBS if debs is None else debs)
        self.lists = {
            netboot_debian.PACKAGES_PATH: gzip.compress(
                (_packages(self.debs) if packages is None else packages).encode()
            ),
            netboot_debian.CONTENTS_PATH: gzip.compress(contents.encode()),
        }
        listed = [(self.sums, netboot_debian.SUMS_PATH)] + [(d, p) for p, d in self.lists.items()]
        lines = "".join(f" {hashlib.sha256(d).hexdigest()} {len(d)} {p}\n" for d, p in listed)
        self.release = _clearsigned(f"Codename: trixie\nVersion: 13.8\nSHA256:\n{lines}").encode()
        self.asked = []

    def __call__(self, url, path, most):
        self.asked.append(url)
        rel = url.split("/dists/trixie/", 1)[-1]
        if url.endswith("/InRelease"):
            data = self.release
        elif url.endswith("/SHA256SUMS"):
            data = self.sums
        elif rel in self.lists:
            data = self.lists[rel]
        elif "/pool/" in url:
            data = self.debs[url.rsplit("/", 1)[1].split("_")[0]]
        else:
            data = self.files["./netboot/debian-installer/amd64/" + url.rsplit("/", 1)[1]]
        if len(data) > most:
            raise netboot_debian.Unverified("larger than it can be")
        with open(path, "wb") as f:
            f.write(data)


FILES = {"linux": b"kernel", "initrd.gz": b"initrd", "bootnetx64.efi": b"shim", "grubx64.efi": b"grub"}


@pytest.fixture
def keyring(tmp_path, monkeypatch):
    k = tmp_path / "keyring.gpg"
    k.write_bytes(b"k")
    monkeypatch.setattr(netboot_debian, "KEYRING", str(k))


def test_refresh_keeps_only_a_checked_set(tmp_path, keyring):
    mirror = Mirror(FILES)
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    got = netboot_debian.refresh(str(tmp_path), mirror, gpgv)
    assert got["version"] == "13.8" and set(got["files"]) == set(FILES)
    with open(netboot_debian.path_of("linux", str(tmp_path)), "rb") as f:
        assert f.read() == b"kernel"
    assert all(
        u.startswith(("https://deb.debian.org/debian/dists/trixie/", f"https://deb.debian.org/debian/{POOL}/"))
        for u in mirror.asked
    )
    assert gpgv.calls[0][:5] == ["gpgv", "--status-fd", "1", "--keyring", netboot_debian.KEYRING]
    asked = len(mirror.asked)
    assert netboot_debian.refresh(str(tmp_path), mirror, gpgv)["id"] == got["id"]  # same set: nothing again
    assert len(mirror.asked) == asked + 3  # InRelease, SHA256SUMS, the firmware section's Packages.gz
    assert not os.path.exists(os.path.join(netboot_debian.folder(str(tmp_path)), "incoming"))


def test_a_set_that_fails_a_check_is_never_named(tmp_path, keyring):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    netboot_debian.refresh(str(tmp_path), Mirror(FILES), gpgv)
    before = netboot_debian.current(str(tmp_path))
    bad_sig = Run()
    bad_sig.answer(["gpgv"], out="[GNUPG:] BADSIG 1 x\n")
    with pytest.raises(netboot_debian.Unverified, match="not signed"):
        netboot_debian.refresh(str(tmp_path), Mirror({**FILES, "linux": b"other"}), bad_sig)
    swapped = Mirror({**FILES, "linux": b"other"})
    swapped.files["./netboot/debian-installer/amd64/linux"] = b"evil"
    with pytest.raises(netboot_debian.Unverified, match="linux"):
        netboot_debian.refresh(str(tmp_path), swapped, gpgv)
    list_changed = Mirror({**FILES, "linux": b"other"})
    list_changed.sums += b"0" * 64 + b"  ./extra\n"
    with pytest.raises(netboot_debian.Unverified, match="list of files"):
        netboot_debian.refresh(str(tmp_path), list_changed, gpgv)
    assert netboot_debian.current(str(tmp_path)) == before


def test_a_file_too_large_is_refused(tmp_path, keyring, monkeypatch):
    monkeypatch.setitem(netboot_debian.FILES, "linux", 3)
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)

    def capped(url, path, most):
        if len(Mirror(FILES).files.get("./netboot/debian-installer/amd64/" + url.rsplit("/", 1)[1], b"")) > most:
            raise netboot_debian.Unverified("linux is larger than it can be.")
        Mirror(FILES)(url, path, most)

    with pytest.raises(netboot_debian.Unverified, match="larger"):
        netboot_debian.refresh(str(tmp_path), capped, gpgv)


# ---- Debian's network card firmware ------------------------------------------------------------------


def test_the_firmware_comes_as_debians_installer_images_carry_it(tmp_path, keyring):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    mirror = Mirror(FILES)
    got = netboot_debian.refresh(str(tmp_path), mirror, gpgv)
    assert got["firmware"] == {
        n: {"version": "20250410-2", "sha256": hashlib.sha256(d).hexdigest()} for n, d in DEBS.items()
    }
    assert f"https://deb.debian.org/debian/{POOL}/firmware-realtek_20250410-2_all.deb" in mirror.asked
    with open(netboot_debian.path_of(netboot_debian.FIRMWARE, str(tmp_path)), "rb") as f:
        inside = netboot_initrd.read_newc(f.read())
    assert inside["firmware/firmware-realtek_20250410-2_all.deb"] == DEBS["firmware-realtek"]
    assert inside["firmware/firmware-bnx2_20250410-2_all.deb"] == DEBS["firmware-bnx2"]
    index = inside["firmware/Contents-firmware"].decode().splitlines()
    # hw-detect: `read fw_file fw_pkg_file component`, the packages chosen only, firmware files only
    assert [line.split() for line in index] == [
        ["/usr/lib/firmware/bnx2/bnx2-mips-09-6.2.1b.fw", "firmware-bnx2_20250410-2_all.deb", "non-free-firmware"],
        ["/usr/lib/firmware/rtl_nic/rtl8168h-2.fw", "firmware-realtek_20250410-2_all.deb", "non-free-firmware"],
    ]
    kept = sorted(os.listdir(os.path.join(netboot_debian.folder(str(tmp_path)), got["id"])))
    assert kept == sorted([*FILES, "SHA256SUMS", netboot_debian.FIRMWARE])


def test_a_new_firmware_package_makes_a_new_set(tmp_path, keyring):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    first = netboot_debian.refresh(str(tmp_path), Mirror(FILES), gpgv)
    second = netboot_debian.refresh(str(tmp_path), Mirror(FILES, debs={**DEBS, "firmware-bnx2": b"!<arch>\nnew"}), gpgv)
    assert second["id"] != first["id"]
    assert not os.path.exists(os.path.join(netboot_debian.folder(str(tmp_path)), first["id"]))


def test_a_set_kept_before_the_firmware_is_fetched_again_with_it(tmp_path, keyring):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    got = netboot_debian.refresh(str(tmp_path), Mirror(FILES), gpgv)
    os.unlink(netboot_debian.path_of(netboot_debian.FIRMWARE, str(tmp_path)))
    assert netboot_debian.path_of(netboot_debian.FIRMWARE, str(tmp_path)) == ""
    assert netboot_debian.path_of("linux", str(tmp_path))  # the rest is served as before
    assert netboot_debian.refresh(str(tmp_path), Mirror(FILES), gpgv)["id"] == got["id"]
    assert netboot_debian.path_of(netboot_debian.FIRMWARE, str(tmp_path))


@pytest.mark.parametrize(
    "case, match",
    [
        ("swapped deb", "firmware-realtek is not the package"),
        ("unsigned list", "Packages.gz is not the one Debian signed"),
        ("unsigned contents", "Contents-all.gz is not the one Debian signed"),
        ("odd file name", "in a way Kiboto does not take"),
        ("too large", "larger than it can be"),
        ("none listed", "none of the network card firmware"),
        ("no lists", "does not name the firmware section"),
        ("no firmware files", "names no firmware"),
    ],
)
def test_firmware_that_fails_a_check_keeps_nothing(tmp_path, keyring, monkeypatch, case, match):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    netboot_debian.refresh(str(tmp_path), Mirror(FILES), gpgv)
    before = netboot_debian.current(str(tmp_path))
    mirror = Mirror({**FILES, "linux": b"newer"})
    if case == "swapped deb":
        mirror.debs["firmware-realtek"] = b"!<arch>\nevil"
    elif case == "unsigned list":
        mirror.lists[netboot_debian.PACKAGES_PATH] = gzip.compress(b"Package: firmware-realtek\n")
    elif case == "unsigned contents":
        mirror.lists[netboot_debian.CONTENTS_PATH] = gzip.compress(b"x")
    elif case == "odd file name":
        mirror = Mirror(FILES, packages=_packages(DEBS).replace(POOL, "pool/main/../../etc"))
    elif case == "too large":
        monkeypatch.setattr(netboot_debian, "DEB_MAX", 4)
    elif case == "none listed":
        mirror = Mirror(FILES, debs={"firmware-iwlwifi": b"x"})
    elif case == "no lists":
        mirror.release = _clearsigned(
            f"Codename: trixie\nVersion: 13.8\nSHA256:\n {hashlib.sha256(mirror.sums).hexdigest()}"
            f" {len(mirror.sums)} {netboot_debian.SUMS_PATH}\n"
        ).encode()
    elif case == "no firmware files":
        mirror = Mirror(
            {**FILES, "linux": b"newer"},
            contents="usr/share/doc/x/copyright  non-free-firmware/kernel/firmware-realtek\n",
        )
    with pytest.raises(netboot_debian.Unverified, match=match):
        netboot_debian.refresh(str(tmp_path), mirror, gpgv)
    assert netboot_debian.current(str(tmp_path)) == before


def test_a_firmware_package_debian_no_longer_lists_is_left_out(tmp_path, keyring, caplog):
    gpgv = Run()
    gpgv.answer(["gpgv"], out=GOOD)
    got = netboot_debian.refresh(
        str(tmp_path), Mirror(FILES, debs={"firmware-realtek": DEBS["firmware-realtek"]}), gpgv
    )
    assert set(got["firmware"]) == {"firmware-realtek"}
    assert "firmware-bnx2x" in caplog.text


def test_the_lists_are_read_as_debian_writes_them():
    text = "Package: a\nVersion: 1\nFilename: x\nSize: 2\nSHA256: f\nDescription: d\n more\n\nPackage: a\nVersion: 2\n"
    assert netboot_debian.packages_of(text) == {"a": {"Version": "1", "Filename": "x", "Size": "2", "SHA256": "f"}}
    index = netboot_debian.contents_index(
        "usr/lib/firmware/a.bin   non-free-firmware/kernel/p,non-free-firmware/kernel/q\n"
        "usr/lib/firmware/b c.bin non-free-firmware/kernel/p\n"
        "junk\n",
        {"q": "q_1_all.deb"},
    )
    assert index.split() == ["/usr/lib/firmware/a.bin", "q_1_all.deb", "non-free-firmware"]


def test_a_broken_list_is_not_read(tmp_path, monkeypatch):
    data = b"not gzip"
    fields = {"sha256": {netboot_debian.PACKAGES_PATH: (hashlib.sha256(data).hexdigest(), len(data))}}

    def fetch(url, path, most):
        with open(path, "wb") as f:
            f.write(data)

    with pytest.raises(netboot_debian.Unverified, match="could not be unpacked"):
        netboot_debian._listed(str(tmp_path), fields, netboot_debian.PACKAGES_PATH, fetch)
    big = gzip.compress(b"x" * 64)
    fields = {"sha256": {netboot_debian.PACKAGES_PATH: (hashlib.sha256(big).hexdigest(), len(big))}}
    monkeypatch.setattr(netboot_debian, "UNPACKED_MAX", 8)

    def fetch_big(url, path, most):
        with open(path, "wb") as f:
            f.write(big)

    with pytest.raises(netboot_debian.Unverified, match="larger"):
        netboot_debian._listed(str(tmp_path), fields, netboot_debian.PACKAGES_PATH, fetch_big)


def test_only_debians_server_is_asked():
    with pytest.raises(netboot_debian.Unverified):
        netboot_debian._fetch("https://example.org/debian/x", "/nonexistent", 1)


# ---- Kiboto's extra initrd ----------------------------------------------------------------------------


def test_the_extra_initrd_carries_the_installer_and_the_answers(tmp_path):
    path = netboot_initrd.build(b"#!/bin/sh\necho kiboto\n", str(tmp_path))
    with open(path, "rb") as f:
        blob = gzip.decompress(f.read())
    files = netboot_initrd.read_newc(blob)
    assert files["kiboto"] is None and files["kiboto/install.sh"] == b"#!/bin/sh\necho kiboto\n"
    assert files["kiboto/from-network"] == b""
    assert b"/kiboto/" in files["kiboto/preseed.cfg"] and b"/cdrom/kiboto/" not in files["kiboto/preseed.cfg"]
    assert "kiboto/late.sh" in files and any(n.startswith("kiboto/brand/") for n in files)
    assert netboot_initrd.build(b"#!/bin/sh\necho kiboto\n", str(tmp_path)) == path  # same input, same file
    other = netboot_initrd.build(b"#!/bin/sh\necho new\n", str(tmp_path))
    assert other != path and not os.path.exists(path)


def test_newc_refuses_names_outside():
    for bad in ("/etc/x", "a/../../x", ""):
        with pytest.raises(ValueError):
            netboot_initrd.newc([(bad, b"x", 0o644)])
    with pytest.raises(ValueError):
        netboot_initrd.read_newc(b"070701" + b"0" * 200)


class Release:
    """GitHub's release files."""

    def __init__(self, files):
        self.files = files

    def stream(self, method, url):
        body = self.files.get(url.rsplit("/", 1)[1])

        class R:
            status_code = 404 if body is None else 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def raise_for_status(self):
                pass

            def iter_bytes(self):
                yield from io.BytesIO(body or b"").readlines()

        return R()


def test_the_install_script_is_the_one_the_release_signed(tmp_path, monkeypatch):
    from backend.services import native_bundle

    script = b"#!/bin/sh\necho kiboto\n"
    sums = f"{hashlib.sha256(script).hexdigest()}  install.sh\n".encode()
    verified = []
    monkeypatch.setattr(native_bundle, "verify_sums", lambda s, sig, tag, v=None: verified.append(tag) or "ci")
    files = {native_bundle.SUMS: sums, native_bundle.SIGNATURE: b"{}", "install.sh": script}
    assert netboot_initrd.release_installer("2.1.5", str(tmp_path), Release(files)) == script
    assert verified == ["v2.1.5"]
    assert netboot_initrd.release_installer("2.1.5", str(tmp_path), Release({})) == script  # kept
    with pytest.raises(ValueError, match="not the one"):
        netboot_initrd.release_installer("2.1.4", str(tmp_path), Release({**files, "install.sh": b"evil"}))
    with pytest.raises(ValueError, match="no install script"):
        netboot_initrd.release_installer("2.1.3", str(tmp_path), Release({**files, native_bundle.SUMS: b""}))
    with pytest.raises(ValueError, match="not a released version"):
        netboot_initrd.release_installer("2.1.5+dev.abc", str(tmp_path), Release(files))
