"""Unit tests for hardware IRQ interrupts & CPU balance inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_irqs


def test_parse_and_collect_interrupts(tmp_path: Path):
    sample = (
        "           CPU0       CPU1\n"
        " 42:     250000       1000   IR-PCI-MSI  eth0-rx-0\n"
        " 43:      50000      50000   IR-PCI-MSI  nvme0q1\n"
        " 44:          0          0   IR-IO-APIC  unused\n"
        "ERR:          0\n"
        "BAD:        abc        def   malformed\n"
        "nocolon\n"
    )
    (tmp_path / "interrupts").write_text(sample, encoding="utf-8")
    res = host_irqs.collect(str(tmp_path), limit=10)
    assert res["available"] is True
    assert res["cpu_count"] == 2
    assert res["imbalanced_count"] == 1
    assert res["irqs"][0]["irq"] == "42"
    assert res["irqs"][0]["imbalanced"] is True
    assert res["irqs"][1]["irq"] == "43"
    assert res["irqs"][1]["imbalanced"] is False

    assert host_irqs.parse_interrupts("")["cpu_count"] == 0
    assert host_irqs.parse_interrupts("no cpus here")["cpu_count"] == 0
    assert host_irqs.collect(str(tmp_path / "missing"))["available"] is False
    assert host_irqs._read_text(str(tmp_path), "../escape") == ""


def test_api_machine_interrupts_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_irqs,
        "collect",
        lambda _root, limit: {
            "available": True,
            "cpu_count": 4,
            "total_irqs": 500000,
            "imbalanced_count": 0,
            "irqs": [
                {
                    "irq": "42",
                    "description": "nvme0q1",
                    "total": 500000,
                    "top_cpu": 1,
                    "top_cpu_pct": 30.0,
                    "imbalanced": False,
                }
            ],
        },
    )
    r = client.get("/api/system/machine/interrupts?limit=15", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["cpu_count"] == 4
    assert body["irqs"][0]["description"] == "nvme0q1"
