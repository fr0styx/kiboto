import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterKernelModules, openModulesDialog } from '../components/management/modules-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('modules-dialog', () => {
  it('filters kernel modules by category, query, and null/sparse rows', () => {
    const rows = [
      { name: 'zfs', category: 'filesystem', used_by: ['spl'] },
      { name: 'i915', category: 'gpu', used_by: ['drm'] },
      {},
    ];
    expect(filterKernelModules(rows, 'all', '')).toHaveLength(3);
    expect(filterKernelModules(null, '', '')).toEqual([]);
    expect(filterKernelModules(rows, 'gpu', '')).toEqual([rows[1]]);
    expect(filterKernelModules(rows, 'all', 'spl')).toEqual([rows[0]]);
    expect(filterKernelModules(rows, 'all', 'gpu')).toEqual([rows[1]]);
    expect(filterKernelModules(rows, 'all', 'zzz')).toEqual([]);
  });

  it('renders all categories, filters by category and search, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      total_count: 7,
      total_bytes: 10_000_000,
      modules: [
        { name: 'zfs', size_bytes: 6_500_000, ref_count: 12, used_by: ['spl'], state: 'Live', category: 'filesystem' },
        { name: 'ahci', size_bytes: 500_000, ref_count: 2, used_by: [], state: 'Live', category: 'storage' },
        { name: 'igc', size_bytes: 400_000, ref_count: 1, used_by: [], state: 'Live', category: 'network' },
        { name: 'i915', size_bytes: 3_500_000, ref_count: 4, used_by: [], state: 'Live', category: 'gpu' },
        { name: 'kvm', size_bytes: 900_000, ref_count: 3, used_by: [], state: 'Live', category: 'virtualization' },
        { name: 'xhci_hcd', size_bytes: 300_000, ref_count: 1, used_by: [], state: 'Live', category: 'usb' },
        { name: 'loop', size_bytes: 0, ref_count: 0, used_by: null, state: 'Live', category: '' },
      ],
    });

    const dlg = await openModulesDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/modules');
    expect(dlg.textContent).toContain('zfs');
    expect(dlg.textContent).toContain('Storage');
    expect(dlg.textContent).toContain('Virtualization');
    expect(dlg.textContent).toContain('USB');
    expect(dlg.textContent).toContain('Kernel');

    dlg.querySelector('[data-hmod-cat="gpu"]').click();
    expect(dlg.querySelector('#hmod-list').textContent).toContain('i915');
    expect(dlg.querySelector('#hmod-list').textContent).not.toContain('zfs');
    dlg.querySelector('[data-hmod-cat="filesystem"]').click();
    dlg.querySelector('[data-hmod-cat="storage"]').click();
    dlg.querySelector('[data-hmod-cat="network"]').click();
    dlg.querySelector('[data-hmod-cat="all"]').click();

    const input = dlg.querySelector('#hmod-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hmod-list').textContent).toContain('No matching');

    dlg.querySelector('#hmod-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hmod-close]').click();
    expect(document.getElementById('machine-modules-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable state, and API failures', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, total_count: 0, total_bytes: 0, modules: [] });
      const dlgUnavail = await openModulesDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-modules-dialog')).toBeNull();

      api.get.mockRejectedValue('raw module error');
      const dlgStrErr = await openModulesDialog();
      expect(dlgStrErr.querySelector('#hmod-error').textContent).toContain('raw module error');
      dlgStrErr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-modules-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Could not read kernel modules.'));
      const dlgErr = await openModulesDialog();
      expect(dlgErr.querySelector('#hmod-error').textContent).toContain('Could not read kernel modules.');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
