/** VMs phase 3 (ADR 0013, 0014): the PCI and graphics card page with its password-confirmed switches,
 *  and USB devices by a stable name with Attach and Detach on a running machine. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { checkWords, kindWords, openVmDevicesPage, pageHtml, stateWords } from '../components/vm/devices-page.js';
import {
  openVmUsbDialog,
  sameUsbDevice,
  usbEntryCard,
  usbMatchText,
  usbPickValue,
  usbStatusHtml,
} from '../components/vm/usb-entries.js';
import { moreItems } from '../components/vm/card.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const dev = (extra) => ({
  slot: '0000:01:00.0',
  kind: 'graphics',
  name: 'GA104 [GeForce RTX 3070]',
  vendor: 'NVIDIA Corporation',
  driver: 'nouveau',
  state: 'at_start',
  why: '',
  why_key: '',
  warnings: [],
  reserved: false,
  ...extra,
});

const PAGE = {
  managed: true,
  iommu: true,
  cpu: 'intel',
  names: true,
  checklist: [
    { id: 'firmware', state: 'ok' },
    { id: 'flags', state: 'todo' },
    { id: 'vfio', state: 'todo' },
    { id: 'remap', state: 'check' },
    { id: 'above4g', state: 'check' },
  ],
  groups: [
    {
      group: '1',
      together: false,
      devices: [
        dev({
          slot: '0000:00:02.0',
          name: 'AlderLake-S GT1',
          driver: 'i915',
          state: 'nas',
          why: 'console_gpu',
          why_key: 'srv.vm_pci_console_gpu',
        }),
      ],
    },
    {
      group: '12',
      together: true,
      devices: [
        dev({ warnings: ['apps_use', 'may_not_reset'] }),
        dev({ slot: '0000:01:00.1', kind: 'graphics_audio', name: 'HD Audio', driver: 'snd_hda_intel' }),
      ],
    },
    { group: '0', together: false, devices: [dev({ slot: '0000:00:00.0', kind: 'bridge', name: 'Host bridge' })] },
  ],
  reserved: [],
};

beforeEach(() => {
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('PCI and graphics cards (ADR 0013)', () => {
  it('shows names, groups, refusals, warnings and the switch only where a card may be kept', () => {
    const root = document.createElement('div');
    root.innerHTML = String(pageHtml(PAGE));
    expect(root.textContent).toContain('GA104 [GeForce RTX 3070]');
    expect(root.textContent).toContain('These go to a machine together');
    expect(root.textContent).toContain('the graphics card this Kiboto shows its own screen on');
    expect(root.textContent).toContain('recovery menu');
    expect(root.textContent).toContain('It loses it while the machine runs');
    expect(root.textContent).toContain('may not reset');
    expect(root.textContent).not.toContain('Host bridge'); // a group of bridges only is left out
    const keeps = [...root.querySelectorAll('input[data-keep]')].map((b) => b.getAttribute('data-keep'));
    expect(keeps).toEqual(['0000:01:00.0']); // not the console card, not the sound part (it goes with its card)
    expect(/** @type {HTMLInputElement} */ (root.querySelector('input[data-keep]')).checked).toBe(false); // off
    expect(root.querySelector('[data-iommu="on"]')).not.toBeNull();
  });

  it('is read-only on the Companion and says how the host does it', () => {
    const root = document.createElement('div');
    root.innerHTML = String(pageHtml({ ...PAGE, managed: false, names: false, groups: [] }));
    expect(root.querySelector('input[data-keep]')).toBeNull();
    expect(root.querySelector('[data-iommu]')).toBeNull();
    expect(root.textContent).toContain('Tools → System Devices');
    expect(root.textContent).toContain('pciutils');
    expect(root.textContent).toContain('No IOMMU groups yet');
  });

  it('words the states, the kinds and every checklist line', () => {
    expect(stateWords(dev({ state: 'in_use', used_by: 'gaming' }))).toBe('In use by gaming');
    expect(stateWords(dev({ state: 'reserved' }))).toContain('next start');
    expect(stateWords(dev({ state: 'ready' }))).toBe('Ready for machines');
    expect(stateWords(dev({ state: 'at_start', driver: '' }))).toContain('no driver');
    expect(stateWords(dev({ state: 'nas' }))).toBe('Used by this Kiboto (nouveau)');
    expect(stateWords(dev({ state: 'nas', driver: '' }))).toBe('No driver');
    expect(kindWords('nvme')).toBe('NVMe drive');
    expect(kindWords('something')).toBe('PCI device');
    const words = [
      ['firmware', 'ok', 'on in the firmware'],
      ['firmware', 'check', 'VT-d'],
      ['flags', 'ok', 'on in the system'],
      ['flags', 'restart', 'Restart this Kiboto'],
      ['vfio', 'ok', 'is loaded'],
      ['vfio', 'restart', 'next start'],
      ['vfio', 'todo', 'when a machine'],
      ['remap', 'ok', 'is on'],
      ['remap', 'firmware', 'some cards'],
      ['remap', 'check', 'can’t tell'],
      ['above4g', 'check', 'Above 4G'],
    ];
    for (const [id, state, part] of words) expect(checkWords({ id, state }, 'intel')).toContain(part);
    expect(checkWords({ id: 'flags', state: 'todo' }, '')).toContain('Intel and AMD only');
  });

  it('asks for the password when the server does, then sends it', async () => {
    api.get.mockResolvedValue(PAGE);
    const refusal = Object.assign(new Error('Confirm'), {
      error: 'vmpci_password_needed',
      body: { code_needed: false },
    });
    api.post.mockRejectedValueOnce(refusal).mockResolvedValueOnce({ reserved: ['0000:01:00.0'], restart: true });
    const modal = await openVmDevicesPage();
    await flush();
    const box = /** @type {HTMLInputElement} */ (modal.querySelector('input[data-keep]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    const pw = /** @type {HTMLInputElement} */ (document.getElementById('elevation-password'));
    expect(pw).not.toBeNull();
    expect(document.getElementById('elevation-code')).toBeNull(); // no second step on this account
    pw.value = 'Dummy-Other-77';
    document.getElementById('elevation-allow').click();
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/vms/devices/pci/0000%3A01%3A00.0/reserve', {
      on: true,
      current_password: 'Dummy-Other-77',
      mfa_code: '',
    });
    expect(showToast).toHaveBeenLastCalledWith('Saved. Restart this Kiboto to finish.', 'success');
  });

  it('says when only the running system version keeps the card', async () => {
    api.get.mockResolvedValue(PAGE);
    api.post.mockResolvedValueOnce({ reserved: ['0000:01:00.0'], restart: true, every_kernel: false });
    const modal = await openVmDevicesPage();
    await flush();
    const box = /** @type {HTMLInputElement} */ (modal.querySelector('input[data-keep]'));
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith(
      'Saved. Restart this Kiboto to finish. Older system versions in the boot menu do not keep the card.',
      'warning'
    );
  });

  it('turns on the IOMMU and says when a change was refused or the page could not load', async () => {
    api.get.mockResolvedValue(PAGE);
    api.post.mockResolvedValueOnce({ on: true, restart: true });
    const modal = await openVmDevicesPage();
    await flush();
    /** @type {HTMLElement} */ (modal.querySelector('[data-iommu="on"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/devices/iommu', { on: true });
    expect(showToast).toHaveBeenLastCalledWith('The IOMMU is turned on. Restart this Kiboto to finish.', 'success');
    api.post.mockRejectedValueOnce(Object.assign(new Error('Stop keeping cards first.'), { error: 'x' }));
    /** @type {HTMLElement} */ (modal.querySelector('[data-iommu="on"]')).click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('Not changed: Stop keeping cards first.', 'error');
    api.get.mockRejectedValueOnce(new Error('offline'));
    const again = await openVmDevicesPage();
    expect(again.textContent).toContain('Could not look at the PCI devices: offline');
  });
});

describe('USB devices by a stable name (ADR 0014)', () => {
  it('tells two sticks of one model apart', () => {
    const a = { vendor_id: '10c4', product_id: 'ea60', serial: 'A1', sysfs_path: '1-2' };
    expect(sameUsbDevice(a, { ...a })).toBe(true);
    expect(sameUsbDevice(a, { ...a, serial: 'B2', sysfs_path: '1-3' })).toBe(false);
    expect(sameUsbDevice({ ...a, serial: '' }, { ...a, serial: '', sysfs_path: '1-3' })).toBe(false);
    expect(sameUsbDevice({ vendor_id: '10c4', product_id: 'ea60' }, a)).toBe(true); // an old entry by model
    expect(sameUsbDevice(a, { ...a, product_id: 'ea61' })).toBe(false);
    expect(usbPickValue({ ...a, product: 'Stick' })).toMatchObject({
      serial: 'A1',
      sysfs_path: '1-2',
      description: 'Stick',
    });
  });

  it('says how a device is found, keeps its name and the switch (on for new entries)', () => {
    expect(usbMatchText({ serial: 'A1' })).toContain('serial number');
    expect(usbMatchText({ sysfs_path: '1-2' })).toContain('keep it in this socket');
    expect(usbMatchText({ match: 'model' })).toContain('any device like it');
    const entry = { vendor_id: '10c4', product_id: 'ea60', description: 'Sonoff Zigbee', serial: 'A1' };
    const removed = vi.fn();
    const card = usbEntryCard(entry, removed);
    expect(card.textContent).toContain('Sonoff Zigbee');
    expect(card.textContent).toContain('10c4:ea60');
    const auto = /** @type {HTMLInputElement} */ (card.querySelector('.vmu-auto'));
    expect(auto.checked).toBe(true);
    auto.checked = false;
    auto.dispatchEvent(new Event('change'));
    const label = /** @type {HTMLInputElement} */ (card.querySelector('.vmu-label'));
    label.value = 'Zigbee stick ';
    label.dispatchEvent(new Event('input'));
    expect(entry).toMatchObject({ auto_attach: false, label: 'Zigbee stick' });
    /** @type {HTMLElement} */ (card.querySelector('.btn-remove-usb')).click();
    expect(removed).toHaveBeenCalled();
    expect(usbEntryCard({ vendor_id: '1', product_id: '2', auto_attach: false }, vi.fn()).textContent).toContain(
      'USB device'
    );
  });

  it('offers Attach, Detach and a re-match by state, and shows the notes', () => {
    const root = document.createElement('div');
    root.innerHTML = String(
      usbStatusHtml({
        running: true,
        devices: [
          { key: 'u1', label: 'Zigbee', match: 'serial', plugged: true, attached: true },
          { key: 'u2', description: 'UPS', match: 'port', plugged: true, attached: false },
          { key: 'u3', description: 'Cam', match: 'port', plugged: false, why: 'not_plugged', rematch: true },
          { key: 'u4', description: 'Dongle', match: 'port', plugged: false, why: 'other_in_socket' },
          { key: 'u5', description: 'Radio', match: 'serial', plugged: false, why: 'serial_repeats' },
          { key: 'u6', description: 'Twin', match: 'model', plugged: false, why: 'two_of_model' },
          { key: 'u7', description: 'Gone', match: 'serial', plugged: false, why: 'not_plugged' },
        ],
        notes: [{ text_key: 'srv.vmusb_unplugged', params: { device: 'Zigbee' }, text: 'Zigbee was unplugged.' }],
      })
    );
    const acts = (key) =>
      [...root.querySelectorAll(`[data-usb-key="${key}"] [data-usb-act]`)].map((b) => b.getAttribute('data-usb-act'));
    expect(acts('u1')).toEqual(['detach']);
    expect(acts('u2')).toEqual(['attach']);
    expect(acts('u3')).toEqual(['rematch']);
    expect(root.textContent).toContain('Plugged in elsewhere?');
    expect(root.textContent).toContain('Another device is in its socket.');
    expect(root.textContent).toContain('say the same serial number');
    expect(root.textContent).toContain('Two devices like Twin are plugged in.');
    expect(root.textContent).toContain('Not plugged in');
    expect(root.textContent).toContain('Zigbee was unplugged.');
    root.innerHTML = String(usbStatusHtml({ running: false, devices: [], notes: [] }));
    expect(root.textContent).toContain('No host USB devices');
  });

  it('attaches from the dialog and the card menu offers it', async () => {
    const status = {
      running: true,
      devices: [{ key: 'u2', description: 'UPS', match: 'port', plugged: true, attached: false }],
      notes: [],
    };
    api.get.mockResolvedValue(status);
    api.post.mockResolvedValue({ ...status, devices: [{ ...status.devices[0], attached: true }] });
    const modal = await openVmUsbDialog({ id: 'vm-a', name: 'ha' });
    /** @type {HTMLElement} */ (modal.querySelector('[data-usb-act="attach"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-a/usb/attach', { key: 'u2' });
    expect(modal.querySelector('[data-usb-act="detach"]')).not.toBeNull();
    api.post.mockRejectedValueOnce(new Error('busy'));
    /** @type {HTMLElement} */ (modal.querySelector('[data-usb-act="detach"]')).click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('Not done: busy', 'error');
    const vm = {
      id: 'vm-a',
      name: 'ha',
      state: 'running',
      usb_passthrough: [{ vendor_id: '10c4', product_id: 'ea60' }],
    };
    // the devices are a section of the machine's page now, not an item of the short "⋯" (VM redesign)
    expect(moreItems(vm).map((i) => i.cmd)).not.toContain('usb');
    api.get.mockRejectedValueOnce(new Error('offline'));
    const again = await openVmUsbDialog({ id: 'vm-b', name: 'b' });
    expect(again.textContent).toContain('Could not look at the USB devices: offline');
  });
});
