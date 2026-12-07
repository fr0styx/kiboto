"""OS10-UI-5: a browser opening a share link gets a page in the visitor's language, never the API's raw JSON, also
when the link is locked after wrong passwords, too many tries came from one place, the file was moved, the maker
can't read it any more, the age limit stops it, the folder is too big, or too many zips run. API clients and the
page's own script still get the JSON answers as before."""

import json
import os

import pytest

import backend.api.fs as fs_mod
import backend.rate_limit as rate_limit
from backend.api.files import share_links
from backend.passwords import hash_password

BROWSER = {"Accept": "text/html,application/xhtml+xml", "Accept-Language": "de-DE,de"}


@pytest.fixture
def sandbox(tmp_path, pool_tree, monkeypatch):
    links_file = str(tmp_path / "shared_links.json")
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", links_file)
    monkeypatch.setattr(fs_mod, "ALLOWED_BROWSE_ROOTS", [str(pool_tree)])
    monkeypatch.setattr(share_links, "_LINK_PWD_TRIES", {})
    fs_mod._SHARE_PWD_ATTEMPTS.clear()
    monkeypatch.setattr(rate_limit, "hit", lambda *_a, **_kw: 0)
    yield {"links_file": links_file, "file": os.path.join(pool_tree, "media", "readme.txt"), "root": str(pool_tree)}
    fs_mod._SHARE_PWD_ATTEMPTS.clear()


def _link(sandbox, token, **fields):
    item = {"token": token, "path": sandbox["file"], "filename": "readme.txt", "created_at": 1_700_000_000}
    item.update(fields)
    with open(sandbox["links_file"], "w", encoding="utf-8") as fh:
        json.dump({token: item}, fh)
    return item


def _page(r, status):
    assert r.status_code == status, r.text[:200]
    assert r.headers["content-type"].startswith("text/html")
    assert '<html lang="de">' in r.text and '"detail"' not in r.text
    return r.text


def test_too_many_requests_from_one_place(client, sandbox, monkeypatch):
    _link(sandbox, "t1")
    monkeypatch.setattr(rate_limit, "hit", lambda *_a, **_kw: 30)
    assert "Bitte warten Sie" in _page(client.get("/api/fs/shared/t1", headers=BROWSER), 429)
    api = client.get("/api/fs/shared/t1")
    assert api.status_code == 429 and api.headers["Retry-After"] == "30"


def test_a_locked_link_and_the_per_address_limit(client, sandbox, monkeypatch):
    _link(sandbox, "pw", has_password=True, password_hash=hash_password("Open-Sesame-1"))
    share_links._LINK_PWD_TRIES["pw"] = {"fails": [], "until": 9e12}
    assert "vorübergehend gesperrt" in _page(client.get("/api/fs/shared/pw", headers=BROWSER), 429)
    assert client.get("/api/fs/shared/pw").json()["detail"].startswith("This link is locked")

    share_links._LINK_PWD_TRIES.clear()
    ip_key = share_links._pw_key("testclient")
    if ip_key:  # the test client's address counts like any visitor's
        now = 1_000_000.0  # the clock held still: five failures just now, never "a millisecond ago"
        monkeypatch.setattr(share_links.time, "time", lambda: now)
        fs_mod._SHARE_PWD_ATTEMPTS[ip_key] = [now] * 5
        _page(client.get("/api/fs/shared/pw", headers=BROWSER), 429)
        assert client.get("/api/fs/shared/pw").status_code == 429


def test_a_moved_file_outside_roots_and_a_maker_who_cannot_read(client, sandbox, monkeypatch):
    _link(sandbox, "mv", path=os.path.join(sandbox["root"], "media", "gone.txt"))
    assert "nicht mehr da" in _page(client.get("/api/fs/shared/mv", headers=BROWSER), 404)
    assert client.get("/api/fs/shared/mv").status_code == 404

    _link(sandbox, "out")
    monkeypatch.setattr(share_links, "resolve_within", lambda *_a, **_kw: None)
    _page(client.get("/api/fs/shared/out", headers=BROWSER), 403)
    assert client.get("/api/fs/shared/out").status_code == 403


def test_maker_rights_and_age_limit(client, sandbox, monkeypatch):
    _link(sandbox, "nr", created_by="sam")
    monkeypatch.setattr(share_links, "_stopped", lambda *_a, **_kw: False)  # sam's account is not stopped
    monkeypatch.setattr(share_links, "_share_creator_can_read", lambda *_a, **_kw: False)
    _page(client.get("/api/fs/shared/nr", headers=BROWSER), 410)
    assert client.get("/api/fs/shared/nr").json()["detail"] == "This share link is no longer available"

    monkeypatch.setattr(share_links, "_share_creator_can_read", lambda *_a, **_kw: True)
    monkeypatch.setattr(share_links, "_maker_age_check", lambda *_a, **_kw: lambda _p: False)
    assert "Altersgrenze" in _page(client.get("/api/fs/shared/nr", headers=BROWSER), 403)
    assert client.get("/api/fs/shared/nr").status_code == 403


def test_a_folder_too_big_and_too_many_zips(client, sandbox, monkeypatch):
    folder = os.path.dirname(sandbox["file"])
    _link(sandbox, "dir", path=folder, filename="media")

    def too_big(*_a, **_kw):
        raise ValueError("over")

    monkeypatch.setattr(share_links, "_folder_size_capped", too_big)
    assert "5 GB" in _page(client.get("/api/fs/shared/dir", headers=BROWSER), 400)
    assert client.get("/api/fs/shared/dir").status_code == 400

    monkeypatch.setattr(share_links, "_folder_size_capped", lambda *_a, **_kw: 1)
    monkeypatch.setattr(share_links, "_share_zip_slot", lambda: None)
    _page(client.get("/api/fs/shared/dir", headers=BROWSER), 429)
    api = client.get("/api/fs/shared/dir")
    assert api.status_code == 429 and api.headers["Retry-After"] == "60"


def test_the_download_limit_reached_while_starting(client, sandbox, monkeypatch):
    item = _link(sandbox, "lim", max_downloads=1, download_count=0)
    real = share_links._load_share_links
    calls = {"n": 0}

    def load():
        calls["n"] += 1
        links = real()
        if calls["n"] > 1:  # another download counted itself in between
            links["lim"] = {**item, "download_count": 1}
        return links

    monkeypatch.setattr(share_links, "_load_share_links", load)
    assert "aufgebraucht" in _page(client.get("/api/fs/shared/lim", headers=BROWSER), 410)
    calls["n"] = 0
    assert client.get("/api/fs/shared/lim").json()["detail"] == "Download limit reached for this share link"
