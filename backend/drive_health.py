"""Drive Health: one verdict per drive, the reasons, and what to do (the rules behind the app).

A SMART table says "5 Reallocated_Sector_Ct 100 100 010 ... 8". This turns it into "8 sectors
were replaced a while ago and the number has not moved: keep an eye on it". The rules follow
what large drive fleets have found predicts failure (reallocated, pending and uncorrectable
sectors, command timeouts, spin retries, a failed self-test) and what is not the drive's fault
(cable errors, heat). A count that is growing matters more than one that has stood still, so
the stored history (history.db, smart_history) is part of every assessment.

Input: smartctl's JSON for the drive (smartctl -a -j / -x -j) or, for a sleeping drive, nothing
but its stored history, which is enough for a verdict without waking it. Output: assess().
Nothing here touches a disk.
"""

from __future__ import annotations

import time
from typing import Any

# Verdicts, mildest first; a drive takes the most severe of its findings
OK, WATCH, SOON, NOW = "ok", "watch", "soon", "now"
ORDER = {OK: 0, WATCH: 1, SOON: 2, NOW: 3}
# What a finding asks for: replacing the drive, or something around it
REPLACE, COOLING, CABLE, TEST, INFO = "replace", "cooling", "cable", "test", "info"

# Fallbacks only. One pair of limits serves the verdict, the temperature alerts and the fans
# (limits_for): "warm" is the warning level (for hard drives the one the person sets under
# Notifications, else HDD_WARN_TEMP), "too hot" the critical one (HDD_CRITICAL_TEMP /
# NVME_CRITICAL_TEMP), lowered to the drive's own rated maximum when smartctl reports one.
# Drive Health had its own, 60 and 80 °C for "too hot", so a drive the fans already ran at full
# speed for was still "warm" here (SET-09); the alerts had a third, 60 °C.
HDD_HOT_C, HDD_CRITICAL_C = 50, 55
NVME_HOT_C, NVME_CRITICAL_C = 70, 75
RATED_MIN_C, RATED_MAX_C = 40, 100  # a reported rated maximum outside this is not believed
_HDD_WARN: dict[str, int | None] = {"c": None}  # the warning level set under Notifications (set_hdd_warn)
_RATED: dict[str, int] = {}  # dev -> the drive's rated maximum, as last read
_KIND: dict[str, str] = {}  # dev -> "hdd" or "ssd", as its last reading said (note_kind)


def set_hdd_warn(value: Any) -> None:
    """The hard-drive warning level the person chose under Notifications (stats collector)."""
    try:
        c = int(value)
    except (TypeError, ValueError):
        _HDD_WARN["c"] = None
        return
    _HDD_WARN["c"] = c if 30 <= c <= 80 else None


def kind_word(nvme: Any) -> str:
    """ "hdd", "ssd" or "nvme" from a kind (one of those words) or the older True/False (NVMe or not)."""
    if isinstance(nvme, str):
        return nvme if nvme in ("hdd", "ssd", "nvme") else "hdd"
    return "nvme" if nvme else "hdd"


def kind_from(nvme: Any, rpm: Any) -> str:
    """The kind for a reading: NVMe, else a SATA SSD when it says it does not spin (rpm 0)."""
    if kind_word(nvme) == "nvme":
        return "nvme"
    return "ssd" if rpm == 0 and not isinstance(rpm, bool) else "hdd"


def note_kind(dev: str, nvme: Any, rpm: Any) -> None:
    """Remembers whether a drive is a hard drive or an SSD (read with its S.M.A.R.T. values), for the
    fans and the alerts, which know a drive only by its name."""
    if dev:
        _KIND[dev] = kind_from(nvme, rpm)


def kind_of(dev: str, nvme: Any) -> str:
    """A drive's kind by its name: NVMe, else what its last reading said (a hard drive until read)."""
    return "nvme" if kind_word(nvme) == "nvme" else _KIND.get(dev, "hdd")


def _today(kind: str) -> tuple[int, int]:
    """What each kind used before the limits per kind: hard drives and SATA SSDs the same pair."""
    from backend.config import SETTINGS

    try:
        if kind == "nvme":
            return int(SETTINGS.nvme_warn_temp), int(SETTINGS.nvme_critical_temp)
        crit = int(SETTINGS.hdd_critical_temp)
        warn = _HDD_WARN["c"] if _HDD_WARN["c"] is not None else int(SETTINGS.hdd_warn_temp)
        return min(warn, crit), crit
    except (AttributeError, TypeError, ValueError):
        return (NVME_HOT_C, NVME_CRITICAL_C) if kind == "nvme" else (HDD_HOT_C, HDD_CRITICAL_C)


def usual_limits(nvme: Any) -> tuple[int, int]:
    """(warm, too hot) for a kind of drive ("hdd", "ssd", "nvme"; True/False: NVMe or not): the pair
    saved for that kind in Drive Health's settings, else the one the alerts and fans always used."""
    from backend import drive_temp_limits

    kind = kind_word(nvme)
    return drive_temp_limits.saved().get(kind) or _today(kind)


def today_limits(kind: str) -> tuple[int, int]:
    """The pair a kind goes back to when its saved one is forgotten (the settings' "usual")."""
    return _today(kind_word(kind))


def _rated(value: Any) -> int | None:
    return value if isinstance(value, int) and RATED_MIN_C <= value <= RATED_MAX_C else None


def limits_for(nvme: Any, own: Any = None, rated_max: Any = None) -> tuple[int, int]:
    """(warm, too hot) for one drive: the owner's own limit for it (and 10 °C above it), else the
    usual ones for its kind; "too hot" never above the drive's rated maximum when it is known."""
    if isinstance(own, int) and 30 <= own <= 90:
        warm, hot = own, own + 10
    else:
        warm, hot = usual_limits(nvme)
    return cap_to_rated(warm, hot, rated_max)


def cap_to_rated(warm: int, hot: int, rated_max: Any) -> tuple[int, int]:
    """(warm, too hot) lowered to a drive's rated maximum when it reports a believable one: "too
    hot" at the rating, "warm" at least 5 °C under it. Every temperature check uses this rule."""
    rated = _rated(rated_max)
    if rated is not None and rated < hot:
        hot = rated
        warm = min(warm, hot - 5)
    return warm, hot


def note_rated_max(dev: str, value: Any) -> None:
    """Remembers a drive's rated maximum temperature (read with its S.M.A.R.T. values)."""
    rated = _rated(value)
    if dev and rated is not None:
        _RATED[dev] = rated


def rated_max(dev: str) -> int | None:
    """A drive's rated maximum temperature as last read, or None."""
    return _RATED.get(dev)


def critical_for(dev: str, nvme: bool) -> int:
    """The temperature at which the fans run flat out for this drive: the usual critical one,
    lower when the drive is rated lower. An owner's own limit never raises it (fan safety)."""
    return limits_for(kind_of(dev, nvme), None, _RATED.get(dev))[1]


OLD_HDD_HOURS = 5 * 365 * 24  # five years powered on
LIFE_WARN_PCT = 20  # an SSD with this much life left says "Keep an eye on it" (drive_wear_limits)
TREND_DAYS = 30
TEST_STALE_DAYS = 35  # no self-test for longer than this (a monthly schedule plus slack)


def _raw(attr: dict[str, Any]) -> int:
    raw = attr.get("raw") or {}
    value = raw.get("value", 0)
    try:
        value = int(value)
    except (TypeError, ValueError):
        return 0
    # several vendors pack extra counters into the high bytes of the raw value: Seagate puts three
    # 16-bit counters in 188 (the low one is the timeouts), others use the top bytes of 5 and 197
    if attr.get("id") == 188:
        return value & 0xFFFF
    return value & 0xFFFFFFFF if attr.get("id") in (5, 187, 197, 198) else value


def read_smartctl(doc: dict[str, Any] | None) -> dict[str, Any]:
    """The readings the rules use, from smartctl's JSON (ATA, NVMe or SCSI)."""
    doc = doc or {}
    device = doc.get("device") or {}
    protocol = str(device.get("protocol") or "").lower()
    is_nvme = protocol == "nvme" or "nvme_smart_health_information_log" in doc
    r: dict[str, Any] = {
        "protocol": "nvme" if is_nvme else ("scsi" if protocol == "scsi" else "ata"),
        "model": doc.get("model_name") or doc.get("scsi_model_name") or "",
        "serial": doc.get("serial_number") or "",
        "capacity_bytes": (doc.get("user_capacity") or {}).get("bytes"),
        "rotation_rpm": doc.get("rotation_rate"),
        "smart_passed": (doc.get("smart_status") or {}).get("passed"),
        "temp_c": (doc.get("temperature") or {}).get("current"),
        # the maker's highest operating temperature (ATA SCT status, NVMe WCTEMP), when reported
        "temp_rated_max": (doc.get("temperature") or {}).get("op_limit_max"),
        "power_on_hours": (doc.get("power_on_time") or {}).get("hours"),
        "attributes": {},
        "failing_attributes": [],
        # who the drive is, for "About this drive" (Drive Health revamp)
        "firmware": doc.get("firmware_version") or "",
        "power_cycles": doc.get("power_cycle_count"),
        "form_factor": (doc.get("form_factor") or {}).get("name") or "",
        "link": ((doc.get("interface_speed") or {}).get("current") or {}).get("string")
        or (doc.get("sata_version") or {}).get("string")
        or "",
    }
    for a in ((doc.get("ata_smart_attributes") or {}).get("table")) or []:
        aid = a.get("id")
        if not isinstance(aid, int):
            continue
        r["attributes"][aid] = {
            "name": a.get("name") or "",
            "value": a.get("value"),
            "worst": a.get("worst"),
            "thresh": a.get("thresh"),
            "raw": _raw(a),
        }
        if str(a.get("when_failed") or "").strip() in ("now", "FAILING_NOW"):
            r["failing_attributes"].append(a.get("name") or str(aid))
    nv = doc.get("nvme_smart_health_information_log") or {}
    if nv:
        r["nvme"] = {
            "critical_warning": nv.get("critical_warning", 0) or 0,
            "available_spare": nv.get("available_spare"),
            "available_spare_threshold": nv.get("available_spare_threshold"),
            "percentage_used": nv.get("percentage_used"),
            "media_errors": nv.get("media_errors", 0) or 0,
            "unsafe_shutdowns": nv.get("unsafe_shutdowns", 0) or 0,
        }
        if isinstance(nv.get("num_err_log_entries"), int):
            r["nvme"]["num_err_log_entries"] = nv["num_err_log_entries"]
        if r["temp_c"] is None and nv.get("temperature") is not None:
            r["temp_c"] = nv.get("temperature")
        if r["power_cycles"] is None:
            r["power_cycles"] = nv.get("power_cycles")
        if nv.get("data_units_written") is not None:
            r["written_bytes"] = int(nv["data_units_written"]) * 512000  # NVMe counts 1000 x 512 bytes
    _read_logs(r, doc)
    r["self_tests"] = _self_tests(doc)
    return r


def _read_logs(r: dict[str, Any], doc: dict[str, Any]) -> None:
    """read_smartctl's SAS counters (as the ATA ids the rules know where they mean the same) and
    the NVMe error log (drive_logs)."""
    from backend import drive_logs

    scsi = drive_logs.scsi_readings(doc)
    if scsi:
        r["scsi"] = scsi
        if "grown_defects" in scsi:
            r["attributes"][5] = {
                "name": "Grown_defect_list",
                "value": None,
                "thresh": None,
                "raw": scsi["grown_defects"],
            }
        if "uncorrected" in scsi:  # errors it could not correct reading, writing or verifying
            r["attributes"][198] = {
                "name": "Uncorrected_errors",
                "value": None,
                "thresh": None,
                "raw": scsi["uncorrected"],
            }
        if r["temp_rated_max"] is None and "trip_temp" in scsi:
            r["temp_rated_max"] = scsi["trip_temp"]
    log = drive_logs.nvme_error_log(doc)
    if log is not None:
        r["nvme_error_log"] = log


# An NVMe drive's self-test result (NVMe base specification, Self-test Result, bits 3:0): 0 completed
# without error; 1 aborted by a Device Self-test command, 2 by a controller reset, 3 by removing the
# namespace, 4 by a Format NVM command, 8 for an unknown reason, 9 by a sanitize; 5 a fatal or
# unknown error, 6 a segment failed (which one unknown), 7 one or more segments failed; 15 unused.
# A test that was stopped says nothing about the drive: counting it as failed called a healthy
# drive "Replace now" after a restart cut its test off.
NVME_TEST_ABORTED = frozenset({1, 2, 3, 4, 8, 9})
NVME_TEST_FAILED = frozenset({5, 6, 7})


def nvme_test_passed(code: Any) -> bool | None:
    """True, False, or None when the test was stopped before it finished (aborted) or there is no
    code. Any other code than 0 or an aborted kind counts as failed, as it always did."""
    if not isinstance(code, int) or isinstance(code, bool):
        return None
    code &= 0x0F  # the upper bits of the byte are not the result
    if code in NVME_TEST_ABORTED:
        return None
    return code == 0


def _self_tests(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """The drive's own self-test log, newest first: kind, passed (None when it was stopped before it
    finished: aborted says nothing about the drive), hours when run."""
    out = []
    ata = (((doc.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table")) or []
    for t in ata:
        st = t.get("status") or {}
        aborted = isinstance(st.get("value"), int) and (st["value"] >> 4) in (1, 2)  # by the host, by a reset
        out.append(
            {
                "kind": "long" if "extended" in str((t.get("type") or {}).get("string", "")).lower() else "short",
                "passed": None if aborted else st.get("passed"),
                "aborted": aborted,
                "status": st.get("string") or "",
                "hours": t.get("lifetime_hours"),
                "lba_first_error": t.get("lba"),
            }
        )
    nvme = ((doc.get("nvme_self_test_log") or {}).get("table")) or []
    for t in nvme:
        res = t.get("self_test_result") or {}
        code = res.get("value")
        out.append(
            {
                "kind": "long" if (t.get("self_test_code") or {}).get("value") == 2 else "short",
                "passed": nvme_test_passed(code),
                "aborted": isinstance(code, int) and (code & 0x0F) in NVME_TEST_ABORTED,
                "status": res.get("string") or "",
                "hours": t.get("power_on_hours"),
                "lba_first_error": t.get("lba"),
            }
        )
    return out


# --- history: what grew lately --------------------------------------------------------------------
COUNTERS = {  # history column -> attribute id it follows (NVMe ones have their own keys)
    "reallocated_sectors": 5,
    "pending_sectors": 197,
    "offline_uncorrectable": 198,
    "crc_errors": 199,
    "nvme_media_errors": "media_errors",
    "nvme_pct_used": "percentage_used",
    "command_timeouts": 188,
    "spin_retries": 10,
    "reported_uncorrectable": 187,
    "nvme_err_entries": "num_err_log_entries",
    "nonmedium_errors": "nonmedium_errors",
}


def bases(history: list[dict[str, Any]], now: float | None = None, days: int = TREND_DAYS) -> dict[str, Any]:
    """Each counter where the last `days` days started: the last sample before the window when
    there is one (the fairest starting point), else the first in it. A counter older samples
    don't have (a column added later) starts at its first stored value; None when it has none."""
    now = now or time.time()
    rows = sorted((h for h in history if h.get("ts")), key=lambda h: h["ts"])
    start = next((i for i, h in enumerate(rows) if h["ts"] >= now - days * 86400), None)
    if start is None:
        return {}
    rows = rows[max(0, start - 1) :]
    return {k: next((int(h[k]) for h in rows if h.get(k) is not None), None) for k in COUNTERS}


def growth(history: list[dict[str, Any]], now: float | None = None, days: int = TREND_DAYS) -> dict[str, int]:
    """How much each counter rose over the last `days` days of stored samples (0 when it did not)."""
    rows = sorted((h for h in history if h.get("ts")), key=lambda h: h["ts"])
    if len(rows) < 2:
        return {}
    base = bases(rows, now, days)
    if not base:
        return {}
    last = rows[-1]
    return {k: max(0, int(last.get(k) or 0) - base[k]) if base.get(k) is not None else 0 for k in COUNTERS}


def _stored_protocol(last: dict[str, Any]) -> str:
    """nvme, scsi or ata, from what a stored sample has (only NVMe and SAS drives fill some columns)."""
    if last.get("nvme_pct_used") or last.get("nvme_media_errors") or last.get("nvme_err_entries") is not None:
        return "nvme"
    return "scsi" if last.get("nonmedium_errors") is not None else "ata"


def from_history(last: dict[str, Any]) -> dict[str, Any]:
    """Readings rebuilt from the newest stored sample (a sleeping drive is judged on these)."""
    out = {
        "protocol": _stored_protocol(last),
        "model": "",
        "serial": "",
        "smart_passed": None,
        "temp_c": last.get("temp"),
        "power_on_hours": last.get("power_on_hours") or None,
        "attributes": {
            5: {"name": "Reallocated_Sector_Ct", "raw": int(last.get("reallocated_sectors") or 0)},
            197: {"name": "Current_Pending_Sector", "raw": int(last.get("pending_sectors") or 0)},
            198: {"name": "Offline_Uncorrectable", "raw": int(last.get("offline_uncorrectable") or 0)},
            199: {"name": "UDMA_CRC_Error_Count", "raw": int(last.get("crc_errors") or 0)},
            188: {"name": "Command_Timeout", "raw": int(last.get("command_timeouts") or 0)},
            10: {"name": "Spin_Retry_Count", "raw": int(last.get("spin_retries") or 0)},
        },
        "failing_attributes": [],
        "self_tests": [],
        "from_history_ts": last.get("ts"),
    }
    if last.get("reported_uncorrectable") is not None:
        out["attributes"][187] = {"name": "Reported_Uncorrect", "raw": int(last["reported_uncorrectable"])}
    if last.get("nonmedium_errors") is not None:
        out["scsi"] = {"nonmedium_errors": int(last["nonmedium_errors"])}
    return out


# --- the rules ------------------------------------------------------------------------------------
# Every finding carries a message key and the values in it, so the interface shows it in the
# reader's language (dh.f.<key>.title / .detail / .action in the locale files). The English text
# here is the same message filled in; tests/test_drive_health.py keeps the two in step.
def _f(
    code: str,
    severity: str,
    kind: str,
    title: str,
    detail: str,
    action: str,
    *,
    key: str | None = None,
    params: dict[str, Any] | None = None,
    **evidence: Any,
) -> dict[str, Any]:
    return {
        "code": code,
        "key": key or code,
        "params": params or {},
        "severity": severity,
        "kind": kind,
        "title": title,
        "detail": detail,
        "action": action,
        "evidence": evidence,
    }


def _count(r: dict[str, Any], aid: int) -> int:
    return int(((r.get("attributes") or {}).get(aid) or {}).get("raw") or 0)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


BACKUP = "Copy what matters on it to another drive or a backup now"


def attribute_rows(r: dict[str, Any]) -> list[dict[str, Any]]:
    """Every value of a live reading as rows to keep (attr, name, value, worst, thresh, raw): the
    ATA attributes by id, an NVMe drive's health log fields as "nvme.<field>"."""
    rows = [
        {
            "attr": str(aid),
            "name": a.get("name") or "",
            "value": a.get("value"),
            "worst": a.get("worst"),
            "thresh": a.get("thresh"),
            "raw": a.get("raw"),
        }
        for aid, a in sorted((r.get("attributes") or {}).items())
    ]
    for prefix in ("nvme", "scsi"):
        for field, v in sorted((r.get(prefix) or {}).items()):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                rows.append(
                    {
                        "attr": f"{prefix}.{field}",
                        "name": field,
                        "value": None,
                        "worst": None,
                        "thresh": None,
                        "raw": int(v),
                    }
                )
    return rows


def temp_limits(r: dict[str, Any], nvme: bool) -> tuple[int, int]:
    """When a drive counts as warm and as too hot: the owner's limit for it (r["temp_limit"], from
    its Drive Health details) and 10 °C above it, else the usual ones for its kind; never above
    the drive's rated maximum (limits_for)."""
    return limits_for(kind_from(nvme, r.get("rotation_rpm")), r.get("temp_limit"), r.get("temp_rated_max"))


def _rules_own_verdict(out: list[dict[str, Any]], r: dict[str, Any]) -> None:
    """findings_for's rules: the drive's own verdict and its own tests."""
    if r.get("smart_passed") is False:
        out.append(
            _f(
                "smart_failed",
                NOW,
                REPLACE,
                "The drive reports that it is failing",
                "Its own health check (SMART overall status) says FAILED.",
                f"{BACKUP}, then replace it.",
                smart_passed=False,
            )
        )
    if r.get("failing_attributes"):
        names = ", ".join(r["failing_attributes"])
        out.append(
            _f(
                "attribute_failing",
                NOW,
                REPLACE,
                "A health value is below the maker's limit",
                f"Failing now: {names}.",
                f"{BACKUP}, then replace it.",
                params={"names": names},
                attributes=r["failing_attributes"],
            )
        )
    # the newest test that ran to its end: one stopped before it finished changes nothing
    t = next((x for x in r.get("self_tests") or [] if not x.get("aborted")), None)
    if t and t.get("passed") is False:
        status = t.get("status") or "a read error"
        out.append(
            _f(
                "self_test_failed",
                NOW,
                REPLACE,
                "Its last self-test failed",
                f"The test stopped with: {status}.",
                f"{BACKUP}, then replace it.",
                params={"status": status},
                test=t,
            )
        )


def _rules_sectors(out: list[dict[str, Any]], r: dict[str, Any], grew: dict[str, int], days: int) -> None:
    """findings_for's rules: sectors it could not read or had to replace, and other mechanical signs."""
    pending, offline, reported = _count(r, 197), _count(r, 198), _count(r, 187)
    if pending or offline or reported:
        n = max(pending, offline, reported)
        worse = bool(grew.get("pending_sectors") or grew.get("offline_uncorrectable"))
        out.append(
            _f(
                "unreadable_sectors",
                NOW if worse else SOON,
                REPLACE,
                "Parts of the disk could not be read" + (" and it is getting worse" if worse else ""),
                f"{_plural(n, 'sector', 'sectors')} could not be read back. Files there may already be damaged.",
                f"{BACKUP}. Run a long self-test, and plan to replace the drive.",
                key="unreadable_sectors_worse" if worse else "unreadable_sectors",  # gitleaks:allow
                params={"n": n},
                pending=pending,
                offline_uncorrectable=offline,
                reported_uncorrectable=reported,
                grew_pending=grew.get("pending_sectors", 0),
                grew_offline=grew.get("offline_uncorrectable", 0),
            )
        )
    realloc = _count(r, 5)
    if realloc:
        rising = grew.get("reallocated_sectors", 0)
        if rising:
            out.append(
                _f(
                    "reallocated_growing",
                    SOON,
                    REPLACE,
                    "The drive keeps replacing worn-out sectors",
                    f"{_plural(rising, 'sector was', 'sectors were')} replaced in the last {days} days "
                    f"({realloc} in all). A drive that keeps doing this usually fails within months.",
                    f"{BACKUP} and plan to replace it.",
                    params={"rising": rising, "total": realloc, "days": days},
                    reallocated=realloc,
                    grew=rising,
                )
            )
        elif realloc >= 100:
            out.append(
                _f(
                    "reallocated_many",
                    SOON,
                    REPLACE,
                    "Many sectors have been replaced",
                    f"{realloc} sectors were replaced over the drive's life. The count is stable for now.",
                    "Keep backups current and plan a replacement.",
                    params={"n": realloc},
                    reallocated=realloc,
                )
            )
        else:
            out.append(
                _f(
                    "reallocated_stable",
                    WATCH,
                    REPLACE,
                    "Some sectors were replaced, a while ago",
                    f"{_plural(realloc, 'sector was', 'sectors were')} replaced and the number has not moved "
                    f"in the last {days} days. That alone is not a reason to replace the drive.",
                    "Nothing to do now. If the number starts to rise, replace it.",
                    params={"n": realloc, "days": days},
                    reallocated=realloc,
                )
            )
    spins = _count(r, 10)
    if spins:
        rising = grew.get("spin_retries", 0)
        out.append(
            _f(
                "spin_retries",
                SOON,
                REPLACE,
                "The motor needed several tries to spin up" + (", more of them lately" if rising else ""),
                f"Spin-up retries: {spins}"
                + (f", {rising} of them in the last {days} days" if rising else "")
                + ". A weak motor or a power problem.",
                f"Check the power cable and supply; if they are fine, {BACKUP.lower()} and replace the drive.",
                key="spin_retries_growing" if rising else "spin_retries",
                params={"n": spins, "rising": rising, "days": days},
                spin_retries=spins,
                grew=rising,
            )
        )
    if _count(r, 184):
        out.append(
            _f(
                "end_to_end",
                SOON,
                REPLACE,
                "Data got corrupted inside the drive",
                f"End-to-end errors: {_count(r, 184)}. The drive's own path from cache to disk is faulty.",
                f"{BACKUP} and replace the drive.",
                params={"n": _count(r, 184)},
                end_to_end=_count(r, 184),
            )
        )
    timeouts = _count(r, 188)
    if timeouts:
        rising = grew.get("command_timeouts", 0)
        many = timeouts >= 100
        if rising:
            # new timeouts since the last weeks: something is wrong now, most often the cable
            out.append(
                _f(
                    "command_timeouts",
                    WATCH,
                    CABLE,
                    "Commands to the drive keep timing out",
                    f"{_plural(rising, 'timeout', 'timeouts')} in the last {days} days ({timeouts} in all). "
                    "Usually a loose cable, a weak power supply or a busy controller.",
                    "Reseat the data and power cables, or try another port.",
                    key="command_timeouts_growing",  # gitleaks:allow
                    params={"rising": rising, "total": timeouts, "days": days},
                    command_timeouts=timeouts,
                    grew=rising,
                )
            )
        else:
            out.append(
                _f(
                    "command_timeouts",
                    WATCH if many else OK,
                    CABLE if many else INFO,
                    "Many commands to the drive timed out" if many else "A few commands timed out at some point",
                    f"Command timeouts: {timeouts}. Usually a loose cable, a weak power supply or a busy controller.",
                    "Reseat the data and power cables, or try another port."
                    if many
                    else "Nothing to do unless other errors appear; then check its cables.",
                    key="command_timeouts_many" if many else "command_timeouts_few",  # gitleaks:allow
                    params={"n": timeouts},
                    command_timeouts=timeouts,
                )
            )


def _rules_cable(out: list[dict[str, Any]], r: dict[str, Any], grew: dict[str, int], days: int) -> None:
    """findings_for's rules: not the drive's fault: the cable."""
    crc = _count(r, 199)
    if crc:
        rising = grew.get("crc_errors", 0)
        if rising:
            out.append(
                _f(
                    "cable_errors",
                    WATCH,
                    CABLE,
                    "Errors on the cable to this drive",
                    f"{_plural(rising, 'transfer error', 'transfer errors')} in the last {days} days "
                    f"({crc} in all). The drive itself is fine; the data got garbled on the way.",
                    "Reseat or replace the SATA cable, or move the drive to another bay.",
                    params={"rising": rising, "total": crc, "days": days},
                    crc=crc,
                    grew=rising,
                )
            )
        else:
            out.append(
                _f(
                    "cable_errors_old",
                    OK,
                    INFO,
                    "Old cable errors, none lately",
                    f"{_plural(crc, 'transfer error was', 'transfer errors were')} counted at some point, "
                    f"none in the last {days} days.",
                    "Nothing to do.",
                    params={"n": crc, "days": days},
                    crc=crc,
                )
            )


def _rules_wear(
    out: list[dict[str, Any]], r: dict[str, Any], grew: dict[str, int], days: int, wear: dict[str, Any]
) -> None:
    """findings_for's rules: NVMe and SSD wear, warned at the household's SSD limits (`wear`:
    drive_wear_limits.limits(), life left in % and terabytes written)."""
    nv = r.get("nvme") or {}
    life_warn = int(wear.get("life_warn_pct") or LIFE_WARN_PCT)
    if nv:
        cw = int(nv.get("critical_warning") or 0)
        if cw & 0x01 or (
            nv.get("available_spare") is not None
            and nv.get("available_spare_threshold") is not None
            and nv["available_spare"] <= nv["available_spare_threshold"]
        ):
            spare, limit = nv.get("available_spare"), nv.get("available_spare_threshold")
            out.append(
                _f(
                    "nvme_spare",
                    NOW,
                    REPLACE,
                    "The SSD has run out of spare blocks",
                    f"Spare blocks left: {spare}% (the maker's limit is {limit}%).",
                    f"{BACKUP}, then replace it.",
                    params={"spare": spare, "limit": limit},
                    available_spare=spare,
                )
            )
        if cw & 0x04:
            out.append(
                _f(
                    "nvme_degraded",
                    NOW,
                    REPLACE,
                    "The SSD reports it is no longer reliable",
                    "Its own reliability flag is set (critical warning bit 2).",
                    f"{BACKUP}, then replace it.",
                    critical_warning=cw,
                )
            )
        if cw & 0x08:
            out.append(
                _f(
                    "nvme_read_only",
                    NOW,
                    REPLACE,
                    "The SSD has switched itself to read-only",
                    "It no longer accepts writes, to protect what is on it.",
                    "Copy everything off it, then replace it.",
                    critical_warning=cw,
                )
            )
        if cw & 0x02:
            out.append(
                _f(
                    "nvme_temp_warning",
                    WATCH,
                    COOLING,
                    "The SSD reports a temperature problem",
                    "Its own temperature warning is set (critical warning bit 1).",
                    "Check that the fans run and nothing blocks the airflow around it.",
                    critical_warning=cw,
                )
            )
        if cw & 0x10:
            out.append(
                _f(
                    "nvme_backup_failed",
                    SOON,
                    REPLACE,
                    "The SSD's power-loss protection failed",
                    "Data in its cache may be lost in a power cut (critical warning bit 4).",
                    "Keep it on a UPS and plan a replacement.",
                    critical_warning=cw,
                )
            )
        used = nv.get("percentage_used")
        if isinstance(used, int) and used >= 100 - life_warn:
            past = used >= 100
            out.append(
                _f(
                    "nvme_wear",
                    SOON if past else WATCH,
                    REPLACE,
                    "The SSD is past its rated life" if past else "The SSD is wearing out",
                    f"{used}% of its rated writes are used up.",
                    "Replace it soon; it can fail without warning now." if past else "Plan a replacement.",
                    key="nvme_wear_past" if past else "nvme_wear",
                    params={"used": used},
                    percentage_used=used,
                )
            )
        media = int(nv.get("media_errors") or 0)
        if media:
            rising = grew.get("nvme_media_errors", 0)
            out.append(
                _f(
                    "nvme_media_errors",
                    SOON if rising else WATCH,
                    REPLACE,
                    "The SSD could not read some data" + (" and it is getting worse" if rising else ""),
                    f"Media errors: {media}" + (f", {rising} of them in the last {days} days." if rising else "."),
                    f"{BACKUP}." + (" Plan to replace it." if rising else " If the count rises, replace it."),
                    key="nvme_media_errors_growing" if rising else "nvme_media_errors",  # gitleaks:allow
                    params={"n": media, "rising": rising, "days": days},
                    media_errors=media,
                    grew=rising,
                )
            )
    for aid, name in ((231, "SSD_Life_Left"), (233, "Media_Wearout_Indicator"), (177, "Wear_Leveling_Count")):
        a = (r.get("attributes") or {}).get(aid)
        if a and isinstance(a.get("value"), int) and a["value"] <= life_warn and not nv:
            attr = a.get("name") or name
            out.append(
                _f(
                    "ssd_wear",
                    SOON if a["value"] <= 10 else WATCH,
                    REPLACE,
                    "The SSD is wearing out",
                    f"About {a['value']}% of its life is left ({attr}).",
                    "Plan a replacement.",
                    params={"left": a["value"], "attr": attr},
                    life_left=a["value"],
                )
            )
            break
    _rule_written(out, r, wear.get("written_tb_warn"))


def written_tb(r: dict[str, Any]) -> float | None:
    """Terabytes an SSD has written: an NVMe drive's data units, else a SATA SSD's attribute 241
    when it counts LBAs (512 bytes each); None for a hard drive or when the drive does not say."""
    if r.get("protocol") != "nvme" and r.get("rotation_rpm") != 0:
        return None
    if isinstance(r.get("written_bytes"), (int, float)):
        return r["written_bytes"] / 1e12
    a = (r.get("attributes") or {}).get(241) or {}
    if "lba" in str(a.get("name") or "").lower() and isinstance(a.get("raw"), int):
        return a["raw"] * 512 / 1e12
    return None


def _rule_written(out: list[dict[str, Any]], r: dict[str, Any], limit: Any) -> None:
    """An SSD that has written the household's warning amount or more (off unless one is set)."""
    tb = written_tb(r)
    if not isinstance(limit, int) or tb is None or tb < limit:
        return
    out.append(
        _f(
            "ssd_written",
            WATCH,
            REPLACE,
            "The SSD has written a lot",
            f"{int(tb)} TB written; your warning is at {limit} TB.",
            "Plan a replacement.",
            params={"tb": int(tb), "limit": limit},
            written_tb=round(tb, 1),
        )
    )


def _rules_error_log(out: list[dict[str, Any]], r: dict[str, Any], days: int) -> None:
    """findings_for's rules: new real errors in an NVMe drive's error log (drive_logs.new_entries)."""
    new = (r.get("nvme_error_log") or {}).get("new") or []
    if not new:
        return
    media = sum(1 for e in new if e.get("media"))
    if media:
        out.append(
            _f(
                "nvme_error_log_media",
                WATCH,
                REPLACE,
                "The SSD logged new read or write errors",
                f"{_plural(media, 'new entry', 'new entries')} in its error log in the last {days} days: "
                "data it could not read or write.",
                f"{BACKUP}. Run a self-test; if more appear, plan to replace it.",
                params={"n": media, "days": days},
                new_entries=media,
            )
        )
    else:
        out.append(
            _f(
                "nvme_error_log",
                OK,
                INFO,
                "The SSD logged new errors",
                f"{_plural(len(new), 'new entry', 'new entries')} in its error log in the last {days} days. "
                "None of them is about reading or writing data.",
                "Nothing to do unless more appear or other errors show up.",
                params={"n": len(new), "days": days},
                new_entries=len(new),
            )
        )


def _rules_scsi(out: list[dict[str, Any]], r: dict[str, Any], grew: dict[str, int], days: int, careful: bool) -> None:
    """findings_for's rules: a SAS drive's non-medium errors (when smartctl reports them) and its
    start-stop cycles."""
    from backend.drive_logs import cycles_used_pct

    scsi = r.get("scsi") or {}
    nonmedium = int(scsi.get("nonmedium_errors") or 0)
    rising = grew.get("nonmedium_errors", 0)
    if nonmedium and rising:
        out.append(
            _f(
                "scsi_nonmedium_growing",
                WATCH,
                CABLE,
                "Errors outside the disk surface keep coming",
                f"{rising} in the last {days} days ({nonmedium} in all). The disk surface is fine; commands to it "
                "failed. Often the cable, the backplane or the controller.",
                "Reseat the cable and check the controller, or move the drive to another bay.",
                params={"rising": rising, "total": nonmedium, "days": days},
                nonmedium_errors=nonmedium,
                grew=rising,
            )
        )
    elif nonmedium:
        out.append(
            _f(
                "scsi_nonmedium",
                OK,
                INFO,
                "Old errors outside the disk surface, none lately",
                f"{nonmedium} counted at some point, none in the last {days} days.",
                "Nothing to do.",
                params={"n": nonmedium, "days": days},
                nonmedium_errors=nonmedium,
            )
        )
    used = cycles_used_pct(scsi)
    if used and used[0] >= (CAREFUL_CYCLES_PCT if careful else 100):
        pct, n, rated = used
        out.append(
            _f(
                "start_stop",
                WATCH,
                REPLACE,
                f"It has used {pct}% of the start and stop cycles it is rated for",
                f"{n} of {rated} cycles.",
                "Nothing urgent. Keep backups current and budget for a replacement.",
                params={"pct": pct, "n": n, "rated": rated},
                cycles=n,
                rated=rated,
            )
        )


def _rules_heat(out: list[dict[str, Any]], r: dict[str, Any], nvme: bool) -> None:
    """findings_for's rules: heat: the room or the fans, not the drive."""
    temp = r.get("temp_c")
    if isinstance(temp, (int, float)):
        hot, critical = temp_limits(r, nvme)
        if temp >= critical:
            out.append(
                _f(
                    "too_hot",
                    SOON,
                    COOLING,
                    "The drive is too hot",
                    f"{temp:g} °C now; it should stay below {hot} °C.",
                    "Check that the fans run and nothing blocks the airflow. Heat shortens a drive's life.",
                    params={"temp": f"{temp:g}", "limit": hot},
                    temp_c=temp,
                )
            )
        elif temp >= hot:
            out.append(
                _f(
                    "warm",
                    WATCH,
                    COOLING,
                    "The drive runs warm",
                    f"{temp:g} °C now; below {hot} °C is better for its life.",
                    "Check the fan curve and the airflow around it.",
                    params={"temp": f"{temp:g}", "limit": hot},
                    temp_c=temp,
                )
            )


def _rules_age(
    out: list[dict[str, Any]], r: dict[str, Any], tests: list[dict[str, Any]] | None, now: float, nvme: bool
) -> None:
    """findings_for's rules: age and testing."""
    hours = r.get("power_on_hours")
    if isinstance(hours, int) and hours >= OLD_HDD_HOURS and not nvme and r.get("rotation_rpm") != 0:
        out.append(
            _f(
                "old_drive",
                WATCH,
                REPLACE,
                "An old drive",
                f"Powered on for {hours // 8760} years. Failures become more likely after five.",
                "Nothing urgent. Keep backups current and budget for a replacement.",
                params={"years": hours // 8760},
                power_on_hours=hours,
            )
        )
    # Kiboto's newest run that ran to its end: one stopped before it finished tested nothing
    last_test = next((x for x in tests or [] if str(x.get("status") or "").upper() != "ABORTED"), None)
    if r.get("no_self_test"):
        return  # a virtual machine's disk: no self-test to run, so none to ask for
    if last_test is None or (now - float(last_test.get("ts") or 0)) > TEST_STALE_DAYS * 86400:
        out.append(
            _f(
                "no_recent_test",
                OK,
                TEST,
                "No self-test lately",
                "A long self-test reads the whole surface and finds bad spots before your files do.",
                "Run a long self-test (it runs in the background; the drive stays usable).",
                last_test_ts=(last_test or {}).get("ts"),
            )
        )


# --- SAS: errors it could not correct, as Home weighs them -----------------------------------------
def sas_media(r: dict[str, Any], now: float, days: int = TREND_DAYS) -> dict[str, Any] | None:
    """A SAS drive's errors it could not correct, as Home weighs them: only the read and verify
    ones, and only those since Kiboto first saw the drive (drive_baseline, attached by the caller
    as r["sas_media"]). {"new", "recent": they rose in the last `days` days, "total": every one
    over its life, write ones too}. None for any other drive (and for a SAS drive asleep since
    before Kiboto kept its count): the usual rule then. Careful counts them all (findings_for)."""
    from backend import drive_baseline

    if r.get("sas_count_all"):
        return None  # a drive being copied to a spare: every error counts (disks._note_sas_media)
    scsi = r.get("scsi") or {}
    kept = r.get("sas_media") if isinstance(r.get("sas_media"), dict) else None
    count = drive_baseline.sas_count(scsi)
    if count is None and kept is not None:
        count = int(kept.get("count") or 0)  # asleep: the count last read
    if count is None:
        return None
    base = kept.get("base") if kept else None
    new = max(0, count - base) if isinstance(base, int) else 0  # first reading: nothing since
    grew_at = kept.get("grew_at") if kept else None
    recent = bool(new) and isinstance(grew_at, (int, float)) and now - grew_at <= days * 86400
    total = scsi["uncorrected"] if isinstance(scsi.get("uncorrected"), int) else _count(r, 198)
    return {"new": new, "recent": recent, "total": max(int(total), count)}


def _sas_at_home(
    out: list[dict[str, Any]], r: dict[str, Any], grew: dict[str, int], sas: dict[str, Any], days: int
) -> tuple[dict[str, Any], dict[str, int]]:
    """The readings and growth _rules_sectors judges, with a SAS drive's unreadable count being its
    new read and verify errors; old ones alone are a finding to keep an eye on."""
    if not sas["new"] and sas["total"]:
        out.append(
            _f(
                "sas_uncorrected_old",
                WATCH,
                REPLACE,
                "Old errors it could not correct, none new",
                f"{sas['total']} counted over its life, none new from reading or verifying since Kiboto first "
                "saw it. Used enterprise drives often come with a few.",
                "Nothing to do now. If the number starts to rise, replace it.",
                params={"n": sas["total"]},
                uncorrected=sas["total"],
            )
        )
    attrs = {**(r.get("attributes") or {}), 198: {"name": "Uncorrected_errors", "raw": sas["new"]}}
    return {**r, "attributes": attrs}, {**grew, "offline_uncorrectable": int(sas["recent"])}


# --- Careful: the same findings, warned earlier (drive_strictness) ---------------------------------
CAREFUL_CYCLES_PCT = 80
# finding key -> the severity it takes at least under Careful, and its own words when they change
CAREFUL_RAISE: dict[str, tuple[str, str | None]] = {
    "reallocated_stable": (SOON, "reallocated_careful"),
    "nvme_media_errors": (SOON, "nvme_media_errors_careful"),
    "nvme_media_errors_growing": (NOW, None),
    "nvme_wear": (SOON, None),
    "ssd_wear": (SOON, None),
    "nvme_temp_warning": (SOON, None),
    "nvme_error_log_media": (SOON, None),
    "nvme_error_log": (WATCH, None),
}
CAREFUL_TEXT = {  # key -> (title, detail, action), filled with the finding's params
    "reallocated_careful": (
        "Some sectors were replaced",
        "{n} replaced. With careful checks on, any replaced sector is a reason to plan a new drive.",
        "Keep backups current and plan a replacement.",
    ),
    "nvme_media_errors_careful": (
        "The SSD could not read some data",
        "Media errors: {n}. With careful checks on, any media error is a reason to plan a new drive.",
        f"{BACKUP} and plan to replace it.",
    ),
}


def _careful(f: dict[str, Any]) -> dict[str, Any]:
    """A finding as Careful weighs it: raised to its Careful severity, in its own words if any."""
    got = CAREFUL_RAISE.get(f["key"])
    if not got or ORDER[f["severity"]] >= ORDER[got[0]]:
        return f
    severity, key = got
    out = {**f, "severity": severity, "careful": True}
    if key:
        title, detail, action = CAREFUL_TEXT[key]
        p = f["params"]
        n = p.get("n", 0)
        what = _plural(n, "sector was", "sectors were") if key == "reallocated_careful" else n
        out.update(key=key, title=title, detail=detail.format(n=what), action=action.format(**p))
    return out


def findings_for(
    r: dict[str, Any],
    grew: dict[str, int] | None = None,
    tests: list[dict[str, Any]] | None = None,
    now: float | None = None,
    careful: bool = False,
    wear: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Every rule that applies to these readings, most severe first; `careful` warns earlier;
    `wear`: the SSD limits (the household's saved ones when not given)."""
    if wear is None:
        from backend import drive_wear_limits

        wear = drive_wear_limits.limits()
    grew = grew or {}
    now = now or time.time()
    out: list[dict[str, Any]] = []
    nvme = r.get("protocol") == "nvme"
    days = TREND_DAYS

    _rules_own_verdict(out, r)
    sas = None if careful else sas_media(r, now, days)
    if sas is None:
        _rules_sectors(out, r, grew, days)
    else:
        _rules_sectors(out, *_sas_at_home(out, r, grew, sas, days), days)
    _rules_cable(out, r, grew, days)
    _rules_wear(out, r, grew, days, wear)
    _rules_error_log(out, r, days)
    _rules_scsi(out, r, grew, days, careful)
    _rules_heat(out, r, nvme)
    _rules_age(out, r, tests, now, nvme)

    if careful:
        out = [_careful(f) for f in out]
    out.sort(key=lambda f: -ORDER[f["severity"]])
    return out


LABELS = {  # label key -> English label (dh.label.<key> in the locale files)
    "ok": "Healthy",
    "watch": "Keep an eye on it",
    "soon_replace": "Replace soon",
    "now_replace": "Replace now",
    "soon_other": "Needs attention",
    "now_other": "Needs attention now",
    "unknown": "Not read yet",
}


def label_key_for(verdict: str, kind: str) -> str:
    """The LABELS key a verdict reads as: ok and watch as they are, soon and now by whether the
    finding behind them asks for a new drive ("Replace soon") or something else ("Needs attention")."""
    if verdict in (OK, WATCH):
        return verdict
    if verdict in (SOON, NOW):
        return f"{verdict}_{'replace' if kind == REPLACE else 'other'}"
    return "unknown"


def assess(
    readings: dict[str, Any] | None,
    history: list[dict[str, Any]] | None = None,
    tests: list[dict[str, Any]] | None = None,
    now: float | None = None,
    careful: bool | None = None,
) -> dict[str, Any]:
    """The verdict for one drive: {verdict, label, summary, findings, from_history}, plus the keys
    the interface translates them by (label_key, summary_key, summary_params), the trend warnings
    (trends) and how strict it was judged ("home" or "careful": the saved setting when not given)."""
    from backend import drive_logs, drive_strictness, drive_trends

    history = history or []
    if careful is None:
        careful = drive_strictness.careful()
    if not readings and history:
        readings = from_history(max(history, key=lambda h: h.get("ts") or 0))
    if not readings:
        return {
            "verdict": "unknown",
            "label": LABELS["unknown"],
            "label_key": "unknown",
            "summary": "No reading of this drive yet.",
            "summary_key": "unread",
            "summary_params": {},
            "findings": [],
            "from_history": False,
            "score": None,
            "score_reasons": [],
            "trends": [],
            "strictness": "careful" if careful else "home",
        }
    log = readings.get("nvme_error_log")
    if log is not None:  # the entries since the window began are new (none on a first reading)
        log["new"] = drive_logs.new_entries(log, bases(history, now).get("nvme_err_entries"))
    findings = findings_for(readings, growth(history, now), tests, now, careful)
    trends = drive_trends.trends(history, now, careful)
    out = {
        **summarize(findings, trends),
        "trends": trends,
        "strictness": "careful" if careful else "home",
        "from_history": bool(readings.get("from_history_ts")),
        "reading_ts": readings.get("from_history_ts"),
        "identity": identity(readings),
    }
    if log is not None:
        out["nvme_error_log"] = log
    return out


def summarize(findings: list[dict[str, Any]], trends: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The verdict, label and one-line summary from a drive's findings (the most severe one leads),
    and its score with the trend warnings counted (drive_trends).
    Also used again after the owner acknowledged some of them (drive_notes.apply_acks)."""
    worst = max((f["severity"] for f in findings), key=lambda s: ORDER[s], default=OK)
    top = next((f for f in findings if f["severity"] == worst), None)
    label_key = label_key_for(worst, top["kind"] if top else "")
    trouble = bool(top and worst != OK)
    return {
        "verdict": worst,
        "label": LABELS[label_key],
        "label_key": label_key,
        "summary": top["title"] if trouble and top else "No sign of trouble.",
        # a finding's title (dh.f.<key>.title), or dh.f.fine.title when there is nothing to report
        "summary_key": top["key"] if trouble and top else "fine",
        "summary_params": top["params"] if trouble and top else {},
        "findings": findings,
        **score_for(findings, worst, trends),
    }


# --- the 0-100 score ------------------------------------------------------------------------------
# The same findings as the verdict, as a number: each finding takes points off, and the verdict
# keeps the score in its band (a drive to replace now never reads 70).
POINTS = {NOW: 70, SOON: 40, WATCH: 15, OK: 2}  # one finding of a kind lands on its band's top
ACK_POINTS = 3  # a finding the owner acknowledged still costs a little
BANDS = {NOW: (0, 30), SOON: (31, 60), WATCH: (61, 85), OK: (86, 100)}


def _reason(key: str, points: int, text: str, text_key: str, params: dict[str, Any]) -> dict[str, Any]:
    return {"key": key, "points": points, "text": text, "text_key": text_key, "params": params}


def score_for(
    findings: list[dict[str, Any]], verdict: str, trends: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """{score, score_reasons}: 100 minus what each finding and trend takes off, kept in the
    verdict's band. Each reason says how many points it took; a last one says when the verdict
    lowered it more."""
    from backend.drive_trends import public

    reasons = []
    for f in findings:
        pts = ACK_POINTS if f.get("acknowledged") else POINTS.get(f.get("severity", OK), 0)
        if pts:
            key = str(f.get("key") or f.get("code") or "")
            reasons.append(_reason(key, pts, str(f.get("title") or ""), f"dh.f.{key}.title", f.get("params") or {}))
    reasons += [public(t) for t in trends or [] if t.get("points")]
    low, high = BANDS.get(verdict, BANDS[OK])
    raw = 100 - sum(r["points"] for r in reasons)
    score = max(low, min(high, raw))
    if score < raw:
        reasons.append(
            _reason(
                "verdict",
                raw - score,
                f"Kept at {high} or below because of its verdict",
                "dh.score.cap",
                {"max": high, "verdict": verdict},
            )
        )
    return {"score": int(score), "score_reasons": reasons}


# --- when an SSD will be worn out -----------------------------------------------------------------
FORECAST_MIN_DAYS = 14
FORECAST_MAX_YEARS = 30.0  # further out than this says "30" and capped
DAY = 86400


def _replace_by(years: float, now: float) -> str:
    return time.strftime("%Y-%m", time.localtime(now + years * 365.25 * DAY))


def _forecast(years: float, basis: str, now: float) -> dict[str, Any]:
    capped = years > FORECAST_MAX_YEARS
    years = min(years, FORECAST_MAX_YEARS)
    out = {"years_left": round(years, 1), "replace_by": _replace_by(years, now), "basis": basis}
    if capped:
        out["capped"] = True
    return out


def wear_forecast(points: list[tuple[float, float]], now: float | None = None) -> dict[str, Any] | None:
    """From (ts, % of rated life used) readings: when 100 % is reached, at the pace of the
    stored readings. None until they span FORECAST_MIN_DAYS and the figure has moved."""
    now = now or time.time()
    pts = sorted((float(t), float(v)) for t, v in points if t and v is not None)
    if len(pts) < 2:
        return None
    (t0, v0), (t1, v1) = pts[0], pts[-1]
    if t1 - t0 < FORECAST_MIN_DAYS * DAY or v1 <= v0:
        return None
    per_year = (v1 - v0) / ((t1 - t0) / (365.25 * DAY))
    return _forecast(max(0.0, 100.0 - v1) / per_year, "wear", now)


def tbw_forecast(
    written_bytes: Any, power_on_hours: Any, rated_tb: float | None, now: float | None = None
) -> dict[str, Any] | None:
    """From the terabytes written so far over the drive's powered-on life and the maker's rated
    terabytes written: when the rating is reached at the same pace. None without all three."""
    if not rated_tb or not isinstance(written_bytes, (int, float)) or not isinstance(power_on_hours, int):
        return None
    if written_bytes <= 0 or power_on_hours < 24 * FORECAST_MIN_DAYS:
        return None
    written_tb = written_bytes / 1e12
    per_year = written_tb / (power_on_hours / HOURS_PER_YEAR)
    return _forecast(max(0.0, rated_tb - written_tb) / per_year, "tbw", now or time.time())


IDENTITY_KEYS = (
    "protocol",
    "capacity_bytes",
    "rotation_rpm",
    "firmware",
    "power_cycles",
    "form_factor",
    "link",
    "written_bytes",
)


def identity(readings: dict[str, Any]) -> dict[str, Any]:
    """The drive's make-up from a live reading: interface, size, speed, firmware (empty from history)."""
    if readings.get("from_history_ts"):
        return {}
    return {k: readings[k] for k in IDENTITY_KEYS if readings.get(k) not in (None, "")}


COUNTERS = (
    "reallocated_sectors",
    "pending_sectors",
    "offline_uncorrectable",
    "crc_errors",
    "command_timeouts",
    "spin_retries",
    "nvme_media_errors",
    "reported_uncorrectable",
    "nonmedium_errors",
    "nvme_err_entries",
)


def history_view(samples: list[dict[str, Any]]) -> dict[str, Any]:
    """Temperature and error counters over the stored samples, for the History charts. Only
    counters that were ever above zero are sent."""
    temps = [(int(s["ts"]), float(s["temp"])) for s in samples if s.get("temp") not in (None, 0)]
    temp = None
    if temps:
        values = [v for _, v in temps]
        temp = {
            "points": temps,
            "min": min(values),
            "max": max(values),
            "avg": round(sum(values) / len(values), 1),
            "now": values[-1],
        }
    counters = {}
    for key in COUNTERS:
        # a counter older samples lack (a column added later) is drawn from its first stored value
        series = [(int(s["ts"]), int(s[key])) for s in samples if s.get(key) is not None]
        if any(v for _, v in series):
            counters[key] = {"points": series, "first": series[0][1], "last": series[-1][1]}
    span = (samples[-1]["ts"] - samples[0]["ts"]) / 86400 if len(samples) > 1 else 0
    return {"temp": temp, "counters": counters, "days": round(span, 1), "samples": len(samples)}


def daily_view(daily: list[dict[str, Any]], recent: dict[str, Any]) -> dict[str, Any]:
    """The History charts over a year, from the daily summary (db.get_smart_daily): each day's
    highest temperature (points) and lowest (low), an SSD's wear and data written per day. The
    error counters are `recent`'s (history_view of the last 90 days: the full readings)."""
    highs = [(int(d["ts"]), float(d["temp_max"])) for d in daily if d.get("temp_max") not in (None, 0)]
    lows = [(int(d["ts"]), float(d["temp_min"])) for d in daily if d.get("temp_min") not in (None, 0)]
    temp = None
    if highs:
        mids = [(lo + hi) / 2 for (_, lo), (_, hi) in zip(lows, highs, strict=False)] or [v for _, v in highs]
        temp = {
            "points": highs,
            "low": lows,
            "min": min(v for _, v in lows) if lows else min(v for _, v in highs),
            "max": max(v for _, v in highs),
            "avg": round(sum(mids) / len(mids), 1),
            "now": highs[-1][1],
        }
    span = (daily[-1]["ts"] - daily[0]["ts"]) / 86400 if len(daily) > 1 else 0
    return {
        "temp": temp,
        "counters": recent.get("counters") or {},
        "wear": [(int(d["ts"]), d["wear"]) for d in daily if d.get("wear") is not None],
        "written": [(int(d["ts"]), d["written_tb"]) for d in daily if d.get("written_tb") is not None],
        "days": round(span, 1),
        "samples": len(daily),
        "daily": True,
    }


HOURS_PER_YEAR = 8766


def life_outlook(samples: list[dict[str, Any]], min_days: float = 7.0) -> dict[str, Any]:
    """Age, and for NVMe drives how fast their rated writes are used up, from measurements only:
    no estimate until the wear figure has moved over at least a week."""
    if not samples:
        return {"age_years": None}
    hours = max(int(s.get("power_on_hours") or 0) for s in samples)
    out: dict[str, Any] = {
        "power_on_hours": hours or None,
        "age_years": round(hours / HOURS_PER_YEAR, 1) if hours else None,
    }
    worn = [s for s in samples if s.get("nvme_pct_used") is not None]
    if worn and any(s.get("nvme_pct_used") for s in worn):
        first, last = worn[0], worn[-1]
        used = int(last.get("nvme_pct_used") or 0)
        out["wear_pct"] = used
        span_years = (last["ts"] - first["ts"]) / (365.25 * 86400)
        moved = used - int(first.get("nvme_pct_used") or 0)
        if span_years * 365.25 >= min_days and moved > 0:
            per_year = moved / span_years
            out["wear_per_year"] = round(per_year, 1)
            out["years_left"] = round(max(0, 100 - used) / per_year, 1)
        else:
            out["years_left"] = None
    return out
