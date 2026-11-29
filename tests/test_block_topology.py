"""Unit tests for Linux block device & partition table topology explorer."""

from __future__ import annotations

import json

import pytest

from backend.hardware import block_topology

SAMPLE_LSBLK = json.dumps(
    {
        "blockdevices": [
            {
                "name": "loop0",
                "type": "loop",
                "size": 1048576,
                "fstype": "squashfs",
                "label": None,
                "uuid": None,
                "mountpoint": None,
                "model": None,
                "serial": None,
                "tran": None,
                "rota": False,
                "pkname": None,
            },
            {
                "name": "vda",
                "type": "disk",
                "size": 25769803776,
                "fstype": None,
                "label": None,
                "uuid": None,
                "model": "VirtIO Disk",
                "serial": "DISKOS",
                "tran": "virtio",
                "rota": False,
                "pkname": None,
                "children": [
                    {
                        "name": "vda1",
                        "type": "part",
                        "size": 25635569152,
                        "fstype": "ext4",
                        "label": "root",
                        "uuid": "af01cf6d-3c1a-46f8-9d6f-70e2338496fd",
                        "mountpoint": "/",
                        "model": None,
                        "serial": None,
                        "tran": "virtio",
                        "rota": False,
                        "pkname": "vda",
                    }
                ],
            },
        ]
    }
)


def test_parse_lsblk_json_filters_virtual_and_counts():
    parsed = block_topology.parse_lsblk_json(SAMPLE_LSBLK, include_virtual=False)
    assert parsed["disk_count"] == 1
    assert parsed["partition_count"] == 1
    assert len(parsed["devices"]) == 1
    disk = parsed["devices"][0]
    assert disk["name"] == "vda"
    assert disk["rotational"] is False
    assert disk["children"][0]["fstype"] == "ext4"
    assert disk["children"][0]["mountpoint"] == "/"

    with_virt = block_topology.parse_lsblk_json(SAMPLE_LSBLK, include_virtual=True)
    assert len(with_virt["devices"]) == 2


def test_parse_lsblk_json_invalid():
    assert block_topology.parse_lsblk_json("")["devices"] == []
    assert block_topology.parse_lsblk_json("{broken")["devices"] == []


def test_get_topology_here_ok_and_error():
    res = block_topology.get_topology_here(do=lambda _cmd: (0, SAMPLE_LSBLK, ""))
    assert res["available"] is True
    assert res["disk_count"] == 1
    assert res["partition_count"] == 1

    with pytest.raises(RuntimeError):
        block_topology.get_topology_here(do=lambda _cmd: (1, "", "lsblk error"))


def test_api_disks_topology_ok_and_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        block_topology,
        "get_topology",
        lambda include_virtual=False: {
            "available": True,
            "disk_count": 1,
            "partition_count": 1,
            "devices": [{"name": "sda", "type": "disk", "size_bytes": 1000, "children": []}],
        },
    )
    r = client.get("/api/storage/disks/topology", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["available"] is True
    assert body["disk_count"] == 1

    monkeypatch.setattr(
        block_topology,
        "get_topology",
        lambda include_virtual=False: (_ for _ in ()).throw(RuntimeError("udev err")),
    )
    r500 = client.get("/api/storage/disks/topology", headers=auth_headers)
    assert r500.status_code == 500
    assert "udev err" not in r500.text


def test_block_topology_edge_cases_and_wrapper(monkeypatch: pytest.MonkeyPatch):
    assert block_topology._clean_int(True) == 0
    assert block_topology._clean_int("bad") == 0
    assert block_topology.parse_lsblk_json(json.dumps({"blockdevices": "not-a-list"}))["devices"] == []
    assert block_topology.parse_lsblk_json(json.dumps({"blockdevices": ["not-a-dict"]}))["devices"] == []

    monkeypatch.setattr(block_topology.shutil, "which", lambda _n: None)
    assert block_topology.get_topology_here()["available"] is False

    called = {}
    monkeypatch.setattr(
        block_topology.door,
        "via",
        lambda op, _fn, **kw: called.setdefault("res", (op, kw)),
    )
    assert block_topology.get_topology(include_virtual=True) == ("storage.block_topology", {"include_virtual": True})
