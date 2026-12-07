"""A person's role change reaches Samba by what it does to their access (ROLESMB-1): when it only
gives (or changes nothing Samba checks), the settings are reloaded and nobody is dropped; when it
takes anything away (a share, or writing where they wrote), the file server starts again so the
lost access ends at once. It used to restart for every role change of a guest, cutting everyone's
connections."""

import pytest

from backend import users_db
from backend.services import samba_engine, samba_host, share_access
from backend.services.samba_engine import SambaShareConfig, loses_access

BASE = """[global]
   workgroup = WORKGROUP

[homes]
   path = /mnt/storage/homes/%S
   valid users = %S
   read only = no
   read list = gus

[Films]
   path = /mnt/storage/Films
   read only = no
   valid users = ana gus kim
   read list = gus

[Open]
   path = /mnt/storage/Open
   guest ok = yes
"""


def test_giving_more_is_not_a_loss():
    assert loses_access(BASE, BASE) is False
    more = BASE.replace("valid users = ana gus kim", "valid users = ana gus kim sam")
    assert loses_access(BASE, more) is False  # sam may open Films now
    writes = BASE.replace("   read list = gus\n\n[Open]", "\n[Open]")
    assert loses_access(BASE, writes) is False  # gus may write in Films now
    own = BASE.replace("   read list = gus\n\n[Films]", "\n[Films]")
    assert loses_access(BASE, own) is False  # gus may write in their own folder now
    new = BASE + "\n[Music]\n   path = /mnt/storage/Music\n   valid users = ana\n"
    assert loses_access(BASE, new) is False  # nobody was connected to a new share


def test_taking_anything_away_is_a_loss():
    assert loses_access(BASE, BASE.replace("valid users = ana gus kim", "valid users = ana gus")) is True
    assert loses_access(BASE, BASE.replace("read list = gus\n\n[Open]", "read list = gus kim\n\n[Open]")) is True
    assert loses_access(BASE, BASE.replace("read list = gus\n\n[Films]", "read list = gus kim\n\n[Films]")) is True
    off = BASE.replace("   valid users = ana gus kim\n   read list = gus\n", "   available = no\n")
    assert loses_access(BASE, off) is True  # nobody may open it any more
    assert loses_access(off, BASE) is False  # and back again
    gone = BASE.split("[Open]")[0]
    assert loses_access(BASE, gone) is True
    frozen = BASE.replace("read only = no", "read only = yes")
    assert loses_access(BASE, frozen) is True and loses_access(frozen, BASE) is False


def test_other_changes_are_not_weighed_here():
    assert loses_access(BASE, BASE.replace("/mnt/storage/Films", "/mnt/storage/Movies")) is None
    assert loses_access(BASE, BASE.replace("workgroup = WORKGROUP", "workgroup = HOME")) is None
    assert loses_access(BASE, BASE.replace("guest ok = yes", "guest ok = yes\n   comment = x")) is None
    # a share that names nobody (Samba's default: anyone with an account) can't be weighed per person
    assert loses_access(BASE, BASE.replace("guest ok = yes", "guest ok = yes\n   read list = gus")) is None


def test_what_to_close_after_a_person_change():
    gain = BASE.replace("   read list = gus\n\n[Films]", "\n[Films]")  # the [homes] section changed
    assert samba_engine._what_to_close(BASE, gain, False)["homes"] is True  # any other change: as before
    assert samba_engine._what_to_close(BASE, gain, True) == {"shares": [], "ips": [], "homes": False}
    loss = BASE.replace("valid users = ana gus kim", "valid users = ana gus")
    assert samba_engine._what_to_close(BASE, loss, True) is None  # a restart
    moved = BASE.replace("/mnt/storage/Films", "/mnt/storage/Movies")
    assert samba_engine._what_to_close(BASE, moved, True) == samba_engine.what_changed(BASE, moved)


def test_the_role_change_asks_samba_by_person(monkeypatch):
    calls = []
    monkeypatch.setattr(users_db, "_SAMBA_REFRESH_HOOK", lambda **kw: calls.append(kw))
    user = users_db.create_user("rs_hook", "Hook", "GoodPass123!", role_id="guest")
    try:
        calls.clear()
        users_db.update_user_profile(user["id"], role_id="share_user")
        assert calls == [{"by_person": True}]
        calls.clear()
        users_db.update_user_profile(user["id"], display_name="Hook 2")
        assert not calls  # no role or status change: Samba is not asked
    finally:
        users_db.delete_user(user["id"])
    calls.clear()
    users_db._refresh_samba_access()
    assert calls == [{}]


def test_refresh_passes_by_person_to_the_settings(monkeypatch):
    seen = []

    class Engine:
        def list_shares(self):
            return ["Films"]

        def generate_and_save_conf(self, **kw):
            seen.append(kw)

        def reload_service(self, **_kw):
            seen.append("reload")

    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: Engine())
    samba_engine._users_db_refresh_access(by_person=True)
    samba_engine._users_db_refresh_access()
    assert seen == [{"by_person": True}, "reload", {}, "reload"]


@pytest.fixture
def host(tmp_path, monkeypatch):
    """Kiboto's own file server, with the commands it would run recorded."""
    monkeypatch.setattr(samba_engine, "SAMBA_CONF_FILE", str(tmp_path / "smb.conf"))
    monkeypatch.setattr(samba_engine, "PASSDB_FILE", str(tmp_path / "private" / "passdb.tdb"))
    monkeypatch.setattr(samba_engine, "PASSDB_SEEN_FILE", str(tmp_path / "passdb.seen"))
    monkeypatch.setattr(samba_engine, "validate_share", lambda s: None)
    monkeypatch.setattr(samba_engine, "protected_veto_names", lambda *a, **_kw: [])
    monkeypatch.setattr(samba_engine, "_serves_files", lambda: False)
    monkeypatch.setattr(samba_engine, "_host_numbers", lambda: {})
    from backend.services import user_spaces

    homes = tmp_path / "homes"
    homes.mkdir()
    monkeypatch.setattr(user_spaces, "homes_root", lambda: str(homes))  # [homes] lists the guests
    monkeypatch.setattr(samba_host, "active", lambda: True)
    monkeypatch.setattr(samba_host, "point_samba_here", lambda *a, **_kw: False)
    monkeypatch.setattr(samba_host, "ensure_accounts", lambda *a, **_kw: None)
    monkeypatch.setattr(samba_host, "running", lambda *a, **_kw: True)
    monkeypatch.setattr(samba_host.door, "available", lambda: False)
    monkeypatch.setattr(samba_host.door, "inside", lambda: False)
    ran = []

    def do(cmd, feed=None, timeout=20):
        ran.append(cmd)
        return 0, "", ""

    real_reload = samba_host.reload
    monkeypatch.setattr(
        samba_host, "reload", lambda changed, numbers, do_=None, **_kw: real_reload(changed, numbers, do)
    )
    made = samba_engine.SambaEngine.__new__(samba_engine.SambaEngine)
    made._shares = {"Films": SambaShareConfig(name="Films", path=str(tmp_path / "Films"))}
    monkeypatch.setattr(samba_engine, "get_samba_engine", lambda: made)
    share_access.save_config({"default_level": "write", "shares": {}})
    made.generate_and_save_conf()  # the settings before the change
    made._changed, made._pending = None, False
    return ran


def _restarted(ran):
    return ["systemctl", "restart", "smbd"] in ran


def test_a_role_that_gains_reloads_and_one_that_loses_restarts(host):
    user = users_db.get_user_by_username("rs_gus") or users_db.create_user(
        "rs_gus", "Gus", "GoodPass123!", role_id="guest"
    )
    try:
        with open(samba_engine.SAMBA_CONF_FILE, encoding="utf-8") as f:
            before = samba_engine.conf_sections(f.read())
        readers = [
            line.split("=", 1)[1].split() for line in before["homes"].splitlines() if line.startswith("read list")
        ]
        assert (
            "rs_gus" in before["Films"] and readers and "rs_gus" in readers[0]
        )  # other tests' guests may be there too
        host.clear()  # what adding the person did
        users_db.update_user_profile(user["id"], role_id="share_user")  # reads -> writes: a gain
        assert ["smbcontrol", "all", "reload-config"] in host and not _restarted(host)
        assert not [c for c in host if c[:3] == ["smbcontrol", "all", "close-share"]]  # nobody dropped
        host.clear()
        users_db.update_user_profile(user["id"], role_id="share_user")  # unchanged for Samba
        assert not _restarted(host)
        host.clear()
        users_db.update_user_profile(user["id"], role_id="guest")  # writes -> reads: a loss
        assert _restarted(host)
    finally:
        users_db.delete_user(user["id"])
