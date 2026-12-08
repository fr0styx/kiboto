/**
 * Start's compact view (one A–Z list: no Pinned, no groups, no Start options) goes by the person's
 * role, not by how many entries they can open (start-model.js compactFor). Guests, children and
 * every administrator role get it however many entries they have; an adult or an auditor keeps
 * Pinned and the groups switch however few. Checked on the desktop panel and on the phone's All apps page.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';

vi.mock('../components/dock/console-window.js', () => ({ openConsoleWindow: vi.fn() }));
vi.mock('../components/dock/window-drag.js', () => ({ bringToFront: vi.fn() }));
vi.mock('../components/dock/dock-manager.js', () => ({
  DockManager: { windows: {}, register: vi.fn(), restore: vi.fn(), pinApp: vi.fn(), togglePin: vi.fn() },
}));
const household = vi.hoisted(() => /** @type {any[]} */ ([]));
vi.mock('../api.js', () => {
  const api = {
    get: vi.fn(async (/** @type {string} */ url) => (url === '/api/apps/mine' ? { apps: household } : {})),
    post: vi.fn(async () => ({})),
    put: vi.fn(async () => ({})),
  };
  return { api, default: api, auth: { getToken: () => 't', getUser: () => null } };
});

const { APPS, APP_GROUPS, APP_VIEWS, VIEW_ALIASES } = await import('../app-registry.js');
const { canOpen, hasScope } = await import('../route-access.js');
const { KibotoEventBus } = await import('../event-bus.js');
const start = await import('../components/start/start-button.js');
const panel = await import('../components/start/start-panel.js');
const phone = await import('../components/start/start-phone.js');
const src = await import('../components/start/start-sources.js');

// the system roles (backend/users_db.py DEFAULT_ROLES); 'admin' is the older name of superadmin
const ROLES = {
  superadmin: ['*'],
  admin: ['*'],
  storage_admin: ['storage:*', 'shares:*', 'hardware:read', 'backup:read', 'system:view', 'logs:read'],
  app_operator: ['containers:*', 'system:view', 'logs:read', 'ai:knowledge:read'],
  backup_operator: ['backup:*', 'storage:read', 'shares:read', 'system:view', 'logs:read', 'ai:knowledge:read'],
  share_user: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  auditor: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read'],
  kid: ['shares:read', 'shares:user_write'],
  guest: ['shares:read'],
};
const COMPACT = ['guest', 'kid', 'superadmin', 'admin', 'storage_admin', 'app_operator', 'backup_operator'];
const FULL = ['share_user', 'auditor']; // adults, and read-only monitoring
const person = (role) => ({ id: `u-${role}`, role_id: role, username: role, scopes: ROLES[role], ai: { chat: false } });
const app = (i) => ({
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
});
/** Gives the household `n` apps open to everyone. */
const householdOf = (n) => household.splice(0, household.length, ...Array.from({ length: n }, (_, i) => app(i)));

const $ = (s) => /** @type {HTMLElement} */ (document.querySelector(s));
const $$ = (s) => Array.from(document.querySelectorAll(s));
const settle = () => new Promise((r) => setTimeout(r, 0));

window.matchMedia = (q) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} });
src.setWaitForTests(async () => {});

beforeEach(() => {
  panel.close();
  phone.resetPhoneApps();
  src.resetSources();
  localStorage.clear();
  document.body.className = '';
  document.body.innerHTML = '<button id="elsewhere">x</button>';
});
afterEach(() => {
  panel.close();
  phone.resetPhoneApps();
  KibotoEventBus.emit('session:user', null);
  householdOf(0);
});

async function openDesktop(role) {
  KibotoEventBus.emit('session:user', person(role));
  await start.toggleStart({ search: false });
  await vi.waitFor(() => expect($('#kb-start [data-key="docker:app0"]')).not.toBeNull());
}

async function openPhone(role) {
  document.body.className = 'phone-shell';
  document.body.innerHTML = '<div id="phone-launcher" class="phone-launcher" data-view="all"></div>';
  const ctx = {
    button: null,
    apps: APPS,
    views: APP_VIEWS,
    aliases: VIEW_ALIASES,
    groups: APP_GROUPS,
    user: () => person(role),
    canOpen,
    hasScope,
    advancedOn: () => true,
    hasLcd: () => false,
    open: vi.fn(),
    pinDock: vi.fn(),
    isDockPinned: () => false,
    canPinDock: () => false,
    addToDesktop: vi.fn(),
    toast: vi.fn(),
  };
  expect(phone.showPhoneApps($('#phone-launcher'), ctx)).toBe(true);
  await vi.waitFor(() => expect($('.phone-all-open[data-key="docker:app0"]')).not.toBeNull());
  await settle();
}

describe('the desktop panel', () => {
  it('an adult with twelve entries or fewer, and an auditor, keep Pinned, the groups switch and Start options', async () => {
    householdOf(1);
    for (const role of FULL) {
      panel.close();
      await openDesktop(role);
      if (role === 'share_user') expect($$('[data-nav="all"] .kb-start-tile').length).toBeLessThanOrEqual(12);
      expect($('#kb-start').classList.contains('kb-start-compact'), role).toBe(false);
      expect($('[data-nav="pinned"]'), role).not.toBeNull();
      expect($('.kb-start-view'), role).not.toBeNull();
      expect($('.kb-start-opts'), role).not.toBeNull();
    }
  });

  it('a guest, a child and every administrator role with more than twelve entries get the compact grid', async () => {
    householdOf(14);
    for (const role of COMPACT) {
      panel.close();
      await openDesktop(role);
      expect($$('#kb-start .kb-start-tile').length, role).toBeGreaterThan(12);
      expect($('#kb-start').classList.contains('kb-start-compact'), role).toBe(true);
      expect($('[data-nav="pinned"]'), role).toBeNull();
      expect($('.kb-start-view'), role).toBeNull();
      expect($('.kb-start-opts'), role).toBeNull();
    }
  });
});

describe("the phone's All apps", () => {
  it('an adult with twelve entries or fewer, and an auditor, keep Pinned and the groups switch', async () => {
    householdOf(1);
    for (const role of FULL) {
      phone.resetPhoneApps();
      await openPhone(role);
      if (role === 'share_user')
        expect($$('.phone-all-home [data-nav="all"] .phone-all-open').length).toBeLessThanOrEqual(12);
      expect($('.phone-all').classList.contains('phone-all-compact'), role).toBe(false);
      expect($('.phone-all-home .phone-all-h3').textContent.trim(), role).toBe('Pinned');
      expect($('.phone-all-view'), role).not.toBeNull();
    }
  });

  it('a guest, a child and every administrator role with more than twelve entries get one list', async () => {
    householdOf(14);
    for (const role of COMPACT) {
      phone.resetPhoneApps();
      await openPhone(role);
      expect($$('.phone-all-home .phone-all-open').length, role).toBeGreaterThan(12);
      expect($('.phone-all').classList.contains('phone-all-compact'), role).toBe(true);
      expect($$('.phone-all-home .phone-all-h3').length, role).toBe(0);
      expect($('.phone-all-view'), role).toBeNull();
    }
  });
});
