import { beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: {
    get: (...a) => apiGet(...a),
  },
}));

import { filterHardwareDevices, mountTool } from '../components/management/hardware-inventory-dialog.js';

/** The tool drawn into a host, as the Diagnostics side sheet does; `refresh` reads it again. */
async function openHardwareInventoryDialog() {
  const host = /** @type {any} */ (document.createElement('div'));
  document.body.appendChild(host);
  host.refresh = await mountTool(host);
  return host;
}

const SAMPLE = {
  pci_count: 1,
  usb_count: 1,
  pci_devices: [
    {
      slot: '00:02.0',
      device_class: 'VGA compatible controller',
      vendor: 'Intel Corporation',
      device: 'Integrated Graphics',
      driver: 'xe',
      iommu_group: '2',
    },
  ],
  usb_devices: [{ bus: '001', device: '003', usb_id: '051d:0002', description: 'Generic UPS Device' }],
};

describe('hardware-inventory-dialog', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    apiGet.mockReset();
  });

  it('filters hardware device arrays case-insensitively', () => {
    expect(filterHardwareDevices(SAMPLE.pci_devices, 'intel')).toHaveLength(1);
    expect(filterHardwareDevices(SAMPLE.pci_devices, 'nvidia')).toHaveLength(0);
    expect(filterHardwareDevices(SAMPLE.pci_devices, '')).toHaveLength(1);
  });

  it('renders PCIe devices, filters, switches to USB devices', async () => {
    apiGet.mockResolvedValueOnce(SAMPLE);
    const dlg = await openHardwareInventoryDialog();
    expect(dlg.textContent).toContain('Integrated Graphics');
    expect(dlg.textContent).toContain('IOMMU group 2');

    const filter = /** @type {HTMLInputElement} */ (dlg.querySelector('#hwi-filter'));
    filter.value = 'nomatch';
    filter.dispatchEvent(new Event('input'));
    expect(dlg.querySelector('#hwi-list')?.textContent).toContain('No matching PCIe devices');

    filter.value = '';
    filter.dispatchEvent(new Event('input'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('[data-hwi-tab="usb"]')).click();
    expect(dlg.querySelector('#hwi-list')?.textContent).toContain('Generic UPS Device');
  });

  it('displays API errors cleanly', async () => {
    apiGet.mockRejectedValueOnce(new Error('sysfs error'));
    const dlg = await openHardwareInventoryDialog();
    expect(dlg.querySelector('#hwi-error')?.textContent).toContain('sysfs error');
  });
});
