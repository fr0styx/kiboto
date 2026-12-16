// Instant refresh (reload-a): a refresh draws the desktop as it was left. The head script of
// index.html puts what boot-hints.js kept (icon places, hidden icons, top-bar buttons, the drive
// grid's height) in before the first paint, only for the person this browser holds; the widgets draw
// the numbers that came before they listened; nothing animates until the first numbers are drawn.
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { KibotoEventBus } from '../event-bus.js';
import { noteIcons, noteShown, noteTall, readHints } from '../boot-hints.js';
import { initWidgets, startedUp } from '../components/widgets.js';
import { state } from '../state.js';

const INDEX = fs.readFileSync(path.resolve(__dirname, '../../index.html'), 'utf8');
const EARLY = /** @type {RegExpMatchArray} */ (INDEX.match(/<script>([\s\S]*?)<\/script>/))[1];
const root = document.documentElement;
const OWNER = 'u-sam';

/** Runs the head script as a fresh page would, then lets the parser "make" the given markup. */
async function load(markup = '') {
  document.head.innerHTML = '';
  document.body.innerHTML = '';
  new Function(EARLY)();
  document.body.innerHTML = markup;
  await Promise.resolve(); // mutation observers run before the browser paints
}

const style = (id) => document.getElementById(id)?.textContent || '';

beforeEach(() => {
  localStorage.clear();
  root.className = 'has-auth-session';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  localStorage.setItem('kiboto_widgets_config', JSON.stringify({ weatherCity: 'Berlin' }));
});
afterEach(() => {
  vi.useRealTimers();
  root.className = '';
});

describe('the head script', () => {
  const hints = (h) => localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: OWNER, ...h }));
  const size = { w: window.innerWidth, h: window.innerHeight };

  it('puts the icons where they were drawn, and hides the ones hidden, before the first paint', async () => {
    hints({ ...size, at: { 'fm-desktop-icon': [180, 77] }, hide: ['vm-desktop-icon'] });
    await load();
    expect(style('kiboto-icons-early-style')).toBe(
      '#desktop-icons-container #fm-desktop-icon{left:180px;top:77px}' +
        '#desktop-icons-container #vm-desktop-icon{display:none}'
    );
  });

  it('keeps the places only for the same window size; the hidden icons stay hidden', async () => {
    hints({ w: size.w + 1, h: size.h, at: { 'fm-desktop-icon': [180, 77] }, hide: ['vm-desktop-icon'] });
    await load();
    expect(style('kiboto-icons-early-style')).toBe('#desktop-icons-container #vm-desktop-icon{display:none}');
  });

  it('uses nothing kept for someone else, or for no one', async () => {
    localStorage.setItem(
      'kiboto_boot_hints',
      JSON.stringify({ u: 'u-alex', ...size, at: { 'fm-desktop-icon': [1, 2] }, on: ['hw'] })
    );
    await load('<button id="hw-drawer-btn" hidden></button>');
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(true);
    localStorage.removeItem('kiboto_desktop_owner');
    localStorage.setItem('kiboto_boot_hints', JSON.stringify({ u: null, at: { x: [1, 2] } }));
    await load();
    expect(document.getElementById('kiboto-icons-early-style')).toBeNull();
  });

  it('writes no CSS from a name or a number it does not trust', async () => {
    hints({
      ...size,
      at: { 'a}body{display:none': [1, 2], 'ok-icon': ['3px}body{color:red', 4] },
      hide: ['x;y', 'fine-icon'],
      tall: { 'w-drive-temp-grid': '9px}*{x:1', 'b{': 2 },
      on: ['h w', 'hw'],
    });
    await load();
    expect(style('kiboto-icons-early-style')).toBe(
      '#desktop-icons-container #ok-icon{left:NaNpx;top:4px}#desktop-icons-container #fine-icon{display:none}'
    );
    expect(style('kiboto-tall-early-style')).toBe(
      '#w-drive-temp-grid{box-sizing:border-box;height:NaNpx;overflow:hidden}'
    );
  });

  it('keeps the drive grid at the height it was drawn', async () => {
    hints({ tall: { 'w-drive-temp-grid': 46 } });
    await load();
    expect(style('kiboto-tall-early-style')).toBe(
      '#w-drive-temp-grid{box-sizing:border-box;height:46px;overflow:hidden}'
    );
  });

  it('shows the top-bar parts shown last time, and hides Kib where it was put away, as the parser makes them', async () => {
    hints({ on: ['hw', 'nokib', 'ups'] });
    await load(
      '<button id="hw-drawer-btn" hidden></button><div id="topbar-ups-pill" class="suite-pill hidden"></div>' +
        '<button id="kib-buddy"></button>'
    );
    expect(document.getElementById('hw-drawer-btn').hidden).toBe(false);
    expect(document.getElementById('topbar-ups-pill').classList.contains('hidden')).toBe(false);
    expect(document.getElementById('kib-buddy').hidden).toBe(true);
  });

  it('asks for a weather place from the first frame only when none is chosen', async () => {
    const card =
      '<span id="w-weather-city">Berlin</span><div id="w-weather-body"></div><div id="w-weather-ask" hidden></div>';
    await load(card);
    expect(document.getElementById('w-weather-ask').hidden).toBe(true);
    for (const cfg of [{}, { weatherCity: '  ' }, { weatherLat: 1 }]) {
      localStorage.setItem('kiboto_widgets_config', JSON.stringify(cfg));
      await load(card);
      expect(document.getElementById('w-weather-ask').hidden).toBe(false);
      expect(document.getElementById('w-weather-body').style.display).toBe('none');
      expect(document.getElementById('w-weather-city').hidden).toBe(true);
    }
    for (const cfg of [{ weatherAuto: true }, { weatherLat: 1, weatherLon: 2 }]) {
      localStorage.setItem('kiboto_widgets_config', JSON.stringify(cfg));
      await load(card);
      expect(document.getElementById('w-weather-ask').hidden).toBe(true);
    }
  });

  it('holds animations while a signed-in desktop starts, for 3 s at most', async () => {
    vi.useFakeTimers();
    await load();
    expect(root.classList.contains('kb-booting')).toBe(true);
    vi.advanceTimersByTime(3000);
    expect(root.classList.contains('kb-booting')).toBe(false);
    root.className = '';
    await load();
    expect(root.classList.contains('kb-booting')).toBe(false);
  });

  it('survives broken stored values', async () => {
    localStorage.setItem('kiboto_boot_hints', '{not json');
    localStorage.setItem('kiboto_widgets_config', 'null');
    await expect(load()).resolves.toBeUndefined();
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

  it('notes icon places with the window size, the hidden icons and the grid height', () => {
    noteIcons({ 'fm-desktop-icon': [24, 77] }, new Set(['vm-desktop-icon', 'dh-desktop-icon']));
    noteTall('w-drive-temp-grid', 40);
    expect(readHints()).toEqual({
      u: OWNER,
      w: window.innerWidth,
      h: window.innerHeight,
      at: { 'fm-desktop-icon': [24, 77] },
      hide: ['dh-desktop-icon', 'vm-desktop-icon'],
      tall: { 'w-drive-temp-grid': 40 },
    });
  });

  it('hears lazy modules through the event bus', () => {
    KibotoEventBus.emit('boot:shown', { name: 'ups', shown: true });
    KibotoEventBus.emit('boot:tall', { id: 'w-drive-temp-grid', px: 12 });
    expect(readHints()).toMatchObject({ on: ['ups'], tall: { 'w-drive-temp-grid': 12 } });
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
      vi.advanceTimersByTime(20); // the bus sends the numbers on the next frame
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
