import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiGet = vi.fn();
const apiPost = vi.fn();
const apiDelete = vi.fn();
const showConfirmToast = vi.fn((_title, _body, onConfirm) => onConfirm());
const showToast = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: apiPost, delete: apiDelete },
}));
vi.mock('../toast.js', () => ({
  showConfirmToast,
  showDangerConfirm: vi.fn(),
  showToast,
}));

describe('boot-envs-dialog permanent rollback (Batch 5)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
    apiPost.mockReset();
    apiDelete.mockReset();
    showConfirmToast.mockClear();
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

    expect(showConfirmToast).toHaveBeenCalledTimes(1);
    // asked in the page: the server's confirmation (OS10-OS-5) takes it as given, never a second dialog
    expect(apiPost).toHaveBeenCalledWith(
      '/api/system/machine/boot-environments/promote',
      { name: '@kiboto-pre-20261201-010203' },
      { confirmed: true }
    );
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

  it('says what goes back and what is kept before asking (OSIMAGE-2)', async () => {
    const { confirmPromote, promoteConfirmHtml } = await import('../components/management/boot-envs-dialog.js');
    const seen = {
      accounts: { added: ['den'], removed: ['old-kid'], role: ['sam'], password: ['sam', 'pat'] },
      keys: ['pools/tank.cred'],
    };
    apiGet.mockResolvedValueOnce(seen);
    const onConfirm = vi.fn();
    showConfirmToast.mockImplementationOnce(() => {});
    await confirmPromote('@kiboto-pre-20261201-010203', onConfirm);
    expect(apiGet).toHaveBeenCalledWith(
      '/api/system/machine/boot-environments/promote-preview?name=%40kiboto-pre-20261201-010203',
      { dedupe: false }
    );
    const [, body, , , opts] = showConfirmToast.mock.calls[0];
    // a confirmed change, not a delete: the usual go-ahead, named for what it does
    expect(opts).toEqual({ allowHtml: true, destructive: false, okText: 'Make permanent', icon: '📌' });
    expect(body).toContain('go back to how they were then');
    expect(body).toContain('Accounts made since, gone after the restart: den');
    expect(body).toContain('Accounts deleted since, back after the restart: old-kid');
    expect(body).toContain('Accounts whose role or access goes back: sam');
    expect(body).toContain('Accounts that keep today&#039;s password: sam, pat');
    expect(body).toContain('Keys added since that are kept: 1');
    expect(onConfirm).not.toHaveBeenCalled();

    expect(promoteConfirmHtml({ accounts: { added: [], removed: [], role: [], password: [] }, keys: [] })).toContain(
      'No account changed since this copy was made.'
    );
    expect(promoteConfirmHtml(null)).toContain('could not compare this copy&#039;s accounts');
    apiGet.mockRejectedValueOnce(new Error('older door'));
    showConfirmToast.mockImplementationOnce(() => {});
    await confirmPromote('@kiboto-pre-x', onConfirm);
    expect(showConfirmToast.mock.calls[1][1]).toContain('could not compare');
  });
});
