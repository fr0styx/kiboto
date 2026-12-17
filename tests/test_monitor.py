"""Tests for the System Monitor API (`backend/api/monitor.py`)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.monitor import router as monitor_router
from backend.auth import AuthenticatedPrincipal, get_current_principal


def _make_client(principal: AuthenticatedPrincipal) -> TestClient:
    app = FastAPI()
    app.include_router(monitor_router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app)


def _principal(role: str, scopes: set[str], *, is_system: bool = False) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        user_id=f"u-{role}",
        username=role,
        role_id=role,
        scopes=list(scopes),
        is_system=is_system,
    )


def _fake_pal(*, observer: bool = False, can_manage_shares: bool = True):
    caps = SimpleNamespace(is_observer_mode=observer, can_manage_shares=can_manage_shares)
    return SimpleNamespace(get_capabilities=lambda: caps)


def test_monitor_summary_admin_managed_host():
    admin = _principal("admin", {"*"})
    client = _make_client(admin)
    fake_stats = {
        "name": "test-nas",
        "uptime": "3d 4h",
        "cpu": {"util": 12.5, "temp": 44},
        "mem": {"pct": 51.0},
        "docker": [{"name": "jellyfin", "state": "running"}],
        "disks": [{"name": "sda", "standby": True, "temp": None}],
    }
    fake_io = {
        "disk_count": 1,
        "sample_ms": 250,
        "total_read_mb_s": 1.2,
        "total_write_mb_s": 0.4,
        "disks": [{"name": "nvme0n1", "read_mb_s": 1.2, "write_mb_s": 0.4, "busy_percent": 3.5}],
    }
    fake_arc = {"available": True, "size_bytes": 1024, "max_bytes": 4096, "hit_rate_pct": 98.2}
    fake_psi = {
        "psi_supported": True,
        "psi": {"cpu": {}, "memory": {}, "io": {}},
        "memory": {},
        "swap_count": 0,
        "swaps": [],
    }

    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", fake_stats),
        patch(
            "backend.api.monitor.get_storage_platform",
            return_value=_fake_pal(observer=False, can_manage_shares=True),
        ),
        patch("backend.api.monitor.disk_io.sample_disk_io", return_value=fake_io),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value=fake_arc),
        patch("backend.api.monitor.resource_pressure.collect", return_value=fake_psi),
        patch("backend.api.monitor.runtime.edition", return_value="os"),
    ):
        resp = client.get("/api/monitor/summary")

    assert resp.status_code == 200
    body = resp.json()
    assert body["edition"] == "os"
    assert body["is_observer_mode"] is False
    assert body["capabilities"] == {
        "is_admin": True,
        "can_view_apps": True,
        "can_view_connections": True,
        "can_disconnect_smb": True,
    }
    assert body["stats"]["docker"][0]["name"] == "jellyfin"
    assert body["disks_io"]["disk_count"] == 1
    assert body["zfs_arc"]["available"] is True
    assert body["pressure"]["psi_supported"] is True


def test_monitor_summary_adult_read_only_hides_apps_and_disconnect():
    adult = _principal("share_user", {"system:view", "files:read"})
    client = _make_client(adult)
    fake_stats = {
        "name": "test-nas",
        "cpu": {"util": 8.0},
        "docker": [{"name": "secret-app"}],
    }
    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", fake_stats),
        patch(
            "backend.api.monitor.get_storage_platform",
            return_value=_fake_pal(observer=True, can_manage_shares=False),
        ),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value={"available": False}),
        patch("backend.api.monitor.resource_pressure.collect", return_value={"psi_supported": False}),
        patch("backend.api.monitor.runtime.edition", return_value="beside"),
    ):
        resp = client.get("/api/monitor/summary?sample_io=false")

    assert resp.status_code == 200
    body = resp.json()
    assert body["edition"] == "beside"
    assert body["is_observer_mode"] is True
    assert body["capabilities"]["is_admin"] is False
    assert body["capabilities"]["can_view_apps"] is False
    assert body["capabilities"]["can_view_connections"] is False
    assert body["capabilities"]["can_disconnect_smb"] is False
    assert "docker" not in body["stats"]
    assert body["disks_io"]["disk_count"] == 0


def test_monitor_rejects_kid_and_guest():
    for role in ("kid", "guest"):
        p_no_scope = _principal(role, {"files:read"})
        assert _make_client(p_no_scope).get("/api/monitor/summary").status_code == 403
        p_with_scope = _principal(role, {"system:view"})
        assert _make_client(p_with_scope).get("/api/monitor/summary").status_code == 403
        assert _make_client(p_with_scope).get("/api/monitor/storage-io").status_code == 403


def test_monitor_storage_io_endpoint_works_for_adult_and_falls_back_to_collect():
    adult = _principal("share_user", {"system:view"})
    client = _make_client(adult)
    fake_io = {
        "disk_count": 2,
        "sample_ms": 251,
        "total_read_mb_s": 12.5,
        "total_write_mb_s": 3.0,
        "disks": [{"name": "sda", "read_mb_s": 12.5, "write_mb_s": 3.0, "busy_percent": 15.0}],
    }
    fake_arc = {"available": False}
    with (
        patch("backend.api.monitor.disk_io.sample_disk_io", return_value=fake_io),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value=fake_arc),
    ):
        resp = client.get("/api/monitor/storage-io")

    assert resp.status_code == 200
    body = resp.json()
    assert body["disks_io"]["total_read_mb_s"] == 12.5
    assert body["zfs_arc"]["available"] is False

    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", {}),
        patch("backend.api.monitor.collect", return_value={"cpu": {"util": 5.0}, "docker": [{"name": "x"}]}),
        patch(
            "backend.api.monitor.get_storage_platform",
            return_value=_fake_pal(observer=True, can_manage_shares=False),
        ),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value=fake_arc),
        patch("backend.api.monitor.resource_pressure.collect", return_value={"psi_supported": False}),
    ):
        resp2 = client.get("/api/monitor/summary?sample_io=false")
    assert resp2.status_code == 200
    assert resp2.json()["stats"] == {"cpu": {"util": 5.0}}


def test_monitor_helper_role_allowed_by_helper_access():
    from backend import helper_access

    helper = _principal("helper", {"system:view", "storage:read", "containers:read"})
    assert helper_access.refusal("GET", "/api/monitor/summary") is None
    assert helper_access.refusal("GET", "/api/monitor/storage-io") is None
    client = _make_client(helper)
    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", {"cpu": {"util": 3.0}, "docker": [{"name": "a"}]}),
        patch(
            "backend.api.monitor.get_storage_platform",
            return_value=_fake_pal(observer=False, can_manage_shares=True),
        ),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value={"available": False}),
        patch("backend.api.monitor.resource_pressure.collect", return_value={"psi_supported": False}),
    ):
        resp = client.get("/api/monitor/summary?sample_io=false")
    assert resp.status_code == 200
    assert resp.json()["capabilities"]["can_disconnect_smb"] is False


def test_monitor_summary_notes_container_demand_only_for_apps_roles():
    admin = _principal("admin", {"*"})
    adult = _principal("share_user", {"system:view"})
    fake_stats = {"cpu": {"util": 10.0}, "docker": [{"name": "jellyfin"}]}
    fake_breakdown = {
        "available": True,
        "user_pct": 12.5,
        "system_pct": 3.5,
        "iowait_pct": 1.0,
        "steal_pct": 0.0,
        "idle_pct": 83.0,
        "per_core": [{"core": 0, "util_pct": 17.0, "user_pct": 12.5, "system_pct": 3.5, "iowait_pct": 1.0}],
    }
    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", fake_stats),
        patch("backend.api.monitor.get_storage_platform", return_value=_fake_pal(observer=False)),
        patch("backend.api.monitor.zfs_arc.read_arc_stats", return_value={"available": False}),
        patch("backend.api.monitor.resource_pressure.collect", return_value={"psi_supported": False}),
        patch("backend.api.monitor.hw_cpu.read_cpu_breakdown", return_value=fake_breakdown),
        patch("backend.api.monitor.docker_stats.note_container_demand") as mock_demand,
    ):
        resp_admin = _make_client(admin).get("/api/monitor/summary?sample_io=false")
        assert resp_admin.status_code == 200
        assert mock_demand.call_count == 1
        assert resp_admin.json()["cpu_breakdown"]["user_pct"] == 12.5

        mock_demand.reset_mock()
        resp_adult = _make_client(adult).get("/api/monitor/summary?sample_io=false")
        assert resp_adult.status_code == 200
        assert mock_demand.call_count == 0
        assert "docker" not in resp_adult.json()["stats"]


def test_monitor_network_endpoint_and_role_guards():
    from backend import helper_access

    assert helper_access.refusal("GET", "/api/monitor/network") is None

    for role in ("kid", "guest"):
        p_with_scope = _principal(role, {"system:view"})
        assert _make_client(p_with_scope).get("/api/monitor/network").status_code == 403

    adult = _principal("share_user", {"system:view"})
    fake_rates = {
        "iface": "combined",
        "link_speed_mbps": 2500,
        "rx_rate": 102400.0,
        "tx_rate": 51200.0,
        "interfaces": {
            "eth0": {
                "rx": "100 KB/s",
                "tx": "50 KB/s",
                "rx_bytes": 1000000,
                "tx_bytes": 500000,
                "rx_rate": 102400.0,
                "tx_rate": 51200.0,
                "is_physical": True,
                "is_bond": False,
                "is_bridge": False,
                "operstate": "up",
                "link_speed_mbps": 2500,
            }
        },
    }
    fake_sockets = {
        "available": True,
        "sockets_used": 42,
        "tcp_total": 30,
        "udp_total": 12,
        "tcp_orphan": 0,
        "states": {"established": 18, "listen": 8, "time_wait": 3, "close_wait": 1, "syn_recv": 0},
        "status": "ok",
        "hint": "",
    }
    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", {}),
        patch("backend.api.monitor.hw_network.read_network_rates", return_value=fake_rates),
        patch("backend.api.monitor.net_sockets.collect", return_value=fake_sockets),
    ):
        resp = _make_client(adult).get("/api/monitor/network")

    assert resp.status_code == 200
    body = resp.json()
    assert body["iface"] == "combined"
    assert body["link_speed_mbps"] == 2500
    assert len(body["interfaces"]) == 1
    assert body["interfaces"][0]["name"] == "eth0"
    assert body["interfaces"][0]["operstate"] == "up"
    assert body["interfaces"][0]["link_speed_mbps"] == 2500
    assert body["sockets"]["tcp_total"] == 30


def test_read_cpu_breakdown_delta_and_edge_cases(tmp_path):
    from backend.hardware import cpu as hw_cpu

    # Missing file -> unavailable
    missing = hw_cpu.read_cpu_breakdown(str(tmp_path / "missing"))
    assert missing["available"] is False
    assert missing["per_core"] == []

    # Empty / malformed file -> unavailable
    stat_file = tmp_path / "stat"
    stat_file.write_text("intr 0 0 0\ncpu bad line\n", encoding="utf-8")
    bad = hw_cpu.read_cpu_breakdown(str(tmp_path))
    assert bad["available"] is False

    # Cold sample with 2 cores + >128 cap check
    lines1 = [
        "cpu  100 0 50 800 50 0 0 0",
        "cpu0 60 0 30 400 10 0 0 0",
        "cpu1 40 0 20 400 40 0 0 0",
        "cpu_ignored 1 2 3",
    ]
    stat_file.write_text("\n".join(lines1) + "\n", encoding="utf-8")
    cold = hw_cpu.read_cpu_breakdown(str(tmp_path))
    assert cold["available"] is True
    assert cold["user_pct"] == 10.0
    assert cold["system_pct"] == 5.0
    assert cold["iowait_pct"] == 5.0
    assert cold["idle_pct"] == 80.0
    assert len(cold["per_core"]) == 2
    assert cold["per_core"][0]["core"] == 0

    # Delta sample: +40 user, +10 system, +10 iowait, +40 idle (total +100)
    lines2 = [
        "cpu  140 0 60 840 60 0 0 0",
        "cpu0 90 0 35 415 10 0 0 0",
        "cpu1 50 0 25 425 50 0 0 0",
    ]
    stat_file.write_text("\n".join(lines2) + "\n", encoding="utf-8")
    warm = hw_cpu.read_cpu_breakdown(str(tmp_path))
    assert warm["user_pct"] == 40.0
    assert warm["system_pct"] == 10.0
    assert warm["iowait_pct"] == 10.0
    assert warm["idle_pct"] == 40.0
    assert warm["per_core"][0]["util_pct"] == 70.0

    # Zero-total tick line edge case + >128 core cap
    cap_dir = tmp_path / "many_cores"
    cap_dir.mkdir()
    many = ["cpu  0 0 0 0 0 0 0 0"] + [f"cpu{i} 10 0 5 85 0 0 0 0" for i in range(135)]
    (cap_dir / "stat").write_text("\n".join(many) + "\n", encoding="utf-8")
    capped = hw_cpu.read_cpu_breakdown(str(cap_dir))
    assert capped["available"] is True
    assert capped["idle_pct"] == 100.0
    assert len(capped["per_core"]) == 128


def test_monitor_network_uses_cached_stats_without_recomputing_rates():
    adult = _principal("share_user", {"system:view"})
    cached_stats = {
        "net": {
            "iface": "combined",
            "link_speed_mbps": 1000,
            "rx_rate": 500.0,
            "tx_rate": 250.0,
            "interfaces": {
                "eth0": {
                    "rx": "500 B/s",
                    "tx": "250 B/s",
                    "rx_bytes": 1000,
                    "tx_bytes": 500,
                    "rx_rate": 500.0,
                    "tx_rate": 250.0,
                    "is_physical": True,
                    "is_bond": False,
                    "is_bridge": False,
                    "operstate": "up",
                    "link_speed_mbps": 1000,
                }
            },
        }
    }
    fake_sockets = {
        "available": True,
        "sockets_used": 5,
        "tcp_total": 3,
        "udp_total": 2,
        "states": {},
        "status": "ok",
        "hint": "",
    }
    with (
        patch("backend.api.monitor.Z_STATE.cached_stats", cached_stats),
        patch("backend.api.monitor.hw_network.read_network_rates") as mock_read,
        patch("backend.api.monitor.net_sockets.collect", return_value=fake_sockets),
    ):
        resp = _make_client(adult).get("/api/monitor/network")

    assert resp.status_code == 200
    assert mock_read.call_count == 0
    assert resp.json()["interfaces"][0]["name"] == "eth0"
    assert resp.json()["link_speed_mbps"] == 1000
