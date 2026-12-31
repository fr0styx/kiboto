"""
Kiboto - Unified Hardware Abstraction Layer (HAL)
Hardware-Agnostic Physical Disk & Controller Discovery Pipeline.
Eliminates device-name drift and supports SATA, SAS (HBAs), NVMe, and USB UAS bridges.
"""

import json
import os
import re
import subprocess
import time
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend import runtime
from backend.config import HOST_DEV, HOST_SYS, OS_NVME, logger
from backend.ignored_errors import ignored


class PhysicalDiskRecord(BaseModel):
    dev_name: str  # Kernel name: sda, nvme0n1, sdaa
    canonical_id: str  # Stable by-id identifier or fallback
    dev_path: str  # /dev/sda or /host/dev/sda
    by_id_path: str | None = None  # /dev/disk/by-id/ata-WDC_...
    serial: str = "Unknown"
    model: str = "Unknown"
    vendor: str = "Generic"
    wwn: str | None = None
    transport: str = "sata"  # sata, nvme, sas, usb, pci
    controller_driver: str = "generic"  # ahci, mpt3sas, uas, nvme
    is_rotational: bool = True
    size_bytes: int = 0
    size_formatted: str = "0 GB"
    role: str = "data"  # os, data, cache, removable
    enclosure_slot: int | None = None
    smart_protocol: str = "sat"  # sat, nvme, scsi, sntrealtek, sntjmicron, sat,auto
    removable: bool = False
    hotplug: bool = False
    port_path: str | None = None
    mountpoints: list[str] = Field(default_factory=list)


class DiskDiscoveryHAL:
    """
    Universal Hardware Abstraction Layer for physical storage controllers & drives.
    Supports AHCI, SAS HBAs (mpt3sas), PCIe NVMe, ASMedia/JMicron multiplexers,
    and USB-to-SATA/NVMe bridges on x86_64, ARM64, and virtualized architectures.
    """

    _CACHE_TTL = 10.0  # seconds
    _SAME_DISKS_TTL = 60.0  # with the same block devices, lsblk runs at most once a minute (PERF-5)
    _cached_disks: list[PhysicalDiskRecord] | None = None
    _cached_signature: tuple | None = None
    _last_scan_time: float = 0.0

    @classmethod
    def _block_signature(cls) -> tuple:
        """The block devices and their by-id names: cheap to read, and they change on hotplug."""
        out = []
        for d in (os.path.join(cls._resolve_sys_root(), "block"), os.path.join(cls._resolve_dev_root(), "disk/by-id")):
            try:
                out.append(tuple(sorted(os.listdir(d))))
            except OSError:
                out.append(())
        return tuple(out)

    @classmethod
    def block_signature(cls) -> tuple:
        """Public zero-wake block/by-id signature for hotplug detection."""
        return cls._block_signature()

    @classmethod
    def resolve_identity(cls, kname: str, model: Any = None, serial: Any = None) -> tuple[str, str]:
        """Public zero-wake (model, serial) lookup using by-id symlinks and VPD."""
        by_id_path = cls._read_by_id_links().get(kname)
        return cls._fill_identity(kname, by_id_path, model, serial)

    @classmethod
    def resolve_port_path(cls, dev_name: str, sys_root: str | None = None) -> str | None:
        """Stable physical port or SES enclosure slot identifier for bay-slot continuity (zero-wake)."""
        if not dev_name or not re.fullmatch(r"[a-z][a-z0-9]{0,15}", dev_name):
            return None
        root = sys_root if sys_root is not None else cls._resolve_sys_root()
        base = os.path.realpath(root)
        dev_dir = os.path.join(root, "block", dev_name, "device")
        if not os.path.exists(dev_dir):
            return None
        try:
            for entry in sorted(os.listdir(dev_dir)):
                if entry.startswith("enclosure_device:"):
                    slot_real = os.path.realpath(os.path.join(dev_dir, entry))
                    if slot_real.startswith(base + os.sep):
                        return f"enclosure:{os.path.relpath(slot_real, base)}"
        except OSError:
            ignored("backend.hardware.hal.DiskDiscoveryHAL.resolve_port_path")
        real = os.path.realpath(dev_dir)
        if not real.startswith(base + os.sep):
            return None
        rel_parts = os.path.relpath(real, base).split(os.sep)
        for pattern in (r"ata\d+", r"port-\d+:\d+(?::\d+)?", r"target\d+:\d+:\d+"):
            for idx, part in enumerate(rel_parts):
                if re.fullmatch(pattern, part):
                    return "/".join(rel_parts[: idx + 1])
        return "/".join(rel_parts)

    @classmethod
    def clear_cache(cls) -> None:
        cls._cached_disks = None
        cls._cached_signature = None
        cls._last_scan_time = 0.0

    @classmethod
    def _resolve_dev_root(cls) -> str:
        return HOST_DEV if os.path.exists(HOST_DEV) else "/dev"

    @classmethod
    def _resolve_sys_root(cls) -> str:
        return HOST_SYS if os.path.exists(HOST_SYS) else "/sys"

    @classmethod
    def _format_size(cls, size_bytes: int) -> str:
        if size_bytes >= 1e12:
            return f"{size_bytes / 1e12:.1f} TB"
        if size_bytes >= 1e9:
            return f"{size_bytes / 1e9:.1f} GB"
        return f"{size_bytes / 1e6:.0f} MB"

    @classmethod
    def _read_by_id_links(cls) -> dict[str, str]:
        """Maps kernel device name (sda, nvme0n1) to canonical persistent /dev/disk/by-id/ path."""
        by_id_map: dict[str, str] = {}
        by_id_dir = os.path.join(cls._resolve_dev_root(), "disk", "by-id")
        if not os.path.isdir(by_id_dir):
            return by_id_map

        try:
            for entry in os.listdir(by_id_dir):
                if entry.startswith("wwn-") or "-part" in entry:
                    continue  # Prefer serial/model-based ID over WWN or partition
                full_path = os.path.join(by_id_dir, entry)
                try:
                    target = os.path.basename(os.path.realpath(full_path))
                    # Prefer ATA/NVMe/SCSI prefixed identifiers
                    if target not in by_id_map or entry.startswith(("ata-", "nvme-", "scsi-")):
                        by_id_map[target] = full_path
                except OSError:
                    continue
        except Exception as e:
            logger.debug(f"[DiskDiscoveryHAL] Failed reading by-id links: {e}")
        return by_id_map

    @classmethod
    def _fill_identity(cls, kname: str, by_id_path: str | None, model: Any, serial: Any) -> tuple[str, str]:
        """The model and serial when lsblk came without them: SATA drives seen from a container often
        have no udev serial, and the kernel's model is cut at 16 characters (DRV-9). Taken from the
        by-id link (ata-<model>_<serial>), else the serial page the kernel read at boot; neither
        touches the drive, so a sleeping one stays asleep."""
        model = str(model or "Generic Storage").strip()
        serial = str(serial or "Unknown").strip()
        link_model = link_serial = ""
        name = os.path.basename(by_id_path or "")
        for prefix in ("ata-", "nvme-", "scsi-", "usb-"):
            if name.startswith(prefix) and "_" in name:
                link_model, link_serial = name[len(prefix) :].rsplit("_", 1)
                link_model = link_model.replace("_", " ").strip()
                break
        if serial in ("", "Unknown"):
            serial = link_serial or cls._vpd_serial(kname) or "Unknown"
        if link_model and len(link_model) > len(model) and link_model.startswith(model):
            model = link_model  # the full name where the kernel's is cut short
        return model, serial

    @classmethod
    def _vpd_serial(cls, kname: str) -> str:
        from backend.fsutil import resolve_within

        sys_root = cls._resolve_sys_root()
        block_dir = os.path.join(sys_root, "block")
        try:
            allowed = {entry: entry for entry in os.listdir(block_dir)}
        except OSError:
            return ""
        safe_kname = allowed.get(kname)
        if not safe_kname:
            return ""
        target = resolve_within(os.path.join(block_dir, safe_kname, "device", "vpd_pg80"), sys_root)
        if not target:
            return ""
        try:
            with open(target, "rb") as f:
                raw = f.read(256)
        except OSError:
            return ""
        return "".join(ch for ch in raw[4:].decode("ascii", "ignore") if ch.isprintable()).strip()

    @classmethod
    def _probe_controller_driver(cls, dev_name: str) -> str:
        """Traces sysfs device symlink to determine bus controller driver (ahci, mpt3sas, uas, nvme)."""
        sys_block = os.path.join(cls._resolve_sys_root(), "block", dev_name, "device")
        if not os.path.exists(sys_block):
            return "generic"
        try:
            driver_link = os.path.join(sys_block, "driver")
            if os.path.exists(driver_link):
                drv = os.path.basename(os.path.realpath(driver_link))
                if drv != "sd":
                    return drv

            real_path = os.path.realpath(sys_block)
            parts = real_path.split(os.sep)
            for part in reversed(parts):
                if "mpt3sas" in part or "mptsas" in part:
                    return "mpt3sas"
                if "usb" in part or "uas" in part:
                    return "uas"
                if "nvme" in part:
                    return "nvme"
                if "ahci" in part or "ata" in part:
                    return "ahci"
        except Exception:
            ignored("backend.hardware.hal.DiskDiscoveryHAL._probe_controller_driver")
        return "ahci"

    @classmethod
    def _probe_smart_protocol(cls, dev_name: str, transport: str, controller: str) -> str:
        """Determines initial smartctl device protocol flag."""
        if transport == "mmc" or dev_name.startswith("mmcblk"):
            return "none"
        if transport == "nvme" or dev_name.startswith("nvme"):
            return "nvme"
        if controller == "mpt3sas" or transport == "sas":
            return "scsi"
        if transport == "usb" or controller == "uas":
            return "sat,auto"
        return "sat"

    @classmethod
    def _mounted_at(cls, item: dict[str, Any]) -> list[str]:
        """Every folder a drive is mounted at: its own, its partitions' and what lies in them (an
        encrypted or LVM system disk's / is two or three levels down). MOUNTPOINT names one folder per
        partition: on Kiboto OS's system disk that is one of its btrfs folders, not always /, and the
        disk looked like a free one. In a container only MOUNTPOINT is read: there / is a folder of
        the drive Docker keeps its data on, not the host's system."""
        at = item.get("mountpoints") if not runtime.in_container() else None
        found = [m for m in (at if isinstance(at, list) else [item.get("mountpoint")]) if m]
        for child in item.get("children") or []:
            found += cls._mounted_at(child)
        return found

    @staticmethod
    def _query_lsblk_disks() -> list[dict[str, Any]]:
        """Run lsblk -J and return top-level physical disk entries."""
        columns = "NAME,KNAME,PATH,TYPE,TRAN,SUBSYSTEMS,ROTA,SIZE,MODEL,SERIAL,WWN,VENDOR,REV,MOUNTPOINT,HOTPLUG,RM"
        lsblk_cmd = ["lsblk", "-J", "-b", "-o"]
        lsblk_disks: list[dict[str, Any]] = []
        try:
            # before util-linux 2.37 there is no MOUNTPOINTS, and lsblk then lists nothing: once more without it
            for wanted in (f"{columns},MOUNTPOINTS", columns):
                res = subprocess.run([*lsblk_cmd, wanted], capture_output=True, text=True, timeout=8)
                if res.returncode == 0:
                    break
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
                for item in data.get("blockdevices", []):
                    bname = item.get("name", "")
                    if item.get("type") in ("disk", "mmc") and not bname.startswith(
                        ("loop", "zram", "ram", "mmcblk0boot", "mmcblk0rpmb", "mmcblk1boot", "mmcblk1rpmb")
                    ):
                        lsblk_disks.append(item)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            logger.debug("[HAL] lsblk execution failed or unavailable: %s", e)
        return lsblk_disks

    @classmethod
    def discover_physical_disks(cls, force: bool = False) -> list[PhysicalDiskRecord]:
        now = time.time()
        signature = None
        if not force and cls._cached_disks is not None:
            age = now - cls._last_scan_time
            if age < cls._CACHE_TTL:
                return cls._cached_disks
            signature = cls._block_signature()
            if age < cls._SAME_DISKS_TTL and signature == cls._cached_signature:
                return cls._cached_disks
        if signature is None:
            signature = cls._block_signature()

        by_id_map = cls._read_by_id_links()
        records: list[PhysicalDiskRecord] = []

        lsblk_disks = cls._query_lsblk_disks()

        # 2. Fallback to sysfs if lsblk is unavailable
        if not lsblk_disks:
            block_dir = os.path.join(cls._resolve_sys_root(), "block")
            if os.path.exists(block_dir):
                for name in sorted(os.listdir(block_dir)):
                    # Supports sd[a-z]+, nvme[0-9]+n[0-9]+, vd[a-z]+, mmcblk[0-9]+
                    if re.match(r"^(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+|mmcblk[0-9]+)$", name) and not name.startswith(
                        ("mmcblk0boot", "mmcblk0rpmb", "mmcblk1boot", "mmcblk1rpmb")
                    ):
                        size_file = os.path.join(block_dir, name, "size")
                        sz_bytes = 0
                        if os.path.exists(size_file):
                            try:
                                sz_bytes = int(open(size_file).read().strip()) * 512  # noqa: SIM115
                            except Exception:
                                sz_bytes = 0
                        if sz_bytes == 0:
                            continue  # Ignore empty slots / media missing

                        rota_file = os.path.join(block_dir, name, "queue/rotational")
                        is_rot = True
                        if os.path.exists(rota_file):
                            try:
                                is_rot = open(rota_file).read().strip() == "1"  # noqa: SIM115
                            except Exception:
                                is_rot = not name.startswith("nvme")
                        lsblk_disks.append(
                            {
                                "name": name,
                                "kname": name,
                                "path": os.path.join(cls._resolve_dev_root(), name),
                                "rota": is_rot,
                                "size": sz_bytes,
                                "tran": "nvme" if name.startswith("nvme") else "sata",
                                "model": f"Drive {name}",
                                "serial": f"SN-{name}",
                                "mountpoint": None,
                            }
                        )

        # 3. Normalize into canonical PhysicalDiskRecord structures
        for d in lsblk_disks:
            kname = d.get("kname") or d.get("name")
            if not kname:
                continue
            kname = os.path.basename(kname)

            dev_path = d.get("path") or os.path.join(cls._resolve_dev_root(), kname)
            by_id_path = by_id_map.get(kname)
            canonical_id = os.path.basename(by_id_path) if by_id_path else kname

            model, serial = cls._fill_identity(kname, by_id_path, d.get("model"), d.get("serial"))
            vendor = (d.get("vendor") or "Generic").strip()
            wwn = d.get("wwn")
            raw_tran = str(d.get("tran") or "").lower().strip()
            tran = raw_tran or (
                "mmc" if kname.startswith("mmcblk") else ("nvme" if kname.startswith("nvme") else "sata")
            )
            controller = "mmc" if kname.startswith("mmcblk") else cls._probe_controller_driver(kname)
            is_rot = bool(d.get("rota", True))
            sz = int(d.get("size") or 0)
            if sz == 0 and not bool(d.get("hotplug")):
                continue

            mountpoints = cls._mounted_at(d)

            # Role classification
            is_root = any(m in ("/", "/boot", "/boot/efi") for m in mountpoints)
            # OS_NVME names the system's drive where / can't be seen (a container). On Kiboto OS it can, and
            # the setting's default took an empty second NVMe drive for the system's
            named = kname == OS_NVME and not runtime.managed_host()
            if is_root or named or kname.startswith("mmcblk") or tran == "mmc":
                role = "os"
            elif is_rot:
                role = "data"
            else:
                role = "cache"

            smart_proto = cls._probe_smart_protocol(kname, tran, controller)
            is_hotplug = d.get("hotplug") in (True, 1, "1")
            is_rm = d.get("rm") in (True, 1, "1")
            is_removable = bool(
                tran in ("usb", "mmc") or (is_rm and raw_tran not in ("sata", "sas", "nvme", "ata", "fc"))
            )
            port_path = cls.resolve_port_path(kname, sys_root=cls._resolve_sys_root())

            record = PhysicalDiskRecord(
                dev_name=kname,
                canonical_id=canonical_id,
                dev_path=dev_path,
                by_id_path=by_id_path,
                serial=serial,
                model=model,
                vendor=vendor,
                wwn=wwn,
                transport=tran,
                controller_driver=controller,
                is_rotational=is_rot,
                size_bytes=sz,
                size_formatted=cls._format_size(sz),
                role=role,
                enclosure_slot=None,
                smart_protocol=smart_proto,
                removable=is_removable,
                hotplug=is_hotplug,
                port_path=port_path,
                mountpoints=mountpoints,
            )
            records.append(record)

        cls._cached_disks = records
        cls._cached_signature = signature
        cls._last_scan_time = now
        return records
