"""A11-QA-1: a Photos album's link for outsiders follows the household's link rules (Files'
Settings) exactly as a Files link does: who may make links, a password on every link, whether a
link may never end, the default end and the longest end. A11-QA-2: an upload link takes at most the
household's "Upload links take up to"."""

import os
import time

import pytest

from backend.api.files import share_links
from backend.services import files_settings
from tests.test_photos_app import _login, lib, places  # noqa: F401 (the fixtures)


@pytest.fixture
def rules(tmp_path, monkeypatch):
    """The household's settings in a file of this test's own."""
    monkeypatch.setattr(files_settings, "_path", lambda: str(tmp_path / "files-settings.json"))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    return files_settings


@pytest.fixture
def album(client, auth_headers, lib, monkeypatch):  # noqa: F811 (the fixture)
    """An administrator's album holding one photo they may change: the link has something to show."""
    from backend import config

    _engine, root = lib
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [os.path.realpath(root)])
    made = client.post("/api/photos/shared-albums", json={"title": "Trip"}, headers=auth_headers).json()
    rome = str(root / "rome.jpg")
    client.post(f"/api/photos/shared-albums/{made['id']}/photos", json={"paths": [rome]}, headers=auth_headers)
    return made["id"]


def _link(client, aid, headers, **body):
    return client.post(f"/api/photos/shared-albums/{aid}/link", json=body, headers=headers)


def test_administrators_only_refuses_an_adults_album_link(client, rules, lib):  # noqa: F811
    rules.save({"links": {"who": "admins"}})
    adult = _login(client, "qaadult", "share_user")
    mine = client.post("/api/photos/shared-albums", json={"title": "Mine"}, headers=adult).json()
    res = _link(client, mine["id"], adult, expires_hours=24)
    assert res.status_code == 403 and res.json()["error"] == "share_link_admins"
    # and the button is not offered to them
    assert client.get("/api/photos/overview", headers=adult).json()["can_link"] is False
    rules.save({"links": {"who": "adults"}})
    assert client.get("/api/photos/overview", headers=adult).json()["can_link"] is True


def test_a_password_on_every_link(client, auth_headers, rules, album):
    rules.save({"links": {"always_password": True}})
    res = _link(client, album, auth_headers, expires_hours=24)
    assert res.status_code == 400 and res.json()["error"] == "link_password_needed"
    assert not [x for x in share_links._load_share_links().values() if x.get("kind") == "album"]
    ok = _link(client, album, auth_headers, expires_hours=24, password="Dummy-Pass-81")
    assert ok.status_code == 200 and ok.json()["has_password"] is True


def test_no_end_only_where_the_household_allows_it(client, auth_headers, rules, album):
    rules.save({"links": {"allow_no_end": False}})
    res = _link(client, album, auth_headers, expires_hours=0, password="Dummy-Pass-81")
    assert res.status_code == 403 and res.json()["error"] == "link_no_end_off"
    rules.save({"links": {"allow_no_end": True}})
    assert _link(client, album, auth_headers, expires_hours=0).status_code == 400  # still needs a password
    never = _link(client, album, auth_headers, expires_hours=0, password="Dummy-Pass-81")
    assert never.status_code == 200 and never.json()["expires_at"] is None


def test_the_households_default_end_and_the_longest_end(client, auth_headers, rules, album):
    rules.save({"links": {"default_days": 1}})
    before = time.time()
    made = _link(client, album, auth_headers)
    assert made.status_code == 200, made.text
    assert made.json()["expires_at"] == pytest.approx(before + 86400, abs=60)
    # never longer than a Files link may last (30 days)
    assert _link(client, album, auth_headers, expires_hours=365 * 24).status_code == 422
    assert _link(client, album, auth_headers, expires_hours=share_links.LINK_MAX_HOURS).status_code == 200
    # the link remembers its maker's account, as a Files link does
    token = made.json()["token"]
    assert share_links._load_share_links()[token]["created_by_id"]


def test_the_overview_gives_the_rules_the_link_button_follows(client, auth_headers, rules, lib):  # noqa: F811
    rules.save({"links": {"always_password": True, "allow_no_end": False, "default_days": 30}})
    ov = client.get("/api/photos/overview", headers=auth_headers).json()
    assert ov["link_rules"] == {"always_password": True, "allow_no_end": False, "default_days": 30}


# ---------- A11-QA-2: an upload link's size is capped by the household ----------


def _upload_link(client, headers, tmp_path, monkeypatch, **body):
    from backend.api import fs as fs_api

    pool = tmp_path / "pool"
    (pool / "Inbox").mkdir(parents=True, exist_ok=True)
    for mod in (fs_api, fs_api.common, fs_api.share_links):
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(pool))
    return client.post(
        "/api/fs/share-links", headers=headers, json={"path": str(pool / "Inbox"), "kind": "upload", **body}
    )


def test_an_upload_link_takes_no_more_than_the_household_allows(client, auth_headers, rules, tmp_path, monkeypatch):
    rules.save({"links": {"upload_mb": 1024}})
    res = _upload_link(client, auth_headers, tmp_path, monkeypatch, max_upload_mb=100 * 1024)
    assert res.status_code == 400 and res.json()["error"] == "link_upload_over"
    ok = _upload_link(client, auth_headers, tmp_path, monkeypatch, max_upload_mb=1024)
    assert ok.status_code == 200 and ok.json()["max_upload_mb"] == 1024
    nothing_said = _upload_link(client, auth_headers, tmp_path, monkeypatch)
    assert nothing_said.status_code == 200 and nothing_said.json()["max_upload_mb"] == 1024
