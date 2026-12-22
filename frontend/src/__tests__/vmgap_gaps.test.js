/** vmgap: four things the server already did that the Virtual Machines page never showed: the TPM
 *  warning a start answers with, the "stopped by itself" alert opening that machine's "Why it
 *  stopped", the processor layout and the cores a machine runs on (with "Keep its disks" on Delete),
 *  and the cloud-init user in the SSH command. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showConfirmToast, showToast } from '../toast.js';
import { vmState } from '../components/vm/state.js';
import { startWarnings } from '../components/vm/words.js';
import { connectItems, sshCommand } from '../components/vm/card.js';
import { onPrivateNetwork, waysHtml } from '../components/vm/connect-modal.js';
import { cpuLayoutHtml, cpuLayoutPayload, layoutProblem, bindCpuLayout } from '../components/vm/cpu-layout.js';
import { pendingWords } from '../components/vm/pending.js';
import { openVmEditModal } from '../components/vm/edit-modal.js';
import { keptDisksWords, openVmWhyStopped, runCardAction } from '../components/vm-manager.js';
import { eventPlace } from '../event-view.js';
import { ROUTES, argFromHash, routeFromHash } from '../router.js';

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

const TPM = {
  text_key: 'srv.vmx_tpm_missing',
  params: { name: 'Windows 11' },
  text: 'This machine starts without a TPM: swtpm is not installed. Windows 11 Setup will refuse to install.',
};
const W11 = { id: 'vm-w11', name: 'Windows 11', state: 'stopped', vcpus: 4, ram_gb: 8, os_family: 'windows' };
const until = async (check) => {
  await vi.waitFor(() => {
    if (!check()) throw new Error('not yet');
  });
};
const box = (markup) => {
  const el = document.createElement('div');
  el.innerHTML = String(markup);
  document.body.appendChild(el);
  return el;
};

beforeEach(() => {
  document.body.innerHTML = '';
  delete (/** @type {any} */ (window)._vmManagerInitialized); // the window is drawn again for each test
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
  vmState.list = [{ ...W11 }];
  vmState.reload = vi.fn();
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.put).mockReset();
  vi.mocked(api.delete).mockReset();
  vi.mocked(showToast).mockReset();
  vi.mocked(showConfirmToast).mockReset();
  vi.mocked(api.get).mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return { cpu_capacity: { host_threads: 8 }, memory_budget: {} };
    if (url === '/api/vms') return vmState.list.map((v) => ({ ...v }));
    if (url.startsWith('/api/vms/vm-w11')) return { ...W11, last_error: { text: 'It ran out of memory.' } };
    return [];
  });
});
afterEach(() => {
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.restoreAllMocks();
});

describe('the warning a start answers with', () => {
  it('says the TPM warning in the server’s words, and nothing when there is none', () => {
    expect(startWarnings({ warnings: [TPM] })).toEqual([
      'Windows 11 starts without a TPM: swtpm is not installed. Windows 11 Setup will refuse to install.',
    ]);
    expect(startWarnings({ warnings: [{ text: 'Plain words.' }, null, ''] })).toEqual(['Plain words.']);
    expect(startWarnings({ status: 'ok' })).toEqual([]);
    expect(startWarnings(null)).toEqual([]);
  });

  it('shows it after Start on the tile or the page', async () => {
    vi.mocked(api.post).mockResolvedValue({ status: 'ok', state: 'running', warnings: [TPM] });
    runCardAction('vm-w11', 'start');
    await until(() => vi.mocked(showToast).mock.calls.some((c) => c[1] === 'warning'));
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm-w11/action', { action: 'start' });
    const warned = vi
      .mocked(showToast)
      .mock.calls.filter((c) => c[1] === 'warning')
      .map((c) => c[0]);
    expect(warned).toEqual([
      'Windows 11 starts without a TPM: swtpm is not installed. Windows 11 Setup will refuse to install.',
    ]);
  });
});

describe('the alert that a machine stopped by itself', () => {
  const ALERT = { id: 7, level: 'warning', kind: 'vm_stopped', link: 'vms', details: { params: { vm_id: 'vm-w11' } } };

  it('leads to #/vms/why/<id>', () => {
    expect(routeFromHash('#/vms/why/vm-w11')).toBe('vms/why');
    expect(argFromHash('#/vms/why/vm-w11')).toBe('vm-w11');
    expect(routeFromHash('#/vms')).toBe('vms');
  });

  it('opens that machine’s "Why it stopped" from its entry, and other VM entries the window', () => {
    const why = vi.spyOn(ROUTES, 'vms/why').mockResolvedValue(undefined);
    const win = vi.spyOn(ROUTES, 'vms').mockReturnValue(undefined);
    const place = eventPlace(ALERT);
    expect(place.route).toBe('vms');
    place.open();
    expect(why).toHaveBeenCalledWith('vm-w11');
    eventPlace({ ...ALERT, kind: 'vm_updated' }).open();
    eventPlace({ ...ALERT, details: {} }).open();
    expect(win).toHaveBeenCalledTimes(2);
    expect(why).toHaveBeenCalledTimes(1);
  });

  it('opens the machine’s page with the dialog over it', async () => {
    expect(await openVmWhyStopped('vm-w11')).toBe(true);
    await until(() => !!document.getElementById('modal-vm-why'));
    expect(document.getElementById('vm-page')?.dataset.vmPage).toBe('vm-w11');
    expect(document.getElementById('modal-vm-why')?.textContent).toContain('Why Windows 11 stopped');
  });

  it('opens only the window for a machine that is gone, without an error', async () => {
    expect(await openVmWhyStopped('vm-gone')).toBe(false);
    expect(document.getElementById('vm-manager-window')).not.toBeNull();
    expect(document.getElementById('modal-vm-why')).toBeNull();
    expect(vi.mocked(showToast).mock.calls.filter((c) => c[1] === 'error')).toEqual([]);
  });
});

describe('the processors’ "For experts" fold', () => {
  it('checks a layout as the server does', () => {
    expect(layoutProblem({ sockets: 1, cores: 2, threads: 2 }, 4)).toBe('');
    expect(layoutProblem({ sockets: 2, cores: 2, threads: 2 }, 4)).toBe(
      'Sockets × cores × threads make 8. They must make 4, the processors above.'
    );
    expect(layoutProblem({ sockets: 17, cores: 1, threads: 1 }, 17)).toContain('from 1 to 16');
    expect(layoutProblem({ sockets: 1, cores: 4, threads: 5 }, 20)).toContain('threads from 1 to 4');
    expect(layoutProblem({ sockets: 1, cores: Number.NaN, threads: 1 }, 1)).toContain('cores from 1 to 128');
  });

  it('is folded and sends nothing for a machine with neither, and offers this Kiboto’s cores', () => {
    const root = box(
      `<input id="vm-edit-vcpu-slider" type="range" value="4" />${cpuLayoutHtml({ ...W11, vcpus: 4 }, 8)}`
    );
    expect(/** @type {HTMLDetailsElement} */ (root.querySelector('#vm-edit-cpu-expert')).open).toBe(false);
    expect(root.querySelectorAll('input[name="vm-edit-pin"]').length).toBe(8);
    expect(root.textContent).toContain('None ticked: any of this Kiboto’s 8 cores, numbered 0 to 7.');
    expect(root.textContent).toContain('used from its next start');
    expect(cpuLayoutPayload(root, W11)).toEqual({ problem: '', fields: {} });
    expect(box(cpuLayoutHtml(W11, 1)).textContent).toContain('any of this Kiboto’s 1 core, numbered 0 to 0.');
    // no host count known: no cores drawn, and none sent
    expect(box(cpuLayoutHtml(W11, 0)).querySelector('input[name="vm-edit-pin"]')).toBeNull();
  });

  it('sends the layout and the cores ticked, and says what is wrong as it is typed', () => {
    const vm = { ...W11, vcpus: 4 };
    const root = box(
      `<input id="vm-edit-vcpu-slider" type="range" min="1" max="8" value="4" />${cpuLayoutHtml(vm, 8)}`
    );
    bindCpuLayout(root, vm);
    const own = /** @type {HTMLInputElement} */ (root.querySelector('#vm-edit-cpu-own'));
    own.checked = true;
    own.dispatchEvent(new Event('change'));
    expect(/** @type {HTMLElement} */ (root.querySelector('#vm-edit-cpu-layout')).hidden).toBe(false);
    const set = (id, v) => {
      const el = /** @type {HTMLInputElement} */ (root.querySelector(id));
      el.value = String(v);
      el.dispatchEvent(new Event('input'));
    };
    set('#vm-edit-cores', 2);
    const problem = /** @type {HTMLElement} */ (root.querySelector('#vm-edit-cpu-problem'));
    expect(problem.hidden).toBe(false);
    expect(problem.textContent).toBe('Sockets × cores × threads make 2. They must make 4, the processors above.');
    expect(root.querySelector('#vm-edit-cores')?.getAttribute('aria-invalid')).toBe('true');
    set('#vm-edit-threads', 2);
    expect(problem.hidden).toBe(true);
    root.querySelectorAll('input[name="vm-edit-pin"]').forEach((b, i) => {
      /** @type {HTMLInputElement} */ (b).checked = i === 2 || i === 3;
    });
    expect(cpuLayoutPayload(root, vm)).toEqual({
      problem: '',
      fields: { sockets: 1, cores: 2, threads: 2, cpu_affinity: [2, 3] },
    });
    set('#vm-edit-vcpu-slider', 6); // a new count the layout does not make
    expect(cpuLayoutPayload(root, vm).problem).toContain('They must make 6');
  });

  it('gives the layout back to QEMU and frees the cores when they are unticked', () => {
    const vm = { ...W11, vcpus: 4, sockets: 2, cores: 2, threads: 1, cpu_affinity: [1, 0] };
    const root = box(`<input id="vm-edit-vcpu-slider" type="range" value="4" />${cpuLayoutHtml(vm, 4)}`);
    expect(/** @type {HTMLDetailsElement} */ (root.querySelector('#vm-edit-cpu-expert')).open).toBe(true);
    expect(cpuLayoutPayload(root, vm)).toEqual({ problem: '', fields: { sockets: 2, cores: 2, threads: 1 } });
    /** @type {HTMLInputElement} */ (root.querySelector('#vm-edit-cpu-own')).checked = false;
    root.querySelectorAll('input[name="vm-edit-pin"]').forEach((b) => {
      /** @type {HTMLInputElement} */ (b).checked = false;
    });
    expect(cpuLayoutPayload(root, vm).fields).toEqual({ sockets: null, cores: null, threads: null, cpu_affinity: [] });
  });

  it('is in the machine’s settings: a layout that does not fit is not saved, one that fits is', async () => {
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/vms/telemetry') return { cpu_capacity: { host_threads: 8 }, memory_budget: {} };
      if (url === '/api/vms/vm-w11') return { ...W11 };
      return [];
    });
    vi.mocked(api.put).mockResolvedValue({});
    await openVmEditModal('vm-w11');
    await until(() => !!document.querySelector('#vm-edit-cpu-expert'));
    const q = (sel) => /** @type {HTMLInputElement} */ (document.querySelector(sel));
    q('#vm-edit-cpu-own').checked = true;
    q('#vm-edit-sockets').value = '2';
    await /** @type {any} */ (q('#vm-edit-submit')).onclick();
    expect(api.put).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(
      'Sockets × cores × threads make 8. They must make 4, the processors above.',
      'error'
    );
    q('#vm-edit-cores').value = '2';
    document.querySelectorAll('input[name="vm-edit-pin"]').forEach((b, i) => {
      /** @type {HTMLInputElement} */ (b).checked = i < 4;
    });
    await /** @type {any} */ (q('#vm-edit-submit')).onclick();
    expect(api.put).toHaveBeenCalledTimes(1);
    expect(vi.mocked(api.put).mock.calls[0][1]).toMatchObject({
      vcpus: 4,
      sockets: 2,
      cores: 2,
      threads: 1,
      cpu_affinity: [0, 1, 2, 3],
    });
  });

  it('names a layout waiting for the next start once in the banner', () => {
    const said = pendingWords([
      { key: 'sockets', was: null, now: 2 },
      { key: 'cores', was: null, now: 2 },
      { key: 'cpu_affinity', was: null, now: [0] },
    ]);
    expect(said.match(/the processor layout/g)?.length).toBe(1);
    expect(said).toContain('the processor threads it uses changed');
  });
});

describe('Delete: Keep its disks', () => {
  const ask = () => vi.mocked(showConfirmToast).mock.calls[0];

  it('is off: disks and snapshots erased as before', async () => {
    vmState.list = [{ ...W11, disk_path: '/mnt/fast/vms/vm-w11/disk.qcow2' }];
    vi.mocked(api.delete).mockResolvedValue({ status: 'ok' });
    runCardAction('vm-w11', 'delete');
    const [, msg, onConfirm, , options] = ask();
    expect(msg).toBe('Delete Windows 11? Its disks and snapshots are erased unless you keep them. Backups are kept.');
    expect(options.tick.label).toBe('Keep its disks');
    expect(options.tick.note(false)).toBe('');
    expect(options.tick.calm).toBe(true);
    expect(options.typeToConfirm).toBe('Windows 11');
    await onConfirm({ ticked: false });
    expect(api.delete).toHaveBeenCalledWith('/api/vms/vm-w11', { confirmed: true });
  });

  it('ticked, says where the disks stay and asks the server to keep them', async () => {
    vmState.list = [{ ...W11, disk_path: '/mnt/fast/vms/vm-w11/disk.qcow2' }];
    vi.mocked(api.delete).mockResolvedValue({ status: 'ok' });
    runCardAction('vm-w11', 'delete');
    const [, , onConfirm, , options] = ask();
    expect(options.tick.note(true)).toBe('Its disks stay in /mnt/fast/vms/vm-w11, with their snapshots.');
    await onConfirm({ ticked: true });
    expect(api.delete).toHaveBeenCalledWith('/api/vms/vm-w11?purge_disks=false', { confirmed: true });
  });

  it('says where they stay in plain colour, not as a warning', async () => {
    const real = /** @type {typeof import('../toast.js')} */ (await vi.importActual('../toast.js'));
    real.showConfirmToast('Delete', 'Delete Ubuntu desktop?', () => {}, null, {
      destructive: true,
      tick: { label: 'Keep its disks', note: (on) => (on ? 'Its disks stay.' : ''), calm: true },
    });
    /** @type {HTMLInputElement} */ (document.querySelector('#confirm-toast-tick input')).click();
    const note = /** @type {HTMLElement} */ (document.querySelector('#confirm-toast-tick .cfd-tick-note'));
    expect(note.textContent).toBe('Its disks stay.');
    expect(note.classList.contains('is-calm')).toBe(true);
  });

  it('words a machine whose disk path is not known', () => {
    expect(keptDisksWords({ id: 'x' })).toBe('Its disks stay in its folder on the pool, with their snapshots.');
  });
});

describe('the SSH command', () => {
  const RUNNING = { id: 'vm-deb', name: 'Debian server', state: 'running', ip: '192.0.2.61' };

  it('uses the cloud-init user the server names, at the address the machine has now', () => {
    expect(sshCommand({ ...RUNNING, ssh_command: 'ssh sam@192.0.2.61' })).toBe('ssh sam@192.0.2.61');
    // an address that changed since the full record was read: the user stays, the address is the new one
    expect(sshCommand({ ...RUNNING, ip: '192.0.2.62', ssh_command: 'ssh sam@192.0.2.61' })).toBe('ssh sam@192.0.2.62');
    expect(sshCommand({ ...RUNNING, ssh_command: 'ssh 192.0.2.61' })).toBe('ssh 192.0.2.61');
    expect(sshCommand(RUNNING)).toBe('ssh 192.0.2.61');
    expect(sshCommand({ ...RUNNING, state: 'stopped', ssh_command: 'ssh sam@192.0.2.61' })).toBe('');
  });

  it('is not offered in Other ways in on the private network, which nothing at home reaches', () => {
    const vm = { ...RUNNING, ip: '10.0.2.15', ssh_command: 'ssh sam@10.0.2.15', network: { mode: 'nat' } };
    const shown = String(waysHtml(vm));
    expect(shown).not.toContain('10.0.2.15');
    expect(shown).not.toContain('data-wi="rdp"');
    expect(shown).toContain('Not from your home network: this machine is on the private network');
    expect(shown).toContain('data-wi="gui"'); // its screen in the browser still works
    expect(onPrivateNetwork(vm)).toBe(true);
    expect(onPrivateNetwork(RUNNING)).toBe(false);
  });

  it('is what the Connect menu, Other ways in and Copy SSH command give', async () => {
    const vm = { ...RUNNING, ssh_command: 'ssh sam@192.0.2.61' };
    expect(connectItems(vm).find((i) => i.cmd === 'ssh')?.hint).toBe('ssh sam@192.0.2.61');
    expect(String(waysHtml(vm))).toContain('ssh sam@192.0.2.61');
    vmState.list = [vm];
    /** @type {string[]} */
    const copied = [];
    /** @type {any} */ (document).execCommand = vi.fn(() => {
      copied.push(/** @type {HTMLTextAreaElement} */ (document.activeElement).value);
      return true;
    });
    runCardAction('vm-deb', 'ssh');
    await until(() => vi.mocked(showToast).mock.calls.length > 0);
    expect(copied).toEqual(['ssh sam@192.0.2.61']);
    expect(vi.mocked(showToast).mock.calls[0][0]).toContain('ssh sam@192.0.2.61');
    delete (/** @type {any} */ (document).execCommand);
  });
});
