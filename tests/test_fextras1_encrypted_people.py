"""Encrypted shared folders, extras (fextras-1): the list of people changed after making, only with the
folder's password or recovery key; someone taken off loses it at once; people's own passwords (person
slots) added, used, changed and removed; and no secret in a log, an audit line, an error or an answer."""

from __future__ import annotations

import logging
import os
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import config, encrypted_places
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import encrypted_share_people as esp
from backend.services import encrypted_share_state as st
from backend.services import encrypted_shares as es
from backend.services import folder_keyslots as fk
from backend.services import folder_zfs, folder_zfs_shares, folder_zfs_state
from backend.services.encrypted_shares import EncryptedShareError
from tests.fzfs1_fake import FakeZfs

KEYHEX = "0123abcd" * 8
PASSWORD = "correct horse battery staple"
SAM_OWN = "sams very own folder words"
DEN_OWN = "dens very own folder words"
ACCOUNTS = ["admin", "sam", "Den", "kid"]


class FakeGocryptfs:
    """gocryptfs and umount as stand-ins; the mounts in a mountinfo file (as test_fgcfs1's)."""

    def __init__(self, mountinfo: Path):
        self.mountinfo = mountinfo
        self.mountinfo.write_text("")
        self.calls: list[list[str]] = []

    def _lines(self) -> list[str]:
        return [ln for ln in self.mountinfo.read_text().splitlines() if ln]

    def gocryptfs(self, args, feed, tool="gocryptfs"):
        self.calls.append([tool, *args])
        if tool == "gocryptfs-xray":
            return 0, KEYHEX
        if "-init" in args:
            Path(args[-1], "gocryptfs.conf").write_text("{}")
            return 0, ""
        with self.mountinfo.open("a") as f:
            f.write(f"36 35 0:50 / {args[-1]} rw - fuse.gocryptfs {args[-2]} rw\n")
        return 0, ""

    def host_run(self, cmd, timeout=20):
        self.calls.append(list(cmd))
        if cmd[0] == "umount":
            self.mountinfo.write_text("".join(ln + "\n" for ln in self._lines() if f" {cmd[-1]} " not in ln))
        return 0, ""


@pytest.fixture
def served(monkeypatch):
    """Samba's settings written again and the SMB sessions closed, as recorded calls."""
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr("backend.services.samba_engine.refresh_access", lambda **kw: calls.append(("samba", "")))
    monkeypatch.setattr("backend.services.smb_sessions.close_person", lambda name, **kw: calls.append(("close", name)))
    monkeypatch.setattr("backend.users_db.list_users", lambda *a, **k: [{"username": u} for u in ACCOUNTS])
    return calls


@pytest.fixture
def pool(tmp_path, monkeypatch, served):
    top = Path(os.path.realpath(config.POOL_PATH)) / f"fextras-{uuid.uuid4().hex[:8]}"
    top.mkdir(parents=True)
    monkeypatch.setattr(st, "RECORD_FILE", str(tmp_path / "encrypted_shares.json"))
    monkeypatch.setattr(st, "MOUNTINFO", str(tmp_path / "mountinfo"))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})  # quick stand-in settings for tests
    fake = FakeGocryptfs(tmp_path / "mountinfo")
    monkeypatch.setattr(es, "_gocryptfs", fake.gocryptfs)
    monkeypatch.setattr("backend.services.host_basics.run", fake.host_run)
    monkeypatch.setattr(es, "_serve", lambda close_sessions=False: None)
    monkeypatch.setattr(es, "_through_door", lambda: False)
    monkeypatch.setattr(es, "protect", lambda path: True)

    def make_share_folder(path, quota_bytes=0):
        os.makedirs(path, exist_ok=True)
        return {"made": "folder"}

    from backend.hardware import pal_storage

    monkeypatch.setattr(
        pal_storage, "get_storage_platform", lambda: SimpleNamespace(make_share_folder=make_share_folder)
    )
    path = str(top / "Secret")
    es.prepare("Secret", path, ["sam", "Den"])
    os.makedirs(path)
    made = es.create("Secret", PASSWORD)
    fake.path, fake.recovery, fake.served = path, made["recovery_key"], served
    yield fake
    shutil.rmtree(top, ignore_errors=True)


def _box(path: str) -> str:
    return Path(st.box_path(path)).read_text()


def _persons(path: str) -> list[str]:
    return [s["person"] for s in fk.slots(_box(path)) if s["kind"] == "person"]


# --- the list of people ------------------------------------------------------------------------------
def test_the_list_changes_with_the_folder_password_and_takes_effect_at_once(pool):
    esp.set_own("Secret", "Den", PASSWORD, DEN_OWN)
    done = esp.set_people("Secret", ["sam", "KID"], PASSWORD)
    assert done == {"name": "Secret", "people": ["sam", "kid"], "added": ["kid"], "removed": ["Den"],
                    "passwords_removed": ["Den"]}  # fmt: skip
    assert st.record()["Secret"]["people"] == ["sam", "kid"]
    assert encrypted_places.places()[pool.path]["people"] == ["sam", "kid"]  # Files, WebDAV, search, Samba
    assert ("samba", "") in pool.served and ("close", "Den") in pool.served  # her open SMB sessions end
    assert _persons(pool.path) == [] and st.record()["Secret"]["box"] == _box(pool.path)
    from backend.services.encrypted_access import may_browse

    assert not may_browse("Den", pool.path, resolve=False) and may_browse("kid", pool.path, resolve=False)
    from backend.services.samba_engine import encrypted_people

    lines = encrypted_people(pool.path, ["   valid users = sam Den kid admin"])
    assert lines == ["   valid users = sam kid"]  # an administrator not on it is not served either


def test_the_recovery_key_changes_the_list_too(pool):
    assert esp.set_people("Secret", ["sam"], pool.recovery.lower())["removed"] == ["Den"]


@pytest.mark.parametrize("secret", ["not the password at all", SAM_OWN])
def test_a_wrong_secret_or_a_persons_own_password_changes_nothing(pool, secret):
    esp.set_own("Secret", "sam", PASSWORD, SAM_OWN)
    before = _box(pool.path)
    with pytest.raises(EncryptedShareError) as e:
        esp.set_people("Secret", ["sam"], secret)
    assert e.value.key == "wrong_secret" and str(e.value) == esp.WRONG
    assert st.record()["Secret"]["people"] == ["sam", "Den"] and _box(pool.path) == before
    assert not [c for c in pool.served if c[0] == "close"]


def test_wrong_secrets_are_limited_per_folder(pool, monkeypatch):
    monkeypatch.setattr(esp, "GUESS_LIMIT", 2)
    for _ in range(2):
        with pytest.raises(EncryptedShareError):
            esp.set_people("Secret", ["sam"], "wrong wrong wrong")
    with pytest.raises(EncryptedShareError) as e:
        esp.set_people("Secret", ["sam"], PASSWORD)  # even the right one, for a while
    assert e.value.key == "rate_limited"
    monkeypatch.setattr(esp, "_wrong", {})
    esp.set_people("Secret", ["sam"], PASSWORD)
    assert esp._wrong == {}  # a right one clears the count


def test_names_are_checked(pool):
    with pytest.raises(ValueError, match="no account called nobody"):
        esp.set_people("Secret", ["sam", "nobody"], PASSWORD)
    with pytest.raises(ValueError):
        esp.set_people("Secret", ["  "], PASSWORD)
    with pytest.raises(KeyError):
        esp.set_people("Nope", ["sam"], PASSWORD)


def test_an_unchanged_list_only_forgets_the_passwords_asked(pool):
    esp.set_own("Secret", "sam", PASSWORD, SAM_OWN)
    esp.set_own("Secret", "Den", PASSWORD, DEN_OWN)
    done = esp.set_people("Secret", ["Den", "sam"], PASSWORD, forget_passwords=["SAM"])
    assert done["added"] == [] and done["removed"] == [] and done["passwords_removed"] == ["sam"]
    assert _persons(pool.path) == ["Den"] and pool.served == []  # nobody lost the folder


def test_someone_added_again_never_finds_an_old_password(pool):
    esp.set_own("Secret", "Den", PASSWORD, DEN_OWN)
    box = _box(pool.path)
    esp.set_people("Secret", ["sam"], PASSWORD)
    fk.write_box(st.box_path(pool.path), box)  # a box put back from a backup, with her old slot
    assert esp.set_people("Secret", ["sam", "Den"], PASSWORD)["passwords_removed"] == ["Den"]
    assert _persons(pool.path) == []


def test_kibotos_copy_of_the_box_is_used_when_the_one_beside_the_files_is_gone(pool):
    os.remove(st.box_path(pool.path))
    assert esp.set_people("Secret", ["sam"], PASSWORD)["removed"] == ["Den"]
    st_rec = st.record()["Secret"]
    st_rec.pop("box")
    from backend.fsutil import atomic_write_json

    atomic_write_json(st.RECORD_FILE, {"version": 1, "shares": {"Secret": st_rec}})
    with pytest.raises(EncryptedShareError) as e:
        esp.read_box(esp.find("Secret"))
    assert e.value.key == "no_box"


def test_a_damaged_box_is_said_so(pool):
    Path(st.box_path(pool.path)).write_text(_box(pool.path).replace('"v":1', '"v":9'))
    with pytest.raises(EncryptedShareError) as e:
        esp.set_people("Secret", ["sam"], PASSWORD)
    assert e.value.key == "no_box"


# --- own passwords -------------------------------------------------------------------------------------
def test_an_own_password_is_added_used_changed_and_removed(pool):
    done = esp.set_own("Secret", "SAM", PASSWORD, SAM_OWN)
    assert done == {"name": "Secret", "person": "sam", "own_password": True, "changed": False}
    assert _persons(pool.path) == ["sam"] and st.record()["Secret"]["box"] == _box(pool.path)
    es.lock("Secret")
    assert not st.is_open(pool.path)
    es.unlock("Secret", SAM_OWN)  # her own password opens it
    assert st.is_open(pool.path)
    assert esp.set_own("Secret", "sam", SAM_OWN, "a newer set of own words")["changed"] is True
    with pytest.raises(EncryptedShareError):
        esp.set_own("Secret", "sam", SAM_OWN, "and yet another set of words")  # the old one is gone
    assert esp.remove_own("Secret", "sam") == {"name": "Secret", "person": "sam", "own_password": False}
    with pytest.raises(LookupError):
        esp.remove_own("Secret", "sam")
    es.lock("Secret")
    with pytest.raises(EncryptedShareError):
        es.unlock("Secret", "a newer set of own words")
    es.unlock("Secret", PASSWORD)  # the folder's password still opens it


def test_only_people_on_the_list_have_own_passwords(pool):
    with pytest.raises(PermissionError):
        esp.set_own("Secret", "admin", PASSWORD, "an admins own folder words")  # an administrator not on it
    with pytest.raises(PermissionError):
        esp.set_own("Secret", "", PASSWORD, "an admins own folder words")
    assert _persons(pool.path) == []


def test_someone_elses_own_password_does_not_make_one(pool):
    esp.set_own("Secret", "Den", PASSWORD, DEN_OWN)
    with pytest.raises(EncryptedShareError) as e:
        esp.set_own("Secret", "sam", DEN_OWN, SAM_OWN)
    assert e.value.key == "wrong_secret" and _persons(pool.path) == ["Den"]


def test_an_own_password_follows_the_password_rules(pool):
    with pytest.raises(ValueError):
        esp.set_own("Secret", "sam", PASSWORD, "short")
    assert _persons(pool.path) == []


def test_a_deleted_account_leaves_the_list_and_its_password(pool):
    esp.set_own("Secret", "Den", PASSWORD, DEN_OWN)
    assert esp.forget_account("den") == ["Secret"]
    assert st.record()["Secret"]["people"] == ["sam"] and _persons(pool.path) == []
    assert encrypted_places.places()[pool.path]["people"] == ["sam"]
    assert esp.forget_account("den") == []


def test_the_listing_says_who_is_on_it_and_reads_no_drive(pool):
    esp.set_own("Secret", "sam", PASSWORD, SAM_OWN)
    os.remove(st.box_path(pool.path))  # the record's copy is enough: a sleeping drive stays asleep
    (sam,) = esp.listing("sam", manager=False)
    assert sam == {
        "name": "Secret",
        "path": pool.path,
        "engine": "gocryptfs",
        "unlocked": True,
        "reason": "",
        "member": True,
        "manage": False,
        "own_passwords": True,
        "own_password": True,
    }
    assert esp.listing("kid", manager=False) == []
    (adm,) = esp.listing("admin", manager=True)
    assert adm["people"] == ["sam", "Den"] and adm["people_with_passwords"] == ["sam"] and not adm["member"]


# --- on a ZFS pool -------------------------------------------------------------------------------------
@pytest.fixture
def zfs(tmp_path, monkeypatch, served):
    pools = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})
    fake = FakeZfs(tmp_path / "mountinfo", "tank", pools / "tank")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", fake.mountinfo)
    monkeypatch.setattr(folder_zfs, "run", fake)
    monkeypatch.setattr(folder_zfs_shares, "_serve_again", lambda path: None)
    nfs = SimpleNamespace(applied=0)
    nfs.list_exports = lambda: [SimpleNamespace(path=os.path.join(fake.top, "Vault"))]
    nfs.apply_exports = lambda: setattr(nfs, "applied", nfs.applied + 1)
    monkeypatch.setattr("backend.services.nfs_engine.get_nfs_engine", lambda: nfs)
    fake.recovery = folder_zfs_shares.make("tank", "Vault", PASSWORD, ["sam", "Den"])["recovery_key"]
    fake.path, fake.nfs, fake.served = os.path.join(fake.top, "Vault"), nfs, served
    fake.calls.clear()
    fake.feeds.clear()
    return fake


def test_on_zfs_the_list_changes_with_the_password_read_from_the_dataset(zfs):
    done = esp.set_people("Vault", ["sam"], PASSWORD)
    assert done["removed"] == ["Den"] and done["passwords_removed"] == []
    assert folder_zfs_state.folders()[zfs.path]["people"] == ["sam"]
    assert encrypted_places.places()[zfs.path]["people"] == ["sam"]
    assert ("close", "Den") in zfs.served and zfs.nfs.applied == 1
    assert {c[1] for c in zfs.calls} == {"get"}  # only read: nothing as root, nothing mounted
    assert all(f is None for f in zfs.feeds)
    assert esp.set_people("Vault", ["sam", "Den"], zfs.recovery)["added"] == ["Den"]


def test_on_zfs_a_wrong_secret_changes_nothing_and_own_passwords_are_offered(zfs):
    with pytest.raises(EncryptedShareError) as e:
        esp.set_people("Vault", ["sam"], "not the password at all")
    assert e.value.key == "wrong_secret" and folder_zfs_state.folders()[zfs.path]["people"] == ["sam", "Den"]
    with pytest.raises(LookupError):
        esp.remove_own("Vault", "sam")  # none yet (zfsown-1: the rest in test_zfsown1_slots.py)
    (sam,) = esp.listing("sam", manager=False)
    assert sam["engine"] == "zfs" and sam["own_passwords"] is True and sam["own_password"] is False


def test_on_zfs_a_box_that_is_not_this_folders_is_refused(zfs):
    zfs.ds["tank/Vault"]["props"][folder_zfs.ID_PROP] = "fz-someone-else"
    with pytest.raises(EncryptedShareError) as e:
        esp.set_people("Vault", ["sam"], PASSWORD)
    assert e.value.key == "no_box"


# --- the routes ---------------------------------------------------------------------------------------
@pytest.fixture
def events(monkeypatch):
    seen: list[tuple[str, str, dict]] = []
    monkeypatch.setattr("backend.users_db.log_security_event", lambda e, o, **kw: seen.append((e, o, kw)))
    return seen


@pytest.fixture
def as_person():
    """A small app with these routes and Kiboto's own error answers, signed in as the person given."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.encrypted_share_people import router
    from backend.errors import register_error_handlers

    app = FastAPI()
    app.include_router(router, prefix="/api")
    register_error_handlers(app)

    def use(username: str, scopes=("files:write", "shares:read")):
        p = AuthenticatedPrincipal(
            user_id=f"u-{username}", username=username, role_id="share_user", scopes=list(scopes)
        )
        app.dependency_overrides[get_current_principal] = lambda: p
        return TestClient(app)

    return use


def test_the_routes_change_the_list_and_log_it_without_secrets(client, auth_headers, pool, events, caplog):
    caplog.set_level(logging.DEBUG)
    r = client.get("/api/storage/encrypted-shares", headers=auth_headers)
    assert r.status_code == 200 and r.json()["folders"][0]["manage"] is True
    url = "/api/storage/shares/Secret/encryption-people"
    r = client.put(url, headers=auth_headers, json={"people": ["sam"], "secret": "a wrong folder password"})
    assert r.status_code == 403 and r.json()["error"] == "encshare_wrong_secret"
    r = client.put(url, headers=auth_headers, json={"people": ["sam"], "secret": PASSWORD})
    assert r.status_code == 200 and r.json()["removed"] == ["Den"]
    assert [(e[0], e[1]) for e in events] == [
        ("storage.encrypted_share_people", "failure"),
        ("storage.encrypted_share_people", "success"),
    ]
    assert events[0][2]["details"] == {"share": "Secret", "why": "encshare_wrong_secret"}
    assert events[1][2]["details"] == {"share": "Secret", "added": [], "removed": ["Den"], "passwords_removed": []}
    said = str(events) + caplog.text + r.text
    assert PASSWORD not in said and "a wrong folder password" not in said and pool.recovery not in said
    r = client.put(
        "/api/storage/shares/Nope/encryption-people", headers=auth_headers, json={"people": ["sam"], "secret": PASSWORD}
    )
    assert r.status_code == 404


def test_an_administrator_without_the_secret_and_a_person_who_manages_nothing_are_refused(pool, events, as_person):
    url = "/api/storage/shares/Secret/encryption-people"
    r = as_person("sam").put(url, json={"people": ["sam"], "secret": PASSWORD})  # on the list, not an administrator
    assert r.status_code == 403 and r.json()["error"] == "encshare_not_listed"
    assert events[-1][:2] == ("storage.encrypted_share_people", "failure")
    r = as_person("admin", ("shares:manage", "files:write")).put(url, json={"people": ["sam"], "secret": "Admin"})
    assert r.status_code == 403 and r.json()["error"] == "encshare_wrong_secret"  # an admin's own password: no
    assert st.record()["Secret"]["people"] == ["sam", "Den"]
    r = as_person("sam", ()).put(url, json={"people": ["sam"], "secret": PASSWORD})
    assert r.status_code == 403  # no scope at all
    assert PASSWORD not in str(events)


def test_a_person_sets_and_removes_an_own_password_through_the_routes(pool, events, as_person, caplog):
    caplog.set_level(logging.DEBUG)
    sam = as_person("sam")
    url = "/api/storage/shares/Secret/own-password"
    assert sam.get("/api/storage/encrypted-shares").json()["folders"][0]["own_password"] is False
    r = sam.put(url, json={"secret": PASSWORD, "new_password": SAM_OWN})
    assert r.status_code == 200 and r.json() == {
        "name": "Secret",
        "person": "sam",
        "own_password": True,
        "changed": False,
    }
    assert sam.get("/api/storage/encrypted-shares").json()["folders"][0]["own_password"] is True
    r = sam.put(url, json={"secret": SAM_OWN, "new_password": "a newer set of own words"})
    assert r.json()["changed"] is True
    assert sam.delete(url).json()["own_password"] is False
    assert sam.delete(url).status_code == 404
    kid = as_person("kid")
    r = kid.put(url, json={"secret": PASSWORD, "new_password": "kids own folder words"})
    assert r.status_code == 403 and kid.get("/api/storage/encrypted-shares").json() == {"folders": []}
    details = [e[2]["details"] for e in events]
    assert details[:3] == [
        {"share": "Secret", "person": "sam", "action": "added"},
        {"share": "Secret", "person": "sam", "action": "changed"},
        {"share": "Secret", "person": "sam", "action": "removed"},
    ]
    assert details[3] == {"share": "Secret", "why": "encshare_no_own_password"}
    said = str(events) + caplog.text
    assert all(s not in said for s in (PASSWORD, SAM_OWN, "a newer set of own words", "kids own folder words"))


def test_own_passwords_on_zfs_are_set_with_no_secret_on_a_command_line(zfs, events, as_person):
    r = as_person("sam").put(
        "/api/storage/shares/Vault/own-password", json={"secret": PASSWORD, "new_password": SAM_OWN}
    )
    assert r.status_code == 200 and r.json()["own_password"] is True
    assert all(SAM_OWN not in " ".join(c) and PASSWORD not in " ".join(c) for c in zfs.calls)  # never on argv


def test_too_many_tries_answer_429(pool, events, as_person, monkeypatch):
    monkeypatch.setattr(esp, "GUESS_LIMIT", 1)
    url = "/api/storage/shares/Secret/encryption-people"
    admin = as_person("admin", ("*",))
    assert admin.put(url, json={"people": ["sam"], "secret": "wrong wrong"}).status_code == 403
    r = admin.put(url, json={"people": ["sam"], "secret": PASSWORD})
    assert r.status_code == 429 and r.json()["error"] == "encshare_rate_limited"


# --- t3fix-1: from the test-VM trial ----------------------------------------------------------------
def test_each_route_counts_only_its_own_wrong_secrets(client, auth_headers, pool, events):
    """A normal administrator's sequence (the list changed several times in a minute) is never held
    up: right secrets don't count. Wrong ones do, per route: the people list's own count does not
    stop another route."""
    url = "/api/storage/shares/Secret/encryption-people"
    for people in (["sam"], ["sam", "Den"]) * 3:  # six right ones: the old shared 5 a minute said 429
        r = client.put(url, headers=auth_headers, json={"people": people, "secret": PASSWORD})
        assert r.status_code == 200, r.text
    for _ in range(5):
        r = client.put(url, headers=auth_headers, json={"people": ["sam"], "secret": "a wrong folder password"})
        assert r.status_code == 403
    r = client.put(url, headers=auth_headers, json={"people": ["sam"], "secret": PASSWORD})
    assert r.status_code == 429  # five wrong ones a minute on this route: held, right or wrong
    own = "/api/storage/shares/Secret/own-password"
    r = client.put(own, headers=auth_headers, json={"secret": PASSWORD, "new_password": SAM_OWN})
    assert r.status_code != 429 and r.json()["error"] == "encshare_not_listed"  # its own count
    assert PASSWORD not in str(events) and "a wrong folder password" not in str(events)


def test_the_unlock_route_counts_only_wrong_secrets(pool, as_person, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import encrypted_shares as routes
    from backend.errors import register_error_handlers

    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    register_error_handlers(app)
    sam = AuthenticatedPrincipal(user_id="u-sam", username="sam", role_id="share_user", scopes=["files:write"])
    app.dependency_overrides[get_current_principal] = lambda: sam
    monkeypatch.setattr("backend.users_db.log_security_event", lambda *a, **k: None)
    web = TestClient(app)
    url = "/api/storage/shares/Secret/unlock"
    for _ in range(7):  # locked and opened again and again: right every time, never held
        assert web.post("/api/storage/shares/Secret/lock").status_code == 200
        assert web.post(url, json={"secret": PASSWORD}).status_code == 200
    es.lock("Secret")
    for _ in range(5):
        assert web.post(url, json={"secret": "not it at all"}).status_code == 403
    assert web.post(url, json={"secret": PASSWORD}).status_code == 429


def test_who_can_open_leaves_out_people_off_an_encrypted_folders_list(pool, monkeypatch):
    """Files' "Who can open" read share access only: someone taken off the folder's own list (or an
    administrator never on it) still showed, though Samba and Files no longer let them in."""
    from backend.services import share_access

    monkeypatch.setattr(share_access, "known_shares", lambda: [{"name": "Secret", "path": pool.path, "samba": None}])
    share_access.save_config({"default_level": "read", "shares": {}})
    users = [
        {"username": "admin", "role_id": "admin"},
        {"username": "sam", "role_id": "share_user"},
        {"username": "Den", "role_id": "share_user"},
        {"username": "kid", "role_id": "share_user"},
    ]

    def off():
        (share,) = share_access.who_can_open(users)["shares"]
        return sorted(p["username"] for p in share["people"] if p.get("off_list"))

    assert off() == ["admin", "kid"]
    esp.set_people("Secret", ["sam"], PASSWORD)
    assert off() == ["Den", "admin", "kid"]
    monkeypatch.setattr(share_access, "known_shares", lambda: [{"name": "Plain", "path": "/x/Plain", "samba": None}])
    assert off() == []  # a folder that is not encrypted: share access alone


def test_a_locked_encrypted_folder_is_said_locked(pool):
    """Files said "This folder is empty" with Upload and New folder in a locked one (its empty place)."""
    from backend.api.files import browse

    assert browse.locked_encrypted(pool.path) is False  # open after making
    es.lock("Secret")
    assert browse.locked_encrypted(pool.path) is True
    assert browse.locked_encrypted(os.path.join(pool.path, "inside")) is True
    assert browse.locked_encrypted(os.path.dirname(pool.path)) is False


def test_a_locked_encrypted_folder_on_zfs_is_said_locked(zfs):
    from backend.api.files import browse

    assert browse.locked_encrypted(zfs.path) is False
    folder_zfs_shares.lock("Vault")
    assert browse.locked_encrypted(zfs.path) is True
    assert browse.locked_encrypted(os.path.dirname(zfs.path)) is False  # the pool around it is not
