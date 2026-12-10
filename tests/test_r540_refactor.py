"""Unit tests covering decomposed helpers from r540 code-health pass 2."""

from __future__ import annotations

from pathlib import Path

from backend.hardware.chassis import ChassisEngine
from backend.hardware.pal import detect as pal_detect
from backend.hardware.pal.base import PlatformType
from backend.services import webdav_portal


def test_webdav_portal_login_and_browsing_helpers(tmp_path: Path) -> None:
    assert webdav_portal.format_size(512) == "512 B"
    assert webdav_portal.format_size(2048) == "2.0 KB"
    assert webdav_portal.format_size(2 * 1024 * 1024) == "2.0 MB"
    assert webdav_portal.format_size(2 * 1024 * 1024 * 1024) == "2.00 GB"
    assert webdav_portal.format_mtime(0) != "--"
    assert webdav_portal.get_file_icon("docs", True) == "📁"
    assert webdav_portal.get_file_icon("a.zip", False) == "📦"
    assert webdav_portal.get_file_icon("a.png", False) == "🖼️"
    assert webdav_portal.get_file_icon("a.mp4", False) == "🎬"
    assert webdav_portal.get_file_icon("a.mp3", False) == "🎵"
    assert webdav_portal.get_file_icon("a.pdf", False) == "📄"
    assert webdav_portal.get_file_icon("a.py", False) == "📜"
    assert webdav_portal.get_file_icon("a.iso", False) == "💿"
    assert webdav_portal.get_file_icon("a.bin", False) == "📄"

    login_plain = webdav_portal.render_webdav_login()
    assert "Kiboto WebDAV Portal" in login_plain
    assert "⚠️" not in login_plain
    login_err = webdav_portal.render_webdav_login("<bad>")
    assert "&lt;bad&gt;" in login_err

    # Empty root
    empty_html = webdav_portal.render_webdav_portal("", str(tmp_path), "alice")
    assert "This folder is empty." in empty_html
    assert "alice" in empty_html

    # Populated dir + subpath + traversal fallback
    sub = tmp_path / "docs"
    sub.mkdir()
    (sub / "readme.md").write_text("hello", encoding="utf-8")
    (sub / "sub2").mkdir()
    sub_html = webdav_portal.render_webdav_portal("docs", str(tmp_path), "alice")
    assert "Up one folder" in sub_html
    assert "readme.md" in sub_html
    assert "sub2" in sub_html

    trav_html = webdav_portal.render_webdav_portal("../../etc", str(tmp_path), "alice")
    assert "docs" in trav_html
    assert webdav_portal._scan_portal_dir(str(tmp_path / "missing")) == []


def test_pal_detect_helpers(monkeypatch, tmp_path: Path) -> None:
    assert pal_detect._match_release_text("unraid os", proxmox_token="pve") == PlatformType.UNRAID
    assert pal_detect._match_release_text("zettos 1.0", proxmox_token="pve") == PlatformType.ZETTOS
    assert pal_detect._match_release_text("fydeos", proxmox_token="pve") == PlatformType.FYGOOS
    assert pal_detect._match_release_text("ugreen nas", proxmox_token="pve") == PlatformType.UGOS
    assert pal_detect._match_release_text("6.8.0-pve", proxmox_token="pve") == PlatformType.PROXMOX
    assert pal_detect._match_release_text("truenas scale", proxmox_token="pve") == PlatformType.TRUENAS
    assert pal_detect._match_release_text("debian gnu/linux", proxmox_token="pve") is None

    monkeypatch.setattr(pal_detect._settings, "current", lambda k: "unraid" if k == "platform" else "auto")
    assert pal_detect._detect_from_env() == PlatformType.UNRAID
    assert pal_detect.StoragePlatformDetector.detect() == PlatformType.UNRAID

    monkeypatch.setattr(pal_detect._settings, "current", lambda k: "unknown_xyz" if k == "platform" else "")
    assert pal_detect._detect_from_env() is None

    # Test release files helper on synthetic proc_ver
    proc_dir = tmp_path / "proc"
    proc_dir.mkdir()
    (proc_dir / "version").write_text("Linux version 6.8.12-pve", encoding="utf-8")
    monkeypatch.setattr(pal_detect.pal_base, "HOST_PROC", str(proc_dir))
    assert pal_detect._detect_from_release_files() == PlatformType.PROXMOX

    # Test _is_zettos_host via mounts, cmdline, and False case
    assert pal_detect._is_zettos_host() is False
    (proc_dir / "cmdline").write_text("root=/dev/sda1 zettos=1", encoding="utf-8")
    assert pal_detect._is_zettos_host() is True
    (proc_dir / "cmdline").unlink()
    (proc_dir / "mounts").write_text("overlay / overlay upperdir=/zettlab 0 0", encoding="utf-8")
    assert pal_detect._is_zettos_host() is True
    (proc_dir / "mounts").unlink()

    # Test StoragePlatformDetector.detect() full fallback to GENERIC_LINUX and GENERIC_OBSERVER
    from dataclasses import replace

    (proc_dir / "version").write_text("Linux version 6.12.0-generic", encoding="utf-8")
    monkeypatch.setattr(pal_detect._settings, "current", lambda k: "auto")
    monkeypatch.setattr(pal_detect.pal_base, "_find_emhttp_dir", lambda: None)
    monkeypatch.setattr(pal_detect.os.path, "exists", lambda p: False)
    monkeypatch.setattr(pal_detect.os.path, "isfile", lambda p: p == str(proc_dir / "version"))
    monkeypatch.setattr(pal_detect, "SETTINGS", replace(pal_detect.SETTINGS, observer_mode=False))
    assert pal_detect.StoragePlatformDetector.detect() == PlatformType.GENERIC_LINUX
    monkeypatch.setattr(pal_detect, "SETTINGS", replace(pal_detect.SETTINGS, observer_mode=True))
    assert pal_detect.StoragePlatformDetector.detect() == PlatformType.GENERIC_OBSERVER


def test_chassis_lcd_and_sd_helpers(monkeypatch, tmp_path: Path) -> None:
    res_off = ChassisEngine._read_lcd_resolution(False)
    assert res_off["spec"] == "N/A"

    fb0 = tmp_path / "class" / "graphics" / "fb0"
    fb0.mkdir(parents=True)
    (fb0 / "virtual_size").write_text("240,800", encoding="utf-8")
    (fb0 / "stride").write_text("1600", encoding="utf-8")
    real_exists = Path.exists
    monkeypatch.setattr("backend.hardware.chassis.HOST_SYS", str(tmp_path))
    monkeypatch.setattr(
        "backend.hardware.chassis.os.path.exists",
        lambda p: str(p).startswith(str(tmp_path)) and real_exists(Path(p)),
    )
    res_on = ChassisEngine._read_lcd_resolution(True)
    assert res_on["width"] == 800
    assert res_on["height"] == 240
    assert res_on["stride"] == 1600
    assert "800 × 240 IPS" in res_on["spec"]

    assert ChassisEngine._detect_sd_slot(True) is True
    monkeypatch.setattr(
        "backend.hardware.media_slots.read_media_slots",
        lambda: {"sd": {"dev": "/dev/mmcblk0", "size": 32}, "tf": {}},
    )
    assert ChassisEngine._detect_sd_slot(False) is True
    monkeypatch.setattr(
        "backend.hardware.media_slots.read_media_slots",
        lambda: {"sd": {}, "tf": {}},
    )
    assert ChassisEngine._detect_sd_slot(False) is False

    def _boom() -> dict:
        raise OSError("no slots")

    monkeypatch.setattr("backend.hardware.media_slots.read_media_slots", _boom)
    assert ChassisEngine._detect_sd_slot(False) is False

    # Exercise ChassisEngine.detect_hardware_features end-to-end
    monkeypatch.setattr(ChassisEngine, "_read_dmi_field", classmethod(lambda cls, name: "Generic"))
    monkeypatch.setattr("backend.hardware.screen.is_auxiliary_lcd_present", lambda: False)
    monkeypatch.setattr("backend.hardware.led.find_led_port", lambda: None)
    feats = ChassisEngine.detect_hardware_features()
    assert feats["has_lcd"] is False
    assert feats["has_sd_slot"] is False
