"""OS9-FILESMEDIA-12 and -23: file-name search and the Recycle Bin view never look at a sleeping
disk mounted below an awake folder, and a sleeping bin is named only to people who may open its
folder."""

import os
from unittest.mock import patch

import pytest

from backend import places
from backend.api.files import search, trash
from backend.auth import AuthenticatedPrincipal
from backend.services import recycle_bin


@pytest.fixture(autouse=True)
def _empty_search_cache():
    search._SEARCH_CACHE.clear()
    yield
    search._SEARCH_CACHE.clear()


@pytest.fixture
def storage(tmp_path):
    root = tmp_path / "storage"
    (root / "pool1" / "docs").mkdir(parents=True)
    (root / "pool1" / "docs" / "report_a.txt").write_text("x")
    (root / "pool2" / "deep").mkdir(parents=True)
    (root / "pool2" / "deep" / "report_b.txt").write_text("x")
    return root


def test_a_sleeping_pool_below_the_root_is_not_walked(storage):
    pool2 = str(storage / "pool2")
    hits = []

    def index_hits(root, query, recursive, principal):
        hits.append(root)
        return [{"name": "report_b.txt", "path": f"{pool2}/deep/report_b.txt", "is_dir": False}]

    real_scandir = os.scandir

    def scandir(path):
        assert not str(path).startswith(pool2), "the sleeping pool was read"
        return real_scandir(path)

    with (
        patch.object(search, "user_can_access_path", lambda *a, **k: True),
        patch.object(search, "_mount_points", lambda: {str(storage / "pool1"), pool2}),
        patch.object(search, "_asleep", lambda p: p == pool2),
        patch.object(search, "_index_hits", index_hits),
        patch.object(search.os, "scandir", scandir),
    ):
        found, partial = search._search([str(storage)], "report", True, None)
    assert partial == "asleep" and hits == [pool2]
    assert sorted(i["name"] for i in found) == ["report_a.txt", "report_b.txt"]


def test_index_hits_use_the_stored_paths_only(monkeypatch):
    asked = []
    monkeypatch.setattr(search, "indexed_path_checker", lambda p: lambda path: asked.append(path) or False)
    monkeypatch.setattr(search, "user_can_access_path", lambda *a, **k: pytest.fail("a disk was asked"))
    assert search._index_hits("/nowhere", "x", True, None) == []  # no index open: nothing at all


def test_everywhere_leaves_a_root_that_holds_other_roots(storage, monkeypatch):
    inner = storage / "pool1"
    monkeypatch.setattr(search, "ALLOWED_BROWSE_ROOTS", [str(storage), str(inner), str(storage) + "x"])
    assert search._roots(None, "everywhere", None) == [str(inner)]


def test_all_bins_never_looks_at_a_sleeping_disk(tmp_path, monkeypatch):
    awake, sleeping = tmp_path / "awake", tmp_path / "sleeping"
    (awake / "photos" / recycle_bin.BIN).mkdir(parents=True)
    (sleeping / "films").mkdir(parents=True)
    known = str(sleeping / "films" / recycle_bin.BIN)
    homes = tmp_path / "homes"
    monkeypatch.setattr(recycle_bin.config, "ALLOWED_BROWSE_ROOTS", [str(awake), str(sleeping)])
    monkeypatch.setattr(places, "homes_root", lambda: str(homes))
    monkeypatch.setattr(recycle_bin, "asleep", lambda b: str(sleeping) in b or str(homes) in b)
    monkeypatch.setattr(recycle_bin, "_index", lambda: {"bins": {known: {"items": 2}}})
    monkeypatch.setattr(recycle_bin, "home_bins", lambda: pytest.fail("the sleeping homes were read"))
    real_scandir = os.scandir

    def scandir(path):
        assert str(sleeping) not in str(path), "the sleeping disk was read"
        return real_scandir(path)

    monkeypatch.setattr(recycle_bin.os, "scandir", scandir)
    assert recycle_bin.all_bins() == [str(awake / "photos" / recycle_bin.BIN), known]


def test_a_sleeping_bin_is_named_only_to_people_who_may_open_its_folder(monkeypatch):
    monkeypatch.setattr(recycle_bin, "all_bins", lambda: ["/s/homes/dad/.RecycleBin", "/s/family/.RecycleBin"])
    monkeypatch.setattr(recycle_bin, "asleep", lambda b: True)
    monkeypatch.setattr(recycle_bin, "known_items", lambda b: 3)
    monkeypatch.setattr(trash, "indexed_path_checker", lambda p: lambda path: path == "/s/family")
    guest = AuthenticatedPrincipal({"username": "gus", "role_id": "guest", "scopes": ["shares:read"]})
    assert trash._listing(guest)["asleep"] == [{"root_path": "/s/family", "items": 3}]
