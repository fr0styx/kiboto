"""Tests for Btrfs pool maintenance (space allocation breakdown, device stats, filtered balance & cancel)."""

import pytest

SAMPLE_USAGE = """Overall:
    Device size:                 17179869184
    Device allocated:            15500000000
    Device unallocated:           1679869184
    Device missing:                        0
    Used:                         5000000000
    Free (estimated):             6000000000    (min: 6000000000)
    Data ratio:                         2.00
    Metadata ratio:                     2.00

Data,RAID1: Size:7500000000, Used:2450000000 (32.67%)
Metadata,RAID1: Size:268435456, Used:50000000 (18.63%)
System,RAID1: Size:33554432, Used:16384 (0.05%)
"""

SAMPLE_DEV_STATS = """[/dev/vdd].write_io_errs    0
[/dev/vdd].read_io_errs     2
[/dev/vdd].flush_io_errs    0
[/dev/vdd].corruption_errs  1
[/dev/vdd].generation_errs  0
[/dev/vdc].write_io_errs    0
[/dev/vdc].read_io_errs     0
[/dev/vdc].flush_io_errs    0
[/dev/vdc].corruption_errs  0
[/dev/vdc].generation_errs  0
"""


def test_btrfs_parsers_and_operations():
    from backend.hardware.pal import btrfs_maintenance as bm

    usage = bm.parse_usage(SAMPLE_USAGE)
    assert usage["device_size_bytes"] == 17179869184
    assert usage["unallocated_pct"] == 9.8
    assert usage["balance_recommended"] is True
    assert len(usage["chunks"]) == 3 and usage["chunks"][0]["kind"] == "Data"

    devs, total_err = bm.parse_device_stats(SAMPLE_DEV_STATS)
    assert len(devs) == 2 and total_err == 3 and devs[0]["read_io_errs"] == 2

    assert bm.parse_balance_status(
        "Balance on '/mnt/storage/media' is running\n10 out of about 20 chunks balanced, 50% left"
    ) == {
        "running": True,
        "paused": False,
        "percent": 50.0,
    }
    assert bm.parse_balance_status("No balance found on '/mnt/storage/media'") == {
        "running": False,
        "paused": False,
        "percent": None,
    }

    bal_state = {"txt": "No balance found"}
    ran: list[list[str]] = []

    def fake_run(cmd):
        ran.append(cmd)
        if cmd[:3] == ["btrfs", "filesystem", "usage"]:
            return (0, SAMPLE_USAGE, "")
        if cmd[:3] == ["btrfs", "device", "stats"]:
            return (0, SAMPLE_DEV_STATS, "")
        if cmd[:3] == ["btrfs", "balance", "status"]:
            return (0, bal_state["txt"], "")
        if cmd[:3] == ["btrfs", "balance", "start"]:
            bal_state["txt"] = "Balance on '/mnt/storage/media' is running\n20% left"
            return (0, "", "")
        if cmd[:3] == ["btrfs", "balance", "cancel"]:
            bal_state["txt"] = "No balance found"
            return (0, "", "")
        return (1, "", "unexpected")

    def resolver(pid):
        return ("/mnt/storage/media", False)

    st = bm.status_here("media", do=fake_run, resolver=resolver)
    assert st["total_errors"] == 3 and st["balance_recommended"] is True

    started = bm.start_balance_here("media", dusage=50, musage=40, full=False, do=fake_run, resolver=resolver)
    assert started["status"] == "started" and started["balance"]["running"] is True
    assert ["btrfs", "balance", "start", "--bg", "-dusage=50", "-musage=40", "/mnt/storage/media"] in ran

    # Already running refuses duplicate start
    with pytest.raises(ValueError, match="already running"):
        bm.start_balance_here("media", do=fake_run, resolver=resolver)

    cancelled = bm.cancel_balance_here("media", do=fake_run, resolver=resolver)
    assert cancelled["status"] == "cancelled" and cancelled["balance"]["running"] is False

    # Full balance & bounds validation & read-only refusal
    bm.start_balance_here("media", full=True, do=fake_run, resolver=resolver)
    assert ["btrfs", "balance", "start", "--bg", "--full-balance", "/mnt/storage/media"] in ran
    with pytest.raises(ValueError, match="between 0 and 100"):
        bm.start_balance_here("media", dusage=120, do=fake_run, resolver=resolver)
    with pytest.raises(ValueError, match="Allow changes"):
        bm.start_balance_here("media", do=fake_run, resolver=lambda pid: ("/mnt/storage/media", True))
    with pytest.raises(ValueError, match="Allow changes"):
        bm.cancel_balance_here("media", do=fake_run, resolver=lambda pid: ("/mnt/storage/media", True))


def test_btrfs_maintenance_host_door_and_api_routes(client, auth_headers, monkeypatch):
    from backend.hardware.pal import btrfs_maintenance as bm
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType
    from backend.services import host_door

    for op in ("storage.btrfs_status", "storage.btrfs_balance_start", "storage.btrfs_balance_cancel"):
        assert op in host_door.OPERATIONS
    monkeypatch.setattr(
        bm, "status_here", lambda pool_id: {"pool_id": pool_id, "read_only": False, "balance": {"running": False}}
    )
    assert host_door.OPERATIONS["storage.btrfs_status"].run(pool_id="media")["pool_id"] == "media"
    with pytest.raises(ValueError):
        host_door.OPERATIONS["storage.btrfs_status"].run(pool_id="-bad")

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

    sample = {
        "pool_id": "media",
        "mountpoint": "/mnt/storage/media",
        "read_only": False,
        "balance_recommended": False,
        "total_errors": 0,
        "balance": {"running": False, "paused": False, "percent": None},
    }
    monkeypatch.setattr(bm, "status", lambda pid: dict(sample))
    monkeypatch.setattr(bm, "start_balance", lambda pid, **kw: {"status": "started", **sample})
    monkeypatch.setattr(bm, "cancel_balance", lambda pid: {"status": "cancelled", **sample})

    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=False))
    r_get = client.get("/api/storage/pools/media/btrfs-maintenance", headers=auth_headers)
    assert r_get.status_code == 200 and r_get.json()["editable"] is True

    r_start = client.post(
        "/api/storage/pools/media/btrfs-balance", json={"dusage": 50, "musage": 50}, headers=auth_headers
    )
    assert r_start.status_code == 200 and r_start.json()["status"] == "started"

    r_cancel = client.post("/api/storage/pools/media/btrfs-balance/cancel", headers=auth_headers)
    assert r_cancel.status_code == 200 and r_cancel.json()["status"] == "cancelled"

    # Error mappings
    monkeypatch.setattr(bm, "status", lambda pid: (_ for _ in ()).throw(LookupError("not found")))
    assert client.get("/api/storage/pools/media/btrfs-maintenance", headers=auth_headers).status_code == 404
    monkeypatch.setattr(bm, "status", lambda pid: (_ for _ in ()).throw(ValueError("not btrfs")))
    assert client.get("/api/storage/pools/media/btrfs-maintenance", headers=auth_headers).status_code == 400
    monkeypatch.setattr(bm, "status", lambda pid: (_ for _ in ()).throw(RuntimeError("boom")))
    assert client.get("/api/storage/pools/media/btrfs-maintenance", headers=auth_headers).status_code == 500
    monkeypatch.setattr(bm, "start_balance", lambda *a, **k: (_ for _ in ()).throw(ValueError("already running")))
    assert (
        client.post(
            "/api/storage/pools/media/btrfs-balance", json={"dusage": 50, "musage": 50}, headers=auth_headers
        ).status_code
        == 400
    )
    monkeypatch.setattr(bm, "start_balance", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("enospc")))
    assert (
        client.post(
            "/api/storage/pools/media/btrfs-balance", json={"dusage": 50, "musage": 50}, headers=auth_headers
        ).status_code
        == 409
    )
    monkeypatch.setattr(bm, "cancel_balance", lambda pid: (_ for _ in ()).throw(RuntimeError("busy")))
    assert client.post("/api/storage/pools/media/btrfs-balance/cancel", headers=auth_headers).status_code == 409

    # Observer mode: GET works read-only, POST refused with 403
    monkeypatch.setattr(bm, "status", lambda pid: dict(sample))
    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter(observer=True))
    r_obs = client.get("/api/storage/pools/media/btrfs-maintenance", headers=auth_headers)
    assert r_obs.status_code == 200 and r_obs.json()["editable"] is False
    assert (
        client.post(
            "/api/storage/pools/media/btrfs-balance", json={"dusage": 50, "musage": 50}, headers=auth_headers
        ).status_code
        == 403
    )
    assert client.post("/api/storage/pools/media/btrfs-balance/cancel", headers=auth_headers).status_code == 403


def test_btrfs_balance_runtime_errors_do_not_expose_raw_exception(client, auth_headers, monkeypatch):
    from backend.hardware.pal import btrfs_maintenance as bm
    from backend.hardware.pal.base import PlatformCapabilities, PlatformType

    class FakeAdapter:
        def get_platform_type(self):
            return PlatformType.GENERIC_LINUX

        def get_capabilities(self):
            return PlatformCapabilities(
                platform=PlatformType.GENERIC_LINUX,
                is_observer_mode=False,
                can_create_pools=True,
                can_delete_pools=True,
                can_manage_shares=True,
            )

    monkeypatch.setattr("backend.api.storage.get_storage_platform", lambda: FakeAdapter())
    monkeypatch.setattr(
        bm, "start_balance", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret_internal_trace"))
    )
    monkeypatch.setattr(
        bm, "cancel_balance", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret_cancel_trace"))
    )

    r_start = client.post(
        "/api/storage/pools/media/btrfs-balance", json={"dusage": 50, "musage": 50}, headers=auth_headers
    )
    assert r_start.status_code == 409 and "secret_internal_trace" not in r_start.text
    r_cancel = client.post("/api/storage/pools/media/btrfs-balance/cancel", headers=auth_headers)
    assert r_cancel.status_code == 409 and "secret_cancel_trace" not in r_cancel.text
