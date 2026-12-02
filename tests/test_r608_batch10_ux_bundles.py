"""Batch 10 (r608) tests: official cloudflared template, server-side OIDC env staging (no plaintext secret leak)."""

from __future__ import annotations


def test_cloudflared_template_registered_in_catalog():
    from backend.services import app_catalog

    tpl = app_catalog.get_catalog_app("cloudflared")
    assert tpl is not None
    assert tpl["image"] == "cloudflare/cloudflared:latest"
    assert "TUNNEL_TOKEN" in (tpl.get("env") or {})
    assert tpl.get("command") == ["tunnel", "--no-autoupdate", "run"]


def test_pending_sso_env_staged_server_side_and_consumed_once():
    from backend.services import consumer_bundles

    consumer_bundles._store_pending_sso_env("immich", {"OAUTH_CLIENT_ID": "cid-1", "OAUTH_CLIENT_SECRET": "sec-1"})
    first = consumer_bundles.consume_pending_sso_env("immich")
    assert first == {"OAUTH_CLIENT_ID": "cid-1", "OAUTH_CLIENT_SECRET": "sec-1"}
    # Single-use consumption
    assert consumer_bundles.consume_pending_sso_env("immich") == {}


def test_r608_diffcov_pending_sso_merge_and_multipool_share_discovery(tmp_path, monkeypatch):
    import os

    from backend.services import app_catalog, consumer_bundles

    # Edge cases on empty app_id / empty env
    consumer_bundles._store_pending_sso_env("", {})
    assert consumer_bundles.consume_pending_sso_env("") == {}
    assert app_catalog._merge_pending_bundle_sso("nextcloud", None) is None

    # Merge pending SSO env into app config
    consumer_bundles._store_pending_sso_env("nextcloud", {"OIDC_CLIENT_SECRET": "topsecret"})
    merged = app_catalog._merge_pending_bundle_sso("nextcloud", {"id": "nextcloud", "env": {"TZ": "UTC"}})
    assert merged is not None
    assert merged["env"]["OIDC_CLIENT_SECRET"] == "topsecret"
    assert merged["env"]["TZ"] == "UTC"
    # Second consume is empty (single-use)
    assert app_catalog._merge_pending_bundle_sso("nextcloud", {"id": "nextcloud", "env": {}}) == {
        "id": "nextcloud",
        "env": {},
    }

    # Multi-pool /mnt/storage discovery when pool_root is not passed
    fake_storage = tmp_path / "storage"
    pool_a = fake_storage / "tank"
    pool_a.mkdir(parents=True)
    orig_isdir = os.path.isdir
    orig_listdir = os.listdir

    monkeypatch.setattr(
        os.path,
        "isdir",
        lambda p: True if p == "/mnt/storage" else orig_isdir(p.replace("/mnt/storage", str(fake_storage))),
    )
    monkeypatch.setattr(
        os, "listdir", lambda p: orig_listdir(str(fake_storage)) if p == "/mnt/storage" else orig_listdir(p)
    )
    monkeypatch.setattr(
        "backend.fsutil.resolve_within",
        lambda target, root: str(target).replace("/mnt/storage", str(fake_storage)),
    )

    share_path, created = consumer_bundles._ensure_recommended_share("Photos", pool_root="")
    assert share_path.endswith("Photos")
    assert created is True
