// kidview: someone without system:view (a kid, a guest) gets no Overview that only says "Permission
// denied", no raw "Required scope" text, and no hardware reads that can only answer 403. The order of
// the tests matters: the page's account starts unknown, then a kid signs in, then the owner.
import { describe, it, expect, vi, beforeAll, afterEach } from 'vitest';
import fs from 'fs';
import path from 'path';
import { api, ApiError } from '../api.js';
import { HARDWARE_READ, STATUS_READ, hideUnusable, mayUse, whenAllowed } from '../route-access.js';
import { homeEntry } from '../components/management/sidebar-current.js';
import { syncGroups } from '../components/management/settings-nav.js';
import { statusBoxHtml, statusSaid, statusState } from '../components/management/status-box.js';
import { initManagement } from '../components/management.js';
import { initLedControl } from '../components/led-control.js';
import { initFanControl, initAcousticCalibration } from '../components/fan-control.js';
import { initSettings } from '../components/settings.js';
import { signIn, OWNER } from './helpers/signed-in.js';

const KID = { username: 'den', role: 'kid', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] };
const SHARE = { username: 'robin', role: 'share_user', scopes: ['shares:read', 'shares:user_write', 'system:view'] };
const AUDITOR = { username: 'ash', role: 'auditor', scopes: ['hardware:read'] };
const MW = fs.readFileSync(path.resolve(__dirname, '../windows/management-window.html'), 'utf8');
const DRAWER = fs.readFileSync(path.resolve(__dirname, '../windows/drawer.html'), 'utf8');
const HW = /\/api\/(lcd_status|fans|led|screen|buttons)/;

const hardwareReads = (get) => get.mock.calls.map(([url]) => String(url)).filter((url) => HW.test(url));
const overviewEntry = () =>
  /** @type {HTMLElement} */ (document.querySelector('.mgmt-sidebar-item[data-mgmt-target="management-hub-view"]'));

/** The real sidebar, from the window's own markup. */
function realSidebar() {
  const doc = new DOMParser().parseFromString(MW, 'text/html');
  document.body.innerHTML = '';
  document.body.append(/** @type {Element} */ (doc.querySelector('.mgmt-sidebar-nav')));
}

/** A small Settings window: Overview, Storage, General and Appearance. */
const WINDOW = `
  <div id="management-modal-overlay"><div id="management-window"><div id="management-window-header"><span id="management-header-title-text"></span></div>
    <nav class="mgmt-sidebar-nav">
      <button class="mgmt-sidebar-item active" data-mgmt-target="management-hub-view"></button>
      <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-storage" data-route="storage"></button>
      <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-system-group" data-route="general"></button>
      <button class="mgmt-sidebar-item" data-mgmt-target="mgmt-sec-wallpaper" data-route="appearance"></button>
    </nav>
    <div id="management-hub-view"><h2 class="mgmt-hub-heading">Overview</h2></div>
    <div id="management-detail-container" style="display:none">
      <div id="mgmt-sec-storage" class="mgmt-detail-card" style="display:none"></div>
      <div id="mgmt-sec-system-group" class="mgmt-detail-card" style="display:none"></div>
      <div id="mgmt-sec-wallpaper" class="mgmt-detail-card" style="display:none"></div>
    </div></div></div>`;

afterEach(() => {
  vi.restoreAllMocks();
});

describe('the rights helpers', () => {
  it('while the account is unknown nothing is read, and the front panel page reads at once', () => {
    expect(mayUse(HARDWARE_READ)).toBe(false);
    const later = vi.fn();
    whenAllowed(HARDWARE_READ, later);
    expect(later).not.toHaveBeenCalled();
    const lcd = vi.fn();
    whenAllowed(HARDWARE_READ, lcd, true);
    expect(lcd).toHaveBeenCalledTimes(1);
    signIn(KID); // a kid may not: still waiting
    expect(later).not.toHaveBeenCalled();
    signIn(AUDITOR); // hardware:read is enough
    expect(later).toHaveBeenCalledTimes(1);
    signIn(OWNER); // once only
    expect(later).toHaveBeenCalledTimes(1);
    expect(mayUse(STATUS_READ, SHARE)).toBe(true);
    expect(mayUse(STATUS_READ, KID)).toBe(false);
    expect(mayUse(HARDWARE_READ, { scopes: ['*:read'] })).toBe(true);
  });
});

describe("Settings' Overview for someone without system:view", () => {
  it('the real sidebar has no Overview for a kid, who starts on their first entry: You, My account', () => {
    realSidebar();
    hideUnusable(document, KID);
    syncGroups();
    expect(overviewEntry().hidden).toBe(true);
    const home = homeEntry();
    expect(home?.dataset.settingsPage).toBe('you/account'); // You is the only group kids see (setui-a)
    expect(home?.hidden).toBe(false);
    const groups = [...document.querySelectorAll('.mgmt-sidebar-item[data-settings-group]')];
    expect(
      groups.filter((g) => !(/** @type {HTMLElement} */ (g).hidden)).map((g) => g.getAttribute('data-settings-group'))
    ).toEqual(['you']);
  });

  it('an owner and a household member with system:view keep the Overview as home', () => {
    realSidebar();
    hideUnusable(document, KID);
    hideUnusable(document, SHARE);
    expect(overviewEntry().hidden).toBe(false);
    expect(homeEntry()).toBeNull();
    hideUnusable(document, OWNER);
    expect(overviewEntry().hidden).toBe(false);
    expect(homeEntry()).toBeNull();
  });

  it('a page that was not drawn by these rules gives no home', () => {
    document.body.innerHTML = '<nav class="mgmt-sidebar-nav"></nav>';
    expect(homeEntry()).toBeNull();
  });
});

describe('the status box says "no permission" in words', () => {
  const denied = new ApiError(
    "Permission denied. Required scope: 'system:view'. Current role: 'kid'. Ask the owner of this server if you need access.",
    { status: 403, error: 'forbidden' }
  );

  it('a 403 shows no scope or role and no Try again', () => {
    const state = statusState({ error: denied });
    expect(state.denied).toBe(true);
    const box = statusBoxHtml(state);
    expect(box).not.toMatch(/scope|role|Permission denied/i);
    expect(box).not.toContain('data-ov-retry');
    expect(box).toContain('not shown for your account');
    expect(statusSaid(state)).toBe("The server's status is not shown for your account");
  });

  it('any other failure still says why and offers Try again', () => {
    const state = statusState({ error: new ApiError('Request failed (HTTP 500)', { status: 500 }) });
    expect(state.denied).toBe(false);
    const box = statusBoxHtml(state);
    expect(box).toContain('Request failed (HTTP 500)');
    expect(box).toContain('data-ov-retry');
    expect(statusSaid(state)).toBe('Kiboto could not check how things are');
  });
});

describe('Settings opens on the first entry for a kid, on the Overview for the owner', () => {
  let get;
  beforeAll(() => {
    Element.prototype.scrollIntoView = vi.fn();
    document.body.innerHTML = WINDOW;
    try {
      initManagement();
    } catch (_) {
      /* parts of the window this test doesn't build */
    }
  });

  const shown = (id) => /** @type {HTMLElement} */ (document.getElementById(id)).style.display;
  const statusAsked = () => get.mock.calls.some(([url]) => url === '/api/system/status-summary');

  it('a kid lands on their first entry and the status is not asked for', async () => {
    get = vi.spyOn(api, 'get').mockResolvedValue({});
    signIn(KID);
    window.openManagementWindow();
    expect(shown('management-hub-view')).toBe('none');
    expect(shown('mgmt-sec-wallpaper')).toBe('block'); // General is the household's, not a kid's (setui-a)
    expect(overviewEntry().classList.contains('active')).toBe(false);
    expect(statusAsked()).toBe(false);
  });

  it('the owner gets the Overview again, with the status', async () => {
    get = vi.spyOn(api, 'get').mockResolvedValue({ items: [] });
    signIn(OWNER);
    window.openManagementWindow();
    expect(shown('management-hub-view')).toBe('grid');
    expect(overviewEntry().classList.contains('active')).toBe(true);
    await vi.waitFor(() => expect(statusAsked()).toBe(true));
  });

  it('a kid who signs in while the Overview is open is moved off it', () => {
    get = vi.spyOn(api, 'get').mockResolvedValue({});
    window.openManagementWindow();
    expect(shown('management-hub-view')).toBe('grid');
    signIn(KID);
    expect(shown('management-hub-view')).toBe('none');
    expect(shown('mgmt-sec-wallpaper')).toBe('block'); // General is the household's, not a kid's (setui-a)
  });
});

describe('the hardware drawer reads nothing a kid may not', () => {
  it('a kid: the light bar, fans, front screen and copy button are not asked for', async () => {
    signIn(KID);
    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    document.body.innerHTML = `${DRAWER}<button id="btn-start-acoustic-sweep"></button><button id="btn-stop-acoustic-sweep"></button>`;
    initLedControl();
    initFanControl();
    initAcousticCalibration();
    initSettings();
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    await new Promise((r) => setTimeout(r, 0));
    expect(hardwareReads(get)).toEqual([]);
  });

  it('the owner signing in on the same page reads them then', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    signIn(OWNER);
    await vi.waitFor(() => {
      const read = hardwareReads(get);
      for (const url of [
        '/api/led',
        '/api/fans',
        '/api/fans/presets',
        '/api/lcd_status',
        '/api/screen',
        '/api/buttons',
      ])
        expect(read).toContain(url);
    });
  });

  it('an owner already signed in reads at once, as before', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({});
    document.body.innerHTML = DRAWER;
    initLedControl();
    initFanControl();
    window.dispatchEvent(new Event('kiboto:lang-changed'));
    await vi.waitFor(() => expect(hardwareReads(get)).toEqual(expect.arrayContaining(['/api/led', '/api/fans'])));
    expect(hardwareReads(get).filter((u) => u === '/api/fans/presets').length).toBeGreaterThanOrEqual(2);
  });
});
