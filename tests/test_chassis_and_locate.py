"""
Unit and integration tests for Dynamic Chassis Engine and Multi-Tier Drive Locator (Sprint 2).
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from backend.hardware.chassis import BaySlotMapping, ChassisBayMapRequest, ChassisEngine
from backend.hardware.hal import PhysicalDiskRecord
from backend.hardware.locate import locate_drive_multitier


def test_without_an_enclosure_light_the_drives_own_light_flickers_by_real_reads(monkeypatch):
    """SET-09: the reads go past the system's cache and move over the drive. Block 0 through the
    cache was answered from memory on a drive in use, so nothing flickered."""
    import os

    from backend.hardware import locate

    monkeypatch.setattr(os, "O_DIRECT", getattr(os, "O_DIRECT", 0o40000), raising=False)  # Linux only
    seen = {"flags": [], "offsets": []}

    def fake_open(path, flags):
        seen["flags"].append(flags)
        return 7

    def fake_preadv(fd, bufs, offset):
        seen["offsets"].append(offset)
        return locate.BLOCK

    started = []
    with (
        patch("os.path.exists", return_value=False),
        patch("os.open", side_effect=fake_open),
        patch("os.close"),
        patch("os.preadv", side_effect=fake_preadv),
        patch.object(locate.time, "sleep"),
        # the reads run in a thread; here it must not outlive these stand-ins (it would close a real file)
        patch.object(locate.threading, "Thread", side_effect=lambda **kw: started.append(kw) or MagicMock()),
    ):
        res = locate_drive_multitier("sda", "/dev/sda", duration_sec=2)
        assert len(started) == 1
        assert res == {"success": True, "tier": "strobe", "method": "activity_light", "dev": "sda", "duration": 2}
        assert locate._flicker("/dev/sda", 0.05) >= 1
    assert os.O_DIRECT in [f & os.O_DIRECT for f in seen["flags"]]
    assert seen["offsets"][0] == 0 and all(o % locate.BLOCK == 0 for o in seen["offsets"])
    if len(seen["offsets"]) > 1:
        assert len(set(seen["offsets"])) > 1  # not the same block again and again


def test_a_drive_that_can_not_be_read_is_said_and_a_sleeping_one_is_not_read_unasked():
    with patch("os.path.exists", return_value=False), patch("os.open", side_effect=OSError(5, "Input/output error")):
        res = locate_drive_multitier("sdx", "/dev/sdx", duration_sec=2)
    assert res["success"] is False and "could not be read" in res["error"]
    with patch("os.path.exists", return_value=False), patch("os.open") as opened:
        res = locate_drive_multitier("sdy", "/dev/sdy", duration_sec=2, allow_read_strobe=False)
    assert res == {"success": False, "needs_wake": True, "dev": "sdy"} and not opened.called


def test_the_light_bar_is_left_alone():
    """It flashed the same for every drive, which finds none, and was left white afterwards."""
    from backend.hardware import locate

    assert not hasattr(locate, "send_led_packet") and not hasattr(locate, "find_led_port")


def test_locate_drive_tier1_ses():
    """Verify that Tier 1 ledctl is invoked when /usr/sbin/ledctl is available."""
    with patch("os.path.exists", side_effect=lambda p: p == "/usr/sbin/ledctl"), patch("subprocess.run") as mock_run:
        mock_run.return_value = MagicMock(returncode=0)
        res = locate_drive_multitier("sdb", "/dev/sdb", duration_sec=2)
        assert res["success"] is True
        assert res["tier"] == "ses"
        assert res["method"] == "bay_light"


def test_chassis_engine_auto_profile_classification():
    """Verify parametric layout profile selection based on drive count."""
    fake_disks = [
        PhysicalDiskRecord(
            dev_name=f"sd{chr(97 + i)}",
            canonical_id=f"ata-DISK_{i}",
            dev_path=f"/dev/sd{chr(97 + i)}",
            transport="sata",
            controller_driver="ahci",
            is_rotational=True,
            role="data",
        )
        for i in range(5)
    ]

    with (
        patch("backend.hardware.chassis.DiskDiscoveryHAL.discover_physical_disks", return_value=fake_disks),
        patch(
            "backend.hardware.chassis.ChassisEngine.load_bay_mapping_config",
            return_value={"profile": "auto", "mappings": []},
        ),
        patch("backend.hardware.chassis.ChassisEngine._read_dmi_product_name", return_value=""),
        # no board, SKU, vendor or device-tree model either: a fake /sys another test filled
        # (a Zettlab D8, say) would make this an 8-bay chassis (seen in random order)
        patch("backend.hardware.chassis.ChassisEngine._read_dmi_field", return_value=""),
        patch("backend.hardware.storage._read_dt_text", return_value=""),
    ):
        status = ChassisEngine.get_chassis_status()
        assert status["profile"] == "tower_desktop"
        assert status["total_bays"] == 6
        assert len(status["bays"]) == 6
        # 5 populated, 1 vacant
        assert sum(1 for b in status["bays"] if b["is_populated"]) == 5
        assert sum(1 for b in status["bays"] if not b["is_populated"]) == 1


def _plain_pc(monkeypatch, drives, dmi=None, bays=None, zettos=False):
    """A machine with `drives` SATA drives whose board says only what `dmi` holds."""
    from backend.hardware import storage
    from backend.hardware.pal.base import PlatformType
    from backend.state import Z_STATE

    dmi = dmi or {}
    disks = [
        PhysicalDiskRecord(
            dev_name=f"sd{chr(97 + i)}",
            canonical_id=f"ata-DISK{i}",
            dev_path=f"/dev/sd{chr(97 + i)}",
            transport="sata",
            controller_driver="ahci",
            is_rotational=True,
            role="data",
        )
        for i in range(drives)
    ]
    monkeypatch.setattr("backend.hardware.chassis.DiskDiscoveryHAL.discover_physical_disks", lambda *a, **k: disks)
    monkeypatch.setattr(
        ChassisEngine,
        "load_bay_mapping_config",
        classmethod(lambda cls: {"profile": "auto", "total_bays": bays, "mappings": []}),
    )
    monkeypatch.setattr(ChassisEngine, "_read_dmi_product_name", staticmethod(lambda: dmi.get("product_name", "")))
    monkeypatch.setattr(ChassisEngine, "_read_dmi_sys_vendor", staticmethod(lambda: dmi.get("sys_vendor", "")))
    monkeypatch.setattr(ChassisEngine, "_read_dmi_field", staticmethod(lambda f: dmi.get(f, "")))
    monkeypatch.setattr(storage, "_read_dmi_text", lambda f: dmi.get(f, ""))
    monkeypatch.setattr(storage, "_read_dt_text", lambda f="model": "")
    monkeypatch.setattr("backend.hardware.unraid.read_unraid_status", lambda: None)
    monkeypatch.setattr("backend.hardware.fans._APPLIANCE_CACHE", {})
    monkeypatch.setattr(
        "backend.hardware.pal.detect.StoragePlatformDetector.detect",
        staticmethod(lambda: PlatformType.ZETTOS if zettos else PlatformType.GENERIC_LINUX),
    )
    Z_STATE.cached_chassis_model = None
    return storage


@pytest.mark.parametrize("drives, bays", [(4, None), (1, None), (6, None), (8, None), (4, 4), (2, 8)])
def test_a_pc_is_not_named_after_its_number_of_drives(monkeypatch, drives, bays):
    storage = _plain_pc(monkeypatch, drives, {"sys_vendor": "QEMU", "product_name": "Standard PC (Q35)"}, bays)
    slug = storage.detect_chassis_model()
    assert slug == "generic"
    assert storage.get_chassis_friendly_name(slug) == "Standard / DIY Enclosure"
    status = ChassisEngine.get_chassis_status()
    assert "ZETTLAB" not in status["chassis_model"].upper()
    assert "Zettlab" not in status["chassis_label"]
    if bays:
        assert status["total_bays"] == bays


@pytest.fixture
def no_peripherals(monkeypatch):
    """No front screen, no light bar port and no SD slot on this machine."""
    monkeypatch.setattr("backend.hardware.screen.is_auxiliary_lcd_present", lambda: False)
    monkeypatch.setattr("backend.hardware.led.find_led_port", lambda: None)
    monkeypatch.setattr(ChassisEngine, "_detect_sd_slot", staticmethod(lambda custom: custom))


# a bare D4 is a board for DDR4 memory; X570D4U and its like are server boards
OTHER_BOARDS = ["PRIME B660M-A D4", "B760 GAMING WIFI D4", "X570D4U-2L2T", "ROMED6U-2L2T", "ROMED8U-2T"]


@pytest.mark.parametrize("product", OTHER_BOARDS)
def test_another_makers_board_is_not_a_zettlab(monkeypatch, no_peripherals, product):
    from backend.hardware import fans

    dmi = {"sys_vendor": "Some Maker", "product_name": product, "board_name": product, "product_sku": product}
    storage = _plain_pc(monkeypatch, 4, dmi)
    assert storage.detect_chassis_model() == "generic"
    assert storage.detect_chassis_model(allow_fallback=False) == "generic"
    assert not fans.is_zettlab_appliance() and not fans.is_zettlab_mmio_supported()
    assert "ZETTLAB" not in ChassisEngine.get_chassis_status()["chassis_model"]
    found = ChassisEngine.detect_hardware_features()
    assert not any(found[k] for k in ("is_zettlabs", "has_copy_button", "has_sd_slot", "has_custom_hardware"))


@pytest.mark.parametrize(
    "dmi, dt, zettlab",
    [
        ({"board_name": "WY110"}, "", True),
        ({"board_name": "WY120"}, "", True),
        ({"product_sku": "WY140"}, "", True),
        ({"sys_vendor": "Zettlab", "product_name": "D4"}, "", True),
        ({"product_name": "Zettlab D6 Six-Bay"}, "", True),
        ({"product_name": "D6"}, "", True),
        ({"product_name": "D8U"}, "", True),
        ({"board_name": "D6U Rev 2"}, "", True),
        ({"product_name": "D6 Ultra"}, "", True),
        ({"product_name": "D8 Ultra"}, "", True),
        ({"product_family": "ZettOS"}, "", True),
        ({}, "Zettlab D4 AI NAS", True),
        ({}, "D4 rockchip,rk3588", True),
        ({"sys_vendor": "AOOSTAR", "product_name": "WTR PRO"}, "", False),  # its own maker, same buttons
    ],
)
def test_a_real_machine_keeps_its_copy_button_and_card_slot(monkeypatch, no_peripherals, dmi, dt, zettlab):
    storage = _plain_pc(monkeypatch, 2, dmi)
    monkeypatch.setattr(storage, "_read_dt_text", lambda f="model": dt if f == "model" else "")
    found = ChassisEngine.detect_hardware_features()
    assert found["is_zettlabs"] is zettlab
    assert all(found[k] for k in ("is_custom_appliance", "has_copy_button", "has_sd_slot", "has_custom_hardware"))


def _map_of(monkeypatch, mappings, bays=None, profile="auto"):
    cfg = {"profile": profile, "total_bays": bays, "mappings": mappings}
    monkeypatch.setattr(ChassisEngine, "load_bay_mapping_config", classmethod(lambda cls: cfg))


def _shown(status):
    return {b["slot_index"]: b["disk"]["dev"] for b in status["bays"] if b["is_populated"]}


@pytest.mark.parametrize("drives, bays", [(0, 4), (1, 4), (2, 4), (4, 4), (5, 6), (7, 8), (9, 12), (30, 30)])
def test_a_pc_shows_room_for_four_drives_at_least_and_for_every_drive_it_has(monkeypatch, drives, bays):
    _plain_pc(monkeypatch, drives, {"product_name": "Standard PC (Q35)"})
    status = ChassisEngine.get_chassis_status()
    assert status["total_bays"] == bays and len(_shown(status)) == drives
    assert f"({bays}-BAY)" in status["chassis_label"]


@pytest.mark.parametrize("dmi", [{}, {"board_name": "WY110"}, {"sys_vendor": "AOOSTAR", "product_name": "WTR"}])
@pytest.mark.parametrize("bays, profile", [(None, "auto"), (None, "compact_dual"), (2, "auto")])
def test_a_drive_put_in_a_higher_bay_is_never_missing_from_the_picture(monkeypatch, dmi, bays, profile):
    _plain_pc(monkeypatch, 2, dmi)
    here, gone = {"slot_index": 5, "canonical_id": "ata-DISK1"}, {"slot_index": 7, "canonical_id": "ata-GONE"}
    _map_of(monkeypatch, [here, gone], bays, profile)
    status = ChassisEngine.get_chassis_status()
    assert status["total_bays"] == 5  # not seven: that drive is not in the machine
    assert _shown(status) == {1: "sda", 5: "sdb"}


def test_a_machine_found_later_gets_its_name_without_a_restart(monkeypatch):
    """A container that starts before its host's status file is there knows only a plain PC."""
    from backend.hardware import fans

    storage = _plain_pc(monkeypatch, 4, {"product_name": "Standard PC"})
    clock, read = [1000.0], []
    monkeypatch.setattr(storage.time, "monotonic", lambda: clock[0])
    status = {"available": False}
    monkeypatch.setattr("backend.hardware.unraid.read_unraid_status", lambda: read.append(1) or status)
    assert storage.detect_chassis_model() == "generic"
    status = {"available": True, "model": "Zettlab D4"}
    asked = len(read)
    clock[0] += storage.GENERIC_RECHECK_SECS - 1
    assert [storage.detect_chassis_model() for _ in range(50)] == ["generic"] * 50
    assert len(read) == asked  # nothing is read at each request
    clock[0] += 1 + fans.APPLIANCE_RECHECK_SECS
    assert storage.detect_chassis_model() == "d4"
    status, asked = {"available": False}, len(read)  # and a name found stays
    clock[0] += 10 * storage.GENERIC_RECHECK_SECS
    assert storage.detect_chassis_model() == "d4" and len(read) == asked


@pytest.mark.parametrize(
    "dmi, drives, bays, slug, label, total",
    [
        ({"board_name": "WY110"}, 2, None, "d4", "Zettlab D4 (4-Bay)", 4),
        ({"sys_vendor": "Zettlab", "product_name": "D4"}, 0, None, "d4", "Zettlab D4 (4-Bay)", 4),
        ({"product_name": "Zettlab D4 Quad-Bay", "sys_vendor": "Zettlab"}, 1, None, "d4", "Zettlab D4 (4-Bay)", 4),
        ({"board_name": "WY120"}, 3, None, "d6u", "Zettlab D6 Ultra (6-Bay)", 6),
        ({"sys_vendor": "Zettlab", "product_name": "D6 Ultra"}, 2, None, "d6u", "Zettlab D6 Ultra (6-Bay)", 6),
        ({"board_name": "WY120"}, 7, None, "d8u", "Zettlab D8 Ultra (8-Bay)", 8),
        ({"board_name": "WY140"}, 1, None, "d8u", "Zettlab D8 Ultra (8-Bay)", 8),
    ],
)
def test_a_real_machine_keeps_its_name_however_many_drives_it_has(monkeypatch, dmi, drives, bays, slug, label, total):
    storage = _plain_pc(monkeypatch, drives, dmi, bays)
    assert storage.detect_chassis_model() == slug
    assert storage.get_chassis_friendly_name(slug) == label
    status = ChassisEngine.get_chassis_status()
    assert (status["chassis_label"], status["total_bays"]) == (label, total)


@pytest.mark.parametrize(
    "dmi, name, slug",
    [
        ({"sys_vendor": "AOOSTAR", "product_name": "WTR PRO"}, "AOOSTAR WTR (WTR PRO)", "d4"),
        ({"sys_vendor": "AOOSTAR"}, "AOOSTAR WTR", "d4"),
        ({"sys_vendor": "UGREEN", "product_name": "dxp4800 Plus"}, "UGREEN DXP (DXP4800 PLUS)", "generic"),
        ({"sys_vendor": "UGREEN"}, "UGREEN DXP", "generic"),
        ({"sys_vendor": "Micro Computer", "product_name": "MS-01"}, "MINISFORUM (MS-01)", "generic"),
        ({"board_name": "MINISFORUM N5"}, "MINISFORUM NAS", "generic"),
        ({"board_name": "WY110"}, "Zettlab D4 (4-Bay)", "d4"),
        ({"product_name": "Standard PC (Q35)"}, None, "generic"),
    ],
)
def test_every_page_and_report_says_the_same_known_model(monkeypatch, client, auth_headers, dmi, name, slug):
    """The drive picture, About, the first setup and the desktop (both read the live values), and the
    support report. A maker's machine without a Zettlab model of its own is known too."""
    from backend.api import diagnostics
    from backend.hardware.chassis import machine_names

    _plain_pc(monkeypatch, 4, dmi)
    drives = ChassisEngine.get_chassis_status()
    about = client.get("/api/v1/system/about", headers=auth_headers).json()
    live = machine_names()
    assert [x["chassis_known"] for x in (drives, about, live)] == [name is not None] * 3
    assert live["chassis"] == about["chassis_slug"] == slug
    said = name or "Standard / DIY Enclosure"
    assert live["chassis_label"] == about["chassis_model"] == diagnostics._build_summary_sync()["chassis"] == said
    assert drives["chassis_label"] == (name or "DESKTOP TOWER (4-BAY)")


def test_set_bays_and_drive_count_still_choose_the_model_of_a_known_machine(monkeypatch):
    # the board says D6 Ultra, someone set eight bays: as before
    assert _plain_pc(monkeypatch, 3, {"board_name": "WY120"}, 8).detect_chassis_model() == "d8u"
    # a D4 in a container: its device tree cannot be read there, but the vendor's system can
    assert _plain_pc(monkeypatch, 4, {}, None, zettos=True).detect_chassis_model() == "d4"
    assert ChassisEngine.get_chassis_status()["chassis_label"] == "Zettlab D4 (4-Bay)"


def test_an_unreadable_platform_names_no_machine(monkeypatch):
    storage = _plain_pc(monkeypatch, 4)

    def unreadable():
        raise OSError("no /proc")

    monkeypatch.setattr("backend.hardware.pal.detect.StoragePlatformDetector.detect", staticmethod(unreadable))
    assert storage.detect_chassis_model() == "generic"


def test_chassis_engine_user_bay_slot_mapping(tmp_path):
    """Verify that user-configured slot mappings override sequential defaults."""
    fake_disks = [
        PhysicalDiskRecord(
            dev_name="sda",
            canonical_id="ata-WDC_123",
            dev_path="/dev/sda",
            transport="sata",
            controller_driver="ahci",
            is_rotational=True,
            role="data",
        ),
        PhysicalDiskRecord(
            dev_name="sdb",
            canonical_id="ata-SEAGATE_456",
            dev_path="/dev/sdb",
            transport="sata",
            controller_driver="ahci",
            is_rotational=True,
            role="data",
        ),
    ]

    # User maps SEAGATE to Slot 1 with a custom label, and WDC to Slot 2
    user_cfg = {
        "profile": "compact_dual",
        "total_bays": 2,
        "mappings": [
            {"slot_index": 1, "canonical_id": "ata-SEAGATE_456", "custom_label": "Parity Tray"},
            {"slot_index": 2, "canonical_id": "ata-WDC_123", "custom_label": "Data Tray 1"},
        ],
    }

    with (
        patch("backend.hardware.chassis.DiskDiscoveryHAL.discover_physical_disks", return_value=fake_disks),
        patch("backend.hardware.chassis.ChassisEngine.load_bay_mapping_config", return_value=user_cfg),
        patch("backend.hardware.chassis.ChassisEngine._read_dmi_product_name", return_value="Zettlab D4"),
    ):
        status = ChassisEngine.get_chassis_status()
        assert status["chassis_model"] == "ZETTLAB D4"
        assert status["total_bays"] == 2

        bay1 = status["bays"][0]
        assert bay1["slot_index"] == 1
        assert bay1["custom_label"] == "Parity Tray"
        assert bay1["disk"]["canonical_id"] == "ata-SEAGATE_456"

        bay2 = status["bays"][1]
        assert bay2["slot_index"] == 2
        assert bay2["custom_label"] == "Data Tray 1"
        assert bay2["disk"]["canonical_id"] == "ata-WDC_123"


def test_chassis_engine_save_bay_mapping(tmp_path):
    map_file = tmp_path / "bay_mapping.json"
    with patch("backend.hardware.chassis.CHASSIS_MAP_FILE", str(map_file)):
        req = ChassisBayMapRequest(
            profile="tower_desktop",
            total_bays=6,
            mappings=[BaySlotMapping(slot_index=1, canonical_id="ata-DISK_1", custom_label="Front Bay 1")],
        )
        res = ChassisEngine.save_bay_mapping(req)
        assert res["success"] is True

        assert map_file.exists()
        saved = json.loads(map_file.read_text())
        assert saved["profile"] == "tower_desktop"
        assert saved["total_bays"] == 6
        assert len(saved["mappings"]) == 1
        assert saved["mappings"][0]["custom_label"] == "Front Bay 1"
