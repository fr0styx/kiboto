"""drvcv-i: taking a pool's drive out of use before it is pulled, and putting it back (the replacement
guide's bay step). Every refusal (no copy, already degraded, a rebuild, btrfs, the system drive,
read-only, not a member, the tool refusing), ZFS offline/online, mdadm fail/remove and re-add (or
add, only for a drive carrying the array's own id), the door operation, the record of when it went
out, and the routes (administrators only, confirmed). Fakes only: no pool tool is ever run."""

import time
import types

import pytest

from backend.hardware.pal import drive_out, drive_replace
from backend.hardware.pal.base import PoolMember, StoragePool
from tests.test_drive_replace_guide import machine  # noqa: F401  (the fixture)

TANK = StoragePool(id="tank", name="Tank", pool_type="zfs_mirror", fs_type="zfs", fs_profile="mirror",
                   members=[PoolMember(name="a", device="sda1"), PoolMember(name="b", device="sdb1")])  # fmt: skip
MD = StoragePool(id="md0", name="Mirror", pool_type="md_raid1", fs_type="ext4", fs_profile="raid1",
                 members=[PoolMember(name="a", device="sda1"), PoolMember(name="b", device="sdb1")])  # fmt: skip
A = "/dev/disk/by-id/ata-A-part1"
B = "/dev/disk/by-id/ata-B-part1"


def member(mid, serial, state="ONLINE"):
    return {"id": mid, "label": mid, "state": state, "serial": serial, "model": "Disk", "size_bytes": 8}


def plan(fs="zfs", members=None, can=True, why="", running=False):
    members = [member(A, "SA"), member(B, "SB")] if members is None else members
    return {"pool": "tank", "fs": fs, "can": can, "why": why, "members": members, "drives": [],
            "progress": {"running": running, "percent": None}}  # fmt: skip


def _acts(run):
    """What the runner was asked to do, leaving out lsblk's look at which drives carry the serial."""
    return [c for c in run.calls if c[0] != "lsblk"]


class Runner:
    """A fake command runner: records each command, answers from `answers` (first word match) and runs
    `then[key]()` after a matching command (the pool changing because of it)."""

    def __init__(self, answers=None, then=None):
        self.calls = []
        self.answers = answers or {}
        self.then = then or {}

    def __call__(self, cmd, feed=None):
        self.calls.append(list(cmd))
        for key, act in self.then.items():
            if " ".join(cmd).startswith(key):
                act()
        for key, ans in self.answers.items():
            if " ".join(cmd).startswith(key):
                return ans
        return 0, "", ""

    def tool(self, name):
        return [c for c in self.calls if c[0] == name]


@pytest.fixture
def the_plan(monkeypatch):
    """The pool as its tool reads it: box["plan"], or the next of box["queue"] (successive reads)."""
    box = {"plan": plan(), "queue": [], "reads": 0, "sleeps": []}

    def fake(pool, run, tidy=True):
        assert tidy is False  # only reads: a btrfs pool is never balanced from here
        box["reads"] += 1
        return box["queue"].pop(0) if box["queue"] else box["plan"]

    monkeypatch.setattr(drive_replace, "plan", fake)
    monkeypatch.setattr(drive_out, "_sleep", box["sleeps"].append)  # no real waiting
    return box


def becomes(box, p):
    return lambda: box.update(plan=p)


OFF = plan(members=[member(A, "SA"), member(B, "SB", "OFFLINE")])


# --- the rules ------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("p", "system", "why"),
    [
        (plan(), False, ""),
        (plan(fs="btrfs"), False, "btrfs"),
        (plan(fs="ext4", can=False, why="one_drive"), False, "no_copy"),
        (plan(can=False, why="no_copy"), False, "no_copy"),  # a stripe, a single disk
        (plan(members=[member(A, "SB")]), False, "no_copy"),  # one drive left in the list
        (plan(why="no_status"), False, "no_status"),
        (plan(members=[member(A, "SA")]), False, "no_member"),
        (plan(members=[member(A, "SA"), member(B, "SB", "OFFLINE")]), False, "out"),
        (plan(), True, "system"),
        (plan(running=True), False, "busy"),
        (plan(members=[member(A, "SA", "FAULTED"), member(B, "SB")]), False, "degraded"),
        (plan(members=[member(A, "SA", "OFFLINE"), member(B, "SB")]), False, "degraded"),
        (plan(members=[member(A, "SA", "MISSING"), member(B, "SB")]), False, "degraded"),
        (
            plan(fs="md", members=[member("/dev/sda1", "SA", "REBUILDING"), member("/dev/sdb1", "SB")]),
            False,
            "degraded",
        ),
    ],
)
def test_why_not_refuses_when_the_pool_would_have_no_copy_left(p, system, why):
    assert drive_out.why_not(p, "SB", system) == why


def test_every_refusal_has_a_plain_sentence():
    for key in ("btrfs", "no_copy", "degraded", "busy", "system", "read_only", "no_member", "no_status", "not_there"):
        assert drive_out.REASONS[key].endswith(".")


# --- ZFS ------------------------------------------------------------------------------------------
def test_zfs_takes_the_drive_offline_and_brings_it_back(the_plan):
    run = Runner()
    done = drive_out.take_out(TANK, "SB", run, system_devices={"/dev/nvme0n1p2"})
    assert done == {"done": True, "out": True, "pool": "tank", "member": B}
    assert _acts(run) == [["zpool", "offline", "tank", B]]
    the_plan["plan"] = OFF
    assert drive_out.take_out(TANK, "SB", run)["already"] is True  # twice is once
    assert len(run.tool("zpool")) == 1
    run = Runner(then={"zpool online": becomes(the_plan, plan())})
    back = drive_out.put_back(TANK, "SB", run)
    assert back["out"] is False and back["member"] == B
    # it is read before (it answers), put back, then the pool is read again for a few seconds: still in use
    assert _acts(run) == [
        ["dd", f"if={B}", "of=/dev/null", "bs=4096", "count=1", "iflag=direct"],
        ["zpool", "online", "tank", B],
    ]
    assert the_plan["sleeps"] == [drive_out.SETTLE_PAUSE_S] * (drive_out.SETTLE_READS - 1)
    assert drive_out.put_back(TANK, "SB", run)["already"] is True
    assert len(run.tool("zpool")) == 1


@pytest.mark.parametrize("after", ["FAULTED", "UNAVAIL", "REMOVED", "gone"])
def test_zfs_a_drive_that_does_not_stay_in_is_taken_out_again(the_plan, after):
    """A pulled drive still listed by the system: `zpool online` says yes and ZFS faults it right after."""
    the_plan["plan"] = OFF
    bad = plan(members=[member(A, "SA")] + ([] if after == "gone" else [member(B, "SB", after)]))
    # the first read after still says ONLINE; the fault comes a moment later
    run = Runner(then={"zpool online": lambda: the_plan.update(queue=[plan()], plan=bad)})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "SB", run)
    assert e.value.key == "not_there" and "plugged in" in str(e.value)
    assert run.tool("zpool") == [["zpool", "online", "tank", B], ["zpool", "offline", "tank", B]]


def test_zfs_a_drive_that_does_not_answer_is_not_put_back(the_plan):
    the_plan["plan"] = OFF
    run = Runner({"dd ": (1, "", "Input/output error")})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "SB", run)
    assert e.value.key == "not_there" and run.tool("zpool") == []


@pytest.mark.parametrize(
    ("p", "pool", "serial", "system", "key"),
    [
        (plan(members=[member(A, "SA", "DEGRADED"), member(B, "SB")]), TANK, "SB", set(), "degraded"),
        (plan(can=False, why="no_copy"), TANK, "SB", set(), "no_copy"),
        (plan(running=True), TANK, "SB", set(), "busy"),
        (plan(fs="btrfs"), TANK, "SB", set(), "btrfs"),
        (plan(), TANK.model_copy(update={"read_only": True}), "SB", set(), "read_only"),
        (plan(), TANK, "NOPE", set(), "no_member"),
        (plan(), TANK, "-rf", set(), "no_member"),  # not a serial at all
        (plan(), TANK, "SB", {"/dev/disk/by-id/ata-B-part1"}, "system"),
    ],
)
def test_take_out_refuses_and_runs_nothing(the_plan, monkeypatch, p, pool, serial, system, key):
    monkeypatch.setattr(drive_out.os.path, "realpath", lambda x: x)  # the fake paths are their own real paths
    the_plan["plan"] = p
    run = Runner()
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(pool, serial, run, system_devices=system)
    assert e.value.key == key and str(e.value) == drive_out.REASONS[key]
    assert run.calls == []


def test_the_tools_refusal_is_said_with_its_last_line(the_plan):
    run = Runner({"zpool offline": (1, "", "cannot offline x\nno valid replicas")})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "SB", run)
    assert (e.value.key, str(e.value)) == ("failed", "no valid replicas")
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "SB", Runner({"zpool offline": (1, "", "")}))
    assert (e.value.key, str(e.value)) == ("failed", drive_out.REASONS["failed"])


@pytest.mark.parametrize(
    ("p", "key"),
    [
        (plan(why="no_status"), "no_status"),
        (plan(members=[member(A, "SA")]), "not_there"),  # pulled: lsblk no longer sees its serial
        (plan(members=[member(A, "SA"), member(B, "SB", "UNAVAIL")]), "not_out"),
        (plan(fs="btrfs"), "not_out"),
    ],
)
def test_put_back_refuses_and_runs_nothing(the_plan, p, key):
    the_plan["plan"] = p
    run = Runner()
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "SB", run)
    assert e.value.key == key and run.tool("zpool") == []


# --- mdadm ----------------------------------------------------------------------------------------
MD_UUID = "MD_UUID=1111:2222:3333:4444"
MD_OUT = plan(fs="md", members=[member("/dev/sda1", "SA"), member("", "", "MISSING")])
MD_BACK = plan(fs="md", members=[member("/dev/sda1", "SA"), member("/dev/sdb1", "SB", "REBUILDING")])


def test_md_fails_and_removes_then_re_adds(the_plan, monkeypatch):
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("/dev/sdb1", "SB")])
    run = Runner()
    assert drive_out.take_out(MD, "SB", run)["member"] == "/dev/sdb1"
    assert run.tool("mdadm") == [
        ["mdadm", "--manage", "/dev/md0", "--fail", "/dev/sdb1"],
        ["mdadm", "--manage", "/dev/md0", "--remove", "/dev/sdb1"],
    ]
    # out: its slot is empty and lsblk still sees the drive by its serial
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("", "", "MISSING")])
    monkeypatch.setattr(
        drive_replace, "drive_info", lambda run: {"/dev/sdb": {"serial": "SB"}, "/dev/sdb1": {"serial": "SB"}}
    )
    run = Runner({
        "mdadm --detail --export": (0, MD_UUID + "\n", ""),
        "mdadm --examine --export /dev/sdb1": (0, MD_UUID + "\n", ""),
        "mdadm --examine --export /dev/sdb": (1, "", "no md superblock"),
    }, then={"mdadm --manage /dev/md0 --re-add": becomes(the_plan, MD_BACK)})  # fmt: skip
    assert drive_out.put_back(MD, "SB", run)["member"] == "/dev/sdb1"
    assert run.calls[-1] == ["mdadm", "--manage", "/dev/md0", "--re-add", "/dev/sdb1"]
    assert ["dd", "if=/dev/sdb1", "of=/dev/null", "bs=4096", "count=1", "iflag=direct"] in run.calls
    assert ["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdb1"] not in run.calls


def test_md_without_a_bitmap_adds_it_again_and_only_a_drive_of_this_array(the_plan, monkeypatch):
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("", "", "MISSING")])
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {"/dev/sdb1": {"serial": "SB"}})
    run = Runner({
        "mdadm --detail --export": (0, MD_UUID, ""),
        "mdadm --examine --export": (0, MD_UUID, ""),
        "mdadm --manage /dev/md0 --re-add": (1, "", "not possible"),
    }, then={"mdadm --manage /dev/md0 --add": becomes(the_plan, MD_BACK)})  # fmt: skip
    drive_out.put_back(MD, "SB", run)
    assert run.calls[-1] == ["mdadm", "--manage", "/dev/md0", "--add", "/dev/sdb1"]
    # a drive with another array's id is never added
    the_plan["plan"] = MD_OUT
    run = Runner({"mdadm --detail --export": (0, MD_UUID, ""), "mdadm --examine --export": (0, "MD_UUID=9:9:9:9", "")})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run)
    assert e.value.key == "not_there" and not [c for c in run.calls if "--add" in c or "--re-add" in c]
    # the array's id unreadable: nothing is added
    run = Runner({"mdadm --detail --export": (1, "", "")})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run)
    assert e.value.key == "no_status"


@pytest.mark.parametrize("after", ["FAULTY", "gone"])
def test_md_a_drive_that_does_not_stay_in_is_taken_out_again(the_plan, monkeypatch, after):
    the_plan["plan"] = MD_OUT
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {"/dev/sdb1": {"serial": "SB"}})
    bad = (
        MD_OUT
        if after == "gone"
        else plan(fs="md", members=[member("/dev/sda1", "SA"), member("/dev/sdb1", "SB", "FAULTY")])
    )
    run = Runner(
        {"mdadm --detail --export": (0, MD_UUID, ""), "mdadm --examine --export": (0, MD_UUID, "")},
        then={"mdadm --manage /dev/md0 --re-add": becomes(the_plan, bad)},
    )
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run)
    assert e.value.key == "not_there"
    assert run.tool("mdadm")[-2:] == [
        ["mdadm", "--manage", "/dev/md0", "--fail", "/dev/sdb1"],
        ["mdadm", "--manage", "/dev/md0", "--remove", "/dev/sdb1"],
    ]


def test_md_a_drive_added_back_as_a_spare_before_the_rebuild_starts_stays(the_plan, monkeypatch):
    the_plan["plan"] = MD_OUT
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {"/dev/sdb1": {"serial": "SB"}})
    spare = [member("/dev/sda1", "SA"), member("/dev/sdb1", "SB", "SPARE")]
    run = Runner(
        {"mdadm --detail --export": (0, MD_UUID, ""), "mdadm --examine --export": (0, MD_UUID, "")},
        then={
            "mdadm --manage /dev/md0 --re-add": lambda: the_plan.update(
                queue=[plan(fs="md", members=spare, running=True)], plan=MD_BACK
            )
        },
    )
    assert drive_out.put_back(MD, "SB", run)["out"] is False
    assert ["mdadm", "--manage", "/dev/md0", "--fail", "/dev/sdb1"] not in run.calls
    # a spare with nothing being filled is not in use
    the_plan["plan"] = MD_OUT
    run.then = {"mdadm --manage /dev/md0 --re-add": becomes(the_plan, plan(fs="md", members=spare))}
    with pytest.raises(drive_out.OutError):
        drive_out.put_back(MD, "SB", run)
    assert run.calls[-1] == ["mdadm", "--manage", "/dev/md0", "--remove", "/dev/sdb1"]


def test_md_a_drive_that_does_not_answer_is_not_put_back(the_plan, monkeypatch):
    the_plan["plan"] = MD_OUT
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {"/dev/sdb1": {"serial": "SB"}})
    run = Runner(
        {"mdadm --detail --export": (0, MD_UUID, ""), "mdadm --examine --export": (0, MD_UUID, ""), "dd ": (1, "", "")}
    )
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run)
    assert e.value.key == "not_there" and not [c for c in run.calls if "--manage" in c]


def test_md_put_back_needs_an_empty_slot_and_skips_a_drive_still_in(the_plan):
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("/dev/sdb1", "SB")])
    assert drive_out.put_back(MD, "SB", Runner())["already"] is True
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("/dev/sdc1", "SC")])
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", Runner())
    assert e.value.key == "not_out"


# --- the adapter and the host door ------------------------------------------------------------------
def test_the_adapter_goes_through_the_door_and_answers_refusals_as_data(monkeypatch, the_plan):
    from backend import door
    from backend.hardware.pal import generic_linux, pool_live
    from backend.services import host_door

    # the serial-only operation stays for an older web process during an update (kiboto-host-door rules)
    assert host_door.OPERATIONS["storage.drive_use"].args == {"pool_id": (str,), "serial": (str,), "out": (bool,)}
    assert host_door.OPERATIONS["storage.drive_use_on"].args == {
        "pool_id": (str,),
        "serial": (str,),
        "dev": (str,),
        "out": (bool,),
    }
    sent = []
    monkeypatch.setattr(door, "via", lambda op, here, **kw: sent.append((op, kw)) or here(**kw))
    adapter = generic_linux.GenericLinuxStorageAdapter.__new__(generic_linux.GenericLinuxStorageAdapter)
    monkeypatch.setattr(adapter, "resolve_pool", lambda pool_id, **_kw: TANK, raising=False)
    run = Runner()
    monkeypatch.setattr(adapter, "_run_cmd", run, raising=False)
    monkeypatch.setattr(pool_live, "system_devices", lambda run, **_kw: set())
    assert adapter.drive_use("tank", "SB", True)["out"] is True
    assert sent == [("storage.drive_use", {"pool_id": "tank", "serial": "SB", "out": True})]
    the_plan["plan"] = plan(running=True)
    assert adapter.drive_use("tank", "SA", True) == {"done": False, "why": "busy", "message": drive_out.REASONS["busy"]}
    the_plan["plan"] = OFF
    run.then = {"zpool online": becomes(the_plan, plan())}
    assert adapter.drive_use("tank", "SB", False)["out"] is False
    assert run.tool("zpool") == [["zpool", "offline", "tank", B], ["zpool", "online", "tank", B]]


def test_other_hosts_refuse():
    from backend.hardware.pal.base import PlatformCapabilityError
    from backend.hardware.pal.unraid import UnraidStorageAdapter

    with pytest.raises(PlatformCapabilityError):
        UnraidStorageAdapter.__new__(UnraidStorageAdapter).drive_use("tank", "SB", True)


# --- the guide: the record, the state shown, the routes --------------------------------------------
@pytest.fixture
def guide_box(monkeypatch, tmp_path):
    from backend import config
    from backend.services import drive_check, drive_replace_guide, drive_write_pass

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    state = types.SimpleNamespace(answer={"done": True, "out": True, "pool": "tank"}, calls=[], os_drive=False,
                                  pools=[TANK], here=True, devs=[])  # fmt: skip

    def drive_use(pool_id, serial, out, dev="", **_kw):
        state.calls.append((pool_id, serial, out))
        state.devs.append(dev)
        return None if state.answer is None else {**state.answer, "out": out}

    adapter = types.SimpleNamespace(list_pools=lambda: state.pools, drive_use=drive_use)
    monkeypatch.setattr("backend.hardware.pal_storage.get_storage_platform", lambda: adapter)
    monkeypatch.setattr(drive_check, "kernel_name", lambda dev: dev if state.here else None)
    monkeypatch.setattr(drive_check, "parts", lambda dev: [dev, dev + "1"])
    monkeypatch.setattr(drive_check, "in_use", lambda dev: "os" if state.os_drive else "pool")
    monkeypatch.setattr(drive_write_pass, "identity", lambda dev: {"serial": "S" + dev[-1].upper(), "model": "Disk"})
    return state, drive_replace_guide


def test_use_drive_keeps_when_it_went_out_and_forgets_it_when_back(guide_box):
    state, g = guide_box
    done = g.use_drive("sdb", True, now=1000.0)
    assert done == {"out": True, "since": 1000.0, "pool": "tank", "already": False, "member": ""}
    assert state.calls == [("tank", "SB", True)] and state.devs == ["sdb"]  # the drive the page chose goes too
    assert g.out_records()["SB"] == {"pool": "tank", "dev": "sdb", "since": 1000.0}
    state.answer = {"done": True, "already": True, "pool": "tank"}
    again = g.use_drive("sdb", True, now=2000.0)
    assert (again["since"], again["already"]) == (1000.0, True)  # already out: its first time stays
    # an mdadm drive taken out is no longer one of the array's: its pool comes from the record
    state.pools = []
    # put back but it does not answer (drive_out re-offlines it): refused, and the record stays
    state.answer = {"done": False, "why": "not_there", "message": drive_out.REASONS["not_there"]}
    with pytest.raises(g.OutRefused) as e:
        g.use_drive("sdb", False)
    assert e.value.key == "not_there" and g.out_records()["SB"]["since"] == 1000.0
    state.answer = {"done": True, "pool": "tank"}
    assert g.use_drive("sdb", False) == {"out": False, "since": None, "pool": "tank", "already": False, "member": ""}
    assert g.out_records() == {} and state.calls[-1] == ("tank", "SB", False)
    with pytest.raises(g.OutRefused) as e:
        g.use_drive("sdb", False)
    assert e.value.key == "no_member"


def test_use_drive_refusals(guide_box):
    state, g = guide_box
    state.os_drive = True
    with pytest.raises(g.OutRefused) as e:
        g.use_drive("sdb", True)
    assert e.value.key == "system" and state.calls == []
    state.os_drive = False
    state.answer = {"done": False, "why": "degraded", "message": drive_out.REASONS["degraded"]}
    with pytest.raises(g.OutRefused) as e:
        g.use_drive("sdb", True)
    assert (e.value.key, str(e.value)) == ("degraded", drive_out.REASONS["degraded"])
    assert g.out_records() == {}
    state.answer = None
    with pytest.raises(g.OutRefused) as e:
        g.use_drive("sdb", True)
    assert e.value.key == "failed"
    state.here = False
    with pytest.raises(LookupError):
        g.use_drive("sdb", True)


def test_the_guide_says_whether_it_is_out_and_whether_it_may_go(guide_box):
    _state, g = guide_box
    assert g.out_state("SB", None, None, False) == {"out": False, "since": None, "can": False, "why": "no_pool"}
    btrfs = TANK.model_copy(update={"fs_type": "btrfs"})
    assert g.out_state("SB", btrfs, None, False)["why"] == "btrfs"
    assert g.out_state("SB", TANK.model_copy(update={"read_only": True}), None, False)["why"] == "read_only"
    assert g.out_state("SB", TANK, None, False)["why"] == "no_status"
    assert (
        g.out_state("SB", TANK.model_copy(update={"fs_type": "ext4", "pool_type": "ext4"}), None, False)["why"]
        == "no_copy"
    )
    assert g.out_state("SB", TANK, plan(), False) == {"out": False, "since": None, "can": True, "why": ""}
    assert g.out_state("SB", TANK, plan(running=True), False)["why"] == "busy"
    assert g.out_state("SB", TANK, plan(), True)["why"] == "system"
    g.note_out("SB", "tank", "sdb", 1234.0)
    offline = plan(members=[member(A, "SA"), member(B, "SB", "OFFLINE")])
    assert g.out_state("SB", TANK, offline, False) == {"out": True, "since": 1234.0, "can": False, "why": ""}
    md_out = plan(fs="md", members=[member("/dev/sda1", "SA"), member("", "", "MISSING")])
    assert g.out_state("SB", MD, md_out, False)["out"] is True
    g.forget_out("SB")
    g.forget_out("SB")  # twice is fine
    assert g.out_state("SB", MD, md_out, False)["out"] is False


def _as(monkeypatch, scopes):
    monkeypatch.setattr(
        "backend.auth.get_current_session",
        lambda tok: {"user_id": "u_sam", "username": "sam", "role_id": "storage_admin", "scopes": scopes},
    )
    return {"Authorization": "Bearer x"}


@pytest.mark.real_confirmations
def test_the_routes_are_for_administrators_and_taking_out_is_confirmed(client, auth_headers, guide_box, monkeypatch):
    state, _g = guide_box
    url = "/api/drives/sdb/out-of-use"
    asked = client.post(url, headers=auth_headers)
    assert asked.status_code == 428 and asked.json()["action"] == "storage.drive.out_of_use" and state.calls == []
    token = client.post(
        "/api/confirmations", headers=auth_headers, json={"action": "storage.drive.out_of_use", "target": "sdb"}
    ).json()["token"]
    logged = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event",
        lambda ev, status, **kw: ev.startswith("storage.drive") and logged.append((ev, status, kw["details"])),
    )
    done = client.post(url, headers={**auth_headers, "X-Confirm-Token": token})
    assert done.status_code == 200 and done.json()["out"] is True and done.json()["pool"] == "tank"
    assert done.json()["already"] is False
    # again: answered with the first time and `already`, and logged as a repeat, not a second change
    state.answer = {"done": True, "already": True, "pool": "tank"}
    token = client.post(
        "/api/confirmations", headers=auth_headers, json={"action": "storage.drive.out_of_use", "target": "sdb"}
    ).json()["token"]
    again = client.post(url, headers={**auth_headers, "X-Confirm-Token": token}).json()
    assert again["already"] is True and again["since"] == done.json()["since"]
    # put back, but the drive does not answer: refused, still out of use, a failure in the log
    state.answer = {"done": False, "why": "not_there", "message": drive_out.REASONS["not_there"]}
    res = client.post("/api/drives/sdb/back-in-use", headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "drive_out_not_there"
    assert _g.out_records()["SB"]["since"] == done.json()["since"]
    state.answer = {"done": True, "pool": "tank", "member": B}
    back = client.post("/api/drives/sdb/back-in-use", headers=auth_headers)  # no question to put it back
    assert back.status_code == 200
    assert back.json() == {"out": False, "since": None, "pool": "tank", "already": False, "member": B}
    assert [(ev, status) for ev, status, _d in logged] == [
        ("storage.drive_out_of_use", "success"),
        ("storage.drive_out_of_use", "unchanged"),
        ("storage.drive_back_in_use", "failure"),
        ("storage.drive_back_in_use", "success"),
    ]
    assert logged[2][2] == {"dev": "sdb", "why": "not_there"} and logged[1][2]["already"] is True
    assert logged[3][2]["member"] == B  # the member the pool's tool acted on is in the security log
    # a storage administrator may not: administrators only
    h = _as(monkeypatch, ["storage:admin", "storage:read", "system:view"])
    assert client.post("/api/drives/sdb/back-in-use", headers=h).status_code == 403
    assert client.post("/api/drives/../x/back-in-use", headers=auth_headers).status_code in (404, 422)


def test_the_routes_say_why_not(client, auth_headers, guide_box):
    state, _g = guide_box
    state.answer = {"done": False, "why": "degraded", "message": drive_out.REASONS["degraded"]}
    res = client.post("/api/drives/sdb/back-in-use", headers=auth_headers)
    assert res.status_code == 409 and res.json()["error"] == "drive_out_degraded"
    state.here = False
    res = client.post("/api/drives/sdb/back-in-use", headers=auth_headers)
    assert res.status_code == 404


def test_the_guide_route_says_who_may(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        "backend.services.drive_replace_guide.build", lambda dev: {"dev": dev, "out": {"out": False, "can": True}}
    )
    monkeypatch.setattr("backend.api.drive_check._copy_offer", lambda dev: None)
    assert client.get("/api/drives/sdb/replace-guide", headers=auth_headers).json()["out"]["may"] is True
    h = _as(monkeypatch, ["storage:admin", "storage:read", "system:view"])
    assert client.get("/api/drives/sdb/replace-guide", headers=h).json()["out"] == {
        "out": False,
        "can": True,
        "may": False,
    }


def test_a_platform_that_cannot_says_so(client, auth_headers, guide_box, monkeypatch):
    from backend.hardware.pal.base import PlatformCapabilityError

    def refuse(*_a, **_kw):
        raise PlatformCapabilityError("Take drives out in the host system's own storage settings.")

    monkeypatch.setattr("backend.services.drive_replace_guide.use_drive", refuse)
    res = client.post("/api/drives/sdb/back-in-use", headers=auth_headers)
    assert res.status_code == 403 and res.json()["error"] == "drive_out_elsewhere"


def test_the_guide_keeps_the_pool_of_an_mdadm_drive_taken_out(machine, monkeypatch, tmp_path):
    from backend import config
    from backend.services import drive_replace_guide as g

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    machine.pool = machine.pool.model_copy(update={"members": [PoolMember(name="b", device="sdb")]})
    assert g.build("sda")["pool"] is None  # not one of its drives, and not taken out here
    g.note_out("S-A", "tank", "sda", 1000.0)
    assert g.build("sda")["pool"]["id"] == "tank"


# --- the pool's alerts: a drive taken out of use on purpose -------------------------------------------
def _tank(*states):
    members = [
        PoolMember(name=dev, device=dev, id=f"ata-WDC_WD40EFRX_{serial}-part1", status=st) for dev, serial, st in states
    ]
    status = "DEGRADED" if any(st != "ONLINE" for _d, _s, st in states) else "ONLINE"
    return StoragePool(id="tank", name="tank", pool_type="zfs_pool", fs_type="zfs", status=status, members=members)


OUT_REC = {"SB": {"pool": "tank", "dev": "sdb", "since": 1_800_000_000.0}}
AT = time.strftime("%H:%M", time.localtime(1_800_000_000))  # the NAS's own clock, whatever zone the test runs in
WHERE = {"sdb": {"bay": 2, "m2": False, "model": "WDC WD40EFRX"}}


def _pool_items(pool, records, now=1_800_000_600.0):
    from backend.services import pool_alerts

    return pool_alerts.problems([pool], {}, records, lambda dev: WHERE.get(dev), now)


def test_a_drive_taken_out_of_use_is_a_warning_and_the_pool_says_why(monkeypatch):
    from backend.services import pool_alerts

    items = _pool_items(_tank(("sda", "SA", "ONLINE"), ("sdb", "SB", "OFFLINE")), OUT_REC)
    by_kind = {i["kind"]: i for i in items}
    assert sorted((i["kind"], i["level"]) for i in items) == [
        ("drive_out_of_use", "warning"),
        ("pool_degraded", "critical"),
    ]
    out = by_kind["drive_out_of_use"]
    assert (out["subject"], out["detail"], out["dev"], out["serial"]) == ("Bay 2 (WDC WD40EFRX)", AT, "sdb", "SB")
    assert pool_alerts._text(out)[0] == f"Bay 2 (WDC WD40EFRX) is out of use since {AT}"
    assert "Finish the replacement in Drive Health" in pool_alerts._text(out)[1]
    assert f"Einschub 2 (WDC WD40EFRX) ist seit {AT}" in pool_alerts._text(out, "de")[0]
    # the pool still runs without its second copy: critical, worded as what happened
    assert by_kind["pool_degraded"]["because"] == "out_of_use"
    assert pool_alerts._text(by_kind["pool_degraded"])[0].endswith("because a drive was taken out of use")
    # a day later the date is said too; matched by its device name when its id is not a by-id name
    later = _pool_items(_tank(("sda", "SA", "ONLINE"), ("sdb", "XX", "OFFLINE")), OUT_REC, now=1_800_100_000.0)
    assert next(i for i in later if i["kind"] == "drive_out_of_use")["detail"] == time.strftime(
        "%Y-%m-%d %H:%M", time.localtime(1_800_000_000)
    )


@pytest.mark.parametrize(
    "states, records",
    [
        ((("sda", "SA", "ONLINE"), ("sdb", "SB", "OFFLINE")), {}),  # offline without a record
        ((("sda", "SA", "ONLINE"), ("sdb", "SB", "FAULTED")), OUT_REC),  # faulted: a record does not hide it
        ((("sda", "SA", "ONLINE"), ("sdb", "SB", "UNAVAIL")), OUT_REC),
        ((("sda", "SA", "ONLINE"), ("sdb", "SB", "REMOVED")), OUT_REC),
        ((("sda", "SA", "ONLINE"), ("sdb", "SB", "OFFLINE")), {"SB": {**OUT_REC["SB"], "pool": "other"}}),
    ],
)
def test_anything_else_keeps_todays_critical_alert(states, records):
    items = _pool_items(_tank(*states), records)
    assert sorted((i["kind"], i["level"]) for i in items) == [
        ("disk_disabled", "critical"),
        ("pool_degraded", "critical"),
    ]
    assert "because" not in next(i for i in items if i["kind"] == "pool_degraded")


def test_the_pool_says_out_of_use_only_when_that_is_all_that_is_wrong():
    items = _pool_items(_tank(("sda", "SA", "FAULTED"), ("sdb", "SB", "OFFLINE"), ("sdc", "SC", "ONLINE")), OUT_REC)
    kinds = sorted((i["kind"], i["level"]) for i in items)
    assert kinds == [("disk_disabled", "critical"), ("drive_out_of_use", "warning"), ("pool_degraded", "critical")]
    assert "because" not in next(i for i in items if i["kind"] == "pool_degraded")


def test_out_of_use_is_sent_once_as_a_warning_and_opens_its_guide(monkeypatch, tmp_path):
    from backend import config
    from backend.services import pool_alerts, status_summary

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    items = _pool_items(_tank(("sda", "SA", "ONLINE"), ("sdb", "SB", "OFFLINE")), OUT_REC)
    monkeypatch.setattr(pool_alerts, "current", lambda max_age=0, now=None: items)
    sent = []
    pool_alerts.check_and_alert(now=1_800_000_600.0, send=lambda **kw: sent.append(kw))
    assert sorted(m["level"] for m in sent) == ["critical", "warning"]
    assert not [m for m in sent if "OFFLINE" in m["title"]]
    sent.clear()
    pool_alerts.check_and_alert(now=1_800_000_600.0 + 2 * 86400, send=lambda **kw: sent.append(kw))
    assert [m["dedup_key"] for m in sent] == ["pool:tank:degraded:reminder"]  # only the critical one again
    opens = {i["kind"]: i["open"] for i in status_summary._pools()}
    assert opens["drive_out_of_use"] == "drives/out" and opens["pool_degraded"] == "storage"


def test_a_missing_drive_taken_out_of_use_points_at_its_pools_alert():
    from backend.services import drive_alerts

    items = _pool_items(_tank(("sda", "SA", "ONLINE"), ("sdb", "SB", "OFFLINE")), OUT_REC)
    assert drive_alerts._pool_telling({"dev": "sdb", "serial": "SB"}, items) == "tank"


def test_where_reads_the_bay_map_and_the_cached_drive_list(monkeypatch):
    from backend.hardware import disks
    from backend.services import drive_replace_guide, pool_alerts

    monkeypatch.setattr(drive_replace_guide, "bay_of", lambda dev: {"kind": "m2", "slot": 1, "label": ""})
    monkeypatch.setattr(disks, "_drive_model", lambda dev: "Samsung 990")
    assert pool_alerts._where("nvme1n1") == {"bay": 1, "m2": True, "model": "Samsung 990"}
    item = {"kind": "drive_out_of_use", "bay": 1, "m2": True, "model": "Samsung 990", "detail": "08:00", "subject": "x"}
    assert pool_alerts._text(item)[0] == "M.2 slot 1 (Samsung 990) is out of use since 08:00"
    monkeypatch.setattr(drive_replace_guide, "bay_of", lambda dev: None)
    monkeypatch.setattr(disks, "_drive_model", lambda dev: "")
    assert pool_alerts._place_en(pool_alerts._where("sdq"), "sdq") == "sdq"
