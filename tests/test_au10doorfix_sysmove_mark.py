"""Moving something off the system disk lets the source go once its copy is whole, for an app the move
changed nothing in too (DOOR-11 found in a trial: the copy was marked finished only when a Compose
file was rewritten, so the door never let the source go). The door's refusals all stay."""

import json
import os

import pytest

from backend.services import host_door
from backend.services import system_disk_move as mv
from tests.test_dec5b_move import _real, box  # noqa: F401 (the fixture)

DROP = host_door.OPERATIONS["sysmove.drop"].run


def _mark(box, doc):  # noqa: F811
    (box.pool / "appdata" / ("jellyfin" + mv.MARK)).write_text(json.dumps(doc))


def test_an_app_copied_with_no_compose_change_lets_its_source_go(box):  # noqa: F811
    pool = _real(box.pool)
    assert mv.copy_here("app", "jellyfin", pool)["changed"] == []
    assert json.loads((box.pool / "appdata" / ("jellyfin" + mv.MARK)).read_text()) == {
        "done": True,
        "changed": [],
        "seen": {},
    }
    assert DROP(kind="app", name="jellyfin", pool=pool, which="old") is True
    assert not box.app.exists() and (box.pool / "appdata" / "jellyfin" / "config.xml").read_text() == "<x/>"


def test_installer_images_joining_the_pools_are_marked_finished_too(box):  # noqa: F811
    pool = _real(box.pool)
    src, dst = mv.pair("isos", "storage", pool)
    os.makedirs(dst)
    with open(os.path.join(dst, "other.iso"), "wb"):  # images there already: the copy joins them
        pass
    mv.copy_here("isos", "storage", pool)
    with open(mv.mark_of(dst)) as f:
        assert json.load(f)["done"] is True
    assert DROP(kind="isos", name="storage", pool=pool, which="old") is True
    assert not os.path.isdir(src) and sorted(os.listdir(dst)) == ["d.iso", "other.iso"]


def test_no_copy_on_the_pool_keeps_the_source(box):  # noqa: F811
    with pytest.raises(mv.MoveRefused, match="not on the pool"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").exists()


def test_a_copy_marked_unfinished_keeps_the_source(box):  # noqa: F811
    (box.pool / "appdata" / "jellyfin").mkdir(parents=True)
    (box.pool / "appdata" / "jellyfin" / "config.xml").write_text("<x/>")
    _mark(box, {"done": False, "changed": []})
    with pytest.raises(mv.MoveRefused, match="not marked finished"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").exists()


def test_a_copy_that_is_a_link_elsewhere_keeps_the_source(box, tmp_path):  # noqa: F811
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / "config.xml").write_text("<x/>")
    (box.pool / "appdata").mkdir()
    os.symlink(elsewhere, box.pool / "appdata" / "jellyfin")
    _mark(box, {"done": True, "changed": []})
    with pytest.raises(mv.MoveRefused, match="of its own"):
        DROP(kind="app", name="jellyfin", pool=_real(box.pool), which="old")
    assert (box.app / "config.xml").exists() and (elsewhere / "config.xml").exists()
