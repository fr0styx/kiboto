"""Tests for OpenZFS pool-wide snapshot explorer, holds, and space reclaim."""

from types import SimpleNamespace

import pytest

from backend.api import storage as storage_api
from backend.hardware.pal import zfs_snapshots
from backend.services import host_door

SAMPLE_SNAPS = (
    "tank/photos@auto-1\t52428800\t1073741824\t1795500000\t0\n"
    "tank/photos@keep-me\t10485760\t1073741824\t1795600000\t1\n"
    "other/x@s1\t100\t200\t1795700000\t0\n"
)


@pytest.fixture(autouse=True)
def no_time_lock(monkeypatch):
    """No snapshot here has a time lock (mkt-h): the lock list is read from this machine's pools."""
    monkeypatch.setattr(zfs_snapshots, "lock_ends", lambda pool_id, snapshot: 0)


def test_validate_and_parse_snapshots():
    assert zfs_snapshots.validate_snapshot("tank", "tank/photos@auto-1") == "tank/photos@auto-1"
    for bad in ("", "tank/photos", "-tank@a", "other/x@s1", "tank/../a@b", "tank/a@bad name"):
        with pytest.raises(ValueError):
            zfs_snapshots.validate_snapshot("tank", bad)

    rows = zfs_snapshots.parse_snapshots(SAMPLE_SNAPS + "badline\nnoat\t1\t2\t3\t4\n", "tank")
    assert len(rows) == 2
    assert rows[0]["name"] == "tank/photos@keep-me" and rows[0]["held"] is True
    assert rows[1]["name"] == "tank/photos@auto-1" and rows[1]["used_bytes"] == 52428800


def test_list_hold_and_destroy_here():
    calls = []

    def do_ok(cmd):
        calls.append(cmd)
        if cmd[:2] == ["zpool", "get"]:
            return (0, "off\n", "")
        if cmd[:2] == ["zfs", "list"]:
            return (0, SAMPLE_SNAPS, "")
        return (0, "", "")

    res = zfs_snapshots.list_snapshots_here("tank", do=do_ok)
    assert res["snapshot_count"] == 2 and res["held_count"] == 1
    assert res["total_used_bytes"] == 52428800 + 10485760

    zfs_snapshots.set_hold_here("tank", "tank/photos@auto-1", True, do=do_ok)
    assert ["zfs", "hold", "kiboto-keep", "tank/photos@auto-1"] in calls
    zfs_snapshots.set_hold_here("tank", "tank/photos@keep-me", False, do=do_ok)
    assert ["zfs", "release", "kiboto-keep", "tank/photos@keep-me"] in calls
    zfs_snapshots.destroy_snapshot_here("tank", "tank/photos@auto-1", do=do_ok)
    assert ["zfs", "destroy", "tank/photos@auto-1"] in calls

    with pytest.raises(ValueError, match="Release the hold"):
        zfs_snapshots.destroy_snapshot_here("tank", "tank/photos@keep-me", do=do_ok)
    with pytest.raises(LookupError):
        zfs_snapshots.destroy_snapshot_here("tank", "tank/photos@missing", do=do_ok)
    with pytest.raises(LookupError):
        zfs_snapshots.set_hold_here("tank", "tank/photos@missing", True, do=do_ok)
    with pytest.raises(LookupError):
        zfs_snapshots.list_snapshots_here("tank", do=lambda cmd: (1, "", "no such pool"))

    def do_ro(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return (0, "on\n", "")
        return (0, SAMPLE_SNAPS, "")

    with pytest.raises(ValueError, match="Allow changes"):
        zfs_snapshots.set_hold_here("tank", "tank/photos@auto-1", True, do=do_ro)
    with pytest.raises(ValueError, match="Allow changes"):
        zfs_snapshots.destroy_snapshot_here("tank", "tank/photos@auto-1", do=do_ro)


def test_wrappers_and_host_door(monkeypatch):
    assert "storage.zfs_snapshot_hold" in host_door.OPERATIONS
    assert "storage.zfs_snapshot_destroy" in host_door.OPERATIONS
    monkeypatch.setattr(zfs_snapshots.door, "via", lambda op, fn, **kw: {"op": op, **kw})
    assert zfs_snapshots.set_hold("tank", "tank/photos@auto-1", True)["op"] == "storage.zfs_snapshot_hold"
    assert zfs_snapshots.destroy_snapshot("tank", "tank/photos@auto-1")["op"] == "storage.zfs_snapshot_destroy"

    monkeypatch.setattr(zfs_snapshots, "set_hold_here", lambda **kw: {"ok": True, **kw})
    assert (
        host_door.OPERATIONS["storage.zfs_snapshot_hold"].run(pool_id="tank", snapshot="tank/photos@auto-1", hold=True)[
            "hold"
        ]
        is True
    )
    monkeypatch.setattr(zfs_snapshots, "destroy_snapshot_here", lambda **kw: {"ok": True, **kw})
    assert (
        host_door.OPERATIONS["storage.zfs_snapshot_destroy"].run(pool_id="tank", snapshot="tank/photos@auto-1")["ok"]
        is True
    )


def test_zfs_snapshots_api(client, auth_headers, monkeypatch):
    fake = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False, can_create_pools=True),
        get_platform_type=lambda: SimpleNamespace(value="generic"),
    )
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: fake)
    sample = {
        "pool_id": "tank",
        "read_only": False,
        "snapshot_count": 1,
        "held_count": 0,
        "total_used_bytes": 100,
        "snapshots": [],
    }

    monkeypatch.setattr(zfs_snapshots, "list_snapshots", lambda p, limit=200: dict(sample))
    r = client.get("/api/storage/pools/tank/zfs-snapshots", headers=auth_headers)
    assert r.status_code == 200 and r.json()["editable"] is True

    monkeypatch.setattr(
        zfs_snapshots, "list_snapshots", lambda p, limit=200: (_ for _ in ()).throw(LookupError("missing"))
    )
    assert client.get("/api/storage/pools/tank/zfs-snapshots", headers=auth_headers).status_code == 404
    monkeypatch.setattr(
        zfs_snapshots, "list_snapshots", lambda p, limit=200: (_ for _ in ()).throw(RuntimeError("secret"))
    )
    r500 = client.get("/api/storage/pools/tank/zfs-snapshots", headers=auth_headers)
    assert r500.status_code == 500 and "secret" not in r500.text

    monkeypatch.setattr(zfs_snapshots, "set_hold", lambda p, snapshot, hold: dict(sample))
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/hold",
            json={"snapshot": "tank/photos@s1", "hold": True},
            headers=auth_headers,
        ).status_code
        == 200
    )
    monkeypatch.setattr(zfs_snapshots, "set_hold", lambda *a, **k: (_ for _ in ()).throw(ValueError("bad")))
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/hold",
            json={"snapshot": "tank/photos@s1", "hold": True},
            headers=auth_headers,
        ).status_code
        == 400
    )
    monkeypatch.setattr(zfs_snapshots, "set_hold", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret")))
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/hold",
            json={"snapshot": "tank/photos@s1", "hold": True},
            headers=auth_headers,
        ).status_code
        == 409
    )

    monkeypatch.setattr(zfs_snapshots, "destroy_snapshot", lambda p, snapshot: dict(sample))
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/delete", json={"snapshot": "tank/photos@s1"}, headers=auth_headers
        ).status_code
        == 200
    )
    monkeypatch.setattr(
        zfs_snapshots, "destroy_snapshot", lambda *a, **k: (_ for _ in ()).throw(LookupError("missing"))
    )
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/delete", json={"snapshot": "tank/photos@s1"}, headers=auth_headers
        ).status_code
        == 404
    )
    monkeypatch.setattr(
        zfs_snapshots, "destroy_snapshot", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret"))
    )
    assert (
        client.post(
            "/api/storage/pools/tank/zfs-snapshots/delete", json={"snapshot": "tank/photos@s1"}, headers=auth_headers
        ).status_code
        == 409
    )
