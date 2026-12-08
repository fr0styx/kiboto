/** STORAGE-3: a pool from elsewhere whose folders would mount outside its own folder is changed only
 * after the administrator saw each one and agreed. */
import { describe, it, expect, vi, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
}));
import { showToast, showDangerConfirm } from '../toast.js';
import { api } from '../api.js';
import { askToMoveMounts } from '../components/chassis-visualizer.js';

const body = {
  folder: '/mnt/storage/tank',
  outside: [
    { dataset: 'tank', mountpoint: '/tank' },
    { dataset: 'tank/db', mountpoint: '/var/lib/db' },
  ],
};

describe('allowing changes to a pool that mounts outside its folder (STORAGE-3)', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('lists each folder and where it would go, and moves them only on OK', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'writable' });
    let ok;
    showDangerConfirm.mockImplementation((title, msg, yes, no, opts) => {
      expect(msg).toContain('tank → /tank');
      expect(msg).toContain('tank/db → /var/lib/db');
      expect(msg).toContain('/mnt/storage/tank');
      expect(opts.okText).toBe('Move and allow changes');
      ok = yes;
    });
    const done = vi.fn();
    askToMoveMounts('tank', body, done);
    expect(post).not.toHaveBeenCalled(); // nothing changes while the question is open
    await ok();
    expect(post).toHaveBeenCalledWith('/api/storage/pools/tank/allow-changes', { rewrite_mountpoints: true });
    expect(done).toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('“tank” can now be changed.', 'success');
  });

  it('says when the move fails', async () => {
    vi.spyOn(api, 'post').mockRejectedValue(new Error('pool is busy'));
    showDangerConfirm.mockImplementation((title, msg, yes) => yes());
    askToMoveMounts('tank', body);
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('pool is busy', 'error'));
  });
});
