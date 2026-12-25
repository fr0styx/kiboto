/**
 * appcv-b: App Center part 2, the Installed board's side panel and the AppsSettings board's real
 * settings. The panel's switches change Docker's restart policy (Start with this Kiboto, Restart if it
 * stops) and put the app on the desktop; its rows say who can open it, where its data is and its last
 * backup, each with one button; Advanced opens its log, terminal and Compose file and removes it
 * after asking. Settings saves each switch and select of the board to the server.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({
  ...(await orig()),
  showToast: vi.fn(),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
}));
vi.mock('../components/desktop-shortcuts.js', () => ({
  isShortcutActive: vi.fn(() => false),
  addDesktopShortcut: vi.fn(() => true),
  removeDesktopShortcut: vi.fn(),
}));
vi.mock('../components/start-order.js', () => ({ openStartOrder: vi.fn() }));
vi.mock('../components/notif-center/center.js', () => ({
  myChoices: vi.fn(() => ({ apps: { files: { bell: true, phone: false, email: false } } })),
  saveChoices: vi.fn(async () => ({})),
}));

const { api } = await import('../api.js');
const toast = await import('../toast.js');
const desk = await import('../components/desktop-shortcuts.js');
const order = await import('../components/start-order.js');
const center = await import('../components/notif-center/center.js');
const panel = await import('../components/apps-panel.js');
const appset = await import('../components/apps-app-settings.js');
const aset = await import('../components/apps-settings.js');
const page = await import('../components/apps-page.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');

const box = (name, state = 'running', extra = {}) => ({
  id: `id-${name}`,
  name,
  image: `x/${name}`,
  state,
  status: state === 'running' ? 'Up 3 days' : 'Exited (137) 2 hours ago',
  managed_by: 'standalone',
  kiboto_app: true,
  ...extra,
});
let gets = {};
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

beforeEach(() => {
  gets = {};
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    for (const [k, v] of Object.entries(gets)) if (u === k || u.startsWith(`${k}?`)) return v;
    return [];
  });
  vi.spyOn(api, 'post').mockResolvedValue({});
  vi.spyOn(api, 'put').mockResolvedValue({});
  /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', scopes: ['*'], preferences: {} };
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  delete (/** @type {any} */ (window).openFileManager);
  delete (/** @type {any} */ (window).openManagementSection);
});

const panelPage = () => {
  document.body.innerHTML = '<div id="w"><div id="aps-installed"><div id="aps-appset" hidden></div></div></div>';
  return /** @type {HTMLElement} */ (document.getElementById('w'));
};

const ctxOf = (extra = {}) => ({
  key: 'jellyfin',
  isApp: false,
  canManage: true,
  experts: false,
  host: 'nas.local',
  openAccess: vi.fn(),
  openFiles: vi.fn(),
  openRestore: vi.fn(),
  openInspector: vi.fn(),
  openStack: vi.fn(),
  remove: vi.fn(),
  refresh: vi.fn(),
  ...extra,
});

/** Opens the panel of one app with the parts panelParts gives it. */
const open = (row, ctx) => {
  const w = panelPage();
  appset.openAppSettings(w, row, {
    ...panel.panelParts(row, ctx),
    state: 'Running',
    canManage: ctx.canManage,
    items: [],
  });
  return w;
};

describe('the side panel: Start with this Kiboto and Restart if it stops', () => {
  it('reads Docker’s restart policy as the two switches, and asks for the policy the two mean', () => {
    const pol = (p) => panel.restartChoice([{ condition: { kind: 'running', restart_policy: p } }]);
    expect(pol('unless-stopped')).toEqual({ start: true, restart: true });
    expect(pol('always')).toEqual({ start: true, restart: true });
    expect(pol('on-failure')).toEqual({ start: false, restart: true });
    expect(pol('no')).toEqual({ start: false, restart: false });
    expect(panel.restartChoice([{}])).toEqual({ start: false, restart: false });
    expect(panel.policyFor(true, false)).toBe('unless-stopped');
    expect(panel.policyFor(false, true)).toBe('on-failure');
    expect(panel.policyFor(false, false)).toBe('no');
  });

  it('turning Start with this Kiboto off keeps restarting after a crash; Restart comes with Start', async () => {
    const ctx = ctxOf();
    const w = open(
      box('jellyfin', 'running', { condition: { kind: 'running', restart_policy: 'unless-stopped' } }),
      ctx
    );
    const sws = /** @type {HTMLInputElement[]} */ ([...w.querySelectorAll('[data-appset-sw]')]);
    expect(sws.map((s) => s.closest('.aps-set-line')?.querySelector('.aps-set-name')?.textContent)).toEqual([
      'Start with this Kiboto',
      'Restart if it stops',
      'Show on desktop',
    ]);
    expect([sws[0].checked, sws[1].checked, sws[1].disabled]).toEqual([true, true, true]);
    expect(sws[1].title).toBe('Comes with Start with this Kiboto.');
    // "Update automatically" sits between them, as on the board
    expect(w.querySelector('#aps-appset-auto')?.compareDocumentPosition(sws[2])).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    sws[0].checked = false;
    sws[0].dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(ctx.refresh).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/docker/containers/id-jellyfin/resources', {
      restart_policy: 'on-failure',
    });
  });

  it('Restart if it stops alone: on-failure, and off is "no"; a refused change says why', async () => {
    const ctx = ctxOf();
    const w = open(box('jellyfin', 'running', { condition: { kind: 'running', restart_policy: 'on-failure' } }), ctx);
    const restart = /** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="1"]'));
    expect([restart.checked, restart.disabled]).toEqual([true, false]);
    restart.checked = false;
    restart.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(ctx.refresh).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/docker/containers/id-jellyfin/resources', { restart_policy: 'no' });
    api.post.mockRejectedValueOnce(new Error('Docker said no'));
    restart.checked = true;
    restart.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(toast.showToast).toHaveBeenCalledWith('Docker said no', 'error'));
  });

  it('an app from a Compose file or Unraid’s page: the switches say where it is set, and every part is changed', () => {
    const compose = box('db', 'running', {
      managed_by: 'compose',
      condition: { kind: 'running', restart_policy: 'always' },
    });
    let w = open(compose, ctxOf());
    const start = /** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="0"]'));
    expect([start.checked, start.disabled, start.title]).toEqual([true, true, 'Its Compose file sets this.']);
    w = open(box('plex', 'running', { managed_by: 'unraid' }), ctxOf());
    expect(/** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="0"]')).title).toBe(
      'Unraid’s Docker page sets this.'
    );
  });

  it('someone who may not change apps gets no restart switches', () => {
    const w = open(box('jellyfin'), ctxOf({ canManage: false }));
    expect(w.querySelectorAll('[data-appset-sw]')).toHaveLength(1); // Show on desktop only
    expect(w.querySelector('.aps-appset-advs')).toBeNull();
  });
});

describe('the side panel: Show on desktop', () => {
  it('puts a shortcut to the app’s web page on the desktop, and takes it off again', async () => {
    const w = open(box('jellyfin', 'running', { webui_url: 'http://[HOST]:8096/' }), ctxOf());
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="2"]'));
    await vi.waitFor(() => expect(sw.disabled).toBe(false));
    expect(sw.checked).toBe(false);
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(desk.addDesktopShortcut).toHaveBeenCalled());
    expect(desk.addDesktopShortcut.mock.calls[0][0]).toMatchObject({
      id: 'app-jellyfin-desktop-icon',
      type: 'url',
      url: 'http://nas.local:8096/',
    });
    sw.checked = false;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(desk.removeDesktopShortcut).toHaveBeenCalledWith('app-jellyfin-desktop-icon'));
    expect(panel.desktopId('Home Assistant')).toBe('app-home-assistant-desktop-icon');
  });

  it('an app without a web page: the switch stays off and says why', () => {
    const w = open(box('db'), ctxOf());
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="2"]'));
    expect([sw.disabled, sw.title]).toEqual([true, 'It has no web page to open.']);
  });

  it('a shortcut already there is put back when adding it again is refused', async () => {
    desk.addDesktopShortcut.mockReturnValueOnce(false);
    const w = open(box('jellyfin', 'running', { webui_url: 'https://x/' }), ctxOf());
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('[data-appset-sw="2"]'));
    await vi.waitFor(() => expect(sw.disabled).toBe(false));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(desk.isShortcutActive).toHaveBeenCalledTimes(2));
    expect(sw.checked).toBe(false);
  });
});

describe('the side panel: its rows and Advanced', () => {
  it('Who can open it, Its data and Backups, each with its value and one button', async () => {
    gets['/api/docker/app-center/access'] = {
      apps: { jellyfin: { mode: 'home', who: 'everyone', people: [], groups: [] } },
      default: { mode: 'home', who: 'admins' },
    };
    gets['/api/backup/apps'] = [{ created_at: '2026-12-10T03:10:00Z' }, { created_at: 1765000000 }];
    const ctx = ctxOf();
    const w = open(box('jellyfin', 'running', { appdata_path: '/mnt/user/appdata/jellyfin' }), ctx);
    const rows = [...w.querySelectorAll('.aps-appset-row')];
    expect(rows.map((r) => r.querySelector('dt')?.textContent)).toEqual(['Who can open it', 'Its data', 'Backups']);
    expect(rows.map((r) => r.querySelector('button')?.textContent)).toEqual(['Change', 'Open', 'Restore']);
    await vi.waitFor(() => expect(rows[0].querySelector('.aps-appset-val')?.textContent).toBe('Everyone · At home'));
    expect(rows[1].querySelector('.aps-appset-val')?.textContent).toBe('jellyfin');
    expect(rows[1].querySelector('.aps-appset-val')?.getAttribute('title')).toBe('/mnt/user/appdata/jellyfin');
    await vi.waitFor(() => expect(rows[2].querySelector('.aps-appset-val')?.textContent).toContain('2026'));
    expect(api.get).toHaveBeenCalledWith('/api/backup/apps?app_name=jellyfin');
    for (const r of rows) /** @type {HTMLElement} */ (r.querySelector('button')).click();
    expect(ctx.openAccess).toHaveBeenCalled();
    expect(ctx.openFiles).toHaveBeenCalledWith('/mnt/user/appdata/jellyfin');
    expect(ctx.openRestore).toHaveBeenCalledWith('jellyfin');
  });

  it('no backups yet says so; without the access dialog there is no Who can open it row', async () => {
    gets['/api/backup/apps'] = [];
    const w = open(box('jellyfin'), ctxOf({ openAccess: null }));
    const rows = [...w.querySelectorAll('.aps-appset-row')];
    expect(rows.map((r) => r.querySelector('dt')?.textContent)).toEqual(['Backups']);
    await vi.waitFor(() => expect(rows[0].querySelector('.aps-appset-val')?.textContent).toBe('No app backups yet'));
  });

  it('Logs and Terminal open the running part; Compose for experts; Remove… asks first for a whole app', () => {
    const ctx = ctxOf({ isApp: true, experts: true, key: 'site' });
    const app = {
      __app: true,
      name: 'site',
      stack: 'site',
      state: 'running',
      parts: [box('db', 'exited'), box('web', 'running')],
    };
    const w = open(app, ctx);
    const btns = [...w.querySelectorAll('[data-appset-adv]')];
    expect(btns.map((b) => b.textContent)).toEqual(['Logs', 'Terminal', 'Docker Compose', 'Remove…']);
    expect(btns[3].classList.contains('is-danger')).toBe(true);
    btns.forEach((b) => /** @type {HTMLElement} */ (b).click());
    expect(ctx.openInspector).toHaveBeenCalledWith('id-web', 'web', 'logs');
    expect(ctx.openInspector).toHaveBeenCalledWith('id-web', 'web', 'terminal');
    expect(ctx.openStack).toHaveBeenCalledWith('site');
    expect(toast.showConfirmToast).toHaveBeenCalled();
    expect(String(toast.showConfirmToast.mock.calls[0][0])).toBe('Remove site?');
    expect(ctx.remove).toHaveBeenCalled();
  });

  it('one container: no Compose without the experts’ details, and Remove… opens its own dialog', () => {
    const ctx = ctxOf();
    const w = open(box('jellyfin'), ctx);
    const btns = [...w.querySelectorAll('[data-appset-adv]')];
    expect(btns.map((b) => b.textContent)).toEqual(['Logs', 'Terminal', 'Remove…']);
    /** @type {HTMLElement} */ (btns[2]).click();
    expect(toast.showConfirmToast).not.toHaveBeenCalled();
    expect(ctx.remove).toHaveBeenCalled();
  });
});

describe('Installed: the panel from a row, and the banner', () => {
  let containers = [];
  beforeEach(() => {
    document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    DockManager.windows = {};
    window.location.hash = '';
    cm._resetCwAutoRefreshForTesting();
    store._resetStoreForTesting();
    containers = [];
    api.get.mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/docker/containers')) return containers;
      if (u.startsWith('/api/docker/status')) return { available: true, answering: true };
      if (u === '/api/docker/updates/policies') return { default: 'notify' };
      if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: [] };
      return [];
    });
  });
  afterEach(() => cm.stopCwAutoRefresh());

  const openInstalled = async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    await vi.waitFor(() =>
      expect(document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link').length).toBeGreaterThan(0)
    );
  };

  it('an app that ran out of memory says so in the banner', async () => {
    containers = [box('photoprism', 'exited', { condition: { kind: 'crashed', oom: true } })];
    await openInstalled();
    await vi.waitFor(() => expect($('#aps-inst-banner').hidden).toBe(false));
    expect($('#aps-inst-banner .aps-inst-banner-t')?.textContent).toContain('It ran out of memory.');
    containers = [box('photoprism', 'exited', { reason: 'oom', condition: { kind: 'crashed' } })];
    await cm.loadContainersData();
    expect($('#aps-inst-banner .aps-inst-banner-t')?.textContent).toContain('It ran out of memory.');
  });

  it('an app’s name opens the panel with its switches, rows and Advanced; a switch reloads the list', async () => {
    containers = [
      box('jellyfin', 'running', {
        webui_url: 'http://[HOST]:8096/',
        appdata_path: '/mnt/user/appdata/jellyfin',
        condition: { kind: 'running', restart_policy: 'unless-stopped' },
      }),
    ];
    await openInstalled();
    /** @type {HTMLElement} */ ($('#cw-docker-containers-tbody .btn-docker-name-link[data-name="jellyfin"]')).click();
    const box_ = $('#aps-appset');
    expect(box_.querySelectorAll('[data-appset-sw]')).toHaveLength(3);
    expect([...box_.querySelectorAll('.aps-appset-row dt')].map((d) => d.textContent)).toEqual(['Its data', 'Backups']);
    expect([...box_.querySelectorAll('[data-appset-adv]')].map((b) => b.textContent)).toEqual([
      'Logs',
      'Terminal',
      'Remove…',
    ]);
    const files = vi.fn();
    /** @type {any} */ (window).openFileManager = files;
    /** @type {HTMLElement} */ (box_.querySelector('[data-appset-row="0"]')).click();
    expect(files).toHaveBeenCalledWith('/mnt/user/appdata/jellyfin');
    const before = api.get.mock.calls.filter((c) => String(c[0]).startsWith('/api/docker/containers')).length;
    const start = /** @type {HTMLInputElement} */ (box_.querySelector('[data-appset-sw="0"]'));
    start.checked = false;
    start.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() =>
      expect(
        api.get.mock.calls.filter((c) => String(c[0]).startsWith('/api/docker/containers')).length
      ).toBeGreaterThan(before)
    );
    expect($('#aps-appset-title').textContent).toBe('jellyfin');
  });
});

describe('Settings as the AppsSettings board', () => {
  const settingsPage = () => {
    document.body.innerHTML = `<div id="w"><div id="aps-settings">${String(aset.settingsHtml())}</div></div>`;
    const w = /** @type {HTMLElement} */ (document.getElementById('w'));
    aset.bindAppsSettings(w, {
      onBack() {},
      onDetails() {},
      onView() {},
      restore() {},
      prune() {},
      stacks() {},
      reloadCatalog: vi.fn(),
    });
    return w;
  };
  const change = (el, value) => {
    const input = /** @type {HTMLInputElement} */ (el);
    if (input.type === 'checkbox') input.checked = value;
    else input.value = value;
    input.dispatchEvent(new Event('change', { bubbles: true }));
  };

  it('shows the household’s choices: the days kept, the cleanup, asking, and the five kinds of news', () => {
    const w = settingsPage();
    aset.showHousehold(w, {
      default_policy: 'notify',
      check_hour: null,
      way_back_days: 30,
      keep_days: 30,
      data_folder: '/srv/appdata',
      registries: [],
      tidy_on_remove: true,
      image_cleanup: 'weekly',
      others_may_ask: false,
      alerts: { crash: true, updates: true, password: true, guard: true, git: false },
    });
    const v = (sel) => /** @type {HTMLInputElement} */ (w.querySelector(sel));
    expect(v('#aps-set-keep').value).toBe('30');
    expect(v('#aps-set-tidy').checked).toBe(true);
    expect(v('#aps-set-cleanup').value).toBe('weekly');
    expect(v('#aps-set-may-ask').checked).toBe(false);
    expect(v('[data-aps-alert="git"]').checked).toBe(false);
    expect(v('[data-aps-alert="crash"]').checked).toBe(true);
    expect(w.textContent).toContain('Back up its data first');
    expect(w.textContent).toContain('Only while the Apps disk is already awake.');
  });

  it('each switch and select is saved at once; a refused one goes back', async () => {
    const w = settingsPage();
    change(w.querySelector('#aps-set-keep'), '30');
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/settings', { keep_days: 30 }));
    change(w.querySelector('#aps-set-cleanup'), 'daily');
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/settings', { image_cleanup: 'daily' })
    );
    change(w.querySelector('[data-aps-alert="git"]'), false);
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/docker/app-center/settings', { alerts: { git: false } })
    );
    api.put.mockRejectedValueOnce(new Error('no'));
    const ask = /** @type {HTMLInputElement} */ (w.querySelector('#aps-set-may-ask'));
    change(ask, false);
    await vi.waitFor(() => expect(ask.checked).toBe(true));
    api.put.mockRejectedValueOnce(new Error('no'));
    const git = /** @type {HTMLInputElement} */ (w.querySelector('[data-aps-alert="git"]'));
    change(git, true);
    await vi.waitFor(() => expect(git.checked).toBe(false));
  });

  it('"Tell me about my apps" is the person’s own Apps row in Notifications', async () => {
    /** @type {any} */ (globalThis).kibotoUser.preferences = {
      notif: { apps: { apps: { bell: false, phone: false } } },
    };
    const w = settingsPage();
    aset.showMine(w, { details: false, view: 'table' });
    const tell = /** @type {HTMLInputElement} */ (w.querySelector('#aps-set-tellme'));
    expect(tell.checked).toBe(false);
    change(tell, true);
    await vi.waitFor(() => expect(center.saveChoices).toHaveBeenCalled());
    expect(center.saveChoices.mock.calls[0][0]).toEqual({
      apps: { files: { bell: true, phone: false, email: false }, apps: { bell: true, phone: true, email: false } },
    });
    center.saveChoices.mockRejectedValueOnce(new Error('no'));
    change(tell, false);
    await vi.waitFor(() => expect(tell.checked).toBe(true));
    /** @type {any} */ (globalThis).kibotoUser.preferences = {};
    expect(aset.tellsMe(aset.myAppAlerts())).toBe(true); // nobody changed it: bell and phone
  });

  it('Kiboto’s own catalog is a switch with its count; the community apps say when they were fetched', async () => {
    const w = settingsPage();
    aset.showSources(w, [
      { id: 'builtin', enabled: true, item_count: 186 },
      { id: 'community_portainer', enabled: true, last_synced: 1765000000 },
    ]);
    expect($('#aps-set-catalog-line').hidden).toBe(false);
    expect($('#aps-set-catalog-n').textContent).toBe('Apps checked by Kiboto: 186');
    expect($('#aps-set-src-when').hidden).toBe(false);
    expect($('#aps-set-src-when').textContent).toMatch(/^Updated /);
    change(w.querySelector('#aps-set-catalog'), false);
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith('/api/docker/catalog/sources/builtin/toggle', { enabled: false })
    );
    api.post.mockRejectedValueOnce(new Error('no'));
    change(w.querySelector('#aps-set-catalog'), true);
    await vi.waitFor(() =>
      expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-set-catalog')).checked).toBe(false)
    );
    aset.showSources(w, [{ id: 'builtin', enabled: false, item_count: 186 }]);
    expect($('#aps-set-src-when').hidden).toBe(true);
  });

  it('Outside may reach app ports is the firewall’s Apps tick, where Kiboto runs the firewall', async () => {
    const w = settingsPage();
    aset.showOutside(w, { possible: false });
    expect($('#aps-set-outside-line').hidden).toBe(true);
    aset.showOutside(w, { possible: true, enabled: false, outside: { apps: false } });
    const sw = /** @type {HTMLInputElement} */ (w.querySelector('#aps-set-outside'));
    expect([sw.disabled, sw.title]).toEqual([true, 'Turn on the firewall in Settings › Security first.']);
    aset.showOutside(w, { possible: true, enabled: true, outside: { apps: false, web: true } });
    expect([sw.disabled, sw.checked]).toEqual([false, false]);
    change(sw, true);
    await vi.waitFor(() =>
      expect(api.put).toHaveBeenCalledWith('/api/security/firewall', { enabled: true, outside: { apps: true } })
    );
    api.put.mockRejectedValueOnce(new Error('no'));
    change(sw, false);
    await vi.waitFor(() => expect(sw.checked).toBe(true));
  });

  it('reads the catalog sources and, for an administrator, the firewall; Start order opens its editor', async () => {
    gets['/api/docker/app-center/settings'] = { default_policy: 'notify', keep_days: 1, registries: [] };
    gets['/api/docker/catalog/sources'] = [{ id: 'builtin', enabled: true, item_count: 3 }];
    gets['/api/security/firewall'] = { possible: true, enabled: true, outside: { apps: true } };
    const w = settingsPage();
    await aset.renderAppsSettings(w, {
      details: false,
      view: 'table',
      manage: true,
      admin: true,
      names: [],
      reloadCatalog() {},
    });
    expect(/** @type {HTMLSelectElement} */ (w.querySelector('#aps-set-keep')).value).toBe('1');
    expect(/** @type {HTMLInputElement} */ (w.querySelector('#aps-set-outside')).checked).toBe(true);
    expect($('#aps-set-catalog-n').textContent).toBe('Apps checked by Kiboto: 3');
    /** @type {HTMLElement} */ (w.querySelector('[data-aps-order]')).click();
    await vi.waitFor(() => expect(order.openStartOrder).toHaveBeenCalled());
  });
});

describe('an app’s page: Before you install', () => {
  it('says where it keeps its data when Kiboto knows the place', () => {
    const app = { id: 'x', name: 'X', category: 'media', image: 'x/x', volumes: { config: '/config' } };
    const el = document.createElement('div');
    el.innerHTML = String(page.appPageHtml(app, { dataPlace: { name: 'appdata', where: 'In /mnt/user' } }));
    expect(el.textContent).toContain('Keeps its data on appdata');
    expect(el.textContent).toContain('In /mnt/user');
    el.innerHTML = String(page.appPageHtml(app, {}));
    expect(el.textContent).toContain('Keeps its data in a folder of its own');
    // an app with a shared folder of the person's choosing: both lines
    const media = { ...app, share_folders: { '/media': 'Media library' } };
    el.innerHTML = String(page.appPageHtml(media, { dataPlace: { name: 'appdata', where: 'In /mnt/user' } }));
    expect(el.textContent).toContain('Keeps its Media library in a shared folder you choose');
    expect(el.textContent).toContain('Keeps its data on appdata');
    el.innerHTML = String(page.appPageHtml(media, {}));
    expect(el.textContent).not.toContain('Keeps its data in a folder of its own');
  });
});
