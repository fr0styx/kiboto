"""Typing text into a machine's screen as key presses (QMP send-key), for the keyboard layout the
guest uses: the same letter sits on another key on a German, French or Spanish keyboard, so the
keys are looked up in that layout's table. A character the layout cannot type is refused by name
before anything is sent.

The tables name physical keys by QEMU's names (US positions): "q" is the key right of Tab whatever
it prints. Dead keys (^ ` ´ on German, French and Spanish keyboards) print by themselves when
followed by a space; accented letters typed with a dead key are listed as two presses.
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.config import logger

MAX_CHARS = 2000
LAYOUTS = ("en-us", "de", "fr", "es")

Press = tuple[str, ...]  # modifier keys then the key, e.g. ("shift", "a")


def _letters(swap: dict[str, str] | None = None) -> dict[str, list[Press]]:
    swap = swap or {}
    out: dict[str, list[Press]] = {}
    for c in "abcdefghijklmnopqrstuvwxyz":
        key = swap.get(c, c)
        out[c] = [(key,)]
        out[c.upper()] = [("shift", key)]
    return out


def _rows(spec: dict[str, tuple[str, ...]]) -> dict[str, list[Press]]:
    """{key: (plain, shifted, altgr)}: what each key types."""
    out: dict[str, list[Press]] = {}
    for key, chars in spec.items():
        for mods, ch in zip(((), ("shift",), ("alt_r",)), chars, strict=False):
            if ch and ch not in out:
                out[ch] = [(*mods, key)]
    return out


def _common() -> dict[str, list[Press]]:
    return {" ": [("spc",)], "\n": [("ret",)], "\t": [("tab",)]}


def _en_us() -> dict[str, list[Press]]:
    t = _letters()
    t.update(
        _rows(
            {
                "grave_accent": ("`", "~"), "1": ("1", "!"), "2": ("2", "@"), "3": ("3", "#"), "4": ("4", "$"),
                "5": ("5", "%"), "6": ("6", "^"), "7": ("7", "&"), "8": ("8", "*"), "9": ("9", "("),
                "0": ("0", ")"), "minus": ("-", "_"), "equal": ("=", "+"), "bracket_left": ("[", "{"),
                "bracket_right": ("]", "}"), "backslash": ("\\", "|"), "semicolon": (";", ":"),
                "apostrophe": ("'", '"'), "comma": (",", "<"), "dot": (".", ">"), "slash": ("/", "?"),
            }
        )
    )  # fmt: skip
    t.update(_common())
    return t


def _de() -> dict[str, list[Press]]:
    t = _letters({"y": "z", "z": "y"})
    t.update(
        _rows(
            {
                "grave_accent": ("", "°"), "1": ("1", "!"), "2": ("2", '"', "²"), "3": ("3", "§", "³"),
                "4": ("4", "$"), "5": ("5", "%"), "6": ("6", "&"), "7": ("7", "/", "{"), "8": ("8", "(", "["),
                "9": ("9", ")", "]"), "0": ("0", "=", "}"), "minus": ("ß", "?", "\\"),
                "bracket_left": ("ü", "Ü"), "bracket_right": ("+", "*"), "semicolon": ("ö", "Ö"),
                "apostrophe": ("ä", "Ä"), "backslash": ("#", "'"), "less": ("<", ">", "|"),
                "comma": (",", ";"), "dot": (".", ":"), "slash": ("-", "_"), "q": ("", "", "@"),
                "e": ("", "", "€"), "m": ("", "", "µ"),
            }
        )
    )  # fmt: skip
    t["^"] = [("grave_accent",), ("spc",)]
    t["´"] = [("equal",), ("spc",)]
    t["`"] = [("shift", "equal"), ("spc",)]
    for v, (acute, grave, circ) in {
        "a": ("á", "à", "â"),
        "e": ("é", "è", "ê"),
        "i": ("í", "ì", "î"),
        "o": ("ó", "ò", "ô"),
        "u": ("ú", "ù", "û"),
    }.items():
        t[acute] = [("equal",), (v,)]
        t[grave] = [("shift", "equal"), (v,)]
        t[circ] = [("grave_accent",), (v,)]
    t.update(_common())
    return t


def _fr() -> dict[str, list[Press]]:
    t = _letters({"a": "q", "q": "a", "z": "w", "w": "z", "m": "semicolon"})
    t.update(
        _rows(
            {
                "grave_accent": ("²",), "1": ("&", "1"), "2": ("é", "2", "~"), "3": ('"', "3", "#"),
                "4": ("'", "4", "{"), "5": ("(", "5", "["), "6": ("-", "6", "|"), "7": ("è", "7", "`"),
                "8": ("_", "8", "\\"), "9": ("ç", "9", "^"), "0": ("à", "0", "@"), "minus": (")", "°", "]"),
                "equal": ("=", "+", "}"), "bracket_right": ("$", "£", "¤"), "apostrophe": ("ù", "%"),
                "backslash": ("*", "µ"), "less": ("<", ">"), "m": (",", "?"), "comma": (";", "."),
                "dot": (":", "/"), "slash": ("!", "§"), "e": ("", "", "€"),
            }
        )
    )  # fmt: skip
    for v, (circ, uml) in {"a": ("â", "ä"), "e": ("ê", "ë"), "i": ("î", "ï"), "o": ("ô", "ö"), "u": ("û", "ü")}.items():
        key = t[v][0][0]
        t[circ] = [("bracket_left",), (key,)]
        t[uml] = [("shift", "bracket_left"), (key,)]
    t.update(_common())
    return t


def _es() -> dict[str, list[Press]]:
    t = _letters()
    t.update(
        _rows(
            {
                "grave_accent": ("º", "ª", "\\"), "1": ("1", "!", "|"), "2": ("2", '"', "@"), "3": ("3", "·", "#"),
                "4": ("4", "$"), "5": ("5", "%"), "6": ("6", "&", "¬"), "7": ("7", "/"), "8": ("8", "("),
                "9": ("9", ")"), "0": ("0", "="), "minus": ("'", "?"), "equal": ("¡", "¿"),
                "bracket_left": ("", "", "["), "bracket_right": ("+", "*", "]"), "semicolon": ("ñ", "Ñ"),
                "apostrophe": ("", "", "{"), "backslash": ("ç", "Ç", "}"), "less": ("<", ">"),
                "comma": (",", ";"), "dot": (".", ":"), "slash": ("-", "_"), "e": ("", "", "€"),
            }
        )
    )  # fmt: skip
    t["`"] = [("bracket_left",), ("spc",)]
    t["^"] = [("shift", "bracket_left"), ("spc",)]
    t["´"] = [("apostrophe",), ("spc",)]
    t["¨"] = [("shift", "apostrophe"), ("spc",)]
    for v, (acute, grave) in {
        "a": ("á", "à"),
        "e": ("é", "è"),
        "i": ("í", "ì"),
        "o": ("ó", "ò"),
        "u": ("ú", "ù"),
    }.items():
        t[acute] = [("apostrophe",), (v,)]
        t[acute.upper()] = [("apostrophe",), ("shift", v)]
        t[grave] = [("bracket_left",), (v,)]
    t["ü"] = [("shift", "apostrophe"), ("u",)]
    t["Ü"] = [("shift", "apostrophe"), ("shift", "u")]
    t.update(_common())
    return t


# Keys whose character is a dead key on one guest system and not on the other: typed with a
# space after it only where it is dead, or the space would show up (Linux) or the next letter be
# swallowed (Windows)
_DEAD_ON = {
    "de": {"linux": {"~": [("alt_r", "bracket_right"), ("spc",)]}, "windows": {"~": [("alt_r", "bracket_right")]}},
    "fr": {
        "linux": {},
        "windows": {"~": [("alt_r", "2"), ("spc",)], "`": [("alt_r", "7"), ("spc",)]},
    },
    "es": {"linux": {"~": [("alt_r", "4")]}, "windows": {"~": [("alt_r", "4"), ("spc",)]}},
}
_TABLES = {"en-us": _en_us(), "de": _de(), "fr": _fr(), "es": _es()}


def table(layout: str, os_family: str = "linux") -> dict[str, list[Press]]:
    t = dict(_TABLES[layout])
    t.update(_DEAD_ON.get(layout, {}).get("windows" if os_family == "windows" else "linux", {}))
    return t


class NotTypable(ValueError):
    def __init__(self, chars: list[str], layout: str):
        shown = " ".join(repr(c) for c in chars[:10])
        super().__init__(f"These characters cannot be typed with the {layout} keyboard layout: {shown}")
        self.chars = chars
        self.layout = layout


def presses(text: str, layout: str, os_family: str = "linux") -> list[Press]:
    """The key presses that type text in that layout. NotTypable names what it cannot type."""
    if layout not in _TABLES:
        raise ValueError(f"Unknown keyboard layout {layout}: choose one of {', '.join(LAYOUTS)}.")
    t = table(layout, os_family)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    missing = sorted({c for c in text if c not in t})
    if missing:
        raise NotTypable(missing, layout)
    return [p for c in text for p in t[c]]


# How the keys reach the machine, from QEMU's source (ui/input.c, hw/input/ps2.c):
# - input-send-event applies all its events at once and in order, without queueing them, and refuses
#   the whole command (nothing applied) when the machine is not running. A press, its keys down and
#   then up in reverse, goes as one command, so it arrives whole or not at all. (send-key queues each
#   event behind a hold-time delay in a queue of 1024 entries, an event taking two and a delay one,
#   and drops what comes past it, key-ups too: that left Shift held.)
# - The guest's keyboard is QEMU's PS/2 one: it keeps 16 bytes for the guest to read
#   (PS2_QUEUE_SIZE) and drops what comes past them. A key event is one byte, an extended key's
#   (AltGr) two. A running system reads them on each interrupt, UEFI firmware every 20 ms.
# After each press the typing waits EVENT_MS per event, send-key's own default pace in QEMU
# (kbd_default_delay_ms): a press is at most six bytes, so a guest that stops reading for about
# 100 ms loses nothing. A slow answer from QEMU means a busy host, whose guest may read late too:
# the typing then waits BUSY_PAUSE_S more.
EVENT_MS = 10
SLOW_ANSWER_S = 0.05
BUSY_PAUSE_S = 0.15
MODIFIERS = ("shift", "shift_r", "ctrl", "ctrl_r", "alt", "alt_r", "meta_l", "meta_r")


def _key(k: str, down: bool) -> dict[str, Any]:
    return {"type": "key", "data": {"down": down, "key": {"type": "qcode", "data": k}}}


def press_events(press: Press) -> dict[str, Any]:
    """One press as input-send-event's arguments: its keys down in order, then up in reverse."""
    return {"events": [_key(k, True) for k in press] + [_key(k, False) for k in reversed(press)]}


def _error(res: Any) -> str:
    err = res.get("error") if isinstance(res, dict) else None
    return str(err.get("desc") if isinstance(err, dict) else err) if err else ""


def release_modifiers(vm_id: str, qmp) -> None:
    """Every modifier let go (a key-up for a key that is up changes nothing in the guest)."""
    try:  # the engine answers {"error"} rather than raising; this never hides the typing's own error
        qmp(vm_id, "input-send-event", {"events": [_key(k, False) for k in MODIFIERS]}, 2.5)
    except (OSError, RuntimeError, ValueError):
        logger.debug("[VMs] the modifiers of %s were not let go", vm_id, exc_info=True)


class Typing:
    """A machine's typing under way: how many presses are sent of how many, and a stop asked for."""

    def __init__(self, total: int):
        self.total = total
        self.sent = 0
        self.stop = threading.Event()


class AlreadyTyping(Exception):
    pass


_UNDER_WAY: dict[str, Typing] = {}
_LOCK = threading.Lock()


def progress(vm_id: str) -> dict[str, Any]:
    run = _UNDER_WAY.get(vm_id)
    return {"typing": run is not None, "sent": run.sent if run else 0, "total": run.total if run else 0}


def stop(vm_id: str) -> bool:
    """Asks the typing under way to stop after the press it is sending; False when none is."""
    run = _UNDER_WAY.get(vm_id)
    if run:
        run.stop.set()
    return run is not None


def type_text(vm_id: str, text: str, layout: str, os_family: str, qmp) -> int:
    """Sends the presses one by one, paced for the guest; the number sent (fewer when stopped).
    AlreadyTyping when the machine is being typed into; RuntimeError when QEMU refuses a press.
    The modifiers are let go at the end, whatever happened."""
    keys = presses(text, layout, os_family)
    run = Typing(len(keys))
    with _LOCK:
        if vm_id in _UNDER_WAY:
            raise AlreadyTyping(vm_id)
        _UNDER_WAY[vm_id] = run
    try:
        for press in keys:
            if run.stop.is_set():
                break
            began = time.monotonic()
            said = _error(qmp(vm_id, "input-send-event", press_events(press), 2.5))
            if said:
                raise RuntimeError(said)
            run.sent += 1
            busy = time.monotonic() - began > SLOW_ANSWER_S
            time.sleep(2 * len(press) * EVENT_MS / 1000 + (BUSY_PAUSE_S if busy else 0))
    finally:
        release_modifiers(vm_id, qmp)
        with _LOCK:
            _UNDER_WAY.pop(vm_id, None)
    return run.sent
