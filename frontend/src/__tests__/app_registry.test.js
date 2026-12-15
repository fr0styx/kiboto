/**
 * The app registry (Start menu stage 1a): one list of Kiboto's own apps. Every launcher that keeps
 * its own list (the dock's KNOWN_APPS, the desktop icons, the phone tiles, the routes, Spotlight's
 * apps) maps to it, so a new app or a renamed one cannot drift apart again.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));
const tools = {
  openOwnVersions: vi.fn(),
  openSharedLinks: vi.fn(),
  toggle: vi.fn(),
  openFreeSpace: vi.fn(),
  openNetworkMap: vi.fn(),
};
vi.mock('../components/snapshot-browser.js', () => ({ openOwnVersions: tools.openOwnVersions }));
vi.mock('../components/shared-links.js', () => ({ openSharedLinks: tools.openSharedLinks }));
vi.mock('../components/transfer-center.js', () => ({ transferCenter: { toggle: tools.toggle } }));
vi.mock('../components/fm-free-space.js', () => ({ openFreeSpace: tools.openFreeSpace }));
vi.mock('../components/container-network-map.js', () => ({ openNetworkMap: tools.openNetworkMap }));

const { APPS, APP_GROUPS, APP_VIEWS, VIEW_ALIASES, appById } = await import('../app-registry.js');
const { KNOWN_APPS } = await import('../components/dock/apps.js');
const { ROUTES } = await import('../router.js');
const { ROUTE_SCOPES, canOpen } = await import('../route-access.js');
const { TILES } = await import('../components/phone-shell.js');
const { PAGES, TABS } = await import('../components/spotlight-pages.js');
const { KibotoEventBus } = await import('../event-bus.js');
const spotlight = await import('../components/spotlight.js');

const SRC = path.resolve(__dirname, '..');
const read = (rel) => fs.readFileSync(path.join(SRC, rel), 'utf8');
const INDEX = fs.readFileSync(path.resolve(SRC, '../index.html'), 'utf8');
const desktopBlock = INDEX.slice(INDEX.indexOf('id="desktop-icons-container"'));
const DESKTOP_ICONS = [
  ...desktopBlock.matchAll(/<div class="chassis-hero-box[^"]*" id="([a-z-]+-desktop-icon)"([^>]*)>/g),
].map((m) => ({ id: m[1], attrs: m[2] }));

/** Where a route leads: the Settings section or pane it opens, or the route itself for anything else. */
function targetOf(route) {
  let target = `route:${route}`;
  const w = /** @type {any} */ (window);
  const keep = { s: w.openManagementSection, k: w.openKibWindow, c: w.openContainersManager };
  w.openManagementSection = (id) => (target = `section:${id}`);
  w.openKibWindow = () => (target = 'kib');
  w.openContainersManager = () => (target = 'apps'); // App Center, on its catalog or not: one place
  const emit = vi.spyOn(KibotoEventBus, 'emit').mockImplementation((ev, d) => {
    if (ev === 'app:open') target = `app:${d?.id}`;
  });
  try {
    ROUTES[route]();
  } catch {
    /* a route that needs a window this test doesn't build */
  }
  emit.mockRestore();
  w.openManagementSection = keep.s;
  w.openKibWindow = keep.k;
  w.openContainersManager = keep.c;
  return target;
}

/** The registry entries a route opens (the same route, or another route to the same place). */
function entriesFor(route) {
  const target = targetOf(route);
  return APPS.filter((a) => a.route && (a.route === route || targetOf(a.route) === target));
}

/** Whether Spotlight finds a route as a Settings page or tab (the places that are not in the registry). */
function inSpotlightPages(route) {
  const target = targetOf(route);
  return (
    PAGES.some(([r]) => r === route || targetOf(r) === target) || TABS.some(([, pane]) => target === `section:${pane}`)
  );
}

afterEach(() => {
  vi.clearAllMocks();
  document.body.innerHTML = '';
});

describe('the registry itself', () => {
  it('has one entry per id, each in one of the six groups, with a name, a sprite icon and a real route', () => {
    const ids = APPS.map((a) => a.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(APP_GROUPS).toEqual(['files', 'installed', 'vms', 'tools', 'storage', 'system']);
    for (const a of APPS) {
      expect(APP_GROUPS, a.id).toContain(a.group);
      expect(['app', 'tool', 'page'], a.id).toContain(a.kind);
      expect(typeof a.title(), a.id).toBe('string');
      expect(a.title().length, a.id).toBeGreaterThan(0);
      expect(INDEX, `${a.id}: ${a.icon}`).toContain(`<symbol id="${a.icon.slice(1)}"`);
      if (a.route) expect(ROUTES, a.id).toHaveProperty([a.route]);
      if (a.subtitle) expect(a.subtitle().length, a.id).toBeGreaterThan(0);
    }
    expect(appById('fm')?.windowId).toBe('fm');
    expect(appById('nothing')).toBeNull();
  });

  it('lists the tools that open from cold and the Settings places a household looks for', () => {
    for (const id of ['netmap', 'recycle']) expect(appById(id)?.kind, id).toBe('tool');
    for (const id of ['storage', 'backup', 'users']) expect(appById(id)?.kind, id).toBe('page');
    expect(appById('calendar')).toMatchObject({ kind: 'app', route: 'calendar', windowId: 'calendar' }); // its own app since D2
  });

  it('each view opens in an app with a dock launcher and an opener for it; each alias has its view, under the old id', async () => {
    const { APP_VIEW_OPENERS } = await import('../components/dock/apps.js');
    const ids = APP_VIEWS.map((v) => v.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const v of APP_VIEWS) {
      expect(KNOWN_APPS, v.id).toHaveProperty([v.app]);
      expect(typeof APP_VIEW_OPENERS[v.app]?.[v.view], v.id).toBe('function');
      expect(ROUTE_SCOPES, v.id).toHaveProperty([v.route]); // gated like the app's own way to it
      expect(appById(v.id), v.id).toBeNull(); // no longer an app of its own
      if (v.icon) expect(INDEX, `${v.id}: ${v.icon}`).toContain(`<symbol id="${v.icon.slice(1)}"`);
    }
    for (const [old, to] of Object.entries(VIEW_ALIASES)) {
      expect(
        APP_VIEWS.find((v) => v.id === old),
        old
      ).toMatchObject(to);
      expect(appById(old), old).toBeNull();
    }
    expect(VIEW_ALIASES.links).toEqual({ app: 'fm', view: 'shared-links' });
    expect(VIEW_ALIASES.transfers).toEqual({ app: 'jobs', view: 'transfers' });
    expect(VIEW_ALIASES.versions).toEqual({ app: 'fm', view: 'versions' });
  });

  it('every title is a literal t() call whose English is the en.js text (en-boot stays small)', async () => {
    const { default: en } = await import('../locales/en.js');
    const src = read('app-registry.js');
    const calls = [...src.matchAll(/\bt\(\s*'([a-z0-9_.]+)',\s*'((?:\\'|[^'])*)'/g)];
    expect(calls.length).toBeGreaterThanOrEqual(APPS.length);
    for (const [, key, english] of calls) expect(en[key], key).toBe(english.replace(/\\'/g, "'"));
  });

  it('stays inside the dock chunk: only first-load dock modules import it (a lazy importer would split it out)', () => {
    const importers = [];
    const walk = (dir) => {
      for (const f of fs.readdirSync(dir, { withFileTypes: true })) {
        const p = path.join(dir, f.name);
        if (f.isDirectory()) {
          if (!['__tests__', 'locales', 'vendor'].includes(f.name)) walk(p);
        } else if (f.name.endsWith('.js') && /app-registry\.js['"]/.test(fs.readFileSync(p, 'utf8'))) {
          importers.push(path.relative(SRC, p));
        }
      }
    };
    walk(SRC);
    expect(importers.filter((f) => f !== 'app-registry.js').sort()).toEqual([
      'components/dock/apps.js',
      'components/dock/dock-manager.js',
      'components/spotlight.js',
      'components/start/start-button.js', // the Start menu's first-load stub; it hands the list to the lazy panel
    ]);
    // data only: the registry imports nothing but the translations
    expect([...read('app-registry.js').matchAll(/^import .* from '(.+)';$/gm)].map((m) => m[1])).toEqual(['./i18n.js']);
  });
});

describe('every launcher maps to one registry entry', () => {
  it("the dock's KNOWN_APPS: each id is an entry or a window that belongs to one, with the entry's name and icon", () => {
    for (const id of Object.keys(KNOWN_APPS)) {
      const owners = APPS.filter((a) => a.id === id || (a.childWindows || []).includes(id));
      expect(owners.length, id).toBe(1);
      if (owners[0].id === id) {
        expect(KNOWN_APPS[id].getTitle(), id).toBe(owners[0].title());
        expect(KNOWN_APPS[id].icon, id).toBe(owners[0].icon);
      }
    }
    // and every app with a window has its dock launcher
    for (const a of APPS.filter((x) => x.kind === 'app')) expect(KNOWN_APPS, a.id).toHaveProperty([a.id]);
  });

  it('the desktop icons: each static icon is one entry, with the same route (no Advanced gate: setui-a)', () => {
    expect(DESKTOP_ICONS.length).toBeGreaterThanOrEqual(8); // the Front screen app has none (setui-c)
    for (const { id, attrs } of DESKTOP_ICONS) {
      const owners = APPS.filter((a) => a.desktopIconId === id);
      expect(owners.length, id).toBe(1);
      const route = /data-route="([^"]+)"/.exec(attrs)?.[1];
      if (route) expect(owners[0].route, id).toBe(route);
      expect(attrs, id).not.toMatch(/data-advanced-/);
      const app = /data-app="([^"]+)"/.exec(attrs)?.[1];
      if (app) expect(owners[0].id, id).toBe(app);
    }
    const onDesktop = new Set(DESKTOP_ICONS.map((i) => i.id));
    for (const a of APPS.filter((x) => x.desktopIconId)) expect(onDesktop.has(a.desktopIconId), a.id).toBe(true);
    // the desktop's default places know every icon
    const positions = read('components/dock/desktop-icons.js');
    for (const id of onDesktop) expect(positions, id).toContain(`id: '${id}'`);
  });

  it('the phone tiles: each opens a registry entry or a Settings page Spotlight finds, never two entries', () => {
    const gaps = [];
    for (const [route] of TILES()) {
      const n = entriesFor(route).length;
      expect(n, route).toBeLessThanOrEqual(1);
      if (n === 0 && !inSpotlightPages(route)) gaps.push(route);
    }
    expect(gaps).toEqual([]);
  });

  it('the routes: each leads to a registry entry or a Settings page or tab Spotlight finds', () => {
    // links that are not places of their own (the clock dialog, the card slots, a pane of General),
    // #/settings (Security's group, for older alert links), Connections, which Spotlight does not list yet, and
    // #/drives/out (the replacement guide of the drive taken out of use, over Drive Health), #/drives/damaged
    // (the list of damaged files, a dialog over the page that the pools' alerts open)
    const notPlaces = ['time', 'cards', 'machine', 'settings', 'connections', 'drives/out', 'drives/damaged'];
    // an old entry's route opens its new home through its alias (app-registry.js VIEW_ALIASES)
    const moved = (r) => Object.keys(VIEW_ALIASES).some((old) => targetOf(r) === `app:${old}`);
    const gaps = Object.keys(ROUTES).filter((r) => !entriesFor(r).length && !inSpotlightPages(r) && !moved(r));
    expect(gaps.sort().join(' ')).toEqual([...notPlaces].sort().join(' '));
    for (const r of Object.keys(ROUTES)) expect(entriesFor(r).length, r).toBeLessThanOrEqual(1);
  });

  it("Spotlight's apps are the registry's: the same one name, keywords and gates", () => {
    document.body.innerHTML = '';
    spotlight.initSpotlight();
    const names = spotlight
      .spotlightMatches('')
      .filter((i) => i.category === 'app')
      .map((i) => i.title);
    const registryNames = APPS.map((a) => a.title());
    for (const n of names) expect(registryNames, n || '').toContain(n);
    expect(names).toContain('App Center'); // the installed apps and the catalog, one entry
    expect(names).not.toContain('App catalog');
    expect(names).toContain('Front panel');
    expect(names).toContain('Kib'); // the window; "Ask Kib" is the chat inside it
    expect(names).toContain('Files');
    expect(names).toContain('Drive Health');
    const fm = spotlight.spotlightAppItem('fm');
    expect(fm).toMatchObject({ id: 'app-fm', category: 'app', route: 'files', keywords: appById('fm')?.keywords });
    expect(spotlight.spotlightAppItem('management').id).toBe('app-mc');
    expect(spotlight.spotlightAppItem('drive-health')).toMatchObject({ id: 'app-smart', route: 'drives' }); // gated as before
    const w = /** @type {any} */ (window);
    w.openKibWindow = vi.fn();
    spotlight.spotlightAppItem('kib').run(); // Kib's window, as from the dock and the phone (one target per app)
    expect(w.openKibWindow).toHaveBeenCalledWith('mgmt-pane-ai-chat');
    delete w.openKibWindow;
    expect(spotlight.spotlightAppItem('containers')).toMatchObject({ id: 'app-containers', route: 'apps' });
  });
});

describe('opening an entry', () => {
  beforeEach(() => {
    for (const k of Object.keys(tools)) tools[k].mockClear();
  });

  it('app:open opens a dock app through its launcher, and a tool through its route', async () => {
    const w = /** @type {any} */ (window);
    w.openFileManager = vi.fn();
    KibotoEventBus.emit('app:open', { id: 'fm' });
    expect(w.openFileManager).toHaveBeenCalled();
    w.openRecycleBin = vi.fn();
    KibotoEventBus.emit('app:open', { id: 'recycle' });
    expect(w.openRecycleBin).toHaveBeenCalled();
    KibotoEventBus.emit('app:open', { id: 'no-such-app' }); // nothing happens, nothing throws
    delete w.openFileManager;
    delete w.openRecycleBin;
  });

  it("each tool's route loads its module and opens it", async () => {
    const w = /** @type {any} */ (window);
    w.openJobsCentre = vi.fn();
    ROUTES.links();
    ROUTES.transfers(); // the ⇅ panel's transfers (VIEW_ALIASES)
    ROUTES['apps/map']();
    await vi.waitFor(() => {
      expect(tools.openSharedLinks).toHaveBeenCalled();
      expect(w.openJobsCentre).toHaveBeenCalledWith({ tab: 'now', scope: 'mine' });
      expect(tools.openNetworkMap).toHaveBeenCalled();
    });
    ROUTES.jobs();
    expect(w.openJobsCentre).toHaveBeenCalledTimes(2);
    delete w.openJobsCentre;
  });

  it('a tool whose module fails to load is logged, not thrown', async () => {
    tools.openNetworkMap.mockRejectedValueOnce(new Error('offline'));
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await ROUTES['apps/map']();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });

  it("the tools for app managers and Kib's index readers follow the server's rights", () => {
    expect(ROUTE_SCOPES['apps/map']).toEqual(['containers:read', 'containers:manage']);
    expect(canOpen('apps/map', { scopes: ['shares:read'] })).toBe(false);
    expect(canOpen('apps/map', { scopes: ['containers:read'] })).toBe(true);
    expect(canOpen('duplicates', { scopes: ['shares:read', 'shares:user_write'] })).toBe(true);
    expect(canOpen('duplicates', { scopes: [] })).toBe(false);
  });
});
