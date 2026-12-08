/**
 * "Earlier versions" leaves the Start list (D4) and lives in File Explorer: on the right-click menu
 * of every file and folder, and as the person's own folder with its earlier versions open over it.
 * Start's search still finds it by its old name (and by "previous versions" and "snapshot") and opens
 * File Explorer there; an old pin, desktop shortcut or #/versions does the same. Someone without a
 * private folder is told where earlier versions are now.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));
const toasts = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../toast.js', async (orig) => ({
  .../** @type {any} */ (await orig()),
  showToast: vi.fn((msg, kind) => toasts.push([msg, kind])),
}));
const replies = vi.hoisted(() => ({ mine: /** @type {any} */ ({}) }));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => {
      if (url === '/api/apps/mine') return { apps: [] };
      if (url === '/api/snapshots/mine') return replies.mine;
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
await import('../components/dock/apps.js');

const ADULT = {
  id: 'u4',
  role_id: 'share_user',
  username: 'sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const ADMIN = { id: 'u1', role_id: 'superadmin', username: 'admin', scopes: ['*'], ai: { chat: false } };
const MINE = {
  folder: 'sam',
  path: '/mnt/user/homes/sam',
  snapshots: [{ name: 'homes.sam@auto-20261201-0100', created_at: 1764550800 }],
};

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const names = () => $$('#kb-start-results .kb-start-name').map((n) => n.textContent);
const type = (text) => {
  const input = /** @type {HTMLInputElement} */ ($('#kb-start-search'));
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
HTMLDialogElement.prototype.showModal ||= function () {
  this.setAttribute('open', '');
};
src.setWaitForTests(async () => {});
const w = /** @type {any} */ (window);

let seen = [];
let off = () => {};
beforeEach(() => {
  panel.close();
  src.resetSources();
  localStorage.clear();
  replies.mine = MINE;
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  w.openFileManager = vi.fn();
  toasts.length = 0;
  seen = [];
  off = KibotoEventBus.on('app:open', (d) => seen.push(d)) || (() => {});
});
afterEach(() => {
  off();
  panel.close();
  KibotoEventBus.emit('session:user', null);
  delete w.openFileManager;
});

async function openAs(user) {
  KibotoEventBus.emit('session:user', user);
  await start.toggleStart({ search: true });
  await new Promise((r) => setTimeout(r, 0));
}

/** File Explorer opened at the person's own folder, with its earlier versions over it. */
async function openedAtOwnFolder(times = 1) {
  await vi.waitFor(() => expect(w.openFileManager).toHaveBeenCalledTimes(times));
  expect(w.openFileManager).toHaveBeenLastCalledWith(MINE.path);
  await vi.waitFor(() => expect($('#snapshot-browser')?.hasAttribute('open')).toBe(true));
  expect($('#snapshot-browser-title').textContent).toBe('Earlier versions of your folder');
}

describe('Earlier versions in Start', () => {
  it('is no longer an app of Start: listed for nobody, pinned for no role', () => {
    expect(appById('versions')).toBeNull();
    expect(APPS.map((a) => a.id)).not.toContain('versions');
    for (const user of [ADULT, ADMIN]) {
      const ctx = { user, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false };
      expect(model.visibleApps(APPS, ctx).map((a) => a.id)).not.toContain('versions');
    }
    for (const pins of Object.values(model.DEFAULT_PINS)) expect(pins).not.toContain('versions');
  });

  it('search finds it by its old name and other words, and opens File Explorer at the own folder', async () => {
    await openAs(ADULT);
    expect($('#kb-start [data-key="versions"]')).toBeNull(); // not listed
    for (const words of ['previous versions', 'snapshot']) {
      type(words);
      expect(names(), words).toContain('Earlier versions');
    }
    type('Earlier versions');
    const row = $$('#kb-start-results [role="option"]')[0];
    expect(row.querySelector('.kb-start-name')?.textContent).toBe('Earlier versions');
    expect(row.textContent).toContain('Opens in File Explorer');
    $('#kb-start-search').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(seen).toEqual([{ id: 'fm', view: 'versions' }]);
    await openedAtOwnFolder();
    expect($('#snapshot-browser').textContent).toContain('Right-click it in File Explorer');
  });

  it("an adult's old pin still opens it, from File Explorer now, and the pin is never rewritten", async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'versions', 'management']));
    await openAs(ADULT);
    await vi.waitFor(() => expect($('#kb-start [data-key="versions"]')).not.toBeNull());
    $('#kb-start [data-key="versions"]').click();
    expect(seen).toEqual([{ id: 'fm', view: 'versions' }]);
    await openedAtOwnFolder();
    expect(model.storedPins()).toEqual(['fm', 'versions', 'management']);
  });
});

describe('old shortcuts and links', () => {
  it('a desktop shortcut and #/versions open File Explorer at the own folder', async () => {
    KibotoEventBus.emit('session:user', ADULT);
    launchShortcut({ id: 'start-versions-desktop-icon', app: 'versions' });
    await openedAtOwnFolder();
    /** @type {HTMLDialogElement} */ ($('#snapshot-browser')).close?.();
    $('#snapshot-browser').toggleAttribute('open', false);
    ROUTES.versions();
    await openedAtOwnFolder(2);
    expect(toasts).toEqual([]);
  });

  it('someone without a private folder gets File Explorer as it was, and a word on where versions are', async () => {
    replies.mine = { folder: '', path: '', snapshots: [] };
    KibotoEventBus.emit('session:user', ADMIN);
    ROUTES.versions();
    await vi.waitFor(() => expect(w.openFileManager).toHaveBeenCalledWith(null));
    await vi.waitFor(() => expect($('#snapshot-browser .snap-body')?.textContent).toContain('no private folder'));
    expect($('#snapshot-browser [data-snap-own]')).toBeNull();
  });
});

describe('the words', () => {
  it('are in all five languages and name File Explorer and its menu entry', async () => {
    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const { default: words } = await import(`../locales/${lang}.js`);
      for (const key of ['snap.own_no_folder', 'snap.own_elsewhere']) {
        expect(typeof words[key], `${lang} ${key}`).toBe('string');
        expect(words[key], `${lang} ${key}`).toContain(words['dock.file_manager']);
        expect(words[key], `${lang} ${key}`).toContain(words['fm.versions_menu']);
      }
    }
  });
});
