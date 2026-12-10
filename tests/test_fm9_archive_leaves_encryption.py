"""OS9-FILESMEDIA-18: an archive made from, or unpacked out of, an open encrypted folder into a
cloud folder that doesn't encrypt asks first (409 leaves_encryption), as a copy does."""

import asyncio
from types import SimpleNamespace

import pytest

from backend.api.files import operations
from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError


@pytest.fixture
def route(monkeypatch, tmp_path):
    asked = []

    def ask(sources, destination, confirmed):
        asked.append((list(sources), destination, confirmed))
        if not confirmed:
            raise ApiError(
                409, "These files will be stored in the cloud without Kiboto's encryption.", "leaves_encryption"
            )

    submitted = []
    task = SimpleNamespace(id="t1", to_dict=lambda: {"id": "t1"})
    from backend.services.fs_transfer import transfer_manager

    monkeypatch.setattr(operations, "ask_before_leaving_encryption", ask)
    monkeypatch.setattr(operations, "resolve_within", lambda p, roots: p)
    monkeypatch.setattr(operations, "check_user_path_access", lambda *a, **k: None)
    monkeypatch.setattr(operations, "refuse_encrypted_mount", lambda p: None)
    monkeypatch.setattr(operations, "record_activity", lambda *a, **k: None)
    monkeypatch.setattr(transfer_manager, "submit_archive_create", lambda **k: submitted.append(k) or task)
    monkeypatch.setattr(transfer_manager, "submit_archive_extract", lambda **k: submitted.append(k) or task)
    archive = tmp_path / "a.zip"
    archive.write_bytes(b"PK")
    return asked, submitted, str(archive)


ANN = AuthenticatedPrincipal({"username": "ann", "role_id": "share_user", "scopes": ["shares:user_write"]})


def test_making_an_archive_asks_first(route):
    asked, submitted, _archive = route
    req = operations.ArchiveCreateRequest(sources=["/enc/tax"], destination_dir="/remotes/g", archive_name="t.zip")
    with pytest.raises(ApiError) as e:
        asyncio.run(operations.fs_archive_create(req, ANN))
    assert e.value.error == "leaves_encryption" and submitted == []
    req.leave_encryption_ok = True
    assert asyncio.run(operations.fs_archive_create(req, ANN))["task_id"] == "t1"
    assert asked[-1] == (["/enc/tax"], "/remotes/g", True)


def test_unpacking_an_archive_asks_first(route):
    asked, submitted, archive = route
    req = operations.ArchiveExtractRequest(archive_path=archive, destination_dir="/remotes/g")
    with pytest.raises(ApiError):
        asyncio.run(operations.fs_archive_extract(req, ANN))
    assert submitted == [] and asked == [([archive], "/remotes/g", False)]
    req.leave_encryption_ok = True
    assert asyncio.run(operations.fs_archive_extract(req, ANN))["task_id"] == "t1"
