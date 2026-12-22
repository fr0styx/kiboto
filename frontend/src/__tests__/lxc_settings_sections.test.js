/** lxcset-1: a light machine's settings, laid out as a machine's settings: the sections, what each
 *  one draws, what is sent back (only what changed), the password for Privileged and devices, and a
 *  light machine's tile opening them on a click, as a virtual machine's tile opens its page (lightcard-1). */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { initVmManager } from '../components/vm-manager.js';
import { vmState } from '../components/vm/state.js';
import { drawContainers, lightCardHtml } from '../components/vm/lxc-cards.js';
import {
  SECTIONS,
  advancedOn,
  changeList,
  changesOf,
  netChoices,
  nicSummary,
  risky,
  sectionHtml,
  sectionLabel,
  settingsProblem,
  settingsState,
  takeField,
  zoneChoices,
} from '../components/vm/lxc-edit-parts.js';
import { openLightSettings, whenWords } from '../components/vm/lxc-edit.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  auth: { hasToken: vi.fn().mockReturnValue(true) },
  ApiError: class ApiError extends Error {
    constructor(msg, o = {}) {
      super(msg);
      Object.assign(this, o);
      this.body = o;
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
const asked = vi.hoisted(() => ({ words: null, creds: { current_password: 'pw', mfa_code: '' } }));
vi.mock('../components/elevation-password.js', () => ({
  withElevationPassword: async (send, words) => {
    asked.words = words;
    return send(asked.creds);
  },
}));

const CHOICES = {
  networks: [
    { id: 'nat', kind: 'nat' },
    { id: 'br0', kind: 'home' },
  ],
  host_threads: 8,
  memory_mb_max: 16384,
  shares: [{ path: '/mnt/tank/media', name: 'media' }],
  devices: [
    { path: '/dev/ttyUSB0', real: '' },
    { path: '/dev/serial/by-id/usb-zigbee', real: '/dev/ttyUSB0' },
  ],
  privileged_ok: true,
  devices_ok: true,
};
const OFF = {
  name: 'db',
  distro: 'debian',
  release: 'trixie',
  state: 'stopped',
  error: '',
  cpus: 2,
  memory_mb: 1024,
  network: 'nat',
  pool: '/mnt/tank',
  shares: [],
  nesting: false,
  autostart: false,
  disk_backing: 'zfs',
  ips: [],
};
const ON = { ...OFF, name: 'web-1', state: 'running', terminal: true, ips: ['192.0.2.12'] };
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const flush = async (n = 6) => {
  for (let i = 0; i < n; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const set = (el, value) => {
  const box = /** @type {HTMLInputElement} */ (el);
  if (box.type === 'checkbox') box.checked = value;
  else box.value = value;
  box.dispatchEvent(new Event('change', { bubbles: true }));
};

beforeEach(() => {
  vi.clearAllMocks();
  api.get.mockReset();
  api.get.mockImplementation((url) =>
    Promise.resolve(
      url === '/api/containers/choices'
        ? CHOICES
        : url === '/api/containers'
          ? { here: true, on: true, containers: [ON, OFF] }
          : []
    )
  );
  api.patch.mockReset();
  api.patch.mockResolvedValue({ ...OFF });
  document.body.innerHTML = '<div id="vm-desktop-icon"></div>';
  window._vmManagerInitialized = false;
  vmState.lxcNames = [];
  asked.words = null;
});

describe('the settings’ state and what is sent', () => {
  it('fills every setting, with the one interface a machine always had', () => {
    const s = settingsState(OFF);
    expect(s.swap_mb).toBe(-1);
    expect(s.keyctl).toBe(true); // a machine made before keeps what LXC allowed
    expect(s.nics).toEqual([expect.objectContaining({ name: 'eth0', network: 'nat', ip4: 'dhcp', ip6: 'auto' })]);
    expect(changesOf(s, OFF)).toEqual({});
  });

  it('sends only what changed, and the network alone while its one interface is plain', () => {
    const s = settingsState(OFF);
    s.nics[0].network = 'br0';
    s.swap_mb = 512;
    expect(changesOf(s, OFF)).toEqual({ network: 'br0', swap_mb: 512 });
    s.nics[0].vlan = 20;
    expect(changesOf(s, OFF)).toEqual({ network: 'br0', swap_mb: 512, nics: [expect.objectContaining({ vlan: 20 })] });
    const chosen = { ...OFF, network: 'br0', nics: [{ ...s.nics[0] }] };
    const again = settingsState(chosen);
    again.nics.push({ ...again.nics[0], name: 'eth1' });
    expect(changesOf(again, chosen)).toEqual({ nics: again.nics });
  });

  it('asks the password only to turn Privileged on or give a device', () => {
    expect(risky({ fuse: true, nesting: true }, OFF)).toBe(false);
    expect(risky({ privileged: true }, OFF)).toBe(true);
    expect(risky({ privileged: false }, { ...OFF, privileged: true })).toBe(false);
    expect(risky({ devices: [{ path: '/dev/ttyUSB0' }] }, OFF)).toBe(true);
    expect(risky({ devices: [] }, { ...OFF, devices: [{ path: '/dev/ttyUSB0' }] })).toBe(false);
  });

  it('says early what the server would refuse, and where', () => {
    const s = settingsState(OFF);
    expect(settingsProblem(s)).toBeNull();
    s.disks.push({ id: '', path: '/proc/x', size_gb: 0, read_only: false, backup: true });
    expect(settingsProblem(s)?.section).toBe('disks');
    s.disks = [];
    s.nics.push({ ...s.nics[0] });
    expect(settingsProblem(s)?.words).toMatch(/same name/);
    s.nics[1].name = 'eth1';
    s.nics[1].ip4 = 'static';
    s.nics[1].ip4_address = '192.0.2.40';
    expect(settingsProblem(s)?.words).toMatch(/prefix/);
    s.nics[1].ip4_address = '192.0.2.40/24';
    s.nics[1].vlan = 5;
    expect(settingsProblem(s)?.words).toMatch(/VLAN/);
    s.nics[1].network = 'br0';
    s.nics[1].mac = 'nope';
    expect(settingsProblem(s)?.words).toMatch(/MAC/);
    s.nics[1].mac = '';
    s.mounts = ['nfs'];
    expect(settingsProblem(s)).toEqual({ section: 'advanced', words: expect.stringMatching(/Privileged/) });
    s.privileged = true;
    expect(settingsProblem(s)).toBeNull();
    s.nics[1].name = 'Eth 1';
    expect(settingsProblem(s)?.section).toBe('network');
  });

  it('adds and removes disks, interfaces and devices', () => {
    const s = settingsState(OFF);
    changeList(s, 'disks', 'add', 0, CHOICES);
    changeList(s, 'nics', 'add', 0, CHOICES);
    changeList(s, 'devices', 'add', 0, CHOICES);
    changeList(s, 'devices', 'add', 0, CHOICES);
    changeList(s, 'devices', 'add', 0, CHOICES); // none left to give
    expect(s.disks).toHaveLength(1);
    expect(s.nics[1]).toEqual(expect.objectContaining({ name: 'eth1', network: 'br0' }));
    expect(s.devices.map((d) => d.path)).toEqual(['/dev/ttyUSB0', '/dev/serial/by-id/usb-zigbee']);
    changeList(s, 'devices', 'remove', 0, CHOICES);
    expect(s.devices.map((d) => d.path)).toEqual(['/dev/serial/by-id/usb-zigbee']);
  });

  it('reads each kind of field back', () => {
    const s = settingsState(OFF);
    const el = (attrs, value) => {
      const x = document.createElement('input');
      for (const [k, v] of Object.entries(attrs)) x.dataset[k] = v;
      if (typeof value === 'boolean') {
        x.type = 'checkbox';
        x.checked = value;
      } else x.value = value;
      return x;
    };
    expect(takeField(s, el({ k: 'nesting', type: 'bool' }, true))).toBe(true);
    s.keyctl = false;
    takeField(s, el({ k: 'nesting', type: 'bool' }, true));
    expect(s.keyctl).toBe(true); // Docker inside needs keyctl
    takeField(s, el({ k: 'mount_cifs', type: 'bool' }, true));
    takeField(s, el({ k: 'mount_nfs', type: 'bool' }, true));
    expect(s.mounts).toEqual(['nfs', 'cifs']);
    takeField(s, el({ k: 'nameservers' }, '192.0.2.53, 192.0.2.54'));
    expect(s.nameservers).toEqual(['192.0.2.53', '192.0.2.54']);
    takeField(s, el({ k: 'cpu_limit', type: 'float' }, '1.5'));
    takeField(s, el({ k: 'start_order', type: 'num' }, ''));
    expect([s.cpu_limit, s.start_order]).toEqual([1.5, 0]);
    changeList(s, 'devices', 'add', 0, CHOICES);
    takeField(s, el({ l: 'devices', i: '0', f: 'mode' }, '0666'));
    takeField(s, el({ l: 'nics', i: '0', f: 'vlan' }, '20'));
    expect(takeField(s, el({ l: 'nics', i: '0', f: 'ip4' }, 'static'))).toBe(true);
    expect([s.devices[0].mode, s.nics[0].vlan, s.nics[0].ip4]).toEqual([0o666, 20, 'static']);
    expect(takeField(s, el({ l: 'nics', i: '9', f: 'vlan' }, '1'))).toBe(false);
  });
});

describe('each section’s markup', () => {
  const drawAll = (ct, choices = CHOICES) => {
    const s = settingsState(ct);
    return Object.fromEntries(
      SECTIONS.map((id) => [id, String(sectionHtml(id, s, ct, choices, { open: new Set([0]) }))])
    );
  };

  it('has thirteen sections, each with its title', () => {
    expect(SECTIONS).toHaveLength(13);
    const all = drawAll(OFF);
    for (const id of SECTIONS) expect(all[id]).toContain(sectionLabel(id));
  });

  it('draws the overview, the size and the disks', () => {
    const ct = {
      ...OFF,
      swap_mb: 512,
      disks: [{ id: 'd1', path: '/srv/data', size_gb: 10, read_only: false, backup: true }],
      tags: ['home'],
    };
    const all = drawAll(ct);
    expect(all.overview).toContain('Debian trixie');
    expect(all.overview).toContain('1 extra disk');
    expect(all.overview).toContain('lxs-chip');
    expect(all.size).toContain('id="vmlx-cpu"');
    expect(all.size).toContain('data-k="swap_mb"');
    expect(all.disks).toContain('value="/srv/data"');
    expect(all.disks).toContain('A disk only grows');
    const dirDisk = drawAll({ ...ct, disk_backing: 'dir' });
    expect(dirDisk.disks).toContain('Only a disk on a ZFS pool');
  });

  it('says why an add button is off: eight of a kind, no devices, or not Kiboto OS', () => {
    const disk = { id: '', path: '/srv/x', size_gb: 0, read_only: false, backup: true };
    const full = drawAll({ ...OFF, disks: Array.from({ length: 8 }, (_, i) => ({ ...disk, id: `d${i + 1}` })) });
    expect(full.disks).toMatch(/data-l="disks" title="Up to eight\." disabled/);
    expect(drawAll(OFF).disks).toMatch(/data-l="disks" title="" >/);
    expect(drawAll(OFF, { ...CHOICES, devices_ok: false }).advanced).toMatch(
      /data-l="devices" title="Devices can be given on Kiboto OS only\." disabled/
    );
    expect(drawAll(OFF, { ...CHOICES, devices: [] }).advanced).toMatch(
      /data-l="devices" title="No devices to give were found" disabled/
    );
  });

  it('draws the interfaces, folded or open, with their addresses', () => {
    const ct = {
      ...OFF,
      nics: [
        { name: 'eth0', network: 'nat', ip4: 'dhcp', ip6: 'auto', mac: '', vlan: 0, mtu: 0, rate_mbps: 0, up: true },
        {
          name: 'eth1',
          network: 'br0',
          ip4: 'static',
          ip4_address: '192.0.2.40/24',
          gw4: '192.0.2.1',
          ip6: 'static',
          ip6_address: '2001:db8::4/64',
          gw6: '',
          mac: '',
          vlan: 20,
          mtu: 0,
          rate_mbps: 0,
          up: true,
        },
      ],
    };
    const s = settingsState(ct);
    const html = String(sectionHtml('network', s, ct, CHOICES, { open: new Set([1]) }));
    expect(html).toContain('value="192.0.2.40/24"');
    expect(html).toContain('value="2001:db8::4/64"');
    expect(html).toContain('aria-label="Remove eth1"');
    expect(html).not.toContain('aria-label="Remove eth0"');
    expect(nicSummary(s.nics[1], netChoices(s, CHOICES))).toBe('Home network (br0) · VLAN 20 · 192.0.2.40/24');
    expect(netChoices({ nics: [{ network: 'br9' }] }, {}).map((n) => n.id)).toEqual(['nat', 'br9']);
  });

  it('warns in Advanced, says what each weakens, and keeps Privileged closed where it can’t be', () => {
    const all = drawAll(OFF, { ...CHOICES, privileged_ok: false });
    expect(all.advanced).toContain('lxs-warn');
    expect(all.advanced).toContain('weakens the wall');
    expect(all.advanced).toMatch(/id="lxs-privileged"[^>]*disabled/);
    expect(all.advanced).toContain('AppArmor');
    expect(all.advanced).toMatch(/id="lxs-mknod"[^>]*disabled/);
    expect(all.advanced).toContain('Asks your password');
    const running = drawAll({ ...ON });
    expect(running.advanced).toContain('Shut it down first');
    expect(drawAll(OFF, { ...CHOICES, devices: [] }).advanced).toContain('No devices to give were found');
    expect(advancedOn({ nesting: true, fuse: true, mounts: ['cifs'], devices: [{}], privileged: true })).toEqual([
      'Allow Docker inside',
      'FUSE',
      'SMB',
      '1 device',
      'Privileged',
    ]);
  });

  it('draws DNS, start and stop, options, notes and the sections still to come', () => {
    const all = drawAll({ ...OFF, notes: 'Hello <b>', start_order: 2, autostart: true });
    expect(all.dns).toContain('data-k="hostname"');
    expect(all.start).toContain('value="2"');
    expect(all.options).toContain('The same as this Kiboto');
    expect(all.notes).toContain('Hello &lt;b&gt;');
    expect(all.snapshots).toContain('later update');
    expect(all.backups).toContain('data-go="disks"');
    expect(all.firewall).toContain('private network');
    expect(drawAll({ ...OFF, network: 'br0' }).firewall).toContain('ufw');
    expect(zoneChoices('Mars/Base').at(-1)).toEqual(['Mars/Base', 'Mars/Base']);
    expect(whenWords(ON)).toMatch(/next time/);
    expect(whenWords(OFF)).toMatch(/when it starts/);
  });
});

describe('the settings window', () => {
  it('shows one section at a time and switches from the list or the picker', async () => {
    await openLightSettings({ ct: OFF });
    expect($('#modal-vm-lxc-settings .lxs-sec').dataset.sec).toBe('overview');
    /** @type {HTMLElement} */ ($('.lxs-nav [data-sec="network"]')).click();
    expect($('.lxs-sec').dataset.sec).toBe('network');
    expect($('.lxs-nav [data-sec="network"]').getAttribute('aria-current')).toBe('true');
    set($('#lxs-pick'), 'advanced');
    expect($('.lxs-sec').dataset.sec).toBe('advanced');
    $('[data-lxs="cancel"]').click();
    expect($('#modal-vm-lxc-settings')).toBeNull();
  });

  it('saves only what changed, and closes without asking when nothing did', async () => {
    const done = vi.fn();
    await openLightSettings({ ct: OFF, section: 'start', onDone: done });
    set($('#lxs-autostart'), true);
    set($('#lxs-start_order'), '3');
    set($('#lxs-protection'), true);
    $('[data-lxs="save"]').click();
    await flush();
    expect(api.patch).toHaveBeenCalledWith('/api/containers/db', { autostart: true, start_order: 3, protection: true });
    expect(done).toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith('The settings of db are saved.', 'success');
    api.patch.mockClear();
    await openLightSettings({ ct: OFF });
    $('[data-lxs="save"]').click();
    await flush();
    expect(api.patch).not.toHaveBeenCalled();
    expect($('#modal-vm-lxc-settings')).toBeNull();
  });

  it('adds an interface with a fixed address, and shows a problem in its section', async () => {
    await openLightSettings({ ct: OFF, section: 'network' });
    /** @type {HTMLElement} */ ($('[data-act="add"][data-l="nics"]')).click();
    set($('#lxs-nic-1-ip4'), 'static');
    expect($('#lxs-nic-1-a4')).not.toBeNull();
    $('[data-lxs="save"]').click();
    await flush();
    expect($('.lxs-problem').hidden).toBe(false);
    expect(api.patch).not.toHaveBeenCalled();
    set($('#lxs-nic-1-a4'), '192.0.2.40/24');
    set($('#lxs-nic-1-g4'), '192.0.2.1');
    $('[data-lxs="save"]').click();
    await flush();
    const body = api.patch.mock.calls[0][1];
    expect(body.nics[1]).toEqual(
      expect.objectContaining({
        name: 'eth1',
        network: 'br0',
        ip4: 'static',
        ip4_address: '192.0.2.40/24',
        gw4: '192.0.2.1',
      })
    );
  });

  it('asks the password for Privileged and sends it with the change', async () => {
    await openLightSettings({ ct: OFF, section: 'advanced' });
    set($('#lxs-privileged'), true);
    expect(/** @type {HTMLInputElement} */ ($('#lxs-mknod')).disabled).toBe(false);
    $('[data-lxs="save"]').click();
    await flush();
    expect(asked.words.title).toContain('db');
    expect(api.patch).toHaveBeenCalledWith('/api/containers/db', {
      privileged: true,
      current_password: 'pw',
      mfa_code: '',
    });
  });

  it('says the server’s refusal and stays open', async () => {
    api.patch.mockRejectedValueOnce(
      Object.assign(new Error('The disk can only grow.'), { body: { error: 'lxc_refused' } })
    );
    await openLightSettings({ ct: OFF, section: 'size' });
    set($('#lxs-cpu_weight'), '200');
    $('[data-lxs="save"]').click();
    await flush();
    expect($('.lxs-problem').textContent).toContain('only grow');
    expect($('#modal-vm-lxc-settings')).not.toBeNull();
  });

  it('opens nothing when the choices can’t be read', async () => {
    api.get.mockRejectedValueOnce(new Error('down'));
    expect(await openLightSettings({ ct: OFF })).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('could not be read'), 'error');
  });
});

describe('a light machine’s tile opens its settings as a virtual machine’s tile opens its page', () => {
  const openSettings = () => api.get.mock.calls.filter(([url]) => url === '/api/containers/choices').length;
  const click = (el, detail = 1) => el.dispatchEvent(new MouseEvent('click', { bubbles: true, detail }));

  it('names the machine with a button that opens them, running or off, and has no tile of its own to focus', () => {
    for (const ct of [ON, OFF]) {
      const html = String(lightCardHtml(ct));
      expect(html).toContain('data-opens="1"');
      expect(html).toMatch(
        /<button type="button" class="vmx-open vmx-act" data-ct-act="settings" aria-label="Open the settings of [a-z0-9-]+">/
      );
      expect(html).not.toMatch(/data-off|<article[^>]*tabindex/);
    }
    expect(String(lightCardHtml(OFF, false))).toContain('data-opens="0"'); // light machines turned off
    expect(String(lightCardHtml({ ...OFF, state: 'creating' }))).toContain('data-opens="0"');
    expect(String(lightCardHtml(OFF, false))).not.toContain('vmx-open');
  });

  it('opens them on a click or a double-click anywhere on the tile, running or off, once', async () => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [ON, OFF] });
    for (const name of ['db', 'web-1']) {
      const card = $(`#vm-ct-grid [data-ct="${name}"]`);
      const before = openSettings();
      click(card.querySelector('.vmx-screen'));
      click(card.querySelector('.vmx-screen'), 2); // the second click of a double-click
      card.querySelector('.vmx-card-body')?.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
      await vi.waitFor(() => expect($('#modal-vm-lxc-settings')).not.toBeNull());
      expect($('#modal-vm-lxc-settings').textContent).toContain(name);
      expect(openSettings()).toBe(before + 1);
      $('[data-lxs="cancel"]').click();
    }
  });

  it('opens them from the name by keyboard, and never from the menu or another button', async () => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [ON, OFF] });
    const card = $('#vm-ct-grid [data-ct="db"]');
    const before = openSettings();
    click(card.querySelector('.vmx-menu-btn'));
    click(card.querySelector('.vmx-menu-wrap'));
    await flush();
    expect(openSettings()).toBe(before);
    card.querySelector('.vmx-open').click(); // Enter on a focused button clicks it
    click(card.querySelector('.vmx-open'), 2); // a double-click on the name: its second click opens nothing more
    await vi.waitFor(() => expect($('#modal-vm-lxc-settings')).not.toBeNull());
    expect(openSettings()).toBe(before + 1);
    $('[data-lxs="cancel"]').click();
  });

  it('opens nothing on a tile being made or while light machines are off', async () => {
    initVmManager();
    drawContainers({ here: true, on: true, containers: [{ ...OFF, state: 'creating' }] });
    const before = openSettings();
    click($('#vm-ct-grid [data-ct="db"] .vmx-card-body'));
    drawContainers({ here: true, on: false, containers: [OFF] });
    click($('#vm-ct-grid [data-ct="db"] .vmx-card-body'));
    await flush();
    expect(openSettings()).toBe(before);
    expect($('#modal-vm-lxc-settings')).toBeNull();
  });
});
