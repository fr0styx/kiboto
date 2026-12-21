/** "Screen with sound" (ADR 0031): the window, with spice-html5 mocked (it loads from its own files). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { offerRemoteDesktop } from '../components/vm/rdp-offer.js';
import {
  LIBRARY,
  closeSpiceView,
  endConnection,
  fitToWindow,
  guestSize,
  loadSpice,
  openSpiceView,
  playsSound,
  problemWords,
  startConnection,
} from '../components/vm/spice-view.js';

const VM = { id: 'vm1', name: 'Den' };
const ON = { spice: true, spice_module: true };
const win = () => document.getElementById('vm-spice-window');
const panel = () => win().querySelector('[data-spice-panel]');
const act = (what) => /** @type {HTMLButtonElement} */ (win().querySelector(`[data-spice="${what}"]`));

function fakeLibrary() {
  const made = [];
  const state = { fail: false };
  class SpiceMainConn {
    constructor(o) {
      if (state.fail) throw new Error('WebSocket unavailable.');
      this.o = o;
      this.stop = vi.fn();
      this.resize_window = vi.fn();
      made.push(this);
    }
  }
  return { S: { SpiceMainConn, sendCtrlAltDel: vi.fn() }, made, state };
}

const lib = fakeLibrary();
beforeEach(async () => {
  document.body.innerHTML = '';
  lib.made.length = 0;
  lib.state.fail = false;
  expect(await loadSpice(() => Promise.resolve(lib.S))).toBe(lib.S); // loaded once, by the first test
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:read'] };
});

afterEach(() => {
  closeSpiceView();
  vi.clearAllMocks();
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

async function connected() {
  vi.mocked(api.get).mockResolvedValue(ON);
  vi.mocked(api.post).mockResolvedValue({ ws_path: '/api/vms/vm1/spice/ws?ticket=zsp_x', password: 'pw' });
  await openSpiceView(VM);
  act('connect').click();
  await vi.waitFor(() => expect(lib.made.length).toBeGreaterThan(0));
  return lib.made.at(-1);
}

describe('the library', () => {
  it('loads once from its own files', async () => {
    const load = vi.fn();
    expect(await loadSpice(load)).toBe(lib.S);
    expect(load).not.toHaveBeenCalled();
    expect(LIBRARY).toBe('/vendor/spice-html5-0.3.0/src/main.js');
  });

  it('tries again after a failed load', async () => {
    vi.resetModules();
    const fresh = await import('../components/vm/spice-view.js');
    await expect(fresh.loadSpice(() => Promise.reject(new Error('offline')))).rejects.toThrow('offline');
    expect(await fresh.loadSpice(() => Promise.resolve(lib.S))).toBe(lib.S);
  });
});

describe('small helpers', () => {
  it('rounds the window to a size SPICE guests take', () => {
    expect(guestSize(1027, 771)).toEqual([1024, 768]);
    expect(guestSize(10, 10)).toEqual([320, 200]);
    expect(guestSize('x', undefined)).toEqual([320, 200]);
  });

  it('knows whether this browser can play the sound', () => {
    expect(playsSound({ MediaSource: function () {} })).toBe(true);
    expect(playsSound({ ManagedMediaSource: function () {} })).toBe(true);
    expect(playsSound({})).toBe(false);
  });

  it('puts what the library says into plain words', () => {
    expect(problemWords(new Error('Bad password.'))).toMatch(/too long/);
    expect(problemWords(new Error('Permission denied.'))).toMatch(/too long/);
    expect(problemWords(new Error('Connection refused.'))).toMatch(/somewhere else/);
    expect(problemWords(new Error('Unexpected close while ready'))).toMatch(/ended/);
    expect(problemWords(undefined)).toMatch(/ended/);
  });
});

describe('the window', () => {
  it('says when SPICE is off, and offers the switch only to those who look after the machine', async () => {
    vi.mocked(api.get).mockResolvedValue({ spice: false, spice_module: true });
    await openSpiceView(VM);
    expect(panel().textContent).toMatch(/off for this machine/);
    expect(act('on')).toBeNull();
    closeSpiceView();
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:manage'] };
    await openSpiceView(VM);
    vi.mocked(api.put).mockResolvedValue(ON);
    act('on').click();
    await vi.waitFor(() => expect(act('connect')).not.toBeNull());
    expect(api.put).toHaveBeenCalledWith('/api/vms/vm1/desktop', { spice: true });
  });

  it('says when QEMU has no SPICE part', async () => {
    vi.mocked(api.get).mockResolvedValue({ spice: true, spice_module: false });
    await openSpiceView(VM);
    expect(panel().textContent).toMatch(/missing QEMU's SPICE part/);
  });

  it('shows a failed switch as a toast and lets it be pressed again', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
    vi.mocked(api.get).mockResolvedValue({ spice: false, spice_module: true });
    await openSpiceView(VM);
    vi.mocked(api.put).mockRejectedValue(new Error('no'));
    act('on').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('no', 'error'));
    expect(act('on').disabled).toBe(false);
  });

  it('opens nothing when the machine cannot be read', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('gone'));
    expect(await openSpiceView(VM)).toBeNull();
    expect(showToast).toHaveBeenCalledWith('gone', 'error');
  });

  it('connects with the ticket in the address and the password beside it', async () => {
    const sc = await connected();
    expect(api.post).toHaveBeenCalledWith('/api/vms/vm1/spice/ticket', {});
    expect(sc.o.uri).toMatch(/^wss?:\/\/[^/]+\/api\/vms\/vm1\/spice\/ws\?ticket=zsp_x$/);
    expect(sc.o.password).toBe('pw');
    expect(sc.o.screen_id).toBe('vm-spice-screen');
    expect(sc.o.message_id).toBeUndefined(); // the library writes no text of the machine's into the page
    sc.o.onsuccess();
    expect(win().querySelector('#vm-spice-screen').hidden).toBe(false);
    expect(win().querySelector('#vm-spice-pill').dataset.tone).toBe('ok');
  });

  it('says the server words when no ticket is given', async () => {
    vi.mocked(api.get).mockResolvedValue(ON);
    vi.mocked(api.post).mockRejectedValue(new Error('Restart the machine once to use this.'));
    await openSpiceView(VM);
    act('connect').click();
    await vi.waitFor(() => expect(panel().textContent).toMatch(/Restart the machine once/));
    act('again').click();
    expect(act('connect')).not.toBeNull();
  });

  it('shows the problem when the connection ends, and stops it on Disconnect', async () => {
    const sc = await connected();
    sc.o.onsuccess();
    act('cad').click();
    await vi.waitFor(() => expect(lib.S.sendCtrlAltDel).toHaveBeenCalledWith(sc));
    act('end').click();
    expect(sc.stop).toHaveBeenCalled();
    expect(act('connect')).not.toBeNull();
    sc.o.onerror(new Error('Unexpected close while ready')); // an old connection says nothing now
    expect(act('connect')).not.toBeNull();
    const next = await (async () => {
      act('connect').click();
      await vi.waitFor(() => expect(lib.made.length).toBe(2));
      return lib.made[1];
    })();
    next.o.onerror(new Error('Connection refused.'));
    expect(panel().textContent).toMatch(/somewhere else/);
  });

  it('fits the machine to the window once its agent is there, and hints when it is not', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sc = await connected();
    sc.o.onsuccess();
    const screen = win().querySelector('#vm-spice-screen');
    Object.defineProperty(screen, 'clientWidth', { value: 1030, configurable: true });
    Object.defineProperty(screen, 'clientHeight', { value: 700, configurable: true });
    vi.advanceTimersByTime(10_001);
    const hint = win().querySelector('[data-spice-hint]');
    expect(hint.hidden).toBe(false);
    sc.o.onagent();
    expect(hint.hidden).toBe(true);
    expect(sc.resize_window).toHaveBeenCalledWith(0, 1024, 696, 32, 0, 0);
    vi.useRealTimers();
  });

  it('asks nothing of a machine without its agent, and nothing after the end', () => {
    const resize = vi.fn();
    fitToWindow({ agent: false, sc: { resize_window: resize } });
    fitToWindow(null);
    expect(resize).not.toHaveBeenCalled();
    endConnection();
  });

  it('says so when the library cannot start', async () => {
    vi.mocked(api.get).mockResolvedValue(ON);
    vi.mocked(api.post).mockResolvedValue({ ws_path: '/x', password: 'p' });
    await openSpiceView(VM);
    lib.state.fail = true;
    act('connect').click();
    await vi.waitFor(() => expect(panel().textContent).toMatch(/ended/));
    expect(() => startConnection(win(), lib.S, { ws_path: '/x', password: 'p' })).toThrow();
  });

  it('closes from its close button', async () => {
    vi.mocked(api.get).mockResolvedValue(ON);
    await openSpiceView(VM);
    act('close').click();
    expect(win()).toBeNull();
  });
});

describe("the console's button", () => {
  it('shows Screen with sound when the machine has it, or to someone who may turn it on', async () => {
    const rdp = document.createElement('button');
    const spice = document.createElement('button');
    vi.mocked(api.get).mockResolvedValue({ spice: true });
    await offerRemoteDesktop(rdp, 'vm1', { scopes: [] }, spice);
    expect(spice.hidden).toBe(false);
    vi.mocked(api.get).mockResolvedValue({ spice: false });
    await offerRemoteDesktop(rdp, 'vm1', { scopes: [] }, spice);
    expect(spice.hidden).toBe(true);
    await offerRemoteDesktop(rdp, 'vm1', { scopes: ['vms:manage'] }, spice);
    expect(spice.hidden).toBe(false);
    vi.mocked(api.get).mockRejectedValue(new Error('x'));
    await offerRemoteDesktop(rdp, 'vm1', { scopes: ['vms:manage'] }, spice);
    expect(spice.hidden).toBe(true);
  });
});
