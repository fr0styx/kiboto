import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterThermalZones, openThermalZonesDialog } from '../components/management/thermal-zones-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('thermal-zones-dialog', () => {
  it('filters thermal zones across zone, type, and null rows', () => {
    const rows = [{ zone: 'thermal_zone0', type: 'x86_pkg_temp' }, { zone: 'thermal_zone1', type: 'acpitz' }, {}];
    expect(filterThermalZones(rows, '')).toHaveLength(3);
    expect(filterThermalZones(null, '')).toEqual([]);
    expect(filterThermalZones(null, 'pkg')).toEqual([]);
    expect(filterThermalZones(rows, 'pkg')).toEqual([rows[0]]);
    expect(filterThermalZones(rows, 'zone1')).toEqual([rows[1]]);
    expect(filterThermalZones(rows, 'zzz')).toEqual([]);
  });

  it('renders thermal zones & cooling devices with full and sparse fields, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      throttling_count: 1,
      zones: [
        {
          zone: 'thermal_zone0',
          type: 'x86_pkg_temp',
          temp_c: 54.5,
          critical_c: 105.0,
          trip_points: [{ type: 'critical', temp_c: 105.0 }],
        },
        { zone: 'thermal_zone1', type: '', temp_c: null, critical_c: null, trip_points: [] },
      ],
      cooling_devices: [
        { device: 'cooling_device0', type: 'Processor', cur_state: 2, max_state: 10, throttled: true },
        { device: 'cooling_device1', type: 'Fan', cur_state: 0, max_state: 3, throttled: false },
      ],
    });

    const dlg = await openThermalZonesDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/thermal-zones');
    expect(dlg.textContent).toContain('x86_pkg_temp');
    expect(dlg.textContent).toContain('54.5 °C');
    expect(dlg.textContent).toContain('throttling');

    const input = dlg.querySelector('#htz-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#htz-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({ available: true, throttling_count: 0, zones: [], cooling_devices: [] });
    dlg.querySelector('#htz-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-htz-close]').click();
    expect(document.getElementById('machine-thermal-zones-dialog')).toBeNull();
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
      api.get.mockResolvedValue({ available: false, throttling_count: 0, zones: [], cooling_devices: [] });
      const dlgUnavail = await openThermalZonesDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-thermal-zones-dialog')).toBeNull();

      api.get.mockRejectedValue('raw tz err');
      const dlgStr = await openThermalZonesDialog();
      expect(dlgStr.querySelector('#htz-error').textContent).toContain('raw tz err');
      dlgStr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-thermal-zones-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Thermal API error'));
      const dlgErr = await openThermalZonesDialog();
      expect(dlgErr.querySelector('#htz-error').textContent).toContain('Thermal API error');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
