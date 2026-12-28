// Instant refresh (reload-a): a refresh draws the desktop as it was left. drawKept() (boot-hints.js)
// puts in what was kept for the person this browser holds before the first paint (hidden icons,
// top-bar buttons, Kib's face, the drive grid's height, the name, the desktop's words); the widgets
// draw the numbers that came before they listened, or the ones this tab kept for a refresh; nothing
// animates until the first numbers are drawn.
import { readFileSync } from 'node:fs';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { KibotoEventBus } from '../event-bus.js';
import { drawKept, noteHidden, noteMe, noteShown, noteTall, noteWords, readHints } from '../boot-hints.js';
import { initWidgets, keepNumbers, lastNumbers, startedUp } from '../components/widgets.js';
import { auth, forgetNumbers } from '../api.js';
import { state } from '../state.js';
import { readStyleCss } from './helpers/read-style-css.js';

const root = document.documentElement;
const OWNER = 'u-sam';

/** A fresh page with this markup, then start-up. */
function load(markup = '') {
  document.head.innerHTML = '';
  document.body.innerHTML = markup;
  drawKept();
}

const style = (id) => document.getElementById(id)?.textContent || '';
const hints = (h) => localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: OWNER, ...h }));

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  root.className = 'has-auth-session';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  localStorage.setItem('kiboto_widgets_config', JSON.stringify({ weatherCity: 'Berlin' }));
});
afterEach(() => {
  vi.useRealTimers();
  root.className = '';
});

describe('start-up (drawKept)', () => {
  it('hides the icons hidden last time and keeps the drive grid at its height', () => {
    hints({ hide: ['vm-desktop-icon'], tall: { 'w-drive-temp-grid': 46 } });
    load();
    expect(style('kiboto-icons-early-style')).toBe('#desktop-icons-container #vm-desktop-icon{display:none}');
    expect(style('kiboto-tall-early-style')).toBe(
      '#w-drive-temp-grid{box-sizing:border-box;height:46px;overflow:hidden}'
    );
  });

  it('uses nothing kept for someone else, for no one, or on the sign-in page', () => {
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: 'u-alex', hide: ['x'], on: ['hw'] }));
    load('<button id="hw-drawer-btn" hidden></button>');
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(true);
    localStorage.removeItem('kiboto_desktop_owner');
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: null, hide: ['x'] }));
    load();
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
    localStorage.setItem('kiboto_desktop_owner', OWNER);
    hints({ hide: ['x'] });
    root.className = '';
    load();
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
    expect(root.classList.contains('kb-booting')).toBe(false);
  });

  it('writes no CSS from a name or a number it does not trust', () => {
    hints({ hide: ['a}body{display:none', 'x;y', 'fine-icon', 3], tall: { 'w-drive-temp-grid': '9px}*{x:1' } });
    load();
    expect(style('kiboto-icons-early-style')).toBe('#desktop-icons-container #fine-icon{display:none}');
    expect(document.getElementById('kiboto-tall-early-style')).toBeNull();
    hints({ hide: 'not a list', tall: { 'w-drive-temp-grid': -4 }, on: 'hw' });
    expect(() => load()).not.toThrow();
    expect(document.getElementById('kiboto-tall-early-style')).toBeNull();
  });

  it('shows the top-bar parts shown last time and hides Kib where it was put away', () => {
    hints({ on: ['hw', 'nokib', 'ups'] });
    load(
      '<button id="hw-drawer-btn" hidden></button><div id="topbar-ups-pill" class="suite-pill hidden"></div>' +
        '<button id="kib-buddy"></button>'
    );
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(false);
    expect(document.getElementById('topbar-ups-pill').classList.contains('hidden')).toBe(false);
    expect(document.getElementById('kib-buddy').hidden).toBe(true);
  });

  it("starts with the machine's case shown last time, and only with one of the page's own three", () => {
    // by the script right behind the picture in index.html, so before the page's own one has loaded
    const html = readFileSync('frontend/index.html', 'utf8');
    const [, tag, script] = html.match(/(<img id="chassis-hero-img"[^>]*>)\s*<script>([\s\S]*?)<\/script>/) || [];
    const shown = () => {
      document.body.innerHTML = tag;
      const own = document.body.appendChild(document.createElement('script'));
      new Function('document', script)(
        Object.create(document, {
          getElementById: { value: (id) => document.querySelector(`#${id}`) },
          currentScript: { value: own },
        })
      );
      expect(document.querySelector('script')).toBeNull();
      return document.querySelector('img').getAttribute('src');
    };
    for (const pic of ['d4', 'd6u', 'd8u']) {
      KibotoEventBus.emit('boot:case', pic);
      expect(shown()).toBe(`img/chassis-${pic}.webp`);
    }
    for (const pic of [undefined, 'generic', '../../api/x', 'd4.webp?x=', ['d4'], 4, { d4: 1 }]) {
      hints({ pic });
      expect(shown()).toBe('img/chassis-d6u.webp');
    }
    hints({ pic: 'd4' });
    localStorage.setItem('kiboto_desktop_owner', 'u-alex'); // kept for someone else
    expect(shown()).toBe('img/chassis-d6u.webp');
    localStorage.setItem('kiboto_boot_hints', '{broken');
    expect(shown()).toBe('img/chassis-d6u.webp');
  });

  it('draws the name and initial kept, and the desktop words in the language kept', () => {
    const page =
      '<header><span id="topbar-user-avatar"><span id="topbar-user-avatar-initial">A</span></span>' +
      '<span id="topbar-user-display-name">—</span><span data-i18n="nav.ai">AI</span></header>' +
      '<div id="desktop-widgets-container"><span data-i18n="widget.storage">Storage pool</span>' +
      '<b data-i18n="has.child"><i>x</i></b></div><p data-i18n="elsewhere">Elsewhere</p>';
    load(page);
    localStorage.setItem('kiboto_language', 'de');
    document.querySelector('[data-i18n="widget.storage"]').textContent = 'Speicherpool';
    noteWords('de');
    noteMe({ n: 'Sam', l: 'S', c: 'teal' });
    load(page);
    expect(document.getElementById('topbar-user-display-name').textContent).toBe('Sam');
    expect(document.getElementById('topbar-user-avatar-initial').textContent).toBe('S');
    expect(document.getElementById('topbar-user-avatar').dataset.avatarColor).toBe('teal');
    expect(document.querySelector('[data-i18n="widget.storage"]').textContent).toBe('Speicherpool');
    expect(document.querySelector('[data-i18n="elsewhere"]').textContent).toBe('Elsewhere'); // not the desktop's
    expect(document.querySelector('[data-i18n="has.child"] i')).not.toBeNull(); // markup inside is left alone
    localStorage.setItem('kiboto_language', 'fr'); // another language now: the page's own words
    load(page);
    expect(document.querySelector('[data-i18n="widget.storage"]').textContent).toBe('Storage pool');
    noteWords('en');
    expect(readHints().words).toBeUndefined();
  });

  it('keeps the words of each language applied (the language event)', () => {
    document.body.innerHTML = '<header><span data-i18n="nav.ai">KI</span></header>';
    window.dispatchEvent(new CustomEvent('kiboto:lang-changed', { detail: { lang: 'de' } }));
    expect(readHints().words).toEqual({ lang: 'de', t: { 'nav.ai': 'KI' } });
  });

  it('asks for a weather place from the first frame only when none is chosen', () => {
    const card =
      '<span id="w-weather-city">Berlin</span><div id="w-weather-body"></div><div id="w-weather-ask" hidden></div>';
    load(card);
    expect(document.getElementById('w-weather-ask').hidden).toBe(true);
    for (const cfg of [{}, { weatherCity: '  ' }, { weatherLat: 1 }]) {
      localStorage.setItem('kiboto_widgets_config', JSON.stringify(cfg));
      load(card);
      expect(document.getElementById('w-weather-ask').hidden).toBe(false);
      expect(document.getElementById('w-weather-body').style.display).toBe('none');
      expect(document.getElementById('w-weather-city').hidden).toBe(true);
    }
    for (const cfg of [{ weatherAuto: true }, { weatherLat: 1, weatherLon: 2 }]) {
      localStorage.setItem('kiboto_widgets_config', JSON.stringify(cfg));
      load(card);
      expect(document.getElementById('w-weather-ask').hidden).toBe(true);
    }
  });

  it('holds animations while a signed-in desktop starts, for 3 s at most', () => {
    vi.useFakeTimers();
    load();
    expect(root.classList.contains('kb-booting')).toBe(true);
    vi.advanceTimersByTime(3000);
    expect(root.classList.contains('kb-booting')).toBe(false);
  });

  it('survives broken stored values', () => {
    localStorage.setItem('kiboto_boot_hints', '{not json');
    localStorage.setItem('kiboto_widgets_config', '{not json');
    expect(() => load()).not.toThrow();
  });
});

describe('boot-hints.js', () => {
  it('keeps the hints for the person this browser holds, and changes them only when they change', () => {
    const set = vi.spyOn(Storage.prototype, 'setItem');
    noteShown('hw', true);
    noteShown('ups', true);
    noteShown('hw', true);
    expect(readHints()).toEqual({ u: OWNER, on: ['hw', 'ups'] });
    expect(set.mock.calls.filter(([k]) => k === 'kiboto_boot_hints')).toHaveLength(2);
    noteShown('hw', false);
    expect(readHints().on).toEqual(['ups']);
    set.mockRestore();
  });

  it('notes the hidden icons and the grid height', () => {
    noteHidden(new Set(['vm-desktop-icon', 'dh-desktop-icon']));
    noteTall('w-drive-temp-grid', 40);
    expect(readHints()).toEqual({
      u: OWNER,
      hide: ['dh-desktop-icon', 'vm-desktop-icon'],
      tall: { 'w-drive-temp-grid': 40 },
    });
  });

  it('hears lazy modules through the event bus', () => {
    KibotoEventBus.emit('boot:shown', { name: 'ups', shown: true });
    KibotoEventBus.emit('boot:tall', { id: 'w-drive-temp-grid', px: 12 });
    KibotoEventBus.emit('boot:me', { n: 'Sam', l: 'S', c: '' });
    expect(readHints()).toMatchObject({
      on: ['ups'],
      tall: { 'w-drive-temp-grid': 12 },
      me: { n: 'Sam', l: 'S', c: '' },
    });
  });

  it('reads nothing kept for someone else, and keeps nothing without an owner', () => {
    noteShown('hw', true);
    localStorage.setItem('kiboto_desktop_owner', 'u-alex');
    expect(readHints()).toEqual({});
    localStorage.removeItem('kiboto_desktop_owner');
    noteShown('ups', true);
    expect(JSON.parse(localStorage.getItem('kiboto_boot_hints')).on).toEqual(['hw']);
  });

  it('carries on when storage refuses', () => {
    const set = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('full');
    });
    expect(() => noteShown('hw', true)).not.toThrow();
    set.mockRestore();
  });
});

describe('the widgets at start-up', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <div id="desktop-widgets-container">
        <div class="desktop-widget" id="widget-system"><span id="w-cpu-val">—</span><div id="w-cpu-bar"></div></div>
      </div>`;
  });

  it('draw the numbers that came before they listened, then let the desktop animate', async () => {
    vi.useFakeTimers();
    root.classList.add('kb-booting');
    state.latestStats = { cpu: { util: 37 } }; // came before the widgets' module loaded
    initWidgets();
    expect(document.getElementById('w-cpu-val').textContent).toContain('37');
    expect(root.classList.contains('kb-booting')).toBe(true); // this frame still draws without animations
    vi.advanceTimersByTime(100); // two frames later
    expect(root.classList.contains('kb-booting')).toBe(false);
    state.latestStats = null;
  });

  it("note the drive grid's drawn height once it changes, and drop the kept one", () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div id="w-drive-temp-grid"></div><span id="w-drive-temp-summary"></span>'
    );
    document.head.insertAdjacentHTML('beforeend', '<style id="kiboto-tall-early-style"></style>');
    const grid = document.getElementById('w-drive-temp-grid');
    Object.defineProperty(grid, 'offsetParent', { get: () => document.body, configurable: true });
    let tall = 58;
    Object.defineProperty(grid, 'offsetHeight', { get: () => tall, configurable: true });
    const said = vi.fn();
    const off = KibotoEventBus.on('boot:tall', said);
    vi.useFakeTimers();
    const send = (stats) => {
      KibotoEventBus.emit('stats:updated', stats);
      vi.advanceTimersByTime(40); // bus RAF + deferred drive-grid height measurement RAF
    };
    initWidgets();
    const disks = { disks: [{ name: 'sda', temp: 31 }] };
    send(disks);
    expect(document.getElementById('kiboto-tall-early-style')).toBeNull();
    expect(grid.querySelectorAll('.drive-temp-cell')).toHaveLength(1);
    send({ ...disks });
    tall = 0;
    send({ disks: [] });
    expect(said.mock.calls.map(([e]) => e)).toEqual([
      { id: 'w-drive-temp-grid', px: 58 },
      { id: 'w-drive-temp-grid', px: 0 },
    ]);
    off();
  });

  it('startedUp does nothing once started', () => {
    const raf = vi.spyOn(globalThis, 'requestAnimationFrame');
    startedUp(root);
    expect(raf).not.toHaveBeenCalled();
    raf.mockRestore();
  });
});

describe('the numbers kept in this tab for a refresh', () => {
  const NUMBERS = { cpu: { util: 21 }, mem: { pct: 40 }, events: [{ secret: 'not kept' }] };

  it('keeps the numbers the widgets read, for the person signed in, every 5 s at most', () => {
    keepNumbers(NUMBERS, 1_000_000);
    expect(JSON.parse(sessionStorage.getItem(`kiboto_last_numbers:${OWNER}`))).toEqual({
      at: 1_000_000,
      s: { cpu: { util: 21 }, mem: { pct: 40 } },
    });
    keepNumbers({ cpu: { util: 99 } }, 1_002_000);
    expect(lastNumbers(1_002_000)).toEqual({ cpu: { util: 21 }, mem: { pct: 40 } });
  });

  it('shows them at most 10 minutes old, and only to the person they were kept for', () => {
    keepNumbers(NUMBERS, 2_000_000);
    expect(lastNumbers(2_000_000 + 10 * 60 * 1000)).not.toBeNull();
    expect(lastNumbers(2_000_000 + 10 * 60 * 1000 + 1)).toBeNull();
    expect(lastNumbers(1_999_999)).toBeNull(); // a clock set back
    document.documentElement.classList.add('is-desktop-locked'); // nothing behind the lock screen
    expect(lastNumbers(2_000_000)).toBeNull();
    document.documentElement.classList.remove('is-desktop-locked');
    expect(lastNumbers(2_000_000)).not.toBeNull();
    localStorage.setItem('kiboto_desktop_owner', 'u-ana'); // a child signed in on this tab
    expect(lastNumbers(2_000_000)).toBeNull();
    localStorage.removeItem('kiboto_desktop_owner');
    expect(lastNumbers(2_000_000)).toBeNull();
    keepNumbers(NUMBERS, 3_000_000); // no one: nothing kept
    expect(Object.keys(sessionStorage).filter((k) => k.startsWith('kiboto_last_numbers'))).toEqual([
      `kiboto_last_numbers:${OWNER}`,
    ]);
  });

  it('are forgotten at sign-in, at sign-out and when the session runs out', () => {
    for (const end of [() => auth.setToken('t'), () => auth.clearToken(), () => forgetNumbers()]) {
      sessionStorage.setItem(`kiboto_last_numbers:${OWNER}`, '{}');
      sessionStorage.setItem('kiboto_last_numbers:u-den', '{}');
      sessionStorage.setItem('kiboto_desktop_locked', '1');
      end();
      expect(Object.keys(sessionStorage)).toEqual(['kiboto_desktop_locked']);
      sessionStorage.clear();
    }
    expect(() => forgetNumbers(/** @type {any} */ (null))).not.toThrow();
  });

  it('are drawn by the widgets when no live numbers are here yet, not dimmed', () => {
    document.body.innerHTML = `
      <div id="desktop-widgets-container">
        <div class="desktop-widget" id="widget-system"><span id="w-cpu-val">—</span><div id="w-cpu-bar"></div></div>
      </div>`;
    state.latestStats = null;
    sessionStorage.setItem(
      `kiboto_last_numbers:${OWNER}`,
      JSON.stringify({ at: Date.now(), s: { cpu: { util: 64 } } })
    );
    initWidgets();
    const cpu = document.getElementById('w-cpu-val');
    expect(cpu.textContent).toContain('64');
    expect(getComputedStyle(cpu).opacity === '' || getComputedStyle(cpu).opacity === '1').toBe(true);
  });
});

// A machine with an NPU and a GPU shows "INTEL GPU" and "D3 sleep" or "Standby" ("Bereitschaft") where
// the first frame has dashes, and one with a UPS "100%": the AI chips widget must be as tall and the
// UPS pill as wide either way, or what is under or beside them moves when the first readings come in
describe('hardware readings at start-up', () => {
  /** Every declaration of rules whose selector list holds exactly this selector, in cascade order. */
  const declared = (css, selector) => {
    const out = {};
    for (const [, sel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      if (!sel.split(',').some((s) => s.trim() === selector)) continue;
      for (const [, prop, value] of body.matchAll(/([\w-]+)\s*:\s*([^;]+)/g)) out[prop] = value.trim();
    }
    return out;
  };
  const css = readStyleCss().replace(/\/\*[\s\S]*?\*\//g, '');

  it('puts the state under the chip name, each on one line, in halves of a fixed width', () => {
    const label = declared(css, '.ai-gauge-label');
    expect(label['flex-direction']).toBe('column');
    expect(label['flex-wrap'] || 'nowrap').toBe('nowrap');
    for (const sel of ['.ai-gauge-chip-name', '.ai-metric-pill']) {
      const one = declared(css, sel);
      expect(one['white-space'], sel).toBe('nowrap');
      expect(one['text-overflow'], sel).toBe('ellipsis');
      expect(one['max-width'], sel).toBe('100%');
    }
    expect(declared(css, '.ai-gauge-column')['min-width']).toBe('0');
  });

  it('keeps the state pills left to right: they hang from their left edge, so a new word only grows them', () => {
    // a browser places a right-to-left box by its right edge: a pill aligned left whose word went from
    // "Standby" to "Compute" counted as a layout shift on every refresh that caught the chip changing
    expect(declared(css, '.ai-gauge-label')['align-items']).toBe('flex-start');
    expect(declared(css, '.ai-metric-pill').direction || 'ltr').toBe('ltr');
  });

  it("keeps the room of the UPS charge in the top bar, so the pills beside it don't move", () => {
    const ups = declared(css, '#topbar-ups-text');
    expect(ups.display).toBe('inline-block');
    expect(ups['min-width']).toBe('5ch');
    expect(ups['font-variant-numeric']).toBe('tabular-nums');
  });

  it('keeps the network rates as wide as the longest the server writes, so the Upload column stays put', () => {
    for (const sel of ['#w-net-rx', '#w-net-tx']) {
      const rate = declared(css, sel);
      expect(rate['min-width'], sel).toBe('12ch');
      expect(rate['font-family'], sel).toBe('var(--font-mono)');
    }
  });

  it("keeps the network dial's rates as wide as the longest one, so the dial's column stays put", () => {
    // the longest rate is four digits with a group mark, a decimal and the unit: "1,023.9 KB/s"
    for (const lang of ['en', 'de', 'fr', 'es', 'zh']) {
      const n = new Intl.NumberFormat(lang, { maximumFractionDigits: 1 }).format(1023.9);
      expect(`${n} KB/s`.length, lang).toBeLessThanOrEqual(12);
    }
    for (const sel of ['#w-net-dial-rx', '#w-net-dial-tx']) expect(declared(css, sel)['min-width'], sel).toBe('12ch');
  });
});
