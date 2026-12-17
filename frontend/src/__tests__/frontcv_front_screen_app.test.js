/**
 * Front screen (frontcv-a): the app built to the FrontScreen board. It shows the live screen with
 * previous / pause / next, the pages with a Show switch and an order, the screen's on/off, brightness,
 * night, page speed, style, colours and "Warnings jump to the front"; it holds the Hardware page's
 * front light and copy button sections while it is open; old links and Settings search land in it.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const ensureManagementDomMock = vi.hoisted(() => vi.fn(() => Promise.resolve()));
vi.mock('../management-dom.js', async (importOriginal) => ({
  ...(await importOriginal()),
  ensureManagementDom: ensureManagementDomMock,
}));
vi.mock('../components/management.js', async (importOriginal) => ({
  ...(await importOriginal()),
  prepareHardwarePage: vi.fn(),
}));
vi.mock('../components/management/network.js', () => ({ fetchAndRenderCopyHistory: vi.fn() }));
vi.mock('../components/lcd-splash-card.js', () => ({ renderLcdSplashCard: vi.fn() }));

import { api } from '../api.js';
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';
import { DockManager } from '../components/dock/dock-manager.js';
import * as app from '../components/front-screen-app.js';
import { drawHold, dayWords, CLOCK_PAGE } from '../components/lcd-hold.js';
import { renderFrontPanel } from '../components/front-panel.js';
import { frontScreenHere, FRONT_SCREEN_PANE } from '../components/management.js';
import { mayFind } from '../components/settings-search/settings-index.js';
import { updateLcdPages } from '../components/dashboard.js';

const ADMIN = { scopes: ['*'] };
const VIEWER = { scopes: ['hardware:read', 'system:view'] };
const STATS = () => ({
  name: 'Kiboto',
  hostname: 'kiboto.local',
  status: 'OK',
  disks: [{ temp: 34 }, { temp: 38 }],
  net: { rx: '48 MB/s' },
  storage: { pct: 62 },
  copy_state: { active: true, progress: { percent: 62 } },
  hardware: { has_lcd: true, has_mcu: true },
  peripherals: { fb_active: true, led_ready: true },
  media_slots: { sd: { dev: 'sdb' } },
  lcd: { page: 0, pages: [0, 1, 2, 3], cycle_seconds: 10, next_in: 6, held: '' },
});
const CFG = {
  power: true,
  brightness: 80,
  night_mode: true,
  night_start: '22:00',
  night_end: '07:00',
  night_brightness: 15,
  page_order: ['overview', 'drives', 'network', 'copy', 'clock'],
  pages_off: ['clock'],
  warnings_front: false,
  cycle_seconds: 10,
};

function page() {
  document.body.innerHTML = `
    <span id="clock">14:20</span>
    <div id="console-window"><div id="screen"><div id="lcd-page-dots">${[0, 1, 2, 3]
      .map((i) => `<span class="lcd-dot" data-page="${i}"></span>`)
      .join('')}</div><div id="lcd-viewport">${[0, 1, 2, 3]
      .map((i) => `<div class="lcd-page" id="lcd-page-${i}" data-page-index="${i}"></div>`)
      .join('')}</div></div></div>
    <div id="mgmt-sec-hardware">
      <button class="mgmt-inner-tab" id="mgmt-tab-hw-led" data-tab-target="mgmt-pane-hardware-led" hidden data-in-app></button>
      <button class="mgmt-inner-tab" id="mgmt-tab-hw-fans" data-tab-target="mgmt-pane-hardware-fans" hidden></button>
      <div id="mgmt-pane-hardware-led" class="mgmt-tab-pane" style="display: none;"><button id="led-on">On</button></div>
      <div id="mgmt-pane-hardware-lcd" class="mgmt-tab-pane" style="display: none;"><section id="lcd-splash-card" class="sec-advisor-card fw-card" data-admin-only hidden></section></div>
      <div id="mgmt-pane-hardware-copy" class="mgmt-tab-pane" style="display: none;"></div>
      <div id="mgmt-pane-copy" class="mgmt-tab-pane" style="display: none;"></div>
    </div>`;
}

let get;
let post;
beforeEach(() => {
  page();
  state.latestStats = STATS();
  globalThis.kibotoUser = ADMIN;
  DockManager.windows = {};
  get = vi
    .spyOn(api, 'get')
    .mockImplementation(async (url) => (url === '/api/screen' ? { ...CFG } : { brightness_possible: true }));
  post = vi
    .spyOn(api, 'post')
    .mockImplementation(async (url, body) =>
      url === '/api/screen' ? { ...CFG, ...body } : { status: 'ok', ...STATS().lcd, ...body }
    );
});
afterEach(() => {
  ensureManagementDomMock.mockImplementation(() => Promise.resolve());
  app._resetFrontScreenAppForTesting();
  vi.restoreAllMocks();
  delete globalThis.kibotoUser;
  state.latestStats = null;
});

const win = () => /** @type {HTMLElement} */ (document.getElementById(app.WIN_ID));
const q = (/** @type {string} */ sel) => /** @type {HTMLInputElement} */ (win().querySelector(sel));
async function opened(opts = {}) {
  app.openFrontScreenApp(opts);
  await vi.waitFor(() => expect(q('#fsapp-power').checked).toBe(true));
  return win();
}

describe('Front screen: the window as the board draws it', () => {
  it('opens with the live screen, the line, the pages and the screen’s settings', async () => {
    const w = await opened();
    expect(w.classList.contains('open')).toBe(true);
    expect(DockManager.windows.console.el).toBe(w);
    expect(document.getElementById('screen')?.closest('.fsapp-fit')).not.toBeNull(); // the screen itself
    expect(w.querySelector('[data-fsapp-now]')?.textContent).toBe('Overview · page 1 of 4 · next page in 6 s');
    expect(w.querySelector('[data-fsapp-pill]')?.textContent).toBe('Screen on · 80 %');
    expect(q('#fsapp-bri').value).toBe('80');
    expect(q('#fsapp-night').checked).toBe(true);
    expect(w.querySelector('[data-fsapp-night-text]')?.textContent).toBe(
      '22:00 to 07:00, to 15 %. The clock page shows then.'
    );
    expect(/** @type {HTMLSelectElement} */ (w.querySelector('#fsapp-speed')).value).toBe('10');
    const rows = [...w.querySelectorAll('.fsapp-pg')].map((li) => [
      /** @type {HTMLElement} */ (li).dataset.page,
      /** @type {HTMLInputElement} */ (li.querySelector('[data-fsapp-show]')).checked,
    ]);
    expect(rows).toEqual([
      ['overview', true],
      ['drives', true],
      ['network', true],
      ['copy', true],
      ['clock', false],
    ]);
    expect(w.querySelector('.fsapp-pg.is-now')?.getAttribute('data-page')).toBe('overview');
    expect([...w.querySelectorAll('.fsapp-tab')].filter((t) => !(/** @type {HTMLElement} */ (t).hidden))).toHaveLength(
      3
    );
  });

  it('says what holds the screen, and the pause', () => {
    const s = STATS();
    expect(app.nowLine({ ...s, lcd: { ...s.lcd, held: 'night', page: 4 } }, CFG)).toBe('Clock · at night, until 07:00');
    expect(app.nowLine({ ...s, lcd: { ...s.lcd, held: 'warning' } }, CFG)).toBe(
      'Overview · held for a warning until someone looks'
    );
    expect(app.nowLine({ ...s, lcd: { ...s.lcd, next_in: 600 } }, CFG)).toBe('Overview · page 1 of 4 · Paused');
    expect(app.nowLine({ ...s, lcd: { page: 2, pages: [0, 2], cycle_seconds: 0 } }, CFG)).toBe('Network · page 2 of 2');
  });

  it('saves the screen’s switches, the page list and the page speed; a refusal puts it back', async () => {
    const w = await opened();
    const flip = (/** @type {string} */ sel, on) => {
      const el = q(sel);
      el.checked = on;
      el.dispatchEvent(new Event('change', { bubbles: true }));
    };
    flip('#fsapp-warn', true);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/screen', { warnings_front: true }));
    flip('[data-fsapp-show="clock"]', true);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/screen', { pages_off: [] }));
    flip('#fsapp-night', false);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/screen', { night_mode: false }));
    const speed = /** @type {HTMLSelectElement} */ (w.querySelector('#fsapp-speed'));
    speed.value = '30';
    speed.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/lcd/page', { cycle_seconds: 30 }));
    post.mockRejectedValueOnce(new Error('no right'));
    flip('#fsapp-power', false);
    await vi.waitFor(() => expect(q('#fsapp-power').checked).toBe(true));
  });

  it('clicking a page in Pages shows that page on the screen now; a page that is off cannot (15 Dec)', async () => {
    const w = await opened();
    const show = /** @type {HTMLButtonElement} */ (w.querySelector('[data-page="drives"] [data-fsapp="show"]'));
    expect(show.getAttribute('aria-label')).toMatch(/Drives/);
    show.click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/lcd/page', { page: 1 }));
    const off = /** @type {HTMLButtonElement} */ (w.querySelector('.fsapp-pg.is-off [data-fsapp="show"]'));
    if (off) expect(off.disabled).toBe(true);
  });

  it('turns and pauses the page from the app', async () => {
    const w = await opened();
    /** @type {HTMLElement} */ (w.querySelector('[data-fsapp="next"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/lcd/page', { page: 1 }));
    /** @type {HTMLElement} */ (w.querySelector('[data-fsapp="prev"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/lcd/page', { page: 0 })); // back from page 1
    /** @type {HTMLElement} */ (w.querySelector('[data-fsapp="hold"]')).click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/lcd/page', { hold: true }));
    await new Promise((r) => setTimeout(r, 0)); // the answer to the pause is in
    state.latestStats = { ...STATS(), lcd: { ...STATS().lcd, next_in: 600 } };
    KibotoEventBus.emit('stats:updated', state.latestStats);
    await vi.waitFor(() => expect(w.querySelector('[data-fsapp="hold"]')?.getAttribute('aria-pressed')).toBe('true'));
    expect(w.querySelector('[data-fsapp-now]')?.textContent).toBe('Overview · page 1 of 4 · Paused');
    expect(app.stepPage(1, { page: 3, pages: [0, 3] })).toBe(0);
    expect(app.stepPage(-1, {})).toBe(3);
  });

  it('changes the order by drag or with the arrow keys on a handle', async () => {
    expect(app.movedOrder(['a', 'b', 'c', 'd'], 'a', 'c')).toEqual(['b', 'c', 'a', 'd']);
    expect(app.movedOrder(['a', 'b', 'c', 'd'], 'd', 'b')).toEqual(['a', 'd', 'b', 'c']);
    const w = await opened();
    const grip = /** @type {HTMLElement} */ (w.querySelector('.fsapp-pg[data-page="drives"] .fsapp-grip'));
    grip.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/screen', {
        page_order: ['drives', 'overview', 'network', 'copy', 'clock'],
      })
    );
    const list = /** @type {HTMLElement} */ (w.querySelector('[data-fsapp-pages]'));
    const from = /** @type {HTMLElement} */ (w.querySelector('.fsapp-pg[data-page="clock"]'));
    const to = /** @type {HTMLElement} */ (w.querySelector('.fsapp-pg[data-page="network"]'));
    from.dispatchEvent(new Event('dragstart', { bubbles: true }));
    const over = new Event('dragover', { bubbles: true, cancelable: true });
    list.dispatchEvent(over);
    expect(over.defaultPrevented).toBe(true);
    to.dispatchEvent(new Event('drop', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/screen', {
        page_order: ['drives', 'overview', 'clock', 'network', 'copy'],
      })
    );
    from.dispatchEvent(new Event('dragend', { bubbles: true }));
  });

  it('shows the controls off to people who may not change the screen', async () => {
    globalThis.kibotoUser = VIEWER;
    const w = await opened();
    expect(q('#fsapp-power').disabled).toBe(true);
    expect(q('#fsapp-bri').disabled).toBe(true);
    expect(/** @type {HTMLButtonElement} */ (w.querySelector('[data-fsapp="next"]')).disabled).toBe(true);
    expect(/** @type {HTMLInputElement} */ (w.querySelector('[data-fsapp-show]')).disabled).toBe(true);
    expect(app.mayChange({ scopes: ['system:config'] })).toBe(true);
    expect(app.mayChange(undefined)).toBe(false);
  });

  it('says so when the brightness cannot be changed here', async () => {
    get.mockImplementation(async (url) => (url === '/api/screen' ? { ...CFG } : { brightness_possible: false }));
    const w = await opened();
    await vi.waitFor(() => expect(q('#fsapp-bri').disabled).toBe(true));
    expect(/** @type {HTMLElement} */ (w.querySelector('[data-fsapp-bri-no]')).hidden).toBe(false);
  });
});

describe('Front screen holds the front light and the copy button', () => {
  it('moves the Hardware page’s sections in for their tab and puts them back on close', async () => {
    const w = await opened({ pane: 'mgmt-pane-hardware-led' });
    expect(w.dataset.tab).toBe('light');
    await vi.waitFor(() => expect(document.getElementById('led-on')?.closest('#fsapp-pane-light')).not.toBeNull());
    app.showTab('copy');
    await vi.waitFor(() =>
      expect(document.getElementById('mgmt-pane-copy')?.closest('#fsapp-pane-copy')).not.toBeNull()
    );
    expect(document.getElementById('mgmt-pane-hardware-copy')?.closest('#fsapp-pane-copy')).not.toBeNull();
    app.showTab('screen');
    const more = /** @type {HTMLDetailsElement} */ (w.querySelector('[data-fsapp-more]'));
    more.open = true;
    more.dispatchEvent(new Event('toggle'));
    await vi.waitFor(() =>
      expect(document.getElementById('mgmt-pane-hardware-lcd')?.closest('.fsapp-more')).not.toBeNull()
    );
    // Start-up and shutdown animation sits directly on the Screen tab, outside <details class="fsapp-more">
    const splashCard = document.getElementById('lcd-splash-card');
    expect(splashCard?.closest('#fsapp-pane-screen')).not.toBeNull();
    expect(splashCard?.closest('[data-fsapp-slot="splash"]')).not.toBeNull();
    expect(splashCard?.closest('.fsapp-more')).toBeNull();
    const pagesSec = /** @type {HTMLElement} */ (w.querySelector('.fsapp-pages-sec'));
    const splashSlot = /** @type {HTMLElement} */ (w.querySelector('[data-fsapp-slot="splash"]'));
    expect(pagesSec.compareDocumentPosition(splashSlot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(splashSlot.compareDocumentPosition(more) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    /** @type {HTMLElement} */ (w.querySelector('[data-fsw="close"]')).click();
    expect(document.getElementById(app.WIN_ID)).toBeNull();
    for (const id of ['mgmt-pane-hardware-led', 'mgmt-pane-hardware-lcd', 'mgmt-pane-copy'])
      expect(document.getElementById(id)?.parentElement?.id).toBe('mgmt-sec-hardware');
    expect(document.getElementById('lcd-splash-card')?.parentElement?.id).toBe('mgmt-pane-hardware-lcd');
    expect(document.getElementById('mgmt-pane-hardware-led')?.style.display).toBe('none');
    expect(document.getElementById('screen')?.parentElement?.id).toBe('console-window');
  });

  it('does not orphan lcd-splash-card when Front Panel closes while ensureManagementDom is pending', async () => {
    const pane = /** @type {HTMLElement} */ (document.getElementById('mgmt-pane-hardware-lcd'));
    const splash = /** @type {HTMLElement} */ (document.getElementById('lcd-splash-card'));
    splash.remove();

    /** @type {() => void} */
    let finishDom = () => {};
    ensureManagementDomMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finishDom = () => {
            pane.append(splash);
            resolve();
          };
        })
    );

    ensureManagementDomMock.mockClear();
    const w = await opened();
    await vi.waitFor(() => expect(ensureManagementDomMock).toHaveBeenCalled());
    /** @type {HTMLElement} */ (w.querySelector('[data-fsw="close"]')).click();
    expect(document.getElementById(app.WIN_ID)).toBeNull();

    finishDom();
    await new Promise((r) => setTimeout(r, 0));
    expect(document.getElementById('lcd-splash-card')?.parentElement?.id).toBe('mgmt-pane-hardware-lcd');
    expect(w.contains(splash)).toBe(false);
  });

  it('offers a tab only for what the machine has; the arrow keys move between tabs', async () => {
    state.latestStats = { ...STATS(), media_slots: {}, hardware: { has_lcd: true } };
    expect(app.tabsFor()).toEqual(['screen', 'light']);
    expect(app.tabsFor({ hardware: { has_lcd: true } })).toEqual(['screen']);
    const w = await opened({ tab: 'copy' });
    expect(w.dataset.tab).toBe('screen'); // not on this machine
    w.querySelector('.fsapp-tabs')?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    expect(w.dataset.tab).toBe('light');
    expect(/** @type {HTMLElement} */ (w.querySelector('#fsapp-tab-copy')).hidden).toBe(true);
  });

  it('knows which old addresses are its tabs', () => {
    expect(app.tabForPane('mgmt-pane-hardware-led')).toBe('light');
    for (const p of ['mgmt-pane-hardware-copy', 'mgmt-pane-copy', 'mgmt-sec-copy', 'mgmt-sec-ingest'])
      expect(app.tabForPane(p)).toBe('copy');
    expect(app.tabForPane('mgmt-pane-hardware-lcd')).toBe('screen');
    expect(FRONT_SCREEN_PANE.test('mgmt-pane-hardware-fans')).toBe(false);
    expect(frontScreenHere({ peripherals: { fb_active: true } })).toBe(true);
    expect(frontScreenHere({ hardware: { has_mcu: true } })).toBe(false); // a light alone: Settings keeps it
  });
});

describe('Settings › Hardware links to the app, and search still finds what moved', () => {
  it('leaves a link on the Hardware page on a machine with a front screen', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ power: 'on' });
    const mount = document.createElement('section');
    document.body.append(mount);
    await renderFrontPanel(mount, STATS());
    const open = /** @type {HTMLElement} */ (mount.querySelector('[data-open-front-screen]'));
    expect(mount.textContent).toContain('The screen, the front light and the copy button are set in Front Panel.');
    open.click();
    await vi.waitFor(() => expect(document.getElementById(app.WIN_ID)?.classList.contains('open')).toBe(true));
    await renderFrontPanel(mount, { hardware: { has_mcu: true } });
    expect(mount.querySelector('[data-open-front-screen]')).toBeNull();
  });

  it('finds a setting of a tab the app holds, not one this machine lacks', () => {
    const item = /** @type {any} */ ({ flags: 4, pane: 'mgmt-pane-hardware-led' });
    expect(mayFind(item, ADMIN)).toBe(true);
    expect(mayFind({ ...item, pane: 'mgmt-pane-hardware-fans' }, ADMIN)).toBe(false);
  });
});

describe('The screen’s clock page, its dots and a held warning (lcd-hold.js)', () => {
  it('draws the clock page at night and hides the dots of pages that do not turn', () => {
    const now = new Date(2026, 11, 13, 23, 5);
    const out = drawHold({ lcd: { page: CLOCK_PAGE, pages: [0, 2, 4] } }, document, now);
    expect(out).toEqual({ clock: true, warning: false });
    const clock = /** @type {HTMLElement} */ (document.getElementById('lcd-page-4'));
    expect(clock.classList.contains('active')).toBe(true);
    expect(document.getElementById('lcd-page-0')?.classList.contains('active')).toBe(false);
    expect(clock.querySelector('.lcd-clock-time')?.textContent).toBe('14:20');
    expect(clock.querySelector('.lcd-clock-day')?.textContent).toBe(dayWords(now));
    expect(document.getElementById('screen')?.classList.contains('lcd-at-clock')).toBe(true);
    // a dot for each page that turns, in its order and numbered so, as the device draws them (fpfix-a)
    const dots = [...document.querySelectorAll('.lcd-dot')].map((d) => {
      const dot = /** @type {HTMLElement} */ (d);
      return dot.hidden ? `(${dot.dataset.page})` : `${dot.dataset.page}:${dot.textContent}`;
    });
    expect(dots).toEqual(['(1)', '(3)', '0:1', '2:2', '4:3']);
    drawHold({ lcd: { page: 1 } }, document, now);
    expect(clock.classList.contains('active')).toBe(false);
  });

  it('shows a held warning until it lets go', () => {
    drawHold({ lcd: { page: 0, held: 'warning', warning: 'Drive 2 is failing' } });
    expect(document.getElementById('lcd-held-warning')?.textContent).toBe('Drive 2 is failing');
    expect(document.getElementById('screen')?.classList.contains('lcd-has-warning')).toBe(true);
    expect(drawHold({ lcd: { page: 0 } }).warning).toBe(false);
    expect(document.getElementById('lcd-held-warning')).toBeNull();
    expect(dayWords(new Date(2026, 11, 13), 'en')).toMatch(/Sun/);
    expect(dayWords(new Date(2026, 11, 13), 'not a language!')).toBeTruthy();
  });
});

describe('The page lets a held warning go once someone looks, and keeps the app’s preview live', () => {
  it('tells the server once per warning while the bell is open', async () => {
    const panel = document.createElement('div');
    panel.id = 'notif-center-panel';
    document.body.append(panel);
    const s = { ...STATS(), lcd: { page: 0, pages: [0, 1], held: 'warning', warning: 'Drive 2 is failing' } };
    updateLcdPages(s);
    expect(post).not.toHaveBeenCalledWith('/api/screen/seen', {}); // the bell is closed
    vi.spyOn(panel, 'getClientRects').mockReturnValue(/** @type {any} */ ([{}]));
    updateLcdPages(s);
    updateLcdPages(s);
    expect(post.mock.calls.filter((c) => c[0] === '/api/screen/seen')).toHaveLength(1);
  });

  it('draws the screen’s pages while the app shows it', async () => {
    await opened();
    updateLcdPages({ ...STATS(), lcd: { page: CLOCK_PAGE, pages: [0, CLOCK_PAGE] } });
    await vi.waitFor(() => expect(document.getElementById('lcd-page-4')?.classList.contains('active')).toBe(true));
  });
});

describe('Front screen follow-up (frontcv-b): turn off when idle, colours same as Appearance', () => {
  const select = (/** @type {string} */ sel, value) => {
    const el = /** @type {HTMLSelectElement} */ (win().querySelector(sel));
    el.value = value;
    el.dispatchEvent(new Event('change', { bubbles: true }));
    return el;
  };

  it('offers Off and three idle times, shows the saved one and saves a choice', async () => {
    get.mockImplementation(async (url) =>
      url === '/api/screen' ? { ...CFG, idle_off: 1800 } : { brightness_possible: true }
    );
    const w = await opened();
    const idle = /** @type {HTMLSelectElement} */ (w.querySelector('#fsapp-idle'));
    expect([...idle.options].map((o) => [o.value, o.textContent])).toEqual([
      ['0', 'Off'],
      ['600', 'After 10 minutes'],
      ['1800', 'After 30 minutes'],
      ['3600', 'After 1 hour'],
    ]);
    await vi.waitFor(() => expect(idle.value).toBe('1800'));
    select('#fsapp-idle', '600');
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/screen', { idle_off: 600 }));
    globalThis.kibotoUser = VIEWER;
    await app.saveScreen({});
    expect(idle.disabled).toBe(true);
  });

  it('says the screen is off while idle and darkens the preview', async () => {
    const w = await opened();
    state.latestStats = { ...STATS(), lcd: { ...STATS().lcd, asleep: true } };
    KibotoEventBus.emit('stats:updated', state.latestStats);
    await vi.waitFor(() => expect(w.querySelector('[data-fsapp-now]')?.textContent).toBe('Overview · off while idle'));
    expect(w.querySelector('[data-fsapp-pill]')?.textContent).toBe('Screen: off while idle');
    const frame = /** @type {HTMLElement} */ (w.querySelector('[data-fsapp-frame]'));
    expect(frame.classList.contains('is-asleep')).toBe(true);
    expect(frame.dataset.asleep).toBe('off while idle');
    drawHold(state.latestStats);
    expect(document.getElementById('screen')?.classList.contains('lcd-asleep')).toBe(true);
    drawHold(STATS());
    expect(document.getElementById('screen')?.classList.contains('lcd-asleep')).toBe(false);
  });

  it('offers Same as Appearance first and saves it without touching the own accent', async () => {
    get.mockImplementation(async (url) =>
      url === '/api/screen'
        ? { ...CFG }
        : url === '/api/system/client-preferences'
          ? { preferences: { lcd_theme: 'amber', lcd_custom_accent: '#112233' } }
          : { brightness_possible: true }
    );
    post.mockImplementation(async (url, body) =>
      url === '/api/system/client-preferences' ? { preferences: { lcd_custom_accent: '#112233', ...body } } : {}
    );
    const w = await opened();
    const colours = /** @type {HTMLSelectElement} */ (w.querySelector('#fsapp-colours'));
    expect(colours.options[0].value).toBe(app.SAME_LOOK);
    expect(colours.options[0].textContent).toBe('Same as Appearance');
    await vi.waitFor(() => expect(colours.value).toBe('amber'));
    select('#fsapp-colours', app.SAME_LOOK);
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/system/client-preferences', { lcd_theme: 'appearance' })
    );
    expect(colours.value).toBe(app.SAME_LOOK);
    select('#fsapp-colours', 'emerald'); // back to a screen theme: the household's own accent comes back
    await vi.waitFor(() =>
      expect(post).toHaveBeenCalledWith('/api/system/client-preferences', {
        lcd_theme: 'emerald',
        lcd_custom_accent: '#112233',
        lcd_text_clarity: 'true',
      })
    );
    expect(state.lcdTheme).toBe('emerald');
    post.mockRejectedValueOnce(new Error('no right'));
    await app.saveColours(app.SAME_LOOK);
    expect(colours.value).toBe('emerald');
  });

  it('shows the first administrator’s look the server sends, on the preview and the screen', async () => {
    const look = { lcd_theme: 'sapphire', lcd_custom_accent: '#64bdf8', lcd_look: 'appearance' };
    const s = { ...STATS(), client_preferences: look };
    expect(app.colourChoice(s, {})).toBe(app.SAME_LOOK);
    expect(app.colourChoice({}, { lcd_theme: 'crimson' })).toBe('crimson');
    expect(app.colourChoice({}, { lcd_theme: 'bogus' })).toBe('cyber');
    expect(app.followLook(STATS())).toBe(false); // not chosen
    expect(app.followLook(s)).toBe(true);
    await vi.waitFor(() => expect(state.lcdTheme).toBe('sapphire'));
    expect(state.lcdCustomAccent).toBe('#64bdf8');
    expect(document.getElementById('screen')?.classList.contains('lcd-theme-sapphire')).toBe(true);
    expect(app.followLook(s)).toBe(false); // already shown
    const { applyLcdTheme } = await import('../components/desktop-theme.js');
    state.latestStats = {
      ...STATS(),
      client_preferences: { ...look, lcd_theme: 'light', lcd_custom_accent: '#557b30' },
    };
    applyLcdTheme('appearance', '#000000', true); // a saved "appearance" never becomes a theme name
    expect(state.lcdTheme).toBe('light');
    expect(state.lcdCustomAccent).toBe('#557b30');
    state.latestStats = STATS();
    applyLcdTheme('appearance', '', true);
    expect(state.lcdTheme).toBe('cyber');
  });
});

describe('Front panel (frontcv-c): the name, the Dock and the Hardware panel', () => {
  it('is called Front panel in its title bar, its heading and the dock, under its old ids', async () => {
    const w = await opened();
    expect(w.querySelector('.os-window-title')?.textContent).toBe('Front Panel');
    expect(w.querySelector('#fsapp-title')?.textContent).toBe('Front Panel');
    expect(app.WIN_ID).toBe('fsapp-window'); // saved windows, pins and links still find it
    expect(app.DOCK_ID).toBe('console');
    expect(DockManager.windows.console.title).toBe('Front Panel');
  });

  it('comes back from the Dock after its own minimize button, in front', async () => {
    document.head.innerHTML = '<style>.fsapp { display: none; }</style>'; // its sheet hides it until opened
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="os-dock-container"><div id="os-dock" class="os-dock"></div></div>'
    );
    const w = await opened();
    expect(getComputedStyle(w).display).not.toBe('none');
    /** @type {HTMLElement} */ (w.querySelector('[data-fsw="min"]')).click();
    expect(getComputedStyle(w).display).toBe('none');
    expect(DockManager.windows.console.minimized).toBe(true);
    const item = /** @type {HTMLElement} */ (document.querySelector('#os-dock .dock-item[data-window-id="console"]'));
    item.click();
    expect(DockManager.windows.console.minimized).toBe(false);
    expect(getComputedStyle(w).display).not.toBe('none');
    expect(w.classList.contains('open')).toBe(true);
    expect(DockManager.activeId).toBe('console');
    document.head.innerHTML = '';
  });

  it('wires the copy button on a phone when its tab opens, once per page, with the real state', async () => {
    const settings = await import('../components/settings.js');
    settings._resetSettingsInitForTesting();
    const init = vi.spyOn(settings, 'initSettingsOnce');
    KibotoEventBus.emit('session:user', { username: 'sam', role: 'admin', scopes: ['*'] });
    document.body.classList.add('phone-shell'); // the phone layout never loads settings.js while idle
    document.getElementById('mgmt-pane-hardware-copy')?.insertAdjacentHTML(
      'beforeend',
      `<input type="checkbox" id="btn-copy-toggle"><span id="btn-copy-status-text"></span>
       <span id="media-slot-info-badge"></span>
       <div id="btn-copy-options" data-copy-options><input type="checkbox" id="btn-copy-exif"></div>`
    );
    get.mockImplementation(async (/** @type {string} */ url) =>
      url === '/api/buttons' ? { enabled: true, use_exif: true } : url === '/api/screen' ? { ...CFG } : {}
    );
    state.latestStats.media_slots = { sd: { dev: 'sdb', size: 64e9 } }; // read before the slot was on the page
    const w = await opened({ tab: 'copy' });
    await vi.waitFor(() => expect(q('#btn-copy-toggle').checked).toBe(true));
    await vi.waitFor(() => expect(document.getElementById('media-slot-info-badge')?.textContent).toBe('SD: 64.0 GB'));
    expect(document.getElementById('btn-copy-status-text')?.textContent).toBe('On');
    expect(q('#btn-copy-options').hasAttribute('inert')).toBe(false);
    const reads = get.mock.calls.filter(([url]) => url === '/api/buttons').length;
    app.showTab('light', w);
    app.showTab('copy', w);
    await vi.waitFor(() => expect(init).toHaveBeenCalledTimes(2)); // the copy tab already holds its sections
    expect(init.mock.results.map((r) => r.value)).toEqual([true, false]);
    expect(get.mock.calls.filter(([url]) => url === '/api/buttons')).toHaveLength(reads);
    document.body.classList.remove('phone-shell');
  });

  it('wires the Hardware panel’s light and copy sections the same way', async () => {
    const settings = await import('../components/settings.js');
    settings._resetSettingsInitForTesting();
    const init = vi.spyOn(settings, 'initSettingsOnce');
    const hw = await import('../components/hardware-drawer.js');
    await hw.openHardwareDrawer(['cooling'], null, true);
    expect(init).not.toHaveBeenCalled(); // the fans need nothing from it
    hw.closeHardwareDrawer();
    await hw.openHardwareDrawer(['lights', 'copies'], 'copies', true);
    expect(init).toHaveBeenCalledTimes(1);
    expect(init.mock.results[0].value).toBe(true);
    hw.closeHardwareDrawer();
  });

  it('takes its sections back from the Hardware panel, and the panel gives them back to it', async () => {
    const hw = await import('../components/hardware-drawer.js');
    const copy = () => document.getElementById('mgmt-pane-hardware-copy');
    // the panel opened while the app shows the Copy button tab: closing it puts them back in the app
    const w = await opened({ tab: 'copy' });
    await vi.waitFor(() => expect(copy()?.closest('#fsapp-pane-copy')).not.toBeNull());
    await hw.openHardwareDrawer(['copies'], null, true);
    expect(copy()?.closest('#hw-drawer')).not.toBeNull();
    hw.closeHardwareDrawer();
    expect(copy()?.closest('#fsapp-pane-copy')).not.toBeNull();
    // the panel holds them when the app asks for them: it closes first, so one place has them
    app._resetFrontScreenAppForTesting();
    w.remove();
    await hw.openHardwareDrawer(['lights', 'copies'], 'copies', true);
    expect(copy()?.closest('#hw-drawer')).not.toBeNull();
    await app.movePanes('copy', await opened({ tab: 'screen' }));
    expect(hw.isOpen()).toBe(false);
    expect(copy()?.closest('#fsapp-pane-copy')).not.toBeNull();
    expect(document.getElementById('mgmt-pane-hardware-led')?.closest('#hw-drawer')).toBeNull();
  });
});
