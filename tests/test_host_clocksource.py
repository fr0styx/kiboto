"""Unit tests for kernel clocksource & hardening posture inspector."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.services import host_clocksource


def test_collect_clocksource_and_hardening_advisories(tmp_path: Path):
    proc = tmp_path / "proc"
    sys = tmp_path / "sys"
    cs_dir = sys / "devices" / "system" / "clocksource" / "clocksource0"
    cs_dir.mkdir(parents=True)
    (cs_dir / "current_clocksource").write_text("hpet\n", encoding="utf-8")
    (cs_dir / "available_clocksource").write_text("tsc hpet acpi_pm\n", encoding="utf-8")

    kdir = proc / "sys" / "kernel"
    (kdir / "yama").mkdir(parents=True)
    (kdir / "randomize_va_space").write_text("2\n", encoding="utf-8")
    (kdir / "kptr_restrict").write_text("1\n", encoding="utf-8")
    (kdir / "dmesg_restrict").write_text("1\n", encoding="utf-8")
    (kdir / "unprivileged_bpf_disabled").write_text("1\n", encoding="utf-8")
    (kdir / "yama" / "ptrace_scope").write_text("1\n", encoding="utf-8")

    res = host_clocksource.collect(proc_root=str(proc), sys_root=str(sys))
    assert res["available"] is True
    assert res["current_clocksource"] == "hpet"
    assert res["status"] == "attention"
    assert "fell back from TSC" in res["hint"]

    # Healthy TSC + weak ASLR advisory
    (cs_dir / "current_clocksource").write_text("tsc\n", encoding="utf-8")
    (kdir / "randomize_va_space").write_text("1\n", encoding="utf-8")
    res2 = host_clocksource.collect(proc_root=str(proc), sys_root=str(sys))
    assert res2["status"] == "attention"
    assert "ASLR" in res2["hint"]

    assert host_clocksource.collect(proc_root=str(tmp_path / "p"), sys_root=str(tmp_path / "s"))["available"] is False
    assert host_clocksource._read_text(str(proc), "../escape") == ""


def test_api_machine_clocksource_ok(client, auth_headers, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(
        host_clocksource,
        "collect",
        lambda: {
            "available": True,
            "current_clocksource": "tsc",
            "available_clocksources": ["tsc", "hpet"],
            "aslr_level": 2,
            "kptr_restrict": 1,
            "dmesg_restrict": 1,
            "unprivileged_bpf_disabled": 1,
            "ptrace_scope": 1,
            "status": "ok",
            "hint": "",
        },
    )
    r = client.get("/api/system/machine/clocksource", headers=auth_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["current_clocksource"] == "tsc"
    assert body["aslr_level"] == 2
