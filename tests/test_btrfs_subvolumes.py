"""Unit tests for Btrfs subvolumes & snapshot tree explorer."""

from __future__ import annotations

import pytest

from backend.hardware.pal import btrfs_subvolumes

SAMPLE_LIST = """ID 256 gen 343 parent 5 top level 5 parent_uuid -                                    received_uuid -                                    uuid 9722b209-0181-8146-992a-93568c6dd3de path @shares
ID 257 gen 390 parent 5 top level 5 parent_uuid -                                    received_uuid -                                    uuid dc667cd4-162a-4b4f-854f-1031c399ab77 path @snapshots
ID 265 gen 389 parent 5 top level 5 parent_uuid -                                    received_uuid -                                    uuid e3ace65f-436d-d148-ae22-a4ac6b59b358 path tour9share
ID 279 gen 51 parent 257 top level 257 parent_uuid e3ace65f-436d-d148-ae22-a4ac6b59b358 received_uuid -                                    uuid a33b0446-5dd8-7245-9ac2-62aa11b5f195 path @snapshots/tour9share@auto-20261124-1917
"""

SAMPLE_RO = """ID 279 gen 51 top level 257 path @snapshots/tour9share@auto-20261124-1917
"""

SAMPLE_QGROUPS = """qgroupid         rfer         excl
--------         ----         ----
0/256         4194304      4194304
0/279         8388608      1048576
"""


def test_parse_subvolumes_with_ro_and_qgroups():
    ro = btrfs_subvolumes.parse_readonly_ids(SAMPLE_RO)
    qg = btrfs_subvolumes.parse_qgroups(SAMPLE_QGROUPS)
    parsed = btrfs_subvolumes.parse_subvolumes(SAMPLE_LIST, readonly_ids=ro, qgroups=qg)

    assert parsed["total_count"] == 4
    assert parsed["subvolume_count"] == 3
    assert parsed["snapshot_count"] == 1
    assert parsed["readonly_count"] == 1
    assert parsed["quotas_enabled"] is True

    by_id = {s["id"]: s for s in parsed["subvolumes"]}
    assert by_id[256]["is_snapshot"] is False
    assert by_id[256]["read_only"] is False
    assert by_id[256]["referenced_bytes"] == 4194304
    assert by_id[279]["is_snapshot"] is True
    assert by_id[279]["read_only"] is True
    assert by_id[279]["exclusive_bytes"] == 1048576
    assert by_id[279]["parent_uuid"] == "e3ace65f-436d-d148-ae22-a4ac6b59b358"


def test_list_subvolumes_here_success_and_error():
    def fake_run(cmd: list[str]) -> tuple[int, str, str]:
        if "-R" in cmd:
            return 0, SAMPLE_LIST, ""
        if "-r" in cmd:
            return 0, SAMPLE_RO, ""
        return 1, "", "ERROR: quotas not enabled"

    res = btrfs_subvolumes.list_subvolumes_here("media", do=fake_run, resolver=lambda _pid: "/mnt/storage/media")
    assert res["pool_id"] == "media"
    assert res["mountpoint"] == "/mnt/storage/media"
    assert res["quotas_enabled"] is False
    assert res["snapshot_count"] == 1
    assert res["readonly_count"] == 1

    with pytest.raises(RuntimeError):
        btrfs_subvolumes.list_subvolumes_here(
            "media",
            do=lambda _cmd: (1, "", "permission denied"),
            resolver=lambda _pid: "/mnt/storage/media",
        )


def test_api_btrfs_subvolumes_ok_404_400_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        btrfs_subvolumes,
        "list_subvolumes",
        lambda pid: {
            "pool_id": pid,
            "mountpoint": "/mnt/storage/media",
            "total_count": 1,
            "subvolume_count": 1,
            "snapshot_count": 0,
            "readonly_count": 0,
            "quotas_enabled": False,
            "subvolumes": [
                {
                    "id": 256,
                    "gen": 12,
                    "parent_id": 5,
                    "top_level": 5,
                    "path": "@shares",
                    "uuid": "abc",
                    "parent_uuid": "",
                    "received_uuid": "",
                    "is_snapshot": False,
                    "read_only": False,
                    "referenced_bytes": None,
                    "exclusive_bytes": None,
                }
            ],
        },
    )
    r = client.get("/api/storage/pools/media/btrfs-subvolumes", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["pool_id"] == "media"
    assert body["total_count"] == 1
    assert body["subvolumes"][0]["path"] == "@shares"

    monkeypatch.setattr(
        btrfs_subvolumes, "list_subvolumes", lambda _pid: (_ for _ in ()).throw(LookupError("not found"))
    )
    assert client.get("/api/storage/pools/media/btrfs-subvolumes", headers=auth_headers).status_code == 404

    monkeypatch.setattr(
        btrfs_subvolumes, "list_subvolumes", lambda _pid: (_ for _ in ()).throw(ValueError("not btrfs"))
    )
    assert client.get("/api/storage/pools/media/btrfs-subvolumes", headers=auth_headers).status_code == 400

    monkeypatch.setattr(
        btrfs_subvolumes, "list_subvolumes", lambda _pid: (_ for _ in ()).throw(RuntimeError("secret detail"))
    )
    r500 = client.get("/api/storage/pools/media/btrfs-subvolumes", headers=auth_headers)
    assert r500.status_code == 500
    assert "secret detail" not in r500.text


def test_resolve_btrfs_mount_and_door_wrapper(monkeypatch: pytest.MonkeyPatch):
    from types import SimpleNamespace

    from backend.hardware.pal import generic_linux

    monkeypatch.setattr(
        generic_linux.GenericLinuxStorageAdapter,
        "resolve_pool",
        lambda _self, pid: SimpleNamespace(fs_type="btrfs", mountpoint=f"/mnt/storage/{pid}"),
    )
    assert btrfs_subvolumes._resolve_btrfs_mount("media") == "/mnt/storage/media"

    monkeypatch.setattr(
        generic_linux.GenericLinuxStorageAdapter,
        "resolve_pool",
        lambda _self, _pid: SimpleNamespace(fs_type="zfs", mountpoint="/mnt/storage/tank"),
    )
    with pytest.raises(ValueError):
        btrfs_subvolumes._resolve_btrfs_mount("tank")

    monkeypatch.setattr(
        generic_linux.GenericLinuxStorageAdapter,
        "resolve_pool",
        lambda _self, _pid: SimpleNamespace(fs_type="btrfs", mountpoint=""),
    )
    with pytest.raises(ValueError):
        btrfs_subvolumes._resolve_btrfs_mount("media")

    called = {}
    monkeypatch.setattr(
        btrfs_subvolumes.door,
        "via",
        lambda op, _fn, **kw: called.setdefault("res", (op, kw)),
    )
    assert btrfs_subvolumes.list_subvolumes("media") == ("storage.btrfs_subvolumes", {"pool_id": "media"})
