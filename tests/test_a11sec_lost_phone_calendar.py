"""A11-SEC-4: "Lost phone" with "Sign out on every device" also removes the person's calendar phone
passwords (owner's safe default, option a): a phone password on the lost phone skips two-step
sign-in by design and would go on reading and changing the person's calendars over /dav/. Each
removal is in the security log, as when the person removes one; the person is told."""

import pytest

from backend.services import calendar_devices, lost_device
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def told(monkeypatch):
    sent = []
    monkeypatch.setattr(
        "backend.services.notifications.notify_person",
        lambda who, title, msg, level="warning", **_kw: sent.append((who, title, msg)) or True,
    )
    return sent


def _person(name):
    return get_user_by_username(name) or create_user(name, name.title(), "Teen-Pass-123!", role_id="share_user")


def test_lost_phone_removes_the_calendar_phone_passwords(client, auth_headers, told, monkeypatch):
    teen = _person("a11_teen")
    pw, _row = calendar_devices.make(teen["id"], "Phone")
    calendar_devices.make(teen["id"], "Tablet")
    assert calendar_devices.check("a11_teen", pw) is not None
    logged = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event",
        lambda ev, status, **kw: logged.append((ev, kw.get("actor_username"), kw.get("details"))),
    )
    r = client.post(f"/api/users/{teen['id']}/lost-device", json={"current_password": "admin"}, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert r.json()["phone_passwords_removed"] == 2
    assert calendar_devices.check("a11_teen", pw) is None  # the lost phone's calendar account stops
    assert calendar_devices.listing(teen["id"]) == []
    removed = sorted(d["name"] for ev, who, d in logged if ev == "api_token.removed" and who == "admin")
    assert removed == ["Phone", "Tablet"]
    assert "calendar phone passwords were removed" in told[-1][2]


def test_without_signing_out_the_phone_passwords_stay(client, auth_headers, told):
    teen = _person("a11_teen2")
    pw, _row = calendar_devices.make(teen["id"], "Phone")
    r = client.post(
        f"/api/users/{teen['id']}/lost-device",
        json={"current_password": "admin", "sign_out": False, "remove_passkeys": True},
        headers=auth_headers,
    )
    assert r.status_code == 200, r.text
    assert r.json()["phone_passwords_removed"] == 0
    assert calendar_devices.check("a11_teen2", pw) is not None


def test_only_phone_passwords_go_never_another_token():
    from backend.users_db import create_scoped_api_token, list_user_api_tokens

    teen = _person("a11_teen3")
    calendar_devices.make(teen["id"], "Phone")
    create_scoped_api_token(teen["id"], "script", ["files:read"])
    assert calendar_devices.remove_all(teen["id"]) == ["Phone"]
    assert [t["name"] for t in list_user_api_tokens(teen["id"])] == ["script"]
    assert calendar_devices.remove_all(teen["id"]) == []


def test_the_notice_names_the_phone_passwords_in_the_persons_language():
    from backend import i18n

    message, text = lost_device._notice("ann", {"sessions_ended": 1, "phone_passwords_removed": 1})
    assert "- Your calendar phone passwords were removed" in message
    de = i18n.text(text["msg_key"], message, text["params"], "de")
    assert "Kalender" in de
