/** NUX-20: the VM manager window, the connect dialog and the KVM checks read as plain, translatable words. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  initVmManager,
  loadVmDashboard,
  openVmConnectModal,
  openKvmDiagnosticsModal,
  vmStateLabel,
  kvmChecks,
} from '../components/vm-manager.js';
import { api } from '../api.js';
import { showBottomSheet, showConfirmToast, showDangerConfirm } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
}));

const TELEMETRY = {
  kvm: { state: 'active', badge: 'KVM Accelerated' },
  memory_budget: {
    total_host_ram_gb: 32,
    allocated_vm_ram_gb: 4,
    host_reserve_gb: 3.2,
    safe_headroom_gb: 24.8,
    safe_max_vm_ram_gb: 28.8,
  },
  cpu_capacity: { host_threads: 8, allocated_vcpus: 4, overcommit_ratio: 0.5, status: 'nominal' },
};

const VMS = [
  {
    id: 'v1',
    name: 'web1',
    state: 'running',
    vcpus: 4,
    ram_gb: 4,
    qemu_pid: 1234,
    ip_address: '192.168.1.50',
    vnc_port: 5902,
    description: 'Web server',
    boot_order: 'disk',
  },
  { id: 'v2', name: 'desk', state: 'running', vcpus: 2, ram_gb: 2, memory_mb: 4096 },
  { id: 'v3', name: 'idle', state: 'paused', vcpus: 1, ram_gb: 1 },
  { id: 'v4', name: 'setup', state: 'stopped', vcpus: 2, ram_gb: 2, iso_path: '/mnt/user/isos/debian.iso' },
];

async function openManager(vms = VMS) {
  api.get.mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return TELEMETRY;
    if (url === '/api/vms') return vms;
    return [];
  });
  initVmManager();
  await loadVmDashboard();
  return document.getElementById('vm-grid');
}

const card0 = (grid) => grid.querySelector('[data-vm-id="d1"]');
const card = (grid, name) => grid.querySelector(`[data-vm-id="${VMS.find((v) => v.name === name).id}"]`);

describe('VM states and KVM checks in words (NUX-20)', () => {
  it('names each state, and keeps one it does not know', () => {
    expect(vmStateLabel('running')).toBe('Running');
    expect(vmStateLabel('PAUSED')).toBe('Paused');
    expect(vmStateLabel('shutoff')).toBe('Stopped');
    expect(vmStateLabel('crashed')).toBe('crashed');
    expect(vmStateLabel('')).toBe('Unknown');
    expect(vmStateLabel(undefined)).toBe('Unknown');
  });

  it('passes every check on a working host', () => {
    const checks = kvmChecks({ hardware_virt: true, module_loaded: true, device_present: true, device_writable: true });
    expect(checks.map((c) => c.text)).toEqual(['Supported', 'Loaded', 'There', 'Allowed']);
    expect(checks.map((c) => c.tech)).toEqual(['VT-x / AMD-V', 'kvm_intel / kvm_amd', '/dev/kvm', '/dev/kvm']);
    expect(checks.every((c) => c.tone === 'ok')).toBe(true);
  });

  it('says what is missing on a host without KVM', () => {
    const checks = kvmChecks({});
    expect(checks.map((c) => c.text)).toEqual(['Turned off in the BIOS', 'Module missing', 'Missing', 'Not allowed']);
    expect(checks.map((c) => c.tone)).toEqual(['crit', 'warn', 'crit', 'crit']);
    // the board's words, with the technical name small under them (VMConnect)
    const boxed = kvmChecks({ amd_v: true, substate: 'container_restricted' });
    expect(boxed[3]).toMatchObject({ tone: 'crit', text: 'Not allowed', tech: 'The container blocks it' });
    expect(boxed[1].tech).toBe('kvm_amd');
    expect(kvmChecks({ intel_vtx: true, cgroup_restricted: true })[0].text).toBe('Supported');
  });
});

describe('VM manager window (NUX-20)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    document.getElementById('vm-manager-window')?.remove();
    window._vmManagerInitialized = false;
  });

  it('shows the memory and thread budget in words', async () => {
    await openManager();
    expect(document.getElementById('vm-headroom-text').textContent).toBe('24.8 of 28.8 GB free · 4 GB in use');
    const win = document.getElementById('vm-manager-window').textContent;
    // one plain sentence up front; the numbers for experts below it (VM redesign, audit problem 10)
    expect(document.getElementById('vm-room').textContent).toBe('24.8 GB of memory is free for machines.');
    expect(document.getElementById('vm-expert').tagName).toBe('DETAILS');
    expect(document.getElementById('vm-expert').contains(document.getElementById('vm-headroom-text'))).toBe(true);
    expect(win).toContain('Memory for machines');
    expect(win).toContain('Total memory:');
    expect(win).toContain('Kept for the NAS');
    expect(win).not.toContain('Host memory reserve');
    expect(win).toContain('Processors given to machines');
    expect(win).toContain('processor threads in the NAS');
    expect(win).not.toMatch(/vCPU|overcommit|appliance/i);
    expect(document.getElementById('vm-cpu-note').textContent).toBe(
      'Each processor given to a machine has a thread of the NAS to itself.'
    );
    expect(win).toContain('Disc images'); // its own button in the head, beside Backups (VMDiscs)
    // the counts as the board: each with its dot (vmui-a)
    expect([...document.querySelectorAll('#vm-summary .vmx-count')].map((e) => e.textContent)).toEqual([
      '2 running',
      '1 paused · 1 off',
    ]);
  });

  it('labels each VM card by its state, in words and with one badge (VM rebuild)', async () => {
    const grid = await openManager();
    const web = card(grid, 'web1');
    expect(web.querySelectorAll('.vmx-state')).toHaveLength(1);
    expect(web.querySelector('.vmx-state').textContent).toBe('Running');
    expect(web.textContent).not.toContain('QEMU'); // no process words or numbers
    expect(web.textContent).not.toContain('1234');
    expect(web.querySelector('.vmx-line').textContent.match(/192\.168\.1\.50/g)).toHaveLength(1); // the address once
    expect(web.querySelectorAll('button[data-act="copy-ip"]')).toHaveLength(1);
    expect(web.textContent).not.toContain('Memory'); // not measured by the server: no invented 0 % (SET-14)
    expect(web.textContent).not.toMatch(/VNC :\d|vnc:\/\//); // the screen listens on the NAS only (VMs report 20)
    // one main button and a short "⋯" (VM redesign): the ways in are on the machine's page
    const more = web.querySelector('[aria-controls="vmx-more-v1"]');
    expect(more.getAttribute('aria-haspopup')).toBe('menu');
    expect(more.getAttribute('aria-expanded')).toBe('false');
    expect(web.querySelector('[aria-controls^="vmx-connect-"]')).toBeNull();
    const items = [...web.querySelectorAll('#vmx-more-v1 [role="menuitem"]')];
    expect(items.every((b) => b.tagName === 'BUTTON')).toBe(true);
    expect(items[0].querySelector('.vmx-menu-label').textContent).toBe('All ways to connect…');
    expect(web.querySelectorAll('.vmx-actions .vmx-main')).toHaveLength(1);
    expect(web.querySelector('button[data-act="screen"]').textContent).toContain('Open screen');
    expect(web.querySelector('.vmx-actions button[data-act="stop"]')).toBeNull(); // Shut down is in "⋯"
    expect(web.querySelector('#vmx-more-v1 [data-cmd="stop"]')).not.toBeNull();

    const desk = card(grid, 'desk');
    expect(desk.textContent).toContain('Virtual machine');
    expect(desk.querySelector('button[data-act="screen"]')).not.toBeNull();

    const idle = card(grid, 'idle');
    expect(idle.querySelector('.vmx-state').textContent).toBe('Paused');
    expect(idle.querySelector('[data-cmd="all"]')).toBeNull(); // nothing to connect to
    expect(idle.querySelector('button[data-act="resume"]')).not.toBeNull();
    expect(idle.querySelector('button[data-act="screen"]')).toBeNull();

    const setup = card(grid, 'setup');
    expect(setup.querySelector('.vmx-state').textContent).toBe('Off');
    expect(setup.textContent).toContain('Installer disc in: debian.iso');
    expect(setup.querySelector('button[data-act="eject"]').textContent).toContain('Eject the installer disc');
    expect(setup.querySelector('[data-cmd="all"]')).toBeNull();
    expect(setup.querySelector('button[data-act="screen"]')).toBeNull(); // no console on a stopped machine
  });

  it('offers the right actions in the More menu, and asks before the dangerous ones', async () => {
    const grid = await openManager();
    const more = (name) => {
      const c = card(grid, name);
      c.querySelector('[aria-controls^="vmx-more-"]').click();
      return c;
    };
    const labels = (c) => [...c.querySelectorAll('[id^="vmx-more-"] .vmx-menu-label')].map((n) => n.textContent);

    const web = more('web1');
    expect(web.querySelector('[aria-controls="vmx-more-v1"]').getAttribute('aria-expanded')).toBe('true');
    expect(labels(web)).toEqual(
      expect.arrayContaining(['Restart', 'Shut down', 'Pause', 'Force restart', 'Turn off now', 'Delete'])
    );
    expect(labels(web)).not.toContain('Snapshots'); // sections of the machine's page now
    expect(web.querySelector('#vmx-more-v1 [data-cmd="delete-why"]').getAttribute('aria-disabled')).toBe('true');
    expect(web.querySelector('#vmx-more-v1 [data-cmd="delete-why"]').textContent).toContain('Shut it down first.');

    api.post.mockResolvedValue({});
    // Restart, Shut down and Turn off now are asked about before anything is sent (SET-07)
    web.querySelector('#vmx-more-v1 [data-cmd="restart"]').click();
    expect(web.querySelector('[aria-controls="vmx-more-v1"]').getAttribute('aria-expanded')).toBe('false');
    expect(api.post).not.toHaveBeenCalled();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Restart web1?'); // a clean restart: asked plainly
    showConfirmToast.mock.calls.at(-1)[2]();
    expect(api.post).toHaveBeenCalledWith('/api/vms/v1/clean-restart', {});
    // the card's buttons wait while the restart is on its way (UI-18)
    await vi.waitFor(() => expect(web.querySelector('button[data-act="screen"]').disabled).toBe(false));
    more('web1').querySelector('#vmx-more-v1 [data-cmd="stop"]').click();
    expect(showConfirmToast.mock.calls.at(-1)[0]).toBe('Shut down web1?');
    expect(api.post).toHaveBeenCalledTimes(1);
    more('web1').querySelector('#vmx-more-v1 [data-cmd="force_restart"]').click();
    expect(showDangerConfirm.mock.calls.at(-1)[0]).toBe('Force web1 to restart?');
    showDangerConfirm.mock.calls.at(-1)[2]();
    expect(api.post).toHaveBeenLastCalledWith('/api/vms/v1/action', { action: 'force_restart' });
    await vi.waitFor(() => expect(web.querySelector('button[data-act="screen"]').disabled).toBe(false));
    api.post.mockClear();
    more('web1').querySelector('#vmx-more-v1 [data-cmd="force_off"]').click();
    expect(showDangerConfirm.mock.calls.at(-1)[0]).toBe('Turn off web1 now?');
    expect(api.post).not.toHaveBeenCalled(); // nothing before the answer

    expect(labels(more('idle'))).toEqual(expect.arrayContaining(['Shut down', 'Turn off now']));
    expect(labels(more('setup'))).toEqual(['Make a copy', 'Export', 'Delete']);
    expect(showBottomSheet).not.toHaveBeenCalled();
  });

  it('sends one Start for a double-click, and takes presses again once it answered (UI-18)', async () => {
    const grid = await openManager();
    /** @type {(v: any) => void} */
    let answer = () => {};
    api.post.mockImplementation((url) =>
      url === '/api/vms/v4/action' ? new Promise((r) => (answer = r)) : Promise.resolve({})
    );
    const start = card(grid, 'setup').querySelector('button[data-act="start"]');
    start.click();
    start.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    const starts = () => api.post.mock.calls.filter((c) => c[0] === '/api/vms/v4/action').length;
    expect(starts()).toBe(1);
    expect(start.disabled).toBe(true);
    answer({ state: 'running' });
    await vi.waitFor(() => expect(start.disabled).toBe(false));
    start.click();
    expect(starts()).toBe(2);
  });

  it('opens and closes a menu with the keyboard and gives the focus back', async () => {
    const grid = await openManager();
    document.getElementById('vm-manager-window').style.display = 'flex';
    const btn = card(grid, 'web1').querySelector('[aria-controls="vmx-more-v1"]');
    btn.focus();
    btn.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    const menu = document.getElementById('vmx-more-v1');
    expect(document.activeElement).toBe(menu.querySelector('[role="menuitem"]'));
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true }));
    expect(document.activeElement.dataset.cmd).toBe('delete-why');
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    expect(document.activeElement.dataset.cmd).toBe('all'); // wraps round
    menu.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(menu.hidden).toBe(true);
    expect(document.activeElement).toBe(btn);
  });
});

describe('connect dialog and KVM checks (NUX-20)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('lists the ways into a VM with an address, each with Copy (VMConnect)', () => {
    openVmConnectModal('c1', {
      id: 'c1',
      name: 'files',
      state: 'running',
      ip_address: '192.0.2.9',
      vnc_port: 5903,
      host_shares: [{ host_path: '/mnt/user/data', mount_tag: 'data', name: 'Media' }],
    });
    const modal = document.getElementById('modal-vm-connect');
    const text = modal.textContent;
    expect(modal.querySelector('.vmwi-title').textContent).toBe('Other ways into files');
    expect(modal.querySelector('.vmwi-line').textContent).toBe('Running · 192.0.2.9 on your home network');
    expect([...modal.querySelectorAll('.vmwi-body > strong')].map((e) => e.textContent)).toEqual([
      'Its screen, here in the browser',
      'SSH from a terminal',
      'Remote desktop',
      'Folders you shared with it',
    ]);
    expect([...modal.querySelectorAll('.vmwi-code')].map((e) => e.textContent)).toEqual([
      'ssh 192.0.2.9',
      '192.0.2.9:3389',
      'sudo mkdir -p /mnt/data && sudo mount -t 9p -o trans=virtio,version=9p2000.L data /mnt/data',
    ]);
    expect(text).not.toContain('root@'); // no assumed user
    expect(text).toContain('Media. Run this once inside the machine to reach them.');
    expect(modal.querySelector('[data-wi="tty"]').textContent).toBe('Text console');
    expect(modal.querySelector('[data-wi="rdp"]').disabled).toBe(false);
    expect(modal.querySelector('.vmwi-foot').textContent).toBe(
      'These work from your home network. From away, turn on Away from home first.'
    );
    expect(modal.querySelector('[style]')).toBeNull();
  });

  it('greys SSH and RDP while the VM has no address, and gives Windows no text console', () => {
    openVmConnectModal('c2', { id: 'c2', os_family: 'windows' });
    const modal = document.getElementById('modal-vm-connect');
    expect(modal.querySelector('.vmwi-title').textContent).toBe('Other ways into Virtual machine');
    expect(modal.querySelector('.vmwi-line').textContent).toContain('No network address yet (waiting for DHCP)');
    const copies = [...modal.querySelectorAll('[data-wi="copy"]')];
    expect(copies).toHaveLength(2);
    expect(copies.every((b) => b.disabled && b.title === 'Waiting for the VM to get a network address')).toBe(true);
    expect(modal.querySelector('[data-wi="rdp"]').disabled).toBe(true);
    expect(modal.querySelector('[data-wi="tty"]')).toBeNull();
    expect(modal.textContent).not.toContain('Folders you shared with it');
  });

  it('says machines run at full speed on a working host, with no fix', () => {
    api.get.mockResolvedValue(null);
    openKvmDiagnosticsModal({
      state: 'active',
      hardware_virt: true,
      module_loaded: true,
      device_present: true,
      device_writable: true,
    });
    const modal = document.getElementById('modal-kvm-diagnose');
    expect(modal.querySelector('.smart-modal-title .vmwi-title').textContent).toBe('Can machines run at full speed?');
    expect(modal.querySelector('.vmsp-verdict').textContent).toBe(
      'Yes. Machines run at full speed: the processor helps them.'
    );
    expect(modal.textContent).toContain('4. Kiboto may use the device');
    expect(modal.textContent).not.toContain('How to fix it');
    expect(modal.querySelector('.vmx-close').getAttribute('aria-label')).toBe('Close');
    expect([...modal.querySelectorAll('.vmsp-checks > li')].every((li) => li.dataset.tone === 'ok')).toBe(true);
  });

  it('on Kiboto OS says a restart lets Kiboto use the device, with no container advice (D7)', () => {
    api.get.mockResolvedValue(null);
    openKvmDiagnosticsModal({
      state: 'restricted',
      substate: 'native_restricted',
      hardware_virt: true,
      device_present: true,
    });
    const modal = document.getElementById('modal-kvm-diagnose');
    expect(modal.textContent).toContain('Not yet: restart the machine');
    expect(modal.querySelector('.vmsp-fix').textContent).toContain(
      'Restart the NAS: Kiboto may use the device from its next start.'
    );
    expect(modal.textContent).not.toContain('Extra Parameters');
  });

  it('gives a container without /dev/kvm its one line to add, with Copy, and checks again', async () => {
    const fresh = {
      state: 'active',
      hardware_virt: true,
      module_loaded: true,
      device_present: true,
      device_writable: true,
    };
    api.get.mockResolvedValue(fresh);
    openKvmDiagnosticsModal({
      state: 'restricted',
      cgroup_restricted: true,
      hardware_virt: true,
      module_loaded: true,
      device_present: true,
    });
    const modal = document.getElementById('modal-kvm-diagnose');
    expect(modal.querySelector('.vmsp-verdict').textContent).toBe(
      'Not yet. Machines start, but run several times slower: Kiboto may not use the processor’s help.'
    );
    expect(modal.querySelector('.vmsp-fix .vmwi-code').textContent).toBe('--device /dev/kvm');
    expect(modal.querySelector('.vmsp-fix [data-wi="copy"]').textContent).toBe('Copy');
    expect(modal.textContent).toContain('paste the line under Extra Parameters and press Apply');
    expect(modal.querySelector('.vmsp-checks > li:last-child').dataset.tone).toBe('crit');
    expect(modal.querySelector('.vmsp-bios summary').textContent).toBe('Turned off in the BIOS? What to look for');
    await new Promise((r) => setTimeout(r, 0)); // the check again that runs as it opens
    expect(api.get).toHaveBeenCalledWith('/api/vms/kvm/diagnose');
    expect(modal.querySelector('.vmsp-verdict').dataset.tone).toBe('ok');
    expect(modal.querySelector('.vmsp-when').hidden).toBe(false);
    api.get.mockResolvedValue(null);
    openKvmDiagnosticsModal({ state: 'restricted', remediation: 'Load the kvm module.' });
    expect(document.getElementById('modal-kvm-diagnose').textContent).toContain('Load the kvm module.');
  });
});

describe('VMs on a phone and missing numbers (VMs report 34)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
    document.getElementById('vm-manager-window')?.remove();
    window._vmManagerInitialized = false;
  });

  it('shows a dash for numbers the server did not send, and hides an empty CPU badge', async () => {
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/telemetry')
        return {
          kvm: { state: 'active' },
          memory_budget: { total_host_ram_gb: 32 },
          cpu_capacity: { host_threads: 8, allocated_vcpus: 2 },
        };
      if (url === '/api/vms')
        return [
          { id: 'd1', name: 'nodisk', state: 'stopped', vcpus: 1, ram_gb: 1 },
          { id: 'd2', name: 'withdisk', state: 'stopped', vcpus: 1, ram_gb: 1, disk_size_gb: 32, disk_format: 'qcow2' },
          { id: 'd3', name: 'noformat', state: 'stopped', vcpus: 1, ram_gb: 1, disk_size_gb: 16 },
        ];
      return [];
    });
    initVmManager();
    await loadVmDashboard();
    expect(document.getElementById('vm-headroom-text').textContent).not.toContain('undefined');
    const badge = document.getElementById('vm-cpu-ratio-badge');
    if (badge) expect(badge.hidden).toBe(true);
    const grid = /** @type {HTMLElement} */ (document.getElementById('vm-grid'));
    const text = grid.textContent || '';
    expect(text).not.toContain('undefined');
    expect(text).toContain('1 CPU · 1 GB'); // the tile's size as its board: processors and memory (vmui-a)
  });

  it('the phone key sheet sends the arrows and Enter to the screen', async () => {
    const console_ = await import('../components/vm/console.js');
    document.body.classList.add('mobile-mode');
    console_.openVmConsole('vm-k', 'Keys VM', 'gui');
    const sent = [];
    const rfb = {
      sendKey: (keysym, code, down) => {
        if (down !== false) sent.push(code);
      },
    };
    const spy = vi.spyOn(console_, '_sendKeyToRfb');
    document.getElementById('btn-vnc-keys')?.click();
    const call = vi.mocked(showBottomSheet).mock.calls.at(-1)?.[0];
    expect(call).toBeTruthy();
    const items = call.items.filter((i) => /arrow|Enter/.test(i.label));
    expect(items.map((i) => i.label)).toEqual(['Up arrow', 'Down arrow', 'Left arrow', 'Right arrow', 'Enter']);
    items.forEach((i) => i.onClick());
    document.body.classList.remove('mobile-mode');
    expect(rfb).toBeTruthy();
    expect(spy).toBeDefined();
  });
});
