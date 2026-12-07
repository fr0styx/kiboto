"""Kids and guests make no links for outsiders (download links and "send me files" links), like
album links: refused by the server, and a link one of them made before stops working and stays
listed for an administrator. Guests only read, in their own private folder too: over SMB, in the
page and through "restore an earlier version"."""

import os
import secrets
import time

import pytest
from fastapi import HTTPException

from backend import config, users_db
from backend.api.files import share_links
from backend.auth import AuthenticatedPrincipal
from backend.services import user_spaces

GOOD = "GoodPass123!"


def _login(client, role_id):
    name = f"k{secrets.token_hex(3)}"
    user = users_db.create_user(name, name, GOOD, role_id=role_id)
    res = client.post("/api/auth/login", json={"username": name, "password": GOOD})
    assert res.status_code == 200, res.text
    return user, {"Authorization": f"Bearer {res.json()['token']}"}


@pytest.fixture
def links_file(tmp_path, monkeypatch):
    monkeypatch.setattr(share_links, "SHARE_LINKS_FILE", str(tmp_path / "links.json"))


def _saved_link(user, kind="", path="/x"):
    token = secrets.token_urlsafe(12)
    now = time.time()
    item = {
        "token": token,
        "path": path,
        "is_dir": kind == "upload",
        "filename": "x",
        "label": "x",
        "created_by": user["username"],
        "created_by_id": user["id"],
        "created_at": now,
        "expires_at": now + 3600,
        "max_downloads": None,
        "download_count": 0,
        "has_password": False,
        "password_hash": None,
    }
    if kind:
        item["kind"] = kind
    links = share_links._load_share_links()
    links[token] = item
    share_links._save_share_links(links)
    return token


@pytest.mark.parametrize("role", ["kid", "guest"])
def test_kids_and_guests_are_refused_a_link(client, links_file, role):
    _user, headers = _login(client, role)
    for kind in ("download", "upload"):
        res = client.post(
            "/api/fs/share-links", headers=headers, json={"path": "/mnt/x", "expires_hours": 24, "kind": kind}
        )
        assert res.status_code == 403, res.text
        if role == "kid":  # a guest has no right to write at all, so the scope check answers first
            assert res.json()["error"] == "share_link_role"
            assert res.json()["text"]["msg_key"] == "srv.share_link_role"


def test_a_link_made_before_its_maker_became_a_kid_stops_and_stays_listed(client, auth_headers, links_file):
    maker = users_db.create_user(f"m{secrets.token_hex(3)}", "M", GOOD, role_id="share_user")
    down = _saved_link(maker)
    drop = _saved_link(maker, kind="upload")
    users_db.update_user_profile(maker["id"], role_id="kid")
    assert client.get(f"/api/fs/shared/{down}").status_code == 410
    assert client.get(f"/api/fs/shared/{drop}?info=1").status_code == 410
    sent = client.post(
        f"/api/fs/shared/{drop}/upload", content=b"hi", headers={"X-File-Name": "a.txt", "Content-Length": "2"}
    )
    assert sent.status_code == 410
    listed = {row["token"]: row for row in client.get("/api/fs/share-links", headers=auth_headers).json()}
    assert listed[down]["maker_may_not_share"] is True and listed[down]["is_active"] is False
    assert listed[drop]["maker_may_not_share"] is True and listed[drop]["maker_deleted"] is False
    users_db.update_user_profile(maker["id"], role_id="share_user")  # an adult again: the link works again
    listed = {row["token"]: row for row in client.get("/api/fs/share-links", headers=auth_headers).json()}
    assert listed[down]["maker_may_not_share"] is False


def test_a_stopped_album_link_shows_no_photo(links_file):
    from backend.api import photos_app

    maker = users_db.create_user(f"m{secrets.token_hex(3)}", "M", GOOD, role_id="guest")
    token = _saved_link(maker, kind="album")
    with pytest.raises(HTTPException) as e:
        photos_app._album_link_photo(token, 0, "k", True)
    assert e.value.status_code == 410


# --- guests only read, their own folder included ------------------------------------------------


@pytest.fixture
def family(tmp_path, monkeypatch):
    db = str(tmp_path / "users.db")
    pool = tmp_path / "pool"
    pool.mkdir()
    monkeypatch.setattr(config, "USERS_DB_PATH", db)
    monkeypatch.setattr(users_db, "USERS_DB_PATH", db, raising=False)
    monkeypatch.setattr(config, "POOL_PATH", str(pool))
    monkeypatch.setattr(config, "ALLOWED_BROWSE_ROOTS", [str(pool)])
    import backend.services.path_access as pa

    monkeypatch.setattr(pa, "ALLOWED_BROWSE_ROOTS", [str(pool)], raising=False)
    users_db.init_users_db(db)
    users = {
        "ann": users_db.create_user("ann", "Ann", GOOD, role_id="share_user", db_path=db),
        "gus": users_db.create_user("gus", "Gus", GOOD, role_id="guest", db_path=db),
    }
    for name in users:
        user_spaces.ensure_home(name, 0)
    return {"pool": pool, "users": users}


def _who(user, scopes):
    return AuthenticatedPrincipal(user_id=user["id"], username=user["username"], role_id=user["role_id"], scopes=scopes)


def test_a_guest_reads_but_never_writes_their_own_folder(family):
    from backend.services.path_access import check_user_path_access, indexed_path_checker

    home = family["pool"] / "homes" / "gus"
    gus = _who(family["users"]["gus"], ["shares:read"])
    check_user_path_access(str(home / "notes.txt"), gus)
    with pytest.raises(HTTPException) as e:
        check_user_path_access(str(home / "notes.txt"), gus, write=True)
    assert e.value.status_code == 403
    assert indexed_path_checker(gus)(os.path.realpath(home / "notes.txt"))
    assert not indexed_path_checker(gus, write=True)(os.path.realpath(home / "notes.txt"))
    ann = _who(family["users"]["ann"], ["shares:read", "shares:user_write"])
    check_user_path_access(str(family["pool"] / "homes" / "ann" / "a.txt"), ann, write=True)  # others as before


def test_a_guest_restores_nothing_into_their_folder(family, monkeypatch):
    from backend.services import snapshot_service as ss

    home = family["pool"] / "homes" / "gus"
    monkeypatch.setattr(ss, "_pal", lambda: None)
    monkeypatch.setattr(ss, "_pool_of", lambda name, pal: "tank")
    monkeypatch.setattr(ss, "_live_root", lambda name, pal, pool: str(home))
    gus = _who(family["users"]["gus"], ["shares:read"])
    with pytest.raises(PermissionError):
        ss.may_restore_into("homes.gus@auto", "notes.txt", gus)
    ann = _who(family["users"]["ann"], ["shares:read", "shares:user_write"])
    monkeypatch.setattr(ss, "_live_root", lambda name, pal, pool: str(family["pool"] / "homes" / "ann"))
    ss.may_restore_into("homes.ann@auto", "notes.txt", ann)


def test_guests_private_folders_are_read_only_over_smb(family, tmp_path, monkeypatch):
    from backend.services import homes_versions, samba_engine

    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    samba_engine.SambaEngine().generate_and_save_conf()
    conf = (tmp_path / "smb.conf").read_text()
    homes = conf[conf.index("[homes]") :].split("\n\n", 1)[0]
    assert "read list = gus" in homes and "ann" not in homes.split("read list =", 1)[1].splitlines()[0]
    monkeypatch.setattr(homes_versions, "homes_with_own_unit", lambda: ["gus", "ann"])
    monkeypatch.setattr(homes_versions, "homes_shadow", lambda p: (f"/pool/homes/{p}", ".snap", "@%Y"))
    text = "\n".join(samba_engine._own_versions_sections({"gus", "ann"}, set(), False, {"gus"}))
    sections = {s.split("]", 1)[0].lstrip("["): s for s in text.split("\n\n") if s.startswith("[")}
    assert "read only = yes" in sections["gus"] and "read only = no" in sections["ann"]
