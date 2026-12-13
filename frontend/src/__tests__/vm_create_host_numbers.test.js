/** VMs report 18: the new-machine flow uses this NAS's numbers, fetched when the VM window has not;
 *  since the full form was merged in (VM redesign) its ready sizes and "More options" live there. */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard, sizeOf, SIZES } from '../components/vm/create-wizard.js';

const flush = () => new Promise((r) => setTimeout(r, 20));
const wiz = () => /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
const q = (sel) => /** @type {HTMLInputElement} */ (wiz().querySelector(sel));

function serve(tel) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return tel;
    if (url === '/api/vms/catalog') return [{ id: 'haos', name: 'Home Assistant OS', downloaded: true }];
    if (url === '/api/vms/usb-picker')
      return [
        { vendor_id: '1d6b', product_id: '0002', is_root_hub: true, description: 'root hub' },
        { vendor_id: '10c4', product_id: 'ea60', description: 'Zigbee' },
      ];
    return [];
  });
}

describe('new machine from Settings (VMs report 18)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
    vmState.telemetry = null;
    vmState.list = [];
  });

  it('fetches the host numbers first and keeps the size inside them; More options can go past the safe limit', async () => {
    vmState.telemetry = null;
    const get = serve({
      memory_budget: { safe_slider_max_gb: 11, total_host_ram_gb: 16 },
      cpu_capacity: { host_threads: 4 },
    });
    openVmCreateWizard({ isoPath: '/isos/My Distro 1.0.iso' });
    await flush();
    expect(get).toHaveBeenCalledWith('/api/vms/telemetry');
    expect(q('#vmx-wiz-name').value).toBe('My Distro 1.0'); // named after the disc
    /** @type {HTMLElement} */ (wiz().querySelector('[data-wiz="next"]')).click();
    expect(q('#vmx-wiz-ram').max).toBe('11');
    // the ready sizes, kept inside this NAS: Large asks 4 CPUs and 8 GB, both fit
    /** @type {HTMLElement} */ (wiz().querySelector('[data-size="large"]')).click();
    expect(q('#vmx-wiz-cpu').value).toBe('4');
    expect(q('#vmx-wiz-ram').value).toBe('8');
    expect(q('#vmx-wiz-disk-gb').value).toBe('80');
    expect(wiz().querySelector('[data-size="large"]').getAttribute('aria-pressed')).toBe('true');
    q('#vmx-wiz-cpu').value = '3';
    q('#vmx-wiz-cpu').dispatchEvent(new Event('input', { bubbles: true }));
    expect(wiz().querySelector('[data-size="large"]').getAttribute('aria-pressed')).toBe('false');
    const over = q('#vmx-wiz-override');
    over.checked = true;
    over.dispatchEvent(new Event('change', { bubbles: true }));
    expect(q('#vmx-wiz-ram').max).toBe('16');
  });

  it('knows which ready size the numbers are', () => {
    vmState.telemetry = { memory_budget: { safe_slider_max_gb: 32 }, cpu_capacity: { host_threads: 16 } };
    expect(sizeOf({ ...SIZES.medium })).toBe('medium');
    expect(sizeOf({ vcpus: 3, ram_gb: 4, disk_size_gb: 40 })).toBe('');
  });

  it("the USB list leaves out the NAS's root hubs (VMs report 26)", async () => {
    vmState.telemetry = { memory_budget: { safe_slider_max_gb: 8 }, cpu_capacity: { host_threads: 4 } };
    serve(vmState.telemetry);
    openVmCreateWizard();
    await flush();
    /** @type {HTMLElement} */ (wiz().querySelector('[data-choice="haos"]')).click();
    /** @type {HTMLElement} */ (wiz().querySelector('[data-wiz="next"]')).click(); // Customize first (vmui-a)
    const sticks = [...wiz().querySelectorAll('input[data-usb]')].map(
      (b) => /** @type {HTMLElement} */ (b).dataset.usb
    );
    expect(sticks).toEqual(['10c4:ea60']);
  });
});
