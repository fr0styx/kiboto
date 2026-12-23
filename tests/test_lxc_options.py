"""lxcset-1: a light machine's further settings (lxc_options), the options that
fit containers. Each is checked, each is written as lines from lxc_rules' fixed list of keys, a machine
whose settings were never set keeps its configuration line for line, and the risky ones (Privileged,
devices) need an administrator's password."""

import os
import struct

import pytest

from backend.services import lxc_disks, lxc_guest
from backend.services import lxc_options as o
from backend.services import lxc_rules as r
from backend.services.lxc_rules import Refused

BASE = 1_048_576


def _spec(**kw):
    base = {
        "name": "web-1",
        "distro": "debian",
        "release": "trixie",
        "cpus": 2,
        "memory_mb": 1024,
        "network": "nat",
        "shares": [],
        "nesting": False,
        "autostart": False,
    }
    base.update(kw)
    return base


def _yes(path):
    return True


def _config(spec, placed=None, link="br0", apparmor=True):
    return r.build_config(spec, "/mnt/tank/lxc/web-1", BASE, 1, link, exists=_yes, apparmor=apparmor, placed=placed)


def _pairs(spec, placed=None, **kw):
    return r.parse_config(_config(spec, placed, **kw))


def _nic(**kw):
    base = {"network": "br0", "name": "eth1"}
    base.update(kw)
    return base


# ---- nothing changes on upgrade


GOLDEN = """# Made by Kiboto: changes here are replaced at the next start.
lxc.include = /usr/share/lxc/config/debian.common.conf
lxc.include = /usr/share/lxc/config/debian.userns.conf
lxc.arch = linux64
lxc.uts.name = web-1
lxc.rootfs.path = dir:/mnt/tank/lxc/web-1
lxc.idmap = u 0 1114112 65536
lxc.idmap = g 0 1114112 65536
lxc.net.0.type = veth
lxc.net.0.link = br0
lxc.net.0.flags = up
lxc.net.0.hwaddr = {mac}
lxc.cgroup2.memory.max = 1073741824
lxc.cgroup2.cpu.max = 200000 100000
lxc.cgroup2.pids.max = 4096
lxc.start.auto = 1
lxc.mount.entry = /mnt/tank/photos mnt/photos none bind,create=dir,idmap=container,nosuid,nodev,ro 0 0
lxc.apparmor.profile = generated
lxc.apparmor.raw = mount options=(rw, move) -> /**,
"""


def test_a_machine_made_before_keeps_its_configuration_line_for_line():
    """Line for line, but for the process limit every light machine has from its next start (lxcsec-2)."""
    shares = [{"path": "/mnt/tank/photos", "target": "photos", "read_only": True}]
    spec = _spec(shares=shares, autostart=True)
    assert _config(spec) == GOLDEN.format(mac=r.hwaddr("web-1"))
    # every setting at its default writes the very same file
    assert _config({**spec, **o.DEFAULTS}) == _config(spec)
    assert r.hwaddr("web-1", 0) == r.hwaddr("web-1") and r.hwaddr("web-1", 1) != r.hwaddr("web-1")


def test_a_new_machine_is_made_without_keyctl():
    assert o.NEW_MACHINE == {"keyctl": False} and o.DEFAULTS["keyctl"] is True
    assert r.checked_spec(_spec())  # a record without the key: as before
    assert r.checked_spec(_spec(keyctl=False))["keyctl"] is False


# ---- each option is checked


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("cpu_limit", -1),
        ("cpu_limit", 0.05),
        ("cpu_limit", "1"),
        ("cpu_limit", True),
        ("cpu_weight", 0),
        ("cpu_weight", 10001),
        ("swap_mb", -2),
        ("disk_gb", -1),
        ("disk_gb", 1.5),
        ("start_order", 1001),
        ("start_delay", 601),
        ("stop_timeout", 5),
        ("tty_count", 7),
        ("protection", "yes"),
        ("console", 1),
        ("hostname", "web 1"),
        ("hostname", "web\nlxc.include = /etc/x"),
        ("hostname", "-bad.example"),
        ("search_domain", "a..b"),
        ("nameservers", ["192.0.2.1", "192.0.2.2", "192.0.2.3", "192.0.2.4"]),
        ("nameservers", ["dns.example"]),
        ("nameservers", "192.0.2.1"),
        ("timezone", "../../etc/shadow"),
        ("timezone", "Europe/Berlin\n"),
        ("mounts", ["ext4"]),
        ("disks", [{"path": "/proc/x"}]),
        ("disks", [{"path": "relative"}]),
        ("disks", [{"path": "/srv/../etc"}]),
        ("disks", [{"path": "/srv/a b"}]),
        ("disks", [{"path": "/srv/a", "id": "d9"}]),
        ("disks", [{"path": "/srv/a", "size_gb": -1}]),
        ("disks", [{"path": "/srv/a", "extra": 1}]),
        ("disks", [{"path": f"/srv/{i}"} for i in range(9)]),
        ("devices", [{"path": "/dev/sda"}]),
        ("devices", [{"path": "/dev/mem"}]),
        ("devices", [{"path": "/dev/dri/../sda"}]),
        ("devices", [{"path": "/dev/ttyUSB0", "uid": 70000}]),
        ("devices", [{"path": "/dev/ttyUSB0"}, {"path": "/dev/ttyUSB0"}]),
        ("unknown", 1),
    ],
)
def test_bad_settings_are_refused(key, value):
    with pytest.raises(Refused):
        o.check_option(key, value, r.check_network)


@pytest.mark.parametrize(
    "nic",
    [
        _nic(name="lo"),
        _nic(name="Eth1"),
        _nic(name="eth1; reboot"),
        _nic(mac="01:16:3e:00:00:01"),  # a group address
        _nic(mac="00:16:3e:00:00"),
        _nic(vlan=4095),
        _nic(network="nat", vlan=10),  # the private network has no VLANs
        _nic(mtu=100),
        _nic(rate_mbps=-1),
        _nic(ip4="static"),
        _nic(ip4="static", ip4_address="192.0.2.40"),  # no /prefix
        _nic(ip4="static", ip4_address="2001:db8::2/64"),
        _nic(ip4="static", ip4_address="192.0.2.40/24", gw4="192.0.2.0/24"),
        _nic(ip6="slaac"),
        _nic(ip6="static", ip6_address="192.0.2.4/24"),
        _nic(network="br0 x"),
        _nic(up="yes"),
        _nic(other=1),
    ],
)
def test_bad_interfaces_are_refused(nic):
    with pytest.raises(Refused):
        o.check_nics([nic], r.check_network)


def test_two_interfaces_cant_share_a_name_or_an_address():
    with pytest.raises(Refused, match="name"):
        o.check_nics([_nic(), _nic()], r.check_network)
    mac = "02:16:3e:00:00:01"
    with pytest.raises(Refused, match="MAC"):
        o.check_nics([_nic(mac=mac), _nic(name="eth2", mac=mac)], r.check_network)
    with pytest.raises(Refused):
        o.check_nics([_nic(name=f"eth{i}") for i in range(9)], r.check_network)


def test_good_settings_are_kept_in_their_plain_form():
    got = r.checked_spec(
        _spec(
            cpu_limit=1.25,
            hostname="Web.Example",
            nameservers=["192.0.2.53", "2001:db8::53"],
            timezone="America/Argentina/Buenos_Aires",
            disks=[{"path": "/srv/data"}, {"path": "/srv/cache", "id": "d1"}],
            mounts=["cifs", "nfs", "cifs"],
            privileged=True,
            nics=[_nic(name="eth0", network="nat"), _nic(mac="02:AB:00:00:00:01", ip4="off", ip6="off")],
        )
    )
    assert got["cpu_limit"] == 1.25 and got["hostname"] == "Web.Example"
    assert got["nameservers"] == ["192.0.2.53", "2001:db8::53"]
    assert [d["id"] for d in got["disks"]] == ["d2", "d1"]  # a new one gets the first free id
    assert got["disks"][0] == {"id": "d2", "path": "/srv/data", "size_gb": 0, "read_only": False, "backup": True}
    assert got["mounts"] == ["nfs", "cifs"] and got["nics"][1]["mac"] == "02:ab:00:00:00:01"
    assert o.check_option("timezone", "host", r.check_network) == "host"


def test_settings_that_only_hold_together():
    for bad in ({"mknod": True}, {"mounts": ["nfs"]}):
        with pytest.raises(Refused, match="Privileged"):
            r.checked_spec(_spec(**bad))
    shares = [{"path": "/mnt/tank/photos", "target": "photos", "read_only": True}]
    with pytest.raises(Refused, match="inside each other"):
        r.checked_spec(_spec(shares=shares, disks=[{"path": "/mnt/photos/x"}]))
    with pytest.raises(Refused, match="inside each other"):
        r.checked_spec(_spec(disks=[{"path": "/srv"}, {"path": "/srv/a"}]))
    # the first interface's network is the machine's network
    got = r.checked_spec(_spec(nics=[_nic(name="eth0", network="br0")]))
    assert got["network"] == "br0"


def test_changing_the_network_alone_moves_the_first_interface():
    spec = r.checked_spec(_spec(nics=[_nic(name="eth0", network="nat"), _nic()]))
    got = r.changed_spec(spec, {"network": "br0"})
    assert got["nics"][0]["network"] == "br0" and got["nics"][1]["network"] == "br0"
    with pytest.raises(Refused, match="never its name"):
        r.changed_spec(spec, {"name": "other"})


def test_a_disk_only_grows():
    spec = r.checked_spec(_spec(disk_gb=20, disks=[{"path": "/srv/a", "size_gb": 10}]))
    assert r.changed_spec(spec, {"disk_gb": 30})["disk_gb"] == 30
    assert r.changed_spec(spec, {"disk_gb": 0})["disk_gb"] == 0  # no limit is never smaller
    with pytest.raises(Refused, match="only grow"):
        r.changed_spec(spec, {"disk_gb": 10})
    with pytest.raises(Refused, match="only grow"):
        r.changed_spec(spec, {"disks": [{"id": "d1", "path": "/srv/a", "size_gb": 5}]})


def test_only_privileged_and_devices_need_the_password():
    old = r.checked_spec(_spec())
    assert o.needs_admin(old, r.changed_spec(old, {"fuse": True, "keyctl": True, "nesting": True})) == []
    assert o.needs_admin(old, r.changed_spec(old, {"privileged": True})) == ["privileged"]
    dev = [{"path": "/dev/ttyUSB0"}]
    new = r.changed_spec(old, {"devices": dev, "privileged": True})
    assert o.needs_admin(old, new) == ["privileged", "devices"]
    assert o.needs_admin(new, r.changed_spec(new, {"privileged": False, "devices": []})) == []  # off: no password
    assert o.needs_admin(new, r.changed_spec(new, {"devices": [{"path": "/dev/ttyUSB0", "mode": 0o666}]})) == [
        "devices"
    ]


# ---- each option is written as its own lines


def _lines(spec, key, placed=None):
    return [v for k, v in _pairs(spec, placed) if k == key]


def test_size_lines():
    assert _lines(_spec(swap_mb=512), "lxc.cgroup2.memory.swap.max") == [str(512 << 20)]
    assert _lines(_spec(swap_mb=0), "lxc.cgroup2.memory.swap.max") == ["0"]
    assert _lines(_spec(cpu_limit=1.5), "lxc.cgroup2.cpu.max") == ["150000 100000"]
    assert _lines(_spec(cpu_limit=8), "lxc.cgroup2.cpu.max") == ["200000 100000"]  # never past its processors
    assert _lines(_spec(cpu_weight=300), "lxc.cgroup2.cpu.weight") == ["300"]


def test_start_and_console_lines():
    spec = _spec(start_order=3, start_delay=20, tty_count=2, console=False)
    assert _lines(spec, "lxc.start.order") == ["3"] and _lines(spec, "lxc.start.delay") == ["20"]
    assert _lines(spec, "lxc.tty.max") == ["2"] and _lines(spec, "lxc.console.path") == ["none"]
    assert _lines(_spec(hostname="files.example"), "lxc.uts.name") == ["files.example"]


def test_interface_lines():
    nics = [
        _nic(name="eth0", network="nat"),
        _nic(vlan=20, mtu=1400, rate_mbps=50, ip4="static", ip4_address="192.0.2.40/24", gw4="192.0.2.1"),
        _nic(name="eth2", up=False, mac="02:00:00:00:00:02", ip6="static", ip6_address="2001:db8::2/64"),
    ]
    pairs = _pairs(_spec(nics=nics), {"links": ["lxcbr0", "br0", "br1"]})
    got = {k: v for k, v in pairs if k.startswith("lxc.net.")}
    assert got["lxc.net.0.link"] == "lxcbr0" and got["lxc.net.0.name"] == "eth0"
    assert got["lxc.net.0.hwaddr"] == r.hwaddr("web-1")  # the first keeps the address it had
    assert got["lxc.net.1.link"] == "br0" and got["lxc.net.1.hwaddr"] == r.hwaddr("web-1", 1)
    assert got["lxc.net.1.veth.vlan.id"] == "20" and got["lxc.net.1.mtu"] == "1400"
    assert got["lxc.net.1.veth.pair"] == o.pair_name("web-1", 1)
    assert got["lxc.net.1.ipv4.address"] == "192.0.2.40/24" and got["lxc.net.1.ipv4.gateway"] == "192.0.2.1"
    assert "lxc.net.2.flags" not in got and got["lxc.net.2.hwaddr"] == "02:00:00:00:00:02"
    assert got["lxc.net.2.ipv6.address"] == "2001:db8::2/64" and "lxc.net.2.ipv6.gateway" not in got
    assert len(o.pair_name("a" * 40, 7)) <= 15


def test_disk_fuse_device_and_seccomp_lines():
    spec = _spec(
        disks=[{"path": "/srv/data", "read_only": True}, {"path": "/srv/new"}],
        fuse=True,
        devices=[{"path": "/dev/dri/renderD128"}, {"path": "/dev/ttyUSB0", "read_only": True}],
        keyctl=False,
    )
    placed = {
        "disks": {"d1": "/mnt/tank/lxc/web-1.d1"},  # d2 not made yet: no line
        "devices": {"/dev/dri/renderD128": ("c", 226, 128, "/var/lib/kiboto-lxc/web-1/devices/0")},
        "seccomp": "/var/lib/kiboto-lxc/web-1/seccomp",
    }
    pairs = _pairs(spec, placed)
    mounts = [v for k, v in pairs if k == "lxc.mount.entry"]
    assert mounts == [
        "/mnt/tank/lxc/web-1.d1 srv/data none bind,create=dir,nosuid,nodev,ro 0 0",
        "/dev/fuse dev/fuse none bind,create=file,optional 0 0",
        "/var/lib/kiboto-lxc/web-1/devices/0 dev/dri/renderD128 none bind,create=file 0 0",
    ]
    allowed = [v for k, v in pairs if k == "lxc.cgroup2.devices.allow"]
    assert allowed == [*o.BASE_DEVICES, o.FUSE_DEVICE, "c 226:128 rw"]
    assert ("lxc.seccomp.profile", placed["seccomp"]) in pairs
    assert pairs[-1] == ("lxc.apparmor.raw", o.FUSE_MOUNTS)  # AppArmor still last


def test_one_allowed_device_keeps_dev_null_open():
    """userns.conf empties common.conf's device list; one allow line alone makes the cgroup an
    allow-list of that line, /dev/null is refused and systemd inside fails (found on the test VM)."""
    pairs = _pairs(_spec(fuse=True))
    allowed = [v for k, v in pairs if k == "lxc.cgroup2.devices.allow"]
    assert allowed[: len(o.BASE_DEVICES)] == list(o.BASE_DEVICES) and allowed[-1] == o.FUSE_DEVICE
    for null_like in ("c 1:3 rwm", "c 1:9 rwm", "c 136:* rwm", "c 5:2 rwm"):
        assert null_like in allowed
    assert not [k for k, _v in _pairs(_spec()) if k == "lxc.cgroup2.devices.allow"]  # none chosen: none
    priv = [v for k, v in _pairs(_spec(privileged=True, fuse=True)) if k == "lxc.cgroup2.devices.allow"]
    assert priv == [o.FUSE_DEVICE]  # common.conf's list stays in force there


def test_privileged_lines():
    shares = [{"path": "/mnt/tank/photos", "target": "photos", "read_only": True}]
    spec = _spec(privileged=True, mounts=["nfs", "cifs"], shares=shares)
    pairs = _pairs(spec)
    keys = [k for k, _v in pairs]
    assert "lxc.idmap" not in keys and ("lxc.cap.drop", "mknod") in pairs
    assert [v for k, v in pairs if k == "lxc.include"] == ["/usr/share/lxc/config/debian.common.conf"]
    assert "idmap=container" not in dict(pairs)["lxc.mount.entry"]
    raws = [v for k, v in pairs if k == "lxc.apparmor.raw"]
    assert raws == [r.MOVE_MOUNTS, o.NFS_MOUNTS, o.CIFS_MOUNTS]
    assert ("lxc.cap.drop", "mknod") not in _pairs(_spec(privileged=True, mknod=True))
    # never mounts without Privileged, even if a record said so
    assert o.apparmor_extra({**_spec(), "mounts": ["nfs"]}) == []


def test_every_written_key_is_a_known_one_and_shaped():
    spec = _spec(
        swap_mb=1,
        cpu_weight=2,
        start_order=1,
        start_delay=1,
        tty_count=0,
        console=False,
        fuse=True,
        privileged=True,
        nics=[_nic(name="eth0", vlan=2, mtu=1500, rate_mbps=1, ip4="static", ip4_address="192.0.2.4/24")],
    )
    for k, v in _pairs(spec, {"seccomp": "/x/seccomp"}):
        assert k in r.KEYS
        assert r.line(k, v)
    for key, bad in (
        ("lxc.start.order", "1\nlxc.include = /x"),
        ("lxc.start.order", "one"),
        ("lxc.cgroup2.devices.allow", "a"),  # every device
        ("lxc.cgroup2.devices.allow", "b 8:0 rwm extra"),
        ("lxc.net.0.veth.pair", "eth0"),
        ("lxc.net.0.ipv4.address", "x y"),
        ("lxc.seccomp.profile", "/etc/shadow"),
        ("lxc.console.path", "/dev/tty1"),
        ("lxc.cap.drop", "sys_admin"),
        ("lxc.apparmor.raw", "mount,"),
        ("lxc.net.8.type", "veth"),
    ):
        with pytest.raises(Refused):
            r.line(key, bad)


def test_keyctl_is_answered_not_there():
    got = o.keyctl_blocked("2\nblacklist\n[all]\nkexec_load errno 1\n")
    assert got.endswith("[all]\nkexec_load errno 1\nkeyctl errno 38\n")
    assert o.keyctl_blocked("2\nblacklist").endswith("blacklist\n[all]\nkeyctl errno 38\n")


# ---- root's files: disks, owner numbers, devices, seccomp


class Run:
    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def __call__(self, cmd, timeout=120):
        import subprocess

        self.calls.append(list(cmd))
        rc, out = self.answers.get(tuple(cmd[:3]), (0, ""))
        return subprocess.CompletedProcess(cmd, rc, out, "boom" if rc else "")


@pytest.fixture
def owners(monkeypatch):
    """chown as a recorder: only root may give a file to another number (here: macOS, a person)."""
    got = []
    monkeypatch.setattr(os, "chown", lambda p, u, g, **k: got.append((str(p), u, g)))
    monkeypatch.setattr(os, "fchown", lambda fd, u, g: got.append((fd, u, g)))
    return got


def _rec(tmp_path, backing="dir", **kw):
    rootfs = tmp_path / "web-1"
    rootfs.mkdir(exist_ok=True)
    uid = os.getuid()
    return {
        "spec": r.checked_spec(_spec(**kw)),
        "disk": {"rootfs": str(rootfs), "backing": backing, "dataset": "tank/lxc/web-1"},
        "id_base": uid,
        "id_index": 0,
    }


def test_zfs_limits_are_set_and_never_below_what_it_holds(tmp_path):
    run = Run({("zfs", "get", "-Hp"): (0, str(30 << 30))})
    disk = {"backing": "zfs", "dataset": "tank/lxc/web-1"}
    with pytest.raises(Refused, match="30.0 GB"):
        lxc_disks.set_limit(disk, 20, run)
    lxc_disks.set_limit(disk, 40, run)
    lxc_disks.set_limit(disk, 0, run)
    assert ["zfs", "set", "refquota=40G", "tank/lxc/web-1"] in run.calls
    assert ["zfs", "set", "refquota=none", "tank/lxc/web-1"] in run.calls
    with pytest.raises(Refused, match="ZFS"):
        lxc_disks.set_limit({"backing": "btrfs"}, 10, run)
    lxc_disks.set_limit({"backing": "dir"}, 0, run)  # no limit: nothing to do


def test_extra_disks_are_made_beside_its_own_and_erased_only_when_off(tmp_path, owners):
    rec = _rec(tmp_path, disks=[{"path": "/srv/a"}])
    run = Run()
    old = r.checked_spec(_spec())
    lxc_disks.apply_disks(rec, old, rec["spec"], False, run)
    made = rec["extra"]["d1"]["path"]
    assert made == rec["disk"]["rootfs"] + ".d1" and os.path.isdir(made)
    assert (made, os.getuid(), os.getuid()) in owners  # the machine root's own
    with pytest.raises(Refused, match="Shut"):
        lxc_disks.apply_disks(rec, rec["spec"], old, True, run)
    protected = r.changed_spec(old, {"protection": True})
    with pytest.raises(Refused, match="protected"):
        lxc_disks.apply_disks(rec, rec["spec"], protected, False, run)
    lxc_disks.apply_disks(rec, rec["spec"], old, False, run)
    assert rec["extra"] == {} and not os.path.exists(made)
    with pytest.raises(Refused, match="ZFS"):
        lxc_disks.make_extra(rec, "d2", 5, run)


def test_an_extra_disk_left_from_before_or_a_link_is_never_used(tmp_path):
    rec = _rec(tmp_path)
    os.symlink("/etc", rec["disk"]["rootfs"] + ".d1")
    with pytest.raises(Refused, match="there already"):
        lxc_disks.make_extra(rec, "d1", 0, Run())
    with pytest.raises(Refused, match="plain folder"):
        lxc_disks.drop_extra(rec, "d1", Run())
    assert os.path.islink(rec["disk"]["rootfs"] + ".d1")
    with pytest.raises(Refused):
        lxc_disks.make_extra(rec, "../x", 0, Run())


def test_zfs_and_btrfs_extra_disks(tmp_path, owners):
    rec = _rec(tmp_path, backing="zfs")
    run = Run()

    def zfs_create(cmd, timeout=120):
        run.calls.append(list(cmd))
        if cmd[:2] == ["zfs", "create"]:
            os.mkdir(rec["disk"]["rootfs"] + ".d1")
        import subprocess

        return subprocess.CompletedProcess(cmd, 0, "", "")

    lxc_disks.make_extra(rec, "d1", 10, zfs_create)
    assert ["zfs", "create", "-o", "refquota=10G", "tank/lxc/web-1.d1"] in run.calls
    lxc_disks.drop_extra(rec, "d1", run)
    assert ["zfs", "destroy", "-r", "tank/lxc/web-1.d1"] in run.calls
    rec = _rec(tmp_path, backing="btrfs")
    with pytest.raises(Refused, match="plain folder"):  # the stand-in made nothing
        lxc_disks.make_extra(rec, "d2", 0, run)
    assert ["btrfs", "subvolume", "create", rec["disk"]["rootfs"] + ".d2"] in run.calls


def test_file_capabilities_and_acls_follow_the_owner_numbers():
    body = bytes(range(16))
    v2 = struct.pack("<I", 0x02000001) + body
    v3 = lxc_disks.shift_caps(v2, 1_114_112)
    assert struct.unpack_from("<I", v3)[0] == 0x03000001 and struct.unpack_from("<I", v3, 20)[0] == 1_114_112
    assert lxc_disks.shift_caps(v3, 0) == v2
    assert lxc_disks.shift_caps(b"xx", 0) == b"xx"
    acl = struct.pack("<I", 2) + struct.pack("<HHI", 0x02, 7, 1_114_112 + 1000) + struct.pack("<HHI", 0x01, 7, 99)
    moved = lxc_disks.shift_acl(acl, 1_114_112, 0)
    assert struct.unpack_from("<HHI", moved, 4)[2] == 1000 and struct.unpack_from("<HHI", moved, 12)[2] == 99
    assert lxc_disks.shift_acl(b"abc", 0, 1) == b"abc"


def test_owner_numbers_move_without_following_links(tmp_path):
    me = os.getuid()
    top = tmp_path / "root"
    (top / "etc").mkdir(parents=True)
    (top / "etc" / "f").write_text("x")
    os.symlink("/etc/hosts", top / "link")
    # moving "from" a slice that starts at our own number "to" the same numbers changes nothing; from
    # another slice nothing is ours, so nothing changes either: no file here is touched outside it
    assert lxc_disks.shift_tree(str(top), me, me, lambda p: None) == 4
    assert lxc_disks.shift_tree(str(top), me + 70000, 5, lambda p: None) == 4
    assert os.readlink(top / "link") == "/etc/hosts"
    with pytest.raises(Refused):
        lxc_disks.shift_tree(str(top / "link"), 0, 1, lambda p: None)
    assert lxc_disks._shift_id(me, me, me + 1) == me + 1 and lxc_disks._shift_id(5, me, 0) == 5


def test_devices_get_roots_own_copies_and_missing_ones_are_left_out(tmp_path, monkeypatch):
    rec = _rec(tmp_path, devices=[{"path": "/dev/ttyUSB9"}])
    folder = tmp_path / "web-1-dir"
    folder.mkdir()
    (folder / "devices").mkdir()  # last start's copies: replaced
    assert lxc_disks.place_devices(str(folder), rec) == {}
    made = []
    real_stat = os.stat

    class St:
        st_mode = 0o20660
        st_rdev = os.makedev(188, 9)

    monkeypatch.setattr(lxc_disks.os, "stat", lambda p, *a, **k: St() if p == "/dev/ttyUSB9" else real_stat(p))
    monkeypatch.setattr(lxc_disks.os.path, "realpath", lambda p: p)
    monkeypatch.setattr(lxc_disks.os, "mknod", lambda p, mode, dev: made.append((p, mode, dev)))
    monkeypatch.setattr(lxc_disks.os, "chown", lambda p, u, g: made.append(("chown", u, g)))
    monkeypatch.setattr(lxc_disks.os, "chmod", lambda p, m: None)
    got = lxc_disks.place_devices(str(folder), rec)
    copy = str(folder / "devices" / "0")
    assert got == {"/dev/ttyUSB9": ("c", 188, 9, copy)}
    assert made[0] == (copy, 0o20660, os.makedev(188, 9)) and made[1] == ("chown", os.getuid(), os.getuid())

    class Block(St):
        st_mode = 0o60660

    monkeypatch.setattr(lxc_disks.os, "stat", lambda p, *a, **k: Block())
    with pytest.raises(Refused, match="character"):
        lxc_disks.place_devices(str(folder), rec)


def test_the_seccomp_list_is_written_only_when_keyctl_is_off(tmp_path):
    common = tmp_path / "common.seccomp"
    common.write_text("2\nblacklist\n[all]\nkexec_load errno 1\n")
    folder = str(tmp_path)
    spec = r.checked_spec(_spec(keyctl=False))
    path = lxc_disks.write_seccomp(folder, spec, str(common))
    with open(path) as f:
        assert path == os.path.join(folder, "seccomp") and f.read().endswith("keyctl errno 38\n")
    assert lxc_disks.write_seccomp(folder, _spec(), str(common)) == "" and not os.path.exists(path)
    with pytest.raises(Refused, match="seccomp"):
        lxc_disks.write_seccomp(folder, spec, str(tmp_path / "none"))


def test_privileged_root_is_the_hosts():
    assert lxc_disks.first_id({"spec": _spec(privileged=True), "id_base": BASE, "id_index": 2}) == 0
    assert lxc_disks.first_id({"spec": _spec(), "id_base": BASE, "id_index": 2}) == BASE + 2 * r.SLICE


# ---- files written inside the machine before it starts


def _guest(tmp_path, networkd=True):
    rootfs = tmp_path / "rootfs"
    (rootfs / "etc" / ("systemd" if networkd else "network")).mkdir(parents=True)
    return rootfs


def test_host_name_dns_and_network_files_inside(tmp_path, owners):
    rootfs = _guest(tmp_path)
    nics = o.check_nics(
        [
            _nic(name="eth0", network="nat"),
            _nic(ip4="static", ip4_address="192.0.2.40/24", gw4="192.0.2.1", ip6="off"),
        ],
        r.check_network,
    )
    spec = r.checked_spec(_spec(hostname="files", nameservers=["192.0.2.53"], search_domain="home.example", nics=nics))
    (rootfs / "etc" / "systemd" / "network").mkdir()
    (rootfs / "etc" / "systemd" / "network" / "05-kiboto-old.network").write_text("x")
    lxc_guest.write_all(str(rootfs), spec, os.getuid())
    assert (rootfs / "etc" / "hostname").read_text() == "files\n"
    assert owners and all(u == g == os.getuid() for _p, u, g in owners)
    assert (rootfs / "etc" / "resolv.conf").read_text().endswith("search home.example\nnameserver 192.0.2.53\n")
    net = rootfs / "etc" / "systemd" / "network"
    assert sorted(os.listdir(net)) == ["05-kiboto-eth0.network", "05-kiboto-eth1.network"]
    eth1 = (net / "05-kiboto-eth1.network").read_text()
    assert "DHCP=no" in eth1 and "Address=192.0.2.40/24" in eth1 and "Gateway=192.0.2.1" in eth1
    assert "LinkLocalAddressing=no" in eth1
    assert "DHCP=ipv4\nIPv6AcceptRA=yes" in (net / "05-kiboto-eth0.network").read_text()
    lxc_guest.write_all(str(rootfs), r.checked_spec(_spec()), os.getuid())  # settings taken away
    assert os.listdir(net) == []


def test_a_machine_whose_settings_were_never_set_keeps_its_files(tmp_path, owners):
    rootfs = _guest(tmp_path)
    (rootfs / "etc" / "hostname").write_text("mine\n")
    lxc_guest.write_all(str(rootfs), r.checked_spec(_spec()), os.getuid())
    assert (rootfs / "etc" / "hostname").read_text() == "mine\n"
    assert sorted(os.listdir(rootfs / "etc")) == ["hostname", "systemd"]


def test_a_link_inside_is_replaced_never_written_through(tmp_path, owners):
    rootfs = _guest(tmp_path)
    outside = tmp_path / "outside"
    outside.write_text("keep")
    os.symlink(outside, rootfs / "etc" / "hostname")
    lxc_guest.write_all(str(rootfs), r.checked_spec(_spec(hostname="files")), os.getuid())
    assert outside.read_text() == "keep" and (rootfs / "etc" / "hostname").read_text() == "files\n"
    # a link where a folder should be is never followed: the step is skipped and said in the log
    rootfs2 = tmp_path / "r2"
    rootfs2.mkdir()
    os.symlink(tmp_path, rootfs2 / "etc")
    lxc_guest.write_all(str(rootfs2), r.checked_spec(_spec(hostname="files")), os.getuid())
    assert not (tmp_path / "hostname").exists()


def test_alpine_gets_its_interfaces_file(tmp_path, owners):
    rootfs = _guest(tmp_path, networkd=False)
    nics = [_nic(name="eth0", network="nat", ip6="dhcp"), _nic(ip4="static", ip4_address="192.0.2.4/24", ip6="static")]
    nics[1].update(ip6_address="2001:db8::4/64", gw6="2001:db8::1", gw4="192.0.2.1")
    spec = r.checked_spec(_spec(nics=o.check_nics(nics, r.check_network)))
    lxc_guest.write_all(str(rootfs), spec, os.getuid())
    text = (rootfs / "etc" / "network" / "interfaces").read_text()
    assert "iface eth0 inet dhcp\niface eth0 inet6 dhcp" in text
    assert "iface eth1 inet static\n\taddress 192.0.2.4/24\n\tgateway 192.0.2.1" in text
    assert "iface eth1 inet6 static\n\taddress 2001:db8::4/64\n\tgateway 2001:db8::1" in text
    lxc_guest.write_all(str(rootfs), r.checked_spec(_spec()), os.getuid())  # back to the system's own way
    text = (rootfs / "etc" / "network" / "interfaces").read_text()
    assert lxc_guest.MARK not in text and "iface eth0 inet dhcp" in text
    nic = {"name": "eth3", "ip4": "off", "ip6": "off", "gw4": "", "gw6": ""}
    assert "iface eth3 inet manual" in lxc_guest.ifupdown_text([nic])


def test_time_zone_inside(tmp_path, owners, monkeypatch):
    zones = tmp_path / "zoneinfo"
    (zones / "Europe").mkdir(parents=True)
    (zones / "Europe" / "Berlin").write_bytes(b"TZif\x00\xff")
    monkeypatch.setattr(lxc_guest, "ZONEINFO", str(zones))
    rootfs = _guest(tmp_path)
    lxc_guest.timezone(str(rootfs), "Europe/Berlin", os.getuid())
    assert (rootfs / "etc" / "localtime").read_bytes() == b"TZif\x00\xff"  # the machine has no zone files
    assert (rootfs / "etc" / "timezone").read_text() == "Europe/Berlin\n"
    (rootfs / "usr" / "share" / "zoneinfo" / "Europe").mkdir(parents=True)
    (rootfs / "usr" / "share" / "zoneinfo" / "Europe" / "Berlin").write_bytes(b"TZif")
    lxc_guest.timezone(str(rootfs), "Europe/Berlin", os.getuid())
    assert os.readlink(rootfs / "etc" / "localtime") == str(zones / "Europe" / "Berlin")
    monkeypatch.setattr("backend.services.host_basics.time_zone", lambda: "Europe/Berlin")
    lxc_guest.timezone(str(rootfs), "host", os.getuid())
    lxc_guest.timezone(str(rootfs), "Mars/Base", os.getuid())  # not known here: left as it is
    assert (rootfs / "etc" / "timezone").read_text() == "Europe/Berlin\n"


def test_a_fifo_the_machine_left_for_its_interfaces_file_never_holds_a_start(tmp_path, owners):
    """lxcsec-1: root reads the first line of the machine's own /etc/network/interfaces before a start. A FIFO the
    machine's root left there must not hold root (the door's start) waiting for a writer that never comes."""
    import threading

    rootfs = _guest(tmp_path, networkd=False)
    fifo = rootfs / "etc" / "network" / "interfaces"
    os.mkfifo(fifo)
    run = threading.Thread(target=lxc_guest.write_all, args=(str(rootfs), r.checked_spec(_spec()), os.getuid()))
    run.start()
    run.join(5)
    held = run.is_alive()
    if held:  # let the old code go: a writer opens and closes the FIFO
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        run.join(5)
    assert not held
    nics = o.check_nics([_nic(name="eth0", network="nat")], r.check_network)
    lxc_guest.write_all(str(rootfs), r.checked_spec(_spec(nics=nics)), os.getuid())
    assert fifo.is_file() and "iface eth0 inet dhcp" in fifo.read_text()  # replaced by Kiboto's file
