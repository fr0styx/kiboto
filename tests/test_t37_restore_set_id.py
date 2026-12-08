"""T37-A: restoring a folder with set-group-id folders, or a file Kiboto can't read, never ends in a 500."""

import os
import stat
import time

import pytest

from backend import owned
from backend.services import file_versions as fv


def _no_set_id_allowed(monkeypatch):
    """From here on the process runs as with RestrictSUIDSGID: chmod with a set-id bit is refused."""
    real_chmod = os.chmod

    def chmod(path, mode, *a, **kw):
        if mode & (stat.S_ISUID | stat.S_ISGID):
            raise PermissionError(1, "Operation not permitted", path)
        return real_chmod(path, mode, *a, **kw)

    monkeypatch.setattr(fv.os, "chmod", chmod)


def _snapshot(tmp_path):
    src = tmp_path / "snap" / "Project"
    (src / "drafts").mkdir(parents=True)
    (src / "drafts" / "a.txt").write_text("a")
    (src / "b.txt").write_text("b")
    os.symlink("b.txt", src / "link")
    os.chmod(src / "drafts", 0o2775)
    return src


def test_a_folder_with_set_group_id_folders_comes_back(tmp_path, monkeypatch):
    src = _snapshot(tmp_path)
    _no_set_id_allowed(monkeypatch)
    # the web process without root and without the door (as a run as root, like_source would give
    # the set-group-id back: the next test covers that)
    monkeypatch.setattr(owned, "_me", lambda: 1000)
    monkeypatch.setattr(owned, "_through_door", lambda: False)
    live = tmp_path / "share" / "Project"
    live.mkdir(parents=True)
    dest = fv._restore_folder(str(live), {"path": str(src), "created": time.time()}, False, None)
    assert (tmp_path / "share" / os.path.basename(dest) / "drafts" / "a.txt").read_text() == "a"
    assert os.readlink(os.path.join(dest, "link")) == "b.txt"
    assert not os.stat(os.path.join(dest, "drafts")).st_mode & stat.S_ISGID  # not given back without root


def test_like_source_gives_a_folder_its_set_group_id_back(tmp_path, monkeypatch):
    src = _snapshot(tmp_path)
    dst = tmp_path / "copy"
    fv._copy_tree(str(src), str(dst))
    monkeypatch.setattr(owned, "_through_door", lambda: False)
    monkeypatch.setattr(owned, "_me", lambda: 0)
    monkeypatch.setattr(owned, "_give", lambda *a, **kw: None)
    owned.like_source(str(src), str(dst))
    assert os.stat(dst / "drafts").st_mode & stat.S_ISGID


def test_a_file_kiboto_cannot_read_is_said_not_a_500(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root reads everything")
    src = _snapshot(tmp_path)
    os.chmod(src / "b.txt", 0)
    live = tmp_path / "share" / "Project"
    live.mkdir(parents=True)
    try:
        with pytest.raises(PermissionError, match="b.txt can't be read by Kiboto"):
            fv._restore_folder(str(live), {"path": str(src), "created": time.time()}, False, None)
        assert sorted(os.listdir(tmp_path / "share")) == ["Project"]  # nothing half-made left
    finally:
        os.chmod(src / "b.txt", 0o644)
