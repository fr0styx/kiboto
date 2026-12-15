/**
 * fpstyle-a: Front panel › Screen shows "Look", a gallery of the screen's nine looks (each tile the
 * drawer's own picture of that look), the chosen one marked; choosing saves the household's look, and
 * Big and clear is the layout's style too. The pages stay as chips under it (on or off, order, show now);
 * the old Style switch is gone. People who may not change the screen see the gallery switched off.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../management-dom.js', async (importOriginal) => ({
  ...(await importOriginal()),
  ensureManagementDom: () => Promise.resolve(),
}));
vi.mock('../components/management.js', async (importOriginal) => ({
  ...(await importOriginal()),
  prepareHardwarePage: vi.fn(),
}));
vi.mock('../components/lcd-splash-card.js', () => ({ renderLcdSplashCard: vi.fn() }));
const setStyle = vi.hoisted(() => vi.fn());
vi.mock('../components/dashboard.js', () => ({ setScreenLayoutStyle: setStyle }));

import { api } from '../api.js';
import { state } from '../state.js';
import { KibotoEventBus } from '../event-bus.js';
import { DockManager } from '../components/dock/dock-manager.js';
import * as app from '../components/front-screen-app.js';

const AT = new Date('2026-12-15T09:05:00Z').getTime();
const STATS = () => ({
  name: 'Office NAS',
  status: '5 OK',
  hardware: { has_lcd: true },
  peripherals: { fb_active: true },
  lcd: { page: 0, pages: [0, 1, 2, 3], cycle_seconds: 10, next_in: 6, held: '' },
});
const CFG = { power: true, brightness: 80, pages_off: ['clock'], cycle_seconds: 10 };

let renderer = 'pil';
let prefs = /** @type {Record<string, any>} */ ({});
let post = /** @type {any} */ (null);
beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(AT);
  document.body.innerHTML = `<div id="screen"></div>
    <div id="mgmt-sec-hardware"><div id="mgmt-pane-hardware-lcd" class="mgmt-tab-pane" style="display: none;"></div></div>`;
  state.latestStats = STATS();
  state.screenLayoutStyle = 'classic';
  globalThis.kibotoUser = { scopes: ['*'] };
  DockManager.windows = {};
  renderer = 'pil';
  prefs = {};
  setStyle.mockReset();
  setStyle.mockImplementation((style) => {
    state.screenLayoutStyle = style;
  });
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/screen') return { ...CFG };
    if (url === '/api/lcd_status') return { brightness_possible: true, renderer };
    if (url === '/api/system/client-preferences') return { preferences: { ...prefs } };
    return {};
  });
  post = vi
    .spyOn(api, 'post')
    .mockImplementation(async (url, body) =>
      url === '/api/system/client-preferences' ? { preferences: { ...prefs, ...body } } : { status: 'ok', ...body }
    );
});
afterEach(() => {
  app._resetFrontScreenAppForTesting();
  vi.restoreAllMocks();
  vi.useRealTimers();
  delete globalThis.kibotoUser;
  state.latestStats = null;
  state.screenLayoutStyle = 'classic';
});

// waits without moving the clock (vi.waitFor moves a faked one)
const until = async (ok) => {
  for (let i = 0; i < 100 && !ok(); i += 1) await new Promise((r) => setTimeout(r, 5));
  expect(ok()).toBe(true);
};
const win = () => /** @type {HTMLElement} */ (document.getElementById(app.WIN_ID));
const tiles = () => /** @type {HTMLButtonElement[]} */ ([...win().querySelectorAll('[data-fsapp-look]')]);
const tile = (/** @type {string} */ id) =>
  /** @type {HTMLButtonElement} */ (win().querySelector(`[data-fsapp-look="${id}"]`));
const pressed = () =>
  tiles()
    .filter((b) => b.getAttribute('aria-pressed') === 'true')
    .map((b) => b.dataset.fsappLook);
async function opened() {
  app.openFrontScreenApp();
  await until(() => vi.mocked(api.get).mock.calls.some(([u]) => u === '/api/system/client-preferences'));
  await new Promise((r) => setTimeout(r, 10));
  return win();
}

describe('Look: a gallery of the screen’s looks', () => {
  it('shows the nine looks in order, each as the drawer’s own picture, the chosen one marked', async () => {
    await opened();
    expect(tiles().map((b) => b.dataset.fsappLook)).toEqual(app.LOOKS);
    expect(app.LOOKS).toEqual(['cards', 'big', 'splitflap', 'retro', 'paper', 'pet', 'scope', 'horizon', 'swiss']);
    expect(tiles().map((b) => b.querySelector('.fsapp-look-name')?.textContent)).toEqual([
      'Cards',
      'Big and clear',
      'Split-flap board',
      'Retro display',
      'Morning paper',
      'Pixel pet',
      'Oscilloscope',
      'Horizon',
      'Swiss poster',
    ]);
    const pics = tiles().map((b) => /** @type {HTMLImageElement} */ (b.querySelector('img.fsapp-look-img')));
    expect(pics.every((img) => img.width === 640 && img.height === 172 && img.alt === '')).toBe(true);
    expect(pics[2].getAttribute('src')).toBe(
      `/api/lcd/preview.png?page=0&look=splitflap&v=${Math.floor(AT / 10000)}.0`
    );
    expect(tiles().every((b) => b.tagName === 'BUTTON' && !b.disabled)).toBe(true);
    expect(pressed()).toEqual(['cards']); // nothing chosen: Cards, as before
    expect(win().querySelector('[data-fsapp-looks]')?.getAttribute('role')).toBe('group');
    expect(/** @type {HTMLElement} */ (win().querySelector('[data-fsapp-looks-browser]')).hidden).toBe(true);
  });

  it('marks what the household chose, and Big and clear from the layout’s style', async () => {
    expect(app.lookChoice({}, { lcd_screen_look: 'pet' })).toBe('pet');
    expect(app.lookChoice({ client_preferences: { lcd_screen_look: 'swiss' } }, {})).toBe('swiss');
    state.screenLayoutStyle = 'streamline';
    expect(app.lookChoice({}, {})).toBe('big');
    expect(app.lookChoice({}, { lcd_screen_look: 'cards' })).toBe('big'); // the style decides Cards or Big
    expect(app.lookChoice({}, { lcd_screen_look: 'nonsense' })).toBe('big');
    state.screenLayoutStyle = 'classic';
    prefs = { lcd_screen_look: 'horizon' };
    await opened();
    expect(pressed()).toEqual(['horizon']);
  });

  it('saves a look when chosen; Big and clear sets the style, the others put it back to Cards', async () => {
    await opened();
    tile('scope').click();
    await until(() => pressed()[0] === 'scope');
    expect(post).toHaveBeenCalledWith('/api/system/client-preferences', { lcd_screen_look: 'scope' });
    expect(setStyle).not.toHaveBeenCalled(); // already Cards
    tile('big').click();
    await until(() => setStyle.mock.calls.length === 1);
    expect(setStyle).toHaveBeenCalledWith('streamline');
    expect(post).toHaveBeenCalledWith('/api/system/client-preferences', { lcd_screen_look: 'big' });
    expect(pressed()).toEqual(['big']);
    tile('paper').click();
    await until(() => setStyle.mock.calls.length === 2);
    expect(setStyle).toHaveBeenLastCalledWith('classic');
    expect(pressed()).toEqual(['paper']);
    // the pictures are asked for again after a change
    const src = /** @type {HTMLImageElement} */ (tile('paper').querySelector('img')).getAttribute('src');
    expect(src).toBe(`/api/lcd/preview.png?page=0&look=paper&v=${Math.floor(AT / 10000)}.3`);
  });

  it('puts the mark back when the server refuses', async () => {
    await opened();
    post.mockRejectedValueOnce(new Error('no right'));
    tile('retro').click();
    await until(() => post.mock.calls.length === 1);
    await until(() => pressed()[0] === 'cards');
    expect(await app.saveLook('nonsense')).toBeUndefined();
    expect(post).toHaveBeenCalledTimes(1);
  });

  it('is off for people who may not change the screen, saying why', async () => {
    globalThis.kibotoUser = { scopes: ['hardware:read', 'system:view'] };
    await opened();
    expect(tiles().every((b) => b.disabled)).toBe(true);
    expect(tile('pet').title).toMatch(/Only administrators change the front screen/);
    tile('pet').click();
    await app.saveLook('pet');
    expect(post).not.toHaveBeenCalled();
  });

  it('says where a browser draws the screen that it shows Cards for the other looks', async () => {
    renderer = 'chromium';
    await opened();
    await until(() => !(/** @type {HTMLElement} */ (win().querySelector('[data-fsapp-looks-browser]')).hidden));
    expect(win().querySelector('[data-fsapp-looks-browser]')?.textContent).toBe(
      'Here a browser draws the screen: it shows Cards for the other looks.'
    );
  });

  it('follows the style chosen elsewhere', async () => {
    await opened();
    state.screenLayoutStyle = 'streamline';
    KibotoEventBus.emit('screen:layout_style_changed', 'streamline');
    expect(pressed()).toEqual(['big']);
  });
});

describe('the pages stay, as chips under the gallery', () => {
  it('keeps each page’s switch, handle and show-now, in the order, and drops the Style switch', async () => {
    await opened();
    const chips = [...win().querySelectorAll('.fsapp-pages .fsapp-pg')].map((li) => /** @type {HTMLElement} */ (li));
    expect(chips.map((li) => li.dataset.page)).toEqual(['overview', 'drives', 'network', 'copy', 'clock']);
    for (const li of chips) {
      expect(li.querySelector('.fsapp-grip')).not.toBeNull();
      expect(li.querySelector('[data-fsapp="show"]')).not.toBeNull();
      const box = /** @type {HTMLInputElement} */ (li.querySelector('[data-fsapp-show]'));
      expect(box.checked).toBe(li.dataset.page !== 'clock');
      // the switch is named by the page's name, not the show button's sentence
      const name = document.getElementById(String(box.getAttribute('aria-labelledby')));
      expect(name?.textContent).toBe(li.querySelector('.fsapp-pg-name')?.textContent);
      expect(li.title).not.toBe('');
    }
    expect(win().querySelector('[data-fsapp-style]')).toBeNull();
    expect(win().querySelector('.fsapp-mini')).toBeNull();
    const clock = /** @type {HTMLButtonElement} */ (win().querySelector('[data-page="clock"] [data-fsapp="show"]'));
    expect(clock.disabled).toBe(true);
    expect(clock.title).toBe('Show Clock on the screen now');
  });
});
