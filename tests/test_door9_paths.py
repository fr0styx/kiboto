"""The host door acts on the path it checked (ADR 0006): files.hand_back and files.like_source refuse
a `..`, act on the resolved path only, and only on a file Kiboto made that is still the one looked
at; a pool's top folder is let in only when the operation that mounted it went well, as the kernel
lists it, never from the web process's pool list."""

import os
import types

import pytest

from backend import config, door_places, owned
from backend.services import host_door, web_user


@pytest.fixture
def store(tmp_path, monkeypatch):
    root = tmp_path / "storage"
    (root / "a").mkdir(parents=True)
    (root / "b").mkdir()
    (tmp_path / "outside").mkdir()
    monkeypatch.setattr(config, "POOL_PATH", str(root))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [])
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    ids = {"kiboto": (990, 990), "nobody": (65534, 65534)}
    monkeypatch.setattr(
        host_door.pwd,
        "getpwnam",
        lambda n: (
            types.SimpleNamespace(pw_uid=ids[n][0], pw_gid=ids[n][1])
            if n in ids
            else (_ for _ in ()).throw(KeyError(n))
        ),
    )
    return root


def _op(name, **args):
    return host_door.handle({"op": f"files.{name}", "args": args}, 0)


def test_a_dotdot_is_refused_and_the_resolved_path_is_used(store, tmp_path, monkeypatch):
    handed = []
    monkeypatch.setattr(owned, "_hand", lambda path, uid, gid, expect=None: handed.append((path, expect)))
    (store / "b" / "f.txt").write_text("x")
    (store / "a" / "lnk").symlink_to(store / "b")
    (store / "a" / "out").symlink_to(tmp_path / "outside")
    (tmp_path / "outside" / "f.txt").write_text("x")
    # a link followed by `..`: its real path is inside, the lexical one is not
    deep = str(store / "a" / "lnk" / ".." / ".." / ".." / "outside" / "f.txt")
    for args in (
        {"path": deep, "uid": 20001, "gid": 100},
        {"path": str(store / "a" / ".." / "b" / "f.txt"), "uid": 20001, "gid": 100},
        {"path": str(store / "a" / "out" / "f.txt"), "uid": 20001, "gid": 100},  # a link leading out
        {"path": str(store) + "/", "uid": 20001, "gid": 100},
    ):
        assert _op("hand_back", **args)["ok"] is False, args
    assert _op("like_source", src=str(store / "b" / "f.txt"), dst=deep)["ok"] is False
    assert _op("like_source", src=deep, dst=str(store / "b" / "f.txt"))["ok"] is False
    assert handed == []
    # through a link that stays inside: the door acts on where it leads, with what it saw there
    assert _op("hand_back", path=str(store / "a" / "lnk" / "f.txt"), uid=20001, gid=100)["ok"]
    path, seen = handed[0]
    assert path == os.path.join(os.path.realpath(str(store / "b")), "f.txt")
    assert (seen.st_dev, seen.st_ino) == (os.lstat(path).st_dev, os.lstat(path).st_ino)


def test_only_a_file_kiboto_made_is_handed_on(store, monkeypatch):
    handed, copied = [], []
    monkeypatch.setattr(owned, "_hand", lambda path, uid, gid, expect=None: handed.append(path))
    monkeypatch.setattr(owned, "like_source", lambda src, dst, expect=None: copied.append((src, dst, expect)))
    f = store / "a" / "f.txt"
    f.write_text("x")
    monkeypatch.setattr(owned, "_ours", lambda: {12345})  # someone else's file
    assert _op("hand_back", path=str(f), uid=20001, gid=100)["ok"] is False
    assert _op("like_source", src=str(f), dst=str(f))["ok"] is False
    assert _op("hand_back", path=str(store / "a" / "missing"), uid=20001, gid=100)["ok"] is False
    monkeypatch.setattr(owned, "_ours", lambda: {os.geteuid()})
    assert _op("hand_back", path=str(f), uid=20001, gid=100)["ok"]
    g = store / "b" / "g.txt"
    g.write_text("y")
    assert _op("like_source", src=str(f), dst=str(g))["ok"]
    assert handed == [os.path.realpath(str(f))]
    src, dst, expect = copied[0]
    assert (src, dst) == (os.path.realpath(str(f)), os.path.realpath(str(g)))
    assert expect.st_ino == os.lstat(str(g)).st_ino


def test_like_source_changes_nothing_put_in_the_copys_place(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "dst"
    (src / "in").mkdir(parents=True)
    (src / "in" / "f").write_text("x")
    (dst / "in").mkdir(parents=True)
    (dst / "in" / "f").write_text("x")
    given, modes = [], []
    monkeypatch.setattr(owned, "_me", lambda: 0)
    monkeypatch.setattr(owned, "_through_door", lambda: False)
    monkeypatch.setattr(owned, "_give", lambda path, uid, gid, expect=None: given.append((path, expect)))
    monkeypatch.setattr(owned, "_mode", lambda path, mode, expect=None: modes.append((path, expect)))
    other = os.lstat(str(src))  # not the copy's own
    owned.like_source(str(src), str(dst), expect=other)
    assert given == [] and modes == []
    seen = os.lstat(str(dst))
    owned.like_source(str(src), str(dst), expect=seen)
    assert given[0] == (str(dst), seen) and modes[0] == (str(dst), seen)
    assert {os.path.normpath(p) for p, _ in given} == {str(dst), str(dst / "in"), str(dst / "in" / "f")}
    owned.like_source(str(src), str(tmp_path / "not-there"))  # nothing to hand: nothing done
    assert len(given) == 3


def test_a_pool_is_let_in_only_after_its_operation_went_well(monkeypatch):
    let_in, filled = [], []
    monkeypatch.setattr(web_user, "let_into_pools", lambda roots=None, *a, **k: let_in.append(roots) or 1)
    monkeypatch.setattr(door_places, "fill_from_pool", lambda top: filled.append(top) or {})
    mounts = []
    monkeypatch.setattr(door_places, "live_pools", lambda: mounts.pop(0))

    # a failed import answers "error": no folder is let in, whatever the pool list says
    mounts[:] = [["/mnt/storage/old"], ["/mnt/storage/old", "/mnt/storage/new"]]
    assert host_door._let_in_after(lambda **kw: {"status": "error"})() == {"status": "error"}
    assert let_in == [] and filled == []

    def boom(**kw):
        raise RuntimeError("mount failed")

    mounts[:] = [["/mnt/storage/old"], ["/mnt/storage/old"]]
    with pytest.raises(RuntimeError):
        host_door._let_in_after(boom)()
    assert let_in == []

    mounts[:] = [["/mnt/storage/old"], ["/mnt/storage/old"]]  # nothing new came up
    assert host_door._let_in_after(lambda **kw: {"status": "imported"})() == {"status": "imported"}
    assert let_in == []

    mounts[:] = [["/mnt/storage/old"], ["/mnt/storage/new", "/mnt/storage/old"]]
    assert host_door._let_in_after(lambda **kw: {"status": "provisioned"})()
    assert let_in == [["/mnt/storage/new"]] and filled == ["/mnt/storage/new"]  # only the pool just made


def test_the_boot_and_hand_over_steps_take_pools_from_the_kernel(tmp_path, monkeypatch):
    from backend.hardware.pal import pool_registry

    root = os.path.realpath(str(tmp_path / "storage"))
    monkeypatch.setattr(config, "POOL_PATH", root)
    monkeypatch.setattr(pool_registry, "load", lambda: [{"mountpoint": "/etc"}, {"mountpoint": str(tmp_path)}])
    info = tmp_path / "mountinfo"
    info.write_text(f"30 1 0:40 / {root}/tank rw - zfs tank rw\n36 1 8:49 / /etc rw - ext4 /dev/sdd1 rw\n")
    live = door_places.live_pools
    monkeypatch.setattr(door_places, "live_pools", lambda: live(str(info)))  # this test's mounts, not the machine's
    assert web_user._pool_roots() == [f"{root}/tank"]
