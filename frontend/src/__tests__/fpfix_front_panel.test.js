/**
 * fpfix-a: the Front panel app shows the device's own frame where the screen is drawn without a browser
 * (LCD_RENDERER=pil), its page list follows the server's page order, each picture is the screen's
 * 640 x 172, the web copy numbers its dots in the order the pages turn, and the Hardware page has no
 * "UPS · fans · °C" line at its top.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../management-dom.js', async (importOriginal) => ({
  ...(await importOriginal()),
  ensureManagementDom: () => Promise.resolve(),
}));
vi.mock('../components/management.js', async (importOriginal) => ({
  ...(await importOriginal()),
  prepareHardwarePage: vi.fn(),
}));
vi.mock('../components/lcd-splash-card.js', () => ({ renderLcdSplashCard: vi.fn() }));

import { api } from '../api.js';
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';
import { DockManager } from '../components/dock/dock-manager.js';
import * as app from '../components/front-screen-app.js';
import { drawDots } from '../components/lcd-hold.js';
import { syncPageHead, NO_PAGE_LINE } from '../components/management/settings-nav.js';

// the server's answers for each saved order, checked against front_screen.py by tests/test_fpfix_front_panel.py
const TABLE = JSON.parse(fs.readFileSync(path.join(__dirname, 'fixtures', 'lcd_page_order.json'), 'utf8'));
const AT = new Date('2026-12-15T09:05:00Z').getTime();

const STATS = () => ({
  name: 'Office NAS',
  status: 'OK',
  hardware: { has_lcd: true },
  peripherals: { fb_active: true },
  lcd: { page: 0, pages: [2, 0, 1, 3], cycle_seconds: 10, next_in: 6, held: '' },
});
const CFG = { power: true, brightness: 80, page_order: ['network'], pages_off: ['clock'], cycle_seconds: 10 };

let renderer = 'pil';
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(AT);
  document.body.innerHTML = `<span id="clock">09:05</span><div id="console-window"><div id="screen"><div id="lcd-page-dots">${[
    0, 1, 2, 3,
  ]
    .map((i) => `<span class="lcd-dot" data-page="${i}">${i + 1}</span>`)
    .join('')}</div></div></div>
    <div id="mgmt-sec-hardware"><div id="mgmt-pane-hardware-lcd" class="mgmt-tab-pane" style="display: none;"></div></div>`;
  state.latestStats = STATS();
  globalThis.kibotoUser = { scopes: ['*'] };
  DockManager.windows = {};
  renderer = 'pil';
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/screen') return { ...CFG };
    if (url === '/api/lcd_status') return { brightness_possible: true, renderer };
    return {};
  });
  vi.spyOn(api, 'post').mockImplementation(async (url, body) => ({ status: 'ok', ...body }));
});
afterEach(() => {
  app._resetFrontScreenAppForTesting();
  vi.restoreAllMocks();
  vi.useRealTimers();
  delete globalThis.kibotoUser;
  state.latestStats = null;
});

// waits without moving the clock (vi.waitFor moves a faked one)
const until = async (ok) => {
  for (let i = 0; i < 100 && !ok(); i += 1) await new Promise((r) => setTimeout(r, 5));
  expect(ok()).toBe(true);
};
// a live update, as the bus hands it on (the bus waits for an animation frame; this does not)
const update = () => KibotoEventBus.dispatchEvent(new CustomEvent('stats:updated', { detail: state.latestStats }));
const win = () => /** @type {HTMLElement} */ (document.getElementById(app.WIN_ID));
const real = () => /** @type {HTMLImageElement | null} */ (win()?.querySelector('.fsapp-real') || null);
// the Look gallery's pictures (fpstyle-a: they took the place of the page list's)
const thumbs = () => /** @type {HTMLImageElement[]} */ ([...win().querySelectorAll('.fsapp-look-img')]);

describe('one page order for the device, the app and its preview', () => {
  it('orders and switches pages as the server does, for any saved order', () => {
    expect(TABLE.pages).toEqual(app.PAGES);
    for (const { cfg, order, shown, off } of TABLE.cases) {
      expect(app.pageOrder(cfg), JSON.stringify(cfg)).toEqual(order);
      expect(app.shownPages(cfg), JSON.stringify(cfg)).toEqual(shown);
      expect(app.pagesOff(cfg), JSON.stringify(cfg)).toEqual(off);
      expect(app.pageRows(cfg).map((r) => r.id)).toEqual(order);
      expect(
        app
          .pageRows(cfg)
          .filter((r) => r.on)
          .map((r) => app.PAGES.indexOf(r.id))
      ).toEqual(shown.length === order.filter((p) => !off.includes(p)).length ? shown : []);
    }
  });

  it('numbers the web screen’s dots in the order the pages turn, with a dot for the clock page', () => {
    drawDots(document, [3, 0, 4]);
    const dots = [...document.querySelectorAll('#lcd-page-dots .lcd-dot')].map((d) => {
      const dot = /** @type {HTMLElement} */ (d);
      return dot.hidden ? '-' : `${dot.dataset.page}:${dot.textContent}`;
    });
    expect(dots).toEqual(['-', '-', '3:1', '0:2', '4:3']);
    drawDots(document, null); // no list yet: every dot as it is
    expect(document.querySelectorAll('#lcd-page-dots .lcd-dot[hidden]')).toHaveLength(0);
  });
});

describe('Showing now is the device’s frame where the device draws it itself', () => {
  it('shows the frame of the page on the screen, at the screen’s size, and each look’s picture', async () => {
    app.openFrontScreenApp();
    await until(() => !!real());
    const img = /** @type {HTMLImageElement} */ (real());
    expect([img.width, img.height]).toEqual([app.SCREEN_W, app.SCREEN_H]);
    expect([app.SCREEN_W, app.SCREEN_H]).toEqual([640, 172]);
    expect(img.getAttribute('src')).toBe(`/api/lcd/preview.png?page=0&v=${AT}`);
    expect(img.alt).toBe('Overview · page 2 of 4 · next page in 6 s');
    expect(document.getElementById('screen')?.closest('.fsapp')).toBeNull(); // the web copy stays home
    expect(win().querySelector('[data-fsapp-frame]')?.classList.contains('is-real')).toBe(true);
    // the page chips in the server's order; the gallery: each look's own picture of the overview
    const rows = [...win().querySelectorAll('.fsapp-pg')].map((li) => /** @type {HTMLElement} */ (li).dataset.page);
    expect(rows).toEqual(['network', 'overview', 'drives', 'copy', 'clock']);
    expect(thumbs().map((t) => t.getAttribute('src'))).toEqual(
      app.LOOKS.map((look) => `/api/lcd/preview.png?page=0&look=${look}&v=${Math.floor(AT / 10000)}.0`)
    );
    expect(thumbs().every((t) => t.width === 640 && t.height === 172)).toBe(true);
  });

  it('asks for a new frame at most once a second, at once when the page turns', async () => {
    app.openFrontScreenApp();
    await until(() => !!real());
    const first = real()?.getAttribute('src');
    const kept = thumbs()[0];
    vi.setSystemTime(AT + 400);
    update();
    expect(real()?.getAttribute('src')).toBe(first);
    expect(thumbs()[0]).toBe(kept); // the list is drawn again; its pictures are kept
    vi.setSystemTime(AT + 1200);
    update();
    expect(real()?.getAttribute('src')).toBe(`/api/lcd/preview.png?page=0&v=${AT + 1200}`);
    vi.setSystemTime(AT + 1300);
    state.latestStats = { ...STATS(), lcd: { ...STATS().lcd, page: 3 } };
    update();
    expect(real()?.getAttribute('src')).toBe(`/api/lcd/preview.png?page=3&v=${AT + 1300}`);
    expect(win().querySelector('.fsapp-pg.is-now')?.getAttribute('data-page')).toBe('copy');
    // a change of the screen's colours asks for every picture again
    const before = thumbs()[0].getAttribute('src');
    KibotoEventBus.emit('lcd_theme:changed', {});
    update();
    expect(thumbs()[0].getAttribute('src')).not.toBe(before);
  });

  it('keeps the web copy where a browser draws the screen', async () => {
    renderer = 'chromium';
    app.openFrontScreenApp();
    await until(() => win()?.querySelectorAll('.fsapp-pg').length === 5);
    await until(() => vi.mocked(api.get).mock.calls.some(([u]) => u === '/api/lcd_status'));
    await new Promise((r) => setTimeout(r, 10));
    expect(app.realFrame()).toBe(false);
    expect(real()).toBeNull();
    // the gallery still shows each look as Kiboto draws it, and says this screen shows Cards for the others
    expect(thumbs()).toHaveLength(app.LOOKS.length);
    expect(/** @type {HTMLElement} */ (win().querySelector('[data-fsapp-looks-browser]')).hidden).toBe(false);
    expect(document.getElementById('screen')?.closest('.fsapp-fit')).not.toBeNull();
    expect(app.drawFrame(win())).toBe(false);
  });
});

describe('Settings › Hardware & power has no status line at its top', () => {
  it('leaves the Overview’s line on the Overview', () => {
    document.body.innerHTML = `<div id="mgmt-content-pane"></div>
      <button class="mgmt-home-row" data-home-group="hardware"><span class="mgmt-home-row-line">UPS 100 % · Quiet · 34 °C</span></button>
      <button class="mgmt-home-row" data-home-group="storage"><span class="mgmt-home-row-line">3 of 8 TB used</span></button>
      <div class="mgmt-sidebar-item" id="g-hw" data-settings-group="hardware"></div>
      <div class="mgmt-sidebar-item" id="g-st" data-settings-group="storage"></div>
      <a id="entry"></a>`;
    const entry = /** @type {Element} */ (document.getElementById('entry'));
    expect(NO_PAGE_LINE.has('hardware')).toBe(true);
    const head = syncPageHead(entry, document.getElementById('g-hw'), false);
    const line = /** @type {HTMLElement} */ (head?.querySelector('.mgmt-page-line'));
    expect(line.hidden).toBe(true);
    expect(line.textContent).toBe('');
    syncPageHead(entry, document.getElementById('g-st'), false);
    expect(line.hidden).toBe(false);
    expect(line.textContent).toBe('3 of 8 TB used');
  });
});
