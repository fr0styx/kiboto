// A hard refresh with windows open changes nothing (Desktop Refresh PR 6): the first-frame shells
// draw the title bar the window drew, focus goes back to the window that had it, and the Apps list
// does not move the group under it when it arrives.
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { TAB_SESSION_KEY, clearAllWindowShells, drawWindowShells, finishWindowHydrating } from '../boot-hints.js';
import { DockManager, saveOpenWindowsState, setWindowRestorationComplete } from '../components/dock.js';
import { windowSession } from '../components/dock/window-state.js';
import { installWindowFocus } from '../window-focus.js';
import {
  initContainersManager,
  openContainersManager,
  stopCwAutoRefresh,
  _resetCwAutoRefreshForTesting,
} from '../components/containers-manager.js';
import { api } from '../api.js';

const OWNER = 'u-owner-6';
const root = document.documentElement;
const STYLES = join(process.cwd(), 'frontend', 'src', 'styles');
const FOLDER_D = 'M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z';

const FM_FACE = {
  cls: 'os-window file-manager-window fm-at-home-win',
  parts: [
    {
      svg: 1,
      cls: '',
      attrs: { viewBox: '0 0 24 24', width: '14', height: '14', fill: 'none', stroke: 'currentColor' },
      href: '',
      d: [FOLDER_D],
    },
    { cls: 'fm-title-main', text: 'Files' },
    { cls: 'fm-title-folder fmx-xs', text: '— Home' },
  ],
  focus: -1,
};

function session(windows, focusedId) {
  return {
    v: 3,
    tabId: 'tab-6',
    whoId: OWNER,
    viewport: { w: 1440, h: 900 },
    openApps: Object.keys(windows),
    zOrder: Object.keys(windows),
    focusedId,
    windows,
  };
}

const rec = (id, extra = {}) => ({
  id,
  appId: id,
  title: id,
  icon: '#i-storage',
  chrome: id === 'management' ? 'mgmt' : 'std',
  preferredRect: { left: 40, top: 80, width: 600, height: 400 },
  snapped: '',
  maximized: false,
  minimized: false,
  ...extra,
});

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  document.body.innerHTML = '';
  root.className = 'has-auth-session';
  localStorage.setItem('kiboto_desktop_owner', OWNER);
  Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true, writable: true });
  Object.defineProperty(window, 'innerHeight', { value: 900, configurable: true, writable: true });
  window.matchMedia = vi.fn().mockImplementation((query) => ({
    matches: false,
    media: query,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  DockManager.windows = {};
  DockManager.activeId = null;
});

afterEach(() => {
  clearAllWindowShells();
  finishWindowHydrating();
  vi.restoreAllMocks();
});

describe('the first-frame shell draws the title bar the window drew', () => {
  it('File Explorer: its folder icon, "Files — Home" and its own class, not the dock icon', () => {
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(session({ fm: rec('fm', { face: FM_FACE }) }, 'fm')));
    expect(drawWindowShells()).toBe(1);
    const shell = document.querySelector('.kb-window-shell[data-window-id="fm"]');
    expect(shell.classList.contains('file-manager-window')).toBe(true);
    expect(shell.classList.contains('kb-window-shell')).toBe(true);
    const title = shell.querySelector('.os-window-title');
    const svg = title.querySelector('svg');
    expect(svg.getAttribute('width')).toBe('14');
    expect(svg.querySelector('use')).toBeNull();
    expect(svg.querySelector('path').getAttribute('d')).toBe(FOLDER_D);
    const spans = [...title.querySelectorAll('span')];
    expect(spans.map((s) => s.className)).toEqual(['fm-title-main', 'fm-title-folder fmx-xs']);
    expect(spans.map((s) => s.textContent)).toEqual(['Files', '— Home']);
    expect(shell.querySelector('.kb-shell-focus')).toBeNull();
  });

  it('Settings: its page icon, the words of its bar and the focus ring on the control that had focus', () => {
    const face = {
      cls: 'smart-modal-window management-window',
      parts: [
        { svg: 1, cls: 'ic mgmt-title-ic', href: '#i-sliders' },
        { cls: '', text: 'Look' },
      ],
      focus: 0,
    };
    sessionStorage.setItem(
      TAB_SESSION_KEY,
      JSON.stringify(session({ management: rec('management', { face }) }, 'management'))
    );
    drawWindowShells();
    const shell = document.querySelector('.kb-window-shell[data-window-id="management"]');
    // its own look stays the shell's (no modal classes on a placeholder)
    expect(shell.classList.contains('smart-modal-window')).toBe(false);
    expect(shell.querySelector('.os-window-title').classList.contains('mgmt-header-title')).toBe(true);
    expect(shell.querySelector('use').getAttribute('href')).toBe('#i-sliders');
    expect(shell.querySelector('.os-window-title span').textContent).toBe('Look');
    expect(shell.querySelector('.min-btn').classList.contains('kb-shell-focus')).toBe(true);
    expect(shell.querySelector('.close-btn').classList.contains('kb-shell-focus')).toBe(false);
  });

  it('checks the stored face again: odd class names, paths, icons and attributes are left out', () => {
    const face = {
      cls: 'ok-class bad"class <x>',
      parts: [
        { svg: 1, cls: 'ic', href: 'javascript:alert(1)', attrs: {} },
        { svg: 1, cls: 'ic', attrs: { width: '14"><script>', viewBox: '0 0 24 24' }, d: ['M0 0"/><script>', 'M1 1h2'] },
        { cls: 'a b<c', text: 'Name' },
      ],
      focus: 'x',
    };
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(session({ notes: rec('notes', { face }) }, 'notes')));
    drawWindowShells();
    const shell = document.querySelector('.kb-window-shell[data-window-id="notes"]');
    expect(shell.classList.contains('ok-class')).toBe(true);
    expect([...shell.classList].some((c) => /["<>]/.test(c))).toBe(false);
    const svgs = shell.querySelectorAll('.os-window-title svg');
    expect(svgs.length).toBe(1); // the script address drew nothing
    expect(svgs[0].hasAttribute('width')).toBe(false);
    expect(svgs[0].getAttribute('viewBox')).toBe('0 0 24 24');
    expect([...svgs[0].querySelectorAll('path')].map((p) => p.getAttribute('d'))).toEqual(['M1 1h2']);
    expect(shell.querySelector('.os-window-title span').className).toBe('a');
    expect(shell.querySelector('.kb-shell-focus')).toBeNull();
  });

  it('a record without a face keeps the dock icon and name', () => {
    sessionStorage.setItem(TAB_SESSION_KEY, JSON.stringify(session({ fm: rec('fm', { title: 'Files' }) }, 'fm')));
    drawWindowShells();
    const shell = document.querySelector('.kb-window-shell[data-window-id="fm"]');
    expect(shell.querySelector('svg').getAttribute('class')).toBe('ic');
    expect(shell.querySelector('use').getAttribute('href')).toBe('#i-storage');
    expect(shell.querySelector('.os-window-title span').textContent).toBe('Files');
  });

  it('the session keeps the face of each open window', () => {
    document.body.innerHTML = `<div id="file-manager-window" class="os-window file-manager-window open active-window">
      <div class="os-window-header"><div class="os-window-title">
        <svg viewBox="0 0 24 24" width="14" height="14" stroke="currentColor"><path d="${FOLDER_D}"></path></svg>
        <span class="fm-title-main">Files</span><span class="fm-title-folder fmx-xs">— Home</span><span hidden>x</span>
      </div><div class="os-window-controls"><button class="win-btn min-btn"></button><button class="win-btn max-btn"></button></div></div>
    </div>`;
    const el = document.getElementById('file-manager-window');
    DockManager.windows.fm = { el, title: 'Files', icon: '#i-storage', minimized: false, closed: false };
    setWindowRestorationComplete(true);
    saveOpenWindowsState();
    const face = windowSession.readTabSession()?.windows?.fm?.face;
    expect(face.cls).toBe('os-window file-manager-window'); // not its state (open, active-window)
    expect(face.parts.map((p) => p.text || '')).toEqual(['', 'Files', '— Home']);
    expect(face.parts[0]).toMatchObject({ svg: 1, href: '', d: [FOLDER_D] });
    expect(face.parts[0].attrs).toMatchObject({ width: '14', stroke: 'currentColor' });
    expect(face.focus).toBe(-1);
  });

  it('first-load CSS draws the shell focus ring and File Explorer folder as the window does', () => {
    const markup = readFileSync(join(STYLES, '65-index-markup.css'), 'utf8');
    expect(markup).toContain('.kb-window-shell .os-window-title > .fmx-xs');
    expect(readFileSync(join(STYLES, '25-mobile-ergonomics.css'), 'utf8')).toContain(
      '.win-btn:focus-visible,\n.kb-window-shell .win-btn.kb-shell-focus,'
    );
  });
});

describe('focus while a refresh brings the windows back', () => {
  function dockWith(phase, ses) {
    document.body.innerHTML = ['fm', 'management', 'containers']
      .map(
        (id) =>
          `<div id="${id}" class="os-window"><div class="os-window-body"><button id="${id}-b">b</button></div></div>`
      )
      .join('');
    const dock = {
      windows: {},
      windowSession: { phase, readTabSession: () => ses, canonicalWindowId: (x) => x },
      restore(id) {
        this.windows[id] = { el: document.getElementById(id), minimized: false, closed: false };
      },
    };
    installWindowFocus(dock);
    return dock;
  }
  const frame = () => new Promise((r) => setTimeout(r, 40));
  const ses = { focusedId: 'management', windows: { fm: {}, management: {} } };

  it('goes to the window that had it, not to each one brought back', async () => {
    const dock = dockWith('HYDRATING', ses);
    dock.restore('fm');
    await frame();
    expect(document.activeElement?.id).not.toBe('fm-b');
    dock.restore('management');
    await frame();
    expect(document.activeElement?.id).toBe('management-b');
  });

  it('a window the address opens takes focus as before', async () => {
    const dock = dockWith('HYDRATING', ses);
    dock.restore('containers');
    await frame();
    expect(document.activeElement?.id).toBe('containers-b');
  });

  it('once settled, every window that opens takes focus', async () => {
    const dock = dockWith('SETTLED', ses);
    dock.restore('fm');
    await frame();
    expect(document.activeElement?.id).toBe('fm-b');
  });
});

describe('Apps: the group under the list waits for the list', () => {
  beforeEach(() => {
    window._containersManagerInitialized = false;
    window.DockManager = DockManager;
    globalThis.kibotoUser = { username: 'admin', is_admin: true, role_id: 'admin', scopes: ['*'] };
    _resetCwAutoRefreshForTesting();
  });
  afterEach(() => {
    stopCwAutoRefresh();
    _resetCwAutoRefreshForTesting();
    delete globalThis.kibotoUser;
  });

  it('"For the family" shows once the list is drawn, and the sentence is whole in its title', async () => {
    let answer;
    const list = new Promise((r) => (answer = r));
    vi.spyOn(api, 'get').mockImplementation((url) =>
      url === '/api/docker/containers'
        ? list
        : Promise.resolve(url === '/api/docker/status' ? { available: false, answering: false } : {})
    );
    initContainersManager();
    openContainersManager();
    const family = document.getElementById('apps-family');
    expect(family.hidden).toBe(true);
    answer([]);
    await vi.waitFor(() => expect(family.hidden).toBe(false));
    const said = document.getElementById('cw-stat-daemon');
    expect(said.title).toBe(said.textContent);
    expect(said.textContent.length).toBeGreaterThan(0);
  });
});

describe('a dragged window keeps the size its style gives it', () => {
  it('the cap lifted for a snapped window is not lifted by data-snapped=""', () => {
    for (const f of [
      'notes-lazy',
      'docs-lazy',
      'editor-lazy',
      'terminal-lazy',
      'monitor-lazy',
      'contacts-lazy',
      'papers-lazy',
      'security-lazy',
      'sync-lazy',
      '52-jobs-centre',
    ]) {
      const css = readFileSync(join(STYLES, `${f}.css`), 'utf8');
      expect(css, f).toMatch(/\[data-snapped\]:not\(\[data-snapped=''\]\)/);
      expect(css, f).not.toMatch(/-window\[data-snapped\] \{/);
    }
    expect(readFileSync(join(STYLES, '14-tablet-overlay.css'), 'utf8')).toContain(
      ".os-window:not(.maximized)[data-snapped='']"
    );
  });
});
