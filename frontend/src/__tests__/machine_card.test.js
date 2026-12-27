// This machine: the clock and the SSH switch of a machine set up for Kiboto, each part drawn on the page
// that holds it now (setui-b); hidden where Kiboto is a guest.
import { describe, it, expect, vi, beforeEach } from 'vitest';

let state;
const puts = [];
let putFails = null;
vi.mock('../api.js', () => ({
  api: {
    get: async () => {
      if (state instanceof Error) throw state;
      return state;
    },
    post: async (url, body) => {
      puts.push([url, body]);
      if (putFails) throw putFails;
      return { status: 'trial', canary_id: 'k', timeout_sec: 60, url: '' };
    },
    put: async (url, body) => {
      puts.push([url, body]);
      if (putFails) throw putFails;
      if ('ssh' in body) state = { ...state, ssh: { ...state.ssh, on: body.ssh } };
      if ('ssh_passwords' in body) state = { ...state, ssh_passwords: body.ssh_passwords };
      if ('clock_automatic' in body) state = { ...state, clock: { ...state.clock, automatic: body.clock_automatic } };
      return state;
    },
  },
}));

const { renderMachineCard, clockStatus, sshStatus, sshPasswordsStatus, bridgeStatus, systemDiskStatus } =
  await import('../components/management/machine-card.js');
const trial = vi.hoisted(() => ({ showNetTrial: vi.fn() }));
vi.mock('../components/management/net-trial.js', () => trial);

const flush = () => new Promise((r) => setTimeout(r, 0));
const mount = () => /** @type {HTMLElement} */ (document.getElementById('machine-card'));
const el = (id) => /** @type {HTMLButtonElement} */ (document.getElementById(id));
const errIn = (part) => /** @type {HTMLElement} */ (document.querySelector(`#${part} [data-machine-error]`));
const PARTS = [
  'machine-clock-mount',
  'machine-ssh-mount',
  'machine-bridge-mount',
  'machine-services-mount',
  'machine-diag-mount',
];

beforeEach(() => {
  puts.length = 0;
  putFails = null;
  state = {
    managed: true,
    host_name: 'attic',
    time_zone: 'Europe/Berlin',
    clock: { can: true, automatic: true, in_step: true },
    ssh: { installed: true, on: true },
    bridge: { on: false, port: '', can: true },
  };
  document.body.innerHTML =
    '<div id="machine-card" hidden></div>' +
    PARTS.map((id) => `<div id="${id}" class="nsv-col-box" hidden></div>`).join('') +
    '<button data-machine-only data-not-here hidden></button>';
});

describe('This machine', () => {
  it('shows password sign-in only on a machine from the install image, and switches it', async () => {
    await renderMachineCard();
    expect(el('machine-ssh-passwords-toggle')).toBeNull(); // set up by hand: its own SSH settings
    state = { ...state, ssh_passwords: false };
    await renderMachineCard();
    expect(document.querySelector('#machine-ssh-passwords-status')?.textContent).toBe(
      'Off: only a key signs in over SSH. Kiboto turned password sign-in off at its first sign-in.'
    );
    el('machine-ssh-passwords-toggle').click();
    await flush();
    expect(puts.at(-1)).toEqual(['/api/system/machine', { ssh_passwords: true }]);
    expect(el('machine-ssh-passwords-toggle').getAttribute('aria-pressed')).toBe('true');
    expect(sshPasswordsStatus(true)).toBe("On: a password signs in over SSH, root's too.");
  });

  it('says how the clock stands', () => {
    expect(clockStatus(null)).toBe('This machine has nothing that sets its clock.');
    expect(clockStatus({ can: false })).toBe('This machine has nothing that sets its clock.');
    expect(clockStatus({ can: true, automatic: false })).toBe('Off: the clock is not checked and can drift.');
    expect(clockStatus({ can: true, automatic: true, in_step: false })).toBe('On: waiting for the first answer.');
    expect(clockStatus({ can: true, automatic: true, in_step: true })).toBe('On: the clock is in step.');
  });

  it('says how full the system disk is and what lives elsewhere', async () => {
    expect(systemDiskStatus(null)).toBe('');
    expect(systemDiskStatus({ total_bytes: 0 })).toBe('');
    expect(systemDiskStatus({ total_bytes: 32 * 1024 ** 3, free_bytes: 20 * 1024 ** 3 })).toContain(
      'shared folders and apps live on the pools'
    );
    state = { ...state, system_disk: { total_bytes: 32 * 1024 ** 3, free_bytes: 20 * 1024 ** 3 } };
    await renderMachineCard();
    expect(document.querySelector('#machine-system-disk')?.textContent).toContain('20');
  });

  it('says how SSH stands', () => {
    expect(sshStatus(null)).toBe('SSH is not installed on this machine.');
    expect(sshStatus({ installed: false })).toBe('SSH is not installed on this machine.');
    expect(sshStatus({ installed: true, on: true })).toContain('can sign in to its command line');
    expect(sshStatus({ installed: true, on: false })).toBe(
      'Off: the command line can be used only at the machine itself.'
    );
  });

  it('stays hidden where Kiboto is a guest, and when it cannot be read', async () => {
    state = { managed: false };
    expect(await renderMachineCard()).toEqual({ managed: false });
    expect(mount().hidden).toBe(true);
    expect(mount().innerHTML).toBe('');
    state = new Error('403');
    expect(await renderMachineCard()).toBe(null);
    expect(mount().hidden).toBe(true);
    document.body.innerHTML = '';
    expect(await renderMachineCard()).toBe(null);
  });

  it('draws each part on its own page: the zone and the clock, SSH, the system disk on About', async () => {
    await renderMachineCard();
    expect(mount().hidden).toBe(true); // no system disk read: nothing for About
    for (const id of PARTS) expect(el(id).hidden, id).toBe(false);
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-machine-only]')).hidden).toBe(false);
    expect(el('machine-clock-mount').querySelector('#machine-called')?.textContent).toBe('Time zone: Europe/Berlin.');
    expect(el('machine-ssh-mount').querySelector('#machine-ssh-toggle')).not.toBeNull();
    expect(el('machine-bridge-mount').querySelector('#machine-bridge-toggle')).not.toBeNull();
    expect(el('machine-clock-toggle').getAttribute('aria-pressed')).toBe('true');
    expect(el('machine-clock-toggle').textContent).toBe('On');
    expect(el('machine-ssh-toggle').classList.contains('active')).toBe(true);
    expect(el('machine-ssh-toggle').disabled).toBe(false);
    state = { ...state, system_disk: { total_bytes: 32 * 1024 ** 3, free_bytes: 20 * 1024 ** 3 } };
    await renderMachineCard();
    expect(mount().hidden).toBe(false);
    expect(document.querySelector('#machine-system-disk')?.textContent).toContain('free of');
    state = { managed: false };
    await renderMachineCard();
    for (const id of PARTS) expect(el(id).hidden, id).toBe(true);
    expect(/** @type {HTMLElement} */ (document.querySelector('[data-machine-only]')).hidden).toBe(true);
  });

  it('leaves the zone out when the machine has none, and greys what the machine lacks', async () => {
    state = { managed: true, host_name: 'attic', time_zone: '', clock: { can: false }, ssh: { installed: false } };
    await renderMachineCard();
    expect(document.querySelector('#machine-called')).toBeNull();
    expect(el('machine-clock-toggle').disabled).toBe(true);
    expect(el('machine-ssh-toggle').disabled).toBe(true);
    expect(el('machine-ssh-toggle').textContent).toBe('Off');
    state = { managed: true, host_name: 'attic', time_zone: '' };
    await renderMachineCard();
    expect(el('machine-ssh-toggle').disabled).toBe(true);
  });

  it('turns SSH off and the clock off, and draws what the machine then says', async () => {
    await renderMachineCard();
    el('machine-ssh-toggle').click();
    await flush();
    expect(puts).toEqual([['/api/system/machine', { ssh: false }]]);
    expect(el('machine-ssh-toggle').getAttribute('aria-pressed')).toBe('false');
    el('machine-clock-toggle').click();
    await flush();
    expect(puts[1]).toEqual(['/api/system/machine', { clock_automatic: false }]);
    expect(document.querySelector('#machine-clock-status')?.textContent).toBe(
      'Off: the clock is not checked and can drift.'
    );
  });

  it('says why a change was not taken, and stays quiet when the person says no', async () => {
    await renderMachineCard();
    putFails = new Error('The machine did not take the change.');
    el('machine-ssh-toggle').click();
    await flush();
    const err = errIn('machine-ssh-mount');
    expect(err.hidden).toBe(false);
    expect(err.textContent).toBe('The machine did not take the change.');
    await renderMachineCard();
    putFails = { error: 'cancelled' };
    el('machine-ssh-toggle').click();
    await flush();
    expect(errIn('machine-ssh-mount').hidden).toBe(true);
    putFails = { error: 'other' };
    el('machine-clock-toggle').click();
    await flush();
    expect(errIn('machine-clock-mount').textContent).toBe('The machine did not take the change.');
  });

  it('a page that only such a machine has is left for the Overview where Kiboto is a guest', async () => {
    const hub = vi.fn();
    document.body.innerHTML = `<button class="mgmt-sidebar-item" data-mgmt-target="management-hub-view"></button>
      <button class="mgmt-sidebar-item active" data-machine-only data-not-here hidden></button>`;
    document.querySelector('[data-mgmt-target]')?.addEventListener('click', hub);
    state = new Error('no answer'); // not known: the page stays
    await renderMachineCard();
    expect(hub).not.toHaveBeenCalled();
    state = { managed: false };
    await renderMachineCard();
    expect(hub).toHaveBeenCalledTimes(1);
  });

  it('says how the bridge for virtual machines stands', () => {
    expect(bridgeStatus(null)).toContain('set up outside Kiboto');
    expect(bridgeStatus({ can: false })).toContain('set up outside Kiboto');
    expect(bridgeStatus({ can: true, on: true, port: 'enp1s0' })).toContain('through enp1s0');
    expect(bridgeStatus({ can: true, on: true })).toContain('through -');
    expect(bridgeStatus({ can: true, on: false })).toContain('through this machine only');
  });

  it('turns the bridge on as a trial of the new network settings', async () => {
    await renderMachineCard();
    expect(el('machine-bridge-toggle').getAttribute('aria-pressed')).toBe('false');
    el('machine-bridge-toggle').click();
    await flush();
    await flush();
    expect(puts.at(-1)).toEqual(['/api/network/host/bridge', { on: true }]);
    expect(trial.showNetTrial).toHaveBeenCalledWith(
      { status: 'trial', canary_id: 'k', timeout_sec: 60, url: '' },
      expect.any(Function)
    );
    putFails = new Error("This machine's network is not run by systemd-networkd.");
    el('machine-bridge-toggle').click();
    await flush();
    expect(errIn('machine-bridge-mount').textContent).toContain('systemd-networkd');
    putFails = {};
    el('machine-bridge-toggle').click();
    await flush();
    expect(errIn('machine-bridge-mount').textContent).toBe('The machine did not take the change.');
  });

  it('puts the tools on Diagnostics as one list', async () => {
    await renderMachineCard();
    const details = /** @type {HTMLElement} */ (document.querySelector('#machine-diag-mount #machine-diag-details'));
    expect(details.tagName).toBe('DIV'); // the page is the diagnostics: the groups are open
    expect(details.querySelectorAll('[data-diag-tool]').length).toBe(24); // 23 tools + the space analyzer
    expect(details.querySelectorAll('details [data-diag-tool]').length).toBe(12); // For experts, folded
    expect(document.querySelector('#machine-services-btn')?.closest('#machine-diag-details')).toBeNull();
  });
});
