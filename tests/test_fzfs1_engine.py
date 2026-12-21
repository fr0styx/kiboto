"""Encrypted shared folders on ZFS, the root side (fzfs-1): the host door's fenc.* operations, what
they refuse, and the zfs commands they run against a pretend ZFS."""

import os

import pytest

from backend import config, door_places
from backend.services import folder_keyslots, folder_zfs, host_door
from tests.fzfs1_fake import FakeZfs

PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def quick_keys(monkeypatch):
    """Argon2id as cheap as a box allows: the tests are about the engine, not the stretching."""
    monkeypatch.setattr(folder_keyslots, "ARGON2", {"t": 1, "m": 8, "p": 1})


@pytest.fixture
def zfs(tmp_path, monkeypatch):
    pools = tmp_path / "pools"
    monkeypatch.setattr(config, "POOL_PATH", str(pools))
    fake = FakeZfs(tmp_path / "mountinfo", "tank", pools / "tank")
    monkeypatch.setattr(folder_zfs, "MOUNTINFO", fake.mountinfo)
    monkeypatch.setattr(folder_zfs, "run", fake)
    return fake


def made(zfs, name="Vault"):
    return folder_zfs.create_here("tank", name, "fz-0001", PASSWORD)


# --- what the door takes ------------------------------------------------------------------------


def test_the_door_has_the_seven_operations_with_exact_arguments():
    ops = {k: set(v.args) for k, v in host_door.OPERATIONS.items() if k.startswith("fenc.")}
    assert ops == {
        "fenc.create": {"pool_id", "name", "folder_id", "password"},
        "fenc.unlock": {"pool_id", "name", "secret"},
        "fenc.lock": {"pool_id", "name"},
        "fenc.password": {"pool_id", "name", "secret", "new_password"},
        "fenc.new_recovery": {"pool_id", "name", "secret"},
        "fenc.seal": {"pool_id", "name", "path", "folder_id", "secret", "on"},  # both engines (fconv-1)
        # own passwords on ZFS (zfsown-1, owner 21 Dec)
        "fenc.slots": {"pool_id", "name", "folder_id", "action", "people", "secret", "new_password", "box_was"},
    }
    with pytest.raises(ValueError, match="takes"):  # an extra argument (a key on the side) is refused
        host_door._checked({"op": "fenc.lock", "args": {"pool_id": "tank", "name": "a", "key": "x"}})
    with pytest.raises(ValueError, match="must be"):
        args = {"pool_id": "tank", "name": "a", "path": "", "folder_id": "", "secret": "", "on": 1}
        host_door._checked({"op": "fenc.seal", "args": args})


def test_the_door_runs_the_engine_and_writes_no_secret_to_its_audit(zfs, tmp_path, monkeypatch):
    monkeypatch.setattr(host_door, "AUDIT", str(tmp_path / "door-audit.log"))
    request = {
        "op": "fenc.create",
        "args": {"pool_id": "tank", "name": "Vault", "folder_id": "fz-1", "password": PASSWORD},
    }
    answer = host_door.handle(request, 0)
    assert answer["ok"], answer
    audit = (tmp_path / "door-audit.log").read_text()
    assert "fenc.create" in audit and PASSWORD not in audit and answer["result"]["recovery_key"] not in audit
    assert host_door.handle({"op": "fenc.lock", "args": {"pool_id": "tank", "name": "Vault"}}, 0)["ok"]
    refused = host_door.handle({"op": "fenc.unlock", "args": {"pool_id": "tank", "name": "Vault", "secret": "nope"}}, 0)
    assert refused["ok"] is False and refused["kind"] == "value" and refused["error"] == folder_zfs.WRONG


@pytest.mark.parametrize("pool", ["", "../etc", "-o", "tank/child", "/tank", "ta nk"])
def test_a_pool_that_is_not_a_pool_name_is_refused(zfs, pool):
    with pytest.raises(ValueError):
        folder_zfs.place(pool, "Vault")


@pytest.mark.parametrize("name", ["", "..", ".hidden", "-o", "a b", "a/b", "homes", "APPDATA", "x" * 65, "a\nb"])
def test_a_folder_name_that_is_not_one_dataset_part_is_refused(zfs, name):
    with pytest.raises(ValueError):
        folder_zfs.place("tank", name)


def test_only_a_pool_mounted_inside_the_storage_folder_counts(zfs, tmp_path):
    assert folder_zfs.place("tank", "Vault") == ("tank/Vault", os.path.join(zfs.top, "Vault"))
    with pytest.raises(ValueError, match="not open here"):
        folder_zfs.place("other", "Vault")  # not mounted at all
    zfs.mounts = [(str(tmp_path / "elsewhere"), "zfs", "tank")]
    zfs._write()
    with pytest.raises(ValueError, match="not open here"):  # mounted outside the storage folder
        folder_zfs.place("tank", "Vault")


def test_a_place_the_door_keeps_for_homes_apps_or_machines_is_refused(zfs, monkeypatch):
    kept = os.path.join(zfs.top, "family")
    monkeypatch.setattr(door_places, "recorded", lambda kind: kept if kind == "homes" else "")
    with pytest.raises(ValueError, match="keeps its own"):
        folder_zfs.place("tank", "family")
    assert folder_zfs.place("tank", "Vault")[0] == "tank/Vault"


def test_a_short_password_is_refused_before_anything_runs(zfs):
    with pytest.raises(ValueError, match="12"):
        folder_zfs.create_here("tank", "Vault", "fz-1", "short")
    with pytest.raises(ValueError, match="folder_id"):
        folder_zfs.create_here("tank", "Vault", "bad id!", PASSWORD)
    assert not zfs.calls


# --- making one ---------------------------------------------------------------------------------


def test_a_new_folder_is_an_encrypted_dataset_whose_key_goes_on_stdin(zfs):
    done = made(zfs)
    create = next(c for c in zfs.calls if c[:2] == ["zfs", "create"])
    assert create[-1] == "tank/Vault"
    for opt in ("encryption=aes-256-gcm", "keyformat=hex", "keylocation=prompt", "canmount=noauto"):
        assert opt in create
    key = zfs.ds["tank/Vault"]["key"]
    every_arg = " ".join(" ".join(c) for c in zfs.calls)
    assert PASSWORD not in every_arg and key.hex() not in every_arg and done["recovery_key"] not in every_arg
    assert done == {
        "dataset": "tank/Vault",
        "path": os.path.join(zfs.top, "Vault"),
        "folder_id": "fz-0001",
        "recovery_key": done["recovery_key"],
    }
    assert zfs.mounted("tank/Vault")
    box = zfs.ds["tank/Vault"]["props"][folder_zfs.BOX_PROP]
    assert folder_keyslots.unwrap(box, "fz-0001", PASSWORD) == key  # the box on the dataset opens it
    assert folder_keyslots.unwrap(box, "fz-0001", done["recovery_key"]) == key
    assert ["zfs", "mount", "-o", "nosuid,nodev", "tank/Vault"] in zfs.calls


def test_a_folder_that_is_there_already_is_never_made_again(zfs):
    made(zfs)
    with pytest.raises(ValueError, match="already has a folder"):
        made(zfs)
    os.makedirs(os.path.join(zfs.top, "Plain"))
    open(os.path.join(zfs.top, "Plain", "notes.txt"), "w").close()
    with pytest.raises(ValueError, match="already has a folder"):  # a plain folder with files in it
        made(zfs, "Plain")
    os.makedirs(os.path.join(zfs.top, "Empty"))
    assert made(zfs, "Empty")["path"].endswith("Empty")  # an empty one is mounted over


def test_a_new_folder_that_does_not_open_is_taken_away_again(zfs):
    zfs.fail_mount = True
    with pytest.raises(RuntimeError, match="not opened"):
        made(zfs)
    assert "tank/Vault" not in zfs.ds and ["zfs", "destroy", "tank/Vault"] in zfs.calls


def test_a_failed_create_says_why(zfs, monkeypatch):
    monkeypatch.setattr(
        folder_zfs, "run", lambda cmd, feed=None: (1, "", "out of space") if cmd[1] == "create" else zfs(cmd, feed)
    )
    with pytest.raises(RuntimeError, match="out of space"):
        made(zfs)


def test_a_folder_opened_elsewhere_is_closed_again(zfs, monkeypatch):
    made(zfs)
    folder_zfs.lock_here("tank", "Vault")
    real_mount = zfs._mount

    def astray(args, feed):
        zfs.mounts.append(("/somewhere/else", "zfs", args[-1]))
        zfs._write()
        return 0, "", ""

    monkeypatch.setattr(zfs, "_mount", astray)
    with pytest.raises(RuntimeError, match="somewhere else"):
        folder_zfs.unlock_here("tank", "Vault", PASSWORD)
    monkeypatch.setattr(zfs, "_mount", real_mount)


# --- locked and open ----------------------------------------------------------------------------


def test_lock_closes_forgets_the_key_and_makes_the_empty_folder_unwritable(zfs, monkeypatch):
    protected = []
    from backend.hardware.pal import pool_registry

    monkeypatch.setattr(pool_registry, "protect_zfs_folder", lambda path, run: protected.append(path))
    made(zfs)
    assert folder_zfs.lock_here("tank", "Vault")["status"] == "locked"
    assert not zfs.mounted("tank/Vault") and zfs.ds["tank/Vault"]["loaded"] is False
    assert protected == [os.path.join(zfs.top, "Vault")]
    assert folder_zfs.lock_here("tank", "Vault")["status"] == "locked"  # again: nothing more to do


def test_a_folder_in_use_is_not_locked(zfs):
    made(zfs)
    zfs.busy = True
    with pytest.raises(RuntimeError) as e:
        folder_zfs.lock_here("tank", "Vault")
    assert str(e.value) == folder_zfs.BUSY
    assert zfs.ds["tank/Vault"]["loaded"] is True  # its key stays while it is open


def test_unlock_opens_with_the_password_or_the_recovery_key_and_nothing_else(zfs):
    rk = made(zfs)["recovery_key"]
    folder_zfs.lock_here("tank", "Vault")
    with pytest.raises(ValueError) as e:
        folder_zfs.unlock_here("tank", "Vault", "admin's own password")
    assert str(e.value) == folder_zfs.WRONG and not zfs.mounted("tank/Vault")
    assert folder_zfs.unlock_here("tank", "Vault", PASSWORD)["status"] == "unlocked"
    assert zfs.mounted("tank/Vault")
    assert zfs.feeds[zfs.calls.index(["zfs", "load-key", "tank/Vault"])] == zfs.ds["tank/Vault"]["key"]
    folder_zfs.lock_here("tank", "Vault")
    assert folder_zfs.unlock_here("tank", "Vault", rk.lower().replace("-", " "))["status"] == "unlocked"
    assert folder_zfs.unlock_here("tank", "Vault", "anything")["status"] == "unlocked"  # open already


def test_a_key_zfs_refuses_is_said(zfs):
    made(zfs)
    folder_zfs.lock_here("tank", "Vault")
    zfs.ds["tank/Vault"]["key"] = b"\0" * 32  # the dataset's key is not the box's any more
    with pytest.raises(RuntimeError, match="could not be loaded"):
        folder_zfs.unlock_here("tank", "Vault", PASSWORD)


def test_a_dataset_kiboto_did_not_make_is_not_touched(zfs):
    zfs.ds["tank/Plain"] = {"props": {"encryption": "off"}, "key": b"", "loaded": True}
    with pytest.raises(ValueError, match="not one of Kiboto"):
        folder_zfs.unlock_here("tank", "Plain", PASSWORD)
    zfs.ds["tank/Odd"] = {
        "props": {"encryption": "aes-256-gcm", folder_zfs.BOX_PROP: "{}"},
        "key": b"",
        "loaded": False,
    }
    with pytest.raises(ValueError, match="not one of Kiboto"):
        folder_zfs.lock_here("tank", "Odd")
    with pytest.raises(LookupError):
        folder_zfs.lock_here("tank", "Nothing")


# --- keys ---------------------------------------------------------------------------------------


def test_a_new_password_rewraps_the_box_only(zfs):
    rk = made(zfs)["recovery_key"]
    key = zfs.ds["tank/Vault"]["key"]
    folder_zfs.lock_here("tank", "Vault")
    before = len(zfs.calls)
    with pytest.raises(ValueError, match="12"):
        folder_zfs.password_here("tank", "Vault", PASSWORD, "short")
    with pytest.raises(ValueError) as e:
        folder_zfs.password_here("tank", "Vault", "wrong one", "a brand new password")
    assert str(e.value) == folder_zfs.WRONG
    assert folder_zfs.password_here("tank", "Vault", rk, "a brand new password") == {"status": "changed"}
    verbs = [c[1] for c in zfs.calls[before:]]
    assert "change-key" not in verbs and verbs.count("set") == 1  # nothing on the drives changes
    assert zfs.ds["tank/Vault"]["key"] == key
    with pytest.raises(ValueError):
        folder_zfs.unlock_here("tank", "Vault", PASSWORD)
    assert folder_zfs.unlock_here("tank", "Vault", "a brand new password")["status"] == "unlocked"


def test_a_new_recovery_key_shuts_the_old_one_out(zfs):
    old = made(zfs)["recovery_key"]
    new = folder_zfs.new_recovery_here("tank", "Vault", PASSWORD)["recovery_key"]
    assert new != old
    folder_zfs.lock_here("tank", "Vault")
    with pytest.raises(ValueError):
        folder_zfs.unlock_here("tank", "Vault", old)
    assert folder_zfs.unlock_here("tank", "Vault", new)["status"] == "unlocked"
    with pytest.raises(ValueError) as e:
        folder_zfs.new_recovery_here("tank", "Vault", "not it")
    assert str(e.value) == folder_zfs.WRONG


def test_a_box_that_could_not_be_written_is_said(zfs, monkeypatch):
    made(zfs)
    monkeypatch.setattr(zfs, "_set", lambda args, feed: (1, "", "pool is read-only"))
    with pytest.raises(RuntimeError, match="read-only"):
        folder_zfs.password_here("tank", "Vault", PASSWORD, "a brand new password")


def test_the_web_process_asks_the_door_where_there_is_one(monkeypatch):
    asked = []
    monkeypatch.setattr(folder_zfs.door, "via", lambda op, here, **kw: asked.append((op, sorted(kw))) or {})
    folder_zfs.create("tank", "Vault", "fz-1", PASSWORD)
    folder_zfs.unlock("tank", "Vault", PASSWORD)
    folder_zfs.lock("tank", "Vault")
    folder_zfs.change_password("tank", "Vault", PASSWORD, "another long one")
    folder_zfs.new_recovery("tank", "Vault", PASSWORD)
    assert [op for op, _ in asked] == ["fenc.create", "fenc.unlock", "fenc.lock", "fenc.password", "fenc.new_recovery"]
    assert asked[0][1] == ["folder_id", "name", "password", "pool_id"]


def test_run_gives_the_key_on_stdin_and_says_a_missing_tool(monkeypatch):
    seen = {}

    class Done:
        returncode, stdout, stderr = 0, "ok\n", " warn \n"

    def fake(cmd, **kw):
        seen.update(cmd=cmd, **kw)
        return Done()

    monkeypatch.setattr("backend.machine_key.subprocess.run", fake)
    assert folder_zfs.run(["zfs", "load-key", "tank/Vault"], feed=b"k" * 32) == (0, "ok\n", "warn")
    assert seen["input"] == (b"k" * 32).hex() + "\n" and seen["capture_output"] is True and seen["timeout"] == 120

    def missing(cmd, **kw):
        raise FileNotFoundError("zfs")

    monkeypatch.setattr("backend.machine_key.subprocess.run", missing)
    assert folder_zfs.run(["zfs", "list"])[0] == 127
