from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from backend import __version__, legacy_names
from backend.api.system import _is_newer_version, _parse_version


def test_version_parsing_and_comparison():
    assert _parse_version("1.5.0") == [1, 5, 0]
    assert _parse_version("v1.5.0") == [1, 5, 0]
    assert _parse_version("v2.0") == [2, 0]

    assert _is_newer_version("1.5.1", "1.5.0") is True
    assert _is_newer_version("1.6.0", "1.5.0") is True
    assert _is_newer_version("2.0.0", "1.5.0") is True
    assert _is_newer_version("1.5.0", "1.5.0") is False
    assert _is_newer_version("1.4.3", "1.5.0") is False


def test_get_system_about_endpoint(client, auth_headers):
    resp = client.get("/api/system/about", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["name"] == "Kiboto Workbench"
    assert data["version"] == __version__
    assert data["tag"] == f"v{__version__}"
    assert data["release_channel"] == "stable"
    assert "chassis_model" in data
    assert "chassis_slug" in data
    assert "hostname" in data
    assert "platform" in data
    assert "python_version" in data
    assert "uptime_secs" in data


def test_check_system_updates_up_to_date(client, auth_headers):
    mock_gh_response = {
        "tag_name": f"v{__version__}",
        "name": f"Release v{__version__}",
        "html_url": f"https://github.com/fr0styx/kiboto/releases/tag/v{__version__}",
        "published_at": "2026-10-08T20:00:00Z",
        "body": "Latest release notes",
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = mock_gh_response

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_resp
        resp = client.get("/api/system/updates?force=true", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["current_version"] == __version__
        assert data["update_available"] is False
        assert data["latest_tag"] == f"v{__version__}"


def test_check_system_updates_newer_available(client, auth_headers):
    mock_gh_response = {
        "tag_name": "v9.9.9",
        "name": "Release v9.9.9",
        "html_url": "https://github.com/fr0styx/kiboto/releases/tag/v9.9.9",
        "published_at": "2026-10-09T00:00:00Z",
        "body": "Exciting new features in v9.9.9",
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = mock_gh_response

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_resp
        resp = client.get("/api/system/updates?force=true", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["current_version"] == __version__
        assert data["update_available"] is True
        assert data["latest_tag"] == "v9.9.9"
        assert data["release_name"] == "Release v9.9.9"
        assert "Exciting new features" in data["release_notes"]


def test_check_system_updates_edge_channel(client, auth_headers):
    mock_gh_commit = {
        "sha": "9abc1234567890abcdef",
        "commit": {
            "message": "feat(core): high velocity storage metrics\nDetailed body...",
            "author": {
                "name": "fr0styx",
                "date": "2026-10-13T21:00:00Z",
            },
        },
    }
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = mock_gh_commit

    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = mock_resp
        resp = client.get("/api/system/updates?force=true&channel=edge", headers=auth_headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["channel"] == "edge"
        assert data["latest_version"] == "9abc123"
        assert "9abc123" in data["latest_tag"]
        assert "high velocity storage metrics" in data["release_name"]


@pytest.mark.parametrize("channel", ["stable", "preview", "edge"])
@pytest.mark.parametrize("remote", [None, "sha256:" + "1" * 64])
@pytest.mark.parametrize("message", ["", "   ", "private upstream details"])
def test_failed_version_lookup_never_offers_an_update(client, auth_headers, channel, remote, message):
    with (
        patch("httpx.AsyncClient.get", side_effect=httpx.ReadTimeout(message)),
        patch("backend.api.system._registry_digest", return_value=remote),
        patch("backend.api.system._running_repo_digests", return_value=["sha256:" + "0" * 64]),
    ):
        resp = client.get(f"/api/system/updates?force=true&channel={channel}", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["channel"] == channel
    assert data["error"] and data["error"].strip()
    assert "private upstream details" not in resp.text
    assert data["update_available"] is False


@pytest.mark.parametrize("channel", ["stable", "preview", "edge"])
def test_failed_refresh_cannot_replay_a_cached_success(client, auth_headers, channel, monkeypatch, tmp_path):
    import time

    from backend import config
    from backend.api import system
    from backend.services import console_screen, machine_screen

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(system, "_last_update_check", {})
    sha = "a" * 40
    current = httpx.Response(200, json={"tag_name": f"v{__version__}", "sha": sha, "commit": {}})
    url = f"/api/system/updates?channel={channel}"
    with (
        patch("backend.api.system._get_current_build_info", return_value={"commit": sha}),
        patch("backend.api.system._preview_commit", return_value=(200, sha)),
        patch("httpx.AsyncClient.get", side_effect=[current, httpx.ReadTimeout(""), httpx.ReadTimeout(""), current]),
        patch("backend.api.system._registry_digest", return_value=None),
        patch("backend.api.system._running_repo_digests", return_value=[]),
    ):
        assert client.get(url, headers=auth_headers).json()["error"] is None
        for force in ("true", "false"):
            result = client.get(f"{url}&force={force}", headers=auth_headers).json()
            assert result["error"]
            assert "check failed" in console_screen.updates_line(str(tmp_path))
            assert machine_screen.update_words(time.time()) == ""
        assert client.get(url, headers=auth_headers).json()["error"] is None
        assert "up to date" in console_screen.updates_line(str(tmp_path))
        assert machine_screen.update_words(time.time()) == ", up to date"


@pytest.mark.parametrize("channel", ["stable", "preview"])
def test_digest_mismatch_does_not_stick_in_cache_and_screens_recover(
    client, auth_headers, channel, monkeypatch, tmp_path
):
    import time

    from backend import config
    from backend.api import system
    from backend.services import console_screen, machine_screen

    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(system, "_last_update_check", {})
    sha = "b" * 40
    remote_digest = "sha256:" + "1" * 64
    other_digest = "sha256:" + "2" * 64
    release = httpx.Response(200, json={"tag_name": "v9.9.9", "sha": sha, "commit": {}})
    url = f"/api/system/updates?channel={channel}"
    with (
        patch("backend.api.system._get_current_build_info", return_value={"commit": "a" * 40}),
        patch("backend.api.system._preview_commit", return_value=(200, sha)),
        patch("backend.api.system._running_is_newer", return_value=False),
        patch("httpx.AsyncClient.get", side_effect=[release, release]),
        patch(
            "backend.api.system._registry_digest",
            side_effect=[remote_digest, other_digest, remote_digest, remote_digest],
        ),
        patch("backend.api.system._running_repo_digests", return_value=["sha256:" + "0" * 64]),
    ):
        failed = client.get(f"{url}&force=true", headers=auth_headers).json()
        assert failed["error"] == "release_unavailable" and failed["update_available"] is False
        assert "check failed" in console_screen.updates_line(str(tmp_path))
        assert machine_screen.update_words(time.time()) == ""

        recovered = client.get(f"{url}&force=false", headers=auth_headers).json()
        assert recovered["error"] is None and recovered["update_available"] is True
        assert "is ready" in console_screen.updates_line(str(tmp_path))
        assert machine_screen.update_words(time.time()) == ", an update is ready"


def test_apply_system_update_endpoint(client, auth_headers):
    with (
        patch("backend.services.container_mutator.pull_container_image") as mock_pull,
        patch("backend.services.self_updater.spawn_self_updater", return_value=True) as mock_spawn,
        patch("backend.api.system._local_repo_digests", return_value=["sha256:" + "0" * 64]),
        # the machine's own Docker and folders stay out of it (a pulled image's version label; a data
        # folder under a link, as macOS's temporary folders are)
        patch("backend.api.system._image_version_label", return_value=""),
        patch("backend.services.lxc_host.companion_records", return_value=[]),
        patch("os.path.exists", return_value=True),
    ):
        resp = client.post(
            "/api/system/updates/apply",
            json={"channel": "edge", "target_image": f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "restarting"
        assert data["auto_restarting"] is True
        assert data["target_image"] == f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge"
        mock_pull.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge", 300.0)
        mock_spawn.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge", "kiboto", 2.5)


def test_apply_system_update_edge_channel_defaults_to_edge_tag(client, auth_headers):
    with (
        patch("backend.services.container_mutator.pull_container_image") as mock_pull,
        patch("backend.services.self_updater.spawn_self_updater", return_value=True) as mock_spawn,
        patch("backend.api.system._local_repo_digests", return_value=["sha256:" + "0" * 64]),
        # the machine's own Docker and folders stay out of it (a pulled image's version label; a data
        # folder under a link, as macOS's temporary folders are)
        patch("backend.api.system._image_version_label", return_value=""),
        patch("backend.services.lxc_host.companion_records", return_value=[]),
        patch("os.path.exists", return_value=True),
    ):
        resp = client.post(
            "/api/system/updates/apply",
            json={"channel": "edge"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["target_image"] == f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge"
        mock_pull.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge", 300.0)
        mock_spawn.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:edge", "kiboto", 2.5)


def test_apply_system_update_stable_channel_defaults_to_latest_tag(client, auth_headers):
    with (
        patch("backend.services.container_mutator.pull_container_image") as mock_pull,
        patch("backend.services.self_updater.spawn_self_updater", return_value=True) as mock_spawn,
        patch("backend.api.system._local_repo_digests", return_value=["sha256:" + "0" * 64]),
        # the machine's own Docker and folders stay out of it (a pulled image's version label; a data
        # folder under a link, as macOS's temporary folders are)
        patch("backend.api.system._image_version_label", return_value=""),
        patch("backend.services.lxc_host.companion_records", return_value=[]),
        patch("os.path.exists", return_value=True),
    ):
        resp = client.post(
            "/api/system/updates/apply",
            json={"channel": "stable"},
            headers=auth_headers,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["target_image"] == f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:latest"
        mock_pull.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:latest", 300.0)
        mock_spawn.assert_called_once_with(f"ghcr.io/{legacy_names.OLD_IMAGE_REPO}:latest", "kiboto", 2.5)


def test_get_current_build_info_authoritative_image_inspect(monkeypatch):
    from backend.api.system import _get_current_build_info

    monkeypatch.delenv("BUILD_COMMIT", raising=False)
    monkeypatch.delenv("BUILD_DATE", raising=False)

    mock_container = {
        "Image": "sha256:abcd1234abcd",
        "Config": {
            "Labels": {"org.opencontainers.image.revision": "old_stale_commit"},
        },
    }
    mock_image_data = {
        "Config": {
            "Labels": {
                "org.opencontainers.image.revision": "authoritative_new_commit_40char_long_sha",
                "org.opencontainers.image.created": "2026-10-15T18:00:00Z",
            }
        }
    }

    with (
        patch("backend.services.compose_synthesizer.fetch_container_raw_inspect", return_value=mock_container),
        patch("backend.services.container_mutator._docker_request", return_value=(200, mock_image_data)),
        patch("os.path.exists", return_value=False),
        patch("backend.runtime.in_container", return_value=True),  # the container is asked about
    ):
        info = _get_current_build_info()
        assert info["commit"] == "authori"
        assert info["full_commit"] == "authoritative_new_commit_40char_long_sha"
        assert info["build_date"] == "2026-10-15T18:00:00Z"


def test_about_says_whether_only_releases_are_installed_here(client, auth_headers, monkeypatch):
    """Kiboto OS installs only images signed for a release, so the page does not offer Edge there."""
    assert client.get("/api/system/about", headers=auth_headers).json()["releases_only"] is False
    monkeypatch.setattr("backend.services.image_signature.releases_only", lambda: True)
    assert client.get("/api/system/about", headers=auth_headers).json()["releases_only"] is True


def test_about_names_the_edition(client, auth_headers, monkeypatch):
    from backend import runtime

    assert client.get("/api/system/about", headers=auth_headers).json()["edition"] == "companion"
    monkeypatch.setattr(runtime, "managed_host", lambda: True)
    assert client.get("/api/system/about", headers=auth_headers).json()["edition"] == "os"
    monkeypatch.setattr(runtime, "managed_host", lambda: False)
    monkeypatch.setattr(runtime, "in_container", lambda: False)
    assert runtime.edition() == "other"
