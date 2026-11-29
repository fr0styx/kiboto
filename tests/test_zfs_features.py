"""Unit tests for OpenZFS pool feature flags & core properties inspector."""

from __future__ import annotations

import pytest

from backend.hardware.pal import zfs_features

SAMPLE_ZPOOL_GET = """size\t7.50G
capacity\t1%
health\tONLINE
guid\t16563031430006869722
version\t-
failmode\twait
autoexpand\toff
autoreplace\toff
readonly\toff
ashift\t12
dedupratio\t1.00x
fragmentation\t8%
autotrim\toff
compatibility\toff
bcloneused\t0
bclonesaved\t0
bcloneratio\t1.00x
feature@async_destroy\tenabled
feature@lz4_compress\tactive
feature@zstd_compress\tdisabled
feature@embedded_data\tactive
feature@bookmarks\tenabled
feature@block_cloning\tdisabled
"""


def test_parse_pool_features_sorts_and_counts():
    parsed = zfs_features.parse_pool_features(SAMPLE_ZPOOL_GET)
    assert parsed["active_count"] == 2
    assert parsed["enabled_count"] == 2
    assert parsed["disabled_count"] == 2
    assert parsed["total_features"] == 6
    assert parsed["upgradable"] is True
    assert parsed["properties"]["ashift"] == "12"
    assert parsed["properties"]["compatibility"] == "off"
    assert parsed["properties"]["fragmentation"] == "8%"
    assert [f["name"] for f in parsed["features"]] == [
        "embedded_data",
        "lz4_compress",
        "async_destroy",
        "bookmarks",
        "block_cloning",
        "zstd_compress",
    ]


def test_parse_pool_features_handles_whitespace_and_empty():
    parsed = zfs_features.parse_pool_features("ashift 12\n\nmalformed\nfeature@lz4_compress active\n")
    assert parsed["properties"]["ashift"] == "12"
    assert parsed["active_count"] == 1
    assert parsed["upgradable"] is False


def test_get_features_here_success_and_errors():
    def ok_run(cmd: list[str]) -> tuple[int, str, str]:
        assert cmd == ["zpool", "get", "-H", "-o", "property,value", "all", "tank"]
        return 0, SAMPLE_ZPOOL_GET, ""

    res = zfs_features.get_features_here("tank", do=ok_run)
    assert res["pool_id"] == "tank"
    assert res["total_features"] == 6

    with pytest.raises(LookupError):
        zfs_features.get_features_here("missing", do=lambda _c: (1, "", "cannot open 'missing': no such pool"))

    with pytest.raises(RuntimeError):
        zfs_features.get_features_here("tank", do=lambda _c: (1, "", "permission denied"))

    with pytest.raises(ValueError):
        zfs_features.get_features_here("../bad", do=ok_run)


def test_api_zfs_features_ok_404_500(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        zfs_features,
        "get_features",
        lambda pid: {
            "pool_id": pid,
            "properties": {"ashift": "12", "compatibility": "off"},
            "active_count": 1,
            "enabled_count": 1,
            "disabled_count": 0,
            "total_features": 2,
            "upgradable": False,
            "features": [
                {"name": "lz4_compress", "state": "active"},
                {"name": "bookmarks", "state": "enabled"},
            ],
        },
    )
    r = client.get("/api/storage/pools/tank/zfs-features", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["pool_id"] == "tank"
    assert body["properties"]["ashift"] == "12"
    assert body["total_features"] == 2
    assert body["upgradable"] is False

    monkeypatch.setattr(zfs_features, "get_features", lambda _pid: (_ for _ in ()).throw(LookupError("no such pool")))
    assert client.get("/api/storage/pools/tank/zfs-features", headers=auth_headers).status_code == 404

    monkeypatch.setattr(zfs_features, "get_features", lambda _pid: (_ for _ in ()).throw(ValueError("bad pool")))
    assert client.get("/api/storage/pools/tank/zfs-features", headers=auth_headers).status_code == 400

    monkeypatch.setattr(zfs_features, "get_features", lambda _pid: (_ for _ in ()).throw(RuntimeError("zpool boom")))
    r500 = client.get("/api/storage/pools/tank/zfs-features", headers=auth_headers)
    assert r500.status_code == 500
    assert "zpool boom" not in r500.text
