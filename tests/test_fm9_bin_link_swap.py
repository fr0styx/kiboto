"""OS9-FILESMEDIA-6: emptying a Recycle Bin works on folder handles; a link swapped in after the
check sends nothing elsewhere."""

import os

import pytest

from backend.services import recycle_bin


def _bin(tmp_path):
    b = tmp_path / "share" / ".RecycleBin"
    (b / "files" / "Documents" / "deep").mkdir(parents=True)
    (b / "files" / "Documents" / "deep" / "a.txt").write_text("binned")
    (b / "files" / "note.txt").write_text("binned")
    (b / "info").mkdir()
    (b / "info" / "note.txt.trashinfo").write_text("[Trash Info]\n")
    victim = tmp_path / "homes" / "dad"
    (victim / "Documents").mkdir(parents=True)
    (victim / "Documents" / "taxes.pdf").write_text("keep me")
    return b, victim


def test_items_go_by_name_inside_their_own_folder(tmp_path):
    b, _victim = _bin(tmp_path)
    for item in recycle_bin.items(str(b)):
        recycle_bin._remove(str(b), item)
    assert os.listdir(b / "files") == []
    assert os.listdir(b / "info") == []


def test_files_swapped_for_a_link_after_the_scan_touches_nothing_outside(tmp_path):
    b, victim = _bin(tmp_path)
    held = recycle_bin.items(str(b))
    os.rename(b / "files", b / "old")
    os.symlink(victim, b / "files")  # the swap, during the slow size walk
    for item in held:
        with pytest.raises(OSError):
            recycle_bin._remove(str(b), item)
    assert (victim / "Documents" / "taxes.pdf").read_text() == "keep me"


def test_files_swapped_for_another_real_folder_is_refused(tmp_path):
    b, _victim = _bin(tmp_path)
    held = recycle_bin.items(str(b))
    os.rename(b / "files", b / "old")
    (b / "files" / "Documents").mkdir(parents=True)
    with pytest.raises(OSError):
        recycle_bin._remove(str(b), next(i for i in held if i["name"] == "Documents"))
    assert (b / "files" / "Documents").is_dir()


def test_a_link_inside_an_item_is_removed_not_followed(tmp_path):
    b, victim = _bin(tmp_path)
    os.symlink(victim, b / "files" / "Documents" / "deep" / "to-dad")
    for item in recycle_bin.items(str(b)):
        recycle_bin._remove(str(b), item)
    assert (victim / "Documents" / "taxes.pdf").exists()
    assert not (b / "files" / "Documents").exists()


def test_clear_notes_leaves_a_linked_info_folder_alone(tmp_path):
    b, victim = _bin(tmp_path)
    recycle_bin.clear_notes(str(b))
    assert os.listdir(b / "info") == []
    os.rmdir(b / "info")
    os.symlink(victim / "Documents", b / "info")
    recycle_bin.clear_notes(str(b))
    assert (victim / "Documents" / "taxes.pdf").exists()
    assert recycle_bin.items(str(b)) == []  # a bin whose info folder is a link is not read at all


def test_a_top_level_item_and_a_missing_info_folder(tmp_path):
    b = tmp_path / "s" / ".RecycleBin"
    b.mkdir(parents=True)
    (b / "1700000000_old.txt").write_text("x")
    recycle_bin.clear_notes(str(b))  # no info folder: nothing to do
    for item in recycle_bin.items(str(b)):
        recycle_bin._remove(str(b), item)
    assert os.listdir(b) == []
