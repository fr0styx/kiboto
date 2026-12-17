import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
    post: vi.fn(async () => ({})),
  },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
}));

vi.mock('../management-dom.js', () => ({
  ensureManagementDom: vi.fn(async () => {}),
  onManagementDom: (fn) => fn(),
  isManagementDomReady: () => true,
}));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { KibotoEventBus } = await import('../event-bus.js');
const {
  DEFAULT_KIB_SEASON,
  DEFAULT_KIB_STYLE,
  KIB_SEASONS,
  KIB_STYLES,
  normalizeKibSeason,
  normalizeKibStyle,
  renderKibSvg,
  resolveSeasonalProp,
} = await import('../components/kib-buddy-skins.js');
const {
  KIB_LOOK_STORAGE_KEY,
  applyKibArt,
  clearCachedKibLook,
  deriveKibState,
  initKibBuddy,
  readCachedKibLook,
  signalsFromStats,
  writeCachedKibLook,
} = await import('../components/kib-buddy.js');
const { currentKibLookPrefs, focusKibLookCard, initKibLookCard, saveKibLookChange } =
  await import('../components/kib-look-card.js');
const { saveMyKib, forMeCardsHtml, drawKibSettings } = await import('../components/kib-settings.js');
const { ensureKibWindow } = await import('../components/kib-window.js');

const ROOT = path.resolve(__dirname, '../..');
const INDEX_HTML = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const MGMT_HTML = fs.readFileSync(path.join(ROOT, 'src/windows/management-window.html'), 'utf8');

function mountBuddyDom(extra = '') {
  document.body.innerHTML = `
    <div id="os-dock-container" class="os-dock-container dock-pos-bottom">
      <div class="os-dock active" id="os-dock"></div>
      <button type="button" id="kib-buddy" class="kib-buddy" aria-label="Ask Kib" title="Ask Kib">
        <svg class="kib-buddy-art" viewBox="0 -10 64 78" data-style="neo-flat"></svg>
        <span class="kib-buddy-label">Ask Kib</span>
      </button>
    </div>
    ${extra}
  `;
}

function mountLookCardDom() {
  const secMatch = MGMT_HTML.match(/<section id="mgmt-pane-kib-look"[\s\S]*?<\/section>/);
  expect(secMatch).not.toBeNull();
  mountBuddyDom(`${secMatch?.[0] || ''}<input type="checkbox" id="kibs-buddy" checked />`);
}

describe('Dock Companion Capsule HTML structure', () => {
  it('places #kib-buddy inside #os-dock-container right after #os-dock with closed Neo-Flat Pop SVG', () => {
    const dockBlock = INDEX_HTML.match(/<div id="os-dock-container"[\s\S]*?<\/div>\s*\n\s*<!-- Desktop Right-Click/);
    expect(dockBlock).not.toBeNull();
    expect(dockBlock?.[0]).toContain('<div class="os-dock active" id="os-dock">');
    expect(dockBlock?.[0]).toContain('<button type="button" id="kib-buddy" class="kib-buddy"');
    const btn = INDEX_HTML.match(/<button type="button" id="kib-buddy"[\s\S]*?<\/button>/);
    expect(btn).not.toBeNull();
    expect(btn?.[0]).toContain('viewBox="0 -10 64 78"');
    expect(btn?.[0]).toContain('data-style="neo-flat"');
    expect(btn?.[0]).toContain('</svg><span class="kib-buddy-label"');
  });
});

describe('kib-buddy-skins: 12 curated styles & 7 calendar seasonal outfits', () => {
  it('exposes exactly 6 Sharp 2D and 6 Curated 3D Tactile styles with safe normalizers', () => {
    expect(KIB_STYLES).toHaveLength(12);
    expect(KIB_STYLES.filter((s) => s.kind === '2d')).toHaveLength(6);
    expect(KIB_STYLES.filter((s) => s.kind === '3d')).toHaveLength(6);
    expect(KIB_SEASONS).toHaveLength(9);
    expect(normalizeKibStyle('holo-prism')).toBe('holo-prism');
    expect(normalizeKibStyle('  pixel-oled ')).toBe('pixel-oled');
    expect(normalizeKibStyle('invalid')).toBe(DEFAULT_KIB_STYLE);
    expect(normalizeKibStyle(null)).toBe(DEFAULT_KIB_STYLE);
    expect(normalizeKibSeason('halloween')).toBe('halloween');
    expect(normalizeKibSeason('monsoon')).toBe(DEFAULT_KIB_SEASON);
    expect(normalizeKibSeason(undefined)).toBe(DEFAULT_KIB_SEASON);
  });

  it('renders every skin with viewBox="0 -10 64 78", shared animation classes, and unique scoped defs IDs', () => {
    const allIds = new Set();
    for (const style of KIB_STYLES) {
      const svgA = renderKibSvg(style.id, 'off', { prefix: 'thumbA' });
      const svgB = renderKibSvg(style.id, 'off', { prefix: 'liveB' });
      expect(svgA).toContain('viewBox="0 -10 64 78"');
      expect(svgA).toContain(`data-style="${style.id}"`);
      for (const cls of ['kb-ring', 'kb-body', 'kb-eyes', 'kb-pill', 'kb-smile', 'kb-led', 'kb-pip']) {
        expect(svgA).toContain(cls);
      }
      const idsA = [...svgA.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
      const idsB = [...svgB.matchAll(/\bid="([^"]+)"/g)].map((m) => m[1]);
      for (const id of idsA) {
        expect(allIds.has(id)).toBe(false);
        allIds.add(id);
        expect(idsB).not.toContain(id);
      }
    }
    expect(allIds.size).toBeGreaterThan(0);
  });

  it('resolves all 7 calendar seasonal windows accurately and returns null outside them', () => {
    const at = (y, m, d) => new Date(y, m - 1, d, 12, 0, 0);
    expect(resolveSeasonalProp('auto', at(2026, 12, 1))).toBe('winter');
    expect(resolveSeasonalProp('auto', at(2026, 12, 30))).toBe('winter');
    expect(resolveSeasonalProp('auto', at(2026, 12, 31))).toBe('newyear');
    expect(resolveSeasonalProp('auto', at(2027, 1, 1))).toBe('newyear');
    expect(resolveSeasonalProp('auto', at(2027, 1, 5))).toBe('newyear');
    expect(resolveSeasonalProp('auto', at(2027, 1, 6))).toBeNull();
    expect(resolveSeasonalProp('auto', at(2026, 2, 10))).toBe('valentine');
    expect(resolveSeasonalProp('auto', at(2026, 2, 16))).toBe('valentine');
    expect(resolveSeasonalProp('auto', at(2026, 2, 17))).toBeNull();
    expect(resolveSeasonalProp('auto', at(2026, 3, 20))).toBe('spring');
    expect(resolveSeasonalProp('auto', at(2026, 5, 31))).toBe('spring');
    expect(resolveSeasonalProp('auto', at(2026, 6, 10))).toBeNull();
    expect(resolveSeasonalProp('auto', at(2026, 6, 21))).toBe('summer');
    expect(resolveSeasonalProp('auto', at(2026, 8, 31))).toBe('summer');
    expect(resolveSeasonalProp('auto', at(2026, 9, 15))).toBeNull();
    expect(resolveSeasonalProp('auto', at(2026, 10, 15))).toBe('halloween');
    expect(resolveSeasonalProp('auto', at(2026, 10, 31))).toBe('halloween');
    expect(resolveSeasonalProp('auto', at(2026, 11, 1))).toBe('autumn');
    expect(resolveSeasonalProp('auto', at(2026, 11, 30))).toBe('autumn');
    expect(resolveSeasonalProp('off', at(2026, 12, 25))).toBeNull();
    expect(resolveSeasonalProp('halloween', at(2026, 6, 1))).toBe('halloween');
  });

  it('renders crisp SVG props for all 7 seasons including Halloween amber eyes', () => {
    for (const s of ['winter', 'newyear', 'valentine', 'spring', 'summer', 'halloween', 'autumn']) {
      const svg = renderKibSvg('neo-flat', s, { prefix: 's' });
      expect(svg).toContain(`data-season="${s}"`);
      expect(svg).toContain(`kb-prop-${s}`);
    }
    expect(renderKibSvg('neo-flat', 'halloween')).toContain('var(--kib-witch-eye)');
  });
});

describe('kib-buddy runtime: states, eye tracking, cache & events', () => {
  beforeEach(() => {
    localStorage.clear();
    document.body.removeAttribute('data-performance-mode');
    /** @type {any} */ (globalThis).kibotoUser = undefined;
    vi.clearAllMocks();
  });

  afterEach(() => {
    document.body.innerHTML = '';
    /** @type {any} */ (globalThis).kibotoUser = undefined;
  });

  it('returns null when #kib-buddy is absent and caches/clears look per owner', () => {
    document.body.innerHTML = '<div></div>';
    expect(initKibBuddy()).toBeNull();
    localStorage.setItem('kiboto_desktop_owner', 'alice');
    writeCachedKibLook({ style: 'matte-ceramic', season: 'spring' });
    expect(readCachedKibLook()).toEqual({ style: 'matte-ceramic', season: 'spring' });
    localStorage.setItem('kiboto_desktop_owner', 'bob');
    expect(readCachedKibLook()).toEqual({ style: 'neo-flat', season: 'auto' });
    localStorage.setItem(KIB_LOOK_STORAGE_KEY, '{bad json');
    expect(readCachedKibLook()).toEqual({ style: 'neo-flat', season: 'auto' });
    clearCachedKibLook();
    expect(localStorage.getItem(KIB_LOOK_STORAGE_KEY)).toBeNull();
  });

  it('resolves NAS/AI state priority and telemetry signals cleanly', () => {
    expect(deriveKibState({})).toEqual({ state: 'idle', alert: false });
    expect(deriveKibState({ alert: true })).toEqual({ state: 'alert', alert: true });
    expect(deriveKibState({ standby: true, alert: true })).toEqual({ state: 'standby', alert: true });
    expect(deriveKibState({ indexing: true, standby: true })).toEqual({ state: 'indexing', alert: false });
    expect(deriveKibState({ busy: true, indexing: true, alert: true })).toEqual({ state: 'thinking', alert: true });

    expect(signalsFromStats(null)).toEqual({ indexing: false, standby: false, alert: false });
    expect(signalsFromStats({ reindex_status: { status: 'running' } })).toEqual({
      indexing: true,
      standby: false,
      alert: false,
    });
    expect(signalsFromStats({ drives: [{ standby: true }, { power_state: 'standby' }] })).toEqual({
      indexing: false,
      standby: true,
      alert: false,
    });
    expect(signalsFromStats({ ai_accel: { power_state: 'D3' }, security_attention: 2 })).toEqual({
      indexing: false,
      standby: true,
      alert: true,
    });
    expect(signalsFromStats({ health: 'degraded' })).toEqual({ indexing: false, standby: false, alert: true });
  });

  it('wires click tap bounce, clamped pointer eye-tracking, NAS states, look changes, and logout reset', async () => {
    mountBuddyDom();
    const openKibWindow = vi.fn();
    /** @type {any} */ (window).openKibWindow = openKibWindow;
    const btn = /** @type {HTMLElement} */ (initKibBuddy());
    expect(btn).not.toBeNull();
    expect(initKibBuddy()).toBe(btn); // idempotent

    // Click triggers spring bounce + opens Ask Kib
    btn.click();
    expect(btn.classList.contains('is-tapped')).toBe(true);
    expect(openKibWindow).toHaveBeenCalledWith('mgmt-pane-ai-chat');
    const animEnd = new Event('animationend');
    Object.defineProperty(animEnd, 'animationName', { value: 'kib-buddy-tap' });
    btn.dispatchEvent(animEnd);
    expect(btn.classList.contains('is-tapped')).toBe(false);

    // Clamped pointer tracking
    btn.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 100, top: 100, width: 60, height: 60, right: 160, bottom: 160, x: 100, y: 100 });
    const moveFar = new Event('pointermove');
    Object.defineProperty(moveFar, 'clientX', { value: 400 });
    Object.defineProperty(moveFar, 'clientY', { value: -50 });
    btn.dispatchEvent(moveFar);
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('2.2px');
    expect(btn.style.getPropertyValue('--kb-eye-y')).toBe('-1.2px');
    btn.dispatchEvent(new Event('pointerleave'));
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('');

    // Eco mode suppresses pointer eye tracking
    document.body.setAttribute('data-performance-mode', 'eco');
    btn.dispatchEvent(moveFar);
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('');
    document.body.removeAttribute('data-performance-mode');

    // Live NAS & AI states
    KibotoEventBus.emit('kib:busy', { busy: true });
    expect(btn.dataset.state).toBe('thinking');
    KibotoEventBus.emit('kib:busy', { busy: false });
    const nextFrame = () => new Promise((r) => setTimeout(r, 25));
    KibotoEventBus.emit('stats:updated', { reindex_status: { status: 'running' }, security_attention: 1 });
    await nextFrame();
    expect(btn.dataset.state).toBe('indexing');
    expect(btn.dataset.alert).toBe('1');
    KibotoEventBus.emit('stats:updated', { ai_accel: { power_state: 'D3' } });
    await nextFrame();
    expect(btn.dataset.state).toBe('standby');
    expect(btn.dataset.alert).toBeUndefined();

    // session:user and kib:look-changed update skin, season, visibility
    const bootSpy = vi.fn();
    const offBoot = KibotoEventBus.on('boot:shown', bootSpy);
    KibotoEventBus.emit('session:user', {
      preferences: { kib: { style: 'liquid-glass', season: 'winter', buddy: true } },
    });
    expect(btn.querySelector('svg')?.getAttribute('data-style')).toBe('liquid-glass');
    expect(btn.querySelector('svg')?.getAttribute('data-season')).toBe('winter');
    expect(btn.hidden).toBe(false);

    KibotoEventBus.emit('kib:look-changed', { style: 'obsidian-carbon', season: 'autumn', buddy: false });
    expect(btn.hidden).toBe(true);
    expect(btn.querySelector('svg')?.getAttribute('data-style')).toBe('obsidian-carbon');
    expect(btn.querySelector('svg')?.getAttribute('data-season')).toBe('autumn');
    expect(bootSpy).toHaveBeenCalledWith({ name: 'nokib', shown: true }, expect.anything());
    offBoot?.();

    // applyKibArt skips redundant DOM replacement when unchanged
    const svgBefore = btn.querySelector('svg');
    applyKibArt(btn, { style: 'obsidian-carbon', season: 'autumn' });
    expect(btn.querySelector('svg')).toBe(svgBefore);

    // auth:logout clears cache and resets state
    KibotoEventBus.emit('auth:logout');
    expect(localStorage.getItem(KIB_LOOK_STORAGE_KEY)).toBeNull();
    expect(btn.dataset.state).toBe('idle');
  });
});

describe('Settings -> Look Kib customizer & quick shortcuts', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    /** @type {any} */ (globalThis).kibotoUser = {
      id: 'u1',
      preferences: { kib: { buddy: true, style: 'neo-flat', season: 'auto' } },
    };
  });

  afterEach(() => {
    document.body.innerHTML = '';
    /** @type {any} */ (globalThis).kibotoUser = undefined;
  });

  it('renders all 12 style cards, filters 2D/3D, saves style/season/buddy, and rolls back on error', async () => {
    mountLookCardDom();
    initKibBuddy();
    const card = initKibLookCard(document);
    expect(card).not.toBeNull();
    expect(currentKibLookPrefs()).toEqual({ buddy: true, style: 'neo-flat', season: 'auto' });

    const cards = [...document.querySelectorAll('.kib-skin-card')];
    expect(cards).toHaveLength(12);
    expect(cards.filter((c) => c.classList.contains('active'))).toHaveLength(1);

    // Filter to 3D Tactile
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="3d"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(6);
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="2d"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(6);
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="all"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(12);

    // Select Holo Prism
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-style="holo-prism"]')).click();
    await Promise.resolve();
    expect(api.put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({ kib: expect.objectContaining({ style: 'holo-prism' }) })
    );
    expect(document.querySelector('#kib-buddy svg')?.getAttribute('data-style')).toBe('holo-prism');

    // Change season to Halloween
    const sel = /** @type {HTMLSelectElement} */ (document.getElementById('look-kib-season'));
    sel.value = 'halloween';
    sel.dispatchEvent(new Event('change'));
    await Promise.resolve();
    expect(document.querySelector('#kib-buddy svg')?.getAttribute('data-season')).toBe('halloween');

    // Toggle desktop buddy off and verify sync with #kibs-buddy + #kib-buddy
    const toggle = /** @type {HTMLInputElement} */ (document.getElementById('look-kib-buddy'));
    toggle.checked = false;
    toggle.dispatchEvent(new Event('change'));
    await Promise.resolve();
    expect(document.getElementById('kib-buddy')?.hidden).toBe(true);
    expect(/** @type {HTMLInputElement} */ (document.getElementById('kibs-buddy')).checked).toBe(false);

    // Error rollback + toast
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    await expect(saveKibLookChange({ style: 'soft-vinyl' })).rejects.toThrow('offline');
    expect(showToast).toHaveBeenCalled();
    expect(currentKibLookPrefs().style).toBe('holo-prism');

    // Focus helper highlights card
    focusKibLookCard(document);
    expect(card?.classList.contains('is-highlighted')).toBe(true);
  });

  it('wires Customize Kib shortcuts in Settings -> Kib and Ask Kib header, and persists nokib boot hint', async () => {
    mountLookCardDom();
    const openSection = vi.fn();
    /** @type {any} */ (window).openManagementSection = openSection;
    const focusSpy = vi.fn();
    const bootSpy = vi.fn();
    const offFocus = KibotoEventBus.on('kib:focus-look', focusSpy);
    const offBoot = KibotoEventBus.on('boot:shown', bootSpy);

    // saveMyKib emits boot:shown nokib immediately
    await saveMyKib({ buddy: false });
    expect(bootSpy).toHaveBeenCalledWith({ name: 'nokib', shown: true }, expect.anything());

    // Settings -> Kib card includes Customize Kib button
    const html = forMeCardsHtml(
      { buddy: true, start_search: true, own_files: true, sources: true, keep_days: 90, skip: [] },
      {},
      0
    );
    expect(html).toContain('data-kibs="customize-kib"');
    const box = document.createElement('div');
    document.body.appendChild(box);
    await drawKibSettings(box, { may: false, view: 'me' });
    /** @type {HTMLElement} */ (box.querySelector('[data-kibs="customize-kib"]')).click();
    expect(openSection).toHaveBeenCalledWith('settings/you/look');
    expect(focusSpy).toHaveBeenCalled();

    // Ask Kib header includes Customize Kib button
    openSection.mockClear();
    focusSpy.mockClear();
    const win = ensureKibWindow();
    const headerBtn = /** @type {HTMLElement | null} */ (win.querySelector('[data-kibw="customize"]'));
    expect(headerBtn).not.toBeNull();
    headerBtn?.click();
    expect(openSection).toHaveBeenCalledWith('settings/you/look');
    expect(focusSpy).toHaveBeenCalled();

    offFocus?.();
    offBoot?.();
  });
});
