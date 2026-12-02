"""Batch 6 (r606) tests: multi-app outcome bundle preparation, recommended share creation, and zero-copy-paste OIDC."""

from __future__ import annotations

import pytest


def test_app_sso_build_oidc_env_for_supported_apps():
    from backend.services import app_sso

    immich_env = app_sso.build_oidc_env(
        "immich", issuer="https://id.example.com/", client_id="cid-1", client_secret="sec-1"
    )
    assert immich_env["OAUTH_ENABLED"] == "true"
    assert immich_env["OAUTH_ISSUER_URL"] == "https://id.example.com"
    assert immich_env["OAUTH_CLIENT_ID"] == "cid-1"

    nc_env = app_sso.build_oidc_env(
        "nextcloud", issuer="https://id.example.com", client_id="cid-2", client_secret="sec-2"
    )
    assert nc_env["KIBOTO_OIDC_ISSUER"] == "https://id.example.com"
    assert nc_env["KIBOTO_OIDC_CLIENT_ID"] == "cid-2"

    jf_env = app_sso.build_oidc_env(
        "jellyfin", issuer="https://id.example.com", client_id="cid-3", client_secret="sec-3"
    )
    assert jf_env["KIBOTO_OIDC_CLIENT_ID"] == "cid-3"

    assert app_sso.build_oidc_env("unknown", issuer="https://id.example.com", client_id="c", client_secret="s") == {}
    assert app_sso.build_oidc_env("immich", issuer="", client_id="c", client_secret="s") == {}


def test_prepare_bundle_creates_share_queues_all_apps_and_wires_oidc(tmp_path, monkeypatch):
    from backend.services import consumer_bundles, family_signin, oidc

    monkeypatch.setattr(family_signin, "status", lambda: {"enabled": True, "running": True})
    monkeypatch.setattr(
        family_signin,
        "connect_app",
        lambda app, actor="": {"issuer": "https://id.home.ts.net", "client_id": f"{app}-id", "client_secret": "s3cr3t"},
    )
    monkeypatch.setattr(oidc, "load_config", lambda: {"enabled": False, "issuer": ""})

    assert consumer_bundles._oidc_ready() is True

    res = consumer_bundles.prepare_bundle(
        "private_drive",
        actor="admin",
        admin_email="admin@home.local",
        installed_names=set(),
        pool_root=str(tmp_path),
    )
    assert res["ok"] is True
    assert res["bundle_id"] == "private_drive"
    assert res["apps"] == ["nextcloud", "syncthing"]
    assert res["missing_apps"] == ["nextcloud", "syncthing"]
    assert res["share_created"] is True
    assert (tmp_path / "Documents").is_dir()
    assert res["sso_wired"] == ["nextcloud"]
    assert "sso_env" not in res
    assert res["sso_server_staged"] is True
    staged = consumer_bundles.consume_pending_sso_env("nextcloud")
    assert staged["KIBOTO_OIDC_CLIENT_ID"] == "nextcloud-id"

    # Second run does not recreate existing folder and omits already-installed apps
    res2 = consumer_bundles.prepare_bundle(
        "private_drive",
        installed_names={"nextcloud"},
        pool_root=str(tmp_path),
    )
    assert res2["share_created"] is False
    assert res2["missing_apps"] == ["syncthing"]

    with pytest.raises(ValueError):
        consumer_bundles.prepare_bundle("nonexistent_pack")


def test_oidc_ready_uses_real_issuer_key(monkeypatch):
    from backend.services import consumer_bundles, family_signin, oidc

    monkeypatch.setattr(oidc, "load_config", lambda: {"enabled": True, "issuer": "https://auth.example.com"})
    monkeypatch.setattr(family_signin, "status", lambda: {"enabled": False, "running": False})
    assert consumer_bundles._oidc_ready() is True


def test_prepare_consumer_bundle_api_endpoint(monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from backend.api.catalog import prepare_consumer_bundle
    from backend.services import consumer_bundles

    monkeypatch.setattr(
        consumer_bundles,
        "prepare_bundle",
        lambda bid, **kw: {
            "ok": True,
            "bundle_id": bid,
            "apps": ["nextcloud", "syncthing"],
            "missing_apps": ["nextcloud", "syncthing"],
        },
    )
    out = prepare_consumer_bundle("private_drive", principal=SimpleNamespace(username="admin", email="a@b.c"))
    assert out["status"] == "ok" and out["bundle_id"] == "private_drive"

    monkeypatch.setattr(consumer_bundles, "prepare_bundle", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad")))
    with pytest.raises(HTTPException) as exc:
        prepare_consumer_bundle("bad", principal=SimpleNamespace(username="admin", email=""))
    assert exc.value.status_code == 404
