"""How a drive's model did in a large fleet: Backblaze's published failure rate per model.

The table (backend/resources/drive_models_afr.json) is bundled and says where its figures come
from and for which year. smartctl names a model in several ways ("WDC  WUH721816ALE6L4",
"HGST HUH721212ALE604", "ST16000NM001G-2KK103"), so names are compared without the maker's
prefix, spaces and case. Nothing here touches a disk or the network.
"""

from __future__ import annotations

import json
import os
import re
from functools import cache
from typing import Any

from backend.config import logger

TABLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "drive_models_afr.json")
PREFIXES = ("WESTERNDIGITAL", "SEAGATE", "TOSHIBA", "HITACHI", "HGST", "WDC", "WD")


def normalise(model: Any) -> str:
    """A model name as the table keys it: upper case, no spaces, no maker in front."""
    s = re.sub(r"[\s_]+", "", str(model or "")).upper()
    for p in PREFIXES:
        if s.startswith(p) and len(s) > len(p) + 3:
            s = s[len(p) :].lstrip("-")
            break
    return s


@cache
def _table() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    try:
        with open(TABLE, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        logger.warning("drive_models: %s could not be read; no model notes", TABLE, exc_info=True)
        return {}, {}
    rows = {normalise(m.get("model")): m for m in doc.get("models") or [] if m.get("model")}
    return doc, rows


def _find(key: str, rows: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    if key in rows:
        return rows[key]
    # Seagate adds a build suffix ("ST16000NM001G-2KK103"); match the part before it
    head = key.split("-", 1)[0]
    return rows.get(head) if head and head != key else None


def model_note(model: Any) -> dict[str, Any] | None:
    """{afr_pct, drive_days, period, source_url} for a model in the table, else None."""
    key = normalise(model)
    if not key:
        return None
    doc, rows = _table()
    row = _find(key, rows)
    if not row:
        return None
    return {
        "afr_pct": float(row["afr_pct"]),
        "drive_days": int(row["drive_days"]),
        "period": str(doc.get("period") or ""),
        "source_url": str(doc.get("source_url") or ""),
    }


def rated_tbw_tb(model: Any) -> float | None:
    """The terabytes a model is rated to write, when the table knows it (no entry has it yet)."""
    _doc, rows = _table()
    row = _find(normalise(model), rows) if model else None
    value = (row or {}).get("rated_tbw_tb")
    return float(value) if isinstance(value, (int, float)) and value > 0 else None
