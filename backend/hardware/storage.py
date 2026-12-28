import json
import os
import re
import shutil
import time

from backend.config import DASH_LAYOUT_FILE, HOST_PROC, HOST_SYS, POOL_PATH, logger
from backend.fsutil import SETTINGS_RECHECK_SECS, read_json_cached
from backend.hardware.disks import _discover_disks
from backend.ignored_errors import ignored
from backend.state import Z_STATE

POOLS_CACHE_SECS = 30.0
_POOLS_CACHE: dict = {"at": 0.0, "pools": None, "adapter": None}


def _cached_pools(adapter):
    """The pool list for the dashboard total, read at most every 30 s: on ZFS hosts each read
    forks zpool and zfs several times, and the totals change slowly (PERF-7)."""
    from backend.hardware.pal_storage import cached_list_pools

    now = time.monotonic()
    c = _POOLS_CACHE
    if c["pools"] is not None and c["adapter"] is adapter and now - c["at"] < POOLS_CACHE_SECS:
        return c["pools"]
    pools = cached_list_pools(adapter, ttl=POOLS_CACHE_SECS)
    c.update(at=now, pools=pools, adapter=adapter)
    return pools


def read_storage():
    try:
        total_gb = 0.0
        used_gb = 0.0
        pct = 0
        engine = "Btrfs / OpenZFS"

        try:
            from backend.hardware.pal_storage import (
                PlatformType,
                StoragePlatformDetector,
                get_storage_platform,
            )

            pt = StoragePlatformDetector.detect()
            if pt == PlatformType.UNRAID:
                engine = "Unraid (md/shfs)"
            elif pt == PlatformType.TRUENAS:
                engine = "OpenZFS"
            elif pt == PlatformType.PROXMOX:
                engine = "ZFS / LVM-Thin"
            elif pt == PlatformType.FYGOOS:
                engine = "FygoOS Storage Engine"
            elif pt == PlatformType.ZETTOS:
                engine = "ZettOS (ZFS / Btrfs Hybrid)"
            elif pt == PlatformType.UGOS:
                engine = "UGOS (mdadm / LVM / Btrfs)"
            elif pt == PlatformType.GENERIC_OBSERVER:
                engine = "Observer Telemetry Engine"
            else:
                engine = "Btrfs Native Subvolumes"

            adapter = get_storage_platform()
            pools = _cached_pools(adapter)
            # Filter real storage data pools (exclude OS boot / eMMC)
            data_pools = [
                p for p in pools if p.total_bytes > 0 and getattr(p, "pool_type", "") != "os_boot" and p.id != "os_boot"
            ]
            if data_pools:
                total_bytes = sum(p.total_bytes for p in data_pools)
                used_bytes = sum(p.used_bytes for p in data_pools)
                total_gb = total_bytes / 1e9
                used_gb = used_bytes / 1e9
                pct = round(100 * used_bytes / total_bytes) if total_bytes > 0 else 0
        except Exception as e:
            logger.debug("[read_storage] PAL storage inspection fallback: %s", e)

        if total_gb <= 0.0:
            u = shutil.disk_usage(POOL_PATH if os.path.exists(POOL_PATH) else "/")
            total_gb = u.total / 1e9
            used_gb = u.used / 1e9
            pct = round(100 * u.used / u.total) if u.total else 0

        def fmt(g):
            return f"{g / 1000:.0f}TB" if g >= 1000 else f"{g:.0f}GB"

        return {"used": fmt(used_gb), "total": fmt(total_gb), "pct": pct, "engine": engine}
    except Exception:
        return {"used": "0GB", "total": "0GB", "pct": 0, "engine": "Btrfs / OpenZFS"}


def read_uptime():
    try:
        with open(os.path.join(HOST_PROC, "uptime")) as f:
            secs = float(f.read().split()[0])
        h = int(secs // 3600)
        m = int((secs % 3600) // 60)
        return f"{h // 24}d {h % 24}h" if h >= 24 else f"{h}h {m}m"
    except Exception:
        return "?"


def get_chassis_friendly_name(slug_or_model: str) -> str:
    """Returns a polished human-readable chassis name from a model slug or identifier."""
    if not slug_or_model:
        return "Standard / DIY Enclosure"
    s = str(slug_or_model).strip().lower()
    if s in ("generic", "diy"):
        return "Standard / DIY Enclosure"
    if any(k in s for k in ("d8u", "d8 ultra", "wy140", "nas-8", "8-bay", "d8")):
        return "Zettlab D8 Ultra (8-Bay)"
    if any(k in s for k in ("d6u", "d6 ultra", "wy120", "nas-6", "6-bay", "d6")):
        return "Zettlab D6 Ultra (6-Bay)"
    if any(k in s for k in ("d4", "wy110", "nas-4", "4-bay")):
        return "Zettlab D4 (4-Bay)"
    if "aoostar" in s or "wtr" in s:
        return "AOOSTAR WTR Enclosure"
    if "ugreen" in s or "dxp" in s:
        return "UGREEN DXP NAS"
    if "minisforum" in s:
        return "MINISFORUM NAS"
    if "tower" in s:
        return "Desktop Tower NAS"
    if "rack" in s:
        return "Enterprise Rackmount NAS"
    return slug_or_model.upper() if len(slug_or_model) <= 4 else slug_or_model


def says_model(text: str, branded: bool, *codes: str) -> bool:
    """Whether a board's text holds one of these model codes. As a word of its own: "X570D4U" and
    "ROMED8U-2T" are mainboards, not a D4U and a D8U. On a machine that names the maker, anywhere."""
    return any(branded and c in text or re.search(rf"(?<![a-z0-9]){re.escape(c)}(?![a-z0-9])", text) for c in codes)


def _read_dmi_text(field: str) -> str:
    bases = [HOST_SYS, "/sys", "/host/sys"]
    for base in bases:
        if not base:
            continue
        p = os.path.join(base, "class/dmi/id", field)
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    content = f.read().strip()
                    if content and content.lower() != "default string":
                        return content
            except Exception:
                ignored("backend.hardware.storage._read_dmi_text")
    return ""


def _read_dt_text(field: str = "model") -> str:
    candidates = [
        os.path.join(HOST_PROC, "device-tree", field) if HOST_PROC else None,
        os.path.join("/proc/device-tree", field),
        os.path.join("/host/proc/device-tree", field),
        os.path.join(HOST_SYS, "firmware/devicetree/base", field) if HOST_SYS else None,
        os.path.join("/sys/firmware/devicetree/base", field),
        os.path.join("/host/sys/firmware/devicetree/base", field),
    ]
    for p in candidates:
        if p and os.path.exists(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    content = f.read().replace("\x00", " ").strip()
                    if content and content.lower() != "default string":
                        return content
            except Exception:
                ignored("backend.hardware.storage._read_dt_text")
    return ""


def _count_physical_bay_disks(*, suppress_errors: bool = True) -> int:
    """Count internal non-OS bay disks (excluding NVMe, USB, MMC, loop, and RAM devices)."""
    try:
        from backend.hardware.hal import DiskDiscoveryHAL

        records = DiskDiscoveryHAL.discover_physical_disks()
        return len(
            [
                r
                for r in records
                if r.transport not in ("nvme", "usb", "mmc")
                and not r.dev_name.startswith(("nvme", "mmcblk", "loop", "ram", "zram"))
                and r.role != "os"
                and not r.removable
            ]
        )
    except Exception:
        try:
            disks = _discover_disks()
            return len(
                [
                    d
                    for d in disks
                    if not str(d.get("dev", "")).startswith(("nvme", "mmcblk", "loop", "ram", "zram"))
                    and d.get("role") != "os"
                    and d.get("transport") != "mmc"
                ]
            )
        except Exception:
            if not suppress_errors:
                raise
            ignored("backend.hardware.storage.detect_chassis_model")
            return 0


def _unraid_reports_d8u() -> bool:
    """Return True when Unraid status identifies an 8-bay D8U chassis."""
    try:
        from backend.hardware.unraid import read_unraid_status

        u_status = read_unraid_status()
        if u_status and u_status.get("available"):
            u_model = (u_status.get("model") or "").lower()
            return any(k in u_model for k in ("d8u", "d8 ultra", "nas-8", "8-bay", "d8"))
    except Exception:
        ignored("backend.hardware.storage.detect_chassis_model")
    return False


def _match_dt_chassis_model(dt_combined: str, bay_count: int) -> str | None:
    """Identify appliance chassis from ARM64 Device Tree model/compatible strings."""
    if not dt_combined:
        return None
    if any(k in dt_combined for k in ("wy110", "d4 ultra", "d4u", "d4 pro", "nas-4")) or (
        "d4" in dt_combined and any(k in dt_combined for k in ("zettlab", "rk3588", "rockchip", "zettos"))
    ):
        return "d4"
    if any(k in dt_combined for k in ("wy140", "d8 ultra", "d8u", "nas-8")) or (
        "d8u" in dt_combined and any(k in dt_combined for k in ("zettlab", "rk3588", "rockchip", "zettos"))
    ):
        return "d8u"
    if any(k in dt_combined for k in ("wy120", "d6 ultra", "d6u", "d6 pro", "nas-6")) or (
        "d6" in dt_combined and any(k in dt_combined for k in ("zettlab", "rk3588", "rockchip", "zettos"))
    ):
        return "d8u" if (bay_count > 6 or _unraid_reports_d8u()) else "d6u"
    return None


def _match_dmi_chassis_model(
    combined_dmi: str, prod: str, board: str, sku: str, bay_count: int
) -> tuple[str | None, bool]:
    """Identify appliance chassis from DMI fields; returns (model_or_None, always_cache)."""
    is_appliance_vendor = any(k in combined_dmi for k in ("zettlab", "zettos", "aoostar", "zettbox"))
    if (
        any(k in combined_dmi for k in ("wy110", "d4 ultra", "d4 pro", "nas-4", "wtr pro", "wtr-pro"))
        or says_model(combined_dmi, is_appliance_vendor, "d4u")
        or (is_appliance_vendor and any(k in (prod, board, sku) for k in ("d4", "d4u", "wtr", "wtr pro")))
    ):
        return "d4", False
    if (
        any(k in combined_dmi for k in ("wy140", "d8 ultra", "nas-8"))
        or says_model(combined_dmi, is_appliance_vendor, "d8u")
        or (is_appliance_vendor and any(k in (prod, board, sku) for k in ("d8", "d8u", "d8 ultra")))
    ):
        return "d8u", False
    if (
        any(k in combined_dmi for k in ("wy120", "d6 ultra", "d6 pro", "nas-6"))
        or says_model(combined_dmi, is_appliance_vendor, "d6u")
        or (is_appliance_vendor and any(k in (prod, board, sku) for k in ("d6", "d6u", "d6 ultra")))
    ):
        if bay_count > 6:
            return "d8u", False
        if _unraid_reports_d8u():
            return "d8u", True
        return "d6u", True
    return None, False


def _detect_zettlab_d4_by_fans() -> bool:
    """Return True if hwmon exposes pwm1 without pwm2 (single-chassis-fan D4 layout)."""
    pwm1_found = False
    pwm2_found = False
    for base_hwmon in (
        os.path.join(HOST_SYS, "class/hwmon") if HOST_SYS else None,
        "/sys/class/hwmon",
        "/host/sys/class/hwmon",
    ):
        if not base_hwmon or not os.path.exists(base_hwmon):
            continue
        try:
            for h in os.listdir(base_hwmon):
                h_path = os.path.join(base_hwmon, h)
                if os.path.exists(os.path.join(h_path, "pwm1")):
                    pwm1_found = True
                if os.path.exists(os.path.join(h_path, "pwm2")):
                    pwm2_found = True
        except Exception:
            ignored("backend.hardware.storage.detect_chassis_model")
    return pwm1_found and not pwm2_found


def _is_known_appliance() -> bool:
    """Something else on this machine says it is one of the appliances Kiboto knows, though its model
    could not be read: the vendor's own system, or what fans.is_zettlab_appliance accepts."""
    try:
        from backend.hardware.fans import is_zettlab_appliance
        from backend.hardware.pal.base import PlatformType
        from backend.hardware.pal.detect import StoragePlatformDetector

        return is_zettlab_appliance() or StoragePlatformDetector.detect() == PlatformType.ZETTOS
    except (OSError, ValueError, ImportError):
        ignored("backend.hardware.storage._is_known_appliance")
        return False


GENERIC_RECHECK_SECS = 300.0  # "no known machine" is asked again after this; a name found stays


def _kept_model() -> str | None:
    """The model found before. "generic" only for a while: a source can become readable later (the
    host's status file is not there yet when a container starts early), and the name comes then."""
    kept = Z_STATE.cached_chassis_model
    if kept == "generic" and time.monotonic() - Z_STATE.chassis_generic_at >= GENERIC_RECHECK_SECS:
        return None
    return kept


def detect_chassis_model(force: bool = False, allow_fallback: bool = True):
    """The chassis as a slug: d4, d6u or d8u, else "generic".

    A name needs evidence from the machine itself (its board, device tree, vendor system). The number
    of drives and the bays someone set only choose between the models of a machine known to be one of
    them: a home-made PC with four drives is not a Zettlab D4. allow_fallback=False leaves those two
    out, for what drives lights and fans.
    """
    if not force and allow_fallback and (kept := _kept_model()) is not None:
        return kept

    if allow_fallback:
        if detect_chassis_model(allow_fallback=False) == "generic" and not _is_known_appliance():
            Z_STATE.chassis_generic_at = time.monotonic()
            Z_STATE.cached_chassis_model = "generic"
            return "generic"
        try:
            from backend.hardware.chassis import ChassisEngine

            cfg = ChassisEngine.load_bay_mapping_config()
            configured_bays = cfg.get("total_bays")
            configured_profile = cfg.get("profile")
            if configured_bays == 4 or configured_profile == "compact_dual":
                Z_STATE.cached_chassis_model = "d4"
                return "d4"
            if configured_bays == 8:
                Z_STATE.cached_chassis_model = "d8u"
                return "d8u"
            if configured_bays == 6:
                Z_STATE.cached_chassis_model = "d6u"
                return "d6u"
        except Exception as e:
            logger.debug(f"[detect_chassis_model] Bay config check ignored: {e}")

    bay_count = _count_physical_bay_disks(suppress_errors=True)

    prod = _read_dmi_text("product_name").lower()
    board = _read_dmi_text("board_name").lower()
    sku = _read_dmi_text("product_sku").lower()
    family = _read_dmi_text("product_family").lower()
    vendor = _read_dmi_text("sys_vendor").lower()
    board_vendor = _read_dmi_text("board_vendor").lower()
    combined_dmi = f"{prod} {board} {sku} {family} {vendor} {board_vendor}"
    dt_combined = f"{_read_dt_text('model').lower()} {_read_dt_text('compatible').lower()}".strip()

    dt_model = _match_dt_chassis_model(dt_combined, bay_count)
    if dt_model:
        if allow_fallback:
            Z_STATE.cached_chassis_model = dt_model
        return dt_model

    dmi_model, always_cache = _match_dmi_chassis_model(combined_dmi, prod, board, sku, bay_count)
    if dmi_model:
        if allow_fallback or always_cache:
            Z_STATE.cached_chassis_model = dmi_model
        return dmi_model

    is_zettlab_brand = any(
        tok in src
        for tok, src in (
            ("zettlab", vendor),
            ("zettlab", board_vendor),
            ("zettos", family),
            ("zettlab", dt_combined),
            ("zettos", dt_combined),
        )
    )
    if is_zettlab_brand and _detect_zettlab_d4_by_fans():
        if allow_fallback:
            Z_STATE.cached_chassis_model = "d4"
        return "d4"

    if not allow_fallback:
        return "generic"

    count = _count_physical_bay_disks(suppress_errors=False)
    if count > 6:
        Z_STATE.cached_chassis_model = "d8u"
    elif 0 < count <= 4:
        Z_STATE.cached_chassis_model = "d4"
    else:
        Z_STATE.cached_chassis_model = "d6u"
    return Z_STATE.cached_chassis_model


def get_current_layout():
    layout = {
        "order": ["metric-storage", "metric-cpu", "metric-mem", "metric-fans", "metric-net", "metric-disks"],
        "vis": {
            "metric-storage": True,
            "metric-cpu": True,
            "metric-mem": True,
            "metric-fans": True,
            "metric-net": True,
            "metric-disks": True,
        },
        "sizes": {},
        "clock_format": "24",
        "timezone": os.environ.get("TZ") or "UTC",  # the server's zone until the front screen gets its own
        "style": "classic",
        "version": 1,
    }
    loaded = read_json_cached(DASH_LAYOUT_FILE, default=None, max_age=SETTINGS_RECHECK_SECS)
    if isinstance(loaded, dict):
        layout.update(loaded)
        if "style" not in loaded or not loaded["style"]:
            layout["style"] = "classic"
    return layout
