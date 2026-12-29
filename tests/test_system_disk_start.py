"""Physical machine startup work isolated in fake configuration, EFI and block folders."""

import contextlib
import json
import os
from pathlib import Path

import pytest

from backend.services import system_disk_start as b
from backend.services.system_disk_pick import ESP_TYPE

TABLE = """# OS
UUID=root / btrfs defaults,subvol=@rootfs 0 1
UUID=boot /boot/efi vfat umask=0077 0 1
UUID=old none swap sw 0 0
UUID=keep none swap sw 0 0
"""


@pytest.fixture
def machine(monkeypatch, tmp_path):
    for key in (
        "STATE",
        "HELPER",
        "WORK_LOCK",
        "NOTE_LOCK",
        "RESUME",
        "FSTAB",
        "MEMORY_UNIT",
        "ALONE_UNIT",
        "ALONE",
        "APT_HOOK",
        "OTHER",
        "EFI",
    ):
        monkeypatch.setattr(b, key, str(tmp_path / key))
    Path(b.FSTAB).write_text(TABLE)
    Path(b.RESUME).write_text("RESUME=UUID=old\n")
    changes = []

    def run(args, timeout):
        changes.append(args)
        cmd = args[0]
        if cmd == "lsblk":
            return 0, json.dumps(
                {
                    "blockdevices": [
                        {"children": [{"uuid": "boot", "fstype": "vfat"}, {"uuid": "old", "fstype": "swap"}]}
                    ]
                }
            )
        assert cmd in ("systemctl", "swapoff", "swapon", "btrfs", "update-initramfs", "lsinitramfs", "mount", "umount")
        return 0, ""

    return changes, run


def test_table_transitions_restore_original_or_new_disk():
    pair = b.fstab_for_two(TABLE, {"old"})
    assert b.fstab_for_two(pair, {"old"}) == pair
    assert "nofail" in pair and "x-systemd.device-timeout=10s" in pair
    assert b.fstab_for_one(pair, {"boot", "old"}) == TABLE
    changed = b.fstab_start_from(pair, "new")
    assert b.fstab_for_one(changed, {"new"}) == TABLE.replace("UUID=boot", "UUID=new").replace(
        "UUID=old none swap sw 0 0\n", ""
    )


def test_job_note_nested_locks_and_metadata(machine):
    with b.alone():
        with b.alone():
            b.save(job={"kind": "add", "id": "Second"})
            assert b.at_work("add") == "Second"
            assert b.at_work("move") == ""
            b.save(job=None)
            assert b.state() == {}
    assert os.stat(b.STATE).st_mode & 0o777 == 0o600


def test_new_disk_writes_before_use_and_removes_helper_on_detach(machine, monkeypatch):
    changes, run = machine
    jobs = []
    monkeypatch.setattr(b, "_start_files", lambda run, with_helper: jobs.append(with_helper))
    b.put_in_place({"old"}, "/opt/kiboto", "/var/lib/kiboto", run)
    b.put_in_place({"old"}, "/opt/kiboto", "/var/lib/kiboto", run)
    assert jobs == [True]
    assert b.state()["helper"] and "nofail" in Path(b.FSTAB).read_text()
    assert "DPkg::Post-Invoke" in Path(b.APT_HOOK).read_text()
    assert "RESUME=none" in Path(b.RESUME).read_text()
    assert os.stat(b.HELPER).st_mode & 0o111
    assert b._file_systems(run, "swap") == {"old"}
    b.take_out(keep_helper=True, run=run)
    assert Path(b.HELPER).exists() and not Path(b.APT_HOOK).exists()
    b.take_out(run=run)
    assert not Path(b.HELPER).exists() and not Path(b.ALONE_UNIT).exists()
    assert b.state() == {} and jobs == [True, False]
    assert Path(b.FSTAB).read_text() == TABLE
    assert Path(b.RESUME).read_text() == "RESUME=UUID=old\n"


@pytest.mark.parametrize("failed", [(1, ""), (0, "bad"), (0, "{}")])
def test_incomplete_disk_inventory_never_rewrites_boot_table(machine, failed):
    with pytest.raises(ValueError):
        b.take_out(run=lambda *a, **kw: failed)
    assert Path(b.FSTAB).read_text() == TABLE


def test_cannot_claim_helper_ready_if_initial_disk_is_missing(machine, monkeypatch):
    _, run = machine
    monkeypatch.setattr(b.os, "listdir", lambda path: [])
    with pytest.raises(ValueError):
        b._start_files(run, True)


def test_label_once_per_missing_disk(machine):
    names = ["before"]

    def run(args, timeout):
        if len(args) == 5:
            names.append(args[-1])
        return 0, names[-1]

    assert b.mark_alone(run)
    assert not b.mark_alone(run)
    assert b.alone_since() == [names[-1], "before"]
    assert not b.mark_alone(lambda *a, **kw: (1, ""))


@pytest.mark.parametrize("kind", ["FAT32", "FAT16", "unknown"])
def test_copied_partition_has_a_new_id(tmp_path, kind):
    path = tmp_path / "fat"
    with path.open("w+b") as image:
        fd = image.fileno()
        os.ftruncate(fd, 4096)
        if kind == "unknown":
            with pytest.raises(ValueError):
                b._new_volume_id(fd)
            return
        if kind == "FAT32":
            os.pwrite(fd, b"FAT32", 82)
            os.pwrite(fd, b"FAT32", 3072 + 82)
        else:
            os.pwrite(fd, b"FAT16", 54)
        b._new_volume_id(fd)
        given = os.pread(fd, 4, 67 if kind == "FAT32" else 39)
        assert given != b"\0" * 4
        if kind == "FAT32":
            assert os.pread(fd, 4, 3072 + 67) == given


def partitions():
    return [b.Part("vda1", "vda", 1, "id-a", "a", 100), b.Part("vdb1", "vdb", 1, "id-b", "b", 100)]


def test_discovery_only_boot_partitions(machine):
    parts = partitions()
    raw = [
        {
            "name": p.disk,
            "children": [
                {"name": p.dev, "parttype": ESP_TYPE, "partuuid": p.partuuid, "partn": 1, "size": 100, "uuid": p.uuid},
                {"name": "other", "parttype": "not-esp"},
            ],
        }
        for p in parts
    ]
    assert b.start_parts(lambda *a, **kw: (0, json.dumps({"blockdevices": raw}))) == parts
    assert b.start_parts(lambda *a, **kw: (0, "{}")) == []
    assert b.mounted_start(parts, "/dev/vdb1 /boot/efi vfat rw 0 0") == parts[1]
    assert not b.mounted_start(parts, "/dev/vdb1 /var ext4 rw 0 0")


def test_mirror_same_files_and_keep_boot_order(tmp_path, machine, monkeypatch):
    parts = partitions()
    src = tmp_path / "primary"
    dst = tmp_path / "secondary"
    loader = src / "EFI" / "debian" / "shimx64.efi"
    loader.parent.mkdir(parents=True)
    dst.mkdir()
    (dst / "stale").write_text("old")
    loader.write_text("first")
    (loader.parent / "grubx64.efi").write_text("grub")
    Path(b.EFI).mkdir()
    monkeypatch.setattr(b.boot_environments, "ESP", str(src))
    monkeypatch.setattr(b, "start_parts", lambda run: parts)
    monkeypatch.setattr(b, "mounted_start", lambda parts: parts[0])
    monkeypatch.setattr(b, "_other", lambda part, run: contextlib.nullcontext(str(dst)))
    commands = []

    def run(args, timeout):
        assert args[0] == "efibootmgr"
        commands.append(args)
        entries = "BootOrder: 0001\nBoot0001* Debian id-a\n"
        if any("--create-only" in cmd for cmd in commands):
            entries += "Boot0002* Kiboto id-b\n"
        if any("--bootorder" in cmd for cmd in commands):
            entries = entries.replace("BootOrder: 0001", "BootOrder: 0001,0002")
        return 0, entries

    assert b.same(["vda", "vdb"], run) == {"changed": 3, "entries": 1, "switched": False}
    assert ["efibootmgr", "--quiet", "--bootorder", "0001,0002"] in commands
    assert not (dst / "stale").exists()
    assert b.same(["vda", "vdb"], run)["changed"] == 0
    loader.write_text("second version")
    assert b.same(["vda", "vdb"], run)["changed"] == 1
    assert (dst / "EFI" / "debian" / "shimx64.efi").read_text() == "second version"
    b.forget_entries("id-b", run)
    assert "--delete-bootnum" in commands[-1]


@pytest.mark.parametrize("reason", ["missing", "multiple", "duplicate", "duplicate-fs", "blank"])
def test_never_overwrite_an_ambiguous_or_unknown_partition(machine, monkeypatch, reason):
    parts = partitions()
    if reason == "missing":
        parts.pop()
    elif reason == "multiple":
        parts.append(parts[-1])
    elif reason == "duplicate-fs":
        parts[-1].uuid = parts[0].uuid
    elif reason == "duplicate":
        parts[-1].partuuid = parts[0].partuuid
    else:
        parts[-1].partuuid = ""
    Path(b.EFI).mkdir()
    monkeypatch.setattr(b, "start_parts", lambda run: parts)
    with pytest.raises(ValueError):
        b.same(["vda", "vdb"], lambda *a, **kw: pytest.fail("unexpected write"))


def test_bios_refreshes_once_per_grub_version(machine):
    calls = []

    def run(cmd, timeout):
        if cmd[0] == "dpkg-query":
            return 0, "1.0"
        if cmd[0] == "lsblk":
            return 0, cmd[-1]
        assert cmd[0] == "grub-install"
        calls.append(cmd[-1])
        return 0, ""

    assert b.same(["vda", "vdb"], run)["changed"] == 2
    assert not b.same(["vda", "vdb"], run)["changed"]
    b.forget_grub("/dev/vdb")
    assert b.same(["vda", "vdb"], run)["changed"] == 1
    assert calls == ["/dev/vda", "/dev/vdb", "/dev/vdb"]


def test_unreadable_start_partition_cannot_become_delete_list(machine, tmp_path):
    dst = tmp_path / "safe"
    dst.mkdir()
    keep = dst / "loader"
    keep.write_text("bootable")
    with pytest.raises(OSError):
        b.make_same(str(tmp_path / "gone"), str(dst))
    assert keep.read_text() == "bootable"


def test_link_on_target_stops_copy_before_writing(machine, tmp_path):
    source = tmp_path / "src"
    target = tmp_path / "dst"
    source.mkdir()
    target.mkdir()
    (source / "loader").write_text("new")
    outside = tmp_path / "old"
    outside.write_text("old")
    (target / "loader.kiboto-new").symlink_to(outside)
    with pytest.raises(ValueError):
        b.make_same(str(source), str(target))
    assert outside.read_text() == "old"


@pytest.mark.parametrize("failure", ["read", "write", "ignores", "duplicate"])
def test_boot_order_must_be_confirmed(machine, tmp_path, failure):
    folder = tmp_path / "EFI" / "debian"
    folder.mkdir(parents=True)
    (folder / "shimx64.efi").write_text("shim")

    def run(cmd, timeout):
        if failure == "read":
            return 1, ""
        if "--bootorder" in cmd and failure == "write":
            return 1, ""
        return 0, "BootOrder: 0001\nBoot0001* Debian id-a\nBoot0002* Kiboto id-b\n" + (
            "Boot0003* Other id-b\n" if failure == "duplicate" else ""
        )

    with pytest.raises(ValueError):
        b.keep_entries(partitions(), str(tmp_path), run)


def test_refuse_a_wrong_partition_after_switch(machine, monkeypatch):
    _, run = machine
    Path(b.EFI).mkdir()
    monkeypatch.setattr(b, "start_parts", lambda run: partitions())
    monkeypatch.setattr(b, "mounted_start", lambda parts: None)
    with pytest.raises(ValueError, match="identified"):
        b.same(["vdb"], run)
