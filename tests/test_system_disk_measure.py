"""Read-only sizing must fail rather than undercount a system disk."""

import os

import pytest

from backend import door, machine_key, runtime
from backend.services import host_door
from backend.services import system_disk_measure as size

SYSTEM = "/dev/vda2"
LIST = """ID 256 gen 23 top level 5 path @rootfs
ID 257 gen 30 top level 5 path @home
ID 258 gen 31 top level 5 path @rootfs/child
ID 259 gen 82 top level 5 path @kiboto-pre-20261228
ID 260 gen 82 top level 5 path @kiboto-staged
ID 261 gen 82 top level 5 path .kiboto-move/first
"""


@pytest.fixture
def box(tmp_path, monkeypatch):
    for name in ("@rootfs", "@home"):
        (tmp_path / name).mkdir()
    calls = []
    layout = {"root_fs": "btrfs", "root_subvol": "@rootfs", "root_source": SYSTEM, "menu_entries": True}

    def run(args, timeout):
        calls.append(args)
        if args[:3] == ["btrfs", "filesystem", "show"]:
            return 0, "Total devices 1 FS bytes used 123\n  devid 1 size 456 used 123 path /dev/vda2", ""
        if args[:3] == ["btrfs", "subvolume", "list"]:
            return 0, LIST, ""
        if args[:3] == ["btrfs", "filesystem", "du"]:
            return 0, f"  12345  5  0  {tmp_path}/@rootfs\n  678  9  -  {tmp_path}/@home\n", ""
        assert args[0] in ("mount", "umount")
        return 0, "", ""

    monkeypatch.setattr(size.boot_environments, "detect_root_layout", lambda: layout)
    monkeypatch.setattr(runtime, "is_root", lambda: True)
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    monkeypatch.setattr(size.tempfile, "mkdtemp", lambda **kw: str(tmp_path))
    monkeypatch.setattr(machine_key, "run", run)
    monkeypatch.setattr(
        size, "os", type("Held", (), {"path": os.path, "rmdir": staticmethod(lambda at: calls.append(["rmdir", at]))})
    )
    return calls, layout


def test_only_the_current_system_is_measured(tmp_path, box):
    calls, _ = box
    reply = host_door.handle({"op": "sysdisks.measure", "args": {}}, 0)
    assert reply == {"ok": True, "result": {"bytes": 13023}}
    assert calls[1] == [
        "mount",
        "-t",
        "btrfs",
        "-o",
        "ro,subvolid=5,noatime,nodev,nosuid,noexec",
        SYSTEM,
        str(tmp_path),
    ]
    assert calls[3][5:] == [f"{tmp_path}/@home", f"{tmp_path}/@rootfs"]
    assert calls[-2:] == [["umount", str(tmp_path)], ["rmdir", str(tmp_path)]]
    assert not host_door.handle({"op": "sysdisks.measure", "args": {"path": "/tmp"}}, 0)["ok"]


@pytest.mark.parametrize(
    "change",
    [
        {"root_fs": "ext4"},
        {"root_subvol": "@kiboto-pre-test"},
        {"root_source": "/dev/other"},
        {"encrypted_root": True},
        {"mirrored": True},
        {"menu_entries": False},
    ],
)
def test_no_mount_for_unsupported_layout(box, change):
    calls, layout = box
    layout.update(change)
    with pytest.raises(ValueError):
        size.measure_here()
    assert not calls


@pytest.mark.parametrize("option", ["managed_host", "is_root"])
def test_only_root_on_the_os(box, monkeypatch, option):
    monkeypatch.setattr(runtime, option, lambda: False)
    with pytest.raises(PermissionError):
        size.measure_here()


@pytest.mark.parametrize("text", ["", "bad", LIST + "ID 3 path @x/../odd", LIST + "ID 3 path missing/child"])
def test_incomplete_lists_refused(text):
    with pytest.raises(ValueError):
        size._roots(text)


@pytest.mark.parametrize(
    "code,report,error", [(1, "", ""), (0, "", "read error"), (0, "incomplete", ""), (0, "0 0 0 @rootfs", "")]
)
def test_failure_releases_read_only_mount(box, monkeypatch, code, report, error):
    calls, _ = box
    real = machine_key.run

    def replacement(args, timeout):
        if args[:3] == ["btrfs", "filesystem", "du"]:
            return code, report, error
        return real(args, timeout)

    monkeypatch.setattr(machine_key, "run", replacement)
    with pytest.raises(ValueError):
        size.measure_here()
    assert [line[0] for line in calls][-2:] == ["umount", "rmdir"]


def test_a_missing_device_and_an_ambiguous_source_are_refused(box, monkeypatch):
    monkeypatch.setattr(machine_key, "run", lambda *a, **kw: (0, "Total devices 2 FS bytes used 0 path /dev/vda2", ""))
    with pytest.raises(ValueError):
        size.measure_here()


def test_no_links_in_the_size_query(tmp_path, box):
    (tmp_path / "@home").rmdir()
    (tmp_path / "@home").symlink_to(tmp_path / "@rootfs")
    with pytest.raises(ValueError):
        size.measure_here()


def test_door_call_and_api_guard(client, auth_headers, monkeypatch):
    url = "/api/system/disk/pair/measure"
    monkeypatch.setattr(machine_key, "active", lambda: False)
    assert client.get(url, headers=auth_headers).status_code == 404
    monkeypatch.setattr(machine_key, "active", lambda: True)

    def via(op, here):
        assert op == "sysdisks.measure"
        assert here == size.measure_here
        return {"bytes": 500}

    monkeypatch.setattr(door, "via", via)
    assert client.get(url, headers=auth_headers).json() == {"bytes": 500}

    def problem():
        raise ValueError("unavailable")

    monkeypatch.setattr(size, "measure", problem)
    assert client.get(url, headers=auth_headers).status_code == 409


@pytest.mark.parametrize(
    "report,refused",
    [
        ("  1 0 - {p}/@home\n", True),
        ("  1 0 - {p}/@home\n  2 0 0 {p}/@home\n", True),
        ("  1 0 - {p}/@home\n  2 0 0 {p}/@other\n", True),
        ("  0 0 - {p}/@home\n  0 0 0 {p}/@rootfs\n", True),
        ("  1 0 - {p}/@home\n  2 0 0 {p}/@rootfs\n", False),
    ],
)
def test_expects_exactly_one_row_for_each_root(box, tmp_path, monkeypatch, report, refused):
    real = machine_key.run

    def run(args, timeout):
        if args[:3] == ["btrfs", "filesystem", "du"]:
            return 0, report.format(p=tmp_path), ""
        return real(args, timeout)

    monkeypatch.setattr(machine_key, "run", run)
    if refused:
        with pytest.raises(ValueError):
            size.measure_here()
    else:
        assert size.measure_here() == {"bytes": 3}


@pytest.mark.parametrize("name", ["/dev/sda1", "/dev/xvdb12", "/dev/nvme0n1p2", "/dev/mmcblk1p3"])
def test_plain_partition_shapes(box, monkeypatch, name):
    _, layout = box
    layout["root_source"] = name
    monkeypatch.setattr(
        machine_key,
        "run",
        lambda *a, **kw: (0, f"Total devices 1 FS bytes used 123\n  devid 1 size 456 used 123 path {name}", ""),
    )
    assert size._source() == name


def test_failed_unmount_does_not_remove_mounted_folder(box, monkeypatch):
    calls, _ = box
    real = machine_key.run

    def run(args, timeout):
        if args[0] == "umount":
            return 1, "", "busy"
        return real(args, timeout)

    monkeypatch.setattr(machine_key, "run", run)
    monkeypatch.setattr(size.os.path, "ismount", lambda path: True)
    with pytest.raises(ValueError):
        size.measure_here()
    assert not any(c[0] == "rmdir" for c in calls)
