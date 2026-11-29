import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterNvmeControllers, openNvmeHealthDialog } from '../components/nvme-health-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('nvme-health-dialog', () => {
  it('filters controllers across all fields and null inputs', () => {
    const rows = [
      { controller: 'nvme0', model: 'SSD Pro 1TB', serial: 'S1', firmware: 'FW1', status: 'ok' },
      { controller: 'nvme1', model: 'Cache 500GB', serial: 'S2', firmware: 'FW2', status: 'critical' },
      {},
    ];
    expect(filterNvmeControllers(rows, '')).toHaveLength(3);
    expect(filterNvmeControllers(null, '')).toEqual([]);
    expect(filterNvmeControllers(null, 'abc')).toEqual([]);
    expect(filterNvmeControllers(rows, 'critical')).toEqual([rows[1]]);
    expect(filterNvmeControllers(rows, 'Pro')).toEqual([rows[0]]);
    expect(filterNvmeControllers(rows, 'S2')).toEqual([rows[1]]);
    expect(filterNvmeControllers(rows, 'FW1')).toEqual([rows[0]]);
    expect(filterNvmeControllers(rows, 'zzz')).toEqual([]);
  });

  it('renders healthy, attention, critical, and sparse controllers, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      controller_count: 3,
      attention_count: 2,
      controllers: [
        {
          controller: 'nvme0',
          model: 'SSD Pro 1TB',
          serial: 'SN123',
          firmware: '1B2Q',
          link_speed: '16.0 GT/s PCIe',
          link_width: 'x4',
          temperature_c: 40,
          available_spare_pct: 100,
          percentage_used: 8,
          media_errors: 0,
          power_on_hours: 900,
          bytes_read: 512_000_000,
          bytes_written: 1_024_000_000,
          status: 'ok',
          hint: '',
        },
        {
          controller: 'nvme1',
          model: '',
          serial: '',
          firmware: '',
          link_speed: '',
          link_width: '',
          temperature_c: null,
          available_spare_pct: null,
          percentage_used: null,
          media_errors: null,
          power_on_hours: null,
          bytes_read: null,
          bytes_written: null,
          status: 'critical',
          hint: 'Replace drive soon',
        },
        {
          controller: 'nvme2',
          model: 'Data NVMe',
          status: 'attention',
          hint: 'High wear',
        },
      ],
    });

    const dlg = await openNvmeHealthDialog();
    expect(api.get).toHaveBeenCalledWith('/api/storage/disks/nvme-health');
    expect(dlg.textContent).toContain('/dev/nvme0');
    expect(dlg.textContent).toContain('Wear 8%');
    expect(dlg.textContent).toContain('16.0 GT/s PCIe x4');
    expect(dlg.textContent).toContain('Critical');
    expect(dlg.textContent).toContain('Attention');
    expect(dlg.textContent).toContain('Replace drive soon');

    const input = dlg.querySelector('#nvme-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#nvme-list').textContent).toContain('No NVMe controllers');

    dlg.querySelector('#nvme-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-nvme-close]').click();
    expect(document.getElementById('nvme-health-dialog')).toBeNull();
  });

  it('handles native showModal/close, backdrop click, cancel, unavailable sysfs, and API errors', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, controller_count: 0, attention_count: 0, controllers: [] });
      const dlgUnavail = await openNvmeHealthDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('nvme-health-dialog')).toBeNull();

      api.get.mockRejectedValue('string failure');
      const dlgStrErr = await openNvmeHealthDialog();
      expect(dlgStrErr.querySelector('#nvme-error').textContent).toContain('string failure');
      dlgStrErr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('nvme-health-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Could not read NVMe telemetry.'));
      const dlgErr = await openNvmeHealthDialog();
      expect(dlgErr.querySelector('#nvme-error').textContent).toContain('Could not read NVMe telemetry.');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
