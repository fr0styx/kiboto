/** Paste text into a machine's screen: shifted characters keep their Shift (a trial saw
 * "Paste-Test: (a|b)" arrive as "paste-test; 9a\b0"). */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const sent = [];
vi.mock('@novnc/novnc', () => ({
  default: class FakeRfb {
    addEventListener() {}
    focus() {}
    disconnect() {}
    sendKey(keysym, code, down) {
      sent.push([keysym, code, down]);
    }
  },
}));
vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(async () => ({ ticket: 't' })) } }));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showPromptToast: vi.fn(), showBottomSheet: vi.fn() }));

import { usKeyEvents } from '../components/vm/us-keys.js';
import { _initRealVncClient, pasteTextToGuestConsole, resetConsoleForTesting } from '../components/vm/console.js';

const SHIFT_DOWN = [0xffe1, 'ShiftLeft', true];
const SHIFT_UP = [0xffe1, 'ShiftLeft', false];
const SHIFTED = '~!@#$%^&*()_+{}|:"<>?';
const BASE_KEYS = [
  'Backquote', 'Digit1', 'Digit2', 'Digit3', 'Digit4', 'Digit5', 'Digit6', 'Digit7', 'Digit8', 'Digit9', 'Digit0',
  'Minus', 'Equal', 'BracketLeft', 'BracketRight', 'Backslash', 'Semicolon', 'Quote', 'Comma', 'Period', 'Slash',
]; // prettier-ignore

/** What the guest types from key events: the US key, shifted while Shift is down. */
function typed(events) {
  const plain = { Backquote: '`', Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']', Backslash: '\\' };
  Object.assign(plain, { Semicolon: ';', Quote: "'", Comma: ',', Period: '.', Slash: '/', Space: ' ' });
  const shifted = Object.fromEntries(BASE_KEYS.map((k, i) => [k, SHIFTED[i]]));
  let shift = false;
  let out = '';
  for (const [keysym, code, down] of events) {
    if (code === 'ShiftLeft') shift = down;
    else if (down && code === 'Enter') out += '\n';
    else if (down && code?.startsWith('Key')) out += shift ? code.slice(3) : code.slice(3).toLowerCase();
    else if (down && code?.startsWith('Digit') && !shift) out += code.slice(5);
    else if (down && code) out += shift ? shifted[code] : plain[code];
    else if (down) out += `<${String.fromCharCode(keysym)}>`; // a bare keysym, no key
  }
  return out;
}

describe('the US keys of each character', () => {
  it('wraps every shifted ASCII symbol in Shift on its own key', () => {
    [...SHIFTED].forEach((ch, i) => {
      const k = ch.charCodeAt(0);
      expect(usKeyEvents(ch)).toEqual([SHIFT_DOWN, [k, BASE_KEYS[i], true], [k, BASE_KEYS[i], false], SHIFT_UP]);
    });
    expect(usKeyEvents('Q')).toEqual([SHIFT_DOWN, [0x51, 'KeyQ', true], [0x51, 'KeyQ', false], SHIFT_UP]);
  });

  it('sends plain characters on their key without Shift', () => {
    expect(usKeyEvents('q')).toEqual([
      [0x71, 'KeyQ', true],
      [0x71, 'KeyQ', false],
    ]);
    expect(usKeyEvents('9')[0]).toEqual([0x39, 'Digit9', true]);
    expect(usKeyEvents(' ')[0]).toEqual([0x20, 'Space', true]);
    expect(usKeyEvents("'")[0]).toEqual([0x27, 'Quote', true]);
  });

  it('leaves characters outside ASCII to the bare keysym, as before', () => {
    expect(usKeyEvents('é')).toBeNull();
    expect(usKeyEvents('ß')).toBeNull();
    expect(usKeyEvents('€')).toBeNull();
    expect(usKeyEvents('\n')).toBeNull();
  });
});

describe('Paste text into the screen', () => {
  beforeEach(async () => {
    sent.length = 0;
    resetConsoleForTesting();
    document.body.innerHTML = '<div id="vm-console-window"><div id="box"></div></div>';
    globalThis.WebSocket = /** @type {any} */ (
      class {
        addEventListener() {}
      }
    );
    await _initRealVncClient(document.getElementById('box'), 'vm1', 'Box');
  });
  afterEach(() => resetConsoleForTesting());

  it('keeps capitals and every shifted symbol', async () => {
    const text = `echo 'Paste-Test: (a|b) "q" ^ ~ @ # % * + { } < > ? Done'\n`;
    await pasteTextToGuestConsole(text);
    expect(typed(sent)).toBe(text);
    const downs = sent.filter((e) => e[1] === 'ShiftLeft' && e[2]).length;
    expect(downs).toBe(sent.filter((e) => e[1] === 'ShiftLeft' && !e[2]).length); // Shift is never left down
  });

  it('sends a character outside ASCII as its bare keysym, as before', async () => {
    await pasteTextToGuestConsole('é');
    expect(sent[0]).toEqual([0xe9, null, true]);
  });
});
