"""On Unraid a pool's folder holds only its part of a shared folder: the listing names the whole one."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from backend.api.files import browse
from backend.hardware.pal.base import PlatformType


def _platform(kind):
    adapter = MagicMock()
    adapter.get_platform_type.return_value = kind
    return patch("backend.hardware.pal_storage.get_storage_platform", return_value=adapter)


def test_a_pools_folder_names_the_whole_shared_folder(tmp_path, monkeypatch):
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(browse, "UNRAID_SHARES", str(tmp_path))
    with _platform(PlatformType.UNRAID):
        got = browse.whole_folder("/mnt/ark/vault/Media/Trip ☺️ @ 2019")
        disk = browse.whole_folder("/mnt/disk1/vault")
    assert got == {"path": f"{tmp_path}/vault/Media/Trip ☺️ @ 2019", "on": "ark"}
    assert disk == {"path": f"{tmp_path}/vault", "on": "disk1"}


def test_the_shared_folders_themselves_and_other_places_name_nothing(tmp_path, monkeypatch):
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(browse, "UNRAID_SHARES", str(tmp_path))
    with _platform(PlatformType.UNRAID):
        for path in ("/mnt/user/vault/x", "/mnt/storage/vault", "/mnt/remotes/gdrive/a", "/mnt/ark", "/boot/config/x"):
            assert browse.whole_folder(path) is None, path
        assert browse.whole_folder("/mnt/ark/not-a-share/x") is None  # a pool's own folder, no share


def test_off_unraid_a_pool_is_whole(tmp_path, monkeypatch):
    (tmp_path / "vault").mkdir()
    monkeypatch.setattr(browse, "UNRAID_SHARES", str(tmp_path))
    with _platform(PlatformType.GENERIC_LINUX):
        assert browse.whole_folder("/mnt/ark/vault/x") is None


def test_the_listing_carries_it(tmp_path, monkeypatch):
    monkeypatch.setattr(browse, "whole_folder", lambda real: {"path": "/mnt/user/v", "on": "ark"})
    with patch("backend.api.files.labels.gone_from", return_value=[]):
        listing = browse._listing(None, "/mnt/ark/v", [], set())
    assert listing["whole_folder"] == {"path": "/mnt/user/v", "on": "ark"}
    monkeypatch.setattr(browse, "whole_folder", lambda real: None)
    with patch("backend.api.files.labels.gone_from", return_value=[]):
        assert "whole_folder" not in browse._listing(None, "/mnt/user/v", [], set())
