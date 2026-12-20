"""Trial 20's findings on the Kiboto OS test machine, one test group each."""

import os
from types import SimpleNamespace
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


# ---- T20-2: send-me-files and the phone inbox take files over the plain body limit -------------------


def _link(token, folder, **item):
    import time

    from backend.api.files import share_links

    links = share_links._load_share_links()
    links[token] = {
        "token": token,
        "kind": "upload",
        "path": folder,
        "is_dir": True,
        "created_by": "admin",
        "created_at": time.time(),
        "expires_at": time.time() + 3600,
        "has_password": False,
        "max_upload_mb": 10,
        **item,
    }
    share_links._save_share_links(links)


@pytest.fixture
def inbox_share():
    import shutil

    from backend import config

    folder = os.path.join(config.POOL_PATH, "t20_inbox")
    os.makedirs(folder, exist_ok=True)
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_big_files_reach_a_send_me_files_link_and_the_phone_inbox(client, auth_headers, inbox_share, monkeypatch):
    from backend import config
    from backend.api.files import uploads
    from backend.auth import body_limit_for

    # Keep the phone upload in the fixture too, so no admin home survives teardown.
    monkeypatch.setattr(uploads, "_inbox_dir", lambda principal: os.path.join(inbox_share, "phone"))
    monkeypatch.setattr(config, "MAX_BODY_BYTES", 1024 * 1024)
    big = b"x" * (2 * 1024 * 1024)
    _link("t20-big", inbox_share)
    r = client.post("/api/fs/shared/t20-big/upload", content=big, headers={"X-File-Name": "film.bin"})
    assert r.status_code == 200, r.text
    assert os.path.getsize(os.path.join(inbox_share, "film.bin")) == len(big)
    r = client.post("/api/fs/inbox?filename=clip.bin", content=big, headers=auth_headers)
    assert r.status_code == 200, r.text
    assert os.path.getsize(r.json()["path"]) == len(big)
    os.remove(r.json()["path"])
    # the link's own limit still holds, and nothing else under the link grows
    _link("t20-small", inbox_share, max_upload_mb=1)
    r = client.post("/api/fs/shared/t20-small/upload", content=big, headers={"X-File-Name": "too.bin"})
    assert r.status_code == 413 and not os.path.exists(os.path.join(inbox_share, "too.bin"))
    assert body_limit_for("/api/shared/t/upload") == config.MAX_UPLOAD_BYTES
    assert body_limit_for("/api/fs/shared/t") == config.MAX_BODY_BYTES
    assert body_limit_for("/api/fs/shared/t/photo/1") == config.MAX_BODY_BYTES


# ---- T20-3: a folder Kiboto can't write into is refused in plain words --------------------------------


def test_a_link_folder_kiboto_cant_write_is_refused_not_a_500(client, auth_headers, inbox_share, monkeypatch):
    import errno

    from backend.api.files import upload_links

    def refuse(*_a, **_kw):
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(upload_links.aiofiles, "open", refuse)
    _link("t20-ro", inbox_share)
    r = client.post("/api/fs/shared/t20-ro/upload", content=b"hello", headers={"X-File-Name": "a.txt"})
    assert r.status_code == 403, r.text
    assert r.json()["error"] == "upload_link_unwritable"
    assert r.json()["text"]["msg_key"] == "srv.upload_link_unwritable"
    assert [n for n in os.listdir(inbox_share) if n.startswith(".kb-upload-")] == []
    page = client.get("/api/fs/shared/t20-ro", headers={"Accept": "text/html"}).text
    assert "403: say.unwritable" in page and "the folder doesn" in page  # the sender's page says why

    monkeypatch.setattr(upload_links, "writable", lambda _f: False)
    made = client.post(
        "/api/fs/share-links", json={"path": inbox_share, "kind": "upload", "expires_hours": 2}, headers=auth_headers
    )
    assert made.status_code == 403 and made.json()["error"] == "upload_link_unwritable", made.text
    assert "Choose another folder" in made.json()["detail"]
    plain = client.post("/api/fs/share-links", json={"path": inbox_share, "expires_hours": 2}, headers=auth_headers)
    assert plain.status_code == 200  # a download link needs no writing


def test_writable_asks_the_folder(tmp_path):
    from backend.api.files import upload_links

    assert upload_links.writable(str(tmp_path))
    assert not upload_links.writable(str(tmp_path / "missing"))


# ---- T20-1: a pool's shares keep their own Recycle Bins -------------------------------------------------


@pytest.fixture
def pool_layout(tmp_path, monkeypatch):
    """/mnt-like root holding a ZFS-like pool (shares at its top) and a btrfs-like one (@shares)."""
    from backend import config
    from backend.hardware.pal import pool_registry
    from backend.services import recycle_bin

    mnt = tmp_path / "mnt"
    tank, brick = mnt / "tank", mnt / "brick"
    for share_bin in (tank / "media" / ".RecycleBin" / "files", brick / "@shares" / "docs" / ".RecycleBin" / "files"):
        share_bin.mkdir(parents=True)
    (tank / "media" / ".RecycleBin" / "files" / "old.mkv").write_bytes(b"v")
    (brick / "@shares" / "docs" / ".RecycleBin" / "files" / "old.txt").write_bytes(b"t")
    (mnt / "loose").mkdir()
    rows = [
        {"name": "tank", "fs_type": "zfs", "mountpoint": str(tank)},
        {"name": "brick", "fs_type": "btrfs", "mountpoint": str(brick)},
    ]
    monkeypatch.setattr(pool_registry, "load", lambda: rows)
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(mnt)])
    monkeypatch.setattr(recycle_bin, "asleep", lambda _d: False)
    monkeypatch.setattr(recycle_bin, "_index", lambda: {})
    monkeypatch.setattr(recycle_bin, "home_bins", lambda: [])
    real = lambda p: os.path.realpath(str(p))  # noqa: E731
    return SimpleNamespace(mnt=real(mnt), tank=real(tank), brick=real(brick))


def test_a_pool_share_uses_its_own_bin(pool_layout):
    from backend.services import recycle_bin

    p = pool_layout
    assert recycle_bin.bin_for(f"{p.tank}/media/Films/a.mkv") == f"{p.tank}/media/.RecycleBin"
    assert recycle_bin.bin_for(f"{p.tank}/media") == f"{p.tank}/.RecycleBin"  # the share itself, at the top
    assert recycle_bin.bin_for(f"{p.brick}/@shares/docs/a/b.txt") == f"{p.brick}/@shares/docs/.RecycleBin"
    assert recycle_bin.bin_for(f"{p.brick}/@shares/docs") is None
    assert recycle_bin.bin_for(f"{p.mnt}/loose/x.txt") == f"{p.mnt}/loose/.RecycleBin"  # not a pool: as before
    assert recycle_bin.bin_for(f"{p.tank}/media/.RecycleBin/files/old.mkv") is None


def test_smb_deletes_in_pool_shares_are_found(pool_layout):
    from backend.services import recycle_bin

    p = pool_layout
    found = recycle_bin.all_bins()
    assert f"{p.tank}/media/.RecycleBin" in found
    assert f"{p.brick}/@shares/docs/.RecycleBin" in found
    assert recycle_bin.item_id(f"{p.tank}/media/.RecycleBin", "old.mkv") == "media::old.mkv"
    assert recycle_bin.locate("media::old.mkv") == (f"{p.tank}/media/.RecycleBin", "old.mkv")
