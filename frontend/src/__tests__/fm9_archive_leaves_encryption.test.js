/** OS9-FILESMEDIA-18: making or unpacking an archive from an encrypted folder into a cloud that
 * doesn't encrypt asks first, as a copy does, then sends the request again with the answer. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { FileManagerWindow } from '../components/file-manager.js';
import { showConfirmToast } from '../toast.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), invalidateCache: vi.fn() },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const asked = () => Object.assign(new Error('Not encrypted there.'), { error: 'leaves_encryption' });

describe('archives leaving an encrypted folder', () => {
  let fm;
  beforeEach(() => {
    vi.clearAllMocks();
    fm = Object.create(FileManagerWindow.prototype);
    fm.currentPath = '/mnt/remotes/drive';
  });

  it('asks before zipping, then zips with the answer', async () => {
    api.post.mockRejectedValueOnce(asked()).mockResolvedValueOnce({ task_id: 't1', task: { id: 't1' } });
    await fm.createArchive(['/mnt/user/Vault/open/tax']);
    const [title, msg, retry, , options] = showConfirmToast.mock.calls[0];
    expect(title).toBe('Leave the encrypted folder?');
    expect(msg).toBe('Not encrypted there.');
    expect(options).toEqual({ okText: 'Copy anyway', destructive: true });
    expect(api.post.mock.calls[0][1].leave_encryption_ok).toBeUndefined();
    await retry();
    expect(api.post).toHaveBeenLastCalledWith(
      '/api/fs/archive/create',
      expect.objectContaining({ leave_encryption_ok: true, sources: ['/mnt/user/Vault/open/tax'] })
    );
  });

  it('asks before unpacking, then unpacks with the answer', async () => {
    api.post.mockRejectedValueOnce(asked()).mockResolvedValueOnce({ task_id: 't2', task: { id: 't2' } });
    await fm.extractArchive('/mnt/user/Vault/open/a.zip');
    await showConfirmToast.mock.calls[0][2]();
    expect(api.post).toHaveBeenLastCalledWith(
      '/api/fs/archive/extract',
      expect.objectContaining({ leave_encryption_ok: true, destination_dir: '/mnt/remotes/drive' })
    );
  });
});
