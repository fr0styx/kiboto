import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { api } from '../api.js';
import {
  cleanHostLabel,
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
        <button id="hw-drawer-btn" class="suite-toolkit-btn" type="button">Hardware</button>
      </div>
    </header>
  `;
}

describe('Mobile 2.0 Wave 1: CSS Safe-Area, Typography rem, Contrast, OLED, Light 2.0 & Fallbacks', () => {
  it('scopes 23-mobile-stacked.css .suite-navbar off phone-shell and preserves safe-area geometry', () => {
    const stacked = fs.readFileSync('frontend/src/styles/23-mobile-stacked.css', 'utf8');
    expect(stacked).toContain('body:not(.phone-shell) .suite-navbar {');
    expect(stacked).not.toMatch(/^\s*\.suite-navbar\s*\{/m);

    const phone = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
    expect(phone).toContain('height: calc(52px + var(--sat));');
    expect(phone).toContain('position: fixed;');
    expect(phone).toContain('-webkit-backdrop-filter: none; backdrop-filter: none;');
    expect(phone).toContain('border-radius: 999px;');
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

    // Zero hardcoded px font-sizes in core phone stylesheets
    expect(phone).not.toMatch(/font-size:\s*\d+(?:\.\d+)?px/);
    expect(touch).not.toMatch(/font-size:\s*\d+(?:\.\d+)?px/);
    expect(sheet).not.toMatch(/font-size:\s*\d+(?:\.\d+)?px/);

    // OLED & Eco tab bar + Light Mode 2.0 opaque bar & elevated health card
    expect(phone).toContain('body.theme-oled:not(.theme-light) .phone-tabs');
    expect(phone).toContain('background: var(--c-bg);');
    expect(phone).toContain('[data-performance-mode="eco"] body.phone-shell .phone-tabs');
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

    // mobile-primitives.css title token & Light Mode WCAG AA contrast
    expect(prim).toContain('font-size: var(--kb-fs-title, 1rem);');
    expect(prim).not.toContain('--kb-fs-md');
    expect(prim).toContain('color: var(--role-n9, var(--muted));');
    expect(prim).not.toContain('--role-n8');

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
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
  });

  afterEach(() => {
    enablePhoneShell(false);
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

    // Health summary updates live status dot underneath hostname
    await refreshHealth(true);
    const barStatus = document.getElementById('phone-bar-status');
    expect(barStatus?.hidden).toBe(false);
    expect(barStatus?.dataset.tone).toBe('ok');

    // Scrolling launcher toggles phone-bar-scrolled for hairline border
    const launcher = document.getElementById('phone-launcher');
    Object.defineProperty(launcher, 'scrollTop', { value: 24, configurable: true });
    launcher.dispatchEvent(new Event('scroll'));
    expect(document.body.classList.contains('phone-bar-scrolled')).toBe(true);

    enablePhoneShell(false);
    expect(document.getElementById('phone-bar-mascot')).toBeNull();
    expect(document.body.classList.contains('phone-root-tab')).toBe(false);
    expect(document.body.classList.contains('phone-bar-scrolled')).toBe(false);
  });

  it('hides #phone-back and sets body.phone-root-tab on all 5 root tabs, and shows #phone-back only when drilled', () => {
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

    // 3. Kib root -> root tab, Back hidden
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
    kib.remove();

    // 4. Settings Overview root vs drilled group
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
    expect(document.body.classList.contains('phone-root-tab')).toBe(true);
    expect(document.getElementById('phone-back').hidden).toBe(true);

    syncSettingsNav(secBtn);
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

describe('Mobile 2.0 Wave 1: Unified Swipeable Bottom Sheets (User Profile, Sheet Body & Overflow Dialog)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = 'phone-shell';
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    document.body.innerHTML = '';
    document.body.className = '';
    KibotoEventBus.emit('session:user', null);
    vi.restoreAllMocks();
  });

  it('opens openMobileSheet for user profile on phone-shell with #i-* SVG icons only, zero emojis, zero Cmd+L', () => {
    expect(openMobileSheet).toBe(showBottomSheet);
    mountNavbar();
    document.body.classList.add('phone-shell');
    KibotoEventBus.emit('session:user', {
      username: 'alex',
      display_name: 'Alex',
      role_id: 'superadmin',
      scopes: ['system:power'],
    });

    const pill = document.getElementById('topbar-user-pill');
    toggleUserProfileFlyout(pill);

    expect(document.getElementById('user-profile-flyout')).toBeNull();
    const sheet = document.getElementById('mobile-bottom-sheet');
    expect(sheet).not.toBeNull();
    expect(pill.getAttribute('aria-expanded')).toBe('true');

    // Clean SVG sprite icons on every action, zero emojis, zero Cmd+L
    const items = [...sheet.querySelectorAll('.sheet-action-item')];
    expect(items.length).toBeGreaterThanOrEqual(6);
    for (const btn of items) {
      const use = btn.querySelector('.sheet-action-icon svg.ic use');
      expect(use?.getAttribute('href')).toMatch(/^#i-/);
    }
    expect(sheet.textContent).not.toContain('Cmd+L');
    expect(sheet.textContent).not.toMatch(/[\u{1F300}-\u{1FAFF}]/u);
    expect(sheet.querySelector('[data-sheet-item="account"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="appearance"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="lock"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="users"]')).not.toBeNull();
    expect(sheet.querySelector('[data-sheet-item="logout"]')?.classList.contains('destructive')).toBe(true);

    // Dismissing resets aria-expanded
    /** @type {HTMLElement} */ (document.getElementById('sheet-cancel-btn')).click();
    expect(pill.getAttribute('aria-expanded')).toBe('false');
  });

  it('allows swipe-to-dismiss on .sheet-content when scrollTop === 0 and blocks when scrolled', () => {
    const onCancel = vi.fn();
    showBottomSheet({
      title: 'Body Swipe',
      items: [{ iconHref: '#i-shield', label: 'Account' }],
      onCancel,
    });
    const sheet = /** @type {HTMLElement} */ (document.getElementById('mobile-bottom-sheet'));
    const content = /** @type {HTMLElement} */ (sheet.querySelector('.sheet-content'));

    // Scrolled body does NOT dismiss
    Object.defineProperty(content, 'scrollTop', { value: 40, configurable: true });
    Object.defineProperty(content, 'scrollHeight', { value: 400, configurable: true });
    Object.defineProperty(content, 'clientHeight', { value: 200, configurable: true });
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

  it('wires attachSheetSwipe onto .mp-overflow-dialog drag handle so swiping down closes the overflow sheet', () => {
    const bar = document.createElement('div');
    bar.innerHTML = '<button type="button" data-mobile-overflow>Export</button>';
    document.body.appendChild(bar);

    const ctrl = attachMobileOverflowBar(bar, { title: 'Tools' });
    ctrl.open();

    const dlg = document.querySelector('.mp-overflow-dialog');
    expect(dlg).not.toBeNull();
    const handle = /** @type {HTMLElement} */ (dlg.querySelector('.mp-overflow-handle'));
    expect(handle).not.toBeNull();

    handle.dispatchEvent(pointerEv('pointerdown', { clientY: 100, timeStamp: 100 }));
    handle.dispatchEvent(pointerEv('pointermove', { clientY: 240, timeStamp: 140 }));
    handle.dispatchEvent(pointerEv('pointerup', { clientY: 240, timeStamp: 140 }));
    expect(document.querySelector('.mp-overflow-dialog')).toBeNull();

    ctrl.destroy();
  });
});
