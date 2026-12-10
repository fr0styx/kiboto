"""sysmove.drop in the host door (OS10-DOOR-11): the source on the system disk is deleted only once
its copy on the pool is marked finished and compared with it file by file, never on a folder made
there by hand, a missing mark or a copy reached through a link."""

import json
import os
import shutil

import pytest

from backend.services import host_door
from backend.services import system_disk_move as mv
from tests.test_dec5b_move import _real, box  # noqa: F401 (the fixture)

DROP = host_door.OPERATIONS["sysmove.drop"].run


def _copy(box, mark):  # noqa: F811
    dst = box.pool / "appdata" / "jellyfin"
    dst.mkdir(parents=True)
    (dst / "config.xml").write_text("<x/>")
    shutil.copystat(box.app / "config.xml", dst / "config.xml")  # a real copy keeps the times
    if mark is not None:
        (box.pool / "appdata" / ("jellyfin" + mv.MARK)).write_text(json.dumps(mark))
    return dst


def test_a_folder_made_by_hand_with_no_mark_does_not_delete_the_source(box):  # noqa: F811
    _copy(box, None)
    with pytest.raises(mv.MoveRefused, match="not marked finished"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").read_text() == "<x/>"


def test_a_copy_that_differs_does_not_delete_the_source(box):  # noqa: F811
    dst = _copy(box, {"done": True, "changed": []})
    (dst / "config.xml").write_text("<other/>")
    with pytest.raises(mv.MoveRefused, match="differs"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    os.remove(dst / "config.xml")
    with pytest.raises(mv.MoveRefused, match="missing"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").exists()


def test_a_copy_that_is_a_link_to_the_source_is_refused(box):  # noqa: F811
    (box.pool / "appdata").mkdir()
    os.symlink(box.app, box.pool / "appdata" / "jellyfin")
    (box.pool / "appdata" / ("jellyfin" + mv.MARK)).write_text(json.dumps({"done": True}))
    with pytest.raises(mv.MoveRefused, match="of its own"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").exists()


def test_a_whole_marked_copy_lets_the_source_go(box):  # noqa: F811
    _copy(box, {"done": True, "changed": []})
    assert DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old") is True
    assert not box.app.exists() and (box.pool / "appdata" / "jellyfin" / "config.xml").exists()


def test_a_rollback_goes_straight_to_the_move_code(box, monkeypatch):  # noqa: F811
    seen = []
    monkeypatch.setattr(mv, "drop_here", lambda **kw: seen.append(kw) or False)
    assert DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="new") is False
    assert seen == [{"kind": "app", "name": "jellyfin", "pool": _real(box.pool), "which": "new"}]
