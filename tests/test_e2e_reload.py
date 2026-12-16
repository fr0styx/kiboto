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

# Drawn after the first frame still, until the dock and the account's name come with the first frame
# too: their boxes are blanked and their own shifts let through. Nothing else may move.
NOT_YET = ["#os-dock-container", "#topbar-user-pill"]

# Every layout shift and the first paint, from the very start of each page (an init script runs
# before the page's own scripts, and DevTools scripts are not held by the page's CSP).
WATCH = r"""
(() => {
  const notYet = NOT_YET_LIST;
  const log = (window.__kbReload = { shifts: [] });
  const later = (n) => {
    const el = n && (n.closest ? n : n.parentElement);
    return Boolean(el && notYet.some((sel) => el.closest(sel)));
  };
  const name = (n) => {
    if (!n || !n.tagName) return String(n && n.nodeName);
    const cls = typeof n.className === 'string' && n.className.trim() ? '.' + n.className.trim().split(/\s+/)[0] : '';
    return n.tagName.toLowerCase() + (n.id ? '#' + n.id : cls);
  };
  try {
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) {
        const sources = (e.sources || []).filter((s) => !later(s.node));
        if (e.sources && e.sources.length && !sources.length) continue;
        log.shifts.push({
          t: Math.round(e.startTime),
          value: e.value,
          moved: sources.map((s) => name(s.node)),
        });
      }
    }).observe({ type: 'layout-shift', buffered: true });
  } catch (e) {}
})();
""".replace("NOT_YET_LIST", json.dumps(NOT_YET))

# The number areas of the settled page: data-live elements, endless animations (pseudo-elements
# too) and the NOT_YET parts, as boxes of the frame.
NUMBER_AREAS = r"""
(notYet) => {
  const out = [];
  const add = (el, pad) => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0) out.push([r.left - pad, r.top - pad, r.right + pad, r.bottom + pad]);
  };
  document.querySelectorAll('[data-live]').forEach((el) => add(el, 2));
  notYet.forEach((sel) => document.querySelectorAll(sel).forEach((el) => add(el, 2)));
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
    """Signed in, no first-run window, Getting started put away, the idle loads done."""
    _sign_in(page)
    page.reload(wait_until="domcontentloaded")
    _close_wizard(page)
    page.evaluate("() => localStorage.setItem('kiboto_getting_started_hidden', '1')")
    page.wait_for_timeout(12000)  # Mission Control warms up 10 s after the start (load-when.js)


def _after_reload(page):
    """Waits until the refreshed desktop has drawn its first numbers and has had time to settle."""
    page.wait_for_load_state("load")
    page.wait_for_function("() => !document.documentElement.classList.contains('kb-booting')", timeout=30000)
    page.wait_for_timeout(3000)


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
    if hard:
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


def changed_squares(page, frames, fcp, areas):
    """What differs from the settled desktop, outside the number areas, in a frame of the new page:
    one line per element (named at the settled page), with the first time it differed."""
    new = [(t, png) for t, png in frames if t >= 0]
    final = _masked(new[-1][1], areas)
    found = {}
    for t, png in new[:-1]:
        for spot in _squares(_masked(png, areas), final):
            found.setdefault(spot, round(t))
    named = {}
    for (x, y), t in sorted(found.items(), key=lambda kv: kv[1]):
        named.setdefault(page.evaluate(WHAT_IS_AT, [x + CELL // 2, y + CELL // 2]), (t, x, y))
    return [f"{what} at {x},{y} ({t} ms)" for what, (t, x, y) in named.items()]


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


CASES = {
    # the desktop at a laptop's size, in English and the default look
    "desktop": {"viewport": {"width": 1440, "height": 900}},
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_a_refresh_changes_only_the_numbers(case):
    from playwright.sync_api import sync_playwright

    spec = CASES[case]
    with sync_playwright() as p:
        browser = _browser(p)
        context = browser.new_context(viewport=spec["viewport"], device_scale_factor=1, locale="en-US")
        context.add_init_script(WATCH)
        page = context.new_page()
        _settle(page)
        frames, fcp, shifts = record_reload(page, context)
        assert any(t >= 0 for t, _ in frames), f"{case}: no frame of the refreshed page was recorded"
        areas = page.evaluate(NUMBER_AREAS, NOT_YET)
        keep_shots(case, frames, fcp, areas)
        moved = [s for s in shifts if s["value"] > 0]
        changed = changed_squares(page, frames, fcp, areas)
        assert not moved and not changed, (
            f"{case}: after the refresh the page moved: {moved or 'no'}; frames differ outside the numbers: "
            + ("; ".join(changed) or "no")
        )
        browser.close()
