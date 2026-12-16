/**
 * One name per app in every launcher (Start menu stage 1d): the desktop icon, the dock, the phone
 * tile and Spotlight all say the registry's name. The containers window and the catalog are App
 * Center; Settings' old "Activity" page is Performance (the Activity app keeps its name); the phone's
 * General tile and the installed app's Settings shortcut open what they say.
 */
import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, vi, afterEach } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));

const { APPS, appById } = await import('../app-registry.js');
const { KNOWN_APPS } = await import('../components/dock/apps.js');
const { ROUTES } = await import('../router.js');
const { ROUTE_SCOPES } = await import('../route-access.js');
const { TILES } = await import('../components/phone-shell.js');
const { PAGES } = await import('../components/spotlight-pages.js');
const { APP_ROWS } = await import('../components/management/apps-page.js');
const { SYSTEM_SHORTCUTS, createShortcutElement } = await import('../components/desktop-shortcuts.js');
const { t, setLanguage } = await import('../i18n.js');

const SRC = path.resolve(__dirname, '..');
const INDEX = fs.readFileSync(path.resolve(SRC, '../index.html'), 'utf8');
const SETTINGS = fs.readFileSync(path.join(SRC, 'windows/management-window.html'), 'utf8');
const MANIFEST = JSON.parse(fs.readFileSync(path.resolve(SRC, '../public/manifest.json'), 'utf8'));

/** The translation key of a desktop icon's label. */
function desktopLabelKey(iconId) {
  const at = INDEX.indexOf(`id="${iconId}"`);
  return /<span class="icon-text" data-i18n="([a-z_.]+)">/.exec(INDEX.slice(at))?.[1] || '';
}

afterEach(async () => {
  await setLanguage('en');
});

describe('one name per app', () => {
  it.each(['en', 'de'])('the desktop, the dock, the phone and the registry agree (%s)', async (lang) => {
    await setLanguage(lang);
    for (const app of APPS) {
      const name = app.title();
      if (app.desktopIconId) expect(t(desktopLabelKey(app.desktopIconId)), app.id).toBe(name);
      if (KNOWN_APPS[app.id]) expect(KNOWN_APPS[app.id].getTitle(), app.id).toBe(name);
      const tile = TILES().find(([route]) => route === app.route);
      if (tile) expect(tile[1], app.id).toBe(name);
    }
  });

  it('the containers window and the catalog are one app: Apps', async () => {
    expect(appById('containers')?.title()).toBe('Apps');
    expect(appById('catalog')).toBeNull();
    expect(appById('containers')?.keywords).toEqual(
      expect.arrayContaining(['app center', 'catalog', 'store', 'install'])
    );
    expect(SETTINGS).not.toMatch(/>App catalog</); // Settings' Overview no longer has an Apps tile (setui-a)
    expect(t('apv.title', 'Apps')).toBe('Apps');
    await setLanguage('de');
    expect(t('dock.containers', 'Apps')).toBe('Apps');
    expect(appById('containers')?.subtitle?.()).toBe('Ihre Apps und der Katalog mit Apps zum Installieren');
  });

  it('the front panel is called Front Panel, and Kib is "Kib": "Ask Kib" is the chat inside its window', async () => {
    expect(appById('console')?.title()).toBe('Front Panel');
    expect(appById('kib')?.title()).toBe('Kib');
    expect(t('ai.tab_chat', 'Ask Kib')).toBe('Ask Kib');
    await setLanguage('de');
    expect(appById('kib')?.title()).toBe('Kib');
    expect(t('ai.tab_chat', 'Ask Kib')).toBe('Kib fragen'); // German without the du form ("Frag Kib")
    expect(appById('console')?.title()).toBe('Vorderseite');
  });

  it('renamed apps keep their old English names in search keywords', () => {
    const expected = [
      ['recycle', 'Trash', 'recycle bin'],
      ['videos', 'Cinema', 'videos'],
      ['containers', 'Apps', 'app center'],
      ['myapps', 'My Apps', null],
      ['netmap', 'App Network', 'container network map'],
      ['vm', 'Machines', 'virtual machines'],
      ['activity', 'History', 'activity'],
      ['jobs', 'Tasks', 'jobs'],
      ['console', 'Front Panel', 'front panel'],
      ['notif', 'Notifications', 'notification center'],
    ];
    for (const [id, title, oldKw] of expected) {
      const entry = appById(id);
      expect(entry?.title(), id).toBe(title);
      if (oldKw) expect(entry?.keywords, id).toContain(oldKw);
    }
  });
});

describe('Performance (the old Activity page) and Activity (the app)', () => {
  it('Settings, the phone and Spotlight call the page Performance; the app stays Activity', async () => {
    expect(SETTINGS).not.toContain('data-i18n="mgmt.sidebar_activity">Performance<'); // its row on Apps (setui-b)
    expect(APP_ROWS.find((r) => r.id === 'performance')?.name()).toBe('Performance');
    expect(t('mgmt.activity_title', 'Performance')).toBe('Performance'); // the window's heading on that page
    expect(TILES().find(([route]) => route === 'performance')?.[1]).toBe('Performance');
    const page = PAGES.find(([route]) => route === 'performance');
    expect(page?.[2]).toBe('Performance');
    expect(page?.[4]).toMatch(/\bactivity\b.*\bslow\b/); // the old name and the household's word still find it
    expect(appById('activity')?.title()).toBe('History');
    await setLanguage('fr');
    expect(t('mgmt.sidebar_activity', 'Performance')).toBe('Performances');
    expect(appById('activity')?.title()).toBe('Historique');
  });

  it('#/activity opens the Activity app, which every person may open; #/performance opens Performance', async () => {
    const { KibotoEventBus } = await import('../event-bus.js');
    const opened = vi.spyOn(KibotoEventBus, 'emit').mockImplementation(() => {});
    const w = /** @type {any} */ (window);
    w.openManagementSection = vi.fn();
    ROUTES.activity();
    expect(opened).toHaveBeenCalledWith('app:open', { id: 'activity' });
    expect(w.openManagementSection).not.toHaveBeenCalled();
    ROUTES.performance();
    expect(w.openManagementSection.mock.calls).toEqual([['mgmt-sec-activity']]);
    expect(ROUTE_SCOPES.activity).toBeUndefined(); // My activity is everyone's
    expect(ROUTE_SCOPES.performance).toEqual(['logs:read']);
    expect(APP_ROWS.find((r) => r.id === 'performance')?.route).toBe('performance'); // Apps' row, not the sidebar
    opened.mockRestore();
    delete w.openManagementSection;
  });

  it("a desktop shortcut saved under an older name shows the place's name today", () => {
    const saved = { ...SYSTEM_SHORTCUTS.find((s) => s.id === 'activity-desktop-icon'), name: 'Activity Monitor' };
    const el = createShortcutElement(saved);
    expect(el.querySelector('.icon-text')?.textContent).toBe('Performance');
    expect(el.title).toBe('Performance');
    const own = createShortcutElement({ id: 'my-link', type: 'url', name: 'Recipes', url: 'https://example.com' });
    expect(own.querySelector('.icon-text')?.textContent).toBe('Recipes'); // a person's own shortcut keeps theirs
  });
});

describe('what the General tile and the Settings shortcut open', () => {
  it("the phone's General tile opens General, not Security", () => {
    const tile = TILES().find(([, name]) => name === 'General');
    expect(tile?.[0]).toBe('general');
    const w = /** @type {any} */ (window);
    w.openManagementSection = vi.fn();
    ROUTES[tile?.[0] || '']();
    expect(w.openManagementSection).toHaveBeenCalledWith('mgmt-pane-about');
    delete w.openManagementSection;
  });

  it("the installed app's shortcuts each open a place everyone may open; Settings opens Settings' home", () => {
    for (const s of MANIFEST.shortcuts) {
      const route = /^\/#\/(.+)$/.exec(s.url)?.[1] || '';
      expect(ROUTES, s.url).toHaveProperty([route]);
      if (route !== 'drives') expect(ROUTE_SCOPES[route], s.url).toBeUndefined();
      // and says the app's one name (the manifest is English only)
      const app = APPS.find((a) => a.route === route);
      if (app) expect(s.name, s.url).toBe(app.title());
    }
    expect(MANIFEST.shortcuts.find((s) => s.name === 'Settings')?.url).toBe('/#/overview');
  });
});
