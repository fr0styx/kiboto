/**
 * Free up space (File Explorer's view of duplicate files since D3) only for people who can also put
 * a copy in the Recycle Bin: its one action is POST /api/fs/duplicates/bin (shares:manage,
 * shares:user_write, storage:write or storage:admin). A guest could search but not act on it.
 */
import { describe, it, expect } from 'vitest';
import { canOpen, hasScope } from '../route-access.js';
import { APPS, APP_VIEWS } from '../app-registry.js';
import { visibleApps, viewItems } from '../components/start/start-model.js';

const person = (role_id, scopes) => ({ id: `u-${role_id}`, role_id, scopes, ai: { chat: false } });
const guest = person('guest', ['shares:read']);
const kid = person('kid', ['shares:read', 'shares:user_write']);
const adult = person('share_user', ['shares:read', 'shares:user_write', 'system:view']);
const storageAdmin = person('storage_admin', ['storage:*', 'shares:*', 'system:view']);

describe('Free up space, by role', () => {
  it('opens only with a right that reads the list and one that moves files to the Recycle Bin', () => {
    expect(canOpen('duplicates', guest)).toBe(false);
    expect(canOpen('duplicates', kid)).toBe(true);
    expect(canOpen('duplicates', adult)).toBe(true);
    expect(canOpen('duplicates', storageAdmin)).toBe(true);
    expect(canOpen('duplicates', person('x', ['storage:write']))).toBe(false); // can't read the list
  });

  it('is listed in Start for nobody, and found by search only by those who may use it', () => {
    const ctx = (user) => ({ user, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false });
    for (const user of [guest, kid, adult, storageAdmin])
      expect(visibleApps(APPS, ctx(user)).map((a) => a.id)).not.toContain('duplicates');
    const found = (user) => viewItems(APP_VIEWS, APPS, ctx(user), () => {}).map((i) => i.key);
    expect(found(guest)).not.toContain('duplicates');
    expect(found(adult)).toContain('duplicates');
  });
});
