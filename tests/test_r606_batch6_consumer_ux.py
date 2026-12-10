"""Batch 6 (r606) tests: multi-app outcome bundle preparation, recommended share creation, and zero-copy-paste OIDC."""

from __future__ import annotations

import pytest


def test_prepare_bundle_creates_share_queues_all_apps_and_never_touches_sign_in(tmp_path, monkeypatch):
    """Preparing a pack makes its folder and the app queue only: it never makes, replaces or
    copies a sign-in client (Kiboto's own OIDC secret least of all) into an app."""
    from backend.services import consumer_bundles, family_signin, oidc

    monkeypatch.setattr(family_signin, "status", lambda: {"enabled": True, "running": True})
    monkeypatch.setattr(family_signin, "connect_app", lambda *a, **k: pytest.fail("a sign-in client was replaced"))
    monkeypatch.setattr(oidc, "load_config", lambda: pytest.fail("Kiboto's own OIDC client was read"))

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
    assert "sso_wired" not in res and "sso_env" not in res
    assert not hasattr(consumer_bundles, "consume_pending_sso_env")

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
