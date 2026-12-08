"""Trial 20's findings on the Kiboto OS test machine, one test group each."""

import os
from unittest.mock import patch

import pytest

from backend.api.files import details

# ---- FM-16: an upload still arriving is no part of a folder's size -----------------------------------


class _Inline:
    def submit(self, fn, *args):
        fn(*args)


@pytest.fixture
def fresh_sizes(monkeypatch):
    monkeypatch.setattr(details, "_FOLDER_SIZE_CACHE", {})
    monkeypatch.setattr(details, "_TOO_BIG", {})
    monkeypatch.setattr(details, "_SIZE_PENDING", set())
    monkeypatch.setattr(details, "_SIZE_POOL", _Inline())


def test_a_folder_size_leaves_out_uploads_still_arriving(client, auth_headers, tmp_path, fresh_sizes):
    share = tmp_path / "share"
    (share / ".kiboto_staging_abc").mkdir(parents=True)
    (share / ".kiboto_staging_abc" / "chunk-0").write_bytes(b"c" * 70)
    (share / "a.txt").write_bytes(b"a" * 5)
    (share / ".kb-upload-0123456789ab.part").write_bytes(b"p" * 100)
    (share / ".kiboto_tmp_x_b.bin").write_bytes(b"t" * 40)
    assert details._walk_size(str(share)) == (5, 1, 0, False)
    with (
        patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(tmp_path)]),
        patch("backend.services.rag_standby.is_backing_disk_in_standby", lambda *a, **k: False),
    ):
        for _ in range(2):  # pending first, then counted
            res = client.post("/api/fs/folder-sizes", json={"paths": [str(share)]}, headers=auth_headers)
    assert res.json()["sizes"][str(share)] == {"bytes": 5, "items": 1, "state": "ok"}


def test_quota_use_and_downloads_skip_the_same_names():
    from backend import fsutil
    from backend.services import user_spaces

    assert user_spaces._ARRIVING == fsutil.UNFINISHED_UPLOADS
    assert fsutil.left_out_of_downloads(".kb-upload-ab.part") and fsutil.left_out_of_downloads(".RecycleBin")
    assert not fsutil.unfinished_upload("report.kb-upload-x") and not fsutil.unfinished_upload(".RecycleBin")
