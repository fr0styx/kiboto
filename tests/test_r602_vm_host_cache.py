"""Tests for Batch 3B (r602): TTL caching in backend.services.vm_host."""

import sys

from backend.services import vm_host


def test_vm_host_kvm_and_bridges_ttl_cache(monkeypatch):
    vm_host.clear_host_caches()
    monkeypatch.setattr(vm_host, "_cache_enabled", lambda use_cache: bool(use_cache))

    listdir_calls = []

    def fake_isdir(path):
        return path in ("/sys/class/net", "/sys/class/net/br0/bridge")

    def fake_listdir(path):
        if path.endswith("/brif"):  # a bridge's members (vm_net: Docker's bridges are left out)
            return ["eth0"]
        listdir_calls.append(path)
        return ["br0", "eth0"]

    monkeypatch.setattr(vm_host.os.path, "isdir", fake_isdir)
    monkeypatch.setattr(vm_host.os, "listdir", fake_listdir)

    first = vm_host.scan_bridges(fallback=False)
    second = vm_host.scan_bridges(fallback=False)
    assert first == ["br0"]
    assert second == ["br0"]
    assert len(listdir_calls) == 1

    vm_host.clear_host_caches()
    third = vm_host.scan_bridges(fallback=False)
    assert third == ["br0"]
    assert len(listdir_calls) == 2

    kvm1 = vm_host.get_kvm_status(use_cache=True)
    kvm2 = vm_host.get_kvm_status(use_cache=True)
    assert kvm1 == kvm2
    assert vm_host._kvm_status_cache["val"] is not None
    vm_host.clear_host_caches()
    assert vm_host._kvm_status_cache["val"] is None
    assert "pytest" in sys.modules
