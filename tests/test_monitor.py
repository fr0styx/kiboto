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
