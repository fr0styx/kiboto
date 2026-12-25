/**
 * appui-b: Installed (one status line, one main action, "⋯" with Settings), App Center's Settings
 * page (For me above Household), an app's own Settings page, the keyboard in the list, and asking
 * for an app (an adult asks in My apps; an administrator approves or declines in App Center).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api } = await import('../api.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');
const { appsView, saveAppsView } = await import('../components/apps-cards.js');
const aset = await import('../components/apps-settings.js');
const appset = await import('../components/apps-app-settings.js');
const asks = await import('../components/apps-requests.js');
const ask = await import('../components/my-apps-ask.js');
const { bindRoving, rovingRows } = await import('../components/apps-roving.js');

const box = (name, state = 'running', extra = {}) => ({
  id: name,
  name,
  image: `x/${name}`,
  state,
  status: state === 'running' ? 'Up' : 'Exited',
  ports: [],
  ...extra,
});
let containers = [];
let gets = {};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const win = () => /** @type {HTMLElement} */ (document.getElementById('containers-manager-window'));
const css = fs.readFileSync(path.resolve(__dirname, '../styles/apps-store-lazy.css'), 'utf8');

function desktop() {
  window.matchMedia = /** @type {any} */ (
    vi.fn(() => ({ matches: false, addEventListener() {}, removeEventListener() {} }))
  );
}

beforeEach(() => {
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  window._containersManagerInitialized = false;
  window.DockManager = DockManager;
  DockManager.windows = {};
  window.location.hash = '';
  localStorage.removeItem('kiboto_apps_details');
  localStorage.removeItem('kiboto_apps_view');
  containers = [];
  gets = {};
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  ask._resetAskForTesting();
  vi.clearAllMocks();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u in gets) {
      const v = gets[u];
      if (v instanceof Error) throw v;
      return typeof v === 'function' ? v() : v;
    }
    if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: [] };
    if (u.startsWith('/api/docker/containers')) return containers;
    return [];
  });
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'put').mockResolvedValue({});
});

afterEach(() => {
  cm.stopCwAutoRefresh();
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.restoreAllMocks();
});

describe('Installed', () => {
  it('says the counts once, in the status line, the same as the list shows', () => {
    expect(cm.countLine({ running: 2, stopped: 1, updates: 0 })).toBe('2 running · 1 stopped');
    expect(cm.countLine({ running: 2, stopped: 1, updates: 3 })).toBe('2 running · 1 stopped · 3 can be updated');
    cm.initContainersManager();
    // two containers of one stack are one app without the Docker details, and counted so
    cm.renderContainersWindowTable([
      box('web', 'running', { stack: 'site' }),
      box('db', 'running', { stack: 'site' }),
      box('old', 'exited'),
    ]);
    expect($('#cw-stat-daemon').textContent).toBe('1 running · 1 stopped');
    expect(document.querySelectorAll('#cw-docker-containers-tbody tr[data-id]')).toHaveLength(2);
    // no second set of numbers in the header or on the filters
    for (const id of ['cw-count-all', 'cw-count-running', 'cw-pill-updates'])
      expect(document.getElementById(id)).toBeNull();
    localStorage.setItem('kiboto_apps_details', '1');
    cm.renderContainersWindowTable();
    expect($('#cw-stat-daemon').textContent).toBe('2 running · 1 stopped');
  });

  it('has one main action: Check for updates, or Update all when there are updates', () => {
    cm.initContainersManager();
    cm.renderContainersWindowTable([box('a')]);
    expect($('#btn-cw-check-updates').hidden).toBe(false);
    expect($('#btn-cw-update-all').hidden).toBe(true);
    cm._setCwUpdatesCacheForTesting({ updates_available_count: 1, containers: { a: { has_update: true } } });
    cm.renderContainersWindowTable();
    expect($('#btn-cw-check-updates').hidden).toBe(true);
    expect($('#btn-cw-update-all').hidden).toBe(false);
    cm._setCwUpdatesCacheForTesting(null);
  });

  it('keeps Clean up out of Installed and "⋯"; on Settings it is a card for administrators (appcv-b)', () => {
    cm.initContainersManager();
    expect($('#aps-installed').textContent).not.toContain('Clean up');
    expect(cm.cwMoreItems().map((i) => i.key)).not.toContain('prune');
    localStorage.setItem('kiboto_apps_details', '1');
    expect(cm.cwMoreItems().map((i) => i.key)).toContain('prune');
    localStorage.removeItem('kiboto_apps_details');
    // its card on Settings is shown to administrators, in the simple view too
    expect($('#btn-cw-prune').closest('.aps-set-card')?.classList.contains('aps-set-admin')).toBe(true);
    expect($('#btn-cw-prune').closest('.aps-set-experts')).toBeNull();
  });

  it('"⋯" is a short menu with menu and menuitem roles, grouped, and leads to Settings', () => {
    desktop();
    cm.initContainersManager();
    const more = $('#btn-cw-more');
    expect(more.getAttribute('aria-haspopup')).toBe('menu');
    more.click();
    const menu = $('.cw-menu[role="menu"]');
    expect(menu).not.toBeNull();
    const items = [...menu.querySelectorAll('[role="menuitem"]')];
    expect(items.length).toBeLessThanOrEqual(4);
    expect(menu.querySelectorAll('[role="separator"]').length).toBeGreaterThan(0);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    /** @type {HTMLElement} */ (menu.querySelector('[data-key="settings"]')).click();
    expect($('.aps-side [data-aps-tab="settings"]').getAttribute('aria-current')).toBe('page');
  });

  it('the bulk bar is translated and stays in the household view (Pause and Resume only with the details)', () => {
    cm.initContainersManager();
    expect($('#cw-docker-bulk-count').textContent).toBe('0 selected');
    expect($('[data-bulk="start"]').textContent).toContain('Start');
    expect($('[data-bulk="pause"]').classList.contains('cw-bulk-docker')).toBe(true);
    expect(css).toMatch(/cw-simple :is\(\.cw-bulk-docker,/);
    expect(css).not.toMatch(/cw-simple[^{]*#cw-docker-bulk-bar/);
  });

  it("an app's name opens its own Settings page, the same for one container and for an app of parts", () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'], preferences: {} };
    gets['/api/docker/updates/policies'] = { default: 'notify' };
    cm.initContainersManager();
    cm.renderContainersWindowTable([
      box('web', 'running', { stack: 'site' }),
      box('db', 'running', { stack: 'site' }),
      box('solo'),
    ]);
    const names = /** @type {NodeListOf<HTMLElement>} */ (
      document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link')
    );
    names[0].click();
    expect($('#aps-installed').classList.contains('aps-appset-on')).toBe(true);
    expect($('#aps-appset-title').textContent).toBe('site');
    expect($('#aps-appset').textContent).toContain('Part: db');
    /** @type {HTMLElement} */ ($('[data-appset-back]')).click();
    expect($('#aps-installed').classList.contains('aps-appset-on')).toBe(false);
    names[1].click();
    expect($('#aps-appset-title').textContent).toBe('solo');
    expect($('#aps-appset').textContent).toContain('Details and log');
    expect(css).toContain('.aps-installed.aps-appset-on > :not(.aps-appset) { display: none; }');
  });
});

describe('the keyboard in the list', () => {
  it('one Tab stop per app; Left and Right inside the row, Up and Down to the next app', () => {
    document.body.innerHTML = `<table><tbody id="tb">
      <tr><td><input type="checkbox" id="a1"></td><td><button id="a2">a</button></td><td><button id="a3">⋯</button></td></tr>
      <tr><td><input type="checkbox" id="b1"></td><td><button id="b2">b</button></td><td><button id="b3">⋯</button></td></tr>
    </tbody></table>`;
    const tb = $('#tb');
    bindRoving(tb, 'tr');
    rovingRows(tb, 'tr');
    const stops = [...tb.querySelectorAll('input, button')].filter(
      (el) => /** @type {HTMLElement} */ (el).tabIndex === 0
    );
    expect(stops.map((s) => s.id)).toEqual(['a1', 'b1']);
    const key = (el, k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true }));
    $('#a1').focus();
    key($('#a1'), 'ArrowRight');
    expect(document.activeElement?.id).toBe('a2');
    expect($('#a2').tabIndex).toBe(0);
    expect($('#a1').tabIndex).toBe(-1);
    key($('#a2'), 'ArrowDown');
    expect(document.activeElement?.id).toBe('b2');
    key($('#b2'), 'End');
    expect(document.activeElement?.id).toBe('b3');
    key($('#b3'), 'Home');
    expect(document.activeElement?.id).toBe('b1');
    key($('#b1'), 'ArrowUp');
    expect(document.activeElement?.id).toBe('a1');
    rovingRows(tb, 'tr'); // a redraw keeps the stop used last
    expect($('#a1').tabIndex).toBe(0);
  });
});

describe("App Center's Settings", () => {
  it('For me comes before Household; Docker details and List/Cards are there, saved per person on the server', () => {
    const user = { username: 'sam', scopes: ['*'], preferences: {} };
    /** @type {any} */ (globalThis).kibotoUser = user;
    cm.initContainersManager();
    cm.openContainersManager({ view: 'settings' });
    const me = $('.aps-set-me');
    const home = $('.aps-set-home');
    expect(me.compareDocumentPosition(home) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(me.querySelector('#aps-set-details')).not.toBeNull();
    expect(me.querySelector('#aps-set-view[role="radiogroup"]')).not.toBeNull();
    /** @type {HTMLElement} */ ($('[data-aps-view="cards"]')).click();
    expect(api.put).toHaveBeenCalledWith('/api/auth/me/preferences', { apps_view: 'cards' });
    expect(user.preferences.apps_view).toBe('cards');
    expect($('[data-aps-view="cards"]').getAttribute('aria-checked')).toBe('true');
    // another device: the account's choice wins over what this browser kept
    localStorage.setItem('kiboto_apps_view', 'table');
    expect(appsView()).toBe('cards');
    expect(saveAppsView('table')).toBe(true);
    // Back goes to Installed
    /** @type {HTMLElement} */ ($('[data-aps-back]')).click();
    expect($('.aps-side [data-aps-tab="installed"]').getAttribute('aria-current')).toBe('page');
  });

  it("shows the household's stored values; the days of the way back as a select; the data folder read-only", async () => {
    document.body.innerHTML = `<div id="w">${String(aset.settingsHtml())}</div>`;
    const w = /** @type {HTMLElement} */ (document.getElementById('w'));
    aset.showHousehold(w, {
      default_policy: 'auto',
      check_hour: 4,
      way_back_days: 7,
      data_folder: '/srv/appdata',
      registries: [{ registry: 'ghcr.io', username: 'alex', saved: true }],
    });
    expect(
      /** @type {HTMLInputElement} */ (w.querySelector('input[name="aps-set-policy"][value="auto"]')).checked
    ).toBe(true);
    expect(/** @type {HTMLSelectElement} */ (w.querySelector('#aps-set-hour')).value).toBe('4');
    expect(/** @type {HTMLSelectElement} */ (w.querySelector('#aps-set-keep')).value).toBe('7');
    expect(w.querySelector('#aps-set-folder')?.tagName).not.toBe('INPUT');
    expect(w.querySelector('#aps-set-folder')?.textContent).toBe('appdata'); // its name, not a raw path (appcv-a)
    expect(w.querySelector('#aps-set-folder-where')?.textContent).toBe('In /srv');
    expect(w.textContent).toContain('Tell me only');
    // the weakness scan is a link to Security, its one home
    expect(w.querySelector('[data-aps-goto="mgmt-pane-security"]')).not.toBeNull();
  });

  it('a registry password is sent once and never shown: the list says "saved", the field is emptied', async () => {
    document.body.innerHTML = `<div id="containers-manager-window"><div id="aps-settings">${String(aset.settingsHtml())}</div></div>`;
    const w = win();
    aset.bindAppsSettings(w, { onBack() {}, onDetails() {}, onView() {}, restore() {}, prune() {}, stacks() {} });
    /** @type {any} */ (api.put).mockResolvedValue({
      registries: [{ registry: 'ghcr.io', username: 'alex', saved: true }],
    });
    const val = (id, v) => (/** @type {HTMLInputElement} */ (w.querySelector(id)).value = v);
    val('#aps-reg-host', 'ghcr.io');
    val('#aps-reg-user', 'alex');
    val('#aps-reg-pass', 'pw-for-test');
    w.querySelector('#aps-set-reg-form')?.dispatchEvent(new Event('submit', { cancelable: true }));
    await vi.waitFor(() => expect(w.querySelector('#aps-set-regs')?.textContent).toContain('password saved'));
    expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/registries', {
      registry: 'ghcr.io',
      username: 'alex',
      password: 'pw-for-test',
    });
    expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-reg-pass')).value).toBe('');
    expect(w.innerHTML).not.toContain('pw-for-test');
    expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-reg-pass')).type).toBe('password');
  });

  it('the access overview is for administrators only', async () => {
    document.body.innerHTML = `<div id="w">${String(aset.settingsHtml())}</div>`;
    const w = /** @type {HTMLElement} */ (document.getElementById('w'));
    gets['/api/docker/app-center/settings'] = { default_policy: 'notify', registries: [] };
    gets['/api/docker/app-center/access'] = {
      apps: {
        jellyfin: {
          mode: 'home',
          who: 'some',
          people: ['jo'],
          groups: [],
          look_after: { people: ['den'], groups: [] },
        },
      },
    };
    await aset.renderAppsSettings(w, {
      details: false,
      view: 'table',
      manage: true,
      admin: false,
      names: ['jellyfin'],
      reloadCatalog() {},
    });
    expect(api.get).not.toHaveBeenCalledWith('/api/docker/app-center/access');
    expect(w.querySelector('#aps-set-access')?.textContent).toBe('');
    await aset.renderAppsSettings(w, {
      details: false,
      view: 'table',
      manage: true,
      admin: true,
      names: ['jellyfin', 'plex'],
      reloadCatalog() {},
    });
    const cells = [...w.querySelectorAll('#aps-set-access tbody tr')].map((tr) => tr.textContent);
    expect(cells[0]).toContain('jo');
    expect(cells[0]).toContain('den');
    expect(cells[1]).toContain('Administrators');
    expect(w.querySelector('.aps-set-admin #aps-set-access')).not.toBeNull();
    expect(css).toContain('#containers-manager-window:not(.aps-admin) .aps-set-admin');
  });

  it('the admins are told of five kinds of news about apps, each its own switch, and how in Notifications', () => {
    document.body.innerHTML = `<div id="w">${String(aset.settingsHtml())}</div>`;
    const kinds = [...document.querySelectorAll('.aps-set-alerts .aps-set-name')].map((li) => li.textContent);
    expect(kinds).toContain('New versions of your apps');
    expect(kinds).toHaveLength(5);
    expect(document.querySelectorAll('.aps-set-alerts input[data-aps-alert]')).toHaveLength(5);
    expect(document.querySelector('.aps-set-admin [data-aps-goto="mgmt-pane-notifications"]')).not.toBeNull();
  });
});

describe("an app's own Settings page", () => {
  const page = () => {
    document.body.innerHTML = '<div id="w"><div id="aps-installed"><div id="aps-appset" hidden></div></div></div>';
    return /** @type {HTMLElement} */ (document.getElementById('w'));
  };

  it('"Update automatically": on asks for the app itself, off follows the household again', async () => {
    gets['/api/docker/updates/policies'] = { default: 'notify', web: 'notify' };
    const w = page();
    appset.openAppSettings(
      w,
      { __app: true, name: 'site', parts: [{ name: 'web' }, { name: 'db' }] },
      {
        state: 'Running',
        canManage: true,
        items: [],
      }
    );
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('#aps-appset-auto'));
    await vi.waitFor(() => expect(sw.disabled).toBe(false));
    expect(sw.checked).toBe(false);
    expect(w.querySelector('#aps-appset-auto-note')?.textContent).toBe('Follows the household: Tell me only.');
    sw.checked = true;
    sw.dispatchEvent(new Event('change'));
    expect(api.post).toHaveBeenCalledWith('/api/docker/updates/policies', { policies: { web: 'auto', db: 'auto' } });
    await vi.waitFor(() => expect(sw.disabled).toBe(false));
    sw.checked = false;
    sw.dispatchEvent(new Event('change'));
    expect(api.post).toHaveBeenLastCalledWith('/api/docker/updates/policies', {
      policies: { web: 'follow', db: 'follow' },
    });
    expect(appset.updatesItself([{ name: 'a' }], { a: 'auto' })).toBe(true);
    expect(appset.updateNote(false, [{ name: 'a' }], { a: 'off' }, 'auto')).toContain('its own choice');
  });

  it('carries what the row menu used to: its items act, a read-only account gets no switch', () => {
    const w = page();
    const act = vi.fn();
    appset.openAppSettings(
      w,
      { name: 'solo' },
      { state: 'Running', canManage: false, items: [{ icon: '📌', label: 'Pin to the top', onClick: act }] }
    );
    expect(w.querySelector('#aps-appset-auto')).toBeNull();
    /** @type {HTMLElement} */ (w.querySelector('[data-appset-item="0"]')).click();
    expect(act).toHaveBeenCalled();
    expect(appset.appSettingsOpen()).toBe(true);
    expect(appset.closeAppSettings()).toBe(true);
    expect(appset.closeAppSettings()).toBe(false);
  });

  it('lists Git and start order, pin, folder, notes, and the configuration for experts (who can open it is a row)', () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'], preferences: {} };
    localStorage.setItem('kiboto_apps_details', '1');
    window.openAppAccess = vi.fn();
    const labels = cm.cwAppItems(box('solo')).map((i) => i.label);
    expect(labels).not.toContain('Who can open it');
    expect(labels).toContain('Edit configuration');
    expect(labels).toContain('Details and log');
    localStorage.removeItem('kiboto_apps_details');
    expect(cm.cwAppItems(box('solo')).map((i) => i.label)).not.toContain('Edit configuration');
    delete window.openAppAccess;
  });
});

describe('asking for an app', () => {
  it('an adult who may not install gets "Ask for an app", picks one, adds a note and asks', async () => {
    gets['/api/apps/requests/mine'] = {
      can_ask: true,
      requests: [{ id: 'r1', app_id: 'plex', app_name: 'Plex', status: 'declined', decided_by: 'sam' }],
    };
    gets['/api/apps/requests/catalog'] = {
      apps: [
        { id: 'jellyfin', name: 'Jellyfin', description: 'Films' },
        { id: 'plex', name: 'Plex', description: 'Media' },
      ],
    };
    /** @type {any} */ (api.post).mockResolvedValue({ request: { app_name: 'Jellyfin' } });
    document.body.innerHTML = '<div id="b"></div>';
    const body = /** @type {HTMLElement} */ (document.getElementById('b'));
    expect(await ask.renderAskSection(body)).toBe(true);
    expect(body.textContent).toContain('Plex: Declined by sam');
    /** @type {HTMLElement} */ (body.querySelector('[data-ma-ask-open]')).click();
    await vi.waitFor(() => expect(body.querySelector('[data-ma-ask="jellyfin"]')).not.toBeNull());
    const q = /** @type {HTMLInputElement} */ (body.querySelector('[data-ma-ask-q]'));
    q.value = 'jelly';
    q.dispatchEvent(new Event('input'));
    expect(body.querySelectorAll('.ma-ask-app')).toHaveLength(1);
    /** @type {HTMLInputElement} */ (body.querySelector('[data-ma-ask-note]')).value = 'for the films';
    /** @type {HTMLElement} */ (body.querySelector('[data-ma-ask="jellyfin"]')).click();
    expect(api.post).toHaveBeenCalledWith('/api/apps/requests', { app_id: 'jellyfin', note: 'for the films' });
    await vi.waitFor(() => expect(body.querySelector('[data-ma-ask="jellyfin"]')).toBeNull());
    expect(body.textContent).toContain('Asked');
  });

  it('a kid or a guest gets no button: the server refuses them', async () => {
    gets['/api/apps/requests/mine'] = Object.assign(new Error('Forbidden'), { status: 403 });
    document.body.innerHTML = '<div id="b"></div>';
    const body = /** @type {HTMLElement} */ (document.getElementById('b'));
    expect(await ask.renderAskSection(body)).toBe(false);
    expect(body.querySelector('[data-ma-ask-open]')).toBeNull();
    // and someone who installs apps themselves is not asked to ask
    gets['/api/apps/requests/mine'] = { can_ask: false, requests: [] };
    expect(await ask.renderAskSection(body)).toBe(false);
    expect(body.textContent).toBe('');
  });

  it('a request asked twice says so; a waiting one shows "Asked" instead of the button', async () => {
    expect(
      String(ask.pickListHtml([{ id: 'a', name: 'A', description: '' }], '', [{ app_id: 'a', status: 'open' }]))
    ).not.toContain('data-ma-ask=');
    expect(ask.askState({ status: 'open', app_name: 'A' })).toBe('A: asked, waiting for an answer');
    expect(ask.askState({ status: 'approved', app_name: 'A', decided_by: 'sam' })).toBe('A: approved by sam');
    // the section's rows: the name, then the answer in words beside its dot
    const row = (r) => {
      const el = document.createElement('ul');
      el.innerHTML = String(ask.askRowHtml(r));
      return /** @type {HTMLElement} */ (el.firstElementChild);
    };
    const open = row({ status: 'open', app_name: 'Mealie' });
    expect(open.dataset.askStatus).toBe('open');
    expect(open.querySelector('.ma-ask-name')?.textContent).toBe('Mealie');
    expect(open.querySelector('.ma-ask-said')?.textContent).toBe('Asked, waiting for an answer');
    expect(row({ status: 'approved', app_name: 'A', decided_by: 'Sam' }).textContent).toContain('Approved by Sam');
    expect(row({ status: 'declined', app_name: 'A', decided_by: 'Sam' }).textContent).toContain('Declined by Sam');
    expect(String(ask.askSectionHtml([{ status: 'open', app_name: 'Mealie' }]))).toContain('ma-ask-row');
  });

  it('an administrator sees the requests at the top of Installed: Approve installs, Decline tells', async () => {
    const list = [
      { id: 'abcdef0123456789', app_id: 'jellyfin', app_name: 'Jellyfin', who: 'jo', at: 1, note: 'films' },
    ];
    document.body.innerHTML = '<div id="asks" hidden></div>';
    const strip = $('#asks');
    asks.showAsks(strip, list);
    expect(strip.hidden).toBe(false);
    expect(strip.textContent).toContain('jo asks for Jellyfin');
    expect(strip.textContent).toContain('films');
    const install = vi.fn();
    const done = vi.fn();
    expect(asks.onAskClick(/** @type {Element} */ (strip.querySelector('[data-ask-approve]')), { install, done })).toBe(
      true
    );
    expect(api.post).toHaveBeenCalledWith('/api/apps/requests/abcdef0123456789/approve', {});
    await vi.waitFor(() => expect(install).toHaveBeenCalledWith('jellyfin'));
    expect(done).toHaveBeenCalled();
    asks.onAskClick(/** @type {Element} */ (strip.querySelector('[data-ask-decline]')), { install, done });
    expect(api.post).toHaveBeenLastCalledWith('/api/apps/requests/abcdef0123456789/decline', {});
    await vi.waitFor(() => expect(done).toHaveBeenCalledTimes(2));
    expect(install).toHaveBeenCalledTimes(1);
    expect(asks.onAskClick(strip, { install, done })).toBe(false);
    asks.showAsks(strip, []);
    expect(strip.hidden).toBe(true);
  });

  it('App Center reads the requests for someone who installs apps, and the app page shows its own', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'], preferences: {} };
    gets['/api/apps/requests'] = {
      requests: [{ id: 'abcdef0123456789', app_id: 'jellyfin', app_name: 'Jellyfin', who: 'jo', at: 1 }],
    };
    cm.initContainersManager();
    cm.openContainersManager();
    await vi.waitFor(() => expect($('#aps-asks').hidden).toBe(false));
    expect($('#aps-asks').textContent).toContain('jo asks for Jellyfin');
    const { appPageHtml } = await import('../components/apps-page.js');
    const pageHtml = String(
      appPageHtml(
        { id: 'jellyfin', name: 'Jellyfin' },
        {
          canManage: true,
          asks: [{ id: 'abcdef0123456789', app_id: 'jellyfin', app_name: 'Jellyfin', who: 'jo', at: 1 }],
        }
      )
    );
    expect(pageHtml).toContain('data-ask-approve="abcdef0123456789"');
    expect(
      String(appPageHtml({ id: 'jellyfin', name: 'Jellyfin' }, { canManage: false, asks: [{ id: 'x' }] }))
    ).not.toContain('data-ask-approve');
  });

  it('a read-only account gets no requests strip', () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['containers:read'] };
    cm.initContainersManager();
    cm.openContainersManager();
    expect(api.get).not.toHaveBeenCalledWith('/api/apps/requests');
    expect(css).toMatch(/cw-readonly :is\([^)]*#aps-asks/);
  });
});
