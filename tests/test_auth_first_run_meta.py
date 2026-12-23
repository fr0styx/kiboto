"""Tests for public hostname and built-in login background hints in GET /api/auth/first-run."""

from __future__ import annotations

import json

import backend.config as config
from backend.api import auth as auth_api
from backend.services import host_basics, identity, nas_name


def test_login_hostname_prefers_identity_server_name(monkeypatch):
    monkeypatch.setattr(identity, "get_identity", lambda: {"server_name": "Studio NAS"})
    monkeypatch.setattr(host_basics, "host_name", lambda: "ignored-host")
    monkeypatch.setattr(nas_name, "config", lambda: {"enabled": True, "name": "box"})
    assert auth_api._login_hostname() == "Studio NAS"


def test_login_hostname_uses_host_name_and_skips_docker_container_ids(monkeypatch):
    monkeypatch.setattr(identity, "get_identity", lambda: {"server_name": ""})
    monkeypatch.setattr(host_basics, "host_name", lambda: "my-lab-nas")
    monkeypatch.setattr(nas_name, "config", lambda: {"enabled": True, "name": "kiboto"})
    assert auth_api._login_hostname() == "my-lab-nas"

    # 12-hex Docker container ID should be skipped in favor of enabled nas_name
    monkeypatch.setattr(host_basics, "host_name", lambda: "a1b2c3d4e5f6")
    assert auth_api._login_hostname() == "kiboto.local"

    # localhost should also be skipped; disabled nas_name yields empty string
    monkeypatch.setattr(host_basics, "host_name", lambda: "localhost")
    monkeypatch.setattr(nas_name, "config", lambda: {"enabled": False, "name": "kiboto"})
    assert auth_api._login_hostname() == ""


def test_login_hostname_handles_provider_errors(monkeypatch):
    def boom():
        raise OSError("boom")

    monkeypatch.setattr(identity, "get_identity", boom)
    monkeypatch.setattr(host_basics, "host_name", boom)
    monkeypatch.setattr(nas_name, "config", boom)
    assert auth_api._login_hostname() == ""


def test_login_bg_url_allows_only_builtin_presets(monkeypatch, tmp_path):
    cfg = tmp_path / "wallpaper_config.json"
    monkeypatch.setattr(config, "WALLPAPER_CONFIG_FILE", str(cfg))

    # No config file yet
    assert auth_api._login_bg_url() == ""

    # Built-in SVG preset
    cfg.write_text(json.dumps({"active": "preset:gradient-lagoon-silk"}), encoding="utf-8")
    assert auth_api._login_bg_url() == "/wallpapers/gradient-lagoon-silk.svg"

    # Built-in WebP preset
    cfg.write_text(json.dumps({"active": "preset:scenic-alpine-lake"}), encoding="utf-8")
    assert auth_api._login_bg_url() == "/wallpapers/scenic-alpine-lake.webp"

    # Private/uploaded or shared user photos must NEVER be exposed on public login endpoint
    for private_val in ("mine:family.jpg", "shared:vacation.jpg", "custom.jpg", "none", "preset:../secret"):
        cfg.write_text(json.dumps({"active": private_val}), encoding="utf-8")
        assert auth_api._login_bg_url() == ""


def test_first_run_state_returns_hostname_and_login_bg(monkeypatch, tmp_path):
    from backend import first_run

    cfg = tmp_path / "wallpaper_config.json"
    cfg.write_text(json.dumps({"active": "preset:scenic-pine-fjord"}), encoding="utf-8")
    monkeypatch.setattr(config, "WALLPAPER_CONFIG_FILE", str(cfg))
    monkeypatch.setattr(identity, "get_identity", lambda: {"server_name": "Home Vault"})
    monkeypatch.setattr(first_run, "waiting", lambda: False)
    monkeypatch.setattr(first_run, "where", lambda: "file")

    out = auth_api.first_run_state()
    assert out == {
        "waiting": False,
        "where": "file",
        "hostname": "Home Vault",
        "login_bg": "/wallpapers/scenic-pine-fjord.webp",
    }
