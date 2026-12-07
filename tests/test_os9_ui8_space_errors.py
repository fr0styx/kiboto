"""OS9-UI-8: a full disk, a quota, a gone link and a failed upstream have their own error slugs, so the
page says what happened in every language instead of "something went wrong on the server"."""

import os
import secrets
import shutil

import pytest

from backend.errors import error_body


@pytest.fixture
def updir(paths):
    d = os.path.join(paths["pool"], "uploads-" + secrets.token_hex(3))
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _init(client, headers, folder, size):
    body = {"path": folder, "filename": "f.bin", "total_size": size}
    return client.post("/api/fs/upload/init", json=body, headers=headers)


def test_status_codes_have_their_own_slugs():
    assert error_body(507, "x")["error"] == "insufficient_storage"
    assert error_body(410, "x")["error"] == "gone"
    assert error_body(502, "x")["error"] == "bad_gateway"
    assert error_body(504, "x")["error"] == "timeout"


def test_a_full_disk_and_a_quota_are_told_apart(client, auth_headers, updir, monkeypatch):
    from backend.api import fs as fs_api
    from backend.services import user_spaces

    monkeypatch.setattr(fs_api.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100, 99, 1))
    full = _init(client, auth_headers, updir, 10)
    assert full.status_code == 507 and full.json()["error"] == "disk_full"

    def over(*a, **k):
        raise user_spaces.QuotaExceeded(9 * 1024**3, 10 * 1024**3, 2 * 1024**3)

    monkeypatch.setattr(user_spaces, "check_upload", over)
    quota = _init(client, auth_headers, updir, 10)
    assert quota.status_code == 507 and quota.json()["error"] == "over_quota"


def test_a_chunked_upload_needs_twice_its_size_free_until_it_is_joined(client, auth_headers, updir, monkeypatch):
    """FM-10: the pieces stay until the file joined from them is complete, so init, each piece and
    the end each refuse while what is still to come does not fit with the 1 GB floor left over."""
    from backend.api import fs as fs_api
    from backend.api.files.uploads import UPLOAD_FREE_FLOOR

    free = [UPLOAD_FREE_FLOOR + 15]
    monkeypatch.setattr(fs_api.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(10**12, 0, free[0]))
    tight = _init(client, auth_headers, updir, 10)  # 10 fits once, not twice
    assert tight.status_code == 507 and tight.json()["error"] == "disk_full", tight.text
    free[0] = UPLOAD_FREE_FLOOR + 20
    up = _init(client, auth_headers, updir, 10)
    assert up.status_code == 200, up.text
    uid = up.json()["upload_id"]
    free[0] = UPLOAD_FREE_FLOOR + 19
    piece = client.post(
        f"/api/fs/upload/chunk?upload_id={uid}&chunk_index=0", content=b"0123456789", headers=auth_headers
    )
    assert piece.status_code == 507 and piece.json()["error"] == "disk_full", piece.text
    free[0] = UPLOAD_FREE_FLOOR + 20
    piece = client.post(
        f"/api/fs/upload/chunk?upload_id={uid}&chunk_index=0", content=b"0123456789", headers=auth_headers
    )
    assert piece.status_code == 200, piece.text
    free[0] = UPLOAD_FREE_FLOOR + 9  # the pieces arrived; the joined copy no longer fits
    end = client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers)
    assert end.status_code == 507 and end.json()["error"] == "disk_full", end.text
    free[0] = UPLOAD_FREE_FLOOR + 10
    end = client.post("/api/fs/upload/complete", json={"upload_id": uid}, headers=auth_headers)
    assert end.status_code == 200, end.text
