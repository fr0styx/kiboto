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
  ensureManagementSection: vi.fn(async () => {}),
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
    <div id="topbar-security-pill" class="hidden"></div>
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

  it('renders every skin with viewBox="0 -10 64 78", shared animation classes, scoped defs IDs, and sanitized className', () => {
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
    // className sanitization prevents attribute injection
    const safeSvg = renderKibSvg('neo-flat', 'off', { className: 'kib-buddy-art" onload="alert(1)' });
    expect(safeSvg).not.toContain('onload="');
    expect(safeSvg).toContain('<svg class="kib-buddy-art onloadalert1"');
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

describe('kib-buddy runtime: real stats_collector schema, strict owner cache, eye tracking & events', () => {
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

  it('returns null when #kib-buddy is absent and enforces strict owner scoping on cache', () => {
    document.body.innerHTML = '<div></div>';
    expect(initKibBuddy()).toBeNull();
    // Without an owner, writeCachedKibLook skips and readCachedKibLook returns defaults
    writeCachedKibLook({ style: 'matte-ceramic', season: 'spring' });
    expect(localStorage.getItem(KIB_LOOK_STORAGE_KEY)).toBeNull();
    expect(readCachedKibLook()).toEqual({ style: 'neo-flat', season: 'auto' });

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

  it('resolves NAS/AI state priority from real stats_collector.py telemetry payloads', () => {
    expect(deriveKibState({})).toEqual({ state: 'idle', alert: false });
    expect(deriveKibState({ alert: true })).toEqual({ state: 'alert', alert: true });
    expect(deriveKibState({ standby: true, alert: true })).toEqual({ state: 'standby', alert: true });
    expect(deriveKibState({ indexing: true, standby: true })).toEqual({ state: 'indexing', alert: false });
    expect(deriveKibState({ aiActive: true, indexing: true, secAlert: true })).toEqual({
      state: 'thinking',
      alert: true,
    });

    expect(signalsFromStats(null, document)).toEqual({
      aiActive: false,
      indexing: false,
      standby: false,
      alert: false,
    });
    expect(signalsFromStats({ reindex_status: { status: 'running' }, disks: [] }, document)).toEqual({
      aiActive: false,
      indexing: true,
      standby: false,
      alert: false,
    });
    expect(
      signalsFromStats(
        { status: '2 OK', ai_active: false, disks: [{ standby: true }, { health: 'standby' }] },
        document
      )
    ).toEqual({ aiActive: false, indexing: false, standby: true, alert: false });
    expect(
      signalsFromStats(
        { status: '2 OK', ai_active: true, npu: { power_state: 'D3' }, disks: [{ standby: true }] },
        document
      )
    ).toEqual({ aiActive: true, indexing: false, standby: false, alert: false });
    expect(
      signalsFromStats({ status: 'ALERT', npu: { power_state: 'D3' }, disks: [{ health: 'warn' }] }, document)
    ).toEqual({ aiActive: false, indexing: false, standby: true, alert: true });
    expect(
      signalsFromStats({ status: '1 OK', gpu: { state: 'standby' }, security: { is_default_password: true } }, document)
    ).toEqual({ aiActive: false, indexing: false, standby: true, alert: true });
  });

  it('uses the existing Tasks feed to yield to a running scrub until paused, with AI taking priority', async () => {
    mountBuddyDom();
    const { renderJobs, _resetJobsCentreForTesting } = await import('../components/jobs-centre.js');
    const btn = /** @type {HTMLElement} */ (initKibBuddy());
    const check = { id: 'storage:check:tank', kind: 'storage_check', status: 'running' };
    renderJobs({ active: [check] });
    expect(btn.dataset.state).toBe('checking');
    KibotoEventBus.emit('kib:busy', true);
    expect(btn.dataset.state).toBe('thinking');
    KibotoEventBus.emit('kib:busy', false);
    expect(btn.dataset.state).toBe('checking');
    renderJobs({ active: [{ ...check, status: 'paused' }] });
    expect(btn.dataset.state).toBe('idle');
    renderJobs({ active: [check] });
    renderJobs({ active: [] });
    expect(btn.dataset.state).toBe('idle');
    _resetJobsCentreForTesting();
  });

  it('wires click bounce, clamped eye tracking, real NAS/security states, user-switch & logout art reset', async () => {
    mountBuddyDom();
    const openKibWindow = vi.fn();
    /** @type {any} */ (window).openKibWindow = openKibWindow;
    const btn = /** @type {HTMLElement} */ (initKibBuddy());
    expect(btn).not.toBeNull();
    expect(initKibBuddy()).toBe(btn);

    btn.click();
    expect(btn.classList.contains('is-tapped')).toBe(true);
    expect(openKibWindow).toHaveBeenCalledWith('mgmt-pane-ai-chat');
    const animEnd = new Event('animationend');
    Object.defineProperty(animEnd, 'animationName', { value: 'kib-buddy-tap' });
    btn.dispatchEvent(animEnd);
    expect(btn.classList.contains('is-tapped')).toBe(false);

    btn.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({ left: 100, top: 100, width: 60, height: 60, right: 160, bottom: 160, x: 100, y: 100 });
    const moveFar = new Event('pointermove');
    Object.defineProperty(moveFar, 'clientX', { value: 400 });
    Object.defineProperty(moveFar, 'clientY', { value: -50 });
    btn.dispatchEvent(moveFar);
    await new Promise((r) => requestAnimationFrame(r));
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('2.2px');
    expect(btn.style.getPropertyValue('--kb-eye-y')).toBe('-1.2px');
    btn.dispatchEvent(new Event('pointerleave'));
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('');

    document.body.setAttribute('data-performance-mode', 'eco');
    btn.dispatchEvent(moveFar);
    expect(btn.style.getPropertyValue('--kb-eye-x')).toBe('');
    document.body.removeAttribute('data-performance-mode');

    const nextFrame = () => new Promise((r) => setTimeout(r, 25));
    KibotoEventBus.emit('kib:busy', { busy: true });
    expect(btn.dataset.state).toBe('thinking');
    KibotoEventBus.emit('kib:busy', { busy: false });
    KibotoEventBus.emit('stats:updated', {
      status: '2 OK',
      reindex_status: { status: 'running' },
      disks: [{ health: 'warn' }],
    });
    await nextFrame();
    expect(btn.dataset.state).toBe('indexing');
    expect(btn.dataset.alert).toBe('1');
    KibotoEventBus.emit('stats:updated', {
      status: '2 OK',
      ai_active: false,
      npu: { power_state: 'D3' },
      disks: [{ standby: true }],
    });
    await nextFrame();
    expect(btn.dataset.state).toBe('standby');
    expect(btn.dataset.alert).toBeUndefined();

    // security:badge-refresh with visible attention pill flags alert pip
    const secPill = /** @type {HTMLElement} */ (document.getElementById('topbar-security-pill'));
    secPill.classList.remove('hidden');
    secPill.classList.add('is-attention');
    KibotoEventBus.emit('security:badge-refresh');
    expect(btn.dataset.alert).toBe('1');
    KibotoEventBus.emit('security:badge-refresh', { attention: false });
    expect(btn.dataset.alert).toBeUndefined();

    // session:user applies skin + resets busy on user switch
    const bootSpy = vi.fn();
    const offBoot = KibotoEventBus.on('boot:shown', bootSpy);
    KibotoEventBus.emit('kib:busy', { busy: true });
    KibotoEventBus.emit('session:user', {
      id: 'alice',
      preferences: { kib: { style: 'liquid-glass', season: 'winter', buddy: true } },
    });
    expect(btn.querySelector('svg')?.getAttribute('data-style')).toBe('liquid-glass');
    expect(btn.querySelector('svg')?.getAttribute('data-season')).toBe('winter');
    expect(btn.dataset.state).not.toBe('thinking'); // busy cleared on user switch

    KibotoEventBus.emit('kib:look-changed', { style: 'obsidian-carbon', season: 'autumn', buddy: false });
    expect(btn.hidden).toBe(true);
    expect(btn.querySelector('svg')?.getAttribute('data-style')).toBe('obsidian-carbon');
    expect(btn.querySelector('svg')?.getAttribute('data-season')).toBe('autumn');
    expect(bootSpy).toHaveBeenCalledWith({ name: 'nokib', shown: true }, expect.anything());
    offBoot?.();

    const svgBefore = btn.querySelector('svg');
    applyKibArt(btn, { style: 'obsidian-carbon', season: 'autumn' });
    expect(btn.querySelector('svg')).toBe(svgBefore);

    // auth:logout clears cache, resets state AND resets DOM art back to default Neo-Flat Pop
    KibotoEventBus.emit('auth:logout');
    expect(localStorage.getItem(KIB_LOOK_STORAGE_KEY)).toBeNull();
    expect(btn.dataset.state).toBe('idle');
    expect(btn.querySelector('svg')?.getAttribute('data-style')).toBe(DEFAULT_KIB_STYLE);
  });
});

describe('Settings -> Look Kib customizer, serialized saves & cold-open shortcuts', () => {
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

  it('renders 12 cards, preserves DOM node & focus on style switch, serializes saves, and rolls back latest failure', async () => {
    mountLookCardDom();
    initKibBuddy();
    const card = initKibLookCard(document);
    expect(card).not.toBeNull();
    expect(currentKibLookPrefs()).toEqual({ buddy: true, style: 'neo-flat', season: 'auto' });

    const cards = [...document.querySelectorAll('.kib-skin-card')];
    expect(cards).toHaveLength(12);

    // Filter 3D / 2D / All
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="3d"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(6);
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="2d"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(6);
    /** @type {HTMLElement} */ (document.querySelector('[data-kib-filter="all"]')).click();
    expect(cards.filter((c) => !(/** @type {HTMLElement} */ (c).hidden))).toHaveLength(12);

    // Select Holo Prism: partial PUT + in-place update preserves the exact button node (keyboard focus safe!)
    const holoBtn = /** @type {HTMLElement} */ (document.querySelector('[data-kib-style="holo-prism"]'));
    holoBtn.click();
    await Promise.resolve();
    expect(document.querySelector('.kib-skin-card[data-kib-style="holo-prism"]')).toBe(holoBtn);
    expect(holoBtn.getAttribute('aria-checked')).toBe('true');
    expect(api.put).toHaveBeenCalledWith('/api/auth/me/preferences', { kib: { style: 'holo-prism' } });
    expect(document.querySelector('#kib-buddy svg')?.getAttribute('data-style')).toBe('holo-prism');

    // Change season to Halloween
    const sel = /** @type {HTMLSelectElement} */ (document.getElementById('look-kib-season'));
    sel.value = 'halloween';
    sel.dispatchEvent(new Event('change'));
    await Promise.resolve();
    expect(document.querySelector('#kib-buddy svg')?.getAttribute('data-season')).toBe('halloween');

    // Toggle desktop buddy off
    const toggle = /** @type {HTMLInputElement} */ (document.getElementById('look-kib-buddy'));
    toggle.checked = false;
    toggle.dispatchEvent(new Event('change'));
    await Promise.resolve();
    expect(document.getElementById('kib-buddy')?.hidden).toBe(true);
    expect(/** @type {HTMLInputElement} */ (document.getElementById('kibs-buddy')).checked).toBe(false);

    // Stale failed PUT must NOT roll back a newer edit
    vi.mocked(api.put).mockRejectedValueOnce(new Error('stale fail')).mockResolvedValueOnce({});
    const p1 = saveKibLookChange({ style: 'soft-vinyl' }).catch(() => {});
    const p2 = saveKibLookChange({ style: 'matte-ceramic' });
    await Promise.all([p1, p2]);
    expect(currentKibLookPrefs().style).toBe('matte-ceramic');

    // Latest failed PUT rolls back cleanly + shows toast
    vi.mocked(api.put).mockRejectedValueOnce(new Error('offline'));
    await expect(saveKibLookChange({ style: 'pure-visor' })).rejects.toThrow('offline');
    expect(showToast).toHaveBeenCalled();
    expect(currentKibLookPrefs().style).toBe('matte-ceramic');

    focusKibLookCard(document);
    expect(card?.classList.contains('is-highlighted')).toBe(true);
  });

  it('awaits async cold-open Customize Kib shortcuts in Settings -> Kib and Ask Kib header', async () => {
    mountBuddyDom();
    const secMatch = MGMT_HTML.match(/<section id="mgmt-pane-kib-look"[\s\S]*?<\/section>/);
    const openSection = vi.fn(async () => {
      // Simulate cold lazy mount of Settings -> Look DOM
      if (!document.getElementById('mgmt-pane-kib-look')) {
        const wrap = document.createElement('div');
        wrap.innerHTML = secMatch?.[0] || '';
        document.body.appendChild(wrap.firstElementChild || wrap);
      }
    });
    /** @type {any} */ (window).openManagementSection = openSection;
    const focusSpy = vi.fn();
    const bootSpy = vi.fn();
    const offFocus = KibotoEventBus.on('kib:focus-look', focusSpy);
    const offBoot = KibotoEventBus.on('boot:shown', bootSpy);

    await saveMyKib({ buddy: false });
    expect(bootSpy).toHaveBeenCalledWith({ name: 'nokib', shown: true }, expect.anything());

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
    await vi.waitFor(() => expect(focusSpy).toHaveBeenCalled());
    expect(openSection).toHaveBeenCalledWith('settings/you/look');
    expect(document.getElementById('mgmt-pane-kib-look')?.classList.contains('is-highlighted')).toBe(true);

    // Ask Kib header button
    openSection.mockClear();
    focusSpy.mockClear();
    const win = ensureKibWindow();
    const headerBtn = /** @type {HTMLElement | null} */ (win.querySelector('[data-kibw="customize"]'));
    expect(headerBtn).not.toBeNull();
    headerBtn?.click();
    await vi.waitFor(() => expect(focusSpy).toHaveBeenCalled());
    expect(openSection).toHaveBeenCalledWith('settings/you/look');

    offFocus?.();
    offBoot?.();
  });

  it('resolves settings/you/look lazy section and keeps state specificity above base without !important', async () => {
    const { resolveLazySectionId } = await vi.importActual('../management-dom.js');
    expect(resolveLazySectionId('settings/you/look')).toBe('mgmt-sec-wallpaper');
    expect(resolveLazySectionId('you/look')).toBe('mgmt-sec-wallpaper');
    const lazyCss = fs.readFileSync(path.join(ROOT, 'src/styles/kib-buddy-lazy.css'), 'utf8');
    expect(lazyCss).toContain('.kib-buddy[data-state="thinking"] .kb-ring');
    expect(lazyCss).toContain('.kib-buddy[data-state="standby"] .kb-body');
    expect(lazyCss).toContain('.kib-buddy[data-state="indexing"] .kb-eyes');
    expect(lazyCss).toContain('.os-dock-container .kib-buddy .kib-buddy-art :is(');
    expect(lazyCss).not.toContain('!important');
  });
});
