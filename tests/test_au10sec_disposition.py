"""OS10-SEC-16: downloads named in any script answer, not 500."""

import os
from urllib.parse import unquote

import pytest

from backend.api.files import share_links
from backend.disposition import disposition


def test_the_header_is_latin_1_and_carries_the_real_name():
    for name in ("照片.jpg", "Łódź.pdf", "party 🎉.mp4", 'say "hi".txt', "line\r\nbreak.txt", ""):
        value = disposition(name)
        value.encode("latin-1")  # what Starlette does with it
        assert "\r" not in value and "\n" not in value
        plain = value.split('filename="', 1)[1].split('"', 1)[0]
        assert '"' not in plain
        assert unquote(value.split("filename*=UTF-8''", 1)[1]) == (name or "download")
    assert disposition("a.txt", "inline").startswith('inline; filename="a.txt"; ')


@pytest.mark.parametrize("name", ["照片.jpg", "Łódź.txt", 'q"uote.txt'])
def test_a_share_link_to_such_a_file_downloads(client, auth_headers, tmp_path, monkeypatch, name):
    from backend.api import fs as fs_api

    pool = tmp_path / "pool"
    (pool / "Photos").mkdir(parents=True)
    (pool / "Photos" / name).write_bytes(b"picture")
    for mod in (fs_api, fs_api.common, fs_api.share_links):
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(pool))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    for path in (pool / "Photos" / name, pool / "Photos"):
        r = client.post("/api/fs/share-links", headers=auth_headers, json={"path": str(path)})
        assert r.status_code == 200, r.text
        res = client.get(f"/api/fs/shared/{r.json()['token']}")
        assert res.status_code == 200
        cd = res.headers["content-disposition"]
        want = os.path.basename(str(path)) + ("" if path.is_file() else ".zip")
        assert unquote(cd.split("filename*=UTF-8''", 1)[1]) == want


def test_an_app_backup_named_in_any_script_downloads(client, auth_headers, tmp_path, monkeypatch):
    from backend.api import backup  # noqa: F401  (the route's module)
    from backend.services import app_backup

    archive = tmp_path / "相册-2026.tar.gz"
    archive.write_bytes(b"gz")
    monkeypatch.setattr(app_backup, "get_app_backup_path", lambda backup_id, **_kw: str(archive))
    res = client.get("/api/backup/apps/x/download", headers=auth_headers)
    assert res.status_code == 200 and res.content == b"gz"
    assert unquote(res.headers["content-disposition"].split("filename*=UTF-8''", 1)[1]) == archive.name


def test_a_persons_data_export_downloads(client, auth_headers):
    from backend.api import user_data  # noqa: F401  (the route's module)

    res = client.get("/api/users/admin-00000000-0000-0000-0000-000000000001/export", headers=auth_headers)
    assert res.status_code == 200
    assert "filename*=UTF-8''kiboto-data-" in res.headers["content-disposition"]
