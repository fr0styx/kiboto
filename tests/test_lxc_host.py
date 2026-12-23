"""lxc-1: the root side of light machines (lxc_host), with every program it starts replaced by a
recorder (lxc-create, lxc-start, systemd-run, zfs, btrfs...). It runs in the host door on Kiboto OS
and in Kiboto itself in Companion. Paths come only from root's own records; the disk lives in the
pool's own kind of space; a container is always unprivileged; a missing bridge falls back to the
private network; the door takes only exactly-typed arguments and refuses what lxc_rules refuses."""

import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import fsutil, runtime
from backend.services import (
    host_door,
    lxc_disks,
    lxc_host,
    lxc_images,
    lxc_machines,
    lxc_options,
    lxc_rules,
    lxc_update,
)
from backend.services.lxc_rules import Refused


class Run:
    """The programs' stand-in: answers by the first words of a command; records every command."""

    def __init__(self):
        self.calls, self.answers = [], {}

    def answer(self, prefix, rc=0, out=""):
        self.answers[tuple(prefix)] = (rc, out)

    def __call__(self, cmd, timeout=120):
        self.calls.append(list(cmd))
        for n in range(len(cmd), 0, -1):
            if tuple(cmd[:n]) in self.answers:
                rc, out = self.answers[tuple(cmd[:n])]
                return subprocess.CompletedProcess(cmd, rc, out, "boom" if rc else "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def named(self, word):
        return [c for c in self.calls if c[0] == word]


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


@pytest.fixture
def box(tmp_path, monkeypatch):
    """A machine: Kiboto OS, an empty lxcpath, subuid files, a pool mounted at <tmp>/tank."""
    lxc = tmp_path / "lxc"
    pool = tmp_path / "tank"
    pool.mkdir()
    (tmp_path / "subuid").write_text("root:100000:65536\n")
    (tmp_path / "subgid").write_text("root:100000:65536\n")
    mounts = tmp_path / "mountinfo"
    mounts.write_text(f"40 1 0:50 / {pool} rw,relatime - ext4 /dev/sdb1 rw\n")
    monkeypatch.setattr(lxc_host, "OS_LXCPATH", str(lxc))
    monkeypatch.setattr(lxc_host, "SUBUID", str(tmp_path / "subuid"))
    monkeypatch.setattr(lxc_host, "SUBGID", str(tmp_path / "subgid"))
    monkeypatch.setattr(lxc_host, "MOUNTINFO", str(mounts))
    monkeypatch.setattr(lxc_host, "LXC_NET_DEFAULTS", str(tmp_path / "lxc-net"))
    monkeypatch.setattr(lxc_host, "NET_DIR", str(tmp_path / "net"))
    monkeypatch.setattr(lxc_host, "LXC_NET_COPY", str(tmp_path / "kiboto-lxc-net"))
    monkeypatch.setattr(lxc_host, "CGROUP", str(tmp_path / "cgroup"))
    monkeypatch.setattr(lxc_host, "CLEAN_MOUNTS", str(tmp_path / "clean"))
    monkeypatch.setattr(lxc_host, "IPV6_CONF", str(tmp_path / "ipv6conf"))
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(lxc_host, "_ensure_user", lambda: None)
    monkeypatch.setattr(lxc_host, "_bridges", lambda: ["br0"])
    monkeypatch.setattr(lxc_rules, "includes", lambda distro, nesting, *a, **k: ["/usr/share/lxc/config/common.conf"])
    root = str(tmp_path)
    monkeypatch.setattr(
        fsutil, "in_storage", lambda p: os.path.realpath(p) if os.path.realpath(p).startswith(root) else None
    )
    run = Run()
    monkeypatch.setattr(lxc_host, "_run", run)
    images = {"asked": []}

    def signed_index(work, keyring, fetch, r):
        images["asked"].append("index")
        return [{"distro": "debian", "release": "trixie", "serial": "20261218_05:24", "path": "/images/x/"}]

    def download(entry, work, keyring, fetch, r):
        images["asked"].append(entry["serial"])
        for f in lxc_images.FILES:
            Path(work, f).write_bytes(b"x")
        return {f: os.path.join(work, f) for f in lxc_images.FILES}

    monkeypatch.setattr(lxc_images, "signed_index", signed_index)
    monkeypatch.setattr(lxc_images, "download", download)
    return {"tmp": tmp_path, "lxc": lxc, "pool": str(pool), "run": run, "images": images, "mounts": mounts}


def _made(box, **kw):
    return lxc_host.create_here(_spec(**kw), box["pool"], "20261218_05:24")


# ---- making one


def test_a_new_container_is_unprivileged_with_roots_own_record(box):
    got = _made(box)
    assert got["name"] == "web-1" and got["pool"] == box["pool"]
    rec = json.loads((box["lxc"] / "web-1" / "kiboto.json").read_text())
    assert rec["disk"] == {"rootfs": f"{box['pool']}/lxc/web-1", "backing": "dir", "dataset": ""}
    assert rec["id_index"] == 0 and rec["id_base"] >= lxc_rules.ID_FLOOR
    sub = (box["tmp"] / "subuid").read_text().splitlines()
    assert sub[0] == "root:100000:65536" and sub[1] == f"kiboto-lxc:{rec['id_base']}:{65536 * 64}"
    assert sub[2] == f"root:{rec['id_base']}:{65536 * 64}"  # lxc-start runs as root: newuidmap asks root's lines
    assert (box["tmp"] / "subgid").read_text() == (box["tmp"] / "subuid").read_text()
    (create,) = box["run"].named("lxc-create")
    assert (
        create[:4] == ["lxc-create", "-n", "web-1", "-P"]
        and "-t" in create
        and create[create.index("-t") + 1] == "local"
    )
    assert create[create.index("--dir") + 1] == f"{box['pool']}/lxc/web-1"
    pairs = lxc_rules.parse_config((box["lxc"] / "web-1" / "config").read_text())
    assert {k for k, _v in pairs} <= lxc_rules.KEYS
    assert ("lxc.idmap", f"u 0 {rec['id_base']} 65536") in pairs
    assert oct(os.stat(box["lxc"] / "web-1" / "kiboto.json").st_mode & 0o777) == "0o600"
    assert box["images"]["asked"] == ["index", "20261218_05:24"]


def test_the_second_gets_the_next_slice_and_the_same_range(box):
    _made(box)
    _made(box, name="db")
    a = json.loads((box["lxc"] / "web-1" / "kiboto.json").read_text())
    b = json.loads((box["lxc"] / "db" / "kiboto.json").read_text())
    assert (a["id_index"], b["id_index"]) == (0, 1) and a["id_base"] == b["id_base"]
    assert (box["tmp"] / "subuid").read_text().count("kiboto-lxc") == 1


def test_two_makes_at_once_get_slices_of_their_own(box, monkeypatch):
    """The second make starts while the first downloads (no record of the first yet)."""
    download = lxc_images.download
    inner = {}

    def first_download(entry, work, keyring, fetch, r):
        monkeypatch.setattr(lxc_images, "download", download)
        inner["db"] = _made(box, name="db")
        return download(entry, work, keyring, fetch, r)

    monkeypatch.setattr(lxc_images, "download", first_download)
    _made(box)
    a = json.loads((box["lxc"] / "web-1" / "kiboto.json").read_text())
    b = json.loads((box["lxc"] / "db" / "kiboto.json").read_text())
    assert inner["db"]["name"] == "db" and {a["id_index"], b["id_index"]} == {0, 1}
    assert not lxc_host._RESERVED


def test_a_failed_make_frees_its_slice(box):
    box["run"].answer(["lxc-create"], rc=1)
    with pytest.raises(RuntimeError):
        _made(box)
    assert not lxc_host._RESERVED
    box["run"].answer(["lxc-create"], rc=0)
    _made(box, name="db")
    assert json.loads((box["lxc"] / "db" / "kiboto.json").read_text())["id_index"] == 0


def test_a_range_written_before_roots_gets_roots_line_once(box):
    mine = f"kiboto-lxc:{lxc_rules.ID_FLOOR}:{65536 * 64}\n"
    for f in ("subuid", "subgid"):
        (box["tmp"] / f).write_text("root:100000:65536\n" + mine)
    assert lxc_host.id_base() == lxc_rules.ID_FLOOR
    want = "root:100000:65536\n" + mine + f"root:{lxc_rules.ID_FLOOR}:{65536 * 64}\n"
    assert (box["tmp"] / "subuid").read_text() == want == (box["tmp"] / "subgid").read_text()
    assert lxc_host.id_base() == lxc_rules.ID_FLOOR
    assert (box["tmp"] / "subuid").read_text() == want  # written once


def test_a_taken_name_or_a_kept_disk_is_refused(box):
    _made(box)
    with pytest.raises(Refused, match="already there"):
        _made(box)
    os.makedirs(f"{box['pool']}/lxc/kept")
    with pytest.raises(Refused, match="kept from before"):
        _made(box, name="kept")
    assert not (box["lxc"] / "kept").exists()  # nothing left behind


def test_a_failed_make_leaves_nothing(box):
    box["run"].answer(["lxc-create"], rc=1)
    with pytest.raises(RuntimeError, match="lxc-create"):
        _made(box)
    assert not (box["lxc"] / "web-1").exists() and not os.path.exists(f"{box['pool']}/lxc/web-1")


def test_a_pool_must_be_a_mount_in_storage_and_no_link(box, tmp_path):
    for bad in ("/etc", str(tmp_path / "elsewhere"), "relative", box["pool"] + "/", box["pool"] + "/../tank"):
        with pytest.raises(Refused, match="pool"):
            lxc_host.create_here(_spec(), bad, "20261218_05:24")
    link = tmp_path / "link"
    link.symlink_to(box["pool"])
    with pytest.raises(Refused):
        lxc_host.create_here(_spec(), str(link), "20261218_05:24")


def test_shared_folders_must_be_real_folders_in_storage(box, tmp_path):
    (tmp_path / "tank" / "photos").mkdir()
    (tmp_path / "tank" / "sneaky").symlink_to("/etc")
    ok = [{"path": str(tmp_path / "tank" / "photos"), "target": "photos", "read_only": True}]
    _made(box, shares=ok)
    for bad in ("/etc", str(tmp_path / "tank" / "sneaky"), str(tmp_path / "tank" / "none")):
        with pytest.raises(Refused):
            _made(box, name="b", shares=[{"path": bad, "target": "x", "read_only": True}])


def test_zfs_pools_get_a_dataset_of_their_own(box):
    box["mounts"].write_text(
        f"40 1 0:50 / {box['pool']} rw - zfs tank rw\n41 40 0:51 / {box['pool']}/lxc rw - zfs tank/lxc rw\n"
    )
    box["run"].answer(["zfs", "get", "-H", "-o", "value", "mountpoint", "tank/lxc"], out=f"{box['pool']}/lxc\n")
    box["run"].answer(
        ["zfs", "get", "-H", "-o", "value", "mountpoint", "tank/lxc/web-1"], out=f"{box['pool']}/lxc/web-1\n"
    )
    rec_disk = lxc_host.make_disk("web-1", box["pool"])
    assert rec_disk == {"rootfs": f"{box['pool']}/lxc/web-1", "backing": "zfs", "dataset": "tank/lxc/web-1"}
    assert ["zfs", "create", "tank/lxc"] in box["run"].calls and ["zfs", "create", "tank/lxc/web-1"] in box["run"].calls
    lxc_host.drop_disk(rec_disk, "web-1")
    assert box["run"].calls[-1] == ["zfs", "destroy", "-r", "tank/lxc/web-1"]


def test_a_zfs_dataset_that_lands_elsewhere_is_taken_back(box):
    box["mounts"].write_text(
        f"40 1 0:50 / {box['pool']} rw - zfs tank rw\n41 40 0:51 / {box['pool']}/lxc rw - zfs tank/lxc rw\n"
    )
    box["run"].answer(["zfs", "get", "-H", "-o", "value", "mountpoint", "tank/lxc"], out=f"{box['pool']}/lxc\n")
    box["run"].answer(["zfs", "get", "-H", "-o", "value", "mountpoint", "tank/lxc/web-1"], out="/etc\n")
    with pytest.raises(Refused, match="did not land"):
        lxc_host.make_disk("web-1", box["pool"])
    assert ["zfs", "destroy", "tank/lxc/web-1"] in box["run"].calls


def test_a_plain_lxc_folder_on_zfs_is_not_taken_over(box):
    box["mounts"].write_text(f"40 1 0:50 / {box['pool']} rw - zfs tank rw\n")
    os.makedirs(f"{box['pool']}/lxc")
    with pytest.raises(Refused, match="folder of its own"):
        lxc_host.make_disk("web-1", box["pool"])


def test_btrfs_pools_get_a_subvolume(box):
    box["mounts"].write_text(f"40 1 0:50 / {box['pool']} rw - btrfs /dev/sdb rw\n")
    disk = lxc_host.make_disk("web-1", box["pool"])
    assert (
        disk["backing"] == "btrfs" and ["btrfs", "subvolume", "create", f"{box['pool']}/lxc/web-1"] in box["run"].calls
    )
    os.makedirs(disk["rootfs"])  # what btrfs made
    lxc_host.drop_disk(disk, "web-1")
    assert box["run"].calls[-1] == ["btrfs", "subvolume", "delete", f"{box['pool']}/lxc/web-1"]


def _subvolumes(monkeypatch, subvols):
    """Folders in `subvols` read as Btrfs subvolumes: a device of their own, inode 256."""

    def lstat(path):
        real = os.lstat(path)
        owners = [s for s in subvols if path == s or path.startswith(s + "/")]
        dev = 1000 + sorted(subvols).index(max(owners, key=len)) if owners else real.st_dev
        ino = lxc_host.SUBVOLUME_INO if path in subvols else real.st_ino
        return SimpleNamespace(st_dev=dev, st_ino=ino, st_mode=real.st_mode)

    monkeypatch.setattr(lxc_host, "_lstat", lstat)


def test_subvolumes_docker_made_inside_go_first_deepest_first(box, monkeypatch, tmp_path):
    root = f"{box['pool']}/lxc/web-1"
    layers = f"{root}/var/lib/docker/btrfs/subvolumes"
    subs = [f"{layers}/aaa", f"{layers}/bbb", f"{layers}/aaa/nested/ccc"]
    for s in subs:
        os.makedirs(f"{s}/etc")
    outside = tmp_path / "outside"
    (outside / "vol").mkdir(parents=True)
    os.symlink(outside, f"{root}/var/elsewhere")  # a link inside is never walked
    _subvolumes(monkeypatch, {*subs, str(outside / "vol")})
    lxc_host.drop_disk({"rootfs": root, "backing": "btrfs"}, "web-1")
    gone = [c[3] for c in box["run"].calls if c[:3] == ["btrfs", "subvolume", "delete"]]
    assert gone[0] == f"{layers}/aaa/nested/ccc" and set(gone[1:3]) == {f"{layers}/aaa", f"{layers}/bbb"}
    assert gone[3:] == [root]


def test_something_mounted_inside_a_btrfs_disk_is_not_deleted(box, monkeypatch):
    root = f"{box['pool']}/lxc/web-1"
    os.makedirs(f"{root}/mnt/disk")
    _subvolumes(monkeypatch, {f"{root}/mnt/disk"})
    real = lxc_host._lstat
    monkeypatch.setattr(
        lxc_host,
        "_lstat",
        lambda p: SimpleNamespace(**{**vars(real(p)), "st_ino": 7}) if p.endswith("disk") else real(p),
    )
    with pytest.raises(Refused, match="mounted inside"):
        lxc_host.drop_disk({"rootfs": root, "backing": "btrfs"}, "web-1")
    assert not box["run"].named("btrfs")
    link = f"{box['pool']}/lxc/link"
    os.symlink(root, link)
    with pytest.raises(Refused, match="plain folder"):
        lxc_host.drop_disk({"rootfs": link, "backing": "btrfs"}, "link")


def test_only_its_own_disk_is_ever_removed(box, tmp_path):
    for disk in (
        {"rootfs": "/", "backing": "dir"},
        {"rootfs": "/mnt/tank/shares", "backing": "dir"},
        {"rootfs": "/mnt/tank/lxc/other", "backing": "dir"},
        {"rootfs": "/mnt/tank/lxc/web-1", "backing": "zfs", "dataset": "tank"},
    ):
        with pytest.raises(Refused):
            lxc_host.drop_disk(disk, "web-1")
    real = tmp_path / "tank" / "lxc" / "web-1"
    real.mkdir(parents=True)
    (real / "f").write_text("x")
    lxc_host.drop_disk({"rootfs": str(real), "backing": "dir"}, "web-1")
    assert not real.exists()


# ---- running it


def test_kiboto_os_uses_lxcs_generated_apparmor_profile(box):
    """Debian 13's systemd services set up mounts of their own: LXC's default profile refuses them
    (no network), its generated one for containers with their own numbers allows them. Docker inside
    gets the nesting rules, only then."""
    _made(box)
    pairs = lxc_rules.parse_config((box["lxc"] / "web-1" / "config").read_text())
    assert pairs[-2:] == [("lxc.apparmor.profile", "generated"), ("lxc.apparmor.raw", lxc_rules.MOVE_MOUNTS)]
    assert ("lxc.apparmor.allow_nesting", "1") not in pairs
    lxc_host.configure_here("web-1", {"nesting": True})
    pairs = lxc_rules.parse_config((box["lxc"] / "web-1" / "config").read_text())
    assert pairs[-2:] == [("lxc.apparmor.profile", "generated"), ("lxc.apparmor.allow_nesting", "1")]
    assert "lxc.apparmor.raw" not in dict(pairs)


def test_start_runs_it_in_a_unit_of_its_own(box):
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    (box["tmp"] / "net" / "lxcbr0").mkdir(parents=True)
    (box["tmp"] / "lxc-net").write_text(lxc_host.LXC_NET_TEXT)
    lxc_host.start_here("web-1")
    (unit,) = box["run"].named("systemd-run")
    assert unit[unit.index("--unit") + 1] == "kiboto-lxc-web-1" and "Delegate=yes" in unit
    assert unit[unit.index("--") + 1 :] == ["lxc-start", "-F", "-n", "web-1", "-P", str(box["lxc"])]
    assert not box["run"].named("lxc-net") and not [c for c in box["run"].calls if c[:2] == ["systemctl", "enable"]]


def test_the_private_network_is_brought_up_once(box):
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    lxc_host.start_here("web-1")
    assert (box["tmp"] / "lxc-net").read_text() == 'USE_LXC_BRIDGE="true"\n'
    assert ["systemctl", "enable", "--now", "lxc-net.service"] in box["run"].calls


def test_a_missing_bridge_falls_back_to_the_private_network(box, monkeypatch):
    _made(box, network="br7")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    got = lxc_host.start_here("web-1")
    assert got["link"] == "lxcbr0" and got["fell_back"] is True
    assert "lxc.net.0.link = lxcbr0" in (box["lxc"] / "web-1" / "config").read_text()
    monkeypatch.setattr(lxc_host, "_bridges", lambda: ["br0", "br7"])
    got = lxc_host.start_here("web-1")
    assert got["link"] == "br7" and got["fell_back"] is False
    assert "lxc.net.0.link = br7" in (box["lxc"] / "web-1" / "config").read_text()


def test_a_running_one_is_not_started_twice(box):
    _made(box)
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    lxc_host.start_here("web-1")
    assert not box["run"].named("systemd-run")


def test_stop_shuts_down_or_turns_off(box):
    _made(box)
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    lxc_host.stop_here("web-1", False)
    lxc_host.stop_here("web-1", True)
    stops = box["run"].named("lxc-stop")
    assert stops[0][-2:] == ["-t", "60"] and stops[1][-1] == "-k"


def test_delete_keeps_its_disk_when_asked(box):
    _made(box)
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    with pytest.raises(Refused, match="Shut"):
        lxc_host.delete_here("web-1", False)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    assert lxc_host.delete_here("web-1", True) == {"deleted": True, "kept": f"{box['pool']}/lxc/web-1"}
    assert os.path.isdir(f"{box['pool']}/lxc/web-1") and not (box["lxc"] / "web-1").exists()
    _made(box, name="db")
    assert lxc_host.delete_here("db", False) == {"deleted": True, "kept": ""}
    assert not os.path.exists(f"{box['pool']}/lxc/db")


def test_changes_are_checked_and_written_for_the_next_start(box):
    _made(box)
    got = lxc_host.configure_here("web-1", {"cpus": 4, "autostart": True})
    assert got["cpus"] == 4 and got["autostart"] is True
    assert "lxc.cgroup2.cpu.max = 400000 100000" in (box["lxc"] / "web-1" / "config").read_text()
    for bad in ({"name": "x"}, {"cpus": "4"}, {"network": "br0\nlxc.include = /etc/x"}):
        with pytest.raises(Refused):
            lxc_host.configure_here("web-1", bad)
    with pytest.raises(LookupError):
        lxc_host.configure_here("nope", {"cpus": 1})


def test_the_list_reads_roots_records_and_states(box):
    _made(box)
    (box["lxc"] / "junk").mkdir()
    (box["lxc"] / "junk" / "kiboto.json").write_text("{}")  # not a record of a container named junk
    box["run"].answer(["lxc-info", "-n", "web-1", "-P", str(box["lxc"]), "-s", "-H"], out="RUNNING\n")
    box["run"].answer(
        ["lxc-info", "-n", "web-1", "-P", str(box["lxc"]), "-i", "-H"], out="10.0.3.12\nfe80::1\nnot-ip!\n"
    )
    (got,) = lxc_host.list_here()
    assert got["name"] == "web-1" and got["state"] == "running" and got["ips"] == ["10.0.3.12", "fe80::1"]


def test_a_record_with_another_name_is_not_read(box):
    _made(box)
    rec = box["lxc"] / "web-1" / "kiboto.json"
    data = json.loads(rec.read_text())
    data["spec"]["name"] = "other"
    rec.write_text(json.dumps(data))
    assert lxc_host.read_record("web-1") is None
    rec.write_text("not json")
    assert lxc_host.read_record("web-1") is None


def test_mismatched_ranges_are_refused(box):
    (box["tmp"] / "subuid").write_text(f"kiboto-lxc:2000000:{65536 * 64}\n")
    (box["tmp"] / "subgid").write_text("")
    with pytest.raises(Refused, match="different ranges"):
        lxc_host.id_base()


# ---- Companion: no door, Kiboto is root, the disk in the data folder


def test_companion_keeps_the_disk_in_the_data_folder_and_starts_in_the_background(box, monkeypatch, tmp_path):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(lxc_host, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    cg = []
    monkeypatch.setattr(lxc_host, "companion_cgroup", lambda: cg.append(1))
    got = lxc_host.create_here(_spec(), "", "20261218_05:24")
    assert got["pool"] == ""
    rec = json.loads((tmp_path / "data" / "lxc" / "web-1" / "kiboto.json").read_text())
    assert rec["disk"]["rootfs"] == str(tmp_path / "data" / "lxc" / "web-1" / "rootfs")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    lxc_host.start_here("web-1")
    assert not box["run"].named("systemd-run")
    assert ["sh", lxc_host.LXC_NET_COPY, "start"] in box["run"].calls and len(cg) == 2
    (start,) = [c for c in box["run"].calls if "lxc-start" in c]
    assert start[:2] == ["sh", "-c"] and start[2].startswith(
        f"echo $$ > {tmp_path}/cgroup/kiboto-lxc/web-1/cgroup.procs"
    )
    assert start[3:9] == ["sh", "lxc-start", "-d", "-l", "ERROR", "-o"]
    assert start[-4:] == ["-n", "web-1", "-P", str(tmp_path / "data" / "lxc")]
    config = (tmp_path / "data" / "lxc" / "web-1" / "config").read_text()
    assert "apparmor" not in config  # Companion's containers keep LXC's own choice
    assert config.endswith(lxc_host.COMPANION_LINES)
    assert lxc_rules.parse_config(config)[-3:] == [
        ("lxc.cgroup.relative", "1"),
        ("lxc.mount.auto", ""),
        ("lxc.mount.auto", "proc:mixed sys:ro cgroup:mixed"),
    ]
    assert lxc_host.delete_here("web-1", True)["kept"] == ""  # no pool to keep it on


STOCK_LXC_NET = """#!/bin/sh -
start() {
    [ ! -d /sys/class/net/${LXC_BRIDGE} ] && ip link add dev ${LXC_BRIDGE} type bridge
    echo 1 > /proc/sys/net/ipv4/ip_forward
    echo 0 > /proc/sys/net/ipv6/conf/${LXC_BRIDGE}/accept_dad || true
}
"""


def _companion_net(box, monkeypatch, tmp_path, forward):
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    (tmp_path / "lxc-net-stock").write_text(STOCK_LXC_NET)
    (tmp_path / "ip_forward").write_text(forward)
    monkeypatch.setattr(lxc_host, "LXC_NET_SCRIPT", str(tmp_path / "lxc-net-stock"))
    monkeypatch.setattr(lxc_host, "IP_FORWARD", str(tmp_path / "ip_forward"))
    monkeypatch.setattr(lxc_host, "LXC_NET_COPY", str(tmp_path / "kiboto-lxc-net"))


def test_companion_runs_lxc_net_without_writing_to_its_read_only_proc_sys(box, monkeypatch, tmp_path):
    """Docker keeps /proc/sys read-only in Kiboto's container: the stock script stopped at its
    ip_forward write ("cannot create ... Read-only file system", Failed to setup lxc-net) and at the
    IPv6 switches. Forwarding is already on in the container's own network."""
    _companion_net(box, monkeypatch, tmp_path, "1\n")
    lxc_host.ensure_nat()
    assert (tmp_path / "lxc-net").read_text() == 'USE_LXC_BRIDGE="true"\nLXC_IPV6_ENABLE="false"\n'
    copy = (tmp_path / "kiboto-lxc-net").read_text()
    assert '[ "$(cat ' + str(tmp_path / "ip_forward") + ')" = 1 ] || echo 1 > ' in copy
    assert copy.replace(lxc_host.companion_script(STOCK_LXC_NET), "") == ""  # nothing else changed
    assert box["run"].calls[-1] == ["sh", str(tmp_path / "kiboto-lxc-net"), "start"]
    assert (tmp_path / "kiboto-lxc-net").stat().st_mode & 0o777 == 0o700
    assert lxc_host.companion_script("unknown script") == "unknown script"


def test_companion_with_forwarding_off_says_so_and_starts_nothing(box, monkeypatch, tmp_path):
    _companion_net(box, monkeypatch, tmp_path, "0\n")
    with pytest.raises(Refused, match="IP forwarding off"):
        lxc_host.ensure_nat()
    assert not [c for c in box["run"].calls if c[:1] == ["sh"]]


def test_companion_makes_room_for_a_container_with_its_own_user_namespace(box, tmp_path, monkeypatch):
    """lxc-start inside Docker: the kernel lets a user namespace mount its own proc and sysfs only
    when whole ones are visible (Docker hides parts of /proc and /sys), and LXC sets IPv6 switches
    on the host side of each link under /proc/sys, which Docker keeps read-only."""
    (tmp_path / "ipv6conf").mkdir()
    monkeypatch.setattr(lxc_host.os, "access", lambda p, m: not str(p).endswith("ipv6conf"))
    lxc_host.companion_room()
    clean, conf = str(tmp_path / "clean"), str(tmp_path / "ipv6conf")
    assert (tmp_path / "cgroup" / "kiboto-lxc").is_dir()
    assert box["run"].calls == [
        ["mount", "-t", "proc", "-o", "nosuid,nodev,noexec", "proc", f"{clean}/proc"],
        ["mount", "-t", "sysfs", "sysfs", f"{clean}/sys"],
        ["mount", "--bind", conf, conf],
        ["mount", "-o", "remount,bind,rw", conf],
    ]
    with open(box["mounts"], "a") as f:  # once mounted, never again
        for where in (f"{clean}/proc", f"{clean}/sys", conf):
            f.write(f"50 40 0:60 / {where} rw,relatime - x x rw\n")
    box["run"].calls.clear()
    lxc_host.companion_room()
    assert box["run"].calls == []


def test_each_companion_start_gets_a_fresh_seat_and_a_deleted_machine_takes_its_own(box, tmp_path):
    """After a start LXC turns controllers on in the seat, and cgroup v2 then takes no process
    into it: a second start wrote "I/O error". Empty cgroups LXC left there are taken down first."""
    seat = tmp_path / "cgroup" / "kiboto-lxc" / "web-1"
    (seat / "lxc.pivot").mkdir(parents=True)
    (tmp_path / "cgroup" / "kiboto-lxc" / "other-1").mkdir()
    assert lxc_host.fresh_seat("web-1") == str(seat)
    assert seat.is_dir() and not (seat / "lxc.pivot").exists()
    assert (tmp_path / "cgroup" / "kiboto-lxc" / "cgroup.subtree_control").read_text() == "+cpu +memory +pids"
    lxc_host.drop_seat("web-1")
    assert not seat.exists() and (tmp_path / "cgroup" / "kiboto-lxc" / "other-1").is_dir()


def test_a_seat_still_in_use_says_so_instead_of_starting(box, tmp_path, monkeypatch):
    (tmp_path / "cgroup" / "kiboto-lxc" / "web-1" / "lxc.payload.web-1").mkdir(parents=True)
    real = lxc_host.os.rmdir

    def busy(p):
        if p.endswith("lxc.payload.web-1"):
            raise OSError(16, "Device or resource busy")
        real(p)

    monkeypatch.setattr(lxc_host.os, "rmdir", busy)
    with pytest.raises(RuntimeError, match="still running"):
        lxc_host.fresh_seat("web-1")


def test_kiboto_os_keeps_its_config_without_companions_lines(box):
    _made(box)
    rec = json.loads((box["lxc"] / "web-1" / "kiboto.json").read_text())
    assert not lxc_host.config_text(rec, "lxcbr0").endswith(lxc_host.COMPANION_LINES)
    assert "lxc.cgroup.relative" not in lxc_host.config_text(rec, "lxcbr0")


def test_kiboto_os_keeps_lxcs_own_service_and_its_ipv6(box):
    lxc_host.ensure_nat()
    assert (box["tmp"] / "lxc-net").read_text() == 'USE_LXC_BRIDGE="true"\n'
    assert ["systemctl", "enable", "--now", "lxc-net.service"] in box["run"].calls
    assert not [c for c in box["run"].calls if c[:1] == ["sh"]]


def test_companion_hands_its_own_cgroup_down(tmp_path, monkeypatch):
    cg = tmp_path / "cgroup"
    cg.mkdir()
    (cg / "cgroup.procs").write_text("1\n7\n")
    (cg / "cgroup.subtree_control").write_text("")
    monkeypatch.setattr(lxc_host, "CGROUP", str(cg))
    run = Run()
    monkeypatch.setattr(lxc_host, "_run", run)
    lxc_host.companion_cgroup()
    assert (cg / "kiboto" / "cgroup.procs").read_text() == "7"  # each pid written in turn (the kernel moves them)
    assert (cg / "cgroup.subtree_control").read_text() == "+cpu +memory +pids"
    assert run.calls == []  # writable already: no remount


# ---- the door's operations


@pytest.fixture
def audit(tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))


def test_the_door_takes_exactly_typed_arguments(audit, monkeypatch):
    seen = []
    monkeypatch.setattr(lxc_host, "start_here", lambda name: seen.append(name) or {"name": name})
    assert host_door.handle({"op": "lxc.start", "args": {"name": "web-1"}}, 0)["ok"] is True
    for bad in (
        {"op": "lxc.start", "args": {"name": 5}},
        {"op": "lxc.start", "args": {"name": "web-1", "extra": 1}},
        {"op": "lxc.stop", "args": {"name": "web-1", "force": "yes"}},
        {"op": "lxc.create", "args": {"spec": "{}", "pool": "/mnt/tank", "serial": "x"}},
        {"op": "lxc.delete", "args": {"name": "x" * 65, "keep_disk": False}},
    ):
        assert host_door.handle(bad, 0)["ok"] is False
    assert seen == ["web-1"]


def test_the_door_says_lxc_rules_refusals_as_refusals(audit, box):
    got = host_door.handle({"op": "lxc.start", "args": {"name": "web\nlxc.include"}}, 0)
    assert got["ok"] is False and got["kind"] == "value"
    spec = _spec(name="x\nlxc.apparmor.profile = unconfined")
    got = host_door.handle(
        {"op": "lxc.create", "args": {"spec": spec, "pool": box["pool"], "serial": "20261218_05:24"}}, 0
    )
    assert got["ok"] is False and got["kind"] == "value" and not box["run"].calls
    got = host_door.handle({"op": "lxc.delete", "args": {"name": "nope", "keep_disk": False}}, 0)
    assert got["ok"] is False and got["kind"] == "lookup"


def test_a_shared_folder_swapped_for_a_link_is_not_mounted(box, tmp_path):
    photos = tmp_path / "tank" / "photos"
    photos.mkdir()
    _made(box, shares=[{"path": str(photos), "target": "photos", "read_only": True}])
    photos.rmdir()
    photos.symlink_to("/etc")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    with pytest.raises(Refused, match="not a shared folder"):
        lxc_host.start_here("web-1")
    assert not box["run"].named("systemd-run")


def test_a_broken_one_is_not_deleted_while_its_state_is_unknown(box):
    _made(box)
    box["run"].answer(["lxc-info"], rc=1)
    with pytest.raises(Refused, match="Shut"):
        lxc_host.delete_here("web-1", False)
    assert os.path.isdir(f"{box['pool']}/lxc/web-1")


def test_companions_light_machines_stay_out_of_the_settings_copy():
    from backend.services import backup_engine

    assert not backup_engine._wanted(os.path.join("lxc", "web-1", "rootfs", "etc", "passwd"), 10)
    assert not backup_engine._wanted(os.path.join("lxc-images", "image-key.gpg"), 10)


def test_programs_start_through_the_doors_own_runner(monkeypatch):
    from backend.services import host_basics

    seen = []

    def run(cmd, timeout=20):
        seen.append((list(cmd), timeout))
        return 0, "RUNNING"

    monkeypatch.setattr(host_basics, "run", run)
    done = lxc_host._run(["lxc-info", "-n", "web-1", "-s", "-H"], 15)
    assert (done.returncode, done.stdout, done.stderr) == (0, "RUNNING", "")
    assert seen == [(["lxc-info", "-n", "web-1", "-s", "-H"], 15)]


def test_the_runner_takes_what_the_image_check_passes(monkeypatch):
    # lxc_images.verify calls run(..., capture_output=True, text=True): the first create crashed on it
    from backend.services import host_basics, lxc_host

    monkeypatch.setattr(host_basics, "run", lambda cmd, timeout: (0, "[GNUPG:] GOODSIG"))
    done = lxc_host._run(["gpgv", "x"], timeout=60, capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, "[GNUPG:] GOODSIG")


@pytest.mark.parametrize("bad", ["../kiboto", "a/b", "..", "", "-x"])
def test_a_name_that_is_not_a_machines_never_becomes_a_path(box, bad):
    with pytest.raises(Refused):
        lxc_host.fresh_seat(bad)
    with pytest.raises(Refused):
        lxc_host.drop_seat(bad)
    with pytest.raises(Refused):
        lxc_host._dir_of(bad)


@pytest.fixture
def replacement(box, monkeypatch):
    """Two existing Companion machines on a persistent mount, then a fresh image's /etc."""
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    data = box["tmp"] / "data"
    data.mkdir()
    monkeypatch.setattr(lxc_host, "DATA_DIR", str(data))
    monkeypatch.setattr(lxc_host, "companion_cgroup", lambda: None)
    monkeypatch.setattr(lxc_update, "_pending", None)
    box["run"].answer(["lxc-info"], out="STOPPED")
    ids = [box["tmp"] / f for f in ("subuid", "subgid")]
    for path in ids:
        path.write_text(f"other:{lxc_rules.ID_FLOOR}:65536\n")
    for name in ("web-1", "db-1"):
        lxc_host.create_here(_spec(name=name, autostart=name == "db-1"), "", "20261218_05:24")
    for path in ids:
        path.write_text("other:100000:65536")
    box["run"].calls.clear()
    return data / "lxc", ids, box["run"]


@pytest.mark.parametrize("first", ["start", "create", "boot"])
def test_replacement_reuses_the_saved_range_without_touching_disks(replacement, monkeypatch, first):
    root, ids, run = replacement
    before = lxc_host.read_record("db-1")
    base = before["id_base"]
    assert base > lxc_rules.ID_FLOOR and before["id_index"] == 1
    db = root / "db-1" / "rootfs" / "database"
    db.write_bytes(b"saved data")
    db.chmod(0o640)
    os.link(db, db.with_name("second"))
    db.with_name("current").symlink_to("database")
    original = db.stat()
    ids[1].write_text(f"other:100000:65536\nroot:{base}:{lxc_rules.SLICES * lxc_rules.SLICE}\n")
    if first == "create":
        lxc_host.create_here(_spec(name="new-1"), "", "20261218_05:24")
        assert lxc_host.read_record("new-1")["id_index"] == 2
        assert lxc_host.read_record("new-1")["id_base"] == base
    elif first == "boot":
        monkeypatch.setattr(lxc_machines, "usable", lambda: None)
        monkeypatch.setattr(lxc_machines.vm_household, "start_none", lambda: False)
        monkeypatch.setattr(lxc_machines, "containers", lxc_host.list_here)
        monkeypatch.setattr(lxc_machines, "start", lxc_host.start_here)
        lxc_machines.autostart()
        assert [cmd[-3] for cmd in run.calls if "lxc-start" in cmd] == ["db-1"]
    else:
        lxc_host.start_here("db-1")
    mappings = [p.read_text() for p in ids]
    for text in mappings:
        assert text.startswith("other:100000:65536\n")
        for user in ("root", lxc_rules.LXC_USER):
            assert lxc_rules.covers(text, user, base, lxc_rules.SLICE * lxc_rules.SLICES)
    lxc_host.start_here("db-1")
    assert [p.read_text() for p in ids] == mappings
    assert f"u 0 {base + lxc_rules.SLICE} 65536" in (root / "db-1" / "config").read_text()
    assert db.with_name("current").read_bytes() == b"saved data"
    assert db.samefile(db.with_name("second"))
    assert db.stat()[:7] == original[:7]
    assert not run.named("chown") and not run.named("lxc-destroy")


@pytest.mark.parametrize(
    "fault",
    ["uid", "gid", "duplicate", "different", "malformed", "missing", "linked", "wrong path", "oversized", "no slot"],
)
def test_replacement_fails_closed_before_writing_either_mapping(replacement, fault):
    root, ids, run = replacement
    rec = lxc_host.read_record("db-1")
    disk = root / "db-1" / "rootfs"
    sentinel = disk / "data"
    sentinel.write_text("keep")
    if fault in ("uid", "gid"):
        ids[int(fault == "gid")].write_text(f"other:{rec['id_base'] + 100}:1000")
    elif fault == "missing":
        disk.rename(root / ".offline")
        sentinel = root / ".offline" / "data"
    elif fault == "linked":
        disk.rename(root / ".offline")
        disk.symlink_to(root / ".offline")
    elif fault == "malformed":
        (disk.parent / "kiboto.json").write_text("{")
    else:
        if fault == "no slot":
            del rec["id_index"]
        elif fault == "duplicate":
            rec["id_index"] = 0
        elif fault == "wrong path":
            rec["disk"]["rootfs"] = str(root / "web-1" / "rootfs")
        else:
            rec["id_base"] = (1 << 32) if fault == "oversized" else rec["id_base"] + lxc_rules.SLICE
        lxc_host._write_record(rec)
    original = [p.read_text() for p in ids]
    with pytest.raises(Refused):
        lxc_host.start_here("web-1")
    with pytest.raises(Refused):
        lxc_host.create_here(_spec(name="new-1"), "", "20261218_05:24")
    assert original == [p.read_text() for p in ids]
    assert sentinel.read_text() == "keep" and not run.calls


def test_launch_error_retains_the_first_cause_and_graceful_stop_cannot_kill(replacement):
    _root, _ids, run = replacement
    run.answer(["sh", "-c"], 1, "newuidmap failed" + " logging advice" * 40)
    with pytest.raises(RuntimeError, match="newuidmap failed") as exc:
        lxc_host.start_here("web-1")
    assert len(str(exc.value)) <= 300
    run.answer(["lxc-info"], out="RUNNING")
    lxc_host.stop_here("web-1", False)
    assert "--nokill" in run.named("lxc-stop")[0]


@pytest.mark.parametrize("state", ["RUNNING", "STOPPING", "FROZEN", "unknown"])
def test_cannot_update_or_revert_over_a_live_or_uncertain_guest(replacement, monkeypatch, state):
    from backend.api import system
    from backend.errors import ApiError
    from backend.services import self_updater

    _root, _ids, run = replacement
    run.answer(["lxc-info", "-n", "web-1"], out=state)
    monkeypatch.setattr(system, "machines_first", lambda: pytest.fail("stopped a VM"))
    monkeypatch.setattr(self_updater, "persistent_data", lambda name: "/host/data")
    for restore in (None, "earlier"):
        with pytest.raises(ApiError) as err:
            system._replace_companion("new", "companion", restore)
        assert err.value.status_code == 409 and "web-1" in err.value.detail
        assert err.value.text == {"msg_key": "srv.lxc_off_first", "params": {"name": "web-1"}}
    assert not run.named("lxc-stop")


def test_update_and_guest_mutations_exclude_each_other_through_rollback(replacement):
    root, _ids, _run = replacement

    alive = True

    def launch(data):
        assert data == "/host/data"
        with pytest.raises(Refused):
            lxc_machines.start("web-1")
        return True

    with lxc_update.changing(), pytest.raises(Refused):
        lxc_update.handoff(launch, lambda: "/host/data", lambda: alive)
    with pytest.raises(Refused, match="/app/data"):
        lxc_update.handoff(launch, lambda: None, lambda: alive)
    assert not lxc_update.handoff(lambda data: False, lambda: "/host/data", lambda: alive)
    with lxc_update.disk_lock(str(root.parent), exclusive=True), pytest.raises(Refused):
        lxc_machines.start("web-1")
    assert lxc_update.handoff(launch, lambda: "/host/data", lambda: alive)
    with pytest.raises(Refused):
        lxc_machines.start("db-1")
    alive = False
    with lxc_update.changing():
        assert lxc_update._pending is None


def test_detached_start_reports_only_first_error_and_removes_log(replacement, monkeypatch):
    _root, _ids, run = replacement
    logs = []

    def logged(cmd, timeout):
        if "lxc-start" in cmd:
            path = Path(cmd[cmd.index("-o") + 1])
            assert path.parent.stat().st_mode & 0o077 == 0
            path.write_text(
                "lxc-start db-1 123 ERROR    cgfsng - __cgfsng_delegate_controllers busy\n"
                "lxc-start db-1 123 ERROR    idmap - newgidmap failed\nlxc-start db-1 123 ERROR    later error"
            )
            logs.append(path)
            return subprocess.CompletedProcess(cmd, 1, "", "ABORTING")
        return run(cmd, timeout)

    monkeypatch.setattr(lxc_host, "_run", logged)
    with pytest.raises(RuntimeError, match="newgidmap failed") as exc:
        lxc_host.start_here("db-1")
    assert "later error" not in str(exc.value) and not logs[0].exists()


@pytest.mark.parametrize("restore", [None, "old"])
def test_verified_mount_is_the_one_given_to_the_helper(replacement, monkeypatch, restore):
    from backend.api import system
    from backend.services import self_updater

    actions = []
    monkeypatch.setattr(system, "machines_first", lambda: actions.append("vms"))
    monkeypatch.setattr(self_updater, "persistent_data", lambda name: "/host/data")

    def spawn(*args, verified_data):
        actions.append((args, verified_data))
        return True

    monkeypatch.setattr(self_updater, "spawn_self_updater", spawn)
    assert system._replace_companion("image", "companion", restore)
    assert actions == ["vms", (("image", "companion", 2.5, restore), "/host/data")]


@pytest.mark.parametrize(
    "info,status,active",
    [({}, 404, False), ({}, 503, True), ({"Status": "exited"}, 200, False), ({"Status": "running"}, 200, True)],
)
def test_helper_must_be_gone_before_changes_resume(info, status, active, monkeypatch):
    from backend.services import self_updater

    monkeypatch.setattr(self_updater, "_docker_request", lambda *a, **kw: (status, {"State": info}))
    assert self_updater.helper_active() is active


def test_restore_range_rejects_a_different_allocation_and_invalid_end():
    count = lxc_rules.SLICE * lxc_rules.SLICES
    with pytest.raises(Refused):
        lxc_rules.restore_range(f"kiboto-lxc:{lxc_rules.ID_FLOOR + count}:{count}", lxc_rules.ID_FLOOR)
    with pytest.raises(Refused):
        lxc_rules.restore_range("", (1 << 32) - count)


def test_live_cgroup_limits_and_cpu_sample_reset_on_restart(box, monkeypatch):
    _made(box)
    run = box["run"]
    monkeypatch.setattr(lxc_host, "_samples", {})
    clock = iter([1, 3, 3.2, 4, 5])
    monkeypatch.setattr(lxc_host, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    info = ["lxc-info", "-n", "web-1", "-P", str(box["lxc"])]
    group = ["lxc-cgroup", "-n", "web-1", "-P", str(box["lxc"])]
    run.answer(info + ["-s"], out="RUNNING")
    run.answer(info + ["-p"], out="23")
    run.answer(group + ["memory.current"], out="67108864")
    run.answer(group + ["memory.max"], out="536870912")
    run.answer(group + ["cpu.max"], out="200000 100000")
    run.answer(group + ["cpu.stat"], out="usage_usec 2000000\nuser_usec 12")
    first = lxc_machines._shown(lxc_host.list_here()[0], {})
    assert first["stats"] == {"memory_bytes": 67108864, "limit_bytes": 536870912, "cpus": 2, "cpu_pct": None}
    run.answer(group + ["cpu.stat"], out="usage_usec 3000000")
    assert lxc_host.list_here()[0]["stats"]["cpu_pct"] == 25
    assert lxc_host.list_here()[0]["stats"]["cpu_pct"] == 25
    run.answer(info + ["-p"], out="24")
    assert lxc_host.list_here()[0]["stats"]["cpu_pct"] is None
    run.answer(group + ["cpu.stat"], out="usage_usec 10")
    assert lxc_host.list_here()[0]["stats"]["cpu_pct"] is None
    run.answer(group + ["cpu.max"], out="max 100000")
    run.answer(group + ["memory.current"], rc=1)
    run.answer(group + ["memory.max"], out="bad")
    assert lxc_host.list_here()[0]["stats"] == {}
    run.answer(info + ["-s"], out="STOPPED")
    assert "stats" not in lxc_host.list_here()[0]
    assert not lxc_host._samples


# ---- lxcset-1: the further settings, on root's side


def _config_of(box, name="web-1"):
    return (box["lxc"] / name / "config").read_text()


def test_settings_are_written_for_the_next_start_and_a_disk_is_made_now(box, monkeypatch):
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)  # only root gives a folder to the machine's root
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    before = _config_of(box)
    lxc_host.configure_here("web-1", {"protection": False})
    assert _config_of(box) == before  # a default changes nothing in its file
    got = lxc_host.configure_here(
        "web-1",
        {"swap_mb": 256, "start_order": 2, "disks": [{"path": "/srv/data"}], "hostname": "files"},
    )
    assert got["swap_mb"] == 256 and got["disks"][0]["id"] == "d1" and got["disk_backing"] == "dir"
    text = _config_of(box)
    assert "lxc.start.order = 2" in text and "lxc.uts.name = files" in text
    disk = f"{box['pool']}/lxc/web-1.d1"
    assert os.path.isdir(disk) and f"{disk} srv/data none bind,create=dir,nosuid,nodev 0 0" in text
    record = json.loads((box["lxc"] / "web-1" / lxc_host.RECORD).read_text())
    assert record["extra"]["d1"]["path"] == disk
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    with pytest.raises(Refused, match="Shut"):
        lxc_host.configure_here("web-1", {"disks": []})
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    lxc_host.configure_here("web-1", {"disks": []})
    assert not os.path.exists(disk)


def test_privileged_and_devices_need_roots_own_password_check(box, monkeypatch):
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    monkeypatch.setattr(lxc_host, "privileged_ok", lambda: True)
    with pytest.raises(Refused, match="password"):
        lxc_host.configure_here("web-1", {"privileged": True})
    from backend.services import admin_verifiers

    checked = []

    def check(user_id, password):
        checked.append(user_id)
        if password != "right":
            raise PermissionError("The password is not right.")

    monkeypatch.setattr(admin_verifiers, "check_admin_here", check)
    with pytest.raises(PermissionError):
        lxc_host.configure_admin_here("web-1", {"privileged": True}, "u1", "wrong")
    assert "idmap" in _config_of(box)  # nothing changed
    moved = []
    monkeypatch.setattr(lxc_disks, "shift_all", lambda rec, old, new, mount_of: moved.append((old, new)))
    got = lxc_host.configure_admin_here("web-1", {"privileged": True}, "u1", "right")
    assert got["privileged"] is True and checked == ["u1", "u1"]
    assert moved == [(lxc_rules.ID_FLOOR, 0)] and "lxc.idmap" not in _config_of(box)
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    with pytest.raises(Refused, match="Shut"):
        lxc_host.configure_here("web-1", {"privileged": False})


def test_privileged_is_refused_where_it_cant_be_made_safe(box, monkeypatch):
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    apparmor = box["tmp"] / "apparmor"
    monkeypatch.setattr(lxc_host, "APPARMOR_ON", str(apparmor))
    apparmor.write_text("N\n")
    assert lxc_host.privileged_ok() is False
    with pytest.raises(Refused, match="AppArmor"):
        lxc_host.configure_here("web-1", {"privileged": True}, admin=True)
    apparmor.write_text("Y\n")
    assert lxc_host.privileged_ok() is True
    monkeypatch.setattr(lxc_host, "companion", lambda: True)
    assert lxc_host.privileged_ok() is False
    with pytest.raises(Refused, match="Kiboto OS"):
        lxc_host._risky_ok(lxc_rules.checked_spec(_spec(devices=[{"path": "/dev/ttyUSB0"}])))


def test_a_start_writes_the_files_inside_and_sets_rate_limits(box, monkeypatch):
    _made(box, network="br0")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    common = box["tmp"] / "common.seccomp"
    common.write_text("2\nblacklist\n")
    monkeypatch.setattr(lxc_disks, "SEC_COMMON", str(common))
    monkeypatch.setattr(lxc_host, "RATE_WAIT", 0.0)
    nics = [{"network": "br0", "name": "eth0", "rate_mbps": 20}, {"network": "nat", "name": "eth1"}]
    lxc_host.configure_here("web-1", {"nics": nics, "keyctl": False, "stop_timeout": 120})
    written = []
    monkeypatch.setattr(lxc_host.lxc_guest, "write_all", lambda rootfs, spec, owner: written.append(owner))
    lxc_host.start_here("web-1")
    text = _config_of(box)
    assert "lxc.net.0.link = br0" in text and "lxc.net.1.link = lxcbr0" in text  # the private network too
    assert f"lxc.seccomp.profile = {box['lxc']}/web-1/seccomp" in text
    assert ["systemctl", "enable", "--now", "lxc-net.service"] in box["run"].calls
    assert written == [lxc_rules.ID_FLOOR]
    tc = box["run"].named("tc")
    pair = lxc_options.pair_name("web-1", 0)
    assert tc[0][:8] == ["tc", "qdisc", "replace", "dev", pair, "root", "tbf", "rate"] and tc[0][8] == "20mbit"
    assert len(tc) == 3 and all(pair in c for c in tc)
    (unit,) = box["run"].named("systemd-run")
    assert "TimeoutStopSec=150" in unit and any(p.endswith("-t 120") for p in unit)
    box["run"].answer(["lxc-info"], out="RUNNING\n")
    lxc_host.stop_here("web-1", False)
    assert box["run"].named("lxc-stop")[-1][-2:] == ["-t", "120"]


def test_a_vlan_needs_a_bridge_that_filters_vlans(box, monkeypatch):
    _made(box, network="br0")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    lxc_host.configure_here("web-1", {"nics": [{"network": "br0", "name": "eth0", "vlan": 20}]})
    with pytest.raises(Refused, match="VLAN"):
        lxc_host.start_here("web-1")
    assert not box["run"].named("systemd-run")
    flag = box["tmp"] / "net" / "br0" / "bridge"
    flag.mkdir(parents=True)
    (flag / "vlan_filtering").write_text("1\n")
    lxc_host.start_here("web-1")
    assert "lxc.net.0.veth.vlan.id = 20" in _config_of(box)


def test_a_failed_rate_limit_is_said_and_the_machine_runs(box, monkeypatch, caplog):
    _made(box, network="br0")
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    box["run"].answer(["tc"], rc=1, out="no such device")
    monkeypatch.setattr(lxc_host, "RATE_WAIT", 0.0)
    lxc_host.configure_here("web-1", {"nics": [{"network": "br0", "name": "eth0", "rate_mbps": 5}]})
    lxc_host.start_here("web-1")
    assert len(box["run"].named("tc")) == 1 and box["run"].named("systemd-run")


def test_a_protected_machine_is_not_deleted(box, monkeypatch):
    monkeypatch.setattr(os, "chown", lambda *a, **k: None)
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    lxc_host.configure_here("web-1", {"protection": True})
    with pytest.raises(Refused, match="protected"):
        lxc_host.delete_here("web-1", False)
    lxc_host.configure_here("web-1", {"protection": False, "disks": [{"path": "/srv/a"}]})
    lxc_host.delete_here("web-1", False)
    assert not os.path.exists(f"{box['pool']}/lxc/web-1.d1")


def test_the_admin_door_op_checks_types_and_never_writes_the_password(audit, box, monkeypatch, caplog):
    _made(box)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    from backend.services import admin_verifiers

    monkeypatch.setattr(runtime, "managed_host", lambda: True)

    def check(user_id, password):
        raise PermissionError("The password is not right.")

    monkeypatch.setattr(admin_verifiers, "check_admin_here", check)
    secret = "S3cret-pass-word!"
    args = {"name": "web-1", "changes": {"privileged": True}, "user_id": "u1", "password": secret}
    got = host_door.handle({"op": "lxc.configure_admin", "args": args}, 0)
    assert got["ok"] is False
    assert secret not in json.dumps(got) and secret not in caplog.text
    assert secret not in Path(host_door.AUDIT).read_text()
    for bad in ({**args, "password": 5}, {**args, "extra": 1}, {**args, "changes": "x"}):
        assert host_door.handle({"op": "lxc.configure_admin", "args": bad}, 0)["ok"] is False
    # without the admin op, Privileged is refused even by the plain one
    got = host_door.handle({"op": "lxc.configure", "args": {"name": "web-1", "changes": {"privileged": True}}}, 0)
    assert got["ok"] is False and got["kind"] == "value"


# ---- lxcsec-1: security review


@pytest.mark.parametrize(
    "risky", [{"privileged": True}, {"devices": [{"path": "/dev/ttyUSB0"}]}, {"privileged": True, "mknod": True}]
)
def test_a_new_machine_never_gets_privileged_or_devices_without_roots_password_check(box, monkeypatch, risky):
    """Only lxc.configure_admin turns Privileged or a device on, after root checked an administrator's password:
    lxc.create (the web process's word alone) refuses them, before anything is fetched or made."""
    monkeypatch.setattr(lxc_host, "privileged_ok", lambda: True)
    with pytest.raises(Refused, match="settings"):
        _made(box, **risky)
    got = host_door.handle(
        {"op": "lxc.create", "args": {"spec": _spec(**risky), "pool": box["pool"], "serial": "x"}}, 0
    )
    assert got["ok"] is False
    assert box["images"]["asked"] == [] and not (box["lxc"] / "web-1").exists()
    assert not box["run"].named("lxc-create")


def _holding(monkeypatch):
    """door_places.held as root opens a shared folder (here: plainly), each fd recorded."""
    from backend import door_places

    opened = []

    def held(path):
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        opened.append(fd)
        return fd

    monkeypatch.setattr(door_places, "held", held)
    return opened


def _closed(fd):
    try:
        os.fstat(fd)
    except OSError:
        return True
    return False


def test_a_shared_folder_is_mounted_from_the_very_folder_root_looked_at(box, tmp_path, monkeypatch):
    """LXC looks a mount's folder up by its path again and follows a link there. A shared folder swapped for a link
    to a system folder after root's look must never be what the machine gets: root holds the folder open, systemd
    binds that very folder at root's own place in the unit's namespace, the unit checks it, LXC mounts from there."""
    photos = tmp_path / "tank" / "photos"
    photos.mkdir()
    system = tmp_path / "etc"
    system.mkdir()
    _made(box, shares=[{"path": str(photos), "target": "photos", "read_only": False}])
    opened = _holding(monkeypatch)
    real = os.stat(photos)
    seen = {}
    run = box["run"]

    def swap_then_run(cmd, timeout=120):
        if cmd[0] == "systemd-run":  # the folder is swapped for a link after root's look
            photos.rename(tmp_path / "tank" / "photos-moved")
            photos.symlink_to(system)
            binds = [cmd[i + 1] for i, w in enumerate(cmd) if w == "-p" and cmd[i + 1].startswith("BindPaths=")]
            seen["binds"], seen["cmd"] = binds, cmd
            fd = int(binds[0].split(":")[0].rsplit("/", 1)[1])
            st = os.fstat(fd)
            seen["held"] = (st.st_dev, st.st_ino) == (real.st_dev, real.st_ino)
            run.answer(["lxc-info"], out="RUNNING\n")
        return run(cmd, timeout)

    monkeypatch.setattr(lxc_host, "_run", swap_then_run)
    run.answer(["lxc-info"], out="STOPPED\n")
    lxc_host.start_here("web-1")
    place = str(box["lxc"] / "web-1" / "shares" / "0")
    me = os.getpid()
    (fd,) = opened
    assert seen["held"] and seen["binds"] == [f"BindPaths=-/proc/{me}/fd/{fd}:{place}"]
    tail = seen["cmd"][seen["cmd"].index("--") + 1 :]
    start = f"lxc-start -F -n web-1 -P {box['lxc']}"
    assert tail == ["sh", "-c", f"test {place} -ef /proc/{me}/fd/{fd} && exec {start}"]
    mounts = [v for k, v in lxc_rules.parse_config(_config_of(box)) if k == "lxc.mount.entry" and "mnt/photos" in v]
    assert mounts == [f"{place} mnt/photos none bind,create=dir,idmap=container,nosuid,nodev 0 0"]
    assert str(photos) not in _config_of(box)
    assert _closed(fd)  # held only while it starts


def test_a_unit_whose_check_failed_ends_the_wait_and_the_folders_are_let_go(box, tmp_path, monkeypatch, caplog):
    photos, music = tmp_path / "tank" / "photos", tmp_path / "tank" / "music"
    photos.mkdir()
    music.mkdir()
    shares = [{"path": str(photos), "target": "photos", "read_only": True}]
    _made(box, shares=[*shares, {"path": str(music), "target": "music", "read_only": True}])
    opened = _holding(monkeypatch)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    box["run"].answer(["systemctl", "is-active"], out="failed\n")
    lxc_host.start_here("web-1")
    assert len(opened) == 2 and all(_closed(fd) for fd in opened)
    assert "did not start" in caplog.text
    # still stopped while the unit runs: root waits no longer than START_WAIT
    monkeypatch.setattr(lxc_host, "START_WAIT", 0.25)
    box["run"].answer(["systemctl", "is-active"], out="active\n")
    lxc_host.start_here("web-1")
    assert len(box["run"].named("systemctl")) >= 4


def test_a_shared_folder_root_cant_hold_is_not_started_and_nothing_stays_open(box, tmp_path, monkeypatch):
    from backend import door_places

    photos = tmp_path / "tank" / "photos"
    photos.mkdir()
    shares = [{"path": str(photos), "target": "a", "read_only": True}, {"path": str(photos), "target": "b"}]
    _made(box, shares=[{**s, "read_only": True} for s in shares])
    opened = []

    def held(path):
        if opened:
            raise PermissionError("not inside the storage folders")
        opened.append(os.open(path, os.O_RDONLY | os.O_DIRECTORY))
        return opened[-1]

    monkeypatch.setattr(door_places, "held", held)
    box["run"].answer(["lxc-info"], out="STOPPED\n")
    with pytest.raises(Refused, match="not a shared folder"):
        lxc_host.start_here("web-1")
    assert _closed(opened[0]) and not box["run"].named("systemd-run")


def test_companion_mounts_shared_folders_by_their_paths(box, tmp_path, monkeypatch):
    """Companion has no door (Kiboto itself is root there): nothing is held, as before."""
    photos = tmp_path / "tank" / "photos"
    photos.mkdir()
    monkeypatch.setattr(lxc_host, "companion", lambda: True)
    rec = {
        "spec": lxc_rules.checked_spec(_spec(shares=[{"path": str(photos), "target": "photos", "read_only": True}])),
        "disk": {"rootfs": str(tmp_path / "rootfs"), "backing": "dir"},
        "id_base": lxc_rules.ID_FLOOR,
        "id_index": 0,
    }
    text = lxc_host.config_text(rec, lxc_rules.NAT_BRIDGE)
    assert f"lxc.mount.entry = {photos} mnt/photos none" in text
