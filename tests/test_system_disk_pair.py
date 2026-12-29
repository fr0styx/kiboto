"""System disk pairing exercises run only on fake members, a temporary state directory and a command recorder."""

import contextlib
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from backend.api.system_reset import ResetIn
from backend.services import admin_verifiers
from backend.services import system_disk_pair as pair
from backend.services import system_disk_pick as pick
from backend.services import system_disk_start as start

SIZE = 32 * 2**30


@pytest.fixture
def rig(tmp_path, monkeypatch):
    for k in ("STATE", "WORK_LOCK", "NOTE_LOCK", "EFI", "ALONE"):
        monkeypatch.setattr(start, k, str(tmp_path / k))
    (tmp_path / "EFI").mkdir()
    monkeypatch.setattr(pair, "_start_size", lambda run: 1024)
    monkeypatch.setattr(start, "copy_start_part", lambda *a: True)
    members = [pair.Member(1, "vda2", "vda", SIZE, 1024)]
    extra = pair.Member(2, "vdb2", "vdb", SIZE, 1024)
    a = pick.Disk("source", "vda", "/dev/vda", "8:16", SIZE, "qa", "virtual", 512, why="system")
    b = pick.Disk("second", "vdb", "/dev/vdb", "8:17", SIZE, "qa", "virtual", 512, seen="image")
    calls = []
    fs = {"mode": "single", "lost": 0}

    def run(args, timeout):
        calls.append(args)
        if args[:3] == ["btrfs", "filesystem", "df"]:
            return (
                0,
                "Data, "
                + fs["mode"]
                + ": total=8192, used=4096\nMetadata, RAID1: total=512, used=0\nSystem, RAID1: total=256, used=0\nGlobalReserve, single: total=32, used=0\n",
            )
        if args[:3] == ["btrfs", "balance", "start"]:
            fs["mode"] = "RAID1" if any("raid1" in a for a in args) else "single"
        if args[:3] == ["btrfs", "device", "add"]:
            members.append(extra)
        if args[:3] == ["btrfs", "device", "remove"]:
            members.remove(extra)
        if args[:3] == ["btrfs", "scrub", "status"]:
            return 0, f"Status: finished\nuncorrectable_errors: {fs['lost']}\n"
        if args[:2] == ["systemctl", "is-active"]:
            return 3, "inactive"
        if args[0] == "findmnt":
            return 0, "current"
        if args[0] == "lsblk":
            if "FSTYPE,UUID" in args:
                return 0, "swap swap-id"
            if args[-1] == "/dev/vda2":
                return 0, "original"
            return 0, b.parts[-1]["partuuid"]
        return 0, ""

    def erase(held, layout, *args, **kwargs):
        assert held is b
        calls.append(["erase"])
        b.parts = [
            {},
            {"type": "part", "partuuid": layout.start, "parttype": pick.BIOS_TYPE},
            {"type": "part", "partuuid": layout.system},
        ]

    def verify(user, password):
        if user != "admin" or password != "fake":
            raise PermissionError

    layout = {"root_fs": "btrfs", "menu_entries": True, "root_subvol": "@rootfs", "root_source": "/dev/vda2"}
    monkeypatch.setattr(admin_verifiers, "check_admin_here", verify)
    monkeypatch.setattr(pair.os, "geteuid", lambda: 0)
    monkeypatch.setattr(pair.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(pair.native_update, "_update_lock", lambda *a: contextlib.nullcontext())
    monkeypatch.setattr(pair.boot_environments, "detect_root_layout", lambda: layout)
    monkeypatch.setattr(pair.boot_environments, "write_menu", lambda: calls.append(["menu"]))
    monkeypatch.setattr(pair, "_disk_of", lambda part: "vda" if part.startswith("vda") else "vdb")
    monkeypatch.setattr(pair, "members", lambda run: members[:])
    monkeypatch.setattr(pair, "_tell_screen", lambda: None)
    monkeypatch.setattr(pair, "_waits", lambda *a: "")
    monkeypatch.setattr(pair, "_new_part", lambda job: "vdb2" if b.parts else "")
    monkeypatch.setattr(pair, "_going_down", lambda run: False)
    monkeypatch.setattr(pick, "disks", lambda *args: [a, b])
    monkeypatch.setattr(pick, "taken", lambda *a: contextlib.nullcontext(b))
    monkeypatch.setattr(pick, "erase", erase)
    monkeypatch.setattr(pick, "empty", lambda *a: calls.append(["empty"]))
    monkeypatch.setattr(start, "forget_entries", lambda *a: None)
    monkeypatch.setattr(start, "forget_grub", lambda *a: None)
    monkeypatch.setattr(start, "start_parts", lambda *a: [])
    monkeypatch.setattr(start, "put_in_place", lambda *a: start.save(helper=True))
    monkeypatch.setattr(start, "take_out", lambda **kw: calls.append(["alone"]))
    monkeypatch.setattr(start, "same", lambda disks, run: {"switched": True})
    monkeypatch.setattr(start, "mark_alone", lambda run: start.save(alone=True))
    return SimpleNamespace(run=run, calls=calls, who=members, other=extra, target=b, fs=fs, layout=layout)


def attach(rig):
    assert pair.add_here("second", "image", "admin", "fake", rig.run) == {"started": True}
    assert start.state()["job"]["peer"] == "original"
    assert pair.go(rig.run)
    assert len(rig.who) == 2
    assert rig.fs["mode"] == "RAID1"
    assert start.state()["checked"]


def test_mirror_scrub_then_separate_and_clear(rig):
    assert pair.look_here(rig.run)["state"] == "one"
    assert not pair.go(rig.run)
    attach(rig)
    page = pair.look_here(rig.run)
    assert page["state"] == "two" and page["room"] == SIZE and page["used"] == 4096
    assert page["disks"][1]["id"] == "second"
    assert ["menu"] in rig.calls
    assert not pair.check_here(rig.run)["started"]
    start.save(checked=0)
    assert pair.check_here(rig.run)["started"]
    assert rig.calls[-1][-1] == "check"
    assert pair.remove_here("second", "admin", "fake", rig.run)["started"]
    assert pair.go(rig.run)
    assert len(rig.who) == 1
    assert rig.fs["mode"] == "single"
    assert rig.calls.index(["erase"]) < rig.calls.index(["empty"]) < rig.calls.index(["alone"])


@pytest.mark.parametrize("cause", ["password", "no-peer", "extra", "bad-target", "small", "unknown", "active", "move"])
def test_reject_unsafe_removal(rig, cause):
    attach(rig)
    if cause == "no-peer":
        rig.who[0].errors = 1
    if cause == "extra":
        rig.target.parts.append({"type": "part", "partuuid": "f", "label": "photos"})
    if cause == "bad-target":
        rig.other.unsure = True
    if cause == "small":
        rig.who[0].size = 256
    if cause == "active":
        start.save(job={"kind": "add"})
    if cause == "move":
        start.save(job={"kind": "move", "failed": "bad"})
    with pytest.raises((ValueError, PermissionError)):
        pair.remove_here(
            "missing" if cause == "unknown" else "second", "admin", "bad" if cause == "password" else "fake", rig.run
        )
    assert ["empty"] not in rig.calls


@pytest.mark.parametrize(
    "cause", ["uncertain", "errors", "busy", "two", "stale", "encrypted", "layout", "other-os", "wait", "left"]
)
def test_add_eligibility(rig, cause, monkeypatch):
    if cause == "uncertain":
        rig.who[0].unsure = True
    if cause == "errors":
        rig.who[0].errors = 1
    if cause == "busy":
        start.save(job={"kind": "add"})
    if cause == "two":
        rig.who.append(rig.other)
    if cause == "encrypted":
        rig.layout["encrypted_root"] = True
    if cause == "layout":
        rig.layout["root_fs"] = "ext4"
    if cause == "other-os":
        monkeypatch.setattr(pair.runtime, "managed_host", lambda: False)
    if cause == "wait":
        monkeypatch.setattr(pair, "_waits", lambda *a: "backup")
    if cause == "left":
        start.save(left={"id": "second"})
    with pytest.raises(ValueError):
        pair.add_here("second", "changed" if cause == "stale" else "image", "admin", "fake", rig.run)
    assert ["erase"] not in rig.calls


def test_missing_peer_can_leave_only_with_surviving_partition(rig):
    attach(rig)
    rig.other.absent = True
    rig.other.part = ""
    rig.other.disk = ""
    assert pair.look_here(rig.run)["state"] == "failed"
    assert pair.leave_here(rig.run)["started"]
    assert start.state()["job"]["peer"] == "original"
    start.save(job={**start.state()["job"], "peer": "other"})
    with pytest.raises(ValueError):
        pair._leave_step("once", rig.run)
    start.save(job={**start.state()["job"], "peer": "original"})
    assert pair.go(rig.run)
    assert len(rig.who) == 1
    assert start.state()["alone"]
    assert ["empty"] not in rig.calls


@pytest.mark.parametrize("problem", ["healthy", "one", "absent", "unsure", "corrupt", "failed", "moving"])
def test_never_drop_an_unconfirmed_survivor(rig, problem):
    if problem != "one":
        rig.who.append(rig.other)
    if problem in ("absent", "unsure", "corrupt"):
        rig.other.part = ""
        rig.other.absent = True
    if problem == "absent":
        rig.who[0].absent = True
    if problem == "unsure":
        rig.who[0].unsure = True
    if problem == "corrupt":
        rig.who[0].errors = 1
    if problem == "failed":
        rig.other.errors = 1
    if problem == "moving":
        start.save(job={"kind": "move"})
    with pytest.raises(ValueError):
        pair.leave_here(rig.run)
    assert not any(c[:3] == ["btrfs", "device", "remove"] for c in rig.calls)


@pytest.mark.parametrize("step", pair.ADD_STEPS)
def test_interrupted_add_never_replays_erase(rig, step):
    start.save(job={"kind": "add", "step": step})
    assert pair.resume(rig.run) == (step not in pair.ALONE_UNTIL)
    assert rig.calls[-1][-1] == ("cut" if step in pair.ALONE_UNTIL else "go")
    start.save(job={"kind": "add", "step": step, "failed": "cut"})
    assert not pair.resume(rig.run)


def test_failure_of_scrub_preserves_single_disk_and_no_clear(rig):
    rig.fs["lost"] = 1
    assert pair.add_here("second", "image", "admin", "fake", rig.run)["started"]
    assert not pair.go(rig.run)
    assert start.state()["job"]["failed"]
    assert len(rig.who) == 1
    assert ["empty"] not in rig.calls


def test_replacing_changed_member_during_job_fails_without_clearing(rig):
    attach(rig)
    assert pair.remove_here("second", "admin", "fake", rig.run)["started"]
    rig.who[0].errors = 1
    assert not pair.go(rig.run)
    assert start.state()["job"]["failed"]
    assert ["empty"] not in rig.calls and ["alone"] not in rig.calls


def test_progress_and_scheduling(rig):
    attach(rig)
    job = {"kind": "add", "step": "fill", "id": "second", "seen": "image"}
    start.save(job=job)
    page = pair.look_here(rig.run)
    assert page["state"] == "filling" and page["job"]["done"] == 4096 and page["job"]["joined"]
    assert pair.check_here(rig.run)["started"]
    start.save(job={"kind": "move", "step": "ready", "bytes": 12345})
    assert pair.look_here(rig.run)["job"]["done"] == 12345
    assert not pair.check_here(rig.run)["started"]
    start.save(job=None)
    rig.other.unsure = True
    assert pair.look_here(rig.run)["state"] == "unsure"


@pytest.mark.parametrize("fields", [{}, {"copied": []}, {"copied": ["first"], "without_copy": True}])
def test_reset_requires_confirmation_of_a_copy(fields):
    with pytest.raises(ValidationError):
        ResetIn.model_validate({"current_password": "admin", "seen": "f" * 128, **fields})


@pytest.mark.parametrize("changed", ["reappeared", "wrong-number", "bad-peer", "single", "no-data"])
def test_leave_never_clears_a_changed_or_uncertain_member(rig, changed, monkeypatch):
    attach(rig)
    rig.other.absent = True
    rig.other.part = ""
    if changed in ("single", "no-data"):
        rig.fs["mode"] = "single" if changed == "single" else "?"
        with pytest.raises(ValueError):
            pair.leave_here(rig.run)
    else:
        assert pair.leave_here(rig.run)["started"]
        if changed == "reappeared":
            rig.other.part = "vdb2"
            rig.other.absent = False
        elif changed == "bad-peer":
            rig.who[0].errors = 1
        else:
            rig.other.number = 4
        with pytest.raises(ValueError):
            pair._leave_step("drop", rig.run)
    assert ["empty"] not in rig.calls
    assert not any(c[:3] == ["btrfs", "device", "remove"] for c in rig.calls)


@pytest.mark.parametrize("profile", ["twin", "windows", "system", "prior", "whole"])
def test_system_disk_cannot_be_selected_as_a_fresh_target(rig, profile):
    if profile == "prior":
        rig.target.parts = [{}, {"uuid": "previous-filesystem"}]
        start.save(moved={"from": "second", "from_fs": "previous-filesystem"})
    elif profile == "whole":
        rig.target.parts = [{}, {"partuuid": "saved"}]
        start.save(whole={"id": "second", "part": "saved"})
    else:
        rig.target.on_it = {"what": profile}
    assert pair.look_here(rig.run)["others"][0]["why"] == "in_use"
    with pytest.raises(ValueError):
        pair.add_here("second", "image", "admin", "fake", rig.run)
    assert ["erase"] not in rig.calls


@pytest.mark.parametrize("change", ["id", "size", "layout", "survivor"])
def test_recheck_after_disk_handoff_before_join(rig, change):
    assert pair.add_here("second", "image", "admin", "fake", rig.run)["started"]
    job = start.state()["job"]
    pair._add_step("erase", job, rig.run)
    if change == "id":
        rig.target.id = "replacement"
    if change == "size":
        rig.target.size = 64
    if change == "layout":
        rig.target.parts.append({"partuuid": "unrelated"})
    if change == "survivor":
        rig.who[0].unsure = True
    for step in ("copy", "join"):
        with pytest.raises(ValueError):
            pair._add_step(step, job, rig.run)
    assert len(rig.who) == 1


@pytest.mark.parametrize("mark", ["trying", "unwell"])
def test_no_modifications_during_unconfirmed_trial(rig, mark):
    start.save(moved={mark: True})
    with pytest.raises(ValueError):
        pair.add_here("second", "image", "admin", "fake", rig.run)
    assert ["erase"] not in rig.calls


@pytest.mark.parametrize(
    "status,output", [(1, ""), (0, "swap"), (0, "swap duplicate\nswap duplicate"), (0, "swap /dev/x")]
)
def test_uncertain_swap_layout_refuses_to_proceed(rig, status, output):
    with pytest.raises(ValueError):
        pair._swaps(lambda *a, **kw: (status, output))


def test_bios_is_read_only_until_separate_trial(rig, monkeypatch):
    monkeypatch.setattr(start, "EFI", "/not-mounted-in-fixture")
    assert pair.look_here(rig.run)["cannot"] == "bios"
    with pytest.raises(ValueError):
        pair.add_here("second", "image", "admin", "fake", rig.run)
    assert pair.main("go") == 1
    assert not rig.calls


def test_unknown_unit_state_blocks_writes():
    assert start.disk_busy(lambda *a, **kw: (1, "manager unavailable"))
    assert not start.disk_busy(lambda *a, **kw: (3, "inactive"))
