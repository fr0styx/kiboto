"""OS9-SECURITY-8: wrong share-link passwords count per address with IPv6 grouped per /64, and per
link from any address: too many in an hour lock that link for a while and tell its maker."""

import os

import pytest
from fastapi.testclient import TestClient

import backend.api.fs as fs_mod
from backend.api.files import share_links


@pytest.fixture
def links(tmp_path, pool_tree, monkeypatch):
    monkeypatch.setattr(fs_mod, "SHARE_LINKS_FILE", str(tmp_path / "shared_links.json"))
    monkeypatch.setattr(fs_mod, "ALLOWED_BROWSE_ROOTS", [str(pool_tree)])
    monkeypatch.setattr(share_links, "_SHARE_PWD_ATTEMPTS", {})
    told = []
    from backend.services import notifications

    monkeypatch.setattr(
        notifications, "notify_person", lambda who, title, msg, level="warning", **_kw: told.append(who)
    )
    return {"dir": os.path.join(pool_tree, "media"), "told": told}


def _make(client, auth_headers, path, **extra):
    res = client.post(
        "/api/fs/share-links", json={"path": path, "password": "Right-Horse-41", **extra}, headers=auth_headers
    )
    assert res.status_code == 200, res.text
    return res.json()["token"]


def _from(address: str) -> TestClient:
    import app as app_module

    return TestClient(app_module.app, client=(address, 40000))


def _try(address: str, token: str, password: str = "wrong-guess"):
    return _from(address).get(f"/api/fs/shared/{token}", headers={"X-Share-Password": password})


def test_the_limits():
    assert share_links.LINK_FAIL_LIMIT == 50
    assert share_links.LINK_FAIL_WINDOW_S == 3600 and share_links.LINK_LOCK_S == 15 * 60


def test_ipv6_addresses_in_one_block_count_together(client, auth_headers, links):
    token = _make(client, auth_headers, os.path.join(links["dir"], "readme.txt"))
    for n in range(5):
        assert _try(f"2001:db8:1:2::{n + 1:x}", token).status_code == 401
    # a sixth address in the same /64 is still counted with the others
    assert _try("2001:db8:1:2::99", token).status_code == 429
    # another /64 has its own count
    assert _try("2001:db8:1:3::1", token).status_code == 401


def test_many_addresses_lock_the_link_and_its_maker_is_told(client, auth_headers, links, monkeypatch):
    monkeypatch.setattr(share_links, "LINK_FAIL_LIMIT", 4)
    token = _make(client, auth_headers, os.path.join(links["dir"], "readme.txt"))
    other = _make(client, auth_headers, os.path.join(links["dir"], "readme.txt"), label="other")
    for n in range(4):
        assert _try(f"198.51.100.{n + 1}", token).status_code == 401
    assert links["told"] == ["admin"]
    locked = _try("203.0.113.9", token, "Right-Horse-41")  # even the right password waits
    assert locked.status_code == 429 and "locked" in locked.text
    assert _try("203.0.113.9", other, "Right-Horse-41").status_code == 200  # other links are not touched
    # after the lock the right password works again
    share_links._LINK_PWD_TRIES[token]["until"] = 0.0
    assert _try("203.0.113.9", token, "Right-Horse-41").status_code == 200
    assert links["told"] == ["admin"]


def test_old_wrong_passwords_fall_out_of_the_hour(monkeypatch):
    monkeypatch.setattr(share_links, "LINK_FAIL_LIMIT", 2)
    assert share_links._link_failed("t", 1000.0) is False
    assert share_links._link_failed("t", 1000.0 + share_links.LINK_FAIL_WINDOW_S + 1) is False
    assert share_links._link_failed("t", 1000.0 + share_links.LINK_FAIL_WINDOW_S + 2) is True
    assert share_links._link_locked("t", 1000.0 + share_links.LINK_FAIL_WINDOW_S + 3)


def test_send_me_files_links_count_per_link_too(client, auth_headers, links, monkeypatch):
    monkeypatch.setattr(share_links, "LINK_FAIL_LIMIT", 2)
    token = _make(client, auth_headers, links["dir"], kind="upload")
    for n in range(2):
        res = _from(f"198.51.100.{n + 20}").post(
            f"/api/fs/shared/{token}/upload",
            content=b"x",
            headers={"X-Share-Password": "wrong", "X-File-Name": "a.txt"},
        )
        assert res.status_code == 401
    res = _from("198.51.100.40").post(
        f"/api/fs/shared/{token}/upload", content=b"x", headers={"X-Share-Password": "wrong", "X-File-Name": "a.txt"}
    )
    assert res.status_code == 429
    assert links["told"] == ["admin"]


def test_the_maker_message_names_the_link(monkeypatch):
    sent = []
    from backend.services import notifications

    monkeypatch.setattr(
        notifications, "notify_person", lambda who, title, msg, level="warning", **_kw: sent.append((who, msg))
    )
    share_links._tell_link_maker({"created_by": "dana", "path": "/mnt/pool/media/holiday.mp4"})
    assert sent[0][0] == "dana" and "holiday.mp4" in sent[0][1]
