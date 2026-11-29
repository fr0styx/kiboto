"""Tests for PCIe and USB hardware inventory explorer."""

from backend.services import hardware_inventory

SAMPLE_LSPCI = """00:02.0 "VGA compatible controller" "Intel Corporation" "Integrated Graphics" -r08
01:00.0 "Non-Volatile memory controller" "Samsung Electronics" "NVMe SSD Controller"
"""

SAMPLE_LSUSB = """Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub
Bus 001 Device 003: ID 051d:0002 Generic UPS Device
"""


def test_parse_lspci_and_lsusb():
    meta = {"00:02.0": {"slot": "0000:00:02.0", "driver": "xe", "iommu_group": "2", "pci_id": "8086:1234"}}
    pci = hardware_inventory.parse_lspci_mm(SAMPLE_LSPCI, meta)
    assert len(pci) == 2
    assert pci[0]["driver"] == "xe" and pci[0]["iommu_group"] == "2"
    assert pci[1]["device_class"] == "Non-Volatile memory controller"

    usb = hardware_inventory.parse_lsusb(SAMPLE_LSUSB)
    assert len(usb) == 2
    assert usb[1]["usb_id"] == "051d:0002" and "UPS" in usb[1]["description"]


def test_collect_uses_cli_and_sysfs_fallback(tmp_path):
    sys_dir = tmp_path / "sys"
    pci_dev = sys_dir / "devices" / "pci0000:00" / "0000:00:02.0"
    pci_dev.mkdir(parents=True)
    (pci_dev / "vendor").write_text("0x8086\n")
    (pci_dev / "device").write_text("0x1234\n")
    drv = sys_dir / "bus" / "pci" / "drivers" / "xe"
    drv.mkdir(parents=True)
    (pci_dev / "driver").symlink_to(drv)
    ig = sys_dir / "kernel" / "iommu_groups" / "5"
    ig.mkdir(parents=True)
    (pci_dev / "iommu_group").symlink_to(ig)
    pci_bus = sys_dir / "bus" / "pci" / "devices"
    pci_bus.mkdir(parents=True)
    (pci_bus / "0000:00:02.0").symlink_to(pci_dev)

    usb_dev = sys_dir / "devices" / "usb1" / "1-1"
    usb_dev.mkdir(parents=True)
    (usb_dev / "idVendor").write_text("1d6b\n")
    (usb_dev / "idProduct").write_text("0002\n")
    (usb_dev / "busnum").write_text("1\n")
    (usb_dev / "devnum").write_text("2\n")
    (usb_dev / "manufacturer").write_text("Generic\n")
    (usb_dev / "product").write_text("USB Hub\n")
    usb_bus = sys_dir / "bus" / "usb" / "devices"
    usb_bus.mkdir(parents=True)
    (usb_bus / "1-1").symlink_to(usb_dev)
    (usb_bus / "1-1:1.0").symlink_to(usb_dev)

    # CLI available
    res = hardware_inventory.collect(
        do=lambda cmd: (0, SAMPLE_LSPCI, "") if cmd[0] == "lspci" else (0, SAMPLE_LSUSB, ""),
        sys_roots=(str(sys_dir),),
    )
    assert res["pci_count"] == 2 and res["pci_devices"][0]["driver"] == "xe"
    assert res["usb_count"] == 2

    # CLI missing -> sysfs fallback
    fb = hardware_inventory.collect(do=lambda cmd: (127, "", "missing"), sys_roots=(str(sys_dir),))
    assert fb["pci_count"] == 1 and fb["pci_devices"][0]["iommu_group"] == "5"
    assert fb["usb_count"] == 1 and fb["usb_devices"][0]["description"] == "Generic USB Hub"


def test_hardware_inventory_api(client, auth_headers, monkeypatch):
    monkeypatch.setattr(
        hardware_inventory,
        "collect",
        lambda: {
            "pci_count": 1,
            "usb_count": 1,
            "pci_devices": [{"slot": "00:02.0"}],
            "usb_devices": [{"usb_id": "1d6b:0002"}],
        },
    )
    r = client.get("/api/system/machine/hardware-inventory", headers=auth_headers)
    assert r.status_code == 200 and r.json()["pci_count"] == 1 and r.json()["usb_count"] == 1
