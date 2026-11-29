import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterFdHolders, openFdLimitsDialog } from '../components/management/fd-limits-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('fd-limits-dialog', () => {
  it('filters FD holders by name, PID, and null/sparse rows', () => {
    const rows = [{ pid: 101, name: 'smbd', fd_count: 120 }, { pid: 202, name: 'uvicorn', fd_count: 64 }, {}];
    expect(filterFdHolders(rows, '')).toHaveLength(3);
    expect(filterFdHolders(null, '')).toEqual([]);
    expect(filterFdHolders(null, 'smbd')).toEqual([]);
    expect(filterFdHolders(rows, 'smbd')).toEqual([rows[0]]);
    expect(filterFdHolders(rows, '202')).toEqual([rows[1]]);
    expect(filterFdHolders(rows, 'zzz')).toEqual([]);
  });

  it('renders FD limits with and without optional metadata, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      allocated_fds: 2048,
      max_fds: 1048576,
      usage_pct: 0.2,
      threads_max: 128000,
      status: 'attention',
      hint: 'Approaching limit',
      top_holders: [
        { pid: 101, name: 'smbd', fd_count: 120 },
        { pid: 102, name: 'idle', fd_count: 0 },
      ],
    });

    const dlg = await openFdLimitsDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/fd-limits?limit=25');
    expect(dlg.textContent).toContain('smbd');
    expect(dlg.textContent).toContain('120 open FDs');
    expect(dlg.textContent).toContain('Approaching limit');

    const input = dlg.querySelector('#hfd-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hfd-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({
      available: true,
      allocated_fds: 0,
      max_fds: 0,
      usage_pct: 0,
      threads_max: 0,
      hint: '',
      top_holders: [],
    });
    dlg.querySelector('#hfd-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hfd-close]').click();
    expect(document.getElementById('machine-fd-limits-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable /proc, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({
        available: false,
        allocated_fds: 0,
        max_fds: 0,
        usage_pct: 0,
        threads_max: 0,
        top_holders: [],
      });
      const dlgUnavail = await openFdLimitsDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-fd-limits-dialog')).toBeNull();

      api.get.mockRejectedValue('raw fd err');
      const dlgStr = await openFdLimitsDialog();
      expect(dlgStr.querySelector('#hfd-error').textContent).toContain('raw fd err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-fd-limits-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('FD error'));
      const dlgErr = await openFdLimitsDialog();
      expect(dlgErr.querySelector('#hfd-error').textContent).toContain('FD error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
