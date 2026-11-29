"""Unit tests for loaded kernel modules & drivers inspector (/proc/modules)."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_modules

SAMPLE_MODULES = """zfs 6553600 12 - Live 0xffffffffc0a00000
i915 4194304 4 xe,drm - Live 0xffffffffc0400000
igc 262144 0 - Live 0xffffffffc0200000
nvme 65536 3 - Live 0xffffffffc0100000
kvm 1310720 1 kvm_intel, Live 0xffffffffc0050000
xhci_pci 24576 0 - Live 0xffffffffc0010000
dummy_mod 16384 0 - Live 0xffffffffc0001000
badline onlytwo
"""


def test_parse_proc_modules_categorizes_and_sorts():
    rows = host_modules.parse_proc_modules(SAMPLE_MODULES)
    assert len(rows) == 7
    by_name = {r["name"]: r for r in rows}
    assert rows[0]["name"] == "zfs"
    assert by_name["zfs"]["category"] == "filesystem"
    assert by_name["nvme"]["category"] == "storage"
    assert by_name["igc"]["category"] == "network"
    assert by_name["i915"]["category"] == "gpu"
    assert by_name["kvm"]["category"] == "virtualization"
    assert by_name["kvm"]["used_by"] == ["kvm_intel"]
    assert by_name["xhci_pci"]["category"] == "usb"
    assert by_name["dummy_mod"]["category"] == "kernel"


def test_collect_reads_file_and_handles_missing(tmp_path: Path):
    f = tmp_path / "modules"
    f.write_text(SAMPLE_MODULES, encoding="utf-8")
    res = host_modules.collect(str(f))
    assert res["available"] is True
    assert res["total_count"] == 7
    assert res["total_bytes"] > 10_000_000

    missing = host_modules.collect(str(tmp_path / "nope"))
    assert missing["available"] is False
    assert missing["modules"] == []


def test_api_machine_modules_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_modules,
        "collect",
        lambda: {
            "available": True,
            "total_count": 1,
            "total_bytes": 6553600,
            "modules": [
                {
                    "name": "zfs",
                    "size_bytes": 6553600,
                    "ref_count": 12,
                    "used_by": [],
                    "state": "Live",
                    "category": "filesystem",
                }
            ],
        },
    )
    r = client.get("/api/system/machine/modules", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["total_count"] == 1
    assert body["modules"][0]["name"] == "zfs"
