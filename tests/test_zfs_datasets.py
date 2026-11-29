"""Tests for OpenZFS dataset space breakdown and per-dataset quota management."""

from types import SimpleNamespace

import pytest

from backend.api import storage as storage_api
from backend.hardware.pal import zfs_datasets
from backend.services import host_door

SAMPLE_LIST = (
    "tank\t10737418240\t96636764160\t209715200\t52428800\t1.42x\t0\tzstd\t/mnt/storage/tank\n"
    "tank/photos\t8589934592\t96636764160\t6442450944\t2147483648\t1.05\t21474836480\tzstd\t/mnt/storage/tank/photos\n"
    "tank/backups\t1885339648\t96636764160\t1073741824\t811597824\t2.10\tnone\tlz4\t-\n"
)


def test_parse_datasets_extracts_space_ratio_and_quota():
    rows = zfs_datasets.parse_datasets(SAMPLE_LIST + "\nmalformed\notherpool/x\t1\t2\t3\t4\t1.0\t0\toff\t-\n", "tank")
    assert len(rows) == 3
    root, photos, backups = rows
    assert root["is_root"] is True
    assert root["short_name"] == "tank"
    assert root["compress_ratio"] == 1.42
    assert root["quota_bytes"] == 0
    assert photos["short_name"] == "photos"
    assert photos["data_bytes"] == 6442450944
    assert photos["snapshot_bytes"] == 2147483648
    assert photos["quota_bytes"] == 21474836480
    assert backups["mountpoint"] == ""
    assert backups["quota_bytes"] == 0


def test_parse_helpers_handle_invalid_strings():
    assert zfs_datasets._parse_int("-") == 0
    assert zfs_datasets._parse_int("none") == 0
    assert zfs_datasets._parse_int("notanumber") == 0
    assert zfs_datasets._parse_ratio("-") == 1.0
    assert zfs_datasets._parse_ratio("bad") == 1.0


def test_validate_dataset_accepts_pool_and_children_and_rejects_bad():
    assert zfs_datasets.validate_dataset("tank", "tank") == "tank"
    assert zfs_datasets.validate_dataset("tank", "tank/photos/2026") == "tank/photos/2026"
    for bad in ("", "-tank", "tank/", "tank//a", "tank/../etc", "other/photos", "tank/a b"):
        with pytest.raises(ValueError):
            zfs_datasets.validate_dataset("tank", bad)


def test_list_datasets_here_and_errors():
    def do_ok(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return (0, "off\n", "")
        return (0, SAMPLE_LIST, "")

    res = zfs_datasets.list_datasets_here("tank", do=do_ok)
    assert res["pool_id"] == "tank"
    assert res["read_only"] is False
    assert res["dataset_count"] == 3
    assert res["total_used_bytes"] == 10737418240
    assert res["total_data_bytes"] == 209715200 + 6442450944 + 1073741824
    assert res["total_snapshot_bytes"] == 52428800 + 2147483648 + 811597824

    with pytest.raises(LookupError):
        zfs_datasets.list_datasets_here("tank", do=lambda cmd: (1, "", "no such pool"))

    def do_list_fail(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return (0, "off\n", "")
        return (1, "", "zfs list error")

    with pytest.raises(RuntimeError):
        zfs_datasets.list_datasets_here("tank", do=do_list_fail)


def test_set_quota_here_sets_clears_and_validates():
    calls = []

    def do_ok(cmd):
        calls.append(cmd)
        if cmd[:2] == ["zpool", "get"]:
            return (0, "off\n", "")
        if cmd[:2] == ["zfs", "list"]:
            return (0, SAMPLE_LIST, "")
        return (0, "", "")

    res = zfs_datasets.set_quota_here("tank", "tank/photos", 5 * 1024**3, do=do_ok)
    assert res["dataset_count"] == 3
    assert ["zfs", "set", f"quota={5 * 1024**3}", "tank/photos"] in calls

    calls.clear()
    zfs_datasets.set_quota_here("tank", "tank/photos", 0, do=do_ok)
    assert ["zfs", "set", "quota=none", "tank/photos"] in calls

    with pytest.raises(ValueError, match="100 MiB"):
        zfs_datasets.set_quota_here("tank", "tank/photos", 1024, do=do_ok)
    with pytest.raises(ValueError, match="integer"):
        zfs_datasets.set_quota_here("tank", "tank/photos", True, do=do_ok)  # type: ignore[arg-type]
    with pytest.raises(LookupError, match="not found"):
        zfs_datasets.set_quota_here("tank", "tank/missing", 0, do=do_ok)

    def do_ro(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return (0, "on\n", "")
        return (0, SAMPLE_LIST, "")

    with pytest.raises(ValueError, match="Allow changes"):
        zfs_datasets.set_quota_here("tank", "tank/photos", 0, do=do_ro)

    def do_fail(cmd):
        if cmd[:2] == ["zpool", "get"]:
            return (0, "off\n", "")
        if cmd[:2] == ["zfs", "list"]:
            return (0, SAMPLE_LIST, "")
        return (1, "", "quota less than current usage")

    with pytest.raises(RuntimeError, match="quota less than"):
        zfs_datasets.set_quota_here("tank", "tank/photos", 200 * 1024 * 1024, do=do_fail)


def test_door_wrappers_and_host_door_registration(monkeypatch):
    assert "storage.zfs_dataset_quota" in host_door.OPERATIONS
    monkeypatch.setattr(zfs_datasets, "list_datasets_here", lambda p: {"pool_id": p, "datasets": []})
    assert zfs_datasets.list_datasets("tank") == {"pool_id": "tank", "datasets": []}

    seen = {}
    monkeypatch.setattr(
        zfs_datasets.door,
        "via",
        lambda op, fn, **kw: seen.update({"op": op, "fn": fn, **kw}) or {"ok": True},
    )
    assert zfs_datasets.set_quota("tank", "tank/photos", 0) == {"ok": True}
    assert seen["op"] == "storage.zfs_dataset_quota"
    assert seen["dataset"] == "tank/photos"
    assert seen["quota_bytes"] == 0

    called = {}
    monkeypatch.setattr(zfs_datasets, "set_quota_here", lambda **kw: called.update(kw) or {"pool_id": "tank"})
    res = host_door.OPERATIONS["storage.zfs_dataset_quota"].run(pool_id="tank", dataset="tank/photos", quota_bytes=0)
    assert res == {"pool_id": "tank"}
    assert called["dataset"] == "tank/photos"


def test_storage_api_zfs_datasets_endpoints(client, auth_headers, monkeypatch):
    fake_adapter = SimpleNamespace(
        get_capabilities=lambda: SimpleNamespace(is_observer_mode=False, can_create_pools=True),
        get_platform_type=lambda: SimpleNamespace(value="generic"),
    )
    monkeypatch.setattr(storage_api, "get_storage_platform", lambda: fake_adapter)

    sample = {
        "pool_id": "tank",
        "read_only": False,
        "dataset_count": 2,
        "total_used_bytes": 1000,
        "total_avail_bytes": 9000,
        "total_data_bytes": 700,
        "total_snapshot_bytes": 300,
        "datasets": [{"name": "tank", "short_name": "tank", "is_root": True, "quota_bytes": 0}],
    }
    monkeypatch.setattr(zfs_datasets, "list_datasets", lambda p: dict(sample))
    r = client.get("/api/storage/pools/tank/datasets", headers=auth_headers)
    assert r.status_code == 200
    assert r.json()["editable"] is True
    assert r.json()["dataset_count"] == 2

    monkeypatch.setattr(zfs_datasets, "list_datasets", lambda p: (_ for _ in ()).throw(LookupError("missing")))
    assert client.get("/api/storage/pools/tank/datasets", headers=auth_headers).status_code == 404

    monkeypatch.setattr(zfs_datasets, "list_datasets", lambda p: (_ for _ in ()).throw(ValueError("bad")))
    assert client.get("/api/storage/pools/tank/datasets", headers=auth_headers).status_code == 400

    monkeypatch.setattr(zfs_datasets, "list_datasets", lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    r500 = client.get("/api/storage/pools/tank/datasets", headers=auth_headers)
    assert r500.status_code == 500
    assert "boom" not in r500.text

    monkeypatch.setattr(zfs_datasets, "set_quota", lambda p, dataset, quota_bytes: dict(sample))
    r_put = client.put(
        "/api/storage/pools/tank/datasets/quota",
        json={"dataset": "tank/photos", "quota_bytes": 1024**3},
        headers=auth_headers,
    )
    assert r_put.status_code == 200
    assert r_put.json()["editable"] is True

    monkeypatch.setattr(zfs_datasets, "set_quota", lambda *a, **kw: (_ for _ in ()).throw(LookupError("nope")))
    assert (
        client.put(
            "/api/storage/pools/tank/datasets/quota",
            json={"dataset": "tank/nope", "quota_bytes": 0},
            headers=auth_headers,
        ).status_code
        == 404
    )

    monkeypatch.setattr(zfs_datasets, "set_quota", lambda *a, **kw: (_ for _ in ()).throw(ValueError("bad")))
    assert (
        client.put(
            "/api/storage/pools/tank/datasets/quota",
            json={"dataset": "tank/photos", "quota_bytes": 1},
            headers=auth_headers,
        ).status_code
        == 400
    )

    monkeypatch.setattr(zfs_datasets, "set_quota", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("busy")))
    assert (
        client.put(
            "/api/storage/pools/tank/datasets/quota",
            json={"dataset": "tank/photos", "quota_bytes": 0},
            headers=auth_headers,
        ).status_code
        == 409
    )
