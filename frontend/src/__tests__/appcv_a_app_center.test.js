/**
 * appcv-a: App Center as its approved boards. The sidebar (places with counts, categories with
 * icons, "Add your own app", Settings), Updates as its own place, Discover's first page (Featured,
 * Start here, rows and list rows, soft pills, the count in the search), the phone's own bar, and
 * the categories drawn when the catalog arrives in the background (they stayed empty).
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api } = await import('../api.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');
const home = await import('../components/apps-home.js');
const upd = await import('../components/apps-updates.js');
const page = await import('../components/apps-page.js');
const sets = await import('../components/apps-settings.js');
const fs = await import('node:fs');
const path = await import('node:path');
const { cardActionHtml, fillPills } = await import('../components/catalog-view.js');
const { openRoute } = await import('../router.js');

const APPS = [
  {
    id: 'jellyfin',
    name: 'Jellyfin',
    category: 'media',
    description: 'Films',
    image: 'jellyfin/jellyfin',
    default_port: 8096,
  },
  { id: 'plex', name: 'Plex', category: 'media', description: 'Media server', image: 'plexinc/pms-docker' },
  { id: 'homeassistant', name: 'Home Assistant', category: 'automation', description: 'House', image: 'ha/ha' },
  { id: 'nextcloud', name: 'Nextcloud', category: 'cloud', description: 'Files', image: 'nextcloud' },
  { id: 'pihole', name: 'Pi-hole', category: 'network', description: 'Blocks ads', image: 'pihole/pihole' },
];
let containers = [];
let updates = {};
let layout = null;
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const win = () => /** @type {HTMLElement} */ (document.getElementById('containers-manager-window'));

beforeEach(() => {
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  document.body.className = '';
  window._containersManagerInitialized = false;
  window.DockManager = DockManager;
  DockManager.windows = {};
  window.location.hash = '';
  containers = [];
  updates = {};
  layout = null;
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: APPS };
    if (u.startsWith('/api/docker/containers')) return containers;
    if (u.startsWith('/api/docker/updates/status')) return updates;
    if (u.startsWith('/api/docker/status')) return { available: true, answering: true };
    if (u === '/api/docker/apps/layout') {
      if (!layout) throw new Error('no layout');
      return layout;
    }
    if (u === '/api/docker/updates/policies') return { default: 'notify' };
    return [];
  });
});

afterEach(() => {
  cm.stopCwAutoRefresh();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('the categories', () => {
  it('are drawn when the catalog came in the background and Discover is opened after (the empty column)', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    await vi.advanceTimersByTimeAsync(2500); // the catalog read in the background, for the logos
    expect($('#aps-cats').children).toHaveLength(0);
    $('.aps-side [data-aps-tab="discover"]').click();
    const cats = [...document.querySelectorAll('#aps-cats .aps-cat')].map(
      (b) => /** @type {HTMLElement} */ (b).dataset.cat
    );
    expect(cats).toEqual(['media', 'cloud', 'automation', 'network']);
    expect($('#aps-cats .aps-cat[data-cat="media"] .aps-cat-count').textContent).toBe('2');
    expect($('#aps-cats .aps-cat[data-cat="media"] svg')).not.toBeNull(); // each with its icon
    expect($('#aps-cats .aps-cat[data-cat="media"] .aps-cat-label').textContent).toBe('Media'); // short in the sidebar
    expect(/** @type {HTMLInputElement} */ ($('#aps-search')).placeholder).toBe(
      'Search 5 apps, like “photos” or “recipes”'
    );
  });

  it('a category in the sidebar opens Discover on it from another place', async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'catalog' });
    await vi.waitFor(() => expect(document.querySelectorAll('#aps-cats .aps-cat').length).toBe(4));
    $('.aps-side [data-aps-tab="installed"]').click();
    expect(win().dataset.apsTab).toBe('installed');
    $('#aps-cats .aps-cat[data-cat="network"]').click();
    expect(store.currentTab()).toBe('discover');
    expect($('#aps-results .aps-results-title').textContent).toContain('Network');
    // Discover once more: its first page again
    $('.aps-side [data-aps-tab="discover"]').click();
    expect($('#aps-results .aps-ft')).not.toBeNull();
    expect($('#aps-cats .aps-cat[aria-pressed="true"]')).toBeNull();
  });
});

describe('the sidebar', () => {
  it('counts what is installed and what has an update, and says so to a screen reader', async () => {
    containers = [
      { id: 'a1', name: 'jellyfin', image: 'jellyfin/jellyfin', state: 'running', kiboto_app: true },
      { id: 'a2', name: 'plex', image: 'plexinc/pms-docker', state: 'exited', kiboto_app: true },
    ];
    updates = { checked_at: 1765000000, containers: { jellyfin: { has_update: true } } };
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    await vi.waitFor(() => expect($('#aps-n-installed').textContent).toBe('2'));
    await vi.waitFor(() => expect($('#aps-n-updates').hidden).toBe(false));
    expect($('#aps-n-updates').textContent).toBe('1');
    expect($('[data-aps-n-updates]').textContent).toBe('1'); // the phone's bar too
    const place = $('.aps-side [data-aps-tab="updates"]');
    expect(place.getAttribute('aria-label')).toBe('Updates: 1');
    place.click();
    expect(window.location.hash).toBe('#/apps/updates');
    expect([...document.querySelectorAll('#aps-upd-list .aps-upd-name')].map((e) => e.textContent)).toEqual([
      'jellyfin',
    ]);
    expect($('[data-upd-all]').hidden).toBe(true);
    expect($('[data-upd-one]').hidden).toBe(false);
  });

  it('"Add your own app" is at its foot, for those who install', () => {
    cm.initContainersManager();
    cm.openContainersManager();
    const own = $('.aps-side-foot #btn-cw-own-app');
    expect(own.hasAttribute('data-aps-manage')).toBe(true);
    expect(own.textContent).toContain('Add your own app');
    expect($('.aps-side-foot [data-aps-tab="settings"]')).not.toBeNull();
  });

  it('#/apps/updates opens Updates', () => {
    cm.initContainersManager();
    expect(openRoute('#/apps/updates')).toBe(true);
    expect(store.currentTab()).toBe('updates');
    expect($('#aps-updates').hidden).toBe(false);
  });
});

describe('Updates', () => {
  it('says how many and when Kiboto last looked; buttons only for those who install', () => {
    const panel = document.createElement('div');
    panel.innerHTML = upd.updatesHtml();
    const rows = [{ id: 'c1', name: 'nextcloud', image: 'nextcloud' }];
    upd.renderUpdates(panel, rows, { canManage: false, checkedAt: 0, info: () => ({ database_upgrade: true }) });
    expect(panel.querySelector('#aps-upd-said')?.textContent).toBe(
      '1 app has a new version. Kiboto has not looked yet.'
    );
    expect(panel.querySelector('[data-upd-one]')).toBeNull();
    expect(panel.querySelector('[data-upd-all]')?.hasAttribute('hidden')).toBe(true);
    expect(panel.querySelector('.aps-upd-line')?.textContent).toContain('database');
    upd.renderUpdates(panel, [], { canManage: true, checkedAt: 1765000000, info: () => null });
    expect(panel.querySelector('#aps-upd-said')?.textContent).toMatch(/^Every app is up to date\. Last looked /);
    expect(panel.querySelector('.aps-upd-empty')?.textContent).toBe('Nothing to update right now.');
    expect(upd.updateLine(null)).toBe('A new version is ready. Kiboto backs up its data first.');
  });
});

describe("Discover's first page", () => {
  it('Featured, Start here, then a row per category; some as short rows', async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'catalog' });
    await vi.waitFor(() => expect($('#aps-results .aps-ft')).not.toBeNull());
    const ft = $('#aps-results .aps-ft');
    expect(ft.querySelector('.aps-ft-label')?.textContent).toBe('Featured this week');
    expect(ft.querySelectorAll('.aps-ft-dot')).toHaveLength(3); // the picks the catalog has: no Immich here
    const start = $('#aps-results .aps-start');
    expect([...start.querySelectorAll('.aps-card-link')].map((a) => a.textContent)).toEqual([
      'Jellyfin',
      'Home Assistant',
      'Nextcloud',
    ]);
    expect(start.querySelector('.aps-row-line')?.textContent).toBe('Kiboto’s picks for a first app');
    expect($('#aps-results .aps-row[aria-labelledby="aps-row-network"] .aps-lines .aps-line')).not.toBeNull();
    expect($('#aps-results .aps-row[aria-labelledby="aps-row-media"] .aps-grid .aps-card')).not.toBeNull();
    // another dot shows another pick, and keeps the focus on it
    const dot = /** @type {HTMLElement} */ (ft.querySelector('.aps-ft-dot[aria-pressed="false"]'));
    const i = dot.dataset.ft;
    dot.click();
    expect($(`.aps-ft-dot[data-ft="${i}"]`).getAttribute('aria-pressed')).toBe('true');
    expect(document.activeElement).toBe($(`.aps-ft-dot[data-ft="${i}"]`));
    // "See all" of Start here: every app
    $('.aps-start .aps-see-all').click();
    expect($('#aps-results .aps-results-title').textContent).toContain('All apps');
    expect(document.querySelectorAll('#aps-results .aps-card')).toHaveLength(5);
    // the chips (a phone): "For you" is the first page
    $('#aps-chips .aps-chip[data-cat="all"]').click();
    expect($('#aps-results .aps-ft')).not.toBeNull();
    // Learn more opens the app's page
    $('#aps-results .aps-ft-more').click();
    expect(window.location.hash).toMatch(/^#\/apps\/app\//);
  });

  it('the week chooses Featured, unless a dot was chosen; only picks the catalog has', () => {
    expect(home.featuredIndex(0)).toBe(-1);
    expect(home.featuredIndex(4, 2)).toBe(2);
    expect(home.featuredIndex(4, 9, new Date(Date.UTC(2026, 0, 5)))).toBe(
      home.weekOf(new Date(Date.UTC(2026, 0, 5))) % 4
    );
    expect(home.weekOf(new Date(Date.UTC(2026, 0, 12))) - home.weekOf(new Date(Date.UTC(2026, 0, 5)))).toBe(1);
    expect(home.picksOf(home.FEATURED, APPS).map((p) => p.app.id)).toEqual(['jellyfin', 'homeassistant', 'nextcloud']);
    expect(home.featuredHtml([], 0, () => ({}))).toBe('');
    expect(home.tagline('nope')).toBe('Everything else');
    expect(home.shortLabel('photos')).toBe('Photos');
  });

  it('the buttons are soft pills; an install under way fills its pill', () => {
    const box = document.createElement('div');
    box.innerHTML = String(cardActionHtml(APPS[0], { action: 'installing', pct: 64 }));
    fillPills(box);
    const pill = /** @type {HTMLElement} */ (box.querySelector('.aps-pill.aps-act-installing'));
    expect(pill.style.getPropertyValue('--aps-pct')).toBe('64%');
    box.innerHTML = String(cardActionHtml(APPS[0], { action: 'install', big: true }));
    expect(box.querySelector('.aps-pill.aps-act-install.is-big.btn-deploy-app')).not.toBeNull();
    box.innerHTML = String(cardActionHtml(APPS[0], { action: 'update' }));
    expect(box.querySelector('.aps-pill.aps-act-update')?.textContent).toBe('Update');
  });
});

describe('the phone', () => {
  it('App Center renders its local section bar while keeping the global phone tabs persistent', async () => {
    const { enablePhoneShell } = await import('../components/phone-shell.js');
    cm.initContainersManager();
    cm.openContainersManager({ view: 'catalog' });
    expect(win().dataset.ownTabs).toBeUndefined();
    expect($('#aps-phonebar').querySelectorAll('.aps-nav')).toHaveLength(4);
    enablePhoneShell(true);
    try {
      await vi.waitFor(() => expect(document.body.classList.contains('phone-page-open')).toBe(true));
      expect(document.body.classList.contains('phone-own-tabs')).toBe(false);
      expect(store.searchWords(186)).toBe('Search 186 apps');
      win().style.display = 'none';
      await vi.waitFor(() => expect(document.body.classList.contains('phone-page-open')).toBe(false));
    } finally {
      enablePhoneShell(false);
    }
    expect(store.searchWords(0, false)).toBe('Search apps, like “photos” or “recipes”');
  });
});

describe("an app's page as its board", () => {
  const JF = {
    id: 'jellyfin',
    name: 'Jellyfin',
    category: 'media',
    description: 'Free media server',
    image: 'lscr.io/linuxserver/jellyfin:10.10.3',
    default_port: 8096,
    volumes: { config: '/config', media: '/media' },
    share_folders: { media: 'films' },
    media_library: '/media',
    trust: { source: 'curated', catalog_version: '10.10.3' },
  };
  const draw = (app, state) => {
    const div = document.createElement('div');
    div.innerHTML = String(page.appPageHtml(app, { canManage: true, ...state }));
    return div;
  };

  it('a strip of facts from the catalog and this machine: safety, version, web page, works here, category', () => {
    const div = draw(JF, { catCount: 25, blurb: 'Watch your films' });
    const cells = [...div.querySelectorAll('.aps-strip-cell')].map((c) => [
      c.querySelector('dt')?.textContent,
      c.querySelector('.aps-strip-v')?.textContent,
      c.querySelector('.aps-strip-sub')?.textContent,
    ]);
    expect(cells).toEqual([
      ['Safety', 'Low risk', 'Only the folders you choose'],
      ['Version', '10.10.3', 'What Kiboto installs'],
      ['Web page', 'Port 8096', 'Free on this Kiboto'],
      ['Works on this Kiboto', 'Yes', undefined],
      ['Category', 'Media & streaming', '25 apps in it'],
    ]);
    expect(div.querySelector('.aps-hero-line')?.textContent).toBe('Watch your films');
    expect(div.querySelector('.aps-hero-ver')?.textContent).toBe('Version 10.10.3');
    expect(div.querySelector('.aps-hero-main .aps-pill.is-big.btn-deploy-app')).not.toBeNull();
    expect(div.querySelector('.aps-reach-card .aps-reach-sum strong')?.textContent).toBe('Low risk');
    expect(div.querySelector('details.aps-experts summary')?.textContent).toContain('Technical details');
    expect([...div.querySelectorAll('.aps-before-t')].map((e) => e.textContent)).toEqual([
      'Keeps its films in a shared folder you choose',
      'Opens on port 8096 at home',
    ]);
    expect([...div.querySelectorAll('.aps-link-pill')].map((a) => a.textContent)).toEqual(['Image guide']);
    expect(div.querySelector('.aps-from')?.textContent).toBe('From Kiboto’s own catalog');
  });

  it('says when its port is taken here, and what a powerful or unchecked app is', () => {
    const div = draw(JF, { portUser: 'plex' });
    expect(div.querySelector('.aps-before-item[data-tone="care"] .aps-before-sub')?.textContent).toBe(
      'Used by plex: Kiboto offers another'
    );
    const tool = {
      id: 't',
      name: 'T',
      image: 'x/t',
      trust: { source: 'curated', privileges: [{ key: 'privileged' }] },
    };
    expect(page.safetyOf(tool)).toEqual(['Take care', 'Reaches more than its own folder', 'care']);
    expect(page.safetyOf({ ...tool, trust: { source: 'community' } })[0]).toBe('Not checked');
    expect(page.safetyOf({ id: 'o', volumes: { data: '/data' } })[1]).toBe('Its own folder only');
    expect(page.portFact({ host_network: true })[0]).toBe('This Kiboto’s own network');
    expect(page.portFact({ no_port: true })[0]).toBe('No web page');
    expect(page.versionLine({ trust: { catalog_version: 'latest' } })).toBe('Always the newest version');
    const stack = draw({ ...tool, stack_services: { db: {}, cache: {} } }, {});
    expect(stack.textContent).toContain('Installs 2 more parts with it');
  });

  it('the port is taken by another installed app, not by its own copy', () => {
    const plex = { id: 'p1', name: 'plex', ports: [{ public_port: 8096 }] };
    store.setStoreData({ containers: [plex] });
    expect(store.portUserOf(JF)).toBe('plex');
    expect(store.portUserOf(JF, plex)).toBe('');
    expect(store.portUserOf({ id: 'n' })).toBe('');
    expect(home.blurbOf('jellyfin')).toBe('Watch your films and shows on every screen in the house.');
    expect(home.blurbOf('immich')).toContain('photos');
    expect(home.blurbOf('nope')).toBe('');
  });
});

describe('Installed as its board', () => {
  const box = (name, state = 'running', extra = {}) => ({
    id: `id-${name}`,
    name,
    image: `x/${name}`,
    state,
    status: state === 'running' ? 'Up 3 days' : 'Exited (137) 2 hours ago',
    kiboto_app: true,
    ...extra,
  });
  const openInstalled = async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'installed' });
    await vi.waitFor(() =>
      expect(document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link').length).toBeGreaterThan(0)
    );
  };

  it('the title with coloured counts, the segments in the board’s order, and the banner of an app that stopped by itself', async () => {
    containers = [
      box('homeassistant', 'running', { webui_url: 'http://[HOST]:8123/', primary_port: 8123 }),
      box('photoprism', 'exited', { condition: { kind: 'crashed', oom: true } }),
      box('navidrome', 'exited', { condition: { kind: 'stopped' } }),
    ];
    updates = { checked_at: 1765000000, containers: { homeassistant: { has_update: true } } };
    await openInstalled();
    expect($('#aps-inst-h').textContent).toBe('Installed');
    await vi.waitFor(() => expect($('#aps-inst-counts').textContent).toContain('1 update'));
    expect([...document.querySelectorAll('#aps-inst-counts .aps-inst-count')].map((e) => e.dataset.look)).toEqual([
      'ok',
      'muted',
      'warn',
    ]);
    expect($('#cw-status-chip').classList.contains('is-quiet')).toBe(true); // the sentence stays for a screen reader
    expect([...document.querySelectorAll('.cw-filter-btn')].map((b) => b.dataset.filter).slice(0, 4)).toEqual([
      'all',
      'running',
      'stopped',
      'look',
    ]);
    const banner = $('#aps-inst-banner');
    expect(banner.hidden).toBe(false);
    expect(banner.querySelector('strong')?.textContent).toBe('Photoprism stopped by itself'); // the name in words (lookfix-7);
    expect(banner.querySelector('.btn-container-act[data-action="start"]')?.textContent).toBe('Start again');
    expect($('#cw-docker-search-input').getAttribute('placeholder')).toBe('Search my apps');
    // the row says "Update ready" under the name
    expect($('#cw-docker-containers-tbody .cw-upd-note')?.textContent).toBe('Update ready');
    // Why? opens the app's panel, Start again starts it
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    banner.querySelector('.btn-docker-name-link')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect($('#aps-appset-title').textContent).toBe('photoprism');
    banner.querySelector('.btn-container-act')?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    await vi.waitFor(() => expect(post).toHaveBeenCalled());
    expect(String(post.mock.calls[0][0])).toContain('id-photoprism');
  });

  it('hides only this stop in this browser, leaves Needs a look intact and supports Undo', async () => {
    const post = vi.spyOn(api, 'post');
    const stop = box('tailscale', 'exited', { condition: { kind: 'crashed', finished_at: '10:00' } });
    containers = [stop, box('music')];
    vi.stubGlobal('kibotoUser', { username: 'sam', scopes: ['containers:read'] });
    try {
      await openInstalled();
      const banner = $('#aps-inst-banner');
      const hide = () => $('#aps-inst-banner .aps-hide-stop').click();
      expect($('#aps-inst-banner .aps-hide-stop').getAttribute('aria-label')).toContain('Tailscale');
      expect(banner.querySelector('.btn-container-act')).toBeNull();
      hide();
      await cm.loadContainersData(true);
      expect(banner.hidden).toBe(true);
      expect($('.cw-filter-look').hidden).toBe(false);
      $('.top-toast-action-btn').click();
      expect(banner.hidden).toBe(false);
      hide();
      vi.stubGlobal('kibotoUser', { username: 'jo' });
      cm.renderAppsSummary();
      expect(banner.hidden).toBe(false);
      vi.stubGlobal('kibotoUser', { username: 'sam' });
      cm.renderAppsSummary();
      expect(banner.hidden).toBe(true);
      stop.condition.finished_at = '11:00';
      cm.renderAppsSummary();
      expect(banner.hidden).toBe(false);
      expect(post).not.toHaveBeenCalled();
    } finally {
      localStorage.removeItem('kiboto_hidden_stops:sam');
      vi.unstubAllGlobals();
    }
  });

  it('shows the correct part, reason and actions when two parts of an app stop in Cards', async () => {
    const failed = (name, oom) =>
      box(name, 'exited', {
        stack: 'shop',
        condition: { kind: 'crashed', finished_at: '11:30', oom, exit_code: oom ? 137 : 1 },
      });
    containers = [failed('db', false), failed('worker', true)];
    vi.stubGlobal('kibotoUser', {
      username: 'ash',
      scopes: ['containers:manage'],
      preferences: { apps_view: 'cards' },
    });
    try {
      cm.initContainersManager();
      cm.openContainersManager({ view: 'installed' });
      await vi.waitFor(() => expect($('#aps-inst-banner strong')?.textContent).toContain('Db'));
      $('#aps-inst-banner .aps-hide-stop').click();
      expect($('#aps-inst-banner strong').textContent).toContain('Worker');
      expect($('#aps-inst-banner').textContent).toContain('It ran out of memory.');
      expect($('#aps-inst-banner .btn-container-act').dataset.id).toBe('id-worker');
      $('#aps-inst-banner .btn-docker-name-link').click();
      expect($('#aps-appset-title').textContent).toBe('worker');
    } finally {
      localStorage.removeItem('kiboto_hidden_stops:ash');
      vi.unstubAllGlobals();
    }
  });

  it('shows the next stopped app and forgets undated stops on recovery', async () => {
    const stopped = (name) => box(name, 'exited', { condition: { kind: 'crashed' } });
    containers = [stopped('mail'), stopped('radio')];
    await openInstalled();
    $('#aps-inst-banner .aps-hide-stop').click();
    expect($('#aps-inst-banner strong').textContent).toContain('Radio');
    containers = [box('mail')];
    await cm.loadContainersData(true);
    containers = [stopped('mail')];
    await cm.loadContainersData(true);
    expect($('#aps-inst-banner strong').textContent).toContain('Mail');
  });

  it('no banner and no counts when nothing stopped by itself or Docker is not there', async () => {
    containers = [box('jellyfin')];
    await openInstalled();
    expect($('#aps-inst-banner').hidden).toBe(true);
    await vi.waitFor(() => expect($('#aps-inst-counts').textContent).toBe('1 running0 stopped'));
  });

  it("the app's panel: logo, state, close, its buttons and the update waiting; its row is marked", async () => {
    containers = [
      box('homeassistant', 'running', { webui_url: 'http://[HOST]:8123/', primary_port: 8123 }),
      box('navidrome', 'exited'),
    ];
    updates = { checked_at: 1765000000, containers: { homeassistant: { has_update: true } } };
    await openInstalled();
    await vi.waitFor(() => expect($('#cw-docker-containers-tbody .cw-upd-note')).not.toBeNull());
    /** @type {HTMLElement} */ (
      $('#cw-docker-containers-tbody .btn-docker-name-link[data-name="homeassistant"]')
    ).click();
    const panel = $('#aps-appset');
    expect(panel.querySelector('.aps-appset-head .cw-app-icon')).not.toBeNull();
    expect(panel.querySelector('.aps-appset-state')?.getAttribute('data-look')).toBe('ok');
    expect([...panel.querySelectorAll('.aps-panel-acts > *')].map((b) => b.textContent)).toEqual([
      'Open',
      'Restart',
      'Stop',
    ]);
    expect(panel.querySelector('.aps-panel-acts a')?.getAttribute('href')).toContain(':8123/');
    expect(panel.querySelector('.aps-panel-upd strong')?.textContent).toBe('Update ready');
    expect($('#cw-docker-containers-tbody tr.is-chosen')?.getAttribute('data-drag-key')).toBe('homeassistant');
    /** @type {HTMLElement} */ (panel.querySelector('.aps-appset-close')).click();
    expect($('#aps-installed').classList.contains('aps-appset-on')).toBe(false);
    expect($('#cw-docker-containers-tbody tr.is-chosen')).toBeNull();
  });

  it('a read-only account gets the panel without buttons the server would refuse', () => {
    const top = cm.appPanelTopHtml(box('x', 'running', { webui_url: 'http://[HOST]:1/' }), {
      canManage: false,
      host: 'nas',
      update: { has_update: true },
    });
    const div = document.createElement('div');
    div.innerHTML = top;
    expect([...div.querySelectorAll('.aps-panel-acts > *')].map((b) => b.textContent)).toEqual(['Open']);
    expect(div.querySelector('.aps-panel-upd')).toBeNull();
    div.innerHTML = cm.appPanelTopHtml(box('y', 'exited'), { canManage: true, host: 'nas', update: null });
    expect([...div.querySelectorAll('.aps-panel-acts > *')].map((b) => b.textContent)).toEqual(['Start']);
  });

  it('the folders are a list in the sidebar; choosing the chosen one again shows every app', async () => {
    layout = { folders: [{ name: 'Media', apps: ['jellyfin'] }], pinned: [], order: [] };
    containers = [box('jellyfin'), box('nextcloud')];
    await openInstalled();
    await vi.waitFor(() => expect($('#aps-side-folders-list').hidden).toBe(false));
    const list = $('#aps-side-folders-list');
    expect([...list.querySelectorAll('.aps-folder[data-folder]')].map((b) => b.textContent)).toEqual(['Media1']);
    expect(list.querySelector('.aps-folder-new')?.textContent).toBe('New folder');
    /** @type {HTMLElement} */ (list.querySelector('[data-folder="Media"]')).click();
    expect(document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link')).toHaveLength(1);
    expect($('#aps-side-folders-list [data-folder="Media"]').getAttribute('aria-pressed')).toBe('true');
    expect($('#aps-side-folders-list .aps-folder-acts')).not.toBeNull(); // Rename and Remove for the chosen one
    /** @type {HTMLElement} */ ($('#aps-side-folders-list [data-folder="Media"]')).click();
    expect(document.querySelectorAll('#cw-docker-containers-tbody .btn-docker-name-link')).toHaveLength(2);
  });
});

describe('Settings as its board', () => {
  it('the data place by its name, not a raw path', () => {
    expect(sets.placeWords('/mnt/user/appdata/')).toEqual({ name: 'appdata', where: 'In /mnt/user' });
    expect(sets.placeWords('/apps')).toEqual({ name: 'apps', where: '' });
    expect(sets.placeWords('').name).toBe('Not known yet.');
  });

  it('For me / Household, Find a setting, and the Advanced rows that open their cards', async () => {
    api.get.mockImplementation(async (url) =>
      String(url) === '/api/docker/app-center/settings'
        ? {
            default_policy: 'notify',
            check_hour: 4,
            way_back_days: 7,
            data_folder: '/srv/appdata',
            registries: [{ registry: 'ghcr.io', username: 'sam' }],
          }
        : []
    );
    cm.initContainersManager();
    cm.openContainersManager({ view: 'settings' });
    await vi.waitFor(() => expect($('#aps-set-regs-n').textContent).toBe('1'));
    expect([...document.querySelectorAll('[data-aps-part]')].map((b) => b.textContent)).toEqual([
      'For me',
      'Household',
    ]);
    $('[data-aps-part="home"]').click();
    expect($('[data-aps-part="home"]').getAttribute('aria-pressed')).toBe('true');
    expect(document.querySelectorAll('#aps-settings .aps-set-col')).toHaveLength(4);
    // registry sign-ins: one row that opens the form
    const regs = $('#aps-set-regs-card');
    expect(regs.hidden).toBe(true);
    $('[data-aps-regs]').click();
    expect(regs.hidden).toBe(false);
    expect($('[data-aps-regs]').getAttribute('aria-expanded')).toBe('true');
    $('[data-aps-access]').click();
    expect($('#aps-set-access-card').hidden).toBe(false);
    // Find a setting
    const find = /** @type {HTMLInputElement} */ ($('#aps-set-find'));
    find.value = 'notifications';
    find.dispatchEvent(new Event('input'));
    const shown = [...document.querySelectorAll('#aps-settings .aps-set-card:not(.aps-set-miss)')].map(
      (c) => c.querySelector('.aps-set-card-title')?.textContent
    );
    expect(shown).toContain('Tell the admins when');
    expect(shown).not.toContain('Updates');
    find.value = 'zzzz';
    find.dispatchEvent(new Event('input'));
    expect($('#aps-set-none').hidden).toBe(false);
    expect(sets.findSetting(win(), '')).toBeGreaterThan(4);
    expect($('#aps-set-none').hidden).toBe(true);
    // the hour is a styled dropdown, the details a switch
    expect($('#aps-set-hour').closest('.aps-select')).not.toBeNull();
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/apps-store-lazy.css'), 'utf8');
    expect(css).toMatch(/\.aps-switch \{[^}]*appearance: none;/);
    expect(css).toMatch(/\.aps-select \.aps-set-select \{[^}]*appearance: none;/);
  });
});

describe('?view=summary app detail page rendering', () => {
  it('renders shared folders, own data, host paths, stack devices, and multi-part stack count from summary payload', () => {
    const summaryApp = {
      id: 'immich',
      name: 'Immich',
      description: 'Photos backup',
      image: 'ghcr.io/immich-app/immich-server:release',
      category: 'Media',
      default_port: 2283,
      share_folders: { photos: 'Photos' },
      volumes: { config: '/config', photos: '/usr/src/app/upload', '/mnt/external': '/external' },
      stack_services: {
        db: { volumes: { pgdata: '/var/lib/postgresql/data' } },
        ml: { devices: ['/dev/dri:/dev/dri'] },
      },
      trust: { source: 'curated', privileges: [] },
    };
    const markup = String(
      page.appPageHtml(summaryApp, {
        dataPlace: { name: 'Fast SSD', where: '/mnt/cache/appdata' },
        gpu: true,
      })
    );
    expect(markup).toContain('Photos');
    expect(markup).toContain('Fast SSD');
    expect(markup).toContain('/mnt/external');
    expect(markup).toContain('Uses the graphics chip');
    expect(markup).toContain('2 more parts');
    expect(markup).toContain('db, ml');
    expect(markup).not.toContain('Can’t see your other folders');
  });
});
