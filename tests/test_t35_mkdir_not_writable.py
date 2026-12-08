"""Make the folder in a locked (immutable) or read-only parent: owned.make_dirs raised EPERM and the
answer was a 500 "Unable to create folder" logged as an ERROR. It is now a 403 in plain words, said
in the reader's language, and logged as a warning; any other failure stays a 500."""

import errno
import logging
import os
import shutil
import uuid

import pytest

from backend import owned


@pytest.fixture
def work(pool_tree):
    d = os.path.join(pool_tree, "mk-" + uuid.uuid4().hex[:8])
    os.makedirs(d)
    yield d
    shutil.rmtree(d, ignore_errors=True)


@pytest.mark.parametrize(
    "exc",
    [
        PermissionError(errno.EPERM, "Operation not permitted"),  # chattr +i on the parent
        PermissionError(errno.EACCES, "Permission denied"),
        OSError(errno.EROFS, "Read-only file system"),
    ],
)
def test_a_parent_kiboto_may_not_write_in_is_a_403_in_plain_words(client, auth_headers, work, monkeypatch, caplog, exc):
    def refuse(path, *_a, **_kw):
        raise exc

    monkeypatch.setattr(owned, "make_dirs", refuse)
    with caplog.at_level(logging.WARNING):
        r = client.post("/api/mkdir", json={"path": os.path.join(work, "cache")}, headers=auth_headers)
    assert r.status_code == 403, r.text
    body = r.json()
    assert body["error"] == "folder_not_writable"
    assert body["detail"].endswith("it is locked or read-only.") and os.path.basename(work) in body["detail"]
    assert body["text"]["msg_key"] == "srv.fm_mkdir_not_writable" and body["text"]["params"]["parent"].endswith(
        os.path.basename(work)
    )
    assert not [rec for rec in caplog.records if rec.levelno >= logging.ERROR]
    assert any("[MKDIR]" in rec.getMessage() and rec.levelno == logging.WARNING for rec in caplog.records)


def test_any_other_failure_is_still_a_500(client, auth_headers, work, monkeypatch):
    def full(path, *_a, **_kw):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(owned, "make_dirs", full)
    r = client.post("/api/mkdir", json={"path": os.path.join(work, "cache")}, headers=auth_headers)
    assert r.status_code == 500
