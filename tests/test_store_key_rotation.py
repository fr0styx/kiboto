"""A pool's recovery key is replaced in two steps (3 Dec): the new key works beside the old one until it
is typed back; only then does the old key go. A new key not confirmed within a day is undone, the old
key staying the pool's key, and that never wakes a sleeping drive."""

import json
import os
from pathlib import Path

import pytest

from backend import machine_key
from backend.hardware.pal import pool_encryption as pe
from backend.hardware.pal import pool_key_rotation as rot
from backend.hardware.pal import pool_luks, pool_registry

U1 = "11111111-2222-3333-4444-555555555555"
U2 = "66666666-7777-8888-9999-000000000000"
OLD = machine_key.new_recovery_key()


class Drives:
    """LUKS drives with key slots, cryptsetup and systemd-creds as stand-ins."""

    def __init__(self, by_uuid):
        self.by_uuid = by_uuid
        self.slots = {U1: {0: OLD}, U2: {0: OLD}}
        self.calls = []
        self.fail_kill_on = ""

    def _u(self, dev):
        return os.path.basename(dev)

    def _slot(self, u, key):
        return next((n for n, k in self.slots[u].items() if k == key), None)

    def __call__(self, cmd, feed=None, timeout=60):
        self.calls.append(cmd)
        if cmd[:2] == ["systemd-analyze", "has-tpm2"]:
            return 1, "", ""
        if cmd[:2] == ["systemd-creds", "encrypt"]:
            Path(cmd[-1]).write_text(f"SEALED:{feed}", encoding="utf-8")
            return 0, "", ""
        if cmd[:2] == ["systemd-creds", "decrypt"]:
            return 0, Path(cmd[-2]).read_text(encoding="utf-8").removeprefix("SEALED:"), ""
        if cmd[:1] != ["cryptsetup"]:
            return 0, "", ""
        args = [a for a in cmd[1:] if a != "-q"]
        u = self._u(args[-1] if args[0] != "luksAddKey" and args[0] != "luksKillSlot" else args[-2])
        if args[0] == "open" and "--test-passphrase" in args:
            n = self._slot(u, feed)
            return (0, f"Key slot {n} unlocked.\nCommand successful.\n", "") if n is not None else (2, "", "No key")
        if args[0] == "luksAddKey":
            if self._slot(u, feed) is None:
                return 2, "", "No key available with this passphrase."
            free = min(n for n in range(8) if n not in self.slots[u])
            self.slots[u][free] = Path(args[-1]).read_text(encoding="utf-8")
            return 0, "", ""
        if args[0] == "luksRemoveKey":
            n = self._slot(u, feed)
            if n is None:
                return 2, "", "No key"
            del self.slots[u][n]
            return 0, "", ""
        if args[0] == "luksKillSlot":
            n = int(args[-1])
            if u == self.fail_kill_on:
                return 5, "", "Device busy"
            if "-q" not in cmd and self._slot(u, feed) in (None, n):
                return 2, "", "No key available with this passphrase."
            self.slots[u].pop(n, None)
            return 0, "", ""
        return 0, "", ""

    def opens(self, key):
        return all(self._slot(u, key) is not None for u in self.slots)

    def opens_any(self, key):
        return any(self._slot(u, key) is not None for u in self.slots)


@pytest.fixture
def luks(tmp_path, monkeypatch):
    by_uuid = tmp_path / "by-uuid"
    by_uuid.mkdir()
    for u in (U1, U2):
        (by_uuid / u).write_text("")
    monkeypatch.setattr(pool_luks, "BY_UUID", str(by_uuid))
    monkeypatch.setattr(pool_luks, "RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path / "keys"))
    row = {"name": "vault", "fs_type": "btrfs", "mountpoint": str(tmp_path / "vault"), "luks": [U1, U2]}
    monkeypatch.setattr(pool_registry, "find", lambda name: dict(row) if name == "vault" else None)
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    monkeypatch.setattr(rot, "drives_asleep", lambda row: False)
    drives = Drives(by_uuid)
    monkeypatch.setattr(machine_key, "run", drives)  # what a look at the pool (key_status) runs
    return drives


def _age(pool_id, hours):
    path = rot.pending_path(pe.KEY_DIR, pool_id)
    rec = json.loads(Path(path).read_text())
    rec["started_at"] -= hours * 3600
    Path(path).write_text(json.dumps(rec))


def test_the_new_key_works_beside_the_old_one_and_is_not_kept(luks):
    out = pe.rotate_key_here("vault", do=luks, current_key=OLD)
    new = out["recovery_key"]
    assert out["status"] == "pending" and out["expires_at"] - out["started_at"] == 24 * 3600
    assert luks.opens(OLD) and luks.opens(new)
    note = Path(rot.pending_path(pe.KEY_DIR, "vault")).read_text()
    assert new not in note and OLD not in note and json.loads(note)["slots"][U1] == {"new": 1, "old": 0}
    assert pe.key_status_here("vault")["rotation"]["state"] == "pending"


def test_confirming_takes_the_key_typed_back_and_only_then_the_old_key_goes(luks):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    with pytest.raises(ValueError, match="not the new recovery key"):
        pe.confirm_key_here("vault", machine_key.new_recovery_key(), do=luks)
    assert luks.opens(OLD)
    res = pe.confirm_key_here("vault", new.lower().replace("-", " "), do=luks)
    assert res == {"status": "rotated", "pool_id": "vault", "auto_unlock": False, "sealed_to": ""}
    assert luks.opens(new) and not luks.opens_any(OLD)
    assert not os.path.exists(rot.pending_path(pe.KEY_DIR, "vault")) and pe.key_status_here("vault")["rotation"] is None


def test_with_automatic_unlock_the_new_key_is_sealed_before_the_old_one_goes(luks):
    pe.seal_key("vault", OLD, do=luks)
    new = pe.rotate_key_here("vault", do=luks)["recovery_key"]  # the sealed key stands for the current one
    assert pe.unseal_key("vault", do=luks) == OLD  # until confirmed, a restart still opens with the old key
    res = pe.confirm_key_here("vault", new, do=luks)
    assert res["auto_unlock"] is True and res["sealed_to"] == "disk"
    assert pe.unseal_key("vault", do=luks) == new and not luks.opens_any(OLD)


def test_a_key_not_confirmed_in_a_day_is_undone_at_the_next_look(luks):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    _age("vault", 23)
    assert pe.key_status_here("vault")["rotation"] is not None and luks.opens(new)
    _age("vault", 2)
    assert pe.key_status_here("vault")["rotation"] is None
    assert luks.opens(OLD) and not luks.opens_any(new)
    with pytest.raises(FileNotFoundError, match="not confirmed in time"):
        pe.confirm_key_here("vault", new, do=luks)


def test_undoing_never_wakes_a_sleeping_drive(luks, monkeypatch):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    _age("vault", 25)
    monkeypatch.setattr(rot, "drives_asleep", lambda row: True)
    luks.calls.clear()
    assert pe.key_status_here("vault")["rotation"] is None  # counts as gone for the page
    assert not [c for c in luks.calls if c[:1] == ["cryptsetup"]] and luks.opens(new)
    monkeypatch.setattr(rot, "drives_asleep", lambda row: False)
    pe.key_status_here("vault")
    assert not luks.opens_any(new) and luks.opens(OLD)


def test_cancel_drops_the_new_key_with_or_without_automatic_unlock(luks):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    assert pe.cancel_key_here("vault", do=luks)["status"] == "cancelled"
    assert not luks.opens_any(new) and luks.opens(OLD)
    assert any(c[:2] == ["cryptsetup", "-q"] for c in luks.calls)  # no key at hand: the noted slot
    pe.seal_key("vault", OLD, do=luks)
    luks.calls.clear()
    new = pe.rotate_key_here("vault", do=luks)["recovery_key"]
    pe.cancel_key_here("vault", do=luks)
    assert not luks.opens_any(new) and luks.opens(OLD)
    assert not any(c[:2] == ["cryptsetup", "-q"] for c in luks.calls)  # checked with the old key


def test_one_rotation_at_a_time_and_an_unconfirmed_key_is_never_sealed(luks):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    with pytest.raises(ValueError, match="waiting to be confirmed"):
        pe.rotate_key_here("vault", do=luks, current_key=OLD)
    with pytest.raises(ValueError, match="Confirm the new recovery key first"):
        pe.set_auto_unlock_here("vault", enabled=True, recovery_key=new, do=luks)
    assert not pe.has_saved_key("vault")


def test_a_confirm_stopped_half_way_is_never_undone_and_finishes_when_confirmed_again(luks):
    new = pe.rotate_key_here("vault", do=luks, current_key=OLD)["recovery_key"]
    luks.fail_kill_on = U2
    with pytest.raises(RuntimeError, match="luksKillSlot"):
        pe.confirm_key_here("vault", new, do=luks)
    assert luks._slot(U1, OLD) is None and luks._slot(U2, OLD) == 0  # drive 1 has only the new key now
    _age("vault", 30)
    assert pe.key_status_here("vault")["rotation"]["state"] == "confirming"
    assert luks.opens(new)  # never undone: drive 1 would open with no key at all
    with pytest.raises(ValueError, match="confirm it again"):
        pe.cancel_key_here("vault", do=luks)
    luks.fail_kill_on = ""
    assert pe.confirm_key_here("vault", new, do=luks)["status"] == "rotated"
    assert luks.opens(new) and not luks.opens_any(OLD)


@pytest.fixture
def zfs(tmp_path, monkeypatch):
    monkeypatch.setattr(pe, "KEY_DIR", str(tmp_path / "keys"))
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "_luks_row", lambda pool_id: None)
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    state = {"key": OLD, "calls": []}

    def do(cmd, feed=None):
        state["calls"].append(cmd)
        if cmd[:2] == ["zfs", "change-key"]:
            state["key"] = feed.splitlines()[0]
        return 0, "", ""

    state["do"] = do
    monkeypatch.setattr(machine_key, "run", do)
    return state


def test_zfs_keeps_its_one_key_until_the_new_one_is_typed_back(zfs):
    new = pe.rotate_key_here("tank", do=zfs["do"])["recovery_key"]
    assert zfs["key"] == OLD and not any(c[:2] == ["zfs", "change-key"] for c in zfs["calls"])
    assert new not in Path(rot.pending_path(pe.KEY_DIR, "tank")).read_text()
    with pytest.raises(ValueError):
        pe.confirm_key_here("tank", OLD, do=zfs["do"])
    assert zfs["key"] == OLD
    pe.confirm_key_here("tank", new, do=zfs["do"])
    assert zfs["key"] == new and pe.key_status_here("tank")["rotation"] is None


def test_an_unconfirmed_zfs_key_is_forgotten_without_touching_the_pool(zfs):
    pe.rotate_key_here("tank", do=zfs["do"])
    _age("tank", 25)
    zfs["calls"].clear()
    assert pe.key_status_here("tank")["rotation"] is None and zfs["calls"] == [] and zfs["key"] == OLD


def test_a_renamed_pool_keeps_its_waiting_key(zfs):
    new = pe.rotate_key_here("tank", do=zfs["do"])["recovery_key"]
    pe.move_key("tank", "vault", do=zfs["do"])
    assert pe.key_status_here("vault")["rotation"] is not None
    pe.confirm_key_here("vault", new, do=zfs["do"])
    assert zfs["key"] == new
