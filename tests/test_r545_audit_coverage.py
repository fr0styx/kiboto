"""Audit bugfix & regression unit tests for SEC-19 fallback and previously untested modules (r545)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.api import auth as auth_api
from backend.api import family_filter, heat_shutdown, portal_admin
from backend.services import lost_device


def test_list_public_users_never_discloses_role_or_mfa_on_error(monkeypatch) -> None:
    monkeypatch.setattr(auth_api.config, "LOGIN_USER_CHOOSER", False)
    assert auth_api.list_public_users() == []

    monkeypatch.setattr(auth_api.config, "LOGIN_USER_CHOOSER", True)
    monkeypatch.setattr(
        auth_api,
        "list_users",
        lambda: [
            {"username": "alice", "display_name": "Alice", "role_id": "admin", "has_mfa": True, "status": "active"},
            {"username": "bob", "status": "disabled"},
        ],
    )
    rows = auth_api.list_public_users()
    assert len(rows) == 1
    assert rows[0]["username"] == "alice"
    assert "role_id" not in rows[0]
    assert "has_mfa" not in rows[0]

    def _boom():
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(auth_api, "list_users", _boom)
    fallback = auth_api.list_public_users()
    assert len(fallback) == 1
    assert fallback[0]["username"] == "admin"
    assert "role_id" not in fallback[0]
    assert "has_mfa" not in fallback[0]


def test_heat_shutdown_api(monkeypatch) -> None:
    monkeypatch.setattr("backend.services.heat_guard.public_state", lambda: {"enabled": False, "armed": False})
    assert heat_shutdown.get_heat_shutdown()["enabled"] is False
    monkeypatch.setattr("backend.services.heat_guard.set_enabled", lambda flag: {"enabled": bool(flag)})
    assert heat_shutdown.put_heat_shutdown(heat_shutdown.HeatShutdownIn(enabled=True)) == {"enabled": True}


def test_family_filter_api(monkeypatch) -> None:
    from backend.services import adguard_kids

    monkeypatch.setattr(adguard_kids, "public", lambda: {"configured": True, "url": "http://192.168.1.2:3000"})
    monkeypatch.setattr(
        "backend.users_db.list_users",
        lambda: [
            {"username": "kid1", "display_name": "Kid One", "role_id": "kid"},
            {"username": "admin", "display_name": "Admin", "role_id": "superadmin"},
        ],
    )
    info = family_filter.get_family_filter()
    assert info["configured"] is True
    assert [a["username"] for a in info["accounts"]] == ["kid1"]

    monkeypatch.setattr(adguard_kids, "save_connection", lambda **kw: {"saved": True, **kw})
    assert (
        family_filter.put_family_filter_connection(family_filter.ConnectionIn(url="http://192.168.1.2:3000"))["saved"]
        is True
    )

    monkeypatch.setattr(adguard_kids, "save_connection", lambda **kw: (_ for _ in ()).throw(ValueError("bad url")))
    with pytest.raises(HTTPException) as exc:
        family_filter.put_family_filter_connection(family_filter.ConnectionIn(url="bad"))
    assert exc.value.status_code == 400

    monkeypatch.setattr(adguard_kids, "check", lambda: {"ok": True, "version": "0.107"})
    assert family_filter.check_family_filter()["ok"] is True

    monkeypatch.setattr(adguard_kids, "recent_devices", lambda: [{"ip": "192.168.1.50"}])
    assert len(family_filter.family_filter_devices()["devices"]) == 1
    monkeypatch.setattr(
        adguard_kids, "recent_devices", lambda: (_ for _ in ()).throw(adguard_kids.AdGuardError("offline"))
    )
    assert family_filter.family_filter_devices() == {"devices": [], "error": "offline"}

    with pytest.raises(HTTPException) as exc404:
        family_filter.put_family_filter_person("ghost", family_filter.PersonIn(devices=[], blocked=[]))
    assert exc404.value.status_code == 404

    monkeypatch.setattr(adguard_kids, "set_person", lambda u, d, b: {"username": u, "devices": d, "blocked": b})
    assert (
        family_filter.put_family_filter_person(
            "kid1", family_filter.PersonIn(devices=["192.168.1.50"], blocked=["tiktok"])
        )["username"]
        == "kid1"
    )
    monkeypatch.setattr(adguard_kids, "set_person", lambda u, d, b: (_ for _ in ()).throw(ValueError("bad svc")))
    with pytest.raises(HTTPException) as exc400:
        family_filter.put_family_filter_person("kid1", family_filter.PersonIn(devices=[], blocked=["bad"]))
    assert exc400.value.status_code == 400
    monkeypatch.setattr(
        adguard_kids, "set_person", lambda u, d, b: (_ for _ in ()).throw(adguard_kids.AdGuardError("down"))
    )
    with pytest.raises(HTTPException) as exc502:
        family_filter.put_family_filter_person("kid1", family_filter.PersonIn(devices=[], blocked=[]))
    assert exc502.value.status_code == 502


def test_portal_admin_api(monkeypatch) -> None:
    from backend.services import family_portal

    principal = SimpleNamespace(username="admin", id="u1", role="admin")
    req = SimpleNamespace(headers={})
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **kw: None)
    monkeypatch.setattr(
        family_portal,
        "owner_view",
        lambda: {"on": False, "address": "https://nas.example/portal", "immich_moves_to": ""},
    )
    assert asyncio.run(portal_admin.get_portal())["address"] == "https://nas.example/portal"

    monkeypatch.setattr(family_portal, "unpublish", lambda: {"ok": True})
    off_res = asyncio.run(portal_admin.put_portal(portal_admin.PortalUpdate(on=False), req, principal))
    assert off_res["ok"] is True

    confirmed = []
    monkeypatch.setattr(
        portal_admin, "confirm_or_raise", lambda r, p, action, target: confirmed.append((action, target))
    )
    monkeypatch.setattr(
        family_portal, "publish", lambda port, move_immich: {"ok": True, "port": port, "moved": move_immich}
    )
    on_res = asyncio.run(portal_admin.put_portal(portal_admin.PortalUpdate(on=True), req, principal))
    assert on_res["ok"] is True
    assert confirmed[-1][0] == "network.family_portal"

    monkeypatch.setattr(
        family_portal, "active_user", lambda uid: None if uid == "missing" else {"id": uid, "username": "alice"}
    )
    with pytest.raises(HTTPException) as exc404:
        asyncio.run(portal_admin.put_person("missing", portal_admin.PersonUpdate(allowed=True), principal))
    assert exc404.value.status_code == 404

    monkeypatch.setattr(family_portal, "allow", lambda uid, flag: None)
    assert asyncio.run(portal_admin.put_person("u2", portal_admin.PersonUpdate(allowed=True), principal))["on"] is False

    monkeypatch.setattr(family_portal, "make_invite", lambda uid: "tok123")
    monkeypatch.setattr(family_portal, "address", lambda: "https://nas.example/portal")
    inv = asyncio.run(portal_admin.post_invite("u2", principal))
    assert inv["link"] == "https://nas.example/portal#join=tok123"

    monkeypatch.setattr(family_portal, "make_invite", lambda uid: (_ for _ in ()).throw(ValueError("not allowed")))
    with pytest.raises(HTTPException) as exc400:
        asyncio.run(portal_admin.post_invite("u2", principal))
    assert exc400.value.status_code == 400

    monkeypatch.setattr(family_portal, "withdraw_invite", lambda uid: None)
    assert asyncio.run(portal_admin.delete_invite("u2"))["on"] is False


def test_lost_device_service(monkeypatch) -> None:
    monkeypatch.setattr(
        "backend.users_db.list_user_sessions",
        lambda uid: [{"session_id_hash": "abcdef1234567890", "ip_address": "192.168.1.9", "user_agent": "Phone"}],
    )
    sess = lost_device.sessions_of("u2")
    assert sess[0]["id"] == "abcdef123456"
    assert "session_id_hash" not in sess[0]

    revoked = []
    forgotten = []
    monkeypatch.setattr("backend.users_db.revoke_all_sessions_for_user", lambda uid: revoked.append(uid))
    monkeypatch.setattr("backend.users_db.get_user_mfa", lambda uid: {"mfa_enabled": True})
    monkeypatch.setattr("backend.users_db.disable_user_mfa", lambda uid: True)
    monkeypatch.setattr("backend.services.mfa_policy.forget", lambda uid: forgotten.append(uid))
    done = lost_device.carry_out({"id": "u2", "username": "alice"}, sign_out=True, turn_off_two_step=True)
    assert done == {
        "sessions_ended": 1,
        "two_step_off": True,
        "passkeys_removed": 0,
        "alert_devices_removed": 0,
        "phone_passwords_removed": 0,
    }
    assert revoked == ["u2"] and forgotten == ["u2"]

    events = []
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **kw: None)
    monkeypatch.setattr("backend.state.add_event", lambda *a, **kw: events.append(a[1]))
    monkeypatch.setattr("backend.services.notifications.notify_person", lambda *a, **kw: True)
    assert lost_device.record({"id": "u2", "username": "alice"}, "u1", "admin", "192.168.1.10", done) is True
    assert len(events) == 2
    assert (
        lost_device.record(
            {"id": "u2", "username": "alice"},
            "u1",
            "admin",
            "192.168.1.10",
            {"sessions_ended": 0, "two_step_off": False},
        )
        is False
    )
