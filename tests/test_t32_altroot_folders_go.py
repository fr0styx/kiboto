"""A read-only look at a ZFS pool from elsewhere (altroot) makes a folder on the system disk for each
of its file systems (<pool folder>/tank32, <pool folder>/var/lib/x). Allow changes and erase left
them, and the erase could not remove the pool's folder (VM trial 32)."""

import os

from backend.hardware.pal import generic_linux as gl


def test_the_named_mount_folders_and_their_empty_parents_go(tmp_path):
    own = tmp_path / "dt32x"
    (own / "tank32").mkdir(parents=True)
    (own / "var" / "lib" / "dt32x").mkdir(parents=True)
    (own / "keep").mkdir()
    (own / "keep" / "file").write_text("x")
    assert gl.drop_empty_folders(str(own), ["/tank32", "/var/lib/dt32x"]) == 4
    assert sorted(os.listdir(own)) == ["keep"]
    assert own.is_dir()


def test_a_folder_with_something_in_it_stays(tmp_path):
    own = tmp_path / "dt32x"
    (own / "var" / "lib" / "dt32x").mkdir(parents=True)
    (own / "var" / "lib" / "other").write_text("x")
    assert gl.drop_empty_folders(str(own), ["/var/lib/dt32x"]) == 1
    assert (own / "var" / "lib" / "other").exists()


def test_nothing_outside_the_pool_folder_is_touched(tmp_path):
    own = tmp_path / "dt32x"
    own.mkdir()
    (tmp_path / "beside").mkdir()
    assert gl.drop_empty_folders(str(own), ["/../beside", "/"]) == 0
    assert (tmp_path / "beside").is_dir() and own.is_dir()


def test_after_an_erase_every_empty_folder_under_it_goes_but_not_links_or_files(tmp_path):
    mp = tmp_path / "dt32x"
    (mp / "tank32").mkdir(parents=True)
    (mp / "var" / "lib" / "dt32x").mkdir(parents=True)
    (tmp_path / "elsewhere").mkdir()
    os.symlink(tmp_path / "elsewhere", mp / "link")
    (mp / "note").write_text("x")
    assert gl.drop_empty_folders(str(mp)) == 4
    assert sorted(os.listdir(mp)) == ["link", "note"]
    assert (tmp_path / "elsewhere").is_dir()
