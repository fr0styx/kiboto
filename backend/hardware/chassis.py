"""
Kiboto - Dynamic Parametric Chassis Engine
Auto-scales across Mini-PCs, Desktop Towers, and Enterprise Rackmounts (1-24 bays),
with persistent user bay slot mapping and Motherboard NVMe twin layout.
"""

import json
import os
import re
import threading
from collections.abc import Callable
from typing import Any, Optional

from pydantic import BaseModel, Field

from backend.config import DATA_DIR, HOST_SYS, logger
from backend.fsutil import atomic_write_json
from backend.hardware.hal import DiskDiscoveryHAL, PhysicalDiskRecord
from backend.ignored_errors import ignored
from backend.state import Z_STATE

CHASSIS_MAP_FILE = os.path.join(DATA_DIR, "bay_mapping.json")


class BaySlotMapping(BaseModel):
    slot_index: int = Field(..., ge=1, le=48, description="Physical chassis slot number (1-based)")
    canonical_id: str = Field(..., description="Canonical persistent drive ID or serial")
    custom_label: str | None = Field(default=None, max_length=64)
    port_path: str | None = Field(default=None, max_length=256)


class ChassisBayMapRequest(BaseModel):
    profile: str = Field(default="auto", pattern=r"^(auto|compact_dual|tower_desktop|rackmount_backplane|custom)$")
    total_bays: int | None = Field(default=None, ge=1, le=48)
    mappings: list[BaySlotMapping] = Field(default_factory=list)


def _model_names(board: str) -> Callable[[str, str], bool]:
    """Whether a field of the board names a Zettlab model. A bare "d4" is also how board makers write
    DDR4 ("B660M-A D4"): without the brand it counts only when it is the whole field. A "d8u" counts as
    a word of its own ("ROMED8U-2T" is a mainboard)."""
    from backend.hardware.storage import says_model

    branded = any(k in board for k in ("zettlab", "zettos", "zettbox"))
    return lambda field, model: (
        says_model(field, branded, model)
        if model.endswith("u")
        else field.strip() == model or (branded and model in field)
    )


def _is_zettlab(product: str, board: str, sku: str, family: str, vendor: str, dt_text: str) -> bool:
    """Whether the board's own fields (in lower case) or its device tree say this is a Zettlab."""
    dmi = f"{product} {board} {sku} {family} {vendor}"
    names = _model_names(dmi)
    return (
        any(k in f"{dmi} {dt_text}" for k in ("zettlab", "zettos", "zettbox", "wy110", "wy120", "wy140"))
        or any(k in dmi for k in ("d4 ultra", "d4 pro", "d6 ultra", "d6 pro", "d8 ultra"))
        or any(names(field, model) for field in (product, board, sku) for model in ("d4", "d6", "d4u", "d6u", "d8u"))
        or (any(k in dt_text for k in ("rk3588", "rockchip")) and any(k in dt_text for k in ("d4", "d6", "d8")))
    )


_PROFILES = ("compact_dual", "tower_desktop", "rackmount_backplane", "custom")
_CASES = {
    "compact_dual": "COMPACT DUAL",
    "tower_desktop": "DESKTOP TOWER",
    "rackmount_backplane": "ENTERPRISE RACK",
}
_KNOWN_BAYS = {"ZETTLAB D4": 4, "ZETTLAB D6": 6, "ZETTLAB D6U": 6, "ZETTLAB D8U": 8}


def _layout(configured: str, chassis_model: str | None, drives: int) -> tuple[str, int]:
    """(profile, number of bays) where nobody set the number: a known machine's own, else by its drives.
    A PC without a known name has room for four at least."""
    known = _KNOWN_BAYS.get(chassis_model or "")
    if configured in _PROFILES:
        profile = configured
    elif known or (drives <= 2 and not chassis_model) or 2 < drives <= 6:
        profile = "tower_desktop"
    else:
        profile = "compact_dual" if drives <= 2 else "rackmount_backplane"
    if known:
        return profile, known
    sizes = {"compact_dual": (2,), "tower_desktop": (4, 6)}.get(profile, (8, 12, 24))
    return profile, next((n for n in sizes if drives <= n), drives)


def _highest_slot_in_use(mappings: list[dict[str, Any]], drives: list[PhysicalDiskRecord]) -> int:
    """The highest bay someone put a drive in that is there now: never fewer bays than that are shown,
    or the drive would be missing from the picture."""
    there = {i for r in drives for i in (r.canonical_id, r.dev_name, r.serial) if i and i != "Unknown"}
    return max((m.get("slot_index") or 0 for m in mappings if m.get("canonical_id") in there), default=0)


def _other_maker(product: str, board: str, vendor: str) -> str | None:
    """The name of a machine of the other makers Kiboto knows, from what its board says."""
    prod, text, maker = product.lower(), f"{product} {board}".lower(), vendor.lower()
    if "wtr" in prod or "aoostar" in maker:
        return f"AOOSTAR WTR ({product})" if product else "AOOSTAR WTR"
    if "ugreen" in maker or any(k in text for k in ("dxp", "ugreen")):
        return f"UGREEN DXP ({product.upper()})" if product else "UGREEN DXP"
    if "minisforum" in maker or any(k in text for k in ("ms-01", "ms-a1", "minisforum")):
        return f"MINISFORUM ({product.upper()})" if product else "MINISFORUM NAS"
    return None


def machine_names() -> dict[str, Any]:
    """What the pages and reports call this machine: its slug, its name, and whether that name is a
    known model. The slug alone does not say so: it has no word for another maker's machine, and an
    Aoostar shares the D4's."""
    from backend.hardware.storage import detect_chassis_model, get_chassis_friendly_name

    slug = detect_chassis_model()
    maker = _other_maker(
        ChassisEngine._read_dmi_product_name(),
        ChassisEngine._read_dmi_field("board_name"),
        ChassisEngine._read_dmi_sys_vendor(),
    )
    return {
        "chassis": slug,
        "chassis_label": maker or get_chassis_friendly_name(slug),
        "chassis_known": bool(maker) or slug != "generic",
    }


class ChassisEngine:
    _BAY_MAP_LOCK = threading.Lock()

    """
    Parametric, responsive hardware chassis manager.
    Eliminates fixed D4/D6/D8 assumptions and enables drag-and-drop bay slot mapping.
    """

    @classmethod
    def _read_dmi_field(cls, field: str) -> str:
        for base in (HOST_SYS, "/sys", "/host/sys"):
            dmi_path = os.path.join(base, "class/dmi/id", field)
            if os.path.exists(dmi_path):
                try:
                    with open(dmi_path) as f:
                        return f.read().strip()
                except Exception:
                    ignored("backend.hardware.chassis.ChassisEngine._read_dmi_field")
        return ""

    @classmethod
    def _read_dmi_product_name(cls) -> str:
        prod = cls._read_dmi_field("product_name")
        if not prod:
            try:
                from backend.hardware.storage import _read_dt_text

                prod = _read_dt_text("model")
            except Exception:
                ignored("backend.hardware.chassis.ChassisEngine._read_dmi_product_name")
        return prod

    @classmethod
    def _read_dmi_sys_vendor(cls) -> str:
        return cls._read_dmi_field("sys_vendor")

    @classmethod
    def detect_hardware_features(cls) -> dict[str, Any]:
        """
        Detects whether running platform has custom hardware peripherals:
        Physical LCD Screen, Front Panel COPY Button, SD/TF Card slot, MCU ARGB Lightbar.
        Distinguishes custom appliances (e.g. Zettlab D6U/D8/D4, Aoostar WTR) from generic PCs/servers/VMs.
        """
        vendor = cls._read_dmi_sys_vendor().lower()
        product = cls._read_dmi_product_name().lower()
        board = cls._read_dmi_field("board_name").lower()
        sku = cls._read_dmi_field("product_sku").lower()
        family = cls._read_dmi_field("product_family").lower()

        dt_text = ""
        try:
            from backend.hardware.storage import _read_dt_text

            dt_text = f"{_read_dt_text('model')} {_read_dt_text('compatible')}".lower().strip()
        except Exception:
            ignored("backend.hardware.chassis.ChassisEngine.detect_hardware_features")

        dmi_combined = f"{product} {board} {sku} {family} {vendor} {dt_text}"

        # Check for known custom hardware brands / models
        is_zettlabs = _is_zettlab(product, board, sku, family, vendor, dt_text)
        if not is_zettlabs:
            try:
                from backend.hardware.unraid import read_unraid_status

                u_status = read_unraid_status()
                if u_status and u_status.get("available"):
                    u_model = (u_status.get("model") or "").lower()
                    if any(k in u_model for k in ("zettlab", "zettos", "wy110", "wy120", "wy140")):
                        is_zettlabs = True
            except Exception:
                ignored("backend.hardware.chassis.ChassisEngine.detect_hardware_features")
        is_ugreen = bool("ugreen" in vendor or any(k in dmi_combined for k in ("dxp", "ugos", "ugreen")))
        is_minisforum = bool("minisforum" in vendor or any(k in dmi_combined for k in ("ms-01", "ms-a1", "minisforum")))
        is_custom_appliance = bool(
            is_zettlabs
            or "aoostar" in vendor
            or any(k in dmi_combined for k in ("wtr", "r1"))
            or is_ugreen
            or is_minisforum
        )

        # LCD Framebuffer detection
        from backend.hardware.screen import is_auxiliary_lcd_present

        has_lcd = is_auxiliary_lcd_present()

        lcd_resolution = cls._read_lcd_resolution(has_lcd)

        # MCU / ARGB serial controller
        from backend.hardware.led import find_led_port

        led_port = find_led_port()
        has_mcu = bool(led_port is not None)

        # Physical COPY button: on Zettlab appliances it's mapped to MMIO /dev/mem
        has_copy_button = is_custom_appliance

        has_sd_slot = cls._detect_sd_slot(is_custom_appliance)

        # Unified custom hardware flag
        has_custom_hardware = bool(has_lcd or has_mcu or has_copy_button or has_sd_slot or is_custom_appliance)

        return {
            "sys_vendor": cls._read_dmi_sys_vendor(),
            "product_name": cls._read_dmi_product_name(),
            "is_zettlabs": is_zettlabs,
            "is_custom_appliance": is_custom_appliance,
            "has_lcd": has_lcd,
            "has_mcu": has_mcu,
            "has_copy_button": has_copy_button,
            "has_sd_slot": has_sd_slot,
            "has_custom_hardware": has_custom_hardware,
            "lcd_resolution": lcd_resolution,
        }

    @staticmethod
    def _read_lcd_resolution(has_lcd: bool) -> dict[str, Any]:
        """Discovers framebuffer resolution and stride when an auxiliary LCD is attached."""
        display_w, display_h, stride = 640, 172, 704
        if has_lcd:
            for base in (
                os.path.join(HOST_SYS, "class/graphics/fb0") if HOST_SYS else None,
                "/host/sys/class/graphics/fb0",
                "/sys/class/graphics/fb0",
            ):
                if not base or not os.path.exists(base):
                    continue
                v_path = os.path.join(base, "virtual_size")
                s_path = os.path.join(base, "stride")
                if os.path.exists(v_path):
                    try:
                        with open(v_path, encoding="utf-8", errors="replace") as f:
                            parts = [int(x.strip()) for x in f.read().split(",") if x.strip()]
                            if len(parts) == 2 and parts[0] > 0 and parts[1] > 0:
                                display_w, display_h = max(parts), min(parts)
                    except Exception:
                        ignored("backend.hardware.chassis.ChassisEngine.detect_hardware_features")
                if os.path.exists(s_path):
                    try:
                        with open(s_path, encoding="utf-8", errors="replace") as f:
                            s_val = int(f.read().strip())
                            if s_val > 0:
                                stride = s_val
                    except Exception:
                        ignored("backend.hardware.chassis.ChassisEngine.detect_hardware_features")
        return {
            "width": display_w,
            "height": display_h,
            "stride": stride,
            "spec": f"{display_w} × {display_h} IPS" if has_lcd else "N/A",
        }

    @staticmethod
    def _detect_sd_slot(is_custom_appliance: bool) -> bool:
        """Detects whether the chassis exposes an SD or TF card slot."""
        if is_custom_appliance:
            return True
        try:
            from backend.hardware.media_slots import read_media_slots

            slots = read_media_slots()
            return bool(
                slots.get("sd", {}).get("dev")
                or slots.get("sd", {}).get("size", 0) > 0
                or slots.get("tf", {}).get("dev")
                or slots.get("tf", {}).get("size", 0) > 0
            )
        except Exception:
            ignored("backend.hardware.chassis.ChassisEngine.detect_hardware_features")
            return False

    @staticmethod
    def _base_disk_token(token: str) -> set[str]:
        """Normalizes a disk/partition path or by-id name to whole-disk identifiers."""
        out: set[str] = set()
        if not token:
            return out
        for candidate in (token, os.path.realpath(token) if token.startswith("/") else ""):
            if not candidate:
                continue
            out.add(candidate)
            base = os.path.basename(candidate)
            out.add(base)
            no_part = re.sub(r"-part\d+$", "", base)
            out.add(no_part)
            m_nvme = re.fullmatch(r"(nvme\d+n\d+|mmcblk\d+)p\d+", no_part)
            if m_nvme:
                out.add(m_nvme.group(1))
            m_sd = re.fullmatch(r"(sd[a-z]+|vd[a-z]+)\d+", no_part)
            if m_sd:
                out.add(m_sd.group(1))
        return out

    @classmethod
    def _pool_member_refs(cls) -> set[str]:
        """Zero-wake set of pool disk paths/basenames (with partition suffixes normalized)."""
        from backend.hardware.pal import pool_registry

        refs: set[str] = set()
        try:
            for row in pool_registry.load():
                for raw in row.get("disks") or []:
                    token = str(raw or "").strip()
                    if token:
                        refs.update(cls._base_disk_token(token))
        except (OSError, ValueError, RuntimeError):
            ignored("backend.hardware.chassis.ChassisEngine._pool_member_refs")
        return refs

    @staticmethod
    def _has_sysfs_holders(dev_name: str) -> bool:
        """Zero-wake check for active dm/LUKS/mdadm/LVM/pool holders under /sys/block/<dev>."""
        sys_root = HOST_SYS if os.path.exists(HOST_SYS) else "/sys"
        dev_dir = os.path.join(sys_root, "block", dev_name)
        if not os.path.isdir(dev_dir):
            return False
        holder_dirs = [os.path.join(dev_dir, "holders")]
        try:
            for entry in os.listdir(dev_dir):
                if entry.startswith(dev_name) and entry[len(dev_name) :].isdigit():
                    holder_dirs.append(os.path.join(dev_dir, entry, "holders"))
        except OSError:
            ignored("backend.hardware.chassis.ChassisEngine._has_sysfs_holders")
        for hdir in holder_dirs:
            if os.path.isdir(hdir):
                try:
                    if os.listdir(hdir):
                        return True
                except OSError:
                    ignored("backend.hardware.chassis.ChassisEngine._has_sysfs_holders")
        return False

    @classmethod
    def _bay_disk(cls, d: PhysicalDiskRecord, pool_refs: set[str] | None = None) -> dict[str, Any]:
        """A drive in a bay, with its last temperature and health from memory (no drive is read)."""
        from backend.hardware.pal import drive_hotswap

        cached_temp, cached_health = Z_STATE.cached_smart_data.get(d.dev_name, (None, "ok"))
        refs = pool_refs if pool_refs is not None else set()
        in_pool = bool(
            d.mountpoints
            or cls._has_sysfs_holders(d.dev_name)
            or d.dev_name in refs
            or d.dev_path in refs
            or (d.by_id_path and (d.by_id_path in refs or os.path.basename(d.by_id_path) in refs))
            or d.canonical_id in refs
        )
        return {
            "dev": d.dev_name,
            "canonical_id": d.canonical_id,
            "model": d.model,
            "serial": d.serial,
            "vendor": d.vendor,
            "transport": d.transport,
            "controller_driver": d.controller_driver,
            "size_bytes": d.size_bytes,
            "size_formatted": d.size_formatted,
            "role": d.role,
            "temp": cached_temp,
            "health": cached_health,
            "standby": cached_health == "standby",
            "hotplug": bool(d.hotplug),
            "hot_swap": bool(drive_hotswap.hot_swap_said(d.dev_name)),
            "in_pool": in_pool,
            "port_path": d.port_path,
            "is_nvme": False,
        }

    @classmethod
    def _match_user_mappings(
        cls,
        user_mappings: list[dict[str, Any]],
        hdds: list[PhysicalDiskRecord],
        cfg: dict[str, Any],
    ) -> tuple[dict[int, dict[str, Any]], set[str]]:
        disk_by_canonical = {r.canonical_id: r for r in hdds}
        disk_by_dev = {r.dev_name: r for r in hdds}
        disk_by_serial = {r.serial: r for r in hdds if r.serial and r.serial != "Unknown"}
        slot_map: dict[int, dict[str, Any]] = {}
        assigned_canonical: set[str] = set()
        for m in user_mappings:
            slot_idx = m.get("slot_index")
            cid = m.get("canonical_id")
            if not slot_idx or not cid:
                continue
            matched = disk_by_canonical.get(cid) or disk_by_dev.get(cid) or disk_by_serial.get(cid)
            if matched:
                slot_map[slot_idx] = {"disk": matched, "custom_label": m.get("custom_label")}
                assigned_canonical.add(matched.canonical_id)
        cls._inherit_vacated_ports(user_mappings, hdds, slot_map, assigned_canonical, cfg)
        return slot_map, assigned_canonical

    @classmethod
    def _inherit_vacated_ports(
        cls,
        user_mappings: list[dict[str, Any]],
        hdds: list[PhysicalDiskRecord],
        slot_map: dict[int, dict[str, Any]],
        assigned_canonical: set[str],
        cfg: dict[str, Any],
    ) -> None:
        """When a mapped drive is gone and an unassigned drive sits on the exact same physical port,
        inherit that bay slot automatically and persist the updated mapping."""
        port_groups: dict[str, list[PhysicalDiskRecord]] = {}
        for d in hdds:
            if d.canonical_id not in assigned_canonical and d.port_path:
                port_groups.setdefault(d.port_path, []).append(d)
        updated = False
        for m in user_mappings:
            slot_idx = m.get("slot_index")
            port = m.get("port_path")
            if not slot_idx or slot_idx in slot_map or not port:
                continue
            candidates = [d for d in port_groups.get(port, []) if d.canonical_id not in assigned_canonical]
            if len(candidates) != 1:
                continue
            replacement = candidates[0]
            slot_map[slot_idx] = {"disk": replacement, "custom_label": m.get("custom_label")}
            assigned_canonical.add(replacement.canonical_id)
            m["canonical_id"] = replacement.canonical_id
            updated = True
        if updated and os.path.exists(CHASSIS_MAP_FILE):
            with cls._BAY_MAP_LOCK:
                try:
                    fresh = cls.load_bay_mapping_config()
                    fresh_mappings = fresh.get("mappings") or []
                    by_slot = {
                        m.get("slot_index"): m.get("canonical_id")
                        for m in user_mappings
                        if m.get("slot_index") in slot_map
                    }
                    changed = False
                    for fm in fresh_mappings:
                        sidx = fm.get("slot_index")
                        if sidx in by_slot and fm.get("canonical_id") != by_slot[sidx]:
                            if fm.get("port_path") == next(
                                (u.get("port_path") for u in user_mappings if u.get("slot_index") == sidx), None
                            ):
                                fm["canonical_id"] = by_slot[sidx]
                                changed = True
                    if changed:
                        atomic_write_json(CHASSIS_MAP_FILE, fresh)
                except OSError:
                    ignored("backend.hardware.chassis.ChassisEngine._inherit_vacated_ports")

    @classmethod
    def load_bay_mapping_config(cls) -> dict[str, Any]:
        if os.path.exists(CHASSIS_MAP_FILE):
            try:
                with open(CHASSIS_MAP_FILE) as f:
                    return json.load(f)
            except Exception as e:
                logger.debug(f"[ChassisEngine] Failed reading {CHASSIS_MAP_FILE}: {e}")
        return {"profile": "auto", "total_bays": None, "mappings": []}

    @classmethod
    def get_chassis_status(cls) -> dict[str, Any]:
        """
        Synthesizes active physical disks, user slot mappings, and hardware chassis status.
        """
        records: list[PhysicalDiskRecord] = DiskDiscoveryHAL.discover_physical_disks()
        hdds = [
            r
            for r in records
            if r.transport not in ("nvme", "usb", "mmc")
            and not r.dev_name.startswith(("nvme", "mmcblk", "loop", "ram", "zram"))
            and r.role != "os"
            and not r.removable
        ]
        nvmes = [r for r in records if r.transport == "nvme" or r.dev_name.startswith("nvme")]

        cfg = cls.load_bay_mapping_config()
        configured_profile = cfg.get("profile", "auto")
        configured_total_bays = cfg.get("total_bays")
        user_mappings: list[dict[str, Any]] = cfg.get("mappings", [])

        # 1. Determine Friendly Chassis Model Label & Hardware Brand
        raw_prod = cls._read_dmi_product_name()
        dmi_prod = raw_prod.lower()
        dmi_board = cls._read_dmi_field("board_name").lower()
        dmi_sku = cls._read_dmi_field("product_sku").lower()
        vendor_lower = cls._read_dmi_sys_vendor().lower()

        dt_model = ""
        try:
            from backend.hardware.storage import _read_dt_text

            dt_model = f"{_read_dt_text('model')} {_read_dt_text('compatible')}".lower().strip()
        except Exception:
            ignored("backend.hardware.chassis.ChassisEngine.get_chassis_status")

        names = _model_names(f"{vendor_lower} {dmi_prod} {dmi_board}")
        # Check explicit product name first, then fallback to board/sku/dt
        if (
            names(dmi_prod, "d4")
            or "wy110" in dmi_prod
            or "wy110" in dt_model
            or ("d4" in dt_model and any(k in dt_model for k in ("zettlab", "rk3588", "rockchip", "zettos")))
            or names(dmi_prod, "d4u")
            or any(k in dmi_prod for k in ("d4 ultra", "d4 pro"))
        ):
            chassis_model = "ZETTLAB D4"
            friendly_label = "Zettlab D4 (4-Bay)"
        elif (
            names(dmi_prod, "d8u")
            or "d8 ultra" in dmi_prod
            or "wy140" in dmi_prod
            or "wy140" in dt_model
            or (
                ("d8u" in dt_model or "d8 ultra" in dt_model)
                and any(k in dt_model for k in ("zettlab", "rk3588", "rockchip", "zettos"))
            )
        ):
            chassis_model = "ZETTLAB D8U"
            friendly_label = "Zettlab D8 Ultra (8-Bay)"
        elif (
            names(dmi_prod, "d6")
            or "wy120" in dmi_prod
            or "wy120" in dt_model
            or ("d6" in dt_model and any(k in dt_model for k in ("zettlab", "rk3588", "rockchip", "zettos")))
            or names(dmi_prod, "d6u")
            or any(k in dmi_prod for k in ("d6 ultra", "d6 pro"))
        ):
            is_d8u = len(hdds) > 6
            if not is_d8u:
                try:
                    from backend.hardware.unraid import read_unraid_status

                    u_status = read_unraid_status()
                    if u_status and u_status.get("available"):
                        u_model = (u_status.get("model") or "").lower()
                        if any(k in u_model for k in ("d8u", "d8 ultra", "nas-8", "8-bay", "d8")):
                            is_d8u = True
                except Exception:
                    ignored("backend.hardware.chassis.ChassisEngine.get_chassis_status")
            if is_d8u:
                chassis_model = "ZETTLAB D8U"
                friendly_label = "Zettlab D8 Ultra (8-Bay)"
            else:
                chassis_model = "ZETTLAB D6"
                friendly_label = "Zettlab D6 Ultra (6-Bay)"
        elif "wy110" in dmi_board or "wy110" in dmi_sku or names(dmi_board, "d4") or names(dmi_sku, "d4"):
            chassis_model = "ZETTLAB D4"
            friendly_label = "Zettlab D4 (4-Bay)"
        elif "wy140" in dmi_board or "wy140" in dmi_sku or names(dmi_board, "d8u") or names(dmi_sku, "d8u"):
            chassis_model = "ZETTLAB D8U"
            friendly_label = "Zettlab D8 Ultra (8-Bay)"
        elif "wy120" in dmi_board or "wy120" in dmi_sku or names(dmi_board, "d6") or names(dmi_sku, "d6"):
            is_d8u = len(hdds) > 6
            if not is_d8u:
                try:
                    from backend.hardware.unraid import read_unraid_status

                    u_status = read_unraid_status()
                    if u_status and u_status.get("available"):
                        u_model = (u_status.get("model") or "").lower()
                        if any(k in u_model for k in ("d8u", "d8 ultra", "nas-8", "8-bay", "d8")):
                            is_d8u = True
                except Exception:
                    ignored("backend.hardware.chassis.ChassisEngine.get_chassis_status")
            if is_d8u:
                chassis_model = "ZETTLAB D8U"
                friendly_label = "Zettlab D8 Ultra (8-Bay)"
            else:
                chassis_model = "ZETTLAB D6"
                friendly_label = "Zettlab D6 Ultra (6-Bay)"
        else:
            chassis_model = friendly_label = _other_maker(raw_prod, dmi_board, vendor_lower)

        if not chassis_model:
            try:
                from backend.hardware.storage import detect_chassis_model

                det_slug = detect_chassis_model()
                if det_slug == "d4":
                    chassis_model = "ZETTLAB D4"
                    friendly_label = "Zettlab D4 (4-Bay)"
                elif det_slug == "d8u":
                    chassis_model = "ZETTLAB D8U"
                    friendly_label = "Zettlab D8 Ultra (8-Bay)"
                elif det_slug == "d6u":
                    chassis_model = "ZETTLAB D6"
                    friendly_label = "Zettlab D6 Ultra (6-Bay)"
            except Exception:
                ignored("backend.hardware.chassis.ChassisEngine.get_chassis_status")

        # 2. Determine Profile & Total Bays
        profile, total_bays = _layout(configured_profile, chassis_model, len(hdds))
        if configured_total_bays and configured_total_bays >= 1:
            total_bays = configured_total_bays
        total_bays = max(total_bays, _highest_slot_in_use(user_mappings, hdds))

        known = bool(chassis_model)  # else only general words for its kind of case, in English
        if not known:
            chassis_model = friendly_label = f"{_CASES.get(profile, 'STORAGE ENCLOSURE')} ({total_bays}-BAY)"

        # 3-4. Map Disks to Bays (explicit user mappings, then physical-port inheritance)
        slot_map, assigned_canonical = cls._match_user_mappings(user_mappings, hdds, cfg)
        pool_refs = cls._pool_member_refs()
        # Auto-assign remaining disks sequentially to unmapped vacant slots
        unassigned_hdds = [d for d in hdds if d.canonical_id not in assigned_canonical]
        next_unassigned_idx = 0

        bays: list[dict[str, Any]] = []
        for slot in range(1, total_bays + 1):
            if slot in slot_map:
                entry = slot_map[slot]
                d = entry["disk"]
                custom_label = entry["custom_label"]
            elif next_unassigned_idx < len(unassigned_hdds):
                d = unassigned_hdds[next_unassigned_idx]
                next_unassigned_idx += 1
                custom_label = None
            else:
                d = None
                custom_label = None

            if d:
                bays.append(
                    {
                        "slot_index": slot,
                        "is_populated": True,
                        "custom_label": custom_label,
                        "mapped": slot in slot_map,  # False: put here by guess (SET-22, Storage decision 4 a)
                        "disk": cls._bay_disk(d, pool_refs),
                    }
                )
            else:
                bays.append(
                    {
                        "slot_index": slot,
                        "is_populated": False,
                        "custom_label": custom_label,
                        "disk": None,
                    }
                )

        # 5. Motherboard M.2 NVMe Slots
        nvme_slots: list[dict[str, Any]] = []
        for idx, nv in enumerate(nvmes, start=1):
            cached_temp, cached_health = Z_STATE.cached_smart_data.get(nv.dev_name, (None, "ok"))
            nvme_slots.append(
                {
                    "slot_index": idx,
                    "disk": {
                        "dev": nv.dev_name,
                        "canonical_id": nv.canonical_id,
                        "model": nv.model,
                        "serial": nv.serial,
                        "vendor": nv.vendor,
                        "transport": nv.transport,
                        "controller_driver": nv.controller_driver,
                        "size_bytes": nv.size_bytes,
                        "size_formatted": nv.size_formatted,
                        "role": nv.role,
                        "temp": cached_temp,
                        "health": cached_health,
                        "standby": False,
                        "is_nvme": True,
                    },
                }
            )

        from backend import runtime

        return {
            "profile": profile,
            "total_bays": total_bays,
            "managed": bool(runtime.managed_host()),
            "chassis_model": chassis_model,
            "chassis_label": friendly_label,
            "chassis_known": known,
            "bays": bays,
            "nvme_slots": nvme_slots,
            "available_drives": [
                {
                    "dev": r.dev_name,
                    "canonical_id": r.canonical_id,
                    "model": r.model,
                    "serial": r.serial,
                    "size_formatted": r.size_formatted,
                    "is_rotational": r.is_rotational,
                }
                for r in hdds
            ],
        }

    @classmethod
    def save_bay_mapping(cls, req: ChassisBayMapRequest) -> dict[str, Any]:
        """
        Persists user custom chassis profile and bay slot ordering.
        """
        records = DiskDiscoveryHAL.discover_physical_disks()
        port_lookup: dict[str, str] = {}
        for r in records:
            if not r.port_path:
                continue
            for key in (r.canonical_id, r.dev_name, r.serial):
                if key and key != "Unknown":
                    port_lookup[key] = r.port_path
        dumped: list[dict[str, Any]] = []
        for m in req.mappings:
            row = m.model_dump()
            if not row.get("port_path") and row.get("canonical_id") in port_lookup:
                row["port_path"] = port_lookup[row["canonical_id"]]
            dumped.append(row)
        payload = {
            "profile": req.profile,
            "total_bays": req.total_bays,
            "mappings": dumped,
        }
        with cls._BAY_MAP_LOCK:
            atomic_write_json(CHASSIS_MAP_FILE, payload)
        return {
            "success": True,
            "message": "Chassis bay mapping updated successfully",
            "config": payload,
        }

    @classmethod
    def get_appliance_bridge_status(cls) -> dict[str, Any]:
        """Discovers active hardware bridges for specialized NAS platforms."""
        features = cls.detect_hardware_features()
        vendor = features.get("sys_vendor", "").lower()
        product = features.get("product_name", "").lower()

        is_ugreen = "ugreen" in vendor or "dxp" in product
        is_aoostar = "aoostar" in vendor or "wtr" in product
        is_zettlabs = features.get("is_zettlabs", False)
        is_cwwk = any(k in vendor or k in product for k in ("cwwk", "topton", "nas-"))

        return {
            "appliance_detected": features.get("is_custom_appliance", False),
            "platform_bridges": {
                "zettlabs": {
                    "active": is_zettlabs,
                    "subsystems": ["lcd_fb0", "mcu_argb", "mmio_copy_button"],
                },
                "aoostar": {
                    "active": is_aoostar,
                    "subsystems": ["lcd_portrait", "fan_pwm_dual_zone"],
                },
                "ugreen": {
                    "active": is_ugreen,
                    "subsystems": ["bay_led_indicators", "it87_ec_fan_curves", "pwr_button_monitor"],
                },
                "cwwk_topton": {
                    "active": is_cwwk,
                    "subsystems": ["multi_nic_fans", "superio_nct6775_pwm"],
                },
            },
        }

    @classmethod
    def set_ugreen_bay_led(cls, slot: int, state: str = "on") -> bool:
        """Controls Ugreen DXP front drive bay indicator LEDs via sysfs."""
        val = "1" if state.lower() in ("on", "1", "blink") else "0"
        for base in [HOST_SYS, "/sys", "/host/sys"]:
            if not base or not os.path.exists(base):
                continue
            led_path = os.path.join(base, f"class/leds/ugreen::disk{slot}/brightness")
            if os.path.exists(led_path):
                try:
                    with open(led_path, "w") as f:
                        f.write(f"{val}\n")
                    return True
                except Exception:
                    ignored("backend.hardware.chassis.ChassisEngine.set_ugreen_bay_led")
        return False
