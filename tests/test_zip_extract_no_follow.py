"""S6: zip entries are written without following links made in the destination after the check."""

import os
import zipfile

import pytest

from backend.services.fs_transfer import extract_member


def _zip(path, entries):
    with zipfile.ZipFile(path, "w") as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return zipfile.ZipFile(path)


def test_files_and_folders_land_inside(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    zf = _zip(tmp_path / "a.zip", [("docs/", b""), ("docs/a.txt", b"hello"), ("b.txt", b"x")])
    for info in zf.infolist():
        extract_member(zf, info, str(dest))
    assert (dest / "docs" / "a.txt").read_bytes() == b"hello"
    assert (dest / "b.txt").read_bytes() == b"x"


def test_a_link_in_the_destination_is_not_followed(tmp_path):
    dest, outside = tmp_path / "dest", tmp_path / "outside"
    dest.mkdir()
    outside.mkdir()
    os.symlink(outside, dest / "docs")  # made after the check, over the share
    os.symlink(outside / "target.txt", dest / "f.txt")
    zf = _zip(tmp_path / "a.zip", [("docs/a.txt", b"evil"), ("f.txt", b"evil")])
    for info in zf.infolist():
        with pytest.raises(OSError):
            extract_member(zf, info, str(dest))
    assert list(outside.iterdir()) == []


def test_paths_that_leave_are_refused(tmp_path):
    dest = tmp_path / "dest"
    dest.mkdir()
    zf = _zip(tmp_path / "a.zip", [("../x.txt", b"x")])
    with pytest.raises(ValueError):
        extract_member(zf, zf.infolist()[0], str(dest))
