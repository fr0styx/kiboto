"""Unit tests for CPU microcode, SMT & hardware vulnerability mitigations inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_cpu_mitigations


def test_classify_and_collect_cpu_mitigations(tmp_path: Path):
    assert host_cpu_mitigations.classify_mitigation("Not affected") == "not_affected"
    assert host_cpu_mitigations.classify_mitigation("Mitigation: PTI") == "mitigated"
    assert host_cpu_mitigations.classify_mitigation("Vulnerable: Clear CPU buffers") == "vulnerable"
    assert host_cpu_mitigations.classify_mitigation("Unknown state") == "unknown"

    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    proc.mkdir()
    (proc / "cpuinfo").write_text(
        "processor\t: 0\nmodel name\t: Intel Core Ultra\ncache size\t: 18432 KB\nmicrocode\t: 0x1e\nno-colon\n",
        encoding="utf-8",
    )
    vdir = sys / "devices" / "system" / "cpu" / "vulnerabilities"
    vdir.mkdir(parents=True)
    (vdir / "meltdown").write_text("Not affected\n", encoding="utf-8")
    (vdir / "spectre_v2").write_text("Mitigation: Enhanced / Automatic IBRS\n", encoding="utf-8")
    (vdir / "mds").write_text("Vulnerable: SMT enabled\n", encoding="utf-8")
    (vdir / "empty").write_text("", encoding="utf-8")
    (sys / "devices" / "system" / "cpu" / "smt").mkdir(parents=True)
    (sys / "devices" / "system" / "cpu" / "smt" / "control").write_text("on\n", encoding="utf-8")

    res = host_cpu_mitigations.collect(proc_root=str(proc), sys_root=str(sys))
    assert res["available"] is True
    assert res["model"] == "Intel Core Ultra"
    assert res["microcode"] == "0x1e"
    assert res["smt"] == "on"
    assert res["vulnerable_count"] == 1
    assert res["mitigated_count"] == 1
    assert res["not_affected_count"] == 1
    assert res["vulnerabilities"][0]["name"] == "mds"

    missing = host_cpu_mitigations.collect(proc_root=str(tmp_path / "p"), sys_root=str(tmp_path / "s"))
    assert missing["available"] is False
    assert host_cpu_mitigations._read_text(str(proc), "../escape") == ""


def test_api_machine_cpu_mitigations_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_cpu_mitigations,
        "collect",
        lambda: {
            "available": True,
            "model": "Test CPU",
            "microcode": "0x20",
            "cache_size": "16384 KB",
            "smt": "on",
            "vulnerable_count": 0,
            "mitigated_count": 2,
            "not_affected_count": 3,
            "vulnerabilities": [{"name": "spectre_v2", "state": "mitigated", "detail": "Mitigation: IBRS"}],
        },
    )
    r = client.get("/api/system/machine/cpu-mitigations", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["microcode"] == "0x20"
    assert body["mitigated_count"] == 2
