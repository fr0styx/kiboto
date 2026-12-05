"""OS9 storage review, keys: a drive replaced while a new pool key waits, a mirror whose drives
disagree on the key, the machine data key's files changed together, the PCR 7 lock kept by an
unlock with Remember, a pool key box that holds an old key, and the create answer that carries a
new pool's only recovery key."""

import json
import os
from pathlib import Path

import pytest

from backend import machine_key
from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import pool_encryption as pe
from backend.hardware.pal import pool_key_rotation as rot
from backend.hardware.pal import pool_keybox, pool_luks, pool_registry
from tests.test_b3_10_luks_replace import KEY, POOL, Luks, vault  # noqa: F401 - the fixture is used by name
from tests.test_b16_luks import U1, U2, Machine, box  # noqa: F401 - the fixture is used by name
from tests.test_machine_key import box as mbox  # noqa: F401 - the fixture is used by name

PK = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345"


# --- OS9-STORAGE-3 ---------------------------------------------------------------------------------
def test_a_dead_drive_is_not_replaced_while_a_new_key_waits(vault, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    rot.write(str(tmp_path), "vault", rot.new_note("vault", "NEW-KEY", "luks"))
    m = Luks()
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "2", "/dev/vdg", m, key=KEY)
    assert e.value.key == "busy_key" and "confirmed" in str(e.value)
    assert not any(c[:2] == ["cryptsetup", "luksFormat"] for c in m.seen)
    assert vault["saved"] == []


def test_the_key_waits_while_a_drive_is_rebuilt(monkeypatch):
    row = {"name": "vault", "fs_type": "btrfs", "mountpoint": "/mnt/storage/vault", "luks": [U1, U2]}
    said = {"out": "Started on  5.Dec 10:00:00, estimated 40% done, 0 write errs, 0 uncorr. read errs"}
    do = lambda cmd, feed=None: (0, said["out"], "") if cmd[:3] == ["btrfs", "replace", "status"] else (0, "", "")  # noqa: E731
    assert rot.replacing(row, do) is True
    assert rot.replacing({**row, "fs_type": "ext4"}, do) is False
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "_settle_new_key", lambda pool_id, do, look=False: None)
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: row)
    with pytest.raises(ValueError, match="being replaced"):
        pe.rotate_key_here("vault", do=do)
    said["out"] = "Started on  5.Dec 10:00:00, finished on  5.Dec 11:00:00, 0 write errs"
    assert rot.replacing(row, do) is False


def _mirror(profile="raid1"):
    return {"name": "vault", "fs_type": "btrfs", "profile": profile, "luks": [U1, U2], "mountpoint": "/mnt/x"}


class Disagree(Machine):
    """The first drive took the new key at the confirm, the second (replaced meanwhile) kept the old."""

    def __call__(self, cmd, feed=None, timeout=60):
        if cmd[:2] == ["cryptsetup", "open"] and "--test-passphrase" not in cmd:
            if feed != ("NEW" if cmd[-2].endswith(U1) else "OLD"):
                self.calls.append((cmd, feed))
                return 2, "", "No key available with this passphrase."
            open(os.path.join(self.dir, cmd[-1]), "w").close()
            self.calls.append((cmd, feed))
            return 0, "", ""
        return super().__call__(cmd, feed)


def test_a_mirror_opens_without_the_one_drive_that_refuses_the_key(box):  # noqa: F811
    row = _mirror()
    m = Disagree(str(box / "mapper"))
    assert pool_luks.open_all(row, "NEW", m) == [U2]
    assert os.path.exists(box / "mapper" / "kb-vault-0") and not os.path.exists(box / "mapper" / "kb-vault-1")
    assert pool_luks.refused(row) == {U2} and pool_luks.is_open(row)  # counted as gone: it mounts degraded
    pool_luks.close_all(row, m)
    os.remove(box / "run" / "kb-vault.refused")  # a restart empties /run
    assert pool_luks.open_all(row, "OLD", m) == [U1]


def test_a_key_no_drive_takes_or_a_pool_without_copies_stays_locked(box):  # noqa: F811
    m = Disagree(str(box / "mapper"))
    with pytest.raises(ValueError, match="did not unlock"):
        pool_luks.open_all(_mirror(), "NEITHER", m)
    with pytest.raises(ValueError, match="did not unlock"):
        pool_luks.open_all(_mirror(profile="single"), "NEW", m)
    assert pool_luks.refused(_mirror()) == set()
    assert pool_luks.SURVIVES_A_DRIVE == pool_registry.BTRFS_SURVIVES_A_DRIVE


def test_all_drives_opening_clears_an_earlier_refusal(box):  # noqa: F811
    row = _mirror()
    (box / "run").mkdir()
    (box / "run" / "kb-vault.refused").write_text(U2 + "\n")
    assert pool_luks.open_all(row, "RIGHT", Machine(str(box / "mapper"), key="RIGHT")) == []
    assert pool_luks.refused(row) == set() and pool_luks.is_open(row)


# --- OS9-STORAGE-7 ---------------------------------------------------------------------------------
def test_a_failed_seal_leaves_the_key_its_box_and_the_shown_key_together(mbox, monkeypatch):  # noqa: F811
    monkeypatch.setattr("backend.hardware.pal.pool_registry.load", lambda: [])
    machine_key.ensure(mbox)
    old, box_before = machine_key.key_text(mbox), machine_key.wrapped_text()
    shown = machine_key.recovery_key_to_write_down()
    real = mbox.__class__.__call__

    def refuse_new(cmd, feed=None, timeout=60):
        if cmd[:2] == ["systemd-creds", "encrypt"] and cmd[2] == f"--name={machine_key.NAME}":
            return 1, "", "No space left on device"
        return real(mbox, cmd, feed, timeout)

    with pytest.raises(machine_key.MachineKeyError, match="could not be sealed"):
        machine_key._replace_here(refuse_new)
    machine_key._forget()
    assert machine_key.key_text(mbox) == old and machine_key.wrapped_text() == box_before
    assert machine_key.recovery_key_to_write_down() == shown
    assert sorted(os.listdir(machine_key.DIR)) == ["data-key.cred", "data-key.recovery", "recovery-key", "state.json"]


def test_a_stop_after_the_commit_note_is_finished_and_one_before_it_is_dropped(mbox):  # noqa: F811
    machine_key.ensure(mbox)
    d = Path(machine_key.DIR)
    (d / "recovery-key.next").write_text("half written")
    machine_key._settle()  # no commit note: the old files stand
    assert not (d / "recovery-key.next").exists() and (d / "recovery-key").read_text() != "half written"
    (d / "recovery-key.next").write_text("NEW1-NEW2")
    (d / "keys.commit").write_text("recovery-key\ndata-key.recovery\n")  # the box was renamed already
    machine_key.ensure(mbox)
    assert (d / "recovery-key").read_text() == "NEW1-NEW2" and not (d / "keys.commit").exists()


def test_a_new_recovery_key_lands_with_its_box(mbox):  # noqa: F811
    machine_key.ensure(mbox)
    machine_key.written_down()
    assert machine_key.renew_recovery_key(mbox) is True
    shown = machine_key.recovery_key_to_write_down()
    box = json.loads(machine_key.wrapped_text())
    assert machine_key.unwrap(box, shown) == machine_key.key_text(mbox)
    assert box["id"] == machine_key.key_id(machine_key.key_text(mbox))
    assert not any(n.endswith((".next", ".commit")) for n in os.listdir(machine_key.DIR))


def test_a_box_of_another_key_is_said_and_never_copied(mbox, monkeypatch):  # noqa: F811
    machine_key.ensure(mbox)
    good = machine_key.key_text(mbox)
    machine_key.check_pair(good, machine_key.wrapped_text())
    machine_key.check_pair(good, json.dumps(machine_key.wrap(good, "ABCD-EFGH")))  # from before key ids
    other = json.dumps(machine_key._wrap_data("another data key, long enough", "ABCD-EFGH"))
    Path(machine_key.DIR, machine_key.WRAPPED).write_text(other)
    with pytest.raises(machine_key.MachineKeyError, match="not the same key"):
        machine_key.check_pair(good, other)
    st = machine_key.status(mbox)
    assert st["mismatch"] is True and st["locked"] is False
    assert pool_keybox._machine(mbox) == ("", {})  # no pool box the recovery key would not open
    assert pool_keybox.store({"name": "tank", "fs_type": "zfs"}, PK, mbox) is False


# --- OS9-STORAGE-8 ---------------------------------------------------------------------------------
@pytest.mark.parametrize("luks", [False, True])
def test_unlock_with_remember_keeps_the_pcr7_lock_and_adds_no_box(monkeypatch, tmp_path, luks):
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path))
    monkeypatch.setattr(pe.machine_key, "has_chip", lambda do=None: True)
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, True))
    monkeypatch.setattr(pe, "_key_from_box", lambda pool_id, typed, do: "")
    monkeypatch.setattr(pe, "_mount_zfs_pool_datasets", lambda pool_id, do: None)
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: {"name": "tank", "luks": [U1]} if luks else None)
    monkeypatch.setattr(pe, "_luks_unlock", lambda row, key, do: None)
    monkeypatch.setattr(pool_registry, "find", lambda name: {"name": "tank", "fs_type": "zfs"})
    boxes = []
    monkeypatch.setattr(pool_keybox, "store", lambda row, key, do: boxes.append("store") or True)
    monkeypatch.setattr(pool_keybox, "remove", lambda row, do: boxes.append("remove"))
    seen = []

    def do(cmd, feed=None):
        seen.append(cmd)
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text("sealed", encoding="utf-8")
        return 0, "", ""

    Path(tmp_path, "tank.cred.pcr7").write_text("7\n")  # Strict PCR 7 chosen earlier
    out = pe.unlock_pool_here("tank", recovery_key=PK, remember=True, do=do)
    assert out["sealed_to"] == "chip+pcr7" and pe.has_pcr7_lock("tank")
    assert any("--tpm2-pcrs=7" in c for c in seen)
    assert "store" not in boxes and "box_failed" not in out


# --- OS9-STORAGE-16 --------------------------------------------------------------------------------
def test_a_box_holding_an_old_pool_key_is_renewed(monkeypatch):
    data_key = "this machine's data key, long enough"
    monkeypatch.setattr(pool_keybox, "_machine", lambda do: (data_key, {"v": 1}))
    old_box = pool_keybox.make("OLD-POOL-KEY", data_key, {"v": 1})
    assert pool_keybox.is_current(old_box, None) is True
    assert pool_keybox.is_current(old_box, None, "OLD-POOL-KEY") is True
    assert pool_keybox.is_current(old_box, None, "NEW-POOL-KEY") is False


def test_a_box_not_written_is_said(monkeypatch):
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pe, "has_pcr7_lock", lambda pool_id: False)
    monkeypatch.setattr(pe.machine_key, "active", lambda: True)
    monkeypatch.setattr(pool_registry, "find", lambda name: {"name": "tank", "fs_type": "zfs"})
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "")
    monkeypatch.setattr(pool_keybox, "store", lambda row, key, do: False)
    assert pe._keep_box("tank", PK, None) is False
    assert pe._box_after_unlock("tank", PK, None) is False
    monkeypatch.setattr(pe.machine_key, "active", lambda: False)  # no data key here at all: nothing failed
    assert pe._keep_box("tank", PK, None) is True

    def boom(row, key, do):
        raise RuntimeError("token import failed")

    monkeypatch.setattr(pool_keybox, "store", boom)
    assert pe._keep_box("tank", PK, None) is False


def test_the_confirm_answer_says_box_failed(monkeypatch):
    from backend.api import storage as storage_api

    got = storage_api._confirmed_answer("tank", {"status": "rotated", "sealed_to": "chip", "box_failed": True})
    assert got["box_failed"] is True
    assert "box_failed" not in storage_api._confirmed_answer("tank", {"status": "rotated"})


def test_every_drive_gets_the_new_box_before_old_tokens_go(monkeypatch):
    tokens = {"/dev/a": {"3": {"type": pool_keybox.TOKEN, "box": "old"}}, "/dev/b": {}}
    seen = []

    def do(cmd, feed=None):
        seen.append(cmd)
        dev = cmd[-1]
        if cmd[:2] == ["cryptsetup", "luksDump"]:
            return 0, json.dumps({"tokens": tokens[dev]}), ""
        if cmd[:3] == ["cryptsetup", "token", "import"]:
            return (1, "", "no room") if dev == "/dev/a" else (0, "", "")
        return 0, "", ""

    monkeypatch.setattr(pool_luks, "devices", lambda row: ["/dev/a", "/dev/b"])
    monkeypatch.setattr(pool_keybox, "_machine", lambda do: ("data key, long enough to wrap", {"v": 1}))
    assert pool_keybox.store({"name": "vault", "luks": [U1, U2]}, PK, do) is False
    assert not any(c[:3] == ["cryptsetup", "token", "remove"] for c in seen)  # the old box on /dev/a stays
    assert any(c[:3] == ["cryptsetup", "token", "import"] and c[-1] == "/dev/b" for c in seen)  # still tried


def test_the_old_token_goes_once_the_new_one_is_in():
    seen = []

    def do(cmd, feed=None):
        seen.append(cmd[:3])
        if cmd[:2] == ["cryptsetup", "luksDump"]:
            return 0, json.dumps({"tokens": {"2": {"type": pool_keybox.TOKEN, "box": "old"}}}), ""
        return 0, "", ""

    assert pool_keybox.luks_write("/dev/a", "new", do) is True
    assert seen.index(["cryptsetup", "token", "import"]) < seen.index(["cryptsetup", "token", "remove"])


# --- OS9-STORAGE-20 --------------------------------------------------------------------------------
def test_the_first_share_never_turns_the_create_answer_into_an_error(monkeypatch):
    from backend.api import storage as storage_api
    from backend.services import pool_places

    def boom():
        raise KeyError("unexpected")

    monkeypatch.setattr(pool_places, "settle", boom)
    storage_api._first_share_on_the_pool(object())  # logged, not raised: the answer carries the key
