"""The pages a phone shows, made from the same descriptions as the machine's screen (pages.py): plain HTML,
no script, nothing from elsewhere. Text from the machine is written as text, never as HTML."""

from __future__ import annotations

from html import escape
from typing import Any

from backend.os_installer.picture import ICONS, points

CSS = """@font-face{font-family:K;src:url(/font.ttf);font-weight:200 800}
@font-face{font-family:M;src:url(/mono.ttf);font-weight:200 800}
*{box-sizing:border-box}html{background:#0d2e2b;color:#e6efef;font:17px/1.45 K,sans-serif;-webkit-text-size-adjust:100%}
body{margin:0 auto;max-width:480px;min-height:100vh;min-height:100dvh;padding:26px 20px 24px;display:flex;flex-direction:column}
form{display:contents}h1,p{margin:0}h1{font-size:29px;line-height:1.15;font-weight:800;letter-spacing:-.2px}
.sub{color:#a9c7c2;margin-top:8px}.sp{flex:1;min-height:22px}.logo{width:130px;display:block}.box{display:block;margin:34px auto 26px}
.steps{display:flex;gap:8px;margin-bottom:26px}.steps i{height:6px;width:54px;border-radius:3px;background:#1d524c}.steps .on{background:#33cdb8}.steps .now{background:#f6b44c}
.stack{display:flex;flex-direction:column;gap:11px;margin-top:20px}
.opt{display:flex;align-items:center;gap:12px;background:#123b37;border:2px solid #1f5650;border-radius:16px;padding:13px 14px;cursor:pointer}
.opt:has(input:checked){border-color:#33cdb8;background:#14463f}.opt.dim{background:none;border-style:dashed;border-color:#28605a;cursor:default}
.opt b,.t b{font-size:18px;display:block;line-height:1.25}.t{flex:1;min-width:0;overflow-wrap:anywhere}.s{font-size:16px;color:#a9c7c2;overflow-wrap:anywhere}.m{font-family:M,monospace;color:#e6efef}
input[type=radio]{appearance:none;-webkit-appearance:none;width:24px;height:24px;border-radius:12px;border:2px solid #7fb3ab;margin:0;flex-shrink:0}
input[type=radio]:checked{border-color:#33cdb8;background:radial-gradient(#33cdb8 6px,transparent 6.5px)}
.tag{display:table;margin-top:8px;font-size:15px;font-weight:700;border-radius:9px;padding:4px 11px;background:#1d524c;white-space:nowrap}.g{background:#33cdb8;color:#04201c}.a{background:#f6b44c;color:#2b1b02}
.card{background:#123b37;border:1px solid #1f5650;border-radius:18px;padding:16px;margin-top:14px}.card.warn{border:2px solid #f6b44c}
.row{display:flex;gap:12px;align-items:center}.row+.row{border-top:1px solid #1f5650;margin-top:12px;padding-top:12px}
.sw{appearance:none;-webkit-appearance:none;width:52px;height:30px;border-radius:15px;background:radial-gradient(circle at 15px,#dcebe8 11px,transparent 11.5px),#3b625d;margin:0;flex-shrink:0;cursor:pointer}
.sw:checked{background:radial-gradient(circle at 37px,#04201c 11px,transparent 11.5px),#33cdb8}
.more{display:none}form:has(.sw:checked) .more{display:block}@supports not selector(:has(a)){.more{display:block}}
label.f{display:block;font-size:16px;font-weight:700;margin-top:18px}
.inp{display:block;width:100%;height:54px;border-radius:13px;border:2px solid #4c7f79;background:#0a2522;color:#e6efef;padding:0 16px;font:19px K,sans-serif;margin-top:7px}
.inp:focus{border-color:#f6b44c;outline:none}.code{font:600 30px M,monospace;letter-spacing:.42em;text-align:center;text-transform:uppercase;height:64px;padding:0 0 0 .42em}
.hint{font-size:16px;color:#a9c7c2;margin-top:7px}.bad{color:#f6b44c}.d{font-size:21px;font-weight:800}
.btn{display:flex;align-items:center;justify-content:center;width:100%;min-height:52px;padding:8px 20px;border-radius:14px;border:2px solid transparent;background:none;color:#a9c7c2;font:700 18px K,sans-serif;text-decoration:none;cursor:pointer;margin-top:6px}
.pri{background:#33cdb8;color:#04201c}.dng{background:#f6b44c;color:#2b1b02}
.btn:focus-visible,input:focus-visible,.opt:focus-within{outline:3px solid #f6b44c;outline-offset:3px}
.n{margin-top:10px}.ok{color:#7ee6d5}.opt svg{flex-shrink:0}
.bar{height:16px;border-radius:8px;background:#0a2522;margin-top:22px;overflow:hidden}.bar i{display:block;height:100%;background:#33cdb8;border-radius:8px}
"""
CSS += "".join(f".w{i}{{width:{2 * i}%}}" for i in range(51))  # the bar: no style may stand in the page itself
EYES = {
    "idle": '<rect x="118" y="70" width="26" height="42" rx="13"/><rect x="196" y="70" width="26" height="42" rx="13"/>',
    "down": '<rect x="118" y="84" width="26" height="34" rx="13"/><rect x="196" y="84" width="26" height="34" rx="13"/>',
    "unsure": '<rect x="118" y="76" width="26" height="34" rx="13"/><rect x="196" y="86" width="26" height="14" rx="7"/>',
    "happy": '<path d="M114 98q17-30 34 0M192 98q17-30 34 0" fill="none" stroke="#4fd8c4" stroke-width="13" stroke-linecap="round"/>',
}


def e(text: object) -> str:
    return escape(str(text))


def icon(name: str, size: int, color: str) -> str:
    d = " ".join("M" + " ".join(f"{x:.1f} {y:.1f}" for x, y in points(line)) for line in ICONS[name])
    return (
        f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" stroke-width="2" '
        f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{d}"/></svg>'
    )


def machine(mood: str, bays: list[list[str]], share: float | None = None) -> str:
    n = max(1, len(bays))
    wide = (272 - 8 * (n - 1)) / n
    out = []
    for i, (words, kind) in enumerate(bays):
        x, own = 34 + i * (wide + 8), kind == "sys"
        ground, bar, dot, ink = (
            ("#f6b44c", "#b87a18", "#5b3a05", "#3a2503") if own else ("#0c4a45", "#176c63", "#4fd8c4", "#cfeae5")
        )
        out.append(
            f'<rect x="{x:.1f}" y="196" width="{wide:.1f}" height="92" rx="7" fill="{ground}"/><rect x="{x + 7:.1f}" y="204" '
            f'width="{max(1, wide - 14):.1f}" height="5" rx="2.5" fill="{bar}"/><circle cx="{x + wide / 2:.1f}" cy="276" r="3.4" fill="{dot}"/>'
            f'<text x="{x + wide / 2:.1f}" y="246" text-anchor="middle" font-size="{14 if n < 6 else 10}" font-weight="700" fill="{ink}">{e(words)}</text>'
        )
    if share is not None:
        out.append(
            f'<rect x="66" y="126" width="208" height="6" rx="3" fill="#1c3b38"/><rect x="66" y="126" width="{max(6, 208 * share):.0f}" height="6" rx="3" fill="#f6b44c"/>'
        )
    return (
        '<svg class="box" width="230" viewBox="0 0 340 318" aria-hidden="true"><ellipse cx="170" cy="306" rx="140" ry="9" fill="#061b19" opacity=".55"/>'
        '<path d="M46 8H294A40 40 0 0 1 334 48V166A8 8 0 0 1 326 174H14A8 8 0 0 1 6 166V48A40 40 0 0 1 46 8Z" fill="#33cdb8"/>'
        '<path d="M14 182H326A8 8 0 0 1 334 190V262A40 40 0 0 1 294 302H46A40 40 0 0 1 6 262V190A8 8 0 0 1 14 182Z" fill="#1fae9b"/>'
        f'<rect x="42" y="38" width="256" height="106" rx="26" fill="#0a1113"/><g fill="#4fd8c4">{EYES.get(mood, EYES["idle"])}</g>{"".join(out)}</svg>'
    )


def _steps(n: int) -> str:
    marks = "".join(f'<i class="{"on" if i < n else "now" if i == n else ""}"></i>' for i in (1, 2, 3, 4))
    return (
        f'<div class="steps" role="img" aria-label="{n}/4">{marks}</div>'
        if n
        else '<img class="logo" src="/logo.png" alt="Kiboto">'
    )


def _head(v: dict[str, Any]) -> str:
    sub = f'<p class="sub">{e(v["sub"])}</p>' if v.get("sub") else ""
    wrong = f'<p class="hint bad" role="alert">{e(v["wrong"])}</p>' if v.get("wrong") else ""
    return f"<h1>{e(v['head'])}</h1>{sub}{wrong}"


def _spans(spans: list[list[Any]]) -> str:
    return "".join(f'<span class="m">{e(t)}</span>' if mono else e(t) for t, mono in spans)


def _langs(b: dict[str, Any]) -> str:
    rows = "".join(
        f'<label class="opt"><input type="radio" name="language" value="{e(c)}"{" checked" if on else ""}><b lang="{e(c)}">{e(n)}</b></label>'
        for c, n, on in b["items"]
    )
    return f'<div class="stack" role="radiogroup">{rows}</div>'


def _keyboard(b: dict[str, Any]) -> str:
    rows = "".join(f'<option value="{e(c)}"{" selected" if c == b["at"] else ""}>{e(n)}</option>' for c, n in b["all"])
    return f'<label class="f">{e(b["label"])}<select class="inp" name="keyboard">{rows}</select></label>'


def _disks(b: dict[str, Any]) -> str:
    out = []
    for r in b["rows"]:
        tag = f'<span class="tag {e(r["tag"][1])}">{e(r["tag"][0])}</span>' if r["id"] else ""
        words = f'<span class="t"><b>{e(r["name"])}</b><span class="s">{_spans(r["under"])}</span>{tag}</span>'
        if r["id"]:
            on = " checked" if r["kind"] == "sel" else ""
            out.append(f'<label class="opt"><input type="radio" name="disk" value="{e(r["id"])}"{on}>{words}</label>')
        else:
            out.append(f'<div class="opt dim">{icon("lock", 22, "#7fb3ab")}{words}</div>')
    say = f'<p class="hint">{e(b["say"])}</p>' if b.get("say") else ""
    return f'<div class="stack">{"".join(out)}</div>{say}'


def _switch(b: dict[str, Any], inner: str = "") -> str:
    on = " checked" if b["on"] else ""
    return (
        f'<div class="card"><label class="row"><span class="t"><b>{e(b["name"])}</b><span class="s">{e(b["under"])}</span></span>'
        f'<input class="sw" type="checkbox" role="switch" name="encrypt" value="1"{on}></label><div class="more">{inner}</div></div>'
    )


def _fields(b: dict[str, Any]) -> str:
    out = []
    for f in b["items"]:
        kind = (
            'type="password" autocomplete="new-password"'
            if f["secret"]
            else f'type="text" value="{e(f["value"])}" autocomplete="off"'
        )
        words, how = f["under"]
        under = f'<p class="hint {"bad" if how == "warn" else ""}">{e(words)}</p>' if words else ""
        out.append(
            f'<label class="f">{e(f["label"])}<input class="inp" {kind} name="{e(f["id"])}" maxlength="128" autocapitalize="none" spellcheck="false"></label>{under}'
        )
    return "".join(out)


def _note(b: dict[str, Any]) -> str:
    return f'<div class="card"><b>{e(b["name"])}</b><p class="s">{e(b["under"])}</p></div>'


def _both(b: dict[str, Any]) -> str:
    gone, kept = b["gone"], b["kept"]
    rows = "".join(f'<p class="n"><b>{e(n)}</b><br><span class="s">{e(u)}</span></p>' for n, u in kept["rows"])
    return (
        f'<div class="card warn"><div class="d bad">{e(gone["head"])}</div><p class="n"><b>{e(gone["name"])}</b></p>'
        f'<p class="s">{_spans(gone["under"])}</p><p class="s">{e(gone["say"])}</p></div>'
        f'<div class="card"><div class="d ok">{e(kept["head"])}</div>{rows}</div>'
    )


def _summary(b: dict[str, Any]) -> str:
    rows = "".join(
        f'<div class="row"><span class="t"><span class="s">{e(n)}</span><br>{e(v)}</span></div>'
        for _w, n, v in b["rows"]
    )
    return f'<div class="card">{rows}</div>'


def _blocks(v: dict[str, Any]) -> str:
    out, blocks = [], list(v["blocks"])
    while blocks:
        b = blocks.pop(0)
        kind = b["is"]
        if kind == "switch":  # the passphrase's fields belong to the switch
            out.append(_switch(b, _fields(blocks.pop(0)) if blocks and blocks[0]["is"] == "fields" else ""))
        elif kind == "say":
            out.append(f'<p class="hint">{e(b["words"])}</p>')
        elif kind in _BLOCKS:
            out.append(_BLOCKS[kind](b))
    return "".join(out)


_BLOCKS = {
    "langs": _langs,
    "keyboard": _keyboard,
    "disks": _disks,
    "fields": _fields,
    "note": _note,
    "both": _both,
    "summary": _summary,
}


def _code(v: dict[str, Any]) -> str:
    field = (
        f'<label class="f">{e(v["label"])}<input class="inp code" name="code" maxlength="6" autocomplete="off" autocapitalize="characters" '
        'spellcheck="false" autofocus required></label>'
    )
    return f'<img class="logo" src="/logo.png" alt="Kiboto">{machine("idle", v["bays"])}{_head(v)}{field}'


def _work(v: dict[str, Any]) -> str:
    bar = f'<div class="bar" role="progressbar" aria-valuenow="{v["pct"] * 100:.0f}"><i class="w{round(v["pct"] * 50)}"></i></div>'
    return f'<img class="logo" src="/logo.png" alt="Kiboto">{machine("down", v["bays"], v["pct"])}{_head(v)}{bar}<p class="s n">{e(v["now"])}</p>'


def _word(v: dict[str, Any]) -> str:
    return f'<img class="logo" src="/logo.png" alt="Kiboto">{machine(v["mood"], v["bays"])}{_head(v)}'


def html(v: dict[str, Any]) -> str:
    """A whole page. v: what the machine's program lets the phone show (phone_side.view)."""
    kind = v["is"]
    inner = {"code": _code, "work": _work, "word": _word}.get(
        kind, lambda v: f"{_steps(v['step'])}{_head(v)}{_blocks(v)}"
    )(v)
    foot = ""
    if v.get("card"):
        foot += f'<div class="card"><b>{e(v["card"][0])}</b><p class="s">{e(v["card"][1])}</p></div>'
    if v.get("link"):
        foot += f'<a class="btn pri" href="{e(v["link"][1])}">{e(v["link"][0])}</a>'
    if v.get("next"):
        words, look = v["next"]
        foot += f'<button class="btn {e(look)}" name="do" value="{e(v["do"])}">{e(words)}</button>'
    if v.get("back"):
        foot += f'<button class="btn" name="do" value="back" formnovalidate>{e(v["back"])}</button>'
    if v.get("sum"):
        foot += f'<input type="hidden" name="sum" value="{e(v["sum"])}">'
    # a page that asks nothing looks again by itself
    again = f'<meta http-equiv="refresh" content="{int(v["again"])};url=/">' if v.get("again") else ""
    return (
        f'<!doctype html><html lang="{e(v["lang"])}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"{again}<title>Kiboto</title><style>{CSS}</style></head><body>"
        f'<form method="post" action="/" autocomplete="off">{inner}<div class="sp"></div>{foot}</form></body></html>'
    )
