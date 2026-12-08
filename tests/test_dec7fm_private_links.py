"""Links and sign-in-proxy administrators never reach another person's private folder.

FM-5: share, send-me-files and album links are refused when made into another person's private
folder, even by an administrator who opened it with their password, and a link made before that
rule is closed when it is opened. FM-6: an administrator signed in through a sign-in proxy
(Authelia, Authentik) has no password step: another person's private folder stays shut to them."""

import os
import shutil
import time

import pytest

from backend import config
from backend.auth import AuthenticatedPrincipal, get_current_session
from backend.services import private_pass
from backend.users_db import create_user, get_user_by_username


@pytest.fixture
def sam_home():
    if not get_user_by_username("pl_sam"):
        create_user("pl_sam", "Sam", "Sam-Pass-123!", role_id="share_user")
    home = os.path.join(config.POOL_PATH, "homes", "pl_sam")
    os.makedirs(os.path.join(home, "Inbox"), exist_ok=True)
    with open(os.path.join(home, "diary.txt"), "w", encoding="utf-8") as f:
        f.write("mine")
    yield home
    shutil.rmtree(home, ignore_errors=True)


@pytest.fixture
def shared_folder():
    folder = os.path.join(config.POOL_PATH, "pl_family")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "plan.txt"), "w", encoding="utf-8") as f:
        f.write("ours")
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def _admin_session(headers):
    return AuthenticatedPrincipal(get_current_session(headers["Authorization"].split(" ", 1)[1]))


def _put_link(token, **item):
    from backend.api.files import share_links

    links = share_links._load_share_links()
    links[token] = {
        "token": token,
        "created_at": time.time(),
        "expires_at": time.time() + 3600,
        "download_count": 0,
        "has_password": False,
        **item,
    }
    share_links._save_share_links(links)


# ---- FM-5: links -----------------------------------------------------------------------------------


def test_an_open_private_folder_still_gets_no_link(client, auth_headers, sam_home):
    private_pass.grant(_admin_session(auth_headers), "pl_sam")  # the folder is open to this administrator
    diary = os.path.join(sam_home, "diary.txt")
    assert client.get(f"/api/fs/download?path={diary}", headers=auth_headers).status_code == 200
    for body in ({"path": diary, "expires_hours": 2}, {"path": sam_home, "expires_hours": 2, "kind": "upload"}):
        r = client.post("/api/fs/share-links", json=body, headers=auth_headers)
        assert r.status_code == 403, r.text
        assert r.json()["error"] == "share_link_private"
        assert r.json()["text"] == {"msg_key": "srv.share_link_private", "params": {"owner": "pl_sam"}}
        assert "shared folder" in r.json()["detail"]


def test_a_shared_folder_and_the_own_folder_still_get_links(client, auth_headers, shared_folder):
    own = os.path.join(config.POOL_PATH, "homes", "admin")
    os.makedirs(own, exist_ok=True)
    for path in (os.path.join(shared_folder, "plan.txt"), own):
        r = client.post("/api/fs/share-links", json={"path": path, "expires_hours": 2}, headers=auth_headers)
        assert r.status_code == 200, r.text
        assert client.get(f"/api/fs/shared/{r.json()['token']}").status_code == 200


def test_links_made_before_are_closed_when_opened(client, auth_headers, sam_home):
    diary = os.path.join(sam_home, "diary.txt")
    _put_link("pl-old-file", path=diary, is_dir=False, filename="diary.txt", created_by="admin")
    _put_link("pl-old-nomaker", path=diary, is_dir=False, filename="diary.txt")
    _put_link(
        "pl-old-upload",
        kind="upload",
        path=os.path.join(sam_home, "Inbox"),
        is_dir=True,
        created_by="admin",
        max_upload_mb=10,
    )
    assert client.get("/api/fs/shared/pl-old-file").status_code == 410
    assert client.get("/api/fs/shared/pl-old-file?info=1").status_code == 410
    assert client.get("/api/fs/shared/pl-old-nomaker").status_code == 410
    assert client.get("/api/fs/shared/pl-old-upload").status_code == 410
    sent = client.post("/api/fs/shared/pl-old-upload/upload", content=b"x", headers={"X-File-Name": "a.txt"})
    assert sent.status_code == 410
    assert os.listdir(os.path.join(sam_home, "Inbox")) == []


def test_the_owners_own_link_keeps_working(client, sam_home):
    diary = os.path.join(sam_home, "diary.txt")
    _put_link("pl-own", path=diary, is_dir=False, filename="diary.txt", created_by="pl_sam")
    assert client.get("/api/fs/shared/pl-own").status_code == 200


def test_an_album_link_leaves_out_another_persons_private_photos(monkeypatch, sam_home, shared_folder):
    from backend.services import path_access, photo_albums, photo_index

    admin = AuthenticatedPrincipal({"username": "admin", "role_id": "superadmin", "scopes": ["*"], "user_id": "1"})
    theirs = os.path.join(config.POOL_PATH, "homes", "pl_sam", "beach.jpg")
    ours = os.path.join(shared_folder, "rome.jpg")
    album = {"id": "a1", "maker": "admin", "invited": [], "items": [{"path": theirs, "added_by": "admin"}]}
    monkeypatch.setattr(photo_albums, "_load", lambda: {"a1": album})
    monkeypatch.setattr(photo_albums, "invited", lambda *_a, **_kw: True)
    monkeypatch.setattr(photo_albums, "link_creator", lambda *_a, **_kw: admin)
    monkeypatch.setattr(photo_index, "readable", lambda *_a, **_kw: lambda _p: True)
    monkeypatch.setattr(path_access, "indexed_path_checker", lambda *_a, **_kw: lambda _p: True)
    link = {"created_by": "admin", "album_id": "a1"}
    assert photo_albums.link_paths(link) == []
    with pytest.raises(photo_albums.Refused) as refused:
        photo_albums.link_reach(album, admin)
    assert refused.value.code == "album_link_private" and "shared folder" in str(refused.value)
    album["items"].append({"path": ours, "added_by": "admin"})
    assert photo_albums.link_paths(link) == [ours]
    assert photo_albums.link_reach(album, admin) == {"count": 1, "album_count": 2}
    # a photo whose path leads into the private folder is not shown either
    with open(os.path.join(sam_home, "beach.jpg"), "wb") as f:
        f.write(b"\xff\xd8\xff")
    sneaky = os.path.join(shared_folder, "sneaky.jpg")
    if os.path.lexists(sneaky):
        os.remove(sneaky)
    os.symlink(os.path.join(sam_home, "beach.jpg"), sneaky)
    album["items"] = [{"path": sneaky, "added_by": "admin"}]
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [config.POOL_PATH])
    monkeypatch.setattr(path_access, "check_user_path_access", lambda *_a, **_kw: None)
    assert photo_albums.link_paths(link) == [sneaky]  # by its path alone it is in a shared folder
    assert photo_albums.link_photo(link, 0) is None  # but its real file is not


# ---- FM-6: administrators signed in through a sign-in proxy ------------------------------------------


@pytest.fixture
def proxy_admin(client, monkeypatch):
    from backend import auth

    monkeypatch.setattr(config, "ENABLE_PROXY_SSO", True)
    monkeypatch.setattr(config, "TRUSTED_PROXIES", ["testclient", "127.0.0.1"])
    monkeypatch.setattr(auth, "_PROXY_WARNED", {})
    if not get_user_by_username("pl_den"):
        create_user(
            "pl_den",
            "Den",
            "Den-Pass-123!-unused",
            role_id="superadmin",
            idp_type="proxy_sso",
            idp_sub="pl_den",
        )
    client.cookies.clear()
    return {"Remote-User": "pl_den", "Origin": "http://testserver"}


def test_a_proxy_signed_in_admin_never_opens_another_persons_folder(client, proxy_admin, sam_home, shared_folder):
    diary = os.path.join(sam_home, "diary.txt")
    me = client.get("/api/auth/me", headers=proxy_admin)
    assert me.status_code == 200 and me.json()["username"] == "pl_den"
    for url in (f"/api/browse?path={sam_home}", f"/api/fs/download?path={diary}"):
        r = client.get(url, headers=proxy_admin)
        assert r.status_code == 403, (url, r.text)
        assert r.json()["error"] == "private_folder_sso"  # no password dialog: there is no step to take
        assert r.json()["text"]["msg_key"] == "srv.private_folder_sso"
    opened = client.post(
        "/api/auth/private-folder-pass", json={"path": sam_home, "current_password": "x"}, headers=proxy_admin
    )
    assert opened.status_code == 403 and opened.json()["error"] == "private_folder_sso"
    assert client.get(f"/api/browse?path={shared_folder}", headers=proxy_admin).status_code == 200


def test_search_leaves_the_folder_out_for_a_proxy_signed_in_admin(sam_home):
    from backend.services.path_access import indexed_path_checker

    den = AuthenticatedPrincipal(
        {"user_id": "d", "username": "pl_den", "role_id": "superadmin", "scopes": ["*"], "is_proxy_sso": True}
    )
    diary = os.path.join(os.path.normpath(sam_home), "diary.txt")
    assert private_pass.from_request(den) and private_pass.session_of(den) == ""
    assert private_pass.shut_to(diary, den) == "pl_sam"
    assert not indexed_path_checker(den)(diary)
    assert private_pass.open_owners(den) == set()
    with pytest.raises(ValueError):
        private_pass.grant(den, "pl_sam")
    assert private_pass.shut_inside(os.path.dirname(os.path.normpath(sam_home)), den) != ""
