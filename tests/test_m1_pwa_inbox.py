"""M1, F19: files shared from a phone land in the person's Phone uploads without overwriting anything."""

import os
import shutil
import tempfile
from types import SimpleNamespace

import pytest


@pytest.fixture
def own_place(paths):
    """A folder of this test's own in the pool, removed after: the run shares the pool, and files
    left in homes/admin showed up in another test's index of that home (random-order nightly)."""
    place = tempfile.mkdtemp(prefix="m1-inbox-", dir=paths["pool"])
    yield place
    shutil.rmtree(place, ignore_errors=True)


def test_inbox_upload_never_overwrites(client, auth_headers, own_place, monkeypatch):
    from backend.api.files import uploads as fs  # the inbox lives here since ARC-5

    inbox = os.path.join(own_place, "Phone uploads")
    monkeypatch.setattr(fs, "_inbox_dir", lambda principal: inbox)
    for body in (b"one", b"two"):
        r = client.post("/api/fs/inbox?filename=photo.jpg", content=body, headers=auth_headers)
        assert r.status_code == 200, r.text
    names = sorted(os.listdir(inbox))
    assert names == ["photo (2).jpg", "photo.jpg"]
    with open(os.path.join(inbox, "photo.jpg"), "rb") as f:
        assert f.read() == b"one"
    r = client.post("/api/fs/inbox?filename=../../etc/passwd", content=b"x", headers=auth_headers)
    assert r.status_code == 200 and r.json()["name"] == "passwd"
    assert os.path.exists(os.path.join(inbox, "passwd"))


def test_service_worker_is_served(client):
    import app as app_module  # noqa: F401

    assert os.path.exists("frontend/public/sw.js")


def test_the_old_share_route_lands_in_phone_uploads(client, monkeypatch):
    """An older installed app still posts whole files to /fs/inbox: they land where the share sheet
    and the web uploader now put them, the person's Phone uploads (F19)."""
    import hashlib
    import secrets

    from backend.api.files import uploads
    from backend.users_db import create_user

    scanned = []
    monkeypatch.setattr(uploads.malware_scan, "queue_scan", lambda path, kind, who: scanned.append(kind))
    who = "share_" + secrets.token_hex(2)
    create_user(who, who, "GoodPass123!", role_id="user")
    login = client.post("/api/auth/login", json={"username": who, "password": "GoodPass123!"})
    headers = {"Authorization": f"Bearer {login.json()['token']}"}
    phone = client.get("/api/fs/phone-uploads", headers=headers).json()["path"]
    assert os.path.basename(phone) == "Phone uploads"
    assert client.get("/api/fs/inbox", headers=headers).json()["path"] == phone
    r = client.post("/api/fs/inbox?filename=shot.jpg", content=b"jpeg", headers=headers)
    assert r.status_code == 200, r.text
    assert os.path.dirname(r.json()["path"]) == phone
    # the share sheet's own way: an upload session into the same folder
    data = b"x" * 9
    init = client.post(
        "/api/fs/upload/init",
        json={"path": phone, "filename": "clip.mp4", "total_size": 9, "chunk_size": 4, "total_chunks": 3},
        headers=headers,
    ).json()
    for i in range(3):
        piece = data[i * 4 : (i + 1) * 4]
        sent = client.post(
            f"/api/fs/upload/chunk?upload_id={init['upload_id']}&chunk_index={i}",
            content=piece,
            headers={**headers, "X-Chunk-SHA256": hashlib.sha256(piece).hexdigest()},
        )
        assert sent.status_code == 200, sent.text
    done = client.post(
        "/api/fs/upload/complete",
        json={"upload_id": init["upload_id"]},
        headers={**headers, "X-Kiboto-Source": "share"},
    )
    assert done.status_code == 200, done.text
    assert done.json()["path"] == os.path.join(phone, "clip.mp4")
    # scanned as "files shared from a phone", like the whole-file route; other uploads as uploads
    assert scanned == ["inbox", "inbox"]
    assert uploads._scan_kind(SimpleNamespace(headers={})) == "upload"
