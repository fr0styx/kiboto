/** vfs-1: folders shared with a machine over virtiofs. Only machines made with it (folder_sharing
 *  "virtiofs") get virtiofs words; every other machine, and one whose folders fell back to 9p at its
 *  start, keeps the 9p mount line. Windows over virtiofs gets WinFsp and the VirtIO-FS service, with
 *  the guest tools disc put in from the dialog. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { createPayload } from '../components/vm/create-choices.js';
import { mountCommand, sharingOf } from '../components/vm/words.js';
import { openVmConnectModal } from '../components/vm/connect-modal.js';
import { openVmEditModal } from '../components/vm-manager.js';
import { forgetTools } from '../components/vm/guest-tools.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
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
const SHARE = { host_path: '/mnt/p/media', mount_tag: 'media' };
const machine = (extra = {}) => ({ id: 'v1', name: 'web', state: 'running', host_shares: [{ ...SHARE }], ...extra });

beforeEach(() => {
  for (const m of [api.get, api.post, api.put, api.delete]) m.mockReset().mockResolvedValue([]);
  vi.mocked(showToast).mockReset();
  document.body.innerHTML = '';
  vmState.list = [];
  vmState.networks = [];
  vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } };
  delete (/** @type {any} */ (globalThis).kibotoUser);
  forgetTools();
});

describe('the mount line', () => {
  it('is the virtiofs one only when asked, the 9p one by default', () => {
    expect(mountCommand('my media', 'virtiofs')).toBe('sudo mount -t virtiofs my_media /mnt/my_media');
    expect(mountCommand('media')).toBe('sudo mount -t 9p -o trans=virtio,version=9p2000.L media /mnt/media');
  });

  it('follows the machine: virtiofs only when made with it and its folders did not fall back', () => {
    expect(sharingOf({ folder_sharing: 'virtiofs' })).toBe('virtiofs');
    expect(sharingOf({ folder_sharing: 'virtiofs', shares_fell_back: true })).toBe('9p');
    expect(sharingOf({ folder_sharing: '9p' })).toBe('9p');
    expect(sharingOf({})).toBe('9p');
    expect(sharingOf(null)).toBe('9p');
  });
});

describe('Other ways in: the folders part', () => {
  it('gives a Linux machine made with virtiofs its virtiofs mount line', () => {
    vmState.list = [machine({ folder_sharing: 'virtiofs' })];
    openVmConnectModal('v1');
    const text = document.body.innerHTML;
    expect(text).toContain('sudo mkdir -p /mnt/media &amp;&amp; sudo mount -t virtiofs media /mnt/media');
    expect(text).not.toContain('mount -t 9p');
  });

  it('gives the 9p line when the folders fell back to 9p at its start', () => {
    vmState.list = [machine({ folder_sharing: 'virtiofs', shares_fell_back: true })];
    openVmConnectModal('v1');
    const text = document.body.innerHTML;
    expect(text).toContain('mount -t 9p');
    expect(text).not.toContain('mount -t virtiofs');
  });

  it('tells Windows over virtiofs about WinFsp and the VirtIO-FS service, and puts the disc in', async () => {
    vmState.list = [machine({ folder_sharing: 'virtiofs', os_family: 'windows' })];
    api.post.mockResolvedValue({ inserted_now: true, exe: 'virtio-win-guest-tools.exe', disc: '/isos/virtio-win.iso' });
    openVmConnectModal('v1');
    const modal = /** @type {HTMLElement} */ (document.getElementById('modal-vm-connect'));
    expect(modal.textContent).toContain('WinFsp');
    expect(modal.textContent).toContain('VirtIO-FS Service (VirtioFsSvc)');
    expect(modal.textContent).toContain('virtio-win-guest-tools.exe');
    expect(modal.textContent).not.toContain('sudo mount');
    const btn = /** @type {HTMLButtonElement} */ (modal.querySelector('[data-wi="disc"]'));
    expect(btn.textContent).toContain('Insert the guest tools disc');
    btn.click();
    expect(btn.disabled).toBe(true);
    expect(btn.title).toBeTruthy(); // a disabled button says why
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('disc is in'), 'info'));
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/guest-tools/disc', {});
    expect(btn.disabled).toBe(false);
  });

  it('says nothing more when the disc did not go in', async () => {
    vmState.list = [machine({ folder_sharing: 'virtiofs', os_family: 'windows' })];
    api.post.mockRejectedValue(Object.assign(new Error('no room'), { error: 'other' }));
    openVmConnectModal('v1');
    /** @type {HTMLButtonElement} */ (document.querySelector('#modal-vm-connect [data-wi="disc"]')).click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('no room'), 'error'));
    expect(showToast).not.toHaveBeenCalledWith(expect.anything(), 'info');
  });

  it('leaves the disc button out for someone who may not change machines', () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role: 'user', scopes: ['vms:read'] };
    vmState.list = [machine({ folder_sharing: 'virtiofs', os_family: 'windows' })];
    openVmConnectModal('v1');
    const modal = /** @type {HTMLElement} */ (document.getElementById('modal-vm-connect'));
    expect(modal.textContent).toContain('WinFsp');
    expect(modal.querySelector('[data-wi="disc"]')).toBeNull();
  });
});

describe('Settings of a machine made with virtiofs', () => {
  it('names virtiofs and sends it with every folder', async () => {
    const vm = { ...machine({ folder_sharing: 'virtiofs', state: 'stopped' }), os_family: 'linux' };
    vmState.list = [vm];
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/v1') return { ...vm, host_shares: [{ ...SHARE }] };
      if (url === '/api/vms/telemetry') return { memory_budget: {}, cpu_capacity: { host_threads: 8 } };
      return [];
    });
    api.put.mockResolvedValue({ id: 'v1' });
    expect(await openVmEditModal('v1')).not.toBeNull();
    const modal = /** @type {HTMLElement} */ (document.getElementById('modal-vm-edit'));
    expect(modal.textContent).toContain('Kiboto folders in the machine (virtiofs)');
    const row = /** @type {HTMLElement} */ (modal.querySelector('#vm-edit-host-shares-list .host-share-row'));
    expect(row.querySelector('.share-driver')?.textContent).toBe('virtiofs');
    /** @type {HTMLButtonElement} */ (modal.querySelector('#vm-edit-submit')).click();
    await vi.waitFor(() => expect(api.put).toHaveBeenCalled());
    expect(api.put.mock.calls[0][1].host_shares.map((s) => s.driver)).toEqual(['virtiofs']);
  });
});

describe('the new machine wizard', () => {
  const folders = (method) => ({
    host: 'nas',
    ...(method ? { method } : {}),
    folders: [{ name: 'Family Photos', path: '/mnt/pool/photos', mount_tag: 'Family_Photos' }],
  });

  async function shareStep(answer) {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/share-folders') return answer;
      if (url === '/api/vms/networks') return [{ id: 'nat' }];
      if (url === '/api/vms/catalog') return [{ id: 'deb', name: 'Debian 13', category: 'linux', downloaded: true }];
      return [];
    });
    openVmCreateWizard();
    await flush();
    const wiz = /** @type {HTMLElement} */ (document.getElementById('modal-vm-wizard'));
    /** @type {HTMLElement} */ (wiz.querySelector('[data-choice="download"]')).click();
    /** @type {HTMLElement} */ (wiz.querySelector('[data-wiz="next"]')).click();
    const entry = /** @type {HTMLInputElement | null} */ (wiz.querySelector('input[name="vmx-entry"]'));
    if (entry) entry.checked = true;
    /** @type {HTMLElement} */ (wiz.querySelector('[data-wiz="next"]')).click();
    return wiz;
  }

  it('shows the virtiofs line when the server says new machines share folders that way', async () => {
    const wiz = await shareStep(folders('virtiofs'));
    expect(wiz.textContent).toContain('sudo mount -t virtiofs Family_Photos /mnt/Family_Photos');
    expect(wiz.textContent).not.toContain('mount -t 9p');
  });

  it('keeps the 9p line for a server that says nothing of it', async () => {
    const wiz = await shareStep(folders(''));
    expect(wiz.textContent).toContain('mount -t 9p');
  });

  it('sends each folder with the way the server gave', () => {
    const base = { choice: 'own', hw: { vcpus: 2, ram_gb: 2, disk_size_gb: 20, os_family: 'linux' } };
    const share = { name: 'Family Photos', path: '/mnt/pool/photos', tag: 'Family_Photos' };
    const vfs = createPayload({ ...base, shares: [{ ...share, method: 'virtiofs' }] });
    expect(vfs.host_shares[0]).toMatchObject({ mount_tag: 'Family_Photos', driver: 'virtiofs' });
    expect(createPayload({ ...base, shares: [{ ...share, method: '9p' }] }).host_shares[0].driver).toBe('9p');
  });
});
