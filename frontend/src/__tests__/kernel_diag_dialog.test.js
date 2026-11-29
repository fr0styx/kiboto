import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { openKernelDiagDialog, subsystemLabel } from '../components/management/kernel-diag-dialog.js';

const SAMPLE = {
  dmesg_available: true,
  dmesg_note: '',
  include_warnings: false,
  entry_count: 1,
  storage_error_count: 1,
  memory_error_count: 0,
  entries: [{ timestamp: '2026-11-28T19:35:02', subsystem: 'storage', message: 'nvme0n1: I/O timeout' }],
  firmware: {
    kernel_release: '6.12.118',
    architecture: 'x86_64',
    uefi: true,
    bios_vendor: 'EDK II',
    bios_version: '2025.02',
    bios_date: '11/08/2025',
    product_name: 'Kiboto NAS',
    board_name: 'ZNAS-1',
  },
};

describe('kernel-diag-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('returns localized subsystem labels', () => {
    expect(subsystemLabel('storage')).toBe('Storage');
    expect(subsystemLabel('memory')).toContain('Memory');
    expect(subsystemLabel('network')).toBe('Network');
    expect(subsystemLabel('usb')).toBe('USB');
    expect(subsystemLabel('thermal')).toContain('Thermal');
    expect(subsystemLabel('other')).toBe('Kernel');
  });

  it('displays firmware and kernel errors and toggles warnings', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    apiGet.mockResolvedValueOnce({ ...SAMPLE, include_warnings: true, entry_count: 0, entries: [] });

    const dlg = await openKernelDiagDialog();
    expect(dlg.textContent).toContain('6.12.118');
    expect(dlg.textContent).toContain('EDK II');
    expect(dlg.textContent).toContain('nvme0n1: I/O timeout');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('#kd-toggle-warn')).click();
    await vi.waitFor(() =>
      expect(apiGet).toHaveBeenLastCalledWith('/api/system/machine/kernel-diagnostics?include_warnings=true&limit=80')
    );
    expect(dlg.textContent).toContain('No kernel errors logged');

    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-kd-close]')).click();
    expect(document.getElementById('machine-kernel-diag-dialog')).toBeNull();
  });

  it('handles restricted dmesg and API errors cleanly', async () => {
    apiGet.mockResolvedValueOnce({ ...SAMPLE, dmesg_available: false, dmesg_note: 'restricted' });
    const dlgR = await openKernelDiagDialog();
    expect(dlgR.textContent).toContain('restricted');
    /** @type {HTMLButtonElement} */ (dlgR.querySelector('[data-kd-close]')).click();

    apiGet.mockRejectedValueOnce(new Error('door offline'));
    const dlgErr = await openKernelDiagDialog();
    expect(dlgErr.querySelector('#kd-error')?.textContent).toContain('door offline');
    /** @type {HTMLButtonElement} */ (dlgErr.querySelector('[data-kd-close]')).click();
  });
});
