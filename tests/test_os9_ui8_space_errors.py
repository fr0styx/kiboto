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
