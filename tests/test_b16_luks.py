"""B16: btrfs and ext4 pools on LUKS2 drives, keyed and unlocked like an encrypted ZFS pool."""

import os

import pytest

from backend import machine_key
from backend.hardware.pal import generic_linux, pool_luks, pool_registry
from backend.hardware.pal import pool_encryption as pe

U1 = "11111111-2222-3333-4444-555555555555"
U2 = "66666666-7777-8888-9999-000000000000"


class Machine:
    """cryptsetup and mount stand-ins: what was run, with what on stdin; mappers in a folder."""

    def __init__(self, mapper_dir, key="", luks_ids=(U1, U2)):
        self.calls, self.dir, self.key, self.ids = [], mapper_dir, key, list(luks_ids)

    def __call__(self, cmd, feed=None, timeout=60):
        self.calls.append((cmd, feed))
        if cmd[:2] == ["cryptsetup", "luksUUID"]:
            return 0, self.ids.pop(0) + "\n", ""
        if cmd[:2] == ["cryptsetup", "open"] and "--test-passphrase" in cmd:
            return (0 if feed == self.key else 2), "", ""
        if cmd[:2] == ["cryptsetup", "open"]:
            if self.key and feed != self.key:
                return 2, "", "No key available with this passphrase."
            open(os.path.join(self.dir, cmd[-1]), "w").close()
        if cmd[:2] == ["cryptsetup", "close"]:
            os.remove(os.path.join(self.dir, cmd[-1]))
        return 0, "", ""


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr("backend.config.POOL_PATH", "/")  # any folder is inside the storage folder here
    mapper = tmp_path / "mapper"
    mapper.mkdir()
    monkeypatch.setattr(pool_luks, "MAPPER_DIR", str(mapper))
    by_uuid = tmp_path / "by-uuid"
    by_uuid.mkdir()
    for u in (U1, U2):
        (by_uuid / u).write_text("")
    monkeypatch.setattr(pool_luks, "BY_UUID", str(by_uuid))
    monkeypatch.setattr(pool_luks, "RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(pool_luks.shutil, "which", lambda name: "/usr/sbin/cryptsetup")
    return tmp_path


def test_each_drive_becomes_a_container_keyed_by_the_recovery_key(box):
    key = machine_key.new_recovery_key()
    m = Machine(str(box / "mapper"))
    devices, ids = pool_luks.format_drives("vault", ["/dev/sdb", "/dev/sdc"], key, m)
    assert devices == [str(box / "mapper" / "kb-vault-0"), str(box / "mapper" / "kb-vault-1")]
    assert ids == [U1, U2]
    formats = [(c, f) for c, f in m.calls if c[:2] == ["cryptsetup", "luksFormat"]]
    assert [c[-1] for c, _ in formats] == ["/dev/sdb", "/dev/sdc"] and all(f == key for _, f in formats)
    assert all("--type" in c and "luks2" in c for c, _ in formats)  # no line end: typed by hand it opens too


def test_a_failed_format_closes_what_was_opened(box):
    m = Machine(str(box / "mapper"))
    real = m.__call__

    def failing(cmd, feed=None, timeout=60):
        if cmd[:2] == ["cryptsetup", "luksFormat"] and cmd[-1] == "/dev/sdc":
            return 1, "", "Device is busy"
        return real(cmd, feed)

    with pytest.raises(RuntimeError, match="luksFormat"):
        pool_luks.format_drives("vault", ["/dev/sdb", "/dev/sdc"], "k" * 29, failing)
    assert os.listdir(box / "mapper") == []


def test_open_with_the_wrong_key_is_said_and_close_closes(box):
    row = {"name": "vault", "luks": [U1, U2], "mountpoint": "/mnt/storage/vault"}
    m = Machine(str(box / "mapper"), key="RIGHT")
    with pytest.raises(ValueError, match="did not unlock"):
        pool_luks.open_all(row, "WRONG", m)
    pool_luks.open_all(row, "RIGHT", m)
    assert pool_luks.is_open(row)
    assert pool_luks.check_key(row, "RIGHT", m) and not pool_luks.check_key(row, "WRONG", m)
    pool_luks.close_all(row, m)
    assert not pool_luks.is_open(row)
    with pytest.raises(ValueError):
        pool_luks.uuids({"name": "vault", "luks": ["--key-file=/etc/shadow"]})


def test_a_new_key_is_added_everywhere_before_the_old_one_goes(box):
    row = {"name": "vault", "luks": [U1, U2]}
    m = Machine(str(box / "mapper"))
    pool_luks.change_key(row, "OLD", "NEW", m)
    kinds = [c[1] for c, _ in m.calls]
    assert kinds == ["luksAddKey", "luksAddKey", "luksRemoveKey", "luksRemoveKey"]
    assert all(f == "OLD" for _, f in m.calls)
    assert os.listdir(box / "run") == []  # the new key's file is gone


def test_the_record_keeps_the_containers_and_a_locked_pool_is_not_mounted(box, monkeypatch):
    assert (
        pool_registry.unsafe({"name": "vault", "fs_type": "btrfs", "mountpoint": "/mnt/storage/vault", "luks": [U1]})
        == ""
    )
    assert "encrypted drives" in pool_registry.unsafe(
        {"name": "vault", "fs_type": "btrfs", "mountpoint": "/mnt/storage/vault", "luks": ["a b"]}
    )
    row = {
        "name": "vault",
        "fs_type": "btrfs",
        "uuid": "abcd",
        "mountpoint": str(box / "vault"),
        "luks": [U1],
        "options": "",
    }
    monkeypatch.setattr(pool_registry, "is_there", lambda row, run: False)
    monkeypatch.setattr(pool_registry, "protect", lambda mp, run: None)
    ran = []
    assert pool_registry.bring_back(row, lambda cmd: ran.append(cmd) or (0, "", "")) == "locked (encrypted)"
    assert not any(c[0] == "mount" for c in ran)


def test_unlock_lock_and_status_of_a_luks_pool(box, monkeypatch):
    row = {"name": "vault", "fs_type": "btrfs", "uuid": "abcd", "mountpoint": str(box / "vault"), "luks": [U1]}
    monkeypatch.setattr(pool_registry, "find", lambda name: dict(row) if name == "vault" else None)
    mounted = {"on": False}
    monkeypatch.setattr(pe.os.path, "ismount", lambda p: mounted["on"] if p == row["mountpoint"] else False)
    monkeypatch.setattr(pool_registry, "bring_back", lambda r, run: mounted.update(on=True) or "")
    monkeypatch.setattr(pool_registry, "protect", lambda mp, run: None)
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: False)
    sealed = []
    monkeypatch.setattr(pe, "seal_key", lambda pool_id, key, do=None, strict_pcr7=False: sealed.append(key) or "chip")
    key = machine_key.new_recovery_key()
    m = Machine(str(box / "mapper"), key=key)
    assert pe.encryption_status("vault", m) == (True, True)
    with pytest.raises(ValueError, match="did not unlock"):
        pe.unlock_pool_here("vault", recovery_key=machine_key.new_recovery_key(), do=m)
    out = pe.unlock_pool_here("vault", recovery_key=key, remember=True, do=m)
    assert out["status"] == "unlocked" and sealed == [key]
    assert pe.encryption_status("vault", m) == (True, False)
    with pytest.raises(ValueError, match="automatic unlock"):
        pe.rotate_key_here("vault", do=m)  # a LUKS drive takes a new key only with the current one
    locked = pe.lock_pool_here("vault", do=m)
    assert locked["status"] == "locked" and not pool_luks.is_open(row)
    assert ["umount", "--", row["mountpoint"]] in [c for c, _ in m.calls]


def test_start_up_unlocks_luks_pools_too(monkeypatch):
    seen = []
    monkeypatch.setattr(pe, "unlock_at_boot", lambda name, do=None: seen.append(name) or "")
    pe.unlock_all_at_boot(
        [
            {"name": "tank", "fs_type": "zfs"},
            {"name": "vault", "fs_type": "btrfs", "luks": [U1]},
            {"name": "plain", "fs_type": "ext4"},
            {"name": "away", "fs_type": "btrfs", "luks": [U1], "ejected": True},
        ]
    )
    assert seen == ["tank", "vault"]


def test_an_encrypted_btrfs_pool_is_made_on_the_containers(box, tmp_path, monkeypatch):
    adapter = generic_linux.GenericLinuxStorageAdapter(pool_path=str(tmp_path))
    m = Machine(str(box / "mapper"))
    monkeypatch.setattr(adapter, "_run_cmd", lambda cmd, feed=None: m(cmd, feed))
    monkeypatch.setattr(adapter, "_resolve_disk_path", lambda d: f"/dev/{d}")
    recorded = {}
    monkeypatch.setattr(generic_linux.pool_registry, "record", lambda *a, **k: recorded.update(args=a, kw=k))
    monkeypatch.setattr(generic_linux.pool_registry, "read_uuid", lambda *a: "fs-uuid")
    monkeypatch.setattr(generic_linux.pool_registry, "protect", lambda *a: None)
    monkeypatch.setattr(pe, "seal_key", lambda name, key, do=None: "chip")
    made = adapter._create_pool_here("vault", "btrfs", "raid1", ["sdb", "sdc"], "", encrypt=True, auto_unlock=True)
    assert made["encrypted"] is True and made["sealed_to"] == "chip" and made["recovery_key"]
    mkfs = next(c for c, _ in m.calls if c[0] == "mkfs.btrfs")
    assert mkfs[-2:] == [str(box / "mapper" / "kb-vault-0"), str(box / "mapper" / "kb-vault-1")]
    assert recorded["args"][4] == ["/dev/sdb", "/dev/sdc"] and recorded["kw"]["luks"] == [U1, U2]


def test_a_mirror_opens_without_a_drive_that_is_gone(box):
    row = {"name": "vault", "luks": [U1, U2]}
    os.remove(box / "by-uuid" / U2)
    m = Machine(str(box / "mapper"), key="K")
    pool_luks.open_all(row, "K", m)
    assert pool_luks.is_open(row) and os.listdir(box / "mapper") == ["kb-vault-0"]
    os.remove(box / "by-uuid" / U1)
    pool_luks.close_all(row, m)
    with pytest.raises(RuntimeError, match="None of the pool"):
        pool_luks.open_all(row, "K", m)


def _slots_do(order):
    """cryptsetup that knows two slots: 0 opens with OLD, 1 with any other key."""

    def do(cmd, feed=None, timeout=60):
        if cmd[:1] == ["cryptsetup"]:
            order.append(cmd[1])
        if cmd[:2] == ["cryptsetup", "open"] and "--test-passphrase" in cmd:
            return 0, f"Key slot {0 if feed == 'OLD' else 1} unlocked.\nCommand successful.\n", ""
        return 0, "", ""

    return do


def test_rotating_seals_the_new_key_before_the_old_one_goes(box, monkeypatch):
    row = {"name": "vault", "fs_type": "btrfs", "uuid": "abcd", "mountpoint": str(box / "vault"), "luks": [U1]}
    monkeypatch.setattr(pe, "KEY_DIR", str(box / "keys"))
    monkeypatch.setattr(pool_registry, "find", lambda name: dict(row))
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pe, "has_pcr7_lock", lambda pool_id: False)
    monkeypatch.setattr(pe, "unseal_key", lambda pool_id, do=None: "OLD")
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    order = []
    monkeypatch.setattr(pe, "seal_key", lambda pool_id, key, do=None, strict_pcr7=False: order.append("seal") or "chip")
    do = _slots_do(order)
    out = pe.rotate_key_here("vault", do=do)
    assert out["status"] == "pending" and "luksKillSlot" not in order and "seal" not in order
    pe.confirm_key_here("vault", out["recovery_key"], do=do)
    assert order.index("luksAddKey") < order.index("seal") < order.index("luksKillSlot")


def test_a_rotation_whose_new_key_cannot_be_sealed_keeps_the_old_key(box, monkeypatch):
    """The old key is never taken off before the new one is sealed (B3-2); the start still waits."""
    row = {"name": "vault", "fs_type": "btrfs", "uuid": "abcd", "mountpoint": str(box / "vault"), "luks": [U1]}
    monkeypatch.setattr(pe, "KEY_DIR", str(box / "keys"))
    monkeypatch.setattr(pool_registry, "find", lambda name: dict(row))
    monkeypatch.setattr(pe, "encryption_status", lambda pool_id, do=None: (True, False))
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pe, "has_pcr7_lock", lambda pool_id: False)
    monkeypatch.setattr(pe, "unseal_key", lambda pool_id, do=None: "OLD")

    def no_seal(pool_id, key, do=None, strict_pcr7=False):
        raise RuntimeError("TPM in lockout")

    monkeypatch.setattr(pe, "seal_key", no_seal)
    order = []
    do = _slots_do(order)
    new = pe.rotate_key_here("vault", do=do)["recovery_key"]
    with pytest.raises(RuntimeError, match="lockout"):
        pe.confirm_key_here("vault", new, do=do)
    assert "luksKillSlot" not in order
    assert pe.key_status_here("vault")["rotation"]["state"] == "pending"  # can be confirmed again or undone


def test_grow_replace_rename_and_eject_are_refused_on_luks_pools(monkeypatch):
    from types import SimpleNamespace

    from backend.hardware.pal import drive_replace, pool_grow

    monkeypatch.setattr(pool_registry, "on_luks", lambda pool_id: pool_id == "vault")
    pool = SimpleNamespace(id="vault", fs_type="btrfs", mountpoint="/mnt/storage/vault", read_only=False)
    assert pool_grow.plan(pool, lambda cmd: (0, "", ""))["why"] == "cannot_grow"
    assert drive_replace.plan(pool, lambda cmd: (0, "", ""))["why"] == "no_copy"
    a = generic_linux.GenericLinuxStorageAdapter.__new__(generic_linux.GenericLinuxStorageAdapter)
    for call in (
        lambda: a._rename_pool_here("vault", "x"),
        lambda: a._export_pool_here("vault"),
        lambda: a._destroy_pool_here("vault"),
    ):
        with pytest.raises(RuntimeError, match="lock it instead"):
            call()
