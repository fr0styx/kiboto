"""Batch 10 (r608) tests: official cloudflared template, server-side OIDC env staging (no plaintext secret leak)."""

from __future__ import annotations

import pytest


def test_cloudflared_template_registered_in_catalog():
    from backend.services import app_catalog

    tpl = app_catalog.get_catalog_app("cloudflared")
    assert tpl is not None
    assert tpl["image"].startswith("cloudflare/cloudflared:latest@sha256:")  # pinned like every catalog image
    assert "TUNNEL_TOKEN" in (tpl.get("env") or {}) and tpl["ask_env"] == ["TUNNEL_TOKEN"]
    assert tpl.get("command") == ["tunnel", "--no-autoupdate", "run"]
    assert tpl["webui_path"] is None and tpl["no_port"] is True


def test_a_tunnel_publishes_no_port():
    from backend.services import app_catalog

    tpl = app_catalog.get_catalog_app("cloudflared")
    assert app_catalog._port_bindings(tpl, 2000) == ({}, {})
    compose = app_catalog.generate_compose_for_app("cloudflared", 2000, "/mnt/user/appdata", "cloudflared")
    assert "ports:" not in compose["compose_yaml"] and "2000" not in compose["compose_yaml"]


def test_the_token_is_asked_for_and_nothing_else_is_taken():
    from backend.services import app_catalog

    tpl = app_catalog.get_catalog_app("cloudflared")
    app, missing = app_catalog.with_asked_env(tpl, None)
    assert missing == ["TUNNEL_TOKEN"]
    app, missing = app_catalog.with_asked_env(tpl, {"TUNNEL_TOKEN": " eyJ-token ", "PATH": "/evil"})
    assert missing == [] and app["env"]["TUNNEL_TOKEN"] == "eyJ-token" and "PATH" not in app["env"]
    _, missing = app_catalog.with_asked_env(tpl, {"TUNNEL_TOKEN": "a\nservices: {}"})  # one line only
    assert missing == ["TUNNEL_TOKEN"]
    plain = app_catalog.get_catalog_app("grafana")
    assert app_catalog.with_asked_env(plain, {"X": "y"}) == (plain, [])


def test_installing_a_tunnel_without_its_token_is_refused_before_anything_is_made(monkeypatch):
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "app_dir_for", lambda *a, **k: pytest.fail("a folder was made"))
    events = list(app_catalog.stream_deploy_catalog_app("cloudflared", storage_root="/mnt/user/appdata"))
    assert events[-1]["step"] == "error" and "TUNNEL_TOKEN" in events[-1]["message"]


def test_the_install_window_learns_what_to_ask_for(monkeypatch):
    from backend.services import app_catalog

    monkeypatch.setattr(app_catalog, "_docker_request", lambda *a, **k: (404, {}))
    res = app_catalog.resolve_app_port_conflict("cloudflared")
    assert res["ask_env"] == ["TUNNEL_TOKEN"] and res["conflict_detected"] is False


def test_the_deploy_route_passes_only_the_asked_env(client, auth_headers, monkeypatch):
    from backend.services import app_catalog

    seen = {}

    def fake(app_id, **kw):
        seen.update(kw)
        yield {"step": "done", "percent": 100, "message": "ok", "done": True}

    monkeypatch.setattr(app_catalog, "stream_deploy_catalog_app", fake)
    body = {"storage_root": "/mnt/user/appdata", "env": {"TUNNEL_TOKEN": "tok"}}
    r = client.post("/api/docker/catalog/cloudflared/deploy", json=body, headers=auth_headers)
    assert r.status_code == 200 and seen["env"] == {"TUNNEL_TOKEN": "tok"}
    big = {"storage_root": "/mnt/user/appdata", "env": {f"K{i}": "v" for i in range(9)}}
    assert client.post("/api/docker/catalog/cloudflared/deploy", json=big, headers=auth_headers).status_code == 422


def test_an_install_gets_no_sign_in_env_from_a_pack(monkeypatch):
    from backend.services import app_catalog

    assert not hasattr(app_catalog, "_merge_pending_bundle_sso")


def test_the_pack_folder_goes_into_the_pool_not_into_another_share(tmp_path, monkeypatch):
    from backend import config
    from backend.services import consumer_bundles

    pool = tmp_path / "storage"
    (pool / "Backups").mkdir(parents=True)  # a share that is there already
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    share_path, created = consumer_bundles._ensure_recommended_share("Photos", pool_root="")
    assert created is True and share_path == str(pool / "Photos")
    assert not (pool / "Backups" / "Photos").exists()
    assert consumer_bundles._ensure_recommended_share("../x") == ("", False)
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path / "missing"))
    assert consumer_bundles._ensure_recommended_share("Photos") == ("", False)
