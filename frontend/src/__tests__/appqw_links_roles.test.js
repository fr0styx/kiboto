/**
 * "Links I shared" only for people who can make links and list them: the server refuses a guest's
 * list (backend/api/files/share_links.py _OWN_LINKS), lets nobody without files:write,
 * shares:user_write or storage:admin make one, and refuses kids and guests (NO_LINK_ROLES), so
 * their list could only fail or stay empty. Start, its phone list and File Explorer's side panel
 * leave it out for them.
 */
import { describe, it, expect, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn().mockResolvedValue({ roots: [], pools: [], remotes: [], special: [] }), post: vi.fn() },
  auth: { getToken: () => 'test-token' },
  pageHeaders: () => ({}),
  ApiError: class ApiError extends Error {},
}));

const { canOpen, hasScope } = await import('../route-access.js');
const { APPS, APP_VIEWS } = await import('../app-registry.js');
const { viewItems, visibleApps } = await import('../components/start/start-model.js');
const { FmSidebarTree } = await import('../components/file-manager-helpers.js');

// the system roles (backend/users_db.py DEFAULT_ROLES)
const ROLES = {
  superadmin: ['*'],
  storage_admin: ['storage:*', 'shares:*', 'system:view', 'hardware:read', 'logs:read', 'audit:read'],
  app_operator: ['containers:*', 'system:view', 'logs:read', 'ai:knowledge:read'],
  backup_operator: ['backup:*', 'storage:read', 'shares:read', 'system:view', 'logs:read', 'ai:knowledge:read'],
  share_user: ['shares:read', 'shares:user_write', 'system:view', 'ai:knowledge:read'],
  guest: ['shares:read'],
  kid: ['shares:read', 'shares:user_write'],
  auditor: ['system:view', 'hardware:read', 'logs:read', 'audit:read', 'storage:read'],
};
const person = (role) => ({ id: `u-${role}`, role_id: role, scopes: ROLES[role], ai: { chat: false } });
const MAY = ['superadmin', 'storage_admin', 'share_user'];

function sidebarFor(user) {
  /** @type {any} */ (globalThis).kibotoUser = user;
  document.body.innerHTML = '<div id="tree"><div class="fm-tree-scroll"></div></div>';
  const tree = new FmSidebarTree({ currentPath: '/', loadPath: vi.fn() }, document.getElementById('tree'));
  tree.render();
  return document.querySelector('[data-shared-links]');
}

describe('Links I shared, by role', () => {
  it('opens for the roles that can make and list links, and no other', () => {
    for (const role of Object.keys(ROLES)) expect(canOpen('links', person(role)), role).toBe(MAY.includes(role));
    expect(canOpen('links', null)).toBe(true); // shown until the account is known
  });

  it('Start (and its phone list) finds it in search only for them, and lists it for nobody', () => {
    const ctx = (user) => ({ user, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false });
    for (const role of Object.keys(ROLES)) {
      const ids = visibleApps(APPS, ctx(person(role))).map((a) => a.id);
      expect(ids.includes('links'), role).toBe(false); // it lives in File Explorer (startnet-3)
      const found = viewItems(APP_VIEWS, APPS, ctx(person(role)), () => {}).map((i) => i.key);
      expect(found.includes('links'), role).toBe(MAY.includes(role));
    }
  });

  it("is in File Explorer's side panel only for them", () => {
    expect(sidebarFor(person('guest'))).toBeNull();
    expect(sidebarFor(person('kid'))).toBeNull();
    expect(sidebarFor(person('auditor'))).toBeNull();
    expect(sidebarFor(person('share_user'))).not.toBeNull();
    expect(sidebarFor(null)).not.toBeNull();
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });
});
