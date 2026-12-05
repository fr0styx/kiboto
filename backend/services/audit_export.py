"""The security log as a file to keep outside the NAS (re-audit 19 Nov 2026, R3).

A record of who signed in and who changed what is worth most when it is somewhere the NAS's own
administrator cannot quietly edit it. The export is plain CSV that any spreadsheet opens.
"""

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from backend.services.known_devices import describe

COLUMNS = ("time_utc", "event", "result", "person", "address", "device", "details")
MAX_ROWS = 20000


def safe_cell(value: Any) -> str:
    """A spreadsheet runs a cell that starts with = + - or @ as a formula: such text gets a quote."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _time(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), UTC).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def csv_of(rows: list[dict[str, Any]]) -> str:
    """The rows of the security log (as query_security_audit_logs gives them), newest first."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(COLUMNS)
    for r in rows:
        details = r.get("details") or {}
        writer.writerow(
            [
                _time(r.get("timestamp")),
                safe_cell(r.get("event_type")),
                safe_cell(r.get("status")),
                safe_cell(r.get("actor_username")),
                safe_cell(r.get("actor_ip")),
                safe_cell(describe(str(r.get("actor_user_agent") or ""))),
                safe_cell(json.dumps(details, ensure_ascii=False, sort_keys=True) if details else ""),
            ]
        )
    return "﻿" + out.getvalue()  # the mark tells Excel the file is UTF-8


# ---- the Activity screen's export: exactly the entries its filters leave, newest first

TIMELINE_COLUMNS = (
    "time_utc",
    "store",
    "category",
    "what",
    "result",
    "person",
    "triggered_by",
    "via",
    "address",
    "device",
    "details",
)


def _timeline_details(r: dict[str, Any]) -> dict[str, Any]:
    out = dict(r.get("fields") or {})
    if r.get("details"):
        out["details"] = r["details"]
    return out


def timeline_csv(rows: list[dict[str, Any]], stopped_at: int = 0) -> str:
    """Timeline entries (backend/services/activity_timeline.py) as CSV any spreadsheet opens. With
    `stopped_at`, more entries matched than that: a last line says the oldest are not in the file."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(TIMELINE_COLUMNS)
    for r in rows:
        details = _timeline_details(r)
        writer.writerow(
            [
                _time(r.get("ts")),
                safe_cell(r.get("source")),
                safe_cell(r.get("category")),
                safe_cell(r.get("text")),
                safe_cell(r.get("result")),
                safe_cell(r.get("person")),
                safe_cell(r.get("trigger")),
                safe_cell(r.get("via")),
                safe_cell(r.get("address")),
                safe_cell(r.get("device")),
                safe_cell(json.dumps(details, ensure_ascii=False, sort_keys=True, default=str) if details else ""),
            ]
        )
    if stopped_at:
        writer.writerow([f"# {stopped_at}", "", "", STOPPED.format(n=stopped_at)])
    return "﻿" + out.getvalue()


STOPPED = "Stopped at {n} entries: older ones that match are not in this file. Choose fewer days to save them."


def timeline_json(rows: list[dict[str, Any]], filters: dict[str, Any], stopped_at: int = 0) -> str:
    """The same entries as JSON, with the filters that chose them; "truncated" says when more
    matched than `stopped_at` (the oldest are left out)."""
    items = [
        {
            "time_utc": _time(r.get("ts")),
            "ts": r.get("ts"),
            "store": r.get("source"),
            "category": r.get("category"),
            "what": r.get("text"),
            "kind": r.get("kind"),
            "result": r.get("result"),
            "person": r.get("person"),
            "triggered_by": r.get("trigger"),
            "via": r.get("via"),
            "address": r.get("address"),
            "device": r.get("device"),
            "details": _timeline_details(r),
        }
        for r in rows
    ]
    out: dict[str, Any] = {"filters": filters, "count": len(items), "truncated": bool(stopped_at)}
    if stopped_at:
        out.update(limit=stopped_at, note=STOPPED.format(n=stopped_at))
    return json.dumps({**out, "items": items}, ensure_ascii=False, indent=1, default=str)
