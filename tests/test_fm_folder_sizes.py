"""FM-1: folder sizes for the rows in view. Known sizes come at once, the rest are counted in the
background ("pending"), a folder on a sleeping disk is "asleep" and never counted, a huge one
says "too_big", and a folder the person may not open is "denied"."""

from unittest.mock import patch

import pytest

from backend.api.files import details
from backend.auth import AuthenticatedPrincipal


class _Inline:
    """Runs the background count at once, so a test needs no waiting."""

    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    details._FOLDER_SIZE_CACHE.clear()
    details._TOO_BIG.clear()
    details._SIZE_PENDING.clear()
    monkeypatch.setattr(details, "_SIZE_POOL", _Inline())
    yield
    details._FOLDER_SIZE_CACHE.clear()
    details._TOO_BIG.clear()
    details._SIZE_PENDING.clear()


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "share"
    (root / "photos" / "2025").mkdir(parents=True)
    (root / "photos" / "a.jpg").write_bytes(b"a" * 100)
    (root / "photos" / "2025" / "b.jpg").write_bytes(b"b" * 50)
    (root / "empty").mkdir()
    return root


def _sizes(client, headers, root, paths, asleep=False):
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]),
        patch("backend.services.rag_standby.is_backing_disk_in_standby", lambda *a, **k: asleep),
    ):
        res = client.post("/api/fs/folder-sizes", json={"paths": paths}, headers=headers)
    assert res.status_code == 200, res.text
    return res.json()["sizes"]


def test_pending_then_counted(client, auth_headers, tree):
    paths = [str(tree / "photos"), str(tree / "empty")]
    first = _sizes(client, auth_headers, tree, paths)
    assert first[paths[0]] == {"bytes": None, "items": None, "state": "pending"}
    again = _sizes(client, auth_headers, tree, paths)
    assert again[paths[0]] == {"bytes": 150, "items": 3, "state": "ok"}  # two files and a folder
    assert again[paths[1]] == {"bytes": 0, "items": 0, "state": "ok"}


def test_a_sleeping_disk_is_never_counted(client, auth_headers, tree):
    def no_walk(_target):
        raise AssertionError("a sleeping disk was walked")

    with patch.object(details, "_walk_size", no_walk):
        got = _sizes(client, auth_headers, tree, [str(tree / "photos")], asleep=True)
    assert got[str(tree / "photos")]["state"] == "asleep"


def test_a_disk_that_falls_asleep_while_waiting_is_not_counted(tree):
    with patch.object(details, "_standby", lambda _t: True), patch.object(details, "_walk_size", None):
        details._SIZE_PENDING.add(str(tree))
        details._count_in_background(str(tree))
    assert str(tree) not in details._FOLDER_SIZE_CACHE and not details._SIZE_PENDING


def test_a_huge_folder_says_too_big(client, auth_headers, tree):
    with patch.object(details, "FOLDER_SIZE_MAX_ENTRIES", 1):
        _sizes(client, auth_headers, tree, [str(tree / "photos")])
        got = _sizes(client, auth_headers, tree, [str(tree / "photos")])[str(tree / "photos")]
    assert got["state"] == "too_big" and got["bytes"] is not None


def test_outside_or_not_allowed_is_denied(client, auth_headers, tree, tmp_path):
    other = tmp_path / "elsewhere"
    other.mkdir()
    got = _sizes(client, auth_headers, tree, [str(other), str(tree / "photos" / "a.jpg")])
    assert got[str(other)]["state"] == "denied"  # outside the storage folders
    assert got[str(tree / "photos" / "a.jpg")]["state"] == "denied"  # a file is not a folder
    homes = tree / "homes" / "ann"
    homes.mkdir(parents=True)
    bob = AuthenticatedPrincipal(username="bob", role_id="share_user", scopes=["shares:read"], is_admin=False)
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]),
        patch("backend.services.rag_standby.is_backing_disk_in_standby", lambda *a, **k: False),
    ):
        res = details.fs_folder_sizes(details.FolderSizesRequest(paths=[str(homes)]), bob)
    assert res["sizes"][str(homes)]["state"] == "denied"


def test_at_most_200_folders_at_once(client, auth_headers, tree):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]):
        res = client.post("/api/fs/folder-sizes", json={"paths": [str(tree)] * 201}, headers=auth_headers)
    assert res.status_code == 422


def test_a_folder_already_counting_is_queued_once(monkeypatch, tree):
    submitted = []
    monkeypatch.setattr(details, "_SIZE_POOL", type("P", (), {"submit": lambda self, fn, t: submitted.append(t)})())
    details._queue_count(str(tree))
    details._queue_count(str(tree))
    assert submitted == [str(tree)]


def test_remembered_sizes_are_bounded(monkeypatch):
    monkeypatch.setattr(details, "FOLDER_SIZE_CACHE_MAX", 2)
    for name in ("/a", "/b", "/c"):
        details._remember_size(name, (0.0, 0.0, 1, 1, 0))
    assert list(details._FOLDER_SIZE_CACHE) == ["/b", "/c"]
