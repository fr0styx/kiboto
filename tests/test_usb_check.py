"""Exercise the script from the USB image against a pretend kernel tree only."""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts/usb_check.sh"


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{value}\n")


def machine(root, arch="x86_64", ram=8000000):
    put(root / "bin/uname", f"#!/bin/sh\necho {arch}")
    (root / "bin/uname").chmod(0o700)
    put(root / "proc/meminfo", f"MemTotal: {ram} kB")
    (root / "sys/firmware/efi").mkdir(parents=True)
    port = root / "sys/class/net/eth0"
    (port / "device").mkdir(parents=True)
    put(port / "type", 1)
    put(port / "operstate", "up")
    put(port / "address", "not-to-be-shared")
    return port


def disk(root, name="sda", *, sectors=125000000, removable=0, ro=0, bus="pci"):
    block = root / f"sys/devices/{bus}/block/{name}"
    put(block / "size", sectors)
    put(block / "removable", removable)
    put(block / "ro", ro)
    put(block / "device/serial", "not-to-be-shared")
    folder = root / "sys/block"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).symlink_to(block)
    return block


def check(root, lang="en"):
    env = {"PATH": f"{root}/bin:{os.environ['PATH']}", "KB_CHECK_ROOT": str(root)}
    result = subprocess.run(["sh", str(CHECK), lang], env=env, text=True, capture_output=True)
    assert result.stderr == ""
    assert "not-to-be-shared" not in result.stdout
    return result


def test_image_contains_a_read_only_check(tmp_path):
    assert (
        '-map "$here/../../scripts/usb_check.sh" /kiboto/check.sh'
        in (ROOT / "packaging/image/build-image.sh").read_text()
    )
    machine(tmp_path)
    disk(tmp_path)
    disk(tmp_path, "nvme0n1")
    disk(tmp_path, "sdb", bus="usb1")
    disk(tmp_path, "sdc", removable=1)
    disk(tmp_path, "sdd", ro=1)
    disk(tmp_path, "sde", sectors=124999999)
    disk(tmp_path, "loop0")
    result = check(tmp_path)
    assert result.returncode == 0
    assert "x86_64" in result.stdout and "UEFI" in result.stdout and "64 GB × 2" in result.stdout


@pytest.mark.parametrize("lang", ["en", "de", "es", "fr", "zh"])
def test_no_fixed_disk_or_wired_port_and_low_memory(tmp_path, lang):
    port = machine(tmp_path, "aarch64", 2000000)
    (port / "wireless").mkdir()
    disk(tmp_path, bus="usb2")
    result = check(tmp_path, lang)
    assert result.returncode == 1 and result.stdout.count("! ") == 4
    assert "4 G" in result.stdout and "64 G" in result.stdout
