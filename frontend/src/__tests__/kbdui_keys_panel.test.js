// kbdui-1: Files' Settings › Keyboard shortcuts is a titled panel with grouped keys drawn as key caps.
// The button opens it (aria-expanded), Esc or the close button closes it and focus goes back to the
// button; Esc closes only the panel, not Settings behind it. On a Mac the caps show ⌘ and ⌥.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const { api } = await import('../api.js');
const { openFilesSettings } = await import('../components/fm-settings.js');
const { keysListHtml, isMacKeys } = await import('../components/fm-keys.js');

const q = (s) => /** @type {any} */ (document.querySelector(s));
const key = (el, k) => el.dispatchEvent(new KeyboardEvent('keydown', { key: k, bubbles: true, cancelable: true }));
const onPlatform = (p) => Object.defineProperty(navigator, 'platform', { configurable: true, get: () => p });

/** The rows of the open panel, per group: { group: [[text, caps as shown]] } */
function rows() {
  const out = {};
  document.querySelectorAll('#fm-cfg-keys .fm-keys-group').forEach((g) => {
    out[g.querySelector('.fm-keys-gtitle').textContent] = [...g.querySelectorAll('.fm-keys-row')].map((r) => [
      r.querySelector('dt').textContent,
      [...r.querySelectorAll('dd .fm-keys-combo')].map((c) =>
        [...c.querySelectorAll('kbd')].map((k) => (k.querySelector('[aria-hidden]') || k).textContent).join(' ')
      ),
    ]);
  });
  return out;
}

beforeEach(async () => {
  /** @type {any} */ (globalThis).kibotoUser = { role_id: 'adult', scopes: [], preferences: {} };
  vi.mocked(api.get).mockResolvedValue({});
  onPlatform('Win32');
  await openFilesSettings(null);
});

afterEach(() => {
  delete (/** @type {any} */ (navigator).platform); // the browser's own again
  delete (/** @type {any} */ (globalThis).kibotoUser);
  document.body.innerHTML = '';
  vi.clearAllMocks();
});

describe("Files' keyboard shortcuts panel (fm-keys.js)", () => {
  it('opens under the button as a labelled dialog, the keys in groups, each key its own cap', () => {
    const btn = q('#fm-cfg-keys-btn');
    const pop = q('#fm-cfg-keys');
    expect(pop.hidden).toBe(true);
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(btn.getAttribute('aria-controls')).toBe('fm-cfg-keys');
    btn.click();
    expect(pop.hidden).toBe(false);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    expect(pop.getAttribute('role')).toBe('dialog');
    expect(document.getElementById(pop.getAttribute('aria-labelledby')).textContent).toBe('Keyboard shortcuts');
    expect(document.activeElement).toBe(q('.fm-keys-close'));
    expect(rows()).toEqual({
      'Find and open': [
        ['Search', ['/', 'Ctrl F']],
        ['Open', ['Enter']],
      ],
      Selection: [
        ['Select all', ['Ctrl A']],
        ['Clear the selection', ['Esc']],
      ],
      'Move around': [
        ['Back', ['Alt ←']],
        ['Forward', ['Alt →']],
        ['Go up', ['Alt ↑']],
      ],
      'Edit files': [
        ['Copy', ['Ctrl C']],
        ['Cut', ['Ctrl X']],
        ['Paste', ['Ctrl V']],
        ['Make a copy here', ['Ctrl D']],
        ['Rename', ['F2']],
        ['Move to the bin', ['Delete']],
        ['Undo the last move, rename or delete', ['Ctrl Z']],
      ],
    });
    // no "·" strings any more: alternatives are split by a word, caps joined by a "+"
    expect(pop.textContent).not.toContain('·');
    expect(q('.fm-keys-or').textContent).toBe('or');
    expect(q('.fm-keys-plus').textContent).toBe('+');
  });

  it('Esc closes the panel only, not Settings, and focus goes back to the button', () => {
    const btn = q('#fm-cfg-keys-btn');
    btn.click();
    key(q('.fm-keys-close'), 'Escape');
    expect(q('#fm-cfg-keys').hidden).toBe(true);
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    expect(document.activeElement).toBe(btn);
    expect(q('#fm-settings-modal')).not.toBeNull(); // Settings stays
    key(btn, 'Escape'); // with the panel closed, Esc is Settings' own again
    expect(q('#fm-settings-modal')).toBeNull();
  });

  it('closes with its close button, the button again, or a click outside it', () => {
    const btn = q('#fm-cfg-keys-btn');
    btn.click();
    q('.fm-keys-close').click();
    expect(q('#fm-cfg-keys').hidden).toBe(true);
    expect(document.activeElement).toBe(btn);
    btn.click();
    btn.click();
    expect(q('#fm-cfg-keys').hidden).toBe(true);
    btn.click();
    q('#fm-cfg-find').dispatchEvent(new Event('pointerdown', { bubbles: true }));
    expect(q('#fm-cfg-keys').hidden).toBe(true);
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('shows ⌘ and ⌥ on a Mac, with words for a screen reader', () => {
    onPlatform('MacIntel');
    expect(isMacKeys()).toBe(true);
    q('#fm-cfg-keys-btn').click();
    const all = rows();
    expect(all['Edit files'][0]).toEqual(['Copy', ['⌘ C']]);
    expect(all['Edit files'][5]).toEqual(['Move to the bin', ['⌘ ⌫']]); // the Mac's delete key with ⌘
    expect(all['Move around']).toEqual([
      ['Back', ['⌥ ←']],
      ['Forward', ['⌥ →']],
      ['Go up', ['⌘ ↑']],
    ]);
    const said = [...document.querySelectorAll('#fm-cfg-keys .sr-only')].map((s) => s.textContent);
    expect(said).toContain('Command key');
    expect(said).toContain('Option key');
    expect(said).toContain('Left arrow');
    expect(said).toContain('Backspace');
    expect(document.querySelector('#fm-cfg-keys')?.textContent).not.toContain('Ctrl');
  });

  it('draws a sign only beside its spoken word, and only keys Files answers', () => {
    const div = document.createElement('div');
    div.innerHTML = keysListHtml(false);
    div.querySelectorAll('kbd').forEach((k) => {
      const sign = k.querySelector('[aria-hidden="true"]');
      if (sign) expect(k.querySelector('.sr-only')?.textContent).toBeTruthy();
      else expect(k.textContent).toMatch(/^(Ctrl|Alt|Enter|Esc|Delete|F2|\/|[A-Z])$/);
    });
  });
});
