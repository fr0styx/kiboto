/** Copy and paste of text in "Screen with sound" (ADR 0031 B5): the SPICE guest agent's clipboard
 *  messages on a stand-in for one spice-html5 connection, the keys, and the toolbar's words. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn() }));
vi.mock('../utils.js', async (orig) => ({ .../** @type {any} */ (await orig()), copyText: vi.fn() }));

import { showToast } from '../toast.js';
import { copyText } from '../utils.js';
import {
  CLIP_MAX,
  OUR_CAPS,
  PASTE_WAIT_MS,
  SETTLE_MS,
  agentBody,
  attachClipboard,
  canReadClipboard,
  clipToolbarHtml,
  copyToComputer,
  mayUseClipboard,
  mayWriteNow,
  pasteFromComputer,
  pasteKeys,
  pasteKind,
  sayPaste,
  sayTooBigIn,
  showClipboard,
} from '../components/vm/spice-clipboard.js';

const VD = { CLIPBOARD: 4, ANNOUNCE: 6, GRAB: 7, REQUEST: 8, RELEASE: 9, MAX: 14, FILE_STATUS: 11 };
const BY_DEMAND = 1 << 5;
const CRLF = 1 << 9;
const MAX_CAP = 1 << 10;
const enc = (s) => new TextEncoder().encode(s);

function u32(...ns) {
  const out = new Uint8Array(4 * ns.length);
  ns.forEach((n, i) => new DataView(out.buffer).setUint32(4 * i, n >>> 0, true));
  return out;
}

function cat(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0));
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}

/** A main channel AGENT_DATA message: the agent's header and (part of) its body. */
function agentMsg(type, body, size = body.length) {
  const a = new ArrayBuffer(20 + body.length);
  const dv = new DataView(a);
  dv.setUint32(0, 1, true);
  dv.setUint32(4, type, true);
  dv.setUint32(16, size, true);
  new Uint8Array(a, 20).set(body);
  return { type: 109, data: a };
}

/** The rest of a long agent message: raw bytes, no header. */
const more = (bytes) => ({ type: 109, data: bytes.slice().buffer });

/** A stand-in for spice-html5's SpiceMainConn: what it sends, as bytes. */
function fakeConn() {
  const sent = [];
  const keys = [];
  const own = vi.fn(() => 'own');
  const sc = /** @type {any} */ ({
    process_channel_message: own,
    send_agent_message: vi.fn((type, body) => {
      const a = new ArrayBuffer(body.buffer_size());
      body.to_buffer(a);
      sent.push([type, new Uint8Array(a)]);
    }),
    inputs: {
      state: 'ready',
      send_msg: vi.fn((m) => {
        const a = new ArrayBuffer(m.buffer_size());
        m.to_buffer(a);
        const dv = new DataView(a);
        keys.push([dv.getUint16(0, true), dv.getUint32(2, true), dv.getUint32(6, true)]);
      }),
    },
  });
  return { sc, sent, keys, own };
}

function ready(caps = BY_DEMAND, opts = {}) {
  const f = fakeConn();
  const changed = vi.fn();
  const clip = attachClipboard(f.sc, { changed, ...opts });
  expect(f.sc.process_channel_message(agentMsg(VD.ANNOUNCE, u32(0, caps)))).toBe('own'); // the library answers too
  f.sent.length = 0;
  changed.mockClear();
  return { ...f, clip, changed };
}

const keyEvent = (init) =>
  Object.assign(new KeyboardEvent(init.type || 'keydown', { bubbles: true, cancelable: true, ...init }), {});

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['vms:console'] };
});

afterEach(() => {
  vi.clearAllMocks();
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete (/** @type {any} */ (globalThis).kibotoUser);
  document.body.innerHTML = '';
});

describe('who may use it', () => {
  it('is for those who may use the machine, never for those who may only look', () => {
    expect(mayUseClipboard({ scopes: ['vms:read'] })).toBe(false);
    expect(mayUseClipboard(null)).toBe(false);
    expect(mayUseClipboard({ scopes: ['vms:console'] })).toBe(true);
    expect(mayUseClipboard({ scopes: ['vms:write'] })).toBe(true);
    expect(mayUseClipboard({ user: { scopes: ['system:config'] } })).toBe(true);
    expect(mayUseClipboard({ scopes: ['*'] })).toBe(true);
    expect(mayUseClipboard()).toBe(true); // the signed-in account (vms:console)
  });
});

describe('the agent', () => {
  it('announces clipboard by demand beside the library own capabilities', () => {
    const { sc, sent } = fakeConn();
    attachClipboard(sc);
    sc.announce_agent_capabilities(1);
    sc.announce_agent_capabilities(0);
    expect(sent.map(([t]) => t)).toEqual([VD.ANNOUNCE, VD.ANNOUNCE]);
    const caps = new DataView(sent[0][1].buffer).getUint32(4, true);
    expect(caps & 0b111).toBe(0b111);
    expect(caps & BY_DEMAND).toBe(BY_DEMAND);
    expect(caps).toBe(OUR_CAPS);
    expect(new DataView(sent[0][1].buffer).getUint32(0, true)).toBe(1);
    expect(new DataView(sent[1][1].buffer).getUint32(0, true)).toBe(0);
  });

  it('stays off with an agent that has no clipboard by demand', () => {
    const { sc, clip, changed, sent } = ready(0);
    expect(clip.ready).toBe(false);
    expect(changed).not.toHaveBeenCalled();
    expect(sc.process_channel_message(agentMsg(VD.GRAB, u32(1)))).toBe(true);
    expect(sent).toEqual([]); // nothing asked of the machine
    expect(clip.offer('hi')).toBe('off');
  });

  it('turns on with a capable agent and tells it the size cap', () => {
    const f = fakeConn();
    const changed = vi.fn();
    const clip = attachClipboard(f.sc, { changed });
    f.sc.process_channel_message(agentMsg(VD.ANNOUNCE, u32(1, BY_DEMAND | MAX_CAP)));
    expect(clip.ready).toBe(true);
    expect(changed).toHaveBeenCalledWith('ready');
    expect(f.sent).toEqual([[VD.MAX, u32(CLIP_MAX)]]);
    f.sc.process_channel_message(agentMsg(VD.ANNOUNCE, u32(0, BY_DEMAND))); // the same again: no news
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it('turns off when the agent goes, and passes that on to the library', () => {
    const { sc, clip, changed, own } = ready();
    expect(sc.process_channel_message({ type: 108 })).toBe('own');
    expect(clip.ready).toBe(false);
    expect(changed).toHaveBeenCalledWith('off');
    expect(own).toHaveBeenCalledTimes(2);
    sc.process_channel_message({ type: 108 }); // already off: said once
    expect(changed.mock.calls.filter(([w]) => w === 'off')).toHaveLength(1);
  });

  it("leaves the library's own messages to it", () => {
    const { sc, own } = ready();
    const status = agentMsg(VD.FILE_STATUS, u32(1, 3));
    expect(sc.process_channel_message(status)).toBe('own');
    expect(own).toHaveBeenLastCalledWith(status);
    expect(sc.process_channel_message({ type: 103, data: new ArrayBuffer(4) })).toBe('own');
    expect(sc.process_channel_message({ type: 109, data: new ArrayBuffer(8) })).toBe('own'); // no header
    expect(sc.process_channel_message({ type: 109 })).toBe('own');
    // the rest of a long one is not a message of its own
    expect(sc.process_channel_message(agentMsg(VD.FILE_STATUS, u32(1), 10))).toBe('own');
    expect(sc.process_channel_message(more(new Uint8Array(6)))).toBe(true);
    expect(sc.process_channel_message(status)).toBe('own');
  });

  it('works without a message handler of the library', () => {
    const { sc } = fakeConn();
    delete sc.process_channel_message;
    attachClipboard(sc);
    expect(sc.process_channel_message({ type: 1 })).toBe(false);
  });
});

describe('from the machine', () => {
  it('asks for text the machine copied and keeps it for Copy when it may not write', async () => {
    const { sc, clip, changed, sent } = ready();
    expect(sc.process_channel_message(agentMsg(VD.GRAB, u32(2, 1)))).toBe(true);
    expect(sent).toEqual([[VD.REQUEST, u32(1)]]);
    const body = cat(u32(1), enc('héllo wörld\0'));
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, body.subarray(0, 7), body.length)); // in two pieces
    expect(changed).not.toHaveBeenCalledWith('waiting');
    expect(sc.process_channel_message(more(body.subarray(7)))).toBe(true);
    await vi.waitFor(() => expect(changed).toHaveBeenCalledWith('waiting'));
    expect(clip.waiting).toBe('héllo wörld');
    sc.process_channel_message(agentMsg(VD.RELEASE, new Uint8Array(0)));
    expect(clip.waiting).toBe('');
    expect(changed).toHaveBeenLastCalledWith('copied');
    sc.process_channel_message(agentMsg(VD.RELEASE, new Uint8Array(0))); // nothing waiting: nothing said
    expect(changed).toHaveBeenCalledTimes(2);
  });

  it('writes it to this computer when it may, with Windows line ends made plain', async () => {
    const writeText = vi.fn(() => Promise.resolve());
    vi.stubGlobal('navigator', { clipboard: { writeText } });
    const { sc, clip, changed } = ready(BY_DEMAND | CRLF, { canWrite: async () => true });
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1)));
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(1), enc('a\r\nb'))));
    await vi.waitFor(() => expect(changed).toHaveBeenCalledWith('copied'));
    expect(writeText).toHaveBeenCalledWith('a\nb');
    expect(clip.waiting).toBe('');
    vi.unstubAllGlobals();
  });

  it('offers Copy when the browser refuses to write', async () => {
    vi.stubGlobal('navigator', { clipboard: { writeText: () => Promise.reject(new Error('no focus')) } });
    const { sc, clip, changed } = ready(BY_DEMAND, { canWrite: async () => true });
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1)));
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(1), enc('x'))));
    await vi.waitFor(() => expect(changed).toHaveBeenCalledWith('waiting'));
    expect(clip.waiting).toBe('x');
    vi.unstubAllGlobals();
  });

  it('keeps nothing over the size cap, and says so', () => {
    const { sc, clip, changed } = ready();
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1)));
    const size = CLIP_MAX + 5;
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(1), new Uint8Array(100)), size));
    let left = size - 104;
    while (left > 0) {
      const n = Math.min(2048, left);
      expect(sc.process_channel_message(more(new Uint8Array(n)))).toBe(true);
      left -= n;
    }
    expect(changed).toHaveBeenCalledWith('too_big');
    expect(clip.waiting).toBe('');
  });

  it('takes no text it did not ask for, and no pictures', async () => {
    const { sc, clip, sent, changed } = ready();
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(1), enc('unasked'))));
    sc.process_channel_message(agentMsg(VD.GRAB, u32(2))); // a picture only
    expect(sent).toEqual([]);
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(2), enc('png'))));
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1)));
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(2), enc('png')))); // asked text, got a picture
    sc.process_channel_message(agentMsg(VD.GRAB, u32()));
    expect(clip.waiting).toBe('');
    expect(changed).not.toHaveBeenCalled();
  });
});

describe('to the machine', () => {
  it('offers text and hands it over when the machine asks', () => {
    const { sc, clip, sent } = ready();
    expect(clip.offer('hej då')).toBe('sent');
    expect(sent).toEqual([[VD.GRAB, u32(1)]]);
    sc.process_channel_message(agentMsg(VD.REQUEST, u32(1)));
    expect(sent[1]).toEqual([VD.CLIPBOARD, cat(u32(1), enc('hej då'))]);
    sc.process_channel_message(agentMsg(VD.REQUEST, u32(2))); // a picture: none
    expect(sent[2]).toEqual([VD.CLIPBOARD, u32(2)]);
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1))); // the machine copied: ours is gone
    sc.process_channel_message(agentMsg(VD.REQUEST, u32(1)));
    expect(sent.at(-1)).toEqual([VD.CLIPBOARD, u32(1)]);
    sc.process_channel_message(agentMsg(VD.REQUEST, new Uint8Array(0)));
    expect(sent.at(-1)).toEqual([VD.CLIPBOARD, u32(0)]);
  });

  it('gives Windows its own line ends, and refuses too much or nothing', () => {
    const { sc, clip, sent } = ready(BY_DEMAND | CRLF);
    expect(clip.offer('a\nb\r\nc')).toBe('sent');
    sc.process_channel_message(agentMsg(VD.REQUEST, u32(1)));
    expect(sent.at(-1)).toEqual([VD.CLIPBOARD, cat(u32(1), enc('a\r\nb\r\nc'))]);
    expect(clip.offer('')).toBe('empty');
    expect(clip.offer(null)).toBe('empty');
    expect(clip.offer('x'.repeat(CLIP_MAX + 1))).toBe('too_big');
    expect(clip.offer('é'.repeat(CLIP_MAX / 2 + 1))).toBe('too_big'); // counted in bytes
    expect(clip.offer('x'.repeat(CLIP_MAX))).toBe('sent');
  });

  it('turns everything off when it stops', () => {
    const { clip } = ready();
    clip.stop();
    expect(clip.ready).toBe(false);
    expect(clip.offer('x')).toBe('off');
  });
});

describe('Ctrl+V on the screen', () => {
  function pasteEvent(text) {
    const e = new Event('paste', { cancelable: true });
    Object.defineProperty(e, 'clipboardData', { value: { getData: (t) => (t === 'text/plain' ? text : '') } });
    return e;
  }

  it('knows a paste key', () => {
    expect(pasteKind({ code: 'KeyV', ctrlKey: true }, false)).toBe('ctrl');
    expect(pasteKind({ key: 'V', ctrlKey: true, shiftKey: true }, false)).toBe('ctrl');
    expect(pasteKind({ key: 'v', metaKey: true }, true)).toBe('mac');
    expect(pasteKind({ key: 'v', metaKey: true }, false)).toBeNull();
    expect(pasteKind({ key: 'v', ctrlKey: true, altKey: true }, false)).toBeNull();
    expect(pasteKind({ key: 'c', ctrlKey: true }, false)).toBeNull();
    expect(pasteKind({ key: 'v' }, false)).toBeNull();
    expect(pasteKind({ code: 'KeyV', ctrlKey: true })).toBe('ctrl');
  });

  it('presses the paste keys the machine knows', () => {
    expect(pasteKeys('ctrl')).toEqual([
      [101, 0x2f],
      [102, 0xaf],
    ]);
    expect(pasteKeys('mac')).toEqual([
      [102, 0xdbe0],
      [101, 0x1d],
      [101, 0x2f],
      [102, 0xaf],
      [102, 0x9d],
    ]);
  });

  it('gives the machine the browser text first, then the key', () => {
    vi.useFakeTimers();
    const { clip, sent, keys } = ready();
    const down = keyEvent({ key: 'v', code: 'KeyV', ctrlKey: true });
    const stop = vi.spyOn(down, 'stopPropagation');
    expect(clip.keydown(down)).toBe(true);
    expect(stop).toHaveBeenCalled();
    expect(down.defaultPrevented).toBe(false); // the browser's paste event must follow
    const again = keyEvent({ key: 'v', ctrlKey: true, repeat: true });
    expect(clip.keydown(again)).toBe(true);
    expect(again.defaultPrevented).toBe(true);
    const paste = pasteEvent('from the computer');
    expect(clip.paste(paste)).toBe('sent');
    expect(paste.defaultPrevented).toBe(true);
    expect(sent).toEqual([[VD.GRAB, u32(1)]]);
    expect(keys).toEqual([]);
    vi.advanceTimersByTime(SETTLE_MS);
    expect(keys).toEqual([
      [101, 4, 0x2f],
      [102, 4, 0xaf],
    ]);
    const up = keyEvent({ type: 'keyup', key: 'v', code: 'KeyV' });
    expect(clip.keyup(up)).toBe(true);
    expect(up.defaultPrevented).toBe(true);
    expect(clip.keyup(keyEvent({ type: 'keyup', key: 'v' }))).toBe(false); // only the one it held back
    expect(clip.paste(pasteEvent('late'))).toBeNull();
  });

  it('lets the machine paste its own when the browser gives no paste event, or no text', () => {
    vi.useFakeTimers();
    const { clip, sent, keys } = ready();
    clip.keydown(keyEvent({ key: 'v', ctrlKey: true }));
    vi.advanceTimersByTime(PASTE_WAIT_MS);
    expect(keys).toHaveLength(2);
    expect(sent).toEqual([]);
    clip.keyup(keyEvent({ type: 'keyup', key: 'x' })); // another key goes on
    clip.keydown(keyEvent({ key: 'v', ctrlKey: true }));
    expect(clip.paste(pasteEvent(''))).toBe('empty');
    expect(keys).toHaveLength(4);
    expect(clip.finish('x')).toBe('none');
  });

  it("pastes with Ctrl+V for a Mac's Cmd+V", () => {
    vi.useFakeTimers();
    vi.stubGlobal('navigator', { platform: 'MacIntel' });
    const { clip, keys } = ready();
    clip.keydown(keyEvent({ key: 'v', metaKey: true }));
    clip.paste(pasteEvent('mac text'));
    vi.advanceTimersByTime(SETTLE_MS);
    expect(keys.map(([t, , c]) => [t, c])).toEqual(pasteKeys('mac'));
    vi.unstubAllGlobals();
  });

  it('presses nothing for too much text', () => {
    vi.useFakeTimers();
    const { clip, keys, sent } = ready();
    clip.keydown(keyEvent({ key: 'v', ctrlKey: true }));
    expect(clip.paste(pasteEvent('x'.repeat(CLIP_MAX + 1)))).toBe('too_big');
    vi.advanceTimersByTime(PASTE_WAIT_MS + SETTLE_MS);
    expect(keys).toEqual([]);
    expect(sent).toEqual([]);
  });

  it('leaves every other key, and every key while off, to the library', () => {
    const { clip } = ready(0);
    const e = keyEvent({ key: 'v', ctrlKey: true });
    expect(clip.keydown(e)).toBe(false);
    const on = ready();
    expect(on.clip.keydown(keyEvent({ key: 'a', ctrlKey: true }))).toBe(false);
  });

  it('presses nothing once stopped, nor without a ready keyboard', () => {
    vi.useFakeTimers();
    const { clip, keys, sc } = ready();
    clip.keydown(keyEvent({ key: 'v', ctrlKey: true }));
    clip.paste(pasteEvent('text'));
    clip.stop();
    vi.advanceTimersByTime(SETTLE_MS + PASTE_WAIT_MS);
    expect(keys).toEqual([]);
    const other = ready();
    other.sc.inputs.state = 'connecting';
    other.clip.keydown(keyEvent({ key: 'v', ctrlKey: true }));
    vi.advanceTimersByTime(PASTE_WAIT_MS);
    expect(other.keys).toEqual([]);
    expect(sc.inputs.send_msg).not.toHaveBeenCalled();
  });
});

describe("the window's side", () => {
  function toolbar() {
    const win = document.createElement('div');
    win.innerHTML = String(clipToolbarHtml());
    document.body.appendChild(win);
    const part = (sel) => /** @type {HTMLElement} */ (win.querySelector(sel));
    return {
      win,
      note: part('[data-spice-clip-note]'),
      copy: part('[data-spice="copy"]'),
      paste: part('[data-spice="paste"]'),
    };
  }

  it('shows Paste where the browser reads its clipboard, and Copy while the machine text waits', () => {
    const { win, note, copy, paste } = toolbar();
    expect([note.hidden, copy.hidden, paste.hidden]).toEqual([true, true, true]);
    vi.stubGlobal('navigator', { clipboard: { readText: vi.fn() } });
    showClipboard(win, { ready: true, waiting: '' });
    expect([note.hidden, copy.hidden, paste.hidden]).toEqual([true, true, false]);
    showClipboard(win, { ready: true, waiting: 'x' });
    expect([note.hidden, copy.hidden]).toEqual([false, false]);
    expect(note.getAttribute('role')).toBe('status');
    showClipboard(win, null);
    expect([note.hidden, copy.hidden, paste.hidden]).toEqual([true, true, true]);
    vi.stubGlobal('navigator', {}); // plain HTTP: no Paste button, Ctrl+V still works
    showClipboard(win, { ready: true, waiting: '' });
    expect(paste.hidden).toBe(true);
    showClipboard(document.createElement('div'), { ready: true }); // a window without them: nothing breaks
    vi.unstubAllGlobals();
  });

  it('knows whether this browser reads its clipboard on a press', () => {
    expect(canReadClipboard({ clipboard: { readText() {} } })).toBe(true);
    expect(canReadClipboard({})).toBe(false);
    expect(canReadClipboard(undefined)).toBe(false);
  });

  it('writes without a press only with the focus here and the browser granting it', async () => {
    const win = document.createElement('div');
    const canvas = document.createElement('canvas');
    canvas.tabIndex = 0;
    win.appendChild(canvas);
    document.body.appendChild(win);
    const nav = (state) => ({ clipboard: { writeText() {} }, permissions: { query: async () => ({ state }) } });
    vi.stubGlobal('isSecureContext', true);
    vi.spyOn(document, 'hasFocus').mockReturnValue(true);
    canvas.focus();
    expect(await mayWriteNow(win, nav('granted'))).toBe(true);
    expect(await mayWriteNow(win, nav('prompt'))).toBe(false);
    expect(
      await mayWriteNow(win, {
        clipboard: { writeText() {} },
        permissions: { query: () => Promise.reject(new TypeError('x')) },
      })
    ).toBe(false);
    expect(await mayWriteNow(win, { clipboard: { writeText() {} } })).toBe(false);
    expect(await mayWriteNow(win, {})).toBe(false);
    canvas.blur();
    expect(await mayWriteNow(win, nav('granted'))).toBe(false); // the focus is elsewhere
    canvas.focus();
    vi.mocked(document.hasFocus).mockReturnValue(false);
    expect(await mayWriteNow(win, nav('granted'))).toBe(false); // another window has it
    vi.stubGlobal('isSecureContext', false);
    vi.mocked(document.hasFocus).mockReturnValue(true);
    expect(await mayWriteNow(win, nav('granted'))).toBe(false); // plain HTTP
    vi.unstubAllGlobals();
  });

  it('says what became of a paste', () => {
    sayPaste('too_big');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/too much text.*256/), 'warn');
    sayPaste('empty');
    sayPaste('sent');
    sayPaste('off', true);
    expect(showToast).toHaveBeenCalledTimes(1); // after Ctrl+V the key shows the rest
    sayPaste('empty', true);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/no text/), 'info');
    sayPaste('sent', true);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/Ctrl\+V/), 'success');
    sayTooBigIn();
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/more text than this window takes/), 'warn');
  });

  it('pastes what the browser reads, or says it was refused', async () => {
    const clip = { offer: vi.fn(() => 'sent') };
    const ok = { clipboard: { readText: () => Promise.resolve('text') } };
    expect(await pasteFromComputer(clip, ok)).toBe('sent');
    expect(clip.offer).toHaveBeenCalledWith('text');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/machine's clipboard/), 'success');
    const no = { clipboard: { readText: () => Promise.reject(new Error('denied')) } };
    expect(await pasteFromComputer(clip, no)).toBe('refused');
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/did not let Kiboto/), 'warn');
    expect(clip.offer).toHaveBeenCalledTimes(1);
  });

  it('copies the waiting text with a press, also where the browser hides its clipboard', async () => {
    const clip = { waiting: 'from the machine', taken: vi.fn() };
    vi.mocked(copyText).mockResolvedValue(undefined);
    expect(await copyToComputer(clip)).toBe(true);
    expect(copyText).toHaveBeenCalledWith('from the machine');
    expect(clip.taken).toHaveBeenCalled();
    expect(showToast).toHaveBeenLastCalledWith('Copied to this computer.', 'success');
    vi.mocked(copyText).mockRejectedValue(new Error('Copy failed'));
    expect(await copyToComputer({ waiting: 'x', taken: vi.fn() })).toBe(false);
    expect(showToast).toHaveBeenLastCalledWith(expect.stringMatching(/could not be copied/), 'error');
    expect(await copyToComputer({ waiting: '' })).toBe(false);
    expect(await copyToComputer(null)).toBe(false);
  });

  it('marks a taken text as gone', async () => {
    const { sc, clip, changed } = ready();
    sc.process_channel_message(agentMsg(VD.GRAB, u32(1)));
    sc.process_channel_message(agentMsg(VD.CLIPBOARD, cat(u32(1), enc('t'))));
    await vi.waitFor(() => expect(changed).toHaveBeenCalledWith('waiting'));
    clip.taken();
    expect(clip.waiting).toBe('');
  });

  it('writes message bodies where the library puts them', () => {
    const a = new ArrayBuffer(6);
    agentBody(new Uint8Array([1, 2])).to_buffer(a, 4);
    expect([...new Uint8Array(a)]).toEqual([0, 0, 0, 0, 1, 2]);
    expect(agentBody(new Uint8Array(3)).buffer_size()).toBe(3);
    const b = new ArrayBuffer(2);
    agentBody(new Uint8Array([9, 9])).to_buffer(b);
    expect([...new Uint8Array(b)]).toEqual([9, 9]);
  });
});
