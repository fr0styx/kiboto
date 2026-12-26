/** VM rebuild (3 Dec): what a machine's card says, in words, from the server's new fields and the older ones. */
import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  agentOf,
  autostartOf,
  bootWords,
  defaultNetwork,
  lastError,
  liveStats,
  networkChoiceWords,
  networkUnusableWords,
  networkWords,
  refusalText,
  shownIp,
  stateBadge,
  summaryWords,
  tpmWarning,
  uptimeWords,
} from '../components/vm/words.js';
import { mountPower, powerItems } from '../components/vm/console-extras.js';
import { cardHtml, mainActions, cardStructKey, connectItems, moreItems, sshCommand } from '../components/vm/card.js';
import { clearHistoryForTesting, historyOf, recordHistory, HISTORY_POINTS } from '../components/vm/live.js';
import { sparkPoints, agentInstallLines } from '../components/vm/details.js';
import { scheduleFailure, snapKind } from '../components/vm/snapshot-words.js';
import { isOrphan, restoredName, backupList } from '../components/vm/backups.js';
import { copyName } from '../components/vm/clone-export.js';
import { currentNetwork, editExtraHtml, editExtraPayload, networkChoices } from '../components/vm/edit-extra.js';
import { vmState } from '../components/vm/state.js';
import { loadTexts } from '../i18n.js';

await loadTexts('vms');

describe('A shutdown request is not proof the guest is shutting down', () => {
  const waiting = { id: 'vm-lab', state: 'shutting_down', name: 'lab', os_family: 'linux' };
  it('keeps the console available while waiting and does not offer a forced stop early', () => {
    const actions = String(mainActions(waiting, true, true));
    expect(actions).toContain('data-act="screen"');
    expect(actions).toContain('Waiting for the machine to turn off');
    expect(actions).not.toContain('force_off');
    expect(powerItems(waiting, true)).toEqual([]);
    expect(String(mainActions({ ...waiting, video_adapter: 'none' }, true, true))).toContain('data-act="serial"');
  });
  it('rechecks after the grace period with the manager closed, without granting power locally', async () => {
    vi.useFakeTimers();
    const win = Object.assign(document.createElement('div'), { _vmId: waiting.id });
    win.innerHTML = '<button id="btn-vnc-fullscreen"></button>';
    document.body.append(win);
    const saved = { list: vmState.list, refreshLight: vmState.refreshLight };
    const read = vi.fn(async () => {});
    try {
      vmState.list = [{ ...waiting, shutdown_waited_seconds: 110 }];
      vmState.refreshLight = read;
      mountPower(win, waiting.id);
      await vi.advanceTimersByTimeAsync(10000);
      expect(read).not.toHaveBeenCalled();
      await vi.advanceTimersByTimeAsync(1000);
      expect(read).toHaveBeenCalledTimes(1);
      expect(win.querySelector('.vmx-con-power')).toBeNull();
      vmState.list = [{ ...waiting, turn_off_offered: true }];
      mountPower(win, waiting.id);
      expect(win.textContent).toContain('Turn off now');
      vmState.list = [waiting];
      mountPower(win, waiting.id);
      win.remove();
      await vi.advanceTimersByTimeAsync(122000);
      expect(read).toHaveBeenCalledTimes(1);
    } finally {
      Object.assign(vmState, saved);
      win.remove();
      vi.useRealTimers();
    }
  });

  it('keeps console access and power permissions independent after the grace period', () => {
    const late = { ...waiting, turn_off_offered: true };
    const manageOnly = String(mainActions(late, true, false));
    expect(manageOnly).not.toContain('data-act="screen"');
    expect(manageOnly).toContain('force_off');
    expect(powerItems(late, true).map((x) => x.cmd)).toEqual(['force_off']);
    expect(powerItems(late, false)).toEqual([]);
    const viewOnly = String(mainActions(late, false, true));
    expect(viewOnly).toContain('data-act="screen"');
    expect(viewOnly).not.toContain('force_off');
    expect(mainActions(late, false, false)).toBe('');
    expect(String(mainActions(late, true, true))).toContain('missing boot disk');
  });
});

const CRASHED = {
  id: 'c',
  name: 'build-box',
  state: 'stopped',
  last_error: {
    text_key: 'srv.missing',
    params: {},
    text: 'It ran out of memory.',
    log_tail: ['qemu: cannot allocate', 'qemu: terminating'], // the server sends lines (vm_view.error_view)
  },
  ip_address: '10.0.0.7',
};

describe('one state badge, in words (VM rebuild)', () => {
  it('names each state with a tone and never a process number', () => {
    expect(stateBadge({ state: 'running', qemu_pid: 99 })).toEqual({ text: 'Running', tone: 'ok' });
    expect(stateBadge({ state: 'paused' }).tone).toBe('warn');
    expect(stateBadge({ state: 'shutting_down' }).text).toBe('Shutdown requested');
    expect(stateBadge({ state: 'stopped' })).toEqual({ text: 'Off', tone: 'plain' }); // the board's word (vmui-a)
    expect(stateBadge(CRASHED)).toEqual({ text: 'Stopped by itself', tone: 'crit' });
    expect(stateBadge({ ...CRASHED, state: 'running' }).text).toBe('Running'); // an old error on a running machine is not a crash
  });

  it('reads why it stopped from the key, the text, or the older plain string', () => {
    expect(lastError(CRASHED)).toEqual({
      text: 'It ran out of memory.',
      log_tail: 'qemu: cannot allocate\nqemu: terminating',
    });
    // an older answer kept the tail as one string
    expect(lastError({ last_error: { text: 'x', log_tail: 'a\nb' } }).log_tail).toBe('a\nb');
    expect(lastError({ last_error: { text: 'x', log_tail: [] } }).log_tail).toBe('');
    expect(lastError({ last_error: 'plain words' })).toEqual({ text: 'plain words', log_tail: '' });
    expect(lastError({ last_error: { text_key: 'vmx.why' } }).text).toBe('Why it stopped');
    expect(lastError({})).toBeNull();
  });

  it('says where it starts from in words', () => {
    expect(bootWords({ boot: { order: 'iso' } })).toBe('Boots from: Installer disc');
    expect(bootWords({ boot_order: 'disk', iso_path: '/x.iso' })).toBe('Boots from: Its disk');
    expect(bootWords({ iso_path: '/x.iso' })).toBe('Boots from: Installer disc');
  });
});

describe('the network in plain words (VM rebuild)', () => {
  it('says home or private, and warns when it fell back', () => {
    expect(networkWords({ network: { mode: 'bridge', bridge: 'br0' } })).toEqual({
      text: 'On your home network',
      warn: '',
    });
    expect(networkWords({ network: { mode: 'nat' } }).text).toBe('Private network — reaches the internet only');
    const fell = networkWords({ network: { mode: 'bridge', bridge: 'br0', fell_back: true } });
    expect(fell.text).toBe('Private network — reaches the internet only');
    expect(fell.warn).toContain('its bridge was not there');
    // an older server: network_fell_back and network_mode
    expect(networkWords({ bridge: 'br0', network_fell_back: true }).warn).not.toBe('');
    expect(networkWords({ network_mode: 'user' }).text).toContain('Private network');
  });

  it('defaults a new machine to the home bridge when there is one', () => {
    expect(defaultNetwork([{ id: 'nat' }, { id: 'br0', kind: 'home' }])).toBe('nat'); // private unless it needs home
    expect(defaultNetwork([{ id: 'nat' }, { id: 'br0', kind: 'home' }], true)).toBe('br0');
    expect(defaultNetwork([{ id: 'nat' }], true)).toBe('nat');
    expect(defaultNetwork([{ id: 'nat' }])).toBe('nat');
    expect(defaultNetwork([])).toBe('nat');
    expect(networkChoiceWords({ id: 'br0', kind: 'home' })).toBe('On your home network (br0)');
    expect(networkChoiceWords({ id: 'br1' })).toBe('Network bridge br1');
    // a bridge Kiboto can't join here says why, up front
    expect(networkUnusableWords({ id: 'br0', kind: 'home' })).toBe('');
    expect(networkUnusableWords({ id: 'br0', usable: false, why: 'no_tun' })).toContain('/dev/net/tun');
    expect(networkUnusableWords({ id: 'br0', usable: false, why: 'not_here' })).toContain("br0 is the host's bridge");
    expect(networkUnusableWords(null)).toBe('');
  });
});

describe('address, load and uptime only while it runs (VM rebuild)', () => {
  it('shows the address only while running, from ip or ip_address', () => {
    expect(shownIp({ state: 'running', ip: '10.0.0.2' })).toBe('10.0.0.2');
    expect(shownIp({ state: 'running', ip_address: '10.0.0.3' })).toBe('10.0.0.3');
    expect(shownIp(CRASHED)).toBe(''); // a stale address on a stopped machine is not shown
  });

  it('reads stats or the older fields, and nothing invented', () => {
    expect(liveStats({ state: 'running', stats: { cpu_pct: 12.4, ram_pct: 140, uptime_s: 65 } })).toEqual({
      cpu: 12,
      ram: 100,
      uptime: 65,
    });
    expect(liveStats({ state: 'running', cpu_usage_pct: 5, ram_usage_pct: 50 })).toEqual({
      cpu: 5,
      ram: 50,
      uptime: null,
    });
    expect(liveStats({ state: 'running' })).toBeNull();
    expect(liveStats({ state: 'stopped', stats: { cpu_pct: 1, ram_pct: 1 } })).toBeNull();
    expect(uptimeWords(59)).toBe('0 min');
    expect(uptimeWords(3 * 3600 + 120)).toBe('3 h 2 min');
    expect(uptimeWords(86400 + 3600)).toBe('1 day 1 h');
    expect(uptimeWords(3 * 86400)).toBe('3 days 0 h');
  });

  it('reads the guest tools, the start order and the security chip', () => {
    expect(agentOf({ agent: { connected: true, version: '8.1' } })).toEqual({ connected: true, version: '8.1' });
    expect(agentOf({})).toBeNull();
    expect(autostartOf({ autostart: { on: true, order: 2, delay_s: 30 } })).toEqual({ on: true, order: 2, delay: 30 });
    expect(autostartOf({ autostart: true })).toEqual({ on: true, order: 0, delay: 0 });
    expect(tpmWarning({ boot: { tpm: 'missing' } })).toContain('swtpm');
    expect(tpmWarning({ boot: { tpm: 'ok' } })).toBe('');
  });

  it('sums the machines up for the header', () => {
    expect(summaryWords([{ state: 'running' }, { state: 'stopped' }, CRASHED, { state: 'paused' }])).toBe(
      '1 running · 1 stopped · 1 needs a look'
    );
    expect(summaryWords([])).toBe('');
  });

  it('words a start refusal from its key, else the message', () => {
    expect(refusalText({ body: { detail: { text_key: 'vmx.why' } }, message: 'x' })).toBe('Why it stopped');
    expect(refusalText({ body: { text_key: 'srv.unknown_zz', params: {} }, message: 'USB busy' })).toBe('USB busy');
    expect(refusalText({ message: 'plain' })).toBe('plain');
  });
});

describe('the card and its menus (VM rebuild)', () => {
  const running = { id: 'r', name: 'web', state: 'running', os_family: 'linux', ip: '10.0.0.5', vcpus: 2, ram_gb: 4 };

  it('connects only to a running machine, with real ways for its system', () => {
    expect(connectItems({ ...running, state: 'stopped' })).toEqual([]);
    expect(connectItems(running).map((i) => i.cmd)).toEqual([
      'screen',
      'screen-window',
      'serial',
      'web',
      'ssh',
      'copy-ip',
      'all',
    ]);
    const win = connectItems({ ...running, os_family: 'windows' }).map((i) => i.cmd);
    expect(win).toContain('rdp');
    expect(win).not.toContain('serial'); // Windows has no serial console
    expect(win).not.toContain('ssh');
    expect(connectItems({ ...running, video_adapter: 'none' }).map((i) => i.cmd)).not.toContain('screen');
    expect(connectItems({ ...running, ip: '' }).map((i) => i.cmd)).toEqual([
      'screen',
      'screen-window',
      'serial',
      'all',
    ]);
    expect(connectItems(running).find((i) => i.cmd === 'ssh').hint).toBe(sshCommand(running)); // shown = copied
  });

  it('offers no address on the private network: nothing at home reaches it (trial: 10.0.2.15)', () => {
    const nat = { ...running, ip: '10.0.2.15', network: { mode: 'nat' } };
    expect(connectItems(nat).map((i) => i.cmd)).toEqual(['screen', 'screen-window', 'serial', 'all']);
    const fellBack = { ...nat, network: { mode: 'bridge', bridge: 'br0', fell_back: true }, os_family: 'windows' };
    expect(connectItems(fellBack).map((i) => i.cmd)).toEqual(['screen', 'screen-window', 'all']);
  });

  it('keeps "⋯" short: power, copies and Delete; the rest is on the machine page (VM redesign)', () => {
    const on = moreItems(running, true).map((i) => i.cmd);
    expect(on).toEqual(['all', 'restart', 'stop', 'pause', 'copy-out', 'force_restart', 'force_off', 'delete-why']);
    expect(moreItems(running, true).find((i) => i.cmd === 'delete-why')).toMatchObject({ disabled: true });
    const off = moreItems(CRASHED, true).map((i) => i.cmd);
    // a machine that stopped by itself: its tile's button is "See why and fix", so Start is here (vmui-a)
    expect(off).toEqual(['start', 'clone', 'make-template', 'export', 'copy-out', 'delete']);
    expect(moreItems({ ...CRASHED, last_error: null }, true).map((i) => i.cmd)).toEqual([
      'clone',
      'make-template',
      'export',
      'copy-out',
      'delete',
    ]);
    expect(moreItems(CRASHED, true).find((i) => i.cmd === 'copy-out')).toMatchObject({ disabled: true });
  });

  it('shows Delete held, with the reason, while the machine is moved, restored, backed up or copied (8)', () => {
    const held = { ...CRASHED, held: 'A backup of this machine is running; delete it when that is done.' };
    const del = moreItems(held, true).find((i) => i.cmd === 'delete');
    expect(del).toMatchObject({ disabled: true, hint: held.held });
    expect(cardStructKey(held, 0)).not.toEqual(cardStructKey(CRASHED, 0));
  });

  it('draws one badge, the address once, the screen picture for a running machine, and no inline styles', () => {
    const markup = String(cardHtml({ ...running, stats: { cpu_pct: 10, ram_pct: 20, uptime_s: 60 } }));
    expect(markup.match(/vmx-state/g)).toHaveLength(1);
    expect(markup).toContain('data-vm-thumb="r"');
    expect(markup).not.toMatch(/\sstyle="/);
    expect(markup).not.toContain('QEMU');
    const crashed = String(cardHtml(CRASHED));
    expect(crashed).toContain('See why and fix');
    expect(crashed).toContain('data-act="why"');
    expect(crashed).toContain('It ran out of memory.');
    expect(crashed).not.toContain('10.0.0.7');
    expect(crashed).not.toContain('data-vm-thumb');
    expect(crashed).not.toContain('vmx-connect-');
  });

  it('rebuilds a card only when its words change, not for new load figures', () => {
    const a = cardStructKey({ ...running, stats: { cpu_pct: 1, ram_pct: 2 } }, 0);
    const b = cardStructKey({ ...running, stats: { cpu_pct: 50, ram_pct: 60 } }, 0);
    expect(a).toBe(b);
    expect(cardStructKey({ ...running, state: 'paused' }, 0)).not.toBe(a);
    expect(cardStructKey({ ...running, network: { mode: 'bridge', fell_back: true } }, 0)).not.toBe(a);
  });
});

describe('live graphs (VM rebuild)', () => {
  beforeEach(() => clearHistoryForTesting());

  it('keeps ten minutes of samples per running machine', () => {
    for (let i = 0; i < HISTORY_POINTS + 5; i += 1)
      recordHistory([
        { id: 'a', state: 'running', stats: { cpu_pct: i, ram_pct: 50 } },
        { id: 'b', state: 'stopped' },
      ]);
    expect(historyOf('a').cpu).toHaveLength(HISTORY_POINTS);
    expect(historyOf('a').cpu.at(-1)).toBe(HISTORY_POINTS + 4);
    expect(historyOf('b').cpu).toEqual([]);
    expect(sparkPoints([0, 100])).toBe('0,32 120,0');
    expect(sparkPoints([5])).toBe('');
  });

  it('tells how to install the guest tools for the system inside', () => {
    expect(agentInstallLines({ os_family: 'windows' })[0]).toContain('virtio-win-guest-tools.exe');
    expect(agentInstallLines({ os_family: 'linux' }).join(' ')).toContain('qemu-guest-agent');
  });
});

describe('snapshots, backups, copies and settings (VM rebuild)', () => {
  beforeEach(() => {
    vmState.list = [
      { id: 'v1', name: 'web' },
      { id: 'v2', name: 'web-copy' },
    ];
    vmState.networks = [];
    vmState.bridges = ['br0', 'docker0', 'br-1a2b'];
  });

  it('says a live snapshot keeps the memory, and shows a failed schedule', () => {
    expect(snapKind({ is_live: true })).toBe('Memory and all disks');
    expect(snapKind({})).toBe('All disks');
    expect(scheduleFailure({ last_status: 'ok' })).toBe('');
    expect(scheduleFailure({ last_status: 'never' })).toBe('');
    expect(scheduleFailure({ last_status: 'error:disk locked', last_run: 0 })).toBe(
      'The last scheduled snapshot failed: disk locked'
    );
    expect(scheduleFailure({ last_status: 'error:disk locked', last_run: 1790000000 })).toMatch(
      /failed \(.+\): disk locked/
    );
  });

  it('finds backups of deleted machines and free names for copies', () => {
    expect(isOrphan({ vm_id: 'gone' })).toBe(true);
    expect(isOrphan({ vm_id: 'v1' })).toBe(false);
    expect(isOrphan({ vm_id: 'v1', vm_exists: false })).toBe(true);
    expect(restoredName('web')).toBe('web-restored');
    expect(copyName('web')).toBe('web-copy-2');
    expect(backupList({ backups: [1] })).toEqual([1]);
    expect(backupList([2])).toEqual([2]);
  });

  it('offers the private network and real bridges, never Docker’s', () => {
    expect(networkChoices().map((n) => n.id)).toEqual(['nat', 'br0']);
    expect(currentNetwork({ network: { mode: 'nat' } })).toBe('nat');
    expect(currentNetwork({ bridge: 'br0', network: { mode: 'nat', fell_back: true } })).toBe('br0'); // still set to home
    vmState.networks = [{ id: 'nat' }, { id: 'br0', kind: 'home' }];
    expect(networkChoices({ bridge: 'br7', network: { mode: 'bridge' } }).map((n) => n.id)).toEqual([
      'nat',
      'br0',
      'br7',
    ]);
  });

  it('reads network, disk bus, Secure Boot and start order into the PUT', () => {
    document.body.innerHTML = `<div id="m">
      <select id="vm-edit-network"><option value="nat" selected>p</option></select>
      <select id="vm-edit-disk-bus"><option value="sata" selected>s</option></select>
      <input type="checkbox" id="vm-edit-secure-boot" checked />
      <input type="checkbox" id="vm-edit-autostart-x" checked />
      <input id="vm-edit-auto-order" value="1" /><input id="vm-edit-auto-delay" value="0" /></div>`;
    /** @type {HTMLInputElement} */ (document.getElementById('vm-edit-auto-order')).value = '250';
    /** @type {HTMLInputElement} */ (document.getElementById('vm-edit-auto-delay')).value = '45';
    expect(editExtraPayload(document.getElementById('m'))).toEqual({
      bridge: 'nat',
      disk_bus: 'sata',
      secure_boot: true,
      autostart: true,
      autostart_order: 250,
      autostart_delay_s: 45,
    });
  });

  it('takes the start order the server takes (0 to 999) and clamps beyond it', () => {
    document.body.innerHTML = `<div id="m"><input type="checkbox" id="vm-edit-autostart-x" checked />
      <input id="vm-edit-auto-order" value="5" /></div>`;
    const m = document.getElementById('m');
    const order = /** @type {HTMLInputElement} */ (document.getElementById('vm-edit-auto-order'));
    order.value = '0';
    expect(editExtraPayload(m).autostart_order).toBe(0);
    order.value = '4000';
    expect(editExtraPayload(m).autostart_order).toBe(999);
  });

  it('keeps the stored start order and wait when their fields are left alone', () => {
    const vm = { name: 'den', autostart: { on: true, order: 0, delay_s: 30 } };
    document.body.innerHTML = `<div id="m">${String(editExtraHtml(vm))}</div>`;
    const m = document.getElementById('m');
    const order = /** @type {HTMLInputElement} */ (document.getElementById('vm-edit-auto-order'));
    expect(order.min).toBe('0');
    expect(order.max).toBe('999');
    expect(order.value).toBe('0');
    const out = editExtraPayload(m);
    expect(out.autostart).toBe(true);
    expect('autostart_order' in out).toBe(false);
    expect('autostart_delay_s' in out).toBe(false);
    order.value = '';
    expect('autostart_order' in editExtraPayload(m)).toBe(false);
  });
});
