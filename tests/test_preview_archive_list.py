"""Tests for zero-extract archive listing endpoint (GET /api/preview/archive-list)."""

from __future__ import annotations

import io
import os
import tarfile
import zipfile

import pytest

from backend.api.files import preview as preview_mod
from backend.services import path_access


@pytest.fixture
def arch_root(tmp_path, monkeypatch):
    root = tmp_path / "share"
    root.mkdir()
    monkeypatch.setattr(path_access, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(preview_mod, "ALLOWED_BROWSE_ROOTS", [str(root)], raising=False)
    from backend.api.files import common as common_mod

    monkeypatch.setattr(common_mod, "ALLOWED_BROWSE_ROOTS", [str(root)])
    return root


def _make_zip(path, count=2):
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("folder/", "")
        for i in range(count):
            zf.writestr(f"folder/item_{i}.txt", f"hello {i}\n")


def _make_tar(path, mode="w:gz"):
    with tarfile.open(path, mode) as tf:
        d = tarfile.TarInfo("docs")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        data = b"readme content"
        f = tarfile.TarInfo("docs/readme.md")
        f.size = len(data)
        f.mtime = 1700000000
        tf.addfile(f, io.BytesIO(data))


def test_archive_list_zip_tar_tgz_and_cap(client, auth_headers, arch_root):
    zpath = arch_root / "bundle.zip"
    _make_zip(zpath, count=2)
    r = client.get("/api/preview/archive-list", params={"path": str(zpath)}, headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["format"] == "zip"
    assert body["total_entries"] == 3
    assert body["truncated"] is False
    assert body["entries"][0]["is_dir"] is True
    assert body["entries"][1]["name"] == "folder/item_0.txt"
    assert body["entries"][1]["size"] > 0

    tpath = arch_root / "notes.tar"
    _make_tar(tpath, mode="w")
    r_tar = client.get("/api/preview/archive-list", params={"path": str(tpath)}, headers=auth_headers)
    assert r_tar.status_code == 200, r_tar.text
    assert r_tar.json()["format"] == "tar"
    assert r_tar.json()["total_entries"] == 2
    assert r_tar.json()["entries"][1]["name"] == "docs/readme.md"

    gzpath = arch_root / "notes.tar.gz"
    _make_tar(gzpath, mode="w:gz")
    r_gz = client.get("/api/preview/archive-list", params={"path": str(gzpath)}, headers=auth_headers)
    assert r_gz.status_code == 200, r_gz.text
    assert r_gz.json()["format"] == "tgz"
    assert r_gz.json()["total_entries"] == 2

    # 500-entry cap
    big = arch_root / "many.zip"
    _make_zip(big, count=510)
    r_big = client.get("/api/preview/archive-list", params={"path": str(big)}, headers=auth_headers)
    assert r_big.status_code == 200, r_big.text
    b = r_big.json()
    assert b["total_entries"] == 511
    assert len(b["entries"]) == 500
    assert b["truncated"] is True


def test_archive_list_security_traversal_symlink_bad_and_asleep(client, auth_headers, arch_root, monkeypatch):
    # Path traversal refused
    r_trav = client.get(
        "/api/preview/archive-list", params={"path": str(arch_root / "../outside.zip")}, headers=auth_headers
    )
    assert r_trav.status_code == 403

    # Directory refused
    r_dir = client.get("/api/preview/archive-list", params={"path": str(arch_root)}, headers=auth_headers)
    assert r_dir.status_code == 400

    # Unsupported extension refused
    txt = arch_root / "plain.txt"
    txt.write_text("hi")
    r_txt = client.get("/api/preview/archive-list", params={"path": str(txt)}, headers=auth_headers)
    assert r_txt.status_code == 400

    # Corrupt zip -> 422
    bad = arch_root / "broken.zip"
    bad.write_bytes(b"not a zip at all")
    r_bad = client.get("/api/preview/archive-list", params={"path": str(bad)}, headers=auth_headers)
    assert r_bad.status_code == 422

    # Symlink refused (O_NOFOLLOW / islink)
    real = arch_root / "real.zip"
    _make_zip(real, count=1)
    link = arch_root / "link.zip"
    os.symlink(real, link)
    r_link = client.get("/api/preview/archive-list", params={"path": str(link)}, headers=auth_headers)
    assert r_link.status_code == 403

    # no_wake=true on sleeping drive does not wake drive
    monkeypatch.setattr(preview_mod, "_drive_asleep", lambda _p: True)
    r_sleep = client.get(
        "/api/preview/archive-list",
        params={"path": str(real), "no_wake": "true"},
        headers=auth_headers,
    )
    assert r_sleep.status_code == 409
