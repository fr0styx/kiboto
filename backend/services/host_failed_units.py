"""Read-only systemd failed units & current-boot error journal quick-view.

Queries `systemctl --failed --output=json` (with plain-text fallback) and
`journalctl -b -p err..emerg --output=short-iso` via `kiboto-door` on Kiboto OS
(or locally when systemd is reachable) so administrators can immediately spot
broken services and boot errors in one view without opening SSH.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from typing import Any

from backend import door, machine_key
from backend.logging_config import sanitize_string

Run = Callable[[list[str]], tuple[int, str, str]]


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
                "description": str(item.get("description") or "")[:200],
            }
        )
    return out


def parse_journal_errors(raw: str, limit: int = 40) -> list[str]:
    """Parses bounded current-boot error lines from `journalctl -b -p err..emerg`, without the secrets in them:
    hidden first, over all lines at once (a key runs over several), and cut to length after, so the cut
    can't hide what makes a secret known as one."""
    lines = [ln.strip() for ln in sanitize_string(raw or "").splitlines() if ln.strip() and not ln.startswith("-- ")]
    cap = max(1, min(100, int(limit)))
    return [ln[:260] for ln in lines[-cap:]]


def get_failed_units_here(limit: int = 40, do: Run | None = None) -> dict[str, Any]:
    """Runs `systemctl --failed` and `journalctl -b -p err..emerg` locally."""
    sc_bin = shutil.which("systemctl")
    if do is None and not sc_bin:
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    runner = do or machine_key.run
    cap = max(5, min(100, int(limit)))
    try:
        rc, out, err = runner([sc_bin or "systemctl", "--failed", "--no-pager", "--output=json"])
    except OSError:
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    if rc != 0 and "System has not been booted with systemd" in (err or ""):
        return {"available": False, "failed_count": 0, "units": [], "boot_errors": []}

    units = parse_failed_units_json(out)
    boot_errors: list[str] = []
    jc_bin = shutil.which("journalctl")
    if jc_bin or do is not None:
        try:
            rc_log, out_log, _err_log = runner(
                [jc_bin or "journalctl", "-b", "-p", "err..emerg", "-n", str(cap), "--output=short-iso", "--no-pager"]
            )
            if rc_log == 0:
                boot_errors = parse_journal_errors(out_log, limit=cap)
        except OSError:
            boot_errors = []

    return {
        "available": True,
        "failed_count": len(units),
        "units": units,
        "boot_errors": boot_errors,
    }


def collect(limit: int = 40) -> dict[str, Any]:
    """Fetches failed systemd units and boot error journal entries (via host door on Kiboto OS)."""
    cap = max(5, min(100, int(limit)))
    return door.via("machine.failed_units", get_failed_units_here, limit=cap)
