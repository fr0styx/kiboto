"""Tests for ZFS ARC/L2ARC telemetry and live + persistent zfs_arc_max tuning."""

import pytest

SAMPLE_ARCSTATS = """8 1 0x01 100 100 100 100
name                            type data
hits                            4    95000
misses                          4    5000
size                            4    2147483648
c                               4    4294967296
c_min                           4    134217728
c_max                           4    8589934592
l2_hits                         4    4000
l2_misses                       4    1000
l2_size                         4    1073741824
"""

SAMPLE_MEMINFO = """MemTotal:       16777216 kB
MemFree:         8388608 kB
"""


def test_zfs_arc_read_set_and_validation(tmp_path):
    from backend.hardware.pal import zfs_arc

    arc = tmp_path / "arcstats"
    mem = tmp_path / "meminfo"
    param = tmp_path / "zfs_arc_max"
    conf = tmp_path / "modprobe.d" / "kiboto-zfs-arc.conf"

    mem.write_text(SAMPLE_MEMINFO, encoding="utf-8")
    # Missing arcstats -> available=False
    missing = zfs_arc.read_arc_stats(str(arc), str(param), str(conf), str(mem))
    assert missing["available"] is False
    assert missing["total_ram_bytes"] == 16777216 * 1024
    with pytest.raises(ValueError, match="not loaded"):
        zfs_arc.set_arc_max_here(0, str(arc), str(param), str(conf), str(mem))

    # Populate arcstats + param
    arc.write_text(SAMPLE_ARCSTATS, encoding="utf-8")
    param.write_text("0\n", encoding="utf-8")

    st = zfs_arc.read_arc_stats(str(arc), str(param), str(conf), str(mem))
    assert st["available"] is True
    assert st["hit_rate_pct"] == 95.0
    assert st["size_bytes"] == 2147483648
    assert st["l2_present"] is True
    assert st["l2_hit_rate_pct"] == 80.0
    assert st["configured_max_bytes"] == 0

    # Validation bounds
    with pytest.raises(ValueError, match="at least 512 MiB"):
        zfs_arc.set_arc_max_here(128 * 1024 * 1024, str(arc), str(param), str(conf), str(mem))
    with pytest.raises(ValueError, match="75%"):
        zfs_arc.set_arc_max_here(15 * 1024 * 1024 * 1024, str(arc), str(param), str(conf), str(mem))
    with pytest.raises(ValueError, match="positive byte size"):
        zfs_arc.set_arc_max_here(-1, str(arc), str(param), str(conf), str(mem))

    # Set valid 4 GiB cap -> updates param + writes modprobe conf
    cap = 4 * 1024 * 1024 * 1024
    updated = zfs_arc.set_arc_max_here(cap, str(arc), str(param), str(conf), str(mem))
    assert updated["configured_max_bytes"] == cap
    assert param.read_text(encoding="utf-8").strip() == str(cap)
    assert f"options zfs zfs_arc_max={cap}" in conf.read_text(encoding="utf-8")

    # Reset to 0 (automatic) -> removes modprobe conf and writes 0
    reset = zfs_arc.set_arc_max_here(0, str(arc), str(param), str(conf), str(mem))
    assert reset["configured_max_bytes"] == 0
    assert param.read_text(encoding="utf-8").strip() == "0"
    assert not conf.exists()

    # Fallback read from conf when param file unreadable
    conf.parent.mkdir(parents=True, exist_ok=True)
    conf.write_text(f"options zfs zfs_arc_max={cap}\n", encoding="utf-8")
    assert zfs_arc._read_configured_max(str(tmp_path / "missing_param"), str(conf)) == cap


def test_zfs_arc_host_door_and_api_routes(client, auth_headers, monkeypatch):
    from backend.hardware.pal import zfs_arc
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType
    from backend.services import host_door

    assert "storage.set_zfs_arc_max" in host_door.OPERATIONS
    monkeypatch.setattr(
        zfs_arc, "set_arc_max_here", lambda max_bytes: {"available": True, "configured_max_bytes": max_bytes}
    )
    assert (
        host_door.OPERATIONS["storage.set_zfs_arc_max"].run(max_bytes=2147483648)["configured_max_bytes"] == 2147483648
    )

    class FakeAdapter:
        def __init__(self, observer=False):
            self._obs = observer

        def get_platform_type(self):
            return PlatformType.UNRAID if self._obs else PlatformType.GENERIC_LINUX

        def get_capabilities(self):
            return PlatformCapabilities(
                platform=self.get_platform_type(),
                is_observer_mode=self._obs,
                can_create_pools=not self._obs,
            )

    monkeypatch.setattr(
        zfs_arc, "read_arc_stats", lambda: {"available": True, "hit_rate_pct": 97.5, "configured_max_bytes": 0}
    )
    monkeypatch.setattr(zfs_arc, "set_arc_max", lambda mb: {"available": True, "configured_max_bytes": mb})

    # Managed host: editable=True, PUT succeeds
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=False))
    r_get = client.get("/api/storage/zfs/arc", headers=auth_headers)
    assert r_get.status_code == 200 and r_get.json()["editable"] is True and r_get.json()["hit_rate_pct"] == 97.5

    r_put = client.put("/api/storage/zfs/arc", json={"max_bytes": 2147483648}, headers=auth_headers)
    assert (
        r_put.status_code == 200
        and r_put.json()["configured_max_bytes"] == 2147483648
        and r_put.json()["editable"] is True
    )

    # Error mappings: ValueError -> 400, RuntimeError -> 500
    monkeypatch.setattr(zfs_arc, "set_arc_max", lambda mb: (_ for _ in ()).throw(ValueError("too small")))
    assert client.put("/api/storage/zfs/arc", json={"max_bytes": 100}, headers=auth_headers).status_code == 400
    monkeypatch.setattr(zfs_arc, "set_arc_max", lambda mb: (_ for _ in ()).throw(RuntimeError("io error")))
    assert client.put("/api/storage/zfs/arc", json={"max_bytes": 2147483648}, headers=auth_headers).status_code == 500

    # Observer host: GET works with editable=False, PUT refused with 403
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=True))
    r_obs = client.get("/api/storage/zfs/arc", headers=auth_headers)
    assert r_obs.status_code == 200 and r_obs.json()["editable"] is False
    assert client.put("/api/storage/zfs/arc", json={"max_bytes": 0}, headers=auth_headers).status_code == 403
