"""Copy to the spare (ADR 0018), the part that runs where the pool's tools run: the plan, every
refusal, the command each kind of pool gets, and the end (hardware/pal/spare_copy.py). Fake pools
and drives only: nothing here runs a real pool command."""

import json
from types import SimpleNamespace

import pytest

from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import spare_copy as sc

G8 = 8 * 1024**3
TREE = {
    "blockdevices": [
        {
            "name": "sda",
            "path": "/dev/sda",
            "size": G8,
            "type": "disk",
            "serial": "OLD1",
            "model": "Tired",
            "children": [{"name": "sda1", "path": "/dev/sda1", "size": G8, "type": "part", "fstype": "zfs_member"}],
        },
        {
            "name": "sdb",
            "path": "/dev/sdb",
            "size": G8,
            "type": "disk",
            "serial": "GOOD2",
            "children": [{"name": "sdb1", "path": "/dev/sdb1", "size": G8, "type": "part", "fstype": "zfs_member"}],
        },
        {
            "name": "sdc",
            "path": "/dev/sdc",
            "size": G8,
            "type": "disk",
            "serial": "SPARE3",
            "model": "New",
            "rota": True,
        },
        {"name": "sdd", "path": "/dev/sdd", "size": G8 // 2, "type": "disk", "serial": "SMALL4"},
        {
            "name": "sde",
            "path": "/dev/sde",
            "size": G8,
            "type": "disk",
            "serial": "HOT5",
            "children": [{"name": "sde1", "path": "/dev/sde1", "size": G8, "type": "part", "fstype": "zfs_member"}],
        },
    ]
}
ZFS = """  pool: tank
 state: ONLINE
{scan}config:

\tNAME           STATE     READ WRITE CKSUM
\ttank           ONLINE       0     0     0
\t  mirror-0     ONLINE       0     0     0
\t    /dev/sda1  {old}       0     0     0
\t    /dev/sdb1  ONLINE       0     0     0
{spares}
errors: No known data errors
"""
SPARES = "\tspares\n\t  /dev/sde1    AVAIL\n"
STRIPE = """config:

\tNAME           STATE     READ WRITE CKSUM
\tfast           ONLINE       0     0     0
\t  /dev/sda1    ONLINE       0     0     0
\t  /dev/sdb1    ONLINE       0     0     0
"""
SHOW = "Label: 'media'\n\tdevid    1 size 8589934592 used 1 path /dev/sda\n\tdevid    2 size 8589934592 used 1 path /dev/sdb\n"
MD = """/dev/md0:
        Raid Level : raid1
     Used Dev Size : 4194304 (4.00 GiB 4.29 GB)
             State : {state}
{extra}
    Number   Major   Minor   RaidDevice State
       0       8        1        0      active sync   /dev/sda1
{second}"""
MD_OK = "       1       8       17        1      active sync   /dev/sdb1\n"
MD_GONE = "       -       0        0        1      removed\n"
RESILVER = "  scan: resilver in progress since Thu\n\t5.0% done\n"

ZFS_POOL = SimpleNamespace(id="tank", fs_type="zfs", mountpoint="/mnt/storage/tank", read_only=False, locked=False)
BTRFS_POOL = SimpleNamespace(id="sda", fs_type="btrfs", mountpoint="/mnt/storage/media", read_only=False, locked=False)
MD_POOL = SimpleNamespace(
    id="md0", fs_type="ext4", pool_type="md_raid1", mountpoint="/mnt/storage/m", read_only=False, locked=False
)


class Machine:
    """lsblk, zpool, btrfs, mdadm and blkid as a test machine answers them; nothing real runs."""

    def __init__(self, **kw):
        self.zpool = kw.get("zpool", ZFS.format(scan="", old="ONLINE", spares=""))
        self.df = kw.get("df", "Data, RAID1: total=1, used=1\n")
        self.scrub = kw.get("scrub", "UUID: x\nStatus: finished\n")
        self.balance = kw.get("balance", "No balance found on '/mnt/storage/media'\n")
        self.replace = kw.get("replace", "Never started")
        self.md = kw.get("md", MD.format(state="clean", extra="", second=MD_OK))
        self.blkid = kw.get("blkid", (2, "", ""))
        self.seen: list[list[str]] = []

    def __call__(self, cmd, feed=None):
        self.seen.append(cmd)
        if cmd[:2] == ["lsblk", "-J"]:
            if "-d" in cmd:
                paths = ["/dev/sda1", "/dev/sdb1", "/dev/sde1"]
                return 0, json.dumps({"blockdevices": [{"path": p, "size": G8} for p in paths]}), ""
            return 0, json.dumps(TREE), ""
        if cmd[:2] == ["zpool", "status"]:
            return 0, self.zpool, ""
        if cmd[:3] == ["btrfs", "filesystem", "show"]:
            return 0, SHOW, ""
        if cmd[:3] == ["btrfs", "filesystem", "df"]:
            return 0, self.df, ""
        if cmd[:3] == ["btrfs", "replace", "status"]:
            return 0, self.replace, ""
        if cmd[:3] == ["btrfs", "replace", "start"]:
            self.replace = "0.0% done, 0 write errs, 0 uncorr. read errs"
        if cmd[:3] == ["btrfs", "scrub", "status"]:
            return 0, self.scrub, ""
        if cmd[:3] == ["btrfs", "balance", "status"]:
            return 0, self.balance, ""
        if cmd[:2] == ["mdadm", "--detail"]:
            return 0, self.md, ""
        if cmd[0] == "blkid":
            return self.blkid
        return 0, "", ""

    def ran(self, *words):
        return [c for c in self.seen if c[: len(words)] == list(words)]


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(dr, "by_id", lambda path: path)
    monkeypatch.setattr(dr, "_watch_rebuild", lambda mount, run: None)


def test_a_zfs_mirror_offers_the_empty_drive_and_its_hot_spare():
    m = Machine(zpool=ZFS.format(scan="", old="ONLINE", spares=SPARES))
    p = sc.plan(ZFS_POOL, m)
    assert p["can"] is True and p["busy"] == "" and p["complete"] is True
    assert [(x["serial"], x["state"]) for x in p["members"]] == [("OLD1", "ONLINE"), ("GOOD2", "ONLINE")]
    assert [(s["serial"], s["kind"]) for s in p["spares"]] == [("SPARE3", "free"), ("HOT5", "hot_spare")]


def test_zfs_copies_with_the_failing_drive_attached_after_the_spare_is_probed():
    m = Machine()
    done = sc.start(ZFS_POOL, "OLD1", "SPARE3", m)
    assert done["started"] is True and done["kind"] == "free"
    assert (done["failing"], done["spare"]) == ("OLD1", "SPARE3")
    probe = m.seen.index(["blkid", "-p", "-o", "export", "/dev/sdc"])
    replace = m.seen.index(["zpool", "replace", "tank", "/dev/sda1", "/dev/sdc"])
    assert probe < replace  # the spare is looked at on the drive itself just before


def test_a_zfs_drive_with_errors_that_still_reads_is_copied_too():
    m = Machine(zpool=ZFS.format(scan="", old="DEGRADED", spares=""))
    assert sc.start(ZFS_POOL, "old1", "spare3", m)["started"] is True  # serials match in any case


def test_zfs_hot_spare_is_activated_by_zfs_itself():
    m = Machine(zpool=ZFS.format(scan="", old="ONLINE", spares=SPARES))
    done = sc.start(ZFS_POOL, "OLD1", "HOT5", m)
    assert done["kind"] == "hot_spare"
    assert m.ran("zpool", "replace") == [["zpool", "replace", "tank", "/dev/sda1", "/dev/sde1"]]
    assert not m.ran("blkid")  # the pool's own spare holds the pool's label


def test_btrfs_reads_the_failing_drive_only_where_no_other_copy_exists():
    m = Machine()
    sc.start(BTRFS_POOL, "OLD1", "SPARE3", m)
    assert m.ran("btrfs", "replace", "start") == [
        ["btrfs", "replace", "start", "-f", "-r", "1", "/dev/sdc", "/mnt/storage/media"]
    ]


def test_mdadm_copies_the_drive_before_it_marks_it_failed():
    m = Machine()
    sc.start(MD_POOL, "OLD1", "SPARE3", m)
    assert m.ran("mdadm", "--manage") == [
        ["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdc"],
        ["mdadm", "--manage", "/dev/md0", "--replace", "/dev/sda1", "--with", "/dev/sdc"],
    ]


@pytest.mark.parametrize(
    ("pool", "machine", "failing", "spare", "key"),
    [
        (ZFS_POOL, Machine(zpool=STRIPE), "OLD1", "SPARE3", "no_copy"),
        (BTRFS_POOL, Machine(df="Data, single: total=1\n"), "OLD1", "SPARE3", "no_copy"),
        (BTRFS_POOL, Machine(df="Data, RAID0: total=1\n"), "OLD1", "SPARE3", "no_copy"),
        (
            ZFS_POOL,
            Machine(zpool=ZFS.format(scan="  scan: scrub in progress since Thu\n", old="ONLINE", spares="")),
            "OLD1",
            "SPARE3",
            "busy_scrub",
        ),
        (ZFS_POOL, Machine(zpool=ZFS.format(scan=RESILVER, old="ONLINE", spares="")), "OLD1", "SPARE3", "busy_rebuild"),
        (BTRFS_POOL, Machine(scrub="Status: running\n"), "OLD1", "SPARE3", "busy_scrub"),
        (BTRFS_POOL, Machine(balance="Balance on '/mnt' is running\n"), "OLD1", "SPARE3", "busy_balance"),
        (BTRFS_POOL, Machine(balance="Balance on '/mnt' is paused\n"), "OLD1", "SPARE3", "busy_balance"),
        (
            MD_POOL,
            Machine(md=MD.format(state="clean, checking", extra="      Check Status : 10% complete\n", second=MD_OK)),
            "OLD1",
            "SPARE3",
            "busy_scrub",
        ),
        (
            MD_POOL,
            Machine(md=MD.format(state="clean, degraded", extra="", second=MD_GONE)),
            "OLD1",
            "SPARE3",
            "incomplete",
        ),
        (ZFS_POOL, Machine(), "SOMEONE", "SPARE3", "no_member"),
        (ZFS_POOL, Machine(zpool=ZFS.format(scan="", old="FAULTED", spares="")), "OLD1", "SPARE3", "gone"),
        (ZFS_POOL, Machine(), "OLD1", "SMALL4", "no_spare"),
        (ZFS_POOL, Machine(), "OLD1", "GOOD2", "no_spare"),  # a drive of the pool is no spare
        (ZFS_POOL, Machine(), "OLD1", "OLD1", "same"),
        (ZFS_POOL, Machine(blkid=(0, "PTTYPE=gpt\n", "")), "OLD1", "SPARE3", "not_empty"),
        (ZFS_POOL, Machine(blkid=(4, "", "blkid: error")), "OLD1", "SPARE3", "not_empty"),
    ],
)
def test_each_refusal_runs_nothing(pool, machine, failing, spare, key):  # fmt: skip
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(pool, failing, spare, machine)
    assert e.value.key == key and str(e.value) == sc.WHY[key]
    changed = (
        machine.ran("zpool", "replace") + machine.ran("btrfs", "replace", "start") + machine.ran("mdadm", "--manage")
    )
    assert not changed


def test_a_read_only_or_locked_pool_is_refused(monkeypatch):
    for attr, key in (("read_only", "read_only"), ("locked", "locked")):
        pool = SimpleNamespace(**{**vars(ZFS_POOL), attr: True})
        with pytest.raises(dr.ReplaceError) as e:
            sc.start(pool, "OLD1", "SPARE3", Machine())
        assert e.value.key == key
    from backend.hardware.pal import pool_registry

    # an encrypted pool whose key the machine does not keep: not copied (tests/test_spare_copy_luks.py)
    monkeypatch.setattr(pool_registry, "on_luks", lambda pool_id: True)
    monkeypatch.setattr("backend.hardware.pal.pool_encryption.has_saved_key", lambda pool_id: False)
    m = Machine()
    assert sc.plan(BTRFS_POOL, m)["why"] == "needs_key"
    with pytest.raises(dr.ReplaceError) as e:
        sc.start(BTRFS_POOL, "OLD1", "SPARE3", m)
    assert e.value.key == "needs_key" and not m.ran("btrfs", "replace", "start") and not m.ran("cryptsetup")


def test_after_the_copy_zfs_says_the_spare_joined_and_the_old_drive_left():
    after = ZFS.format(scan="", old="ONLINE", spares="").replace("/dev/sda1", "/dev/sdc  ")
    end = sc.finish(ZFS_POOL, "OLD1", "SPARE3", Machine(zpool=after))
    assert end == {"ended": True, "joined": True, "old_out": True}
    running = ZFS.format(scan=RESILVER, old="ONLINE", spares="")
    assert sc.finish(ZFS_POOL, "OLD1", "SPARE3", Machine(zpool=running))["ended"] is False


def test_after_the_copy_mdadm_takes_the_copied_drive_out_of_the_array():
    left = (
        "/dev/md0:\n        Raid Level : raid1\n     Used Dev Size : 4194304 (4.00 GiB 4.29 GB)\n"
        "             State : clean\n\n    Number   Major   Minor   RaidDevice State\n"
        "       1       8       17        0      active sync   /dev/sdb1\n"
        "       2       8       33        1      active sync   /dev/sdc\n"
        "       0       8        1        -      faulty   /dev/sda1\n"
    )
    m = Machine(md=left)
    end = sc.finish(MD_POOL, "OLD1", "SPARE3", m)
    assert m.ran("mdadm", "--manage") == [["mdadm", "--manage", "/dev/md0", "--remove", "/dev/sda1"]]
    assert end == {"ended": True, "joined": True, "old_out": True}
    # a copy that stopped: the spare is no member, the old drive is still there
    stopped = sc.finish(MD_POOL, "OLD1", "SPARE3", Machine())
    assert stopped == {"ended": True, "joined": False, "old_out": False}


def test_deciding_only_reads_the_pool():
    """The offer is decided every few minutes: no balance is started, no drive is probed."""
    m = Machine(df="Data, RAID1: total=1, used=1\nData, single: total=1, used=1\n")
    assert sc.plan(BTRFS_POOL, m)["can"] is True
    assert not m.ran("btrfs", "balance", "start") and not m.ran("blkid")
    tidied = Machine(df=m.df)
    assert dr.plan(BTRFS_POOL, tidied)["can"] is True
    assert tidied.ran("btrfs", "balance", "start")  # the replace dialog still tidies up


def test_the_adapter_answers_a_refusal_and_the_door_has_the_operations(monkeypatch):
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter
    from backend.services import host_door

    a = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    monkeypatch.setattr(a, "resolve_pool", lambda pid: ZFS_POOL)
    monkeypatch.setattr(a, "_run_cmd", Machine())
    assert a._copy_to_spare_here("tank", "OLD1", "OLD1") == {"started": False, "why": "same", "message": sc.WHY["same"]}
    assert a._spare_plan_here("tank")["can"] is True
    assert a._finish_spare_copy_here("tank", "OLD1", "SPARE3")["joined"] is False
    for op in ("storage.copy_to_spare", "storage.finish_spare_copy"):
        assert host_door.OPERATIONS[op].args == {"pool_id": (str,), "failing": (str,), "spare": (str,)}
    assert host_door.OPERATIONS["storage.spare_plan"].args == {"pool_id": (str,)}


def test_the_adapter_goes_through_the_door_and_writes_down_the_new_member(monkeypatch):
    from backend.hardware.pal import generic_linux
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    a = GenericLinuxStorageAdapter.__new__(GenericLinuxStorageAdapter)
    asked, noted = [], []
    answer = {"started": True, "old": "/dev/sda1", "new": "/dev/sdc", "kind": "free"}
    monkeypatch.setattr(generic_linux, "_through_door", lambda op, here, **kw: asked.append((op, kw)) or answer)
    monkeypatch.setattr(generic_linux, "members_after_replace", lambda *args: noted.append(args))
    assert a.copy_to_spare("tank", "OLD1", "SPARE3")["started"] is True
    assert asked[-1] == ("storage.copy_to_spare", {"pool_id": "tank", "failing": "OLD1", "spare": "SPARE3"})
    assert noted == []  # the record keeps the failing drive until the copy is done
    answer["kind"] = "hot_spare"
    a.copy_to_spare("tank", "OLD1", "HOT5")
    a.spare_plan("tank")
    answer.clear()
    answer.update(ended=False, joined=False, old_out=False)
    a.finish_spare_copy("tank", "OLD1", "SPARE3", old="/dev/sda1", new="/dev/sdc")
    answer.update(ended=True, joined=False)  # the copy stopped: the record still names the failing drive
    a.finish_spare_copy("tank", "OLD1", "SPARE3", old="/dev/sda1", new="/dev/sdc")
    assert noted == []
    answer.update(joined=True, old_out=True)
    a.finish_spare_copy("tank", "OLD1", "HOT5")  # a hot spare only stands in: the record keeps its drives
    assert noted == []
    a.finish_spare_copy("tank", "OLD1", "SPARE3", old="/dev/sda1", new="/dev/sdc")
    assert noted == [("tank", "/dev/sda1", "/dev/sdc")]
    assert asked[-1] == ("storage.finish_spare_copy", {"pool_id": "tank", "failing": "OLD1", "spare": "SPARE3"})
    assert [op for op, _ in asked][:3] == ["storage.copy_to_spare", "storage.copy_to_spare", "storage.spare_plan"]


def test_beside_another_nas_system_the_adapter_refuses():
    from backend.hardware.pal.base import PlatformCapabilityError
    from backend.hardware.pal.unraid import UnraidStorageAdapter

    a = UnraidStorageAdapter.__new__(UnraidStorageAdapter)
    calls = (
        lambda: a.spare_plan("x"),
        lambda: a.copy_to_spare("x", "a", "b"),
        lambda: a.finish_spare_copy("x", "a", "b"),
    )
    for call in calls:
        with pytest.raises(PlatformCapabilityError):
            call()
