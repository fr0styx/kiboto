/**
 * Start's search finds views inside an app as results of their own (app-registry.js APP_VIEWS):
 * one opens its app at that view, on the desktop Start, Ctrl/Cmd+K and the phone's All apps. A view
 * is never listed and is not counted among the apps hidden from Start; it is found only by people
 * who may open both the view (the gate the app's own way to it checks) and its app, so nobody is
 * shown a door they cannot open. Once pinned it stays in Pinned.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));
const openSharedLinks = vi.hoisted(() => vi.fn());
vi.mock('../components/shared-links.js', () => ({ openSharedLinks }));
const menus = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../components/app-menu.js', () => ({
  openAppMenu: vi.fn((anchor, opts) => menus.push({ anchor, ...opts })),
  closeAppMenu: vi.fn(),
  desktopMenus: () => true,
}));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => (url === '/api/apps/mine' ? { apps: [] } : {})),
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

const { APPS, APP_GROUPS, APP_VIEWS } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const model = await import('../components/start/start-model.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const phone = await import('../components/start/start-phone.js');
const src = await import('../components/start/start-sources.js');
const spotlight = await import('../components/spotlight.js');
await import('../components/dock/apps.js'); // app:open opens an app at a view

// an adult with every right: every administrator role, guests and children get the compact view
const OWNER = { id: 'u1', role_id: 'share_user', display_name: 'Robin', scopes: ['*'], ai: { chat: true } };
const KID = { id: 'u3', role_id: 'kid', username: 'kim', scopes: ['shares:read', 'shares:user_write'], ai: {} };
const ADULT = {
  id: 'u4',
  role_id: 'share_user',
  username: 'sam',
  scopes: ['shares:read', 'shares:user_write', 'system:view'],
  ai: { chat: false },
};

// a view of File Explorer, gated like its "Links I shared" place (route-access.js links)
const VIEW = {
  id: 'zz-view',
  app: 'fm',
  view: 'shared-links',
  route: 'links',
  title: () => 'Quokka corner',
  keywords: ['marsupial'],
};
// a view inside an app shown only with Advanced on
const ADV_VIEW = { id: 'zz-adv', app: 'containers', view: 'catalog', route: 'apps', title: () => 'Quokka catalog' };

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const settle = () => new Promise((r) => setTimeout(r, 0));
const typeIn = (sel, text) => {
  const input = /** @type {HTMLInputElement} */ ($(sel));
  input.value = text;
  input.dispatchEvent(new Event('input', { bubbles: true }));
};
const options = () => $$('#kb-start-results [role="option"]');
const optionNames = () => options().map((o) => o.querySelector('.kb-start-name')?.textContent?.trim());

spotlight.initSpotlight();
window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});

let seen = [];
let off = () => {};
beforeEach(() => {
  panel.close();
  phone.resetPhoneApps();
  src.resetSources();
  localStorage.clear();
  document.body.innerHTML = '<button id="elsewhere">x</button>';
  APP_VIEWS.push(VIEW);
  seen = [];
  off = KibotoEventBus.on('app:open', (d) => seen.push(d)) || (() => {});
  openSharedLinks.mockClear();
  menus.length = 0;
});
afterEach(() => {
  off();
  panel.close();
  KibotoEventBus.emit('session:user', null);
  APP_VIEWS.splice(APP_VIEWS.indexOf(VIEW), 1); // only the test's own entry: the registry's stay
});

describe('the model: which views a person finds', () => {
  const gate = (user, advanced = true) => ({
    user,
    canOpen,
    hasScope,
    advancedOn: () => advanced,
    hasLcd: () => false,
  });
  const keys = (user, advanced = true) =>
    model.viewItems([VIEW, ADV_VIEW], APPS, gate(user, advanced), () => {}).map((i) => i.key);

  it("a view is found only by people who may open it and its app (the app's own gate)", () => {
    expect(keys(OWNER)).toEqual(['zz-view', 'zz-adv']);
    expect(keys(ADULT)).toEqual(['zz-view']); // App Center needs containers:read
    expect(keys(KID)).toEqual([]); // kids make no links (route-access.js ROUTE_ROLES_OUT)
    expect(keys(OWNER, false)).toEqual(['zz-view']); // App Center is an Advanced app
    expect(model.viewItems([{ ...VIEW, app: 'nothing' }], APPS, gate(OWNER), () => {})).toEqual([]);
    expect(model.viewItems(undefined, APPS, gate(OWNER), () => {})).toEqual([]);
  });

  it('an entry of its own: never listed, says which app it opens in, and opens it at the view', () => {
    const open = vi.fn();
    const [item] = model.viewItems([VIEW], APPS, gate(OWNER), open);
    expect(item).toMatchObject({ key: 'zz-view', kind: 'view', name: 'Quokka corner', listed: false });
    expect(item.sub).toBe('Opens in File Explorer');
    expect(item.label()).toBe('Quokka corner, Opens in File Explorer');
    expect(item.icon).toBe('#i-storage'); // the app's icon when the view has none
    item.open();
    expect(open).toHaveBeenCalledWith('fm', 'shared-links');
  });
});

describe('desktop Start and Ctrl/Cmd+K', () => {
  async function openAs(user) {
    KibotoEventBus.emit('session:user', user);
    await start.toggleStart({ search: true });
    expect(panel.isOpen()).toBe(true);
  }

  it('search finds the view by its name and words; Enter opens its app at that view', async () => {
    await openAs(OWNER);
    typeIn('#kb-start-search', 'quokka');
    expect(optionNames()[0]).toBe('Quokka corner');
    expect(options()[0].textContent).toContain('Opens in File Explorer');
    typeIn('#kb-start-search', 'marsupial');
    expect(optionNames()[0]).toBe('Quokka corner');
    $('#kb-start-search').dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
    // dock/apps.js opens File Explorer at the view: the list of links over its window
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalled());
  });

  it('is never listed, and is not counted among the apps hidden from Start', async () => {
    await openAs(OWNER);
    expect($('#kb-start [data-key="zz-view"]')).toBeNull();
    expect($('#kb-start').textContent).not.toMatch(/hidden from Start/);
  });

  it('a person who may not open the view never finds it', async () => {
    await openAs(KID);
    typeIn('#kb-start-search', 'quokka');
    expect(optionNames()).not.toContain('Quokka corner');
  });

  it('Ctrl/Cmd+K opens the same search', async () => {
    KibotoEventBus.emit('session:user', ADULT);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }));
    await vi.waitFor(() => expect(panel.isOpen()).toBe(true));
    typeIn('#kb-start-search', 'quokka');
    expect(optionNames()[0]).toBe('Quokka corner');
    options()[0].click();
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
  });

  it('pinned from its menu, it shows in Pinned and opens from there', async () => {
    await openAs(OWNER);
    typeIn('#kb-start-search', 'quokka');
    options()[0].dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }));
    const menu = menus[menus.length - 1];
    expect(menu.items.map((i) => i.label)).toContain('Pin to Start');
    menu.items.find((i) => i.label === 'Pin to Start').onClick();
    expect(model.storedPins()).toContain('zz-view');
    typeIn('#kb-start-search', '');
    const tile = $('#kb-start [data-nav="pinned"] [data-key="zz-view"]');
    expect(tile).not.toBeNull();
    tile.click();
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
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
    open: (id, view) => seen.push({ id, view }),
    pinDock: vi.fn(),
    isDockPinned: () => false,
    canPinDock: () => false,
    addToDesktop: vi.fn(),
    toast: vi.fn(),
  });

  async function show(user) {
    document.body.className = 'phone-shell';
    document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
    expect(phone.showPhoneApps($('#phone-launcher'), ctx(user))).toBe(true);
    await settle();
    await settle();
  }

  it('its search finds the view, says where it opens, and a tap opens the app there', async () => {
    await show(OWNER);
    expect($('.phone-all-home [data-key="zz-view"]')).toBeNull(); // not listed
    typeIn('#phone-all-q', 'quokka');
    const row = $('.phone-all-results .phone-all-open[data-key="zz-view"]');
    expect(row).not.toBeNull();
    expect(row.textContent).toContain('Opens in File Explorer');
    row.click();
    expect(seen).toEqual([{ id: 'fm', view: 'shared-links' }]);
  });

  it('not for a person who may not open it', async () => {
    await show(KID);
    typeIn('#phone-all-q', 'quokka');
    expect($('.phone-all-results .phone-all-open[data-key="zz-view"]')).toBeNull();
  });
});

describe('opening an app at a view (dock/apps.js)', () => {
  it("app:open with a view runs the app's opener for it; an unknown view opens the app as usual", async () => {
    const w = /** @type {any} */ (window);
    w.openFileManager = vi.fn();
    KibotoEventBus.emit('app:open', { id: 'fm', view: 'shared-links' });
    expect(w.openFileManager).toHaveBeenCalledTimes(1);
    await vi.waitFor(() => expect(openSharedLinks).toHaveBeenCalledTimes(1));
    KibotoEventBus.emit('app:open', { id: 'fm', view: 'no-such-view' });
    expect(w.openFileManager).toHaveBeenCalledTimes(2);
    expect(openSharedLinks).toHaveBeenCalledTimes(1);
    delete w.openFileManager;
  });
});
