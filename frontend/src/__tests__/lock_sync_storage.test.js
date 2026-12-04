/** Without BroadcastChannel the lock and unlock are said through a storage event. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

describe('lock-sync without BroadcastChannel', () => {
  beforeEach(() => {
    vi.resetModules();
    vi.stubGlobal('BroadcastChannel', undefined);
  });

  it('writes the word with a time, and hears another tab write it', async () => {
    const { listenLockSync, sayLock } = await import('../components/lock-sync.js');
    const heard = vi.fn();
    listenLockSync(heard);
    sayLock('locked');
    expect(localStorage.getItem('kiboto_lock_said')).toMatch(/^locked:\d+$/);
    window.dispatchEvent(new StorageEvent('storage', { key: 'kiboto_lock_said', newValue: `unlocked:${Date.now()}` }));
    window.dispatchEvent(new StorageEvent('storage', { key: 'other', newValue: 'locked:1' }));
    window.dispatchEvent(new StorageEvent('storage', { key: 'kiboto_lock_said', newValue: 'nonsense:1' }));
    window.dispatchEvent(new StorageEvent('storage', { key: 'kiboto_lock_said', newValue: null }));
    expect(heard.mock.calls).toEqual([['unlocked']]);
    sayLock(/** @type {any} */ ('password'));
    expect(localStorage.getItem('kiboto_lock_said')).toMatch(/^locked:/); // only the two words are ever said
  });

  it('a channel that fails to open falls back to storage too', async () => {
    vi.stubGlobal(
      'BroadcastChannel',
      class {
        constructor() {
          throw new Error('blocked');
        }
      }
    );
    const { listenLockSync, sayLock } = await import('../components/lock-sync.js');
    listenLockSync(() => {});
    listenLockSync(() => {}); // listened to once
    sayLock('unlocked');
    expect(localStorage.getItem('kiboto_lock_said')).toMatch(/^unlocked:/);
  });
});
