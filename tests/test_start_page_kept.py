"""The start page kept by the browser (later-sw): an administrator's switch, off unless turned on. The
start page carries the keep header only while it is on; the service worker drops its copy without it."""

import pytest

from backend.services import start_page


@pytest.fixture(autouse=True)
def _own_file(tmp_path, monkeypatch):
    """The switch's file in this test's folder, never the shared data folder."""
    monkeypatch.setattr(start_page, "_path", lambda: str(tmp_path / start_page.FILE))


def _index(tmp_path, monkeypatch):
    import backend.main as main

    (tmp_path / "index.html").write_text("<!doctype html><title>Kiboto</title>", encoding="utf-8")
    monkeypatch.setattr(main, "STATIC_DIR", str(tmp_path))


def test_the_start_page_is_kept_only_while_an_administrator_says_so(client, auth_headers, tmp_path, monkeypatch):
    _index(tmp_path, monkeypatch)
    res = client.get("/")
    assert res.status_code == 200 and res.headers[start_page.KEEP_HEADER] == "0"
    assert client.get("/api/system/start-page", headers=auth_headers).json() == {"keep": False}

    res = client.put("/api/system/start-page", json={"keep": True}, headers=auth_headers)
    assert res.status_code == 200 and res.json() == {"keep": True}
    assert start_page.keeps(fresh=True) is True
    monkeypatch.setattr(start_page, "keeps", lambda fresh=False: start_page.read_json(start_page._path(), {})["keep"])
    first = client.get("/")
    assert first.headers[start_page.KEEP_HEADER] == "1"
    assert "Content-Security-Policy" in first.headers  # the copy kept carries its own page's rules
    again = client.get("/", headers={"If-None-Match": first.headers["ETag"]})
    assert again.status_code == 304 and again.headers[start_page.KEEP_HEADER] == "1"
    # the LCD's own page is never kept
    assert start_page.KEEP_HEADER not in client.get("/?mode=lcd").headers

    client.put("/api/system/start-page", json={"keep": False}, headers=auth_headers)
    assert client.get("/").headers[start_page.KEEP_HEADER] == "0"


def test_turning_the_switch_off_reaches_a_browser_that_kept_the_page(client, auth_headers, tmp_path, monkeypatch):
    """A browser asks again with the ETag of the copy it kept. Had the page the same ETag, the answer
    would be a 304 that the browser merges into its kept copy, which still says 1: the worker would
    keep it for good. The switch is in the ETag, so the browser gets the whole page saying 0."""
    _index(tmp_path, monkeypatch)
    monkeypatch.setattr(
        start_page, "keeps", lambda fresh=False: start_page.read_json(start_page._path(), {}).get("keep") is True
    )
    client.put("/api/system/start-page", json={"keep": True}, headers=auth_headers)
    kept = client.get("/")
    assert kept.headers[start_page.KEEP_HEADER] == "1"

    client.put("/api/system/start-page", json={"keep": False}, headers=auth_headers)
    again = client.get("/", headers={"If-None-Match": kept.headers["ETag"]})
    assert again.status_code == 200 and again.headers[start_page.KEEP_HEADER] == "0"
    assert again.headers["ETag"] != kept.headers["ETag"] and "Kiboto" in again.text
    # unchanged from here on: a 304 again, and it says 0 too
    same = client.get("/", headers={"If-None-Match": again.headers["ETag"]})
    assert same.status_code == 304 and same.headers[start_page.KEEP_HEADER] == "0"

    # and on again: the whole page once more, saying 1
    client.put("/api/system/start-page", json={"keep": True}, headers=auth_headers)
    back = client.get("/", headers={"If-None-Match": again.headers["ETag"]})
    assert back.status_code == 200 and back.headers[start_page.KEEP_HEADER] == "1"


def test_only_administrators_change_it(client, auth_headers):
    from backend.users_db import create_user

    create_user("startkeep_kid", "startkeep_kid", "GoodPass123!", role_id="kid")
    tok = client.post("/api/auth/login", json={"username": "startkeep_kid", "password": "GoodPass123!"}).json()["token"]
    kid = {"Authorization": f"Bearer {tok}"}
    assert client.put("/api/system/start-page", json={"keep": True}, headers=kid).status_code == 403
    assert client.put("/api/system/start-page", json={"keep": "yes"}, headers=auth_headers).status_code == 422
    assert start_page.keeps(fresh=True) is False


def test_a_missing_or_odd_file_means_off(tmp_path):
    assert start_page.keeps(fresh=True) is False
    (tmp_path / start_page.FILE).write_text('{"keep": "yes"}', encoding="utf-8")
    assert start_page.keeps(fresh=True) is False
    assert start_page.set_keep(True) is True and start_page.keeps() is True
