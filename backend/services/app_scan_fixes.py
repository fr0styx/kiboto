"""Suggested fixes from the app image scan (later-security), for the Security app's administrators.

For every app whose image has findings it says what Kiboto can do or explain, worked out from what
the scan already keeps (app_scan's records) and the update check's last answer (no remote call):
- a newer image of the app is out and some findings have a fixed version: how many of all it can fix,
  with the app's own update (the same question and the same safe update as App Center);
- some have a fixed version but the update check found no newer image (or has not looked yet);
- the scanner itself marks a finding as not affecting the app ("not_affected"); never guessed;
- no fix yet upstream, with the day Kiboto first saw the oldest of them.

Apps are listed by their worst severity, then by their fixable serious findings. An administrator
can dismiss one finding of one app for 90 days with a reason (the route writes it in the security
log, so it shows in Activity); it comes back by itself after that, or at once with "Show again".
Nothing here changes an app: the update runs only when someone presses Update and confirms.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from backend.config import DATA_DIR, logger
from backend.fsutil import atomic_write_json, locked_json, read_json
from backend.services import app_scan

DISMISS_FILE = os.path.join(DATA_DIR, "app_scan_dismissed.json")
DISMISS_DAYS = 90
MAX_REASON = 200
MAX_DISMISSED = 500
DAY = 86400
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def key_of(app: Any, finding_id: Any, pkg: Any) -> str:
    return f"{app}|{finding_id or ''}|{pkg or ''}"


def _entries() -> dict[str, dict[str, Any]]:
    data = read_json(DISMISS_FILE, {})
    entries = data.get("entries") if isinstance(data, dict) else None
    return {k: v for k, v in (entries or {}).items() if isinstance(k, str) and isinstance(v, dict)}


def dismissed(now: float | None = None) -> dict[str, dict[str, Any]]:
    """The dismissals still running, by key_of(app, id, pkg)."""
    when = time.time() if now is None else now
    return {k: v for k, v in _entries().items() if float(v.get("until") or 0) > when}


def _finding(app: str, finding_id: str, pkg: str) -> dict[str, Any]:
    """The finding as the scan lists it for that app's image; KeyError when there is none."""
    for image_id, info in app_scan.apps_by_image().items():
        if app not in info["names"]:
            continue
        for f in (app_scan.record(image_id) or {}).get("findings") or []:
            if f.get("id") == finding_id and f.get("pkg") == pkg:
                return f
    raise KeyError(finding_id)


def clean_reason(reason: str) -> str:
    text = _CONTROL.sub(" ", str(reason or "")).strip()
    if not text:
        raise ValueError("Say why this finding can be set aside.")
    if len(text) > MAX_REASON:
        raise ValueError(f"The reason can be at most {MAX_REASON} characters.")
    return text


def dismiss(app: str, finding_id: str, pkg: str, reason: str, by: str = "", now: float | None = None) -> dict[str, Any]:
    """Sets one finding of one app aside for DISMISS_DAYS; the entry written."""
    text = clean_reason(reason)
    f = _finding(app, finding_id, pkg)
    when = time.time() if now is None else now
    entry = {
        "app": app,
        "id": finding_id,
        "pkg": pkg,
        "severity": str(f.get("severity") or "UNKNOWN"),
        "reason": text,
        "by": str(by or ""),
        "at": when,
        "until": when + DISMISS_DAYS * DAY,
    }
    with locked_json(DISMISS_FILE):
        entries = {k: v for k, v in _entries().items() if float(v.get("until") or 0) > when}
        key = key_of(app, finding_id, pkg)
        if key not in entries and len(entries) >= MAX_DISMISSED:
            raise ValueError("Too many findings are set aside already.")
        entries[key] = entry
        atomic_write_json(DISMISS_FILE, {"entries": entries})
    app_scan.invalidate_badges()
    return entry


def restore(app: str, finding_id: str, pkg: str) -> bool:
    """Shows a dismissed finding again; whether there was one."""
    with locked_json(DISMISS_FILE):
        entries = _entries()
        removed = entries.pop(key_of(app, finding_id, pkg), None) is not None
        if removed:
            atomic_write_json(DISMISS_FILE, {"entries": entries})
    if removed:
        app_scan.invalidate_badges()
    return removed


def _updates() -> dict[str, Any]:
    """The update check's last answer per container (nothing is asked of a registry here)."""
    from backend.services import docker_updates

    try:
        known = docker_updates.get_cached_update_status().get("containers")
    except (OSError, ValueError, TypeError) as e:
        logger.debug("[AppFixes] no update answer: %s", e)
        return {}
    return known if isinstance(known, dict) else {}


def _update_state(entry: Any) -> str:
    """ready (a newer image is out), none (the check found none), unknown (not looked, off or failed)."""
    if not isinstance(entry, dict):
        return "unknown"
    if entry.get("has_update"):
        return "ready"
    return "none" if entry.get("status") == "up_to_date" else "unknown"


def _worst(left: dict[str, int]) -> str:
    return next((s for s in app_scan.SEVERITIES if left.get(s, 0) > 0), "")


def _suggestions(
    total: int, fixed: int, unused: int, nofix: int, first: float | None, state: str
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if fixed > 0:
        out.append({"kind": "update", "fixes": fixed, "of": total, "update": state})
    if unused > 0:
        out.append({"kind": "unused", "count": unused})
    if nofix > 0:
        out.append({"kind": "nofix", "count": nofix, "first_seen": first})
    return out


def app_row(
    name: str, image_id: str, rec: dict[str, Any], gone: dict[str, Any], upd: Any, kev: set[str]
) -> dict[str, Any] | None:
    """One app's group: its worst severity, the suggestions, its findings and the ones set aside."""
    counts = {s: int((rec.get("counts") or {}).get(s) or 0) for s in app_scan.SEVERITIES}
    fixable = {s: int((rec.get("fixable") or {}).get(s) or 0) for s in app_scan.SEVERITIES}
    findings = [f for f in rec.get("findings") or [] if isinstance(f, dict)]
    hidden = [f for f in findings if key_of(name, f.get("id"), f.get("pkg")) in gone]
    shown = [f for f in findings if f not in hidden]
    left = {s: counts[s] - sum(1 for f in hidden if f.get("severity") == s) for s in app_scan.SEVERITIES}
    total = max(0, sum(left.values()))
    fixed = max(0, sum(fixable.values()) - sum(1 for f in hidden if f.get("fixed")))
    if total == 0 and not hidden:
        return None
    unused = [f for f in shown if f.get("status") == "not_affected"]
    unfixed_unused = sum(1 for f in unused if not f.get("fixed"))
    nofix = max(0, total - fixed - unfixed_unused)
    seen = [
        float(f["first_seen"]) for f in shown if not f.get("fixed") and isinstance(f.get("first_seen"), (int, float))
    ]
    state = _update_state(upd)
    worst = _worst(left)
    return {
        "name": name,
        "image": str(rec.get("image") or ""),
        "image_id": image_id,
        "worst": worst,
        "total": total,
        "fixed": fixed,
        "serious": app_scan.verdict(rec, kev, app_name=name, dismissed_keys=set(gone))["serious"],
        "update": {"state": state, "facts": upd.get("update") if state == "ready" and isinstance(upd, dict) else None},
        "suggestions": _suggestions(total, fixed, len(unused), nofix, min(seen) if seen else None, state),
        "findings": [{**f, "kev": f.get("id") in kev} for f in shown],
        "more": max(0, total - len(shown)),
        "dismissed": [
            {
                k: gone[key_of(name, f.get("id"), f.get("pkg"))].get(k)
                for k in ("id", "pkg", "severity", "reason", "by", "until")
            }
            for f in hidden
        ],
    }


def _order(row: dict[str, Any]) -> tuple[int, int, str]:
    sev = app_scan.SEVERITIES.index(row["worst"]) if row["worst"] in app_scan.SEVERITIES else len(app_scan.SEVERITIES)
    return (sev, -int(row["serious"]), row["name"])


def suggestions(now: float | None = None) -> dict[str, Any]:
    """Every app with findings, worst first; {"on": False, "apps": []} while the scan is off."""
    if not app_scan.config()["on"]:
        return {"on": False, "apps": [], "days": DISMISS_DAYS}
    gone = dismissed(now)
    updates = _updates()
    kev = app_scan.kev_ids()
    rows = []
    for image_id, info in app_scan.apps_by_image().items():
        rec = app_scan.record(image_id) or {}
        if not rec.get("matched_at"):
            continue
        for name in info["names"]:
            row = app_row(name, image_id, rec, gone, updates.get(name), kev)
            if row:
                rows.append(row)
    return {"on": True, "apps": sorted(rows, key=_order), "days": DISMISS_DAYS}
