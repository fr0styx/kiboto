"""A11-QA-9 and A11-QA-10: the docs and the feature table say what the app really is.

- A feature whose note says it was only tried in tests (no virtual machine, no real machine) is not
  "Yes" in any column: it is "Being checked" until it has run somewhere real.
- Every "Settings → X" (or "Settings › X", "Settings, X") in the home-user docs and the feature
  table names a page or group the Settings sidebar has today, so a person following a doc finds it
  (the recovery key once moved and a doc still sent people to the old page).
"""

import glob
import html
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MATRIX = os.path.join(ROOT, "docs", "feature-matrix.json")
SIDEBAR = os.path.join(ROOT, "frontend", "src", "windows", "management-window.html")
EN = os.path.join(ROOT, "frontend", "src", "locales", "en.js")

# generated or historical files: FEATURES.md is written from the matrix (checked through it)
SKIP = ("FEATURES.md", "CHANGELOG.md", "API.md")
REF = re.compile(r"Settings\s?(→|›|>|,)\s?")
# another product's Settings (an app's own, the phone's, a Mac's, the NAS system's, GitHub's)
OTHER = re.compile(r"['’]s(\W+own)?\W*$|(Home Assistant|GitHub|Unraid|repository|TrueNAS|Windows|macOS|Immich)")
LATER_HOP = re.compile(r"(→|›|>)\W*$")  # "Videos → Settings": an app's own Settings, not the window
SYSTEM_WORD = re.compile(r"System\W*$")  # a Mac's "System Settings"
TESTS_ONLY = re.compile(r"tried in tests", re.I)


def _features():
    with open(MATRIX, encoding="utf-8") as f:
        for group in json.load(f)["groups"]:
            yield from group["features"]


def _sidebar_names() -> set[str]:
    with open(SIDEBAR, encoding="utf-8") as f:
        src = f.read()
    nav = src[src.index("<nav") : src.index("</nav>")]
    with open(EN, encoding="utf-8") as f:
        en = dict(re.findall(r'^\s*"([^"]+)": "((?:[^"\\]|\\.)*)",?$', f.read(), re.M))
    names = set()
    for key, text in re.findall(r'<span class="mgmt-sidebar-text"(?: data-i18n="([^"]+)")?[^>]*>([^<]+)</span>', nav):
        names.add(html.unescape(text).strip())
        if key and key in en:
            names.add(en[key].replace('\\"', '"'))
    return names


def _stale(text: str, names: set[str]) -> list[str]:
    out = []
    for m in REF.finditer(text):
        before = text[max(0, m.start() - 60) : m.start()]
        if OTHER.search(before) or LATER_HOP.search(before[-4:]) or SYSTEM_WORD.search(before[-10:]):
            continue
        rest = text[m.end() :].lstrip("*")
        if m.group(1) == "," and not rest[:1].isupper():
            continue  # "in Settings, and …": not a page name
        if not any(rest.startswith(name) for name in names):
            out.append(text[max(0, m.start() - 40) : m.end() + 40].replace("\n", " "))
    return out


def test_a_feature_only_tried_in_tests_is_not_yes():
    wrong = [
        f["name"]
        for f in _features()
        if TESTS_ONLY.search(f.get("note", ""))
        and re.search(r"not yet", f.get("note", ""), re.I)
        and "yes" in (f["beside"], f["linux"], f["os"])
    ]
    assert wrong == [], f"only tried in tests, yet marked Yes: {wrong}"


def test_the_sidebar_names_are_read():
    names = _sidebar_names()
    for name in ("Drive care", "Updates", "Remote shell (SSH)", "Company sign-in", "Security", "System"):
        assert name in names


def test_every_settings_page_named_in_the_docs_exists():
    names = _sidebar_names()
    files = sorted(glob.glob(os.path.join(ROOT, "docs", "*.md"))) + [os.path.join(ROOT, "README.md")]
    stale = []
    for path in files:
        if os.path.basename(path) in SKIP:
            continue
        with open(path, encoding="utf-8") as f:
            stale += [f"{os.path.basename(path)}: {s}" for s in _stale(f.read(), names)]
    for feature in _features():
        stale += [f"matrix ({feature['name'][:40]}): {s}" for s in _stale(feature.get("note", ""), names)]
    assert stale == [], "Settings pages that are not in the sidebar:\n" + "\n".join(stale)


def test_a_retired_page_name_is_caught():
    names = _sidebar_names()
    assert _stale("Write down the recovery key under Settings, General.", names)
    assert _stale("an API token from **Settings → Connections → API tokens**", names)
    assert not _stale("Settings → Storage → Drive care", names)
    assert not _stale("Videos → Settings → Online details", names)
    assert not _stale("Home Assistant: under **Settings → Devices & services**", names)


def test_the_recovery_key_is_where_the_doc_says():
    with open(os.path.join(ROOT, "docs", "KIBOTO_OS.md"), encoding="utf-8") as f:
        doc = f.read()
    line = next(s for s in doc.split("\n\n") if "Write down the recovery key" in s)
    assert "Drive care" in line
    with open(SIDEBAR, encoding="utf-8") as f:
        assert 'data-settings-page="storage/care"' in f.read()
    with open(
        os.path.join(ROOT, "frontend", "src", "components", "management", "moved-pages.js"), encoding="utf-8"
    ) as f:
        moved = f.read()
    care = moved[moved.index("'mgmt-pane-storage-care'") :]
    assert "recovery-key-card" in care[: care.index("},")]


def _github_anchor(heading: str) -> str:
    """The anchor GitHub gives a Markdown heading: lower case, punctuation dropped, spaces to dashes."""
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def test_the_security_check_links_to_headings_that_exist():
    """A11-QA-22: the "Unencrypted HTTP" advice linked a heading that no longer existed."""
    with open(os.path.join(ROOT, "backend", "services", "security_advisor.py"), encoding="utf-8") as f:
        links = re.findall(r"blob/main/(docs/[A-Z_]+\.md)#([\w-]+)", f.read())
    assert links
    for doc, anchor in links:
        with open(os.path.join(ROOT, doc), encoding="utf-8") as f:
            anchors = {_github_anchor(h) for h in re.findall(r"^#+ (.+)$", f.read(), re.M)}
        assert anchor in anchors, f"{doc}#{anchor} is not a heading"
    assert _github_anchor("Reverse Proxy & HTTPS Setup") == "reverse-proxy--https-setup"
