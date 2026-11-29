"""Regression tests for Batch 4.1 (r566): consumer outcome bundles & generic Pocket ID SSO registry."""

from __future__ import annotations

from backend.services import app_sso, consumer_bundles


def test_app_sso_redirects_for_immich_jellyfin_nextcloud() -> None:
    assert app_sso.supports_sso("immich") is True
    assert app_sso.supports_sso("jellyfin") is True
    assert app_sso.supports_sso("nextcloud") is True
    assert app_sso.supports_sso("unknown") is False

    im = app_sso.describe_sso("immich", base_url="https://photos.example.com/", provider_ready=True)
    assert im["supported"] is True and im["provider_ready"] is True
    assert "app.immich:///oauth-callback" in im["redirect_uris"]
    assert "https://photos.example.com/auth/login" in im["redirect_uris"]

    jf = app_sso.describe_sso("jellyfin", base_url="https://tv.example.com")
    assert "https://tv.example.com/sso/OID/redirect/kiboto" in jf["redirect_uris"]

    nc = app_sso.describe_sso("nextcloud", base_url="https://drive.example.com")
    assert "https://drive.example.com/apps/user_oidc/code" in nc["redirect_uris"]

    assert app_sso.describe_sso("unknown")["supported"] is False
    assert app_sso.redirect_uris("unknown", "https://x") == []
    assert app_sso.redirect_uris("immich", "") == ["app.immich:///oauth-callback"]


def test_consumer_bundles_reflect_installed_containers_and_sso() -> None:
    bundles = consumer_bundles.list_bundles(
        installed_names={"immich-server", "jellyfin"},
        oidc_ready=True,
        base_url="https://nas.example.com",
    )
    by_id = {b["id"]: b for b in bundles}
    assert set(by_id) == {"replace_google_photos", "home_cinema", "private_drive", "protect_home_pcs"}
    assert by_id["replace_google_photos"]["installed"] is True
    assert by_id["home_cinema"]["installed"] is True
    assert by_id["private_drive"]["installed"] is False
    assert by_id["protect_home_pcs"]["installed"] is False
    assert by_id["replace_google_photos"]["sso_ready"] is True


def test_get_consumer_bundles_endpoint(monkeypatch) -> None:
    from backend.api.catalog import get_consumer_bundles

    monkeypatch.setattr(consumer_bundles, "_installed_app_names", lambda: {"urbackup"})
    monkeypatch.setattr(consumer_bundles, "_oidc_ready", lambda: False)
    res = get_consumer_bundles()
    assert res["status"] == "ok"
    assert len(res["bundles"]) == 4
    by_id = {b["id"]: b for b in res["bundles"]}
    assert by_id["protect_home_pcs"]["installed"] is True


def test_consumer_bundles_helper_paths(monkeypatch) -> None:
    from backend.hardware import docker_stats
    from backend.services import oidc

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: [{"name": "/Immich"}, "skip"])
    assert "immich" in consumer_bundles._installed_app_names()

    monkeypatch.setattr(docker_stats, "read_docker_containers", lambda: (_ for _ in ()).throw(OSError("no docker")))
    assert consumer_bundles._installed_app_names() == set()

    monkeypatch.setattr(oidc, "load_config", lambda: {"enabled": True, "issuer_url": "https://id.example.com"})
    assert consumer_bundles._oidc_ready() is True

    monkeypatch.setattr(oidc, "load_config", lambda: (_ for _ in ()).throw(RuntimeError("bad")))
    assert consumer_bundles._oidc_ready() is False
