import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterWakeupDevices, openAcpiWakeupDialog } from '../components/management/acpi-wakeup-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('acpi-wakeup-dialog', () => {
  it('filters wakeup devices by mode, fields, and null rows', () => {
    const rows = [
      { device: 'XHC', sleep_state: 'S4', enabled: true, sysfs_node: 'pci:0000:00:14.0' },
      { device: 'GLAN', sleep_state: 'S3', enabled: false, sysfs_node: 'pci:0000:00:1f.6' },
      {},
    ];
    expect(filterWakeupDevices(rows, 'all', '')).toHaveLength(3);
    expect(filterWakeupDevices(null, 'all', '')).toEqual([]);
    expect(filterWakeupDevices(rows, 'enabled', '')).toEqual([rows[0]]);
    expect(filterWakeupDevices(rows, 'all', '1f.6')).toEqual([rows[1]]);
    expect(filterWakeupDevices(rows, 'all', 'S3')).toEqual([rows[1]]);
    expect(filterWakeupDevices(rows, 'all', 'zzz')).toEqual([]);
  });

  it('renders armed & disabled devices, toggles mode, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      sleep_states: ['freeze', 'mem'],
      mem_sleep_active: 'deep',
      enabled_count: 1,
      total_count: 2,
      devices: [
        { device: 'XHC', sleep_state: 'S4', enabled: true, sysfs_node: 'pci:0000:00:14.0' },
        { device: 'PWRB', sleep_state: '', enabled: false, sysfs_node: '' },
      ],
    });

    const dlg = await openAcpiWakeupDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/acpi-wakeup');
    expect(dlg.textContent).toContain('XHC');
    expect(dlg.textContent).toContain('deep');

    dlg.querySelector('[data-hacp-mode="enabled"]').click();
    expect(dlg.querySelector('#hacp-list').textContent).toContain('XHC');
    expect(dlg.querySelector('#hacp-list').textContent).not.toContain('PWRB');
    dlg.querySelector('[data-hacp-mode="all"]').click();

    const input = dlg.querySelector('#hacp-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hacp-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({
      available: true,
      sleep_states: [],
      mem_sleep_active: '',
      enabled_count: 0,
      total_count: 0,
      devices: [],
    });
    dlg.querySelector('#hacp-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hacp-close]').click();
    expect(document.getElementById('machine-acpi-wakeup-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, devices: [] });
      const dlgUnavail = await openAcpiWakeupDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-acpi-wakeup-dialog')).toBeNull();

      api.get.mockRejectedValue('raw acpi err');
      const dlgStr = await openAcpiWakeupDialog();
      expect(dlgStr.querySelector('#hacp-error').textContent).toContain('raw acpi err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-acpi-wakeup-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('ACPI wakeup error'));
      const dlgErr = await openAcpiWakeupDialog();
      expect(dlgErr.querySelector('#hacp-error').textContent).toContain('ACPI wakeup error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
