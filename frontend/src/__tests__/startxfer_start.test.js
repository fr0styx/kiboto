/**
 * Transfers leaves the Start list (D1): the copies and uploads live in the top bar's ⇅ panel (Jobs).
 * Start's search on the desktop and the phone's All apps still find "Transfers" by name and open the
 * panel on the person's own running work; an old pin, desktop shortcut or #/transfers does the same,
 * or says why not to an account that cannot list transfers.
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
const household = vi.hoisted(() => ({ apps: /** @type {any[]} */ ([]) }));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => (url === '/api/apps/mine' ? { apps: household.apps } : {})),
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

const { APPS, APP_GROUPS, APP_VIEWS, appById } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const model = await import('../components/start/start-model.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const phone = await import('../components/start/start-phone.js');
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
// an account that may list no transfers (backend/api/files/tasks.py: shares, storage or system read)
const NOBODY = { id: 'u9', role_id: 'custom', username: 'ana', scopes: ['vms:read'], ai: {} };
const shared = (name) => ({ name, stack: '', logo: '', state: 'running', url: 'http://[HOST]:1', level: 'open' });

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const type = (sel, text) => {
  const input = /** @type {HTMLInputElement} */ ($(sel));
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const settle = () => new Promise((r) => setTimeout(r, 0));
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});
const w = /** @type {any} */ (window);
const PANEL = { tab: 'now', scope: 'mine' };

let seen = [];
let off = () => {};
beforeEach(() => {
  panel.close();
  phone.resetPhoneApps();
  src.resetSources();
  localStorage.clear();
  household.apps = [];
  document.body.className = '';
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  w.openJobsCentre = vi.fn();
  toasts.length = 0;
  seen = [];
  off = KibotoEventBus.on('app:open', (d) => seen.push(d)) || (() => {});
});
afterEach(() => {
  off();
  panel.close();
  KibotoEventBus.emit('session:user', null);
  delete w.openJobsCentre;
});

async function openAs(user) {
  KibotoEventBus.emit('session:user', user);
  await start.toggleStart({ search: true });
  await settle();
}

describe('Transfers in Start', () => {
  it('is no longer an app of Start: listed for nobody', () => {
    expect(appById('transfers')).toBeNull();
    expect(APPS.map((a) => a.id)).not.toContain('transfers');
    const ctx = { user: ADULT, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false };
    expect(model.visibleApps(APPS, ctx).map((a) => a.id)).not.toContain('transfers');
  });

  it('search finds it by name and opens the ⇅ panel on the person’s own running work', async () => {
    await openAs(ADULT);
    expect($('#kb-start [data-key="transfers"]')).toBeNull(); // not listed
    type('#kb-start-search', 'Transfers');
    const row = $$('#kb-start-results [role="option"]')[0];
    expect(row.querySelector('.kb-start-name')?.textContent).toBe('Transfers');
    expect(row.textContent).toContain('Opens in Jobs');
    type('#kb-start-search', 'uploads');
    expect($$('#kb-start-results .kb-start-name').map((n) => n.textContent)).toContain('Transfers');
    type('#kb-start-search', 'Transfers');
    $('#kb-start-search').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(seen).toEqual([{ id: 'jobs', view: 'transfers' }]);
    expect(w.openJobsCentre).toHaveBeenCalledWith(PANEL);
  });

  it('an account that lists no transfers does not find it', async () => {
    await openAs(NOBODY);
    type('#kb-start-search', 'Transfers');
    expect($$('#kb-start-results .kb-start-name').map((n) => n.textContent)).not.toContain('Transfers');
  });

  it("an adult's old pin still opens it, in the ⇅ panel now", async () => {
    household.apps = [shared('films'), shared('music')]; // enough entries for Pinned
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', 'transfers', 'management']));
    await openAs(ADULT);
    await vi.waitFor(() => expect($('#kb-start [data-nav="pinned"] [data-key="transfers"]')).not.toBeNull());
    $('#kb-start [data-nav="pinned"] [data-key="transfers"]').click();
    expect(seen).toEqual([{ id: 'jobs', view: 'transfers' }]);
    expect(w.openJobsCentre).toHaveBeenCalledWith(PANEL);
    expect(model.storedPins()).toEqual(['fm', 'transfers', 'management']); // never rewritten
  });
});

describe("the phone's All apps", () => {
  const ctx = (user) => ({
    button: null,
    apps: APPS,
    views: APP_VIEWS,
    groups: APP_GROUPS,
    user: () => user,
    canOpen,
    hasScope,
    advancedOn: () => true,
    hasLcd: () => false,
    open: (id, view) => KibotoEventBus.emit('app:open', { id, view }),
    pinDock: vi.fn(),
    isDockPinned: () => false,
    canPinDock: () => false,
    addToDesktop: vi.fn(),
    toast: vi.fn(),
  });

  it('its search finds Transfers and a tap opens the ⇅ panel', async () => {
    document.body.className = 'phone-shell';
    document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
    KibotoEventBus.emit('session:user', ADULT);
    expect(phone.showPhoneApps($('#phone-launcher'), ctx(ADULT))).toBe(true);
    await settle();
    await settle();
    expect($('.phone-all-home [data-key="transfers"]')).toBeNull(); // not listed
    type('#phone-all-q', 'transfers');
    const row = $('.phone-all-results .phone-all-open[data-key="transfers"]');
    expect(row?.textContent).toContain('Opens in Jobs');
    row.click();
    expect(seen).toEqual([{ id: 'jobs', view: 'transfers' }]);
    expect(w.openJobsCentre).toHaveBeenCalledWith(PANEL);
  });
});

describe('old shortcuts and links', () => {
  it('a desktop shortcut and #/transfers open the ⇅ panel', async () => {
    KibotoEventBus.emit('session:user', ADULT);
    launchShortcut({ id: 'start-transfers-desktop-icon', app: 'transfers' });
    expect(w.openJobsCentre).toHaveBeenCalledTimes(1);
    ROUTES.transfers();
    expect(w.openJobsCentre).toHaveBeenCalledTimes(2);
    expect(w.openJobsCentre).toHaveBeenLastCalledWith(PANEL);
    expect(toasts).toEqual([]);
  });

  it('an account that lists no transfers gets a short message instead, and nothing opens', async () => {
    KibotoEventBus.emit('session:user', NOBODY);
    ROUTES.transfers();
    const said = 'Transfers is now in Jobs. Your account cannot open it there.';
    await vi.waitFor(() => expect(toasts).toEqual([[said, 'info']]));
    expect(w.openJobsCentre).not.toHaveBeenCalled();
  });
});
