/** VM rebuild (3 Dec): the create wizard, why it stopped, backups, copies, exports, the console extras
 *  and the live refresh, driven as a person would. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showDangerConfirm, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard, plannedSteps, stepProblem, newWizardState } from '../components/vm/create-wizard.js';
import {
  catalogFor,
  createPayload,
  defaultsFor,
  looksLikeRadioStick,
  cloudProblem,
  suggestName,
  fitToHost,
} from '../components/vm/create-choices.js';
import { openWhyStopped } from '../components/vm/why-stopped.js';
import { mountVmBackups } from '../components/vm/backups.js';
import { openAllBackups } from '../components/vm/backups-all.js';
import { openCloneDialog, openExportDialog } from '../components/vm/clone-export.js';
import { extraItems, mountConsoleExtras, openTypeDialog, suggestedLayout } from '../components/vm/console-extras.js';
import { startLive, stopLive, liveRunning, LIST_EVERY_MS } from '../components/vm/live.js';
import { KibotoEventBus } from '../event-bus.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true), getToken: vi.fn(() => 'x') },
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((a, b) => (typeof b === 'function' ? b() : undefined)),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const CATALOG = [
  {
    id: 'ubuntu-2404',
    name: 'Ubuntu Server 24.04',
    distribution: 'Ubuntu',
    category: 'linux',
    downloaded: true,
    recommended_specs: { min_vcpus: 2, min_ram_gb: 2, min_disk_gb: 25 },
  },
  {
    id: 'debian-13',
    name: 'Debian 13',
    distribution: 'Debian',
    category: 'linux',
    downloaded: false,
    size_formatted: '700 MB',
  },
  { id: 'openwrt', name: 'OpenWRT 24.10', category: 'router' },
  {
    id: 'haos',
    name: 'Home Assistant OS 18.4',
    distribution: 'Home Assistant',
    category: 'appliance',
    downloaded: true,
  },
  { id: 'virtio-win', name: 'VirtIO drivers', category: 'drivers', downloaded: true },
  { id: 'win11', name: 'Windows 11', category: 'windows', guided_url: 'https://example.invalid/win11' },
  { id: 'deb-cloud', name: 'Debian 13 cloud', kind: 'cloud', downloaded: true },
];
const ISOS = [{ name: 'Win11_x64.iso', path: '/isos/Win11_x64.iso', size_formatted: '5 GB' }];
const USB = [
  { vendor_id: '10c4', product_id: 'ea60', description: 'Sonoff Zigbee 3.0 USB Dongle Plus' },
  { vendor_id: '046d', product_id: 'c52b', description: 'Logitech receiver' },
];

function mockServer() {
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/catalog') return CATALOG;
    if (url === '/api/vms/isos') return ISOS;
    if (url === '/api/vms/disk-images') return [{ name: 'old.vmdk', path: '/isos/old.vmdk' }];
    if (url === '/api/vms/usb-picker' || url === '/api/vms/share-folders') throw new Error('Not Found'); // an older server
    if (url === '/api/vms/usb-devices') return USB;
    if (url === '/api/vms/networks') return [{ id: 'nat' }, { id: 'br0', kind: 'home' }];
    if (url === '/api/storage/shares') return { shares: [{ name: 'media', mountpoint: '/mnt/pool/media' }] };
    if (url === '/api/vms/backups')
      return {
        backups: [
          { id: 'b1', vm_id: 'gone', vm_name: 'old-pihole' },
          { id: 'b2', vm_id: 'v1', vm_name: 'web' },
        ],
      };
    if (url === '/api/jobs') return { active: [], history: [{ id: 'job-1', status: 'done', percent: 100 }] };
    return [];
  });
  api.post.mockImplementation(async (url) => {
    if (url.startsWith('/api/vms/catalog/'))
      return {
        status: 'already_present',
        path: url.includes('haos') ? '/isos/haos_ova-18.4.qcow2' : `/isos/${url.split('/')[4]}.iso`,
      };
    if (url === '/api/vms') return { id: 'vm-new' };
    if (url === '/api/vms/import') return { id: 'vm-imp' };
    return { job_id: 'job-1' };
  });
}

const wiz = () => document.getElementById('modal-vm-wizard');
const click = (sel) => wiz().querySelector(sel).click();

describe('the create wizard (VM rebuild)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [{ id: 'v1', name: 'web' }];
    vmState.networks = [];
    vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } };
    vmState.reload = vi.fn();
    mockServer();
  });

  it('starts on the system picker (VMCreate board) and asks for a system before going on', async () => {
    openVmCreateWizard();
    await flush();
    expect([...wiz().querySelectorAll('.vmcr-door')].map((b) => b.dataset.door)).toEqual(['catalog', 'own', 'import']);
    // every catalog system but the driver disc, each with the way it is made
    expect([...wiz().querySelectorAll('.vmcr-sys')].map((b) => `${b.dataset.choice}:${b.dataset.entry}`)).toEqual([
      'download:ubuntu-2404',
      'download:debian-13',
      'download:openwrt',
      'haos:haos',
      'windows:win11',
      'cloud:deb-cloud',
      'windows:', // the Gaming PC (vm_gpu)
      'router:',
      'android:',
    ]);
    expect(wiz().querySelector('.vmx-dlg-foot > [data-wiz="next"]').hidden).toBe(true); // nothing chosen yet
    click('[data-wiz="next"]');
    expect(wiz().querySelector('.vmx-wiz-problem').textContent).toBe('Choose what to run.');
    expect(wiz().dataset.step).toBe('1');
  });

  it('says up front when the home bridge is one Kiboto cannot join here', async () => {
    const serve = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url === '/api/vms/networks'
        ? [{ id: 'nat' }, { id: 'br0', kind: 'home', usable: false, why: 'not_here' }]
        : serve(url)
    );
    openVmCreateWizard();
    await flush();
    click('[data-choice="windows"]');
    click('[data-wiz="next"]'); // Customize first: the details (vmui-a)
    click('[data-wiz="next"]');
    expect(wiz().dataset.step).toBe('3');
    const home = wiz().querySelector('input[name="vmx-net"][value="br0"]').closest('label');
    expect(home.querySelector('.vmx-hint').textContent).toContain("br0 is the host's bridge");
    const nat = wiz().querySelector('input[name="vmx-net"][value="nat"]').closest('label');
    expect(nat.querySelector('.vmx-hint')).toBeNull();
  });

  it('makes Windows 11 with UEFI, Secure Boot, TPM, the driver disc and the private network, then starts it', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="windows"]');
    click('[data-wiz="next"]'); // Customize first: the details (vmui-a)
    expect(wiz().querySelector('a[href="https://example.invalid/win11"]')).not.toBeNull(); // Microsoft's page, guided
    expect(wiz().querySelector('#vmx-wiz-iso').value).toBe('/isos/Win11_x64.iso'); // the saved file is picked up
    wiz().querySelector('#vmx-wiz-sata').checked = true;
    click('[data-wiz="next"]');
    expect(wiz().dataset.step).toBe('3');
    expect(wiz().querySelector('input[name="vmx-net"]:checked').value).toBe('nat'); // private by default (owner, 8 Dec)
    expect(wiz().textContent).toContain('File Explorer'); // the SMB hint, not a virtiofs share
    expect(wiz().querySelector('#vmx-wiz-cpu').value).toBe('4'); // 4 cores, inside this NAS's 4 threads
    expect(wiz().querySelector('#vmx-wiz-ram').value).toBe('6'); // 8 GB wished, 6 GB is this NAS's safe limit
    click('[data-wiz="next"]');
    expect(wiz().textContent).toContain('UEFI, Secure Boot and the security chip (TPM) on');
    click('[data-wiz="create"]');
    await flush(10);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body).toMatchObject({
      name: 'Windows 11',
      os_family: 'windows',
      firmware: 'uefi',
      tpm_enabled: true,
      secure_boot: true,
      disk_bus: 'sata',
      iso_path: '/isos/Win11_x64.iso',
      driver_iso_path: '/isos/virtio-win.iso',
      boot_order: 'iso',
      bridge: 'nat',
      ram_gb: 6,
      vcpus: 4,
    });
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-new/action', { action: 'start' });
    expect(wiz()).toBeNull();
    expect(vmState.reload).toHaveBeenCalled();
  });

  it('says the warning a start of the new machine answers with (vmgap: Windows 11 without its TPM)', async () => {
    const serve = api.post.getMockImplementation();
    api.post.mockImplementation(async (url, body) =>
      url === '/api/vms/vm-new/action'
        ? {
            status: 'ok',
            state: 'running',
            warnings: [{ text_key: 'srv.vmx_tpm_missing', params: { name: 'Windows 11' }, text: 'No TPM.' }],
          }
        : serve(url, body)
    );
    openVmCreateWizard();
    await flush();
    click('[data-choice="windows"]');
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    click('[data-wiz="create"]');
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith(expect.stringContaining('without a TPM'), 'warning'));
    expect(showToast).toHaveBeenCalledWith(
      'Windows 11 starts without a TPM: swtpm is not installed. Windows 11 Setup will refuse to install.',
      'warning'
    );
  });

  it('makes Home Assistant from its ready-made disk with the Zigbee stick ticked', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="haos"]');
    click('[data-wiz="next"]'); // Customize first: the details (vmui-a)
    const boxes = [...wiz().querySelectorAll('input[data-usb]')];
    expect(boxes.map((b) => [b.dataset.usb, b.checked])).toEqual([
      ['10c4:ea60', true],
      ['046d:c52b', false],
    ]);
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    click('[data-wiz="create"]');
    await flush(10);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body.disk_image_path).toBe('/isos/haos_ova-18.4.qcow2');
    expect(body.bridge).toBe('br0'); // Home Assistant needs the home network: its devices must reach it
    expect(body.iso_path).toBeNull();
    expect(body.boot_order).toBe('disk');
    expect(body.usb_passthrough).toEqual([expect.objectContaining({ vendor_id: '10c4', product_id: 'ea60' })]);
    expect(body.host_shares).toEqual([]);
  });

  it('checks the cloud answers and sends cloud-init with the key and a fixed address', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="cloud"]');
    click('[data-wiz="next"]'); // Customize first: the details (vmui-a)
    click('[data-wiz="next"]');
    expect(wiz().querySelector('.vmx-wiz-problem').textContent).toContain('small letters');
    wiz().querySelector('#vmx-ci-user').value = 'anna';
    wiz().querySelector('#vmx-ci-keys').value = 'ssh-ed25519 AAAAC3Nza anna@laptop\n# old key\n';
    wiz().querySelector('#vmx-ci-ip').value = '192.168.1.50/24';
    wiz().querySelector('#vmx-ci-gw').value = '192.168.1.1';
    click('[data-wiz="next"]');
    wiz().querySelector('input[data-share="media"]').checked = true;
    click('[data-wiz="next"]');
    expect(wiz().textContent).toContain('Set up your user and key on its first start');
    click('[data-wiz="create"]');
    await flush(10);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body.cloud_init).toEqual({
      user: 'anna',
      ssh_keys: ['ssh-ed25519 AAAAC3Nza anna@laptop'],
      static_ip: { address: '192.168.1.50/24', gateway: '192.168.1.1' },
    });
    expect(body.host_shares).toEqual([
      expect.objectContaining({ host_path: '/mnt/pool/media', mount_tag: 'media', driver: '9p' }),
    ]);
    expect(body.catalog_id).toBe('deb-cloud');
  });

  it('imports a machine from a file in the installer folder', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="import"]');
    wiz().querySelector('#vmx-wiz-import').value = '/isos/old.vmdk';
    click('[data-wiz="next"]');
    expect(wiz().querySelector('#vmx-wiz-disk-gb')).toBeNull(); // the imported disk keeps its size
    click('[data-wiz="next"]');
    wiz().querySelector('[data-wiz="create"]').click();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith(
      '/api/vms/import',
      expect.objectContaining({ path: '/isos/old.vmdk', name: 'Import a VM', bridge: 'nat' })
    );
    expect(api.post.mock.calls.some((c) => c[0] === '/api/vms')).toBe(false);
  });

  it('starts an imported machine only once its disks are copied (UI-11)', async () => {
    vi.useFakeTimers();
    let polls = 0;
    const jobs = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) => {
      if (url !== '/api/jobs') return jobs(url);
      polls += 1;
      return polls < 3
        ? { active: [{ id: 'job-imp', status: 'running', percent: 40, detail: 'Converting old.vmdk' }], history: [] }
        : { active: [], history: [{ id: 'job-imp', status: 'done', percent: 100 }] };
    });
    const posts = api.post.getMockImplementation();
    api.post.mockImplementation(async (url, body) =>
      url === '/api/vms/import' ? { status: 'started', vm_id: 'vm-imp', job_id: 'job-imp' } : posts(url, body)
    );
    try {
      openVmCreateWizard();
      await vi.advanceTimersByTimeAsync(0);
      click('[data-choice="import"]');
      wiz().querySelector('#vmx-wiz-import').value = '/isos/old.vmdk';
      click('[data-wiz="next"]');
      click('[data-wiz="next"]');
      wiz().querySelector('[data-wiz="create"]').click();
      await vi.advanceTimersByTimeAsync(0);
      const started = () => api.post.mock.calls.some((c) => c[0] === '/api/vms/vm-imp/action');
      expect(started()).toBe(false);
      expect(wiz().querySelector('.vmx-progress-words').textContent).toBe('Converting old.vmdk (40%)');
      await vi.advanceTimersByTimeAsync(2000);
      expect(started()).toBe(false);
      await vi.advanceTimersByTimeAsync(2000);
      expect(polls).toBe(3);
      expect(api.post).toHaveBeenLastCalledWith('/api/vms/vm-imp/action', { action: 'start' });
    } finally {
      vi.useRealTimers();
    }
  });

  it('says an import whose copy failed was made but not started', async () => {
    const jobs = api.get.getMockImplementation();
    api.get.mockImplementation(async (url) =>
      url === '/api/jobs'
        ? { active: [], history: [{ id: 'job-imp', status: 'error', error: 'The disk could not be read' }] }
        : jobs(url)
    );
    const posts = api.post.getMockImplementation();
    api.post.mockImplementation(async (url, body) =>
      url === '/api/vms/import' ? { vm_id: 'vm-imp', job_id: 'job-imp' } : posts(url, body)
    );
    openVmCreateWizard();
    await flush();
    click('[data-choice="import"]');
    wiz().querySelector('#vmx-wiz-import').value = '/isos/old.vmdk';
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    wiz().querySelector('[data-wiz="create"]').click();
    await flush(12);
    expect(api.post.mock.calls.some((c) => c[0] === '/api/vms/vm-imp/action')).toBe(false);
    expect(showToast).toHaveBeenCalledWith(
      'Import a VM was made but did not start: The disk could not be read',
      'warning'
    );
  });

  it('keeps the name being typed when the lists finish loading (UI-18)', async () => {
    /** @type {(v: any) => void} */
    let catalog = () => {};
    const rest = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/api/vms/catalog' ? new Promise((r) => (catalog = r)) : rest(url)));
    openVmCreateWizard();
    await flush();
    click('[data-choice="own"]');
    const name = wiz().querySelector('#vmx-wiz-name');
    name.value = 'my-box';
    name.focus();
    catalog(CATALOG);
    await flush();
    expect(wiz().dataset.step).toBe('2');
    expect(wiz().querySelector('#vmx-wiz-name').value).toBe('my-box');
    expect(document.activeElement?.id).toBe('vmx-wiz-name');
  });

  it('keeps the wizard open and says why when making the machine fails', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="download"]');
    click('[data-wiz="next"]'); // Customize first: the details (vmui-a)
    expect(wiz().querySelector('input[name="vmx-entry"]:checked').value).toBe('ubuntu-2404'); // one already on the NAS
    expect(wiz().querySelector('#vmx-wiz-name').value).toBe('Ubuntu');
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    api.post.mockImplementation(async (url) => {
      if (url.startsWith('/api/vms/catalog/')) return { path: '/isos/ubuntu.iso' };
      throw Object.assign(new Error('Not enough memory'), { body: { detail: 'Not enough memory' } });
    });
    click('[data-wiz="create"]');
    await flush(10);
    expect(wiz()).not.toBeNull();
    expect(wiz().querySelector('.vmx-wiz-problem').textContent).toContain('Not enough memory');
    expect(wiz().querySelector('[data-wiz="create"]').disabled).toBe(false);
  });
});

describe('the wizard’s rules (VM rebuild)', () => {
  it('sorts the catalog into the choices', () => {
    expect(catalogFor('download', CATALOG).map((e) => e.id)).toEqual(['ubuntu-2404', 'debian-13', 'openwrt']);
    expect(catalogFor('haos', CATALOG).map((e) => e.id)).toEqual(['haos']);
    expect(catalogFor('cloud', CATALOG).map((e) => e.id)).toEqual(['deb-cloud']);
    expect(catalogFor('windows', CATALOG).map((e) => e.id)).toEqual(['win11']);
  });

  it('gives each choice sensible sizes, inside the NAS', () => {
    expect(defaultsFor('windows')).toMatchObject({
      vcpus: 4,
      ram_gb: 8,
      disk_size_gb: 80,
      firmware: 'uefi',
      tpm_enabled: true,
      secure_boot: true,
    });
    expect(defaultsFor('download', CATALOG[2])).toMatchObject({ vcpus: 1, ram_gb: 0.5, disk_size_gb: 5 });
    expect(defaultsFor('download', CATALOG[0])).toMatchObject({ vcpus: 2, ram_gb: 2, disk_size_gb: 32 });
    expect(
      fitToHost(
        { vcpus: 8, ram_gb: 16 },
        { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } }
      )
    ).toMatchObject({ vcpus: 4, ram_gb: 6 });
    expect(suggestName('Ubuntu Server 24.04', ['Ubuntu Server 24.04'])).toBe('Ubuntu Server 24.04 2');
    expect(suggestName('Home Assistant')).toBe('Home Assistant');
    expect(suggestName('debian-13.2.0-amd64-netinst.iso')).toBe('debian-13.2.0-amd64-netinst');
    expect(suggestName('Win/11 <Pro> "x" `y`')).toBe('Win 11 Pro x y');
    expect(suggestName('')).toBe('Virtual machine');
    expect(suggestName('a')).toBe('a VM');
  });

  it('knows radio sticks and checks cloud answers', () => {
    expect(looksLikeRadioStick(USB[0])).toBe(true);
    expect(looksLikeRadioStick({ vendor_id: '0658', product_id: '0200', description: 'x' })).toBe(true);
    expect(looksLikeRadioStick(USB[1])).toBe(false);
    expect(cloudProblem({ user: 'anna', keys: [], password: '', address: '', gateway: '' })).toContain(
      'SSH key or a password'
    );
    expect(cloudProblem({ user: 'anna', keys: ['not a key'], password: '', address: '', gateway: '' })).toContain(
      'not an SSH public key'
    );
    expect(
      cloudProblem({ user: 'anna', keys: [], password: 'Dummy-Other-77', address: '10.0.0.300/24', gateway: '' })
    ).toContain('192.168.1.50/24');
    expect(cloudProblem({ user: 'anna', keys: [], password: 'Dummy-Other-77', address: '', gateway: '' })).toBe('');
  });

  it('makes the request and the review from the answers', () => {
    const s = {
      ...newWizardState(),
      choice: 'own',
      name: 'mine',
      hw: defaultsFor('own'),
      diskImagePath: '/isos/old.vmdk',
      network: 'nat',
    };
    const body = createPayload(s);
    expect(body).toMatchObject({
      disk_image_path: '/isos/old.vmdk',
      iso_path: null,
      boot_order: 'disk',
      bridge: 'nat',
    });
    expect(body.cloud_init).toBeUndefined();
    expect(plannedSteps({ ...s, startNow: false })).toEqual(['Make the machine and its 32 GB disk']);
    vmState.list = [{ name: 'mine' }];
    expect(stepProblem({ ...s, step: 2 })).toBe('A machine with this name exists already.');
  });
});

describe('why it stopped, backups, copies and exports (VM rebuild)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    mockServer();
    vmState.reload = vi.fn();
    vmState.list = [
      { id: 'v1', name: 'web', state: 'running' },
      {
        id: 'c1',
        name: 'box',
        state: 'stopped',
        last_error: { text_key: 'srv.zz_unknown', text: 'Out of memory.', log_tail: ['line 1', 'line 2'] },
      },
    ];
  });

  it('shows the error and the log tail, and starts it again from there', async () => {
    const onStart = vi.fn();
    const modal = await openWhyStopped('c1', { onStart });
    expect(modal.querySelector('.vmx-why-text').textContent).toBe('Out of memory.');
    expect(modal.querySelector('.vmx-log').textContent).toBe('line 1\nline 2');
    expect(modal.querySelector('[role="dialog"]')).not.toBeNull();
    modal.querySelector('[data-why="start"]').click();
    expect(onStart).toHaveBeenCalled();
    expect(document.getElementById('modal-vm-why')).toBeNull();
  });

  it('asks the server for the log when the list has none', async () => {
    vmState.list[1].last_error = 'plain error';
    api.get.mockResolvedValueOnce({ last_error: 'qemu said no' });
    const modal = await openWhyStopped('c1');
    expect(api.get).toHaveBeenCalledWith('/api/vms/c1/error');
    expect(modal.querySelector('.vmx-why-text').textContent).toBe('plain error');
    expect(modal.querySelector('.vmx-log').textContent).toBe('qemu said no');
  });

  it('lists backups of deleted machines and restores one as a new machine (VMBackupsAll)', async () => {
    document.body.innerHTML = '<div class="vmba" id="vm-backups" hidden></div>';
    const page = await openAllBackups();
    const cards = [...page.querySelectorAll('.vmba-card')];
    expect(cards.map((c) => c.getAttribute('aria-label'))).toEqual(['web', 'old-pihole']); // machines first
    expect(cards[1].textContent).toContain('Machine deleted');
    expect(cards[1].querySelector('[data-ba="now"]')).toBeNull();
    expect(cards[1].querySelector('[data-ba="restore"]').textContent).toBe('Restore as new…');
    cards[1].querySelector('[data-ba="restore"]').click();
    const panel = page.querySelector('.vmba-panel');
    expect(panel.querySelector('input[value="back"]')).toBeNull(); // nothing to put back
    expect(panel.querySelector('input[value="new"]').checked).toBe(true);
    expect(panel.querySelector('#vmba-new-name').value).toBe('old-pihole');
    panel.querySelector('[data-ba="go"]').click();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith(
      '/api/vms/backups/b1/restore',
      { as_new: true, name: 'old-pihole' },
      { confirmed: true }
    );
  });

  it('starts a restore on "As a new machine", and puts a running machine back only once it is off', async () => {
    document.body.innerHTML = '<div class="vmba" id="vm-backups" hidden></div>';
    const page = await openAllBackups();
    page.querySelector('[data-group="v1"] [data-ba="restore"]').click();
    let panel = page.querySelector('.vmba-panel');
    expect(page.querySelector('[data-bk="b2"]').classList.contains('is-picked')).toBe(true);
    expect(panel.querySelector('input[value="new"]').checked).toBe(true);
    expect(panel.querySelector('input[value="back"]').disabled).toBe(true); // web runs
    expect(panel.textContent).toContain('Shut web down first, or restore the backup as a new machine.');
    expect(panel.querySelector('#vmba-new-name').value).toBe('web 2'); // its name is taken
    vmState.list[0].state = 'stopped';
    page.querySelector('[data-ba="close"]').click();
    expect(page.querySelector('.vmba-panel')).toBeNull();
    page.querySelector('[data-group="v1"] [data-ba="restore"]').click();
    panel = page.querySelector('.vmba-panel');
    const back = panel.querySelector('input[value="back"]');
    back.checked = true;
    back.dispatchEvent(new Event('change', { bubbles: true }));
    panel = page.querySelector('.vmba-panel');
    expect(panel.querySelector('.vmba-name').hidden).toBe(true);
    expect(panel.querySelector('[data-ba="go"]').textContent).toBe('Put it back');
    panel.querySelector('[data-ba="go"]').click();
    expect(showDangerConfirm).toHaveBeenCalled();
    await showDangerConfirm.mock.calls.at(-1)[1]();
    expect(api.post).toHaveBeenCalledWith('/api/vms/backups/b2/restore', {}, { confirmed: true });
  });

  it('backs up a running machine as a job with progress, and says it keeps running', async () => {
    const root = document.createElement('div');
    document.body.appendChild(root);
    await mountVmBackups(root, vmState.list[0]);
    expect(root.querySelector('.vmx-bk-head').textContent).toContain('web keeps running while it is backed up');
    root.querySelector('[data-bk-now]').click();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/backup', { reason: 'on-demand' });
    expect(api.get).toHaveBeenCalledWith('/api/jobs');
  });

  it('makes a linked copy and exports as qcow2', async () => {
    const c = openCloneDialog({ id: 'v1', name: 'web' });
    expect(c.querySelector('#vmx-clone-name').value).toBe('web-copy');
    c.querySelector('input[value="linked"]').checked = true;
    c.querySelector('[data-x="go"]').click();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/clone', { name: 'web-copy', linked: true });
    expect(vmState.reload).toHaveBeenCalled();
    const e = openExportDialog({ id: 'v1', name: 'web' });
    e.querySelector('input[value="qcow2"]').checked = true;
    e.querySelector('[data-x="go"]').click();
    await flush(10);
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/export', { format: 'qcow2' });
  });
});

describe('the console extras (VM rebuild)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML =
      '<div id="cw"><div class="vm-console-toolbar"><button class="btn-console-act" id="btn-vnc-popout"></button></div></div>';
    vmState.list = [{ id: 'v1', name: 'web', state: 'running', agent: { connected: false } }];
  });

  it('offers the clipboard only while the guest tools run, and keys on phones', () => {
    expect(extraItems(false).map((i) => i.cmd)).toEqual(['type', 'scale-actual']);
    expect(extraItems(true, false).map((i) => i.cmd)).toEqual(['type', 'clip-get', 'clip-send', 'scale-fit']);
    const win = document.getElementById('cw');
    mountConsoleExtras(win, 'v1');
    expect(win.querySelector('[data-cmd="clip-get"]')).toBeNull();
    expect(win.querySelectorAll('.vmx-keybar .vmx-key').length).toBeGreaterThan(6);
    vmState.list[0].agent.connected = true;
    mountConsoleExtras(win, 'v1');
    expect(win.querySelectorAll('.vmx-con-extras')).toHaveLength(1);
    expect(win.querySelector('[data-cmd="clip-get"]')).not.toBeNull();
    expect(win.querySelectorAll('.vmx-keybar')).toHaveLength(1);
  });

  it('types text in the chosen keyboard layout', async () => {
    expect(suggestedLayout('de-DE')).toBe('de');
    expect(suggestedLayout('en-GB')).toBe('en-gb');
    expect(suggestedLayout('ja')).toBe('en-us');
    api.post.mockResolvedValue({});
    const m = openTypeDialog('v1');
    m.querySelector('#vmx-type-text').value = 'passwd @home';
    m.querySelector('#vmx-type-layout').value = 'fr';
    m.querySelector('[data-x="go"]').click();
    await flush();
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/type', { text: 'passwd @home', layout: 'fr' });
  });

  it('shows how far a long text got and stops it with Cancel', async () => {
    vi.useFakeTimers();
    try {
      /** @type {(v: any) => void} */
      let done = () => {};
      api.post.mockImplementation((url) =>
        url.endsWith('/stop') ? Promise.resolve({ stopped: true }) : new Promise((r) => (done = r))
      );
      api.get.mockResolvedValue({ typing: true, sent: 40, total: 900 });
      const m = openTypeDialog('v1');
      m.querySelector('#vmx-type-text').value = 'x'.repeat(900);
      m.querySelector('[data-x="go"]').click();
      await vi.advanceTimersByTimeAsync(1100);
      const shown = m.querySelector('.vmx-type-progress');
      expect(shown.hidden).toBe(false);
      expect(shown.textContent).toContain('40 of 900');
      expect(m.querySelector('[data-x="go"]').disabled).toBe(true);
      m.querySelector('[data-x="cancel"]').click();
      expect(api.post).toHaveBeenCalledWith('/api/vms/v1/type/stop');
      expect(m.isConnected).toBe(true); // it closes when the typing answers
      done({ keys_sent: 41, total: 900, stopped: true });
      await vi.advanceTimersByTimeAsync(0);
      expect(m.isConnected).toBe(false);
      expect(showToast).toHaveBeenCalledWith(expect.stringContaining('41 of 900'), 'info');
      api.get.mockClear();
      await vi.advanceTimersByTimeAsync(3000);
      expect(api.get).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the live refresh (VM rebuild)', () => {
  afterEach(() => {
    stopLive();
    vi.useRealTimers();
  });

  it('reads the list every ten seconds while the window is open, at once on vms:changed, and stops', async () => {
    vi.useFakeTimers();
    const win = document.createElement('div');
    document.body.appendChild(win);
    const refresh = vi.fn().mockResolvedValue(undefined);
    startLive(win, refresh);
    expect(liveRunning()).toBe(true);
    await vi.advanceTimersByTimeAsync(LIST_EVERY_MS + 10);
    expect(refresh).toHaveBeenCalledTimes(1);
    KibotoEventBus.emit('vms:changed');
    expect(refresh).toHaveBeenCalledTimes(2);
    win.style.display = 'none'; // closed: the next tick stops
    await vi.advanceTimersByTimeAsync(LIST_EVERY_MS + 10);
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(liveRunning()).toBe(false);
  });
});
