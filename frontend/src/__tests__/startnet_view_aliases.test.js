/**
 * Aliases that carry a view (app-registry.js VIEW_ALIASES): an old app id that is now a view inside
 * another app. A Start pin, a desktop shortcut or a link that still holds the old id opens the new
 * app at that view; when the new home is closed to the person, they read a short message instead,
 * never a pin that silently vanishes or a blank window. Stored pins are never rewritten. Checked on
 * the Start lists of each role, on the desktop and the phone (administrators, kids and guests get
 * the compact grid, without Pinned).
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
// one household app: the checks wait until Start has drawn it (the list arrives after the first draw)
const HOUSEHOLD = Array.from({ length: 1 }, (_, i) => ({
  name: `app${i}`,
  stack: '',
  logo: '',
  category: 'Media',
  tags: [],
  state: 'running',
  url: 'http://[HOST]:8096',
  public_url: '',
  level: 'open',
  can: ['open'],
  in_start: true,
  ask: [],
}));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => (url === '/api/apps/mine' ? { apps: HOUSEHOLD } : {})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
  return {
    api,
    default: api,
    apiFetch: vi.fn(),
    setSessionUserProvider: vi.fn(),
    auth: { getToken: () => 't', getUser: () => null },
  };
});

const registry = await import('../app-registry.js');
const { APPS, APP_GROUPS, APP_VIEWS, VIEW_ALIASES, movedTo } = registry;
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const model = await import('../components/start/start-model.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const phone = await import('../components/start/start-phone.js');
const src = await import('../components/start/start-sources.js');
const { APP_VIEW_OPENERS, canPin } = await import('../components/dock/apps.js');
const { launchShortcut } = await import('../components/desktop-shortcuts.js');

// the system roles (backend/users_db.py DEFAULT_ROLES)
const ROLES = {
  superadmin: ['*'],
  share_user: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  // an adult whose account lacks the right to make links (no shares:user_write): Pinned, but closed
  reader: ['shares:read', 'system:view', 'ai:knowledge:read'],
  kid: ['shares:read', 'shares:user_write'],
  guest: ['shares:read'],
};
const ROLE_OF = { reader: 'share_user' };
const person = (key) => ({
  id: `u-${key}`,
  role_id: ROLE_OF[key] || key,
  username: key,
  scopes: ROLES[key],
  ai: { chat: false },
});
const MAY = ['superadmin', 'share_user']; // who may open the view (route-access.js links)

// an old entry, now a view of File Explorer gated like its links place; its view carries the old id
const OLD = 'zz-old';
const VIEW = { id: OLD, app: 'fm', view: 'zz-quokka', route: 'links', title: () => 'Quokka links' };
const CLOSED = 'Quokka links is now in File Explorer. Your account cannot open it there.';

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const settle = () => new Promise((r) => setTimeout(r, 0));

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});
const w = /** @type {any} */ (window);

let seen = [];
let off = () => {};
beforeEach(() => {
  panel.close();
  phone.resetPhoneApps();
  src.resetSources();
  localStorage.clear();
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  APP_VIEWS.push(VIEW);
  VIEW_ALIASES[OLD] = { app: 'fm', view: 'zz-quokka' };
  APP_VIEW_OPENERS.fm['zz-quokka'] = APP_VIEW_OPENERS.fm['shared-links']; // opens as the links list does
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
  APP_VIEWS.splice(APP_VIEWS.indexOf(VIEW), 1); // only the test's own entry: the registry's stay
  delete VIEW_ALIASES[OLD];
  delete APP_VIEW_OPENERS.fm['zz-quokka'];
  delete w.openFileManager;
});

describe('the alias table', () => {
  it('maps an old id to its new app and view; anything else is no alias', () => {
    expect(movedTo(OLD)).toEqual({ app: 'fm', view: 'zz-quokka' });
    expect(movedTo('fm')).toBeNull();
    expect(movedTo('constructor')).toBeNull();
    expect(movedTo('')).toBeNull();
  });

  it('an old id is never a dock pin (the dock keeps only apps that open from closed)', () => {
    expect(canPin(OLD)).toBe(false);
  });

  it("a view's own id opens it too: Start's Add to desktop stores that id", async () => {
    const only = { id: 'zz-only', app: 'fm', view: 'zz-nowhere', route: 'links', title: () => 'Wombat' };
    APP_VIEWS.push(only);
    expect(movedTo('zz-only')).toEqual({ app: 'fm', view: 'zz-nowhere' });
    KibotoEventBus.emit('session:user', person('share_user'));
    launchShortcut({ id: 'start-zz-only-desktop-icon', app: 'zz-only' });
    expect(w.openFileManager).toHaveBeenCalledTimes(1); // no opener for that view: the app as it is
    APP_VIEWS.splice(APP_VIEWS.indexOf(only), 1);
  });
});

describe('opening an old id (a desktop shortcut, a link, any launcher)', () => {
  it('opens the new app at the view for people who may open it', async () => {
    for (const role of MAY) {
      KibotoEventBus.emit('session:user', person(role));
      openSharedLinks.mockClear();
      launchShortcut({ id: `start-${OLD}-desktop-icon`, app: OLD });
      await vi.waitFor(() => expect(openSharedLinks, role).toHaveBeenCalledTimes(1));
    }
    expect(w.openFileManager).toHaveBeenCalledTimes(2);
    expect(toasts).toEqual([]);
  });

  it('says why to people who may not, and opens nothing', async () => {
    for (const role of ['kid', 'guest']) {
      KibotoEventBus.emit('session:user', person(role));
      toasts.length = 0;
      launchShortcut({ id: `start-${OLD}-desktop-icon`, app: OLD });
      await vi.waitFor(() => expect(toasts, role).toEqual([[CLOSED, 'info']]));
    }
    expect(w.openFileManager).not.toHaveBeenCalled();
    expect(openSharedLinks).not.toHaveBeenCalled();
  });

  it('a view asked for directly is checked the same way', async () => {
    KibotoEventBus.emit('session:user', person('guest'));
    KibotoEventBus.emit('app:open', { id: 'fm', view: 'zz-quokka' });
    await vi.waitFor(() => expect(toasts).toEqual([[CLOSED, 'info']]));
    expect(w.openFileManager).not.toHaveBeenCalled();
  });

  it('an alias whose view has no entry opens the app as it is, when it is open to the person', async () => {
    VIEW_ALIASES['zz-gone'] = { app: 'fm', view: 'nowhere' };
    KibotoEventBus.emit('session:user', person('kid'));
    KibotoEventBus.emit('app:open', { id: 'zz-gone' });
    expect(w.openFileManager).toHaveBeenCalledTimes(1); // File Explorer is open to everyone
    delete VIEW_ALIASES['zz-gone'];
  });
});

describe('Start pins of the old id, per role', () => {
  async function openAs(role) {
    KibotoEventBus.emit('session:user', person(role));
    await start.toggleStart({ search: false });
    await vi.waitFor(() => expect($(`#kb-start [data-key="docker:app0"]`)).not.toBeNull());
  }
  const pinnedTile = (key) => $(`#kb-start [data-nav="pinned"] [data-key="${key}"]`);

  it('stays in Pinned for every role that has Pinned: it opens the new home, or says why it cannot', async () => {
    for (const role of Object.keys(ROLES)) {
      localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', OLD]));
      panel.close();
      toasts.length = 0;
      seen = [];
      await openAs(role);
      if (model.compactFor(person(role).role_id)) {
        // administrator roles, guests and children: one A–Z grid, no Pinned; the old id is no entry of it
        expect($('#kb-start [data-nav="pinned"]'), role).toBeNull();
        expect($(`#kb-start [data-key="${OLD}"]`), role).toBeNull();
        expect(JSON.parse(localStorage.getItem(model.PINS_STORE) || '[]'), role).toEqual(['fm', OLD]);
        continue;
      }
      const tile = pinnedTile(OLD);
      expect(tile, role).not.toBeNull();
      expect(tile.textContent).toContain('Quokka links');
      tile.click();
      if (MAY.includes(role)) {
        expect(seen, role).toEqual([{ id: 'fm', view: 'zz-quokka' }]);
        expect(toasts, role).toEqual([]);
      } else {
        expect(seen, role).toEqual([]); // nothing opens
        expect(toasts, role).toEqual([[CLOSED, 'info']]);
        expect(tile.getAttribute('aria-label')).toBe(`Quokka links, ${CLOSED}`);
      }
      // the stored pins are the person's own, unchanged
      expect(JSON.parse(localStorage.getItem(model.PINS_STORE) || '[]'), role).toEqual(['fm', OLD]);
    }
  });

  it('search never offers the closed one, and lists the open one only in search', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', OLD]));
    await openAs('guest');
    const input = /** @type {HTMLInputElement} */ ($('#kb-start-search'));
    input.value = 'quokka';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    expect($('#kb-start-results').textContent).not.toContain('Quokka links');
  });

  it('a pin can still be taken out from its menu', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', OLD]));
    await openAs('kid');
    const visible = new Set(['fm', OLD]);
    expect(model.isPinned(OLD, 'kid', visible)).toBe(true);
    model.setPinned(OLD, false, 'kid', visible);
    expect(model.storedPins()).toEqual(['fm']);
  });
});

describe("the phone's Pinned", () => {
  const ctx = (user) => ({
    button: null,
    apps: APPS,
    views: APP_VIEWS,
    aliases: VIEW_ALIASES,
    groups: APP_GROUPS,
    user: () => user,
    canOpen,
    hasScope,
    advancedOn: () => true,
    hasLcd: () => false,
    open: (id, view) => seen.push({ id, view }),
    pinDock: vi.fn(),
    isDockPinned: () => false,
    canPinDock: () => false,
    addToDesktop: vi.fn(),
    toast: (msg, kind) => toasts.push([msg, kind]),
  });
  async function show(role) {
    document.body.className = 'phone-shell';
    document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
    expect(phone.showPhoneApps($('#phone-launcher'), ctx(person(role)))).toBe(true);
    await vi.waitFor(() => expect($('.phone-all-open[data-key="docker:app0"]')).not.toBeNull());
    await settle();
  }
  const row = (key) => $(`.phone-all-home [data-nav="pinned"] .phone-all-open[data-key="${key}"]`);

  it('an adult opens the new home from the old pin; one without the links right reads why not; a kid has no Pinned', async () => {
    localStorage.setItem(model.PINS_STORE, JSON.stringify(['fm', OLD]));
    await show('share_user');
    row(OLD).click();
    expect(seen).toEqual([{ id: 'fm', view: 'zz-quokka' }]);
    phone.resetPhoneApps();
    src.resetSources();
    seen = [];
    await show('reader');
    row(OLD).click();
    expect(seen).toEqual([]);
    expect(toasts).toEqual([[CLOSED, 'info']]);
    phone.resetPhoneApps();
    src.resetSources();
    await show('kid');
    expect($('.phone-all').classList.contains('phone-all-compact')).toBe(true);
    expect($('.phone-all-home [data-nav="pinned"]')).toBeNull();
    expect(JSON.parse(localStorage.getItem(model.PINS_STORE) || '[]')).toEqual(['fm', OLD]);
  });
});

describe("Settings' default pins per role (start-defaults.js)", () => {
  it("an old id among a role's pins is named by its view, and shown only to roles that may open it", async () => {
    const { api } = await import('../api.js');
    const editor = await import('../components/start/start-defaults.js');
    editor.resetStartDefaultsForTests();
    const role = (id, name) => ({ id, name, scopes: ROLES[id], kib: false, pins: ['fm', OLD] });
    vi.mocked(api.get).mockImplementation(async (url) =>
      url === '/api/start/defaults'
        ? { role: 'superadmin', pins: null, max: 24, roles: [role('share_user', 'ShareUser'), role('kid', 'Kid')] }
        : { apps: [] }
    );
    document.body.innerHTML =
      '<div id="mgmt-pane-dock"><div class="mgmt-detail-body"><div class="dck-col"></div></div></div>';
    await editor.mountStartDefaults($('#mgmt-pane-dock'), {
      apps: APPS,
      views: APP_VIEWS,
      groups: APP_GROUPS,
      canOpen,
      hasScope,
      hasLcd: () => false,
      toast: vi.fn(),
    });
    await settle();
    const names = (sel) => Array.from(document.querySelectorAll(sel), (n) => n.textContent);
    expect(names('.stdef-row .stdef-name')).toEqual(['File Explorer', 'Quokka links']);
    expect(names('.stdef-preview .stdef-name')).toEqual(['File Explorer', 'Quokka links']);
    const sel = /** @type {HTMLSelectElement} */ ($('#stdef-role'));
    sel.value = 'kid';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    expect(names('.stdef-preview .stdef-name')).toEqual(['File Explorer']);
    expect($('#stdef-card').textContent).toContain('Not shown, because this role cannot open them: Quokka links');
    editor.resetStartDefaultsForTests();
  });

  it('the model names the closed entries by the view, never search entries', () => {
    const aliases = { [OLD]: VIEW_ALIASES[OLD] };
    const items = model.closedAliasItems(aliases, APP_VIEWS, APPS, new Set(), () => {});
    expect(items.map((i) => [i.key, i.name, i.listed, i.closed])).toEqual([[OLD, 'Quokka links', false, true]]);
    expect(model.closedAliasItems(aliases, APP_VIEWS, APPS, new Set([OLD]), () => {})).toEqual([]);
    const bare = model.closedAliasItems({ 'zz-bare': { app: 'nothing', view: 'x' } }, [], APPS, new Set(), () => {});
    expect(bare[0]).toMatchObject({ key: 'zz-bare', name: 'zz-bare', icon: '#i-grid', group: 'tools' });
  });
});
