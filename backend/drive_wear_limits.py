"""The SSD limits Drive Health warns at: one setting for the whole machine (Drive Health › Settings).

- life_warn_pct: "Keep an eye on it" once an SSD has this much of its life left or less (an NVMe
  drive's percentage used read as 100 minus it, a SATA SSD's life-left value). The default, 20,
  is what Drive Health always did (NVMe from 80 % used, SATA at 20 % left). It stays between 10 and
  50: the "less than 10 % life left" alert reads the wear from this finding, so it cannot be set
  below that alert.
- written_tb_warn: "Keep an eye on it" once an SSD has written this many terabytes. Off (None) by
  default, as before; 1 to 100,000 TB when set.

"Replace soon" stays where it was (an NVMe drive past its rated life, a SATA SSD at 10 % or less).
Kept in the data folder like the other Drive Health settings (drive_strictness)."""

from __future__ import annotations

import os
from typing import Any

from backend import config
from backend.config import logger
from backend.fsutil import atomic_write_json, locked_json, read_json

LIFE_WARN_PCT = 20
LIFE_WARN_MIN, LIFE_WARN_MAX = 10, 50
WRITTEN_TB_MIN, WRITTEN_TB_MAX = 1, 100_000
DEFAULTS: dict[str, Any] = {"life_warn_pct": LIFE_WARN_PCT, "written_tb_warn": None}


def _file() -> str:
    return os.path.join(config.DATA_DIR, "drive_ssd_limits.json")


def _life(value: Any) -> int | None:
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and LIFE_WARN_MIN <= value <= LIFE_WARN_MAX
        else None
    )


def _written(value: Any) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and WRITTEN_TB_MIN <= value <= WRITTEN_TB_MAX
    return value if ok else None


def limits() -> dict[str, Any]:
    """The saved limits, each one the default when nothing (or nothing valid) is saved."""
    try:
        data = read_json(_file(), {})
    except (OSError, ValueError):
        logger.warning("drive_wear_limits: %s could not be read; using the defaults", _file(), exc_info=True)
        return dict(DEFAULTS)
    data = data if isinstance(data, dict) else {}
    life = _life(data.get("life_warn_pct"))
    return {
        "life_warn_pct": LIFE_WARN_PCT if life is None else life,
        "written_tb_warn": _written(data.get("written_tb_warn")),
    }


def save(life_warn_pct: Any, written_tb_warn: Any) -> dict[str, Any]:
    """Saves both limits; ValueError for a value out of bounds (written_tb_warn None turns it off)."""
    life = _life(life_warn_pct)
    if life is None:
        raise ValueError(f"Choose a life-left warning between {LIFE_WARN_MIN} and {LIFE_WARN_MAX} %.")
    written = None if written_tb_warn is None else _written(written_tb_warn)
    if written_tb_warn is not None and written is None:
        raise ValueError(f"Choose a written-data warning between {WRITTEN_TB_MIN} and {WRITTEN_TB_MAX} TB, or none.")
    out = {"life_warn_pct": life, "written_tb_warn": written}
    with locked_json(_file()):
        atomic_write_json(_file(), out)
    return out
