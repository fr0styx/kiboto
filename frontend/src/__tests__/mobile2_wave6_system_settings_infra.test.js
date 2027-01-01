/**
 * Kiboto Mobile 2.0 Wave 6 (Final Wave): System, Hardware, Settings & Infra regression suite.
 * Covers Settings 30+ sub-pages navigation (pills, data-own-head, inset group sub-list & desktop resize),
 * Drive Health single header/actions/SMART cards/chart touch-scrub/zero wakeups, Activity sheet/gear fix,
 * Machines phone-sheet/modal/VNC/Backups, Terminal Targets sheet/pageBack/+110px keyboard collapse,
 * Monitor & Cooling, Security Hub selectTab/pageBack/guards, App Network PAGE_SELECTOR, Boxes/Netboot
 * dialog cancel step-back, Front Panel, My Apps, real showBottomSheet SVG rendering, CSS & feature matrix.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';

const ROOT = resolve(import.meta.dirname, '../../..');
const readRepo = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');
const ZI_SPRITE = readRepo('frontend/public/zi-sprite.svg');

const apiGet = vi.fn(async () => ({}));
const apiPost = vi.fn(async () => ({}));
const apiDelete = vi.fn(async () => ({}));
const openMobileSheetMock = vi.fn();

vi.mock('../api.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    api: {
      get: (...a) => apiGet(...a),
      post: (...a) => apiPost(...a),
      put: vi.fn(async () => ({})),
      patch: vi.fn(async () => ({})),
      delete: (...a) => apiDelete(...a),
      downloadBlob: vi.fn(async () => {}),
    },
  };
});

vi.mock('../route-access.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    canOpen: vi.fn(() => true),
    currentUser: vi.fn(() => ({
      username: 'alex',
      display_name: 'Alex',
      role: 'admin',
      role_id: 'admin',
      is_admin: true,
      scopes: ['*'],
    })),
  };
});

vi.mock('../mobile-sheet.js', async (orig) => {
  const actual = await orig();
  return {
    ...actual,
    openMobileSheet: (...a) => openMobileSheetMock(...a),
    showBottomSheet: (...a) => openMobileSheetMock(...a),
  };
});

function installPhoneShellStub() {
  const setHeader = vi.fn();
  const clearHeader = vi.fn();
  window.kibotoPhoneShell = /** @type {any} */ ({ setHeader, clearHeader });
  return { setHeader, clearHeader };
}

function assertValidZiHref(href) {
  expect(href).toMatch(/^\/zi-sprite\.svg#(zi-[a-z0-9-]+)$/);
  const id = href.split('#')[1];
  expect(ZI_SPRITE, `Missing sprite symbol ${id}`).toContain(`id="${id}"`);
}

beforeEach(() => {
  document.body.innerHTML = '';
  document.body.className = 'phone-shell';
  apiGet.mockReset().mockResolvedValue({});
  apiPost.mockReset().mockResolvedValue({});
  apiDelete.mockReset().mockResolvedValue({});
  openMobileSheetMock.mockReset();
  window.kibotoUser = /** @type {any} */ ({
    username: 'alex',
    display_name: 'Alex',
    role: 'admin',
    role_id: 'admin',
    is_admin: true,
    scopes: ['*'],
  });
  window.DockManager = /** @type {any} */ ({
    windows: {},
    register: vi.fn((id, el) => {
      window.DockManager.windows[id] = { el };
    }),
    restore: vi.fn(),
    minimize: vi.fn(),
    unregister: vi.fn(),
    closeWindow: vi.fn(),
  });
});

afterEach(() => {
  document.body.className = '';
  document.body.innerHTML = '';
  delete window.kibotoPhoneShell;
  delete window.openManagementSection;
});

describe('Wave 6 — 1. Settings 30+ nested sub-pages navigation & desktop resize', () => {
  function buildSettingsDom() {
    document.body.innerHTML = `
      <div id="management-window" class="is-hub">
        <div id="management-window-header">
          <svg class="mgmt-title-ic"><use href="#i-management"/></svg>
          <span id="management-header-title-text">Settings</span>
        </div>
        <aside class="mgmt-sidebar">
          <nav class="mgmt-sidebar-nav">
            <button class="mgmt-sidebar-item active" data-mgmt-target="management-hub-view" data-settings-page="overview">
              <span class="mgmt-sidebar-text">Overview</span>
            </button>
            <button class="mgmt-sidebar-item mgmt-sidebar-group" data-settings-group="security" aria-controls="mgmt-pages-security">
              <span class="mgmt-sidebar-text">Security</span>
            </button>
            <div class="mgmt-sidebar-pages" id="mgmt-pages-security" hidden>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="security/security" data-mgmt-target="mgmt-sec-security"><span class="mgmt-sidebar-text">Overview</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="security/signin" data-mgmt-target="mgmt-sec-security"><span class="mgmt-sidebar-text">Sign-in</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="security/keys" data-mgmt-target="mgmt-sec-security"><span class="mgmt-sidebar-text">Passkeys</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="security/firewall" data-mgmt-target="mgmt-sec-security"><span class="mgmt-sidebar-text">Firewall</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="security/ssh" data-mgmt-target="mgmt-sec-security"><span class="mgmt-sidebar-text">SSH</span></button>
            </div>
            <button class="mgmt-sidebar-item mgmt-sidebar-group" data-settings-group="system" aria-controls="mgmt-pages-system">
              <span class="mgmt-sidebar-text">System</span>
            </button>
            <div class="mgmt-sidebar-pages" id="mgmt-pages-system" hidden>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/about" data-own-head data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">About</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/updates" data-own-head data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Updates</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/time" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Time</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/boot" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Boot</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/tasks" data-own-head data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Scheduled tasks</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/diagnostics" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Diagnostics</span></button>
            </div>
          </nav>
        </aside>
        <div id="mgmt-content-pane">
          <div id="management-hub-view">
            <div id="mgmt-home-rows"></div>
          </div>
          <div id="management-detail-container" style="display:none"></div>
        </div>
      </div>
    `;
  }

  it('renders 1-tap snap-scroll sub-page pill strip for small groups (<=5) and emits phone:header once without duplicate setHeader', async () => {
    const { setHeader } = installPhoneShellStub();
    const headerEvents = [];
    const off = KibotoEventBus.on('phone:header', (p) => headerEvents.push(p));
    try {
      buildSettingsDom();
      const nav = await import('../components/management/settings-nav.js');
      nav.clearAddress();

      const hubEntry = document.querySelector('[data-mgmt-target="management-hub-view"]');
      const secFirst = document.querySelector('[data-settings-page="security/security"]');
      const secFirewall = document.querySelector('[data-settings-page="security/firewall"]');
      const fwClick = vi.fn();
      secFirewall.addEventListener('click', fwClick);

      nav.syncSettingsNav(hubEntry);
      nav.syncSettingsNav(secFirst);

      const strip = document.getElementById('mgmt-phone-subpages');
      expect(strip).not.toBeNull();
      expect(strip.hidden).toBe(false);
      const pills = [...strip.querySelectorAll('.mgmt-phone-subpill')];
      expect(pills.map((b) => b.textContent)).toEqual(['Overview', 'Sign-in', 'Passkeys', 'Firewall', 'SSH']);
      expect(pills[0].classList.contains('active')).toBe(true);
      expect(pills[0].getAttribute('aria-current')).toBe('page');

      pills[3].click();
      expect(fwClick).toHaveBeenCalledTimes(1);
      expect(headerEvents.at(-1)).toEqual(expect.objectContaining({ pageId: 'management-window', title: 'Overview' }));
      expect(setHeader).not.toHaveBeenCalled();

      expect(nav.openPhoneGroupList('security')).toBe(false);
      expect(nav.settingsBack()).toBe(true);
    } finally {
      off();
    }
  });

  it('keeps phone detail visible until discard is confirmed for header and browser Back', async () => {
    buildSettingsDom();
    const nav = await import('../components/management/settings-nav.js');
    const guard = await import('../components/management/dirty-guard.js');
    const headers = [];
    const off = KibotoEventBus.on('phone:header', (payload) => headers.push(payload));
    const pending = vi.spyOn(guard, 'guardDirtyNavigation');
    try {
      nav.clearAddress();
      nav.syncSettingsNav(document.querySelector('[data-settings-page="overview"]'));
      nav.openPhoneGroupList('system');
      const entry = document.querySelector('[data-settings-page="system/about"]');
      entry.setAttribute('aria-current', 'page');
      document.getElementById('management-detail-container').style.display = 'block';
      nav.syncSettingsNav(entry);
      const list = document.getElementById('mgmt-phone-grouplist');
      const stillLoading = nav.beginSettingsNavigation();
      pending.mockClear().mockReturnValue(false);
      headers.at(-1).onBack();
      expect(stillLoading()).toBe(true);
      expect(list.hidden).toBe(true);
      expect(nav.settingsBack()).toBe(true);
      expect(list.hidden).toBe(true);
      expect(document.getElementById('management-detail-container').style.display).toBe('block');
      expect(pending).toHaveBeenCalledTimes(2);
      pending.mock.calls[1][0]();
      expect(stillLoading()).toBe(false);
      expect(list.hidden).toBe(false);
    } finally {
      pending.mockRestore();
      off();
      nav.clearAddress();
    }
  });

  it('opens inset sub-list for large groups (6+ pages), steps Back cleanly, and restores hub when leaving phone-shell', async () => {
    const headerEvents = [];
    const off = KibotoEventBus.on('phone:header', (p) => headerEvents.push(p));
    try {
      buildSettingsDom();
      const nav = await import('../components/management/settings-nav.js');
      const home = await import('../components/management/settings-home.js');
      nav.clearAddress();

      home.drawRows(document);
      home.wireHome(document);
      // The real sidebar dispatches its click only after the discard guard accepts.
      window.openManagementSection = vi.fn();
      const about = document.querySelector('[data-settings-page="system/about"]');
      const showAbout = () => {
        document.querySelectorAll('[aria-current="page"]').forEach((x) => x.removeAttribute('aria-current'));
        about.setAttribute('aria-current', 'page');
        nav.syncSettingsNav(about);
      };
      const pageClick = vi.fn();
      about.addEventListener('click', pageClick);

      const hubEntry = document.querySelector('[data-mgmt-target="management-hub-view"]');
      const hubClick = vi.fn(() => nav.syncSettingsNav(hubEntry));
      hubEntry.addEventListener('click', hubClick);
      nav.syncSettingsNav(hubEntry);

      const sysRow = /** @type {HTMLElement} */ (document.querySelector('.mgmt-home-row[data-home-group="system"]'));
      sysRow.click();

      const groupList = document.getElementById('mgmt-phone-grouplist');
      expect(groupList).not.toBeNull();
      expect(groupList.hidden).toBe(false);
      expect(headerEvents.at(-1)).toEqual(
        expect.objectContaining({ pageId: 'management-window', title: 'System', backLabel: 'Settings' })
      );

      // Tap About (data-own-head page) -> subpage pills remain visible!
      const subRows = [...groupList.querySelectorAll('.mgmt-phone-grouplist-row')];
      subRows[0].click();
      expect(pageClick).toHaveBeenCalledOnce();
      expect(window.openManagementSection).not.toHaveBeenCalled();
      expect(groupList.hidden).toBe(false);
      showAbout();
      expect(groupList.hidden).toBe(true);
      expect(document.getElementById('mgmt-page-head')?.classList.contains('is-own')).toBe(true);
      expect(document.getElementById('mgmt-phone-subpages')?.hidden).toBe(false);
      expect(headerEvents.at(-1)).toEqual(
        expect.objectContaining({ pageId: 'management-window', title: 'About', backLabel: 'System' })
      );

      // Back #1: Sub-page -> Group Sub-List
      expect(nav.settingsBack()).toBe(true);
      expect(groupList.hidden).toBe(false);

      // Leaving phone-shell (desktop resize) restores hub visibility cleanly
      document.body.classList.remove('phone-shell');
      nav.closePhoneGroupList(document);
      expect(groupList.hidden).toBe(true);
      expect(document.getElementById('management-hub-view')?.style.display).toBe('');
      expect(document.getElementById('management-window')?.classList.contains('is-hub')).toBe(true);
    } finally {
      off();
    }
  });
});

describe('Wave 6 — 2. Drive Health actions API, iconHref sprites, SMART cards, touch scrub & zero wakeups', () => {
  it('routes actions[] orbs with valid zi-sprite icons, never wakes sleeping drives, and labels SMART cells', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockImplementation(async (url) => {
      if (url.startsWith('/api/drives/health')) {
        return {
          drives: [
            { dev: 'sda', model: 'WD80EFZZ', serial: 'S1', asleep: true, temp_c: 34, status: 'ok' },
            { dev: 'sdb', model: 'WD80EFZZ', serial: 'S2', asleep: false, temp_c: 41, status: 'warn' },
          ],
        };
      }
      if (url.startsWith('/api/disk_detail')) {
        return { is_standby: true, drive_health: { status: 'ok', identity: { serial: 'S1' } } };
      }
      return {};
    });

    const dh = await import('../components/drive-health.js');
    await dh.openDriveHealth();

    const lastCall = setHeader.mock.calls.at(-1)[0];
    expect(lastCall.pageId).toBe('drive-health-window');
    expect(lastCall.secondaryActions).toBeUndefined();
    expect(lastCall.actions).toHaveLength(2);
    assertValidZiHref(lastCall.actions[0].iconHref);
    expect(lastCall.actions[1].iconHtml).toContain('<svg');

    const urls = apiGet.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('wake=true'))).toBe(false);

    // Open More sheet in list mode & verify all iconHref sprites exist
    lastCall.actions[1].onClick();
    const listItems = openMobileSheetMock.mock.calls.at(-1)[0].items;
    expect(listItems.length).toBeGreaterThanOrEqual(3);
    for (const item of listItems) {
      expect(item.icon).toBeUndefined();
      assertValidZiHref(item.iconHref);
    }

    // Drill into detail & verify detail More sheet items + pageBack
    await dh.selectDrive('sda');
    const detailCall = setHeader.mock.calls.at(-1)[0];
    detailCall.actions[1].onClick();
    const detailItems = openMobileSheetMock.mock.calls.at(-1)[0].items;
    for (const item of detailItems) assertValidZiHref(item.iconHref);

    const win = /** @type {any} */ (document.getElementById('drive-health-window'));
    expect(win.pageBack()).toBe(true);
    expect(win.pageBack()).toBe(false);

    // Hidden/minimized guard prevents background setHeader overwrites
    setHeader.mockClear();
    win.classList.add('window-minimized');
    dh.showDetailView(true);
    expect(setHeader).not.toHaveBeenCalled();
    win.classList.remove('window-minimized');

    dh.closeDriveHealth();
    expect(clearHeader).toHaveBeenCalledWith('drive-health-window');

    // SMART valuesTable mobile card labels
    const { valuesTable } = await import('../components/drive-health-values.js');
    const box = valuesTable({
      5: {
        name: 'Reallocated_Sector_Ct',
        value: 100,
        worst: 100,
        thresh: 10,
        raw: 24,
        points: [
          [1, 20],
          [2, 24],
        ],
      },
    });
    expect(box.querySelectorAll('.dh-values-table tbody tr > [data-label]').length).toBe(7);

    // Drive chart pointerdown touch scrub
    const { timeChart } = await import('../components/drive-charts.js');
    const now = Math.floor(Date.now() / 1000);
    const fig = timeChart(
      [
        [now - 3600, 36],
        [now - 600, 41],
      ],
      { title: 'Temp', unit: '°C', days: 1, now }
    );
    document.body.appendChild(fig);
    const svg = fig.querySelector('svg.dh-tc');
    svg.getBoundingClientRect = () =>
      /** @type {DOMRect} */ ({
        left: 0,
        width: 300,
        top: 0,
        height: 100,
        right: 300,
        bottom: 100,
        x: 0,
        y: 0,
        toJSON: () => {},
      });
    svg.dispatchEvent(new Event('pointerdown'));
    expect(fig.querySelector('.dh-tc-guide')?.getAttribute('visibility')).toBe('visible');
  });
});

describe('Wave 6 — 3. Activity actions API, real showBottomSheet SVG rendering, pageBack & gear fix', () => {
  it('uses actions[] + valid iconHref, renders real <svg><use> in showBottomSheet without raw #i- text', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({ items: [], total: 0 });
    const act = await import('../components/activity-app.js');
    const win = /** @type {any} */ (act.openActivityApp({ view: 'mine' }));

    const hdr = setHeader.mock.calls.at(-1)[0];
    expect(hdr.pageId).toBe('activity-window');
    expect(hdr.secondaryActions).toBeUndefined();
    expect(hdr.actions).toHaveLength(2);
    assertValidZiHref(hdr.actions[0].iconHref);
    expect(hdr.actions[1].iconHtml).toContain('<svg');

    hdr.actions[0].onClick();
    expect(win.querySelector('[data-actapp-tools="mine"]')?.classList.contains('is-searching')).toBe(true);

    act.showView(win, 'all');
    const allHdr = setHeader.mock.calls.at(-1)[0];
    allHdr.actions[1].onClick();
    const sheetOpts = openMobileSheetMock.mock.calls.at(-1)[0];
    for (const item of sheetOpts.items) {
      expect(item.icon).toBeUndefined();
      assertValidZiHref(item.iconHref);
    }

    // Real showBottomSheet DOM assertion: renders <svg><use> and NEVER raw "#i-" text
    const realSheet = await vi.importActual('../mobile-sheet.js');
    const ctrl = /** @type {any} */ (realSheet).showBottomSheet(sheetOpts);
    const sheetEl = document.getElementById('mobile-bottom-sheet');
    expect(sheetEl).not.toBeNull();
    expect(sheetEl.querySelectorAll('svg use').length).toBe(sheetOpts.items.length);
    expect(sheetEl.textContent).not.toContain('#i-');
    ctrl?.close?.();
    sheetEl?.remove();

    const settingsItem = sheetOpts.items.find((i) => i.iconHref.includes('zi-sliders-horizontal'));
    settingsItem.onClick();
    expect(win.dataset.view).toBe('settings');
    expect(win.querySelector('[data-actw="settings"]')?.hidden).toBe(true);
    expect(win.pageBack()).toBe(true);
    expect(win.pageBack()).toBe(false);

    win.querySelector('[data-actw="close"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith('activity-window');
  });
});

describe('Wave 6 — 4. Machines (VMs & LXC) phone-shell detection & ALL subview headers (incl. All Backups)', () => {
  it('routes Discs, Settings, Machine Page, and All Backups headers with open-window guards', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    const origMM = globalThis.matchMedia;
    globalThis.matchMedia = /** @type {any} */ (vi.fn(() => ({ matches: false })));
    try {
      const { isPhone } = await import('../components/vm/phone-sheet.js');
      document.body.classList.add('phone-shell');
      expect(isPhone()).toBe(true);
      document.body.classList.remove('phone-shell');
      expect(isPhone()).toBe(false);
    } finally {
      globalThis.matchMedia = origMM;
    }

    document.body.classList.add('phone-shell');
    document.body.innerHTML = `
      <div id="vm-manager-window">
        <div id="vm-library-body"></div>
        <div id="vm-page" hidden></div>
        <div id="vm-settings" hidden></div>
        <div id="vm-discs" hidden></div>
        <div id="vm-backups" hidden></div>
      </div>
    `;
    apiGet.mockResolvedValue({
      isos: [],
      catalog: [],
      tasks: [],
      kvm: { ok: true },
      places: {},
      backups: [],
      plans: [],
    });

    const iso = await import('../components/vm/iso-manager.js');
    await iso.openDiscsPage();
    expect(setHeader).toHaveBeenCalledWith(
      expect.objectContaining({ pageId: 'vm-manager-window', title: 'Disc images' })
    );
    iso.closeDiscsPage();
    expect(clearHeader).toHaveBeenCalledWith('vm-manager-window');

    const vmSet = await import('../components/vm/settings-page.js');
    await vmSet.openVmSettings();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'vm-manager-window', title: 'Settings' }));
    vmSet.closeVmSettings();
    expect(clearHeader).toHaveBeenCalledWith('vm-manager-window');

    const vmBak = await import('../components/vm/backups-all.js');
    await vmBak.openAllBackups();
    expect(setHeader).toHaveBeenCalledWith(
      expect.objectContaining({ pageId: 'vm-manager-window', title: 'Backups of all machines' })
    );
    vmBak.closeAllBackups();
    expect(clearHeader).toHaveBeenCalledWith('vm-manager-window');

    const { vmState } = await import('../components/vm/state.js');
    vmState.list = [{ id: 'vm1', name: 'Windows 11', status: 'running', state: 'running' }];
    apiGet.mockResolvedValue({ id: 'vm1', name: 'Windows 11', status: 'running', state: 'running' });
    const vmPage = await import('../components/vm/page.js');
    await vmPage.openMachinePage('vm1');
    expect(setHeader).toHaveBeenCalledWith(
      expect.objectContaining({ pageId: 'vm-manager-window', title: 'Windows 11' })
    );
    vmPage.closeMachinePage();
    expect(clearHeader).toHaveBeenCalledWith('vm-manager-window');
  });
});

describe('Wave 6 — 5, 6, 7, 8. Terminal, Monitor, Security, App Network PAGE_SELECTOR, Boxes/Netboot cancel, Front Panel, My Apps', () => {
  it('Terminal wires Targets sheet with iconHref, actions[], setHeader/clearHeader, and win.pageBack', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({
      host_shell_enabled: true,
      containers: [{ id: 'c1', name: 'paperless-ngx', state: 'running', image: 'ghcr.io/paperless' }],
      light_machines: [{ name: 'deb-lxc', distro: 'debian' }],
      keep_sessions: false,
    });
    const term = await import('../components/terminal-app/terminal-app.js');
    await term.openTerminalApp();
    const win = /** @type {any} */ (document.getElementById('terminal-window'));
    expect(win).not.toBeNull();

    const hdr = setHeader.mock.calls.at(-1)[0];
    expect(hdr.pageId).toBe('terminal-window');
    expect(hdr.secondaryActions).toBeUndefined();
    expect(hdr.actions).toHaveLength(2);
    for (const act of hdr.actions) assertValidZiHref(act.iconHref);
    expect(hdr.title).not.toContain('▾');
    expect(hdr.onTitleClick).toEqual(expect.any(Function));
    hdr.onTitleClick();
    const items = openMobileSheetMock.mock.calls.at(-1)[0].items;
    expect(items.length).toBe(3);
    for (const item of items) assertValidZiHref(item.iconHref);

    expect(win.pageBack()).toBe(false);
    term.closeTerminalApp();
    expect(clearHeader).toHaveBeenCalledWith('terminal-window');
  });

  it('Monitor wires actions[], iconHref More sheet, pageBack, and clearHeader', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({ summary: {}, history: [], processes: [] });
    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp();
    const win = /** @type {any} */ (document.getElementById('monitor-window'));
    expect(win).not.toBeNull();

    const hdr = setHeader.mock.calls.at(-1)[0];
    expect(hdr.pageId).toBe('monitor-window');
    expect(hdr.secondaryActions).toBeUndefined();
    expect(hdr.actions).toHaveLength(2);
    assertValidZiHref(hdr.actions[0].iconHref);
    hdr.actions[1].onClick();
    for (const item of openMobileSheetMock.mock.calls.at(-1)[0].items) assertValidZiHref(item.iconHref);

    expect(win.pageBack()).toBe(false);
    mon.closeMonitorApp();
    expect(clearHeader).toHaveBeenCalledWith('monitor-window');
  });

  it('Security Hub selectTab clears onBack on overview (no #phone-back infinite trap), uses actions[] + iconHref', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({
      overall: { level: 'ok', score: 100 },
      checks: [],
      firewall: { enabled: true },
      network: { ports: [], sessions: [], blocks: [] },
      malware: { enabled: false, quarantine: [] },
    });
    const sec = await import('../components/security-app/security-app.js');
    await sec.openSecurityApp({ tab: 'network' });
    const win = /** @type {any} */ (document.getElementById('security-hub-window'));
    expect(win).not.toBeNull();

    const subHdr = setHeader.mock.calls.at(-1)[0];
    expect(subHdr.pageId).toBe('security-hub-window');
    expect(typeof subHdr.onBack).toBe('function');
    expect(subHdr.actions).toHaveLength(2);
    assertValidZiHref(subHdr.actions[0].iconHref);
    subHdr.actions[1].onClick();
    for (const item of openMobileSheetMock.mock.calls.at(-1)[0].items) assertValidZiHref(item.iconHref);

    // Clicking onBack returns to overview AND immediately clears onBack in setHeader!
    subHdr.onBack();
    const ovHdr = setHeader.mock.calls.at(-1)[0];
    expect(ovHdr.onBack).toBeNull();
    expect(win.pageBack()).toBe(false);

    sec.closeSecurityApp();
    expect(clearHeader).toHaveBeenCalledWith('security-hub-window');
  });

  it('App Network is recognized by phone-shell topPage(), and Boxes/Netboot dialog cancel delegates to pageBack()', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({
      networks: [],
      containers: [],
      edition_ok: true,
      enabled: false,
      boxes: [],
      apps: [],
      power: true,
    });

    const { topPage } = await import('../components/phone-shell.js');
    // Reinstall stub after importing phone-shell.js (which assigns window.kibotoPhoneShell)
    window.kibotoPhoneShell = /** @type {any} */ ({ setHeader, clearHeader });
    const nm = await import('../components/container-network-map.js');
    await nm.openNetworkMap();
    const nmOverlay = /** @type {any} */ (document.getElementById('netmap-overlay'));
    expect(topPage(document)).toBe(nmOverlay);
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'netmap-overlay' }));
    expect(nmOverlay.pageBack()).toBe(true);
    expect(clearHeader).toHaveBeenCalledWith('netmap-overlay');

    // Boxes & Netboot top-layer <dialog>: do NOT clobber setHeader, cancel event delegates to pageBack()
    setHeader.mockClear();
    const nb = await import('../components/netboot/netboot-app.js');
    const nbDlg = /** @type {any} */ (await nb.openNetboot());
    expect(setHeader).not.toHaveBeenCalled();
    const nbSpy = vi.spyOn(nbDlg, 'pageBack');
    nbDlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(nbSpy).toHaveBeenCalledTimes(1);

    const bx = await import('../components/boxes/boxes-app.js');
    const bxDlg = /** @type {any} */ (await bx.openBoxes());
    expect(setHeader).not.toHaveBeenCalled();
    const bxSpy = vi.spyOn(bxDlg, 'pageBack');
    bxDlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(bxSpy).toHaveBeenCalledTimes(1);

    const fs = await import('../components/front-screen-app.js');
    fs.openFrontScreenApp();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'fsapp-window' }));
    document.querySelector('#fsapp-window .close-btn')?.click();
    expect(clearHeader).toHaveBeenCalledWith('fsapp-window');

    const ma = await import('../components/my-apps.js');
    await ma.openMyApps();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'my-apps-window' }));
    document.querySelector('#my-apps-window .close-btn')?.click();
    expect(clearHeader).toHaveBeenCalledWith('my-apps-window');
  });
});

describe('Wave 6 — CSS & Feature Matrix invariants', () => {
  const WAVE6_STYLES = [
    'frontend/src/styles/management-lazy.css',
    'frontend/src/styles/users-lazy.css',
    'frontend/src/styles/diag-tools-lazy.css',
    'frontend/src/styles/drive-health-lazy.css',
    'frontend/src/styles/62-drive-health.css',
    'frontend/src/styles/11-fans-smart.css',
    'frontend/src/styles/activity-lazy.css',
    'frontend/src/styles/vm-lazy.css',
    'frontend/src/styles/40-vm-console.css',
    'frontend/src/styles/41-vm-config.css',
    'frontend/src/styles/terminal-lazy.css',
    'frontend/src/styles/monitor-lazy.css',
    'frontend/src/styles/hardware-drawer.css',
    'frontend/src/styles/security-lazy.css',
    'frontend/src/styles/netmap-lazy.css',
    'frontend/src/styles/boxes-lazy.css',
    'frontend/src/styles/netboot-lazy.css',
    'frontend/src/styles/front-screen-lazy.css',
    'frontend/src/styles/31-network-inspector.css',
    'frontend/src/styles/32-network-host-vlan.css',
    'frontend/src/styles/home-network-lazy.css',
    'frontend/src/styles/pc-backup-lazy.css',
    'frontend/src/styles/20-backup-buttons.css',
    'frontend/src/styles/my-apps-lazy.css',
  ];

  it('has zero literal 100vh in vm-console-direct.css and all Wave 6 stylesheets', () => {
    expect(readRepo('frontend/src/vm-console-direct.css')).not.toContain('100vh');
    for (const rel of WAVE6_STYLES) {
      expect(readRepo(rel), rel).not.toMatch(/\b100vh\b/);
    }
  });

  it('enforces OLED Black and Light Mode 2.0 parity across all Wave 6 stylesheets', () => {
    for (const rel of WAVE6_STYLES) {
      const css = readRepo(rel);
      expect(css, `${rel} Light 2.0`).toContain('body.theme-light');
      expect(css, `${rel} OLED`).toContain('body.theme-oled:not(.theme-light)');
    }
  });

  it('enforces key Wave 6 fixes: 480px VM modal, data-own-head subpages, Security top-tools, Drive Health dialog-wrap, real DOM selectors', () => {
    expect(readRepo('frontend/src/styles/60-mgmt-window.css')).toContain(
      'body.phone-shell .mgmt-page-head.is-own > :not(.mgmt-phone-bar):not(.mgmt-phone-subpages)'
    );
    expect(readRepo('frontend/src/styles/management-lazy.css')).toContain(
      'body:not(.phone-shell) .mgmt-phone-grouplist'
    );
    expect(readRepo('frontend/src/styles/62-drive-health.css')).toContain('body:not(.phone-shell) .dh-dialog-wrap');
    expect(readRepo('frontend/src/styles/security-lazy.css')).toContain(
      'body.phone-shell .security-window .sechub-top-tools'
    );
    expect(readRepo('frontend/src/styles/41-vm-config.css')).toMatch(
      /body\.phone-shell\s+\.vm-modal-window[\s\S]*min-width:\s*0/
    );
    expect(readRepo('frontend/src/styles/40-vm-console.css')).not.toContain('#090e17');
    expect(readRepo('frontend/src/styles/11-fans-smart.css')).not.toContain('#0e1b1d');
    expect(readRepo('frontend/src/styles/31-network-inspector.css')).not.toContain('background: #3bf58b');
    expect(readRepo('frontend/src/styles/activity-lazy.css')).not.toContain(
      '[data-view="settings"] .actapp-gear { display: inline-flex; }'
    );
    expect(readRepo('frontend/src/styles/terminal-lazy.css')).toMatch(
      /body\.phone-shell\.kb-keyboard-open\s+\.terminal-window\s+\.tm-statusbar[\s\S]*display:\s*none/
    );
    expect(readRepo('frontend/src/styles/netmap-lazy.css')).toMatch(
      /body\.phone-shell\s+#netmap-overlay\s+\.nm-phonebar[\s\S]*display:\s*none/
    );
  });

  it('updates docs/feature-matrix.json mobile_web_app with neutral Mobile 2.0 summary and zero personal data', () => {
    const raw = readRepo('docs/feature-matrix.json');
    expect(raw).not.toMatch(/10\.40\.30|myunraid/i);
    const json = JSON.parse(raw);
    const entry = json.groups.flatMap((g) => g.features).find((f) => f.id === 'mobile_web_app');
    expect(entry).toBeTruthy();
    expect(entry.note).toContain('Mobile 2.0');
    expect(entry.note).toContain('30+ nested Settings sub-pages');
  });
});
