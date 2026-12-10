"""Regression tests for refactored TOTP QR, stats_collector, and Unraid status helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend import totp
from backend.hardware import unraid
from backend.services import stats_collector


def test_totp_qr_svg_helpers_generate_deterministic_svg():
    uri = totp.get_otpauth_uri("admin", "JBSWY3DPEHPK3PXP", "Kiboto")
    svg = totp.generate_qr_svg(uri, size=200)
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert 'width="200" height="200"' in svg
    assert "<path d=" in svg
    # Long URI truncation branch
    long_uri = "otpauth://totp/verylongusernameexample@example.com?secret=JBSWY3DPEHPK3PXP&issuer=VeryLongIssuerName"
    assert totp.generate_qr_svg(long_uri).startswith("<svg ")
    assert totp.generate_qr_svg("x" * 90).startswith("<svg ")


def test_unraid_status_helpers_cover_active_paused_and_standalone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(unraid, "_CACHED_UNRAID_STATUS", {})
    monkeypatch.setattr(unraid, "_LAST_UNRAID_POLL", 0.0)
    monkeypatch.setattr(unraid, "_find_emhttp_dir", lambda: None)
    st = unraid.read_unraid_status(force=True)
    assert st["available"] is False
    assert st["state"] == "STANDALONE"

    monkeypatch.setattr(unraid, "_find_emhttp_dir", lambda: str(tmp_path))
    monkeypatch.setattr(unraid, "get_unraid_disk_roles", lambda: {"sda": {"is_parity": True}})
    (tmp_path / "var.ini").write_text(
        'version="7.0"\nNAME="nas"\nmdState="STARTED"\nmdColor="green-on"\nmdNumDisks="4"\n'
        'mdResyncAction="check P"\nmdResyncPos="50"\nmdResyncSize="100"\nmdResync="100000"\n'
        'mdResyncCorr="1"\nsbSyncErrs="0"\nshareMoverActive="yes"\n',
        encoding="utf-8",
    )
    (tmp_path / "mover.ini").write_text(
        'Action="move"\nTotalFilesToSecondary="10"\nRemainFilesToSecondary="2"\n', encoding="utf-8"
    )
    res = unraid.read_unraid_status(force=True)
    assert res["available"] is True
    assert res["parity_check"]["active"] is True
    assert res["parity_check"]["progress_pct"] == 50.0
    assert res["mover"]["active"] is True
    assert res["mover"]["total_files"] == 10
    assert res["parity_devices"] == ["sda"]

    paused = unraid._parse_parity_check(
        {"mdResyncAction": "check", "mdResyncPos": "25", "mdResyncSize": "100", "mdResync": "0"}, "STARTED"
    )
    assert paused["paused"] is True
    assert paused["active"] is False
    assert unraid._ini_int({"a": "bad"}, "a", 7) == 7


def test_stats_collector_fan_control_block():
    blk = stats_collector._fan_control_block(
        active_pwm1=0,
        active_pwm2=128,
        active_pwm3=200,
        cpu_hold_rem=0,
        cpu_hold_secs=10,
        cpu_temp=45,
        ctrl_cpu_fan=False,
        disk_hold_rem=0,
        disk_hold_secs=15,
        fan_cfg={},
        nvme_over_ceiling=False,
        profile="quiet",
        storage_busy=False,
        t_nvme=40,
        t_zone1=35,
        t_zone2=36,
        temp_max=50,
        temp_min=30,
        z1_all_standby=True,
        z1_eligible=True,
        z1_rem=0,
        z2_all_standby=False,
        z2_eligible=False,
        z2_rem=0,
        zero_rpm_enabled=True,
        zero_rpm_nvme_ceiling=55,
        zero_rpm_start_temp=42,
        zero_rpm_stop_delay=300,
        zero_rpm_stop_temp=36,
    )
    assert blk["zone1_zero_rpm"] is True
    assert blk["zone2_zero_rpm"] is False
    assert blk["profile"] == "quiet"
