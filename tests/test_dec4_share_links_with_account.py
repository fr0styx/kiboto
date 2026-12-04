"""A person's share links are deleted with their account (4 Dec): a visitor gets the usual "not
found", a new account with the same name gets none of them back, and links kept from people deleted
before are removed once at start."""

import json
import os
import time

import pytest

from backend.api.files import share_links as share_api
from backend.services import share_link_owners as owners
from backend.users_db import create_user, get_user_by_username

PASSWORD = "GoodPass123!"


@pytest.fixture
def links_file(tmp_path, monkeypatch):
    path = str(tmp_path / "shared_links.json")
    monkeypatch.setattr(share_api, "SHARE_LINKS_FILE", path)
    monkeypatch.setattr(owners, "links_file", lambda: path)
    monkeypatch.setattr(owners, "MARKER", str(tmp_path / "marker"))  # an absolute path: kept out of DATA_DIR
    return path


def _write(path, links):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(links, f)


def _read(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _link(maker, kind="download", **extra):
    return {"path": "/tmp/x", "created_by": maker, "created_at": time.time(), "kind": kind, **extra}


def test_deleting_an_account_deletes_its_links_and_a_visitor_gets_not_found(client, auth_headers, links_file):
    lea = get_user_by_username("sl_lea") or create_user("sl_lea", "Lea", PASSWORD, role_id="share_user")
    _write(
        links_file,
        {
            "tok-lea-1": _link("sl_lea"),
            "tok-lea-2": _link("SL_Lea", kind="upload"),
            "tok-lea-3": _link("sl_lea", kind="album", album_id="a1"),
            "tok-mum": _link("sl_mum"),
            "tok-old": {"path": "/tmp/y", "created_at": 1.0},  # from before makers were recorded
        },
    )
    assert owners.count_of("sl_lea") == 3
    r = client.delete(f"/api/users/{lea['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["share_links"] == 3
    assert set(_read(links_file)) == {"tok-mum", "tok-old"}
    gone = client.get("/api/fs/shared/tok-lea-1")
    assert gone.status_code == 404 and "not found" in gone.text.lower()

    # a new account with the same name finds none of them
    create_user("sl_lea", "Lea again", PASSWORD, role_id="share_user")
    assert owners.count_of("sl_lea") == 0


def test_delete_links_of_counts_and_leaves_the_others(links_file):
    _write(links_file, {"a": _link("ann"), "b": _link("ben"), "c": _link("ann")})
    assert owners.delete_links_of("Ann") == 2
    assert set(_read(links_file)) == {"b"}
    assert owners.delete_links_of("ann") == 0  # again: nothing left, file unchanged
    assert owners.delete_links_of("") == 0
    assert set(_read(links_file)) == {"b"}


def test_links_of_people_deleted_earlier_are_removed_once_at_start(links_file, monkeypatch):
    monkeypatch.setattr("backend.users_db.list_users", lambda *a, **k: [{"username": "admin"}, {"username": "Mum"}])
    _write(links_file, {"a": _link("gone"), "b": _link("mum"), "c": {"path": "/x"}, "d": _link("admin")})
    assert owners.forget_orphans_once() == 1
    assert set(_read(links_file)) == {"b", "c", "d"}
    marker = owners.MARKER
    assert os.path.exists(marker)
    _write(links_file, {"e": _link("gone-too")})
    assert owners.forget_orphans_once() == 0  # once: the marker skips it
    os.remove(marker)
    assert owners.forget_orphans_once() == 1  # and run again it is safe: the same rule
    assert owners.forget_orphans_once() == 0


def test_without_a_readable_list_of_accounts_no_link_is_deleted(links_file, monkeypatch):
    monkeypatch.setattr("backend.users_db.list_users", lambda *a, **k: [])
    _write(links_file, {"a": _link("ann")})
    assert owners.forget_orphans_once() == 0
    assert set(_read(links_file)) == {"a"}
    assert not os.path.exists(owners.MARKER)  # tried again next start
    assert owners.forget_orphans(set()) == 0


def test_a_broken_links_file_is_left_alone(links_file):
    with open(links_file, "w", encoding="utf-8") as f:
        f.write("[1, 2]")
    assert owners.delete_links_of("ann") == 0
    assert owners.count_of("ann") == 0


def test_links_that_cannot_be_deleted_do_not_stop_the_account_delete(client, auth_headers, links_file, monkeypatch):
    bo = get_user_by_username("sl_bo") or create_user("sl_bo", "Bo", PASSWORD, role_id="share_user")

    def broken(username):
        raise OSError("disk full")

    monkeypatch.setattr(owners, "delete_links_of", broken)
    r = client.delete(f"/api/users/{bo['id']}", headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["share_links"] == 0 and get_user_by_username("sl_bo") is None
