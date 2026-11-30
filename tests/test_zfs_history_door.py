"""Kiboto OS: a pool's ZFS history is read by the root service (storage.zfs_history)."""

import pytest

from backend import door
from backend.hardware.pal import zfs_history
from backend.services import host_door


def test_it_goes_through_the_door(monkeypatch):
    seen = []
    monkeypatch.setattr(door, "via", lambda op, here, **kw: seen.append((op, kw)) or {"pool_id": kw["pool_id"]})
    assert zfs_history.get_history("tank", limit=20) == {"pool_id": "tank"}
    assert seen == [("storage.zfs_history", {"pool_id": "tank", "limit": 20})]


def test_the_door_checks_the_pool_name(monkeypatch):
    got = []
    monkeypatch.setattr(zfs_history, "get_history_here", lambda pool_id, limit: got.append((pool_id, limit)) or {})
    host_door.OPERATIONS["storage.zfs_history"].run(pool_id="tank", limit=30)
    assert got == [("tank", 30)]
    with pytest.raises(ValueError):
        host_door.OPERATIONS["storage.zfs_history"].run(pool_id="../x", limit=5)


def test_a_missing_pool_is_still_a_lookup_error(monkeypatch):
    def refuse(op, here, **kw):
        raise door.DoorError("cannot open 'nope': no such pool", kind="lookup")

    monkeypatch.setattr(door, "via", refuse)
    with pytest.raises(LookupError):
        zfs_history.get_history("nope")
