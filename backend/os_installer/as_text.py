"""The same pages as text, for a machine whose screen can't show the picture."""

from __future__ import annotations

import textwrap
import unicodedata
from typing import Any

_SIGNS = {
    "“": '"',
    "”": '"',
    "„": '"',
    "’": "'",
    "…": "...",
    "×": "x",
    "·": "-",
    "–": "-",
    "\u00a0": " ",
    "\u202f": " ",
}


def plain(text: str) -> str:
    """Only signs the kernel's own console font has: no other font is loaded then."""
    out = []
    for ch in text:
        ch = _SIGNS.get(ch, ch)
        try:
            ch.encode("cp437")
        except UnicodeEncodeError:
            base = unicodedata.normalize("NFKD", ch)[0]
            ch = base if base.isascii() else "?"
        out.append(ch)
    return "".join(out)


def _spans(spans: list[list[Any]]) -> str:
    return "".join(part for part, _mono in spans)


def _rows(b: dict[str, Any], p: dict[str, Any]) -> list[tuple[str, str]]:
    """(which place it is, or "", and the line)."""
    kind = b["is"]
    if kind == "langs":
        return [(f"lang:{c}", f"({'x' if on else ' '}) {n}") for c, n, on in b["items"]]
    if kind == "keyboard":
        return [("keyboard", f"{b['label']}: < {b['name']} >"), ("try", f"{b['try']}: {b['tried']}_")]
    if kind == "phone":
        return [
            ("", b["head"]),
            ("", b["text"]),
            *([("", b["note"])] if b["note"] else []),
        ]
    if kind == "disks":
        out = []
        for r in b["rows"]:
            mark = "(x)" if r["kind"] == "sel" else "( )" if r["id"] else " - "
            out.append(
                (f"disk:{r['id']}" if r["id"] else "", f"{mark} {r['name']}: {_spans(r['under'])} [{r['tag'][0]}]")
            )
        return [*out, *[("", more) for more in (b["more"], b["say"]) if more]]
    if kind == "switch":
        return [(b["id"], f"[{'x' if b['on'] else ' '}] {b['name']}. {b['under']}")]
    if kind == "fields":
        return [
            (
                f["id"],
                f"{f['label']}: {f['value'] if f['shown'] or not f['secret'] else '*' * len(f['value'])}_  ({f['under'][0]})",
            )
            for f in b["items"]
        ]
    if kind == "note":
        return [("", f"{b['name']}: {b['under']}")]
    if kind == "both":
        gone, kept = b["gone"], b["kept"]
        out = [
            ("", f"*** {gone['head']}: {gone['name']}, {_spans(gone['under'])}. {gone['say']} ***"),
            ("", f"{kept['head']}:"),
        ]
        return [*out, *[("", f"   {n + ': ' if n else ''}{u}") for n, u in kept["rows"]]]
    if kind == "gone":
        return [("", f"*** {b['head']}: {b['name']}, {_spans(b['under'])}. {b['say']} ***")]
    if kind == "summary":
        return [(f"change:{which}", f"{n}: {v}  [{b['change']}]") for which, n, v in b["rows"]]
    if kind == "bar":
        full = round(50 * b["share"])
        return [("", f"[{'#' * full}{'.' * (50 - full)}]")]
    if kind == "steps":
        return [
            ("", f"{ {'done': '  ok ', 'now': '  -> ', 'here': '  -> '}.get(how, '     ') }{words}")
            for how, words in b["rows"]
        ]
    if kind == "open":
        return [("", b["lead"]), ("", f"   {b['name']}   {b['or']}"), ("", b["then"])]
    if kind == "warned":
        which = ", ".join(x for x in (b["name"], _spans(b["under"])) if x)
        return [("", " ".join(x for x in (f"{b['head']}: {which}." if which else b["head"], b["say"]) if x))]
    return [("", b["words"])]


def text(p: dict[str, Any], width: int = 80, most: int = 25) -> list[str]:
    """The page as lines. The place the next key is for has ">" before it."""
    places: list[list[tuple[str, str]]] = [_rows(b, p) for b in p["blocks"]]
    foot = [("back", p["back"])] if p["back"] else []
    foot += [(p["other"][0], p["other"][1])] if p.get("other") else []
    foot += [("next" if p["next"][1] != "no" else "", p["next"][0])] if p["next"] else []
    out = [f"Kiboto   {p['head']}", ""]
    out += [*textwrap.wrap(p["sub"], width - 1), ""] if p["sub"] else []
    for group in [*places, foot]:
        for place, line in group:
            before = "> " if place and place == p["focus"] else "  "
            out += textwrap.wrap(line, width - 1, initial_indent=before, subsequent_indent="      ") or [before]
        out.append("")
    lines = [plain(line) for line in out]
    keys = plain(p["keys"])
    while len(lines) >= most and "" in lines[1:]:  # a low screen: the empty lines go first
        del lines[len(lines) - 1 - lines[::-1].index("")]
    if len(lines) >= most:  # and then what is far from the marked line: that one and the keys always show
        room = most - 2
        at = next((i for i, line in enumerate(lines) if line.startswith("> ")), 1)
        first = max(1, min(at - room // 2, len(lines) - room))
        lines = [lines[0], *lines[first : first + room]]
    return [*lines, keys]
