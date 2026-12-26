import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import { getLanguage, setLanguage } from '../i18n.js';
import {
  cleanHostLabel,
  clearPhoneHeader,
  enablePhoneShell,
  isRootTabPage,
  refreshHealth,
  setPhoneHeader,
  updateStatus,
} from '../components/phone-shell.js';
import { syncSettingsNav } from '../components/management/settings-nav.js';
import { toggleUserProfileFlyout } from '../components/dock/user-flyout.js';
import { openMobileSheet, showBottomSheet } from '../mobile-sheet.js';
import { attachMobileOverflowBar } from '../ui/mobile-primitives.js';

function pointerEv(type, { clientY = 0, timeStamp = 0, pointerId = 1, button = 0 } = {}) {
  const ev = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(ev, 'clientY', { value: clientY });
  Object.defineProperty(ev, 'pointerId', { value: pointerId });
  Object.defineProperty(ev, 'button', { value: button });
  if (timeStamp) Object.defineProperty(ev, 'timeStamp', { value: timeStamp });
  return ev;
}

function mountNavbar() {
  document.body.innerHTML = `
    <header class="suite-navbar">
      <div class="suite-brand">
        <svg id="suite-brand-icon"></svg>
        <span class="suite-title" id="suite-brand-title">KIBOTO</span>
        <span class="suite-badge" id="suite-brand-badge">Beta</span>
        <div id="topbar-user-pill" class="topbar-user-pill" tabindex="0" role="button" aria-expanded="false">
          <div id="topbar-user-avatar"><span id="topbar-user-avatar-initial">A</span></div>
          <span id="topbar-user-display-name" class="topbar-user-name">Alex</span>
        </div>
      </div>
      <div class="suite-telemetry-pills">
        <button type="button" id="topbar-jobs-btn" class="topbar-jobs-btn"><span id="topbar-jobs-count" hidden></span></button>
        <select id="suite-lang-select" class="language-picker-select">
          <option value="en">English</option>
          <option value="de">Deutsch</option>
          <option value="zh">中文</option>
          <option value="fr">Français</option>
          <option value="es">Español</option>
        </select>
        <button id="hw-drawer-btn" class="suite-toolkit-btn" type="button">Hardware</button>
      </div>
    </header>
  `;
}

describe('Mobile 2.0 Wave 1: CSS Safe-Area, Typography rem, Contrast, OLED, Light 2.0 & Fallbacks', () => {
  it('scopes 23-mobile-stacked.css and collections-lazy.css off phone-shell and styles .phone-tab-pill active rim', () => {
    const stacked = fs.readFileSync('frontend/src/styles/23-mobile-stacked.css', 'utf8');
    expect(stacked).toContain('body:not(.phone-shell) .suite-navbar {');
    expect(stacked).not.toMatch(/^\s*\.suite-navbar\s*\{/m);

    const collections = fs.readFileSync('frontend/src/styles/collections-lazy.css', 'utf8');
    expect(collections).toContain(
      'body.kb-collection:not(.lcd-direct):not(.theme-oled):not([data-performance-mode="eco"]):not(.phone-shell) :is(.os-dock, .suite-navbar, .kib-buddy)'
    );

    const phone = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
    expect(phone).toContain('height: calc(52px + var(--sat));');
    expect(phone).toContain('position: fixed;');
    expect(phone).toContain('-webkit-backdrop-filter: none; backdrop-filter: none;');
    expect(phone).toContain('border-radius: 999px;');
    expect(phone).toContain('.phone-tab.is-current .phone-tab-pill {');
    expect(phone).not.toContain('.phone-tab-ic');
    expect(phone).toContain('box-shadow: inset 0 0 0 1px rgba(var(--brand-rgb), 0.28);');
  });

  it('uses rem/var(--kb-fs-*) typography, opaque Light Mode 2.0 chrome, OLED pure-black, Eco & vibrant squircles', () => {
    const phone = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
    const touch = fs.readFileSync('frontend/src/styles/61-touch.css', 'utf8');
    const prim = fs.readFileSync('frontend/src/styles/mobile-primitives.css', 'utf8');
    const sheet = fs.readFileSync('frontend/src/styles/mobile-bottom-sheet.css', 'utf8');
    const startLazy = fs.readFileSync('frontend/src/styles/start-phone-lazy.css', 'utf8');
    const hwDrawer = fs.readFileSync('frontend/src/styles/hardware-drawer.css', 'utf8');
    const toolkit = fs.readFileSync('frontend/src/styles/07-toolkit-drawer.css', 'utf8');

    // Zero hardcoded px font-sizes (including fallbacks) in core phone stylesheets
    expect(phone).not.toMatch(/font-size:\s*[^;]*\d+(?:\.\d+)?px/);
    expect(touch).not.toMatch(/font-size:\s*[^;]*\d+(?:\.\d+)?px/);
    expect(sheet).not.toMatch(/font-size:\s*[^;]*\d+(?:\.\d+)?px/);

    // OLED & Eco tab bar (Light+Eco stays opaque --role-n0) + Light Mode 2.0 borderless box-shadow reset & elevated health card
    expect(phone).toContain('body.theme-oled:not(.theme-light) .phone-tabs');
    expect(phone).toContain('background: var(--c-bg);');
    expect(phone).toContain('[data-performance-mode="eco"] body.phone-shell:not(.theme-light) .phone-tabs');
    expect(phone).toContain('box-shadow: none;');
    expect(phone).toContain(':root body.theme-light.phone-shell .phone-health .ov-status');
    // Light Mode 2.0 does not force monochrome --role-n2 on .phone-pin-ic
    expect(phone).not.toMatch(
      /:root body\.theme-light\.phone-shell \.phone-pin-ic,[\s\S]{0,160}background: var\(--role-n2\);/
    );
    expect(phone).toContain(
      ':root body.theme-light.phone-shell .phone-pin-tile:is([data-app-id="photos"], [data-app-id="calendar"]) .phone-pin-ic'
    );

    // Shared fullscreen & extended keyboard-open rules in 61-touch.css
    expect(touch).toContain('body.phone-shell .kb-phone-fullscreen');
    expect(touch).toContain('body.phone-shell.kb-phone-fs-open .suite-navbar');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open #vm-console-window');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open .vm-rdp-window');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open #containers-manager-window');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open dialog.hs-dialog');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open dialog.bxv-dialog');
    expect(touch).toContain('body.phone-shell.kb-keyboard-open dialog.dt-dialog');
    expect(touch).toContain('body.phone-page-open:not(.phone-root-tab) .suite-navbar #topbar-user-pill');

    // mobile-primitives.css title token, Light Mode WCAG AA contrast, touch-action on head & OLED backdrop
    expect(prim).toContain('font-size: var(--kb-fs-title, 1rem);');
    expect(prim).not.toContain('--kb-fs-md');
    expect(prim).toContain('color: var(--role-n9, var(--muted));');
    expect(prim).not.toContain('--role-n8');
    expect(prim).toMatch(/\.mp-overflow-head\s*\{[^}]*touch-action:\s*none;/);
    expect(prim).toContain('opacity: var(--kb-sheet-backdrop-opacity, 1);');
    expect(prim).toContain('body.theme-oled:not(.theme-light) .mp-overflow-dialog::backdrop');

    // mobile-bottom-sheet.css OLED + restored focus-visible outline + 24px radius
    expect(sheet).toContain('body.theme-oled:not(.theme-light) .mobile-bottom-sheet');
    expect(sheet).toContain('border-radius: 24px 24px 0 0;');
    expect(sheet).toContain('.sheet-action-item:focus-visible');
    expect(sheet).toContain('outline: 2px solid var(--focus-ring);');

    // start-phone-lazy.css Light Mode scrim + elevation shadow
    expect(startLazy).toContain('body.theme-light .phone-all-picker');
    expect(startLazy).toContain('rgba(var(--role-ink-rgb), 0.38)');
    expect(startLazy).toContain('box-shadow: var(--kb-elev-3);');

    // Missing dark fallbacks fixed
    expect(hwDrawer).toContain('var(--lt-b-1f3337ff, var(--kb-glaze-12))');
    expect(toolkit).toContain('var(--lt-b-15282cff, var(--card))');
  });
});

describe('Mobile 2.0 Wave 1: Root-Tab vs Drilled-Page Chrome & Home Brand Emblem', () => {
  beforeEach(() => {
    enablePhoneShell(false);
    sessionStorage.clear();
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
  });

  afterEach(() => {
    enablePhoneShell(false);
    sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('renders canonical Neo-Flat Pop mascot, filters 12-char hex container IDs, and shows live status dot on Home', async () => {
    expect(cleanHostLabel('')).toBe('');
    expect(cleanHostLabel('a1b2c3d4e5f6')).toBe('');
    expect(cleanHostLabel('ABCDEF012345')).toBe('');
    expect(cleanHostLabel('kiboto.local')).toBe('kiboto.local');

    mountNavbar();
    vi.spyOn(api, 'get').mockResolvedValue({ status: 'ok', items: [] });
    enablePhoneShell(true);

    const mascot = document.getElementById('phone-bar-mascot');
    expect(mascot).not.toBeNull();
    expect(mascot.getAttribute('width')).toBe('28');
    expect(mascot.innerHTML).toContain('var(--kib-nf-case)');
    expect(mascot.innerHTML).toContain('var(--kib-nf-eye)');
    expect(mascot.innerHTML).toContain('var(--kib-nf-led)');
    expect(document.getElementById('phone-bar-title')?.textContent).toBe('Home');

    // 12-char hex container ID is ignored, keeping clean Home fallback
    updateStatus({ system: { hostname: '9f8e7d6c5b4a' } });
    expect(document.getElementById('phone-bar-title')?.textContent).toBe('Home');

    // Real hostname replaces fallback cleanly
    updateStatus({ system: { hostname: 'kiboto.local' } });
    expect(document.getElementById('phone-bar-title')?.textContent).toBe('kiboto.local');

    // Status line reserves fixed height before health arrives (zero CLS: hidden=false, is-empty=true)
    const barStatus = document.getElementById('phone-bar-status');
    expect(barStatus?.hidden).toBe(false);
    expect(barStatus?.classList.contains('is-empty')).toBe(true);
    expect(barStatus?.hasAttribute('data-live')).toBe(true);

    // Health summary updates live status dot underneath hostname and persists cache for reload parity
    await refreshHealth(true);
    expect(barStatus?.hidden).toBe(false);
    expect(barStatus?.classList.contains('is-empty')).toBe(false);
    expect(barStatus?.dataset.tone).toBe('ok');

    // Simulated reload: remounting hydrates cached hostname & status synchronously before first paint
    enablePhoneShell(false);
    mountNavbar();
    enablePhoneShell(true);
    expect(document.getElementById('phone-bar-title')?.textContent).toBe('kiboto.local');
    expect(document.getElementById('phone-bar-status')?.classList.contains('is-empty')).toBe(false);

    // Scrolling launcher toggles phone-bar-scrolled for hairline border
    const launcher = document.getElementById('phone-launcher');
    Object.defineProperty(launcher, 'scrollTop', { value: 24, configurable: true });
    launcher.dispatchEvent(new Event('scroll'));
    expect(document.body.classList.contains('phone-bar-scrolled')).toBe(true);

    // Switching to another tab clears Home's phone-bar-scrolled state
    document.querySelector('[data-phone-tab="kib"]')?.click();
    expect(document.body.classList.contains('phone-bar-scrolled')).toBe(false);

    enablePhoneShell(false);
    expect(document.getElementById('phone-bar-mascot')).toBeNull();
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.body.classList.contains('phone-bar-scrolled')).toBe(false);
  });

  it('hides #phone-back on root tabs, shows #phone-back on Kib Settings, drilled Settings after Alerts return, folders & apps', () => {
    mountNavbar();
    enablePhoneShell(true);

    // 1. Home root
    expect(document.body.classList.contains('phone-root-tab')).toBe(true);
    expect(document.getElementById('phone-back').hidden).toBe(true);

    // 2. Files root (fm-at-home-win) -> root tab, Back hidden, title = Files
    const fm = document.createElement('div');
    fm.className = 'os-window file-manager-window fm-at-home-win';
    fm.style.display = 'flex';
    fm.style.zIndex = '1200';
    fm.innerHTML =
      '<div class="os-window-header"><span class="fm-title-main">Files</span><span class="fm-title-folder">— Home</span></div>';
    document.body.appendChild(fm);
    setPhoneHeader({});
    expect(isRootTabPage(fm)).toBe(true);
    expect(document.body.classList.contains('phone-root-tab')).toBe(true);
    expect(document.getElementById('phone-back').hidden).toBe(true);
    expect(document.getElementById('phone-page-title').textContent).toBe('Files');

    // Files drilled into folder -> NOT root, Back visible
    fm.classList.remove('fm-at-home-win');
    fm.querySelector('.fm-title-folder').textContent = '— Holidays';
    setPhoneHeader({});
    expect(isRootTabPage(fm)).toBe(false);
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.getElementById('phone-back').hidden).toBe(false);
    expect(document.getElementById('phone-page-title').textContent).toBe('Holidays');
    fm.remove();

    // 3. Kib root -> root tab, Back hidden; Kib Settings (is-settings) -> drilled, Back visible
    const kib = document.createElement('div');
    kib.id = 'kib-window';
    kib.className = 'os-window kib-window';
    kib.style.display = 'flex';
    kib.style.zIndex = '1250';
    kib.innerHTML = '<div class="os-window-header"><span id="kib-window-title">Kib</span></div>';
    document.body.appendChild(kib);
    setPhoneHeader({});
    expect(isRootTabPage(kib)).toBe(true);
    expect(document.body.classList.contains('phone-root-tab')).toBe(true);
    expect(document.getElementById('phone-back').hidden).toBe(true);

    kib.classList.add('is-settings');
    setPhoneHeader({});
    expect(isRootTabPage(kib)).toBe(false);
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.getElementById('phone-back').hidden).toBe(false);
    kib.remove();

    // 4. Settings Overview root vs drilled Security sub-page (including after Alerts clears _headerOverride)
    const mgmt = document.createElement('div');
    mgmt.id = 'management-window';
    mgmt.style.display = 'flex';
    mgmt.style.zIndex = '1300';
    mgmt.innerHTML = `
      <div class="management-window-header"><span id="management-header-title-text">Settings</span></div>
      <div class="mgmt-sidebar">
        <button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view" data-settings-page="overview"><span class="mgmt-sidebar-text">Overview</span></button>
        <button class="mgmt-sidebar-item mgmt-sidebar-group" data-settings-group="security" aria-controls="p-sec"></button>
        <div id="p-sec"><button class="mgmt-sidebar-item mgmt-sidebar-page" data-mgmt-target="mgmt-sec-security" data-settings-page="security/check"><span class="mgmt-sidebar-text">Security</span></button></div>
      </div>
      <div id="mgmt-content-pane"></div>
    `;
    document.body.appendChild(mgmt);
    const hubBtn = mgmt.querySelector('[data-mgmt-target="management-hub-view"]');
    const secBtn = mgmt.querySelector('[data-mgmt-target="mgmt-sec-security"]');
    syncSettingsNav(hubBtn);
    expect(mgmt.classList.contains('is-hub')).toBe(true);
    expect(document.body.classList.contains('phone-root-tab')).toBe(true);
    expect(document.getElementById('phone-back').hidden).toBe(true);

    syncSettingsNav(secBtn);
    expect(mgmt.classList.contains('is-hub')).toBe(false);
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.getElementById('phone-back').hidden).toBe(false);

    // Simulating return from Alerts (clears _headerOverride): drilled Settings MUST still show Back
    clearPhoneHeader(mgmt);
    expect(isRootTabPage(mgmt)).toBe(false);
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.getElementById('phone-back').hidden).toBe(false);
    mgmt.remove();

    // 5. Launched app (e.g. Photos) -> NOT root, Back visible
    const photos = document.createElement('div');
    photos.id = 'photos-window';
    photos.className = 'os-window';
    photos.style.display = 'flex';
    photos.style.zIndex = '1400';
    photos.innerHTML = '<div class="os-window-title">Photos</div>';
    document.body.appendChild(photos);
    setPhoneHeader({});
    expect(isRootTabPage(photos)).toBe(false);
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.getElementById('phone-back').hidden).toBe(false);
  });
});

describe('Mobile 2.0 Wave 1: Unified Swipeable Bottom Sheets (User Profile, Language, Sheet Body & Overflow Dialog)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = 'phone-shell';
    vi.useFakeTimers();
  });

  afterEach(async () => {
    vi.useRealTimers();
    enablePhoneShell(false);
    document.body.innerHTML = '';
    document.body.className = '';
    KibotoEventBus.emit('session:user', null);
    await setLanguage('en');
    vi.restoreAllMocks();
  });

  it('opens openMobileSheet for user profile with semantic sprite icons, language switcher, preemption & resize cleanup', async () => {
    expect(openMobileSheet).toBe(showBottomSheet);
    mountNavbar();
    enablePhoneShell(true);
    KibotoEventBus.emit('session:user', {
      username: 'alex',
      display_name: 'Alex',
      role_id: 'superadmin',
      scopes: ['users:read', 'system:power'],
    });

    const pill = document.getElementById('topbar-user-pill');
    toggleUserProfileFlyout(pill);

    expect(document.getElementById('user-profile-flyout')).toBeNull();
    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).not.toBeNull();
    expect(pill.getAttribute('aria-expanded')).toBe('true');
    expect(sheet.querySelector('.sheet-subtitle')?.textContent).toContain('Administrator');

    // Semantic sprite icons only, zero emojis, zero Cmd+L, Sign out uses zi-door-open (never #i-globe)
    const items = [...sheet.querySelectorAll('.sheet-action-item')];
    expect(items.length).toBeGreaterThanOrEqual(7);
    for (const btn of items) {
      const href = btn.querySelector('.sheet-action-icon svg.ic use')?.getAttribute('href') || '';
      expect(href).toMatch(/^(?:\/zi-sprite\.svg#zi-|#i-)/);
      expect(href).not.toBe('#i-globe');
    }
    expect(sheet.querySelector('[data-sheet-item="logout"] use')?.getAttribute('href')).toBe(
      '/zi-sprite.svg#zi-door-open'
    );
    expect(sheet.textContent).not.toContain('Cmd+L');
    expect(sheet.textContent).not.toMatch(/[\u{1F300}-\u{1FAFF}]/u);
    expect(sheet.querySelector('[data-sheet-item="account"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="appearance"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="language"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="lock"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="users"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="logout"]')?.classList.contains('destructive')).toBe(true);

    // Preempting the open user sheet with another sheet clears aria-expanded & phoneUserSheet cleanly
    showBottomSheet({ title: 'Other sheet', items: [{ label: 'One' }] });
    expect(pill.getAttribute('aria-expanded')).toBe('false');
    expect(sheet.dataset.phoneUserSheet).toBeUndefined();

    // Language switcher inside user sheet opens language picker and updates #suite-lang-select
    toggleUserProfileFlyout(pill);
    /** @type {HTMLElement} */ (sheet.querySelector('[data-sheet-item="language"]')).click();
    const deBtn = /** @type {HTMLElement | null} */ (sheet.querySelector('[data-sheet-item="lang-de"]'));
    expect(deBtn).not.toBeNull();
    deBtn.click();
    expect(/** @type {HTMLSelectElement} */ (document.getElementById('suite-lang-select')).value).toBe('de');
    await vi.waitFor(() => expect(getLanguage()).toBe('de'));

    // Resizing back to desktop (enablePhoneShell(false)) closes open phone user sheet cleanly
    toggleUserProfileFlyout(pill);
    expect(pill.getAttribute('aria-expanded')).toBe('true');
    enablePhoneShell(false);
    expect(pill.getAttribute('aria-expanded')).toBe('false');
    expect(sheet.dataset.phoneUserSheet).toBeUndefined();
  });

  it('hides People & permissions for non-admin users and formats role via formatRole', () => {
    mountNavbar();
    document.body.classList.add('phone-shell');
    KibotoEventBus.emit('session:user', {
      username: 'sam',
      display_name: 'Sam',
      role_id: 'share_user',
      scopes: ['shares:read'],
    });

    const pill = document.getElementById('topbar-user-pill');
    toggleUserProfileFlyout(pill);

    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="users"]')).toBeNull();
    expect(sheet.querySelector('[data-sheet-item="power"]')).toBeNull();
    expect(sheet.querySelector('.sheet-subtitle')?.textContent).toBe('@sam · Family member');
  });

  it('allows downward swipe-to-dismiss on .sheet-content at scrollTop === 0, bails on upward scroll drag, and blocks when scrolled', () => {
    const onCancel = vi.fn();
    showBottomSheet({
      title: 'Body Swipe',
      items: [{ iconHref: '/zi-sprite.svg#zi-user', label: 'Account' }],
      onCancel,
    });
    const sheet = /** @type {HTMLElement} */ (document.getElementById('mobile-bottom-sheet'));
    const content = /** @type {HTMLElement} */ (sheet.querySelector('.sheet-content'));
    Object.defineProperty(content, 'scrollHeight', { value: 400, configurable: true });
    Object.defineProperty(content, 'clientHeight', { value: 200, configurable: true });

    // Upward drag inside scrollable body at scrollTop === 0 bails cleanly (no upward rubber-band hijacking scroll)
    Object.defineProperty(content, 'scrollTop', { value: 0, configurable: true });
    content.dispatchEvent(pointerEv('pointerdown', { clientY: 200, timeStamp: 10 }));
    content.dispatchEvent(pointerEv('pointermove', { clientY: 120, timeStamp: 50 }));
    vi.advanceTimersByTime(16);
    expect(sheet.style.transform).toBe('');
    content.dispatchEvent(pointerEv('pointerup', { clientY: 120, timeStamp: 50 }));
    expect(onCancel).not.toHaveBeenCalled();

    // Scrolled body does NOT dismiss
    Object.defineProperty(content, 'scrollTop', { value: 40, configurable: true });
    content.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 100 }));
    content.dispatchEvent(pointerEv('pointermove', { clientY: 260, timeStamp: 140 }));
    content.dispatchEvent(pointerEv('pointerup', { clientY: 260, timeStamp: 140 }));
    expect(onCancel).not.toHaveBeenCalled();

    // At scrollTop === 0, swiping down on body dismisses smoothly
    Object.defineProperty(content, 'scrollTop', { value: 0, configurable: true });
    content.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 500 }));
    content.dispatchEvent(pointerEv('pointermove', { clientY: 240, timeStamp: 550 }));
    content.dispatchEvent(pointerEv('pointerup', { clientY: 240, timeStamp: 550 }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it('wires attachSheetSwipe onto .mp-overflow-dialog drag handle and updates dialog backdrop opacity live', () => {
    const bar = document.createElement('div');
    bar.innerHTML = '<button type="button" data-mobile-overflow>Export</button>';
    document.body.appendChild(bar);

    const ctrl = attachMobileOverflowBar(bar, { title: 'Tools' });
    ctrl.open();

    const dlg = /** @type {HTMLElement | null} */ (document.querySelector('.mp-overflow-dialog'));
    expect(dlg).not.toBeNull();
    const sheet = /** @type {HTMLElement} */ (dlg.querySelector('.mp-overflow-sheet'));
    sheet.getBoundingClientRect = () => /** @type {any} */ ({ height: 300 });
    const handle = /** @type {HTMLElement} */ (dlg.querySelector('.mp-overflow-handle'));
    expect(handle).not.toBeNull();

    handle.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 100 }));
    handle.dispatchEvent(pointerEv('pointermove', { clientY: 190, timeStamp: 160 }));
    vi.advanceTimersByTime(16);
    expect(parseFloat(dlg.style.getPropertyValue('--kb-sheet-backdrop-opacity'))).toBeCloseTo(0.7, 1);

    handle.dispatchEvent(pointerEv('pointerup', { clientY: 240, timeStamp: 200 }));
    expect(document.querySelector('.mp-overflow-dialog')).toBeNull();

    ctrl.destroy();
  });
});
