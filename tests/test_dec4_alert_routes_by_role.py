"""Alerts about the machine (cameras, storage, backups and the rest) on a person's own e-mail or ntfy:
only for administrators and roles that can see the system (4 Dec). Kids and guests route only kinds
about themselves; the server enforces it when the route is saved and again at every send."""

import pytest

from backend.services import notifications as nt
from backend.users_db import create_user, get_user_by_username, update_user_profile

PASSWORD = "GoodPass123!"


@pytest.fixture
def routes(tmp_path, monkeypatch):
    monkeypatch.setattr(nt, "ROUTES_FILE", str(tmp_path / "routes.json"))
    sent = []
    monkeypatch.setattr(nt, "_dispatch_ntfy", lambda cfg, title, msg, level: sent.append(cfg["ntfy_topic"]) or True)
    monkeypatch.setattr(nt, "_dispatch_apprise", lambda cfg, title, msg, level: sent.append(cfg["email_to"]) or True)
    return sent


def _person(name, role):
    return get_user_by_username(name) or create_user(name, name.title(), PASSWORD, role_id=role)


def _headers(client, name, role):
    _person(name, role)
    r = client.post("/api/auth/login", json={"username": name, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def test_kinds_follow_the_rights():
    assert nt.kinds_for(["*"]) == list(nt.ROUTABLE_EVENTS)
    assert nt.kinds_for(["system:view"]) == list(nt.ROUTABLE_EVENTS)
    assert nt.kinds_for(["shares:read"]) == []  # a guest's or kid's rights: nothing about the machine
    assert nt.kinds_for([]) == []


def test_a_kid_cannot_save_machine_alerts_and_the_page_is_offered_none(client, routes):
    kid = _headers(client, "ar_kim", "kid")
    page = client.get("/api/notifications/notifications/me", headers=kid).json()
    assert page["events"] == [] and page["route"]["events"] == []
    body = {"ntfy_topic": "kim-phone", "events": ["camera", "storage", "backup"], "min_level": "info"}
    saved = client.put("/api/notifications/notifications/me", json=body, headers=kid)
    assert saved.status_code == 200 and saved.json()["route"]["events"] == []
    assert saved.json()["route"]["ntfy_topic"] == "kim-phone"  # the route itself is kept: account notices use it
    assert nt.get_routes()["ar_kim"]["events"] == []


def test_someone_who_sees_the_system_saves_them(client, routes):
    ann = _headers(client, "ar_ann", "share_user")
    page = client.get("/api/notifications/notifications/me", headers=ann).json()
    assert "camera" in page["events"] and "backup" in page["events"]
    body = {"email": "ann@example.com", "events": ["camera", "backup", "nonsense"], "min_level": "warning"}
    saved = client.put("/api/notifications/notifications/me", json=body, headers=ann).json()
    assert saved["route"]["events"] == ["camera", "backup"]


def test_a_route_saved_before_stops_getting_machine_alerts_once_the_role_cannot_have_them(routes, monkeypatch):
    monkeypatch.setattr(nt, "load_notification_config", lambda: {"smtp_host": "mail.example.com"})
    gus = _person("ar_gus", "share_user")
    nt.set_route("ar_gus", ntfy_topic="gus-phone", events=["camera", "storage", "backup"], min_level="info")
    assert nt._route_to_people({}, "Front door", "someone", "warning", "camera") == ["ar_gus"]
    update_user_profile(gus["id"], role_id="guest")  # now a guest
    routes.clear()
    for kind in ("camera", "storage", "backup"):
        assert nt._route_to_people({}, "x", "y", "critical", kind) == []
    assert routes == []
    # what is done to their own account still reaches them
    assert nt.notify_person("ar_gus", "Your password changed", "just now") is True
    assert routes == ["gus-phone"]


def test_may_receive_by_role():
    _person("ar_kid2", "kid")
    _person("ar_aud", "auditor")
    assert nt.may_receive("ar_kid2", "camera") is False
    assert nt.may_receive("ar_aud", "camera") is True
    assert nt.may_receive("ar_aud", "security") is True  # audit:read
    assert nt.may_receive("nobody-here", "storage") is False
    assert nt.may_receive("admin", "storage") is True


def test_set_route_without_allowed_keeps_every_routable_kind(routes):
    route = nt.set_route("x", events=["camera", "nope"], allowed=None)
    assert route["events"] == ["camera"]
    assert nt.set_route("x", events=["camera"], allowed=[])["events"] == []
