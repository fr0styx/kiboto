/** Cloud images' ready-made roles (vmcloud-1): the chooser, its checks and what it sends, and the
 *  new-machine wizard with a k3s agent picked, driven as a person would. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { vmState } from '../components/vm/state.js';
import { openVmCreateWizard } from '../components/vm/create-wizard.js';
import { cloudProblem, createPayload } from '../components/vm/create-choices.js';
import {
  ROLE_IDS,
  newRole,
  readRole,
  roleChooserHtml,
  roleName,
  roleProblem,
  rolePayload,
  syncRoleFields,
} from '../components/vm/cloud-roles.js';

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

const JOIN = 'K10f3c0ffee0123::server:5e3a9b1c7d'; // a made-up join code
const KEY = 'ssh-ed25519 AAAAC3Nza anna@laptop';

function mount(role) {
  const box = document.createElement('div');
  box.innerHTML = String(roleChooserHtml(role));
  document.body.appendChild(box);
  return box;
}
const pick = (box, kind) => {
  const radio = box.querySelector(`input[name="vmx-ci-role"][value="${kind}"]`);
  radio.checked = true;
  radio.dispatchEvent(new Event('change', { bubbles: true }));
};
const shown = (box) =>
  [...box.querySelectorAll('[data-ci-role]')].filter((d) => !d.hidden).map((d) => d.dataset.ciRole);

describe('the ready-made role chooser', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('offers the five roles with none ticked and no extra fields', () => {
    const box = mount();
    const radios = [...box.querySelectorAll('input[name="vmx-ci-role"]')];
    expect(radios.map((r) => r.value)).toEqual(ROLE_IDS);
    expect(radios.find((r) => r.checked).value).toBe('none');
    expect(box.querySelector('legend').textContent).toBe('Ready-made role');
    expect(shown(box)).toEqual([]);
    expect(readRole(box)).toEqual({ kind: 'none', runtime: 'none', serverUrl: '', token: '' });
  });

  it('shows the language for a dev box and the server fields for a k3s agent', () => {
    const box = mount();
    pick(box, 'devbox');
    syncRoleFields(box);
    expect(shown(box)).toEqual(['devbox']);
    const langs = [...box.querySelectorAll('#vmx-ci-runtime option')].map((o) => `${o.value}:${o.textContent}`);
    expect(langs).toEqual(['none:Only Git and the build tools', 'python:Python', 'node:Node.js', 'go:Go', 'rust:Rust']);
    pick(box, 'k3s_agent');
    syncRoleFields(box);
    expect(shown(box)).toEqual(['k3s_agent']);
    expect(box.querySelector('#vmx-ci-k3s-join').type).toBe('password'); // not shown on screen
    box.querySelector('#vmx-ci-k3s-url').value = ' https://192.0.2.10:6443 ';
    box.querySelector('#vmx-ci-k3s-join').value = JOIN;
    expect(readRole(box)).toEqual({
      kind: 'k3s_agent',
      runtime: 'none',
      serverUrl: 'https://192.0.2.10:6443',
      token: JOIN,
    });
  });

  it('keeps the answers when drawn again', () => {
    const box = mount({ kind: 'devbox', runtime: 'go', serverUrl: '', token: '' });
    expect(shown(box)).toEqual(['devbox']);
    expect(box.querySelector('#vmx-ci-runtime').value).toBe('go');
    expect(readRole(box).kind).toBe('devbox');
  });

  it('checks the answers', () => {
    const cloud = { keys: [KEY] };
    expect(roleProblem(newRole(), cloud)).toBe('');
    expect(roleProblem(undefined, cloud)).toBe('');
    expect(roleProblem({ kind: 'devbox' }, { keys: [] })).toContain('Add your SSH key');
    expect(roleProblem({ kind: 'devbox' }, cloud)).toBe('');
    const agent = { kind: 'k3s_agent', serverUrl: 'https://192.0.2.10:6443', token: JOIN };
    expect(roleProblem(agent, cloud)).toBe('');
    for (const url of ['', 'http://192.0.2.10', 'https://a b', 'https://x/api', 'https://u@x'])
      expect(roleProblem({ ...agent, serverUrl: url }, cloud)).toContain('https://192.0.2.10:6443');
    for (const bad of ['', 'short', `${JOIN} x`, `${JOIN}\nruncmd: [x]`])
      expect(roleProblem({ ...agent, token: bad }, cloud)).toContain('node-token');
    // the cloud answers' own check ends with the role's
    const c = { user: 'anna', keys: [], password: 'Dummy-Other-77', address: '', gateway: '' };
    expect(cloudProblem({ ...c, role: { kind: 'devbox' } })).toContain('SSH key');
    expect(cloudProblem({ ...c, role: newRole() })).toBe('');
  });

  it('sends only what each role needs, and nothing for none', () => {
    expect(rolePayload(newRole())).toBeNull();
    expect(rolePayload(null)).toBeNull();
    expect(rolePayload({ kind: 'weird' })).toBeNull();
    expect(rolePayload({ ...newRole(), kind: 'docker', token: JOIN })).toEqual({ kind: 'docker' });
    expect(rolePayload({ ...newRole(), kind: 'k3s_server' })).toEqual({ kind: 'k3s_server' });
    expect(rolePayload({ ...newRole(), kind: 'devbox', runtime: 'rust' })).toEqual({ kind: 'devbox', runtime: 'rust' });
    expect(rolePayload({ kind: 'devbox' })).toEqual({ kind: 'devbox', runtime: 'none' });
    expect(rolePayload({ kind: 'k3s_agent', serverUrl: 'https://192.0.2.10', token: JOIN })).toEqual({
      kind: 'k3s_agent',
      server_url: 'https://192.0.2.10',
      token: JOIN,
    });
    expect(roleName({ kind: 'devbox', runtime: 'node' })).toBe('Dev box · Node.js');
    expect(roleName({ kind: 'devbox', runtime: 'none' })).toBe('Dev box');
    expect(roleName({ kind: 'nope' })).toBe('No role');
    const s = {
      choice: 'cloud',
      hw: { os_family: 'linux', vcpus: 2, ram_gb: 2, disk_size_gb: 20, disk_bus: 'virtio' },
      cloud: { user: 'anna', keys: [KEY], password: '', address: '', gateway: '', role: { kind: 'docker' } },
    };
    expect(createPayload(s).cloud_init).toEqual({ user: 'anna', ssh_keys: [KEY], role: { kind: 'docker' } });
    expect(createPayload({ ...s, cloud: { ...s.cloud, role: newRole() } }).cloud_init.role).toBeUndefined();
  });
});

describe('the wizard with a role', () => {
  const wiz = () => document.getElementById('modal-vm-wizard');
  const click = (sel) => wiz().querySelector(sel).click();
  const flush = async (n = 6) => {
    for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
  };

  beforeEach(() => {
    vi.clearAllMocks();
    document.body.innerHTML = '';
    vmState.list = [];
    vmState.networks = [];
    vmState.telemetry = { cpu_capacity: { host_threads: 4 }, memory_budget: { safe_slider_max_gb: 6 } };
    vmState.reload = vi.fn();
    api.get.mockImplementation(async (url) => {
      if (url === '/api/vms/catalog')
        return [{ id: 'alpine-325-cloud', name: 'Alpine Linux 3.25 cloud image', kind: 'cloud', downloaded: true }];
      if (url === '/api/vms/networks') return [{ id: 'nat' }];
      if (url === '/api/storage/shares') return { shares: [] };
      return [];
    });
    api.post.mockImplementation(async (url) => {
      if (url.startsWith('/api/vms/catalog/')) return { status: 'already_present', path: '/isos/alpine.qcow2' };
      if (url === '/api/vms') return { id: 'vm-new' };
      return {};
    });
  });

  it('sends a k3s agent with its server and token, and the review never shows the token', async () => {
    openVmCreateWizard();
    await flush();
    click('[data-choice="cloud"]');
    click('[data-wiz="next"]');
    expect(wiz().querySelector('input[name="vmx-ci-role"]:checked').value).toBe('none');
    wiz().querySelector('#vmx-ci-user').value = 'anna';
    wiz().querySelector('#vmx-ci-keys').value = KEY;
    pick(wiz(), 'k3s_agent');
    expect(wiz().querySelector('[data-ci-role="k3s_agent"]').hidden).toBe(false); // the wizard showed its fields
    click('[data-wiz="next"]');
    expect(wiz().querySelector('.vmx-wiz-problem').textContent).toContain('https://192.0.2.10:6443');
    wiz().querySelector('#vmx-ci-k3s-url').value = 'https://192.0.2.10:6443';
    wiz().querySelector('#vmx-ci-k3s-join').value = JOIN;
    click('[data-wiz="next"]');
    click('[data-wiz="next"]');
    expect(wiz().textContent).toContain('Install the role on its first start: k3s agent');
    expect(wiz().textContent).toContain('Ready-made role');
    expect(wiz().textContent).not.toContain(JOIN);
    click('[data-wiz="create"]');
    await flush(10);
    const body = api.post.mock.calls.find((c) => c[0] === '/api/vms')[1];
    expect(body.cloud_init).toEqual({
      user: 'anna',
      ssh_keys: [KEY],
      role: { kind: 'k3s_agent', server_url: 'https://192.0.2.10:6443', token: JOIN },
    });
  });
});
