/**
 * "Duplicate files" only for people who can also put a copy in the Recycle Bin: the window's one
 * action is POST /api/fs/delete (backend/api/files/operations.py: shares:manage, shares:user_write,
 * storage:write or storage:admin). A guest can read the list (shares:read) but not act on it.
 */
import { describe, it, expect } from 'vitest';
import { canOpen, hasScope } from '../route-access.js';
import { APPS } from '../app-registry.js';
import { visibleApps } from '../components/start/start-model.js';

const person = (role_id, scopes) => ({ id: `u-${role_id}`, role_id, scopes, ai: { chat: false } });
const guest = person('guest', ['shares:read']);
const kid = person('kid', ['shares:read', 'shares:user_write']);
const adult = person('share_user', ['shares:read', 'shares:user_write', 'system:view']);
const storageAdmin = person('storage_admin', ['storage:*', 'shares:*', 'system:view']);

describe('Duplicate files, by role', () => {
  it('opens only with a right that reads the list and one that moves files to the Recycle Bin', () => {
    expect(canOpen('duplicates', guest)).toBe(false);
    expect(canOpen('duplicates', kid)).toBe(true);
    expect(canOpen('duplicates', adult)).toBe(true);
    expect(canOpen('duplicates', storageAdmin)).toBe(true);
    expect(canOpen('duplicates', person('x', ['storage:write']))).toBe(false); // can't read the list
  });

  it('is not listed in Start for a guest', () => {
    const ctx = (user) => ({ user, canOpen, hasScope, advancedOn: () => true, hasLcd: () => false });
    expect(visibleApps(APPS, ctx(guest)).map((a) => a.id)).not.toContain('duplicates');
    expect(visibleApps(APPS, ctx(adult)).map((a) => a.id)).toContain('duplicates');
  });
});
