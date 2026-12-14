"""The Front screen app's rules for the small screen on the front (frontcv-a).

- Which pages the screen shows, and in what order (``page_order``, ``pages_off``). Until someone
  chooses, the four pages it always had turn in their old order; the clock page is off.
- At night (``night_mode``, from 22:00 to 07:00 unless chosen otherwise) the screen dims and the
  clock page shows, whatever the page list says.
- With ``warnings_front`` on (off until someone turns it on), a drive, storage or backup warning in
  the event log jumps to the front: the screen shows the overview page, with the warning, and stops
  turning pages until someone has looked at it in Kiboto (``seen_upto``: the bell was opened, or
  every entry was marked read).
- The page speed (``cycle_seconds``) is kept with the screen's settings, so it survives a restart.

The settings live with the screen's others in SCREEN_STATE_FILE (backend/hardware/screen.py).
"""

from __future__ import annotations

import time
from typing import Any

from backend.hardware.screen import get_screen_state, is_in_time_window, save_screen_state
from backend.state import Z_STATE

# the screen's pages by their index (the web page's lcd-page-<n>, lcd_pil's _PAGES)
PAGES = ("overview", "drives", "network", "copy", "clock")
CLOCK = PAGES.index("clock")
DEFAULT_OFF = ("clock",)
WARN_LEVELS = frozenset({"warning", "warn", "error", "critical", "crit"})
WARN_PLACES = frozenset({"drives", "storage", "backup"})  # event_store.LINKS: a drive or backup problem
HOLD_SECS = 600  # the app's pause: the page stays for ten minutes, then turns again


def page_order(cfg: dict[str, Any]) -> list[str]:
    """Every page, in the order chosen; pages a saved order does not name follow in their own order."""
    raw = cfg.get("page_order")
    chosen: list[str] = []
    for p in raw if isinstance(raw, list) else []:
        if p in PAGES and p not in chosen:
            chosen.append(p)
    return chosen + [p for p in PAGES if p not in chosen]


def pages_off(cfg: dict[str, Any]) -> list[str]:
    raw = cfg.get("pages_off")
    return [p for p in raw if p in PAGES] if isinstance(raw, list) else list(DEFAULT_OFF)


def shown_pages(cfg: dict[str, Any]) -> list[int]:
    """The indexes of the pages that turn, in order; never empty (the overview, if all are off)."""
    off = set(pages_off(cfg))
    return [PAGES.index(p) for p in page_order(cfg) if p not in off] or [0]


def night_now(cfg: dict[str, Any], now_minutes: int | None = None) -> bool:
    if not cfg.get("night_mode"):
        return False
    return is_in_time_window(str(cfg.get("night_start") or "22:00"), str(cfg.get("night_end") or "07:00"), now_minutes)


def _when(e: dict[str, Any]) -> float:
    try:
        return float(e.get("last_ts") or e.get("ts") or 0)
    except (TypeError, ValueError):
        return 0.0


def waiting_warning(cfg: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The newest drive, storage or backup warning nobody has looked at, while the switch is on."""
    if not cfg.get("warnings_front"):
        return None
    try:
        seen = float(cfg.get("seen_upto") or 0)
    except (TypeError, ValueError):
        seen = 0.0
    found = [
        e
        for e in events
        if isinstance(e, dict)
        and str(e.get("level") or "").lower() in WARN_LEVELS
        and e.get("link") in WARN_PLACES
        and _when(e) > seen
    ]
    return max(found, key=_when) if found else None


def hold(
    cfg: dict[str, Any], events: list[dict[str, Any]], now_minutes: int | None = None
) -> tuple[str, int, dict[str, Any] | None] | None:
    """What keeps a page on the screen: a warning (the overview), else the night (the clock page)."""
    w = waiting_warning(cfg, events)
    if w is not None:
        return ("warning", 0, w)
    if night_now(cfg, now_minutes):
        return ("night", CLOCK, None)
    return None


def cycle_seconds(cfg: dict[str, Any] | None = None) -> int:
    """How often the page turns: the saved choice, else what was set since the start (0 = never)."""
    cfg = get_screen_state() if cfg is None else cfg
    if "cycle_seconds" in cfg:
        try:
            return max(0, int(cfg.get("cycle_seconds") or 0))
        except (TypeError, ValueError):
            return 0
    return int(Z_STATE.lcd_cycle_seconds or 0)


def step_page(current: int, cfg: dict[str, Any], step: int = 1) -> int:
    """The shown page `step` away from `current` (the first shown one when it is not shown)."""
    shown = shown_pages(cfg)
    if current not in shown:
        return shown[0]
    return shown[(shown.index(current) + step) % len(shown)]


def _events() -> list[dict[str, Any]]:
    with Z_STATE.lock:
        return list(Z_STATE.event_log)


def tick(now: float | None = None) -> int:
    """One look from the stats collector: hold a page, or turn to the next when it is due."""
    now = time.time() if now is None else now
    cfg = get_screen_state()
    held = hold(cfg, _events())
    page = Z_STATE.current_lcd_page
    if held is not None:
        if page != held[1]:
            page = Z_STATE.set_lcd_page(held[1], count=len(PAGES))
        return page
    if page not in shown_pages(cfg):  # a page just taken off the list, or the night's clock page
        return Z_STATE.set_lcd_page(step_page(page, cfg), count=len(PAGES))
    secs = cycle_seconds(cfg)
    if secs > 0 and now - Z_STATE.last_lcd_cycle_time >= secs:
        page = Z_STATE.set_lcd_page(step_page(page, cfg), count=len(PAGES))
    return page


def lcd_stats(cfg: dict[str, Any] | None = None, now: float | None = None) -> dict[str, Any]:
    """The `lcd` part of the live stats: the page, the pages that turn, what holds the screen and
    when the page turns next (seconds; more than the page speed while the app's pause lasts)."""
    cfg = get_screen_state() if cfg is None else cfg
    now = time.time() if now is None else now
    held = hold(cfg, _events())
    secs = cycle_seconds(cfg)
    out: dict[str, Any] = {
        "page": Z_STATE.current_lcd_page,
        "cycle_seconds": secs,
        "pages": shown_pages(cfg),
        "held": held[0] if held else "",
        "next_in": max(0, round(Z_STATE.last_lcd_cycle_time + secs - now)) if secs and not held else 0,
    }
    if held is not None and held[2] is not None:
        out["warning"] = str(held[2].get("title") or "")
    return out


def pause(on: bool, now: float | None = None) -> None:
    """The app's pause button: the page stays (HOLD_SECS), or turns on its own time again."""
    now = time.time() if now is None else now
    with Z_STATE.lcd.lock:
        Z_STATE.lcd.last_cycle_time = now + HOLD_SECS if on else now
    Z_STATE.ui_wake.set()


def turn_page(step: int) -> int:
    """Next (1) or previous (-1) among the shown pages, from the app or the copy button."""
    return Z_STATE.set_lcd_page(step_page(Z_STATE.current_lcd_page, get_screen_state(), step), count=len(PAGES))


def mark_seen(upto: float | None = None) -> dict[str, Any]:
    """Someone looked at the warnings in Kiboto: the screen lets go of everything up to now."""
    cfg = get_screen_state()
    upto = time.time() if upto is None else float(upto)
    try:
        before = float(cfg.get("seen_upto") or 0)
    except (TypeError, ValueError):
        before = 0.0
    if upto > before:
        save_screen_state({"seen_upto": upto})
    return {"held": (hold(get_screen_state(), _events()) or ("",))[0]}


def settings_update(data: dict[str, Any]) -> dict[str, Any]:
    """Checks the app's part of a POST /api/screen and fills in what follows from it."""
    out = dict(data)
    if "page_order" in out:
        out["page_order"] = page_order({"page_order": out["page_order"]})
    if "pages_off" in out:
        out["pages_off"] = pages_off({"pages_off": out["pages_off"]})
    if out.get("warnings_front") and not get_screen_state().get("warnings_front"):
        out["seen_upto"] = time.time()  # only warnings from now on jump to the front, not old ones
    return out
