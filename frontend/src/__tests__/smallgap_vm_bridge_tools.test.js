/** smallgap: "Create a bridge…" under the network choices (no made-up br0), and the guest tools put
 *  in from a machine's page (Copy the line for Linux, the disc for Windows). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import {
  bindBridgeLink,
  bridgeNoteHtml,
  hasBridge,
  mayMakeBridge,
  networkChoices,
  openBridgeSettings,
} from '../components/vm/edit-extra.js';
import { copyToClipboard } from '../components/vm/console.js';
import {
  bindGuestTools,
  forgetTools,
  insertDisc,
  loadTools,
  toolsMissing,
  toolsPanelHtml,
} from '../components/vm/guest-tools.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../components/vm/console.js', async (orig) => ({
  .../** @type {object} */ (await orig()),
  copyToClipboard: vi.fn(async () => true),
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
const ADMIN = { scopes: ['*'] };
const LOOKER = { scopes: ['vms:read', 'vms:manage'] };
const g = /** @type {any} */ (globalThis);

afterEach(() => {
  delete g.kibotoUser;
  delete (/** @type {any} */ (window).openManagementSection);
  vmState.bridges = [];
  vmState.networks = [];
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe('the network choice and bridges', () => {
  it('starts with no bridge at all (never a made-up br0), so only the private network is offered', async () => {
    const fresh = await import('../components/vm/state.js');
    expect(fresh.vmState.bridges).toEqual([]);
    vmState.networks = [];
    vmState.bridges = [];
    expect(networkChoices().map((n) => n.id)).toEqual(['nat']);
    expect(hasBridge(networkChoices())).toBe(false);
  });

  it('offers the host bridges once the host names them', () => {
    vmState.bridges = ['br1', 'docker0'];
    expect(networkChoices().map((n) => n.id)).toEqual(['nat', 'br1']);
    expect(hasBridge(networkChoices())).toBe(true);
  });

  it('says the home network needs a bridge, with the link, for someone who may make one', () => {
    const box = document.createElement('div');
    box.innerHTML = String(bridgeNoteHtml([{ id: 'nat' }], ADMIN));
    expect(box.textContent).toContain('needs a network bridge first');
    expect(box.querySelector('[data-make-bridge]')?.textContent).toContain('Create a bridge');
  });

  it('never draws the link for someone who may not change the network', () => {
    const box = document.createElement('div');
    box.innerHTML = String(bridgeNoteHtml([{ id: 'nat' }], LOOKER));
    expect(box.textContent).toContain('someone who looks after this Kiboto');
    expect(box.querySelector('[data-make-bridge]')).toBeNull();
    expect(String(bridgeNoteHtml([{ id: 'nat' }, { id: 'br1' }], LOOKER))).toBe('');
    expect(mayMakeBridge(undefined)).toBe(false); // an account not known yet: no link
  });

  it('keeps the link (without the warning) when a bridge exists', () => {
    const box = document.createElement('div');
    box.innerHTML = String(bridgeNoteHtml([{ id: 'nat' }, { id: 'br1' }], ADMIN));
    expect(box.textContent).not.toContain('needs a network bridge');
    expect(box.querySelector('[data-make-bridge]')).not.toBeNull();
  });

  it('the link closes a dialog over the page, then opens Settings › Network › Ports and wiring', () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    document.body.innerHTML = `<div class="smart-modal-backdrop"><div class="box"><button class="vmx-close"></button>
      <p><button data-make-bridge>Create a bridge…</button></p></div></div>`;
    const closed = vi.fn();
    document.querySelector('.vmx-close')?.addEventListener('click', closed);
    const root = /** @type {HTMLElement} */ (document.querySelector('.box'));
    bindBridgeLink(root);
    bindBridgeLink(root); // once only
    /** @type {HTMLElement} */ (document.querySelector('[data-make-bridge]')).click();
    expect(closed).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith('settings/network/wiring');
  });

  it('leaves a page-filling flow open', () => {
    const open = vi.fn();
    /** @type {any} */ (window).openManagementSection = open;
    document.body.innerHTML = `<div class="smart-modal-backdrop is-page"><button class="vmx-close"></button><button data-make-bridge></button></div>`;
    const closed = vi.fn();
    document.querySelector('.vmx-close')?.addEventListener('click', closed);
    openBridgeSettings(/** @type {HTMLElement} */ (document.querySelector('[data-make-bridge]')));
    expect(closed).not.toHaveBeenCalled();
    expect(open).toHaveBeenCalledWith('settings/network/wiring');
  });
});

const linuxVm = { id: 'vm-1', name: 'printer', state: 'running', os_family: 'linux', agent: { connected: false } };
const winVm = { id: 'vm-2', name: 'office', state: 'running', os_family: 'windows', agent: { connected: false } };

describe('the guest tools from the page', () => {
  beforeEach(() => {
    forgetTools();
    g.kibotoUser = ADMIN;
  });

  it('shows only while the machine runs and its tools do not answer', () => {
    expect(toolsMissing(linuxVm)).toBe(true);
    expect(toolsMissing({ ...linuxVm, agent: { connected: true } })).toBe(false);
    expect(toolsMissing({ ...linuxVm, state: 'stopped' })).toBe(false);
    expect(toolsPanelHtml({ ...linuxVm, state: 'stopped' })).toBe('');
  });

  it('keeps the plain folded commands for someone who may not change machines', () => {
    const box = document.createElement('div');
    box.innerHTML = String(toolsPanelHtml(linuxVm, false));
    expect(box.querySelector('details.vmov-how')).not.toBeNull();
    expect(box.querySelector('[data-tools]')).toBeNull();
  });

  it('Linux: asks the server once, shows the one line, and Copy copies it', async () => {
    vi.mocked(api.get).mockResolvedValue({
      system: 'linux',
      family: 'dnf',
      command: 'sudo dnf install -y qemu-guest-agent && sudo systemctl enable --now qemu-guest-agent',
      commands: [],
      disc: '',
      exe: 'virtio-win-guest-tools.exe',
    });
    expect(await loadTools(linuxVm)).toBe(true);
    expect(await loadTools(linuxVm)).toBe(false);
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(api.get).toHaveBeenCalledWith('/api/vms/vm-1/guest-tools');
    const root = document.createElement('div');
    document.body.appendChild(root);
    root.innerHTML = String(toolsPanelHtml(linuxVm));
    expect(root.querySelector('code')?.textContent).toContain('sudo dnf install -y qemu-guest-agent');
    bindGuestTools(root, () => {});
    /** @type {HTMLElement} */ (root.querySelector('[data-tools="copy"]')).click();
    await flush();
    expect(copyToClipboard).toHaveBeenCalledWith(
      'sudo dnf install -y qemu-guest-agent && sudo systemctl enable --now qemu-guest-agent'
    );
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('Copied'), 'info');
  });

  it('Linux: without an answer from the server it still offers the lines the page knows', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('down'));
    await loadTools(linuxVm);
    const root = document.createElement('div');
    root.innerHTML = String(toolsPanelHtml(linuxVm));
    expect(root.querySelectorAll('[data-tools="copy"]').length).toBeGreaterThan(1);
  });

  it('an answer that is not one keeps the lines the page knows', async () => {
    vi.mocked(api.get).mockResolvedValue([]);
    await loadTools(linuxVm);
    const root = document.createElement('div');
    root.innerHTML = String(toolsPanelHtml(linuxVm));
    expect(root.querySelectorAll('[data-tools="copy"]').length).toBeGreaterThan(1);
  });

  it('Windows: Insert the guest tools disc puts it in and says which file to run', async () => {
    vi.mocked(api.get).mockResolvedValue({
      system: 'windows',
      family: '',
      command: '',
      commands: [],
      disc: 'virtio-win.iso',
      exe: 'virtio-win-guest-tools.exe',
    });
    vi.mocked(api.post).mockResolvedValue({
      disc: 'virtio-win.iso',
      inserted_now: true,
      exe: 'virtio-win-guest-tools.exe',
    });
    await loadTools(winVm);
    const root = document.createElement('div');
    document.body.appendChild(root);
    const redraw = () => (root.innerHTML = String(toolsPanelHtml(winVm)));
    redraw();
    expect(root.textContent).toContain('virtio-win-guest-tools.exe');
    bindGuestTools(root, redraw);
    /** @type {HTMLElement} */ (root.querySelector('[data-tools="disc"]')).click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-2/guest-tools/disc', {});
    expect(root.querySelector('.vmgt-said')?.textContent).toContain('The disc is in');
  });

  it('Windows: a missing disc is downloaded through the catalog, then put in at the next start', async () => {
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/vms/catalog/tasks')
        return [
          { task_id: 't1', status: api.get.mock.calls.length > 3 ? 'completed' : 'downloading', progress_pct: 40 },
        ];
      return { system: 'windows', family: '', command: '', commands: [], disc: '', exe: 'virtio-win-guest-tools.exe' };
    });
    const missing = Object.assign(new Error('not here'), { error: 'vm_tools_disc_missing' });
    vi.mocked(api.post)
      .mockRejectedValueOnce(missing)
      .mockResolvedValueOnce({ task_id: 't1' })
      .mockResolvedValueOnce({ disc: 'virtio-win.iso', inserted_now: false, exe: 'virtio-win-guest-tools.exe' });
    await loadTools(winVm);
    const said = [];
    const ok = await insertDisc(
      winVm,
      () => said.push(String(toolsPanelHtml(winVm))),
      () => Promise.resolve()
    );
    expect(ok).toBe(true);
    expect(api.post).toHaveBeenNthCalledWith(2, '/api/vms/catalog/virtio-win/download', {});
    expect(api.post).toHaveBeenCalledTimes(3);
    expect(said.some((h) => h.includes('Downloading the guest tools disc'))).toBe(true);
    expect(said.at(-1)).toContain('next start');
  });

  it('Windows: a refusal says so and leaves the button usable', async () => {
    vi.mocked(api.get).mockResolvedValue({
      system: 'windows',
      family: '',
      command: '',
      commands: [],
      disc: 'x.iso',
      exe: 'e.exe',
    });
    vi.mocked(api.post).mockRejectedValue(new Error('no room'));
    await loadTools(winVm);
    expect(await insertDisc(winVm)).toBe(false);
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('no room'), 'error');
    expect(String(toolsPanelHtml(winVm))).not.toContain('disabled');
  });
});
