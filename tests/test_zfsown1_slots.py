"""People's own passwords for an encrypted shared folder on ZFS (zfsown-1): the host door's ninth
encryption operation fenc.slots (owner, 21 Dec), which sets or takes out a person's slot in the
folder's key box (a property of its dataset that only root writes), and the web side that uses it:
the own-password routes, the list editor, and an account's deletion.

Checked here against a pretend ZFS: a slot is set only with the folder's password, its recovery
key or that person's own password; a foreign folder id and a box changed meanwhile are refused and
nothing is written; every other slot stays as it was; fenc.unlock opens with an own password; and
no secret is on a command line, in a log, in the door's audit or in an answer."""

from __future__ import annotations

import json
import logging
import os
import threading
from types import SimpleNamespace

import pytest

from backend import config, encrypted_places
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.services import encrypted_share_people as esp
from backend.services import folder_keyslots as fk
from backend.services import folder_zfs, folder_zfs_shares, folder_zfs_state, host_door
from backend.services.encrypted_shares import EncryptedShareError
from tests.fzfs1_fake import FakeZfs

PASSWORD = "correct horse battery staple"
SAM_OWN = "sams very own folder words"
DEN_OWN = "dens very own folder words"
SAM_NEXT = "sams newer own folder words"
SEALED = "a secret sealed to the machine"
ACCOUNTS = ["admin", "sam", "Den", "kid"]
SECRETS = (PASSWORD, SAM_OWN, DEN_OWN, SAM_NEXT, SEALED)


@pytest.fixture(autouse=True)
def quick_keys(monkeypatch):
    """Argon2id as cheap as a box allows: the tests are about the slots, not the stretching."""
    monkeypatch.setattr(fk, "ARGON2", {"t": 1, "m": 8, "p": 1})


@pytest.fixture
def served(monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr("backend.services.samba_engine.refresh_access", lambda **kw: calls.append(("samba", "")))
    monkeypatch.setattr("backend.services.smb_sessions.close_person", lambda name, **kw: calls.append(("close", name)))
    monkeypatch.setattr("backend.users_db.list_users", lambda *a, **k: [{"username": u} for u in ACCOUNTS])
    return calls


@pytest.fixture
def zfs(tmp_path, monkeypatch, served):
    """A ZFS pool "tank" with the encrypted shared folder Vault (sam and Den on its list), its record
    and register in the test's own folder; no door here, so fenc.* run in this process."""
    pools = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    monkeypatch.setattr(encrypted_places, "PLACES_FILE", str(tmp_path / "encrypted_places.json"))
    monkeypatch.setattr(folder_zfs_state, "RECORD_FILE", str(tmp_path / "encrypted_shares_zfs.json"))
    monkeypatch.setattr(esp, "_wrong", {})
    monkeypatch.setattr(folder_zfs.door, "available", lambda sock=None: False)
    fake = FakeZfs(tmp_path / "mountinfo", "tank", pools / "tank")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", fake.mountinfo)
    monkeypatch.setattr(folder_zfs, "run", fake)
    monkeypatch.setattr(folder_zfs_shares, "_serve_again", lambda path: None)
    monkeypatch.setattr(folder_zfs_shares, "_wrong", {})
    nfs = SimpleNamespace(list_exports=lambda: [], apply_exports=lambda: None)
    monkeypatch.setattr("backend.services.nfs_engine.get_nfs_engine", lambda: nfs)
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(pool_registry, "protect_zfs_folder", lambda path, do: True)
    fake.recovery = folder_zfs_shares.make("tank", "Vault", PASSWORD, ["sam", "Den"])["recovery_key"]
    fake.path, fake.served = os.path.join(fake.top, "Vault"), served
    fake.folder_id = folder_zfs_state.folders()[fake.path]["id"]
    return fake


def box_of(zfs) -> str:
    return zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP]


def slots_of(zfs) -> dict[str, dict]:
    return {s["id"]: s for s in json.loads(box_of(zfs))["slots"]}


def persons(zfs) -> list[str]:
    return [s["person"] for s in fk.slots(box_of(zfs)) if s["kind"] == "person"]


def ask(zfs, action, people, secret="", new_password="", box_was=None, folder_id=None):
    """fenc.slots as the door runs it."""
    was = folder_zfs.box_digest(box_of(zfs)) if box_was is None else box_was
    fid = zfs.folder_id if folder_id is None else folder_id
    return folder_zfs.slots_here("tank", "Vault", fid, action, people, secret, new_password, was)


def no_secret_on_a_command_line(zfs) -> bool:
    return all(s not in " ".join(c) for c in zfs.calls for s in SECRETS)


# --- the door's operation --------------------------------------------------------------------------------
def test_the_ninth_operation_takes_exactly_its_arguments():
    op = host_door.OPERATIONS["fenc.slots"]
    args = {
        "pool_id": "tank",
        "name": "Vault",
        "folder_id": "fz-1",
        "action": "remove",
        "people": ["sam"],
        "secret": "",
        "new_password": "",
        "box_was": "0" * 64,
    }
    assert host_door._checked({"op": "fenc.slots", "args": args})[1] == args
    assert op.at_once == 2  # each set stretches a password: never every one of the door's places
    with pytest.raises(ValueError, match="takes"):
        host_door._checked({"op": "fenc.slots", "args": {**args, "key": "x"}})
    with pytest.raises(ValueError, match="must be list"):
        host_door._checked({"op": "fenc.slots", "args": {**args, "people": "sam"}})
    with pytest.raises(ValueError, match="too long"):
        host_door._checked({"op": "fenc.slots", "args": {**args, "secret": "x" * 257}})


def test_an_own_slot_is_set_with_the_folder_password_and_every_other_slot_stays_as_it_was(zfs):
    before = slots_of(zfs)
    done = ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN)
    assert done == {"people": ["sam"], "changed": True}
    after = slots_of(zfs)
    assert set(after) == {"password", "recovery", "person:sam"}
    assert {k: after[k] for k in before} == before  # the folder's password and recovery key untouched
    ask(zfs, "set", ["Den"], zfs.recovery.lower(), DEN_OWN)  # the recovery key, typed in small letters
    assert {k: v for k, v in slots_of(zfs).items() if k != "person:den"} == after
    assert no_secret_on_a_command_line(zfs) and all(f is None for f in zfs.feeds[-4:])


def test_an_own_password_opens_the_folder_through_fenc_unlock(zfs):
    ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN)
    folder_zfs.lock_here("tank", "Vault")
    assert folder_zfs.unlock_here("tank", "Vault", SAM_OWN)["status"] == "unlocked"


def test_a_person_changes_their_own_with_their_own_but_never_with_someone_elses(zfs):
    ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN)
    ask(zfs, "set", ["Den"], PASSWORD, DEN_OWN)
    assert ask(zfs, "set", ["SAM"], SAM_OWN, SAM_NEXT) == {"people": ["Den", "SAM"], "changed": True}
    before = box_of(zfs)
    for secret in (DEN_OWN, SAM_OWN, "not the password at all"):  # someone else's, the old one, a wrong one
        with pytest.raises(ValueError) as e:
            ask(zfs, "set", ["sam"], secret, "yet another set of words")
        assert str(e.value) == folder_zfs.WRONG
    assert box_of(zfs) == before


def test_a_slot_sealed_to_the_tpm_does_not_make_an_own_password(zfs):
    box = fk.add_slot(box_of(zfs), zfs.folder_id, PASSWORD, "tpm", SEALED)
    zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP] = box
    with pytest.raises(ValueError, match="does not open"):
        ask(zfs, "set", ["sam"], SEALED, SAM_OWN)
    assert box_of(zfs) == box


def test_a_foreign_folder_id_is_refused_and_nothing_is_written(zfs):
    before, sets = box_of(zfs), len([c for c in zfs.calls if c[1] == "set"])
    with pytest.raises(ValueError, match="another folder"):
        ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN, folder_id="fz-someone-else")
    with pytest.raises(ValueError, match="another folder"):
        ask(zfs, "remove", ["sam"], folder_id="fz-someone-else")
    assert box_of(zfs) == before and len([c for c in zfs.calls if c[1] == "set"]) == sets


def test_a_box_changed_since_it_was_read_is_refused(zfs):
    stale = folder_zfs.box_digest(box_of(zfs))
    ask(zfs, "set", ["Den"], PASSWORD, DEN_OWN)
    now = box_of(zfs)
    with pytest.raises(RuntimeError) as e:
        ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN, box_was=stale)
    assert str(e.value) == folder_zfs.CHANGED and box_of(zfs) == now


def test_a_box_changed_between_the_read_and_the_write_is_not_overwritten(zfs, monkeypatch):
    other = fk.add_slot(box_of(zfs), zfs.folder_id, PASSWORD, "person", DEN_OWN, person="Den")
    sealed = fk.add_slot

    def meanwhile(*a, **kw):  # another writer (not this door) changes the box while sam's is made
        made = sealed(*a, **kw)
        zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP] = other
        return made

    monkeypatch.setattr(fk, "add_slot", meanwhile)
    with pytest.raises(RuntimeError) as e:
        ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN)
    assert str(e.value) == folder_zfs.CHANGED and box_of(zfs) == other  # Den's change kept


def test_two_changes_at_once_from_one_read_one_is_written_the_other_refused(zfs):
    was = folder_zfs.box_digest(box_of(zfs))
    start, said = threading.Barrier(2), {}

    def change(person, words):
        start.wait()
        try:
            said[person] = ask(zfs, "set", [person], PASSWORD, words, box_was=was)["people"]
        except RuntimeError as e:
            said[person] = str(e)

    threads = [threading.Thread(target=change, args=a) for a in (("sam", SAM_OWN), ("Den", DEN_OWN))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    refused = [p for p, v in said.items() if v == folder_zfs.CHANGED]
    written = [p for p, v in said.items() if v == [p]]
    assert len(refused) == 1 and len(written) == 1 and persons(zfs) == written


def test_removal_takes_no_secret_and_only_ever_takes_own_slots_out(zfs):
    ask(zfs, "set", ["sam"], PASSWORD, SAM_OWN)
    ask(zfs, "set", ["Den"], PASSWORD, DEN_OWN)
    before = slots_of(zfs)
    with pytest.raises(ValueError, match="no secret"):
        ask(zfs, "remove", ["sam"], PASSWORD)
    assert ask(zfs, "remove", ["SAM", "password", "recovery"]) == {"people": ["Den"], "changed": True}
    assert slots_of(zfs) == {k: v for k, v in before.items() if k != "person:sam"}
    sets = len([c for c in zfs.calls if c[1] == "set"])
    assert ask(zfs, "remove", ["kid"]) == {"people": ["Den"], "changed": False}  # none of hers: not written
    assert len([c for c in zfs.calls if c[1] == "set"]) == sets


@pytest.mark.parametrize(
    "action, people, secret, new_password, box_was",
    [
        ("set", ["sam", "Den"], PASSWORD, SAM_OWN, None),  # one person at a time
        ("set", ["sam"], "", SAM_OWN, None),
        ("set", ["sam"], PASSWORD, "short", None),
        ("remove", ["sam"], "", SAM_OWN, None),
        ("drop", ["sam"], "", "", None),
        ("remove", [], "", "", None),
        ("remove", ["../sam"], "", "", None),
        ("remove", ["a b"], "", "", None),
        ("remove", [7], "", "", None),
        ("remove", [f"p{i}" for i in range(33)], "", "", None),
        ("remove", ["sam"], "", "", "not a digest"),
    ],
)
def test_what_the_door_is_given_is_checked_before_anything_is_written(
    zfs, action, people, secret, new_password, box_was
):
    before = box_of(zfs)
    with pytest.raises(ValueError):
        ask(zfs, action, people, secret, new_password, box_was=box_was)
    assert box_of(zfs) == before


def test_the_door_answers_and_audits_without_a_secret(zfs, tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    args = {"pool_id": "tank", "name": "Vault", "folder_id": zfs.folder_id, "action": "set", "people": ["sam"]}
    args |= {"secret": PASSWORD, "new_password": SAM_OWN, "box_was": folder_zfs.box_digest(box_of(zfs))}
    answer = host_door.handle({"op": "fenc.slots", "args": args}, 0)
    assert answer == {"ok": True, "result": {"people": ["sam"], "changed": True}}
    wrong = {**args, "secret": DEN_OWN, "box_was": folder_zfs.box_digest(box_of(zfs))}
    refused = host_door.handle({"op": "fenc.slots", "args": wrong}, 0)
    assert refused["ok"] is False and refused["kind"] == "value" and refused["error"] == folder_zfs.WRONG
    stale = host_door.handle({"op": "fenc.slots", "args": args}, 0)  # the digest of the box before
    assert stale["ok"] is False and stale["kind"] == "runtime" and stale["error"] == folder_zfs.CHANGED
    said = (tmp_path / "door-audit.log").read_text() + caplog.text + json.dumps([answer, refused, stale])
    assert "fenc.slots" in said and all(s not in said for s in SECRETS)
    assert no_secret_on_a_command_line(zfs)


def test_the_web_process_asks_the_door_for_fenc_slots(monkeypatch):
    asked = []
    monkeypatch.setattr(folder_zfs.door, "via", lambda op, here, **kw: asked.append((op, here, kw)) or {})
    folder_zfs.slots("tank", "Vault", "fz-1", "remove", ["sam"], "", "", "0" * 64)
    ((op, here, kw),) = asked
    assert op == "fenc.slots" and here is folder_zfs.slots_here
    assert sorted(kw) == sorted(host_door.OPERATIONS["fenc.slots"].args)


def test_the_other_box_writers_are_refused_too_when_the_box_changed_meanwhile(zfs, monkeypatch):
    real = fk.change_password

    def meanwhile(box, *a):
        zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP] = fk.add_slot(box, zfs.folder_id, PASSWORD, "tpm", SEALED)
        return real(box, *a)

    monkeypatch.setattr(fk, "change_password", meanwhile)
    with pytest.raises(RuntimeError) as e:
        folder_zfs.password_here("tank", "Vault", PASSWORD, "a brand new password")
    assert str(e.value) == folder_zfs.CHANGED and "tpm" in slots_of(zfs)


# --- the web side ----------------------------------------------------------------------------------------
def test_the_whole_own_password_lifecycle_on_zfs(zfs):
    done = esp.set_own("Vault", "SAM", PASSWORD, SAM_OWN)
    assert done == {"name": "Vault", "person": "sam", "own_password": True, "changed": False}
    assert persons(zfs) == ["sam"] and folder_zfs_state.folders()[zfs.path]["with_passwords"] == ["sam"]
    (sam,) = esp.listing("sam", manager=False)
    assert sam["own_passwords"] is True and sam["own_password"] is True
    (adm,) = esp.listing("admin", manager=True)
    assert adm["people_with_passwords"] == ["sam"]
    folder_zfs_shares.lock("Vault")
    folder_zfs_shares.unlock("Vault", SAM_OWN)  # her own password opens it (fenc.unlock)
    assert esp.set_own("Vault", "sam", SAM_OWN, SAM_NEXT)["changed"] is True
    with pytest.raises(EncryptedShareError) as e:
        esp.set_own("Vault", "sam", SAM_OWN, "and yet another set of words")  # the old one is gone
    assert e.value.key == "wrong_secret"
    assert esp.remove_own("Vault", "sam") == {"name": "Vault", "person": "sam", "own_password": False}
    assert persons(zfs) == [] and folder_zfs_state.folders()[zfs.path]["with_passwords"] == []
    with pytest.raises(LookupError):
        esp.remove_own("Vault", "sam")
    folder_zfs_shares.lock("Vault")
    with pytest.raises(EncryptedShareError):
        folder_zfs_shares.unlock("Vault", SAM_NEXT)
    folder_zfs_shares.unlock("Vault", PASSWORD)  # the folder's password still opens it
    assert no_secret_on_a_command_line(zfs)


def test_only_people_on_the_list_and_the_rules_for_passwords(zfs):
    with pytest.raises(PermissionError):
        esp.set_own("Vault", "admin", PASSWORD, "an admins own folder words")
    with pytest.raises(ValueError):
        esp.set_own("Vault", "sam", PASSWORD, "short")
    assert persons(zfs) == []


def test_wrong_secrets_count_toward_the_folders_limit(zfs, monkeypatch):
    monkeypatch.setattr(esp, "GUESS_LIMIT", 2)
    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    for secret in ("wrong wrong wrong", DEN_OWN):  # a wrong one, and someone else's own password
        with pytest.raises(EncryptedShareError) as e:
            esp.set_own("Vault", "sam", secret, SAM_OWN)
        assert e.value.key == "wrong_secret"
    with pytest.raises(EncryptedShareError) as e:
        esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)  # even the right one, for a while
    assert e.value.key == "rate_limited" and persons(zfs) == ["Den"]


def test_a_foreign_box_on_the_dataset_is_refused_on_the_web_side_too(zfs):
    zfs.ds["tank/Vault"]["props"][folder_zfs.ID_PROP] = "fz-someone-else"
    with pytest.raises(EncryptedShareError) as e:
        esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)
    assert e.value.key == "no_box"


def test_a_change_made_meanwhile_is_said_cleanly(zfs, monkeypatch):
    real = esp.read_box

    def stale(f):  # the web read the box, then someone else changed it before the door's turn
        box = real(f)
        zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP] = fk.add_slot(
            box, zfs.folder_id, PASSWORD, "person", DEN_OWN, person="Den"
        )
        return box

    monkeypatch.setattr(esp, "read_box", stale)
    with pytest.raises(EncryptedShareError) as e:
        esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)
    assert e.value.key == "changed" and persons(zfs) == ["Den"]


def test_taken_off_the_list_or_forgotten_in_the_editor_strips_the_slot_on_zfs(zfs):
    esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)
    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    done = esp.set_people("Vault", ["sam", "Den"], PASSWORD, forget_passwords=["SAM"])
    assert done["passwords_removed"] == ["sam"] and persons(zfs) == ["Den"]
    done = esp.set_people("Vault", ["sam"], zfs.recovery)
    assert done["removed"] == ["Den"] and done["passwords_removed"] == ["Den"] and persons(zfs) == []
    assert folder_zfs_state.folders()[zfs.path]["with_passwords"] == []
    assert ("close", "Den") in zfs.served


def test_a_deleted_account_loses_its_slot_on_zfs(zfs):
    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)
    folder_zfs_shares.forget_person("den")  # the list first, as auth._forget_name_grants does
    assert esp.forget_account("den") == ["Vault"]
    assert persons(zfs) == ["sam"] and folder_zfs_state.folders()[zfs.path]["people"] == ["sam"]
    assert esp.forget_account("den") == []


def test_an_account_deletion_strips_the_slot_through_forget_name_grants(zfs, monkeypatch):
    from backend.api import auth

    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    auth._forget_name_grants("Den")
    assert persons(zfs) == [] and folder_zfs_state.folders()[zfs.path]["people"] == ["sam"]


def test_a_slot_the_door_could_not_take_out_is_logged_and_the_deletion_goes_on(zfs, monkeypatch, caplog):
    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    monkeypatch.setattr(zfs, "_set", lambda args, feed: (1, "", "pool is read-only"))
    assert esp.forget_account("Den") == []
    assert "was not taken off Vault" in caplog.text and persons(zfs) == ["Den"]


# --- the routes -------------------------------------------------------------------------------------------
@pytest.fixture
def events(monkeypatch):
    seen: list[tuple[str, str, dict]] = []
    monkeypatch.setattr("backend.users_db.log_security_event", lambda e, o, **kw: seen.append((e, o, kw)))
    return seen


@pytest.fixture
def as_person():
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


def test_the_routes_on_zfs_log_names_only(zfs, events, as_person, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    sam = as_person("sam")
    url = "/api/storage/shares/Vault/own-password"
    r = sam.put(url, json={"secret": "a wrong folder password", "new_password": SAM_OWN})
    assert r.status_code == 403 and r.json()["error"] == "encshare_wrong_secret"
    r = sam.put(url, json={"secret": PASSWORD, "new_password": SAM_OWN})
    assert r.status_code == 200 and r.json()["changed"] is False
    assert sam.get("/api/storage/encrypted-shares").json()["folders"][0]["own_password"] is True
    r = sam.put(url, json={"secret": SAM_OWN, "new_password": SAM_NEXT})
    assert r.json()["changed"] is True
    real = esp.read_box
    monkeypatch.setattr(esp, "read_box", lambda f: real(f) + " ")  # as read before another change
    r = sam.put(url, json={"secret": SAM_NEXT, "new_password": SAM_OWN})
    assert r.status_code == 409 and r.json()["error"] == "encshare_changed"
    monkeypatch.setattr(esp, "read_box", real)
    assert sam.delete(url).json()["own_password"] is False
    assert sam.delete(url).status_code == 404
    details = [e[2]["details"] for e in events]
    assert details == [
        {"share": "Vault", "why": "encshare_wrong_secret"},
        {"share": "Vault", "person": "sam", "action": "added"},
        {"share": "Vault", "person": "sam", "action": "changed"},
        {"share": "Vault", "why": "encshare_changed"},
        {"share": "Vault", "person": "sam", "action": "removed"},
        {"share": "Vault", "why": "encshare_no_own_password"},
    ]
    said = str(events) + caplog.text
    assert all(s not in said for s in (*SECRETS, "a wrong folder password"))
    assert no_secret_on_a_command_line(zfs)


def test_the_list_editor_route_strips_slots_on_zfs(zfs, events, as_person):
    esp.set_own("Vault", "Den", PASSWORD, DEN_OWN)
    admin = as_person("admin", ("*",))
    r = admin.put("/api/storage/shares/Vault/encryption-people", json={"people": ["sam"], "secret": PASSWORD})
    assert r.status_code == 200 and r.json()["passwords_removed"] == ["Den"] and persons(zfs) == []
    assert events[-1][2]["details"] == {"share": "Vault", "added": [], "removed": ["Den"], "passwords_removed": ["Den"]}
    assert PASSWORD not in str(events) + r.text


def test_a_refusal_other_than_a_wrong_secret_is_not_counted_as_a_guess(zfs, monkeypatch):
    def refused(*a, **kw):
        raise ValueError("people: account names only")

    monkeypatch.setattr(folder_zfs, "slots", refused)
    with pytest.raises(ValueError, match="account names"):
        esp.set_own("Vault", "sam", PASSWORD, SAM_OWN)
    assert not any(esp._wrong.values())


def test_a_damaged_copy_of_a_box_lists_nobody():
    assert esp._held_in("not a box") == [] and esp._held_in("") == []
