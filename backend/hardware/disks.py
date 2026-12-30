import concurrent.futures
import contextlib
import json
import logging
import os
import re
import subprocess
import threading
import time
from typing import Any, Optional

from backend import drive_health, drive_prediction
from backend.config import (
    DATA_DIR,
    DISKS,
    HDD_CRITICAL_TEMP,
    HDD_WARN_TEMP,
    HOST_DEV,
    HOST_PROC,
    HOST_SYS,
    NVME_CRITICAL_TEMP,
    NVME_WARN_TEMP,
    OS_NVME,
    SHOW_OS_DISK,
    SMART_POLL_INTERVAL_HDD,
    SMART_POLL_INTERVAL_NVME,
    logger,
)
from backend.db import (
    get_latest_smart_test_result,
    get_smart_history_samples,
    get_smart_test_history,
    log_smart_attributes,
    log_smart_metrics,
    log_smart_test_result,
)
from backend.fsutil import atomic_write_json
from backend.hardware import smart_read
from backend.hardware.smart_power import is_standby as is_standby_out
from backend.hardware.smart_power import smartctl_power, virtual_disk
from backend.ignored_errors import ignored
from backend.state import Z_STATE, add_event, event_text

logger = logging.getLogger("Kiboto")

TRENDS_FILE = os.path.join(DATA_DIR, "smart_trends.json")
_VERDICT_ALERT_HOOK: Any = None
_SEND_NOTIFICATION_HOOK: Any = None
_ALERT_TEXT_HOOK: Any = None


def register_verdict_alert_hook(fn: Any) -> None:
    """Register callback fn(dev_name, result, key) called when a drive health verdict is stored."""
    global _VERDICT_ALERT_HOOK
    _VERDICT_ALERT_HOOK = fn


def register_notification_hooks(send_fn: Any, alert_text_fn: Any) -> None:
    """Register notification dispatchers so hardware.disks never imports services.notifications."""
    global _SEND_NOTIFICATION_HOOK, _ALERT_TEXT_HOOK
    _SEND_NOTIFICATION_HOOK = send_fn
    _ALERT_TEXT_HOOK = alert_text_fn


def send_notification(*args: Any, **kwargs: Any) -> Any:
    """Forward SMART failure notifications through the registered notifications hook."""
    if _SEND_NOTIFICATION_HOOK is not None:
        return _SEND_NOTIFICATION_HOOK(*args, **kwargs)
    return None


_smart_trends = None


def _evaluate_smart_trends(dev_name, metrics):
    global _smart_trends

    if _smart_trends is None:
        if os.path.exists(TRENDS_FILE):
            try:
                with open(TRENDS_FILE) as f:
                    _smart_trends = json.load(f)
            except Exception:
                _smart_trends = {}
        else:
            _smart_trends = {}

    baseline = _smart_trends.get(dev_name, {})
    changed = False
    alerts = []

    def check_metric(key, friendly_name, crit=False):
        nonlocal changed
        val = metrics.get(key)
        if val is None or val == 0:  # Ignore missing or 0 values
            return
        base_val = baseline.get(key, 0)
        if val > base_val:
            if (
                base_val > 0
            ):  # Only alert if it's not the first time we see it > 0 to avoid noise on first boot if it was already >0
                alerts.append(f"{friendly_name} increased from {base_val} to {val}")
            baseline[key] = val
            changed = True

    check_metric("realloc", "Reallocated Sectors", crit=True)
    check_metric("pending", "Pending Sectors", crit=True)
    check_metric("offline", "Offline Uncorrectable Sectors", crit=True)
    check_metric("crc", "UDMA CRC Errors")
    check_metric("nvme_media_err", "NVMe Media Errors", crit=True)

    # Check wear specifically (nvme_used)
    used = metrics.get("nvme_used")
    if used is not None:
        base_used = baseline.get("nvme_used", 0)
        if used > base_used:
            # We don't alert on every 1% tick unless it crosses a threshold?
            # Actually, just storing it is fine. Alert if it hits 80, 90, 95
            baseline["nvme_used"] = used
            changed = True

    if changed:
        _smart_trends[dev_name] = baseline
        atomic_write_json(TRENDS_FILE, _smart_trends)
        # growth is judged and alerted by Drive Health's verdicts (REL-7), not here
        for msg in alerts:
            logger.info("[SMART] %s: %s", dev_name, msg)


_DISK_LIST_TTL = 15.0  # seconds


def _discover_disks():
    now = time.time()
    if Z_STATE.cached_disk_list is not None and (now - Z_STATE.cached_disk_list_time) < _DISK_LIST_TTL:
        return Z_STATE.cached_disk_list

    def is_removable(name):
        try:
            with open(os.path.join(HOST_SYS, "block", name, "removable")) as f:
                return f.read().strip() == "1"
        except Exception:
            return False

    def rota(name):
        if is_removable(name):
            return False
        try:
            with open(os.path.join(HOST_SYS, "block", name, "queue/rotational")) as f:
                return f.read().strip() == "1"
        except Exception:
            return name.startswith("sd")

    def classify(name):
        if name == OS_NVME or name.startswith("mmcblk"):
            return "os"
        return "data" if rota(name) else "cache"

    def has_medium(name):
        size_file = os.path.join(HOST_SYS, "block", name, "size")
        if not os.path.exists(size_file):
            return True
        try:
            with open(size_file) as f:
                return int(f.read().strip()) > 0
        except Exception:
            return True

    override = DISKS.strip()
    if override:
        result = [{"dev": d, "role": classify(d)} for d in override.split(",") if has_medium(d)]
        Z_STATE.cached_disk_list = result
        Z_STATE.cached_disk_list_time = now
        return result

    # Primary: Unified Hardware Abstraction Layer (HAL)
    disks = []
    try:
        from backend.hardware.hal import DiskDiscoveryHAL

        records = DiskDiscoveryHAL.discover_physical_disks()
        for r in records:
            disks.append(
                {
                    "dev": r.dev_name,
                    "role": r.role,
                    "canonical_id": r.canonical_id,
                    "model": r.model,
                    "serial": r.serial,
                    "transport": r.transport,
                    "controller_driver": r.controller_driver,
                    "smart_protocol": r.smart_protocol,
                }
            )
    except Exception as e:
        logger.debug("[disks] HAL fallback error: %s", e)
        disks = []
        try:
            names = sorted(os.listdir(os.path.join(HOST_SYS, "block")))
            for name in names:
                if re.match(r"^(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+)$", name):
                    if not has_medium(name):
                        continue
                    disks.append({"dev": name, "role": classify(name)})
        except Exception as ex:
            logger.debug(f"Silenced exception: {ex}")

    try:
        from backend.hardware.unraid import get_unraid_disk_roles

        unraid_roles = get_unraid_disk_roles()
        if unraid_roles:
            for entry in disks:
                d_dev = entry["dev"]
                base_dev = os.path.basename(d_dev)
                u_info = unraid_roles.get(d_dev) or unraid_roles.get(base_dev)
                if u_info and u_info.get("is_parity"):
                    entry["role"] = "parity"
                    entry["is_parity"] = True
                    entry["parity_label"] = u_info.get("parity_label", "P")
    except Exception as e:
        logger.debug(f"[disks] Error applying unraid roles: {e}")

    Z_STATE.cached_disk_list = disks
    Z_STATE.cached_disk_list_time = now
    return disks


def _short_name(dev, idx_nvme=0):
    if dev.startswith("nvme"):
        return "nv" + dev[4]
    return dev


_UNREACHABLE: set[str] = set()


def _note_unreachable(dev_name: str, out: str) -> None:
    """A drive smartctl couldn't open, or that didn't identify itself: a warning, said once until
    it answers again (NARC-1). It may be failing or gone; it is not asleep."""
    prev_t, _ = Z_STATE.cached_smart_data.get(dev_name, (None, None))
    Z_STATE.smart.set_reading(dev_name, prev_t, "warn")
    if dev_name not in _UNREACHABLE:
        _UNREACHABLE.add(dev_name)
        # from the list as it is: nothing is looked for while a drive is being read
        known = next((d.get("serial") for d in Z_STATE.cached_disk_list or [] if d.get("dev") == dev_name), "")
        serial = {"serial": str(known).strip()} if known and "standby" not in str(known).lower() else {}
        add_event(
            "warning",
            "Drives",
            f"Drive {dev_name} doesn't answer: it couldn't be opened or didn't identify itself. "
            "Check its cable and power; it may be failing.",
            event_text("drive_no_answer", dev=dev_name, **serial),
        )
        logger.warning("[SMART] %s unreachable: %s", dev_name, out.strip()[:200])


def unreadable_drives() -> set[str]:
    """The drives smartctl couldn't open or that didn't identify themselves at their last read:
    Kiboto can't say how they are. Their stored health is "warn" for the fans and the front panel;
    the pages say "couldn't read" for them, never "needs a look" or "fine" (drivewords-1)."""
    return set(_UNREACHABLE)


def _opt_int(val: Any, fallback: int | None = None) -> int | None:
    """Parses `val` as an int, returning `fallback` when missing or non-numeric."""
    if val is None:
        return fallback
    try:
        return int(val)
    except (ValueError, TypeError):
        return fallback


def _parse_ata_temp(attr: dict[str, Any], raw_val: Any) -> int | None:
    """Extracts a sane Celsius temperature (1..119) from an ATA SMART attribute (194 or 190)."""
    try:
        raw_str = attr.get("raw", {}).get("string", "")
        digits = [int(x) for x in raw_str.split() if x.isdigit()]
        t_val = digits[0] if digits else (int(raw_val) & 0xFF)
        return t_val if 0 < t_val < 120 else None
    except (ValueError, TypeError):
        return None


def _parse_smart_json(doc: dict, is_nvme: bool):
    temp: int | None = None
    passed = None
    realloc = pending = offline = crc = timeouts = spin_retries = 0
    nvme_spare = nvme_spare_thresh = nvme_used = None
    nvme_media_err = 0
    tbw_tb = tbr_tb = None
    power_cycles: int | None = None
    critical_warning = None
    extra: dict[str, int | None] = {}  # counters only some kinds of drive have (left None otherwise)

    smart_status = doc.get("smart_status", {})
    if isinstance(smart_status, dict) and "passed" in smart_status:
        passed = bool(smart_status["passed"])

    temp_obj = doc.get("temperature", {})
    if isinstance(temp_obj, dict) and "current" in temp_obj:
        temp = _opt_int(temp_obj["current"], temp)
    power_cycles = _opt_int(doc.get("power_cycle_count"), power_cycles)

    if is_nvme:
        nvme_log = doc.get("nvme_smart_health_information_log", {})
        if isinstance(nvme_log, dict):
            if temp is None:
                temp = _opt_int(nvme_log.get("temperature"))
            nvme_spare = _opt_int(nvme_log.get("available_spare"))
            nvme_spare_thresh = _opt_int(nvme_log.get("available_spare_threshold"))
            nvme_used = _opt_int(nvme_log.get("percentage_used"))
            media_err = _opt_int(nvme_log.get("media_errors"))
            if media_err is not None:
                nvme_media_err = media_err
            if "critical_warning" in nvme_log:
                cw = nvme_log["critical_warning"]
                critical_warning = hex(cw) if isinstance(cw, int) else str(cw)
            if power_cycles is None:
                power_cycles = _opt_int(nvme_log.get("power_cycles"))
            extra["nvme_err_entries"] = _opt_int(nvme_log.get("num_err_log_entries"))
            duw = _opt_int(nvme_log.get("data_units_written"))
            if duw is not None:
                tbw_tb = round((duw * 512000) / 1e12, 2)
            dur = _opt_int(nvme_log.get("data_units_read"))
            if dur is not None:
                tbr_tb = round((dur * 512000) / 1e12, 2)
    else:
        ata_table = doc.get("ata_smart_attributes", {}).get("table", [])
        if isinstance(ata_table, list):
            temp_from_194 = temp_from_190 = None
            for attr in ata_table:
                if not isinstance(attr, dict):
                    continue
                attr_id = attr.get("id")
                raw_val = attr.get("raw", {}).get("value", 0) if isinstance(attr.get("raw"), dict) else 0
                if attr_id == 5:
                    realloc = int(raw_val)
                elif attr_id == 197:
                    pending = int(raw_val)
                elif attr_id == 198:
                    offline = int(raw_val)
                elif attr_id == 199:
                    crc = int(raw_val)
                elif attr_id == 188:
                    timeouts = int(raw_val) & 0xFFFF  # Seagate packs three counters; the low one is timeouts
                elif attr_id == 10:
                    spin_retries = int(raw_val)
                elif attr_id == 187:
                    reported = _opt_int(raw_val)
                    extra["reported_uncorrect"] = reported & 0xFFFFFFFF if reported is not None else None
                elif attr_id == 194:
                    temp_from_194 = _parse_ata_temp(attr, raw_val) or temp_from_194
                elif attr_id == 190:
                    temp_from_190 = _parse_ata_temp(attr, raw_val) or temp_from_190
                elif attr_id == 12 and power_cycles is None:
                    power_cycles = _opt_int(raw_val)
                elif attr_id == 241 and tbw_tb is None:
                    val_241 = _opt_int(raw_val)
                    if val_241 is not None:
                        tbw_tb = round((val_241 * 512) / 1e12, 2)
                elif attr_id == 242 and tbr_tb is None:
                    val_242 = _opt_int(raw_val)
                    if val_242 is not None:
                        tbr_tb = round((val_242 * 512) / 1e12, 2)
            if temp is None:
                temp = temp_from_194 if temp_from_194 is not None else temp_from_190

        # SAS / SCSI drives (drive_logs): the grown defect list counts as replaced sectors, the
        # errors it could not correct (read, write, verify) as unreadable ones; SATA drives have no
        # error counter log and keep attribute 198
        from backend.drive_logs import scsi_readings

        sas = scsi_readings(doc) or {}
        if "grown_defects" in sas:
            realloc = sas["grown_defects"]
        if "uncorrected" in sas:
            offline = sas["uncorrected"]
        if "nonmedium_errors" in sas:
            extra["nonmedium"] = sas["nonmedium_errors"]

    warn_temp, crit_temp = drive_health.usual_limits(
        drive_health.kind_from(is_nvme, doc.get("rotation_rate"))
    )  # the verdict's, the fans' and the alerts'
    health = "ok"
    if (
        passed is False
        or pending > 0
        or offline > 0
        or nvme_media_err > 0
        or nvme_spare is not None
        and nvme_spare_thresh is not None
        and nvme_spare <= nvme_spare_thresh
        or temp is not None
        and temp >= crit_temp
    ):
        health = "crit"
    elif health != "crit":
        if (
            realloc > 0
            or crc > 0
            or (nvme_used is not None and nvme_used >= 80)
            or temp is not None
            and temp >= warn_temp
        ):
            health = "warn"

    metrics = {
        "realloc": realloc,
        "pending": pending,
        "offline": offline,
        "crc": crc,
        "nvme_spare": nvme_spare,
        "nvme_spare_thresh": nvme_spare_thresh,
        "nvme_used": nvme_used,
        "nvme_media_err": nvme_media_err,
        "tbw_tb": tbw_tb,
        "tbr_tb": tbr_tb,
        "power_cycles": power_cycles,
        "critical_warning": critical_warning,
        "timeouts": timeouts,
        "spin_retries": spin_retries,
        **extra,
    }
    return temp, health, metrics


def _extract_raw_val(cols: list[str]) -> int:
    """Extracts raw integer value from either 7/8-column (smartctl -x / modern)
    or 10-column (smartctl -A / legacy) ATA attribute row.

    Layouts:
    - 7/8-col (smartctl -x): ID(0) NAME(1) FLAGS(2) VAL(3) WORST(4) THRESH(5) FAIL(6) RAW_VALUE(7) [MIN/MAX/SUB_BYTES(8+)]
    - 10-col  (smartctl -A): ID(0) NAME(1) FLAG(2) VAL(3) WORST(4) THRESH(5) TYPE(6) UPDATED(7) WHEN_FAILED(8) RAW_VALUE(9) [MIN/MAX(10+)]
    """
    if not cols or len(cols) < 8:
        return 0

    raw_col = None
    # 1. Check for 10-column smartctl -A layout
    if len(cols) >= 10 and (cols[6] in ("Pre-fail", "Old_age") or cols[7] in ("Always", "Offline")):
        raw_col = cols[9]
    # 2. Check for 7/8-column smartctl -x layout
    elif len(cols) >= 8 and (len(cols[2]) == 6 or cols[6] in ("-", "NOW", "Past", "PAST")):
        raw_col = cols[7]
    # 3. Fallback heuristic: check if cols[9] or cols[7] contains the primary raw value
    elif len(cols) >= 10 and not cols[7].lstrip("-").isdigit() and cols[9].lstrip("-").isdigit():
        raw_col = cols[9]
    elif len(cols) >= 8:
        raw_col = cols[7]

    if not raw_col:
        return 0

    token = raw_col.split("(")[0].split("/")[0].strip()
    try:
        return int(token)
    except (ValueError, TypeError):
        m = re.search(r"-?\d+", token)
        return int(m.group(0)) if m else 0


def _parse_smart_text(text: str, is_nvme: bool):
    temp = None
    temp_from_194 = None
    temp_from_190 = None
    passed = None
    realloc = pending = offline = crc = timeouts = spin_retries = 0
    nvme_spare = None
    nvme_spare_thresh = None
    nvme_used = None
    nvme_media_err = 0
    tbw_tb = None
    tbr_tb = None
    power_cycles = None
    critical_warning = None

    for line in text.splitlines():
        s = line.strip()
        low = s.lower()
        if "overall-health" in low:
            passed = "passed" in low
        if s.startswith("Temperature:") or "current drive temperature:" in low or "current temperature:" in low:
            nums = [int(x) for x in s.split() if x.isdigit()]
            if nums and temp is None:
                temp = nums[0]
        elif "Temperature_Celsius" in s:
            val = _extract_raw_val(s.split())
            if 0 < val < 120:
                temp_from_194 = val
        elif "Airflow_Temperature" in s:
            val = _extract_raw_val(s.split())
            if 0 < val < 120:
                temp_from_190 = val

        if "Reallocated_Sector_Ct" in s:
            realloc = _extract_raw_val(s.split())
        elif "Current_Pending_Sector" in s:
            pending = _extract_raw_val(s.split())
        elif "Offline_Uncorrectable" in s:
            offline = _extract_raw_val(s.split())
        elif "UDMA_CRC_Error_Count" in s:
            crc = _extract_raw_val(s.split())
        elif "Command_Timeout" in s:
            timeouts = _extract_raw_val(s.split()) & 0xFFFF
        elif "Spin_Retry_Count" in s:
            spin_retries = _extract_raw_val(s.split())

        if is_nvme:

            def pct_val(txt):
                return [int(x.rstrip("%")) for x in txt.split() if x.rstrip("%").isdigit()]

            if low.startswith("available spare:"):
                v = pct_val(s)
                if v:
                    nvme_spare = v[0]
            elif low.startswith("available spare threshold:"):
                v = pct_val(s)
                if v:
                    nvme_spare_thresh = v[0]
            elif low.startswith("percentage used:"):
                v = pct_val(s)
                if v:
                    nvme_used = v[0]
            elif "media and data integrity errors" in low:
                v = [int(x.replace(",", "")) for x in s.split() if x.replace(",", "").isdigit()]
                if v:
                    nvme_media_err = v[-1]
            elif "data units written:" in low:
                m = re.search(r"data units written:.*?\[([\d\.]+)\s*([KMGTPE]?B)\]", s, re.IGNORECASE)
                if m:
                    val, unit = float(m.group(1)), m.group(2).upper()
                    if unit.startswith("P"):
                        tbw_tb = round(val * 1024.0, 2)
                    elif unit.startswith("T"):
                        tbw_tb = round(val, 2)
                    elif unit.startswith("G"):
                        tbw_tb = round(val / 1024.0, 2)
                    else:
                        tbw_tb = round(val, 2)
            elif "data units read:" in low:
                m = re.search(r"data units read:.*?\[([\d\.]+)\s*([KMGTPE]?B)\]", s, re.IGNORECASE)
                if m:
                    val, unit = float(m.group(1)), m.group(2).upper()
                    if unit.startswith("P"):
                        tbr_tb = round(val * 1024.0, 2)
                    elif unit.startswith("T"):
                        tbr_tb = round(val, 2)
                    elif unit.startswith("G"):
                        tbr_tb = round(val / 1024.0, 2)
                    else:
                        tbr_tb = round(val, 2)
            elif "critical warning:" in low:
                m = re.search(r"critical warning:\s*([0-9a-fx]+)", s, re.IGNORECASE)
                if m:
                    critical_warning = m.group(1)
            elif "power cycles:" in low:
                m = re.search(r"power cycles:\s*([\d,]+)", s, re.IGNORECASE)
                if m:
                    power_cycles = int(m.group(1).replace(",", ""))

    if temp is None:
        if temp_from_194 is not None:
            temp = temp_from_194
        elif temp_from_190 is not None:
            temp = temp_from_190

    warn_temp, crit_temp = drive_health.usual_limits(is_nvme)  # the verdict's, the fans' and the alerts'
    health = "ok"
    if (
        passed is False
        or pending > 0
        or offline > 0
        or nvme_media_err > 0
        or nvme_spare is not None
        and nvme_spare_thresh is not None
        and nvme_spare <= nvme_spare_thresh
        or temp is not None
        and temp >= crit_temp
    ):
        health = "crit"
    elif health != "crit":
        if (
            realloc > 0
            or crc > 0
            or (nvme_used is not None and nvme_used >= 80)
            or temp is not None
            and temp >= warn_temp
        ):
            health = "warn"
    metrics = {
        "realloc": realloc,
        "pending": pending,
        "offline": offline,
        "crc": crc,
        "nvme_spare": nvme_spare,
        "nvme_spare_thresh": nvme_spare_thresh,
        "nvme_used": nvme_used,
        "nvme_media_err": nvme_media_err,
        "tbw_tb": tbw_tb,
        "tbr_tb": tbr_tb,
        "power_cycles": power_cycles,
        "critical_warning": critical_warning,
        "timeouts": timeouts,
        "spin_retries": spin_retries,
    }
    return temp, health, metrics


def _json_with_serial(doc: dict, is_nvme: bool):
    temp, health, metrics = _parse_smart_json(doc, is_nvme)
    metrics["serial"] = str(doc.get("serial_number") or "")  # the history follows the drive by it
    return temp, health, metrics


def _parse_smart(data, is_nvme: bool):
    """Parses SMART telemetry from JSON dict, JSON string (smartctl -j), or legacy text."""
    if isinstance(data, dict):
        return _json_with_serial(data, is_nvme)
    if isinstance(data, str) and data.strip().startswith("{"):
        try:
            doc = json.loads(data)
            if isinstance(doc, dict):
                return _json_with_serial(doc, is_nvme)
        except Exception:
            ignored("backend.hardware.disks._parse_smart")
    return _parse_smart_text(data, is_nvme)


def _resolve_dev_path(dev_name: str) -> str:
    base = HOST_DEV if os.path.exists(HOST_DEV) else "/dev"
    clean_name = dev_name
    if clean_name.startswith("/host/dev/"):
        clean_name = clean_name[len("/host/dev/") :]
    elif clean_name.startswith("/dev/"):
        clean_name = clean_name[len("/dev/") :]
    elif clean_name.startswith("/"):
        if os.path.exists(clean_name):
            return clean_name
        clean_name = os.path.basename(clean_name)

    by_id = os.path.join(base, "disk", "by-id", clean_name)
    if os.path.exists(by_id):
        return by_id
    candidate = os.path.join(base, clean_name)
    if os.path.exists(candidate):
        return candidate
    return candidate


def _get_smart_device_type(dev_name: str, is_nvme: bool = False) -> str:
    """
    Resolves the smartctl device type (-d flag).
    For NVMe namespace block devices, smartmontools requires the broadcast NSID 0xffffffff
    ('nvme,0xffffffff') to correctly execute controller-level Device Self-Tests (Log 0x06).
    """
    clean = dev_name
    if clean.startswith("/host/dev/"):
        clean = clean[len("/host/dev/") :]
    elif clean.startswith("/dev/"):
        clean = clean[len("/dev/") :]

    is_nv = is_nvme or clean.startswith("nvme")
    dtype = "nvme,0xffffffff" if is_nv else "sat"
    if Z_STATE.cached_disk_list:
        for d in Z_STATE.cached_disk_list:
            if d.get("dev") == clean or d.get("dev") == dev_name:
                proto = d.get("smart_protocol")
                if proto:
                    return "nvme,0xffffffff" if proto == "nvme" else proto
                break
    return dtype


def _handle_smart_failure(dev_name: str, now: float):
    prev_t, prev_h = Z_STATE.cached_smart_data.get(dev_name, (None, "ok"))
    last_ok = Z_STATE.cached_smart_time.get(dev_name, 0.0)
    if prev_t is not None and (now - last_ok) > 180.0:
        temp = None
        health = "unknown"
    else:
        temp = prev_t
        health = prev_h if prev_h != "standby" else "ok"
    Z_STATE.smart.set_reading(dev_name, temp, health)


def _no_smart(dev_name: str) -> bool:
    """A removable disk (a USB stick, a card) or a virtual machine's: no SMART, never asleep."""
    try:
        with open(os.path.join(HOST_SYS, "block", dev_name, "removable")) as f:
            if f.read().strip() == "1":
                return True
    except (OSError, ValueError):
        ignored("backend.hardware.disks._no_smart")
    return virtual_disk(dev_name, HOST_SYS)


def poll_disk_smart(dev_name: str, is_nvme: bool):
    """Executes smartctl for a single disk in background and updates cached SMART data."""
    now = time.time()
    dev = _resolve_dev_path(dev_name)
    dtype = _get_smart_device_type(dev_name, is_nvme)

    if _no_smart(dev_name):
        Z_STATE.smart.set_reading(dev_name, None, "ok")
        return

    Z_STATE.smart.set_scanned(dev_name, now)
    try:
        cmd = ["smartctl", "-j"]
        if not is_nvme:
            cmd.extend(["-n", "standby"])
        cmd.extend(["-H", "-A", "-d", dtype, dev])

        r = smart_read.run(cmd[1:], timeout=8)
        combined_out = ((r.stdout or "") + " " + (r.stderr or "")).upper()

        power = "active" if is_nvme else smartctl_power(r.returncode, combined_out)

        if power == "standby":
            prev_t, _ = Z_STATE.cached_smart_data.get(dev_name, (None, "standby"))
            Z_STATE.smart.set_reading(dev_name, prev_t, "standby")
        elif power == "unreachable":
            _note_unreachable(dev_name, combined_out)
        elif r.stdout and (r.returncode == 0 or (r.returncode & 7) == 0):
            _UNREACHABLE.discard(dev_name)
            temp, health, metrics = _parse_smart(r.stdout, is_nvme)
            _evaluate_smart_trends(dev_name, metrics)
            log_smart_metrics(int(now), dev_name, temp, metrics)
            Z_STATE.smart.set_reading(dev_name, temp, health)
            Z_STATE.smart.set_time(dev_name, now)
        elif "unrecognized option" in combined_out.lower() or "-j" in combined_out.lower():
            # Graceful fallback for environments with legacy smartctl without -j
            cmd_fallback = [c for c in cmd if c != "-j"]
            r_fb = smart_read.run(cmd_fallback[1:], timeout=8)
            fb_out = ((r_fb.stdout or "") + " " + (r_fb.stderr or "")).upper()
            is_fb_standby = (not is_nvme) and is_standby_out(r_fb.returncode, fb_out)
            if is_fb_standby:
                prev_t, _ = Z_STATE.cached_smart_data.get(dev_name, (None, "standby"))
                Z_STATE.smart.set_reading(dev_name, prev_t, "standby")
            elif r_fb.stdout and (r_fb.returncode == 0 or (r_fb.returncode & 7) == 0):
                temp, health, metrics = _parse_smart(r_fb.stdout, is_nvme)
                _evaluate_smart_trends(dev_name, metrics)
                log_smart_metrics(int(now), dev_name, temp, metrics)
                Z_STATE.smart.set_reading(dev_name, temp, health)
                Z_STATE.smart.set_time(dev_name, now)
            else:
                _handle_smart_failure(dev_name, now)
        else:
            _handle_smart_failure(dev_name, now)
    except Exception:
        _handle_smart_failure(dev_name, now)


IDLE_AFTER_SECS = 600
_IO_SEEN: dict[str, tuple[int, float]] = {}  # dev -> (I/O count, when it last changed)


def _idle_for(dev_name: str, now: float) -> float:
    """Seconds since the disk last did any I/O, from /proc/diskstats (0 when unknown)."""
    try:
        with open(os.path.join(HOST_PROC, "diskstats")) as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 14 and parts[2] == dev_name:
                    count = int(parts[3]) + int(parts[7])
                    prev = _IO_SEEN.get(dev_name)
                    if prev is None or prev[0] != count:
                        _IO_SEEN[dev_name] = (count, now)
                        return 0.0
                    return now - prev[1]
    except (OSError, ValueError):
        logger.debug("disks: diskstats unreadable", exc_info=True)
    return 0.0


def _hdd_interval(dev_name: str, now: float) -> float:
    """The SMART interval for a spinning disk: longer once it has been idle (PERF-2, on by default)."""
    from backend import config as _cfg

    if getattr(_cfg, "SMART_IDLE_ADAPTIVE", True) and _idle_for(dev_name, now) >= IDLE_AFTER_SECS:
        return float(getattr(_cfg, "SMART_IDLE_POLL", 1800))
    return float(SMART_POLL_INTERVAL_HDD)


# A drive read only every SMART_IDLE_POLL seconds (idle, or asleep) is checked for falling asleep or
# waking every SLEEP_CHECK_SECS: the fans stop only once every drive sleeps, and a drive that slept
# between two reads passed for awake for up to half an hour (an hour on the real machine once).
SLEEP_CHECK_SECS = 60.0
_SLEEP_CHECKED: dict[str, float] = {}


def _sleep_checks(due: list[tuple[str, bool]], idle: list[str], now: float) -> list[tuple[str, bool]]:
    """The drives to read now besides `due`, from the slowly read spinning drives in `idle`.

    On Unraid its own spin state decides, without asking any drive: asleep there marks the drive
    asleep here at once, awake there after asleep here reads it. Elsewhere only a drive that is
    asleep here is read again (`smartctl -n standby` answers that without waking it): an awake
    drive is not asked every minute, as a drive's own sleep timer may count that as use."""
    from backend.hardware.unraid import read_spin_states

    checks = [dev for dev in idle if now - _SLEEP_CHECKED.get(dev, 0.0) >= SLEEP_CHECK_SECS]
    if not checks:
        return []
    spun = read_spin_states()
    more = []
    for dev in checks:
        _SLEEP_CHECKED[dev] = now
        prev_t, prev_h = Z_STATE.cached_smart_data.get(dev, (None, "ok"))
        asleep_here = prev_h == "standby"
        if spun is not None and dev in spun:
            if spun[dev] and not asleep_here:
                Z_STATE.smart.set_reading(dev, prev_t, "standby")
                logger.debug("disks: %s spun down (Unraid)", dev)
            elif not spun[dev] and asleep_here:
                more.append((dev, False))
        elif asleep_here:
            more.append((dev, False))
    return [t for t in more if t not in due]


# One pool for every SMART round (PERF-2): its threads wait idle between rounds instead of being
# started and stopped every time, and a disk whose read is still running isn't queued again.
_SMART_POOL: concurrent.futures.ThreadPoolExecutor | None = None
_SMART_POOL_LOCK = threading.Lock()
_SMART_IN_FLIGHT: set[str] = set()


def _smart_pool() -> concurrent.futures.ThreadPoolExecutor:
    global _SMART_POOL
    with _SMART_POOL_LOCK:
        if _SMART_POOL is None:
            _SMART_POOL = concurrent.futures.ThreadPoolExecutor(max_workers=8, thread_name_prefix="SmartPoll")
        return _SMART_POOL


def _poll_one(dev_name: str, is_nvme: bool) -> None:
    try:
        poll_disk_smart(dev_name, is_nvme)
    finally:
        with _SMART_POOL_LOCK:
            _SMART_IN_FLIGHT.discard(dev_name)


def poll_all_disks_smart(force: bool = False):
    """Background worker method: polls SMART concurrently for all disks whose poll interval has elapsed."""
    now = time.time()
    show_os = SHOW_OS_DISK
    targets = []
    idle = []
    for d in _discover_disks():
        dev_name = d["dev"]
        role = d["role"]
        if role == "os" and not show_os:
            continue
        is_nvme = dev_name.startswith("nvme")
        # Known to have nothing to read, and still so: not queued on the pool every 10 s (hwidle-1). Asked
        # again each time, so a real disk that takes over the name is read on this very tick.
        if not force and Z_STATE.cached_smart_data.get(dev_name) == (None, "ok") and _no_smart(dev_name):
            continue
        poll_interval = SMART_POLL_INTERVAL_NVME if is_nvme else _hdd_interval(dev_name, now)
        last_scan = Z_STATE.last_smart_scan.get(dev_name, 0.0)
        if force or (now - last_scan) >= poll_interval or dev_name not in Z_STATE.cached_smart_data:
            targets.append((dev_name, is_nvme))
        elif not is_nvme and poll_interval > SLEEP_CHECK_SECS:
            idle.append(dev_name)
    targets += _sleep_checks(targets, idle, now)

    with _SMART_POOL_LOCK:
        targets = [(dev, is_nv) for dev, is_nv in targets if dev not in _SMART_IN_FLIGHT]
        _SMART_IN_FLIGHT.update(dev for dev, _ in targets)
    if targets:
        pool = _smart_pool()
        futures = [pool.submit(_poll_one, dev, is_nv) for dev, is_nv in targets]
        concurrent.futures.wait(futures, timeout=15.0)


def _verdict_words(v: dict | None) -> dict[str, Any]:
    """The Drive Health verdict as the front panel shows it: the page's label key (drive_health.LABELS)
    and its 0-100 score; "unknown" and no score before the drive was first judged."""
    v = v or {}
    key = v.get("label_key") or drive_health.label_key_for(str(v.get("verdict") or ""), str(v.get("kind") or ""))
    return {"health_label": key, "health_score": v.get("score")}


READING_GRACE_SECS = 180.0


def reading_overdue(dev_name: str, now: float) -> bool:
    """Whether the drive's last temperature no longer counts. It counts until the drive's next read is
    overdue by 3 minutes: an idle spinning disk is read every 30 minutes, and dropping its reading
    after 3 left it without one."""
    from backend import config as _cfg

    age = now - Z_STATE.cached_smart_time.get(dev_name, 0.0)
    if age <= min(SMART_POLL_INTERVAL_NVME, SMART_POLL_INTERVAL_HDD, _cfg.SMART_IDLE_POLL) + READING_GRACE_SECS:
        return False  # young for any drive: no need to work out how often this one is read
    read_every = SMART_POLL_INTERVAL_NVME if dev_name.startswith("nvme") else _hdd_interval(dev_name, now)
    return age > read_every + READING_GRACE_SECS


def kept_readings(now: float | None = None) -> dict[str, tuple[Any, str]]:
    """{drive: (temperature or None, health or "standby")} from what the drive poller keeps; no drive is
    asked. None: an awake drive without a reading, or with one too old to count."""
    now = time.time() if now is None else now
    out: dict[str, tuple[Any, str]] = {}
    for dev, (temp, health) in list(Z_STATE.cached_smart_data.items()):
        gone = health != "standby" and temp is not None and reading_overdue(dev, now)
        out[dev] = (None if gone else temp, health)
    return out


def read_disk_temps_and_io(allow_sync_poll: bool = False):
    """
    Fast, non-blocking telemetry method (<1ms):
    Reads /proc/diskstats for active I/O deltas and returns disk telemetry
    using background-cached SMART data. Never stalls the fan PWM loop.
    """
    now = time.time()
    curr_io = {}
    curr_sectors = {}
    try:
        with open(os.path.join(HOST_PROC, "diskstats")) as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 14:
                    dev = parts[2]
                    curr_io[dev] = int(parts[3]) + int(parts[7])
                    with contextlib.suppress(ValueError, IndexError):
                        curr_sectors[dev] = (int(parts[5]), int(parts[9]))
    except Exception as e:
        logger.debug("Silenced exception: %s", e)

    prev_sectors = getattr(Z_STATE, "prev_disk_sectors", None)
    prev_time = getattr(Z_STATE, "prev_disk_time", 0.0)
    dt = max(0.1, now - prev_time) if prev_time > 0 else 0.0
    total_read_rate = 0.0
    total_write_rate = 0.0

    if prev_sectors and dt > 0:
        delta_r_sec = 0
        delta_w_sec = 0
        for dev, (r_sec, w_sec) in curr_sectors.items():
            if dev in prev_sectors:
                p_r, p_w = prev_sectors[dev]
                if r_sec >= p_r:
                    delta_r_sec += r_sec - p_r
                if w_sec >= p_w:
                    delta_w_sec += w_sec - p_w
        total_read_rate = (delta_r_sec * 512.0) / dt
        total_write_rate = (delta_w_sec * 512.0) / dt

    Z_STATE.prev_disk_sectors = curr_sectors
    Z_STATE.prev_disk_time = now
    Z_STATE.disk_throughput = {
        "read_bytes_sec": total_read_rate,
        "write_bytes_sec": total_write_rate,
    }

    out = []
    show_os = SHOW_OS_DISK
    verdicts = Z_STATE.smart.snapshot("verdicts")
    for d in _discover_disks():
        dev_name = d["dev"]
        role = d["role"]
        if role == "os" and not show_os:
            continue
        is_nvme = dev_name.startswith("nvme")

        if allow_sync_poll and dev_name not in Z_STATE.cached_smart_data:
            poll_disk_smart(dev_name, is_nvme)

        prev_t, prev_h = Z_STATE.cached_smart_data.get(dev_name, (None, "ok"))
        if prev_t is not None and prev_h != "standby" and reading_overdue(dev_name, now):
            temp = None
            health = "unknown"
        else:
            temp = prev_t
            health = prev_h

        is_standby = health == "standby"
        # Predicted failure (D6): a healthy-looking disk that is degrading shows as warn/crit
        risk = (getattr(Z_STATE, "disk_risk", {}) or {}).get(dev_name) or {}
        risk_level = str(risk.get("risk") or "low")
        if not is_standby and health in ("ok", "unknown"):
            if risk_level == "critical":
                health = "crit"
            elif risk_level == "high":
                health = "warn"
        prev_count = Z_STATE.prev_disk_io.get(dev_name, 0)
        curr_count = curr_io.get(dev_name, 0)
        io_active = (curr_count > prev_count) if prev_count > 0 else False

        is_parity = bool(d.get("is_parity")) or role == "parity"
        parity_label = d.get("parity_label", "P" if is_parity else "")

        out.append(
            {
                "name": _short_name(dev_name, 0),
                "dev": dev_name,
                "temp": temp,
                "role": role,
                "health": health,
                "risk": risk_level,
                "risk_advice": risk.get("advice", ""),
                **_verdict_words(verdicts.get(dev_name)),
                "standby": is_standby,
                "active": io_active,
                "is_nvme": is_nvme,
                "is_parity": is_parity,
                "parity_label": parity_label,
                "usb": d.get("transport") == "usb",  # outside the case: not cooled by the disk fans
                "virtual": virtual_disk(dev_name, HOST_SYS),  # a virtual machine's: no fans of its own
            }
        )

    Z_STATE.prev_disk_io = curr_io
    return out


VALID_DEV_PATTERN = re.compile(r"^(sd[a-z]+|nvme[0-9]+n[0-9]+|vd[a-z]+|xvd[a-z]+|[a-zA-Z0-9_\-\.:]+)$")
# the whole drives Drive Health reads: SATA/SAS (sda), NVMe namespaces (nvme0n1) and virtio disks
# (vda; xvda on Xen), which a Kiboto OS machine in a VM has. No partitions (vda1), nothing else.
DRIVE_NAME_RE = re.compile(r"^(sd[a-z]{1,2}|nvme[0-9]+n[0-9]+|x?vd[a-z]{1,2})$")
# sysfs gives some drives only their PCI vendor id ("0x1af4" for a virtio disk) and no model
_VENDOR_NAMES = {"0x1af4": "Virtual disk"}


def _parse_self_test_log(doc: Any) -> Any:
    """_parse_self_test_info: the self-test log entries."""
    log_entries = []
    if doc:
        ata_log_table = (
            doc.get("ata_smart_self_test_log", {}).get("extended", {}).get("table")
            or doc.get("ata_smart_self_test_log", {}).get("standard", {}).get("table")
            or []
        )
        for idx, entry in enumerate(ata_log_table):
            status_str = entry.get("status", {}).get("string", "Unknown")
            passed = entry.get("status", {}).get("passed", True)
            log_entries.append(
                {
                    "num": idx + 1,
                    "type": entry.get("type", {}).get("string", "Offline"),
                    "status": status_str,
                    "passed": passed,
                    "lifetime_hours": entry.get("lifetime_hours", "-"),
                    "remaining_pct": entry.get("remaining_percent", 0),
                    # smartctl's JSON names it "lba"; "lba_first_error" is the text table's heading
                    "lba_first_error": entry.get("lba", entry.get("lba_first_error", "-")) or "-",
                }
            )

        if not log_entries:
            nvme_log_table = doc.get("nvme_self_test_log", {}).get("table") or []
            for idx, entry in enumerate(nvme_log_table):
                code_obj = entry.get("self_test_code") or entry.get("type") or {}
                t_str = code_obj.get("string") if isinstance(code_obj, dict) else str(code_obj)
                res_obj = entry.get("self_test_result") or entry.get("result") or {}
                if isinstance(res_obj, dict):
                    res_str = res_obj.get("string", "Completed")
                    res_val = res_obj.get("value", 0)
                    aborted = isinstance(res_val, int) and (res_val & 0x0F) in drive_health.NVME_TEST_ABORTED
                    passed = drive_health.nvme_test_passed(res_val) is True
                else:
                    res_str = str(res_obj)
                    low_res = res_str.lower()
                    aborted = "abort" in low_res
                    passed = not ("error" in low_res or "fail" in low_res)
                # a test stopped before it finished (aborted) is neither passed nor failed: it
                # counted as failed, and a restart that cut a test off raised "Hardware Failure"
                passed = passed and not aborted
                poh = entry.get("power_on_hours", entry.get("lifetime_hours", "-"))
                failing_lba = entry.get("failing_lba", entry.get("lba_first_error", "-")) or "-"
                log_entries.append(
                    {
                        "num": idx + 1,
                        "type": t_str or "Self-test",
                        "status": res_str,
                        "passed": passed,
                        "aborted": aborted,
                        "lifetime_hours": poh,
                        "remaining_pct": 0,
                        "lba_first_error": failing_lba,
                    }
                )
    return log_entries


def _parse_self_test_info(doc: dict | None, raw_text: str):
    in_progress = False
    percent_remaining = None
    percent_completed = 100
    status_text = ""
    is_aborted = False
    polling_mins = {}

    if doc:
        # 1. ATA self-test status
        ata_st = doc.get("ata_smart_data", {}).get("self_test", {})
        if ata_st:
            st_val = ata_st.get("status", {}).get("value", 0)
            st_str = ata_st.get("status", {}).get("string", "")
            polling_mins = ata_st.get("polling_minutes", {}) or {}
            status_text = st_str
            low_st = st_str.lower()
            if 240 <= st_val <= 249 or (
                "in progress" in low_st and "no self-test in progress" not in low_st and "not in progress" not in low_st
            ):
                in_progress = True
                if 241 <= st_val <= 249:
                    percent_remaining = (st_val - 240) * 10
                else:
                    percent_remaining = ata_st.get("remaining_percent", 90)
                percent_completed = max(0, min(100, 100 - percent_remaining))
            elif st_val == 0:
                percent_remaining = 0
                percent_completed = 100
            elif st_val in (1, 2) or "aborted" in low_st:
                is_aborted = True

        # 2. NVMe self-test status
        nvme_st = doc.get("nvme_self_test_log", {})
        if nvme_st:
            nv_curr = nvme_st.get("current_self_test_operation", {})
            nv_op = (
                nv_curr.get("value", 0)
                if isinstance(nv_curr, dict)
                else (int(nv_curr) if str(nv_curr).isdigit() else 0)
            )
            if nv_op != 0:
                in_progress = True
                pct = (
                    nvme_st.get("current_self_test_completion_percent")
                    or nvme_st.get("current_device_self_test_completion")
                    or nvme_st.get("current_self_test_completion")
                    or 0
                )
                if isinstance(pct, dict):
                    pct = pct.get("value", 0)
                percent_completed = int(pct)
                percent_remaining = max(0, min(100, 100 - percent_completed))
                status_text = (
                    nv_curr.get("string", "Self-test in progress")
                    if isinstance(nv_curr, dict)
                    else "Self-test in progress"
                )

    # 3. Fallback / supplementary check from raw_text
    for line in (raw_text or "").splitlines():
        low = line.lower()
        if "self-test execution status:" in low or "self-test status:" in low:
            txt = line.split(":", 1)[1].strip()
            if not status_text:
                status_text = txt
            if "in progress" in low and not ("no self-test in progress" in low or "not in progress" in low):
                in_progress = True
                m_comp = re.search(r"(\d+)%\s+(?:completed|done)", low)
                if m_comp:
                    percent_completed = int(m_comp.group(1))
                    percent_remaining = max(0, min(100, 100 - percent_completed))
                else:
                    m_rem = re.search(r"(\d+)%\s+(?:of test\s+)?remaining", low)
                    if m_rem:
                        percent_remaining = int(m_rem.group(1))
                        percent_completed = max(0, min(100, 100 - percent_remaining))
                    else:
                        m_val = re.search(r"\((\d+)\)", line)
                        if m_val:
                            val = int(m_val.group(1))
                            if 241 <= val <= 249:
                                percent_remaining = (val - 240) * 10
                                percent_completed = max(0, min(100, 100 - percent_remaining))
            elif "aborted" in low:
                is_aborted = True
        elif "short self-test routine recommended polling time:" in low and "short" not in polling_mins:
            m_p = re.search(r"\((\s*\d+)\)\s*minutes", low)
            if m_p:
                polling_mins["short"] = int(m_p.group(1).strip())
        elif "extended self-test routine recommended polling time:" in low and "extended" not in polling_mins:
            m_p = re.search(r"\((\s*\d+)\)\s*minutes", low)
            if m_p:
                polling_mins["extended"] = int(m_p.group(1).strip())

    log_entries = _parse_self_test_log(doc)
    if not in_progress and log_entries and log_entries[0].get("aborted"):
        is_aborted = True  # an NVMe drive says so only in its log (the ATA status above says it itself)

    # Fallback to text parsing if log_entries is still empty
    if not log_entries:
        for line in (raw_text or "").splitlines():
            m = re.match(
                r"^(?:#\s*)?(\d+)\s+([A-Za-z0-9_\s]+?)\s{2,}(Completed[^\d\n\r]+?|Aborted[^\d\n\r]+?|Failed[^\d\n\r]+?|In progress[^\d\n\r]+?|Self-test[^\d\n\r]+?|Interrupted[^\d\n\r]+?|Fatal[^\d\n\r]+?|Unknown[^\d\n\r]+?)\s+(?:(\d{1,2}%)\s+)?(\d+)\s+([0-9a-zA-Z_\-]+)",
                line.strip(),
            )
            if m:
                num, test_desc, status_str, remaining, hours, lba = m.groups()
                status_clean = status_str.strip()
                passed = "without error" in status_clean.lower() or (
                    "completed" in status_clean.lower() and "error" not in status_clean.lower()
                )
                rem_pct = int(remaining.replace("%", "").strip()) if remaining else 0
                log_entries.append(
                    {
                        "num": int(num),
                        "type": test_desc.strip(),
                        "status": status_clean,
                        "passed": passed,
                        "remaining_pct": rem_pct,
                        "lifetime_hours": int(hours.strip()) if hours.strip().isdigit() else hours.strip(),
                        "lba_first_error": lba.strip(),
                    }
                )

    progress = {
        "in_progress": in_progress,
        "percent_remaining": percent_remaining,
        "percent_completed": percent_completed,
        "status_text": status_text or ("In progress" if in_progress else "Completed"),
        "is_aborted": is_aborted,
        "polling_minutes": polling_mins,
    }
    return progress, log_entries


def drive_health_for(dev_name: str, doc: dict | None) -> dict:
    """Drive Health's verdict for a drive: from smartctl's JSON when it was read now, else from its
    stored history (a sleeping drive is never woken for this)."""
    from backend import drive_acks, drive_notes, drive_record
    from backend.hardware import drive_signals

    try:
        readings = drive_health.read_smartctl(doc) if doc else None
        serials = tuple(dict.fromkeys([(readings or {}).get("serial") or "", *_drive_serials(dev_name)]))
        if readings:
            readings["temp_limit"] = drive_notes.temp_limit_for(*serials)
            drive_health.note_rated_max(dev_name, readings.get("temp_rated_max"))
            nvme = dev_name.startswith("nvme") or readings.get("protocol") == "nvme"
            drive_health.note_kind(dev_name, nvme, readings.get("rotation_rpm"))
            log_smart_attributes(int(time.time()), readings.get("serial") or "", drive_health.attribute_rows(readings))
        samples = get_smart_history_samples(dev_name)
        if readings is None and samples:  # a sleeping drive is judged on its history
            readings = drive_health.from_history(samples[-1])
        virtual = virtual_disk(dev_name, HOST_SYS)  # a virtual machine's disk runs no self-tests
        if readings is not None and virtual:
            readings["no_self_test"] = True
        _note_sas_media(readings, serials, samples)
        result = drive_health.assess(readings, samples, get_smart_test_history(dev_name, 5))
        if virtual:
            result["no_self_test"] = True
        result = drive_acks.apply_acks(result, *serials)
        ids = tuple(s for s in serials if s)
        result.update(
            drive_record.extras(
                readings, samples, _drive_model(dev_name), ids, trends=result.get("trends"), dev=dev_name
            )
        )
        result["signals"] = drive_signals.signals_for(dev_name)
    except Exception:
        logger.debug("backend.hardware.disks.drive_health_for: could not assess %s", dev_name, exc_info=True)
        return {"verdict": "unknown", "label": "Not read yet", "label_key": "unknown", "summary": "", "findings": []}
    remember_verdict(dev_name, result)
    return result


def _note_sas_media(readings: dict | None, serials: tuple, samples: list | None = None) -> None:
    """A SAS drive's read and verify errors it could not correct, kept beside the count Kiboto first
    read (drive_baseline, seeded from the stored history of a drive watched before), for the
    readings Home judges them by (drive_health.sas_media). A drive being copied to a spare is
    judged by all its errors, as before: its verdict is never lowered in the middle of the copy."""
    from backend import drive_baseline

    serial = next((s for s in serials if s), "")
    if readings is None or not serial:
        return
    if drive_baseline.copying_to_spare(serials):
        readings["sas_count_all"] = True
        return
    count = drive_baseline.sas_count(readings.get("scsi"))
    if count is None and not readings.get("from_history_ts"):
        return  # read now and no SAS counts: another kind of drive
    seed = drive_baseline.history_seed(samples)
    kept = drive_baseline.sas_media(serial, count, seed=seed)  # asleep (None): only what was kept
    if kept is not None:
        readings["sas_media"] = kept


def _drive_model(dev_name: str) -> str:
    """The model discovery knows a drive by (also while it sleeps)."""
    for d in _discover_disks():
        if d.get("dev") == dev_name:
            return str(d.get("model") or "")
    return ""


def drive_model(dev_name: str) -> str:
    """A drive's model from the cached list (a sleeping drive is not woken)."""
    return _drive_model(dev_name)


def drive_identity(dev_name: str) -> str:
    """A drive's lasting name: its WWN or serial, or the kernel name when neither is known (REL-7)."""
    try:
        for d in _discover_disks():
            if d.get("dev") == dev_name:
                for k in ("wwn", "serial"):
                    v = str(d.get(k) or "").strip()
                    if v and "standby" not in v.lower():
                        return f"{k}:{v}"
    except Exception:
        logger.debug("backend.hardware.disks.drive_identity: discovery failed", exc_info=True)
    return f"dev:{dev_name}"


def drive_serials_by_dev() -> dict[str, str]:
    """dev -> serial number, for the drives discovery knows (nothing is woken)."""
    out = {}
    for d in _discover_disks():
        v = str(d.get("serial") or "").strip()
        if d.get("dev") and v and "standby" not in v.lower():
            out[d["dev"]] = v
    return out


def drive_list() -> list[dict[str, str]]:
    """The whole drives discovery lists now, as {dev, serial} ("" when it gives none), for Drive
    Health's missing-drive alert. The same cached list the health loop reads: a sleeping drive is
    listed like an awake one and nothing is woken. USB drives, plugged in and out on purpose, are
    left out."""
    out = []
    for d in _discover_disks():
        dev = str(d.get("dev") or "")
        if not DRIVE_NAME_RE.match(dev) or d.get("transport") == "usb":
            continue
        serial = str(d.get("serial") or "").strip()
        out.append({"dev": dev, "serial": "" if "standby" in serial.lower() else serial})
    return out


def _drive_serials(dev_name: str) -> list[str]:
    """The serial number discovery knows a drive by (also while it sleeps)."""
    for d in _discover_disks():
        if d.get("dev") == dev_name:
            v = str(d.get("serial") or "").strip()
            return [v] if v and "standby" not in v.lower() else []
    return []


def _with_acks(dev_name: str, detail: dict) -> dict:
    """A stored reading with the verdict as the owner left it: findings they acknowledged since
    are set aside, ones they took back are shown again (drive_acks)."""
    health = detail.get("drive_health") if isinstance(detail, dict) else None
    if not health or not health.get("findings"):
        return detail
    from backend import drive_acks

    serial = str(detail.get("serial") or "")
    try:
        serials = ([serial] if "standby" not in serial.lower() else []) + _drive_serials(dev_name)
        detail["drive_health"] = drive_acks.apply_acks(health, *serials)
    except (OSError, ValueError, RuntimeError):
        logger.debug("backend.hardware.disks._with_acks: kept the stored verdict for %s", dev_name, exc_info=True)
    return detail


def remember_verdict(dev_name: str, result: dict) -> None:
    """Keeps the latest verdict per drive for the Overview and the phone (status_summary), and
    alerts when it changed (REL-7)."""
    try:
        if _VERDICT_ALERT_HOOK is not None:
            _VERDICT_ALERT_HOOK(dev_name, result, key=drive_identity(dev_name))
    except Exception:
        logger.debug("backend.hardware.disks.remember_verdict: alert not sent", exc_info=True)
    top = next((f for f in result.get("findings") or [] if f.get("severity") == result.get("verdict")), None)
    verdict = result.get("verdict", "unknown")
    Z_STATE.smart.set_verdict(
        dev_name,
        {
            "verdict": verdict,
            "kind": (top or {}).get("kind", ""),
            "label_key": result.get("label_key") or drive_health.label_key_for(verdict, (top or {}).get("kind", "")),
            "summary": result.get("summary", ""),
            "summary_key": result.get("summary_key", ""),
            "summary_params": result.get("summary_params") or {},
            "score": result.get("score"),
            "risk_band": (result.get("risk") or {}).get("band"),
            "risk_times": (result.get("risk") or {}).get("times"),
            "ts": time.time(),
        },
    )
    # the desktop tile and the front screen say "likely to fail" from the verdict (the separate
    # velocity estimate is retired): replace now -> critical, replace soon -> high
    replace = (top or {}).get("kind") == "replace"
    level = "critical" if verdict == "now" and replace else "high" if verdict == "soon" and replace else "low"
    Z_STATE.smart.set_risk(
        dev_name, {"risk": level, "probability": None, "advice": str(result.get("summary") or "")[:200]}
    )
    _note_timeline(dev_name, result)


def _note_timeline(dev_name: str, result: dict) -> None:
    """Writes verdict, firmware and device-name changes into the drive's timeline."""
    from backend import drive_timeline

    serials = _drive_serials(dev_name)
    if not serials:
        return
    seen = {
        "dev": dev_name,
        "verdict": result.get("verdict"),
        "label_key": result.get("label_key"),
        "summary_key": result.get("summary_key"),
        "firmware": (result.get("identity") or {}).get("firmware"),
    }
    try:
        drive_timeline.note(serials[0], seen)
    except (OSError, ValueError, TypeError):
        logger.debug("backend.hardware.disks._note_timeline: not noted for %s", dev_name, exc_info=True)


# The latest S.M.A.R.T. reading per drive, shared by Drive Health's list, its detail pane and the
# S.M.A.R.T. detail route, so opening the window reads each drive once, not twice. One reader per
# drive at a time: a second caller waits for the first and takes its reading.
_DETAIL_CACHE: dict[str, tuple[float, dict]] = {}
_DETAIL_LOCKS: dict[str, threading.Lock] = {}
_DETAIL_LOCKS_GUARD = threading.Lock()


def _detail_lock(dev_name: str) -> threading.Lock:
    with _DETAIL_LOCKS_GUARD:
        return _DETAIL_LOCKS.setdefault(dev_name, threading.Lock())


def cached_smart_detail(dev_name: str, max_age: float) -> dict | None:
    """The last reading of this drive (or its error) if at most max_age seconds old, else None."""
    hit = _DETAIL_CACHE.get(dev_name)
    if hit and time.time() - hit[0] <= max_age:
        return _with_acks(dev_name, hit[1])
    return None


def forget_smart_detail(dev_name: str) -> None:
    _DETAIL_CACHE.pop(dev_name.removeprefix("/dev/").removeprefix("/host/dev/"), None)


def read_smart_detail(dev_name: str, wake_if_standby: bool = False, max_age: float = 0.0) -> dict:
    """fetch_disk_smart_detail, reusing a reading at most max_age seconds old (never when waking)."""
    with _detail_lock(dev_name):
        if not wake_if_standby and max_age > 0:
            hit = cached_smart_detail(dev_name, max_age)
            if hit is not None:
                return hit
        try:
            detail = fetch_disk_smart_detail(dev_name, wake_if_standby)
        except Exception as e:  # kept too, so one broken drive does not slow every opening
            detail = {"error": f"{type(e).__name__}: {e}"}
        if isinstance(detail, dict):
            _DETAIL_CACHE[dev_name] = (time.time(), detail)
        return detail


def is_drive_asleep(dev_name: str) -> bool:
    """Whether a drive is spun down right now, asked without waking it (smartctl -n standby).
    NVMe drives never count as asleep. Anything that would wake a drive that is asleep must be
    confirmed by the person first (the "disk.wake" confirmation)."""
    clean = dev_name.removeprefix("/dev/").removeprefix("/host/dev/")
    if clean.startswith("nvme") or not VALID_DEV_PATTERN.fullmatch(clean):
        return False
    from backend.hardware import power_state

    # asked now, not from the cache: this decides whether something may wake it (NARC-2)
    state = power_state.probe(clean, _get_smart_device_type(clean, False), max_age=0, path=_resolve_dev_path(clean))
    if state == power_state.UNKNOWN:  # smartctl couldn't answer: the last thing we knew
        return (Z_STATE.cached_smart_data.get(clean) or (None, None))[1] == "standby"
    return state == power_state.STANDBY


def refresh_drive_verdicts() -> int:
    """Judges every drive the way Drive Health does, never waking one. Run by the SMART poller."""
    done = 0
    for d in _discover_disks():
        dev = d.get("dev")
        if not dev:
            continue
        try:
            detail = read_smart_detail(dev, False)  # also keeps it for Drive Health's next opening
            if not (detail or {}).get("error"):
                done += 1
        except Exception:
            logger.debug("backend.hardware.disks.refresh_drive_verdicts: %s failed", dev, exc_info=True)
    return done


def _standby_smart_detail(dev_name: str, cached_temp: int | None) -> dict[str, Any]:
    """Builds the non-intrusive STANDBY detail response without waking sleeping drive platters."""
    Z_STATE.smart.set_reading(dev_name, cached_temp, "standby")
    return {
        "dev": dev_name,
        "is_nvme": False,
        "model": "SATA HDD (Standby)",
        "serial": "Hidden while in standby",
        "power_on_hours": "Unknown (Standby)",
        "health": "STANDBY",
        "is_standby": True,
        "temp": cached_temp,
        "self_test_status": None,
        "self_test_progress": {
            "in_progress": False,
            "percent_remaining": 0,
            "percent_completed": 100,
            "status_text": "Drive in standby",
            "is_aborted": False,
            "polling_minutes": {},
        },
        "self_test_log": [],
        "latest_report": get_latest_smart_test_result(dev_name),
        "metrics": {},
        "drive_health": drive_health_for(dev_name, None),  # first: the outlook below reads its verdict
        "degradation": drive_prediction.prediction(dev_name),
        "nvme_endurance": None,
        "raw": "Device is in low-power STANDBY mode. Platters are not spinning.\nIssue a wake command to inspect live SMART counters.",
    }


def _wake_hdd(dev: str, clean_name: str) -> None:
    """Explicitly spins up a sleeping SATA HDD via Unraid mdcmd (when present) and a 512-byte direct read."""
    try:
        for md_path in ("/proc/mdcmd", "/host/proc/mdcmd"):
            if os.path.exists(md_path) and os.access(md_path, os.W_OK):
                from backend.hardware.unraid import _find_emhttp_dir

                emhttp_dir = _find_emhttp_dir()
                if emhttp_dir:
                    disks_ini = os.path.join(emhttp_dir, "disks.ini")
                    if os.path.isfile(disks_ini):
                        import configparser

                        cp = configparser.ConfigParser()
                        cp.read(disks_ini)
                        for sec in cp.sections():
                            dev_val = cp.get(sec, "device", fallback="").strip("\"'")
                            if dev_val == clean_name:
                                idx = cp.get(sec, "idx", fallback="").strip("\"'")
                                if idx:
                                    with open(md_path, "w") as f_cmd:
                                        f_cmd.write(f"spinup {idx}\n")
                                    logger.info(
                                        f"[Storage] Issued Unraid spinup {idx} for /dev/{clean_name} to {md_path}"
                                    )
                                    break
    except Exception as e:
        logger.debug(f"Unraid mdcmd spinup attempt on {clean_name} threw: {e}")

    try:
        subprocess.Popen(
            ["dd", f"if={dev}", "of=/dev/null", "count=1", "bs=512", "iflag=direct"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception as e:
        logger.debug(f"Direct block wake read on {dev} threw: {e}")


def _sysfs_removable_fallback(dev_name: str) -> tuple[str, str, str, str, str] | None:
    """Fallback metadata from sysfs for USB mass storage / SD cards that do not support ATA SMART."""

    def _read_sysfs(attr: str) -> str:
        try:
            with open(os.path.join(HOST_SYS, "block", dev_name, attr)) as f:
                return f.read().strip()
        except Exception:
            return ""

    sys_model = _read_sysfs("device/model")
    sys_vendor = _read_sysfs("device/vendor")
    if not (sys_model or sys_vendor):
        return None
    sys_removable = _read_sysfs("removable") == "1"
    sys_size = _read_sysfs("size")
    cap_str = f"{(int(sys_size) * 512) / (1024**3):.1f} GB" if sys_size.isdigit() and int(sys_size) > 0 else ""
    combined = f"{sys_vendor} {sys_model}".strip()
    if not sys_model and sys_vendor.lower() in _VENDOR_NAMES:
        combined = _VENDOR_NAMES[sys_vendor.lower()]  # "Virtual disk", not "0x1af4"
    model = f"{combined} ({cap_str})".strip() if cap_str else combined
    # a virtual disk has its serial in sysfs (the -drive serial=); USB bridges and SD readers usually do not
    serial = _read_sysfs("serial") or ("N/A (Removable Media)" if sys_removable else "N/A")
    kind = _VENDOR_NAMES.get(sys_vendor.lower()) if not sys_model else None
    raw_text = (
        f"Device: /dev/{dev_name} ({kind or 'USB Mass Storage / Flash Media'})\n"
        f"Vendor: {sys_vendor}\n"
        f"Model: {sys_model}\n"
        f"Capacity: {cap_str}\n"
        f"Removable: {'Yes' if sys_removable else 'No'}\n\n"
        + (
            "Notice: A virtual disk has no S.M.A.R.T. of its own: the host machine looks after\n"
            "the real drive. The device is online, responsive, and available for I/O."
            if kind
            else "Notice: Removable flash cards and USB storage bridges do not support\n"
            "ATA S.M.A.R.T. commands. The device is online, responsive, and available for I/O."
        )
    )
    return model, serial, "N/A (Flash Media)", "PASSED", raw_text


def fetch_disk_smart_detail(dev_name: str, wake_if_standby: bool = False):
    if not VALID_DEV_PATTERN.fullmatch(dev_name):
        return {"error": "Invalid device name format."}

    dev = _resolve_dev_path(dev_name)
    clean_name = dev_name.removeprefix("/dev/").removeprefix("/host/dev/")
    is_nvme = clean_name.startswith("nvme")
    dtype = _get_smart_device_type(dev_name, is_nvme)
    from backend.hardware import power_state

    # a disk with a sleep to ask about: smartctl's "SLEEP mode" for a virtual disk is no spin state
    sleeps = not power_state.never_sleeps(clean_name)

    # If caller didn't explicitly request a wake, probe with -n standby to avoid spinning up platters.
    cached_temp, cached_health = Z_STATE.cached_smart_data.get(dev_name, (None, None))
    if sleeps and not wake_if_standby:
        try:
            r_sb = smart_read.run(["-n", "standby", "-i", "-d", dtype, dev], timeout=6)
            sb_out = ((r_sb.stdout or "") + " " + (r_sb.stderr or "")).upper()
            if is_standby_out(r_sb.returncode, sb_out):
                return _standby_smart_detail(dev_name, cached_temp)
        except Exception:
            ignored("backend.hardware.disks.fetch_disk_smart_detail")

    if sleeps and wake_if_standby:
        _wake_hdd(dev, clean_name)

    doc = None
    cmd_j = ["smartctl", "-x", "-j", "-d", dtype]
    if sleeps and not wake_if_standby:
        cmd_j.extend(["-n", "standby"])
    cmd_j.append(dev)

    reach = "active"  # "unreachable" when smartctl couldn't open the drive (as poll_disk_smart reads it)
    out_j = ""
    try:
        rj = smart_read.run(cmd_j[1:], timeout=25)
        out_j = ((rj.stdout or "") + " " + (rj.stderr or "")).upper()
        if not is_nvme:
            reach = smartctl_power(rj.returncode, out_j)
        if sleeps and not wake_if_standby:
            if is_standby_out(rj.returncode, out_j):
                return _standby_smart_detail(dev_name, cached_temp)
        if rj.stdout and rj.stdout.strip().startswith("{"):
            doc = json.loads(rj.stdout)
    except Exception:
        doc = None

    cmd_raw = ["smartctl", "-x", "-d", dtype]
    if sleeps and not wake_if_standby:
        cmd_raw.extend(["-n", "standby"])
    cmd_raw.append(dev)
    try:
        r = smart_read.run(cmd_raw[1:], timeout=25)
        raw_text = (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    except Exception as e:
        raw_text = f"Error querying device: {e}"

    model = "Unknown"
    serial = "Unknown"
    power_hours = "Unknown"
    health_verdict = "UNKNOWN"
    self_test_status = None

    if doc:
        model = doc.get("model_name") or doc.get("device", {}).get("model_name") or "Unknown"
        serial = doc.get("serial_number") or "Unknown"
        poh = doc.get("power_on_time", {}).get("hours")
        if poh is not None:
            power_hours = str(poh)
        sm_status = doc.get("smart_status", {})
        if "passed" in sm_status:
            health_verdict = "PASSED" if sm_status["passed"] else "FAILED"

    for line in raw_text.splitlines():
        low = line.lower()
        if model == "Unknown" and ("device model:" in low or "model number:" in low):
            model = line.split(":", 1)[1].strip()
        elif serial == "Unknown" and "serial number:" in low:
            serial = line.split(":", 1)[1].strip()
        elif power_hours == "Unknown" and ("power on hours:" in low or "power_on_hours" in low):
            parts = line.split()
            power_hours = parts[-1] if parts else "Unknown"
        elif health_verdict == "UNKNOWN" and "overall-health" in low:
            health_verdict = "PASSED" if "passed" in low else "FAILED"
        elif health_verdict == "UNKNOWN" and "smart health status:" in low:
            health_verdict = "PASSED" if ("ok" in low or "passed" in low) else "FAILED"
        elif "self-test execution status:" in low or "self-test status:" in low:
            self_test_status = line.split(":", 1)[1].strip()

    if model == "Unknown":
        fb = _sysfs_removable_fallback(dev_name)
        if fb:
            model, serial, power_hours, health_verdict, raw_text = fb
            reach = "active"  # flash media has no SMART to read: not a drive that stopped answering
    if reach == "unreachable" and virtual_disk(clean_name, HOST_SYS):
        reach = "active"  # a virtual machine's disk: no SMART, as poll_disk_smart treats it

    temp, smart_health, metrics = _parse_smart(doc if doc else raw_text, is_nvme)
    if reach == "unreachable":
        # nothing was read: smartctl's empty answer parses as "ok", which made a drive Kiboto
        # couldn't open "healthy" until the next poll called it a warning again (drivewords-1)
        _note_unreachable(dev_name, out_j)
    elif temp is not None or smart_health != "standby":
        _UNREACHABLE.discard(dev_name)
        Z_STATE.smart.set_reading(dev_name, temp, smart_health if smart_health != "standby" else "ok")
        Z_STATE.smart.set_scanned(dev_name, time.time())
        Z_STATE.smart.set_time(dev_name, time.time())
        log_smart_metrics(int(time.time()), dev_name, temp, metrics)

    self_test_progress, self_test_log = _parse_self_test_info(doc, raw_text)

    return {
        "dev": dev_name,
        "is_nvme": is_nvme,
        "model": model,
        "serial": serial,
        "power_on_hours": power_hours,
        "health": health_verdict,
        "temp": temp,
        "self_test_status": self_test_status or self_test_progress.get("status_text"),
        "self_test_progress": self_test_progress,
        "self_test_log": self_test_log,
        "latest_report": get_latest_smart_test_result(dev_name),
        "metrics": metrics,
        "drive_health": drive_health_for(dev_name, doc),  # first: the outlook below reads its verdict
        "degradation": drive_prediction.prediction(dev_name),
        "nvme_endurance": (
            {
                "tbw_tb": metrics.get("tbw_tb"),
                "tbr_tb": metrics.get("tbr_tb"),
                "percentage_used": metrics.get("nvme_used"),
                "available_spare": metrics.get("nvme_spare"),
                "spare_threshold": metrics.get("nvme_spare_thresh"),
                "critical_warning": metrics.get("critical_warning"),
                "power_cycles": metrics.get("power_cycles"),
            }
            if is_nvme
            else None
        ),
        "raw": raw_text[:4000],
    }


SELF_TEST_FLAGS = {"short": ["-t", "short"], "long": ["-t", "long"], "abort": ["-X"]}


def self_test(dev_name: str, action: str) -> tuple[int, str, str]:
    """Starts ("short", "long") or stops ("abort") a drive's self-test with smartctl: its exit
    code, everything it said, and its error output. Through the host door where it runs (ADR
    0006), which works the device and its type out from the name itself."""
    from backend import door

    code, out, err = door.via("smart.self_test", _self_test_here, dev_name=dev_name, action=action)
    return int(code), str(out), str(err)


def _self_test_here(dev_name: str, action: str) -> tuple[int, str, str]:
    if action not in SELF_TEST_FLAGS:
        raise ValueError("action is short, long or abort")
    dev = _resolve_dev_path(dev_name)
    dtype = _get_smart_device_type(dev_name, dev_name.startswith("nvme"))
    r = subprocess.run(
        ["smartctl", *SELF_TEST_FLAGS[action], "-d", dtype, dev], capture_output=True, text=True, timeout=15
    )
    return r.returncode, (r.stdout or "") + ("\n" + r.stderr if r.stderr else ""), r.stderr or ""


SKIP_WORDS = {
    "standby": "Drive {dev} is in standby mode. Skipping self-test to preserve platter sleep.",
    "unknown": "Could not tell whether drive {dev} is asleep. Skipping self-test so it is not woken.",
}


def _why_not_now(dev_name: str, clean_name: str) -> str | None:
    """Why an automatic self-test leaves this drive alone: "standby" (asleep), "unknown" (the sleep
    check could not answer: a timeout, smartctl missing, an error, so it may be asleep), or None
    (awake: the test may start)."""
    from backend.hardware import power_state

    _, cached_health = Z_STATE.cached_smart_data.get(dev_name, Z_STATE.cached_smart_data.get(clean_name, (None, None)))
    if cached_health == "standby":
        return "standby"
    try:
        from backend.hardware.smart_engine import SmartEngine

        state = SmartEngine.sleep_state(_resolve_dev_path(dev_name))
    except Exception:
        ignored("backend.hardware.disks.run_disk_smart_test")
        return "unknown"
    if state == power_state.STANDBY:
        return "standby"
    return "unknown" if state == power_state.UNKNOWN else None


def run_disk_smart_test(dev_name: str, test_type: str = "short", skip_if_standby: bool = False):
    """
    Triggers or aborts an active S.M.A.R.T. self-test on the target disk via smartctl.
    Supported types: 'short', 'long' (extended), 'abort'.
    """
    clean_name = dev_name.removeprefix("/dev/").removeprefix("/host/dev/")
    if not VALID_DEV_PATTERN.fullmatch(clean_name):
        return {"success": False, "error": "Invalid device name format."}
    forget_smart_detail(clean_name)  # a test changes what the drive reports

    # Invariant: Never wake sleeping drive platters during automated scheduled self-tests
    if skip_if_standby:
        why = _why_not_now(dev_name, clean_name)
        if why:
            logger.info("[SMART] %s self-test on %s skipped: %s", test_type, clean_name, why)
            return {
                "success": False,
                "skipped": True,
                "reason": why,
                "dev": dev_name,
                "test_type": test_type,
                "output": SKIP_WORDS[why].format(dev=dev_name),
            }

    is_nvme = clean_name.startswith("nvme")
    test_type = (test_type or "short").lower().strip()
    if test_type in ("abort", "stop", "cancel"):
        action_name = "abort"
    elif test_type in ("long", "extended"):
        action_name = "long"
    else:
        action_name = "short"

    try:
        code, out, stderr = self_test(clean_name, action_name)
        success = (
            (code == 0)
            or ("testing has begun" in out.lower())
            or ("test routine started" in out.lower())
            or ("self-test has begun" in out.lower())
            or ("self-test routine aborted" in out.lower())
            or (action_name == "abort" and ("aborted" in out.lower() or "no self-test" in out.lower()))
        )
        polling_mins = 1 if action_name == "short" else 20

        if success:
            model = "Disk"
            serial = "Unknown"
            if Z_STATE.cached_disk_list:
                for d in Z_STATE.cached_disk_list:
                    if d.get("dev") == dev_name:
                        model = d.get("model") or model
                        serial = d.get("serial") or serial
                        break

            if action_name == "abort":
                Z_STATE.smart.end_test(dev_name)
                add_event(
                    level="warning",
                    title=f"S.M.A.R.T. Test Aborted: /dev/{dev_name}",
                    message=f"Self-test on {model} ({serial}) was manually cancelled by operator.",
                    details={
                        **event_text("smart_aborted", dev=dev_name, model=model, serial=serial),
                        "type": "smart_test_aborted",
                        "dev": dev_name,
                        "model": model,
                        "serial": serial,
                    },
                )
            else:
                start_temp, _ = Z_STATE.cached_smart_data.get(dev_name, (None, None))
                Z_STATE.smart.start_test(
                    dev_name,
                    {
                        "dev": dev_name,
                        "test_type": action_name,
                        "start_time": time.time(),
                        "start_temp": start_temp,
                        "model": model,
                        "serial": serial,
                        "is_nvme": is_nvme,
                        "expected_minutes": polling_mins,
                        "last_pct": 0,
                    },
                )
                add_event(
                    level="info",
                    title=f"S.M.A.R.T. {action_name.title()} Test Started: /dev/{dev_name}",
                    message=f"Integrity scan initiated on {model} ({serial}). Estimated duration: ~{polling_mins}m.",
                    details={
                        **event_text(
                            f"smart_{action_name}", dev=dev_name, model=model, serial=serial, mins=polling_mins
                        ),
                        "type": "smart_test_start",
                        "dev": dev_name,
                        "test_type": action_name,
                        "model": model,
                        "serial": serial,
                        "expected_minutes": polling_mins,
                    },
                )

        err_msg = None
        if not success:
            filtered_lines = [
                line.strip()
                for line in out.splitlines()
                if line.strip()
                and not line.startswith("smartctl")
                and not line.startswith("Copyright")
                and not line.startswith("===")
            ]
            err_msg = filtered_lines[-1] if filtered_lines else (stderr or "Device self-test failed to initiate.")

        return {
            "success": success,
            "error": err_msg,
            "dev": dev_name,
            "test_type": action_name,
            "polling_minutes": polling_mins,
            "output": out.strip()[:1000],
        }
    except Exception as e:
        logger.error(f"[SMART] Failed to execute self-test action ({action_name}) on {dev_name}: {e}")
        return {"success": False, "error": str(e)}


def generate_smart_test_report_markdown(
    dev: str,
    test_type: str,
    status: str,
    passed: bool,
    model: str = "Unknown",
    serial: str = "Unknown",
    duration_sec: float = 0.0,
    power_on_hours: int = 0,
    temp_start: float | None = None,
    temp_end: float | None = None,
    lba_first_error: str = "-",
    is_nvme: bool = False,
    metrics: dict | None = None,
    recommendation: str = "",
) -> str:
    """Compiles an executive diagnostic report in clean GitHub-flavored markdown."""
    generated_at = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    mins = int(duration_sec // 60)
    secs = int(duration_sec % 60)
    dur_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"
    verdict = "PASSED" if passed else ("ABORTED" if "abort" in status.lower() else "FAILED")
    verdict_emoji = "✓" if passed else ("⏹" if verdict == "ABORTED" else "✗")

    md = f"# S.M.A.R.T. Diagnostic Report: /dev/{dev}\n"
    md += f"**Execution Status**: {verdict_emoji} **{verdict}** ({status})\n"
    md += f"**Generated**: {generated_at}\n\n"

    md += "## Device Identification\n"
    md += f"- **Device Node**: `/dev/{dev}`\n"
    md += f"- **Drive Model**: {model}\n"
    md += f"- **Serial Number**: {serial}\n"
    md += f"- **Media Architecture**: {'PCIe NVMe Solid-State Drive' if is_nvme else 'SATA / SAS Drive'}\n"
    md += f"- **Power-On Lifetime**: {power_on_hours:,} hours\n\n"

    md += "## Test Execution Telemetry\n"
    md += f"- **Routine**: {test_type.title()} Diagnostic Scan\n"
    md += f"- **Duration**: {dur_str}\n"
    if temp_start is not None or temp_end is not None:
        t_s = f"{temp_start}°C" if temp_start is not None else "--"
        t_e = f"{temp_end}°C" if temp_end is not None else "--"
        md += f"- **Thermal Envelope**: {t_s} (start) -> {t_e} (completion)\n"
    md += f"- **First Error LBA**: {lba_first_error}\n\n"

    if is_nvme and metrics:
        md += "## Solid-State Health & Endurance\n"
        if metrics.get("nvme_spare") is not None:
            md += f"- **Available Spare**: {metrics['nvme_spare']}%\n"
        if metrics.get("nvme_used") is not None:
            md += f"- **Percentage Used (Wear)**: {metrics['nvme_used']}%\n"
        if metrics.get("nvme_media_err") is not None:
            md += f"- **Media and Data Integrity Errors**: {metrics['nvme_media_err']}\n"
        if metrics.get("tbw_tb") is not None:
            md += f"- **Total Bytes Written**: {metrics['tbw_tb']} TB\n"
        md += "\n"
    elif metrics:
        md += "## Platter Surface & Defect Telemetry\n"
        md += f"- **Reallocated Sectors**: {metrics.get('realloc', 0)}\n"
        md += f"- **Current Pending Sectors**: {metrics.get('pending', 0)}\n"
        md += f"- **Offline Uncorrectable Sectors**: {metrics.get('offline', 0)}\n"
        md += f"- **UDMA CRC Errors**: {metrics.get('crc', 0)}\n\n"

    if recommendation:
        md += "## Homelab Recommendation\n"
        md += f"{recommendation}\n"

    return md


UNREADABLE_TEST_GIVE_UP_S = 48 * 3600


def _unknown_result(dev_name: str) -> dict:
    """An activity-log entry's details for a self-test that never said how it ended."""
    return {
        **event_text("smart_unknown", dev=dev_name),
        "type": "smart_test_result",
        "dev": dev_name,
        "status": "UNKNOWN",
        "passed": False,
    }


def _probe_active_smart_output(dev: str, dtype: str, is_nvme: bool) -> tuple[bool, dict | None, str]:
    """One smartctl -x read of a drive running a self-test, every poll (B15): (standby, doc, raw_text).
    The JSON answer carries everything the text one does, so the text read runs only when no JSON
    came back (an old smartctl, an error); reading both put two smartctl runs on the drive every 10 s."""
    doc = None
    try:
        cmd_j = ["smartctl", "-x", "-j", "-d", dtype]
        if not is_nvme:
            cmd_j.extend(["-n", "standby"])
        cmd_j.append(dev)
        rj = smart_read.run(cmd_j[1:], timeout=20)
        if not is_nvme and is_standby_out(rj.returncode, (rj.stdout or "") + (rj.stderr or "")):
            return True, None, ""
        if rj.stdout and rj.stdout.strip().startswith("{"):
            doc = json.loads(rj.stdout)
    except (OSError, ValueError, RuntimeError):
        doc = None
    if doc:
        return False, doc, ""

    try:
        cmd_raw = ["smartctl", "-x", "-d", dtype]
        if not is_nvme:
            cmd_raw.extend(["-n", "standby"])
        cmd_raw.append(dev)
        r = smart_read.run(cmd_raw[1:], timeout=20)
        if not is_nvme and is_standby_out(r.returncode, (r.stdout or "") + (r.stderr or "")):
            return True, None, ""
        raw_text = (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    except (OSError, ValueError, RuntimeError) as e:
        raw_text = f"Error: {e}"
    return False, doc, raw_text


def check_active_smart_tests():
    """
    Background watcher invoked by stats_collector smart_poller_daemon.
    Detects when in-flight self-tests finish on drive firmware, logs reports to DB,
    and publishes completion/failure events into the System Event Ledger.
    """
    active_items = list(Z_STATE.smart.snapshot("active_tests").items())

    if not active_items:
        return

    for dev_name, test_info in active_items:
        try:
            dev = _resolve_dev_path(dev_name)
            clean_name = dev_name.removeprefix("/dev/").removeprefix("/host/dev/")
            is_nvme = clean_name.startswith("nvme")
            dtype = _get_smart_device_type(dev_name, is_nvme)

            standby, doc, raw_text = _probe_active_smart_output(dev, dtype, is_nvme)
            if standby:
                continue

            progress, log_entries = _parse_self_test_info(doc, raw_text)

            # smartctl said nothing usable (a timeout, a busy disk): that is no result, not a pass.
            # Ask again on the next poll; after two days give up and say the result is unknown.
            if not doc and not log_entries and not progress.get("in_progress") and not progress.get("is_aborted"):
                if time.time() - test_info.get("start_time", time.time()) < UNREADABLE_TEST_GIVE_UP_S:
                    continue
                Z_STATE.smart.end_test(dev_name)
                add_event(
                    level="warning",
                    title=f"S.M.A.R.T. test result unknown: /dev/{dev_name}",
                    message="The drive never reported how its self-test ended. Run it again.",
                    details=_unknown_result(dev_name),
                )
                continue

            if progress.get("in_progress"):
                Z_STATE.smart.update_test(dev_name, last_pct=progress.get("percent_completed", 0))
                continue

            # Test completed, aborted, or finished!
            Z_STATE.smart.end_test(dev_name)

            start_time = test_info.get("start_time", time.time())
            duration_sec = max(1.0, round(time.time() - start_time, 1))
            test_type = test_info.get("test_type", "short")
            model = test_info.get("model", "Drive")
            serial = test_info.get("serial", "Unknown")
            is_nvme_drive = test_info.get("is_nvme", is_nvme)
            temp_start = test_info.get("start_temp")
            temp_end, _ = Z_STATE.cached_smart_data.get(dev_name, (None, None))

            _record_smart_test_completion(
                dev_name=dev_name,
                test_type=test_type,
                model=model,
                serial=serial,
                is_nvme_drive=is_nvme_drive,
                duration_sec=duration_sec,
                temp_start=temp_start,
                temp_end=temp_end,
                progress=progress,
                log_entries=log_entries,
                doc=doc,
            )

        except Exception as e:
            logger.error(f"[SMART] Error checking active self-test for {dev_name}: {e}")


def _classify_smart_test_outcome(
    dev_name: str, test_type: str, model: Any, serial: Any, is_aborted: bool, top_entry: dict[str, Any], lba_err: Any
) -> tuple[str, bool, str, str, str, str]:
    """Classify a completed SMART self-test into (status, passed, level, title, summary, recommendation)."""
    if is_aborted:
        return (
            "ABORTED",
            False,
            "warning",
            f"S.M.A.R.T. {test_type.title()} Test Aborted: /dev/{dev_name}",
            f"Self-test on {model} ({serial}) was interrupted before completion.",
            "Test was cancelled. Re-run Short or Extended test when array activity is low.",
        )
    if top_entry.get("passed", True) and lba_err == "-":
        return (
            "PASSED",
            True,
            "success",
            f"S.M.A.R.T. {test_type.title()} Test Passed: /dev/{dev_name}",
            f"Drive {model} ({serial}) passed all diagnostic routines without error.",
            "Drive passed all internal mechanical, magnetic, and electronics checks. Safe for array storage.",
        )
    return (
        "FAILED",
        False,
        "error",
        f"S.M.A.R.T. {test_type.title()} Test FAILED: /dev/{dev_name}",
        f"Defect detected on {model} ({serial})! First failing LBA: {lba_err}.",
        f"CRITICAL: Hardware surface read failure detected at LBA {lba_err}. Immediately backup data and prepare disk replacement.",
    )


def _record_smart_test_completion(
    *,
    dev_name: str,
    test_type: str,
    model: Any,
    serial: Any,
    is_nvme_drive: bool,
    duration_sec: float,
    temp_start: Any,
    temp_end: Any,
    progress: dict[str, Any],
    log_entries: list[dict[str, Any]],
    doc: dict[str, Any] | None,
) -> None:
    """Persist report, publish ledger event, and alert on a finished SMART self-test."""
    is_aborted = bool(progress.get("is_aborted"))
    top_entry = log_entries[0] if log_entries else {}
    lba_err = top_entry.get("lba_first_error", "-") if top_entry else "-"
    status, passed, level, title, summary, rec = _classify_smart_test_outcome(
        dev_name, test_type, model, serial, is_aborted, top_entry, lba_err
    )

    metrics: dict[str, Any] = {}
    poh = 0
    if doc:
        from backend.hardware.smart_engine import SmartTelemetryEngine

        _, _, metrics, _, _, hours_str = SmartTelemetryEngine.decode_smart_json(doc, is_nvme=is_nvme_drive)
        poh = int(hours_str) if str(hours_str).isdigit() else 0

    report_md = generate_smart_test_report_markdown(
        dev=dev_name,
        test_type=test_type,
        status=status,
        passed=passed,
        model=model,
        serial=serial,
        duration_sec=duration_sec,
        power_on_hours=poh,
        temp_start=temp_start,
        temp_end=temp_end,
        lba_first_error=lba_err,
        is_nvme=is_nvme_drive,
        metrics=metrics,
        recommendation=rec,
    )

    log_smart_test_result(
        dev=dev_name,
        test_type=test_type,
        status=status,
        passed=passed,
        duration_sec=duration_sec,
        power_on_hours=poh,
        temp_start=temp_start,
        temp_end=temp_end,
        lba_first_error=lba_err,
        model=model,
        serial=serial,
        is_nvme=is_nvme_drive,
        summary=summary,
        recommendation=rec,
        report_markdown=report_md,
        raw_details=top_entry,
    )

    failed = not passed and not is_aborted
    # the entry and the alert say the same by the same keys: one card in the bell, not two
    text = _smart_failed_text(dev_name, model, serial, test_type, lba_err) if failed else None
    add_event(
        level=level,
        title=title,
        message=summary,
        details={
            **(text or {}),
            "type": "smart_test_result",
            "dev": dev_name,
            "test_type": test_type,
            "status": status,
            "passed": passed,
            "duration_sec": duration_sec,
            "lba_first_error": lba_err,
            "report_markdown": report_md,
        },
    )

    if failed:
        _alert_smart_failed(dev_name, model, serial, test_type, lba_err, text)


def _smart_failed_text(dev_name: str, model: Any, serial: Any, test_type: str, lba_err: Any) -> dict[str, Any] | None:
    if _ALERT_TEXT_HOOK is None:
        return None
    return _ALERT_TEXT_HOOK("smart_failed", dev=dev_name, model=model, serial=serial, test=test_type, lba=lba_err)


def _alert_smart_failed(
    dev_name: str, model: Any, serial: Any, test_type: str, lba_err: Any, text: dict[str, Any] | None
) -> None:
    """A drive failed its self-test: the household is told, in its language (NUX-3)."""
    try:
        send_notification(
            title=f"S.M.A.R.T. Hardware Failure: /dev/{dev_name}",
            message=f"{model} ({serial}) failed {test_type.title()} test at LBA {lba_err}. Data loss risk: Replace drive immediately.",
            level="critical",
            event_type="smart",
            dedup_key=f"smart_failure_{dev_name}",
            text=text,
            record=text is None,  # with its keys, the entry is written already
            entry={"level": "error", "details": text} if text else None,
        )
    except Exception as notif_e:
        logger.warning(f"[SMART] Failed to dispatch notification: {notif_e}")


def locate_disk(dev_name: str, duration_sec: int = 5, allow_read_strobe: bool = True) -> dict:
    """
    Triggers physical drive identification strobe (Locate Drive / Blink Bay).
    Uses multi-tier hardware driver (SES -> ARGB -> Software Read Strobe).
    """
    if not VALID_DEV_PATTERN.fullmatch(dev_name):
        return {"success": False, "error": "Invalid device name format."}

    dev_path = _resolve_dev_path(dev_name)
    if not os.path.exists(dev_path):
        return {"success": False, "error": f"Device {dev_name} does not exist."}

    from backend.hardware.locate import locate_drive_multitier

    return locate_drive_multitier(dev_name, dev_path, duration_sec, allow_read_strobe)
