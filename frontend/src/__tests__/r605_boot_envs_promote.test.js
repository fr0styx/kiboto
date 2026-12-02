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
    apiPost.mockResolvedValueOnce({ ...env, promote_pending: '@kiboto-pre-20261201-010203' });

    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    const promoteBtn = dlg.querySelector('[data-hbe-promote="@kiboto-pre-20261201-010203"]');
    expect(promoteBtn).toBeTruthy();
    expect(dlg.textContent).toContain('Before a copy was made the main system');

    promoteBtn.click();
    await new Promise((r) => setTimeout(r, 0));

    expect(showDangerConfirm).toHaveBeenCalledTimes(1);
    expect(apiPost).toHaveBeenCalledWith('/api/system/machine/boot-environments/promote', {
      name: '@kiboto-pre-20261201-010203',
    });
    expect(showToast).toHaveBeenCalled();
  });

  it('shows the copy waiting to become the main system, with Cancel, and offers nothing else meanwhile', async () => {
    const { renderBootEnvironmentsBox } = await import('../components/management/boot-envs-dialog.js');
    const snaps = [
      { name: '@kiboto-pre-20261201-010203', kind: 'kiboto', before: '2.1.1', made_at: 1700000000 },
      { name: '@kiboto-pre-packages-20261130-010203', kind: 'apt', made_at: 1699000000 },
    ];
    const base = { root_fs: 'btrfs', supports_boot_envs: true, menu_entries: true, snapshots: snaps };
    const box = document.createElement('div');
    box.innerHTML = renderBootEnvironmentsBox({ ...base, promote_pending: '@kiboto-pre-20261201-010203' });
    expect(box.querySelector('#hbe-promote-note')).toBeTruthy();
    expect(box.textContent).toContain('Becomes the main system at the next start');
    expect(box.querySelectorAll('[data-hbe-cancel-once]').length).toBe(1);
    expect(box.querySelector('[data-hbe-promote]')).toBeNull();
    expect(box.querySelector('[data-hbe-once]')).toBeNull();
    // from a copy: neither start once nor make permanent (the copy swaps itself in from the current system)
    box.innerHTML = renderBootEnvironmentsBox({ ...base, started_from: { name: snaps[0].name, made_at: 1700000000 } });
    expect(box.querySelector('[data-hbe-promote]')).toBeNull();
    expect(box.querySelector('[data-hbe-once]')).toBeNull();
  });
});
