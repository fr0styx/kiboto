"""The ready-made pictures a person can choose in My account instead of a photo of their own.

Kiboto's own drawings in the Lagoon palette (teal, amber and the blue-green neutrals): simple
animals, plants and things, each a round SVG. They are served by GET /api/auth/avatar-presets/{id}
and, once chosen, as the person's picture (backend/services/avatars.py). A person's choice is
checked against this list, so nothing else is ever served as a ready-made picture.
"""

from __future__ import annotations

TEAL = "#0a7a70"
TEAL_LIGHT = "#33cdb8"
AMBER = "#f2a93b"
AMBER_LIGHT = "#f6b44c"
INK = "#1a2629"
NIGHT = "#121b1e"
MIST = "#e8eeee"
STONE = "#95a8ab"


def _round(bg: str, body: str) -> str:
    """A drawing on a round background, clipped to the circle."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96" width="96" height="96">'
        '<clipPath id="c"><circle cx="48" cy="48" r="48"/></clipPath>'
        f'<g clip-path="url(#c)"><rect width="96" height="96" fill="{bg}"/>{body}</g></svg>'
    )


# id -> the drawing; the order is the order the picker shows them in
PRESETS: dict[str, str] = {
    "fox": _round(
        TEAL,
        f'<polygon points="20,26 36,42 60,42 76,26 72,58 48,78 24,58" fill="{AMBER}"/>'
        f'<polygon points="24,32 33,42 27,46" fill="{INK}"/><polygon points="72,32 63,42 69,46" fill="{INK}"/>'
        f'<polygon points="32,58 48,78 64,58 48,64" fill="{MIST}"/>'
        f'<circle cx="39" cy="52" r="3.2" fill="{INK}"/><circle cx="57" cy="52" r="3.2" fill="{INK}"/>'
        f'<circle cx="48" cy="74" r="3" fill="{INK}"/>',
    ),
    "owl": _round(
        INK,
        f'<polygon points="26,34 32,20 42,34" fill="{TEAL_LIGHT}"/><polygon points="54,34 64,20 70,34" fill="{TEAL_LIGHT}"/>'
        f'<ellipse cx="48" cy="58" rx="24" ry="28" fill="{TEAL_LIGHT}"/>'
        f'<ellipse cx="48" cy="70" rx="13" ry="12" fill="{TEAL}"/>'
        f'<circle cx="39" cy="48" r="9" fill="{MIST}"/><circle cx="57" cy="48" r="9" fill="{MIST}"/>'
        f'<circle cx="39" cy="48" r="4" fill="{INK}"/><circle cx="57" cy="48" r="4" fill="{INK}"/>'
        f'<polygon points="44,56 52,56 48,63" fill="{AMBER}"/>',
    ),
    "cat": _round(
        AMBER_LIGHT,
        f'<polygon points="24,46 26,20 44,34" fill="{INK}"/><polygon points="72,46 70,20 52,34" fill="{INK}"/>'
        f'<circle cx="48" cy="56" r="25" fill="{INK}"/>'
        f'<ellipse cx="39" cy="53" rx="3.5" ry="5.5" fill="{TEAL_LIGHT}"/>'
        f'<ellipse cx="57" cy="53" rx="3.5" ry="5.5" fill="{TEAL_LIGHT}"/>'
        f'<polygon points="44,62 52,62 48,66" fill="{AMBER_LIGHT}"/>'
        f'<path d="M30 64h10M30 70l10-3M66 64H56M66 70l-10-3" stroke="{STONE}" stroke-width="2" stroke-linecap="round"/>',
    ),
    "whale": _round(
        TEAL_LIGHT,
        f'<path d="M14 58c0-16 16-24 34-24s30 10 30 22l10-9-2 18-8-4c-4 11-16 15-32 15-18 0-32-6-32-18z" fill="{TEAL}"/>'
        f'<path d="M20 62c8 8 40 10 52 0" stroke="{MIST}" stroke-width="3" fill="none" stroke-linecap="round"/>'
        f'<circle cx="32" cy="52" r="3.2" fill="{MIST}"/>'
        f'<path d="M48 30v-9M42 24l6-5 6 5" stroke="{MIST}" stroke-width="3" fill="none" stroke-linecap="round"/>',
    ),
    "turtle": _round(
        INK,
        f'<rect x="26" y="58" width="9" height="12" rx="4" fill="{AMBER}"/>'
        f'<rect x="58" y="58" width="9" height="12" rx="4" fill="{AMBER}"/>'
        f'<circle cx="77" cy="54" r="8" fill="{AMBER}"/><circle cx="80" cy="52" r="1.8" fill="{INK}"/>'
        f'<path d="M20 62a27 25 0 0 1 54 0z" fill="{TEAL_LIGHT}"/>'
        f'<path d="M47 38v24M33 46l14 6 14-6M28 58l19-6 19 6" stroke="{TEAL}" stroke-width="3" fill="none"/>',
    ),
    "bird": _round(
        TEAL_LIGHT,
        f'<path d="M24 70l-10 8 18-2z" fill="{AMBER}"/>'
        f'<circle cx="46" cy="54" r="22" fill="{AMBER}"/>'
        f'<path d="M30 56c8 12 22 12 28 2-10 2-20 0-28-2z" fill="{AMBER_LIGHT}"/>'
        f'<circle cx="54" cy="46" r="3.4" fill="{INK}"/>'
        f'<polygon points="66,48 78,52 66,56" fill="{INK}"/>',
    ),
    "peaks": _round(
        TEAL,
        f'<circle cx="68" cy="30" r="10" fill="{AMBER_LIGHT}"/>'
        f'<polygon points="0,84 34,36 54,62 64,50 96,84" fill="{INK}"/>'
        f'<polygon points="34,36 42,48 36,46 30,50 27,46" fill="{MIST}"/>'
        f'<polygon points="64,50 70,58 64,56 60,58" fill="{MIST}"/>'
        f'<rect y="80" width="96" height="16" fill="{TEAL_LIGHT}"/>',
    ),
    "leaf": _round(
        MIST,
        f'<path d="M26 74c-4-28 16-48 46-50 2 30-16 50-46 50z" fill="{TEAL}"/>'
        f'<path d="M26 74L62 36M40 58h12M46 50l2-10" stroke="{TEAL_LIGHT}" stroke-width="3" stroke-linecap="round"/>',
    ),
    "moon": _round(
        NIGHT,
        f'<circle cx="44" cy="50" r="24" fill="{AMBER_LIGHT}"/><circle cx="56" cy="42" r="22" fill="{NIGHT}"/>'
        f'<circle cx="70" cy="66" r="2.5" fill="{MIST}"/><circle cx="62" cy="24" r="2" fill="{MIST}"/>'
        f'<circle cx="78" cy="40" r="1.6" fill="{TEAL_LIGHT}"/><circle cx="24" cy="24" r="1.6" fill="{TEAL_LIGHT}"/>',
    ),
    "sun": _round(
        TEAL_LIGHT,
        f'<path d="M48 14v12M48 70v12M14 48h12M70 48h12M24 24l8 8M64 64l8 8M72 24l-8 8M32 64l-8 8" '
        f'stroke="{AMBER}" stroke-width="5" stroke-linecap="round"/>'
        f'<circle cx="48" cy="48" r="17" fill="{AMBER_LIGHT}"/>'
        f'<path d="M41 52c4 4 10 4 14 0" stroke="{INK}" stroke-width="2.5" fill="none" stroke-linecap="round"/>'
        f'<circle cx="42" cy="44" r="2.2" fill="{INK}"/><circle cx="54" cy="44" r="2.2" fill="{INK}"/>',
    ),
    "cactus": _round(
        AMBER_LIGHT,
        f'<path d="M42 52h-9V40M54 46h9V36" stroke="{TEAL}" stroke-width="9" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<rect x="41" y="22" width="14" height="50" rx="7" fill="{TEAL}"/>'
        f'<path d="M46 32v4M50 44v4M46 56v4" stroke="{TEAL_LIGHT}" stroke-width="2" stroke-linecap="round"/>'
        f'<polygon points="30,68 66,68 60,86 36,86" fill="{INK}"/>',
    ),
    "boat": _round(
        TEAL,
        f'<polygon points="48,20 48,54 26,54" fill="{AMBER_LIGHT}"/><polygon points="52,28 52,54 68,54" fill="{MIST}"/>'
        f'<polygon points="18,58 78,58 68,70 28,70" fill="{MIST}"/>'
        f'<path d="M8 78c8-5 14-5 22 0s14 5 22 0 14-5 22 0 14 5 22 0" stroke="{TEAL_LIGHT}" stroke-width="4" fill="none"/>',
    ),
}


def known(preset_id: str) -> bool:
    return isinstance(preset_id, str) and preset_id in PRESETS


def svg_of(preset_id: str) -> bytes | None:
    """The drawing's bytes, or None for an id that is not on the list."""
    return PRESETS[preset_id].encode("utf-8") if known(preset_id) else None
