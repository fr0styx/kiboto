"""A network share may not go around the private-folder password (FM-25a): a new or edited SMB share
or NFS export may not hold the homes folder or lie in a person's folder, nor newly open such a
folder as one account. Shares made before stay as they are and are served, with a warning and a
fix on the Shares page, and one line in the log at start."""

import json
import logging
import os
from types import SimpleNamespace

import pytest

from backend import config
from backend.errors import SaidError
from backend.hardware.pal.base import NetworkShare
from backend.services import nfs_engine, samba_engine, share_homes, share_homes_fix
from backend.services.nfs_engine import NfsExportRule
from backend.services.samba_engine import SambaShareConfig
from backend.users_db import users_db_session

FS = (nfs_engine.FILE_SERVER_UID, nfs_engine.FILE_SERVER_GID)


def _dir(*parts):
    path = os.path.join(config.POOL_PATH, *parts)
    os.makedirs(path, exist_ok=True)
    return os.path.realpath(path)


@pytest.fixture
def engines(monkeypatch):
    """The real engines, with nothing written to the machine."""
    smb = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    smb._shares = {}
    smb._save_shares_json = lambda: None
    smb.generate_and_save_conf = lambda: ""
    smb.reload_service = lambda: True
    monkeypatch.setattr(samba_engine, "_forget_activity", lambda *a, **_kw: None)
    nfs = nfs_engine.NfsEngine.__new__(nfs_engine.NfsEngine)
    nfs._exports = {}
    nfs._read_failed = False  # stand-in for a successfully read, empty export list
    nfs._save_exports = lambda: None
    nfs.apply_exports = lambda *a, **_kw: True
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: smb)
    monkeypatch.setattr(nfs_engine, "get_nfs_engine", lambda: nfs)
    return smb, nfs


def _slug(err):
    return err.value.text["msg_key"]


def test_what_counts_as_holding_private_folders():
    pool, homes, ann = _dir(), _dir("homes"), _dir("homes", "sh_ann", "photos")
    assert share_homes.covers(pool) and share_homes.covers(homes) and share_homes.covers(ann)
    assert not share_homes.covers(_dir("media")) and not share_homes.covers(_dir("homesick"))
    assert not share_homes.covers("") and not share_homes.covers("relative/path")


def test_a_new_smb_share_over_the_homes_is_refused(engines):
    smb, _ = engines
    for path in (_dir(), _dir("homes"), _dir("homes", "sh_ann")):
        with pytest.raises(SaidError) as err:
            smb.add_or_update_share(SambaShareConfig(name="all", path=path))
        assert _slug(err) == "srv.share_covers_homes"
    assert smb.add_or_update_share(SambaShareConfig(name="media", path=_dir("media"))).name == "media"
    with pytest.raises(SaidError) as err:  # an edit that moves a share onto the homes
        smb.add_or_update_share(SambaShareConfig(name="media", path=_dir("homes")))
    assert _slug(err) == "srv.share_covers_homes"


def test_a_share_from_before_keeps_what_it_had_but_gets_no_new_forced_account(engines):
    smb, _ = engines
    smb._shares["old"] = SambaShareConfig(name="old", path=_dir(), force_user="nobody", force_group="users")
    smb._shares["plain"] = SambaShareConfig(name="plain", path=_dir(), force_user="", force_group="")
    kept = smb.add_or_update_share(smb._shares["old"].model_copy(update={"guest_ok": False, "comment": "x"}))
    assert kept.force_user == "nobody"  # other settings still change, nothing silently
    with pytest.raises(SaidError) as err:
        smb.add_or_update_share(smb._shares["plain"].model_copy(update={"force_user": "nobody"}))
    assert _slug(err) == "srv.share_force_on_homes"
    assert smb.add_or_update_share(smb._shares["plain"].model_copy(update={"read_only": True})).read_only


def test_nfs_exports_follow_the_same_rule(engines):
    _, nfs = engines
    with pytest.raises(SaidError) as err:
        nfs.add_or_update_export(NfsExportRule(name="h", path=_dir("homes"), clients="192.0.2.0/24"))
    assert _slug(err) == "srv.nfs_covers_homes"
    nfs._exports["old"] = NfsExportRule(name="old", path=_dir(), clients="192.0.2.0/24")
    with pytest.raises(SaidError) as err:  # squashed to a person's own number: their folder opens
        nfs.add_or_update_export(nfs._exports["old"].model_copy(update={"anonuid": 20001, "anongid": 20001}))
    assert _slug(err) == "srv.nfs_force_on_homes"
    nfs.add_or_update_export(nfs._exports["old"].model_copy(update={"permission": "ro"}))
    assert nfs.get_export("old").permission == "ro"
    assert not share_homes.nfs_exposes(nfs.get_export("old"), FS)
    assert share_homes.nfs_exposes(SimpleNamespace(path=_dir(), squash="root_squash", anonuid=65534, anongid=100), FS)


def test_the_storage_adapter_refuses_before_making_the_folder(engines, monkeypatch):
    from backend.hardware.pal import generic_linux

    adapter = generic_linux.GenericLinuxStorageAdapter.__new__(generic_linux.GenericLinuxStorageAdapter)
    made = []
    monkeypatch.setattr(adapter, "_not_on_the_system_disk", lambda p: p, raising=False)
    monkeypatch.setattr(
        adapter, "make_share_folder", lambda *a, **_kw: made.append(a) or {"quota": None}, raising=False
    )
    monkeypatch.setattr(generic_linux, "_nfs_can_serve", lambda: True)
    for smb_on, nfs_on, slug in ((True, False, "srv.share_covers_homes"), (False, True, "srv.nfs_covers_homes")):
        with pytest.raises(SaidError) as err:
            adapter.create_share("everyone", _dir("homes"), export_smb=smb_on, export_nfs=nfs_on)
        assert _slug(err) == slug
    assert made == []


def test_one_line_in_the_log_at_start_names_them(engines, caplog):
    smb, nfs = engines
    smb._shares["old"] = SambaShareConfig(name="old", path=_dir())
    nfs._exports["old"] = NfsExportRule(name="old", path=_dir(), squash="root_squash")
    smb._shares["media"] = SambaShareConfig(name="media", path=_dir("media"))
    with caplog.at_level(logging.WARNING):
        assert share_homes_fix.warn_at_start() == {"old": ["smb", "nfs"]}
    lines = [r for r in caplog.records if "private folders" in r.getMessage()]
    assert len(lines) == 1 and "old" in lines[0].getMessage()


@pytest.fixture
def shares_page(engines, monkeypatch):
    from backend.api import storage

    smb, nfs = engines
    smb._shares["old"] = SambaShareConfig(name="old", path=_dir())
    nfs._exports["old"] = NfsExportRule(name="old", path=_dir(), squash="root_squash")
    adapter = SimpleNamespace(
        list_shares=lambda: [NetworkShare(name="old", mountpoint=_dir())],
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False),
        get_platform_type=lambda: SimpleNamespace(value="generic_linux"),
    )
    monkeypatch.setattr(storage, "get_storage_platform", lambda: adapter)
    return smb, nfs


def test_the_shares_page_warns_and_unforce_fixes_both(client, auth_headers, shares_page):
    smb, nfs = shares_page
    row = client.get("/api/storage/shares", headers=auth_headers).json()["shares"][0]
    assert row["opens_private"] == ["smb", "nfs"]
    res = client.post("/api/storage/shares/old/private-fix", json={"action": "unforce"}, headers=auth_headers)
    assert res.status_code == 200, res.text
    assert res.json()["changed"] == ["smb", "nfs"] and res.json()["opens_private"] == []
    assert smb.get_share("old").force_user == "" and nfs.get_export("old").squash == "all_squash"
    assert smb.get_share("old").path == _dir()  # served from the same folder still
    with users_db_session() as conn:
        rows = conn.execute(
            "SELECT details_json FROM security_audit_log WHERE event_type = 'shares.private_fixed'"
        ).fetchall()
    assert json.loads(rows[-1][0])["share"] == "old"


def test_only_people_who_manage_shares_are_told_a_share_opens_private_folders(client, shares_page, monkeypatch):
    import secrets

    from backend.users_db import create_user

    name = f"bk{secrets.token_hex(3)}"
    create_user(name, name, "GoodPass123!", role_id="backup_operator")  # reads shares, can't change them
    token = client.post("/api/auth/login", json={"username": name, "password": "GoodPass123!"}).json()["token"]
    asked = []
    monkeypatch.setattr(share_homes_fix, "exposing", lambda: asked.append(1) or {"old": ["smb", "nfs"]})
    r = client.get("/api/storage/shares", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200 and r.json()["shares"][0]["name"] == "old"
    assert "opens_private" not in r.json()["shares"][0] and not asked  # not even looked for


def test_narrowing_needs_a_folder_inside_that_holds_no_private_folder(client, auth_headers, shares_page):
    smb, nfs = shares_page
    post = lambda body: client.post("/api/storage/shares/old/private-fix", json=body, headers=auth_headers)  # noqa: E731
    outside = post({"action": "narrow", "path": os.path.join(config.POOL_PATH, "..")})
    assert outside.status_code == 400
    homes = post({"action": "narrow", "path": _dir("homes")})
    assert homes.status_code == 400 and homes.json()["text"]["msg_key"] == "srv.share_covers_homes"
    assert post({"action": "shrug"}).json()["text"]["msg_key"] == "srv.share_homes_how"
    res = post({"action": "narrow", "path": _dir("media")})
    assert res.status_code == 200, res.text
    assert smb.get_share("old").path == _dir("media") and nfs.get_export("old").path == _dir("media")
    assert (
        client.post(
            "/api/storage/shares/nope/private-fix", json={"action": "unforce"}, headers=auth_headers
        ).status_code
        == 404
    )


def test_narrowing_to_a_folder_beside_the_share_is_refused(engines):
    smb, _ = engines
    smb._shares["old"] = SambaShareConfig(name="old", path=_dir("homes", "sh_ann"))
    with pytest.raises(SaidError) as err:
        share_homes_fix.fix("old", "narrow", _dir("media"))
    assert _slug(err) == "srv.share_homes_inside"
