"""What SAS drives and NVMe error logs add to a drive's readings, from smartctl's JSON.

SAS (SCSI) drives have no ATA attribute table. smartctl -x -j reports instead: the grown defect
list (sectors the drive replaced), an error counter log per operation (read, write, verify: errors
it corrected and the ones it could not), start-stop and load cycles against what the maker rates
the drive for, and the drive's trip temperature. The non-medium error count (trouble that is not
the disk surface: the link, the controller, timeouts) is printed as text only by smartctl 7.5, so
it is read when a JSON key for it is there and is otherwise simply missing.

NVMe drives keep an error information log (smartctl -l error, part of -x): one entry per error,
numbered by a lifetime count that matches the health log's num_err_log_entries. Many entries are
harmless: a request the drive does not support ("Invalid Field in Command") is logged as an error,
and the system asks such things at every start. Those are marked and never counted.

Nothing here touches a disk: it reads JSON smartctl already printed.
"""

from __future__ import annotations

from typing import Any

MAX_ENTRIES = 16  # smartctl reads 16 entries of the NVMe error log unless asked for more
# (status code type, status code) of entries that are requests the drive refused, not errors:
# invalid command opcode, invalid field in command, invalid log page
HARMLESS = {(0, 0x01), (0, 0x02), (1, 0x09)}
MEDIA_SCT = 2  # "media and data integrity errors": data it could not read or write


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _first_int(src: dict[str, Any], *keys: str) -> int | None:
    for k in keys:
        v = _int(src.get(k))
        if v is not None:
            return v
    return None


def _nonmedium(doc: dict[str, Any]) -> int | None:
    """The non-medium error count when smartctl's JSON has it (7.5 prints it as text only)."""
    for key in ("scsi_nonmedium_error", "scsi_non_medium_error"):
        got = doc.get(key)
        if isinstance(got, dict):
            v = _first_int(got, "count", "value")
            if v is not None:
                return v
        elif _int(got) is not None:
            return _int(got)
    return _int(doc.get("scsi_nonmedium_error_count"))


def _error_counters(doc: dict[str, Any]) -> dict[str, int]:
    """read/write/verify: corrected and uncorrected errors from the error counter log."""
    log = doc.get("scsi_error_counter_log")
    out: dict[str, int] = {}
    if not isinstance(log, dict):
        return out
    for op in ("read", "write", "verify"):
        e = log.get(op)
        if not isinstance(e, dict):
            continue
        bad = _int(e.get("total_uncorrected_errors"))  # smartctl's name (7.x)
        fixed = _int(e.get("total_errors_corrected"))
        if bad is not None:
            out[f"{op}_uncorrected"] = bad
        if fixed is not None:
            out[f"{op}_corrected"] = fixed
    if any(k.endswith("_uncorrected") for k in out):
        out["uncorrected"] = sum(v for k, v in out.items() if k.endswith("_uncorrected"))
    return out


def scsi_readings(doc: dict[str, Any] | None) -> dict[str, int] | None:
    """A SAS drive's own counters, or None when smartctl printed none of them."""
    doc = doc or {}
    out: dict[str, int] = {}
    defects = _int(doc.get("scsi_grown_defect_list"))
    if defects is not None:
        out["grown_defects"] = defects
    out.update(_error_counters(doc))
    nonmedium = _nonmedium(doc)
    if nonmedium is not None:
        out["nonmedium_errors"] = nonmedium
    ss = doc.get("scsi_start_stop_cycle_counter")
    if isinstance(ss, dict):
        for key, src in (
            ("start_stop_cycles", "accumulated_start_stop_cycles"),
            ("start_stop_rated", "specified_cycle_count_over_device_lifetime"),
            ("load_cycles", "accumulated_load_unload_cycles"),
            ("load_rated", "specified_load_unload_count_over_device_lifetime"),
        ):
            v = _int(ss.get(src))
            if v is not None:
                out[key] = v
    if not out:
        return None
    trip = _int((doc.get("temperature") or {}).get("drive_trip"))
    if trip is not None:
        out["trip_temp"] = trip
    return out


def cycles_used_pct(scsi: dict[str, Any] | None) -> tuple[int, int, int] | None:
    """(% used, cycles, rated) of the start-stop or load cycles, whichever is further along."""
    best = None
    for done_key, rated_key in (("start_stop_cycles", "start_stop_rated"), ("load_cycles", "load_rated")):
        done, rated = (scsi or {}).get(done_key), (scsi or {}).get(rated_key)
        if isinstance(done, int) and isinstance(rated, int) and rated > 0:
            pct = done * 100 // rated
            if best is None or pct > best[0]:
                best = (pct, done, rated)
    return best


def _entry(e: dict[str, Any]) -> dict[str, Any]:
    got = e.get("status_field")
    sf: dict[str, Any] = got if isinstance(got, dict) else {}
    value = _int(sf.get("value"))
    sct, sc = _int(sf.get("status_code_type")), _int(sf.get("status_code"))
    if value is not None:  # smartctl's value is the status field without its phase tag bit
        sct = (value >> 8) & 0x7 if sct is None else sct
        sc = value & 0xFF if sc is None else sc
    lba = e.get("lba")
    return {
        "count": _int(e.get("error_count")),
        "sct": sct,
        "sc": sc,
        "status": str(sf.get("string") or ""),
        "lba": _int(lba.get("value")) if isinstance(lba, dict) else _int(lba),
        "nsid": _int(e.get("nsid")),
        "harmless": (sct, sc) in HARMLESS,
        "media": sct == MEDIA_SCT,
    }


def nvme_error_log(doc: dict[str, Any] | None) -> dict[str, Any] | None:
    """{total, entries}: the NVMe error log as smartctl read it (newest first), or None."""
    doc = doc or {}
    log = doc.get("nvme_error_information_log")
    if not isinstance(log, dict):
        return None
    entries = [_entry(e) for e in log.get("table") or [] if isinstance(e, dict)]
    entries = [e for e in entries if e["count"] is not None]
    entries.sort(key=lambda e: -e["count"])
    total = _int((doc.get("nvme_smart_health_information_log") or {}).get("num_err_log_entries"))
    if total is None:
        total = max((e["count"] for e in entries), default=0)
    return {"total": total, "entries": entries[:MAX_ENTRIES]}


def new_entries(log: dict[str, Any] | None, since_count: int | None) -> list[dict[str, Any]]:
    """The entries logged after the lifetime count stood at `since_count` that are real errors
    (not a refused request). Without a count to compare with, none is new."""
    if not log or since_count is None:
        return []
    return [e for e in log.get("entries") or [] if e["count"] > since_count and not e["harmless"]]
