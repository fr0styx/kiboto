// Text typed into a machine's screen as key presses: each printable ASCII character is the US key
// that types it (the physical key noVNC names by its code, as QEMU's en-us keymap does), with Shift
// held around it when the US keyboard needs Shift for it. Sent as a bare keysym, a shifted
// character came out as its unshifted key ("(" as "9", ":" as ";").

const SHIFT = { keysym: 0xffe1, code: 'ShiftLeft' };

/** [plain, shifted, code]: the US keys that are neither letters nor digits */
const SYMBOL_KEYS = [
  ['`', '~', 'Backquote'],
  ['-', '_', 'Minus'],
  ['=', '+', 'Equal'],
  ['[', '{', 'BracketLeft'],
  [']', '}', 'BracketRight'],
  ['\\', '|', 'Backslash'],
  [';', ':', 'Semicolon'],
  ["'", '"', 'Quote'],
  [',', '<', 'Comma'],
  ['.', '>', 'Period'],
  ['/', '?', 'Slash'],
];
const SHIFTED_DIGITS = ')!@#$%^&*(';

/** @type {Map<string, {code: string, shift: boolean}>} */
const US_KEYS = new Map([[' ', { code: 'Space', shift: false }]]);
for (let i = 0; i < 26; i++) {
  const lower = String.fromCharCode(97 + i);
  const code = `Key${lower.toUpperCase()}`;
  US_KEYS.set(lower, { code, shift: false });
  US_KEYS.set(lower.toUpperCase(), { code, shift: true });
}
for (let d = 0; d < 10; d++) {
  US_KEYS.set(String(d), { code: `Digit${d}`, shift: false });
  US_KEYS.set(SHIFTED_DIGITS[d], { code: `Digit${d}`, shift: true });
}
for (const [plain, shifted, code] of SYMBOL_KEYS) {
  US_KEYS.set(plain, { code, shift: false });
  US_KEYS.set(shifted, { code, shift: true });
}

/**
 * The key events that type one character, in order: [keysym, code, down]. A printable ASCII
 * character is its US key, inside Shift down and up when it needs Shift; null for anything else
 * (Enter, Tab and characters outside ASCII are sent as they were before).
 * @param {string} ch
 * @returns {Array<[number, string, boolean]> | null}
 */
export function usKeyEvents(ch) {
  const key = US_KEYS.get(ch);
  if (!key) return null;
  const keysym = ch.charCodeAt(0);
  /** @type {Array<[number, string, boolean]>} */
  const press = [
    [keysym, key.code, true],
    [keysym, key.code, false],
  ];
  if (!key.shift) return press;
  return [[SHIFT.keysym, SHIFT.code, true], ...press, [SHIFT.keysym, SHIFT.code, false]];
}
