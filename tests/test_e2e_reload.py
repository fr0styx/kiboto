"""A refresh of the desktop looks instant: nothing moves, only the numbers change.

Signs in, lets the desktop settle, refreshes once (the browser's caches as after a normal day), then
refreshes again with the processor slowed 4x (a mid-range laptop) while the browser records every
frame it paints (the DevTools screencast). The test fails when

- anything shifts: a layout-shift entry after the refresh, listed with the elements that moved;
- a frame from the new page's first paint on differs from the settled desktop outside the number
  areas. Number areas are the elements marked ``data-live`` (values that change from one second to
  the next) and whatever animates for ever (status dots, Kib's face); they are blanked in every frame.

No request is routed: Playwright routing turns the HTTP cache off, which a real refresh keeps (a
routed run showed a black wallpaper for seconds that a real refresh doesn't have). No timing limit
either: a shared runner is slower or faster from one run to the next; the order of what is drawn
is what counts. KIBOTO_RELOAD_SHOTS=<dir> keeps the frames and a filmstrip of each case.
"""

import base64
import io
import json
import os

import pytest

from tests.test_e2e_a11y import BASE
from tests.test_e2e_integration import is_server_reachable
from tests.test_e2e_journeys import _close_wizard
from tests.test_e2e_keyboard_german import PASSWORD, _browser

pytestmark = pytest.mark.skipif(
    not is_server_reachable(BASE) and os.environ.get("KIBOTO_E2E_REQUIRED") != "1",
    reason="Live Kiboto test server not reachable",
)

SHOTS = os.environ.get("KIBOTO_RELOAD_SHOTS", "")
CELL = 32  # the frames are compared in squares of this many pixels
MOST = 10  # the largest mean difference (of 255) a square may show: antialiasing and image coding

# Every layout shift and the first paint, from the very start of each page (an init script runs
# before the page's own scripts, and DevTools scripts are not held by the page's CSP).
WATCH = r"""
(() => {
  const log = (window.__kbReload = { shifts: [] });
  const name = (n) => {
    if (!n || !n.tagName) return String(n && n.nodeName);
    const cls = typeof n.className === 'string' && n.className.trim() ? '.' + n.className.trim().split(/\s+/)[0] : '';
    return n.tagName.toLowerCase() + (n.id ? '#' + n.id : cls);
  };
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        log.shifts.push({
          t: Math.round(e.startTime),
          value: e.value,
          moved: (e.sources || []).map((s) => name(s.node)),
        });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (e) {}
})();
"""

# The number areas of the settled page: data-live elements and endless animations (pseudo-elements
# too), as boxes of the frame.
NUMBER_AREAS = r"""
() => {
  const out = [];
  const add = (el, pad) => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) out.push([r.left - pad, r.top - pad, r.right + pad, r.bottom + pad]);
  };
  document.querySelectorAll('[data-live]').forEach((el) => add(el, 2));
  // an endless animation (a pulse, a blink, a hop) may draw past its box: its whole picture, and a margin
  const endless = (cs) => cs.animationName !== 'none' && cs.animationIterationCount === 'infinite';
  for (const el of document.body.querySelectorAll('*')) {
    if (!el.getClientRects().length) continue;
    if (endless(getComputedStyle(el)) || endless(getComputedStyle(el, '::before')) || endless(getComputedStyle(el, '::after'))) {
      let pic = el;
      while (pic.ownerSVGElement) pic = pic.ownerSVGElement;
      add(pic, 8);
    }
  }
  return out;
}
"""

# Interior body boxes of open desktop windows (below their headers, inside their borders), masked
# only during t = 0..hydrated while Frame-0 .kb-window-shell placeholders wait for app chunks.
# Full pre-vs-post parity (t < 0 vs t = settled) does NOT mask these boxes.
WINDOW_BODY_AREAS = r"""
() => {
  const out = [];
  for (const el of document.querySelectorAll('.os-window, .management-window')) {
    if (el.classList.contains('window-minimized') || el.classList.contains('kb-window-shell')) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden') continue;
    const overlay = el.closest('.smart-modal-backdrop');
    if (overlay && getComputedStyle(overlay).display === 'none') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 50 || r.height <= 50) continue;
    const hdr = el.querySelector('.os-window-header, .management-window-header');
    const top = hdr ? hdr.getBoundingClientRect().bottom + 2 : r.top + 42;
    if (r.bottom - 4 > top && r.right - 4 > r.left + 4) {
      out.push([r.left + 4, top, r.right - 4, r.bottom - 4]);
    }
  }
  return out;
}
"""

# What is drawn at a point of the settled page, to name a square that changed.
WHAT_IS_AT = """([x, y]) => {
  const el = document.elementFromPoint(x, y);
  if (!el) return '(nothing)';
  const path = [];
  for (let n = el; n && n !== document.body && path.length < 3; n = n.parentElement) {
    path.unshift(n.tagName.toLowerCase() + (n.id ? '#' + n.id : ''));
  }
  return path.join(' > ');
}"""


def _sign_in(page):
    """Signs in as the administrator (fill, not keys: select-all differs between systems)."""
    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=12000)
    page.wait_for_selector("#login-password", state="visible", timeout=12000)
    if page.is_visible("#login-toggle-manual"):  # the list of accounts: the name field instead
        page.eval_on_selector("#login-toggle-manual", "(a) => a.click()")
    if page.is_visible("#login-username"):
        page.fill("#login-username", "admin")
    page.fill("#login-password", PASSWORD)
    page.click("#login-btn")
    page.wait_for_function("() => localStorage.getItem('kiboto_signed_in') === '1'", timeout=15000)


def _settle(page):
    """Once signed in: no first-run window, Getting started put away, the idle loads done."""
    page.reload(wait_until="domcontentloaded")
    _close_wizard(page)
    page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
    page.wait_for_timeout(12000)  # Mission Control warms up 10 s after the start (load-when.js)


def _after_reload(page):
    """Waits until the refreshed desktop has drawn its first numbers and has had time to settle."""
    page.wait_for_load_state("load")
    page.wait_for_function(
        """() => !document.documentElement.classList.contains('kb-booting')
        && !document.documentElement.classList.contains('kb-win-hydrating')
        && document.querySelectorAll('.kb-window-shell[data-kb-shell="1"]').length === 0""",
        timeout=30000,
    )
    page.wait_for_timeout(3000)


def _drag_header_to(page, win_sel, hdr_sel, target_left, target_top):
    box = page.evaluate(
        """([ws, hs]) => {
          const w = document.querySelector(ws);
          const h = document.querySelector(hs);
          if (!w || !h) return null;
          const wr = w.getBoundingClientRect();
          const hr = h.getBoundingClientRect();
          return {
            wLeft: wr.left,
            wTop: wr.top,
            hx: hr.left + Math.min(140, hr.width * 0.35),
            hy: hr.top + Math.min(20, hr.height / 2),
          };
        }""",
        [win_sel, hdr_sel],
    )
    assert box is not None, f"missing window/header for {win_sel}"
    page.mouse.move(box["hx"], box["hy"])
    page.mouse.down()
    page.mouse.move(box["hx"] + (target_left - box["wLeft"]), box["hy"] + (target_top - box["wTop"]), steps=8)
    page.mouse.up()
    page.wait_for_timeout(200)


def _open_reload_windows(page):
    """Opens Files and Settings (static Look pane) side by side for open-window reload parity."""
    page.evaluate("() => window.openFileManager && window.openFileManager()")
    page.wait_for_selector("#file-manager-window", state="visible", timeout=15000)
    page.wait_for_timeout(400)
    _drag_header_to(page, "#file-manager-window", "#file-manager-window .os-window-header", 48, 84)

    page.evaluate("() => (window.openManagementSection || window.openManagementWindow)('mgmt-sec-wallpaper')")
    page.wait_for_selector("#management-window", state="visible", timeout=15000)
    page.wait_for_timeout(400)
    _drag_header_to(page, "#management-window", "#management-window-header", 520, 108)
    page.wait_for_timeout(1500)


def record_reload(page, context, *, hard=False):
    """One refresh, recorded: (frames as (ms after the refresh, PNG bytes), first paint in ms, shifts)."""
    page.reload(wait_until="load")  # warm: the caches as a person who used the page has them
    _after_reload(page)
    cdp = context.new_cdp_session(page)
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": 4})
    frames = []

    def on_frame(ev):
        frames.append((ev["metadata"]["timestamp"], ev["data"]))
        try:
            cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        except Exception:
            pass  # the page is going away

    cdp.on("Page.screencastFrame", on_frame)
    size = page.viewport_size
    cdp.send(
        "Page.startScreencast",
        {"format": "png", "maxWidth": size["width"], "maxHeight": size["height"], "everyNthFrame": 1},
    )
    page.wait_for_timeout(500)
    # With CPU throttling the first screencast frame can arrive after the warm-up.
    # Keep the actual pre-refresh frame for the comparison, even on a busy runner.
    for _ in range(90):
        if frames:
            break
        page.wait_for_timeout(50)
    assert frames, "no frame received before refreshing"
    if hard:
        with page.expect_navigation(wait_until="commit", timeout=30000):
            cdp.send("Page.reload", {"ignoreCache": True})
    else:
        page.reload(wait_until="commit")
    _after_reload(page)
    cdp.send("Page.stopScreencast")
    cdp.send("Emulation.setCPUThrottlingRate", {"rate": 1})
    origin = page.evaluate("performance.timeOrigin")
    fcp = page.evaluate("() => (performance.getEntriesByName('first-contentful-paint')[0] || {startTime: 0}).startTime")
    shifts = page.evaluate("() => window.__kbReload.shifts")
    shown = [(ts * 1000 - origin, base64.b64decode(data)) for ts, data in frames]
    return shown, fcp, shifts


def _masked(png, areas):
    from PIL import Image, ImageDraw

    img = Image.open(io.BytesIO(png)).convert("RGB")
    draw = ImageDraw.Draw(img)
    for box in areas:
        draw.rectangle(box, fill=(0, 0, 0))
    return img


def _squares(a, b):
    """The squares of two frames that differ by more than MOST, as (x, y) corners."""
    from PIL import ImageChops, ImageStat

    diff = ImageChops.difference(a, b)
    if not diff.getbbox():
        return []
    w, h = diff.size
    out = []
    for y in range(0, h, CELL):
        for x in range(0, w, CELL):
            if max(ImageStat.Stat(diff.crop((x, y, min(w, x + CELL), min(h, y + CELL)))).mean) > MOST:
                out.append((x, y))
    return out


def changed_squares(page, frames, fcp, areas, *, transient_areas=()):
    """What differs from the settled desktop, outside the number areas, in a frame of the new page:
    one line per element (named at the settled page), with the first time it differed."""
    mask = [*areas, *transient_areas]
    new = [(t, png) for t, png in frames if t >= 0]
    final = _masked(new[-1][1], mask)
    found = {}
    for t, png in new[:-1]:
        for spot in _squares(_masked(png, mask), final):
            found.setdefault(spot, round(t))
    named = {}
    for (x, y), t in sorted(found.items(), key=lambda kv: kv[1]):
        named.setdefault(page.evaluate(WHAT_IS_AT, [x + CELL // 2, y + CELL // 2]), (t, x, y))
    return [f"{what} at {x},{y} ({t} ms)" for what, (t, x, y) in named.items()]


def pre_vs_post_squares(page, frames, areas):
    """Compares the last frame before the refresh (t < 0) against the settled post-refresh frame,
    masking only NUMBER_AREAS ([data-live] and endless animations) to verify full visual parity."""
    old = [(t, png) for t, png in frames if t < 0]
    new = [(t, png) for t, png in frames if t >= 0]
    if not old or not new:
        return []
    before = _masked(old[-1][1], areas)
    after = _masked(new[-1][1], areas)
    named = {}
    for x, y in _squares(before, after):
        named.setdefault(page.evaluate(WHAT_IS_AT, [x + CELL // 2, y + CELL // 2]), (x, y))
    return [f"{what} at {x},{y} (pre vs post)" for what, (x, y) in named.items()]


def keep_shots(name, frames, fcp, areas):
    """KIBOTO_RELOAD_SHOTS: every frame, and a filmstrip of the last frame of the old page and each
    frame of the new one that differs from the one before outside the number areas."""
    if not SHOTS:
        return
    from PIL import Image, ImageDraw

    folder = os.path.join(SHOTS, name)
    os.makedirs(folder, exist_ok=True)
    for f in os.listdir(folder):
        if f.endswith(".png"):
            os.remove(os.path.join(folder, f))
    old = [f for f in frames if f[0] < 0][-1:]
    strip, last = [], None
    for t, png in frames:
        with open(os.path.join(folder, f"{'+' if t >= 0 else '-'}{abs(int(t)):05d}ms.png"), "wb") as f:
            f.write(png)
        if t < 0 and (t, png) not in old:
            continue
        here = _masked(png, areas)
        if last is None or _squares(here, last):
            strip.append((t, Image.open(io.BytesIO(png)).convert("RGB")))
            last = here
    strip = strip[:12]
    per_row, tw = 4, 480
    th = round(strip[0][1].height * tw / strip[0][1].width)
    rows = (len(strip) + per_row - 1) // per_row
    sheet = Image.new("RGB", (tw * min(len(strip), per_row), (th + 20) * rows), (40, 40, 40))
    draw = ImageDraw.Draw(sheet)
    for i, (t, img) in enumerate(strip):
        x, y = (i % per_row) * tw, (i // per_row) * (th + 20)
        sheet.paste(img.resize((tw, th)), (x, y + 20))
        draw.text((x + 4, y + 4), f"{int(t)} ms" + (" (before the refresh)" if t < 0 else ""), fill=(255, 255, 255))
    sheet.save(os.path.join(folder, "filmstrip.png"))
    with open(os.path.join(folder, "times.json"), "w") as f:
        json.dump({"first_paint_ms": round(fcp), "strip_ms": [round(t) for t, _ in strip]}, f)


# Each case: the window, the browser's language, what the page has stored before it loads (an init
# script, so every load starts with it; the account itself is not changed) and a hard refresh (the
# browser's caches skipped, Ctrl+Shift+R).
DARK = json.dumps({"theme": "lagoon", "mode": "dark"})
LIGHT = json.dumps({"theme": "lagoon", "mode": "light"})
ENGLISH = {"kiboto_language": "en", "kiboto_look": DARK}
CASES = {
    # a laptop, English, the default look
    "desktop": {"viewport": {"width": 1440, "height": 900}, "store": ENGLISH},
    # the same with nothing from the browser's caches
    "hard": {"viewport": {"width": 1440, "height": 900}, "store": ENGLISH, "hard": True},
    # a phone
    "phone": {"viewport": {"width": 390, "height": 844}, "store": ENGLISH},
    # German words and the light look
    "german": {"viewport": {"width": 1440, "height": 900}, "store": {**ENGLISH, "kiboto_language": "de"}},
    "light": {"viewport": {"width": 1440, "height": 900}, "store": {**ENGLISH, "kiboto_look": LIGHT}},
    # a household wallpaper: a refresh shows it from the first frame, a hard one its colour until it is in
    "wallpaper": {"viewport": {"width": 1440, "height": 900}, "store": ENGLISH, "wallpaper": True},
    "wallpaper-hard": {"viewport": {"width": 1440, "height": 900}, "store": ENGLISH, "wallpaper": True, "hard": True},
    # open desktop windows across a hard refresh in Dark and Light Mode 2.0 (no page.route())
    "desktop-with-windows-hard": {
        "viewport": {"width": 1440, "height": 900},
        "store": ENGLISH,
        "hard": True,
        "windows": True,
    },
    "desktop-with-windows-hard-light": {
        "viewport": {"width": 1440, "height": 900},
        "store": {**ENGLISH, "kiboto_look": LIGHT},
        "hard": True,
        "windows": True,
    },
}

# One colour all over, so the colour shown while it loads is the picture itself: a frame with
# anything else (the theme's background, black) differs
WALLPAPER_RGB = (58, 111, 142)

# The administrator adds the picture to everyone's set and makes it the household default; None
# puts the default back and deletes it
HOUSEHOLD_WALLPAPER = """async ([image, name]) => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const ask = (method, url, body) =>
    fetch(url, {
      method,
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) },
      body: body && JSON.stringify(body),
    }).then((r) => r.json());
  if (image) {
    const added = await ask('POST', '/api/wallpapers/upload', { image, filename: 'reload-test.png', own: false });
    await ask('POST', '/api/wallpapers/select', { name: added.filename });
    return added.filename;
  }
  await ask('POST', '/api/wallpapers/select', { name: null });
  await ask('DELETE', '/api/wallpapers/' + encodeURIComponent(name));
  return null;
}"""


def _picture():
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (64, 64), WALLPAPER_RGB).save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


# The account keeps the desktop's language (account-desktop-prefs.js) and gives it to every page it
# signs in: the case's language is put there, and English again for the tests after
PUT_LANGUAGE = """async (lang) => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  await fetch('/api/auth/me/preferences', {
    method: 'PUT',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) },
    body: JSON.stringify({ desktop: { kiboto_language: lang } }),
  });
}"""

# The account keeps the look too (look.js, APP-B) and puts it on every page it signs in, over what the
# browser holds: the case's look is put there, and the account's own look again after (another test
# leaves Lagoon dark there; a light case under it would paint light first and then turn dark)
PUT_LOOK = """async (look) => {
  const page = localStorage.getItem('kiboto_page_key') || '';
  const headers = { 'Content-Type': 'application/json', ...(page ? { 'X-Kiboto-Page': page } : {}) };
  const me = await fetch('/api/auth/me', { credentials: 'include', headers }).then((r) => r.json());
  await fetch('/api/auth/me/preferences', { method: 'PUT', credentials: 'include', headers, body: JSON.stringify({ look }) });
  return (me.preferences || {}).look || null;
}"""


def _check(case):
    from playwright.sync_api import sync_playwright

    spec = CASES[case]
    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=spec["viewport"], device_scale_factor=1, locale="en-US")
        context.add_init_script(WATCH)
        for key, value in spec.get("store", {}).items():
            context.add_init_script(f"localStorage.setItem({json.dumps(key)}, {json.dumps(value)})")
        page = context.new_page()
        picture = None
        look = json.loads(spec["store"]["kiboto_look"])
        kept_look = None
        try:
            _sign_in(page)
            page.evaluate(PUT_LANGUAGE, spec["store"]["kiboto_language"])
            kept_look = page.evaluate(PUT_LOOK, look) or json.loads(DARK)
            if spec.get("wallpaper"):
                picture = page.evaluate(HOUSEHOLD_WALLPAPER, [_picture(), None])
            _settle(page)
            if spec.get("windows"):
                _open_reload_windows(page)
            frames, fcp, shifts = record_reload(page, context, hard=spec.get("hard", False))
            assert any(t >= 0 for t, _ in frames), f"{case}: no frame of the refreshed page was recorded"
            areas = page.evaluate(NUMBER_AREAS)
            transient_areas = []
            pre_post = []
            if spec.get("windows"):
                assert any(t < 0 for t, _ in frames), f"{case}: no pre-refresh frame was recorded"
                transient_areas = page.evaluate(WINDOW_BODY_AREAS)
                assert len(transient_areas) >= 2, f"{case}: open windows did not survive hard refresh"
                pre_post = pre_vs_post_squares(page, frames, areas)
            keep_shots(case, frames, fcp, areas)
            moved = [s for s in shifts if s["value"] > 0]
            changed = changed_squares(page, frames, fcp, areas, transient_areas=transient_areas)
            light = page.evaluate("() => document.body.classList.contains('theme-light')")
        finally:
            page.evaluate(PUT_LANGUAGE, "en")
            if kept_look:
                page.evaluate(PUT_LOOK, kept_look)
            if picture:
                page.evaluate(HOUSEHOLD_WALLPAPER, [None, picture])
            browser.close()
    assert light == (look["mode"] == "light"), f"{case}: the refreshed page is not in the case's look ({look['mode']})"
    assert not moved and not changed and not pre_post, (
        f"{case}: after the refresh the page moved: {moved or 'no'}; "
        f"frames differ outside the numbers: {'; '.join(changed) or 'no'}; "
        f"pre-vs-post parity differed: {'; '.join(pre_post) or 'no'}"
    )


@pytest.mark.parametrize("case", ["desktop", "hard", "phone"])
def test_a_refresh_changes_only_the_numbers(case):
    _check(case)


@pytest.mark.parametrize("case", ["german", "light"])
def test_a_refresh_in_german_or_the_light_look_changes_only_the_numbers(case):
    _check(case)


@pytest.mark.parametrize("case", ["wallpaper", "wallpaper-hard"])
def test_a_refresh_with_a_wallpaper_shows_it_from_the_first_frame(case):
    _check(case)


@pytest.mark.parametrize("case", ["desktop-with-windows-hard", "desktop-with-windows-hard-light"])
def test_a_hard_refresh_with_open_windows_keeps_them_in_place(case):
    _check(case)
