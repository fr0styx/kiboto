import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiDelete = vi.fn();
const showDangerConfirm = vi.fn((_title, _body, onConfirm) => onConfirm());
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, delete: apiDelete },
}));
vi.mock('../toast.js', () => ({
  showDangerConfirm,
  showToast,
}));

describe('boot-envs-dialog permanent rollback (Batch 5)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    apiDelete.mockReset();
    showDangerConfirm.mockClear();
    showToast.mockClear();
  });

  it('renders Make permanent button for btrfs boot environments and posts to /promote on confirm', async () => {
    const env = {
      root_fs: 'btrfs',
      supports_boot_envs: true,
      menu_entries: true,
      mirrored: true,
      encrypted_root: true,
      snapshots: [
        { name: '@kiboto-pre-20261201-010203', kind: 'kiboto', before: '2.1.1', made_at: 1700000000 },
        { name: '@kiboto-pre-rollback-20261201-020000', kind: 'rollback', made_at: 1700001000 },
      ],
    };
    apiGet.mockResolvedValueOnce(env);
    apiPost.mockResolvedValueOnce({ ...env, promoted: '@kiboto-pre-20261201-010203' });

    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    const promoteBtn = dlg.querySelector('[data-hbe-promote="@kiboto-pre-20261201-010203"]');
    expect(promoteBtn).toBeTruthy();
    expect(dlg.textContent).toContain('Previous system before rollback');

    promoteBtn.click();
    await new Promise((r) => setTimeout(r, 0));

    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    expect(apiPost).toHaveBeenCalledWith('/api/system/machine/boot-environments/promote', {
      name: '@kiboto-pre-20261201-010203',
    });
    expect(showToast).toHaveBeenCalled();
  });
});
