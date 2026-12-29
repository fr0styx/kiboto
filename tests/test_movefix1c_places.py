"""A move off the system disk that fails or is rolled back removes what it made on the pool and nothing
else: a dataset or subvolume that was there stays, with its snapshots; a copy that holds something the
source has not stays and is told of; what an earlier cut left is taken up again."""

import itertools
import os
import shutil
import stat

import pytest

from backend.hardware.pal import held_places
from backend.services import held_tree, move_made
from backend.services import system_disk_move as mv
from tests.test_dec5b_move import _cp, _open, _real, box  # noqa: F401 (the fixture)
from tests.test_movefix1_held_move import held_paths  # noqa: F401 (the fixture)


class Storage:
    """Pretend subvolumes and datasets: folders known by their number, each with an id and snapshots."""

    def __init__(self, kind, pool):
        self.kind, self.pool, self.tops, self.ran, self.next = kind, pool, {}, [], itertools.count(700)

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
        assert cmd[:2] == ["zfs", "destroy"] and len(cmd) == 3, cmd  # never -r
        if cmd[2].endswith("@%"):
            self.named(cmd[2][:-2])["snaps"] = 0
            return 0, "", ""
        top = self.named(cmd[2])
        under = [t for t in self.tops.values() if t["name"].startswith(cmd[2] + "/")]
        if top["snaps"] or under:
            return 1, "", "filesystem has children"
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
    real, put = os.rename, []

    def rename(old, new, **kw):
        if str(old).endswith(".iso"):
            put.append(old)
            if len(put) == 2:
                raise OSError("cut")
        return real(old, new, **kw)

    with monkeypatch.context() as m:
        m.setattr(os, "rename", rename)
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
        held_places.destroy(run, "tank/vms")
    assert [c[1] for c in ran] == ["destroy", "list"]  # not even its snapshots


def test_a_record_that_says_nothing_usable_is_none(tmp_path, monkeypatch):
    monkeypatch.setattr(move_made, "PATH", str(tmp_path / "made.json"))
    move_made.keep("/p/vms", None)
    assert not os.path.exists(move_made.PATH)
    for text in ("[]", "{", '{"/p/vms": 3}'):
        (tmp_path / "made.json").write_text(text)
        assert move_made.of("/p/vms") == move_made.Made()
