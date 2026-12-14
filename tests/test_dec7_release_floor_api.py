"""The update routes ask for the password before an older Kiboto, and say what the root service said
of it (OS10-DOOR-7): the password asked for, a wrong one, or the root service being down."""

import asyncio
import json

import pytest
from fastapi import HTTPException

from backend import door
from backend.api import system
from backend.services import native_update as nu
from backend.services import release_floor


def _body(resp):
    return resp.status_code, json.loads(resp.body)


@pytest.fixture
def natively(monkeypatch):
    monkeypatch.setattr(system, "machines_first", lambda *a, **_kw: None)
    asked = {}

    def answer_with(error):
        def start(*a, **kw):
            asked.update(kw)
            raise error

        monkeypatch.setattr(nu, "start", start)
        return asyncio.run(system._apply_natively("img", "2.0.1", "stable", None, "u1", "pw"))

    return answer_with, asked


def test_an_older_version_without_the_password_asks_for_it(natively):
    answer_with, asked = natively
    status, body = _body(answer_with(nu.UpdateFailed(f"{release_floor.NEEDS_PASSWORD} (the image is 2.0.1)")))
    assert status == 409 and body["error"] == "admin_password_needed"
    assert body["text"]["msg_key"] == "srv.older_needs_password"
    assert asked == {"user_id": "u1", "password": "pw"}  # the root service checks it, not this process


def test_a_wrong_password_is_403_and_too_many_is_429(natively):
    answer_with, _ = natively
    status, body = _body(answer_with(release_floor.WrongPassword("The password is not right.")))
    assert status == 403 and body["error"] == "reauth_failed" and body["text"]["msg_key"] == "srv.admin_copy_wrong"
    status, body = _body(answer_with(PermissionError("Only an administrator known to the root service can do that.")))
    assert status == 403 and body["text"]["msg_key"] == "srv.admin_copy_not_admin"
    status, body = _body(answer_with(PermissionError("Too many wrong passwords. Try again in a minute.")))
    assert status == 429 and body["error"] == "rate_limited"


def test_the_root_service_down_is_never_said_as_a_wrong_password(natively):
    answer_with, _ = natively
    with pytest.raises(door.RootServiceDown):
        answer_with(door.RootServiceDown())
    with pytest.raises(HTTPException) as e:
        answer_with(nu.UpdateFailed("the image could not be read"))
    assert e.value.status_code == 502


def test_the_route_asks_before_it_downloads_an_older_tag(monkeypatch):
    from backend.services import boot_environments, container_mutator

    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(system.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system, "older_than_running", lambda v: v == "2.0.1")

    def never(*a, **kw):
        raise AssertionError("downloaded before the password was asked for")

    monkeypatch.setattr(container_mutator, "pull_container_image", never)
    req = system.ApplySystemUpdateRequest(target_image="ghcr.io/fr0styx/kiboto:2.0.1", revert=True, anyway=True)
    principal = type("P", (), {"user_id": "u1"})()
    status, body = _body(asyncio.run(system.post_apply_system_update(req, principal)))
    assert status == 409 and body["error"] == "admin_password_needed"


@pytest.mark.parametrize(
    "error, status",
    [
        (nu.UpdateFailed(f"{release_floor.NEEDS_PASSWORD} (the kept release is 2.0.1)"), 409),
        (release_floor.WrongPassword("The password is not right."), 403),
    ],
)
def test_going_back_says_what_the_root_service_said(monkeypatch, error, status):
    from backend import passwords, users_db
    from backend.services import boot_environments

    monkeypatch.setattr(users_db, "get_user_by_id", lambda uid: {"id": uid, "password_hash": "h"})
    monkeypatch.setattr(passwords, "verify_password", lambda pw, h: True)
    monkeypatch.setattr(
        system, "_previous_versions", lambda: [{"id": "s1", "version": "2.0.1", "image_available": True}]
    )
    monkeypatch.setattr(boot_environments, "running_from_copy", lambda: False)
    monkeypatch.setattr(system.runtime, "managed_host", lambda: True)
    monkeypatch.setattr(system, "machines_first", lambda *a, **_kw: None)
    asked = {}

    def start_back(*a, **kw):
        asked.update(kw)
        raise error

    monkeypatch.setattr(nu, "start_back", start_back)
    req = system.RevertSystemUpdateRequest(snapshot_id="s1", current_password="pw", anyway=True)
    principal = type("P", (), {"user_id": "u1"})()
    got, _ = _body(asyncio.run(system.post_revert_system_update(req, principal)))
    assert got == status and asked == {"user_id": "u1", "password": "pw"}
