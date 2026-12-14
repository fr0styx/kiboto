/** setui-a: search finds what code draws, the apps' own settings and the old names of pages, says the
 *  way to each, opens it where it lives, and Start's search finds the same. */
import { describe, it, expect, vi, beforeAll, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => {
  const api = { get: vi.fn(async () => ({})), post: vi.fn(async () => ({})), put: vi.fn(async () => ({})) };
  return { api, default: api };
});
vi.mock('../components/videos/videos-app.js', () => ({ openVideosApp: vi.fn() }));
vi.mock('../components/photos-app/photos-app.js', () => ({ openPhotos: vi.fn() }));

const { KibotoEventBus } = await import('../event-bus.js');
const { DRAWN, AROUND, APP_SETTINGS } = await import('../components/settings-search/settings-extra.js');
const idx = await import('../components/settings-search/settings-index.js');
const spotlight = await import('../components/spotlight.js');
const { APP_VIEW_OPENERS } = await import('../components/dock/apps.js');
const { openVideosApp } = await import('../components/videos/videos-app.js');
const { openPhotos } = await import('../components/photos-app/photos-app.js');

const OWNER = { username: 'sam', role_id: 'superadmin', scopes: ['*'] };
const KID = { username: 'den', role_id: 'kid', scopes: ['shares:read', 'shares:user_write'] };
const find = (q, user = OWNER) =>
  idx.searchSettings(
    q,
    idx.settingsEntries().filter((i) => idx.mayFind(i, user))
  );
const names = (q, user) => find(q, user).map((i) => i.name);

beforeAll(async () => {
  spotlight.initSpotlight();
  await spotlight.loadSpotlightPages();
});
beforeEach(() => KibotoEventBus.emit('session:user', OWNER));
afterEach(() => {
  vi.restoreAllMocks();
  delete (/** @type {any} */ (window).openManagementSection);
  delete (/** @type {any} */ (window).openContainersManager);
});

describe('what code draws is found, with the way to it', () => {
  it('only reports, notices and answers stay out of the index; every other mount names what it holds', () => {
    expect(AROUND.sort()).toEqual([
      'ai-rag-answer-card',
      'ai-rag-structured-card',
      'backup-verdict-mount',
      'kib-status-mount',
      'machine-diag-mount', // read-only inspectors, System › Diagnostics (setui-b)
      'restore-staged-card',
    ]);
    const drawn = new Set(DRAWN.map((d) => d[0]));
    for (const id of ['mgmt-storage-topo-mount', 'kids-rules-mount', 'invites-mount', 'mgmt-pane-hardware-led-slot'])
      expect(drawn.has(id), id).toBe(true);
  });

  it('Scrub, the light bar, invitations and Kib’s folders: found by name, with group › page under them', () => {
    const scrub = find('scrub')[0];
    expect(scrub).toMatchObject({ name: 'Check a pool for damage (scrub)', anchor: '#mgmt-storage-topo-mount' });
    expect(scrub.path.startsWith('Storage')).toBe(true);
    expect(find('light bar').some((i) => i.anchor === '#mgmt-pane-hardware-led-slot')).toBe(true);
    expect(find('invite')[0].path).toMatch(/^People/);
    expect(find('kib can read these folders')[0]?.anchor).toMatch(/^#kib-folders-/); // the heading over the mount
  });

  it('a page’s old name finds its new place', () => {
    expect(names('users')[0]).toBe('People');
    expect(names('remote access')[0]).toBe('Away from home');
    expect(names('general')).toContain('System');
    expect(names('event log')).toContain('Performance');
  });

  it('a result opens its page and waits for the code to draw the card, then highlights it', async () => {
    const scrub = find('scrub')[0];
    const open = vi.fn();
    /** @type {any} */ (window).openManagementWindow = open;
    document.body.innerHTML = `<div id="${scrub.pane}"><div id="mgmt-storage-topo-mount"></div></div>`;
    const done = idx.openSettingsResult(scrub);
    document
      .getElementById('mgmt-storage-topo-mount')
      ?.append(Object.assign(document.createElement('p'), { textContent: 'pool' }));
    const row = await done;
    expect(open).toHaveBeenCalled();
    expect(row?.id).toBe('mgmt-storage-topo-mount');
    expect(row?.classList.contains('sset-hit')).toBe(true);
  });
});

describe('the apps’ own settings', () => {
  it('each app with Settings of its own is found by its name, and says where it opens', () => {
    expect(APP_SETTINGS.map((a) => a[0]).sort()).toEqual(
      ['activity', 'containers', 'drive-health', 'fm', 'kib', 'notif', 'photos', 'videos', 'vm'].sort()
    );
    // the alerts' settings are the Notification Center's own (notifcv-a): found by many names
    for (const q of ['notification settings', 'quiet hours', 'ntfy'])
      expect(
        find(q).some((i) => i.id === 'app|notif'),
        q
      ).toBe(true);
    const photos = find('photo settings').find((i) => i.kind === 'a');
    expect(photos).toMatchObject({ name: 'Photo settings', path: 'Photos › Settings', sub: 'Opens in Photos' });
    expect(find('app center').find((i) => i.kind === 'a')?.name).toBe('App Center settings');
    expect(find('subtitles').some((i) => i.id === 'app|videos')).toBe(true);
    // the machines' and Kib's settings are in their apps now (setui-b): found by name, opened there
    expect(find('virtual machines').find((i) => i.kind === 'a')).toMatchObject({
      path: 'Virtual machines › Settings',
      sub: 'Opens in Virtual machines',
    });
    expect(find('kib').find((i) => i.kind === 'a')?.sub).toBe('Opens in Kib');
    const activity = idx.settingsEntries().find((i) => i.id === 'app|activity');
    expect(activity).toMatchObject({ anchor: '', open: { app: 'activity', view: 'settings' } });
    expect(activity?.path).toBe('Activity › Settings');
  });

  it('opens the app at its Settings, or the page of Settings that holds them', async () => {
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    const at = (id) => /** @type {any} */ (idx.settingsEntries().find((i) => i.id === `app|${id}`));
    expect(await idx.openSettingsResult(at('photos'))).toBeNull();
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'photos', view: 'settings' });
    idx.openSettingsResult(at('fm'));
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'fm', view: 'settings' }); // Files' own Settings (filesui-c)
    idx.openSettingsResult(at('kib'));
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'kib', view: 'settings' });
    idx.openSettingsResult(at('vm'));
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'vm', view: 'settings' });
  });

  it('each app opens at its own Settings view', async () => {
    const cm = vi.fn();
    /** @type {any} */ (window).openContainersManager = cm;
    APP_VIEW_OPENERS.containers.settings();
    expect(cm).toHaveBeenCalledWith({ view: 'settings' });
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    APP_VIEW_OPENERS['drive-health'].settings();
    expect(emit).toHaveBeenCalledWith('modal:smart:open', { view: 'settings' });
    await APP_VIEW_OPENERS.videos.settings();
    expect(openVideosApp).toHaveBeenCalledWith({ settings: true });
    await APP_VIEW_OPENERS.photos.settings();
    expect(openPhotos).toHaveBeenCalledWith({ settings: 'me' });
    const kib = vi.fn();
    /** @type {any} */ (window).openKibWindow = kib;
    APP_VIEW_OPENERS.kib.settings(); // the gear in Kib's window (setui-b)
    expect(kib).toHaveBeenCalledWith('settings');
    delete (/** @type {any} */ (window).openKibWindow);
  });

  it('a kid finds none of the household apps’ settings', () => {
    const kid = idx.settingsEntries().filter((i) => i.kind === 'a' && idx.mayFind(i, KID));
    expect(kid.map((i) => i.id)).not.toContain('app|containers');
    expect(kid.map((i) => i.id)).not.toContain('app|drive-health');
  });
});

describe('Start’s search finds single settings too', () => {
  const settingsOf = (q) => spotlight.spotlightMatches(q).filter((i) => i.category === 'setting');

  it('a single setting, with its way, after the pages; a handful at most, more after ":"', () => {
    const scrub = settingsOf('scrub').find((i) => i.id.startsWith('set:'));
    expect(scrub?.title).toBe('Check a pool for damage (scrub)');
    expect(scrub?.subtitle).toMatch(/^Storage/);
    const all = settingsOf('a');
    const first = all.findIndex((i) => i.id.startsWith('set:'));
    expect(all.slice(first).every((i) => i.id.startsWith('set:'))).toBe(true); // pages, tabs and tasks first
    expect(all.filter((i) => i.id.startsWith('set:')).length).toBeLessThanOrEqual(6);
    expect(settingsOf(':a').filter((i) => i.id.startsWith('set:')).length).toBeGreaterThan(6);
    expect(settingsOf('').filter((i) => i.id.startsWith('set:'))).toEqual([]);
  });

  it('follows the same rights as Settings’ own search, and opens like it', () => {
    expect(settingsOf('app center settings').some((i) => i.id === 'set:app|containers')).toBe(true);
    KibotoEventBus.emit('session:user', KID);
    expect(settingsOf('app center settings').some((i) => i.id === 'set:app|containers')).toBe(false);
    KibotoEventBus.emit('session:user', OWNER);
    const emit = vi.spyOn(KibotoEventBus, 'emit');
    settingsOf('drive health settings')
      .find((i) => i.id === 'set:app|drive-health')
      ?.run();
    expect(emit).toHaveBeenCalledWith('app:open', { id: 'drive-health', view: 'settings' });
  });

  it('speaks the new language after a change of language', async () => {
    const { setLanguage } = await import('../i18n.js');
    await setLanguage('de');
    spotlight.relabelSpotlight();
    expect(settingsOf('scrub').find((i) => i.id.startsWith('set:'))?.title).toBe(
      'Einen Pool auf Schäden prüfen (Scrub)'
    );
    await setLanguage('en');
    spotlight.relabelSpotlight();
  });
});
