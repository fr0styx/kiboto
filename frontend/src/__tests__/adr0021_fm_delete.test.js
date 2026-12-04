/** ADR 0021 (F14): a delete in a cloud folder says where it goes. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { FileManagerWindow } from '../components/file-manager.js';
import { showConfirmToast, showDangerConfirm } from '../toast.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

describe('deletes in a cloud folder (ADR 0021)', () => {
  let fm;
  beforeEach(() => {
    vi.clearAllMocks();
    fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, { fileList: [], clearSelection: vi.fn(), deleteWithProgress: vi.fn() });
  });

  it("names the provider's bin when it has one", async () => {
    fm.remote = { name: 'photos', bin: 'provider', provider: 'Google Drive' };
    fm.askDelete(['/mnt/remotes/photos/a.jpg', '/mnt/remotes/photos/b.jpg']);
    expect(showDangerConfirm).not.toHaveBeenCalled();
    const [title, msg, run, , options] = showConfirmToast.mock.calls[0];
    expect(title).toBe('Delete 2 items?');
    expect(msg).toBe("2 items go to Google Drive's own bin, not Kiboto's Recycle Bin.");
    expect(options).toEqual({ okText: 'Delete' });
    await run();
    expect(fm.deleteWithProgress).toHaveBeenCalledWith(['/mnt/remotes/photos/a.jpg', '/mnt/remotes/photos/b.jpg'], {
      permanent: false,
    });
  });

  it('is red and says "for good" when the cloud has no bin', () => {
    fm.remote = { name: 'backup', bin: 'none' };
    fm.askDelete(['/mnt/remotes/backup/x']);
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(showDangerConfirm.mock.calls[0][1]).toBe('1 item is deleted for good: backup has no bin.');
  });
});
