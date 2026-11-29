import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { buildVmStatRows, openVmstatDialog } from '../components/management/vmstat-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('vmstat-dialog', () => {
  it('builds VM stat rows for valid and null inputs', () => {
    expect(buildVmStatRows({ oom_kills: 2, alloc_stalls: 15 })[0].value).toBe(2);
    expect(buildVmStatRows(null)[0].value).toBe(0);
  });

  it('renders attention & healthy payloads with and without tunables, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      oom_kills: 1,
      alloc_stalls: 50,
      compact_stalls: 2,
      major_page_faults: 300,
      swap_in_pages: 4,
      swap_out_pages: 8,
      swappiness: 10,
      vfs_cache_pressure: 50,
      dirty_ratio: 20,
      dirty_background_ratio: 5,
      status: 'attention',
      hint: 'OOM event occurred',
    });

    const dlg = await openVmstatDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/vmstat');
    expect(dlg.textContent).toContain('Attention');
    expect(dlg.textContent).toContain('vm.swappiness=10');
    expect(dlg.textContent).toContain('OOM event occurred');

    api.get.mockResolvedValue({
      available: true,
      oom_kills: 0,
      alloc_stalls: 0,
      compact_stalls: 0,
      major_page_faults: 0,
      swap_in_pages: 0,
      swap_out_pages: 0,
      swappiness: null,
      vfs_cache_pressure: null,
      dirty_ratio: null,
      dirty_background_ratio: null,
      status: 'ok',
      hint: '',
    });
    dlg.querySelector('#hvms-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(dlg.textContent).toContain('Healthy');

    dlg.querySelector('[data-hvms-close]').click();
    expect(document.getElementById('machine-vmstat-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false });
      const dlgUnavail = await openVmstatDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-vmstat-dialog')).toBeNull();

      api.get.mockRejectedValue('raw vmstat err');
      const dlgStr = await openVmstatDialog();
      expect(dlgStr.querySelector('#hvms-error').textContent).toContain('raw vmstat err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-vmstat-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('VMstat API failed'));
      const dlgErr = await openVmstatDialog();
      expect(dlgErr.querySelector('#hvms-error').textContent).toContain('VMstat API failed');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
