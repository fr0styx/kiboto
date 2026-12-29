"""Read-only systemd failed units & current-boot errors quick-view.

Queries `systemctl --failed --output=json` and the errors since the machine started, via `kiboto-door`
on Kiboto OS (or locally when systemd is reachable), so administrators can immediately spot broken
services and errors in one view without opening SSH.

The errors keep to what Services and logs may show (journal_log.py): the own lines of the services
Kiboto is made of, of the units that have failed, and of the kernel, without the secrets in them. A
unit that runs what people typed or scheduled is named and no more: its description can be the command.

Who may not read the log gets the names of the failed units, which systemd tells everybody, and no more:
neither the root service nor the log is asked then.
"""

from __future__ import annotations

import json
import shutil
import threading
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from backend import door, machine_key
from backend.logging_config import sanitize_string
from backend.services import host_services, journal_log

Run = Callable[[list[str]], tuple[int, str, str]]
_ONE = threading.Lock()  # a look at the log takes root up to three seconds: one page after the other
WAIT = 5  # seconds for the one before it
BUSY = "The errors are being read already: try again later"


def parse_failed_units_json(raw: str) -> list[dict[str, str]]:
    """Parses `systemctl --failed --output=json` output."""
    try:
        items = json.loads(raw or "[]")
    except ValueError:
        return []
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for item in items[:50]:
        if not isinstance(item, dict):
            continue
        unit = str(item.get("unit") or "").strip()
        if not unit:
            continue
        out.append(
            {
                "unit": unit[:128],
                "load": str(item.get("load") or "loaded")[:32],
                "active": str(item.get("active") or "failed")[:32],
                "sub": str(item.get("sub") or "failed")[:32],
                "description": str(item.get("description") or ""),
            }
        )
    return out


def _errors(cap: int, do: Run | None) -> list[str]:
    """The newest errors since the machine started, the last one last. The same error is one line, with how often."""
    now = int(time.time() * 1_000_000)
    try:
        rows = journal_log.read_here("", "problems", 0, now, 0, "", do=do, worst=journal_log.ERROR, this_start=True)
    except (OSError, RuntimeError):
        return []
    lines = []
    for row in reversed(rows["rows"][:cap]):
        at = datetime.fromtimestamp(row["at"] / 1_000_000).astimezone().isoformat(timespec="seconds")
        often = f" (\u00d7{row['n']})" if row["n"] > 1 else ""
        lines.append(f"{at} {row['who']}: {' '.join(row['text'].split())}"[:260] + often)
    return lines


def get_failed_units_here(limit: int = 40, do: Run | None = None, with_log: bool = True) -> dict[str, Any]:
    """The failed units, and the errors since the machine started. Without the log only the units' names."""
    if do is None and not shutil.which("systemctl"):
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    runner = do or machine_key.run
    cap = max(5, min(100, int(limit)))
    try:
        rc, out, err = runner(["systemctl", "--failed", "--no-pager", "--output=json"])
    except OSError:
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    if rc != 0 and "System has not been booted with systemd" in (err or ""):
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    units = parse_failed_units_json(out)
    open_ones = host_services.with_a_log([u["unit"] for u in units], runner) if with_log else set()
    for unit in units:
        unit["description"] = sanitize_string(unit["description"])[:200] if unit["unit"] in open_ones else ""

    return {
        "available": True,
        "failed_count": len(units),
        "units": units,
        "boot_errors": _errors(cap, do) if with_log else [],
    }


def collect(limit: int = 40, with_log: bool = False) -> dict[str, Any]:
    """Fetches failed systemd units and boot error journal entries (via host door on Kiboto OS)."""
    cap = max(5, min(100, int(limit)))
    if not with_log:
        return get_failed_units_here(cap, with_log=False)
    if not _ONE.acquire(timeout=WAIT):
        raise RuntimeError(BUSY)
    try:
        return door.via("machine.failed_units", get_failed_units_here, limit=cap)
    finally:
        _ONE.release()
