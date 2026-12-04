// A file opened in the viewer is told to the server for the person's recent files (FM-1).
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showActionToast: vi.fn() }));

const { openFilePreviewModal, closeFilePreviewModal } = await import('../components/file-preview-modal.js');

const recentPosts = (post) => post.mock.calls.filter((c) => c[0] === '/api/fs/recent');

describe('recent files: what was opened', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    vi.spyOn(api, 'get').mockResolvedValue({ status: 'ok', type: 'text', content: 'hi', name: 'a.txt' });
  });

  it('opening a file posts it to /api/fs/recent once', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    await openFilePreviewModal('/mnt/user/Docs/a.txt', 'a.txt', null, [
      { path: '/mnt/user/Docs/a.txt', name: 'a.txt' },
    ]);
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/fs/recent', { path: '/mnt/user/Docs/a.txt' }));
    expect(recentPosts(post)).toHaveLength(1);
    closeFilePreviewModal();
  });

  it('a preview from a sleeping disk is not told (nothing may wake it)', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    await openFilePreviewModal('/mnt/disk1/b.txt', 'b.txt', { standbySafe: true, summary: 'x' }, [
      { path: '/mnt/disk1/b.txt', name: 'b.txt' },
    ]);
    await new Promise((r) => setTimeout(r, 0));
    expect(recentPosts(post)).toHaveLength(0);
    closeFilePreviewModal();
  });

  it('a failure to note it says nothing and the file still opens', async () => {
    const post = vi.spyOn(api, 'post').mockRejectedValue(new Error('offline'));
    await openFilePreviewModal('/mnt/user/c.txt', 'c.txt', null, [{ path: '/mnt/user/c.txt', name: 'c.txt' }]);
    await vi.waitFor(() => expect(post).toHaveBeenCalled()); // an unhandled rejection would fail the run
    await new Promise((r) => setTimeout(r, 0));
    expect(document.getElementById('quicklook-modal-overlay')).not.toBeNull();
    closeFilePreviewModal();
  });
});
