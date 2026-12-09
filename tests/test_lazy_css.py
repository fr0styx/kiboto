"""CSS per lazy window (ARC-12): a sheet that loads with a window must keep its cascade order.

Lazily loaded CSS lands after every global sheet. A sheet that used to sit at position NN
therefore only changes order against the global sheets numbered after it; when none of
those has a rule of the same specificity for the same properties on the same classes, the
move changes nothing.
"""

import functools
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STYLES = os.path.join(ROOT, "frontend", "src", "styles")
GLOBAL = os.path.join(ROOT, "frontend", "src", "style.css")
COMPONENTS = os.path.join(ROOT, "frontend", "src", "components")
# each lazy sheet, and the modules that load it (the first one to load brings it)
LAZY = {
    "management-lazy.css": [os.path.join(COMPONENTS, "management.js")],
    # the RDP window opens on its own after a reload (dock/apps.js), so it brings the sheet too
    "vm-lazy.css": [os.path.join(COMPONENTS, "vm-manager.js"), os.path.join(COMPONENTS, "vm", "remote-desktop.js")],
    "files-lazy.css": [os.path.join(COMPONENTS, "file-manager.js"), os.path.join(COMPONENTS, "file-preview-modal.js")],
    "viewer-lazy.css": [os.path.join(COMPONENTS, "file-preview-modal.js")],
    "containers-lazy.css": [
        os.path.join(COMPONENTS, "container-modal.js"),
        os.path.join(COMPONENTS, "containers-manager.js"),
    ],
    "apps-store-lazy.css": [os.path.join(COMPONENTS, "apps-store.js")],
    "docker-lazy.css": [os.path.join(COMPONENTS, "management", "docker.js")],
    "stack-lazy.css": [os.path.join(COMPONENTS, "stack-modal.js")],
    "users-lazy.css": [os.path.join(COMPONENTS, "users.js")],
    "drawer-lazy.css": [os.path.join(ROOT, "frontend", "src", "drawer-sheet.js")],
    "drive-health-lazy.css": [os.path.join(COMPONENTS, "drive-health.js")],
    "time-picker-lazy.css": [os.path.join(COMPONENTS, "time-picker.js")],
    "photo-import-lazy.css": [
        os.path.join(COMPONENTS, "photo-import.js"),
        os.path.join(COMPONENTS, "icloud-photos.js"),
    ],
    "ai-workspace-lazy.css": [
        os.path.join(COMPONENTS, "kib-window.js"),
        os.path.join(COMPONENTS, "management", "ai.js"),
    ],
    "activity-lazy.css": [os.path.join(COMPONENTS, "activity-rows.js"), os.path.join(COMPONENTS, "activity-app.js")],
    "start-lazy.css": [
        os.path.join(COMPONENTS, "start", "start-panel.js"),
        os.path.join(COMPONENTS, "start", "start-phone.js"),
    ],
    "start-phone-lazy.css": [os.path.join(COMPONENTS, "start", "start-phone.js")],
    "settings-search-lazy.css": [os.path.join(COMPONENTS, "settings-search", "settings-search.js")],
    "bundles-lazy.css": [
        os.path.join(COMPONENTS, "catalog-bundles.js"),
        os.path.join(COMPONENTS, "zero-vpn-dialog.js"),
        os.path.join(COMPONENTS, "containers-manager.js"),
        os.path.join(COMPONENTS, "management.js"),
    ],
}
# state classes shared by unrelated components; a rule pair must share another class to collide
GENERIC = {"active", "open", "show", "visible", "hidden", "collapsed", "disabled", "danger", "ok", "warn", "crit"}


def imports(path):
    with open(path, encoding="utf-8") as f:
        return re.findall(r"@import '\./(?:styles/)?([\w.-]+\.css)'", f.read())


def rules(name):
    with open(os.path.join(STYLES, name), encoding="utf-8") as f:
        text = re.sub(r"/\*.*?\*/", "", f.read(), flags=re.S)
    out = []
    for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", text):
        sel = m.group(1).strip()
        if sel.startswith("@") or re.match(r"^(from|to|\d+%)\b", sel):
            continue
        props = {p.split(":")[0].strip() for p in m.group(2).split(";") if ":" in p}
        out += [(s.strip(), props) for s in sel.split(",") if s.strip()]
    return out


def specificity(sel):
    s = re.sub(r":(not|is|has)\(([^()]*)\)", r" \2", re.sub(r":where\([^()]*\)", "", sel))
    ids = len(re.findall(r"#[\w-]+", s))
    classes = len(re.findall(r"\.[\w-]+|\[[^\]]+\]|:(?!:)[\w-]+", s))
    elements = len(re.findall(r"(?:^|[\s>+~])[a-zA-Z][\w-]*", s)) + len(re.findall(r"::[\w-]+", s))
    return ids, classes, elements


def target_classes(sel):
    last = re.split(r"[\s>+~]+", sel.strip())[-1]
    return set(re.findall(r"[.#]([A-Za-z_][\w-]*)", last)) - GENERIC


@functools.cache
def _facts(path):
    """Each rule of the sheet at `path` with what the comparison needs, worked out once."""
    name = os.path.relpath(path, STYLES)
    return [(s, p, target_classes(s), specificity(s)) for s, p in rules(name)]


def collisions(moved, later):
    found = []
    later_facts = _facts(os.path.join(STYLES, later))
    for s1, p1, t1, sp1 in _facts(os.path.join(STYLES, moved)):
        if not t1:
            continue
        for s2, p2, t2, sp2 in later_facts:
            if t1 & t2 and sp1 == sp2 and p1 & p2:
                found.append(f"{moved} `{s1}` vs {later} `{s2}` on {sorted(p1 & p2)}")
    return found


def test_lazy_sheets_are_not_also_global():
    global_sheets = set(imports(GLOBAL))
    for lazy, modules in LAZY.items():
        assert lazy not in global_sheets
        for sheet in imports(os.path.join(STYLES, lazy)):
            assert sheet not in global_sheets, f"{sheet} is loaded both globally and with a window"
        for module in modules:
            with open(module, encoding="utf-8") as f:
                assert f"styles/{lazy}'" in f.read(), f"{os.path.basename(module)} must import {lazy}"


def test_moved_sheets_keep_their_cascade_order():
    global_sheets = imports(GLOBAL)
    problems = []
    for lazy in LAZY:
        for sheet in imports(os.path.join(STYLES, lazy)):
            number = int(sheet.split("-", 1)[0])
            for later in global_sheets:
                if int(later.split("-", 1)[0]) > number:
                    problems += collisions(sheet, later)
    assert not problems, "these rules would change order if loaded lazily:\n" + "\n".join(problems[:10])


def test_the_collision_check_catches_a_real_one(tmp_path, monkeypatch):
    (tmp_path / "10-a.css").write_text(".x .card { color: red; }")
    (tmp_path / "20-b.css").write_text(".y .card { color: blue; } .card.active.big { color: green; }")
    monkeypatch.setitem(globals(), "STYLES", str(tmp_path))
    assert collisions("10-a.css", "20-b.css") == ["10-a.css `.x .card` vs 20-b.css `.y .card` on ['color']"]
    (tmp_path / "30-c.css").write_text(".net-btn.active { color: red; }")
    (tmp_path / "40-d.css").write_text(".wall-pill.active { color: red; }")
    assert collisions("30-c.css", "40-d.css") == []  # only the state class in common


def test_rules_for_the_whole_page_load_with_the_page():
    """The offline banner (connection.js) and the sign-in screen's SSO button and error lines
    (index.html, sso.js) show before any window opened: their rules live in a global sheet, not in
    a window's lazy sheet (they were in App Center's until 8 Dec, unstyled until it opened)."""
    global_sheets = imports(GLOBAL)
    lazy_sheets = set(LAZY) | {s for lazy in LAZY for s in imports(os.path.join(STYLES, lazy))}
    for cls in ("kb-offline-banner", "login-sso-btn", "login-sso-error"):
        homes = [n for n in os.listdir(STYLES) if n.endswith(".css") and any(cls in s for s, _ in rules(n))]
        assert any(h in global_sheets for h in homes), f".{cls} is in no global sheet ({homes})"
        assert not [h for h in homes if h in lazy_sheets], f".{cls} is still in a lazy sheet"
