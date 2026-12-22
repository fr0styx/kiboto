/** "Screen with sound" (ADR 0031): the window, with spice-html5 mocked (it loads from its own files). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../components/dock.js', () => ({ bringToFront: vi.fn(), makeDraggable: vi.fn() }));
vi.mock('../utils.js', async (orig) => ({ .../** @type {any} */ (await orig()), copyText: vi.fn() }));

import { api } from '../api.js';
import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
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
      this.send_agent_message = vi.fn();
      this.inputs = { state: 'ready', send_msg: vi.fn() };
      made.push(this);
    }
    process_channel_message() {
      return 'library';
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
    // the part of the window it is shown in, not the screen (the library sets the screen's height)
    const screen = win().querySelector('#vm-spice-screen');
    Object.defineProperty(screen, 'clientHeight', { value: 800, configurable: true });
    const area = win().querySelector('.vm-spice-body');
    Object.defineProperty(area, 'clientWidth', { value: 1030, configurable: true });
    Object.defineProperty(area, 'clientHeight', { value: 700, configurable: true });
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

describe('copy and paste of text (B5)', () => {
  /** An agent message on the main channel: its header and body. */
  function agentMsg(type, body) {
    const a = new ArrayBuffer(20 + body.length);
    const dv = new DataView(a);
    dv.setUint32(0, 1, true);
    dv.setUint32(4, type, true);
    dv.setUint32(16, body.length, true);
    new Uint8Array(a, 20).set(body);
    return { type: 109, data: a };
  }
  const u32 = (...ns) => {
    const out = new Uint8Array(4 * ns.length);
    ns.forEach((n, i) => new DataView(out.buffer).setUint32(4 * i, n, true));
    return out;
  };
  const withText = (text) => {
    const t = new TextEncoder().encode(text);
    const out = new Uint8Array(4 + t.length);
    out.set(u32(1));
    out.set(t, 4);
    return out;
  };
  const sentTypes = (sc) => sc.send_agent_message.mock.calls.map(([type]) => type);
  const clip = (what) => /** @type {any} */ (win().querySelector(`[data-clip="${what}"]`));
  const clipShown = () => !(/** @type {HTMLElement} */ (win().querySelector('[data-clip-wrap]')).hidden);
  const fromMachine = () => /** @type {HTMLTextAreaElement} */ (win().querySelector('#vm-spice-clip-in'));
  const toMachine = () => /** @type {HTMLTextAreaElement} */ (win().querySelector('#vm-spice-clip-out'));
  const warning = () => /** @type {HTMLElement} */ (win().querySelector('[data-clip-warn]'));

  async function withAgent() {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:console'] };
    const sc = await connected();
    sc.o.onsuccess();
    sc.process_channel_message(agentMsg(6, u32(0, 1 << 5)));
    return sc;
  }

  it('is not there for those who may only look at the machine', async () => {
    const sc = await connected(); // vms:read
    expect(sc.announce_agent_capabilities).toBeUndefined();
    expect(sc.process_channel_message(agentMsg(6, u32(0, 1 << 5)))).toBe('library');
    expect(clipShown()).toBe(false);
  });

  it('says to install the guest tools until the agent takes text, then Sends what is pasted in the panel', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:console'] };
    const sc = await connected();
    sc.o.onsuccess();
    expect(clipShown()).toBe(true);
    clip('toggle').click();
    expect(clip('toggle').getAttribute('aria-expanded')).toBe('true');
    expect(warning().textContent).toMatch(/Waiting for the machine's guest tools/);
    vi.advanceTimersByTime(10000); // no agent answered
    expect(warning().textContent).toMatch(/Install the guest tools to share the clipboard/);
    expect(warning().classList.contains('is-warn')).toBe(true);
    expect(clip('send').disabled).toBe(true);
    sc.process_channel_message(agentMsg(6, u32(0, 1 << 5)));
    expect(warning().hidden).toBe(true);
    toMachine().value = 'from here';
    toMachine().dispatchEvent(new Event('input'));
    expect(clip('send').disabled).toBe(false);
    clip('send').click();
    expect(sentTypes(sc)).toContain(7);
    expect(toMachine().value).toBe('');
    expect(showToast).toHaveBeenCalledWith(expect.stringMatching(/machine's clipboard/), 'success');
    vi.useRealTimers();
  });

  it("says the clipboard goes to the console when the machine's clipboard channel is on", async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:console'] };
    vi.mocked(api.get).mockResolvedValue({ ...ON, clipboard: { channel: true, agent: true } });
    vi.mocked(api.post).mockResolvedValue({ ws_path: '/x', password: 'pw' });
    await openSpiceView(VM);
    act('connect').click();
    await vi.waitFor(() => expect(lib.made.length).toBeGreaterThan(0));
    clip('toggle').click();
    expect(warning().textContent).toMatch(/goes to its console/);
    expect(clip('send').disabled).toBe(true);
  });

  it("shows the machine's text in the panel with Copy, and forgets it when the screen ends", async () => {
    const sc = await withAgent();
    expect(clip('copy').disabled).toBe(true);
    sc.process_channel_message(agentMsg(7, u32(1)));
    expect(sentTypes(sc)).toContain(8);
    sc.process_channel_message(agentMsg(4, withText('from the machine')));
    await vi.waitFor(() => expect(fromMachine().value).toBe('from the machine'));
    expect(win().querySelector('[data-clip-dot]').hidden).toBe(false);
    expect(clip('toggle').getAttribute('aria-label')).toMatch(/the machine copied text/);
    vi.mocked(copyText).mockResolvedValue(undefined);
    clip('toggle').click();
    clip('copy').click();
    await vi.waitFor(() => expect(copyText).toHaveBeenCalledWith('from the machine'));
    await vi.waitFor(() => expect(win().querySelector('[data-clip-dot]').hidden).toBe(true));
    expect(fromMachine().value).toBe('from the machine'); // still shown
    act('end').click();
    expect(clipShown()).toBe(false);
    sc.process_channel_message(agentMsg(9, new Uint8Array(0))); // an ended connection says nothing
    expect(act('connect')).not.toBeNull();
  });

  it('says when the machine copied too much', async () => {
    const sc = await withAgent();
    sc.process_channel_message(agentMsg(7, u32(1)));
    const big = agentMsg(4, u32(1));
    new DataView(big.data).setUint32(16, 300 * 1024, true);
    sc.process_channel_message(big);
    sc.process_channel_message({ type: 109, data: new ArrayBuffer(300 * 1024 - 4) });
    expect(showToast).toHaveBeenCalledWith(expect.stringMatching(/more text than this window takes/), 'warn');
  });

  it("hands Ctrl+V on the screen to the machine's clipboard first", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const sc = await withAgent();
    const canvas = document.createElement('canvas');
    win().querySelector('#vm-spice-screen').appendChild(canvas);
    const library = vi.fn();
    canvas.addEventListener('keydown', library);
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'v', code: 'KeyV', ctrlKey: true, bubbles: true }));
    expect(library).not.toHaveBeenCalled(); // held back until the browser's paste
    const paste = new Event('paste', { bubbles: true, cancelable: true });
    Object.defineProperty(paste, 'clipboardData', { value: { getData: () => 'x'.repeat(300 * 1024) } });
    canvas.dispatchEvent(paste);
    expect(showToast).toHaveBeenCalledWith(expect.stringMatching(/too much text/), 'warn');
    canvas.dispatchEvent(new KeyboardEvent('keyup', { key: 'v', code: 'KeyV', bubbles: true }));
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key: 'a', bubbles: true }));
    expect(library).toHaveBeenCalledTimes(1);
    canvas.dispatchEvent(new Event('paste', { bubbles: true })); // no Ctrl+V waiting: nothing
    const elsewhere = document.createElement('div');
    win().querySelector('#vm-spice-screen').appendChild(elsewhere);
    elsewhere.dispatchEvent(new KeyboardEvent('keydown', { key: 'v', ctrlKey: true, bubbles: true }));
    elsewhere.dispatchEvent(new Event('paste', { bubbles: true })); // not the library's canvas: nothing held back
    expect(sentTypes(sc)).not.toContain(7);
    vi.useRealTimers();
  });
});
