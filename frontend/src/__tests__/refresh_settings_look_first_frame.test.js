/**
 * A refresh with Settings › Look open: the page is drawn whole in the frame it first shows in (Kib's
 * styles, the wallpaper gallery), comes back where it was scrolled, keeps its title when the rest of the
 * language arrives, and a Settings that was closed meanwhile does not put its address back (the next
 * refresh would open it again).
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const kib = vi.hoisted(() => ({ initKibLookCard: vi.fn() }));
vi.mock('../components/kib-look-card.js', () => kib);

import { setWindowRestorationComplete } from '../components/dock.js';
import { WIN_SEED_KEY } from '../components/dock/window-state.js';
import { api } from '../api.js';
import {
  drawPageOf,
  settingsAway,
  syncSettingsNav,
  writeAddress,
  writeOpenAddress,
} from '../components/management/settings-nav.js';
import { ensureManagementSection, loadWithSection } from '../management-dom.js';
import { initManagement, loadLookParts } from '../components/management.js';
import { queuePendingAppState } from '../components/dock/app-state-registry.js';

const CSS = readFileSync(resolve(__dirname, '../styles/management-lazy.css'), 'utf8');

/** A window with its own address bar and dock: what writeAddress reads and writes. */
function fakeWin(management) {
  const replaced = [];
  return {
    replaced,
    DockManager: { windows: management === undefined ? {} : { management } },
    location: { hash: '' },
    history: {
      state: null,
      replaceState: (_s, _t, hash) => replaced.push(hash),
    },
  };
}

const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  sessionStorage.clear();
  kib.initKibLookCard.mockClear();
});

describe('Settings writes its address only while it shows', () => {
  it('a closed or minimized Settings writes none; an open one does', () => {
    expect(settingsAway(fakeWin({ closed: true }))).toBe(true);
    expect(settingsAway(fakeWin({ minimized: true }))).toBe(true);
    expect(settingsAway(fakeWin(undefined))).toBe(true);
    expect(settingsAway({})).toBe(false); // no window manager: nothing says it is away

    const closed = fakeWin({ closed: true });
    expect(writeAddress('you/look', closed)).toBe(false);
    expect(closed.replaced).toEqual([]);

    const open = fakeWin({ el: {} });
    expect(writeAddress('you/look', open)).toBe(true);
    expect(open.replaced).toEqual(['#/settings/you/look']);
  });

  it('opening writes the address of the page its sidebar marks', () => {
    document.body.innerHTML = `<nav>
      <button class="mgmt-sidebar-item" data-settings-page="overview"></button>
      <button class="mgmt-sidebar-item" aria-current="page" data-settings-page="you/look"></button></nav>`;
    const open = fakeWin({ el: {} });
    expect(writeOpenAddress(document, open)).toBe(true);
    expect(open.replaced).toEqual(['#/settings/you/look']);
    document.body.innerHTML = '<nav></nav>';
    expect(writeOpenAddress(document, fakeWin({ el: {} }))).toBe(false);
  });

  it("the title keeps the page's name when the words are translated again", () => {
    document.body.innerHTML = `<div id="management-window"><span id="management-header-title-text" data-i18n="mgmt.title">Settings</span></div>
      <button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view" data-settings-page="overview"><span class="mgmt-sidebar-text">Overview</span></button>
      <button class="mgmt-sidebar-item" id="look" data-settings-page="you/look" data-mgmt-target="mgmt-sec-wallpaper"><span class="mgmt-sidebar-text" data-i18n="mgmt.subtab_look">Look</span></button>
      <button class="mgmt-sidebar-item" id="plain" data-settings-page="you/desktop" data-mgmt-target="mgmt-sec-wallpaper"><span class="mgmt-sidebar-text">Plain</span></button>`;
    const title = document.getElementById('management-header-title-text');
    const win = fakeWin({ el: {} });
    syncSettingsNav(document.getElementById('look'), document, win);
    expect(title.textContent).toBe('Look');
    expect(title.getAttribute('data-i18n')).toBe('mgmt.subtab_look');
    syncSettingsNav(document.getElementById('plain'), document, win);
    expect(title.hasAttribute('data-i18n')).toBe(false);
    syncSettingsNav(document.querySelector('[data-settings-page="overview"]'), document, win);
    expect(title.getAttribute('data-i18n')).toBe('mgmt.title');
  });
});

describe("Look's parts come with its section", () => {
  it('loads the theme grid with Look before its single-column rule, independently of the hardware drawer', () => {
    const drawer = readFileSync(resolve(__dirname, '../styles/drawer-lazy.css'), 'utf8');
    const picker = '08-theme-picker.css';
    expect(drawer).not.toContain(picker);
    expect(CSS).toContain(picker);
    expect(CSS.indexOf(picker)).toBeLessThan(CSS.indexOf('.look-themes {'));
  });

  it('once loaded, Look is drawn in the same frame, Kib card included', async () => {
    document.body.innerHTML = '<div id="management-window"><div id="mgmt-sec-wallpaper"></div></div>';
    await loadLookParts();
    kib.initKibLookCard.mockClear();
    expect(drawPageOf('you/look', document)).toBe(true);
    expect(kib.initKibLookCard).toHaveBeenCalledTimes(1); // no await in between
    expect(document.getElementById('management-window').dataset.settingsAt).toBe('you/look');
    expect(drawPageOf('you/data', document)).toBe(false);
  });

  it('a lazy section shows once what it is drawn with is in; a need that fails does not hold it', async () => {
    document.body.innerHTML = `<div id="management-modal-overlay"></div>
      <div id="mgmt-sec-ups" data-lazy-section></div><div id="mgmt-sec-away" data-lazy-section></div>`;
    /** @type {(v?: unknown) => void} */
    let arrive = () => {};
    const need = vi.fn(() => new Promise((r) => (arrive = r)));
    loadWithSection('mgmt-sec-ups', need);
    loadWithSection('mgmt-sec-ups', 'not a function');
    let shown = false;
    const p = ensureManagementSection('mgmt-sec-ups').then(() => (shown = true));
    for (let i = 0; i < 20; i++) await flush();
    expect(need).toHaveBeenCalledTimes(1);
    expect(shown).toBe(false);
    arrive();
    await p;
    expect(shown).toBe(true);
    expect(document.getElementById('mgmt-sec-ups')?.hasAttribute('data-lazy-section')).toBe(false);

    loadWithSection('mgmt-sec-away', () => {
      throw new Error('offline');
    });
    loadWithSection('mgmt-sec-away', () => Promise.reject(new Error('offline')));
    await ensureManagementSection('mgmt-sec-away');
    expect(document.getElementById('mgmt-sec-away')?.hasAttribute('data-lazy-section')).toBe(false);
  });

  it('a need that never comes holds the page 4 s at most', async () => {
    vi.useFakeTimers();
    try {
      document.body.innerHTML = `<div id="management-modal-overlay"></div><div id="mgmt-sec-network" data-lazy-section></div>`;
      loadWithSection('mgmt-sec-network', () => new Promise(() => {}));
      let shown = false;
      ensureManagementSection('mgmt-sec-network').then(() => (shown = true));
      await vi.advanceTimersByTimeAsync(3900);
      expect(shown).toBe(false);
      await vi.waitFor(() => expect(shown).toBe(true), { timeout: 10000, interval: 50 });
    } finally {
      vi.useRealTimers();
    }
  });

  it("Look's cards are drawn at their own height, not a stand-in's", () => {
    expect(CSS).toMatch(/\.look-grid \.mgmt-tab-pane\s*\{\s*content-visibility:\s*visible;\s*\}/);
  });
});

describe('the wallpaper gallery is drawn with the page', () => {
  it('from the list the start-up loaded, before the fresh one comes; the same list is not drawn again', async () => {
    document.body.innerHTML = `<div id="mgmt-pane-wallpaper"><div id="wallpaper-gallery-grid"></div>
      <span id="wallpaper-count-badge"></span><select id="wallpaper-select"></select></div>`;
    const W = await import('../components/wallpapers.js');
    const P = await import('../components/wallpaper-pane.js');
    const get = vi.spyOn(api, 'get').mockResolvedValue({ files: [], active: '', version: 1 });
    await W.loadWallpapers({ force: true });
    expect(W.knownWallpapers()?.view).toMatchObject({ version: 1 });

    get.mockReturnValue(new Promise(() => {})); // the fresh list never comes
    P.initWallpaperPane();
    const grid = document.getElementById('wallpaper-gallery-grid');
    const first = grid.querySelector('.wallpaper-card');
    expect(first).not.toBeNull();

    const view = W.knownWallpapers().view;
    P.renderWallpaperGallery([], view.active, view.version, view);
    expect(grid.querySelector('.wallpaper-card')).toBe(first); // same list: the same cards stay
    get.mockRestore();
  });
});

describe('Settings › Look after a refresh', () => {
  function build() {
    document.body.innerHTML = `
      <div id="management-modal-overlay"><div id="management-window"><div id="management-window-header">
        <span id="management-header-title-text" data-i18n="mgmt.title">Settings</span></div>
        <nav><button class="mgmt-sidebar-item" aria-current="page" data-settings-page="you/look" data-mgmt-target="mgmt-sec-wallpaper"><span class="mgmt-sidebar-text" data-i18n="mgmt.subtab_look">Look</span></button></nav>
        <div class="mgmt-content-pane" id="mgmt-content-pane">
          <div id="management-hub-view" style="display:none"></div>
          <div id="management-detail-container">
          <div id="mgmt-sec-wallpaper" class="mgmt-detail-card">
            <div class="mgmt-inner-tabs" role="tablist">
              <button class="mgmt-inner-tab active" data-tab-target="mgmt-pane-theme" data-tab-panes="mgmt-pane-theme mgmt-pane-wallpaper" id="look"></button>
            </div>
            <div class="mgmt-tab-pane" id="mgmt-pane-theme"></div><div class="mgmt-tab-pane" id="mgmt-pane-wallpaper"></div>
          </div></div>
        </div></div></div>`;
    let top = 0;
    Object.defineProperty(document.getElementById('mgmt-content-pane'), 'scrollTop', {
      get: () => top,
      set: (v) => (top = v),
      configurable: true,
    });
  }

  it('does not load Overview when translation finishes before the requested page has opened', () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockResolvedValue({});
    build();
    const hub = document.getElementById('management-hub-view');
    hub.style.display = '';
    document.getElementById('mgmt-sec-wallpaper').style.display = 'none';
    initManagement();
    get.mockClear();
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    expect(hub.style.display).toBe('');
    expect(document.getElementById('mgmt-status-summary')).toBeNull();
    expect(get).not.toHaveBeenCalledWith('/api/system/status-summary');
  });

  it('shows the saved theme in the first summary before idle settings initialization', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockResolvedValue({});
    Element.prototype.scrollIntoView = vi.fn();
    build();
    document.getElementById('mgmt-pane-theme').innerHTML = `
      <span id="desktop-theme-active-badge" hidden>—</span><span id="look-sum"></span>
      <button class="window-radius-btn active">Rounded</button>`;
    localStorage.setItem('kiboto_look', JSON.stringify({ mode: 'light', theme: 'lagoon' }));
    try {
      await loadLookParts();
      initManagement();
      window.openManagementWindow('mgmt-sec-wallpaper', 'mgmt-pane-theme');
      expect(document.getElementById('desktop-theme-active-badge').textContent).toBe('Light · Lagoon');
      expect(document.getElementById('look-sum').textContent).toBe('Light · Lagoon · Rounded');
    } finally {
      localStorage.removeItem('kiboto_look');
    }
  });

  it('comes back where it was scrolled, and stays there when the language arrives', () => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    vi.spyOn(api, 'post').mockResolvedValue({});
    Element.prototype.scrollIntoView = vi.fn();
    build();
    try {
      initManagement();
    } catch (_) {
      /* parts of the window this test doesn't build */
    }
    const content = document.getElementById('mgmt-content-pane');
    // a snapshot of another page is left alone
    queuePendingAppState('management', { v: 1, pane: 'mgmt-pane-docker', sec: 'mgmt-sec-docker', q: '', sc: 90 });
    window.openManagementWindow('mgmt-sec-wallpaper', 'mgmt-pane-theme');
    expect(content.scrollTop).toBe(0);

    queuePendingAppState('management', { v: 1, pane: 'mgmt-pane-theme', sec: 'mgmt-sec-wallpaper', q: '', sc: 640 });
    window.openManagementWindow('mgmt-sec-wallpaper', 'mgmt-pane-theme');
    expect(content.scrollTop).toBe(640);
    expect(location.hash).toBe('#/settings/you/look');

    const other = JSON.stringify({ v: 3, tabId: 'other', openApps: ['notes'] });
    setWindowRestorationComplete(true);
    try {
      localStorage.setItem(WIN_SEED_KEY, other);
      window.dispatchEvent(new Event('kiboto:lang-changed'));
      expect(localStorage.getItem(WIN_SEED_KEY)).toBe(other);
      expect(content.scrollTop).toBe(640);
      expect(document.getElementById('mgmt-sec-wallpaper').style.display).not.toBe('none');

      // Navigating to Overview on purpose should save. Translating it later should not.
      window.openManagementWindow('settings/overview');
      expect(document.getElementById('management-hub-view').style.display).toBe('grid');
      expect(JSON.parse(localStorage.getItem(WIN_SEED_KEY)).openApps).toContain('management');
      localStorage.setItem(WIN_SEED_KEY, other);
      window.dispatchEvent(new Event('kiboto:lang-changed'));
      expect(localStorage.getItem(WIN_SEED_KEY)).toBe(other);
    } finally {
      setWindowRestorationComplete(false);
      localStorage.removeItem(WIN_SEED_KEY);
    }
  });
});
