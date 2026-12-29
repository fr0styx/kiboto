"""What is moved off the system disk is copied, noted and deleted in folders the root service holds
open: a folder replaced by a link while it works changes nothing anywhere else, and the web user gets
the machines' folder only when the copy in it is whole."""

import json
import os
import shutil
import stat

import pytest

from backend import fsutil
from backend.hardware.pal import held_places
from backend.services import held_tree, host_door, vm_places
from backend.services import system_disk_move as mv
from tests.test_dec5b_move import _cp, _real, box  # noqa: F401 (the fixture)

DROP = host_door.OPERATIONS["sysmove.drop"].run


def _tree(top):
    """Everything under `top`: names, kinds and contents."""
    return {
        os.path.relpath(os.path.join(at, n), top): (
            None if os.path.isdir(os.path.join(at, n)) else open(os.path.join(at, n), "rb").read()
        )
        for at, dirs, files in os.walk(top)
        for n in dirs + files
    }


@pytest.fixture(autouse=True)
def held_paths(monkeypatch):
    """A held folder's path follows it on a Mac too: F_GETPATH in place of Linux's /proc/<pid>/fd."""
    if not os.path.isdir("/proc/self/fd"):
        import fcntl

        monkeypatch.setattr(
            fsutil, "held_path", lambda fd, _asked: fcntl.fcntl(fd, 50, bytes(1024)).rstrip(b"\0").decode()
        )


@pytest.fixture
def elsewhere(tmp_path):
    """Someone else's folder, outside the pool, with things of the names the move uses."""
    top = tmp_path / "elsewhere"
    for name in ("jellyfin", "jellyfin" + mv.PART):
        (top / name).mkdir(parents=True)
        (top / name / "theirs").write_text("not Kiboto's")
    (top / "d.iso").write_bytes(b"iso")  # the same as the pool's own
    return top


def _swap(path, target):
    """`path` renamed aside and a link to `target` put at its name."""
    os.rename(path, f"{path}-aside")
    os.symlink(target, path)


def _once_after(monkeypatch, name, then, before=False):
    """`then` runs once around the first call of the move's own function `name`."""
    real, done = getattr(mv, name), []

    def wrapped(*a, **kw):
        if before and not done:
            done.append(then())
        out = real(*a, **kw)
        if not done:
            done.append(then())
        return out

    monkeypatch.setattr(mv, name, wrapped)
    return done


def test_the_machines_folder_replaced_between_two_entries(box, monkeypatch, elsewhere):  # noqa: F811
    (box.vm.parent / "vm-2").mkdir()
    (box.vm.parent / "vm-2" / "disk.qcow2").write_bytes(b"QFI\xfbtwo")
    before, vms = _tree(elsewhere), box.pool / "vms"
    done = _once_after(monkeypatch, "_run", lambda: _swap(vms, elsewhere))
    with pytest.raises((ValueError, OSError)):
        mv.copy_here("vms", "vms", _real(box.pool))
    assert done and _tree(elsewhere) == before
    assert (box.vm / "disk.qcow2").is_file() and not mv._COPYING.locked()


def test_the_apps_folder_replaced_during_the_copy(box, monkeypatch, elsewhere):  # noqa: F811
    before, apps = _tree(elsewhere), box.pool / "appdata"
    done = _once_after(monkeypatch, "_run", lambda: _swap(apps, elsewhere))
    with pytest.raises((ValueError, OSError)):
        mv.copy_here("app", "jellyfin", _real(box.pool))
    assert done and _tree(elsewhere) == before
    assert os.listdir(f"{apps}-aside") == [] and (box.app / "config.xml").is_file()


def test_the_apps_folder_replaced_right_before_the_note(box, monkeypatch, elsewhere):  # noqa: F811
    before, apps = _tree(elsewhere), box.pool / "appdata"
    done = _once_after(monkeypatch, "_note", lambda: _swap(apps, elsewhere), before=True)
    with pytest.raises((ValueError, OSError)):
        mv.copy_here("app", "jellyfin", _real(box.pool))
    assert done and _tree(elsewhere) == before
    assert os.listdir(f"{apps}-aside") == [] and (box.app / "config.xml").is_file()


@pytest.mark.parametrize("drop", ["drop_here", "door"])
def test_the_source_replaced_right_before_it_is_deleted(box, monkeypatch, elsewhere, drop):  # noqa: F811
    pool = _real(box.pool)
    mv.copy_here("app", "jellyfin", pool)
    before = _tree(elsewhere)
    done = _once_after(monkeypatch, "changed_since_copy", lambda: _swap(box.app.parent, elsewhere))
    with pytest.raises(ValueError):
        (DROP if drop == "door" else mv.drop_here)(kind="app", name="jellyfin", pool=pool, which="old")
    assert done and _tree(elsewhere) == before
    assert (box.storage / "appdata-aside" / "jellyfin" / "config.xml").is_file()  # nothing was deleted


def test_the_copy_replaced_right_before_a_rollback_deletes_it(box, monkeypatch, elsewhere):  # noqa: F811
    pool = _real(box.pool)
    mv.copy_here("isos", "storage", pool)
    before, isos = _tree(elsewhere), box.pool / "vms" / "isos"
    done = _once_after(monkeypatch, "same_tree", lambda: _swap(isos, elsewhere))
    with pytest.raises(ValueError):
        mv.drop_here("isos", "storage", pool, "new")
    assert done and _tree(elsewhere) == before
    assert os.path.isfile(f"{isos}-aside/d.iso")


@pytest.mark.parametrize("gone", ["after the compare", "at the end"])
def test_another_folder_renamed_to_the_copys_name_is_not_deleted(box, monkeypatch, gone):  # noqa: F811
    """Not a link but a real folder, somebody else's, given the name right after the compare."""
    pool, homes = _real(box.pool), box.pool / "homes"
    mv.copy_here("vms", "vms", pool)
    homes.mkdir()
    (homes / "letter").write_text("a person's")

    def swap():
        os.rename(box.pool / "vms", box.pool / "vms-aside")
        os.rename(homes, box.pool / "vms")

    done = _once_after(
        monkeypatch, "_remove_place" if gone == "at the end" else "same_tree", swap, gone == "at the end"
    )
    with pytest.raises(ValueError):
        mv.drop_here("vms", "vms", pool, "new")
    assert done and (box.pool / "vms" / "letter").read_text() == "a person's"
    assert (box.pool / "vms-aside" / "vm-1" / "disk.qcow2").is_file()


def test_a_folder_that_only_has_the_half_copys_name_is_left_alone(box):  # noqa: F811
    theirs = box.pool / "appdata" / ("jellyfin" + mv.PART)
    theirs.mkdir(parents=True, mode=0o755)
    (theirs / "letter").write_text("a person's")
    pool = _real(box.pool)
    mv.copy_here("app", "jellyfin", pool)
    said = mv.drop_here("app", "jellyfin", pool, "old")
    assert said.startswith(f"{_real(theirs)} stays") and not box.app.exists()  # moved, and the folder is told of
    assert (theirs / "letter").read_text() == "a person's"
    assert sorted(os.listdir(box.pool / "appdata")) == ["jellyfin", "jellyfin" + mv.PART]


def test_an_image_brought_later_goes_where_the_others_are(box, monkeypatch, elsewhere):  # noqa: F811
    pool = _real(box.pool)
    mv.copy_here("isos", "storage", pool)
    (box.storage / "isos" / "new.iso").write_bytes(b"new")
    before = _tree(elsewhere)
    done = _once_after(monkeypatch, "_run", lambda: _swap(box.pool / "vms" / "isos", elsewhere))
    with pytest.raises(ValueError):
        mv.drop_here("isos", "storage", pool, "old")
    assert done and _tree(elsewhere) == before
    assert (box.storage / "isos" / "new.iso").is_file()


def test_the_web_user_gets_the_machines_folder_last(box, monkeypatch):  # noqa: F811
    """Closed to everyone while the copy is made; handed over once it is compared and noted."""
    vms, seen = box.pool / "vms", []
    run = mv._run

    def watched(cmd, stoppable=True):
        seen.append((cmd[0], stat.S_IMODE(os.stat(vms).st_mode)))
        run(cmd, stoppable)

    def given(_folder):
        note = box.pool / ("vms" + mv.MARK)
        seen.append(("given", json.loads(note.read_text())["done"] if note.exists() else None))

    monkeypatch.setattr(mv, "_run", watched)
    monkeypatch.setattr(vm_places, "_give_to_web_user", given)
    mv.copy_here("vms", "vms", _real(box.pool))
    assert {mode for what, mode in seen[:-1]} == {0o700} and seen[-1] == ("given", True)
    assert stat.S_IMODE(os.stat(vms).st_mode) == 0o755


def test_a_copy_beside_its_place_is_behind_a_closed_folder(box, monkeypatch):  # noqa: F811
    """cp gives the copy its source's owner at once, so what it is in must be root's alone."""
    seen = []

    def watched(cmd, stoppable=True):
        held = os.path.dirname(os.path.realpath(cmd[-1]))
        seen.append((os.path.basename(held), stat.S_IMODE(os.stat(held).st_mode)))
        _cp(cmd[-2], cmd[-1])

    monkeypatch.setattr(mv, "_run", watched)
    mv.copy_here("app", "jellyfin", _real(box.pool))
    assert seen == [("jellyfin" + mv.PART, 0o700)]
    assert sorted(os.listdir(box.pool / "appdata")) == ["jellyfin", "jellyfin" + mv.MARK]


def test_an_apps_folder_reached_through_a_link_is_no_source(box, monkeypatch, elsewhere):  # noqa: F811
    _swap(box.app.parent, elsewhere)
    pool = _real(box.pool)
    for run in (
        lambda: mv.copy_here("app", "jellyfin", pool),
        lambda: mv.drop_here("app", "jellyfin", pool, "old"),
        lambda: DROP(kind="app", name="jellyfin", pool=pool, which="old"),
    ):
        with pytest.raises(mv.MoveRefused, match="not on the system disk"):
            run()
    assert (elsewhere / "jellyfin" / "theirs").is_file()
    item = next(i for i in mv.plan(pool)["items"] if i["kind"] == "app")
    assert item["problem"] == "That folder is not on the system disk."  # said before anything stops


def test_a_note_that_is_a_link_is_no_note(box, tmp_path):  # noqa: F811
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"done": True, "changed": []}))
    shutil.copytree(box.app, box.pool / "appdata" / "jellyfin")
    os.symlink(outside, box.pool / "appdata" / ("jellyfin" + mv.MARK))
    with pytest.raises(mv.MoveRefused, match="not marked finished"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").is_file()


# --- the building blocks: two held folders side by side, a place made in a held folder -------------------


def _two(tmp_path):
    for top in ("a", "b"):
        (tmp_path / top / "d").mkdir(parents=True)
        (tmp_path / top / "d" / "f").write_text("same")
    return held_tree.opened(_real(tmp_path / "a")), held_tree.opened(_real(tmp_path / "b"))


@pytest.mark.parametrize("gone", ["renamed", "removed"])  # removed: its number may go to the next folder made
@pytest.mark.parametrize("side", ["a", "b"])
def test_a_folder_replaced_in_the_middle_of_the_compare_is_never_skipped(tmp_path, side, gone):
    a, b = _two(tmp_path)
    here, other = tmp_path / side / "d", tmp_path / "other"
    other.mkdir()
    with a, b:
        for n, put in enumerate((lambda d: os.symlink(other, d), os.mkdir)):  # a link, or another folder
            seen = []
            with pytest.raises(held_tree.Swapped):
                for e in held_tree.side_by_side(a, b):
                    seen.append(e.rel)
                    os.rename(here, tmp_path / f"aside{n}") if gone == "renamed" else shutil.rmtree(here)
                    put(here)
            assert seen == ["d"]
            if os.path.islink(here):
                os.unlink(here)
                here.mkdir()


def test_the_walk_lets_go_of_every_folder_it_held(tmp_path):
    a, b = _two(tmp_path)
    with a, b:
        before = len(os.listdir("/dev/fd"))
        assert [e.rel for e in held_tree.side_by_side(a, b)] == ["d", "d/f"]
        walk = held_tree.side_by_side(a, b)
        assert [next(walk).rel, next(walk).rel] == ["d", "d/f"]
        walk.close()  # left in the middle
        assert len(os.listdir("/dev/fd")) == before


def test_a_file_is_opened_only_when_it_is_a_plain_one(tmp_path):
    (tmp_path / "f").write_text("x")
    os.symlink("f", tmp_path / "link")
    os.mkfifo(tmp_path / "pipe")
    with held_tree.opened(_real(tmp_path)) as top:
        os.close(top.open_file("f"))
        for name in ("link", "pipe", "missing"):
            with pytest.raises(held_tree.Swapped):
                top.open_file(name)


@pytest.fixture
def pool_of(tmp_path, monkeypatch):
    """A held folder on a pool of the kind asked for, with the programs that ran and what was mounted."""
    top = held_tree.opened(_real(tmp_path))
    box = type("Box", (), {"top": top, "ran": [], "mounted": [], "fail": ""})()

    def run(cmd):
        box.ran.append(cmd)
        if cmd[:3] == ["btrfs", "subvolume", "create"] and box.fail != "create":
            os.mkdir(cmd[3])
        return (1, "", "no") if box.fail == cmd[1] or (box.fail == "create" and "create" in cmd) else (0, "", "")

    def mount_on(source, fd, fstype, flags):
        if box.fail == "mount":
            raise OSError("no")
        box.mounted.append((source, fstype, flags, os.fstat(fd).st_ino))

    def kind(fstype):
        monkeypatch.setattr(held_places, "mount_of", lambda _fd: held_places.Mount(fstype, "tank", "/"))
        monkeypatch.setattr(held_places, "dataset_at", lambda _fd: "tank" if fstype == "zfs" else "")
        return box

    monkeypatch.setattr(held_places.fd_mounts, "mount_on", mount_on)
    box.run = run
    yield kind
    top.close()


def test_a_subvolume_is_made_in_the_folder_held(pool_of, tmp_path):
    box = pool_of("btrfs")  # noqa: F811
    assert held_places.make(box.run, box.top.fd, box.top.where, "vms") == "subvolume"
    assert box.ran == [["btrfs", "subvolume", "create", box.top.path("vms")]] and (tmp_path / "vms").is_dir()


def test_a_dataset_is_mounted_on_the_very_folder_made_for_it(pool_of, tmp_path):
    box = pool_of("zfs")  # noqa: F811
    assert held_places.make(box.run, box.top.fd, box.top.where, "vms") == "dataset"
    assert box.ran == [["zfs", "create", "-u", "tank/vms"]]  # never mounted by its path
    ((source, fstype, _flags, inode),) = box.mounted
    assert (source, fstype, inode) == ("tank/vms", "zfs", os.stat(tmp_path / "vms").st_ino)


@pytest.mark.parametrize("fstype", ["zfs", "btrfs"])
@pytest.mark.parametrize("fail", ["create", "mount"])
def test_where_neither_can_be_made_a_plain_folder_is(pool_of, tmp_path, fstype, fail):
    box = pool_of(fstype)  # noqa: F811
    box.fail = fail
    made = held_places.make(box.run, box.top.fd, box.top.where, "vms")
    assert made == ("subvolume" if (fstype, fail) == ("btrfs", "mount") else "folder")
    assert (tmp_path / "vms").is_dir() and not box.mounted
    if (fstype, fail) == ("zfs", "mount"):
        assert box.ran[-1] == ["zfs", "destroy", "tank/vms"]  # nothing half made stays


def test_a_dataset_takes_its_parents_mount_flags():
    strict = 1 << 24
    assert held_places._flags_as(0) == strict  # said, as the kernel would choose relatime
    assert held_places._flags_as(4096) == 1 << 21 and held_places._flags_as(1024 | 2) == 1024 | 2


def test_the_machines_place_is_recorded_only_where_no_link_leads(monkeypatch, tmp_path):
    from backend import door_places

    (tmp_path / "real").mkdir()
    os.symlink(tmp_path / "real", tmp_path / "vms")
    monkeypatch.setattr(door_places, "checked", lambda _kind, path: os.path.realpath(path))
    monkeypatch.setattr(door_places, "_save", lambda doc: pytest.fail("recorded"))
    with pytest.raises(ValueError, match="not a place"):
        door_places.set_place("vms", _real(tmp_path) + "/vms")
