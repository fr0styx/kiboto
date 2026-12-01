import { describe, it, expect, vi, beforeEach } from 'vitest';

const apiMock = {
  get: vi.fn(),
};
vi.mock('../api.js', () => ({ api: apiMock }));

describe('Copies of the system kept before updates (boot environments dialog)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiMock.get.mockReset();
  });

  it('opens, lists the copies by what they came before, refreshes, and closes', async () => {
    apiMock.get.mockResolvedValue({
      root_fs: 'btrfs',
      root_subvol: '@rootfs',
      mirrored: true,
      encrypted_root: true,
      supports_boot_envs: true,
      menu_entries: true,
      offline_cache_present: true,
      started_from: null,
      snapshots: [
        { name: '@kiboto-pre-2.1.1-93e69b8-1', kind: 'kiboto', before: '2.1.1 (93e69b8)', made_at: 1764471600 },
        { name: '@kiboto-pre-packages-2', kind: 'apt', before: 'packages', made_at: 1764385200 },
      ],
    });

    const { openBootEnvironmentsDialog } = await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();

    expect(apiMock.get).toHaveBeenCalledWith('/api/system/machine/boot-environments');
    expect(dlg.textContent).toContain('System disk: Btrfs');
    expect(dlg.textContent).toContain('Mirrored');
    expect(dlg.textContent).toContain('Encrypted system disk');
    expect(dlg.textContent).not.toContain('Offline bundle'); // nothing reads that folder (A13)
    expect(dlg.textContent).toContain('Kiboto: start from before an update');
    expect(dlg.textContent).toContain('Before Kiboto 2.1.1 (93e69b8)');
    expect(dlg.textContent).toContain('Before package updates');
    expect(dlg.querySelector('#hbe-started-from')).toBeNull();

    /** @type {HTMLButtonElement} */ (dlg.querySelector('#hbe-refresh')).click();
    await Promise.resolve();
    expect(apiMock.get).toHaveBeenCalledTimes(2);

    /** @type {HTMLButtonElement} */ (dlg.querySelector('#hbe-close')).click();
    expect(document.getElementById('machine-boot-envs-dialog')).toBeNull();
  });

  it('says when this start is from a copy, and why the menu may not list them', async () => {
    const { renderBootEnvironmentsBox } = await import('../components/management/boot-envs-dialog.js');
    const from = String(
      renderBootEnvironmentsBox({
        root_fs: 'btrfs',
        supports_boot_envs: true,
        menu_entries: true,
        snapshots: [],
        started_from: { name: '@kiboto-pre-2.1.1-x', before: '2.1.1', made_at: 1764471600 },
      })
    );
    expect(from).toContain('hbe-started-from');
    expect(from).toContain('Restart to return to the current system');
    expect(
      String(
        renderBootEnvironmentsBox({ root_fs: 'zfs', supports_boot_envs: true, snapshots: [{ name: 'kiboto-pre-a' }] })
      )
    ).toContain('the start menu does not list them');
    expect(
      String(
        renderBootEnvironmentsBox({ root_fs: 'btrfs', supports_boot_envs: true, menu_entries: false, snapshots: [] })
      )
    ).toContain('separate /boot partition');
  });

  it('renders the error and the no-copies states cleanly', async () => {
    apiMock.get.mockRejectedValueOnce(new Error('host offline'));
    const { openBootEnvironmentsDialog, renderBootEnvironmentsBox } =
      await import('../components/management/boot-envs-dialog.js');
    const dlg = await openBootEnvironmentsDialog();
    expect(dlg.querySelector('[role="alert"]')?.textContent).toContain("Couldn't read the copies: host offline");
    dlg.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(document.getElementById('machine-boot-envs-dialog')).toBeNull();

    expect(String(renderBootEnvironmentsBox(null))).toBe('');
    expect(String(renderBootEnvironmentsBox({ root_fs: 'ext4', supports_boot_envs: false }))).toContain(
      'This system disk is ext4'
    );
    expect(String(renderBootEnvironmentsBox({ root_fs: 'btrfs', supports_boot_envs: true, snapshots: [] }))).toContain(
      'the first is kept before the next update'
    );
  });

  it('names filesystems properly, gives a plain title to an unknown copy, and the copy notice is not an error (U14)', async () => {
    const { renderBootEnvironmentsBox, fsName } = await import('../components/management/boot-envs-dialog.js');
    expect([fsName('btrfs'), fsName('ZFS'), fsName('ext4'), fsName('f2fs')]).toEqual(['Btrfs', 'ZFS', 'ext4', 'f2fs']);
    const box = document.createElement('div');
    box.innerHTML = String(
      renderBootEnvironmentsBox({
        root_fs: 'btrfs',
        supports_boot_envs: true,
        snapshots: [{ name: '@snapshots/root-20261130', made_at: 1764471600 }],
        started_from: { name: '@kiboto-pre-2.1.1-x', made_at: 1764471600 },
      })
    );
    expect(box.textContent).toContain('A copy of the system');
    expect(box.textContent).not.toContain('@snapshots/root-20261130');
    const notice = box.querySelector('#hbe-started-from');
    expect(notice?.classList.contains('hbe-notice')).toBe(true);
    expect(notice?.classList.contains('fw-error')).toBe(false);
  });
});
