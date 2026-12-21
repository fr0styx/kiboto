"""Copying a shared folder into its encrypted folder (fconv-1, folder_copy): rights, times, links and
extended attributes kept, links never followed, a stop that goes on later without copying twice,
what left the old folder taken out of the copy, and the check that compares them."""

import os
import stat

import pytest

from backend.services import folder_copy


def tree(root):
    """A small shared folder: files at two depths, a read-only file and folder, a link, a pipe."""
    os.makedirs(root / "Photos" / "2026")
    (root / "notes.txt").write_text("hello")
    (root / "Photos" / "2026" / "a.jpg").write_bytes(b"\xff" * 5000)
    (root / "Photos" / "b.jpg").write_bytes(b"\x01" * 300)
    (root / "readonly.txt").write_text("keep")
    os.chmod(root / "readonly.txt", 0o444)
    os.makedirs(root / "Locked")
    (root / "Locked" / "inside.txt").write_text("x")
    os.chmod(root / "Locked", 0o555)
    os.symlink("notes.txt", root / "link")
    os.mkfifo(root / "pipe")
    os.utime(root / "notes.txt", ns=(1_600_000_000_000_000_000, 1_600_000_000_123_456_789))
    return root


@pytest.fixture
def pair(tmp_path):
    src = tree(tmp_path / "src")
    dst = tmp_path / "dst"
    dst.mkdir()
    yield src, dst
    for root in (src, dst):  # read-only folders, so the test's folder can be cleaned up
        for at, dirs, _files in os.walk(root):
            for d in dirs:
                os.chmod(os.path.join(at, d), 0o755)


def test_measure_counts_files_folders_links_and_others(pair):
    src, _dst = pair
    t = folder_copy.measure(str(src))
    assert (t.files, t.dirs, t.links, t.other) == (5, 3, 1, 1)
    assert t.bytes == 5 + 5000 + 300 + 4 + 1
    with pytest.raises(folder_copy.Stopped):
        folder_copy.measure(str(src), stop=lambda: True)


def test_a_copy_keeps_rights_times_and_links_and_leaves_pipes_out(pair):
    src, dst = pair
    t = folder_copy.copy_tree(str(src), str(dst))
    assert t.problems_n == 0 and (t.files, t.dirs, t.links, t.other) == (5, 3, 1, 1)
    assert (dst / "Photos" / "2026" / "a.jpg").read_bytes() == b"\xff" * 5000
    assert stat.S_IMODE(os.stat(dst / "readonly.txt").st_mode) == 0o444
    assert stat.S_IMODE(os.stat(dst / "Locked").st_mode) == 0o555
    assert os.readlink(dst / "link") == "notes.txt" and os.path.islink(dst / "link")
    assert not os.path.lexists(dst / "pipe")
    assert os.stat(dst / "notes.txt").st_mtime_ns == 1_600_000_000_123_456_789
    assert folder_copy.verify(str(src), str(dst)).problems_n == 0
    assert set(t.as_dict()) >= {"files", "bytes", "problems", "problems_n"}


def test_set_id_bits_are_not_copied(tmp_path):
    src, dst = tmp_path / "s", tmp_path / "d"
    src.mkdir()
    dst.mkdir()
    (src / "tool").write_text("#!/bin/sh\n")
    os.chmod(src / "tool", 0o4755)
    if not stat.S_IMODE(os.stat(src / "tool").st_mode) & stat.S_ISUID:
        pytest.skip("this file system drops set-id bits")
    folder_copy.copy_tree(str(src), str(dst))
    assert stat.S_IMODE(os.stat(dst / "tool").st_mode) == 0o755


def test_it_goes_on_later_without_copying_again_and_takes_out_what_left(pair, monkeypatch):
    src, dst = pair
    folder_copy.copy_tree(str(src), str(dst))
    poured = []
    real = folder_copy._pour
    monkeypatch.setattr(folder_copy, "_pour", lambda *a: poured.append(1) or real(*a))
    (src / "new.txt").write_text("new")
    os.remove(src / "Photos" / "b.jpg")
    (dst / "only-in-copy").mkdir()
    t = folder_copy.copy_tree(str(src), str(dst))
    assert len(poured) == 1  # only the new file
    assert not os.path.lexists(dst / "Photos" / "b.jpg") and not os.path.lexists(dst / "only-in-copy")
    assert t.done_bytes == t.bytes
    assert folder_copy.verify(str(src), str(dst)).problems_n == 0


def test_a_half_copied_file_is_copied_again(pair):
    src, dst = pair
    folder_copy.copy_tree(str(src), str(dst))
    os.chmod(dst / "Photos", 0o755)
    with open(dst / "Photos" / "b.jpg", "wb") as f:
        f.write(b"\x01" * 10)  # cut off: another size and time
    assert folder_copy.verify(str(src), str(dst)).problems_n >= 1
    folder_copy.copy_tree(str(src), str(dst))
    assert (dst / "Photos" / "b.jpg").read_bytes() == b"\x01" * 300


def test_a_stop_stops_the_copy_where_it_is(pair):
    src, dst = pair
    calls = []

    def stop():
        calls.append(1)
        return len(calls) > 2

    with pytest.raises(folder_copy.Stopped):
        folder_copy.copy_tree(str(src), str(dst), stop=stop)
    with pytest.raises(folder_copy.Stopped):
        folder_copy.verify(str(src), str(dst), stop=lambda: True)


def test_a_long_file_stops_between_its_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(folder_copy, "CHUNK", 1)
    src, dst = tmp_path / "s", tmp_path / "d"
    src.mkdir()
    dst.mkdir()
    (src / "big").write_bytes(b"x" * 200)
    asked = []
    with pytest.raises(folder_copy.Stopped):
        folder_copy.copy_tree(str(src), str(dst), stop=lambda: asked.append(1) or len(asked) > 1)


def test_a_folder_swapped_for_a_link_is_never_followed(pair, tmp_path):
    src, dst = pair
    secret = tmp_path / "elsewhere"
    secret.mkdir()
    (secret / "private.txt").write_text("not for the shared folder")
    os.symlink(secret, src / "sneaky")  # a link to a folder: copied as a link, never into
    t = folder_copy.copy_tree(str(src), str(dst))
    assert os.path.islink(dst / "sneaky") and os.readlink(dst / "sneaky") == str(secret)
    assert t.files == 5  # private.txt was never read
    copied = [os.path.join(at, f) for at, _d, files in os.walk(dst) for f in files]
    assert not any(p.endswith("private.txt") for p in copied)


def test_unreadable_files_are_named_and_the_check_fails(pair):
    src, dst = pair
    if os.geteuid() == 0:
        pytest.skip("root reads every file")
    (src / "private.txt").write_text("mine")
    os.chmod(src / "private.txt", 0)
    try:
        t = folder_copy.copy_tree(str(src), str(dst))
        assert t.problems_n == 1 and t.problems[0].startswith("private.txt")
        check = folder_copy.verify(str(src), str(dst))
        assert any("private.txt: missing" in p for p in check.problems)
    finally:
        os.chmod(src / "private.txt", 0o600)


def test_the_check_tells_differences_apart(pair):
    src, dst = pair
    folder_copy.copy_tree(str(src), str(dst))
    os.chmod(dst / "notes.txt", 0o600)
    (dst / "Photos" / "2026" / "a.jpg").chmod(0o644)
    with open(dst / "Photos" / "2026" / "a.jpg", "r+b") as f:
        f.write(b"\x00")  # the same size: only its contents differ
    st = os.stat(src / "Photos" / "2026" / "a.jpg")
    os.utime(dst / "Photos" / "2026" / "a.jpg", ns=(st.st_atime_ns, st.st_mtime_ns))
    os.remove(dst / "link")
    os.mkdir(dst / "link")
    (dst / "extra").write_text("x")
    problems = " ".join(folder_copy.verify(str(src), str(dst)).problems)
    for said in ("notes.txt: different rights", "a.jpg: different contents", "link: a different kind", "extra: only"):
        assert said in problems


def test_many_problems_are_counted_and_only_some_named(tmp_path):
    t = folder_copy.Tally()
    for i in range(folder_copy.SHOWN + 5):
        t.problem(f"f{i}", "x")
    assert t.problems_n == folder_copy.SHOWN + 5 and len(t.problems) == folder_copy.SHOWN


def test_too_deep_folders_are_named(tmp_path, monkeypatch):
    monkeypatch.setattr(folder_copy, "MAX_DEPTH", 1)
    src, dst = tmp_path / "s", tmp_path / "d"
    (src / "a" / "b").mkdir(parents=True)
    dst.mkdir()
    assert any("too deep" in p for p in folder_copy.measure(str(src)).problems)
    assert any("too deep" in p for p in folder_copy.copy_tree(str(src), str(dst)).problems)


def test_a_pools_own_snapshot_folders_are_not_copied(tmp_path):
    src, dst = tmp_path / "s", tmp_path / "d"
    (src / ".zfs" / "snapshot").mkdir(parents=True)
    (src / "Docs" / ".snapshots").mkdir(parents=True)
    dst.mkdir()
    folder_copy.copy_tree(str(src), str(dst))
    assert not (dst / ".zfs").exists() and (dst / "Docs" / ".snapshots").is_dir()


def test_owners_that_differ_are_named(pair, monkeypatch):
    src, dst = pair
    folder_copy.copy_tree(str(src), str(dst))
    assert folder_copy.owners_differ(str(src), str(dst)) == []
    real = os.lstat

    def other_owner(path, *a, **kw):
        # the old folder's file has a person's owner (root-owned entries are not compared, and CI runs
        # as root), the copy's another one
        st = real(path, *a, **kw)
        if str(path).endswith("notes.txt"):
            who = 4242 if str(path).startswith(str(dst)) else 1000
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, who, who, *st[6:10]))
        return st

    monkeypatch.setattr(folder_copy.os, "lstat", other_owner)
    assert folder_copy.owners_differ(str(src), str(dst)) == ["notes.txt"]
