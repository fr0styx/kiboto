"""Which fans Kiboto may drive (STORAGE-4).

On the boards Kiboto knows (the Zettlab drives' fan drivers, and Zettlab or Aoostar machines) it
drives the drive fans as it always has. On any other PC a motherboard's fan headers can be a CPU
cooler, a pump or a case fan, and Kiboto can't tell which: there it only reads the fans, and the
board's own settings run them, until an administrator turns fan control on and says, fan by fan,
which ones cool the drives (the channel map). Only those are then driven, by the drive curve; the
others are never written.

Before Kiboto first takes a fan over, the mode and speed the board had set are written down
(data/fan_modes.json); whenever Kiboto stops driving that fan (control turned off, the fan left to
the board, a failsafe or shutdown) they are put back.
"""

from __future__ import annotations

import glob
import os
import re
from typing import Any

from backend.config import DATA_DIR, FAN_STATE_FILE, logger
from backend.fsutil import SETTINGS_RECHECK_SECS, atomic_write_json, locked_json, read_json, read_json_cached

KNOWN_DRIVERS = ("zettlab_d8_fans", "zettos_pwm_fan")
ROLES = ("drives", "board")
CHANNEL = re.compile(r"pwm[1-9]")


def modes_file() -> str:
    return os.path.join(DATA_DIR, "fan_modes.json")


def _name(hw: str) -> str:
    try:
        with open(os.path.join(hw, "name")) as f:
            return f.read().strip()
    except OSError:
        return ""


def known_driver(hw: str | None) -> bool:
    """A Zettlab fan driver (fans.known_board adds any fan device of a Zettlab or Aoostar machine)."""
    return bool(hw) and _name(str(hw)) in KNOWN_DRIVERS


def settings() -> dict[str, Any]:
    """{"on": whether an administrator turned fan control on for this PC, "map": {pwmN: role}}."""
    saved = read_json_cached(FAN_STATE_FILE, {}, max_age=SETTINGS_RECHECK_SECS)
    saved = saved if isinstance(saved, dict) else {}
    raw = saved.get("channel_map")
    raw = raw if isinstance(raw, dict) else {}
    cmap = {str(k): str(v) for k, v in raw.items() if CHANNEL.fullmatch(str(k)) and v in ROLES}
    return {"on": saved.get("other_board_control") is True, "map": cmap}


def driven(known: bool) -> set[str] | None:
    """The channels Kiboto may drive: None for every one (a known board, fans.known_board), else the
    ones mapped to the drives while control is on (none while it is off: read only)."""
    if known:
        return None
    cfg = settings()
    return {k for k, role in cfg["map"].items() if role == "drives"} if cfg["on"] else set()


def channels(hw: str | None) -> list[str]:
    """The fan channels (pwmN) the device has, in order."""
    if not hw:
        return []
    found = [os.path.basename(p) for p in glob.glob(os.path.join(hw, "pwm[1-9]"))]
    return sorted(k for k in found if CHANNEL.fullmatch(k))


def _read(path: str) -> str | None:
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return None


def _key(hw: str, channel: str) -> str:
    return f"{_name(hw) or os.path.basename(hw)}:{channel}"


def remember(hw: str, channel: str) -> None:
    """The board's own mode and speed for a fan, written down the first time Kiboto takes it over
    (never again while Kiboto drives it, so what is kept is the board's, not Kiboto's)."""
    key = _key(hw, channel)
    with locked_json(modes_file()):
        saved = read_json(modes_file(), {})
        saved = saved if isinstance(saved, dict) else {}
        if key in saved:
            return
        base = os.path.join(hw, channel)
        saved[key] = {"enable": _read(f"{base}_enable"), "pwm": _read(base)}
        atomic_write_json(modes_file(), saved)


def hand_back(hw: str | None, keep: set[str] | None, write: Any) -> list[str]:
    """Every fan of this device that Kiboto took over and no longer drives (not in `keep`; all of
    them for an empty set) gets the board's own mode and speed back. `write(path, value)` writes a
    fan file (fans._write_sysfs). The fans handed back."""
    if not hw or not os.path.exists(modes_file()):
        return []
    prefix = f"{_name(hw) or os.path.basename(hw)}:"
    done: list[str] = []
    with locked_json(modes_file()):
        saved = read_json(modes_file(), {})
        saved = saved if isinstance(saved, dict) else {}
        gone = [
            k
            for k in saved
            if keep is not None
            and k.startswith(prefix)
            and CHANNEL.fullmatch(k[len(prefix) :])
            and k[len(prefix) :] not in keep
        ]
        for key in gone:
            channel = key[len(prefix) :]
            if _restore(os.path.join(hw, channel), saved.pop(key), write):
                done.append(channel)
            else:
                logger.warning("[FANS] %s did not take the board's own settings back", channel)
        if gone:
            atomic_write_json(modes_file(), saved)
    if done:
        logger.info("[FANS] %s fan(s) handed back to the board's own settings", len(done))
    return done


def _restore(base: str, was: Any, write: Any) -> bool:
    was = was if isinstance(was, dict) else {}
    enable, pwm = str(was.get("enable") or ""), str(was.get("pwm") or "")
    ok = True
    if enable == "1" and pwm.isdigit():  # the board had set a fixed speed: that speed again
        ok = bool(write(base, int(pwm)))
    if enable.isdigit() and os.path.exists(f"{base}_enable"):
        ok = bool(write(f"{base}_enable", int(enable))) and ok
    return ok


def status(hw: str | None, known: bool) -> dict[str, Any]:
    """For the fan page: whether the board is known, whether control is on, and each fan's role."""
    cfg = settings()
    return {
        "known": known,
        "on": cfg["on"],
        "channels": [{"key": k, "role": cfg["map"].get(k, "board")} for k in channels(hw)],
    }


def save(on: bool, cmap: dict[str, str]) -> dict[str, Any]:
    """An administrator's choice for this PC: control on or off, and each fan's role."""
    bad = [k for k, v in cmap.items() if not CHANNEL.fullmatch(str(k)) or v not in ROLES]
    if bad:
        raise ValueError(f"Not a fan or a role Kiboto knows: {', '.join(sorted(map(str, bad)))}")
    with locked_json(FAN_STATE_FILE):
        cfg = read_json(FAN_STATE_FILE, {})
        cfg = cfg if isinstance(cfg, dict) else {}
        cfg["other_board_control"] = bool(on)
        cfg["channel_map"] = {str(k): str(v) for k, v in cmap.items()}
        atomic_write_json(FAN_STATE_FILE, cfg)
    return {"on": bool(on), "map": dict(cfg["channel_map"])}
