"""A11-SEC-3: "Take out of use" names the drive by serial, and two drives in a dual dock often report
the bridge's one serial. A serial two pool members or two drives share is refused (the wrong drive
of a mirror would go offline, and the admin then pulls the other one); and the drive the page chose
goes to the host door by its kernel name too: the member acted on must sit on that very drive."""

import json
import os

import pytest

from backend.hardware.pal import drive_out, drive_replace
from tests.test_drvcv_i_drive_out import (
    MD,
    TANK,
    Runner,
    member,
    plan,
    the_plan,  # noqa: F401  (the fixture)
)

SDB1, SDC1 = "/dev/sdb1", "/dev/sdc1"


def _lsblk(*drives):
    """lsblk's tree: each (name, serial) a drive with one partition <name>1."""
    tree = [
        {"name": n, "path": f"/dev/{n}", "serial": s, "children": [{"name": f"{n}1", "path": f"/dev/{n}1"}]}
        for n, s in drives
    ]
    return {"lsblk": (0, json.dumps({"blockdevices": tree}), "")}


@pytest.fixture(autouse=True)
def _own_paths(monkeypatch):
    monkeypatch.setattr(os.path, "realpath", lambda p, **_kw: p)  # the fake paths are their own real paths


def _acted(run):
    return [c for c in run.calls if c[0] in ("zpool", "mdadm")]


def test_two_members_with_one_serial_are_refused(the_plan):
    the_plan["plan"] = plan(members=[member(SDB1, "DOCK"), member(SDC1, "DOCK")])
    assert drive_out.why_not(the_plan["plan"], "DOCK") == "ambiguous"
    run = Runner()
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "DOCK", run, dev="sdc")
    assert e.value.key == "ambiguous" and _acted(run) == []
    assert drive_out.REASONS["ambiguous"].endswith(".")
    the_plan["plan"] = plan(members=[member(SDB1, "DOCK", "OFFLINE"), member(SDC1, "DOCK", "OFFLINE")])
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "DOCK", run, dev="sdc")
    assert e.value.key == "ambiguous" and _acted(run) == []


def test_a_serial_two_drives_carry_is_refused_even_when_one_is_in_the_pool(the_plan):
    """The dock's other drive is in no pool (or in another one): the serial still names two drives."""
    the_plan["plan"] = plan(members=[member("/dev/sda1", "SA"), member(SDC1, "DOCK")])
    run = Runner(_lsblk(("sda", "SA"), ("sdb", "DOCK"), ("sdc", "DOCK")))
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "DOCK", run)  # an older caller, by the serial alone
    assert e.value.key == "ambiguous" and _acted(run) == []


def test_the_member_must_sit_on_the_drive_the_page_chose(the_plan):
    the_plan["plan"] = plan(members=[member("/dev/sda1", "SA"), member(SDC1, "SC")])
    run = Runner(_lsblk(("sda", "SA"), ("sdc", "SC")))
    with pytest.raises(drive_out.OutError) as e:
        drive_out.take_out(TANK, "SC", run, dev="sdb")  # the page chose another drive
    assert e.value.key == "no_member" and _acted(run) == []
    with pytest.raises(drive_out.OutError):
        drive_out.take_out(TANK, "SC", run, dev="../sdc")  # not a kernel name at all
    done = drive_out.take_out(TANK, "SC", run, dev="sdc")
    assert done["member"] == SDC1 and _acted(run) == [["zpool", "offline", "tank", SDC1]]
    # lsblk unreadable: the drive cannot be checked, so nothing is done
    with pytest.raises(drive_out.OutError):
        drive_out.take_out(TANK, "SC", Runner({"lsblk": (1, "", "")}), dev="sdc")


def test_put_back_checks_the_drive_too(the_plan):
    the_plan["plan"] = plan(members=[member("/dev/sda1", "SA"), member(SDC1, "SC", "OFFLINE")])
    run = Runner(_lsblk(("sda", "SA"), ("sdc", "SC")))
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "SC", run, dev="sdb")
    assert e.value.key == "no_member" and _acted(run) == []
    run = Runner(_lsblk(("sdb", "SC"), ("sdc", "SC")))
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(TANK, "SC", run, dev="sdc")
    assert e.value.key == "ambiguous" and _acted(run) == []


def test_md_put_back_refuses_two_drives_with_the_serial_and_another_drive(the_plan, monkeypatch):
    the_plan["plan"] = plan(fs="md", members=[member("/dev/sda1", "SA"), member("", "", "MISSING")])
    uuid = "MD_UUID=1:2:3:4"
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {SDB1: {"serial": "SB"}, SDC1: {"serial": "SB"}})
    answers = {"mdadm --detail --export": (0, uuid, ""), "mdadm --examine --export": (0, uuid, "")}
    run = Runner({**answers, **_lsblk(("sdb", "SB"), ("sdc", "SB"))})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run, dev="sdc")
    assert e.value.key == "ambiguous" and not [c for c in run.calls if "--add" in c or "--re-add" in c]
    monkeypatch.setattr(drive_replace, "drive_info", lambda run: {SDB1: {"serial": "SB"}})
    run = Runner({**answers, **_lsblk(("sdb", "SB"))})
    with pytest.raises(drive_out.OutError) as e:
        drive_out.put_back(MD, "SB", run, dev="sdc")  # the drive with this serial is not the one chosen
    assert e.value.key == "not_there" and not [c for c in run.calls if "--add" in c or "--re-add" in c]


def test_the_adapter_sends_the_kernel_name_through_the_new_door_operation(monkeypatch, the_plan):
    from backend import door
    from backend.hardware.pal import generic_linux, pool_live
    from backend.services import host_door

    sent = []
    monkeypatch.setattr(door, "via", lambda op, here, **kw: sent.append((op, kw)) or here(**kw))
    adapter = generic_linux.GenericLinuxStorageAdapter.__new__(generic_linux.GenericLinuxStorageAdapter)
    monkeypatch.setattr(adapter, "resolve_pool", lambda pool_id, **_kw: TANK, raising=False)
    the_plan["plan"] = plan(members=[member("/dev/sda1", "SA"), member(SDC1, "SB")])
    run = Runner(_lsblk(("sda", "SA"), ("sdc", "SB")))
    monkeypatch.setattr(adapter, "_run_cmd", run, raising=False)
    monkeypatch.setattr(pool_live, "system_devices", lambda run, **_kw: set())
    assert adapter.drive_use("tank", "SB", True, dev="sdc")["member"] == SDC1
    assert sent == [("storage.drive_use_on", {"pool_id": "tank", "serial": "SB", "dev": "sdc", "out": True})]
    assert adapter.drive_use("tank", "SB", True, dev="sdb")["why"] == "no_member"
    # the door refuses what is not a kernel name before anything runs
    with pytest.raises(ValueError):
        host_door._a_kernel_name({"dev": "../sdc"})
    host_door._a_kernel_name({"dev": "nvme0n1"})


def test_the_guide_does_not_offer_a_drive_whose_serial_names_two(monkeypatch, tmp_path):
    from backend import config
    from backend.services import drive_replace_guide

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    twins = plan(members=[member(SDB1, "DOCK"), member(SDC1, "DOCK")])
    state = drive_replace_guide.out_state("DOCK", TANK, twins, False)
    assert state == {"out": False, "since": None, "can": False, "why": "ambiguous"}
