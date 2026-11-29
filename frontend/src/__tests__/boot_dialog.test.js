import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('../api.js', () => ({
  api: {
    get: vi.fn(),
  },
}));

import { api } from '../api.js';
import { filterBootUnits, formatDurationMs, openBootProfileDialog } from '../components/management/boot-dialog.js';

afterEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('boot-dialog', () => {
  it('formats durations and filters units cleanly including nulls', () => {
    expect(formatDurationMs(0)).toBe('0 ms');
    expect(formatDurationMs(450)).toBe('450 ms');
    expect(formatDurationMs(3250)).toBe('3.25 s');
    expect(formatDurationMs(62500)).toBe('1m 2.5s');
    const rows = [{ unit: 'docker.service' }, { unit: 'zfs-import.service' }, {}];
    expect(filterBootUnits(rows, '')).toHaveLength(3);
    expect(filterBootUnits(null, '')).toEqual([]);
    expect(filterBootUnits(null, 'zfs')).toEqual([]);
    expect(filterBootUnits(rows, 'zfs')).toEqual([rows[1]]);
  });

  it('renders boot stages, startup units, filters, refreshes, and closes', async () => {
    api.get.mockResolvedValue({
      available: true,
      summary: 'Startup finished in 15.25s',
      total_ms: 15250,
      firmware_ms: 3200,
      loader_ms: 1500,
      kernel_ms: 2100,
      initrd_ms: 1000,
      userspace_ms: 7450,
      units: [
        { unit: 'zfs-import-cache.service', duration_text: '4.200s', duration_ms: 4200 },
        { unit: 'docker.service', duration_text: '', duration_ms: 2100 },
      ],
    });

    const dlg = await openBootProfileDialog();
    expect(api.get).toHaveBeenCalledWith('/api/system/machine/boot-profile?limit=40');
    expect(dlg.textContent).toContain('15.25 s');
    expect(dlg.textContent).toContain('zfs-import-cache.service');
    expect(dlg.textContent).toContain('2.1 s');

    const input = dlg.querySelector('#hbt-filter');
    input.value = 'none';
    input.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hbt-list').textContent).toContain('No matching');

    api.get.mockResolvedValue({
      available: true,
      summary: '',
      total_ms: 0,
      firmware_ms: 0,
      loader_ms: 0,
      kernel_ms: 0,
      initrd_ms: 0,
      userspace_ms: 0,
      units: [],
    });
    dlg.querySelector('#hbt-refresh').click();
    await new Promise((r) => setTimeout(r, 0));
    expect(api.get).toHaveBeenCalledTimes(2);

    dlg.querySelector('[data-hbt-close]').click();
    expect(document.getElementById('machine-boot-dialog')).toBeNull();
  });

  it('handles showModal/close, backdrop click, cancel, unavailable, and API failures', async () => {
    const origShow = HTMLDialogElement.prototype.showModal;
    const origClose = HTMLDialogElement.prototype.close;
    HTMLDialogElement.prototype.showModal = function () {
      this.setAttribute('open', '');
    };
    HTMLDialogElement.prototype.close = function () {
      this.removeAttribute('open');
    };
    try {
      api.get.mockResolvedValue({ available: false, summary: '', total_ms: 0, units: [] });
      const dlgUnavail = await openBootProfileDialog();
      expect(dlgUnavail.textContent).toContain('not available');
      dlgUnavail.dispatchEvent(new MouseEvent('click', { bubbles: true }));
      expect(document.getElementById('machine-boot-dialog')).toBeNull();

      api.get.mockRejectedValue('boot string err');
      const dlgStrErr = await openBootProfileDialog();
      expect(dlgStrErr.querySelector('#hbt-error').textContent).toContain('boot string err');
      dlgStrErr.dispatchEvent(new Event('cancel', { cancelable: true }));
      expect(document.getElementById('machine-boot-dialog')).toBeNull();

      api.get.mockRejectedValue(new Error('Could not read system boot profile.'));
      const dlgErr = await openBootProfileDialog();
      expect(dlgErr.querySelector('#hbt-error').textContent).toContain('Could not read system boot profile.');
    } finally {
      HTMLDialogElement.prototype.showModal = origShow;
      HTMLDialogElement.prototype.close = origClose;
    }
  });
});
