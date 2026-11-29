import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
    put: vi.fn(),
  },
}));

vi.mock('../toast.js', async (importOriginal) => {
  const orig = /** @type {any} */ (await importOriginal());
  return { ...orig, showToast: vi.fn() };
});

import { api } from '../api.js';
import { zfsArcButtonHtml } from '../components/chassis-visualizer.js';
import { openZfsArcDialog, parseGibToBytes } from '../components/pool-zfs-arc.js';

const GIB = 1024 * 1024 * 1024;

describe('ZFS ARC & L2ARC UI', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.clearAllMocks();
  });

  it('renders ARC cache button for ZFS pools only and validates GiB bounds', () => {
    expect(zfsArcButtonHtml({ id: 'tank', fs_type: 'zfs' })).toContain('btn-pool-arc');
    expect(zfsArcButtonHtml({ id: 'media', fs_type: 'btrfs' })).toBe('');
    expect(zfsArcButtonHtml(null)).toBe('');

    expect(parseGibToBytes('4', 512 * 1024 * 1024, 12 * GIB)).toBe(4 * GIB);
    expect(parseGibToBytes('0.1', 512 * 1024 * 1024, 12 * GIB)).toBeNull();
    expect(parseGibToBytes('20', 512 * 1024 * 1024, 12 * GIB)).toBeNull();
    expect(parseGibToBytes('abc', 512 * 1024 * 1024, 12 * GIB)).toBeNull();
  });

  it('displays live ARC + L2ARC telemetry and saves custom and automatic limits', async () => {
    const baseData = {
      available: true,
      editable: true,
      size_bytes: 2 * GIB,
      max_bytes: 8 * GIB,
      configured_max_bytes: 0,
      hit_rate_pct: 96.4,
      l2_present: true,
      l2_size_bytes: 1 * GIB,
      l2_hit_rate_pct: 81.2,
      min_limit_bytes: 512 * 1024 * 1024,
      max_limit_bytes: 12 * GIB,
    };
    vi.mocked(api.get).mockResolvedValue(baseData);
    vi.mocked(api.put).mockResolvedValue({ ...baseData, configured_max_bytes: 4 * GIB });

    const dlg = await openZfsArcDialog();
    expect(dlg.textContent).toContain('96.4%');
    expect(dlg.textContent).toContain('81.2%');

    // Switch to custom mode, enter invalid value first, then valid 4 GiB
    const customRadio = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="zarc-mode"][value="custom"]'));
    customRadio.checked = true;
    customRadio.dispatchEvent(new Event('change'));
    const gibInput = /** @type {HTMLInputElement} */ (dlg.querySelector('#zarc-gib'));
    expect(gibInput.disabled).toBe(false);

    gibInput.value = '99';
    dlg.querySelector('#zarc-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(/** @type {HTMLElement} */ (dlg.querySelector('#zarc-error')).hidden).toBe(false);
    expect(api.put).not.toHaveBeenCalled();

    gibInput.value = '4';
    dlg.querySelector('#zarc-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/storage/zfs/arc', { max_bytes: 4 * GIB }));

    // Switch back to auto and save 0
    vi.mocked(api.put).mockResolvedValue({ ...baseData, configured_max_bytes: 0 });
    const autoRadio = /** @type {HTMLInputElement} */ (dlg.querySelector('input[name="zarc-mode"][value="auto"]'));
    autoRadio.checked = true;
    autoRadio.dispatchEvent(new Event('change'));
    dlg.querySelector('#zarc-form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(api.put).toHaveBeenCalledWith('/api/storage/zfs/arc', { max_bytes: 0 }));

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-zarc-close]')).click();
    expect(document.getElementById('pool-zfs-arc-dialog')).toBeNull();
  });

  it('handles read-only observer mode, unavailable host, and API errors cleanly', async () => {
    vi.mocked(api.get).mockResolvedValueOnce({
      available: true,
      editable: false,
      size_bytes: 1 * GIB,
      max_bytes: 4 * GIB,
      configured_max_bytes: 0,
      hit_rate_pct: 91.0,
      l2_present: false,
    });
    const dlg = await openZfsArcDialog();
    expect(dlg.querySelector('#zarc-form')).toBeNull();
    expect(dlg.textContent).toContain('91.0%');
    dlg.dispatchEvent(new Event('cancel', { cancelable: true }));
    expect(document.getElementById('pool-zfs-arc-dialog')).toBeNull();

    vi.mocked(api.get).mockRejectedValueOnce(new Error('not loaded'));
    const dlg2 = await openZfsArcDialog();
    expect(dlg2.querySelector('#zarc-error')?.textContent).toContain('not loaded');
    /** @type {HTMLButtonElement} */ (dlg2.querySelector('[data-zarc-close]')).click();
  });
});
