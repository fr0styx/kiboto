/**
 * Earlier versions (#/versions) left the Start list (D4): it lives in File Explorer now, so no role
 * starts with it pinned. A person's own saved pins are kept as they are, and its pin opens it there.
 */
import { describe, it, expect, beforeEach } from 'vitest';
import { DEFAULT_PINS, PINS_STORE, defaultPins, pinsFor } from '../components/start/start-model.js';

describe('the pins a role starts with', () => {
  beforeEach(() => localStorage.clear());

  it('Earlier versions is pinned for no role', () => {
    for (const role of Object.keys(DEFAULT_PINS)) expect(DEFAULT_PINS[role], role).not.toContain('versions');
    expect(defaultPins('storage_admin')).not.toContain('versions');
    expect(defaultPins('backup_operator')).not.toContain('versions');
  });

  it('a person who kept their own pins keeps Earlier versions', () => {
    localStorage.setItem(PINS_STORE, JSON.stringify(['fm', 'backup', 'versions']));
    const visible = new Set(['fm', 'backup', 'versions', 'storage', 'management']);
    expect(pinsFor('backup_operator', visible)).toEqual(['fm', 'backup', 'versions']);
  });
});
