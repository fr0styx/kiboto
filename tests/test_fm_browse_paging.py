"""FM-1: folder listings for the File Explorer rebuild. A folder's size is unknown (null), the
listing says whether the person may write there, sorting and hidden items happen on the server,
and a folder is read once for all its pages (bounded memory, a short life, dropped by the app's
own changes and by the folder changing)."""

import os
import time
from unittest.mock import patch

import pytest

from backend.api.files import browse
from backend.auth import AuthenticatedPrincipal
from backend.services import listing_cache


@pytest.fixture(autouse=True)
def _fresh_cache():
    listing_cache.clear()
    yield
    listing_cache.clear()


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "share"
    (root / "zdir").mkdir(parents=True)
    (root / "adir").mkdir()
    for name, size, age in (("file 10.txt", 30, 300), ("file 2.txt", 10, 100), ("B.txt", 20, 200)):
        p = root / name
        p.write_text("x" * size)
        os.utime(p, (time.time() - age, time.time() - age))
    (root / ".secret").write_text("s")
    return root


def _get(client, headers, root, query):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        res = client.get(f"/api/browse?path={root}{query}", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


def _names(listing):
    return [e["name"] for e in listing["dirs"]]


def test_idle_folder_expires_without_another_read_or_touching_storage(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(listing_cache.time, "monotonic", lambda: now[0])
    older = ("a", "", "/older", False)
    newer = ("a", "", "/newer", False)
    listing_cache.put(older, 1, {"dirs": [1, 2, 3]})
    now[0] += listing_cache.TTL_SECS
    listing_cache.put(newer, 2, {"dirs": [4]})
    listing_cache.expire()
    assert list(listing_cache._CACHE) == [older, newer]
    now[0] += 1
    listing_cache.expire()
    assert list(listing_cache._CACHE) == [newer]


def test_a_folder_size_is_null_and_the_listing_says_who_may_write(client, auth_headers, tree):
    listing = _get(client, auth_headers, tree, "")
    by = {e["name"]: e for e in listing["dirs"]}
    assert by["adir"]["size"] is None and by["file 2.txt"]["size"] == 10
    assert listing["can_write"] is True


def _person(name, scopes):
    return AuthenticatedPrincipal(username=name, role_id="share_user", scopes=list(scopes), is_admin=False)


def test_can_write_follows_the_right_and_the_folder_level(tmp_path, monkeypatch):
    from backend import places

    monkeypatch.setattr(places, "homes_root", lambda: str(tmp_path / "homes"))
    own = tmp_path / "homes" / "bob" / "docs"
    own.mkdir(parents=True)
    shared = tmp_path / "family"
    shared.mkdir()
    writer = _person("bob", ("shares:read", "shares:user_write"))
    reader = _person("bob", ("shares:read",))  # a kid's or guest's rights: no write scope at all
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tmp_path)]),
        patch("backend.services.share_access.grants_for", lambda _u: [(str(shared), "read")]),
    ):
        assert browse.can_write(str(own), writer) is True
        assert browse.can_write(str(own), reader) is False
        assert browse.can_write(str(shared), writer) is False  # read-only share
        assert browse.can_write(str(tmp_path / "homes" / "ann"), writer) is False
        assert browse.can_write(str(own), None) is False


def test_sorted_on_the_server_folders_first(client, auth_headers, tree):
    assert _names(_get(client, auth_headers, tree, "&sort=name")) == [
        "adir",
        "zdir",
        ".secret",
        "B.txt",
        "file 2.txt",
        "file 10.txt",
    ]
    assert _names(_get(client, auth_headers, tree, "&sort=name&order=desc&hidden=0")) == [
        "zdir",
        "adir",
        "file 10.txt",
        "file 2.txt",
        "B.txt",
    ]
    assert _names(_get(client, auth_headers, tree, "&sort=size&order=desc&hidden=0"))[2:] == [
        "file 10.txt",
        "B.txt",
        "file 2.txt",
    ]
    assert _names(_get(client, auth_headers, tree, "&sort=mtime&hidden=0"))[2:] == [
        "file 10.txt",
        "B.txt",
        "file 2.txt",
    ]
    # "type" (the page's word) sorts like "kind"
    assert (
        _get(client, auth_headers, tree, "&sort=type")["dirs"] == _get(client, auth_headers, tree, "&sort=kind")["dirs"]
    )


def test_hidden_items_are_left_out_and_counted(client, auth_headers, tree):
    listing = _get(client, auth_headers, tree, "&hidden=0&limit=50")
    assert ".secret" not in _names(listing) and listing["hidden_count"] == 1 and listing["total"] == 5
    assert ".secret" in _names(_get(client, auth_headers, tree, "&hidden=1"))
    assert ".secret" in _names(_get(client, auth_headers, tree, ""))  # as before without the switch


def test_the_up_entry_stays_on_top(client, auth_headers, tree):
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree.parent)]):
        res = client.get(f"/api/browse?path={tree}&sort=name&order=desc", headers=auth_headers)
    assert res.json()["dirs"][0]["name"] == ".."


def test_a_folder_is_read_once_for_all_its_pages(client, auth_headers, tree):
    reads = []
    real = browse._handle_browse_logic

    def counting(*a, **k):
        reads.append(1)
        return real(*a, **k)

    with patch.object(browse, "_handle_browse_logic", counting):
        first = _get(client, auth_headers, tree, "&sort=name&limit=2")
        second = _get(client, auth_headers, tree, "&sort=name&limit=2&offset=2")
        assert len(reads) == 1
        assert first["total"] == second["total"] == 6
        assert set(_names(first)).isdisjoint(_names(second))
        _get(client, auth_headers, tree, "&sort=size&limit=2")  # another sort: read again
        assert len(reads) == 2
        _get(client, auth_headers, tree, "&sort=name&limit=2&fresh=1")
        assert len(reads) == 3
        (tree / "new.txt").write_text("n")  # the folder changed
        os.utime(tree, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
        assert "new.txt" in _names(_get(client, auth_headers, tree, "&sort=name&limit=50"))
        assert len(reads) == 4


def test_the_apps_own_change_drops_the_kept_listing(client, auth_headers, tree):
    _get(client, auth_headers, tree, "&limit=2")
    assert listing_cache._CACHE
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]):
        res = client.post("/api/fs/new-file", json={"dir": str(tree), "name": "note.txt"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert not listing_cache._CACHE


def test_kept_listings_are_bounded_and_short_lived(monkeypatch):
    monkeypatch.setattr(listing_cache, "MAX_LISTINGS", 2)
    monkeypatch.setattr(listing_cache, "MAX_ROWS", 5)

    def rows(n):
        return {"dirs": [{}] * n}

    listing_cache.put(("a", "", "/x", False), 1, rows(2))
    listing_cache.put(("a", "", "/y", False), 1, rows(2))
    listing_cache.put(("a", "", "/z", False), 1, rows(2))  # three listings: the oldest goes
    assert listing_cache.get(("a", "", "/x", False), 1) is None
    assert listing_cache.get(("a", "", "/y", False), 1) is not None
    listing_cache.put(("a", "", "/big", False), 1, rows(6))  # bigger than the budget: never kept
    assert listing_cache.get(("a", "", "/big", False), 1) is None
    assert listing_cache.get(("a", "", "/y", False), 2) is None  # the folder changed
    listing_cache.put(("a", "", "/z", False), 1, rows(1))
    monkeypatch.setattr(listing_cache, "TTL_SECS", -1.0)
    assert listing_cache.get(("a", "", "/z", False), 1) is None  # too old


def test_the_recycle_bin_view_is_never_kept(client, auth_headers, tree):
    (tree / ".RecycleBin").mkdir()
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tree)]):
        res = client.get(f"/api/browse?path={tree / '.RecycleBin'}&limit=10", headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json().get("recycle_bin") is True and not listing_cache._CACHE
