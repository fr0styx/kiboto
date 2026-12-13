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
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/docker/catalog') return { templates: APPS };
    if (u.startsWith('/api/docker/containers')) return containers;
    if (u.startsWith('/api/docker/updates/status')) return updates;
    if (u.startsWith('/api/docker/status')) return { available: true, answering: true };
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
    expect($('[data-upd-all]').hidden).toBe(false);
    expect($('[data-upd-all]').textContent).toBe('Update all 1');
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
  it('App Center wears its own bar and the shell hides its own', async () => {
    const { enablePhoneShell } = await import('../components/phone-shell.js');
    cm.initContainersManager();
    cm.openContainersManager({ view: 'catalog' });
    expect(win().dataset.ownTabs).toBe('1');
    expect($('#aps-phonebar').querySelectorAll('.aps-nav')).toHaveLength(4);
    enablePhoneShell(true);
    try {
      await vi.waitFor(() => expect(document.body.classList.contains('phone-own-tabs')).toBe(true));
      expect(store.searchWords(186)).toBe('Search 186 apps');
      win().style.display = 'none'; // closed: the shell's tabs come back
      await vi.waitFor(() => expect(document.body.classList.contains('phone-own-tabs')).toBe(false));
    } finally {
      enablePhoneShell(false);
    }
    expect(store.searchWords(0, false)).toBe('Search apps, like “photos” or “recipes”');
  });
});
