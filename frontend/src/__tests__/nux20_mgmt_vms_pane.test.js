/** NUX-20, then vmui-b, then setui-b: Settings → Virtual machines was a link to the app's own settings
 *  and the host facts. The page left Settings: its links open the Virtual Machines settings, which
 *  now hold the host facts, and Settings › Apps has its row (audit problem 2). */
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const settingsOpened = vi.hoisted(() => vi.fn());
vi.mock('../components/vm-manager.js', () => ({ openVmManagerSettings: settingsOpened }));
const { initManagement } = await import('../components/management.js');
const { householdHtml } = await import('../components/vm/settings-page.js');
const { APP_ROWS } = await import('../components/management/apps-page.js');
const { api } = await import('../api.js');

const src = (p) => readFileSync(resolve(__dirname, '..', p), 'utf8');
const flush = () => new Promise((r) => setTimeout(r, 20));
const SHELL = `<div id="management-modal-overlay"><div id="management-window"><div id="management-window-header"></div></div></div>`;

describe('Settings → Virtual machines (NUX-20, vmui-b, setui-b)', () => {
  afterEach(() => vi.restoreAllMocks());

  it('an old link to the page opens the app’s own settings', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({});
    document.body.innerHTML = SHELL;
    try {
      initManagement();
    } catch (_) {
      /* parts of the window this test doesn't build */
    }
    for (const id of ['mgmt-sec-vms', 'vms', 'mgmt-pane-vms-kvm', 'settings/apps/vms']) {
      settingsOpened.mockClear();
      window.openManagementWindow(id);
      await flush();
      expect(settingsOpened, id).toHaveBeenCalledTimes(1);
    }
  });

  it('the host facts are in the app’s Household settings, in translatable words', () => {
    const box = document.createElement('div');
    box.innerHTML = String(
      householdHtml(
        { kvm: { substate: 'active' }, tel: { cpu_capacity: { host_threads: 8 }, vhost_net: true, bridges: ['br0'] } },
        true,
        true
      )
    );
    const text = box.textContent || '';
    for (const w of [
      'Hardware virtualization',
      'Processor threads',
      '8',
      'Faster networking (vhost-net)',
      'Supported',
      'br0',
    ])
      expect(text).toContain(w);
    box.innerHTML = String(householdHtml({ tel: {} }, false, false));
    expect(box.textContent).not.toContain('undefined');
    expect(box.querySelector('#vmset-host')).toBeNull(); // nothing said: no facts row
  });

  it('Settings has no page of its own for them, and Apps has the way there', () => {
    const html = src('windows/management-window.html');
    for (const gone of ['id="mgmt-sec-vms"', 'mgmt-pane-vms-create', 'btn-mgmt-vm-settings', 'mgmt-vms-kvm-body'])
      expect(html).not.toContain(gone);
    expect(html).not.toContain('data-settings-page="apps/vms"');
    expect(src('components/management.js')).not.toContain("'mgmt-pane-vms-create'");
    APP_ROWS.find((r) => r.id === 'vm')?.open();
    return flush().then(() => expect(settingsOpened).toHaveBeenCalled());
  });
});
