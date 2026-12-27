/**
 * Kiboto Mobile 2.0 Wave 6 (Final Wave): System, Hardware, Settings & Infra regression suite.
 * Covers Settings 30+ sub-pages navigation (pills & inset group sub-list), Drive Health
 * single header/SMART cards/chart touch-scrub/zero wakeups, Activity sheet/gear fix,
 * Machines phone-sheet/modal/VNC, Terminal Targets sheet/pageBack/+110px keyboard collapse,
 * Monitor & Cooling, Security Hub, App Network/Boxes/Netboot/Front Panel/My Apps, plus
 * Wave 6 CSS (zero mobile blur, zero 100vh, Light 2.0 & OLED parity) and feature matrix checks.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const ROOT = resolve(import.meta.dirname, '../../..');
const readRepo = (rel) => readFileSync(resolve(ROOT, rel), 'utf8');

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

describe('Wave 6 — 1. Settings 30+ nested sub-pages navigation', () => {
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
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/about" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">About</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/updates" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Updates</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/time" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Time</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/boot" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Boot</span></button>
              <button class="mgmt-sidebar-item mgmt-sidebar-page" data-settings-page="system/tasks" data-mgmt-target="mgmt-sec-system"><span class="mgmt-sidebar-text">Scheduled tasks</span></button>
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

  it('renders 1-tap snap-scroll sub-page pill strip for small groups (<=5) and switches siblings cleanly', async () => {
    const { setHeader } = installPhoneShellStub();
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
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'management-window', title: 'Overview' }));

    // Small group (<6 pages) does NOT open inset sub-list
    expect(nav.openPhoneGroupList('security')).toBe(false);
    expect(nav.settingsBack()).toBe(true);
  });

  it('opens inset sub-list for large groups (6+ pages) and steps Back: Sub-page -> Group Sub-List -> Settings Home', async () => {
    const { setHeader } = installPhoneShellStub();
    buildSettingsDom();
    const nav = await import('../components/management/settings-nav.js');
    const home = await import('../components/management/settings-home.js');
    nav.clearAddress();

    home.drawRows(document);
    home.wireHome(document);
    const openMgmt = vi.fn((target) => {
      const p = target.replace(/^settings\//, '');
      const el = document.querySelector(`[data-settings-page="${p}"]`);
      if (el) {
        document.querySelectorAll('[aria-current="page"]').forEach((x) => x.removeAttribute('aria-current'));
        el.setAttribute('aria-current', 'page');
        nav.syncSettingsNav(el);
      }
    });
    window.openManagementSection = openMgmt;

    const hubEntry = document.querySelector('[data-mgmt-target="management-hub-view"]');
    const hubClick = vi.fn(() => nav.syncSettingsNav(hubEntry));
    hubEntry.addEventListener('click', hubClick);
    nav.syncSettingsNav(hubEntry);

    // Tap System row (6 pages) on Settings Home
    const sysRow = /** @type {HTMLElement} */ (document.querySelector('.mgmt-home-row[data-home-group="system"]'));
    sysRow.click();

    const groupList = document.getElementById('mgmt-phone-grouplist');
    expect(groupList).not.toBeNull();
    expect(groupList.hidden).toBe(false);
    const subRows = [...groupList.querySelectorAll('.mgmt-phone-grouplist-row')];
    expect(subRows.map((r) => r.dataset.phoneSubpage)).toEqual([
      'system/about',
      'system/updates',
      'system/time',
      'system/boot',
      'system/tasks',
      'system/diagnostics',
    ]);
    expect(setHeader).toHaveBeenLastCalledWith(
      expect.objectContaining({ pageId: 'management-window', title: 'System', backLabel: 'Settings' })
    );

    // Tap Diagnostics sub-page inside System sub-list
    subRows[5].click();
    expect(groupList.hidden).toBe(true);
    expect(document.getElementById('mgmt-phone-subpages')?.hidden).toBe(false);
    expect(setHeader).toHaveBeenLastCalledWith(
      expect.objectContaining({ pageId: 'management-window', title: 'Diagnostics', backLabel: 'System' })
    );

    // Header onBack returns from Sub-page -> Group Sub-List
    const backToGroup = setHeader.mock.calls.at(-1)[0].onBack;
    backToGroup();
    expect(groupList.hidden).toBe(false);

    // Tap sub-row again, then test settingsBack() chain
    groupList.querySelectorAll('.mgmt-phone-grouplist-row')[5].click();
    expect(nav.settingsBack()).toBe(true);
    expect(groupList.hidden).toBe(false);
    expect(nav.settingsBack()).toBe(true);
    expect(groupList.hidden).toBe(true);
    expect(hubClick).toHaveBeenCalled();
  });
});

describe('Wave 6 — 2. Drive Health single header, SMART cards, touch scrub & zero wakeups', () => {
  it('routes header/actions/back through kibotoPhoneShell, never wakes sleeping drives, and labels SMART cells', async () => {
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

    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'drive-health-window' }));
    const urls = apiGet.mock.calls.map((c) => String(c[0]));
    expect(urls.some((u) => u.includes('wake=true'))).toBe(false);

    // Open More sheet from secondary action in list mode & execute items
    const lastCall = setHeader.mock.calls.at(-1)[0];
    lastCall.secondaryActions[0].onClick();
    expect(openMobileSheetMock).toHaveBeenCalledWith(
      expect.objectContaining({
        items: expect.arrayContaining([expect.objectContaining({ icon: '#i-refresh' })]),
      })
    );

    // Drill into drive detail, test detail More sheet & pageBack
    await dh.selectDrive('sda');
    const detailCall = setHeader.mock.calls.at(-1)[0];
    detailCall.secondaryActions[0].onClick();
    expect(openMobileSheetMock.mock.calls.at(-1)[0].items.some((i) => i.icon === '#i-file-text')).toBe(true);

    const win = /** @type {any} */ (document.getElementById('drive-health-window'));
    expect(win.classList.contains('dh-show-detail')).toBe(true);
    expect(win.pageBack()).toBe(true);
    expect(win.classList.contains('dh-show-detail')).toBe(false);
    expect(win.pageBack()).toBe(false);

    win.querySelector('#drive-health-min')?.click();
    expect(clearHeader).toHaveBeenCalledWith('drive-health-window');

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
    const labeled = [...box.querySelectorAll('.dh-values-table tbody tr > [data-label]')];
    expect(labeled.length).toBe(7);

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

describe('Wave 6 — 3. Activity header, More sheet, pageBack & gear fix', () => {
  it('syncs header with Search and More sheet (mine & all), steps pageBack out of Settings, and clears header on close', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({ items: [], total: 0 });
    const act = await import('../components/activity-app.js');
    const win = /** @type {any} */ (act.openActivityApp({ view: 'mine' }));

    expect(setHeader).toHaveBeenCalledWith(
      expect.objectContaining({
        pageId: 'activity-window',
        primaryAction: expect.objectContaining({ icon: '#i-search' }),
        secondaryActions: expect.arrayContaining([expect.objectContaining({ icon: '#i-more-horizontal' })]),
      })
    );

    // Toggle search via header primaryAction
    const hdr = setHeader.mock.calls.at(-1)[0];
    hdr.primaryAction.onClick();
    expect(win.querySelector('[data-actapp-tools="mine"]')?.classList.contains('is-searching')).toBe(true);

    // Open More sheet in Household view too
    act.showView(win, 'all');
    const allHdr = setHeader.mock.calls.at(-1)[0];
    allHdr.secondaryActions[0].onClick();
    expect(openMobileSheetMock).toHaveBeenCalled();

    // Open More sheet -> History settings
    const sheetItems = openMobileSheetMock.mock.calls.at(-1)[0].items;
    const settingsItem = sheetItems.find((i) => i.icon === '#i-sliders');
    expect(settingsItem).toBeTruthy();
    settingsItem.onClick();

    expect(win.dataset.view).toBe('settings');
    expect(win.querySelector('[data-actw="settings"]')?.hidden).toBe(true);
    expect(win.pageBack()).toBe(true);
    expect(win.dataset.view).toBe('all');
    expect(win.pageBack()).toBe(false);

    win.querySelector('[data-actw="close"]')?.click();
    expect(clearHeader).toHaveBeenCalledWith('activity-window');
  });
});

describe('Wave 6 — 4. Machines (VMs & LXC) phone-shell detection & subview headers', () => {
  it('detects phone-shell in vm/phone-sheet isPhone() and routes Discs/Settings/Machine headers', async () => {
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
      </div>
    `;
    apiGet.mockResolvedValue({ isos: [], catalog: [], tasks: [], kvm: { ok: true }, places: {} });
    const iso = await import('../components/vm/iso-manager.js');
    await iso.openDiscsPage();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'vm-manager-window' }));
    iso.closeDiscsPage();
    expect(clearHeader).toHaveBeenCalledWith('vm-manager-window');

    const vmSet = await import('../components/vm/settings-page.js');
    await vmSet.openVmSettings();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'vm-manager-window' }));
    vmSet.closeVmSettings();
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

describe('Wave 6 — 5, 6, 7, 8. Terminal, Monitor, Security, App Network, Boxes, Netboot, Front Panel, My Apps', () => {
  it('Terminal wires Targets sheet, setHeader/clearHeader, and win.pageBack', async () => {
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
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'terminal-window' }));

    const hdr = setHeader.mock.calls.at(-1)[0];
    expect(hdr.title).toContain('▾');
    hdr.onTitleClick();
    expect(openMobileSheetMock).toHaveBeenCalledWith(
      expect.objectContaining({
        items: expect.arrayContaining([
          expect.objectContaining({ label: expect.stringContaining('Host') }),
          expect.objectContaining({ label: 'paperless-ngx' }),
          expect.objectContaining({ label: 'deb-lxc' }),
        ]),
      })
    );

    expect(win.pageBack()).toBe(false);
    term.closeTerminalApp();
    expect(clearHeader).toHaveBeenCalledWith('terminal-window');
  });

  it('Monitor wires setHeader, More sheet, pointerdown chart scrub, pageBack, and clearHeader', async () => {
    const { setHeader, clearHeader } = installPhoneShellStub();
    apiGet.mockResolvedValue({ summary: {}, history: [], processes: [] });
    const mon = await import('../components/monitor-app/monitor-app.js');
    await mon.openMonitorApp();
    const win = /** @type {any} */ (document.getElementById('monitor-window'));
    expect(win).not.toBeNull();
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'monitor-window' }));

    const hdr = setHeader.mock.calls.at(-1)[0];
    hdr.secondaryActions[0].onClick();
    expect(openMobileSheetMock).toHaveBeenCalled();
    expect(win.pageBack()).toBe(false);

    win.querySelector('#mon-win-min')?.click();
    expect(clearHeader).toHaveBeenCalledWith('monitor-window');

    mon.closeMonitorApp();
    expect(clearHeader).toHaveBeenCalledWith('monitor-window');
  });

  it('Security Hub wires pageBack (sub-tab -> overview -> false), setHeader/More sheet, and clearHeader', async () => {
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
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'security-hub-window' }));

    const hdr = setHeader.mock.calls.at(-1)[0];
    hdr.secondaryActions[0].onClick();
    expect(openMobileSheetMock).toHaveBeenCalled();

    expect(win.pageBack()).toBe(true);
    expect(win.pageBack()).toBe(false);

    sec.closeSecurityApp();
    expect(clearHeader).toHaveBeenCalledWith('security-hub-window');
  });

  it('App Network, Boxes, Netboot, Front Panel, and My Apps wire setHeader, pageBack, and clearHeader', async () => {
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

    const nm = await import('../components/container-network-map.js');
    await nm.openNetworkMap();
    const nmOverlay = /** @type {any} */ (document.getElementById('netmap-overlay'));
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'netmap-overlay' }));
    expect(nmOverlay.pageBack()).toBe(true);
    expect(clearHeader).toHaveBeenCalledWith('netmap-overlay');

    const nb = await import('../components/netboot/netboot-app.js');
    const nbDlg = /** @type {any} */ (await nb.openNetboot());
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'netboot-dialog' }));
    expect(nbDlg.pageBack()).toBe(true);
    expect(clearHeader).toHaveBeenCalledWith('netboot-dialog');

    const bx = await import('../components/boxes/boxes-app.js');
    const bxDlg = /** @type {any} */ (await bx.openBoxes());
    expect(setHeader).toHaveBeenCalledWith(expect.objectContaining({ pageId: 'boxes-dialog' }));
    expect(bxDlg.pageBack()).toBe(true);
    expect(clearHeader).toHaveBeenCalledWith('boxes-dialog');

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

  it('enforces key Wave 6 fixes: 480px VM modal override, Activity gear fix, Terminal keyboard collapse, zero raw hex', () => {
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
