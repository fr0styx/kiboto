/** NUX-20, then vmui-b: Settings → Virtual machines keeps the counts and the host facts, in translatable
 *  words, and links to the Virtual Machines app's own settings page instead of a read-only copy of its
 *  list (audit problem 2). */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { initManagement } from '../components/management.js';
import { api } from '../api.js';

const src = (p) => readFileSync(resolve(__dirname, '..', p), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 20));
const SHELL = `<div id="management-modal-overlay"><div id="management-window"><div id="management-window-header"></div></div></div>`;

function start(tel, list) {
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    if (url === '/api/vms/telemetry') return tel;
    if (url === '/api/vms?light=1') return list;
    throw null; // a rejection without an error object
  });
  vi.spyOn(api, 'post').mockResolvedValue({});
  try {
    initManagement();
  } catch (_) {
    /* parts of the window this test doesn't build */
  }
  window.dispatchEvent(new Event('vm-updated'));
  return flush();
}

describe('Settings → Virtual machines (NUX-20, vmui-b)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('counts the machines and labels the host facts', async () => {
    document.body.innerHTML = `${SHELL}
      <span id="mgmt-hub-vms-pill"></span><span id="mgmt-sidebar-vms-badge"></span><div id="mgmt-vms-kvm-body"></div>`;
    await start({ kvm: { state: 'active' }, cpu_capacity: { host_threads: 8 }, vhost_net: true, bridges: ['br0'] }, [
      { id: 'a', name: 'web', state: 'running' },
      { id: 'b', name: 'db', state: 'stopped' },
    ]);
    expect(document.getElementById('mgmt-hub-vms-pill')?.textContent).toBe('1 Running');
    expect(document.getElementById('mgmt-sidebar-vms-badge')?.textContent).toBe('2 VMs');
    const text = document.body.textContent;
    for (const w of ['Hardware virtualization', '8 Threads', 'Faster networking (vhost-net)', 'Supported', 'br0'])
      expect(text).toContain(w);
  });

  it('the pane is a link to the app’s settings, with no list, buttons or create route of its own', () => {
    const html = src('windows/management-window.html');
    const pane = html.slice(html.indexOf('id="mgmt-sec-vms"'), html.indexOf('id="mgmt-sec-hardware"'));
    expect(pane).toContain('id="btn-mgmt-vm-settings"');
    for (const gone of [
      'mgmt-pane-vms-create',
      'mgmt-vms-grid',
      'btn-mgmt-vm-create',
      'btn-mgmt-vm-refresh',
      'btn-mgmt-vm-iso-library',
    ])
      expect(pane).not.toContain(gone);
    const mgmt = src('components/management.js');
    expect(mgmt).not.toContain("'mgmt-pane-vms-create'");
  });

  it('leaves out what the server did not say', async () => {
    document.body.innerHTML = `${SHELL}<div id="mgmt-vms-kvm-body"></div>`;
    await start({}, null);
    expect(document.getElementById('mgmt-vms-kvm-body')?.textContent).not.toContain('undefined');
  });
});
