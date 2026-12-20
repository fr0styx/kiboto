/** A graphics card in a machine (vm_gpu): its choices in the machine's settings (all functions, the
 *  card as the screen, its own vBIOS read or uploaded), no browser screen for a machine whose card is
 *  its screen, and the one-click Gaming PC with its card picker. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { bindGpuOptions, functionsOf, gpuOptionsHtml, isDisplay } from '../components/vm/gpu-options.js';
import {
  MOONLIGHT_URL,
  SUNSHINE_URL,
  gamingHtml,
  gamingPayload,
  gamingProblem,
  gpuChoices,
  loadGpus,
} from '../components/vm/gaming-pc.js';
import { systemTiles } from '../components/vm/create-picker.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { hasScreen } from '../components/vm/card.js';
import { openVmEditModal } from '../components/vm/edit-modal.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), postRaw: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
  ApiError: class ApiError extends Error {
    static async from(res) {
      return new this(res.message || 'refused');
    }
  },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const flush = async (n = 8) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};

const GROUPS = [
  {
    group_id: '12',
    devices: [
      { slot: '0000:01:00.0', class_code: '030000' },
      { slot: '0000:01:00.1', class_code: '040300' },
    ],
  },
  { group_id: '13', devices: [{ slot: '0000:02:00.0', class_code: '020000' }] },
];

const PAGE = {
  iommu: true,
  groups: [
    {
      group: '1',
      devices: [
        { slot: '0000:00:02.0', kind: 'graphics', vendor: 'Intel', name: 'UHD 770', why: 'console_gpu' },
        { slot: '0000:00:1f.3', kind: 'audio', why: '' },
      ],
    },
    {
      group: '12',
      devices: [
        {
          slot: '0000:01:00.0',
          kind: 'graphics',
          vendor: 'NVIDIA',
          name: 'RTX 3060',
          why: '',
          warnings: ['may_not_reset'],
        },
        { slot: '0000:01:00.1', kind: 'graphics_audio', why: '' },
      ],
    },
  ],
};

describe('a graphics card’s choices in the machine’s settings', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
  });

  it('knows a display card and the functions of its slot', () => {
    expect(isDisplay({ class_code: '030000' })).toBe(true);
    expect(isDisplay({ class_code: '0x030200' })).toBe(true);
    expect(isDisplay({ class_code: '040300' })).toBe(false);
    expect(functionsOf('01:00.0', GROUPS)).toEqual(['01:00.0', '01:00.1']);
    expect(functionsOf('0000:02:00.0', GROUPS)).toEqual(['02:00.0']);
    expect(functionsOf('03:00.0', null)).toEqual([]);
  });

  it('offers all functions only with a sound part, warns about the screen, and reads only on Kiboto OS', () => {
    const box = document.createElement('div');
    box.innerHTML = String(gpuOptionsHtml({ slot: '01:00.0' }, ['01:00.0', '01:00.1']));
    expect(box.querySelector('[data-gpu-opt="all_functions"]')).not.toBeNull();
    expect(box.querySelector('[data-gpu-opt="primary"]').checked).toBe(false);
    expect(box.querySelector('.is-warn')).toBeNull();
    expect(box.querySelector('[data-gpu-rom="read"]')).not.toBeNull();
    expect(box.querySelector('[data-gpu-rom="remove"]')).toBeNull();
    expect(box.textContent).toContain('Starts with the vBIOS the card has.');
    box.innerHTML = String(gpuOptionsHtml({ slot: '02:00.0', primary: true, rom: true }, ['02:00.0'], false));
    expect(box.querySelector('[data-gpu-opt="all_functions"]')).toBeNull();
    expect(box.querySelector('.is-warn').textContent).toContain('the browser console shows no picture');
    expect(box.querySelector('.is-warn').textContent).toContain('Sunshine');
    expect(box.querySelector('[data-gpu-rom="read"]')).toBeNull(); // the Companion: an upload only
    expect(box.querySelector('[data-gpu-rom="remove"]')).not.toBeNull();
    expect(box.textContent).toContain('Starts with its own vBIOS file.');
  });

  /** The list under the cards, as the settings draw it, with its entries. */
  function mount(entries, canRead = true) {
    const box = document.createElement('div');
    document.body.appendChild(box);
    const draw = () => {
      box.innerHTML = entries.map((e) => String(gpuOptionsHtml(e, ['01:00.0', '01:00.1'], canRead))).join('');
    };
    draw();
    const redraw = vi.fn(draw);
    bindGpuOptions(box, 'vm-1', () => entries, redraw);
    return { box, redraw };
  }

  it('a switch changes the entry, which is saved with the settings', () => {
    const entries = [{ slot: '01:00.0', name: 'GPU' }];
    const { box, redraw } = mount(entries);
    const all = /** @type {HTMLInputElement} */ (box.querySelector('[data-gpu-opt="all_functions"]'));
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    expect(entries[0]).toEqual({ slot: '01:00.0', name: 'GPU', all_functions: true });
    expect(redraw).toHaveBeenCalled();
    expect(document.activeElement).toBe(box.querySelector('[data-gpu-opt="all_functions"]'));
    const primary = /** @type {HTMLInputElement} */ (box.querySelector('[data-gpu-opt="primary"]'));
    primary.checked = true;
    primary.dispatchEvent(new Event('change', { bubbles: true }));
    expect(box.querySelector('.is-warn')).not.toBeNull();
    const off = /** @type {HTMLInputElement} */ (box.querySelector('[data-gpu-opt="all_functions"]'));
    off.checked = false;
    off.dispatchEvent(new Event('change', { bubbles: true }));
    expect(entries[0]).toEqual({ slot: '01:00.0', name: 'GPU', primary: true });
  });

  it('uploads a .rom file at once and says when the server refused it', async () => {
    const entries = [{ slot: '01:00.0' }];
    const { box } = mount(entries);
    api.postRaw.mockResolvedValueOnce({ ok: true });
    const input = /** @type {HTMLInputElement} */ (box.querySelector('[data-gpu-rom="upload"]'));
    const file = new File([new Uint8Array([0x55, 0xaa])], 'card.rom');
    Object.defineProperty(input, 'files', { value: [file] });
    input.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(api.postRaw).toHaveBeenCalledWith('/api/vms/vm-1/pci/01%3A00.0/rom', file, {
      headers: { 'Content-Type': 'application/octet-stream' },
    });
    expect(entries[0].rom).toBe(true);
    expect(showToast).toHaveBeenLastCalledWith('Saved. The machine uses it from its next start.', 'success');
    api.postRaw.mockResolvedValueOnce({ ok: false, message: 'This is not a vBIOS' });
    const again = /** @type {HTMLInputElement} */ (box.querySelector('[data-gpu-rom="upload"]'));
    Object.defineProperty(again, 'files', { value: [file] });
    again.dispatchEvent(new Event('change', { bubbles: true }));
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('The vBIOS was not changed: This is not a vBIOS', 'error');
  });

  it('reads the vBIOS with the admin’s password, and goes back to the card’s own', async () => {
    const entries = [{ slot: '01:00.0' }];
    const { box } = mount(entries);
    api.post
      .mockRejectedValueOnce(Object.assign(new Error('Confirm'), { error: 'vmpci_password_needed', body: {} }))
      .mockResolvedValueOnce({ rom: true, size: 65536 });
    /** @type {HTMLButtonElement} */ (box.querySelector('[data-gpu-rom="read"]')).click();
    await flush();
    expect(document.body.textContent).toContain('The machine must be off.');
    /** @type {HTMLInputElement} */ (document.getElementById('elevation-password')).value = 'Dummy-Other-77';
    document.getElementById('elevation-allow').click();
    await flush();
    expect(api.post).toHaveBeenLastCalledWith('/api/vms/vm-1/pci/01%3A00.0/rom/read', {
      current_password: 'Dummy-Other-77',
      mfa_code: '',
    });
    expect(entries[0].rom).toBe(true);
    api.delete.mockResolvedValueOnce({ rom: false });
    /** @type {HTMLButtonElement} */ (box.querySelector('[data-gpu-rom="remove"]')).click();
    await flush();
    expect(api.delete).toHaveBeenCalledWith('/api/vms/vm-1/pci/01%3A00.0/rom');
    expect(entries[0].rom).toBeUndefined();
    api.post.mockRejectedValueOnce(new Error('Stop the machine first.'));
    /** @type {HTMLButtonElement} */ (box.querySelector('[data-gpu-rom="read"]')).click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith('The vBIOS was not changed: Stop the machine first.', 'error');
  });

  it('shows the choices under a chosen graphics card in the machine’s settings, and saves them', async () => {
    const vm = {
      id: 'v1',
      name: 'game',
      state: 'stopped',
      vcpus: 2,
      ram_gb: 4,
      pci_passthrough: [{ slot: '01:00.0', name: 'GPU' }],
    };
    vmState.list = [structuredClone(vm)];
    vmState.telemetry = { memory_budget: { safe_slider_max_gb: 16 }, cpu_capacity: { host_threads: 8 } };
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/v1') return structuredClone(vm); // read fresh, as the server answers
      if (url === '/api/vms/iommu-groups')
        return {
          iommu_enabled: true,
          binds_at_start: true,
          groups: GROUPS.map((g) => ({
            ...g,
            devices: g.devices.map((d) => ({ ...d, driver: 'vfio-pci', vfio_ready: true, name: 'card' })),
          })),
        };
      return [];
    });
    await openVmEditModal('v1');
    await flush(12);
    const list = /** @type {HTMLElement} */ (document.getElementById('vm-edit-pci-list'));
    expect(list.querySelectorAll('.vm-gpu-opts')).toHaveLength(1); // the card, not its sound part or the network card
    const all = /** @type {HTMLInputElement} */ (list.querySelector('[data-gpu-opt="all_functions"]'));
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    const nic = /** @type {HTMLInputElement} */ (list.querySelector('.vm-pci-check[data-slot="02:00.0"]'));
    nic.checked = true;
    nic.dispatchEvent(new Event('change', { bubbles: true }));
    expect(document.activeElement).toBe(list.querySelector('.vm-pci-check[data-slot="02:00.0"]'));
    expect(list.querySelector('[data-gpu-opt="all_functions"]').checked).toBe(true); // drawn again, still on
    api.put.mockResolvedValue(vm);
    /** @type {HTMLElement} */ (document.getElementById('vm-edit-submit'))?.click();
    await flush(12);
    const sent = api.put.mock.calls.find((c) => c[0] === '/api/vms/v1')?.[1];
    expect(sent?.pci_passthrough).toEqual([
      { slot: '01:00.0', name: 'GPU', all_functions: true },
      { slot: '02:00.0', name: 'Network card' },
    ]);
  });

  it('a machine whose card is its screen has no picture in the browser', () => {
    expect(hasScreen({ video_adapter: 'vga', pci_passthrough: [{ slot: '01:00.0' }] })).toBe(true);
    expect(hasScreen({ video_adapter: 'vga', pci_passthrough: [{ slot: '01:00.0', primary: true }] })).toBe(false);
    expect(hasScreen({ video_adapter: 'none' })).toBe(false);
  });
});

describe('the Gaming PC', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    delete (/** @type {any} */ (globalThis).kibotoUser);
    vmState.list = [];
    vmState.networks = [];
    vmState.telemetry = { cpu_capacity: { host_threads: 8 }, memory_budget: { safe_slider_max_gb: 12 } };
    vmState.reload = vi.fn();
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/catalog') return [{ id: 'virtio-win', name: 'VirtIO drivers', category: 'drivers' }];
      if (url === '/api/vms/isos') return [{ name: 'Win11_x64.iso', path: '/isos/Win11_x64.iso' }];
      if (url === '/api/vms/devices/pci') return PAGE;
      if (url === '/api/jobs') return { active: [], history: [] };
      return [];
    });
    api.post.mockImplementation(async (url) => {
      if (url.startsWith('/api/vms/catalog/')) return { status: 'already_present', path: '/isos/virtio-win.iso' };
      if (url === '/api/vms') return { id: 'vm-new' };
      return {};
    });
  });

  it('lists the graphics cards with the PCI page’s reasons', async () => {
    const cards = gpuChoices(PAGE);
    expect(cards.map((c) => [c.slot, c.name, c.ok])).toEqual([
      ['00:02.0', 'Intel UHD 770', false],
      ['01:00.0', 'NVIDIA RTX 3060', true],
    ]);
    expect(cards[0].notes[0]).toContain('its own screen');
    expect(cards[1].notes[0]).toContain('may not reset');
    expect(gpuChoices(null)).toEqual([]);
    const s = /** @type {any} */ ({});
    await loadGpus(s);
    expect(s.gpuSlot).toBe('01:00.0'); // the first card a machine may have
    const box = document.createElement('div');
    box.innerHTML = String(gamingHtml(s));
    const radios = [...box.querySelectorAll('input[name="vmx-gpu"]')].map((r) => /** @type {HTMLInputElement} */ (r));
    expect(radios.map((r) => [r.value, r.disabled, r.checked])).toEqual([
      ['00:02.0', true, false],
      ['01:00.0', false, true],
    ]);
    const links = [...box.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(links).toEqual([SUNSHINE_URL, MOONLIGHT_URL]);
    box.innerHTML = String(gamingHtml({ gpus: null }));
    expect(box.textContent).toContain('Looking for graphics cards');
    box.innerHTML = String(gamingHtml({ gpus: [], gpuIommu: false }));
    expect(box.textContent).toContain('Turn on the IOMMU');
    box.innerHTML = String(gamingHtml({ gpus: [], gpuIommu: true }));
    expect(box.textContent).toContain('no graphics card a machine can have');
    expect(gamingProblem({ gpuSlot: '' })).toBe('Choose the graphics card the machine gets.');
    expect(gamingPayload({ name: 'x' }, s)).toEqual({
      name: 'x',
      preset: 'gaming',
      windows_speed: true,
      pci_passthrough: [{ slot: '01:00.0', name: 'NVIDIA RTX 3060', all_functions: true }],
    });
  });

  it('is offered only to an account that may change the host', () => {
    expect(systemTiles([]).some((x) => x.gaming)).toBe(true);
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    expect(systemTiles([]).some((x) => x.gaming)).toBe(false);
  });

  it('makes Windows with the picked card whole and the speed settings on', async () => {
    openVmCreateWizard();
    await flush();
    const wiz = /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
    /** @type {HTMLElement} */ (wiz.querySelector('.vmcr-sys[data-gaming="1"]')).click();
    expect(wiz.querySelector('.vmcr-sys[data-gaming="1"]').getAttribute('aria-pressed')).toBe('true');
    expect(wiz.querySelector('.vmcr-about h3').textContent).toBe('About Gaming PC');
    await flush();
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="next"]')).click();
    expect(wiz.querySelector('.vm-gaming-gpu')).not.toBeNull();
    const picked = /** @type {HTMLInputElement} */ (wiz.querySelector('input[name="vmx-gpu"]:checked'));
    expect(picked.value).toBe('01:00.0');
    picked.checked = false;
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="next"]')).click();
    expect(wiz.querySelector('.vmx-wiz-problem').textContent).toBe('Choose the graphics card the machine gets.');
    picked.checked = true;
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="next"]')).click();
    expect(wiz.dataset.step).toBe('3');
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="next"]')).click();
    expect(wiz.textContent).toContain('NVIDIA RTX 3060 (01:00.0)');
    expect(wiz.textContent).toContain('Give it the graphics card with its sound');
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="create"]')).click();
    await flush(12);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body).toMatchObject({
      name: 'Gaming PC',
      os_family: 'windows',
      preset: 'gaming',
      windows_speed: true,
      disk_size_gb: 128,
      iso_path: '/isos/Win11_x64.iso',
      driver_iso_path: '/isos/virtio-win.iso',
      pci_passthrough: [{ slot: '01:00.0', name: 'NVIDIA RTX 3060', all_functions: true }],
    });
  });

  it('Windows 11 without the card stays as it was', async () => {
    openVmCreateWizard();
    await flush();
    const wiz = /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
    /** @type {HTMLElement} */ (wiz.querySelector('.vmcr-sys[data-gaming="1"]')).click();
    /** @type {HTMLElement} */ (wiz.querySelector('.vmcr-sys[data-choice="windows"]:not([data-gaming])')).click();
    /** @type {HTMLElement} */ (wiz.querySelector('.vmx-dlg-foot > [data-wiz="next"]')).click();
    expect(wiz.querySelector('.vm-gaming-gpu')).toBeNull();
  });
});
