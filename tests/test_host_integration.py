"""Only cached evidence belongs in Settings → Hardware → Host integration."""

import time
from unittest.mock import Mock

import pytest

from backend.api import host_integration as host
from backend.hardware import pal_storage as pal
from backend.services import power_summary, vm_host
from backend.state import Z_STATE


@pytest.fixture
def checks(monkeypatch):
    now = time.time()
    stats = {
        "unraid": {"available": True, "version": "7.2.1"},
        "system": {"distro": "Debian GNU/Linux 13 (trixie)"},
        "docker_state": {"available": True, "answering": True, "as_of": now},
        "disks": [{"dev": "private-drive", "standby": True}],
        "ups": {"available": True, "status": "OL", "model": "private-model"},
    }
    monkeypatch.setattr(host.runtime, "edition", lambda: "companion")
    monkeypatch.setattr(Z_STATE, "cached_stats", stats)
    monkeypatch.setattr(Z_STATE, "cached_stats_at", now)
    # Even constructing the Unraid adapter would search for its management files.
    monkeypatch.setattr(pal, "_CACHED_ADAPTER", object.__new__(pal.UnraidStorageAdapter))
    monkeypatch.setattr(vm_host, "_kvm_status_cache", {"ts": time.monotonic(), "val": {"device_writable": True}})
    path = {"ok": True, "by": "unraid", "detail": "private-detail"}
    monkeypatch.setattr(power_summary, "_path_cache", {"at": time.monotonic(), "value": path})
    for module, name in (
        (pal, "get_storage_platform"),
        (vm_host, "get_kvm_status"),
        (power_summary, "summary"),
        (host.ups_watchdog, "shutdown_path_report"),
    ):
        monkeypatch.setattr(module, name, Mock(side_effect=AssertionError(name)))
    return stats


def test_requires_sign_in(client):
    assert client.get("/api/system/host-integration").status_code in (401, 403)


def test_route_only_returns_public_facts(client, auth_headers, checks):
    url = "/api/system/host-integration"
    assert client.get(url, headers=auth_headers).json() == {
        "edition": "companion",
        "platform": "unraid",
        "version": "7.2.1",
        "storage": "host",
        "docker": "connected",
        "vm": "connected",
        "devices": "detected",
        "ups": "reading",
        "shutdown": "unraid",
        "checked_at": Z_STATE.cached_stats_at,
        "stale": False,
    }


def test_other_editions_have_no_host_card(monkeypatch):
    monkeypatch.setattr(host.runtime, "edition", lambda: "os")
    assert host.host_integration() == {"edition": "os"}


def test_missing_and_expired_checks(monkeypatch, checks):
    vm_host._kvm_status_cache["ts"] -= 301
    old = Z_STATE.cached_stats_at - 61
    monkeypatch.setattr(Z_STATE, "cached_stats_at", old)
    result = host.host_integration()
    assert result["stale"] and result["checked_at"] == old
    for key in ("docker", "vm", "devices", "ups", "shutdown"):
        assert result[key] == "unknown"
    monkeypatch.setattr(pal, "_CACHED_ADAPTER", None)
    monkeypatch.setattr(Z_STATE, "cached_stats", None)
    result = host.host_integration()
    assert result["checked_at"] is None and result["version"] is None
    assert result["platform"] == result["storage"] == "unknown"


def test_dont_show_the_container_release_or_assume_an_owner(monkeypatch, checks):
    monkeypatch.setattr(pal, "_CACHED_ADAPTER", pal.GenericLinuxStorageAdapter())
    result = host.host_integration()
    assert result["storage"] == "kiboto" and result["version"] is None
    assert result["shutdown"] == "unknown"
    power_summary._path_cache["value"] = {"by": "kiboto", "ok": True}
    assert host.host_integration()["shutdown"] == "kiboto"
    monkeypatch.setattr(pal, "_CACHED_ADAPTER", object.__new__(pal.TrueNASStorageAdapter))
    checks["system"]["distro"] = "TrueNAS SCALE 25.04.1"
    assert host.host_integration()["version"] == "25.04.1"


def test_only_a_fresh_success_identifies_the_shutdown_owner(checks):
    power_summary._path_cache["value"]["ok"] = False
    assert host.host_integration()["shutdown"] == "failed"
    power_summary._path_cache["value"]["ok"] = True
    power_summary._path_cache["at"] -= 61
    assert host.host_integration()["shutdown"] == "unknown"


@pytest.mark.parametrize(
    "ups, state",
    [
        ({"available": True, "permission_error": True}, "denied"),
        ({"available": True, "unreadable": True}, "offline"),
        ({"available": True, "status": "STALE OL"}, "unknown"),
        ({"available": False}, "missing"),
        ({"protocol": "disabled"}, "off"),
        ({}, "unknown"),
    ],
)
def test_no_active_shutdown_claim_without_monitoring(checks, ups, state):
    checks["ups"] = ups
    result = host.host_integration()
    assert result["ups"] == state and result["shutdown"] == "unknown"


def test_permissions_are_distinct_from_missing_access(checks):
    checks["disks"] = []
    checks["docker_state"].update(answering=False, error="[Errno 13] private-path")
    vm_host._kvm_status_cache["val"] = {"device_writable": False, "probe_error": "PermissionError: private-path"}
    result = host.host_integration()
    assert result["vm"] == result["docker"] == "denied"
    assert "private" not in str(result)
    assert result["devices"] == "missing"
    checks["docker_state"]["error"] = "HTTP 500"
    assert host.host_integration()["docker"] == "offline"
    checks["docker_state"]["available"] = False
    vm_host._kvm_status_cache["val"] = {"device_writable": False}
    result = host.host_integration()
    assert result["docker"] == result["vm"] == "missing"
    checks["docker_state"] = {"available": True, "answering": True, "as_of": 0}
    assert host.host_integration()["docker"] == "unknown"
