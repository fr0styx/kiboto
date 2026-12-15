/**
 * "Duplicate files" leaves the Start list (D3) and lives in File Explorer as Free up space. Start's
 * search (and the phone's All apps) still finds it by "duplicate files", "duplicates" and "free up
 * space" and opens File Explorer with Free up space over it; an old pin, a desktop shortcut,
 * #/duplicates, Storage's "Find duplicates" and Kib's button go the same way.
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
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => {
      if (url === '/api/apps/mine') return { apps: [] };
      if (url.startsWith('/api/fs/duplicates')) return { running: false, job_id: null, result: null };
      if (url === '/api/fs/roots') return { roots: [], pools: [], remotes: [], special: [] };
      if (url.startsWith('/api/storage/analysis/'))
        return { running: false, result: { files: 1, bytes: 1, scanned_at: 1, folders: [], largest: [], kinds: {} } };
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

const { APPS, appById, movedTo } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const model = await import('../components/start/start-model.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const src = await import('../components/start/start-sources.js');
const { ROUTES } = await import('../router.js');
const { launchShortcut } = await import('../components/desktop-shortcuts.js');
const fsp = await import('../components/fm-free-space.js');
await import('../components/dock/apps.js');

const ADULT = {
  id: 'u4',
  role_id: 'share_user',
  username: 'sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};
const GUEST = { id: 'u9', role_id: 'guest', username: 'visitor', scopes: ['shares:read'], ai: { chat: false } };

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
  fsp._reset();
  localStorage.clear();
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

/** File Explorer opened, with Free up space over it. */
async function freeSpaceOpen(times = 1) {
  await vi.waitFor(() => expect(w.openFileManager).toHaveBeenCalledTimes(times));
  await vi.waitFor(() => expect($('#fm-free-space')?.classList.contains('open')).toBe(true));
}

describe('Duplicate files in Start', () => {
  it('is no longer an app of Start: listed for nobody, pinned for no role', () => {
    expect(appById('duplicates')).toBeNull();
    expect(movedTo('duplicates')).toEqual({ app: 'fm', view: 'free-space' });
    const ctx = { user: ADULT, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false };
    expect(model.visibleApps(APPS, ctx).map((a) => a.id)).not.toContain('duplicates');
    for (const pins of Object.values(model.DEFAULT_PINS)) expect(pins).not.toContain('duplicates');
  });

  it('search finds it by its old names and opens Files with Free up space', async () => {
    await openAs(ADULT);
    for (const words of ['duplicate files', 'duplicates', 'free up space']) {
      type(words);
      expect(names(), words).toContain('Free up space');
    }
    const row = $$('#kb-start-results [role="option"]')[0];
    expect(row.textContent).toContain('Opens in Files');
    $('#kb-start-search').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(seen).toEqual([{ id: 'fm', view: 'free-space' }]);
    await freeSpaceOpen();
  });

  it('a guest, who could move no copy, does not find it', async () => {
    await openAs(GUEST);
    type('duplicates');
    expect(names()).not.toContain('Free up space');
  });

  it('an old pin still opens it, from Files now, and the pin is never rewritten', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'duplicates']));
    await openAs(ADULT);
    await vi.waitFor(() => expect($('#kb-start [data-key="duplicates"]')).not.toBeNull());
    $('#kb-start [data-key="duplicates"]').click();
    await freeSpaceOpen();
    expect(model.storedPins()).toEqual(['fm', 'duplicates']);
  });
});

describe('the other ways in', () => {
  it('a desktop shortcut and #/duplicates open Files with Free up space', async () => {
    KibotoEventBus.emit('session:user', ADULT);
    launchShortcut({ id: 'start-duplicates-desktop-icon', app: 'duplicates' });
    await freeSpaceOpen();
    $('#fm-free-space').classList.remove('open');
    ROUTES.duplicates();
    await freeSpaceOpen(2);
    expect(toasts).toEqual([]);
  });

  it("Storage's Find duplicates opens the same place", async () => {
    KibotoEventBus.emit('session:user', ADULT);
    const { openDiagTool } = await import('../components/management/diag-tools.js');
    await openDiagTool('space', { share: 'media', root: '/mnt/user/media' }); // its side sheet (setcv-d)
    await vi.waitFor(() => expect($('[data-space-dups]')).not.toBeNull());
    $('[data-space-dups]').click();
    await vi.waitFor(() => expect(seen).toContainEqual({ id: 'duplicates' }));
    await freeSpaceOpen();
  });

  it("Kib's search has a Free up space button that opens it", async () => {
    const { installFreeSpaceButton } = await import('../components/management/search-filters-fold.js');
    document.body.innerHTML = '<div><select id="ai-search-sort-select"></select></div><div id="ai-doc-filters"></div>';
    const open = vi.fn();
    const btn = installFreeSpaceButton(document, open);
    expect(btn?.textContent).toBe('Free up space');
    expect(installFreeSpaceButton(document, open)).toBeNull(); // once
    btn?.click();
    expect(open).toHaveBeenCalledTimes(1);
  });
});
