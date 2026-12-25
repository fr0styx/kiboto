/**
 * appui-a: App Center's places (Discover · Installed · Updates · Settings, each with its address; a sidebar
 * since appcv-a), Discover (search,
 * categories beside the apps, the focus kept on what was chosen), the cards' one button, the app's page
 * (what it can reach in sentences, "For experts" folded), an install's progress after its dialog was
 * closed, and what a read-only account is shown.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../toast.js', async (orig) => ({ ...(await orig()), showToast: vi.fn(), showBottomSheet: vi.fn() }));

const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');
const { reachLines, appPageHtml, imagePage, versionOf } = await import('../components/apps-page.js');
const { noteInstall, installOf, runningInstall, _resetInstallsForTesting } =
  await import('../components/app-installs.js');
const { routeFromHash, openRoute, argFromHash, dayFromHash } = await import('../router.js');
const { canOpen } = await import('../route-access.js');

const APPS = [
  {
    id: 'jellyfin',
    name: 'Jellyfin',
    category: 'media',
    description: 'Your films and series, streamed to every screen',
    image: 'lscr.io/linuxserver/jellyfin:10.10.3',
    default_port: 8096,
    volumes: { config: '/config', media: '/media' },
    share_folders: { media: 'films' },
    media_library: '/media',
    devices: ['/dev/dri:/dev/dri'],
    trust: { source: 'curated', catalog_version: '10.10.3', privileges: [{ key: 'devices' }] },
  },
  { id: 'plex', name: 'Plex', category: 'media', description: 'Media server', image: 'plexinc/pms-docker' },
  {
    id: 'homeassistant',
    name: 'Home Assistant',
    category: 'automation',
    description: 'Run the house from your own box',
    image: 'ghcr.io/home-assistant/home-assistant:stable',
    host_network: true,
    volumes: { config: '/config' },
    trust: { source: 'curated', catalog_version: 'stable', privileges: [{ key: 'host_network' }] },
  },
  { id: 'paperless', name: 'Paperless', category: 'documents', description: 'Scan and find papers', image: 'x/p' }, // not a category Kiboto knows: Other
];
const COMMUNITY = {
  id: 'portainer_x',
  name: 'Some Tool',
  category: 'utilities',
  description: 'From the community',
  image: 'someone/tool:latest',
  volumes: { '/var/run/docker.sock': '/var/run/docker.sock', '/mnt/user/appdata/tool': '/data' },
  source_id: 'community_portainer',
  trust: { source: 'community', privileges: [{ key: 'docker_socket' }, { key: 'host_paths' }] },
};

let catalog = APPS;
let containers = [];
const win = () => /** @type {HTMLElement} */ (document.getElementById('containers-manager-window'));
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));

async function openDiscover() {
  cm.initContainersManager();
  cm.openContainersManager({ view: 'catalog' });
  await vi.waitFor(() => expect(document.querySelectorAll('#aps-cats .aps-cat').length).toBeGreaterThan(1));
}

beforeEach(() => {
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  window._containersManagerInitialized = false;
  window.DockManager = DockManager;
  DockManager.windows = {};
  window.location.hash = '';
  catalog = APPS;
  containers = [];
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  _resetInstallsForTesting();
  vi.clearAllMocks();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: catalog };
    if (u.startsWith('/api/docker/containers')) return containers;
    return [];
  });
});

afterEach(() => {
  cm.stopCwAutoRefresh();
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.restoreAllMocks();
});

const side = (id) => $(`.aps-side .aps-nav[data-aps-tab="${id}"]`);

describe('the places (a sidebar, appcv-a)', () => {
  it('are the sidebar; choosing one marks it as current, shows its panel and sets its address', () => {
    cm.initContainersManager();
    cm.openContainersManager();
    expect($('.aps-tabs')).toBeNull(); // no tabs on top any more
    expect([...document.querySelectorAll('.aps-side .aps-nav[data-aps-tab]')].map((b) => b.dataset.apsTab)).toEqual([
      'discover',
      'installed',
      'updates',
      'settings',
    ]);
    // the first opening shows Installed, as before (the maintenance header is Installed's alone)
    expect(side('installed').getAttribute('aria-current')).toBe('page');
    expect(side('discover').hasAttribute('aria-current')).toBe(false);
    expect($('#aps-installed .containers-telemetry-header')).not.toBeNull();
    expect($('#aps-discover .containers-telemetry-header')).toBeNull();
    side('discover').click();
    expect(window.location.hash).toBe('#/apps/catalog');
    expect(side('discover').getAttribute('aria-current')).toBe('page');
    expect($('#aps-phonebar [data-aps-tab="discover"]').getAttribute('aria-current')).toBe('page'); // the phone's bar too
    expect($('#aps-discover').hidden).toBe(false);
    expect($('#aps-installed').hidden).toBe(true);
    side('updates').click();
    expect(window.location.hash).toBe('#/apps/updates');
    expect($('#aps-updates').hidden).toBe(false);
    expect($('#aps-updates .aps-upd-h')?.textContent).toBe('Updates');
    side('settings').click();
    expect(currentTabOf()).toBe('settings');
    expect(window.location.hash).toBe('#/apps/settings');
  });

  it('go through the router: each address opens its tab, so Back lands on the tab before', () => {
    expect(routeFromHash('#/apps/installed')).toBe('apps/installed');
    expect(routeFromHash('#/apps/settings')).toBe('apps/settings');
    expect(routeFromHash('#/apps/updates')).toBe('apps/updates');
    expect(routeFromHash('#/apps/app/jellyfin')).toBe('apps/app');
    expect(argFromHash('#/apps/app/jellyfin')).toBe('jellyfin');
    expect(routeFromHash('#/apps/app')).toBeNull(); // a page needs its app
    expect(routeFromHash('#/apps/2026-12-24')).toBeNull();
    expect(routeFromHash('#/files/jellyfin')).toBeNull();
    expect(dayFromHash('#/apps/app/2026-12-24')).toBe(''); // only Calendar takes a day
    expect(dayFromHash('#/calendar/2026-12-24')).toBe('2026-12-24');
    cm.initContainersManager();
    cm.openContainersManager();
    side('settings').click();
    // the browser's Back: the address before comes back and the router opens it
    expect(openRoute('#/apps/installed')).toBe(true);
    expect(currentTabOf()).toBe('installed');
    expect($('#aps-installed').hidden).toBe(false);
    expect(openRoute('#/apps/updates')).toBe(true);
    expect($('#aps-updates').hidden).toBe(false);
    expect(openRoute('#/apps/settings')).toBe(true);
    expect($('#aps-settings').hidden).toBe(false);
    // the window opened later again shows the tab chosen last
    cm.openContainersManager();
    expect(currentTabOf()).toBe('settings');
  });

  it('a phone keeps each step for its own Back, inside the window', async () => {
    document.body.classList.add('phone-shell');
    try {
      await openDiscover();
      $('#aps-phonebar [data-aps-tab="settings"]').click(); // App Center's own bar at the bottom
      expect(window.location.hash).toBe('#/apps/settings'); // replaced, not added: the shell owns Back
      const page = /** @type {any} */ (win());
      expect(page.pageBack()).toBe(true);
      expect(currentTabOf()).toBe('discover');
      expect(window.location.hash).toBe('#/apps/catalog');
      expect(page.pageBack()).toBe(false); // nothing left: the window itself closes
    } finally {
      document.body.classList.remove('phone-shell');
    }
  });

  it('every new place is for those who may see apps', () => {
    const reader = { scopes: ['containers:read'] };
    const member = { scopes: ['shares:read', 'system:view'] };
    for (const r of ['apps/installed', 'apps/updates', 'apps/settings', 'apps/app']) {
      expect(canOpen(r, reader)).toBe(true);
      expect(canOpen(r, member)).toBe(false);
    }
  });
});

const currentTabOf = () => store.currentTab();

describe('Discover', () => {
  it('draws categories from the catalog with counts, and keeps the focus on the one chosen', async () => {
    await openDiscover();
    const cats = [...document.querySelectorAll('#aps-cats .aps-cat')].map((b) => [
      /** @type {HTMLElement} */ (b).dataset.cat,
      b.querySelector('.aps-cat-count')?.textContent,
    ]);
    expect(cats).toEqual([
      ['media', '2'],
      ['automation', '1'],
      ['other', '1'],
    ]);
    const media = $('#aps-cats .aps-cat[data-cat="media"]');
    media.focus();
    media.click();
    expect(document.activeElement).toBe(media); // the same button: the row was not drawn again
    expect(media.getAttribute('aria-pressed')).toBe('true');
    expect($('#aps-chips .aps-chip[data-cat="media"]').getAttribute('aria-pressed')).toBe('true'); // a phone's chip too
    expect($('#aps-chips .aps-chip[data-cat="all"]').getAttribute('aria-pressed')).toBe('false');
    const names = () => [...document.querySelectorAll('#aps-results .aps-card-link')].map((a) => a.textContent);
    expect(names()).toEqual(['Jellyfin', 'Plex']);
  });

  it('typing keeps the search focused and draws only the results', async () => {
    await openDiscover();
    const input = /** @type {HTMLInputElement} */ ($('#aps-search'));
    const cats = $('#aps-cats').innerHTML;
    input.focus();
    input.value = 'house';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect($('#aps-results .aps-results-title')?.textContent).toContain('Search results'));
    expect($('#aps-results').textContent).toContain('Home Assistant');
    expect(document.activeElement).toBe(input);
    expect($('#aps-search')).toBe(input);
    expect($('#aps-cats').innerHTML).toBe(cats);
    expect($('#aps-results').textContent).not.toContain('Plex');
    input.value = 'zzzz';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.waitFor(() => expect($('#cw-catalog-clear-filters')).not.toBeNull());
    $('#cw-catalog-clear-filters').click();
    expect(input.value).toBe('');
    expect(document.querySelectorAll('#aps-results .aps-row:not(.aps-start)').length).toBe(3); // a row per category
  });

  it('the first page is a row per category, six apps each and "See all" for the rest', async () => {
    catalog = [
      ...APPS,
      ...Array.from({ length: 7 }, (_, i) => ({ id: `m${i}`, name: `Media ${i}`, category: 'media', image: `m/${i}` })),
    ];
    await openDiscover();
    const row = $('#aps-results .aps-row[aria-labelledby="aps-row-media"]');
    expect(row.querySelectorAll('.aps-card')).toHaveLength(store.ROW_APPS);
    const all = /** @type {HTMLElement} */ (row.querySelector('.aps-see-all'));
    expect(all.textContent).toBe('See all 9');
    all.click();
    expect(document.activeElement).toBe($('#aps-cats .aps-cat[data-cat="media"]'));
    expect(document.querySelectorAll('#aps-results .aps-card')).toHaveLength(9);
  });

  it('says once that Kiboto checked the apps; "Not checked" only when community apps are in', async () => {
    await openDiscover();
    expect($('#aps-checked').textContent).toBe('Every app here is checked by Kiboto');
    expect(document.querySelector('.aps-mark')).toBeNull();
    catalog = [...APPS, COMMUNITY];
    cm._resetCwAutoRefreshForTesting(); // the catalog read again, as after the switch
    await cm.loadCwCatalogData();
    expect($('#aps-checked').textContent).toContain('“Not checked”');
    const marks = [...document.querySelectorAll('.aps-mark')];
    expect(marks).toHaveLength(1);
    expect(marks[0].closest('.aps-card')?.getAttribute('data-app-id')).toBe('portainer_x');
  });

  it('a card says Open for an installed app with a page, Update when there is one, and progress', async () => {
    containers = [
      {
        id: 'c1',
        name: 'jellyfin',
        image: 'lscr.io/linuxserver/jellyfin:10.9',
        state: 'running',
        webui_url: 'http://[HOST]:8096/',
      },
      { id: 'c2', name: 'plex', image: 'plexinc/pms-docker:latest', state: 'exited' },
    ];
    await openDiscover();
    await vi.waitFor(() => expect($('#aps-results [data-app-id="jellyfin"] a.catalog-open')).not.toBeNull());
    expect($('#aps-results [data-app-id="plex"] .aps-act-show').textContent).toBe('Open');
    expect($('#aps-results [data-app-id="paperless"] .btn-deploy-app').textContent).toBe('Install');
    for (const card of document.querySelectorAll('#aps-results .aps-card'))
      expect(card.querySelectorAll('.aps-card-act :is(a, button)')).toHaveLength(1);
    store.setStoreData({ updates: { containers: { jellyfin: { has_update: true } } } });
    expect(store.actionOf(APPS[0]).action).toBe('update');
    noteInstall('paperless', { name: 'Paperless', percent: 30 });
    await vi.waitFor(() =>
      expect($('#aps-results [data-app-id="paperless"] .aps-act-installing').textContent).toBe('Installing… 30%')
    );
    // "Open" of a stopped app shows it in Installed, found by its name
    $('#aps-results [data-app-id="plex"] .aps-act-show').click();
    expect(currentTabOf()).toBe('installed');
    expect(/** @type {HTMLInputElement} */ ($('#cw-docker-search-input')).value).toBe('plex');
  });
});

describe("an app's page", () => {
  it('opens from the whole card, says what it can reach, folds the Docker details, and Back returns', async () => {
    await openDiscover();
    $('#aps-cats .aps-cat[data-cat="media"]').click();
    const body = $('#aps-body');
    body.scrollTop = 140;
    $('#aps-results .aps-card-link[data-app-id="jellyfin"]').click();
    expect(window.location.hash).toBe('#/apps/app/jellyfin');
    const page = $('#aps-page-wrap');
    expect(page.hidden).toBe(false);
    expect($('#aps-main').hidden).toBe(true);
    expect(document.activeElement).toBe($('#aps-page-title'));
    expect(page.querySelector('.aps-hero-name')?.textContent).toBe('Jellyfin');
    expect(page.querySelector('.aps-hero-meta')?.textContent).toBe('Media & streaming · Checked by Kiboto');
    expect(page.querySelectorAll('.aps-hero-act .aps-act')).toHaveLength(1);
    expect([...page.querySelectorAll('h3')].map((h) => h.textContent)).toEqual([
      'About',
      'What it can reach',
      'Before you install',
      'Links',
    ]);
    expect(page.textContent).toContain('That is normal for a media app.');
    expect(/** @type {HTMLDetailsElement} */ (page.querySelector('details.aps-experts')).open).toBe(false);
    expect(page.querySelector('.aps-experts')?.textContent).toContain('lscr.io/linuxserver/jellyfin:10.10.3');
    expect(page.querySelector('.aps-back')?.textContent).toBe('Media'); // "‹ Media", as the board
    expect(page.querySelector('.aps-back')?.getAttribute('aria-label')).toBe('Back to Media & streaming');
    // its page through the router as well (a link from elsewhere): the same page, not drawn again
    const title = $('#aps-page-title');
    openRoute('#/apps/app/jellyfin');
    expect($('#aps-page-title')).toBe(title);
    window.history.back = vi.fn();
    /** @type {HTMLElement} */ (page.querySelector('.aps-back')).click();
    expect(window.history.back).not.toHaveBeenCalled();
    expect(window.location.hash).toBe('#/apps/catalog');
    expect(page.hidden).toBe(true);
    expect(body.scrollTop).toBe(140); // the same place in the list
    expect($('#aps-cats .aps-cat[data-cat="media"]').getAttribute('aria-pressed')).toBe('true'); // the same filter
    expect(document.activeElement).toBe($('#aps-results .aps-card-link[data-app-id="jellyfin"]'));
  });

  it('a link to a page opens it once the catalog is read', async () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'app', id: 'homeassistant' });
    await vi.waitFor(() => expect($('#aps-page-wrap .aps-page')?.getAttribute('data-app-id')).toBe('homeassistant'));
    expect(currentTabOf()).toBe('discover');
    expect($('#aps-page-wrap').textContent).toContain('TVs and other devices at home can find it');
    store.showDiscover(win()); // the router's #/apps/catalog: the list again
    expect($('#aps-page-wrap').hidden).toBe(true);
  });

  it('says what an app can reach in plain sentences', () => {
    const said = (app) => reachLines(app).map((l) => `${l.tone}: ${l.text}`);
    expect(said(APPS[0])).toEqual([
      'note: Reads the shared folder you choose for its films when you install it, and can’t change what is in it. That is normal for a media app.',
      'note: Keeps its settings and data in a folder of its own.',
      'note: Uses the graphics chip to play or convert videos faster.',
      'note: Opens on port 8096 on your home network.',
      'note: Can reach the internet, as every app can.',
      'ok: Can’t see your other folders, other apps or Kiboto itself.',
    ]);
    const tool = said(COMMUNITY);
    expect(tool).toContain('care: Reads and writes /mnt/user/appdata/tool on this machine.');
    expect(tool).toContain('care: Can control every app on this machine: it gets the Docker socket.');
    expect(tool.join('\n')).not.toContain('Can’t see your other folders');
    expect(
      said({ id: 'x', no_port: true, devices: ['/dev/ttyUSB0', '/dev/net/tun', '/dev/bus/usb', '/dev/sda'] })
    ).toEqual([
      'note: Uses a USB stick plugged into this machine, such as a Zigbee or Z-Wave radio.',
      'note: Makes its own network tunnel, as a VPN does.',
      'note: Uses USB devices plugged into this machine.',
      'note: Uses a device of this machine (/dev/sda).',
      'note: Has no web page and opens no port: it connects out by itself.',
      'note: Can reach the internet, as every app can.',
      'ok: Can’t see your other folders, other apps or Kiboto itself.',
    ]);
    // a stack's parts count too; a shared folder that is not media; privileges the server lists
    const stack = said({
      id: 's',
      share_folders: { docs: 'documents' },
      volumes: { docs: '/docs' },
      stack_services: { db: { volumes: { '/srv/db': '/var/lib/db' }, devices: ['/dev/dri/renderD128'] } },
      trust: { privileges: [{ key: 'privileged' }, { key: 'net_admin' }] },
    });
    expect(stack[0]).toBe(
      'note: Can keep its documents in a shared folder you choose when you install it. That is normal for this kind of app.'
    );
    expect(stack).toContain('care: Reads and writes /srv/db on this machine.');
    expect(stack).toContain('note: Uses the graphics chip to play or convert videos faster.');
    expect(stack).toContain('care: Has full control of this machine.');
    expect(stack).toContain("care: Can change this machine's network settings.");
    expect(said({ id: 'p', trust: { privileges: [{ key: 'host_paths' }] } })).toContain(
      'care: Reads or writes folders of this machine outside its own.'
    );
    expect(said({ id: 'l', volumes: ['/opt/x:/x', 'cfg:/config', { bind: '/y', container: '/y' }] })).toContain(
      'care: Reads and writes /y on this machine.'
    );
  });

  it('links to where the image is published; the version from the catalog', () => {
    expect(imagePage('ghcr.io/home-assistant/home-assistant:stable')?.url).toBe(
      'https://github.com/home-assistant/home-assistant'
    );
    expect(imagePage('lscr.io/linuxserver/jellyfin:10')?.url).toBe(
      'https://docs.linuxserver.io/images/docker-jellyfin'
    );
    expect(imagePage('quay.io/a/b:1')?.url).toBe('https://quay.io/repository/a/b');
    expect(imagePage('plexinc/pms-docker')?.url).toBe('https://hub.docker.com/r/plexinc/pms-docker');
    expect(imagePage('docker.io/library/caddy:2')?.url).toBe('https://hub.docker.com/_/caddy');
    expect(imagePage('registry.example.org/x/y')).toBeNull();
    expect(imagePage('')).toBeNull();
    expect(versionOf(APPS[0])).toBe('10.10.3');
    expect(versionOf({ trust: { catalog_version: 'latest' } })).toBe('The newest');
    const div = document.createElement('div');
    div.innerHTML = appPageHtml(
      { ...COMMUNITY, repository: 'https://example.org/templates.json', stack_services: { db: {} } },
      { action: 'show', canManage: true, installed: true }
    );
    expect([...div.querySelectorAll('.aps-links a')].map((a) => a.textContent)).toEqual(['Image page', 'Its template']);
    expect(div.querySelector('.aps-hero-meta')?.textContent).toBe('Utilities · Not checked: made by other people');
    expect(div.querySelector('.aps-again')?.textContent).toBe('Install another copy'); // never the main button
    expect(div.querySelector('.aps-hero-act .is-primary')).toBeNull();
    expect(div.textContent).toContain('It installs these parts, which work together: db.');
    expect(div.querySelector('.catalog-remove-link')).toBeNull(); // only added ones (sideload, community link)
  });
});

describe('an install under way', () => {
  it('is kept outside its dialog, so App Center shows it after being opened again', () => {
    const seen = [];
    noteInstall('jellyfin', { name: 'Jellyfin', percent: 12.6 });
    expect(installOf('jellyfin')).toMatchObject({ percent: 13, done: false });
    expect(runningInstall()?.id).toBe('jellyfin');
    noteInstall('jellyfin', { percent: 140 });
    expect(installOf('jellyfin')?.percent).toBe(100);
    noteInstall('jellyfin', { done: true, ok: true, url: 'http://nas:8096/' });
    expect(runningInstall()).toBeNull();
    expect(noteInstall('', {})).toBeNull();
    expect(installOf('nope')).toBeNull();
    expect(seen).toEqual([]);
  });

  it('the dialog opened again shows the running install; another app waits for it', async () => {
    const { rememberCatalog } = await import('../components/catalog-trust.js');
    const { openAppDeployModal } = await import('../components/management.js');
    rememberCatalog([{ id: 'uptime-kuma', name: 'Uptime Kuma', default_port: 3001 }]);
    api.get.mockImplementation(async (url) => {
      if (String(url).includes('/resolve'))
        return { default_port: 3001, suggested_port: 3001, conflict_detected: false };
      if (String(url).includes('/check_port')) return { available: true };
      return {};
    });
    vi.spyOn(api, 'request').mockResolvedValue({
      ok: true,
      status: 200,
      text: async () => JSON.stringify({ step: 'pull', percent: 40, message: 'Pulling' }),
    });
    await openAppDeployModal('uptime-kuma');
    expect($('#adm-title').textContent).toBe('Install Uptime Kuma'); // its name, not its id
    await /** @type {any} */ ($('#adm-deploy-confirm-btn')).onclick();
    expect(installOf('uptime-kuma')).toMatchObject({ name: 'Uptime Kuma', percent: 40, done: false });
    expect(DockManager.windows['app-deploy'].title).toBe('Uptime Kuma (40%)');
    const modal = /** @type {any} */ (document.getElementById('app-deploy-modal-overlay'));
    $('#adm-min-btn').click();
    expect(modal.classList.contains('window-minimized')).toBe(true);
    await openAppDeployModal('jellyfin');
    expect(showToast).toHaveBeenCalledWith(
      'Uptime Kuma is still installing. Install the next app when it is done.',
      'info'
    );
    expect(modal.classList.contains('window-minimized')).toBe(false);
    expect($('#adm-view-progress').style.display).toBe('flex'); // its progress, not a fresh form
    expect($('#adm-title').textContent).toBe('Install Uptime Kuma');
    expect(modal._isDeploying).toBe(true);
    modal._close();
  });
});

describe('roles', () => {
  it('a family member gets My apps, not App Center (the server refuses them /api/docker)', () => {
    expect(cm.managesApps({ scopes: ['shares:read', 'shares:user_write', 'system:view'] })).toBe(false);
    expect(cm.managesApps({ scopes: ['system:view', 'hardware:read', 'logs:read'] })).toBe(false); // auditor
    expect(cm.managesApps({ scopes: ['containers:*', 'system:view'] })).toBe(true);
    expect(cm.managesApps({ scopes: ['*:read'] })).toBe(true);
    expect(cm.canManageApps({ scopes: ['containers:read'] })).toBe(false);
    expect(cm.canManageApps({ scopes: ['containers:*'] })).toBe(true);
    expect(cm.canManageApps(null)).toBe(true);
  });

  it('a read-only account sees the apps and their pages without a button the server would refuse', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['containers:read'] };
    await openDiscover();
    expect(win().classList.contains('cw-readonly')).toBe(true);
    expect(document.querySelectorAll('#aps-results .btn-deploy-app')).toHaveLength(0);
    expect(document.querySelector('.aps-side #btn-cw-own-app[data-aps-manage]')).not.toBeNull(); // hidden by CSS
    expect(document.querySelector('#aps-discover .aps-ph-add[data-aps-manage]')).not.toBeNull();
    $('#aps-results .aps-card-link[data-app-id="jellyfin"]').click();
    const page = $('#aps-page-wrap');
    expect(page.querySelector('.btn-deploy-app')).toBeNull();
    expect(page.textContent).toContain('Only an administrator or an app manager can install apps.');
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/apps-store-lazy.css'), 'utf8');
    expect(css).toMatch(/#containers-manager-window\.cw-readonly \[data-aps-manage\]/);
    expect(css).toMatch(/cw-readonly :is\([^)]*#btn-cw-update-all[^)]*#btn-cw-prune[^)]*\.cw-main-act/);
    expect(css).toMatch(/:not\(\.aps-admin\) \.aps-set-admin/);
  });

  it('Settings holds the details switch, the only one (appui-b)', () => {
    cm.initContainersManager();
    cm.openContainersManager({ view: 'settings' });
    const box = /** @type {HTMLInputElement} */ ($('#aps-set-details'));
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    expect($('#cw-details-toggle')).toBeNull();
    expect(win().classList.contains('cw-simple')).toBe(false);
    window.openManagementSection = vi.fn();
    $('[data-aps-goto="mgmt-pane-security"]').click();
    expect(window.openManagementSection).toHaveBeenCalledWith('mgmt-pane-security');
    delete window.openManagementSection;
  });
});

describe('the phone', () => {
  it('App Center has a compact top segmented bar with 44 px targets and keeps global phone tabs visible', () => {
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/apps-store-lazy.css'), 'utf8');
    const phone = css.slice(css.indexOf('@media (max-width: 600px)'));
    expect(phone).toMatch(/\.aps-side \{ display: none; \}/);
    expect(phone).toMatch(
      /\.aps-phonebar \{[^}]*order: -1;[^}]*display: grid;[^}]*grid-template-columns: repeat\(4, minmax\(0, 1fr\)\);/
    );
    expect(phone).toMatch(/\.aps-chips \{[^}]*overflow-x: auto;/);
    expect(phone).toMatch(/\.aps-chip \{[^}]*min-height: 44px;/);
    expect(phone).toMatch(/\.aps-pill \{ min-height: 44px;/); // every card's button
    expect(css).not.toMatch(/body\.phone-own-tabs \.phone-tabs \{ display: none; \}/);
    // on a desktop the categories are a list in the sidebar; the chips are a phone's
    const desk = css.slice(0, css.indexOf('@media (max-width: 600px)'));
    expect(desk).toMatch(/\.aps-cats \{ display: flex; flex-direction: column;/);
    expect(desk).toMatch(/\.aps-chips \{ display: none; \}/);
    expect(desk).not.toMatch(/!important|#[0-9a-f]{3,8}\b/i);
  });
});
