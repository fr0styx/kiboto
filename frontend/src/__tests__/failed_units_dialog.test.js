import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterFailedUnits, mountTool } from '../components/management/failed-units-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openFailedUnitsDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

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

  it('says nothing about errors to someone who does not get them', async () => {
    const units = [{ unit: 'smbd.service', active: 'failed', sub: 'failed', description: '' }];
    api.get.mockResolvedValue({ available: true, errors_shown: false, failed_count: 1, units, boot_errors: [] });
    const text = (await openFailedUnitsDialog()).textContent.replace(/\s+/g, ' ');
    expect(text).toContain('Failed units: 1');
    expect(text).toContain('smbd.service');
    expect(text).not.toMatch(/boot errors?\b(?! journal)/);
  });

  it('renders failed units, boot errors, sparse items, filters, refreshes', async () => {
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
    dlg.refresh();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
  });

  it('handles unavailable, and API errors', async () => {
    api.get.mockResolvedValue({ available: false, failed_count: 0, units: [], boot_errors: [] });
    const dlgUnavail = await openFailedUnitsDialog();
    expect(dlgUnavail.textContent).toContain('not available');

    api.get.mockRejectedValue('raw failed units err');
    const dlgStr = await openFailedUnitsDialog();
    expect(dlgStr.querySelector('#hfu-error').textContent).toContain('raw failed units err');

    api.get.mockRejectedValue(new Error('Failed units error'));
    const dlgErr = await openFailedUnitsDialog();
    expect(dlgErr.querySelector('#hfu-error').textContent).toContain('Failed units error');
  });
});
