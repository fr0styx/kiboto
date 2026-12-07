"""OS9-UI-7: someone outside the household who opens a share link in a browser gets a page in their
own language for an expired, used-up, stopped or password link, never the API's JSON; a wrong
password shows the form again. The page's own script and API clients still get JSON."""

import json
import os
from unittest.mock import patch

import pytest

import backend.api.fs as fs_mod
from backend.api.files import share_links
from backend.passwords import hash_password
from backend.services import outside_page

BROWSER = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def sandbox(tmp_path, pool_tree):
    links_file = str(tmp_path / "shared_links.json")
    fs_mod._SHARE_PWD_ATTEMPTS.clear()
    with (
        patch.object(share_links, "SHARE_LINKS_FILE", links_file),
        patch.object(fs_mod, "ALLOWED_BROWSE_ROOTS", [str(pool_tree)]),
    ):
        yield {"links_file": links_file, "file": os.path.join(pool_tree, "media", "readme.txt")}
    fs_mod._SHARE_PWD_ATTEMPTS.clear()


def _link(sandbox, token, **fields):
    links = {token: {"token": token, "path": sandbox["file"], "filename": "readme.txt", "created_at": 1_700_000_000}}
    links[token].update(fields)
    with open(sandbox["links_file"], "w", encoding="utf-8") as fh:
        json.dump(links, fh)


def test_the_visitors_language_among_kibotos_five():
    assert outside_page.language({"accept-language": "nl-NL,de;q=0.8,en;q=0.5"}) == "de"
    assert outside_page.language({"accept-language": "ja"}) == "en"
    assert outside_page.language({}) == "en"


def test_ended_links_get_a_page_not_json(client, sandbox):
    _link(sandbox, "old", expires_at=1_000)  # long past
    r = client.get("/api/fs/shared/old", headers={**BROWSER, "Accept-Language": "de-DE,de"})
    assert r.status_code == 410 and r.headers["content-type"].startswith("text/html")
    assert '<html lang="de">' in r.text and '"detail"' not in r.text

    _link(sandbox, "done", max_downloads=1, download_count=1)
    r = client.get("/api/fs/shared/done", headers=BROWSER)
    assert r.status_code == 410 and "used up" in r.text and '<html lang="en">' in r.text

    r = client.get("/api/fs/shared/nothing-here", headers=BROWSER)
    assert r.status_code == 404 and "doesn&#x27;t work" in r.text

    r = client.get("/api/fs/shared/done")  # the page's own script and API clients: JSON as before
    assert r.status_code == 410 and r.json()["detail"] == "Download limit reached for this share link"


def test_a_wrong_password_shows_the_form_again(client, sandbox):
    _link(sandbox, "locked", has_password=True, password_hash=hash_password("Open-Sesame-1"))
    first = client.get("/api/fs/shared/locked", headers={**BROWSER, "Accept-Language": "fr"})
    assert first.status_code == 401 and '<html lang="fr">' in first.text and 'name="password"' in first.text
    assert 'role="alert"' not in first.text
    form = {**BROWSER, "Content-Type": "application/x-www-form-urlencoded"}
    wrong = client.post("/api/fs/shared/locked", content="password=nope", headers=form)
    assert wrong.status_code == 401 and 'name="password"' in wrong.text and 'role="alert"' in wrong.text
    right = client.post("/api/fs/shared/locked", content="password=Open-Sesame-1", headers=form)
    assert right.status_code == 200
    assert client.post("/api/fs/shared/locked", json={"password": "nope"}).json()["code"] == 401


def test_a_stopped_makers_link_gets_a_page(client, sandbox, monkeypatch):
    _link(sandbox, "orphan")
    monkeypatch.setattr(share_links, "_maker_deleted", lambda item, *_a, **_kw: True)
    r = client.get("/api/fs/shared/orphan", headers={**BROWSER, "Accept-Language": "zh-CN"})
    assert r.status_code == 410 and '<html lang="zh">' in r.text


def _chose(monkeypatch, langs):
    """Accounts by name -> the language each chose for Kiboto (None: chose none)."""
    import backend.users_db as users_db

    def get(name, *_a, **_kw):
        if name not in langs:
            return None
        desktop = {} if langs[name] is None else {"kiboto_language": langs[name]}
        return {"id": f"id-{name}", "username": name, "created_at": 1.0, "preferences": {"desktop": desktop}}

    monkeypatch.setattr(users_db, "get_user_by_username", get)


def test_a_browser_in_none_of_the_five_falls_back_to_the_makers_language(monkeypatch):
    _chose(monkeypatch, {"sam": "fr", "den": None, "odd": "xx"})
    ja = {"accept-language": "ja,ko;q=0.8"}
    assert outside_page.language(ja, "sam") == "fr"
    assert outside_page.language({"accept-language": "de"}, "sam") == "de"  # the visitor's own comes first
    assert outside_page.language(ja, "den", "sam") == "fr"  # the first maker who chose one
    assert outside_page.language(ja, "odd") == "en"  # not one of Kiboto's
    assert outside_page.language(ja, "nobody", "") == "en"
    assert outside_page.person_language("") == ""


def test_the_maker_lookup_failing_is_english(monkeypatch):
    import sqlite3

    import backend.users_db as users_db

    def broken(*_a, **_kw):
        raise sqlite3.OperationalError("locked")

    monkeypatch.setattr(users_db, "get_user_by_username", broken)
    assert outside_page.language({"accept-language": "ja"}, "sam") == "en"


def test_link_pages_in_the_makers_language(client, sandbox, monkeypatch):
    _chose(monkeypatch, {"sam": "de"})
    _link(sandbox, "late", expires_at=1_000, created_by="sam")
    r = client.get("/api/fs/shared/late", headers={**BROWSER, "Accept-Language": "ja"})
    assert r.status_code == 410 and '<html lang="de">' in r.text

    _link(sandbox, "pw", has_password=True, password_hash=hash_password("Open-Sesame-1"), created_by="sam")
    r = client.get("/api/fs/shared/pw", headers={**BROWSER, "Accept-Language": "ja"})
    assert r.status_code == 401 and '<html lang="de">' in r.text
    form = {**BROWSER, "Accept-Language": "ja", "Content-Type": "application/x-www-form-urlencoded"}
    wrong = client.post("/api/fs/shared/pw", content="password=nope", headers=form)
    assert '<html lang="de">' in wrong.text and 'role="alert"' in wrong.text

    _link(sandbox, "full", max_downloads=1, download_count=1, created_by="sam")
    r = client.get("/api/fs/shared/full", headers={**BROWSER, "Accept-Language": "ja"})
    assert r.status_code == 410 and '<html lang="de">' in r.text


def test_a_send_files_page_in_the_makers_language(client, sandbox, monkeypatch):
    _chose(monkeypatch, {"sam": "zh"})
    _link(sandbox, "drop", kind="upload", label="Inbox", created_by="sam")
    r = client.get("/api/fs/shared/drop", headers={**BROWSER, "Accept-Language": "ja"})
    assert r.status_code == 200 and 'lang="zh"' in r.text
