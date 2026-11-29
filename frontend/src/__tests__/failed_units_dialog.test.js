import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterFailedUnits, openFailedUnitsDialog } from '../components/management/failed-units-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('failed-units-dialog', () => {
  it('filters failed units across name, description, and null rows', () => {
    const rows = [
      { unit: 'smbd.service', description: 'Samba SMB Daemon' },
      { unit: 'nfs.service', description: 'NFS server' },
      {},
    ];
    expect(filterFailedUnits(rows, '')).toHaveLength(3);
    expect(filterFailedUnits(null, '')).toEqual([]);
    expect(filterFailedUnits(null, 'smb')).toEqual([]);
    expect(filterFailedUnits(rows, 'smb')).toEqual([rows[0]]);
    expect(filterFailedUnits(rows, 'NFS')).toEqual([rows[1]]);
    expect(filterFailedUnits(rows, 'zzz')).toEqual([]);
  });

  it('renders failed units, boot errors, sparse items, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      failed_count: 2,
      units: [
        { unit: 'smbd.service', active: 'failed', sub: 'failed', description: 'Samba SMB Daemon' },
        { unit: 'custom.service', active: '', sub: '', description: '' },
      ],
      boot_errors: ['2026-11-29T01:00:00Z nas smbd: failed'],
    });

    const dlg = await openFailedUnitsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/failed-units?limit=40');
    expect(dlg.textContent).toContain('smbd.service');
    expect(dlg.textContent).toContain('nas smbd: failed');

    const input = dlg.querySelector('#hfu-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hfu-list').textContent).toContain('No failed');

    api.get.mockResolvedValue({ available: true, failed_count: 0, units: [], boot_errors: [] });
    dlg.querySelector('#hfu-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hfu-close]').click();
    expect(document.getElementById('machine-failed-units-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, failed_count: 0, units: [], boot_errors: [] });
      const dlgUnavail = await openFailedUnitsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-failed-units-dialog')).toBeNull();

      api.get.mockRejectedValue('raw failed units err');
      const dlgStr = await openFailedUnitsDialog();
      expect(dlgStr.querySelector('#hfu-error').textContent).toContain('raw failed units err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-failed-units-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Failed units error'));
      const dlgErr = await openFailedUnitsDialog();
      expect(dlgErr.querySelector('#hfu-error').textContent).toContain('Failed units error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
