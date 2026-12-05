"""OS9-UI-18 and -23: small server-side fixes from the interface review (made-up names only)."""

from backend.users_db import create_user


def _login(client, username, role_id, password="GoodPass123!"):
    create_user(username, username, password, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_a_kid_may_fetch_the_nas_certificate_authority(client, monkeypatch):
    """23d: trusting the NAS on one's own phone is not an administrator's job."""
    from backend.api import https as https_api

    monkeypatch.setattr(https_api.local_tls, "ca_pem", lambda: b"-----BEGIN CERTIFICATE-----\nAA==\n")
    kid = _login(client, "ui23_kid", "kid")
    r = client.get("/api/network/https/ca", headers=kid)
    assert r.status_code == 200 and r.content.startswith(b"-----BEGIN CERTIFICATE-----")


def test_the_old_tokens_file_is_only_the_builtin_admins(client, monkeypatch):
    """23e: a second administrator with no tokens of their own does not see the built-in admin's."""
    from backend.api import system as system_api

    legacy = {"t1": {"name": "old script", "masked_token": "zat_...x1", "scopes": ["*"], "created": 1}}
    monkeypatch.setattr(system_api, "load_tokens", lambda: legacy)
    other = _login(client, "ui23_admin2", "superadmin")
    r = client.get("/api/tokens", headers=other)
    assert r.status_code == 200, r.text
    assert r.json() == []
    assert system_api._BUILTIN_ADMIN_ID == "admin-00000000-0000-0000-0000-000000000001"


def test_a_name_with_no_account_is_not_kept(client, monkeypatch):
    """23g: what was typed in the name field may be a password: an unknown name is not logged."""
    from backend.api import auth as auth_api

    seen = []
    monkeypatch.setattr(auth_api, "log_security_event", lambda kind, status, **kw: seen.append((kind, kw)))
    r = client.post("/api/auth/login", json={"username": "Hunter2-typed-here", "password": "x"})
    assert r.status_code == 401
    failures = [kw for kind, kw in seen if kind == "auth.login.failure"]
    assert failures and failures[-1]["actor_username"] == auth_api.NO_SUCH_ACCOUNT
    assert all("Hunter2" not in str(kw.get("actor_username")) for _, kw in seen)


def test_syslog_values_are_cut_before_escaping_and_keep_to_one_line():
    """23h: a cut never leaves a lone backslash, and a line break can't start a forged record."""
    from backend.services.syslog_forward import _sd_value, format_5424

    cut = _sd_value("a" * 499 + "]")
    assert cut.endswith("a\\]") and len(cut) == 501
    assert "\n" not in _sd_value("one\r\ntwo") and "\r" not in _sd_value("one\r\ntwo")
    line = format_5424({"source": "security", "kind": "x", "text": "first\r\n<13>1 forged"}, "nas")
    assert b"\r" not in line and b"\n" not in line


def test_a_weak_password_says_how_it_was_said(client, auth_headers):
    """OS9-UI-18: the refusal carries its key, so the page shows it in the reader's language."""
    from backend.password_policy import password_problem, said_of

    problem = password_problem("a")
    assert said_of(problem)["text"]["msg_key"] == "srv.pw_too_short"
    assert said_of("a plain sentence") == {}
    r = client.post("/api/users", json={"username": "ui23_weak", "password": "password"}, headers=auth_headers)
    assert r.status_code == 400 and r.json()["error"] == "weak_password"
    assert r.json()["text"]["msg_key"] in ("srv.pw_too_short", "srv.pw_common")
