"""The person's desktop settings, kept with their account so every browser and address shows them.

The browser keeps these settings under the names below (its own storage is per browser and per
address); the account keeps a copy of each, as the text the browser stored. Only these names are
kept, and all of them together stay under DESKTOP_MAX_BYTES. The list matches DESKTOP_KEYS in
frontend/src/account-desktop-prefs.js (a test compares them).
"""

import json
from typing import Any

DESKTOP_MAX_BYTES = 64 * 1024

DESKTOP_KEYS = frozenset(
    {
        # the desktop widgets: which show, their order, the weather place, the clock and calendar
        "kiboto_widgets_config",
        # the dock
        "kiboto_dock_size",
        "kiboto_dock_scale",
        "kiboto_dock_position",
        "kiboto_dock_magnification",
        "kiboto_dock_autohide",
        "kiboto_dock_pinned_apps_v1",
        # the Start menu: the apps the person pinned there, A–Z or groups, the household apps they
        # took out of it, and those it has listed (an app not seen before is marked New)
        "kiboto_start_pinned_v1",
        "kiboto_start_view_v1",
        "kiboto_start_hidden_v1",
        "kiboto_start_seen_v1",
        # Start's recently opened apps: absent until the person turns Recent on; off forgets it
        "kiboto_start_recent_v1",
        # Start's layout the person picked (compact or regular); absent: their role's
        "kiboto_start_layout_v1",
        # the wallpaper's readability and the windows' glass
        "kiboto_wallpaper_blur",
        "kiboto_wallpaper_dim",
        # the person's own wallpaper; absent: the household default (services/wallpaper_choice.py)
        "kiboto_wallpaper_choice",
        "kiboto_login_wallpaper",
        "kiboto_wallpaper_motion",
        "kiboto_glass_blur",
        "kiboto_glass_opacity",
        "kiboto_window_radius",
        "kiboto_window_glow",
        "kiboto_eco_mode",
        # the screen saver and the automatic lock
        "kiboto_screensaver_enabled",
        "kiboto_screensaver_mode",
        "kiboto_screensaver_speed",
        "kiboto_screensaver_timeout",
        "kiboto_screensaver_require_lock",
        "kiboto_screensaver_amount",
        "kiboto_auto_lock_timeout_ms",
        "kiboto_language",
        # desktop icons where the person left them, and their own shortcuts
        "kiboto_desktop_icon_positions_v3",
        "kiboto_custom_desktop_shortcuts_v1",
        # folds and cards the person opened, closed or arranged
        "kiboto_collapsed_cards",
        "kiboto_ups_policy_collapsed",
        "kiboto_ai_sidebar_collapsed",
        "kiboto_ai_filters_open",
        "kiboto_remote_apps_open",
        "kiboto_sec_passed_open",
        "kiboto_getting_started_hidden",
        # Files: the last folder and the open tabs, per person rather than per browser (filesui-a)
        "kiboto_fm_last_path",
        "kiboto_fm_tabs",
        "lcd_dash_card_order",
        "lcd_dash_cards_locked",
        "lcd_led_card_order",
        "lcd_led_cards_locked",
        "lcd_copy_card_order",
        "lcd_copy_cards_locked",
    }
)


def unknown_keys(changes: dict[str, Any]) -> list[str]:
    """The names sent that are not desktop settings."""
    return sorted(k for k in changes if k not in DESKTOP_KEYS)


def merge(current: Any, changes: dict[str, str | None]) -> dict[str, str]:
    """The account's desktop settings after a change: only the names sent change, and a name sent
    as null is forgotten (the browser's default applies again)."""
    out = {k: v for k, v in (current or {}).items() if k in DESKTOP_KEYS and isinstance(v, str)}
    for key, value in changes.items():
        if value is None:
            out.pop(key, None)
        else:
            out[key] = value
    return out


def size_of(desktop: dict[str, str]) -> int:
    """How many bytes the settings take as kept."""
    return len(json.dumps(desktop, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
