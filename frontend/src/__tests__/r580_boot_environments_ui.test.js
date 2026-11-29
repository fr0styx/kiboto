import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));

describe('Batch 5.1 UI (r580): OS boot environments dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
  });

  it('opens dialog, fetches GET /api/system/machine/boot-environments, refreshes, and closes', async () => {
    apiMock.get.mockResolvedValue({
      root_fs: 'zfs',
      root_source: 'rpool/ROOT/kiboto',
      mirrored: true,
      encrypted_root: true,
      supports_boot_envs: true,
      offline_cache_present: true,
      snapshots: [{ name: 'kiboto-pre-v2.1.0-20261129-000001', created: '2026-11-29' }],
    });

    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();

    expect(apiMock.get).toHaveBeenCalledWith('/api/system/machine/boot-environments');
    expect(dlg.textContent).toContain('Root: ZFS');
    expect(dlg.textContent).toContain('Mirrored RAID1');
    expect(dlg.textContent).toContain('Encrypted root');
    expect(dlg.textContent).toContain('Offline bundle ready');
    expect(dlg.textContent).toContain('kiboto-pre-v2.1.0-20261129-000001');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('#hbe-refresh')).click();
    await Promise.resolve();
    expect(apiMock.get).toHaveBeenCalledTimes(2);

    /** @type {HTMLButtonElement} */ (dlg.querySelector('#hbe-close')).click();
    expect(document.getElementById('machine-boot-envs-dialog')).toBeNull();
  });

  it('renders error alert and unsupported/empty states cleanly', async () => {
    apiMock.get.mockRejectedValueOnce(new Error('host offline'));
    const { openBootEnvironmentsDialog, renderBootEnvironmentsBox } =
      await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    expect(dlg.querySelector('[role="alert"]')?.textContent).toContain('host offline');
    dlg.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('machine-boot-envs-dialog')).toBeNull();

    expect(String(renderBootEnvironmentsBox(null))).toBe('');
    expect(String(renderBootEnvironmentsBox({ root_fs: 'ext4', supports_boot_envs: false }))).toContain('ZFS or Btrfs');
    expect(String(renderBootEnvironmentsBox({ root_fs: 'btrfs', supports_boot_envs: true, snapshots: [] }))).toContain(
      'No pre-upgrade boot snapshots yet.'
    );
  });
});
