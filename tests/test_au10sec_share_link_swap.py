"""OS10-SEC-12: a single-file share link serves the file it shared, never a link put in its place
later (which was read with the maker's rights), and serves it from the file it opened."""

import json
import os

import pytest

from backend.api.files import share_links


@pytest.fixture
def shared(client, auth_headers, tmp_path, monkeypatch):
    from backend.api import fs as fs_api

    pool = tmp_path / "pool"
    (pool / "Media").mkdir(parents=True)
    (pool / "Other").mkdir()
    (pool / "Media" / "report.txt").write_text("the report")
    (pool / "Other" / "tax.txt").write_text("someone else's")
    for mod in (fs_api, fs_api.common, fs_api.share_links):
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(pool))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    r = client.post("/api/fs/share-links", headers=auth_headers, json={"path": str(pool / "Media" / "report.txt")})
    assert r.status_code == 200, r.text
    assert "real" not in r.json()
    return pool, r.json()["token"]


def test_the_shared_file_is_served(client, shared):
    _pool, token = shared
    res = client.get(f"/api/fs/shared/{token}")
    assert res.status_code == 200 and res.text == "the report"
    part = client.get(f"/api/fs/shared/{token}", headers={"Range": "bytes=4-9"})
    assert part.status_code == 206 and part.text == "report"


def test_a_link_put_in_its_place_is_refused(client, shared):
    pool, token = shared
    target = pool / "Media" / "report.txt"
    target.unlink()
    os.symlink(pool / "Other" / "tax.txt", target)
    res = client.get(f"/api/fs/shared/{token}")
    assert res.status_code == 410
    assert "someone else" not in res.text


def test_an_old_link_whose_file_became_a_link_is_refused(client, shared, tmp_path):
    pool, token = shared
    links = json.loads((tmp_path / "links.json").read_text())
    links[token].pop("real")  # made before the real path was kept
    (tmp_path / "links.json").write_text(json.dumps(links))
    assert client.get(f"/api/fs/shared/{token}").status_code == 200
    target = pool / "Media" / "report.txt"
    target.unlink()
    os.symlink(pool / "Other" / "tax.txt", target)
    assert client.get(f"/api/fs/shared/{token}").status_code == 410


def test_a_file_swapped_after_the_checks_is_not_opened(tmp_path):
    from fastapi import HTTPException

    real = tmp_path / "a.txt"
    os.symlink(tmp_path / "elsewhere", real)
    with pytest.raises(HTTPException) as gone:
        share_links._held_file(str(real))
    assert gone.value.status_code == 410
    (tmp_path / "dir").mkdir()
    with pytest.raises(HTTPException):
        share_links._held_file(str(tmp_path / "dir"))
