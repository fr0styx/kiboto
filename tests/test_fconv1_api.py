"""The routes of encrypting a shared folder by copying and of open at start (fconv-1): administrators
only, refusals told apart, starting, switching over and open at start in the security log with no
secret, and the share list showing it to administrators only."""

from types import SimpleNamespace

import pytest

from backend.services import encrypted_shares, folder_convert, folder_zfs_shares

PASSWORD = "correct horse battery"


@pytest.fixture
def events(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "backend.users_db.log_security_event", lambda event, outcome, **kw: seen.append((event, outcome, kw))
    )
    return seen


@pytest.fixture
def den():
    """Someone who may unlock folders and write files, but does not manage shared folders."""
    import app as app_module
    from backend.auth import AuthenticatedPrincipal, get_current_principal

    who = AuthenticatedPrincipal(username="den", role_id="custom", scopes=["files:write", "shares:read"])
    app_module.app.dependency_overrides[get_current_principal] = lambda: who
    yield who
    app_module.app.dependency_overrides.pop(get_current_principal, None)


def test_every_route_is_for_administrators_who_manage_shares(client, auth_headers, den, monkeypatch):
    called = []
    monkeypatch.setattr(folder_convert, "status", lambda name: called.append(name))
    base = "/api/storage/shares/Family"
    assert client.get(f"{base}/encrypt-copy").status_code == 403
    for path in ("check", "start", "continue", "switch", "cancel", "keep"):
        assert client.post(f"{base}/encrypt-copy/{path}", json={"password": PASSWORD}).status_code == 403
    assert client.delete(f"{base}/encrypt-copy").status_code == 403
    assert client.post(f"{base}/open-at-start", json={"on": True, "secret": PASSWORD}).status_code == 403
    assert not called


def test_the_routes_call_the_service_and_log_start_and_switch_without_the_password(
    client, auth_headers, events, monkeypatch
):
    calls = []

    def fake(name, answer):
        monkeypatch.setattr(folder_convert, name, lambda *a: calls.append((name, a)) or answer)

    fake("status", None)
    fake("start_check", {"state": "measuring"})
    fake("begin", {"name": "Family", "recovery_key": "ABCD-EFGH"})
    fake("go_on", {"state": "copying"})
    fake("switch", {"state": "switching"})
    fake("cancel", {"stopping": True})
    fake("keep_copy", {"kept_as": "Family-encrypted"})
    fake("dismiss", True)
    base = "/api/storage/shares/Family/encrypt-copy"
    h = auth_headers
    assert client.get(base, headers=h).json() == {"state": ""}
    assert client.post(f"{base}/check", headers=h).json() == {"state": "measuring"}
    started = client.post(f"{base}/start", headers=h, json={"password": PASSWORD}).json()
    assert started["recovery_key"] == "ABCD-EFGH"
    assert client.post(f"{base}/continue", headers=h, json={"secret": "pw"}).json() == {"state": "copying"}
    assert client.post(f"{base}/switch", headers=h).json() == {"state": "switching"}
    assert client.post(f"{base}/cancel", headers=h).json() == {"stopping": True}
    assert client.post(f"{base}/keep", headers=h).json() == {"kept_as": "Family-encrypted"}
    assert client.delete(base, headers=h).json() == {"dismissed": True}
    assert [c[0] for c in calls] == [
        "status",
        "start_check",
        "begin",
        "go_on",
        "switch",
        "cancel",
        "keep_copy",
        "dismiss",
    ]
    assert calls[2][1][1] == PASSWORD and calls[3][1][2] == "pw"
    assert [(e[0], e[1]) for e in events] == [
        ("storage.share_encrypt_started", "success"),
        ("storage.share_encrypt_switched", "success"),
    ]
    assert PASSWORD not in str(events)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        (folder_convert.ConvertError("guests", "guests"), 409),
        (folder_convert.ConvertError("busy", "busy_other"), 409),
        (folder_convert.ConvertError("wrong", "wrong_secret"), 403),
        (encrypted_shares.EncryptedShareError("Too many", "rate_limited"), 429),
        (KeyError("Family"), 404),
        (ValueError("Use at least 12 characters"), 400),
    ],
)
def test_refusals_are_told_apart_and_a_refused_start_is_logged(
    client, auth_headers, events, monkeypatch, error, status
):
    def refuse(*a):
        raise error

    monkeypatch.setattr(folder_convert, "begin", refuse)
    monkeypatch.setattr(folder_convert, "start_check", refuse)
    r = client.post("/api/storage/shares/Family/encrypt-copy/start", headers=auth_headers, json={"password": PASSWORD})
    assert r.status_code == status
    assert events[-1][:2] == ("storage.share_encrypt_started", "failure")
    r = client.post("/api/storage/shares/Family/encrypt-copy/check", headers=auth_headers)
    assert r.status_code == status
    if isinstance(error, folder_convert.ConvertError):
        assert f"encconv_{error.key}" in r.text


def test_open_at_start_needs_a_secret_to_turn_on_and_is_logged(client, auth_headers, events, monkeypatch):
    monkeypatch.setattr(folder_zfs_shares, "path_of", lambda share: "/srv/pools/tank/Vault" if share == "Vault" else "")
    monkeypatch.setattr(
        "backend.services.folder_zfs_state.folders", lambda: {"/srv/pools/tank/Vault": {"people": ["sam"]}}
    )
    seen = []
    monkeypatch.setattr(
        folder_zfs_shares, "set_open_at_start", lambda n, s, on: seen.append((n, s, on)) or {"open_at_start": on}
    )
    url = "/api/storage/shares/Vault/open-at-start"
    assert client.post(url, headers=auth_headers, json={"on": True}).status_code == 400
    assert client.post(url, headers=auth_headers, json={"on": True, "secret": PASSWORD}).json()["open_at_start"]
    assert client.post(url, headers=auth_headers, json={"on": False, "secret": "ignored"}).status_code == 200
    assert seen == [("Vault", PASSWORD, True), ("Vault", "", False)]
    assert [e[0] for e in events] == ["storage.encrypted_share_open_at_start"] * 2
    assert PASSWORD not in str(events)


def test_the_share_list_shows_conversions_to_administrators_only(monkeypatch):
    from backend.api import storage
    from backend.auth import AuthenticatedPrincipal

    shares = [SimpleNamespace(name="Family", model_dump=lambda: {"name": "Family"})]
    adapter = SimpleNamespace(
        list_shares=lambda: shares,
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        get_platform_type=lambda: SimpleNamespace(value="generic_linux"),
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    monkeypatch.setattr(storage, "_opens_private_folders", lambda: {})
    rows = storage.get_storage_shares(AuthenticatedPrincipal(scopes=["shares:read"]))["shares"]
    assert "conversion" not in rows[0]
    rows = storage.get_storage_shares(AuthenticatedPrincipal(scopes=["shares:manage"]))["shares"]
    assert rows[0]["conversion"] == {"state": ""}
