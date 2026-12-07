// OS10-UI-4 (a): a phone turned sideways keeps the phone shell (touch and a short screen), and turning it
// back finds the same page. Tablets and touch laptops keep the desktop, also with their keyboard up.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';

vi.mock('../api.js', () => ({ api: { get: vi.fn(async () => ({ ok: true, items: [] })) } }));

const { enablePhoneShell, initPhoneShell } = await import('../components/phone-shell.js');
const { isPhone, isShortTouch } = await import('../device.js');
const { stackedViewAtStart } = await import('../components/dock/stacked-view.js');

const listeners = new Set();
let current = { width: 1440, height: 900, pointer: 'fine' };

/** One media query against the fake page: "a, b" is either, "a and b" both. */
function evaluate(query) {
  return query.split(',').some((alt) =>
    alt
      .split(' and ')
      .map((part) => part.trim())
      .every((part) => {
        const w = /max-width:\s*(\d+)px/.exec(part);
        if (w) return current.width <= Number(w[1]);
        const h = /max-height:\s*(\d+)px/.exec(part);
        if (h) return current.height <= Number(h[1]);
        if (part.includes('pointer: coarse')) return current.pointer === 'coarse';
        return false;
      })
  );
}

/** A page of width x height on a screen whose own sides are `screen` (iOS keeps the upright numbers). */
function setScreen(width, height, pointer, screen = [Math.min(width, height), Math.max(width, height)]) {
  current = { width, height, pointer };
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  Object.defineProperty(window, 'innerHeight', { configurable: true, value: height });
  Object.defineProperty(window, 'screen', { configurable: true, value: { width: screen[0], height: screen[1] } });
  listeners.forEach((cb) => cb());
}

const origMatchMedia = window.matchMedia;
const origScreen = Object.getOwnPropertyDescriptor(window, 'screen');
const shellOn = () => document.body.classList.contains('phone-shell');

describe('a phone on its side keeps the phone shell (OS10-UI-4)', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    document.body.className = '';
    document.documentElement.classList.remove('auth-required', 'phone-checked');
    localStorage.clear();
    window.matchMedia = /** @type {any} */ (
      vi.fn((query) => ({
        get matches() {
          return evaluate(query);
        },
        media: query,
        addEventListener: (_ev, cb) => listeners.add(cb),
        removeEventListener: (_ev, cb) => listeners.delete(cb),
      }))
    );
  });
  afterEach(() => {
    listeners.clear();
    enablePhoneShell(false);
    window.matchMedia = origMatchMedia;
    if (origScreen) Object.defineProperty(window, 'screen', origScreen);
    else delete (/** @type {any} */ (window).screen);
    document.documentElement.classList.remove('phone-checked');
    localStorage.clear();
  });

  it('844x390 with a finger: the phone shell, and the stacked view at start', () => {
    setScreen(844, 390, 'coarse', [390, 844]);
    expect(isShortTouch()).toBe(true);
    initPhoneShell();
    expect(shellOn()).toBe(true);
    expect(document.getElementById('phone-tabs')).not.toBeNull();
    expect(stackedViewAtStart()).toBe(true);
    expect(document.documentElement.classList.contains('phone-checked')).toBe(true);
  });

  it('390x844 with a finger: the phone shell', () => {
    setScreen(390, 844, 'coarse');
    initPhoneShell();
    expect(shellOn()).toBe(true);
  });

  it('a 1024x768 touch tablet keeps the desktop, also with its keyboard leaving a short page', () => {
    setScreen(1024, 768, 'coarse');
    initPhoneShell();
    expect(shellOn()).toBe(false);
    setScreen(1024, 400, 'coarse', [768, 1024]); // the on-screen keyboard is up
    expect(isPhone()).toBe(false);
    expect(shellOn()).toBe(false);
    expect(stackedViewAtStart()).toBe(false);
  });

  it('1440x900 with a mouse keeps the desktop, and a short mouse window is no phone', () => {
    setScreen(1440, 900, 'fine');
    initPhoneShell();
    expect(shellOn()).toBe(false);
    setScreen(1440, 420, 'fine', [900, 1440]);
    expect(shellOn()).toBe(false);
  });

  it('turning sideways and back keeps the shell and the open page', async () => {
    setScreen(390, 844, 'coarse');
    initPhoneShell();
    const shell = document.getElementById('phone-shell');
    const page = document.createElement('div');
    page.className = 'os-window';
    page.id = 'files-page';
    page.style.zIndex = '1000';
    page.innerHTML = '<button class="close-btn"></button>';
    document.body.appendChild(page);
    await vi.waitFor(() => expect(document.body.classList.contains('phone-page-open')).toBe(true));

    setScreen(844, 390, 'coarse', [390, 844]); // sideways
    expect(document.getElementById('phone-shell')).toBe(shell);
    expect(shellOn()).toBe(true);
    expect(page.style.display).not.toBe('none');
    expect(document.body.classList.contains('phone-page-open')).toBe(true);

    setScreen(390, 844, 'coarse'); // and back
    expect(document.getElementById('phone-shell')).toBe(shell);
    expect(document.body.contains(page)).toBe(true);
    expect(page.style.display).not.toBe('none');
    expect(document.body.classList.contains('phone-page-open')).toBe(true);
  });

  it('the stylesheet hides the desktop on a phone on its side only until the shell has decided', () => {
    const css = fs.readFileSync(path.resolve(__dirname, '../styles/56-phone.css'), 'utf8');
    const at = css.indexOf('@media (pointer: coarse) and (max-height: 500px)');
    expect(at).toBeGreaterThan(-1);
    const block = css.slice(at, css.indexOf('}', css.indexOf('{', at) + 1) + 1);
    expect(block).toContain('html.has-auth-session:not(.phone-checked)');
    expect(block).toContain('#os-dock-container');
  });
});
