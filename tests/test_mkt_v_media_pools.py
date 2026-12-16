"""Media pools (mkt-v): drives of any size, each its own ext4, joined by mergerfs, one or two of them
keeping a SnapRAID safety copy. Every command is a stand-in: the door's checks (whole drives the
machine lists, never the system disk, never a drive in use, safety drives at least as large as the
largest drive for files), the files it writes, the runner's reading of SnapRAID's output and its hold
on a mass delete, the nightly plan, Jobs and the routes."""

from __future__ import annotations

import json
import os
import stat
import sys
import time
from types import SimpleNamespace

import pytest

from backend import config, door_places
from backend.hardware import disk_safety
from backend.hardware.pal import media_pool_rules as mr
from backend.hardware.pal import system_disk
from backend.services import host_door, snapraid_pool_door, snapraid_pools, snapraid_runner

TB = 10**12
DRIVES = {"zzb": 6 * TB, "zzc": 4 * TB, "zzd": 6 * TB, "zze": 3 * TB, "zzs": 1 * TB}
# a Sunday, 03:01 on the machine's clock (the schedule counts in local time)
SUNDAY_0301 = time.mktime((2026, 12, 13, 3, 1, 0, 0, 0, -1))


# --- the rules both sides share ----------------------------------------------------------------------
def test_the_plan_refuses_a_small_safety_drive_and_wrong_counts_in_plain_words():
    assert mr.check_plan([("sdb", 6 * TB), ("sdc", 4 * TB)], [("sdd", 6 * TB)]) == []
    small = mr.check_plan([("sdb", 6 * TB), ("sdc", 4 * TB)], [("sde", 3 * TB)])
    assert small == [
        "The safety drive sde (3.0 TB) is smaller than the largest drive for files, sdb (6.0 TB). "
        "Each safety drive must be at least as large as it."
    ]
    assert mr.check_plan([], [("sdd", TB)]) == ["Pick at least one drive for files."]
    assert mr.check_plan([("sdb", TB)], []) == ["Pick one drive for the safety copy."]
    four = [(f"sd{c}", TB) for c in "bcde"]
    assert "A second safety drive is for pools of 5 or more" in mr.check_plan(four, [("sdx", TB), ("sdy", TB)])[0]
    five = [(f"sd{c}", TB) for c in "bcdef"]
    assert mr.check_plan(five, [("sdx", TB), ("sdy", TB)]) == []
    assert mr.check_plan(five, [("sdx", TB), ("sdy", TB), ("sdz", TB)]) == [
        "A media pool takes at most two safety drives."
    ]
    assert mr.check_plan([("sdb", TB)], [("sdb", TB)]) == ["Each drive can be used once."]
    assert mr.space([("a", 4 * TB), ("b", 6 * TB)]) == 10 * TB


def test_unit_names_are_systemds_own_escaping():
    assert mr.unit_name("/srv/kiboto-media/vault/d1") == "srv-kiboto\\x2dmedia-vault-d1.mount"
    assert mr.unit_name("/mnt/storage/My_Pool") == "mnt-storage-My_Pool.mount"
    assert mr.unit_name("/mnt/storage/.x") == "mnt-storage-\\x2ex.mount"


def test_the_config_and_the_units_the_door_writes():
    conf = mr.snapraid_conf("vault", ["d1", "d2"], ["p1", "p2"], root="/m", state_dir="/s")
    assert conf.splitlines()[1:] == [
        "parity /m/vault/p1/snapraid.parity",
        "2-parity /m/vault/p2/snapraid.2-parity",
        "content /s/vault/snapraid.content",
        "content /m/vault/d1/snapraid.content",
        "content /m/vault/d2/snapraid.content",
        "data d1 /m/vault/d1/files/",
        "data d2 /m/vault/d2/files/",
        "exclude *.unrecoverable",
        "exclude /lost+found/",
        "autosave 500",
    ]
    drive = mr.drive_unit("vault", "d1", "1234-abcd", root="/m")
    assert "What=/dev/disk/by-uuid/1234-abcd\nWhere=/m/vault/d1\nType=ext4\nOptions=nosuid,nodev,noatime" in drive
    pool = mr.pool_unit("vault", ["d1", "d2"], "/mnt/storage/vault", root="/m")
    assert "Requires=m-vault-d1.mount m-vault-d2.mount\nAfter=m-vault-d1.mount m-vault-d2.mount" in pool
    assert "What=/m/vault/d1/files:/m/vault/d2/files\nWhere=/mnt/storage/vault\nType=fuse.mergerfs" in pool
    assert "category.create=mfs" in pool and "fsname=kiboto-media-vault,nosuid,nodev" in pool


def test_a_state_file_is_only_read_inside_the_state_folder(tmp_path):
    assert mr.state_path("vault", str(tmp_path)) == str(tmp_path.resolve() / "vault.json")
    for bad in ("../etc/passwd", "a/b", "/abs"):
        assert mr.state_path(bad, str(tmp_path)) == ""
    assert snapraid_pools.state("../x", str(tmp_path)) == {}


# --- the runner reads SnapRAID's own words ---------------------------------------------------------------
DIFF = """Loading state from /x/snapraid.content...
Comparing...
move b1.bin -> b1x.bin
update b2.bin
add c1.bin
remove a1.bin
remove a2.bin

      97 equal
       1 added
       2 removed
       1 updated
       1 moved
       0 copied
       0 restored
There are differences!
"""


def test_progress_counts_and_results_are_read_from_snapraids_output():
    assert snapraid_runner.progress("0%, 0 MB          \r57%, 1234 MB, 80 MB/s, 12 stripe/s, CPU 5%, 1:02 ETA") == {
        "percent": 57.0,
        "mb": 1234,
        "eta_s": 3720,
    }
    assert snapraid_runner.progress("100% completed, 210 MB accessed in 0:00    \n")["percent"] == 100.0
    assert snapraid_runner.progress("Scanning...\n") is None
    counts = snapraid_runner.diff_counts(DIFF)
    assert counts == {"equal": 97, "added": 1, "removed": 2, "updated": 1, "moved": 1, "copied": 0, "restored": 0}
    assert snapraid_runner.changed(counts) == 5
    assert snapraid_runner.removed_files(DIFF) == ["a1.bin", "a2.bin"]
    assert snapraid_runner.diff_counts("Loading state...\n") is None
    fix = (
        "recovered c1.bin\n\n     322 errors\n     322 recovered errors\n       0 unrecoverable errors\nEverything OK\n"
    )
    assert snapraid_runner.fixed(fix) == {"errors": 322, "recovered": 322, "unrecoverable": 0}
    refused = "WARNING! All the files previously present in disk 'd2' at dir '/m/d2/files/'\nare now missing\n"
    assert snapraid_runner.why_failed(refused) == "empty_drive" and snapraid_runner.why_failed("x") == "failed"


@pytest.mark.parametrize(
    ("removed", "equal", "force", "hold"),
    [
        (50, 10_000, False, False),  # 50 is not more than 50, and 0.5 %
        (51, 10_000, False, True),  # more than 50 files
        (6, 100, False, True),  # more than 5 % of the files
        (5, 100, False, False),  # 5 of 105 is under 5 %
        (900, 100, True, False),  # Sync anyway
        (0, 0, False, False),  # a first sync holds nothing
    ],
)
def test_a_mass_delete_holds_the_sync(removed, equal, force, hold):
    counts = {"equal": equal, "added": 3, "removed": removed, "updated": 0, "moved": 0, "copied": 0, "restored": 0}
    assert snapraid_runner.held(counts, force) is hold


def _fake_snapraid(tmp_path, diff_rc=2, diff_text=DIFF, sync_rc=0, sync_text="Everything OK\n"):
    """A stand-in snapraid: canned answers, every call written down."""
    calls = tmp_path / "calls.txt"
    (tmp_path / "diff.txt").write_text(diff_text)
    (tmp_path / "sync.txt").write_text(
        "Syncing...\n5%, 0 MB          \r100% completed, 5 MB accessed in 0:00\n" + sync_text
    )
    script = tmp_path / "snapraid"
    script.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {calls}\n'
        'case "$3" in\n'
        f"  diff) cat {tmp_path}/diff.txt; exit {diff_rc};;\n"
        f"  sync) cat {tmp_path}/sync.txt; exit {sync_rc};;\n"
        "  scrub) echo '100% completed, 9 MB accessed in 0:00'; echo 'Everything OK';;\n"
        "  fix) printf '  4 errors\\n  4 recovered errors\\n  0 unrecoverable errors\\nEverything OK\\n';;\n"
        "  check) echo 'Everything OK';;\n"
        "esac\n"
    )
    script.chmod(0o755)
    return str(script), calls


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.setattr(snapraid_runner, "BEAT_SECS", 0.05)

    def go(action, disk="", force=False, **fake):
        script, calls = _fake_snapraid(tmp_path, **fake)
        monkeypatch.setattr(snapraid_runner, "SNAPRAID", script)
        state = tmp_path / "vault.json"
        argv = ["r", "/etc/snapraid/vault.conf", str(state), action, disk, "1" if force else "0", "-1"]
        code = snapraid_runner.main(argv)
        return code, json.loads(state.read_text()), [c.split() for c in calls.read_text().splitlines()]

    return go


def test_a_sync_with_too_many_removals_is_held_and_nothing_is_synced(runner):
    many = DIFF.replace("       2 removed", "      60 removed")
    code, st, calls = runner("sync", diff_text=many)
    assert code == 0 and st["status"] == "held" and st["reason"] == "mass_delete"
    assert st["counts"]["removed"] == 60 and st["removed"] == ["a1.bin", "a2.bin"]
    assert [c[2] for c in calls] == ["diff"] and calls[0][:2] == ["-c", "/etc/snapraid/vault.conf"]
    assert st["last_diff"]["changed"] == 63 and "last_sync_ok_at" not in st


def test_sync_anyway_and_a_small_change_sync(runner):
    many = DIFF.replace("       2 removed", "      60 removed")
    code, st, calls = runner("sync", force=True, diff_text=many)
    assert code == 0 and st["status"] == "done" and [c[2] for c in calls] == ["diff", "sync"]
    assert st["last_diff"]["changed"] == 0 and st["last_sync_ok_at"] and st["percent"] == 100.0


def test_nothing_changed_means_protected_without_a_sync(tmp_path, runner):
    same = (
        DIFF.split("\n\n")[0]
        + "\n\n"
        + "\n".join(f"       0 {k}" for k in snapraid_runner.COUNTS)
        + "\nNo differences\n"
    )
    code, st, calls = runner("sync", diff_rc=0, diff_text=same)
    assert code == 0 and st["status"] == "done" and st["last_sync_ok_at"] and [c[2] for c in calls] == ["diff"]


def test_snapraids_own_refusal_of_an_emptied_drive_is_kept(runner):
    refused = "WARNING! All the files previously present in disk 'd2' at dir '/m/d2/files/'\n"
    code, st, calls = runner("sync", sync_rc=1, sync_text=refused)
    assert code == 1 and st["status"] == "error" and st["reason"] == "empty_drive"
    assert not any("--force-empty" in c for c in calls)


def test_scrub_fix_and_diff_runs(runner):
    code, st, calls = runner("scrub")
    assert code == 0 and st["last_scrub_at"] and calls[-1][2:] == ["scrub", "-p", "8", "-o", "10"]
    code, st, calls = runner("fix", disk="d2")
    assert code == 0 and st["result"] == {"errors": 4, "recovered": 4, "unrecoverable": 0}
    assert [c[2:] for c in calls[-2:]] == [["fix", "-d", "d2"], ["check", "-d", "d2"]]
    code, st, calls = runner("diff")
    assert code == 0 and st["last_diff"]["changed"] == 5 and st["action"] == "diff"


def test_the_runner_takes_only_its_own_arguments(tmp_path):
    assert snapraid_runner.main(["r", "a", "b", "rm -rf", "", "0", "-1"]) == 2
    assert snapraid_runner.main(["r"]) == 2


def test_a_second_run_of_the_same_pool_waits(tmp_path, runner, monkeypatch):
    import fcntl

    state = tmp_path / "vault.json"
    held = os.open(str(state) + ".lock", os.O_WRONLY | os.O_CREAT, 0o600)
    fcntl.flock(held, fcntl.LOCK_EX)
    try:
        assert snapraid_runner.main(["r", "c", str(state), "diff", "", "0", "-1"]) == 75
    finally:
        os.close(held)


# --- the door: making a pool ------------------------------------------------------------------------------
@pytest.fixture
def host(tmp_path, monkeypatch):
    """Stand-in machine: drives zzb..zze free, zzp held by an md array, zzs the system disk (its partition
    mounted at /, and listed with role os). Every folder the door writes is in tmp_path."""
    sys_dir, proc_dir = tmp_path / "sys", tmp_path / "proc"
    for disk in ("zzb", "zzc", "zzd", "zze", "zzs", "zzp", "zzn"):
        (sys_dir / "block" / disk / "holders").mkdir(parents=True)
    (sys_dir / "block" / "zzs" / "zzs1" / "holders").mkdir(parents=True)
    (sys_dir / "block" / "zzp" / "holders" / "md7").mkdir(parents=True)
    (proc_dir / "1").mkdir(parents=True)
    (proc_dir / "1" / "mounts").write_text("/dev/zzs1 / ext4 rw 0 0\n")
    (proc_dir / "swaps").write_text("Filename Type Size Used Priority\n")
    monkeypatch.setattr(disk_safety, "HOST_SYS", str(sys_dir))
    monkeypatch.setattr(disk_safety, "HOST_PROC", str(proc_dir))
    monkeypatch.setattr(disk_safety, "_is_block", lambda p: p.startswith("/dev/zz"))
    monkeypatch.setattr(disk_safety, "_signature", lambda p: "")
    monkeypatch.setattr(disk_safety, "_zfs_members", lambda: {})
    monkeypatch.setattr(disk_safety, "_same_filesystem_as_mounted", lambda mounts: {})
    listed = [
        SimpleNamespace(dev_name=n, size_bytes=s, role="os" if n == "zzs" else "data", removable=False)
        for n, s in DRIVES.items()
    ] + [
        SimpleNamespace(dev_name="zzp", size_bytes=6 * TB, role="data", removable=False),
        SimpleNamespace(dev_name="zzn", size_bytes=6 * TB, role="removable", removable=True),
    ]
    from backend.hardware import hal

    monkeypatch.setattr(hal.DiskDiscoveryHAL, "discover_physical_disks", classmethod(lambda cls, force=False: listed))
    for attr, sub in (
        ("MEDIA_ROOT", "srv"),
        ("ETC_DIR", "etc-media"),
        ("CONF_DIR", "etc-snapraid"),
        ("STATE_DIR", "state"),
        ("UNIT_DIR", "units"),
    ):
        monkeypatch.setattr(mr, attr, str(tmp_path / sub))
    (tmp_path / "units").mkdir()
    pools = tmp_path / "pools"
    pools.mkdir(mode=0o755)
    pools.chmod(0o755)
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    mounted: set[str] = set()
    held: set[str] = set()  # mounts a program keeps open: stopping their unit leaves them mounted
    ran: list[list[str]] = []

    def where_of(unit_name):
        unit = (tmp_path / "units" / unit_name).read_text()
        return next(line[6:] for line in unit.splitlines() if line.startswith("Where="))

    def run(cmd, timeout=60):
        ran.append(cmd)
        if cmd[0] == "blkid":
            return 0, f"uuid-{cmd[-1].rsplit('/', 1)[-1]}"
        if cmd[:3] == ["systemctl", "enable", "--now"] or cmd[:2] == ["systemctl", "start"]:
            mounted.add(where_of(cmd[-1]))
        if cmd[:2] == ["systemctl", "stop"] and (tmp_path / "units" / cmd[-1]).exists():
            where = where_of(cmd[-1])
            if where in held:
                return 1, "umount: target is busy"
            mounted.discard(where)
        if cmd[:2] == ["systemctl", "is-active"]:
            return 3, "inactive"
        return 0, ""

    monkeypatch.setattr(snapraid_pool_door, "_run", run)
    real_ismount = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: str(p) in mounted or real_ismount(p))
    monkeypatch.setattr("backend.hardware.pal.pool_registry.find", lambda name: None)
    let_in: list[list[str]] = []
    monkeypatch.setattr("backend.services.web_user.let_into_pools", lambda roots=None, **kw: let_in.append(roots) or 1)
    monkeypatch.setattr(snapraid_pool_door, "_group", lambda: -1)
    # what else may use a pool's folder: root's files and the kernel's mounts, stand-ins here (mkt-v2)
    monkeypatch.setattr(snapraid_pool_door, "SAMBA_CONF", str(tmp_path / "kiboto.conf"))
    monkeypatch.setattr(snapraid_pool_door, "NFS_FILES", (str(tmp_path / "kiboto.exports"),))
    monkeypatch.setattr(door_places, "recorded", lambda kind: "")
    monkeypatch.setattr(door_places, "sources", lambda mountinfo="", pool_kinds_only=True: [])
    return SimpleNamespace(path=tmp_path, ran=ran, mounted=mounted, let_in=let_in, held=held)


def _create(**args):
    return host_door.handle(
        {
            "op": "media_pool.create",
            "args": {"name": "vault", "data": ["zzb", "zzc"], "parity": ["zzd"], "fs": "ext4", **args},
        },
        0,
    )


def test_the_door_makes_a_media_pool(host):
    reply = _create()
    assert reply["ok"] is True, reply
    target = str(host.path / "pools" / "vault")
    assert reply["result"]["mountpoint"] == target and host.let_in == [[target]]
    mkfs = [c for c in host.ran if c[0] == "mkfs.ext4"]
    assert mkfs == [
        ["mkfs.ext4", "-F", "-q", "-m", "0", "-L", "vault-d1", "/dev/zzb"],
        ["mkfs.ext4", "-F", "-q", "-m", "0", "-L", "vault-d2", "/dev/zzc"],
        ["mkfs.ext4", "-F", "-q", "-m", "0", "-T", "largefile4", "-L", "vault-p1", "/dev/zzd"],
    ]
    srv = host.path / "srv" / "vault"
    units = sorted(os.listdir(host.path / "units"))
    assert len(units) == 4 and mr.unit_name(target) in units
    assert "What=/dev/disk/by-uuid/uuid-zzd" in (host.path / "units" / mr.unit_name(str(srv / "p1"))).read_text()
    conf = (host.path / "etc-snapraid" / "vault.conf").read_text()
    assert f"parity {srv}/p1/snapraid.parity" in conf and f"data d2 {srv}/d2/files/" in conf
    assert (srv / "d1" / "files").is_dir() and not (srv / "p1" / "files").exists()
    record = mr.find("vault")
    assert [(d["slot"], d["uuid"], d["size_bytes"]) for d in record["drives"]] == [
        ("d1", "uuid-zzb", 6 * TB),
        ("d2", "uuid-zzc", 4 * TB),
        ("p1", "uuid-zzd", 6 * TB),
    ]
    assert stat.S_IMODE(os.stat(mr.record_file()).st_mode) == 0o644
    assert stat.S_IMODE(os.stat(host.path / "state").st_mode) == 0o750
    assert ["chattr", "+i", target] in host.ran  # unwritable while nothing is mounted on it


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (
            {"parity": ["zze"]},
            "The safety drive zze (3.0 TB) is smaller than the largest drive for files, zzb (6.0 TB)",
        ),
        ({"data": [], "parity": ["zzd"]}, "Pick at least one drive for files."),
        ({"data": ["zzb", "zzs"]}, "zzs: not a drive this machine lists"),  # the system disk
        ({"data": ["zzb", "zzn"]}, "zzn: not a drive this machine lists"),  # a USB stick
        ({"data": ["zzb", "zzp"]}, "md7"),  # in use by an array
        ({"data": ["zzb", "zzq"]}, "zzq: not a drive this machine lists"),
        ({"data": ["/dev/zzb"]}, "drive names as the machine lists them"),
        ({"data": ["zzb", "zzb"]}, "Each drive can be used once."),
        ({"name": "../etc"}, "Pool name"),
        ({"parity": ["zzd", "zze"]}, "A second safety drive is for pools of 5 or more"),
    ],
)
def test_the_door_refuses_what_is_not_safe(host, args, why):
    reply = _create(**args)
    assert reply["ok"] is False and why in reply["error"], reply
    assert not [c for c in host.ran if c[0] == "mkfs.ext4"] and mr.records() == []


def test_a_name_already_taken_or_a_folder_in_use_is_refused(host):
    assert _create()["ok"] is True
    again = _create(data=["zze"], parity=["zzd"])
    assert again["ok"] is False and "already there" in again["error"]
    (host.path / "pools" / "other").mkdir()
    (host.path / "pools" / "other" / "x").write_text("files")
    busy = _create(name="other", data=["zze"], parity=["zzd"])
    assert busy["ok"] is False and "already in use" in busy["error"]


def test_a_failed_mount_takes_the_units_down_again(host, monkeypatch):
    real = snapraid_pool_door._run

    def no_pool(cmd, timeout=60):
        if cmd[:3] == ["systemctl", "enable", "--now"] and cmd[-1] == mr.unit_name(str(host.path / "pools" / "vault")):
            return 1, "mergerfs: no such file"
        return real(cmd, timeout)

    monkeypatch.setattr(snapraid_pool_door, "_run", no_pool)
    reply = _create()
    assert reply["ok"] is False and "could not be mounted" in reply["error"]
    assert os.listdir(host.path / "units") == [] and mr.records() == []
    assert not (host.path / "pools" / "vault").exists()  # its empty folder went too
    assert len([c for c in host.ran if c[:2] == ["systemctl", "disable"]]) == 4


# --- the door: runs and a new drive ------------------------------------------------------------------------
def _run_op(**args):
    base = {"name": "vault", "action": "sync", "disk": "", "force": False}
    return host_door.handle({"op": "media_pool.run", "args": {**base, **args}}, 0)


def test_a_run_starts_as_a_unit_of_its_own_at_idle_priority(host):
    assert _create()["ok"] is True
    reply = _run_op(force=True)
    assert reply == {"ok": True, "result": {"started": True}}
    cmd = next(c for c in host.ran if c[0] == "systemd-run")
    assert cmd[:12] == [
        "systemd-run", "--quiet", "--collect", "--unit", "kiboto-media-vault",
        "--description", "Kiboto media pool vault: sync", "-p", "Nice=19", "-p", "IOSchedulingClass=idle", "--",
    ]  # fmt: skip
    assert cmd[12:14] == [sys.executable, os.path.abspath(snapraid_runner.__file__)]
    assert cmd[14:] == [mr.conf_path("vault"), mr.state_path("vault"), "sync", "", "1", "-1"]
    fix = _run_op(action="fix", disk="p1")
    assert fix["ok"] is True and [c for c in host.ran if c[0] == "systemd-run"][-1][16:18] == ["fix", "parity"]


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ({"name": "nope"}, "no media pool"),
        ({"action": "rm"}, "sync, diff, scrub or fix"),
        ({"action": "fix", "disk": "d9"}, "one of the pool's drives"),
        ({"action": "scrub", "disk": "d1"}, "Only a fix names a drive"),
        ({"action": "scrub", "force": True}, "Only a sync"),
    ],
)
def test_a_run_takes_only_what_the_pool_has(host, args, why):
    assert _create()["ok"] is True
    reply = _run_op(**args)
    assert reply["ok"] is False and why in reply["error"], reply
    assert not [c for c in host.ran if c[0] == "systemd-run"]


def test_a_run_under_way_is_not_started_twice(host, monkeypatch):
    assert _create()["ok"] is True
    monkeypatch.setattr(snapraid_pool_door, "_busy", lambda name: True)
    assert _run_op() == {"ok": True, "result": {"started": False, "why": "busy"}}


def _replace(**args):
    base = {"name": "vault", "slot": "d2", "disk": "zze"}
    return host_door.handle({"op": "media_pool.replace", "args": {**base, **args}}, 0)


def test_a_new_drive_goes_in_a_failed_ones_place_and_is_rebuilt(host, monkeypatch):
    assert _create()["ok"] is True
    host.ran.clear()
    monkeypatch.setattr(snapraid_pool_door, "listed_drives", lambda: {**DRIVES, "zze": 4 * TB})
    reply = _replace()
    assert reply["ok"] is True and reply["result"] == {"started": True, "slot": "d2", "drive": "zze"}
    assert ["mkfs.ext4", "-F", "-q", "-m", "0", "-L", "vault-d2", "/dev/zze"] in host.ran
    d2 = next(d for d in mr.find("vault")["drives"] if d["slot"] == "d2")
    assert d2["uuid"] == "uuid-zze" and d2["size_bytes"] == 4 * TB
    run = next(c for c in host.ran if c[0] == "systemd-run")
    assert run[16:18] == ["fix", "d2"]


def test_a_new_drive_too_small_for_its_place_is_refused(host):
    assert _create()["ok"] is True
    host.ran.clear()
    small = _replace(slot="d1", disk="zze")  # 3 TB for a 6 TB drive's files
    assert small["ok"] is False and "smaller than the 6.0 TB this place needs" in small["error"]
    parity = _replace(slot="p1", disk="zze")  # a safety drive smaller than the largest drive for files
    assert parity["ok"] is False and "smaller than the 6.0 TB" in parity["error"]
    system = _replace(slot="d2", disk="zzs")
    assert system["ok"] is False and "not a drive this machine lists" in system["error"]
    assert not [c for c in host.ran if c[0] == "mkfs.ext4"]


# --- the web process's side -------------------------------------------------------------------------------
@pytest.fixture
def web(host, monkeypatch, tmp_path):
    monkeypatch.setattr(snapraid_pools, "available", lambda: True)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    assert _create()["ok"] is True
    started: list[tuple] = []

    def run_here(name, action, disk, force):
        started.append((name, action, disk, force))
        return {"started": True}

    monkeypatch.setattr(snapraid_pool_door, "run_here", run_here)
    return SimpleNamespace(started=started, state=tmp_path / "state" / "vault.json")


def _state(web, **st):
    web.state.write_text(json.dumps({"beat_at": SUNDAY_0301, **st}))


def test_the_nightly_sync_runs_once_at_its_time_and_the_weekly_scrub_after_it(web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    sent: list = []
    send = lambda *a, **kw: sent.append((a, kw))  # noqa: E731
    assert snapraid_pools.tick(SUNDAY_0301 - 3600, send) == []  # 02:01: not yet
    assert snapraid_pools.tick(SUNDAY_0301, send) == ["vault:sync"]
    assert snapraid_pools.tick(SUNDAY_0301 + 60, send) == []  # once a night
    _state(web, action="sync", status="done", started_at=SUNDAY_0301, finished_at=SUNDAY_0301 + 120)
    assert snapraid_pools.tick(SUNDAY_0301 + 180, send) == ["vault:scrub"]  # Sunday: the scrub follows
    assert snapraid_pools.tick(SUNDAY_0301 + 240, send) == []
    assert web.started == [("vault", "sync", "", False), ("vault", "scrub", "", False)] and sent == []


def test_a_held_sync_tells_the_administrators_once_and_waits(web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    counts = {"equal": 100, "removed": 80}
    _state(web, action="sync", status="held", counts=counts, removed=["a.mkv"], started_at=5.0, finished_at=6.0)
    sent: list = []
    send = lambda *a, **kw: sent.append((a, kw))  # noqa: E731
    snapraid_pools.tick(SUNDAY_0301 - 3600, send)
    snapraid_pools.tick(SUNDAY_0301 - 3000, send)
    assert len(sent) == 1 and "nightly protection held" in sent[0][0][0] and "80 files" in sent[0][0][1]
    assert sent[0][1]["event_type"] == "storage" and sent[0][1]["level"] == "warning"
    looked = snapraid_pools.look("vault")
    assert looked["removed"] == ["a.mkv"] and looked["counts"]["removed"] == 80
    job = snapraid_pools.jobs(SUNDAY_0301)[0]
    assert job.status == "paused" and job.detail_id == "jobs.d.media_held" and job.detail_params == {"removed": 80}


def test_a_run_that_stopped_answering_reads_as_stopped_and_is_told(web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    _state(web, action="sync", status="running", started_at=1.0, beat_at=SUNDAY_0301 - 4000)
    st = snapraid_pools.state("vault")
    assert st["status"] == "error" and st["reason"] == "stopped"
    sent: list = []
    snapraid_pools.tick(SUNDAY_0301 - 3600, lambda *a, **kw: sent.append(a))
    assert len(sent) == 1 and "did not finish" in sent[0][0]


def test_jobs_show_a_run_with_its_percent_and_the_status_line(web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    _state(web, action="sync", status="running", percent=42.0, started_at=SUNDAY_0301 - 60, last_sync_ok_at=7.0,
           last_diff={"at": 8.0, "changed": 12}, last_scrub_at=9.0)  # fmt: skip
    job = snapraid_pools.jobs(SUNDAY_0301)[0]
    assert job.id == "media:vault" and job.title_id == "jobs.t.media_sync" and job.percent == 42.0
    assert job.status == "running" and job.title_params == {"pool": "vault"}
    st = snapraid_pools.pools()[0]
    assert st["last_sync_ok_at"] == 7.0 and st["not_protected"] == 12 and st["last_scrub_at"] == 9.0
    assert [d["role"] for d in st["drives"]] == ["data", "data", "parity"] and st["space_bytes"] == 10 * TB
    assert (
        st["run"]["percent"] == 42.0
        and st["held"] is None
        and st["schedule"] == {"sync_at": "03:00", "scrub_day": "sun"}
    )
    _state(web, action="scrub", status="done", started_at=1.0, finished_at=SUNDAY_0301 - 7200)
    assert snapraid_pools.jobs(SUNDAY_0301) == []  # ended more than an hour ago


def test_the_jobs_centre_lists_media_runs():
    from backend.services import jobs_more

    assert "media" in jobs_more.SOURCES


def test_the_schedule_is_checked(web):
    assert snapraid_pools.set_schedule("vault", "01:30", "wed") == {"sync_at": "01:30", "scrub_day": "wed"}
    for at, day in (("25:00", "wed"), ("1:30", "wed"), ("01:30", "someday")):
        with pytest.raises(snapraid_pools.NotNow):
            snapraid_pools.set_schedule("vault", at, day)
    with pytest.raises(LookupError):
        snapraid_pools.set_schedule("nope", "01:30", "wed")


def test_the_plan_says_the_space_and_what_is_wrong(web):
    ok = snapraid_pools.plan(["zzb", "zzc"], ["zzd"])
    assert ok["ok"] is True and ok["space_bytes"] == 10 * TB and ok["problems"] == []
    bad = snapraid_pools.plan(["zzb", "zzs"], ["zze"])
    assert bad["ok"] is False and bad["problems"][0] == "zzs: not a drive this machine lists for pools now."
    assert "smaller than the largest drive for files" in bad["problems"][1]


def test_on_companion_nothing_is_made():
    assert snapraid_pools.pools() == []
    with pytest.raises(snapraid_pools.NotNow, match="Kiboto OS"):
        snapraid_pools.create("vault", ["sdb"], ["sdc"])
    with pytest.raises(snapraid_pools.NotNow, match="Kiboto OS"):
        snapraid_pools.run("vault", "sync")


# --- a media pool is a pool for shares, and its drives are not pools of their own ---------------------------
def test_the_door_and_the_web_see_the_media_pools_folder_as_a_pool(tmp_path, monkeypatch):
    root = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    info = tmp_path / "mountinfo"
    info.write_text(
        f"1 0 0:1 / {root}/vault rw - fuse.mergerfs kiboto-media-vault rw\n"
        f"2 0 0:2 / {root}/docs/tier rw - fuse.mergerfs kiboto-tier rw\n"
        f"3 0 0:3 / {root}/odd rw - fuse.mergerfs /a:/b rw\n"
    )
    assert door_places.live_pools(str(info)) == [f"{root}/vault"]
    assert door_places.MEDIA_POOL[1] == mr.FSNAME
    monkeypatch.setattr(mr, "ETC_DIR", str(tmp_path / "etc"))
    os.makedirs(tmp_path / "etc")
    (tmp_path / "etc" / "pools.json").write_text(
        json.dumps({"pools": [{"name": "vault", "mount": f"{root}/vault", "drives": []}]})
    )
    monkeypatch.setattr(system_disk, "applies", lambda: True)
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    assert system_disk.on_it(f"{root}/vault/Movies") is False and system_disk.on_it(f"{root}/elsewhere") is True


def test_a_media_pools_drive_is_not_listed_as_a_pool(monkeypatch):
    from backend.hardware.pal import generic_linux

    adapter = SimpleNamespace(_is_os_overlay_or_emmc=lambda mp: False)
    mounts = [{"device": "/dev/sdb", "mountpoint": f"{mr.MEDIA_ROOT}/vault/d1", "fstype": "ext4"}]
    monkeypatch.setattr(
        generic_linux.shutil, "disk_usage", lambda p: SimpleNamespace(total=8 * TB, used=0, free=8 * TB)
    )
    assert generic_linux._discover_block_mount_pools(adapter, {}, mounts, [], set(), set()) == []
    other = [{"device": "/dev/sdc", "mountpoint": "/mnt/disks/old", "fstype": "ext4"}]
    assert len(generic_linux._discover_block_mount_pools(adapter, {}, other, [], set(), set())) == 1


def test_kiboto_os_installs_snapraid_mergerfs_and_xfsprogs():
    from backend.services import native_update

    with open(os.path.join(os.path.dirname(__file__), "..", "packaging", "install.sh"), encoding="utf-8") as f:
        tools = native_update._shell_list(f.read(), "TOOLS")
    assert {"snapraid", "mergerfs", "xfsprogs"} <= set(tools)


# --- the routes -------------------------------------------------------------------------------------------
def test_the_routes_on_companion(client, auth_headers):
    r = client.get("/api/storage/media-pools", headers=auth_headers)
    assert r.status_code == 200 and r.json()["pools"] == [] and r.json()["available"] is False
    body = {"name": "vault", "data": ["sdb"], "parity": ["sdc"], "confirm_name": "vault", "current_password": "admin"}
    r = client.post("/api/storage/media-pools", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "media_pool_os_only"


def test_the_routes_on_kiboto_os(client, auth_headers, web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    r = client.get("/api/storage/media-pools", headers=auth_headers)
    assert r.status_code == 200 and [p["name"] for p in r.json()["pools"]] == ["vault"]
    r = client.post("/api/storage/media-pools/plan", json={"data": ["zzb"], "parity": ["zze"]}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["ok"] is False
    r = client.post("/api/storage/media-pools/plan", json={"data": ["../x"], "parity": []}, headers=auth_headers)
    assert r.status_code == 400
    r = client.post("/api/storage/media-pools/vault/run", json={"action": "sync"}, headers=auth_headers)
    assert r.status_code == 200 and web.started[-1] == ("vault", "sync", "", False)
    r = client.post("/api/storage/media-pools/vault/run", json={"action": "fix"}, headers=auth_headers)
    assert r.status_code == 422
    r = client.post("/api/storage/media-pools/nope/run", json={"action": "sync"}, headers=auth_headers)
    assert r.status_code == 404
    r = client.put(
        "/api/storage/media-pools/vault/schedule", json={"sync_at": "02:15", "scrub_day": "sat"}, headers=auth_headers
    )
    assert r.status_code == 200 and r.json() == {"sync_at": "02:15", "scrub_day": "sat"}


def test_a_held_sync_from_the_routes(client, auth_headers, web, monkeypatch):
    monkeypatch.setattr("time.time", lambda: SUNDAY_0301)
    r = client.post("/api/storage/media-pools/vault/hold", json={"choice": "look_first"}, headers=auth_headers)
    assert r.status_code == 400  # nothing is held
    _state(web, action="sync", status="held", counts={"removed": 70}, removed=["x.mkv"], started_at=5.0)
    r = client.post("/api/storage/media-pools/vault/hold", json={"choice": "look_first"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["removed"] == ["x.mkv"] and web.started == []
    wrong = {"choice": "sync_anyway", "current_password": "nope"}
    r = client.post("/api/storage/media-pools/vault/hold", json=wrong, headers=auth_headers)
    assert r.status_code == 403 and web.started == []
    right = {"choice": "sync_anyway", "current_password": "admin"}
    r = client.post("/api/storage/media-pools/vault/hold", json=right, headers=auth_headers)
    assert r.status_code == 200 and web.started == [("vault", "sync", "", True)]


def test_making_and_replacing_from_the_routes(client, auth_headers, web, monkeypatch):
    made: list = []
    monkeypatch.setattr(snapraid_pool_door, "create_here", lambda **kw: made.append(kw) or {"status": "provisioned"})
    body = {"name": "films", "data": ["zze"], "parity": ["zzd"], "confirm_name": "films", "current_password": "admin"}
    r = client.post("/api/storage/media-pools", json={**body, "confirm_name": "x"}, headers=auth_headers)
    assert r.status_code == 400 and made == []
    r = client.post("/api/storage/media-pools", json={**body, "current_password": "x"}, headers=auth_headers)
    assert r.status_code == 403 and made == []
    r = client.post("/api/storage/media-pools", json={**body, "data": ["zzp"]}, headers=auth_headers)
    assert r.status_code == 409 and "md7" in r.json()["detail"] and made == []
    r = client.post("/api/storage/media-pools", json=body, headers=auth_headers)
    assert r.status_code == 200 and made == [{"name": "films", "data": ["zze"], "parity": ["zzd"], "fs": "ext4"}]
    swapped: list = []
    monkeypatch.setattr(snapraid_pool_door, "replace_here", lambda **kw: swapped.append(kw) or {"started": True})
    r = client.post("/api/storage/media-pools/vault/replace", json={"slot": "d2", "disk": "zze"}, headers=auth_headers)
    assert r.status_code == 200 and swapped == [{"name": "vault", "slot": "d2", "disk": "zze"}]
    r = client.post(
        "/api/storage/media-pools/vault/replace", json={"slot": "../d", "disk": "zze"}, headers=auth_headers
    )
    assert r.status_code == 422


# --- mkt-v2: XFS drives and Remove pool, files kept --------------------------------------------------------
def test_a_safety_drive_too_large_for_one_ext4_file_is_made_xfs_and_labels_fit():
    assert mr.safety_fs(mr.EXT4_LARGEST_FILE) == "ext4" and mr.safety_fs(mr.EXT4_LARGEST_FILE + 1) == "xfs"
    assert mr.safety_fs(20 * TB) == "xfs" and mr.safety_fs(16 * TB) == "ext4"  # 16 TB is 14.6 TiB
    assert mr.label("averylongpoolname", "p1", "xfs") == "averylon-p1"  # XFS takes 12 characters
    assert mr.label("averylongpoolname", "d12", "ext4") == "averylongpoo-d12"  # ext4 takes 16
    assert "Type=xfs\n" in mr.drive_unit("vault", "d1", "u", fs="xfs")
    assert "Type=ext4\n" in mr.drive_unit("vault", "d1", "u", fs="nonsense")


def test_the_door_makes_a_media_pool_on_xfs(host):
    reply = _create(fs="xfs")
    assert reply["ok"] is True, reply
    mkfs = [c for c in host.ran if c[0].startswith("mkfs")]
    assert mkfs == [
        ["mkfs.xfs", "-f", "-q", "-L", "vault-d1", "/dev/zzb"],
        ["mkfs.xfs", "-f", "-q", "-L", "vault-d2", "/dev/zzc"],
        ["mkfs.ext4", "-F", "-q", "-m", "0", "-T", "largefile4", "-L", "vault-p1", "/dev/zzd"],  # the safety drive
    ]
    srv = host.path / "srv" / "vault"
    assert "Type=xfs" in (host.path / "units" / mr.unit_name(str(srv / "d1"))).read_text()
    assert "Type=ext4" in (host.path / "units" / mr.unit_name(str(srv / "p1"))).read_text()
    record = mr.find("vault")
    assert record["fs"] == "xfs" and [d["fs"] for d in record["drives"]] == ["xfs", "xfs", "ext4"]


def test_a_large_safety_drive_and_a_replaced_drive_keep_their_file_systems(host, monkeypatch):
    monkeypatch.setattr(snapraid_pool_door, "listed_drives", lambda: {**DRIVES, "zzd": 20 * TB})
    assert _create(fs="xfs")["ok"] is True
    assert ["mkfs.xfs", "-f", "-q", "-L", "vault-p1", "/dev/zzd"] in host.ran
    host.ran.clear()
    monkeypatch.setattr(snapraid_pool_door, "listed_drives", lambda: {**DRIVES, "zzd": 20 * TB, "zze": 4 * TB})
    assert _replace()["ok"] is True  # d2 again on XFS, as the pool's drives for files
    assert ["mkfs.xfs", "-f", "-q", "-L", "vault-d2", "/dev/zze"] in host.ran
    assert next(d for d in mr.find("vault")["drives"] if d["slot"] == "d2")["fs"] == "xfs"


@pytest.mark.parametrize("fs", ["btrfs", "", "ext4 -E root_owner"])
def test_the_door_takes_only_ext4_or_xfs(host, fs):
    reply = _create(fs=fs)
    assert reply["ok"] is False and "fs: ext4 or xfs" in reply["error"]
    assert not [c for c in host.ran if c[0].startswith("mkfs")] and mr.records() == []
    missing = host_door.handle(
        {"op": "media_pool.create", "args": {"name": "vault", "data": ["zzb"], "parity": ["zzd"]}}, 0
    )
    assert missing["ok"] is False and "takes data, fs, name, parity" in missing["error"]


def _remove(name="vault"):
    return host_door.handle({"op": "media_pool.remove", "args": {"name": name}}, 0)


def test_remove_pool_takes_it_apart_and_keeps_every_file(host):
    assert _create()["ok"] is True
    srv, target = host.path / "srv" / "vault", host.path / "pools" / "vault"
    (srv / "d1" / "files" / "Films").mkdir(parents=True)
    (srv / "d1" / "files" / "Films" / "a.mkv").write_text("a film")
    (srv / "d2" / "files").rmdir()  # the stand-in's d2 holds nothing once "unmounted", as a real drive's folder
    state = host.path / "state" / "vault"
    (state / "snapraid.content").write_text("list")
    (host.path / "state" / "vault.json").write_text("{}")
    host.ran.clear()
    reply = _remove()
    assert reply["ok"] is True, reply
    assert reply["result"]["removed"] == "vault"
    assert [(d["slot"], d["uuid"], d["fs"]) for d in reply["result"]["drives"]] == [
        ("d1", "uuid-zzb", "ext4"),
        ("d2", "uuid-zzc", "ext4"),
        ("p1", "uuid-zzd", "ext4"),
    ]
    # the files are where they were: the drive's folder stays, as everything in it
    assert (srv / "d1" / "files" / "Films" / "a.mkv").read_text() == "a film"
    assert reply["result"]["left"] == [str(srv / "d1"), str(srv)]
    # the empty folders, units, configuration, state and record are gone
    assert not (srv / "d2").exists() and not (srv / "p1").exists() and not target.exists()
    assert os.listdir(host.path / "units") == [] and not (host.path / "etc-snapraid" / "vault.conf").exists()
    assert mr.records() == [] and not (host.path / "state" / "vault.json").exists() and not state.exists()
    assert host.mounted == set()
    stops = [c[2] for c in host.ran if c[:2] == ["systemctl", "stop"]]
    assert stops[0] == mr.unit_name(str(target)) and len(stops) == 4  # the pool's folder first, then each drive
    assert len([c for c in host.ran if c[:2] == ["systemctl", "disable"]]) == 4
    # never a program that writes on a drive
    assert not [c for c in host.ran if c[0] in ("mkfs.ext4", "mkfs.xfs", "wipefs", "rm", "dd", "sgdisk", "blkdiscard")]
    assert _remove()["ok"] is False  # gone


def test_remove_pool_is_refused_while_a_run_is_under_way(host, monkeypatch):
    assert _create()["ok"] is True
    monkeypatch.setattr(snapraid_pool_door, "_busy", lambda name: True)
    reply = _remove()
    assert reply["ok"] is False and "A run of this pool is under way" in reply["error"]
    assert mr.find("vault") and len(os.listdir(host.path / "units")) == 4


def test_remove_pool_says_what_still_uses_the_pool(host, monkeypatch):
    assert _create()["ok"] is True
    target = str(host.path / "pools" / "vault")
    (host.path / "kiboto.conf").write_text(
        f"[global]\n   workgroup = HOME\n[Films]\n   path = {target}/Films\n[Docs]\n   path = {target}2/Docs\n"
    )
    (host.path / "kiboto.exports").write_text(f'# Kiboto\n"{target}/Music" 192.0.2.0/24(ro)\n/elsewhere *(ro)\n')
    monkeypatch.setattr(door_places, "recorded", lambda kind: f"{target}/appdata" if kind == "apps" else "")
    monkeypatch.setattr(door_places, "sources", lambda mountinfo="", pool_kinds_only=True: [(f"{target}/vault2", "x")])
    reply = _remove()
    assert reply["ok"] is False
    assert (
        f"vault is still in use by shared folders Films; NFS exports {target}/Music; Kiboto's folder for apps; "
        f"folders mounted inside it: {target}/vault2." in reply["error"]
    )
    assert mr.find("vault") and not [c for c in host.ran if c[:2] == ["systemctl", "disable"]]


def test_remove_pool_with_files_open_changes_nothing(host):
    assert _create()["ok"] is True
    target = str(host.path / "pools" / "vault")
    host.held.add(target)
    reply = _remove()
    assert reply["ok"] is False and "is still open" in reply["error"]
    assert mr.find("vault") and target in host.mounted and len(os.listdir(host.path / "units")) == 4
    host.held.clear()
    d2 = str(host.path / "srv" / "vault" / "d2")
    host.held.add(d2)  # a drive kept open: everything comes back
    reply = _remove()
    assert reply["ok"] is False and "the pool is back as it was" in reply["error"]
    assert target in host.mounted and str(host.path / "srv" / "vault" / "d1") in host.mounted
    assert mr.find("vault") and (host.path / "etc-snapraid" / "vault.conf").exists()


def test_remove_pool_from_the_web_side(web, monkeypatch):
    shares = [SimpleNamespace(name="Films", mountpoint=f"{mr.find('vault')['mount']}/Films")]
    shares.append(SimpleNamespace(name="Other", mountpoint="/mnt/elsewhere"))
    monkeypatch.setattr(
        "backend.hardware.pal_storage.get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: shares)
    )
    with pytest.raises(snapraid_pools.NotNow, match="Shared folders still use vault: Films. Remove them"):
        snapraid_pools.remove("vault")
    shares.pop(0)
    _state(web, action="sync", status="running", started_at=1.0, beat_at=time.time())
    with pytest.raises(snapraid_pools.NotNow, match="under way"):
        snapraid_pools.remove("vault")
    _state(web, action="sync", status="done", started_at=1.0, finished_at=2.0)
    snapraid_pools.set_schedule("vault", "01:30", "wed")
    done = snapraid_pools.remove("vault")
    assert done["removed"] == "vault" and mr.records() == [] and "vault" not in snapraid_pools._saved()
    with pytest.raises(LookupError):
        snapraid_pools.remove("vault")


def test_the_status_says_the_file_system(web):
    st = snapraid_pools.pools()[0]
    assert st["fs"] == "ext4" and [d["fs"] for d in st["drives"]] == ["ext4", "ext4", "ext4"]


def test_remove_pool_from_the_routes(client, auth_headers, web, monkeypatch):
    monkeypatch.setattr(
        "backend.hardware.pal_storage.get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: [])
    )
    url = "/api/storage/media-pools/vault/remove"
    r = client.post(url, json={"confirm_name": "films", "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 400 and mr.find("vault")
    r = client.post(url, json={"confirm_name": "vault", "current_password": "nope"}, headers=auth_headers)
    assert r.status_code == 403 and mr.find("vault")
    r = client.post(url, json={"confirm_name": "vault", "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 200 and r.json()["removed"] == "vault" and mr.records() == []
    r = client.post(url, json={"confirm_name": "vault", "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 404


def test_remove_pool_on_companion(client, auth_headers):
    url = "/api/storage/media-pools/vault/remove"
    r = client.post(url, json={"confirm_name": "vault", "current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "media_pool_os_only"


def test_remove_pool_refuses_a_record_whose_folder_is_outside_the_storage_root(host):
    assert _create()["ok"] is True
    with open(mr.record_file()) as fh:
        rec = json.loads(fh.read())
    elsewhere = host.path / "elsewhere"
    elsewhere.mkdir()
    rec["pools"][0]["mount"] = str(elsewhere)
    with open(mr.record_file(), "w") as fh:
        fh.write(json.dumps(rec))
    host.ran.clear()
    reply = _remove()
    assert reply["ok"] is False and "not in the storage root" in reply["error"]
    assert not [c for c in host.ran if c[:2] in (["systemctl", "stop"], ["systemctl", "disable"])]
    assert elsewhere.is_dir() and mr.find("vault")


def test_only_a_media_pools_own_folders_are_removed(host, tmp_path):
    stranger = host.path / "not-a-pool-folder"
    stranger.mkdir()
    assert snapraid_pool_door._empty_folder_gone(str(stranger)) is False
    assert stranger.is_dir()
