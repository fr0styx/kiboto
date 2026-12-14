"""filesui-c: Files' household settings (the one bin rule, new links' rules) and what a link says it is."""

import time

import pytest

from backend.api.auth import FilesView
from backend.api.files import share_links
from backend.services import files_settings, recycle_bin


@pytest.fixture
def data(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.DATA_DIR", str(tmp_path))
    return tmp_path


def test_the_defaults_are_the_households_rule(data):
    s = files_settings.load()
    assert s == {
        "bin": {"keep_days": 30, "max_percent": 10},
        "links": {
            "default_days": 7,
            "allow_no_end": True,
            "always_password": False,
            "upload_mb": 5120,
            "who": "adults",
        },
        # filescv-c: each new household choice starts as Files was before it
        "uploads": {"max_file_gb": 0, "unfinished_days": 3},
        "search": {"inside": None},
    }
    assert recycle_bin.keep_secs() == 30 * 86400


def test_only_offered_values_are_kept(data):
    out = files_settings.save({"bin": {"keep_days": 60}, "links": {"allow_no_end": False}})
    assert out["bin"] == {"keep_days": 60, "max_percent": 10} and out["links"]["allow_no_end"] is False
    assert files_settings.load() == out  # written
    for bad in (
        {"bin": {"keep_days": 31}},
        {"bin": {"keep_days": True}},
        {"links": {"allow_no_end": "yes"}},
        {"links": {"colour": 1}},
        {"wifi": {}},
    ):
        with pytest.raises(files_settings.Refused):
            files_settings.save(bad)
    (data / files_settings.FILE).write_text('{"bin": {"keep_days": 5, "max_percent": "x"}, "links": []}')
    assert files_settings.load() == files_settings.DEFAULTS  # a value it does not offer reads as the default


def test_the_bins_follow_the_rule(data, tmp_path, monkeypatch):
    files_settings.save({"bin": {"keep_days": 7, "max_percent": 20}})
    monkeypatch.setattr(recycle_bin, "_disk_bytes", lambda d: 1000)
    now = time.time()
    monkeypatch.setattr(recycle_bin, "grace_start", lambda now=None: 0.0)
    held = [{"name": "a", "deleted_at": now - 86400, "size": 10}]
    assert recycle_bin.leaving(str(tmp_path), held, now=now)["a"] == pytest.approx(now - 86400 + 7 * 86400)
    assert recycle_bin.share_cap(str(tmp_path)) == 200


def test_the_routes(client, auth_headers, data):
    r = client.get("/api/fs/settings", headers=auth_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["bin"]["keep_days"] == 30 and body["can_change"] is True
    assert body["choices"]["link_days"] == [1, 7, 30] and body["uploads"]["unfinished_days"] == 3
    r = client.put("/api/fs/settings", headers=auth_headers, json={"links": {"default_days": 30}})
    assert r.status_code == 200 and r.json()["links"]["default_days"] == 30
    r = client.put("/api/fs/settings", headers=auth_headers, json={"bin": {"keep_days": 3}})
    assert r.status_code == 400


def _link(client, headers, tmp_path, monkeypatch, **body):
    from backend.api import fs as fs_api

    pool = tmp_path / "pool"
    (pool / "Docs").mkdir(parents=True, exist_ok=True)
    (pool / "Docs" / "a.txt").write_text("x")
    for mod in (fs_api, fs_api.common, fs_api.share_links):
        monkeypatch.setattr(mod, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    monkeypatch.setattr("backend.config.POOL_PATH", str(pool))
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))
    return client.post("/api/fs/share-links", headers=headers, json={"path": str(pool / "Docs" / "a.txt"), **body})


def test_a_new_link_works_seven_days_unless_chosen(client, auth_headers, data, tmp_path, monkeypatch):
    before = time.time()
    r = _link(client, auth_headers, tmp_path, monkeypatch)
    assert r.status_code == 200, r.text
    assert r.json()["expires_at"] == pytest.approx(before + 7 * 86400, abs=60)
    r = _link(client, auth_headers, tmp_path, monkeypatch, expires_hours=24)
    assert r.json()["expires_at"] == pytest.approx(before + 86400, abs=60)


def test_no_end_and_passwords_follow_the_household(client, auth_headers, data, tmp_path, monkeypatch):
    r = _link(client, auth_headers, tmp_path, monkeypatch, expires_hours=None, password="pass-1234")
    assert r.status_code == 200 and r.json()["expires_at"] is None
    assert _link(client, auth_headers, tmp_path, monkeypatch, expires_hours=None).status_code == 400  # needs one
    files_settings.save({"links": {"allow_no_end": False, "always_password": True}})
    r = _link(client, auth_headers, tmp_path, monkeypatch, expires_hours=None, password="pass-1234")
    assert r.status_code == 403 and r.json()["error"] == "link_no_end_off"
    r = _link(client, auth_headers, tmp_path, monkeypatch, expires_hours=24)
    assert r.status_code == 400 and r.json()["error"] == "link_password_needed"


def test_a_link_says_whether_it_is_valid_expired_or_broken(monkeypatch, tmp_path):
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: False)
    there = tmp_path / "there.txt"
    there.write_text("x")
    assert share_links._link_state({"real": str(there)}, False, False) == "valid"
    assert share_links._link_state({"real": str(there)}, True, False) == "expired"
    assert share_links._link_state({"real": str(there)}, False, True) == "broken"
    assert share_links._link_state({"real": str(tmp_path / "gone.txt")}, False, False) == "broken"
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: True)
    assert share_links._link_state({"real": str(tmp_path / "gone.txt")}, False, False) == "valid"  # never woken


def test_the_persons_files_settings():
    v = FilesView()
    assert (v.start, v.reopen_tabs, v.thumbs, v.conflict) == ("home", True, "awake", "ask")
    assert FilesView(thumbs="always").thumbs == "always"  # filescv-c: the person may let pictures wake a drive
    with pytest.raises(ValueError):
        FilesView(thumbs="sometimes")
    with pytest.raises(ValueError):
        FilesView(conflict="replace")


def test_the_links_page_says_why_a_link_is_broken(client, auth_headers, data, tmp_path, monkeypatch):
    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **_kw: False)
    made = _link(client, auth_headers, tmp_path, monkeypatch).json()
    listed = {x["token"]: x for x in client.get("/api/fs/share-links", headers=auth_headers).json()}
    assert (listed[made["token"]]["state"], listed[made["token"]]["target_gone"]) == ("valid", False)
    (tmp_path / "pool" / "Docs" / "a.txt").unlink()
    listed = {x["token"]: x for x in client.get("/api/fs/share-links", headers=auth_headers).json()}
    assert (listed[made["token"]]["state"], listed[made["token"]]["target_gone"]) == ("broken", True)


def test_a_picture_of_a_file_waits_for_its_drive_to_wake(client, auth_headers, tmp_path, monkeypatch):
    from unittest.mock import patch

    from PIL import Image

    root = tmp_path / "user"
    root.mkdir()
    Image.new("RGB", (80, 60), (1, 2, 3)).save(root / "a.png")
    asked = []

    def asleep(path, **kw):
        asked.append(kw.get("unknown"))
        return True

    monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", asleep)
    with patch("backend.config.ALLOWED_BROWSE_ROOTS", [str(root)]):
        q = {"path": str(root / "a.png")}
        r = client.get("/api/fs/preview/image", params={**q, "thumb": 1}, headers=auth_headers)
        assert r.status_code == 409  # the icon stands in; nothing is read from the drive
        assert asked == ["check"]  # a drive that can't be placed counts as awake
        assert client.get("/api/fs/preview/image", params=q, headers=auth_headers).status_code == 200  # opened: shown
        monkeypatch.setattr("backend.services.rag_standby.is_backing_disk_in_standby", lambda p, **kw: False)
        r = client.get("/api/fs/preview/image", params={**q, "thumb": 1}, headers=auth_headers)
        assert r.status_code == 200
