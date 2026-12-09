/** vmui-b: the console toolbar shows what is used most (keyboard shortcuts with Ctrl+Alt+Del, paste,
 *  power, full screen), the rest under "⋯", and no made-up figures. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { openVmConsole, setConsoleFocus } from '../components/vm/console.js';
import { mountConsoleExtras, powerItems } from '../components/vm/console-extras.js';
import { vmState } from '../components/vm/state.js';

const ADMIN = { scopes: ['*'] };
const as = (user) => {
  /** @type {any} */ (globalThis).kibotoUser = user;
};

beforeEach(() => {
  document.body.innerHTML = '';
  as(ADMIN);
  vmState.list = [{ id: 'vt1', name: 'Den', state: 'running' }];
  vmState.act = vi.fn();
});

const win = () => /** @type {any} */ (document.getElementById('vm-console-window'));

describe('the console toolbar (audit problem 9)', () => {
  it('shows no made-up resolution, adapter or frame rate', () => {
    openVmConsole('vt1', 'Den', 'gui');
    const bar = /** @type {HTMLElement} */ (win().querySelector('.vm-console-toolbar'));
    expect(bar.textContent).not.toMatch(/1920|VirtIO-GPU|60 FPS|80 × 25/);
    expect(/** @type {HTMLElement} */ (win().querySelector('#vm-console-resolution-stat')).hidden).toBe(true);
    expect(win().querySelector('#vm-console-adapter-stat')).toBeNull();
    /** @type {HTMLElement} */ (win().querySelector('#btn-console-mode-cli')).click();
    expect(bar.textContent).not.toMatch(/80 × 25|Serial TTY<\/span>/);
  });

  it('keeps the main commands in sight and the rest under ⋯', () => {
    openVmConsole('vt1', 'Den', 'gui');
    const right = /** @type {HTMLElement} */ (win().querySelector('.console-toolbar-right'));
    const inSight = [...right.children].map((c) => c.id || c.className);
    expect(inSight).toEqual(
      expect.arrayContaining(['dropdown-sendkey-wrap', 'btn-vnc-clipboard', 'btn-vnc-fullscreen', 'vmcon-more-wrap'])
    );
    const panel = /** @type {HTMLElement} */ (win().querySelector('#vmcon-more-panel'));
    for (const id of [
      'btn-vnc-softkbd',
      'btn-vnc-share',
      'btn-vnc-desktop-app',
      'btn-vnc-rdp',
      'btn-vnc-popout',
      'btn-vnc-reconnect',
    ])
      expect(panel.querySelector(`#${id}`)).not.toBeNull();
    // Ctrl+Alt+Del is in the keyboard shortcuts menu
    expect(win().querySelector('#menu-vnc-keys #btn-vnc-cad')).not.toBeNull();
    const more = /** @type {HTMLElement} */ (win().querySelector('#btn-vnc-more'));
    expect(panel.hidden).toBe(true);
    more.click();
    expect(panel.hidden).toBe(false);
    expect(more.getAttribute('aria-expanded')).toBe('true');
    panel.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(panel.hidden).toBe(true);
    expect(document.activeElement).toBe(more);
  });

  it('puts the extras in the ⋯ panel as plain buttons, and adds Power by the machine’s state', () => {
    openVmConsole('vt1', 'Den', 'gui');
    mountConsoleExtras(win(), 'vt1');
    const panel = /** @type {HTMLElement} */ (win().querySelector('#vmcon-more-panel'));
    expect(panel.querySelector('.vmx-con-extras [data-cmd="type"]')).not.toBeNull();
    expect(panel.querySelector('.vmx-menu')).toBeNull();
    const power = /** @type {HTMLElement} */ (win().querySelector('.vmx-con-power'));
    expect(power.nextElementSibling?.id).toBe('btn-vnc-fullscreen');
    expect([...power.querySelectorAll('[data-cmd]')].map((b) => /** @type {HTMLElement} */ (b).dataset.cmd)).toEqual([
      'stop',
      'restart',
      'pause',
      'force_off',
    ]);
    /** @type {HTMLElement} */ (power.querySelector('[data-cmd="stop"]')).click();
    expect(vmState.act).toHaveBeenCalledWith('vt1', 'stop');
    vmState.list[0].state = 'stopped';
    window.dispatchEvent(new CustomEvent('vm-list-updated'));
    expect([...win().querySelectorAll('.vmx-con-power [data-cmd]')].map((b) => b.dataset.cmd)).toEqual(['start']);
  });

  it('offers no Power to an account that may not manage machines', () => {
    expect(powerItems({ state: 'running' }, false)).toEqual([]);
    as({ scopes: ['vms:console'] });
    openVmConsole('vt1', 'Den', 'gui');
    mountConsoleExtras(win(), 'vt1');
    expect(win().querySelector('.vmx-con-power')).toBeNull();
  });

  it('takes the keyboard pill colours from the theme, not inline hex', () => {
    openVmConsole('vt1', 'Den', 'gui');
    const pill = /** @type {HTMLElement} */ (win().querySelector('#vm-console-kbd-pill'));
    setConsoleFocus(true);
    expect(pill.classList.contains('is-captured')).toBe(true);
    setConsoleFocus(false);
    expect(pill.classList.contains('is-captured')).toBe(false);
    expect(pill.getAttribute('style') || '').toBe('');
    const src = readFileSync(resolve(__dirname, '../components/vm/console.js'), 'utf8');
    expect(src).not.toMatch(/'#4fd8c4'|'#34d399'/);
  });
});
