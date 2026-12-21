"""lxc-1: the rules for light machines (LXC containers): names, choices, the unprivileged account
range, and the one way their configuration is written. LXC reads every line of the configuration
as an order, so a value that smuggles in a newline or a second key must be refused, never copied."""

import pytest

from backend.services import lxc_rules as r
from backend.services.lxc_rules import Refused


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


def _all_there(path):
    return True


BASE = 1_048_576  # a whole slice from the floor


# ---- names and choices


@pytest.mark.parametrize("name", ["a", "web-1", "x" * 40, "0db", "a-b-c"])
def test_good_names(name):
    assert r.check_name(name) == name


@pytest.mark.parametrize(
    "name",
    ["", "-a", "a-", "Web", "x" * 41, "a_b", "a.b", "a b", "a\nlxc.idmap = u 0 0 1", "../etc", "a=b", 5, None],
)
def test_bad_names_are_refused(name):
    with pytest.raises(Refused):
        r.check_name(name)


def test_a_spec_needs_exactly_its_keys_each_checked():
    assert r.checked_spec(_spec())["name"] == "web-1"
    with pytest.raises(Refused, match="exactly"):
        r.checked_spec({**_spec(), "lxc.apparmor.profile": "unconfined"})
    with pytest.raises(Refused, match="exactly"):
        r.checked_spec({k: v for k, v in _spec().items() if k != "nesting"})
    for bad in (
        {"distro": "gentoo"},
        {"release": "trixie\nlxc.include = /etc/x"},
        {"cpus": 0},
        {"cpus": True},
        {"cpus": "2"},
        {"memory_mb": 64},
        {"network": "lxcbr0"},
        {"network": "br0 extra"},
        {"network": "a" * 16},
        {"nesting": "yes"},
        {"autostart": 1},
    ):
        with pytest.raises(Refused):
            r.checked_spec(_spec(**bad))


def test_changes_touch_only_what_may_change():
    got = r.changed_spec(_spec(), {"cpus": 4, "autostart": True})
    assert got["cpus"] == 4 and got["autostart"] is True and got["name"] == "web-1"
    for bad in ({"name": "other"}, {"distro": "alpine"}, {"rootfs": "/"}, ["cpus"]):
        with pytest.raises(Refused):
            r.changed_spec(_spec(), bad)


@pytest.mark.parametrize(
    "path",
    [
        "relative/x",
        "/",
        "/mnt/a/../b",
        "/mnt/a//b",
        "/mnt/a/",
        "/mnt/a\nlxc.mount.entry = / host none bind 0 0",
        "/mnt/a\tb",
        "/mnt/a\\040b",
        "/mnt/a#b",
        "/mnt/a=b",
        "/mnt/" + "x" * 1030,
        "/mnt/a\x00b",
        None,
    ],
)
def test_bad_folders_are_refused(path):
    with pytest.raises(Refused):
        r.check_folder(path)


def test_shares_are_checked_and_named_once():
    got = r.check_shares([{"path": "/mnt/tank/Family photos", "target": "photos"}])
    assert got == [{"path": "/mnt/tank/Family photos", "target": "photos", "read_only": True}]  # read-only unless said
    for bad in (
        "nope",
        [{"path": "/mnt/a", "target": "x", "mode": "rw"}],
        [{"path": "/mnt/a", "target": "../etc"}],
        [{"path": "/mnt/a", "target": "x y"}],
        [{"path": "/mnt/a", "target": "x"}, {"path": "/mnt/b", "target": "X"}],
        [{"path": "/mnt/a", "target": "x", "read_only": "no"}],
        [{"path": f"/mnt/{i}", "target": f"t{i}"} for i in range(r.MAX_SHARES + 1)],
    ):
        with pytest.raises(Refused):
            r.check_shares(bad)


def test_serials_are_the_image_servers_stamps():
    assert r.check_serial("20261218_05:24") == "20261218_05:24"
    for bad in ("20261218", "20261218_05:24\n", "../x", 1):
        with pytest.raises(Refused):
            r.check_serial(bad)


# ---- the unprivileged account range


def test_each_container_gets_its_own_slice_and_never_root():
    assert r.idmap(BASE, 0) == [f"u 0 {BASE} 65536", f"g 0 {BASE} 65536"]
    assert r.idmap(BASE, 3) == [f"u 0 {BASE + 3 * 65536} 65536", f"g 0 {BASE + 3 * 65536} 65536"]
    for base, index in ((0, 0), (100000, 0), (BASE + 1, 0), (BASE, -1), (BASE, r.SLICES), (BASE, True)):
        with pytest.raises(Refused):
            r.idmap(base, index)


def test_the_range_is_found_free_and_read_back():
    taken = "root:100000:65536\nsam:165536:65536\nold:1000000:200000\n"
    base = r.free_base(taken, "")
    assert base % r.SLICE == 0 and base >= 1_200_000
    end = base + r.SLICE * r.SLICES
    assert all(not (s < end and s + c > base) for _w, s, c in r._ranges(taken))
    assert r.own_range(taken) is None
    mine = taken + f"{r.LXC_USER}:{base}:{r.SLICE * r.SLICES}\n"
    assert r.own_range(mine) == (base, r.SLICE * r.SLICES)
    assert r.own_range(f"{r.LXC_USER}:100000:65536\n") is None  # below the floor or too small: not ours
    assert r.free_base("") == r.ID_FLOOR
    with pytest.raises(Refused):
        r.free_base(f"x:{r.ID_FLOOR}:{(1 << 32) - r.ID_FLOOR}\n")


def test_a_range_is_covered_only_by_one_line_of_that_account():
    text = f"root:100000:65536\nroot:{BASE}:{r.SLICE * r.SLICES}\nsam:{BASE}:{r.SLICE * r.SLICES * 2}\n"
    assert r.covers(text, "root", BASE, r.SLICE * r.SLICES)
    assert not r.covers(text, "root", BASE, r.SLICE * r.SLICES + 1)
    assert not r.covers(text, "root", BASE - 1, 2)
    assert not r.covers(f"kiboto-lxc:{BASE}:{r.SLICE * r.SLICES}\n", "root", BASE, r.SLICE * r.SLICES)


# ---- the configuration file


def test_the_config_is_built_only_from_known_keys():
    shares = [{"path": "/mnt/tank/Family photos", "target": "photos", "read_only": True}]
    text = r.build_config(
        _spec(shares=shares, autostart=True), "/mnt/tank/lxc/web-1", BASE, 1, "br0", exists=_all_there
    )
    pairs = r.parse_config(text)
    assert {k for k, _v in pairs} <= r.KEYS
    assert ("lxc.rootfs.path", "dir:/mnt/tank/lxc/web-1") in pairs
    assert ("lxc.idmap", f"u 0 {BASE + 65536} 65536") in pairs
    assert ("lxc.net.0.link", "br0") in pairs
    assert ("lxc.cgroup2.memory.max", str(1024 * 1024 * 1024)) in pairs
    assert ("lxc.cgroup2.cpu.max", "200000 100000") in pairs
    assert ("lxc.start.auto", "1") in pairs
    mount = dict((k, v) for k, v in pairs if k == "lxc.mount.entry")["lxc.mount.entry"]
    assert mount == "/mnt/tank/Family\\040photos mnt/photos none bind,create=dir,idmap=container,nosuid,nodev,ro 0 0"
    incs = [v for k, v in pairs if k == "lxc.include"]
    assert incs == ["/usr/share/lxc/config/debian.common.conf", "/usr/share/lxc/config/debian.userns.conf"]
    assert text.count("\n") == len(pairs) + 1  # one comment, then one line per setting


def test_a_read_write_share_and_docker_inside():
    shares = [{"path": "/mnt/tank/work", "target": "work", "read_only": False}]
    text = r.build_config(_spec(shares=shares, nesting=True), "/x/lxc/web-1", BASE, 0, r.NAT_BRIDGE, exists=_all_there)
    assert "idmap=container,nosuid,nodev 0 0" in text and ",ro " not in text
    assert "lxc.include = /usr/share/lxc/config/nesting.conf" in text
    assert "lxc.net.0.link = lxcbr0" in text


def test_lxcs_own_files_are_used_where_a_system_has_none():
    there = {"/usr/share/lxc/config/common.conf", "/usr/share/lxc/config/userns.conf"}
    assert r.includes("rockylinux", False, exists=there.__contains__) == sorted(there)
    with pytest.raises(Refused, match="nesting"):
        r.includes("rockylinux", True, exists=there.__contains__)
    with pytest.raises(Refused):
        r._include("../../etc/shadow", "/usr/share/lxc/config", _all_there)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("lxc.apparmor.profile", "unconfined"),
        ("lxc.apparmor.profile", "lxc-container-default-with-nesting"),
        ("lxc.apparmor.allow_nesting", "0"),
        ("lxc.apparmor.allow_incomplete", "1"),
        ("lxc.apparmor.raw", "mount,"),
        ("lxc.apparmor.raw", "mount options=(rw, move) -> /**, mount,"),
        ("lxc.apparmor.raw", "capability sys_admin,"),
        ("lxc.cap.drop", ""),
        ("lxc.hook.pre-start", "/bin/sh"),
        ("lxc.idmap", "u 0 0 65536\nlxc.idmap = g 0 0 65536"),
        ("lxc.uts.name", "x\rlxc.include = /etc/x"),
        ("lxc.uts.name", " padded"),
        ("lxc.uts.name", ""),
    ],
)
def test_a_line_is_one_known_key_and_one_line(key, value):
    with pytest.raises(Refused):
        r.line(key, value)


def test_config_injection_through_every_value_is_refused():
    attempts = [
        _spec(name="x\nlxc.apparmor.profile = unconfined"),
        _spec(release="trixie\nlxc.mount.entry = / host none bind 0 0"),
        _spec(network="br0\nlxc.cap.drop ="),
        _spec(shares=[{"path": "/mnt/a\nlxc.idmap = u 0 0 65536", "target": "a"}]),
        _spec(shares=[{"path": "/mnt/a", "target": "a\nlxc.hook.pre-start = /bin/sh"}]),
        _spec(shares=[{"path": "/mnt/a b none bind,rw 0 0 #", "target": "a"}]),
        _spec(shares=[{"path": "/mnt/a=lxc.include", "target": "a"}]),
    ]
    for spec in attempts:
        with pytest.raises(Refused):
            r.build_config(spec, "/x/lxc/web-1", BASE, 0, r.NAT_BRIDGE, exists=_all_there)
    for rootfs in ("relative", "/x/../etc", "/x/lxc/web-1\nlxc.include = /etc/x"):
        with pytest.raises(Refused):
            r.build_config(_spec(), rootfs, BASE, 0, r.NAT_BRIDGE, exists=_all_there)
    with pytest.raises(Refused):
        r.build_config(_spec(), "/x/lxc/web-1", BASE, 0, "br0\nlxc.include = /etc/x", exists=_all_there)


def test_apparmor_lines_come_last_and_only_from_the_fixed_list():
    plain = r.build_config(_spec(), "/x/lxc/web-1", BASE, 0, r.NAT_BRIDGE, exists=_all_there)
    assert "apparmor" not in plain  # Companion: LXC's own choice
    text = r.build_config(_spec(), "/x/lxc/web-1", BASE, 0, r.NAT_BRIDGE, exists=_all_there, apparmor=True)
    assert r.parse_config(text)[-2] == ("lxc.apparmor.profile", "generated") and "allow_nesting" not in text
    nested = r.build_config(_spec(nesting=True), "/x/lxc/web-1", BASE, 0, "br0", exists=_all_there, apparmor=True)
    pairs = r.parse_config(nested)
    assert pairs[-2:] == [("lxc.apparmor.profile", "generated"), ("lxc.apparmor.allow_nesting", "1")]
    # after nesting.conf, which names a profile of its own: the last value is the one LXC keeps
    assert pairs.index(("lxc.include", "/usr/share/lxc/config/nesting.conf")) < len(pairs) - 2
    assert "lxc.apparmor.raw" not in nested  # nesting's own rules already allow every mount


def test_without_docker_inside_systemd_may_move_its_own_mounts():
    """Debian 13's tmp.mount, run-lock.mount and dev-mqueue.mount move a tmpfs into place: the
    generated profile refuses `mount flags="rw, move"` unless this one fixed rule is added."""
    text = r.build_config(_spec(), "/x/lxc/web-1", BASE, 0, r.NAT_BRIDGE, exists=_all_there, apparmor=True)
    raw = [v for k, v in r.parse_config(text) if k == "lxc.apparmor.raw"]
    assert raw == ["mount options=(rw, move) -> /**,"]
    assert r.parse_config(text)[-1] == ("lxc.apparmor.raw", "mount options=(rw, move) -> /**,")
    assert r.line("lxc.apparmor.raw", r.MOVE_MOUNTS) == "lxc.apparmor.raw = mount options=(rw, move) -> /**,"


def test_the_network_card_address_stays_the_same():
    a = r.hwaddr("web-1")
    assert a == r.hwaddr("web-1") != r.hwaddr("web-2")
    assert a.startswith("00:16:3e:") and int(a.split(":")[3], 16) < 0x80


def test_a_missing_bridge_gives_the_private_network():
    assert r.link_for("nat", ["br0"]) == ("lxcbr0", False)
    assert r.link_for("br0", ["br0"]) == ("br0", False)
    assert r.link_for("br0", []) == ("lxcbr0", True)  # no br0 on this machine: it falls back, as machines do


def test_parse_config_skips_comments_and_blanks():
    assert r.parse_config("# x\n\nlxc.arch = linux64\n") == [("lxc.arch", "linux64")]
