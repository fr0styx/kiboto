/**
 * Earlier versions (#/versions) only ever shows the person's own private folder, so it is pinned
 * for the household's adults, not for the storage administrator and backup operator, whose Start
 * pins the places they look after. A person's own saved pins are kept as they are.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { DEFAULT_PINS, PINS_STORE, defaultPins, pinsFor } from '../components/start/start-model.js';

describe('the pins a role starts with', () => {
  beforeEach(() => localStorage.clear());

  it('Earlier versions is pinned for adults, not for storage administrators or backup operators', () => {
    expect(DEFAULT_PINS.share_user).toContain('versions');
    expect(defaultPins('storage_admin')).not.toContain('versions');
    expect(defaultPins('backup_operator')).not.toContain('versions');
  });

  it('a person who kept their own pins keeps Earlier versions', () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['fm', 'backup', 'versions']));
    const visible = new Set(['fm', 'backup', 'versions', 'storage', 'management']);
    expect(pinsFor('backup_operator', visible)).toEqual(['fm', 'backup', 'versions']);
  });
});
