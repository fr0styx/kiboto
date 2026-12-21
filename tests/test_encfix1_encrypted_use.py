"""encfix-1: encrypted folders are never given to apps, virtual machines or light machines (listed
nor taken at use); an encrypted shared folder on btrfs/ext4 is made on Kiboto OS, where the web
process is not root (the host door hands it the one folder it writes in, beside the share); a
making that fails tidies up; a wrong password is refused alike for both kinds of encrypted folder."""

from __future__ import annotations

import os
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend import config, encrypted_places, fsutil, owned
from backend.services import encrypted_share_state as st
from backend.services import encrypted_shares as es
from backend.services import folder_keyslots as fk

ADMIN = SimpleNamespace(username="admin", has_scope=lambda s: True)


@pytest.fixture
def places(tmp_path, monkeypatch):
    """Inside the storage: Secret, an encrypted shared folder; Family, a plain one; Taxes, an open
    FEAT-13 encrypted folder below the opened views' root."""
    base = Path(os.path.realpath(config.POOL_PATH)) / f"encfix-{uuid.uuid4().hex[:8]}"
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "places.json"))
    monkeypatch.setattr(fsutil, "ENCRYPTED_ROOT", str(base / "encrypted"))
    found = SimpleNamespace(
        base=str(base),
        secret=str(base / "Secret"),
        family=str(base / "Family"),
        taxes=str(base / "encrypted" / "Taxes"),
    )
    for p in (found.secret, found.family, found.taxes):
        os.makedirs(p)
    encrypted_places.register(found.secret, "gocryptfs", "a1b2c3d4e5f60718")
    yield found
    shutil.rmtree(base, ignore_errors=True)


# --- the one check -------------------------------------------------------------------------------
def test_the_one_check_names_the_folder(places):
    why = encrypted_places.refused_for_programs(places.secret, "Secret")
    assert why == "Secret is encrypted. " + encrypted_places.NOT_FOR_PROGRAMS
    assert encrypted_places.refused_for_programs(os.path.join(places.secret, "Films"))
    assert encrypted_places.refused_for_programs(places.taxes)  # a FEAT-13 folder too
    assert encrypted_places.refused_for_programs(places.family) == ""
    assert encrypted_places.refused_for_programs("") == ""


# --- apps ------------------------------------------------------------------------------------------
@pytest.fixture
def app_shares(places, monkeypatch):
    from backend.services import app_catalog as ac

    monkeypatch.setattr(ac, "share_mounts", lambda: {"Secret": places.secret, "Family": places.family})
    return places


def test_apps_are_never_offered_an_encrypted_share(app_shares):
    from backend.services import app_catalog as ac
    from backend.services import apps_new_place

    assert ac.share_mounts_for_apps() == {"Family": app_shares.family}
    assert apps_new_place.shares() == {"Family": app_shares.family}
    with pytest.raises(ValueError, match="Secret is encrypted"):
        apps_new_place.set_offered([{"name": "secret"}])


def test_an_install_refuses_an_encrypted_share_or_place(app_shares):
    from backend.services import app_catalog as ac

    sync = ac.get_catalog_app("syncthing")
    assert ac.share_folder_paths(sync, {"data": "Family"}) == ({"data": app_shares.family}, None)
    on, why = ac.share_folder_paths(sync, {"data": "Secret"})
    assert on == {} and why == "Secret is encrypted. " + encrypted_places.NOT_FOR_PROGRAMS
    folder, why = ac.app_dir_for(app_shares.secret, "syncthing")
    assert folder == "" and "is encrypted" in why and not os.path.exists(os.path.join(app_shares.secret, "syncthing"))
    folder, why = ac.app_dir_for(app_shares.family, "syncthing")
    assert why == "" and folder == os.path.join(app_shares.family, "syncthing")


def test_the_media_library_is_never_an_encrypted_share(places, monkeypatch):
    from backend.hardware import pal_storage
    from backend.services import app_catalog as ac

    listed = [SimpleNamespace(name="Media", mountpoint=places.secret)]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: listed))
    assert ac.media_library_bind({"media_library": "/media"}) is None
    listed.append(SimpleNamespace(name="Videos", mountpoint=places.family))
    assert ac.media_library_bind({"media_library": "/media"}) == f"{places.family}:/media:ro"


def test_the_install_dialog_lists_no_encrypted_share(client, auth_headers, app_shares):
    got = client.get("/api/docker/catalog/syncthing/share-folders", headers=auth_headers).json()
    assert [s["name"] for s in got["shares"]] == ["Family"]


def test_compose_files_and_edits_refuse_an_encrypted_bind(places):
    from backend.services import operator_mounts
    from backend.services.compose_apply import ComposeError

    plain = {"HostConfig": {"Binds": [f"{places.family}:/data", "named:/cache"]}}
    operator_mounts.require(ADMIN, None, [plain])
    for body in (
        {"HostConfig": {"Binds": [f"{places.secret}/Films:/media:ro"]}},
        {"HostConfig": {"Mounts": [{"Type": "bind", "Source": places.taxes, "Target": "/t"}]}},
    ):
        with pytest.raises(ComposeError, match="is encrypted"):  # an administrator too: no password allows it
            operator_mounts.require(ADMIN, None, [plain, body])
    with pytest.raises(ComposeError):
        operator_mounts.require(ADMIN, None, [], [places.secret])


# --- virtual machines ----------------------------------------------------------------------------------
def test_machines_are_never_offered_or_given_an_encrypted_share(places, monkeypatch):
    from backend.api import vms_more
    from backend.hardware import pal_storage
    from backend.services import vm_store, vm_virtiofs

    listed = [
        SimpleNamespace(name="Secret", mountpoint=places.secret, export_smb=True),
        SimpleNamespace(name="Family", mountpoint=places.family, export_smb=True),
    ]
    monkeypatch.setattr(pal_storage, "get_storage_platform", lambda: SimpleNamespace(list_shares=lambda: listed))
    monkeypatch.setattr(vms_more, "_host_name", lambda: "nas")
    monkeypatch.setattr(vm_store, "_vm_share_roots", lambda: [places.base])
    got = vms_more.share_folders(ADMIN)
    assert [f["name"] for f in got["folders"]] == ["Family"]
    vm_store.refuse_encrypted_shares([{"host_path": places.family}, "not a dict"])
    with pytest.raises(HTTPException) as e:
        vm_store.refuse_encrypted_shares([{"host_path": places.family}, {"host_path": places.secret}])
    assert e.value.status_code == 400 and e.value.detail.startswith("Host share 2: ") and "encrypted" in e.value.detail
    assert vm_virtiofs.checked_folder(places.family) == places.family
    with pytest.raises(ValueError, match="is encrypted"):  # root's own check before virtiofsd starts
        vm_virtiofs.checked_folder(places.secret)


def test_a_machine_with_an_encrypted_share_does_not_start(places, monkeypatch):
    from backend.services import vm_start_checks

    vm = {"id": "a1", "host_shares": [{"host_path": places.family}, {"host_path": places.secret}]}
    problem = vm_start_checks.encrypted_share_problem(vm)
    assert problem is not None and problem["slug"] == "vm_encrypted_share" and "is encrypted" in problem["text"]
    assert vm_start_checks.encrypted_share_problem({"host_shares": [{"host_path": places.family}]}) is None
    monkeypatch.setattr(vm_start_checks, "held_problem", lambda vm: None)
    assert vm_start_checks.start_problem(vm, [vm], lambda i: False) == problem


# --- light machines ---------------------------------------------------------------------------------------
def test_light_machines_are_never_offered_or_given_an_encrypted_share(places, monkeypatch):
    from backend.services import lxc_host, lxc_machines, path_access, shared_folders
    from backend.services.lxc_rules import Refused

    monkeypatch.setattr(shared_folders, "in_a_shared_folder", lambda p: True)
    monkeypatch.setattr(path_access, "user_can_access_path", lambda p, who: True)
    may_use = lxc_machines.may_use_for(ADMIN)
    assert may_use(places.family) and not may_use(places.secret)
    lxc_machines._givable([{"path": places.family}], may_use)
    with pytest.raises(Refused, match="Secret is encrypted"):
        lxc_machines._givable([{"path": places.secret}], may_use)
    with pytest.raises(Refused, match="give"):
        lxc_machines._givable([{"path": places.family}], lambda p: False)
    lxc_host._shares_ok({"shares": [{"path": places.family}]})  # root checks again at create, change and start
    with pytest.raises(Refused, match="is encrypted"):
        lxc_host._shares_ok({"shares": [{"path": places.family}, {"path": places.secret}]})


# --- making an encrypted shared folder without root ------------------------------------------------------
def test_the_hidden_folder_is_known_by_its_shape_only():
    assert st.is_cipher_root("/mnt/pools/tank/.kiboto-crypt/Secret")
    for not_one in (
        "/mnt/pools/tank/.kiboto-crypt",
        "/mnt/pools/tank/.kiboto-crypt/Secret/data",
        "/mnt/pools/tank/Secret",
        "/mnt/pools/tank/.kiboto-crypt/.kiboto-crypt",
        "/mnt/pools/.kiboto-crypt/x/.kiboto-crypt/Secret",
        "/mnt/pools/.kiboto-encrypted/x/.kiboto-crypt/Secret",
        "/mnt/pools/tank/../.kiboto-crypt/Secret",
        "relative/.kiboto-crypt/Secret",
        "/.kiboto-crypt/Secret",
        "",
    ):
        assert not st.is_cipher_root(not_one), not_one


@pytest.fixture
def handed(monkeypatch):
    """Root's hand-over, as the test's own user: what would be handed is noted and given its mode."""
    done: list[tuple[str, str, str, int]] = []

    def hand(folder, user, group, mode):
        done.append((folder, user, group, mode))
        os.chmod(folder, mode)
        return True

    monkeypatch.setattr(owned, "hand_to_people", hand)
    monkeypatch.setattr(owned, "_ids", lambda user, group: (os.getuid(), os.getgid()))
    return done


def test_root_hands_over_exactly_the_hidden_folder(places, handed, tmp_path):
    root = os.path.join(places.base, st.HIDDEN, "Vault")
    os.makedirs(root)
    assert es.give_place(root) is True and handed == [(root, "nobody", "users", 0o770)]
    assert es.give_place(places.family) is False and len(handed) == 1  # any other folder: not this one's
    assert es.give_place(os.path.join(root, "data")) is False
    outside = tmp_path / "elsewhere" / st.HIDDEN / "Vault"  # beside a folder outside the storage
    outside.mkdir(parents=True)
    with pytest.raises(ValueError):
        es.give_place(str(outside))
    real = os.path.join(places.base, "real")
    os.makedirs(os.path.join(real, "Vault"))
    os.makedirs(os.path.join(places.base, "Linked"))
    os.symlink(real, os.path.join(places.base, "Linked", st.HIDDEN))
    with pytest.raises(ValueError):  # through a link
        es.give_place(os.path.join(places.base, "Linked", st.HIDDEN, "Vault"))
    assert len(handed) == 1


def test_a_hand_over_that_did_not_happen_is_an_error(places, monkeypatch):
    root = os.path.join(places.base, st.HIDDEN, "Vault")
    os.makedirs(root, mode=0o755)
    os.chmod(root, 0o755)
    monkeypatch.setattr(owned, "hand_to_people", lambda *a: False)
    monkeypatch.setattr(owned, "_ids", lambda user, group: (65534, 100))
    with pytest.raises(RuntimeError):
        es.give_place(root)


def test_the_protection_of_hidden_folders_stays_for_everything_else(places, monkeypatch):
    """files.to_people (a door operation) still refuses anything in .kiboto-crypt, as root."""
    root = os.path.join(places.base, st.HIDDEN, "Vault")
    os.makedirs(root)
    given = []
    monkeypatch.setattr(owned, "_me", lambda: 0)
    monkeypatch.setattr(owned, "_through_door", lambda: False)
    monkeypatch.setattr(owned, "_give", lambda *a, **k: given.append(a))
    assert owned.to_people(root, "nobody", "users", 0o770) is False and given == []


def test_the_doors_share_folder_hands_over_the_hidden_folder_it_makes(places, monkeypatch):
    from backend.hardware import pal_storage
    from backend.services import host_door

    made, gave = [], []

    def make_share_folder(path, quota_bytes=0):
        os.makedirs(path, exist_ok=True)
        made.append((path, quota_bytes))
        return {"made": "folder", "quota": None}

    monkeypatch.setattr(
        pal_storage, "get_storage_platform", lambda: SimpleNamespace(make_share_folder=make_share_folder)
    )
    monkeypatch.setattr(es, "give_place", lambda path: gave.append(path) or st.is_cipher_root(path))
    op = host_door.OPERATIONS["storage.share_folder"]
    root = os.path.join(places.base, st.HIDDEN, "Vault")
    assert op.run(path=root, quota_bytes=5 << 30) == {"made": "folder", "quota": None}
    assert made == [(root, 5 << 30)] and gave == [root]
    op.run(path=os.path.join(places.base, "Plain"), quota_bytes=0)
    assert gave[-1] == os.path.join(places.base, "Plain")  # looked at, and left as it is (not one)
    with pytest.raises(ValueError):
        op.run(path="/etc/x", quota_bytes=0)
    assert len(made) == 2


# --- the engine: made, refused, tidied --------------------------------------------------------------------
@pytest.fixture
def engine(places, tmp_path, monkeypatch):
    from tests.test_fgcfs1_encrypted_shares import Fake

    monkeypatch.setattr(st, "RECORD_FILE", str(tmp_path / "encrypted_shares.json"))
    monkeypatch.setattr(st, "MOUNTINFO", str(tmp_path / "mountinfo"))
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})
    fake = Fake(tmp_path / "mountinfo")
    monkeypatch.setattr(es, "_gocryptfs", fake.gocryptfs)
    monkeypatch.setattr("backend.services.host_basics.run", fake.host_run)
    monkeypatch.setattr(es, "_serve", lambda close_sessions=False: None)
    monkeypatch.setattr(es, "_through_door", lambda: False)
    monkeypatch.setattr(es, "protect", lambda path: True)
    monkeypatch.setattr(os, "geteuid", lambda: 999)  # the web process's own user, as on Kiboto OS
    from backend.hardware import pal_storage

    def make_share_folder(path, quota_bytes=0):
        os.makedirs(path, exist_ok=True)
        return {"made": "folder", "quota": None}

    monkeypatch.setattr(
        pal_storage, "get_storage_platform", lambda: SimpleNamespace(make_share_folder=make_share_folder)
    )
    return places


def _prepared(places, name="Vault"):
    path = os.path.join(places.base, name)
    es.prepare(name, path, None)
    os.makedirs(path, exist_ok=True)
    return path


def test_a_place_kiboto_cannot_write_in_is_said_and_tidied(engine, monkeypatch):
    """Before: the door's refusal was silent and the making failed later with EACCES on data."""
    path = _prepared(engine)
    root, real_access = st.cipher_root(path), os.access
    monkeypatch.setattr(os, "access", lambda p, mode: p != root and real_access(p, mode))
    with pytest.raises(es.EncryptedShareError, match="can't write in it"):
        es.create("Vault", "correct horse battery staple")
    assert not os.path.exists(root) and not os.path.exists(os.path.dirname(root))  # .kiboto-crypt too


def test_as_root_the_place_is_handed_over_here(engine, monkeypatch, handed):
    monkeypatch.setattr(os, "geteuid", lambda: 0)  # a Companion run as root: no host door
    path = _prepared(engine)
    made = es.create("Vault", "correct horse battery staple")
    assert made["recovery_key"] and handed == [(st.cipher_root(path), "nobody", "users", 0o770)]


def test_a_failed_making_leaves_only_what_root_must_remove_and_that_is_taken_again(engine, monkeypatch):
    from backend import merged_folders
    from backend.hardware.pal import generic_linux

    path = _prepared(engine)
    root = st.cipher_root(path)
    real_rmdir = os.rmdir

    def root_only(p, *a, **k):  # the hidden folders are root's on Kiboto OS
        if p in (root, os.path.dirname(root)):
            raise PermissionError(13, "Permission denied", p)
        return real_rmdir(p, *a, **k)

    def no_box(where, box):
        Path(where).write_text("half")  # a box that was being written when it failed
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "rmdir", root_only)
    monkeypatch.setattr(fk, "write_box", no_box)
    with pytest.raises(OSError):
        es.create("Vault", "correct horse battery staple")
    assert os.path.isdir(root) and os.listdir(root) == []  # gocryptfs's files and the box are gone
    es.abandon("Vault")
    monkeypatch.setattr(es, "why_not_here", lambda: "")
    monkeypatch.setattr(generic_linux, "fs_of", lambda p, *a: "btrfs")
    monkeypatch.setattr(merged_folders, "of", lambda p: None)
    es.refuse_new(path)  # the empty folder left is made again
    Path(root, "stranger").write_text("x")
    with pytest.raises(ValueError) as e:
        es.refuse_new(path)
    assert getattr(e.value, "key", "") == "taken"
    os.unlink(os.path.join(root, "stranger"))


def test_a_tidy_never_removes_files_it_did_not_make(engine, monkeypatch):
    path = _prepared(engine)
    data = st.cipher_dir(path)

    def init_then_fail(args, feed, tool="gocryptfs"):
        Path(args[-1], "gocryptfs.conf").write_text("{}")
        Path(args[-1], "someone-elses").write_text("x")
        return 1, "no"

    monkeypatch.setattr(es, "_gocryptfs", init_then_fail)
    with pytest.raises(es.EncryptedShareError):
        es.create("Vault", "correct horse battery staple")
    assert sorted(os.listdir(data)) == ["gocryptfs.conf", "someone-elses"]
