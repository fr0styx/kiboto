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
- "Turn off when idle" (frontcv-b, ``idle_off``, off until chosen): the screen goes dark after the chosen
  time with no front-button press, sign-in, card copy or new warning; a card copy, a warning (new or
  held) and a button press bring it back (``tick`` here, button_listener, the sign-in).
- A look that shows a page in parts (fpstyle-a, lcd_pil.parts_for): the page speed turns its parts first,
  then the page; so do the front button and the app's Next.
- Colours "Same as Appearance" (frontcv-b, ``lcd_theme: "appearance"`` in the household's client
  preferences): the first administrator's look, its theme and accent mapped to the screen's palettes
  (``screen_prefs``), for both renderers and the app's preview.

The settings live with the screen's others in SCREEN_STATE_FILE (backend/hardware/screen.py).
"""

from __future__ import annotations

import re
import sqlite3
import time
from typing import Any

from backend.config import logger
from backend.hardware.screen import (
    get_screen_state,
    idle_asleep,
    is_in_time_window,
    note_activity,
    save_screen_state,
)
from backend.state import Z_STATE

# the screen's pages by their index (the web page's lcd-page-<n>, lcd_pil's _PAGES)
PAGES = ("overview", "drives", "network", "copy", "clock")
CLOCK = PAGES.index("clock")
DEFAULT_OFF = ("clock",)
WARN_LEVELS = frozenset({"warning", "warn", "error", "critical", "crit"})
WARN_PLACES = frozenset({"drives", "storage", "backup"})  # event_store.LINKS: a drive or backup problem
HOLD_SECS = 600  # the app's pause: the page stays for ten minutes, then turns again

APPEARANCE = "appearance"  # the screen's colours follow the first administrator's look
# an Appearance theme -> the screen's palette nearest to it (the reverse of look.js LEGACY)
LOOK_SCREEN = {
    "lagoon": "cyber",
    "fjord": "sapphire",
    "moss": "emerald",
    "heather": "amethyst",
    "canyon": "amber",
    "coral": "crimson",
    "dune": "amber",
    "indigo": "sapphire",
    "slate": "cyber",
    "classic": "cyber",
    "paper": "amber",
    "alloy": "sapphire",
    "snow": "sapphire",
    "bloom": "crimson",
    "tide": "cyber",
    "ember": "amber",
    "iris": "amethyst",
    "grove": "emerald",
    "eclipse": "cyber",
    "terracotta": "amber",
    "fern": "emerald",
    "flax": "amber",
}
# each theme's main colour, dark and light (scripts/theme_palettes.json: primary; look.js PRIMARY)
LOOK_PRIMARY = {
    "lagoon": ("#33cdb8", "#0b8274"),
    "fjord": ("#64bdf8", "#0378b1"),
    "moss": ("#98c275", "#567e32"),
    "heather": ("#c69ef4", "#825aac"),
    "canyon": ("#f39a66", "#a7572d"),
    "coral": ("#f69393", "#a75357"),
    "dune": ("#d6ac54", "#93670c"),
    "indigo": ("#99aefc", "#556ab8"),
    "slate": ("#94b9cc", "#537687"),
    "classic": ("#69eada", "#006b67"),
    "paper": ("#f7bc86", "#8d4521"),
    "alloy": ("#a5c9ff", "#204da5"),
    "snow": ("#a8d4ff", "#235db5"),
    "bloom": ("#ffadc9", "#9d3154"),
    "tide": ("#67ece7", "#03617b"),
    "ember": ("#ffaf7d", "#983c22"),
    "iris": ("#d0b7ff", "#6241ac"),
    "grove": ("#a5dfb8", "#295e4a"),
    "eclipse": ("#d8e0ed", "#38404b"),
    "terracotta": ("#ffb29a", "#93402d"),
    "fern": ("#c0dc8e", "#31562b"),
    "flax": ("#e5cb8b", "#595728"),
}
LOOK_RECHECK_SECS = 30.0
_HEX = re.compile(r"#[0-9a-f]{6}")
# what this process remembers: the newest warning that already woke the screen, the look read last
_KEPT: dict[str, Any] = {"warn_ts": 0.0, "look": None, "look_at": float("-inf")}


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
    found = [e for e in events if _is_warning(e) and _when(e) > seen]
    return max(found, key=_when) if found else None


def _is_warning(e: Any) -> bool:
    """A drive, storage or backup warning in the event log."""
    return isinstance(e, dict) and str(e.get("level") or "").lower() in WARN_LEVELS and e.get("link") in WARN_PLACES


def wake_for(events: list[dict[str, Any]], held: tuple[str, int, dict[str, Any] | None] | None) -> bool:
    """A card copy, a warning held on the screen or a new warning: the idle time starts again (and a
    screen that was off for being idle comes back). True when something did."""
    newest = max((_when(e) for e in events if _is_warning(e)), default=0.0)
    fresh = newest > float(_KEPT["warn_ts"])
    if fresh:
        _KEPT["warn_ts"] = newest
    if fresh or bool(getattr(Z_STATE, "copy_active", False)) or (held is not None and held[0] == "warning"):
        note_activity()
        return True
    return False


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
    events = _events()
    held = hold(cfg, events)
    wake_for(events, held)
    page = Z_STATE.current_lcd_page
    if held is not None:
        if page != held[1]:
            page = Z_STATE.set_lcd_page(held[1], count=len(PAGES))
        return page
    if page not in shown_pages(cfg):  # a page just taken off the list, or the night's clock page
        return Z_STATE.set_lcd_page(step_page(page, cfg), count=len(PAGES))
    secs = cycle_seconds(cfg)
    if secs > 0 and now - Z_STATE.last_lcd_cycle_time >= secs and not Z_STATE.next_lcd_part():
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
        "asleep": idle_asleep(cfg),  # off for being idle: the app's preview and the web screen go dark
        "part": Z_STATE.lcd.part,  # the part of the page on the screen, of "parts" (a look's, fpstyle-a)
        "parts": Z_STATE.lcd.parts,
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
    """Next (1) or previous (-1) among the shown pages, from the app or the copy button; Next shows the
    page's next part first where the look shows it in parts."""
    if step > 0 and Z_STATE.next_lcd_part():
        return Z_STATE.current_lcd_page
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
    note_activity()  # someone is setting the screen up: it stays on (and comes back) while they do
    if "page_order" in out:
        out["page_order"] = page_order({"page_order": out["page_order"]})
    if "pages_off" in out:
        out["pages_off"] = pages_off({"pages_off": out["pages_off"]})
    if out.get("warnings_front") and not get_screen_state().get("warnings_front"):
        out["seen_upto"] = time.time()  # only warnings from now on jump to the front, not old ones
    return out


def look_colours(look: Any) -> dict[str, str]:
    """A person's look (look.js normalizeLook) as the screen's palette and accent: light mode gets the
    screen's light palette, the others the dark palette nearest to the theme; the accent is the
    person's own, else the theme's main colour."""
    lk = look if isinstance(look, dict) else {}
    theme = str(lk.get("theme") or "")
    theme = theme if theme in LOOK_SCREEN else "lagoon"
    light = lk.get("mode") == "light"
    accent = str(lk.get("accent") or "").lower()
    if not _HEX.fullmatch(accent):
        accent = LOOK_PRIMARY[theme][1 if light else 0]
    return {"lcd_theme": "light" if light else LOOK_SCREEN[theme], "lcd_custom_accent": accent}


def first_admin_look(now: float | None = None) -> dict[str, Any]:
    """The look of the household's first active administrator ({} when they have none yet), read at
    most every LOOK_RECHECK_SECS (forget_look after a look is saved)."""
    now = time.monotonic() if now is None else now
    if _KEPT["look"] is not None and now - float(_KEPT["look_at"]) < LOOK_RECHECK_SECS:
        return dict(_KEPT["look"])
    from backend.users_db import get_user_by_id, list_users

    look: dict[str, Any] = {}
    try:
        for u in list_users():
            if u.get("status") == "active" and u.get("role_id") == "superadmin":
                saved = ((get_user_by_id(str(u["id"])) or {}).get("preferences") or {}).get("look")
                look = dict(saved) if isinstance(saved, dict) else {}
                break
    except (OSError, ValueError, KeyError, sqlite3.Error) as e:
        logger.debug("[Front screen] the first administrator's look could not be read: %s", e)
    _KEPT.update(look=look, look_at=now)
    return dict(look)


def forget_look() -> None:
    """A look was saved: the screen reads the first administrator's again on its next draw."""
    _KEPT["look_at"] = float("-inf")
    Z_STATE.ui_wake.set()


def screen_prefs(prefs: Any) -> dict[str, Any]:
    """The household's screen choices as the renderers use them: with "Same as Appearance" the theme
    and accent are the first administrator's look (``lcd_look`` says so; the saved choice stays)."""
    out = dict(prefs) if isinstance(prefs, dict) else {}
    if out.get("lcd_theme") != APPEARANCE:
        return out
    return {**out, **look_colours(first_admin_look()), "lcd_look": APPEARANCE}
