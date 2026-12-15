/**
 * "Links I shared" leaves the Start list (D4) and lives in File Explorer, under "Shared by me" in its
 * side panel. Start's search still finds it by its old name and opens File Explorer there; an old
 * pin, desktop shortcut or #/links does the same, or says why not to people who make no links.
 * Photos' "stop it under …" words point at File Explorer → Shared by me in every language.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));
const openSharedLinks = vi.hoisted(() => vi.fn());
vi.mock('../components/shared-links.js', () => ({ openSharedLinks }));
const toasts = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../toast.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  showToast: vi.fn((msg, kind) => toasts.push([msg, kind])),
}));
const household = vi.hoisted(() => ({ apps: /** @type {any[]} */ ([]) }));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => {
      if (url === '/api/apps/mine') return { apps: household.apps };
      if (url === '/api/fs/roots') return { roots: [], pools: [], remotes: [], special: [] };
      return {};
    }),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
  return {
    api,
    default: api,
    apiFetch: vi.fn(),
    setSessionUserProvider: vi.fn(),
    auth: { getToken: () => 't', getUser: () => null },
    pageHeaders: () => ({}),
  };
});

const { APPS, appById } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const model = await import('../components/start/start-model.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const src = await import('../components/start/start-sources.js');
const { ROUTES } = await import('../router.js');
const { launchShortcut } = await import('../components/desktop-shortcuts.js');
const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
await import('../components/dock/apps.js');

const ADULT = {
  id: 'u4',
  role_id: 'share_user',
  username: 'sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const KID = { id: 'u3', role_id: 'kid', username: 'kim', scopes: ['shares:read', 'shares:user_write'], ai: {} };
const shared = (name) => ({ name, stack: '', logo: '', state: 'running', url: 'http://[HOST]:1', level: 'open' });

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const type = (text) => {
  const input = /** @type {HTMLInputElement} */ ($('#kb-start-search'));
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});
const w = /** @type {any} */ (window);

let seen = [];
let off = () => {};
beforeEach(() => {
  panel.close();
  src.resetSources();
  localStorage.clear();
  household.apps = [];
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  w.openFileManager = vi.fn();
  openSharedLinks.mockClear();
  toasts.length = 0;
  seen = [];
  off = KibotoEventBus.on('app:open', (d) => seen.push(d)) || (() => {});
});
afterEach(() => {
  off();
  panel.close();
  KibotoEventBus.emit('session:user', null);
  delete w.openFileManager;
  delete w.kibotoUser;
});

async function openAs(user) {
  KibotoEventBus.emit('session:user', user);
  await start.toggleStart({ search: true });
  await new Promise((r) => setTimeout(r, 0));
}

describe('Links I shared in Start', () => {
  it('is no longer an app of Start: listed for nobody', () => {
    expect(appById('links')).toBeNull();
    expect(APPS.map((a) => a.id)).not.toContain('links');
    const ctx = { user: ADULT, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false };
    expect(model.visibleApps(APPS, ctx).map((a) => a.id)).not.toContain('links');
  });

  it('search finds it by its old name and opens Files on the links the person shared', async () => {
    await openAs(ADULT);
    expect($('#kb-start [data-key="links"]')).toBeNull(); // not listed
    type('Links I shared');
    const row = $$('#kb-start-results [role="option"]')[0];
    expect(row.querySelector('.kb-start-name')?.textContent).toBe('Links I shared');
    expect(row.textContent).toContain('Opens in Files');
    type('shared by me');
    expect($$('#kb-start-results .kb-start-name').map((n) => n.textContent)).toContain('Links I shared');
    type('Links I shared');
    $('#kb-start-search').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
    expect(w.openFileManager).toHaveBeenCalled();
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalledTimes(1));
  });

  it('a kid, who makes no links, does not find it', async () => {
    await openAs(KID);
    type('Links I shared');
    expect($$('#kb-start-results .kb-start-name').map((n) => n.textContent)).not.toContain('Links I shared');
  });

  it("an adult's old pin still opens it, from Files now", async () => {
    household.apps = [shared('films'), shared('music')]; // over twelve entries: Pinned shows
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'links', 'management']));
    await openAs(ADULT);
    await vi.waitFor(() => expect($('#kb-start [data-nav="pinned"] [data-key="links"]')).not.toBeNull());
    $('#kb-start [data-nav="pinned"] [data-key="links"]').click();
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalledTimes(1));
    expect(model.storedPins()).toEqual(['fm', 'links', 'management']); // never rewritten
  });
});

describe('old shortcuts and links', () => {
  it('a desktop shortcut and #/links open Files there for an adult', async () => {
    KibotoEventBus.emit('session:user', ADULT);
    launchShortcut({ id: 'start-links-desktop-icon', app: 'links' });
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalledTimes(1));
    ROUTES.links();
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalledTimes(2));
    expect(w.openFileManager).toHaveBeenCalledTimes(2);
    expect(toasts).toEqual([]);
  });

  it('a kid gets a short message instead, and nothing opens', async () => {
    KibotoEventBus.emit('session:user', KID);
    launchShortcut({ id: 'start-links-desktop-icon', app: 'links' });
    const said = 'Links I shared is now in Files. Your account cannot open it there.';
    await vi.waitFor(() => expect(toasts).toEqual([[said, 'info']]));
    expect(w.openFileManager).not.toHaveBeenCalled();
    expect(openSharedLinks).not.toHaveBeenCalled();
  });
});

describe("Files's side panel", () => {
  it('lists the links under "Shared by me" and opens its page there (filescv-d)', () => {
    w.kibotoUser = ADULT;
    document.body.innerHTML = '<div id="tree"><div class="fm-tree-scroll"></div></div>';
    const fm = { currentPath: '/', loadPath: vi.fn() };
    const tree = new FmSidebarTree(fm, document.getElementById('tree'));
    tree.render();
    const place = $('[data-shared-links]');
    expect(place.querySelector('.fm-tree-label')?.textContent).toBe('Shared by me');
    place.click();
    expect(fm.loadPath).toHaveBeenCalledWith('kiboto:shared');
    expect(openSharedLinks).not.toHaveBeenCalled();
  });
});

describe("Photos' words", () => {
  it('send the album link maker to Files → Shared by me, in all five languages', async () => {
    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const { default: words } = await import(`../locales/${lang}.js`);
      const place = words['fm.shared_by_me'];
      expect(typeof place, lang).toBe('string');
      for (const key of ['phs.link_made_days', 'phs.link_made_never']) {
        expect(words[key], `${lang} ${key}`).toContain(place);
        expect(words[key], `${lang} ${key}`).toContain(words['dock.file_manager']);
        expect(words[key], `${lang} ${key}`).not.toContain(words['links.title']);
      }
    }
  });
});
