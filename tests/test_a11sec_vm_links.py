"""A11-SEC-5: the machines' own user (kiboto-vm) may write every machine's folder, so a QEMU escape
could put a link where Kiboto (the web process) is about to write. "Free N GB" writes the smaller
copy in a folder of its own that only Kiboto enters, and moves out of that very folder; a move
creates its copy only as a new file, never through a link, and renames only the file it made;
letting QEMU into a file or folder changes what was opened, never a link's target."""

import os
import stat
from pathlib import Path

import pytest

from backend.services import vm_compact, vm_move, vm_store
from tests.test_vmcv_g_free_space import Img, _machine, own_files  # noqa: F401  (the fixture)


@pytest.fixture
def canary(own_files):  # noqa: F811
    """A file of Kiboto's that the machines' user must never get written: users.db, in the audit."""
    path = own_files / "kiboto-data" / "users.db"
    path.parent.mkdir()
    path.write_bytes(b"SQLite format 3\0accounts")
    os.chmod(path, 0o600)
    return path


def test_a_link_left_where_the_old_copy_went_is_never_written_through(own_files, canary):  # noqa: F811
    vms = _machine(own_files)
    disk = vms[0]["disk_path"]
    os.symlink(canary, disk + ".smaller.part")  # the name the copy had before
    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    assert canary.read_bytes() == b"SQLite format 3\0accounts"
    assert not os.path.lexists(disk + ".smaller.part")  # the link went, as a link


def test_a_link_put_in_while_the_copy_starts_is_never_written_through(own_files, canary):  # noqa: F811
    """The machines' user puts the link in after Kiboto tidied up and before qemu-img opens the copy."""
    vms = _machine(own_files)
    disk = vms[0]["disk_path"]

    def plant():  # at the name the copy had before
        if not os.path.lexists(disk + ".smaller.part"):
            os.symlink(canary, disk + ".smaller.part")

    try:
        vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img(during_convert=plant))
    except (RuntimeError, ValueError):
        pass  # refused is fine too; writing through the link is not
    assert canary.read_bytes() == b"SQLite format 3\0accounts"


def test_the_copy_is_made_in_a_folder_only_kiboto_enters(own_files):  # noqa: F811
    vms = _machine(own_files)
    seen = []
    img = Img()
    img.during_convert = lambda: seen.append(img.calls[-1][-1])
    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, img)
    stage = os.path.dirname(seen[0])
    assert os.path.dirname(stage) == os.path.dirname(vms[0]["disk_path"])
    assert not os.path.exists(stage)  # gone after the switch


def test_the_stage_is_0700(own_files):  # noqa: F811
    _machine(own_files)
    modes = []
    img = Img()
    img.during_convert = lambda: modes.append(stat.S_IMODE(os.stat(os.path.dirname(img.calls[-1][-1])).st_mode))
    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, img)
    assert modes == [0o700]


def test_a_stage_swapped_for_a_link_is_refused_and_the_disk_stays(own_files, canary):  # noqa: F811
    vms = _machine(own_files)
    disk = vms[0]["disk_path"]
    before = Path(disk).read_bytes()
    img = Img()

    def swap():
        stage = os.path.dirname(img.calls[-1][-1])
        os.rename(stage, stage + "-moved")
        os.symlink(canary.parent, stage)

    img.during_convert = swap
    with pytest.raises(RuntimeError, match="was changed"):
        vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, img)
    assert Path(disk).read_bytes() == before
    assert canary.read_bytes() == b"SQLite format 3\0accounts"


def test_leftover_stage_folders_are_tidied(own_files):  # noqa: F811
    vms = _machine(own_files)
    old = os.path.join(os.path.dirname(vms[0]["disk_path"]), vm_compact.STAGE + "old")
    os.mkdir(old, 0o700)
    Path(old, "disk.qcow2.part").write_bytes(b"cut off")
    vm_compact._compact("vm-a", "job-1", lambda p, w: None, lambda: False, Img())
    assert not os.path.exists(old)


def test_a_move_never_writes_through_a_link_at_its_copys_name(own_files, canary):  # noqa: F811
    src = own_files / "src.img"
    src.write_bytes(b"disk" * 1000)
    dst = own_files / "place" / "src.img"
    dst.parent.mkdir()
    os.symlink(canary, str(dst) + ".part")
    with pytest.raises(FileExistsError):
        vm_move.copy_checked(str(src), str(dst), lambda: False, lambda n: None)
    assert canary.read_bytes() == b"SQLite format 3\0accounts"
    assert os.path.islink(str(dst) + ".part") and not os.path.lexists(dst)


def test_a_move_renames_only_the_file_it_made(own_files, monkeypatch, canary):  # noqa: F811
    src = own_files / "src.img"
    src.write_bytes(b"disk" * 1000)
    dst = own_files / "place" / "src.img"
    dst.parent.mkdir()
    real_sha = vm_move._sha

    def swap_then_read(path, cancelled, step):
        twin = path + ".twin"
        Path(twin).write_bytes(Path(path).read_bytes())
        os.replace(twin, path)  # the same bytes, another file
        return real_sha(path, cancelled, step)

    monkeypatch.setattr(vm_move, "_sha", swap_then_read)
    with pytest.raises(RuntimeError, match="does not match"):
        vm_move.copy_checked(str(src), str(dst), lambda: False, lambda n: None)
    assert not os.path.lexists(dst)
    monkeypatch.setattr(vm_move, "_sha", real_sha)
    vm_move.copy_checked(str(src), str(dst), lambda: False, lambda n: None)
    assert dst.read_bytes() == src.read_bytes()


def test_letting_qemu_in_never_changes_a_links_target(own_files, canary):  # noqa: F811
    link = own_files / "disk.qcow2"
    os.symlink(canary, link)
    vm_store.let_qemu_in(str(link))
    assert stat.S_IMODE(os.stat(canary).st_mode) == 0o600
    fifo = own_files / "fifo"
    os.mkfifo(fifo, 0o600)
    vm_store.let_qemu_in(str(fifo))  # opened without waiting; nothing changed
    assert stat.S_IMODE(os.stat(fifo).st_mode) == 0o600
    disk = own_files / "real.qcow2"
    disk.write_bytes(b"x")
    os.chmod(disk, 0o600)
    vm_store.let_qemu_in(str(disk))
    assert stat.S_IMODE(os.stat(disk).st_mode) == 0o660
