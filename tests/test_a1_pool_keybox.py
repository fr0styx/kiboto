"""A1: the machine's recovery key opens every encrypted pool, through a key box each pool carries
(readable while locked): in setup's look after a new system disk, and at Unlock."""

import json

import pytest

from backend import machine_key
from backend.hardware.pal import pool_encryption as pe
from backend.hardware.pal import pool_keybox as kb
from backend.hardware.pal import pool_probe, pool_registry

RK = machine_key.new_recovery_key()
DATA = "data-key-of-this-machine-0123456789"
POOL = machine_key.new_recovery_key()


def _box():
    return kb.make(POOL, DATA, machine_key.wrap(DATA, RK))


def test_the_recovery_key_opens_the_pools_key_and_nothing_else_does():
    text = _box()
    assert POOL not in text and DATA not in text  # nothing in it unwrapped
    assert kb.open_box(text, RK) == POOL
    assert kb.open_box(text, RK.lower().replace("-", " ")) == POOL  # as a person types it
    assert kb.open_box(text, machine_key.new_recovery_key()) == ""
    assert kb.open_box("not a box", RK) == "" and kb.open_box(text, "") == ""


def test_a_new_recovery_key_rewraps_the_data_key_only():
    text = _box()
    new_rk = machine_key.new_recovery_key()
    renewed = kb.with_new_data(text, machine_key.wrap(DATA, new_rk))
    assert kb.open_box(renewed, new_rk) == POOL and kb.open_box(renewed, RK) == ""
    assert (
        json.loads(__import__("base64").b64decode(renewed))["pool"]
        == json.loads(__import__("base64").b64decode(text))["pool"]
    )


class Machine:
    def __init__(self):
        self.props, self.tokens, self.calls = {}, {}, []

    def __call__(self, cmd, feed=None, timeout=60):
        self.calls.append((cmd, feed))
        if cmd[:2] == ["zfs", "set"]:
            k, v = cmd[2].split("=", 1)
            self.props[(cmd[3], k)] = v
            return 0, "", ""
        if cmd[:2] == ["zfs", "get"] and cmd[-2] == kb.PROP:
            return 0, self.props.get((cmd[-1], kb.PROP), "-") + "\n", ""
        if cmd[:2] == ["cryptsetup", "luksDump"]:
            return 0, json.dumps({"tokens": self.tokens.get(cmd[-1], {})}), ""
        if cmd[:3] == ["cryptsetup", "token", "import"]:
            toks = self.tokens.setdefault(cmd[-1], {})
            toks[str(len(toks) + 5)] = json.loads(feed)
            return 0, "", ""
        if cmd[:3] == ["cryptsetup", "token", "remove"]:
            self.tokens[cmd[-1]].pop(cmd[4], None)
            return 0, "", ""
        return 0, "", ""


def test_a_zfs_pool_keeps_its_box_in_a_property_and_a_luks_drive_in_a_token(monkeypatch):
    m = Machine()
    monkeypatch.setattr(kb, "_machine", lambda do: (DATA, machine_key.wrap(DATA, RK)))
    assert kb.store({"name": "vault", "fs_type": "zfs"}, POOL, m)
    assert kb.open_box(kb.zfs_read("vault", m), RK) == POOL
    from backend.hardware.pal import pool_luks

    monkeypatch.setattr(pool_luks, "devices", lambda row: ["/dev/sdb", "/dev/sdc"])
    row = {"name": "media", "fs_type": "btrfs", "luks": ["11111111-2222-3333-4444-555555555555"]}
    assert kb.store(row, POOL, m) and kb.store(row, POOL, m)  # again: in place of the old token
    assert all(len(m.tokens[d]) == 1 for d in ("/dev/sdb", "/dev/sdc"))
    assert kb.open_box(kb.from_pool(row, m), RK) == POOL
    new_rk = machine_key.new_recovery_key()
    monkeypatch.setattr(kb, "_machine", lambda do: (DATA, machine_key.wrap(DATA, new_rk)))
    assert sorted(kb.refresh([{"name": "vault", "fs_type": "zfs"}, row], m)) == ["media", "vault"]
    assert kb.open_box(kb.zfs_read("vault", m), new_rk) == POOL


def test_without_an_open_data_key_no_box_is_written(monkeypatch):
    monkeypatch.setattr(kb, "_machine", lambda do: ("", {}))
    assert kb.store({"name": "vault", "fs_type": "zfs"}, POOL, Machine()) is False


def test_unlock_takes_the_machines_recovery_key_as_well(monkeypatch):
    m = Machine()
    m.props[("vault", kb.PROP)] = _box()
    fed = []
    real = m.__call__

    def do(cmd, feed=None, timeout=60):
        if cmd[:2] == ["zfs", "load-key"]:
            fed.append(feed)
            return (0 if feed == POOL + "\n" else 1), "", "" if feed == POOL + "\n" else "incorrect key"
        return real(cmd, feed)

    monkeypatch.setattr(pe, "zfs_encryption_status", lambda pool_id, do=None: (True, True))
    monkeypatch.setattr(pool_registry, "find", lambda name: None)
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: False)
    monkeypatch.setattr(pe, "_keep_box", lambda *a, **k: None)
    assert pe.unlock_pool_here("vault", recovery_key=RK, do=do)["status"] == "unlocked"
    assert fed == [POOL + "\n"]


def test_setup_opens_locked_drives_and_pools_by_their_boxes(monkeypatch):
    m = Machine()
    text = _box()
    m.tokens["/dev/sdb"] = {"1": {"type": kb.TOKEN, "keyslots": [], "box": text}}
    m.props[("vault", kb.PROP)] = text
    real = m.__call__

    def run(cmd, feed=None, timeout=60):
        if cmd[0] == "lsblk":
            return (
                0,
                json.dumps(
                    {
                        "blockdevices": [
                            {"path": "/dev/sdb", "fstype": "crypto_LUKS"},
                            {
                                "path": "/dev/sdc",
                                "fstype": "crypto_LUKS",
                                "children": [{"path": "/dev/mapper/x", "fstype": "btrfs"}],
                            },
                            {"path": "/dev/sdd", "fstype": "crypto_LUKS"},
                        ]
                    }
                ),
                "",
            )
        if cmd[:2] == ["zfs", "get"] and "keystatus" in cmd:
            return 0, "unavailable\n", ""
        return real(cmd, feed)

    opened = pool_probe.open_locked_drives(run, RK)
    assert opened == ["kb-probe-0"]
    open_cmd = next((c, f) for c, f in m.calls if c[:2] == ["cryptsetup", "open"])
    assert "--readonly" in open_cmd[0] and open_cmd[0][-2:] == ["/dev/sdb", "kb-probe-0"] and open_cmd[1] == POOL
    pool_probe._load_key_by_box("vault", run, RK)
    assert (["zfs", "load-key", "vault"], POOL + "\n") in m.calls
    pool_probe.close_drives(opened, run)
    assert (["cryptsetup", "close", "kb-probe-0"], None) in m.calls


def test_the_door_and_the_route_carry_the_recovery_key(monkeypatch, client, auth_headers):
    from backend.services import host_door, pool_copy

    assert host_door.OPERATIONS["pools.look"].args == {}  # as the version before calls it
    assert set(host_door.OPERATIONS["pools.look_with_key"].args) == {"recovery_key"}
    assert host_door.OPERATIONS["pools.keybox_refresh"].args == {}
    seen = []
    monkeypatch.setattr(machine_key, "active", lambda: True)
    monkeypatch.setattr(pool_copy, "look", lambda run=None, recovery_key="", **_kw: seen.append(recovery_key) or [])
    assert (
        client.post(
            "/api/system/settings-copy/look", json={"recovery_key": RK.lower()}, headers=auth_headers
        ).status_code
        == 200
    )
    assert client.post("/api/system/settings-copy/look", json={}, headers=auth_headers).status_code == 200
    assert seen == [RK, ""]


def test_a_pool_that_asks_for_its_key_at_every_start_carries_no_box(monkeypatch):
    m = Machine()
    m.props[("vault", kb.PROP)] = _box()
    monkeypatch.setattr(pool_registry, "find", lambda name: {"name": "vault", "fs_type": "zfs"})
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: False)
    pe._keep_box("vault", POOL, m)
    assert (["zfs", "inherit", kb.PROP, "vault"], None) in m.calls
    monkeypatch.setattr(pe, "has_saved_key", lambda pool_id: True)
    monkeypatch.setattr(pe, "has_pcr7_lock", lambda pool_id: True)  # tied to Secure Boot: none either
    m.calls.clear()
    pe._keep_box("vault", POOL, m)
    assert not any(c[:2] == ["zfs", "set"] for c, _ in m.calls)


def test_refresh_leaves_another_installs_box_and_sleeping_pools_alone(monkeypatch):
    m = Machine()
    other = kb.make(POOL, "someone-elses-data-key-000000000000", machine_key.wrap("x", RK))
    m.props[("theirs", kb.PROP)] = other
    m.props[("asleep", kb.PROP)] = _box()
    monkeypatch.setattr(kb, "_machine", lambda do: (DATA, machine_key.wrap(DATA, machine_key.new_recovery_key())))
    rows = [{"name": "theirs", "fs_type": "zfs"}, {"name": "asleep", "fs_type": "zfs"}]
    assert kb.refresh(rows, m, asleep=lambda row: row["name"] == "asleep") == []
    assert m.props[("theirs", kb.PROP)] == other


def test_a_mistyped_recovery_key_is_said_not_skipped(monkeypatch, client, auth_headers):
    monkeypatch.setattr(machine_key, "active", lambda: True)
    r = client.post("/api/system/settings-copy/look", json={"recovery_key": "not-a-key"}, headers=auth_headers)
    assert r.status_code == 400


def test_the_web_side_renews_boxes_through_the_door(monkeypatch):
    from backend import door
    from backend.services import pool_copy

    calls = []
    monkeypatch.setattr(door, "available", lambda *a, **k: True)
    monkeypatch.setattr(door, "call", lambda op, **k: calls.append(op) or ["vault"])
    assert pool_copy.refresh_key_boxes() == ["vault"] and calls == ["pools.keybox_refresh"]

    def broken(op, **k):
        raise door.DoorError("down")

    monkeypatch.setattr(door, "call", broken)
    assert pool_copy.refresh_key_boxes() == []


def test_the_doors_side_of_both_operations(monkeypatch):
    from backend.services import host_door, pool_copy

    seen = {}
    monkeypatch.setattr(pool_copy, "look_in_door", lambda user, key: seen.update(look=key) or [])
    monkeypatch.setattr(kb, "refresh", lambda rows, do, asleep=None: seen.update(asleep=asleep) or ["vault"])
    monkeypatch.setattr(pool_registry, "load", lambda: [])
    assert host_door.OPERATIONS["pools.look_with_key"].run(recovery_key=RK) == [] and seen["look"] == RK
    assert host_door.OPERATIONS["pools.keybox_refresh"].run() == ["vault"] and seen["asleep"] is pool_copy.asleep


def test_a_luks_pool_loses_its_tokens_with_its_box(monkeypatch):
    from backend.hardware.pal import pool_luks

    m = Machine()
    m.tokens["/dev/sdb"] = {"3": {"type": kb.TOKEN, "keyslots": [], "box": _box()}, "4": {"type": "other"}}
    monkeypatch.setattr(pool_luks, "devices", lambda row: ["/dev/sdb"])
    kb.remove({"name": "media", "fs_type": "btrfs", "luks": ["u"]}, m)
    assert list(m.tokens["/dev/sdb"]) == ["4"]
    assert kb.luks_read("/dev/sdb", m) == ""
    assert kb.is_current("junk", m) is False
