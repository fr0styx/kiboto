"""B3-10: a dead drive of an encrypted btrfs mirror is replaced from the app. The new drive is made a
LUKS2 container with the pool's key, opened in the place of the one that is gone, and the pool's
record takes its LUKS UUID; the rebuild then runs onto it. A drive that is still there, a key
that does not fit, or a dead drive still open is said, and nothing is started."""

import os
from types import SimpleNamespace

import pytest

from backend.hardware.pal import drive_replace as dr
from backend.hardware.pal import pool_encryption, pool_keybox, pool_luks, pool_registry
from tests.test_drive_replace import MISSING_SHOW, Machine

POOL = SimpleNamespace(id="vault", fs_type="btrfs", mountpoint="/mnt/storage/vault", read_only=False)
OLD_IDS = ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"]
NEW_ID = "33333333-3333-3333-3333-333333333333"
KEY = "ABCD-EFGH-JKLM-NPQR-STUV-WXYZ-2345"


class Luks(Machine):
    """The pool's tools and cryptsetup: the right key opens the drive that is here."""

    def __init__(self, **kw):
        super().__init__(show=MISSING_SHOW, **kw)
        self.fed, self.refuse_format = [], False

    def __call__(self, cmd, feed=None):
        if feed is not None:
            self.fed.append((cmd, feed))
        if cmd[:2] == ["cryptsetup", "open"] and "--test-passphrase" in cmd:
            return (0, "", "") if feed == KEY else (2, "", "No key available with this passphrase.")
        if cmd[:2] == ["cryptsetup", "luksFormat"]:
            return (1, "", "device busy") if self.refuse_format else (0, "", "")
        if cmd[:2] == ["cryptsetup", "luksUUID"]:
            return 0, NEW_ID + "\n", ""
        out = super().__call__(cmd)
        if cmd[:3] == ["btrfs", "replace", "start"]:
            self.show = self.show.replace(
                "size 0 used 0 path  MISSING", f"size 8589934592 used 1 path {pool_luks.mapped('vault', 1)}"
            )
        return out


@pytest.fixture
def vault(monkeypatch):
    rec = {"name": "vault", "fs_type": "btrfs", "luks": list(OLD_IDS)}
    saved = []
    monkeypatch.setattr(pool_registry, "on_luks", lambda pool_id: True)
    monkeypatch.setattr(pool_registry, "find", lambda name: dict(rec))
    monkeypatch.setattr(pool_registry, "set_luks", lambda name, ids: saved.append(list(ids)))
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda pool_id: False)
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "")
    monkeypatch.setattr(dr, "by_id", lambda path: "/dev/disk/by-id/virtio-KBTESTDISK6")
    monkeypatch.setattr(dr, "_read_only", lambda mount: False)
    here = {os.path.join(pool_luks.BY_UUID, OLD_IDS[0])}  # the first drive is here, the second is gone
    real_exists = os.path.exists
    monkeypatch.setattr(dr.os.path, "exists", lambda p: p in here or (real_exists(p) and "/dev/" not in p))
    return {"saved": saved, "here": here}


def test_the_plan_offers_it_and_asks_for_the_key(vault):
    p = dr.plan(POOL, Luks())
    assert p["can"] is True and p["luks"] is True and p["needs_key"] is True
    assert [m["state"] for m in p["members"]] == ["ONLINE", "MISSING"]


def test_the_new_drive_is_encrypted_opened_in_place_and_recorded(vault):
    m = Luks()
    out = dr.start(POOL, "2", "/dev/vdg", m, key=KEY)
    assert out["started"] is True and out["new"] == pool_luks.mapped("vault", 1)
    fmt = next(c for c, _ in m.fed if c[:2] == ["cryptsetup", "luksFormat"])
    assert fmt[-1] == "/dev/disk/by-id/virtio-KBTESTDISK6"
    opened = next(c for c, _ in m.fed if c[:2] == ["cryptsetup", "open"] and "--test-passphrase" not in c)
    assert opened[-1] == pool_luks.mapper_name("vault", 1)  # the place of the drive that is gone
    assert all(f == KEY for _, f in m.fed) and not any(KEY in " ".join(c) for c in m.seen)  # stdin only
    assert vault["saved"] == [[OLD_IDS[0], NEW_ID]]
    start = next(c for c in m.seen if c[:3] == ["btrfs", "replace", "start"])
    assert start[-2:] == [pool_luks.mapped("vault", 1), "/mnt/storage/vault"]


def test_the_machines_own_key_is_used_when_it_keeps_one(vault, monkeypatch):
    monkeypatch.setattr(pool_encryption, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pool_encryption, "unseal_key", lambda pool_id, do=None: KEY)
    assert dr.plan(POOL, Luks())["needs_key"] is False
    assert dr.start(POOL, "2", "/dev/vdg", Luks())["started"] is True


def test_the_key_box_goes_onto_the_new_drive_too(vault, monkeypatch):
    monkeypatch.setattr(pool_keybox, "from_pool", lambda row, do: "a box")
    stored = []
    monkeypatch.setattr(pool_keybox, "store", lambda row, key, do: stored.append((row["luks"], key)) or True)
    dr.start(POOL, "2", "/dev/vdg", Luks(), key=KEY)
    assert stored == [([OLD_IDS[0], NEW_ID], KEY)]


@pytest.mark.parametrize(
    "key,why",
    [("", "needs_key"), ("WRONG-KEY", "wrong_key")],
)
def test_no_key_or_a_wrong_one_starts_nothing(vault, key, why):
    m = Luks()
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "2", "/dev/vdg", m, key=key)
    assert e.value.key == why
    assert not any(c[:2] == ["cryptsetup", "luksFormat"] for c in m.seen + [c for c, _ in m.fed])
    assert vault["saved"] == []


def test_a_drive_that_is_still_there_is_not_replaced_this_way(vault):
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "1", "/dev/vdg", Luks(), key=KEY)
    assert e.value.key == "luks_working"


def test_a_dead_drive_still_open_asks_for_a_restart(vault):
    vault["here"].add(pool_luks.mapped("vault", 1))
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "2", "/dev/vdg", Luks(), key=KEY)
    assert e.value.key == "luks_open"


def test_two_drives_gone_is_said(vault):
    vault["here"].clear()
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "2", "/dev/vdg", Luks(), key=KEY)
    assert e.value.key == "luks_gone"


def test_a_drive_that_cannot_be_encrypted_is_said(vault):
    m = Luks()
    m.refuse_format = True
    with pytest.raises(dr.ReplaceError) as e:
        dr.start(POOL, "2", "/dev/vdg", m, key=KEY)
    assert e.value.key == "failed" and "encrypted" in str(e.value) and vault["saved"] == []


def test_a_refused_rebuild_closes_the_new_drive_and_puts_the_record_back(vault):
    m = Luks()
    m.refuse = True
    with pytest.raises(dr.ReplaceError):
        dr.start(POOL, "2", "/dev/vdg", m, key=KEY)
    assert ["cryptsetup", "close", pool_luks.mapper_name("vault", 1)] in m.seen
    assert vault["saved"] == [[OLD_IDS[0], NEW_ID], OLD_IDS]


def test_an_encrypted_ext4_pool_still_cannot(vault):
    pool = SimpleNamespace(id="vault", fs_type="ext4", mountpoint="/mnt/storage/vault")
    assert dr.plan(pool, Luks())["why"] == "no_copy"


def test_the_record_takes_the_new_uuid_in_place(monkeypatch):
    rows = [{"name": "vault", "luks": list(OLD_IDS)}, {"name": "other", "luks": ["x"]}]
    saved = []
    monkeypatch.setattr(pool_registry, "load", lambda: [dict(r) for r in rows])
    monkeypatch.setattr(pool_registry, "_save", lambda r: saved.append(r))
    pool_registry.set_luks("vault", [OLD_IDS[0], NEW_ID])
    assert saved[0][0]["luks"] == [OLD_IDS[0], NEW_ID] and saved[0][1]["luks"] == ["x"]
    pool_registry.set_luks("vault", list(OLD_IDS))  # the same as the record: nothing written
    assert len(saved) == 1


def test_the_route_and_the_door_carry_the_key(client, auth_headers, monkeypatch):
    from backend.services import host_door

    assert set(host_door.OPERATIONS["storage.replace_drive_key"].args) == {"pool_id", "old", "new", "key"}
    seen = []

    class Platform:
        def replace_drive(self, pool_id, old, new, key=""):
            seen.append(key)
            return {"started": True, "pool": pool_id, "old": old, "new": new}

    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: Platform())
    monkeypatch.setattr("backend.api.storage._tell_when_rebuilt", lambda pool_id, expected: None)
    body = {"old": "2", "new": "/dev/vdg", "key": KEY}
    r = client.post("/api/storage/pools/vault/replace", json=body, headers=auth_headers)
    assert r.status_code == 200 and seen == [KEY]
