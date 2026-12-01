import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));

import { api } from '../api.js';
import { copyLabel, openBringBack } from '../components/management/repl-bring-back.js';

describe('bring back a copy from the replica (B11)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('names a copy by its time where the name holds one', () => {
    expect(copyLabel('kiboto-repl-abcd1234-20261201-130500')).toMatch(/2026/);
    expect(copyLabel('odd')).toBe('odd');
  });

  it('lists the copies and brings the chosen one back', async () => {
    api.get.mockResolvedValue({ copies: ['kiboto-repl-a-20261201-010000', 'kiboto-repl-a-20261130-010000'] });
    api.post.mockResolvedValue({ status: 'started' });
    const overlay = await openBringBack('j1', 'Photos');
    expect(api.get).toHaveBeenCalledWith('/api/storage/replication/jobs/j1/copies');
    const pick = /** @type {HTMLSelectElement} */ (overlay.querySelector('#repl-back-pick'));
    expect(pick.options.length).toBe(2);
    pick.value = 'kiboto-repl-a-20261130-010000';
    await /** @type {HTMLButtonElement} */ (overlay.querySelector('#repl-back-go')).onclick();
    expect(api.post).toHaveBeenCalledWith('/api/storage/replication/jobs/j1/bring-back', {
      snapshot: 'kiboto-repl-a-20261130-010000',
    });
    expect(document.getElementById('repl-back-overlay')).toBeNull();
  });

  it('says so when the replica has nothing yet, and offers nothing to press', async () => {
    api.get.mockResolvedValue({ copies: [] });
    const overlay = await openBringBack('j1', 'Photos');
    expect(overlay.textContent).toContain('no copies');
    expect(/** @type {HTMLButtonElement} */ (overlay.querySelector('#repl-back-go')).disabled).toBe(true);
  });
});
