"""The feature matrix: what Kiboto Companion and Kiboto OS can each do.

docs/feature-matrix.json is the one source. This writes the two things people read from it:

    python scripts/feature_matrix.py write    docs/FEATURES.md (GitHub), docs/features.html (the website)
                                              and backend/edition_features.json (the app's cards)
    python scripts/feature_matrix.py check    exits 1 when either is behind the source

A test runs `check`, so a change to the source without `write` fails the build.
"""

from __future__ import annotations

import html
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(ROOT, "docs", "feature-matrix.json")
MARKDOWN = os.path.join(ROOT, "docs", "FEATURES.md")
GUIDE = "https://github.com/fr0styx/kiboto/blob/main/docs/CHOOSE_AND_MOVE.md"
CHOOSE = (
    "Keep your NAS system: Companion beside it. A Linux machine with Docker and no NAS system: Companion"
    " on plain Linux. A machine you give to Kiboto entirely, with a system disk of its own: Kiboto OS."
    " Companion can move to Kiboto OS later, with its pools and a settings backup."
)
PAGE = os.path.join(ROOT, "docs", "features.html")
APP = os.path.join(ROOT, "backend", "edition_features.json")
ID = re.compile(r"^[a-z][a-z0-9_]{1,31}$")


def load(path: str | None = None) -> dict:
    with open(path or SOURCE, encoding="utf-8") as f:
        return json.load(f)


def problems(matrix: dict) -> list[str]:
    """What is wrong with the source: a missing column, an unknown state, a name used twice."""
    out, seen, ids = [], set(), set()
    cols = [c["id"] for c in matrix.get("columns", [])]
    states = matrix.get("states", {})
    if len(cols) != 3:
        out.append("there must be three columns")
    for group in matrix.get("groups", []):
        free_text = group["name"] == "Where it runs"  # this group says things in words, not states
        for feature in group.get("features", []):
            name = feature.get("name", "")
            if not name or name in seen:
                out.append(f"{name or 'a feature'}: no name, or the name is used twice")
            seen.add(name)
            fid = feature.get("id")
            if fid is not None and (not isinstance(fid, str) or not ID.match(fid) or fid in ids):
                out.append(f"{name}: the id {fid!r} is not a short lower-case name, or is used twice")
            ids.add(fid)
            for col in cols:
                value = feature.get(col)
                if not value:
                    out.append(f"{name}: nothing for {col}")
                elif not free_text and value not in states:
                    out.append(f"{name}: {value!r} for {col} is not one of {', '.join(states)}")
    return out


def _word(matrix: dict, value: str) -> str:
    return matrix["states"].get(value, value)


def markdown(matrix: dict) -> str:
    cols = matrix["columns"]
    lines = [
        "# What Kiboto can do, by edition",
        "",
        "<!-- Written by scripts/feature_matrix.py from docs/feature-matrix.json. Change the source, then run",
        "     `python scripts/feature_matrix.py write`. -->",
        "",
        "Kiboto runs in three ways. This page says what each can do today.",
        "",
    ]
    lines += [f"- **{c['name']}.** {c['about']}" for c in cols]
    lines += ["", f"{CHOOSE} [How to choose, and how to move](CHOOSE_AND_MOVE.md).", ""]
    lines += ["What the words mean:", ""]
    meaning = MEANING
    lines += [f"- **{word}**: {meaning[key]}" for key, word in matrix["states"].items()]
    for group in matrix["groups"]:
        lines += ["", f"## {group['name']}", ""]
        lines.append("| | " + " | ".join(c["short"] for c in cols) + " |")
        lines.append("| --- | " + " | ".join("---" for _ in cols) + " |")
        for feature in group["features"]:
            name = feature["name"]
            if feature.get("note"):
                name += f"<br><sub>{feature['note']}</sub>"
            lines.append(f"| {name} | " + " | ".join(_word(matrix, feature[c["id"]]) for c in cols) + " |")
    lines += [
        "",
        "Something here does not match what you see? Please open an issue: the page is kept in step with every",
        "change, and a wrong line is a bug.",
        "",
    ]
    return "\n".join(lines)


MEANING = {
    "yes": "Kiboto does it.",
    "partly": "Kiboto does part of it; the note says which part.",
    "view": "Kiboto shows it; the NAS system changes it.",
    "host": "The NAS system or the Linux beside Kiboto does it, in its own settings.",
    "soon": "Not there yet on this edition; it is being built.",
    "check": "Built, and still being checked on this edition.",
    "no": "Not offered here.",
}


LOGO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 4 236 56" aria-hidden="true"><g transform="translate(-6 0)"><path d="M19 6H45A13 13 0 0 1 58 19V37.5A2.5 2.5 0 0 1 55.5 40H8.5A2.5 2.5 0 0 1 6 37.5V19A13 13 0 0 1 19 6ZM8.5 42.5H55.5A2.5 2.5 0 0 1 58 45.0V45.0A13 13 0 0 1 45 58.0H19A13 13 0 0 1 6 45.0V45.0A2.5 2.5 0 0 1 8.5 42.5Z" style="fill:var(--mk-body)"/><path d="M19.0 13H45.0A6.5 6.5 0 0 1 51.5 19.5V27.0A6.5 6.5 0 0 1 45.0 33.5H19.0A6.5 6.5 0 0 1 12.5 27.0V19.5A6.5 6.5 0 0 1 19.0 13Z" style="fill:var(--mk-disp)"/><path d="M24.75 17.75H24.75A3.25 3.25 0 0 1 28.0 21.0V25.5A3.25 3.25 0 0 1 24.75 28.75H24.75A3.25 3.25 0 0 1 21.5 25.5V21.0A3.25 3.25 0 0 1 24.75 17.75Z" style="fill:var(--mk-eye)"/><path d="M39.25 17.75H39.25A3.25 3.25 0 0 1 42.5 21.0V25.5A3.25 3.25 0 0 1 39.25 28.75H39.25A3.25 3.25 0 0 1 36 25.5V21.0A3.25 3.25 0 0 1 39.25 17.75Z" style="fill:var(--mk-eye)"/><path d="M46.05 50.25A3.2 3.2 0 1 0 52.45 50.25A3.2 3.2 0 1 0 46.05 50.25Z" style="fill:var(--mk-led)"/></g><g transform="translate(70 16.5)"><g fill="none" style="stroke:var(--mk-ink)" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round"><path d="M3 2V38M3 29.5L17.5 15M9.2 23.3L19 38M29.5 16V38M40 2V38M114.5 6.5V31Q114.5 38 121.5 38H123.5M108 16H123.5"/><circle cx="52" cy="26.25" r="12.25"/><circle cx="87.5" cy="26.25" r="12.25"/><circle cx="147" cy="26.25" r="12.25"/></g><circle cx="29.5" cy="5.2" r="4.1" style="fill:var(--mk-dot)"/></g></svg>"""

# The page is a page of kiboto.net: the site's own header, footer, type and colours come from its
# /site.css (kept with the site, beside index.html); only the table's own look is here.
STYLE = """
:root{--st-view:#3b5bb5;--st-soon:#a2420f;--st-check:#6b4bb0}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--st-view:#8fb0ff;--st-soon:#ff9d6c;--st-check:#c3a6ff}}
:root[data-theme="dark"]{--st-view:#8fb0ff;--st-soon:#ff9d6c;--st-check:#c3a6ff}
.top nav a[aria-current="page"]{color:var(--primary-text)}
.fm-hero .in{display:block;padding-block:44px 40px}
.fm-hero h1{font-size:clamp(32px,4.2vw,48px);line-height:1.08}
.fm-hero .lede{max-width:44em;margin-top:12px}
.fm-jump{display:flex;flex-wrap:wrap;gap:8px;margin-top:22px}
.fm-jump a{font-family:var(--font-mono);font-size:12.5px;color:var(--hero-text);text-decoration:none;padding:6px 12px;border-radius:999px;border:1px solid var(--hero-line);background:rgba(255,255,255,.04);transition:background .15s,border-color .15s}
.fm-jump a:hover{background:rgba(255,255,255,.12);border-color:var(--hero-muted);color:var(--hero-text)}
.fm-intro{padding-block:40px 36px}
.eds{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}
.ed{background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:18px 20px}
.ed h3{font-size:17px;line-height:1.25}
.ed p{font-size:14.5px;color:var(--muted);margin-top:6px;line-height:1.5}
.choose{margin-top:22px;max-width:52em;font-size:15.5px;color:var(--muted)}
.key{display:grid;grid-template-columns:repeat(auto-fill,minmax(235px,1fr));gap:12px 24px;margin:22px 0 0;padding:18px 20px;list-style:none;background:var(--surface);border:1px solid var(--line);border-radius:14px}
.key li{display:flex;flex-direction:column;gap:2px;font-size:14px;color:var(--muted)}
.st{font-family:var(--font-mono);font-size:13px;display:inline-flex;gap:7px;align-items:center;white-space:nowrap}
.st::before{content:"";width:7px;height:7px;border-radius:50%;background:currentColor;flex:none}
.s-yes{color:var(--primary-text)}.s-partly{color:var(--accent-text)}.s-view{color:var(--st-view)}
.s-host,.s-no{color:var(--muted)}.s-soon{color:var(--st-soon)}.s-check{color:var(--st-check)}
.group{padding-block:34px;scroll-margin-top:72px}
.group.alt{background:var(--raised);border-top:1px solid var(--line);border-bottom:1px solid var(--line)}
.group h2{font-size:clamp(22px,2.4vw,28px)}
.fm-card{margin-top:16px;background:var(--surface);border:1px solid var(--line);border-radius:14px;padding:6px 20px 8px;overflow:hidden}
.fm{width:100%;border-collapse:collapse;font-size:15.5px;font-variant-numeric:tabular-nums}
.fm th,.fm td{text-align:left;vertical-align:top;padding:11px 12px 11px 0;border-top:1px solid var(--line)}
.fm thead th{font-family:var(--font-mono);font-weight:700;font-size:12.5px;color:var(--muted);border-top:0;padding-block:12px}
.fm tbody tr:hover{background:color-mix(in srgb,var(--primary-soft) 35%,transparent)}
.fm tbody th{font-weight:700;width:42%}
.fm tbody th small{display:block;font-weight:400;font-size:14px;color:var(--muted);margin-top:6px;max-width:36em;line-height:1.48}
.fm summary{cursor:pointer;list-style:none;display:inline}
.fm summary::-webkit-details-marker{display:none}
.fm summary::after{content:"";display:inline-block;width:6px;height:6px;margin:0 0 3px 10px;border:solid var(--muted);border-width:0 2px 2px 0;transform:rotate(45deg);transition:transform .15s}
.fm details[open] summary::after{transform:rotate(-135deg);margin-bottom:0}
.fm summary:hover{color:var(--primary-text)}
.fm summary:focus-visible{outline:2px solid var(--primary);outline-offset:3px;border-radius:3px}
.hint{margin-top:16px;color:var(--muted);font-size:14.5px}
@media (prefers-reduced-motion:reduce){.fm summary::after{transition:none}}
@media (max-width:860px){.eds{grid-template-columns:1fr}}
@media (max-width:760px){
.fm-card{padding:4px 16px}
.fm thead{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.fm,.fm tbody,.fm tr,.fm th,.fm td{display:block;width:auto}
.fm tr{border-top:1px solid var(--line);padding:11px 0}
.fm tbody tr:first-child{border-top:0}
.fm th,.fm td{border:0;padding:3px 0}
.fm td{display:flex;justify-content:space-between;align-items:baseline;gap:16px}
.fm td::before{content:attr(data-col);color:var(--muted);font-size:14px;flex:1}
.fm tbody th{width:auto}
.fm td .st{white-space:normal;text-align:right}
}
"""


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "group"


def _header(e) -> list[str]:
    return [
        '<header class="top">',
        '  <div class="in">',
        f'    <a class="logo" href="/" aria-label="Kiboto home">{LOGO}</a>',
        '    <nav aria-label="Main">',
        '      <a href="/#tour">Tour</a>',
        '      <a href="/#highlights">Highlights</a>',
        '      <a href="/features/" aria-current="page">Features</a>',
        '      <a href="https://github.com/fr0styx/kiboto">GitHub</a>',
        '      <button type="button" id="theme-toggle" class="theme-btn" title="Toggle light or dark theme">',
        '        <span class="theme-dark-opt"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg><span class="sr-only">Switch to dark theme</span></span>',
        '        <span class="theme-light-opt"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/></svg><span class="sr-only">Switch to light theme</span></span>',
        "      </button>",
        '      <a href="/#install" class="keep nav-cta">Get Kiboto</a>',
        "    </nav>",
        "  </div>",
        "</header>",
    ]


def _footer() -> list[str]:
    return [
        "<footer>",
        '  <div class="in">',
        f'    <a class="logo" href="/" aria-label="Kiboto home">{LOGO}</a>',
        "    <p>kiboto.net · MIT license</p>",
        '    <nav aria-label="Footer">',
        '      <a href="https://github.com/fr0styx/kiboto">GitHub</a>',
        '      <a href="/features/" aria-current="page">Editions &amp; Features</a>',
        '      <a href="https://github.com/fr0styx/kiboto/releases">Releases</a>',
        '      <a href="https://github.com/fr0styx/kiboto/discussions">Community</a>',
        '      <a href="https://progress.kiboto.net/">Progress</a>',
        '      <a href="https://github.com/fr0styx/kiboto/blob/main/docs/PRIVACY.md">Privacy</a>',
        "    </nav>",
        "  </div>",
        "</footer>",
    ]


def page(matrix: dict) -> str:
    cols = matrix["columns"]
    e = html.escape
    out = [
        "<!doctype html>",
        '<html lang="en">',
        "<head>",
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">',
        '<meta name="color-scheme" content="light dark">',
        '<script src="/theme.js?v=20261216b"></script>',
        "<!-- Written by scripts/feature_matrix.py from docs/feature-matrix.json. Do not edit by hand. -->",
        '<link rel="icon" href="/favicon.ico" sizes="48x48">',
        '<link rel="icon" href="/icons/favicon.svg" type="image/svg+xml">',
        '<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">',
        '<meta name="theme-color" content="#f3f6f6" media="(prefers-color-scheme: light)">',
        '<meta name="theme-color" content="#0a1113" media="(prefers-color-scheme: dark)">',
        "<title>Kiboto: what each edition can do</title>",
        '<meta name="description" content="Kiboto Companion and Kiboto OS compared, feature by feature.">',
        '<link rel="canonical" href="https://kiboto.net/features/">',
        '<link rel="stylesheet" href="/site.css?v=20261216b">',
        '<link rel="stylesheet" href="/fonts/fonts.css">',
        f"<style>{STYLE}</style>",
        "<noscript><style>#theme-toggle{display:none!important}</style></noscript>",
        "</head>",
        "<body>",
        '<a class="skip" href="#editions-list">Skip to the list</a>',
        *_header(e),
        '<main id="top" tabindex="-1">',
        '<section class="hero fm-hero">',
        '  <div class="in">',
        "    <h1>What each edition can do</h1>",
        '    <p class="lede">Kiboto runs in three ways. This page says what each can do today, and what is still on its way.</p>',
        '    <nav class="fm-jump" aria-label="Feature groups">',
    ]
    for group in matrix["groups"]:
        out.append(f'      <a href="#g-{_slug(group["name"])}">{e(group["name"])}</a>')
    out += [
        "    </nav>",
        "  </div>",
        "</section>",
        '<section class="band fm-intro" id="editions-list">',
        '  <div class="in">',
        '    <div class="eds">',
    ]
    for c in cols:
        out += [
            '      <div class="ed">',
            f"        <h3>{e(c['name'])}</h3>",
            f"        <p>{e(c['about'])}</p>",
            "      </div>",
        ]
    out += [
        "    </div>",
        f'    <p class="choose">{e(CHOOSE)} <a href="{GUIDE}">How to choose, and how to move</a>.</p>',
        '    <ul class="key" aria-label="What the words mean">',
    ]
    out += [
        f'      <li><span class="st s-{key}">{e(word)}</span> {e(MEANING[key])}</li>'
        for key, word in matrix["states"].items()
    ]
    out += [
        "    </ul>",
        '    <p class="hint">Each line shows a feature and what each edition can do. Click or tap a name to read the details.</p>',
        "  </div>",
        "</section>",
    ]
    for n, group in enumerate(matrix["groups"]):
        out += [
            f'<section class="group{" alt" if n % 2 == 0 else ""}" id="g-{_slug(group["name"])}">',
            '  <div class="in">',
            f"    <h2>{e(group['name'])}</h2>",
            '    <div class="fm-card">',
            '    <table class="fm">',
            '      <thead><tr><th scope="col">Feature</th>'
            + "".join(f'<th scope="col">{e(c["short"])}</th>' for c in cols)
            + "</tr></thead>",
            "      <tbody>",
        ]
        for feature in group["features"]:
            cells = ""
            for c in cols:
                value = feature[c["id"]]
                label = f' data-col="{e(c["short"])}"'
                if value in matrix["states"]:
                    cells += f'<td{label}><span class="st s-{value}">{e(matrix["states"][value])}</span></td>'
                else:
                    cells += f"<td{label}>{e(value)}</td>"
            name = e(feature["name"])
            if feature.get("note"):
                name = f"<details><summary>{name}</summary><small>{e(feature['note'])}</small></details>"
            out.append(f'        <tr><th scope="row">{name}</th>{cells}</tr>')
        out += ["      </tbody>", "    </table>", "    </div>", "  </div>", "</section>"]
    out += [
        '<section class="band">',
        '  <div class="in">',
        '    <p class="choose">This page is written from the same file as the list on GitHub, and kept in step with every change. Kiboto OS is in beta. Something here does not match what you see? <a href="https://github.com/fr0styx/kiboto/issues">Open an issue</a>: a wrong line is a bug.</p>',
        "  </div>",
        "</section>",
        "</main>",
        *_footer(),
        '<script src="/site.js?v=20261216b" defer></script>',
        "</body>",
        "</html>",
        "",
    ]
    return "\n".join(out)


def app(matrix: dict) -> str:
    """What the app reads: each feature with an id, and its state on each of the three columns."""
    cols = [c["id"] for c in matrix["columns"]]
    table = {f["id"]: {c: f[c] for c in cols} for g in matrix["groups"] for f in g["features"] if f.get("id")}
    about = "Written by scripts/feature_matrix.py from docs/feature-matrix.json. Do not edit by hand."
    return json.dumps({"_about": about, "features": table}, indent=1, sort_keys=True) + "\n"


def written(matrix: dict) -> tuple[tuple[str, str], ...]:
    return ((MARKDOWN, markdown(matrix)), (PAGE, page(matrix)), (APP, app(matrix)))


def behind(matrix: dict | None = None) -> list[str]:
    """The written files that do not match the source."""
    matrix = matrix or load()
    out = []
    for path, text in written(matrix):
        try:
            with open(path, encoding="utf-8") as f:
                if f.read() != text:
                    out.append(os.path.relpath(path, ROOT))
        except OSError:
            out.append(os.path.relpath(path, ROOT))
    return out


def main(argv: list[str]) -> int:
    matrix = load()
    wrong = problems(matrix)
    if wrong:
        print("\n".join(wrong), file=sys.stderr)
        return 1
    if argv[1:2] == ["write"]:
        for path, text in written(matrix):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            print("wrote", os.path.relpath(path, ROOT))
        return 0
    if argv[1:2] == ["check"]:
        late = behind(matrix)
        if late:
            print("behind docs/feature-matrix.json (run: python scripts/feature_matrix.py write):", ", ".join(late))
        return 1 if late else 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
