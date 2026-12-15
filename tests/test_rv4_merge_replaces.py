"""The conflict check names the files a folder merge replaces (UI-6): the same-named files inside, which a merge
overwrites, so the question can list them before anything moves."""

import os

import pytest

from backend.services import fs_transfer
from backend.services.fs_transfer import CollisionPolicy, check_transfer_conflicts, merge_directory_tree


@pytest.fixture(autouse=True)
def _awake(monkeypatch):
    """The disks are awake (on a Mac every temporary folder would count as asleep)."""
    monkeypatch.setattr(fs_transfer, "_disk_asleep", lambda path: False)


@pytest.fixture(autouse=True)
def _in_the_storage(tmp_path, monkeypatch):
    """The folders are in the storage, so what a merge replaces has a Recycle Bin to go to (A11-REL-8)."""
    from backend import config

    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(tmp_path)])


def _tree(root, files):
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def test_folder_clash_names_the_files_a_merge_replaces(tmp_path):
    src = tmp_path / "s" / "photos"
    dst_dir = tmp_path / "d"
    _tree(src, {"a.jpg": "new", "only-new.jpg": "x", "sub/b.jpg": "new", "sub/deeper/c.jpg": "new"})
    _tree(dst_dir / "photos", {"a.jpg": "old", "own.jpg": "mine", "sub/b.jpg": "old", "sub/deeper/other.jpg": "o"})
    (tmp_path / "s" / "note.txt").write_text("n")
    (dst_dir / "note.txt").write_text("m")

    res = check_transfer_conflicts([str(src), str(tmp_path / "s" / "note.txt")], str(dst_dir))
    by_name = {c["name"]: c for c in res["conflicts"]}
    assert sorted(by_name["photos"]["replaced"]["files"]) == ["a.jpg", os.path.join("sub", "b.jpg")]
    assert by_name["photos"]["replaced"]["more"] is False
    assert "replaced" not in by_name["note.txt"]  # a file clash is replaced whole; nothing to list

    # what the list says is what the merge does
    merge_directory_tree(str(src), str(dst_dir / "photos"), action="copy", policy=CollisionPolicy.MERGE)
    assert (dst_dir / "photos" / "a.jpg").read_text() == "new"
    assert (dst_dir / "photos" / "sub" / "b.jpg").read_text() == "new"
    assert (dst_dir / "photos" / "own.jpg").read_text() == "mine"


def test_the_list_is_short_and_the_look_stops_early(tmp_path, monkeypatch):
    src = tmp_path / "s"
    dst = tmp_path / "d"
    names = {f"f{i:02}.txt": "x" for i in range(30)}
    _tree(src, names)
    _tree(dst, names)
    monkeypatch.setattr(fs_transfer, "MERGE_LIST_MAX", 5)
    got = fs_transfer.merge_replaces(str(src), str(dst))
    assert got == {"files": [f"f{i:02}.txt" for i in range(5)], "more": True}

    monkeypatch.setattr(fs_transfer, "MERGE_LOOK_MAX", 3)
    got = fs_transfer.merge_replaces(str(src), str(dst))
    assert got["more"] is True and len(got["files"]) == 3


def test_nothing_is_listed_inside_a_link_or_when_no_name_is_shared(tmp_path):
    src = tmp_path / "s"
    _tree(src, {"a.txt": "x", "inner/b.txt": "y"})
    elsewhere = tmp_path / "elsewhere"
    _tree(elsewhere, {"a.txt": "z"})
    link = tmp_path / "link"
    os.symlink(elsewhere, link)
    # merge_directory_tree keeps a folder beside a link, so nothing inside the link is replaced
    assert fs_transfer.merge_replaces(str(src), str(link)) == {"files": [], "more": False}
    other = tmp_path / "other"
    _tree(other, {"c.txt": "x", "inner/d.txt": "y"})
    assert fs_transfer.merge_replaces(str(src), str(other)) == {"files": [], "more": False}
    assert fs_transfer.merge_replaces(str(tmp_path / "missing"), str(other)) == {"files": [], "more": False}
