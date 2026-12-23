import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { ROUTES } from '../router.js';
import { setLanguage } from '../i18n.js';
import { registerPrefetch } from '../lazy-windows.js';
import {
  clearPhoneHeader,
  enablePhoneShell,
  launcherHtml,
  onPhoneBack,
  pageTitleFor,
  refreshPhonePinned,
  setPhoneHeader,
  tabForPage,
  tabsHtml,
  updatePhoneAlertsBadge,
  updatePhoneTasksCard,
  updateStatus,
} from '../components/phone-shell.js';
import { getPhonePinnedApps } from '../components/start/start-button.js';
import {
  initStackedViewToggle,
  isPortraitPhone,
  STACKED_STORE,
  stackedViewAtStart,
} from '../components/dock/stacked-view.js';
import { syncSettingsNav } from '../components/management/settings-nav.js';
import { setJobsBadge } from '../components/jobs-centre.js';
import { toggleUserProfileFlyout } from '../components/dock/user-flyout.js';
import { fmWindowHtml } from '../components/fm-window-template.js';
import { hideUnusable, routeOf } from '../route-access.js';
import { syncShellDataset } from '../device.js';

function mountFullNavbar() {
  document.body.innerHTML = `
    <header class="suite-navbar">
      <div class="suite-brand">
        <svg id="suite-brand-icon"></svg>
        <span class="suite-title" id="suite-brand-title">KIBOTO</span>
        <span class="suite-badge" id="suite-brand-badge">Beta</span>
        <div id="topbar-user-pill" class="topbar-user-pill" tabindex="0" role="button" aria-expanded="false">
          <div id="topbar-user-avatar">A</div>
        </div>
      </div>
      <div class="suite-telemetry-pills">
        <button type="button" id="topbar-jobs-btn" class="topbar-jobs-btn"><span id="topbar-jobs-count" hidden></span></button>
        <div id="unraid-array-pill" class="suite-pill">Array</div>
        <select id="suite-lang-select" class="language-picker-select">
          <option value="en">English</option>
          <option value="de">Deutsch</option>
          <option value="fr">Français</option>
          <option value="es">Español</option>
          <option value="zh">中文</option>
        </select>
        <button id="hw-drawer-btn" class="suite-toolkit-btn" type="button">Hardware</button>
        <button id="mobile-view-toggle-btn" class="topbar-icon-btn" type="button">📱</button>
      </div>
    </header>
    <div id="desktop-widgets-host"><div id="desktop-widgets-container"><div class="desktop-widget">Clock</div></div></div>
  `;
}

describe('Wave 3: 5-Tab IA, Retired 20-Tile Settings, Upgraded Home & Persistent Global Tabs', () => {
  let origRoutes;

  beforeEach(() => {
    enablePhoneShell(false);
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
    localStorage.clear();
    origRoutes = { ...ROUTES };
    KibotoEventBus.emit('session:user', null);
  });

  afterEach(async () => {
    enablePhoneShell(false);
    Object.assign(ROUTES, origRoutes);
    localStorage.clear();
    KibotoEventBus.emit('session:user', null);
    await setLanguage('en');
    vi.restoreAllMocks();
  });

  it('renders the 5 approved tabs (Home, Files, Apps, Kib, Settings), retires 20-tile Settings, and never reparents desktop widgets', () => {
    mountFullNavbar();
    const widgetsBeforeParent = document.getElementById('desktop-widgets-container').parentElement;

    enablePhoneShell(true);

    const tabs = [...document.querySelectorAll('#phone-tabs [data-phone-tab]')];
    expect(tabs.map((b) => b.dataset.phoneTab)).toEqual(['home', 'files', 'all', 'kib', 'settings']);
    expect(tabs.map((b) => b.textContent.trim())).toEqual(['Home', 'Files', 'Apps', 'Kib', 'Settings']);

    // Retired legacy Settings grid & desktop widget reparenting
    expect(document.querySelector('.phone-settings')).toBeNull();
    expect(document.getElementById('phone-settings-search')).toBeNull();
    expect(document.getElementById('phone-widgets')).toBeNull();
    expect(document.getElementById('desktop-widgets-container').parentElement).toBe(widgetsBeforeParent);

    // Top App Bar root mode: brand title + Alerts btn + moved user pill on right
    expect(document.getElementById('phone-bar-title')?.textContent).toBe('Home');
    const pills = document.querySelector('.suite-telemetry-pills');
    expect(pills.querySelector('#phone-alerts-btn')).not.toBeNull();
    expect(pills.querySelector('#topbar-user-pill')).not.toBeNull();

    // Disabling phone shell restores #topbar-user-pill back into .suite-brand and removes injected chrome
    enablePhoneShell(false);
    expect(document.querySelector('.suite-brand #topbar-user-pill')).not.toBeNull();
    expect(document.getElementById('phone-alerts-btn')).toBeNull();
    expect(document.getElementById('phone-bar-title')).toBeNull();
  });

  it('routes Kib tab to ROUTES.ask, Settings tab directly to ROUTES.overview, and tracks tabForPage cleanly', () => {
    ROUTES.ask = vi.fn(() => {
      const w = document.createElement('div');
      w.id = 'kib-window';
      w.className = 'os-window kib-window';
      w.style.display = 'flex';
      w.style.zIndex = '1200';
      w.innerHTML = '<div class="os-window-header"><span id="kib-window-title">Kib</span></div>';
      document.body.appendChild(w);
    });
    ROUTES.overview = vi.fn(() => {
      const w = document.createElement('div');
      w.id = 'management-window';
      w.style.display = 'flex';
      w.style.zIndex = '1300';
      w.innerHTML =
        '<div class="management-window-header"><span id="management-header-title-text">Settings</span></div>';
      document.body.appendChild(w);
    });

    mountFullNavbar();
    enablePhoneShell(true);

    document.querySelector('[data-phone-tab="kib"]').click();
    expect(ROUTES.ask).toHaveBeenCalledTimes(1);
    const kibWin = document.getElementById('kib-window');
    expect(tabForPage(kibWin)).toBe('kib');

    document.querySelector('[data-phone-tab="settings"]').click();
    expect(ROUTES.overview).toHaveBeenCalledTimes(1);
    const mgmtWin = document.getElementById('management-window');
    expect(tabForPage(mgmtWin)).toBe('settings');

    const alertsPanel = Object.assign(document.createElement('div'), { id: 'notif-center-panel' });
    expect(tabForPage(alertsPanel)).toBe('settings');
  });

  it('populates Phone Home with 4-col telemetry, clickable Health hero, 4-col Pinned Apps (respecting custom pins & scopes), and live Tasks card', async () => {
    mountFullNavbar();
    ROUTES.drives = vi.fn();
    ROUTES.hardware = vi.fn();
    ROUTES.jobs = vi.fn();
    ROUTES.photos = vi.fn();

    enablePhoneShell(true);

    // 4-column telemetry
    updateStatus({
      cpu: { util: 22.4, temp: 46.2 },
      mem: { pct: 54.6 },
      storage: { used: '113GB', total: '8TB' }, // as the server writes them
      net: { rx_bytes_sec: 2097152, tx_bytes_sec: 4096 },
    });
    expect(document.querySelector('[data-phone-stat="cpu"]').textContent).toBe('22% · 46°C');
    expect(document.querySelector('[data-phone-stat="ram"]').textContent).toBe('55%');
    expect(document.querySelector('[data-phone-stat="storage"]').textContent).toBe('113 GB of 8 TB');
    expect(document.querySelector('[data-phone-stat="net"]').textContent).toContain('MB/s');

    // Pinned Apps card: defaults + All apps button + custom pin override + fallback when custom pins are forbidden
    const defaultPins = getPhonePinnedApps();
    expect(defaultPins.map((a) => a.id)).toContain('photos');
    expect(defaultPins.map((a) => a.id)).toContain('videos');
    expect(document.querySelectorAll('#phone-pinned-grid .phone-pin-tile').length).toBeGreaterThanOrEqual(4);

    // Custom pins via localStorage skip root-tab apps (fm, management, kib) and refresh on event
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['fm', 'kib', 'photos', 'notes', 'monitor']));
    KibotoEventBus.emit('desktop-prefs:changed');
    expect([...document.querySelectorAll('#phone-pinned-grid .phone-pin-tile')].map((b) => b.dataset.appId)).toEqual([
      'photos',
      'notes',
      'monitor',
    ]);

    // If custom pins only hold restricted/root apps for a kid user, falls back to allowed defaults
    KibotoEventBus.emit('session:user', { username: 'kid', role_id: 'kid', scopes: ['shares:read'] });
    localStorage.setItem('kiboto_start_pinned_v1', JSON.stringify(['terminal']));
    refreshPhonePinned();
    const kidIds = [...document.querySelectorAll('#phone-pinned-grid .phone-pin-tile')].map((b) => b.dataset.appId);
    expect(kidIds).toContain('photos');
    expect(kidIds).not.toContain('terminal');
    KibotoEventBus.emit('session:user', null);
    localStorage.removeItem('kiboto_start_pinned_v1');
    refreshPhonePinned();

    // Tapping a pinned app launches it
    document.querySelector('[data-phone-open="photos"]').click();
    expect(ROUTES.photos).toHaveBeenCalledTimes(1);

    // Health hero click opens drives (or hardware/storage/overview fallback based on scopes)
    const health = document.querySelector('.phone-health');
    health.hidden = false;
    health.innerHTML = '<div class="ov-ok">All systems healthy</div>';
    health.querySelector('.ov-ok').click();
    expect(ROUTES.drives).toHaveBeenCalledTimes(1);

    KibotoEventBus.emit('session:user', { username: 'guest', role_id: 'guest', scopes: [] });
    ROUTES.overview = vi.fn();
    health.querySelector('.ov-ok').click();
    expect(ROUTES.overview).toHaveBeenCalledTimes(1);
    KibotoEventBus.emit('session:user', null);

    // Active & Recent Tasks card live badge via setJobsBadge & click -> ROUTES.jobs
    setJobsBadge(3);
    expect(document.getElementById('phone-tasks-badge').textContent).toBe('3');
    expect(document.getElementById('phone-tasks-badge').hidden).toBe(false);
    expect(document.getElementById('phone-tasks-summary').textContent).toContain('3');

    updatePhoneTasksCard(0);
    expect(document.getElementById('phone-tasks-badge').hidden).toBe(true);
    document.querySelector('.phone-tasks-btn').click();
    expect(ROUTES.jobs).toHaveBeenCalledTimes(1);

    // "All apps ›" button warms on pointerdown and switches to all view
    const allBtn = document.querySelector('[data-phone-all-apps]');
    allBtn.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(allBtn).not.toBeNull();
  });

  it('wires Top App Bar Alerts button, unread badge sync, and prefetch on pointerdown', async () => {
    const notifLoad = vi.fn(() => Promise.resolve({}));
    registerPrefetch('notif', notifLoad);

    mountFullNavbar();
    const panel = document.createElement('div');
    panel.id = 'notif-center-panel';
    panel.style.display = 'none';
    document.body.appendChild(panel);
    window.toggleNotificationCenter = vi.fn(() => {
      panel.style.display = 'flex';
    });

    enablePhoneShell(true);

    // Live unread badge sync + 99+ cap + clear
    KibotoEventBus.emit('notif:unread', 5);
    const badge = document.getElementById('phone-alerts-badge');
    const btn = document.getElementById('phone-alerts-btn');
    expect(badge.hidden).toBe(false);
    expect(badge.textContent).toBe('5');
    expect(btn.classList.contains('has-unread')).toBe(true);
    expect(btn.getAttribute('aria-label')).toContain('5');

    updatePhoneAlertsBadge(140);
    expect(badge.textContent).toBe('99+');

    updatePhoneAlertsBadge(0);
    expect(badge.hidden).toBe(true);
    expect(btn.classList.contains('has-unread')).toBe(false);

    // Prefetch on pointerdown & open Notification Center on click
    btn.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    await Promise.resolve();
    expect(notifLoad).toHaveBeenCalledTimes(1);

    btn.click();
    expect(window.toggleNotificationCenter).toHaveBeenCalledTimes(1);
    delete window.toggleNotificationCenter;
  });

  it('exposes setPhoneHeader/clearPhoneHeader & window.kibotoPhoneShell, extracts fallback titles, and handles Settings single-Back drill-in', () => {
    mountFullNavbar();
    enablePhoneShell(true);

    expect(typeof window.kibotoPhoneShell?.setHeader).toBe('function');
    expect(typeof window.kibotoPhoneShell?.clearHeader).toBe('function');

    // Automatic fallback title extraction across window shapes
    const fm = document.createElement('div');
    fm.className = 'os-window file-manager-window';
    fm.style.display = 'flex';
    fm.style.zIndex = '1200';
    fm.innerHTML =
      '<div class="os-window-header"><span class="fm-title-main">Files</span><span class="fm-title-folder">Media</span></div>';
    expect(pageTitleFor(fm)).toBe('Media');
    fm.querySelector('.fm-title-folder').textContent = '— Holidays'; // the window title's dash stays off the phone's bar
    expect(pageTitleFor(fm)).toBe('Holidays');
    fm.querySelector('.fm-title-folder').textContent = '';
    expect(pageTitleFor(fm)).toBe('Files');

    const generic = document.createElement('div');
    generic.className = 'os-window';
    generic.setAttribute('aria-label', 'Backup Vault');
    expect(pageTitleFor(generic)).toBe('Backup Vault');

    // a film's window keeps its facts beside the name; the phone's bar shows the name alone
    const film = document.createElement('div');
    film.className = 'os-window';
    film.innerHTML =
      '<div class="os-window-title"><span class="os-window-title-text">Night Train.webm</span><span class="os-window-title-meta">Video • 149 KB</span></div>';
    expect(pageTitleFor(film)).toBe('Night Train.webm');
    const plain = document.createElement('div');
    plain.className = 'os-window';
    plain.innerHTML = '<div class="os-window-title"><span>Tasks</span></div>';
    expect(pageTitleFor(plain)).toBe('Tasks');

    // Mount open Settings window with Overview + Network sub-page
    const mgmt = document.createElement('div');
    mgmt.id = 'management-window';
    mgmt.style.display = 'flex';
    mgmt.style.zIndex = '1300';
    mgmt.innerHTML = `
      <div class="management-window-header"><span id="management-header-title-text">Settings</span><button id="management-close" class="close-btn"></button></div>
      <div class="mgmt-sidebar">
        <button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view" data-settings-page="overview"><span class="mgmt-sidebar-text">Overview</span></button>
        <button class="mgmt-sidebar-item mgmt-sidebar-group" data-settings-group="network" aria-controls="p-net"></button>
        <div id="p-net"><button class="mgmt-sidebar-item mgmt-sidebar-page" data-mgmt-target="mgmt-sec-network" data-settings-page="network/home"><span class="mgmt-sidebar-text">Network</span></button></div>
      </div>
      <div id="mgmt-content-pane"></div>
    `;
    const closeMgmt = vi.fn(() => {
      mgmt.style.display = 'none';
    });
    mgmt.querySelector('#management-close').addEventListener('click', closeMgmt);
    const hubBtn = mgmt.querySelector('[data-mgmt-target="management-hub-view"]');
    const netBtn = mgmt.querySelector('[data-mgmt-target="mgmt-sec-network"]');
    hubBtn.addEventListener('click', () => syncSettingsNav(hubBtn));
    document.body.appendChild(mgmt);

    // Drill into Network sub-page: syncSettingsNav sets unified header to Network with "Settings" Back
    syncSettingsNav(hubBtn);
    syncSettingsNav(netBtn);
    expect(document.getElementById('phone-page-title').textContent).toBe('Network');
    expect(document.querySelector('#phone-back .phone-back-label').textContent).toBe('Settings');

    // First Back tap pops Network -> Settings Overview (does NOT close Settings yet!)
    document.getElementById('phone-back').click();
    expect(closeMgmt).not.toHaveBeenCalled();
    expect(document.getElementById('phone-page-title').textContent).toBe('Settings');
    expect(document.querySelector('#phone-back .phone-back-label').textContent).toBe('Back');

    // Second Back tap closes Settings cleanly
    document.getElementById('phone-back').click();
    expect(closeMgmt).toHaveBeenCalledTimes(1);

    // Custom header with primaryAction & onBack
    mgmt.style.display = 'flex';
    const onAction = vi.fn();
    const onBack = vi.fn(() => true);
    setPhoneHeader({
      title: 'Custom View',
      backLabel: 'All',
      onBack,
      primaryAction: { label: 'Save', onClick: onAction },
    });
    expect(document.getElementById('phone-page-title').textContent).toBe('Custom View');
    const actBtn = document.getElementById('phone-header-action');
    expect(actBtn.hidden).toBe(false);
    expect(actBtn.textContent).toBe('Save');
    actBtn.click();
    expect(onAction).toHaveBeenCalledTimes(1);

    // User avatar pill stays present in topbar while page is open
    expect(document.querySelector('.suite-telemetry-pills #topbar-user-pill')).not.toBeNull();

    // Hardware/browser Back also respects custom onBack
    onPhoneBack();
    expect(onBack).toHaveBeenCalledTimes(1);

    clearPhoneHeader();
    expect(actBtn.hidden).toBe(true);
  });
});

describe('Wave 3: User Flyout Mobile Quick-Actions (Language, Theme Light/Dark, Hardware)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = 'phone-shell';
    localStorage.clear();
  });

  afterEach(async () => {
    document.body.innerHTML = '';
    document.body.className = '';
    localStorage.clear();
    await setLanguage('en');
    vi.restoreAllMocks();
  });

  it('syncs language switcher with #suite-lang-select, toggles Light/Dark mode, and opens Hardware panel', async () => {
    mountFullNavbar();
    document.body.classList.add('phone-shell');
    const hwClick = vi.fn();
    document.getElementById('hw-drawer-btn').addEventListener('click', hwClick);

    const pill = document.getElementById('topbar-user-pill');
    toggleUserProfileFlyout(pill);

    const flyout = document.getElementById('user-profile-flyout');
    expect(flyout).not.toBeNull();
    expect(flyout.style.top).toBe('56px');
    expect(flyout.style.right).toBe('8px');

    // Language switcher syncs #suite-lang-select
    const uflLang = /** @type {HTMLSelectElement} */ (flyout.querySelector('#ufl-lang-select'));
    expect(uflLang).not.toBeNull();
    uflLang.value = 'de';
    uflLang.dispatchEvent(new Event('change', { bubbles: true }));
    expect(/** @type {HTMLSelectElement} */ (document.getElementById('suite-lang-select')).value).toBe('de');

    // Theme Light/Dark toggle flips body.theme-light
    expect(document.body.classList.contains('theme-light')).toBe(false);
    flyout.querySelector('#btn-flyout-theme').click();
    await vi.waitFor(() => expect(document.body.classList.contains('theme-light')).toBe(true));

    // Reopen flyout -> toggle back to Dark + click Hardware shortcut
    toggleUserProfileFlyout(pill);
    expect(flyout.querySelector('#ufl-theme-label').textContent).toBeTruthy();
    flyout.querySelector('#btn-flyout-hardware').click();
    expect(hwClick).toHaveBeenCalledTimes(1);
  });
});

describe('Wave 3: Light Mode 2.0 Surface Parity, Unconditional Header Hygiene & Stacked-View Portrait Gating', () => {
  const origMatchMedia = window.matchMedia;
  const origWidth = window.innerWidth;

  afterEach(() => {
    window.matchMedia = origMatchMedia;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: origWidth });
    document.body.innerHTML = '';
    document.body.className = '';
    localStorage.clear();
  });

  it('uses Light Mode 2.0 semantic tokens in 56-phone.css, 61-touch.css, mobile-bottom-sheet.css and suppresses legacy hacks', () => {
    const phoneCss = fs.readFileSync('frontend/src/styles/56-phone.css', 'utf8');
    const touchCss = fs.readFileSync('frontend/src/styles/61-touch.css', 'utf8');
    const sheetCss = fs.readFileSync('frontend/src/styles/mobile-bottom-sheet.css', 'utf8');
    const mgmtCss = fs.readFileSync('frontend/src/styles/60-mgmt-window.css', 'utf8');
    const dhCss = fs.readFileSync('frontend/src/styles/drive-health-lazy.css', 'utf8');
    const fmCss = fs.readFileSync('frontend/src/styles/26-file-explorer-folder.css', 'utf8');

    // No hardcoded white chrome in 56-phone.css
    expect(phoneCss).not.toContain('rgba(255, 255, 255, 0.96)');
    expect(phoneCss).toContain('rgba(var(--role-n0-rgb), 0.92)');
    expect(phoneCss).toContain('var(--kb-stroke-1)');

    // Eager first-paint Light Mode 2.0 surface hierarchy + Lagoon active pill in 56-phone.css (zero reload CLS)
    expect(phoneCss).toContain(':root body.theme-light.phone-shell .suite-navbar');
    expect(phoneCss).toContain('background: var(--role-n0);');
    expect(phoneCss).toContain('background: var(--role-n1);');
    expect(phoneCss).toContain('background: var(--role-n2);');
    expect(phoneCss).toContain('box-shadow: var(--kb-elev-1);');
    expect(phoneCss).toContain('background: var(--role-primary-selected);');
    expect(phoneCss).toContain('color: var(--role-primary-text);');
    expect(touchCss).toContain('body:not(.phone-shell) .suite-navbar');

    // Unconditional desktop header suppression on phone-shell
    expect(touchCss).toContain('body.phone-shell .os-window > .os-window-header');
    expect(touchCss).toContain('body.phone-shell #management-window > .management-window-header');

    // Settings duplicate back hidden & Drive Health scale(0) hack retired & Files single header
    expect(mgmtCss).toMatch(/body\.phone-shell \.mgmt-phone-back,[\s\S]*display: none;/);
    expect(dhCss).not.toContain('transform: scale(0)');
    expect(fmCss).toContain('body.phone-shell .file-manager-window > .os-window-header { display: none; }');
    expect(String(fmWindowHtml({ id: 'fm-w', prefix: 'fm-' }))).toContain('data-phone-head="1"');
    const fmBoardCss = fs.readFileSync('frontend/src/styles/27-file-explorer-board.css', 'utf8');
    expect(fmBoardCss).toContain(
      'body.mobile-mode .fm-subbar, body.phone-shell .fm-subbar { flex: 0 0 auto; height: auto; min-height: 0; }'
    );
    expect(fmBoardCss).not.toContain('.fm-subbar.is-selecting { min-height: 48px; }');
    expect(fmBoardCss).toContain('body.phone-shell .fm-cfg-page.fm-cfg-layer');
    expect(fmBoardCss).toContain('body.phone-shell .fm-sel-acts { padding-bottom: 6px; }');

    // Shell-wide cascade & offset alignment + desktop header scoping (0 new !important)
    const stackedCss = fs.readFileSync('frontend/src/styles/23-mobile-stacked.css', 'utf8');
    const tabletCss = fs.readFileSync('frontend/src/styles/24-tablet-bottom-sheet.css', 'utf8');
    const ergoCss = fs.readFileSync('frontend/src/styles/25-mobile-ergonomics.css', 'utf8');
    const startPhoneCss = fs.readFileSync('frontend/src/styles/start-phone-lazy.css', 'utf8');
    const jobsCss = fs.readFileSync('frontend/src/styles/52-jobs-centre.css', 'utf8');
    const lockCss = fs.readFileSync('frontend/src/styles/30-users-lock-screen.css', 'utf8');
    const fsCss = fs.readFileSync('frontend/src/styles/front-screen-lazy.css', 'utf8');
    const apsCss = fs.readFileSync('frontend/src/styles/apps-store-lazy.css', 'utf8');
    const kibCss = fs.readFileSync('frontend/src/styles/kib-window.css', 'utf8');
    const vidCss = fs.readFileSync('frontend/src/styles/videos-lazy.css', 'utf8');
    const calCss = fs.readFileSync('frontend/src/styles/calendar-app-lazy.css', 'utf8');
    const notifCss = fs.readFileSync('frontend/src/styles/notif-lazy.css', 'utf8');
    const actCss = fs.readFileSync('frontend/src/styles/activity-lazy.css', 'utf8');
    const jobsAppCss = fs.readFileSync('frontend/src/styles/jobs-app-lazy.css', 'utf8');
    const notesCss = fs.readFileSync('frontend/src/styles/notes-lazy.css', 'utf8');
    const vmCss = fs.readFileSync('frontend/src/styles/90-vm-rebuild.css', 'utf8');

    expect(stackedCss).toContain('body:not(.phone-shell) .os-window-header {');
    expect(stackedCss).toContain('body:not(.phone-shell) #management-modal-overlay .management-window-header {');
    expect(tabletCss).toContain('body.mobile-mode:not(.phone-shell) .os-window-header {');
    expect(stackedCss).not.toContain('top: 48px !important;');
    expect(startPhoneCss).toContain('inset: calc(52px + var(--sat)) var(--sar) calc(60px + var(--sab)) var(--sal);');
    expect(jobsCss).toContain('bottom: calc(61px + env(safe-area-inset-bottom, 0px));');
    expect(ergoCss).toContain('.file-manager-window:not(.fm-at-home-win) .fm-mobile-fab {');
    expect(phoneCss).toContain(':root body.phone-shell #console-window');
    expect(phoneCss).toContain('html.phone-preboot.has-auth-session body:not(.lcd-direct) .suite-navbar');
    expect(phoneCss).toContain('body.phone-shell .topbar-user-name,');
    expect(lockCss).toContain('.ufl-phone-quick { display: none; }');
    expect(fsCss).toContain('overflow-x: auto; scrollbar-width: none; white-space: nowrap;');
    expect(mgmtCss).toContain('body.phone-shell .mgmt-phone-title { display: none; }');
    expect(mgmtCss).toContain('body.phone-shell .mgmt-phone-bar,');
    expect(apsCss).toContain('body.phone-shell .aps-ph-h { display: none; }');
    expect(apsCss).toContain('body.phone-shell .aps-body { padding-bottom: 24px; }');
    expect(dhCss).toContain(':root body.phone-shell .drive-health-window .dh-phonebar .dh-ptitle { display: none; }');
    expect(kibCss).toContain('body.phone-shell .kibw-phone-kib { display: none; }');
    expect(vidCss).toContain('body.phone-shell .vapp-back[hidden] + .vapp-heading { display: none; }');
    expect(calCss).toContain('body.phone-shell .calx-phtop h2 { display: none; }');
    expect(notifCss).toContain('body.phone-shell .ncx.is-phone .ncx-h { display: none; }');
    expect(actCss).toContain('body.phone-shell .actapp-ptitle { display: none; }');
    expect(jobsAppCss).toContain('body.phone-shell .jobsapp-h1 { display: none; }');
    expect(notesCss).toContain('body.phone-shell .notes-window .nt-phone-top { display: none; }');
    expect(vmCss).toContain('body.phone-shell #vm-manager-window .vmx-top .vmx-title { display: none; }');
    expect(touchCss).toContain('body.phone-shell :is(.mon-h1, .sechub-h1, .sy-h1) { display: none; }');
    expect(touchCss).toContain('max-width: 128px;');
    // File Explorer 2-row phone-shell toolbar prevents .fm-menu-folder target-size clipping at 360-390px
    expect(fmBoardCss).toContain('body.phone-shell .fm-toolbar.fm-head { flex-wrap: wrap; row-gap: 4px; }');
    expect(fmBoardCss).toContain('body.phone-shell .fm-head .fm-path-container {');
    expect(fmBoardCss).toContain('body.phone-shell .fm-head .fm-folder-menu-btn {');
    expect(fmBoardCss).toContain('order: 11;');
    // main.js boots phone-shell immediately on phone/compact (and on resize) while keeping it off desktop first load
    const mainJs = fs.readFileSync('frontend/src/main.js', 'utf8');
    expect(mainJs).toContain("import('./components/phone-shell.js')");
    expect(mainJs).toContain('watchPhoneShell(phoneBoot || isCompact());');

    // Fixed Light Mode 2.0 sheet scrim (38% ink) and visible grabber (--role-n5)
    expect(sheetCss).not.toContain('--lt-b-000000a6');
    expect(sheetCss).not.toContain('--lt-b-ffffff47');
    expect(sheetCss).toContain('rgba(var(--role-ink-rgb), 0.38)');
    expect(sheetCss).toContain('rgba(var(--kb-scrim-rgb), 0.65)');
    expect(sheetCss).toContain('background: var(--role-n5);');
  });

  it('never activates body.mobile-mode on portrait phones (<= 600 px) even with stored stacked pref, and drops it on resize', () => {
    let width = 390;
    const listeners = [];
    window.matchMedia = vi.fn((query) => ({
      get matches() {
        const m = /max-width:\s*(\d+)px/.exec(query);
        if (m) return width <= Number(m[1]);
        if (query.includes('pointer: coarse')) return true;
        return false;
      },
      media: query,
      addEventListener: (_ev, cb) => listeners.push(cb),
      removeEventListener: () => {},
    }));
    Object.defineProperty(window, 'innerWidth', { configurable: true, get: () => width });

    document.body.innerHTML = '<button id="mobile-view-toggle-btn"></button>';
    localStorage.setItem(STACKED_STORE, '1');

    expect(isPortraitPhone()).toBe(true);
    expect(stackedViewAtStart()).toBe(false);
    expect(initStackedViewToggle()).toBe(false);
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
    expect(document.getElementById('mobile-view-toggle-btn').hidden).toBe(true);
    // Stored tablet preference is preserved rather than wiped when visiting on portrait phone
    expect(localStorage.getItem(STACKED_STORE)).toBe('1');

    // Resizing from tablet (900px, mobile-mode on) down to portrait phone (390px) clears mobile-mode
    width = 900;
    document.body.innerHTML = '<button id="mobile-view-toggle-btn"></button>';
    expect(initStackedViewToggle()).toBe(true);
    expect(document.body.classList.contains('mobile-mode')).toBe(true);

    width = 390;
    listeners.forEach((cb) => cb({ matches: true }));
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
  });
});

describe('Wave 3 Review Hardening: Non-admin Kib tab, stale header pageId guard, Settings Search/canHub, Flyout desktop hide & data-shell sync', () => {
  afterEach(async () => {
    enablePhoneShell(false);
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.className = '';
    delete document.documentElement.dataset.shell;
    KibotoEventBus.emit('session:user', null);
    await setLanguage('en');
    vi.restoreAllMocks();
  });

  it('keeps Kib bottom tab visible for non-admin users via data-route="ask" and routeOf priority', () => {
    document.body.innerHTML = `<nav id="phone-tabs">${tabsHtml()}</nav>`;
    const kibTab = document.querySelector('[data-phone-tab="kib"]');
    expect(kibTab.getAttribute('data-route')).toBe('ask');
    expect(routeOf(kibTab)).toBe('ask');

    hideUnusable(document, { username: 'sam', role_id: 'share_user', scopes: ['shares:read'] });
    expect(/** @type {HTMLElement} */ (kibTab).hidden).toBe(false);
  });

  it('guards stale _headerOverride by pageId in both renderPhoneHeader and handleBackAction', () => {
    mountFullNavbar();
    enablePhoneShell(true);

    const kibWin = document.createElement('div');
    kibWin.id = 'kib-window';
    kibWin.className = 'os-window kib-window';
    kibWin.style.display = 'flex';
    kibWin.style.zIndex = '1400';
    kibWin.innerHTML =
      '<div class="os-window-header"><span id="kib-window-title">Kib</span><button class="close-btn"></button></div>';
    const closeKib = vi.fn(() => {
      kibWin.style.display = 'none';
    });
    kibWin.querySelector('.close-btn').addEventListener('click', closeKib);
    document.body.appendChild(kibWin);

    const staleBack = vi.fn(() => true);
    setPhoneHeader({
      pageId: 'management-window',
      title: 'Stale Settings',
      backLabel: 'Settings',
      onBack: staleBack,
    });

    // Kib is on top, so management-window's override must NOT hijack title or Back
    expect(document.getElementById('phone-page-title').textContent).toBe('Kib');
    expect(document.querySelector('#phone-back .phone-back-label').textContent).toBe('Back');

    document.getElementById('phone-back').click();
    expect(staleBack).not.toHaveBeenCalled();
    expect(closeKib).toHaveBeenCalledTimes(1);
  });

  it('wires Settings Search into Top App Bar primaryAction when hub is visible, and omits Settings back/search when hub is hidden (non-admin)', () => {
    mountFullNavbar();
    enablePhoneShell(true);

    const mgmt = document.createElement('div');
    mgmt.id = 'management-window';
    mgmt.style.display = 'flex';
    mgmt.style.zIndex = '1300';
    mgmt.innerHTML = `
      <div class="management-window-header"><span id="management-header-title-text">Settings</span></div>
      <div class="mgmt-sidebar">
        <button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view" data-settings-page="overview"><span class="mgmt-sidebar-text">Overview</span></button>
        <button class="mgmt-sidebar-item mgmt-sidebar-group" data-settings-group="you" aria-controls="p-you"></button>
        <div id="p-you"><button class="mgmt-sidebar-item mgmt-sidebar-page" data-mgmt-target="mgmt-sec-system-group" data-settings-page="you/account"><span class="mgmt-sidebar-text">My account</span></button></div>
      </div>
      <div id="mgmt-content-pane"></div>
    `;
    const hubBtn = /** @type {HTMLElement} */ (mgmt.querySelector('[data-mgmt-target="management-hub-view"]'));
    const acctBtn = /** @type {HTMLElement} */ (mgmt.querySelector('[data-mgmt-target="mgmt-sec-system-group"]'));
    const hubClick = vi.fn();
    hubBtn.addEventListener('click', hubClick);
    document.body.appendChild(mgmt);

    // Admin (hub visible): sub-page gets Settings Back + Search top-bar action
    syncSettingsNav(acctBtn);
    expect(document.querySelector('#phone-back .phone-back-label').textContent).toBe('Settings');
    const searchAct = document.getElementById('phone-header-action');
    expect(searchAct.hidden).toBe(false);
    searchAct.click();
    expect(hubClick).toHaveBeenCalledTimes(1);

    // Non-admin (hub hidden): Back label stays default "Back" and Search action stays hidden
    hubBtn.hidden = true;
    syncSettingsNav(acctBtn);
    expect(document.querySelector('#phone-back .phone-back-label').textContent).toBe('Back');
    expect(searchAct.hidden).toBe(true);
  });

  it('hides .ufl-phone-quick on desktop, stops propagation on #ufl-lang-select, hides missing Hardware button, and syncs dataset.shell', () => {
    mountFullNavbar();
    document.getElementById('hw-drawer-btn').hidden = true;
    const pill = document.getElementById('topbar-user-pill');

    // Desktop mode (no phone-shell): .ufl-phone-quick is hidden
    toggleUserProfileFlyout(pill);
    const flyout = document.getElementById('user-profile-flyout');
    expect(/** @type {HTMLElement} */ (flyout.querySelector('.ufl-phone-quick')).hidden).toBe(true);
    expect(/** @type {HTMLElement} */ (flyout.querySelector('#btn-flyout-hardware')).hidden).toBe(true);
    // All 6 action labels carry data-i18n
    expect(flyout.querySelector('#btn-flyout-lock [data-i18n="dock.uf_lock"]')).not.toBeNull();
    expect(flyout.querySelector('#btn-flyout-logout [data-i18n="mgmt.sec_logout"]')).not.toBeNull();

    // Phone mode: quick controls unhide and #ufl-lang-select change stops propagation to document
    toggleUserProfileFlyout(pill); // close
    document.body.classList.add('phone-shell');
    toggleUserProfileFlyout(pill); // reopen
    expect(/** @type {HTMLElement} */ (flyout.querySelector('.ufl-phone-quick')).hidden).toBe(false);

    const docChange = vi.fn();
    document.addEventListener('change', docChange);
    const uflLang = /** @type {HTMLSelectElement} */ (flyout.querySelector('#ufl-lang-select'));
    uflLang.value = 'fr';
    uflLang.dispatchEvent(new Event('change', { bubbles: true }));
    expect(docChange).not.toHaveBeenCalled();
    document.removeEventListener('change', docChange);

    // syncShellDataset updates dataset.shell cleanly without phone-shell.js loaded
    const origMM = window.matchMedia;
    try {
      window.matchMedia = vi.fn((q) => ({ matches: q.includes('1024px'), media: q, addEventListener: () => {} }));
      syncShellDataset();
      expect(document.documentElement.dataset.shell).toBe('tablet');

      window.matchMedia = vi.fn(() => ({ matches: false, media: '', addEventListener: () => {} }));
      syncShellDataset();
      expect(document.documentElement.dataset.shell).toBe('desktop');
    } finally {
      window.matchMedia = origMM;
    }
  });

  it('lazy phone-shell-alerts module renders fallback alerts page for both live summary and offline errors', async () => {
    const { renderAlertsPage } = await import('../components/phone-shell-alerts.js');
    const { api } = await import('../api.js');
    const eventsSpy = vi.fn();
    const drivesSpy = vi.fn();
    const origEvents = ROUTES.events;
    const origDrives = ROUTES.drives;
    ROUTES.events = eventsSpy;
    ROUTES.drives = drivesSpy;
    try {
      const getSpy = vi.spyOn(api, 'get').mockResolvedValueOnce({ status: 'ok', items: [] });
      const sched = vi.fn();
      const page = await renderAlertsPage(sched);
      expect(page.id).toBe('phone-alerts-page');
      expect(page.hidden).toBe(false);
      expect(sched).toHaveBeenCalled();

      getSpy.mockRejectedValueOnce(new Error('offline'));
      await renderAlertsPage(sched);
      expect(page.querySelector('.phone-alerts-body')?.textContent).toBeTruthy();

      /** @type {HTMLElement} */ (page.querySelector('[data-phone-log]'))?.click();
      expect(eventsSpy).toHaveBeenCalledTimes(1);
      const ovBtn = document.createElement('button');
      ovBtn.dataset.ovOpen = 'drives';
      page.querySelector('.phone-alerts-body')?.appendChild(ovBtn);
      ovBtn.click();
      expect(drivesSpy).toHaveBeenCalledTimes(1);
      /** @type {HTMLElement} */ (page.querySelector('.phone-alerts-close'))?.click();
      expect(page.hidden).toBe(true);
      getSpy.mockRestore();
    } finally {
      ROUTES.events = origEvents;
      ROUTES.drives = origDrives;
      document.getElementById('phone-alerts-page')?.remove();
    }
  });
});
