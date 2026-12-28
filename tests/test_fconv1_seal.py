"""Open at start (fconv-1): an encrypted shared folder's key sealed to the machine's TPM through the
existing operation fenc.seal, for both engines, opened by the pools' start step; off by default,
refused without a chip, and the sealed secret never on a command line, in a log or an answer."""

import json
import logging
import os

import pytest

from backend import config, machine_key
from backend.services import (
    encrypted_share_state,
    encrypted_shares,
    folder_keyslots,
    folder_open_at_start,
    folder_seal,
    folder_zfs,
    folder_zfs_shares,
    folder_zfs_state,
    host_door,
    pools_at_boot,
)
from tests.fzfs1_fake import FakeZfs

PASSWORD = "correct horse battery"


class FakeCreds:
    """systemd-analyze and systemd-creds: a "sealed" file holds the secret behind a marker."""

    def __init__(self, chip=True):
        self.chip, self.calls, self.feeds, self.fail = chip, [], [], False

    def __call__(self, cmd, feed=None):
        self.calls.append(list(cmd))
        self.feeds.append(feed)
        if cmd[:2] == ["systemd-analyze", "has-tpm2"]:
            return (0 if self.chip else 1), "", ""
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            if self.fail:
                return 1, "", "TPM2 error"
            with open(cmd[-1], "w", encoding="utf-8") as f:
                f.write("SEALED:" + feed[::-1])
            return 0, "", ""
        if cmd[:2] == ["systemd-creds", "decrypt"]:
            with open(cmd[-2], encoding="utf-8") as f:
                body = f.read()
            return 0, body.removeprefix("SEALED:")[::-1], ""
        return 127, "", "unknown"


@pytest.fixture(autouse=True)
def quick_keys(monkeypatch):
    monkeypatch.setattr(folder_keyslots, "ARGON2", {"t": 1, "m": 8, "p": 1})


@pytest.fixture
def creds(monkeypatch):
    fake = FakeCreds()
    monkeypatch.setattr(folder_seal, "run", fake)
    monkeypatch.setattr(folder_seal, "offered", lambda: True)
    return fake


@pytest.fixture
def zfs(tmp_path, monkeypatch):
    pools = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    fake = FakeZfs(tmp_path / "mountinfo", "tank", pools / "tank")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", fake.mountinfo)
    monkeypatch.setattr(folder_zfs, "run", fake)
    monkeypatch.setattr(folder_zfs_shares, "_serve_again", lambda path: None)
    return fake


def box_of(zfs, name="Vault"):
    return zfs.ds[f"tank/{name}"]["props"][folder_zfs.BOX_PROP]


def everything_said(zfs, creds):
    return json.dumps([zfs.calls, creds.calls])


# --- what the door takes --------------------------------------------------------------------------


def test_fenc_seal_names_a_folder_on_zfs_or_a_gocryptfs_one_never_both(monkeypatch):
    op = host_door.OPERATIONS["fenc.seal"]
    assert set(op.args) == {"pool_id", "name", "path", "folder_id", "secret", "on"}
    with pytest.raises(ValueError, match="pool and its name only"):
        folder_zfs.seal_args_here("tank", "Vault", "/srv/x", "", "", False)
    with pytest.raises(ValueError, match="by its place"):
        encrypted_shares.seal_args_here("tank", "", "/srv/x", "0123456789abcdef", "", False)
    seen = []
    monkeypatch.setattr(encrypted_shares, "seal_args_here", lambda **kw: seen.append(("goc", kw)) or {})
    monkeypatch.setattr(folder_zfs, "seal_args_here", lambda **kw: seen.append(("zfs", kw)) or {})
    op.run(pool_id="", name="", path="/srv/x", folder_id="ab", secret="", on=False)
    op.run(pool_id="tank", name="Vault", path="", folder_id="", secret="", on=False)
    assert [s[0] for s in seen] == ["goc", "zfs"]


def test_only_the_nine_approved_encryption_operations_exist():  # the ninth: fenc.slots (zfsown-1, 21 Dec)
    ours = {k for k in host_door.OPERATIONS if k.startswith(("fenc.", "crypt.mount_key", "crypt.passwd"))}
    assert ours == {
        "fenc.create",
        "fenc.unlock",
        "fenc.lock",
        "fenc.password",
        "fenc.new_recovery",
        "fenc.seal",
        "fenc.slots",
        "crypt.mount_key",
        "crypt.passwd",
    }


# --- ZFS ---------------------------------------------------------------------------------------------


def test_turning_it_on_seals_a_secret_and_adds_a_tpm_slot_with_no_secret_on_a_command_line(zfs, creds, caplog):
    caplog.set_level(logging.DEBUG)
    made = folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    assert folder_zfs.seal_here("tank", "Vault", PASSWORD, True) == {"open_at_start": True}
    assert folder_seal.is_sealed("fz-0001")
    about = dict(folder_seal.sealed())["fz-0001"]
    assert about == {"id": "fz-0001", "engine": "zfs", "pool": "tank", "name": "Vault"}
    slots = [s["kind"] for s in folder_keyslots.slots(box_of(zfs))]
    assert slots == ["password", "recovery", "tpm"]
    sealed = folder_seal.unseal_secret("fz-0001")
    assert folder_keyslots.unwrap(box_of(zfs), "fz-0001", sealed)  # the sealed secret opens the key
    said = everything_said(zfs, creds) + caplog.text
    for secret in (sealed, PASSWORD, made["recovery_key"]):
        assert secret not in said
    assert creds.feeds[1] == sealed  # on stdin only
    assert oct(os.stat(folder_seal.cred_path("fz-0001")).st_mode & 0o777) == "0o600"


def test_a_wrong_password_seals_nothing(zfs, creds):
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    with pytest.raises(ValueError) as e:
        folder_zfs.seal_here("tank", "Vault", "not the password", True)
    assert str(e.value) == folder_zfs.WRONG
    assert not folder_seal.is_sealed("fz-0001") and not creds.calls


def test_without_a_tpm_it_is_refused_plainly_and_the_box_stays(zfs, creds):
    creds.chip = False
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    before = box_of(zfs)
    with pytest.raises(ValueError, match="no TPM 2.0"):
        folder_zfs.seal_here("tank", "Vault", PASSWORD, True)
    assert box_of(zfs) == before and not folder_seal.is_sealed("fz-0001")


def test_a_failed_sealing_leaves_no_half_written_file(zfs, creds):
    creds.fail = True
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    with pytest.raises(RuntimeError, match="could not be sealed"):
        folder_zfs.seal_here("tank", "Vault", PASSWORD, True)
    assert os.listdir(folder_seal.KEY_DIR) == []


def test_a_box_that_is_not_written_takes_the_sealed_secret_away_again(zfs, creds, monkeypatch):
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)

    def no_box(*a):
        raise RuntimeError("The folder's key box could not be written")

    monkeypatch.setattr(folder_zfs, "_set_box", no_box)
    with pytest.raises(RuntimeError):
        folder_zfs.seal_here("tank", "Vault", PASSWORD, True)
    assert not folder_seal.is_sealed("fz-0001")


def test_turning_it_off_needs_no_secret_and_takes_slot_and_sealed_secret_away(zfs, creds):
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    folder_zfs.seal_here("tank", "Vault", PASSWORD, True)
    assert folder_zfs.seal_here("tank", "Vault", "", False) == {"open_at_start": False}
    assert not folder_seal.is_sealed("fz-0001")
    assert [s["kind"] for s in folder_keyslots.slots(box_of(zfs))] == ["password", "recovery"]
    assert folder_zfs.seal_here("tank", "Vault", "", False) == {"open_at_start": False}  # again: nothing to do


def test_a_chip_in_its_own_lock_out_is_not_called_a_new_one(monkeypatch):
    lock_out = "ErrorCode (0x00000921)\nFailed to unseal secret using TPM2: No locks available"
    with pytest.raises(RuntimeError) as said:
        folder_seal.unseal_secret("den", lambda cmd, feed=None: (1, "", lock_out))
    assert str(said.value) == machine_key.CHIP_WAITS
    with pytest.raises(RuntimeError, match="a new security chip"):
        folder_seal.unseal_secret("den", lambda cmd, feed=None: (1, "", "Object is remote"))


def test_a_folder_opens_at_start_and_one_that_cannot_says_why(zfs, creds):
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    folder_zfs.seal_here("tank", "Vault", PASSWORD, True)
    folder_zfs.lock_here("tank", "Vault")
    assert not zfs.mounted("tank/Vault")
    # a sealed secret whose slot was taken out of the box (an older copy of the system) opens nothing
    folder_zfs.create_here("tank", "Old", "fz-0002", PASSWORD)
    folder_zfs.seal_here("tank", "Old", PASSWORD, True)
    folder_zfs.lock_here("tank", "Old")
    zfs.ds["tank/Old"]["props"][folder_zfs.BOX_PROP] = folder_keyslots.drop_slot(box_of(zfs, "Old"), "tpm")
    done = folder_open_at_start.open_all()
    assert done["fz-0001"] == "" and zfs.mounted("tank/Vault")
    assert done["fz-0002"] and not zfs.mounted("tank/Old")
    sealed = folder_seal.unseal_secret("fz-0001")
    assert sealed not in json.dumps(done)


def test_the_start_step_opens_sealed_folders_and_fails_when_one_does_not_open(monkeypatch, capsys):
    from backend.hardware.pal import pool_encryption
    from backend.services import secure_boot, shared_keys, web_user

    monkeypatch.setattr(secure_boot, "settle", lambda run: None)
    monkeypatch.setattr(pools_at_boot.pool_registry, "bring_back_all", lambda run: {})
    monkeypatch.setattr(pools_at_boot, "_keys_said", lambda: "none")
    monkeypatch.setattr(shared_keys, "mount_missing", lambda: False)
    monkeypatch.setattr(pool_encryption, "unlock_all_at_boot", lambda: {})
    monkeypatch.setattr(pools_at_boot, "adopt_zfs_marks", lambda: None)
    monkeypatch.setattr(web_user, "let_into_pools", lambda: None)
    monkeypatch.setattr(web_user, "ensure_sandbox_users", lambda pools_up: "ok")
    monkeypatch.setattr(folder_open_at_start, "open_all", lambda: {"fz-1": ""})
    assert pools_at_boot.main() == 0
    monkeypatch.setattr(folder_open_at_start, "open_all", lambda: {"fz-1": "", "fz-2": "did not open"})
    assert pools_at_boot.main() == 1
    assert "Encrypted folder fz-2: did not open" in capsys.readouterr().out


def test_nothing_is_sealed_on_a_machine_that_never_turned_it_on(creds):
    assert folder_seal.sealed() == [] and folder_open_at_start.open_all() == {}
    assert not creds.calls


def test_a_sealed_secret_with_no_record_of_its_folder_is_left_alone(creds, tmp_path):
    os.makedirs(folder_seal.KEY_DIR)
    open(folder_seal.cred_path("fz-9"), "w").close()
    with open(os.path.join(folder_seal.KEY_DIR, "fz-8.cred"), "w") as f:
        f.write("x")
    with open(os.path.join(folder_seal.KEY_DIR, "fz-8.json"), "w") as f:
        f.write(json.dumps({"id": "someone else"}))
    assert folder_seal.sealed() == []
    with pytest.raises(ValueError, match="kind of folder"):
        folder_open_at_start.open_one("fz-9", {"engine": "nfs"}, creds)
    with pytest.raises(ValueError, match="folder_id"):
        folder_seal.cred_path("../etc")


def test_the_door_writes_no_secret_to_its_audit(zfs, creds, tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    folder_zfs.create_here("tank", "Vault", "fz-0001", PASSWORD)
    args = {"pool_id": "tank", "name": "Vault", "path": "", "folder_id": "", "secret": PASSWORD, "on": True}
    answer = host_door.handle({"op": "fenc.seal", "args": args}, 0)
    assert answer == {"ok": True, "result": {"open_at_start": True}}
    wrong = host_door.handle({"op": "fenc.seal", "args": {**args, "secret": "a wrong one here"}}, 0)
    assert wrong["ok"] is False and wrong["error"] == folder_zfs.WRONG
    audit = (tmp_path / "door-audit.log").read_text()
    assert PASSWORD not in audit and "a wrong one here" not in audit
    assert folder_seal.unseal_secret("fz-0001") not in audit + json.dumps(answer)


# --- the web side, ZFS ------------------------------------------------------------------------------------


def test_the_web_side_keeps_the_choice_and_shows_it_on_the_card(zfs, creds):
    folder_zfs_shares.make("tank", "Vault", PASSWORD, ["sam"])
    assert folder_zfs_shares.states()["Vault"]["open_at_start"] is False
    assert folder_zfs_shares.set_open_at_start("Vault", PASSWORD, True) == {"name": "Vault", "open_at_start": True}
    assert folder_zfs_shares.states()["Vault"]["open_at_start"] is True
    with pytest.raises(encrypted_shares.EncryptedShareError) as e:
        folder_zfs_shares.set_open_at_start("Vault", "wrong password!", True)
    assert e.value.key == "wrong_secret"
    folder_zfs_shares.set_open_at_start("Vault", "", False)
    assert folder_zfs_shares.states()["Vault"]["open_at_start"] is False
    assert not folder_seal.is_sealed(folder_zfs_state.folders()[os.path.join(zfs.top, "Vault")]["id"])


def test_where_kiboto_is_not_installed_on_the_machine_it_is_not_offered(zfs, creds, monkeypatch):
    folder_zfs_shares.make("tank", "Vault", PASSWORD, ["sam"])
    monkeypatch.setattr(folder_seal, "offered", lambda: False)
    with pytest.raises(encrypted_shares.EncryptedShareError) as e:
        folder_zfs_shares.set_open_at_start("Vault", PASSWORD, True)
    assert e.value.key == "not_here"


def test_a_deleted_shared_folder_no_longer_opens_at_start(zfs, creds):
    folder_zfs_shares.make("tank", "Vault", PASSWORD, ["sam"])
    folder_zfs_shares.set_open_at_start("Vault", PASSWORD, True)
    fid = folder_zfs_state.folders()[os.path.join(zfs.top, "Vault")]["id"]
    folder_zfs_shares.lock("Vault")
    assert folder_zfs_shares.forget("Vault") is True
    assert not folder_seal.is_sealed(fid)


def test_a_renamed_shared_folder_keeps_its_encrypted_folder(zfs):
    folder_zfs_shares.make("tank", "Vault-encrypted", PASSWORD, ["sam"])
    folder_zfs_shares.make("tank", "Other", PASSWORD, ["sam"])
    folder_zfs_shares.rename_share("Vault-encrypted", "Vault")
    assert folder_zfs_shares.path_of("Vault") == os.path.join(zfs.top, "Vault-encrypted")
    with pytest.raises(ValueError, match="already"):
        folder_zfs_shares.rename_share("Vault", "Other")
    with pytest.raises(KeyError):
        folder_zfs_shares.rename_share("Nope", "New")


# --- gocryptfs -----------------------------------------------------------------------------------------


@pytest.fixture
def goc(tmp_path, monkeypatch):
    """A gocryptfs folder's key box beside its (pretend) files, and the shape check passed."""
    plain = str(tmp_path / "data" / "Den")
    box = tmp_path / "folder.box"
    fid = "0123456789abcdef"
    key = folder_keyslots.new_folder_key()
    recovery = folder_keyslots.new_recovery_key()
    folder_keyslots.write_box(str(box), folder_keyslots.create(fid, key, PASSWORD, recovery))
    monkeypatch.setattr(encrypted_share_state, "box_path", lambda path: str(box))
    monkeypatch.setattr(encrypted_shares, "pair_checked", lambda cipher, p: (cipher, os.path.normpath(p)))
    mounted = []
    monkeypatch.setattr(encrypted_shares, "mount_here", lambda c, p, k, ro=False: mounted.append((c, p, k)))
    rec = tmp_path / "encrypted_shares.json"
    monkeypatch.setattr(encrypted_share_state, "RECORD_FILE", str(rec))
    rec.write_text(json.dumps({"version": 1, "shares": {"Den": {"id": fid, "path": plain, "people": ["sam"]}}}))
    monkeypatch.setattr(encrypted_share_state, "is_open", lambda path: False)
    return {"plain": plain, "box": str(box), "id": fid, "key": key, "mounted": mounted, "recovery": recovery}


def test_gocryptfs_on_returns_the_new_box_for_the_web_process_and_seals_by_place(goc, creds):
    done = encrypted_shares.seal_in_door(goc["plain"], goc["id"], goc["recovery"], True)
    assert done["open_at_start"] is True
    assert [s["kind"] for s in folder_keyslots.slots(done["box"])] == ["password", "recovery", "tpm"]
    assert dict(folder_seal.sealed())[goc["id"]] == {"id": goc["id"], "engine": "gocryptfs", "path": goc["plain"]}
    folder_keyslots.write_box(goc["box"], done["box"])
    folder_open_at_start.open_all()
    cipher, plain, hexkey = goc["mounted"][0]
    assert plain == goc["plain"] and hexkey == folder_keyslots.as_gocryptfs(goc["key"])
    assert "secret" not in json.dumps(done) and folder_seal.unseal_secret(goc["id"]) not in json.dumps(done)


def test_gocryptfs_refusals(goc, creds, monkeypatch):
    with pytest.raises(ValueError) as e:
        encrypted_shares.seal_in_door(goc["plain"], goc["id"], "wrong password!", True)
    assert str(e.value) == encrypted_shares.SEAL_WRONG and not folder_seal.is_sealed(goc["id"])
    with pytest.raises(ValueError, match="id"):
        encrypted_shares.seal_in_door(goc["plain"], "not-an-id", PASSWORD, True)
    monkeypatch.setattr(encrypted_share_state, "box_path", lambda path: "/nonexistent/folder.box")
    with pytest.raises(ValueError, match="key box is missing"):
        encrypted_shares.seal_in_door(goc["plain"], goc["id"], PASSWORD, True)
    assert encrypted_shares.seal_in_door(goc["plain"], goc["id"], "", False) == {"open_at_start": False}


def test_gocryptfs_web_side_writes_the_box_and_its_copy_and_turns_it_off_again(goc, creds):
    assert encrypted_shares.state("Den")["open_at_start"] is False
    assert encrypted_shares.set_open_at_start("Den", PASSWORD, True) == {"name": "Den", "open_at_start": True}
    r = encrypted_share_state.record()["Den"]
    assert r["open_at_start"] is True and folder_keyslots.has_slot(r["box"], "tpm")
    assert folder_keyslots.has_slot(folder_keyslots.read_box(goc["box"]), "tpm")
    assert encrypted_shares.state("Den")["open_at_start"] is True
    with pytest.raises(encrypted_shares.EncryptedShareError) as e:
        encrypted_shares.set_open_at_start("Den", "wrong password!", True)
    assert e.value.key == "wrong_secret"
    encrypted_shares.set_open_at_start("Den", "", False)
    r = encrypted_share_state.record()["Den"]
    assert "open_at_start" not in r and not folder_keyslots.has_slot(r["box"], "tpm")
    assert not folder_seal.is_sealed(goc["id"])
    with pytest.raises(KeyError):
        encrypted_shares.set_open_at_start("Nope", PASSWORD, True)


def test_gocryptfs_no_chip_and_not_offered(goc, creds, monkeypatch):
    creds.chip = False
    with pytest.raises(encrypted_shares.EncryptedShareError) as e:
        encrypted_shares.set_open_at_start("Den", PASSWORD, True)
    assert e.value.key == "not_sealed" and "TPM" in str(e.value)
    monkeypatch.setattr(folder_seal, "offered", lambda: False)
    with pytest.raises(encrypted_shares.EncryptedShareError) as e:
        encrypted_shares.set_open_at_start("Den", PASSWORD, True)
    assert e.value.key == "not_here"


def test_gocryptfs_a_deleted_folder_is_unsealed_and_a_rename_keeps_it(goc, creds):
    encrypted_shares.set_open_at_start("Den", PASSWORD, True)
    encrypted_shares.rename("Den", "Family")
    assert "Family" in encrypted_share_state.record() and "Den" not in encrypted_share_state.record()
    with pytest.raises(KeyError):
        encrypted_shares.rename("Den", "X")
    assert encrypted_shares.forget("Family") is True
    assert not folder_seal.is_sealed(goc["id"])


def test_drop_slot_never_takes_the_password_or_recovery_key():
    box = folder_keyslots.create("f1", folder_keyslots.new_folder_key(), PASSWORD, folder_keyslots.new_recovery_key())
    for sid in ("password", "recovery"):
        with pytest.raises(ValueError, match="always stay"):
            folder_keyslots.drop_slot(box, sid)
    assert folder_keyslots.drop_slot(box, "tpm") == box
