"""A move off the system disk that fails or is rolled back removes what it made on the pool and nothing
else: a dataset or subvolume that was there stays, with its snapshots; a copy that holds something the
source has not stays and is told of; what an earlier cut left is taken up again."""

import errno
import itertools
import json
import os
import shutil
import stat

import pytest

from backend.hardware.pal import held_places
from backend.services import dir_fds, held_tree, move_made
from backend.services import system_disk_move as mv
from tests.test_dec5b_move import _cp, _open, _real, box  # noqa: F401 (the fixture)
from tests.test_movefix1_held_move import held_paths  # noqa: F401 (the fixture)


class Storage:
    """Pretend subvolumes and datasets: folders known by their number, each with an id and snapshots."""

    def __init__(self, kind, pool):
        self.kind, self.pool, self.tops, self.ran, self.next = kind, pool, {}, [], itertools.count(700)
        self.busy: set[str] = set()  # names of datasets in use

    def add(self, path, snapshots=0):
        """`path` (made already) is the top of one; its id."""
        st = os.stat(path)
        name = "tank/" + os.path.relpath(_real(path), self.pool)
        self.tops[(st.st_dev, st.st_ino)] = {
            "id": next(self.next),
            "name": name,
            "path": _real(path),
            "snaps": snapshots,
        }
        return self.tops[(st.st_dev, st.st_ino)]

    def at(self, fd):
        st = os.fstat(fd)
        return self.tops.get((st.st_dev, st.st_ino))

    def named(self, value, key="name"):
        return next((t for t in self.tops.values() if str(t[key]) == value), None)

    def gone(self, top):
        shutil.rmtree(top["path"])
        self.tops = {k: t for k, t in self.tops.items() if t is not top}

    def ask(self, cmd):
        """What zfs would answer."""
        self.ran.append(cmd)
        if cmd[:2] == ["zfs", "get"]:
            return 0, str(self.named(cmd[-1])["id"]), ""
        if cmd[:2] == ["zfs", "list"]:
            return 0, "\n".join(t["name"] for t in self.tops.values() if t["name"].startswith(cmd[-1])), ""
        if cmd[:2] == ["zfs", "unmount"]:
            return (1, "", "pool or dataset is busy") if cmd[-1] in self.busy else (0, "", "")
        assert cmd[:2] == ["zfs", "destroy"] and len(cmd) == 3, cmd  # never -r
        if cmd[2].endswith("@%"):
            self.named(cmd[2][:-2])["snaps"] = 0
            return 0, "", ""
        top = self.named(cmd[2])
        under = [t for t in self.tops.values() if t["name"].startswith(cmd[2] + "/")]
        if top["snaps"] or under:
            return 1, "", "filesystem has children"
        if cmd[2] in self.busy:
            return 1, "", "dataset is busy"
        self.gone(top)
        return 0, "", ""

    def delete_by_id(self, _fd, sid, _where):
        self.ran.append(["btrfs", sid])
        self.gone(self.named(sid, "id"))
        return True


@pytest.fixture(params=["zfs", "btrfs"])
def storage(request, box, monkeypatch):  # noqa: F811
    s = Storage(request.param, _real(box.pool))
    zfs = request.param == "zfs"

    def make(up, name):
        os.mkdir(name, dir_fd=up.fd)
        s.add(os.path.join(up.where, name))
        return "dataset" if zfs else "subvolume"

    def subvolume_id(fd, _where):
        return "" if zfs or not s.at(fd) else str(s.at(fd)["id"])

    def another(folder, st):
        return stat.S_ISDIR(st.st_mode) and (st.st_dev, st.st_ino) in s.tops

    monkeypatch.setattr(mv, "_make", make)
    monkeypatch.setattr(mv, "_ask", s.ask)
    monkeypatch.setattr(mv, "another_place", another)
    monkeypatch.setattr(held_places, "dataset_at", lambda fd: s.at(fd)["name"] if zfs and s.at(fd) else "")
    monkeypatch.setattr(held_places.held_subvolume, "subvolume_id", subvolume_id)
    monkeypatch.setattr(mv.held_subvolume, "delete_by_id", s.delete_by_id)
    return s


def _breaks(monkeypatch, how):
    """The copy ends in the middle: cp fails, it is stopped, or the service is killed (then nothing of
    it is cleaned up by itself)."""

    def run(cmd, stoppable=True):
        if cmd[0] == "cp":
            _cp(cmd[-2], cmd[-1])
            raise mv.MoveRefused("The copy was stopped.") if how == "stopped" else RuntimeError("cp failed: no room")

    monkeypatch.setattr(mv, "_run", run)


@pytest.mark.parametrize("how", ["failed", "stopped", "killed", "rolled back"])
@pytest.mark.parametrize("there", [True, False])
def test_only_what_the_move_made_goes(box, storage, monkeypatch, how, there):  # noqa: F811
    pool, vms = _real(box.pool), box.pool / "vms"
    if there:
        vms.mkdir(mode=0o750)
        own = storage.add(vms, snapshots=2)
    if how == "rolled back":
        mv.copy_here("vms", "vms", pool)
        assert len(storage.tops) == 2 and (vms / "vm-1" / "disk.qcow2").is_file()
    else:
        with monkeypatch.context() as m:
            _breaks(m, how)
            if how == "killed":
                m.setattr(mv, "_drop_new", lambda *_a: False)
            with pytest.raises((RuntimeError, ValueError)):
                mv.copy_here("vms", "vms", pool)
        assert vms.exists() is (there or how == "killed")
    if how in ("killed", "rolled back"):
        assert mv.drop_here("vms", "vms", pool, "new") is True
    if there:  # as it was: empty, with its snapshots, its rights and nothing under it
        assert list(storage.tops.values()) == [own] and own["snaps"] == 2
        assert os.listdir(vms) == [] and stat.S_IMODE(os.stat(vms).st_mode) == 0o750
        assert not any(c[-1] == own["name"] and c[1] == "destroy" for c in storage.ran)
    else:
        assert not vms.exists() and not storage.tops
    assert not os.path.exists(mv.mark_of(str(vms))) and move_made._all() == {}
    assert (box.vm / "disk.qcow2").is_file()
    mv.copy_here("vms", "vms", pool)  # and it can be tried again
    assert (vms / "vm-1" / "disk.qcow2").is_file()


def test_snapshots_taken_of_the_copy_go_with_it(box, storage):  # noqa: F811
    pool = _real(box.pool)
    mv.copy_here("vms", "vms", pool)
    for top in storage.tops.values():  # the pool's own schedule, during a long copy
        top["snaps"] = 1
    assert mv.drop_here("vms", "vms", pool, "new") is True
    assert not storage.tops and not (box.pool / "vms").exists()


@pytest.mark.parametrize("where", ["vm-1", "vm-1/deeper"])
def test_a_place_somebody_made_in_the_copy_stays(box, storage, where):  # noqa: F811
    """The same names as the source's, so only root's own record tells that the move did not make it."""
    (box.vm / "deeper").mkdir()
    pool, path = _real(box.pool), box.pool / "vms" / where
    mv.copy_here("vms", "vms", pool)
    st = os.stat(path)
    storage.tops.pop((st.st_dev, st.st_ino), None)
    theirs = storage.add(path)
    said = mv.drop_here("vms", "vms", pool, "new")
    assert said.endswith(f"{where} is a storage place of its own that this move did not make")
    assert theirs in storage.tops.values() and (box.pool / "vms" / "vm-1" / "disk.qcow2").is_file()


def test_an_app_never_takes_the_place_of_somebodys_subvolume(box, storage):  # noqa: F811
    place = box.pool / "appdata" / "jellyfin"
    place.mkdir(parents=True)
    storage.add(place, snapshots=1)
    with pytest.raises(mv.MoveRefused, match="is there already"):
        mv.copy_here("app", "jellyfin", _real(box.pool))
    assert len(storage.tops) == 1 and place.is_dir()


def test_what_the_copy_has_and_the_source_has_not_stops_the_move(box, monkeypatch):  # noqa: F811
    """cp walks the source by path: a folder there replaced for a moment brings something else along."""
    (box.app / "data").mkdir()

    def run(cmd, stoppable=True):
        if cmd[0] == "cp":
            _cp(cmd[-2], cmd[-1])
            with open(os.path.join(cmd[-1], "data", "from-elsewhere"), "w") as f:
                f.write("not the app's")

    monkeypatch.setattr(mv, "_run", run)
    with pytest.raises(mv.MoveRefused, match="has not: data/from-elsewhere"):
        mv.copy_here("app", "jellyfin", _real(box.pool))
    assert os.listdir(box.pool / "appdata") == [] and (box.app / "config.xml").is_file()


def test_a_rollback_leaves_a_copy_with_something_new_and_the_job_says_so(box, monkeypatch):  # noqa: F811
    pool, real = _real(box.pool), mv.place_here

    def place(**kw):
        (box.pool / "vms" / "vm-1" / "added-later").write_text("new")
        raise RuntimeError("the record could not be written")

    monkeypatch.setattr(mv, "place_here", place)
    doc = {"pool": pool, "items": [{"kind": "vms", "name": "vms", "state": "planned"}]}
    mv._write(doc)
    problems = mv._go(doc)
    assert len(problems) == 2 and "could not be written" in problems[0]
    assert problems[1].endswith("stays: the copy holds something the source has not: vm-1/added-later")
    assert (box.pool / "vms" / "vm-1" / "added-later").read_text() == "new" and real is not place
    assert (box.vm / "disk.qcow2").is_file() and not os.path.exists(mv.journal_file())


def test_an_old_half_copy_nobody_can_tell_is_said(box):  # noqa: F811
    old = box.pool / "appdata" / ("jellyfin" + mv.PART)
    old.mkdir(parents=True)
    (old / "config.xml").write_text("half")
    pool = _real(box.pool)
    doc = {"pool": pool, "items": [{"kind": "app", "name": "jellyfin", "state": "planned", "pool": pool}]}
    mv._write(doc)
    (problem,) = mv._go(doc)
    assert problem.startswith("jellyfin: ") and f"{mv.PART} stays" in problem and (old / "config.xml").is_file()


@pytest.mark.parametrize("holds, goes", [("copy", True), ("config.xml", True), ("db", False)])
def test_a_closed_folder_goes_only_with_what_a_copy_puts_there(box, holds, goes):  # noqa: F811
    apps = box.pool / "appdata"
    parts = [apps / ("jellyfin" + mv.PART), apps / ("jellyfin" + mv.PART + "-0a1b2c3d")]
    for part in parts:
        (part / holds).mkdir(parents=True)
        part.chmod(0o700)
    said = mv.drop_here("app", "jellyfin", _real(box.pool), "new")
    assert [p.exists() for p in parts] == [not goes] * 2 and (said is False if goes else "stays" in said)


def test_nothing_is_held_open_when_a_half_copy_is_removed(box, monkeypatch):  # noqa: F811
    """A dataset with a folder held open can't be unmounted: a compare that failed lets go first."""
    seen, real = [], mv._remove_place

    def spoiled(cmd, stoppable=True):
        if cmd[0] == "cp":
            _cp(cmd[-2], cmd[-1])
            if os.path.isfile(os.path.join(cmd[-1], "disk.qcow2")):
                with open(os.path.join(cmd[-1], "disk.qcow2"), "wb") as f:
                    f.write(b"bad!!!!!!")

    def remove(up, name, place, *rest):
        ours = os.stat(box.pool / "vms" / "vm-1").st_ino
        for fd in os.listdir("/dev/fd"):
            try:
                seen.append(os.fstat(int(fd)).st_ino == ours)
            except OSError:
                continue
        return real(up, name, place, *rest)

    monkeypatch.setattr(mv, "_run", spoiled)
    monkeypatch.setattr(mv, "_remove_place", remove)
    with pytest.raises(mv.MoveRefused, match="differs in the copy"):
        mv.copy_here("vms", "vms", _real(box.pool))
    assert seen and not any(seen) and not (box.pool / "vms").exists()


@pytest.mark.parametrize("then", ["again", "rollback"])
def test_a_cut_while_the_images_are_put_in_place(box, monkeypatch, then):  # noqa: F811
    source, isos, pool = box.storage / "isos", box.pool / "vms" / "isos", _real(box.pool)
    (source / "e.iso").write_bytes(b"e")
    isos.mkdir(parents=True)
    (isos / "theirs.iso").write_bytes(b"theirs")
    real, put = dir_fds.move_new, []

    def move(old, *folders):
        if str(old).endswith(".iso"):
            put.append(old)
            if len(put) == 2:
                raise OSError("cut")
        return real(old, *folders)

    with monkeypatch.context() as m:
        m.setattr(dir_fds, "move_new", move)
        with pytest.raises(OSError):
            mv.copy_here("isos", "storage", pool)
    assert sorted(os.listdir(isos)) == ["d.iso", "theirs.iso"]
    if then == "again":
        mv.copy_here("isos", "storage", pool)
        assert sorted(os.listdir(isos)) == ["d.iso", "e.iso", "theirs.iso"]
    assert mv.drop_here("isos", "storage", pool, "new") is True
    assert os.listdir(isos) == ["theirs.iso"] and sorted(os.listdir(source)) == ["d.iso", "e.iso"]


def test_an_image_of_the_same_name_that_was_there_is_never_taken_or_removed(box):  # noqa: F811
    isos = box.pool / "vms" / "isos"
    isos.mkdir(parents=True)
    shutil.copy2(box.storage / "isos" / "d.iso", isos / "d.iso")  # even the very same
    with pytest.raises(mv.MoveRefused, match="installer images of the same name: d.iso"):
        mv.copy_here("isos", "storage", _real(box.pool))
    mv.drop_here("isos", "storage", _real(box.pool), "new")
    assert (isos / "d.iso").is_file()


def test_a_disk_with_its_data_in_another_file_is_not_opened(tmp_path, monkeypatch):
    """qemu-img would open that file for writing, as root, wherever the image says it is."""
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "base.qcow2").write_bytes(b"QFI\xfb")
    head = bytearray(b"QFI\xfb" + (3).to_bytes(4, "big") + (104).to_bytes(8, "big") + (13).to_bytes(4, "big"))
    head += bytes(72 - len(head)) + (4).to_bytes(8, "big") + bytes(24) + b"/s/base.qcow2"
    (copy / "disk.qcow2").write_bytes(head)
    monkeypatch.setattr(mv, "_run", lambda cmd, **_kw: pytest.fail(f"ran {cmd}"))
    with _open(copy) as held, pytest.raises(mv.MoveRefused, match="disk.qcow2 keeps its data in a file elsewhere"):
        mv._rebase(held, "/s", "/d")


def test_a_compose_file_of_any_size_is_not_read_whole(tmp_path, monkeypatch):
    monkeypatch.setattr(mv, "COMPOSE_MAX", 10)
    (tmp_path / "compose.yml").write_text("x" * 11)
    with _open(tmp_path) as held, pytest.raises(mv.MoveRefused, match="too large to be a Compose file"):
        mv._rewrite_compose(held, ["/old"], "/new")


def test_what_begins_a_file_system_of_its_own_is_told(tmp_path):
    (tmp_path / "d").mkdir()
    with held_tree.opened(_real(tmp_path)) as top:
        st = os.stat(tmp_path / "d")
        assert not held_tree.another_place(top, st)
        assert held_tree.another_place(top, os.stat_result((st.st_mode, 1, st.st_dev + 1, 1, 0, 0, 0, 0, 0, 0)))


def test_a_folders_id(tmp_path, monkeypatch):
    fd = os.open(tmp_path, os.O_RDONLY)
    try:
        said = lambda cmd: (0, "123\n", "") if cmd[-1] == "tank/vms" else (1, "", "no")  # noqa: E731
        assert held_places.id_of(said, fd, "x") == "folder"
        monkeypatch.setattr(held_places.held_subvolume, "subvolume_id", lambda _fd, _w: "300")
        assert held_places.id_of(said, fd, "x") == "subvolume:300"
        monkeypatch.setattr(held_places, "dataset_at", lambda _fd: "tank/vms")
        assert held_places.id_of(said, fd, "x") == "dataset:123"
        with pytest.raises(RuntimeError, match="which dataset"):  # never taken for one that is known
            held_places.id_of(lambda _cmd: (1, "", "busy"), fd, "x")
    finally:
        os.close(fd)


def test_a_dataset_with_somebodys_under_it_stays():
    ran = []

    def run(cmd):
        ran.append(cmd)
        return (0, "tank/vms\ntank/vms/theirs", "") if cmd[1] == "list" else (1, "", "filesystem has children")

    with pytest.raises(RuntimeError, match="has children"):
        held_places.destroy(run, "tank/vms", 5, "vms")
    assert [c[1] for c in ran] == ["destroy", "list"]  # not even its snapshots


def test_a_record_that_says_nothing_usable_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(move_made, "PATH", str(tmp_path / "made.json"))
    move_made.keep("/p/vms", None)
    assert not os.path.exists(move_made.PATH)
    for text in ("[]", "{", "{}"):
        (tmp_path / "made.json").write_text(text)
        assert move_made.of("/p/vms") == move_made.Made()


@pytest.mark.parametrize(
    "row",
    [
        3,
        None,
        {"later": 1},
        {"place": 7},
        {"was": [1, 2]},
        {"was": ["a", 0, 0]},
        {"inside": ["vm-1"]},
        {"inside": {"vm-1": 700}},
        {"images": "d.iso"},
        {"images": [3]},
    ],
)
def test_with_a_damaged_row_nothing_is_removed_and_it_is_said(box, storage, row):  # noqa: F811
    pool, disk = _real(box.pool), box.pool / "vms" / "vm-1" / "disk.qcow2"
    mv.copy_here("vms", "vms", pool)
    with open(move_made.PATH, "w", encoding="utf-8") as f:
        json.dump({os.path.join(pool, "vms"): row}, f)
    before = len(storage.tops), len(storage.ran)
    said = mv.drop_here("vms", "vms", pool, "new")
    assert said.endswith("stays: Kiboto's record of what the move made there is damaged")
    assert disk.is_file() and (len(storage.tops), len(storage.ran)) == before


def test_with_a_damaged_row_no_image_is_taken_or_removed(box):  # noqa: F811
    pool, isos = _real(box.pool), box.pool / "vms" / "isos"
    mv.copy_here("isos", "storage", pool)
    with open(move_made.PATH, "w", encoding="utf-8") as f:
        json.dump({os.path.join(pool, "vms", "isos"): {"images": 5}}, f)
    assert "is damaged" in mv.drop_here("isos", "storage", pool, "new")
    with pytest.raises(mv.MoveRefused, match="of the same name: d.iso"):
        mv.copy_here("isos", "storage", pool)
    assert (isos / "d.iso").is_file()


def _killed_at(monkeypatch, step):
    """The service is killed while a machine's place is made: its id is not written down any more."""
    make, id_of = mv._make, mv._id_of

    def killed(up, name):
        if step == "made":
            make(up, name)
        raise RuntimeError("killed")

    monkeypatch.setattr(mv, "_drop_new", lambda *_a: False)
    if step == "id":
        monkeypatch.setattr(mv, "_id_of", lambda up, n: killed(up, n) if n == "vm-1" else id_of(up, n))
    else:
        monkeypatch.setattr(mv, "_make", lambda up, n: killed(up, n) if n == "vm-1" else make(up, n))


@pytest.mark.parametrize("step", ["not made", "made", "id"])
@pytest.mark.parametrize("then", ["again", "rollback"])
def test_a_place_made_but_not_written_down_does_not_block_the_next_try(box, storage, monkeypatch, step, then):  # noqa: F811
    pool, vms = _real(box.pool), box.pool / "vms"
    with monkeypatch.context() as m:
        _killed_at(m, step)
        with pytest.raises(RuntimeError, match="killed"):
            mv.copy_here("vms", "vms", pool)
    assert (vms / "vm-1").exists() is (step != "not made")
    if then == "rollback":
        assert mv.drop_here("vms", "vms", pool, "new") is True
        assert not vms.exists() and not storage.tops and move_made._all() == {}
    mv.copy_here("vms", "vms", pool)
    assert (vms / "vm-1" / "disk.qcow2").is_file() and len(storage.tops) == 2


@pytest.mark.parametrize("holds", ["a file", "a snapshot"])
def test_a_place_not_written_down_stays_unless_it_is_empty(box, storage, monkeypatch, holds):  # noqa: F811
    pool, place = _real(box.pool), box.pool / "vms" / "vm-1"
    with monkeypatch.context() as m:
        _killed_at(m, "id")
        with pytest.raises(RuntimeError, match="killed"):
            mv.copy_here("vms", "vms", pool)
    st = os.stat(place)
    if holds == "a file":
        (place / "disk.qcow2").write_bytes(b"theirs")  # a name the source has too
        assert "did not make" in mv.drop_here("vms", "vms", pool, "new")
    elif storage.kind == "zfs":  # a subvolume's snapshots are places of their own
        storage.tops[(st.st_dev, st.st_ino)]["snaps"] = 1
        with pytest.raises(RuntimeError, match="has children"):
            mv.drop_here("vms", "vms", pool, "new")
        assert storage.tops[(st.st_dev, st.st_ino)]["snaps"] == 1
    else:
        return
    assert place.is_dir()


@pytest.mark.parametrize("why", ["in use", "one under it"])
def test_an_empty_dataset_that_cannot_go_is_said_and_used_again(box, storage, monkeypatch, why):  # noqa: F811
    if storage.kind != "zfs":
        return
    pool, vms = _real(box.pool), box.pool / "vms"
    mv.copy_here("vms", "vms", pool)
    top = storage.named("tank/vms")
    top["snaps"] = 2
    if why == "in use":
        storage.busy.add("tank/vms")
    else:  # made, but cut off before it was mounted
        storage.tops[(0, 0)] = {"id": 1, "name": "tank/vms/vm-9", "path": "", "snaps": 0}
    said = mv.drop_here("vms", "vms", pool, "new")
    assert said.startswith(f"The empty folder {pool}/vms stays: ") and top["snaps"] == 2
    assert os.listdir(vms) == [] and stat.S_IMODE(os.stat(vms).st_mode) == 0o755
    assert move_made._all() == {} and not os.path.exists(mv.mark_of(str(vms)))
    mv.copy_here("vms", "vms", pool)
    assert (vms / "vm-1" / "disk.qcow2").is_file()


@pytest.mark.parametrize("fails", ["unmount", "snapshots", "dataset"])
def test_snapshots_go_only_with_their_dataset(monkeypatch, fails):
    ran, back = [], []

    def run(cmd):
        ran.append(" ".join(cmd[1:3]))
        if cmd[1] == "list":
            return 0, "tank/vms", ""
        step = "unmount" if cmd[1] == "unmount" else "snapshots" if cmd[-1].endswith("@%") else "dataset"
        return (1, "", "dataset is busy") if step == fails or len(ran) == 1 else (0, "", "")

    monkeypatch.setattr(held_places, "_mount", lambda *a: back.append(a))
    with pytest.raises(RuntimeError, match="is busy"):
        held_places.destroy(run, "tank/vms", 5, "vms")
    steps = ["destroy tank/vms", "list -H", "unmount tank/vms", "destroy tank/vms@%", "destroy tank/vms"]
    assert ran == steps[: {"unmount": 3, "snapshots": 4, "dataset": 5}[fails]]
    assert back == ([] if fails == "unmount" else [(5, "vms", "tank/vms")])  # where it was


@pytest.mark.parametrize("when", ["brought later", "joined"])
@pytest.mark.parametrize("what", ["file", "same", "folder", "link"])
def test_an_image_somebody_put_there_meanwhile_is_never_replaced(box, monkeypatch, when, what):  # noqa: F811
    pool, source, isos = _real(box.pool), box.storage / "isos", box.pool / "vms" / "isos"
    if when == "brought later":
        mv.copy_here("isos", "storage", pool)
    else:
        isos.mkdir(parents=True)
    (source / "late.iso").write_bytes(b"late")
    run, theirs = mv._run, isos / "late.iso"

    def meanwhile():
        if what == "folder":
            theirs.mkdir()
        elif what == "link":
            theirs.symlink_to("elsewhere")
        elif what == "same":
            shutil.copy2(source / "late.iso", theirs)
        else:
            theirs.write_bytes(b"a person's own")

    note = mv._note
    with monkeypatch.context() as m:
        if when == "joined":  # right after the last look at what is there
            m.setattr(mv, "_note", lambda *a: (note(*a), meanwhile()))
        else:
            m.setattr(mv, "_run", lambda *a, **k: (run(*a, **k), meanwhile()))
        with pytest.raises(mv.MoveRefused, match="installer images of the same name: late.iso"):
            if when == "joined":
                mv.copy_here("isos", "storage", pool)
            else:
                mv.drop_here("isos", "storage", pool, "old")
    kept = os.lstat(theirs)
    assert (source / "late.iso").read_bytes() == b"late" and (source / "d.iso").is_file()
    assert not [n for n in os.listdir(isos.parent) if mv.PART in n]
    if when == "joined":  # a rollback removes the move's own, never that one
        mv.drop_here("isos", "storage", pool, "new")
        assert os.listdir(isos) == ["late.iso"]
    assert os.lstat(theirs).st_ino == kept.st_ino and stat.S_IFMT(kept.st_mode) == stat.S_IFMT(os.lstat(theirs).st_mode)


def _cannot(code):
    def refused(*_a, **_k):
        raise OSError(code, os.strerror(code))

    return refused


@pytest.fixture(params=["renames", "links", "neither", "no answer"])
def filesystem(request, monkeypatch):
    """What the pool's file system can do: a rename that never replaces, hard links, or neither."""
    if request.param == "renames":

        def rename(name, sfd, dfd):
            if dir_fds.lstat_at(dfd, name) is not None:
                raise FileExistsError(errno.EEXIST, name)
            os.rename(name, name, src_dir_fd=sfd, dst_dir_fd=dfd)

        monkeypatch.setattr(dir_fds, "_rename_noreplace", rename)
        monkeypatch.setattr(os, "link", _cannot(errno.EPERM))
        return
    monkeypatch.setattr(dir_fds, "_rename_noreplace", _cannot(errno.EINVAL))
    if request.param != "links":
        monkeypatch.setattr(os, "link", _cannot(errno.EPERM if request.param == "neither" else errno.EOPNOTSUPP))


@pytest.mark.parametrize("way", ["joined", "brought later"])
def test_images_move_on_every_file_system(box, monkeypatch, filesystem, way):  # noqa: F811
    pool, source, isos = _real(box.pool), box.storage / "isos", box.pool / "vms" / "isos"
    if way == "joined":
        isos.mkdir(parents=True)
        (isos / "theirs.iso").write_bytes(b"theirs")
        mv.copy_here("isos", "storage", pool)
    else:
        mv.copy_here("isos", "storage", pool)
        (source / "late.iso").write_bytes(b"late")
        mv.drop_here("isos", "storage", pool, "old")
        assert (isos / "late.iso").read_bytes() == b"late" and not source.exists()
    assert (isos / "d.iso").read_bytes() == b"iso"
    assert not [n for n in os.listdir(isos.parent) if mv.PART in n]


@pytest.mark.parametrize("theirs", ["file", "link", "folder"])
def test_nothing_is_replaced_on_any_file_system(tmp_path, filesystem, theirs):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "a.iso").write_bytes(b"mine")
    at = dst / "a.iso"
    if theirs == "file":
        at.write_bytes(b"theirs")
    elif theirs == "link":
        at.symlink_to("nowhere")
    else:
        at.mkdir()
    before = os.lstat(at)
    with _open(src) as a, _open(dst) as b, pytest.raises(FileExistsError):
        a.give("a.iso", b)
    assert os.path.samestat(before, os.lstat(at)) and os.listdir(dst) == ["a.iso"]
    assert (src / "a.iso").read_bytes() == b"mine"


def test_a_folder_moves_but_never_over_a_full_one_or_a_file(tmp_path, filesystem):
    for name in ("new", "full", "file"):
        (tmp_path / "src" / name).mkdir(parents=True)
        (tmp_path / "src" / name / "x").write_text("mine")
    (tmp_path / "dst" / "full").mkdir(parents=True)
    (tmp_path / "dst" / "full" / "y").write_text("theirs")
    (tmp_path / "dst" / "file").write_text("theirs")
    with _open(tmp_path / "src") as a, _open(tmp_path / "dst") as b:
        a.give("new", b)
        for name in ("full", "file"):
            with pytest.raises(OSError):
                a.give(name, b)
    assert (tmp_path / "dst" / "new" / "x").read_text() == "mine"
    assert os.listdir(tmp_path / "dst" / "full") == ["y"] and (tmp_path / "dst" / "file").read_text() == "theirs"


@pytest.mark.parametrize("swapped", [False, True])
def test_the_name_kept_is_given_back_when_the_move_fails(tmp_path, monkeypatch, swapped):
    src, dst = tmp_path / "src", tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "a.iso").write_bytes(b"mine")
    monkeypatch.setattr(dir_fds, "_rename_noreplace", _cannot(errno.EINVAL))
    monkeypatch.setattr(os, "link", _cannot(errno.EPERM))

    def rename(*_a, **_k):
        if swapped:  # somebody takes the kept name away and puts a file of their own there
            (dst / "b").write_bytes(b"theirs")
            os.replace(dst / "b", dst / "a.iso")
        raise OSError(errno.EIO, "disk")

    monkeypatch.setattr(os, "rename", rename)
    with _open(src) as a, _open(dst) as b, pytest.raises(OSError, match="disk"):
        a.give("a.iso", b)
    assert [p.read_bytes() for p in dst.iterdir()] == ([b"theirs"] if swapped else [])
    assert (src / "a.iso").read_bytes() == b"mine"


def test_another_fault_of_the_disk_is_said_as_it_is(tmp_path, monkeypatch):
    (tmp_path / "a.iso").write_bytes(b"mine")
    (tmp_path / "dst").mkdir()
    monkeypatch.setattr(dir_fds, "_rename_noreplace", _cannot(errno.ENOSPC))
    with _open(tmp_path) as a, _open(tmp_path / "dst") as b, pytest.raises(OSError) as e:
        a.give("a.iso", b)
    assert e.value.errno == errno.ENOSPC and os.listdir(tmp_path / "dst") == []


def test_the_kernels_own_rename_never_replaces(tmp_path):
    """The real call, where there is one (Linux); elsewhere it says that there is none."""
    (tmp_path / "dst").mkdir()
    (tmp_path / "a").write_text("mine")
    (tmp_path / "dst" / "b").write_text("theirs")
    (tmp_path / "b").write_text("mine")
    with _open(tmp_path) as a, _open(tmp_path / "dst") as b:
        try:
            dir_fds._rename_noreplace("a", a.fd, b.fd)
        except OSError as e:
            assert e.errno in dir_fds._NOT_HERE
            return
        with pytest.raises(FileExistsError):
            dir_fds._rename_noreplace("b", a.fd, b.fd)
    assert (tmp_path / "dst" / "a").read_text() == "mine" and (tmp_path / "dst" / "b").read_text() == "theirs"


@pytest.mark.parametrize("case", ["absent", "underneath", "wrong", "query", "mounted", "plain"])
def test_a_dataset_must_be_mounted_before_any_disks_are_put_under_it(tmp_path, monkeypatch, case):
    sub = tmp_path / "vm-1"
    if case != "absent":
        sub.mkdir()
    monkeypatch.setattr(held_places, "mount_of", lambda fd: held_places.Mount("zfs", "tank/vms", "/"))
    with mv.opened(str(tmp_path)) as parent:

        def where(fd):
            if fd == parent.fd:
                return "tank/vms"
            return {"wrong": "tank/other", "mounted": "tank/vms/vm-1"}.get(case, "")

        def query(cmd):
            assert cmd[0:2] == ["zfs", "list"] and cmd[-1] == "tank/vms"
            return int(case == "query"), "tank/vms\n" + ("" if case == "plain" else "tank/vms/vm-1\n"), ""

        monkeypatch.setattr(held_places, "dataset_at", where)
        monkeypatch.setattr(mv, "_ask", query)
        if case in ("mounted", "plain"):
            mv._check_mounts(parent, ["vm-1"])
        else:
            with pytest.raises(mv.MoveRefused, match="source stays"):
                mv._check_mounts(parent, ["vm-1"])


def test_a_move_cannot_fill_a_folder_when_the_dataset_failed_to_mount(box, monkeypatch):  # noqa: F811
    pool = _real(box.pool)
    monkeypatch.setattr(held_places, "mount_of", lambda fd: held_places.Mount("zfs", "tank", "/"))
    monkeypatch.setattr(
        held_places, "dataset_at", lambda fd: "tank" if os.fstat(fd).st_ino == box.pool.stat().st_ino else ""
    )
    monkeypatch.setattr(mv, "_make", lambda up, name: os.mkdir(name, dir_fd=up.fd))
    monkeypatch.setattr(
        mv, "_ask", lambda cmd: (0, "tank\ntank/vms\n" if (box.pool / "vms").exists() else "tank\n", "")
    )
    with pytest.raises(mv.MoveRefused, match="not mounted"):
        mv.copy_here("vms", "vms", pool)
    assert not (box.pool / "vms" / "vm-1" / "disk.qcow2").exists()


@pytest.mark.parametrize("failure", ["unknown", "unmounted"])
def test_a_lost_mount_after_the_copy_keeps_the_original_disk(box, monkeypatch, failure):  # noqa: F811
    pool = _real(box.pool)
    source = mv.pair("vms", "vms", pool)[0]
    disk = os.path.join(source, "vm-1", "disk.qcow2")
    mv.copy_here("vms", "vms", pool)
    fs = "zfs" if failure == "unmounted" else ""
    monkeypatch.setattr(held_places, "mount_of", lambda fd: held_places.Mount(fs, "tank", "/"))
    monkeypatch.setattr(
        held_places, "dataset_at", lambda fd: "tank" if os.fstat(fd).st_ino == box.pool.stat().st_ino else ""
    )
    monkeypatch.setattr(mv, "_ask", lambda cmd: (0, "tank\ntank/vms\n", ""))
    with pytest.raises(mv.MoveRefused, match="source stays"):
        mv.drop_compared("vms", "vms", pool)
    with open(disk, "rb") as kept:
        assert kept.read() == b"QFI\xfbchild"


def test_an_unmounted_machine_does_not_become_the_new_place(box, monkeypatch):  # noqa: F811
    pool = _real(box.pool)
    mv.copy_here("vms", "vms", pool)
    mounts = {box.pool.stat().st_ino: "tank", (box.pool / "vms").stat().st_ino: "tank/vms"}
    monkeypatch.setattr(held_places, "mount_of", lambda fd: held_places.Mount("zfs", "tank", "/"))
    monkeypatch.setattr(held_places, "dataset_at", lambda fd: mounts.get(os.fstat(fd).st_ino, ""))
    monkeypatch.setattr(mv, "_ask", lambda cmd: (0, "tank\ntank/vms\ntank/vms/vm-1\n", ""))
    with pytest.raises(mv.MoveRefused, match="vm-1 is not mounted"):
        mv.place_here(pool)
    assert (box.vm / "disk.qcow2").read_bytes() == b"QFI\xfbchild"
    mounts[(box.pool / "vms" / "vm-1").stat().st_ino] = "tank/vms/vm-1"
    assert mv.place_here(pool) == f"{pool}/vms"
