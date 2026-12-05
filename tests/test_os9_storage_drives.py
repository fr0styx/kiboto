"""OS9 storage review, drives: a drive under the new-drive check is never made a pool or rebuilt
onto, the boot unit says when automatic unlock failed, a dead drive of an encrypted mirror is
replaced with the machine's recovery key too, and the erase dialog lists only the pool's shares."""

import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import pool_encryption, pool_keybox, pool_registry
from backend.services import drive_burn_in, drive_check, drive_write_pass, pools_at_boot
from tests.test_b3_10_luks_replace import KEY, POOL, Luks, vault  # noqa: F401 - the fixture is used by name

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --- OS9-STORAGE-9 ---------------------------------------------------------------------------------
def test_the_write_pass_holds_the_drive_exclusively(monkeypatch, tmp_path):
    seen = []
    real_open = os.open
    monkeypatch.setattr(drive_write_pass.os, "open", lambda p, flags, *a: seen.append(flags) or real_open(p, flags, *a))
    target = tmp_path / "disk"
    target.write_bytes(b"\0" * 8192)
    fd, _ = drive_write_pass._open(str(target), "write")
    os.close(fd)
    fd, _ = drive_write_pass._open(str(target), "read")
    os.close(fd)
    assert seen[0] & os.O_EXCL and not seen[-1] & os.O_EXCL


def _checking(monkeypatch, dev="sdb"):
    monkeypatch.setattr(drive_check, "active", lambda: {dev: {"state": "write"}})
    monkeypatch.setattr(drive_burn_in, "running_devs", lambda: ["sdd"])


def test_drives_under_a_check_are_named(monkeypatch):
    _checking(monkeypatch)
    assert drive_burn_in.busy_among(["/dev/sdb", "/dev/sdc", "sdd"]) == ["/dev/sdb", "sdd"]


def test_no_pool_is_made_on_a_drive_being_checked(client, auth_headers, monkeypatch, tmp_path):
    from backend import config
    from backend.hardware.pal.generic_linux import GenericLinuxStorageAdapter

    _checking(monkeypatch)
    a = GenericLinuxStorageAdapter(pool_path=str(tmp_path / "pools"))
    made = []
    monkeypatch.setattr(a, "create_pool", lambda **kw: made.append(kw))
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: a)
    monkeypatch.setattr("backend.hardware.disk_safety.check_disks", lambda disks, allow_erase=False: [])
    monkeypatch.setattr(config, "POOL_PATH", str(tmp_path))
    body = {
        "name": "newpool",
        "fs_type": "btrfs",
        "profile": "raid1",
        "disks": ["sdb", "sdc"],
        "mountpoint": str(tmp_path / "newpool"),
        "confirm_name": "newpool",
        "current_password": "admin",
    }
    r = client.post("/api/storage/pools", json=body, headers=auth_headers)
    assert r.status_code == 409 and r.json()["error"] == "disks_not_safe" and made == []
    assert [p["disk"] for p in r.json()["problems"]] == ["/dev/sdb"] and r.json()["erasable"] is False


def test_no_drive_being_checked_is_rebuilt_onto_or_added(client, auth_headers, monkeypatch):
    _checking(monkeypatch)
    platform = MagicMock()
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: platform)
    r = client.post("/api/storage/pools/tank/replace", json={"old": "2", "new": "/dev/sdb"}, headers=auth_headers)
    assert r.status_code == 409 and "being checked" in r.json()["detail"]
    r = client.post(
        "/api/storage/pools/tank/grow", json={"way": "mirror", "to": "", "drives": ["sdd"]}, headers=auth_headers
    )
    assert r.status_code == 409 and "being checked" in r.json()["detail"]
    platform.replace_drive.assert_not_called()
    platform.grow_pool.assert_not_called()


# --- OS9-STORAGE-23 --------------------------------------------------------------------------------
def _boot(monkeypatch, done, opened):
    monkeypatch.setattr(pool_registry, "bring_back_all", lambda run: done)
    monkeypatch.setattr(pool_encryption, "unlock_all_at_boot", lambda: opened)
    monkeypatch.setattr(pools_at_boot, "adopt_zfs_marks", lambda: None)
    monkeypatch.setattr("backend.services.web_user.let_into_pools", lambda: None)
    monkeypatch.setattr("backend.services.web_user.ensure_sandbox_users", lambda pools_up=True: "ok")
    monkeypatch.setattr("backend.services.secure_boot.settle", lambda run: None)


def test_a_failed_automatic_unlock_fails_the_boot_unit(monkeypatch, capsys):
    _boot(monkeypatch, {"tank": "", "vault": pool_registry.LUKS_LOCKED}, {"tank": "the chip refused", "vault": ""})
    assert pools_at_boot.main() == 1
    out = capsys.readouterr().out
    assert "tank: there, but still locked: automatic unlock failed: the chip refused" in out
    assert "vault: there (opened with its key)" in out
    _boot(monkeypatch, {"vault": pool_registry.LUKS_LOCKED}, {"vault": "the chip refused"})
    assert pools_at_boot.main() == 1
    assert "vault: " + pool_registry.LUKS_LOCKED + ": still locked" in capsys.readouterr().out


def test_a_pool_that_asks_for_its_key_is_no_failure(monkeypatch, capsys):
    _boot(
        monkeypatch,
        {"tank": "", "vault": pool_registry.LUKS_LOCKED},
        {"tank": "", "vault": pool_encryption.AUTO_UNLOCK_OFF},
    )
    assert pools_at_boot.main() == 0
    out = capsys.readouterr().out
    assert "tank: there\n" in out and "waits for its key" in out


def test_the_unit_waits_for_the_security_chip():
    with open(os.path.join(ROOT, "packaging", "kiboto-pools.service"), encoding="utf-8") as f:
        after = next(line for line in f if line.startswith("After="))
    assert "tpm2.target" in after.split("=", 1)[1].split()


# --- OS9-STORAGE-24 --------------------------------------------------------------------------------
def test_the_machine_recovery_key_replaces_a_dead_drive_too(vault, monkeypatch):  # noqa: F811
    machine = "MACH-INEK-EYAB-CDEF-GHJK-LMNP"
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "the box")
    monkeypatch.setattr(pool_keybox, "open_box", lambda text, typed: KEY if typed == machine else "")
    monkeypatch.setattr(pool_keybox, "store", lambda row, key, do: True)
    m = Luks()
    out = dr.start(POOL, "2", "/dev/vdg", m, key=machine)
    assert out["started"] is True
    fmt = next(f for c, f in m.fed if c[:2] == ["cryptsetup", "luksFormat"])
    assert fmt == KEY  # the new drive takes the pool's own key, never the machine's


def test_a_wrong_key_is_still_refused_with_a_box(vault, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "the box")
    monkeypatch.setattr(pool_keybox, "open_box", lambda text, typed: "")
    m = Luks()
    try:
        dr.start(POOL, "2", "/dev/vdg", m, key="NOT-THE-KEY")
    except dr.ReplaceError as e:
        assert e.key == "wrong_key"
    else:
        raise AssertionError("a wrong key was taken")
    assert not any(c[:2] == ["cryptsetup", "luksFormat"] for c in m.seen)


def test_the_guide_no_longer_says_encrypted_mirrors_take_no_replacement():
    with open(os.path.join(ROOT, "docs", "KIBOTO_OS.md"), encoding="utf-8") as f:
        text = f.read()
    assert "takes no added or replacement" not in text and "Replace a drive" in text


# --- OS9-STORAGE-25 --------------------------------------------------------------------------------
def test_the_erase_plan_lists_only_this_pools_shares(client, auth_headers):
    a = MagicMock()
    a.erase_plan.return_value = {"pool": "tank", "drives": ["/dev/sdb"], "mountpoint": "/mnt/tank"}
    a.list_shares.return_value = [
        SimpleNamespace(name="photos", mountpoint="/mnt/tank/photos"),
        SimpleNamespace(name="whole", mountpoint="/mnt/tank"),
        SimpleNamespace(name="neighbour", mountpoint="/mnt/tank2/docs"),
    ]
    with patch("backend.api.storage.get_storage_platform", return_value=a):
        r = client.get("/api/storage/pools/tank/erase-plan", headers=auth_headers)
    assert r.status_code == 200 and r.json()["shares"] == ["photos", "whole"]
