// The top bar's stacked-view button: only where a stacked view helps (tablet width or touch),
// never a stored stacked view on a wide mouse screen, and the responsive layout loads before the
// view turns on (it went blank on a desktop, where that layout is never loaded up front).
import fs from 'node:fs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const loader = vi.hoisted(() => ({ result: true, calls: 0 }));
vi.mock('../device.js', async (importOriginal) => {
  const real = await importOriginal();
  return {
    ...real,
    ensureResponsiveStyles: vi.fn(() => {
      loader.calls += 1;
      return Promise.resolve(loader.result);
    }),
  };
});

import { STACKED_STORE, initStackedViewToggle, stackedViewHelps } from '../components/dock/stacked-view.js';

// A screen of `width` px with a fine (mouse) or coarse (finger) pointer; `screen.set` changes it live.
function fakeScreen(width, pointer = 'fine') {
  const screen = { width, pointer, listeners: [] };
  const evaluate = (query) =>
    query
      .split(',')
      .map((part) => part.trim())
      .some((part) => {
        const max = /max-width:\s*(\d+)px/.exec(part);
        if (max) return screen.width <= Number(max[1]);
        if (part.includes('pointer: coarse')) return screen.pointer === 'coarse';
        return false;
      });
  window.matchMedia = vi.fn((query) => ({
    get matches() {
      return evaluate(query);
    },
    media: query,
    addEventListener: (_ev, cb) => screen.listeners.push(cb),
    removeEventListener: () => {},
  }));
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  screen.set = (w, p = screen.pointer) => {
    screen.width = w;
    screen.pointer = p;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: w });
    screen.listeners.forEach((cb) => cb({ matches: evaluate('(max-width: 1024px), (pointer: coarse)') }));
  };
  return screen;
}

const button = () => /** @type {HTMLButtonElement} */ (document.getElementById('mobile-view-toggle-btn'));

describe('stacked-view button', () => {
  const origMatchMedia = window.matchMedia;
  const origWidth = window.innerWidth;

  beforeEach(() => {
    loader.result = true;
    loader.calls = 0;
    localStorage.clear();
    document.body.className = '';
    document.body.innerHTML = '<button id="mobile-view-toggle-btn" class="topbar-icon-btn" hidden>📱</button>';
  });

  afterEach(() => {
    window.matchMedia = origMatchMedia;
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: origWidth });
    document.body.innerHTML = '';
    document.body.className = '';
    localStorage.clear();
  });

  it('is hidden on a 1440 px screen with a mouse', () => {
    fakeScreen(1440, 'fine');
    expect(initStackedViewToggle()).toBe(false);
    expect(stackedViewHelps()).toBe(false);
    expect(button().hidden).toBe(true);
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
  });

  it('is shown at 900 px and on a wide touch screen', () => {
    fakeScreen(900, 'fine');
    initStackedViewToggle();
    expect(button().hidden).toBe(false);

    document.body.innerHTML = '<button id="mobile-view-toggle-btn" hidden>📱</button>';
    fakeScreen(1440, 'coarse');
    initStackedViewToggle();
    expect(button().hidden).toBe(false);
  });

  it('follows the screen live: hidden when it widens, shown when it narrows', () => {
    const screen = fakeScreen(1440, 'fine');
    initStackedViewToggle();
    expect(button().hidden).toBe(true);
    screen.set(900);
    expect(button().hidden).toBe(false);
    screen.set(1600);
    expect(button().hidden).toBe(true);
  });

  it('ignores and clears a stored stacked view on a desktop-width mouse screen', () => {
    fakeScreen(1440, 'fine');
    localStorage.setItem(STACKED_STORE, '1');
    expect(initStackedViewToggle()).toBe(false);
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
    expect(button().classList.contains('active')).toBe(false);
    expect(localStorage.getItem(STACKED_STORE)).toBeNull();
    expect(loader.calls).toBe(0);
  });

  it('keeps a stored stacked view where it helps, loading the layout first', () => {
    fakeScreen(900, 'fine');
    localStorage.setItem(STACKED_STORE, '1');
    expect(initStackedViewToggle()).toBe(true);
    expect(document.body.classList.contains('mobile-mode')).toBe(true);
    expect(button().classList.contains('active')).toBe(true);
    expect(button().getAttribute('aria-pressed')).toBe('true'); // a toggle says it is on (OS10-UI-17e)
    expect(loader.calls).toBe(1);
  });

  it('comes on by itself on a compact screen (601-768 px) and stays off on portrait phones (<= 600 px)', () => {
    fakeScreen(680, 'coarse');
    expect(initStackedViewToggle()).toBe(true);
    expect(document.body.classList.contains('mobile-mode')).toBe(true);

    document.body.className = '';
    fakeScreen(600, 'coarse');
    expect(initStackedViewToggle()).toBe(false);
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
  });

  it('loads the responsive layout before turning the stacked view on, and back off', async () => {
    fakeScreen(900, 'fine');
    const onEnter = vi.fn();
    const onLeave = vi.fn();
    initStackedViewToggle({ onEnter, onLeave });
    let classWhenLoaded = null;
    loader.result = Promise.resolve().then(() => {
      classWhenLoaded = document.body.classList.contains('mobile-mode');
      return true;
    });

    button().click();
    await vi.waitFor(() => expect(document.body.classList.contains('mobile-mode')).toBe(true));
    expect(loader.calls).toBe(1);
    expect(classWhenLoaded).toBe(false);
    expect(button().classList.contains('active')).toBe(true);
    expect(localStorage.getItem(STACKED_STORE)).toBe('1');
    expect(onEnter).toHaveBeenCalledTimes(1);

    expect(button().getAttribute('aria-pressed')).toBe('true');
    button().click();
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
    expect(button().classList.contains('active')).toBe(false);
    expect(button().getAttribute('aria-pressed')).toBe('false');
    expect(localStorage.getItem(STACKED_STORE)).toBe('0');
    expect(onLeave).toHaveBeenCalledTimes(1);
  });

  it('stays in desktop windows when the layout cannot be loaded', async () => {
    fakeScreen(900, 'fine');
    initStackedViewToggle();
    loader.result = false;
    button().click();
    await vi.waitFor(() => expect(loader.calls).toBe(1));
    await Promise.resolve();
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
    expect(localStorage.getItem(STACKED_STORE)).toBeNull();
  });

  it('leaves the stacked view when the screen widens past tablet width with a mouse', () => {
    const screen = fakeScreen(900, 'fine');
    localStorage.setItem(STACKED_STORE, '1');
    const onLeave = vi.fn();
    initStackedViewToggle({ onLeave });
    expect(document.body.classList.contains('mobile-mode')).toBe(true);
    screen.set(1440);
    expect(document.body.classList.contains('mobile-mode')).toBe(false);
    expect(button().hidden).toBe(true);
    expect(localStorage.getItem(STACKED_STORE)).toBeNull();
    expect(onLeave).toHaveBeenCalledTimes(1);
  });

  it('keeps the icon visible when active: real colour tokens, not an undefined one', () => {
    const css = fs.readFileSync('frontend/src/styles/22-window-snap.css', 'utf8');
    const rule = /#mobile-view-toggle-btn\.active\s*\{([^}]*)\}/.exec(css)?.[1] ?? '';
    expect(rule).toContain('background: var(--brand)');
    expect(rule).toContain('color: var(--accent-contrast-fg)');
    const tokens = fs.readFileSync('frontend/src/styles/00-tokens.css', 'utf8');
    expect(tokens).toMatch(/--brand:/);
    expect(tokens).toMatch(/--accent-contrast-fg:/);
  });

  it('starts hidden in the page markup so a desktop never shows it', () => {
    const html = fs.readFileSync('frontend/index.html', 'utf8');
    expect(html).toMatch(/<button id="mobile-view-toggle-btn"[^>]*\shidden[\s>]/);
  });
});

describe('ensureResponsiveStyles result', () => {
  it('resolves true once the responsive layout is in', async () => {
    const real = await vi.importActual('../device.js');
    await expect(real.ensureResponsiveStyles()).resolves.toBe(true);
  });
});
