"""System migration, simulated devices and a service recorder. No power or disk commands run."""

import contextlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import admin_verifiers
from backend.services import system_disk_home as home
from backend.services import system_disk_pair as pair
from backend.services import system_disk_pick as pick
from backend.services import system_disk_start as start

SIZE = 32 * 2**30
LIST = """ID 503 gen 3 top level 5 path @rootfs
ID 504 gen 3 top level 5 path @docker
ID 505 gen 3 top level 503 path @rootfs/data
ID 506 gen 3 top level 5 path @kiboto-pre-1
ID 507 gen 3 top level 5 path @kiboto-staged
ID 508 gen 3 top level 5 path .kiboto-move/1/0
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    calls = []
    old = tmp_path / "old"
    new = tmp_path / "new"
    for key in ("STATE", "WORK_LOCK", "NOTE_LOCK", "EFI"):
        monkeypatch.setattr(start, key, str(tmp_path / key))
    for key, value in (("OLD", old), ("NEW", new), ("LAST_UNIT_FILE", tmp_path / "last.service")):
        monkeypatch.setattr(home, key, str(value))
    source = pair.Member(1, "vda2", "vda", SIZE, 128)
    target = pick.Disk("destination", "vdb", "/dev/vdb", "8:17", SIZE, "qa", "virtual", 512, seen="image")
    offered = [pick.Disk("source", "vda", "/dev/vda", "8:16", SIZE, "qa", "virtual", 512), target]

    def verify(user, password):
        if user != "admin" or password != "fixture":
            raise PermissionError

    mounted = {}

    def run(args, timeout):
        calls.append(args)
        if args[0] == "mount":
            mounted[args[-1]] = args[-2]
        if args[0] == "findmnt":
            return 0, mounted[args[-1]] + " btrfs /"
        if args[:3] == ["btrfs", "subvolume", "list"]:
            return 0, LIST
        if args[:3] == ["btrfs", "subvolume", "snapshot"]:
            dest = Path(args[-1])
            assert dest.is_relative_to(tmp_path)
            dest.mkdir()
            if dest.name == "@rootfs":
                (dest / "etc").mkdir()
                (dest / "etc" / "fstab").write_text("UUID=original / btrfs defaults 0 1\n")
                (dest / "boot" / "grub").mkdir(parents=True)
                (dest / "boot" / "grub" / "grub.cfg").write_text("linux /boot/vmlinuz root=UUID=original\n")
            return 0, ""
        if args[:3] == ["btrfs", "subvolume", "delete"]:
            folder = Path(args[-1])
            assert folder.is_relative_to(tmp_path)
            folder.rmdir()
        if args[0] == "bash":
            names = [p for p in (old / home.KEPT / start.state()["job"]["system"]).iterdir() if p.is_dir()]
            current = max(names, key=lambda x: x.name)
            into = new / home.KEPT / start.state()["job"]["system"] / current.name
            for n in current.iterdir():
                (into / n.name).mkdir(exist_ok=True)
        if args[0] == "blkid":
            return 0, "original" if args[-1] == "/dev/vda2" else "new-id"
        if args[0] == "systemctl" and args[1] in ("is-active", "show"):
            return 0, "inactive"
        return 0, ""

    monkeypatch.setattr(pair, "_tell_screen", lambda: None)
    monkeypatch.setattr(pair, "_ready", lambda run: {})
    monkeypatch.setattr(pair, "_offered", lambda who, run: offered)
    monkeypatch.setattr(pair, "_disk_of", lambda part: part[:3] if part.startswith("vda") else "vdb")
    monkeypatch.setattr(pair, "members", lambda run: [source])
    monkeypatch.setattr(pair, "_start_size", lambda run: 0)
    monkeypatch.setattr(pair, "_partuuid", lambda part, run: "source-uuid")
    monkeypatch.setattr(pair, "_swaps", lambda run: set())
    monkeypatch.setattr(pair, "_going_down", lambda run: False)
    monkeypatch.setattr(home.native_update, "_update_lock", lambda *a: contextlib.nullcontext())
    monkeypatch.setattr(home, "_may", lambda: None)
    monkeypatch.setattr(home, "measure_here", lambda: {"bytes": 4 * 2**30})
    monkeypatch.setattr(home.boot_environments, "save_list", lambda *a, **kw: None)
    monkeypatch.setattr(home.boot_environments, "write_menu", lambda: None)
    monkeypatch.setattr(admin_verifiers, "check_admin_here", verify)
    monkeypatch.setattr(pick, "taken", lambda *a: contextlib.nullcontext(SimpleNamespace(disk=target)))

    def erase(held, layout, *a, **kw):
        calls.append(["erase"])
        target.parts = [{}, {"partuuid": layout.start}, {"partuuid": layout.system}]

    monkeypatch.setattr(pick, "erase", erase)
    monkeypatch.setattr(pick, "empty", lambda *a, **kw: calls.append(["empty"]))
    return SimpleNamespace(old=old, new=new, src=source, dst=target, calls=calls, run=run)


def begin(b):
    assert home.move_here("destination", "image", "admin", "fixture", b.run) == {"started": True}
    return start.state()["job"]


def test_full_transfer_and_late_snapshots(box):
    assert not home.go(box.run)
    assert not home.last(box.run)
    job = begin(box)
    assert job["from"] == "source" and job["peer"] == "source-uuid"
    assert home.go(box.run)
    before = start.state()["job"]
    assert before["step"] == "ready"
    assert set(before["names"]) == {"@rootfs", "@rootfs/data", "@docker"}
    assert "ExecStop=" in Path(home.LAST_UNIT_FILE).read_text()
    assert home.last(box.run)
    assert start.state()["job"]["step"] == "over"
    root = box.new / "@rootfs"
    assert "UUID=new-id" in (root / "etc" / "fstab").read_text()
    assert "panic=30" in (root / "boot" / "grub" / "grub.cfg").read_text()
    assert json.loads((root / home.NOTE).read_text())["moved"]["from"] == "source"
    sends = [c[-1] for c in box.calls if c[0] == "bash"]
    assert len(sends) == 6 and all(" -p " in line for line in sends[3:])
    assert [c[0] for c in box.calls].count("erase") == 1
    assert ["empty"] not in box.calls


@pytest.mark.parametrize("reason", ["password", "size", "stale", "source", "busy", "old", "extra"])
def test_source_and_target_confirmed_before_copy(box, reason, monkeypatch):
    if reason == "password":
        with pytest.raises(PermissionError):
            home.move_here("destination", "image", "admin", "bad", box.run)
        assert not box.calls
        return
    if reason == "size":
        box.dst.size = 512
    if reason == "stale":
        box.dst.seen = "changed"
    if reason == "source":
        box.src.errors = 1
    if reason == "busy":
        start.save(job={"kind": "add"})
    if reason == "old":
        start.save(left={"id": "destination"})
    if reason == "extra":
        monkeypatch.setattr(pair, "members", lambda run: [box.src, box.src])
    with pytest.raises(ValueError):
        begin(box)
    assert ["erase"] not in box.calls


@pytest.mark.parametrize("reason", ["power", "copy", "stale-peer"])
def test_failure_never_triggers_unconfirmed_target_clear(box, reason, monkeypatch):
    begin(box)
    if reason == "stale-peer":
        monkeypatch.setattr(pair, "_partuuid", lambda part, run: "different")
    else:

        def fault(*a, **kw):
            raise OSError("interrupted")

        monkeypatch.setattr(home, "_format", fault)
        monkeypatch.setattr(pair, "_going_down", lambda run: reason == "power")
    assert not home.go(box.run)
    if reason == "stale-peer":
        assert ["erase"] not in box.calls
    if reason != "power":
        assert start.state()["job"].get("failed")
    assert ["empty"] not in box.calls


@pytest.mark.parametrize(
    "condition", ["ok", "password", "wrong", "busy", "new-contents", "lost-source", "unreadable", "whole", "complete"]
)
def test_cancel_only_clears_dependency_checked_incomplete_target(box, condition, monkeypatch):
    job = begin(box)
    box.dst.parts = [{}, {"partuuid": job["system"]}, {"partuuid": job["start"]}]
    if condition == "new-contents":
        box.dst.parts.append({"partuuid": "new"})
    if condition == "busy":
        monkeypatch.setattr(home, "_stopping", lambda run: True)
    if condition == "lost-source":
        box.src.unsure = True
    if condition == "complete":
        start.save(job={**job, "step": "over"})
    status = {"whole": "whole", "unreadable": ""}.get(condition, "part")
    monkeypatch.setattr(home, "_found_on", lambda job, run: {"is": status})

    def cancel():
        return home.stop_here(
            "wrong" if condition == "wrong" else "destination",
            "admin",
            "bad" if condition == "password" else "fixture",
            box.run,
        )

    if condition in ("ok", "whole", "unreadable"):
        assert cancel() == {"stopped": True, "cleared": condition == "ok"}
        assert "job" not in start.state()
    else:
        with pytest.raises((ValueError, PermissionError)):
            cancel()
        assert start.state()["job"]["id"] == "destination"
    assert (["empty"] in box.calls) == (condition == "ok")


def test_after_interruption_only_tidy_scheduled(box):
    Path(start.EFI).mkdir()
    begin(box)
    home.at_start(box.run)
    assert box.calls[-1][-1] == "tidy"
    assert start.state()["job"]["failed"] == "cut"
    assert ["empty"] not in box.calls


def test_already_moved_stays_on_old_system_until_confirmation(box, monkeypatch):
    job = begin(box)
    start.save(job={**job, "step": "over"})
    monkeypatch.setattr(home, "_found_on", lambda job, run: {"is": "system", "ran": 1})
    Path(start.EFI).mkdir()
    home.at_start(box.run)
    monkeypatch.setattr(home, "_stays_first", lambda newer, run: None)
    assert "job" not in start.state()
    assert start.state()["left"]["id"] == "destination"
    assert home.stop_here("destination", "admin", "fixture", box.run) == {"stopped": True}
    assert ["empty"] not in box.calls


def test_deciding_if_a_disk_may_have_started(box):
    assert not home._looked_at(str(box.old), box.run)["is"]
    box.old.mkdir()
    assert not home._looked_at(str(box.old), box.run)["is"]
    job = begin(box)
    home._stage(str(box.new), job, create=True)
    assert home._looked_at(str(box.old), box.run, expected=job)["is"] == "part"
    note = box.new / "@rootfs" / home.NOTE
    note.parent.mkdir(parents=True)
    assert not home._looked_at(str(box.old), box.run)["is"]
    note.write_text('{"moved":{"trying":true}}')
    assert home._looked_at(str(box.old), box.run)["is"] == "whole"
    note.write_text('{"moved":{"trying":false}}')
    assert home._looked_at(str(box.old), box.run)["is"] == "system"
    assert any(c[0] == "mount" and c[4].startswith("ro,") for c in box.calls)


@pytest.mark.parametrize("condition", ["ok", "bad", "already", "bios", "refusal"])
def test_arrival_and_no_reboot_loop(box, monkeypatch, condition):
    assert not home.arrive(box.run)
    if condition != "bios":
        Path(start.EFI).mkdir()
    start.save(moved={"trying": True, "sent_back": condition == "already", "disk": {"start": "dest"}})
    home.at_start(box.run)
    if condition == "bios":
        assert not box.calls
        assert home.main("arrive") == 1
        return
    assert box.calls[-1][-1] == "arrive"
    order = iter([["1", "2"], ["2", "1"]])
    monkeypatch.setattr(start, "_entries", lambda run: ({"1": "old", "2": "dest"}, next(order)))

    def healthy(*a, **kw):
        return condition in ("ok", "refusal"), "health"

    def run(cmd, timeout):
        if condition == "refusal" and cmd[0] == "efibootmgr":
            return 1, "rejected"
        return box.run(cmd, timeout)

    assert home.arrive(run, healthy) == (condition == "ok")
    assert bool(start.state()["moved"].get("unwell")) == (condition in ("already", "bios", "refusal"))
    assert (["systemctl", "--no-block", "reboot"] in box.calls) == (condition == "bad")


def test_firmware_trial_points_at_second_disk_only(box, monkeypatch):
    job = begin(box)
    part = start.Part("vdb1", "vdb", 1, job["start"], "fresh", 512)
    monkeypatch.setattr(start, "start_parts", lambda run: [part])
    monkeypatch.setattr(start, "loader", lambda path: "loader")
    monkeypatch.setattr(start, "forget_entries", lambda part, run: None)
    entries = iter([{"1": "old"}, {"1": "old", "2": job["start"]}, {"1": "old", "2": job["start"]}])
    monkeypatch.setattr(start, "_entries", lambda run: (next(entries), ["1"]))
    home._once_from(job, box.run)
    assert box.calls[-1][-2:] == ["--bootnext", "2"]


@pytest.mark.parametrize("bad", ["reload", "stop", "state", "busy", "changed"])
def test_cancel_cannot_run_last_copy_or_clear_when_stop_uncertain(box, bad):
    begin(box)
    assert home.go(box.run)

    def fail(args, timeout):
        if args == ["systemctl", "daemon-reload"]:
            assert start.state()["job"].get("failed")
            assert not home.last(box.run)
            if bad == "reload":
                return 1, ""
        if args == ["systemctl", "stop", home.LAST_UNIT] and bad == "stop":
            return 1, ""
        if args[:2] == ["systemctl", "show"]:
            if bad == "state":
                return 1, ""
            if bad == "busy":
                return 0, "deactivating"
            if bad == "changed":
                start.save(job={"kind": "move", "step": "over"})
        return box.run(args, timeout)

    with pytest.raises(ValueError):
        home.stop_here("destination", "admin", "fixture", fail)
    assert ["empty"] not in box.calls
    assert not any("--bootnext" in cmd for cmd in box.calls)


def test_move_trial_starts_even_when_web_never_starts(box, monkeypatch):
    from backend.services import host_door

    monkeypatch.setattr(home.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(home, "at_start", lambda: home._at_start(box.run))
    host_door.watch_move_at_start()
    assert not box.calls
    start.save(moved={"trying": True})
    host_door.watch_move_at_start()
    assert box.calls[-1][-1] == "arrive"
    monkeypatch.setattr(pair, "_running", lambda run: True)
    host_door.watch_move_at_start()
    assert len([c for c in box.calls if c[-1] == "arrive"]) == 1


def test_never_begin_with_several_swap_partitions(box, monkeypatch):
    monkeypatch.setattr(pair, "_swaps", lambda run: {"one", "two"})
    with pytest.raises(ValueError):
        begin(box)
    assert not start.state().get("job") and ["erase"] not in box.calls


@pytest.mark.parametrize("phase", ["asked", "moving", "trying", "clearing"])
def test_queued_reset_excludes_disk_work(box, monkeypatch, phase):
    from backend.services import system_reset

    monkeypatch.setattr(system_reset, "state", lambda: {"phase": phase})
    assert pair._waits({}, "", "", box.run) == "reset"


@pytest.mark.parametrize("kind", ["add", "remove", "move"])
def test_console_warning_is_visible_on_the_smallest_screen(box, kind):
    from backend.services import console_screen

    assert not console_screen.filling_box()
    start.save(job={"kind": kind, "model": "QA \x1b disk" + "x" * 150})
    lines = [console_screen._ESCAPES.sub("", line) for line in console_screen.filling_box()]
    assert any("Don't pull a disk out" in line for line in lines)
    assert all(len(line) <= 80 and "\x1b" not in line for line in lines)
    start.save(job={"kind": kind, "failed": "cut"})
    assert not console_screen.filling_box()
