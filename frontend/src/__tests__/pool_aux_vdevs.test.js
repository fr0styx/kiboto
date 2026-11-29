import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    post: vi.fn(),
  },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { auxVdevsButtonHtml } from '../components/chassis-visualizer.js';
import { driveDisplayName, openPoolAuxVdevsDialog, roleLabel, selectionReady } from '../components/pool-aux-vdevs.js';

describe('ZFS auxiliary vdevs UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders the Cache & spares button only for writable unlocked managed ZFS pools', () => {
    expect(auxVdevsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs' }, false)).toContain('btn-pool-aux');
    expect(auxVdevsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs' }, true)).toBe('');
    expect(auxVdevsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', read_only: true }, false)).toBe('');
    expect(auxVdevsButtonHtml({ id: 'tank', name: 'tank', fs_type: 'zfs', locked: true }, false)).toBe('');
    expect(auxVdevsButtonHtml({ id: 'media', name: 'media', fs_type: 'btrfs' }, false)).toBe('');
  });

  it('formats role labels, device names, and validates selection rules', () => {
    expect(roleLabel('cache')).toContain('L2ARC');
    expect(roleLabel('log')).toContain('SLOG');
    expect(roleLabel('spare')).toContain('spare');
    expect(driveDisplayName('/dev/disk/by-id/nvme-Samsung_980_PRO-part1')).toBe('Samsung 980 PRO');
    expect(driveDisplayName('/dev/sda')).toBe('/dev/sda');

    expect(selectionReady('cache', [])).toBe(false);
    expect(selectionReady('cache', ['/dev/sda', '/dev/sdb'])).toBe(true);
    expect(selectionReady('log', ['/dev/sda'])).toBe(true);
    expect(selectionReady('log', ['/dev/sda', '/dev/sdb'])).toBe(true);
    expect(selectionReady('log', ['/dev/sda', '/dev/sdb', '/dev/sdc'])).toBe(false);
    expect(selectionReady('spare', ['/dev/sda'])).toBe(true);
    expect(selectionReady('spare', ['/dev/sda', '/dev/sdb'])).toBe(false);
  });

  it('loads auxiliary drives, enforces hot-spare minimum size, adds a cache drive, and removes an aux drive', async () => {
    vi.mocked(api.get).mockResolvedValue({
      pool_id: 'tank',
      read_only: false,
      can_add_spare: true,
      min_spare_bytes: 8_000_000_000,
      aux_vdevs: [
        {
          role: 'cache',
          device: '/dev/disk/by-id/nvme-CACHE1-part1',
          group: '',
          state: 'ONLINE',
          remove_target: '/dev/disk/by-id/nvme-CACHE1-part1',
          removable: true,
        },
      ],
      drives: [
        { path: '/dev/sdb', dev: 'sdb', model: 'FastSSD', serial: 'S1', size_bytes: 2_000_000_000 },
        { path: '/dev/sdc', dev: 'sdc', model: 'BigHDD', serial: 'H1', size_bytes: 10_000_000_000 },
      ],
    });
    vi.mocked(api.post).mockResolvedValue({ status: 'ok' });

    const done = vi.fn();
    const dlg = await openPoolAuxVdevsDialog('tank', 'tank', done);
    expect(dlg.textContent).toContain('CACHE1');

    // Switching to spare disables the smaller 2 GB SSD
    const spareRadio = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-role"][value="spare"]'));
    spareRadio.checked = true;
    spareRadio.dispatchEvent(new Event('change'));
    const smallBox = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-drive"][value="/dev/sdb"]'));
    const bigBox = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-drive"][value="/dev/sdc"]'));
    expect(smallBox.disabled).toBe(true);
    expect(bigBox.disabled).toBe(false);

    // Switch back to cache, select /dev/sdb, and click Add
    const cacheRadio = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-role"][value="cache"]'));
    cacheRadio.checked = true;
    cacheRadio.dispatchEvent(new Event('change'));
    expect(smallBox.disabled).toBe(false);
    smallBox.checked = true;
    smallBox.dispatchEvent(new Event('change'));

    const addBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('#za-add-btn'));
    expect(addBtn.disabled).toBe(false);
    addBtn.click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/api/storage/pools/tank/aux-vdevs',
        { role: 'cache', drives: ['/dev/sdb'] },
        { confirmed: true }
      )
    );

    // Remove existing cache drive
    const rmBtn = /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-za-remove]'));
    rmBtn.click();
    await vi.waitFor(() =>
      expect(api.post).toHaveBeenCalledWith(
        '/api/storage/pools/tank/aux-vdevs/remove',
        { device: '/dev/disk/by-id/nvme-CACHE1-part1' },
        { confirmed: true }
      )
    );

    // Close cleanly
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-za-close]')).click();
    expect(document.getElementById('pool-aux-vdevs-dialog')).toBeNull();
  });

  it('displays API errors cleanly when loading or adding fails', async () => {
    vi.mocked(api.get).mockRejectedValueOnce(new Error('pool offline'));
    const dlg = await openPoolAuxVdevsDialog('tank', 'tank');
    expect(dlg.querySelector('#za-error')?.textContent).toContain('pool offline');
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('pool-aux-vdevs-dialog')).toBeNull();
  });

  it('handles non-redundant empty state, TB sizing, and add/remove errors and cancellations', async () => {
    vi.mocked(api.get).mockResolvedValue({
      pool_id: 'fast',
      read_only: false,
      can_add_spare: false,
      min_spare_bytes: 0,
      aux_vdevs: [],
      drives: [{ path: '/dev/sde', dev: 'sde', model: '', serial: '', size_bytes: 2_000_000_000_000 }],
    });
    const dlg = await openPoolAuxVdevsDialog('fast', 'fast');
    expect(dlg.textContent).toContain('2.0 TB');
    expect(/** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-role"][value="spare"]')).disabled).toBe(
      true
    );

    const box = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="za-drive"]'));
    box.checked = true;
    box.dispatchEvent(new Event('change'));

    // Cancelled add leaves dialog open without error
    vi.mocked(api.post).mockRejectedValueOnce({ error: 'cancelled' });
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#za-add-btn')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledTimes(1));
    expect(/** @type {HTMLElement} */ (dlg.querySelector('#za-error')).hidden).toBe(true);

    // Failed add shows error message
    vi.mocked(api.post).mockRejectedValueOnce(new Error('drive busy'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('#za-add-btn')).click();
    await vi.waitFor(() => expect(dlg.querySelector('#za-error')?.textContent).toContain('drive busy'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-za-close]')).click();

    // Failed remove & cancelled remove
    vi.mocked(api.get).mockResolvedValue({
      pool_id: 'tank',
      read_only: false,
      can_add_spare: true,
      min_spare_bytes: 0,
      aux_vdevs: [
        { role: 'log', device: '/dev/sdb', group: '', state: 'ONLINE', remove_target: '/dev/sdb', removable: true },
      ],
      drives: [],
    });
    const dlg2 = await openPoolAuxVdevsDialog('tank', 'tank');
    vi.mocked(api.post).mockRejectedValueOnce({ error: 'cancelled' });
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-za-remove]')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledTimes(3));
    vi.mocked(api.post).mockRejectedValueOnce(new Error('cannot remove'));
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-za-remove]')).click();
    await vi.waitFor(() => expect(dlg2.querySelector('#za-error')?.textContent).toContain('cannot remove'));
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-za-close]')).click();
  });
});
