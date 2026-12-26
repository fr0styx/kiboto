import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const SRC = resolve(__dirname, '..');
const readSrc = (rel) => readFileSync(resolve(SRC, rel), 'utf8');

describe('UX Wave 2 Pod D: scroll content-visibility: auto CSS invariants', () => {
  const TARGET_SHEETS = [
    'styles/contacts-lazy.css',
    'styles/notes-lazy.css',
    'styles/papers-lazy.css',
    'styles/docs-lazy.css',
    'styles/photos-app-lazy.css',
    'styles/calendar-app-lazy.css',
    'styles/sync-lazy.css',
    'styles/drive-health-lazy.css',
    'styles/containers-lazy.css',
    'styles/jobs-app-lazy.css',
    'styles/vm-lazy.css',
    'styles/notif-lazy.css',
    'styles/fm-shared-lazy.css',
  ];

  it('rolls out content-visibility: auto with contain-intrinsic-size and @supports fallback across all 13 app stylesheets', () => {
    for (const rel of TARGET_SHEETS) {
      const css = readSrc(rel);
      expect(css, `${rel} missing content-visibility: auto`).toMatch(/content-visibility:\s*auto\s*;/);
      expect(css, `${rel} missing contain-intrinsic-size`).toMatch(/contain-intrinsic-size:\s*auto\s+\d+px\s*;/);
      expect(css, `${rel} missing @supports fallback`).toMatch(
        /@supports\s+not\s*\(\s*content-visibility:\s*auto\s*\)/
      );
      expect(css, `${rel} fallback missing contain: layout style paint`).toMatch(
        /contain:\s*layout\s+style\s+paint\s*;/
      );
    }
  });

  it('never applies content-visibility: auto to a selector that uses position: fixed and exempts open row dropdown menus', () => {
    for (const rel of TARGET_SHEETS) {
      const css = readSrc(rel);
      const blocks = css.match(/[^{}]+\{[^{}]*\}/g) || [];
      const cvSelectors = new Set();
      const fixedSelectors = new Set();
      for (const block of blocks) {
        const idx = block.indexOf('{');
        const selPart = block.slice(0, idx);
        const body = block.slice(idx + 1);
        const sels = selPart
          .split(',')
          .map((s) => s.trim())
          .filter(Boolean);
        if (/content-visibility:\s*auto\s*;/.test(body)) {
          for (const s of sels) cvSelectors.add(s);
        }
        if (/position:\s*fixed\s*;/.test(body)) {
          for (const s of sels) fixedSelectors.add(s);
        }
      }
      for (const s of cvSelectors) {
        expect(fixedSelectors.has(s), `${rel}: ${s} must not mix content-visibility: auto with position: fixed`).toBe(
          false
        );
      }
    }

    // Rows/cards hosting absolute overflow menus must opt back to content-visibility: visible while open
    expect(readSrc('styles/fm-shared-lazy.css')).toMatch(
      /\.fmsb-row:has\(\.fmsb-menu\)\s*\{[^}]*content-visibility:\s*visible/
    );
    expect(readSrc('styles/sync-lazy.css')).toMatch(
      /\.sy-pair-row:has\(details\[open\]\)\s*\{[^}]*content-visibility:\s*visible/
    );
    expect(readSrc('styles/vm-lazy.css')).toMatch(
      /\.vmx-card:has\(\.vmx-menu:not\(\[hidden\]\)\)[^}]*content-visibility:\s*visible/
    );
  });
});

describe('UX Wave 2 Pod D: async image decoding across built-in app templates', () => {
  const TEMPLATE_FILES = [
    'components/catalog-view.js',
    'components/docs-app/docs-app.js',
    'components/file-preview-modal.js',
    'components/fm-conflict-dialog.js',
    'components/immich-settings.js',
    'components/lcd-splash-card.js',
    'components/management/kib-answer.js',
    'components/management/kib-find.js',
    'components/my-profile-dialog.js',
    'components/notes-app/notes-app.js',
    'components/vm/card.js',
    'components/vm/page-overview.js',
    'components/wallpaper-pane.js',
  ];

  it('adds decoding="async" to every rendered <img> template in touched built-in apps', () => {
    for (const rel of TEMPLATE_FILES) {
      const code = readSrc(rel);
      const imgs = code.match(/<img\b[\s\S]*?>/g) || [];
      expect(imgs.length, `${rel} should contain at least one <img>`).toBeGreaterThan(0);
      for (const tag of imgs) {
        expect(tag, `${rel}: missing decoding="async" on ${tag}`).toMatch(/decoding="async"/);
      }
    }
    const settingsSrc = readSrc('components/settings.js');
    expect(settingsSrc).toMatch(/art\.decoding\s*=\s*'async'/);
    expect(settingsSrc).toMatch(/art\.loading\s*=\s*'lazy'/);
  });
});

describe('UX Wave 2 Pod D: debounced app search/input, RAF scroll, and ResizeObserver cleanup', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = '';
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('debounces rapid search input in app-page-logs and cancels pending timers on dispose()', async () => {
    const { mountLogs } = await import('../components/app-page-logs.js');
    const panel = document.createElement('div');
    document.body.appendChild(panel);
    const read = vi.fn(async () => ({
      lines: [
        { ts: '2026-12-02T11:50:00Z', msg: 'alpha boot' },
        { ts: '2026-12-02T11:51:00Z', msg: 'beta checkpoint' },
        { ts: '2026-12-02T11:52:00Z', msg: 'gamma ready' },
      ],
    }));
    const ctl = mountLogs(panel, [{ id: 'c1', name: 'web' }], {
      fetchLines: read,
      source: vi.fn(),
      now: () => Date.parse('2026-12-02T12:00:00Z'),
    });
    await vi.advanceTimersByTimeAsync(1);
    expect(panel.querySelectorAll('.apl-entry')).toHaveLength(3);

    const find = /** @type {HTMLInputElement} */ (panel.querySelector('[data-apl-find]'));
    // Rapid keystrokes must not synchronously thrash the DOM before debounce expires
    find.value = 'c';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    find.value = 'ch';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    find.value = 'checkpoint';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(panel.querySelectorAll('.apl-entry')).toHaveLength(3);

    vi.advanceTimersByTime(110);
    expect(panel.querySelectorAll('.apl-entry')).toHaveLength(1);

    // Clearing restores immediately without waiting for debounce
    find.value = '';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    expect(panel.querySelectorAll('.apl-entry')).toHaveLength(3);

    // Dispose cancels pending search timer cleanly
    find.value = 'gamma';
    find.dispatchEvent(new Event('input', { bubbles: true }));
    ctl.dispose();
    vi.advanceTimersByTime(200);
    expect(panel.querySelectorAll('.apl-entry')).toHaveLength(3);
  });

  it('debounces history search and RAF-throttles + disconnects ResizeObserver in events.js', async () => {
    const { initEvents, renderEventLog, disconnectSizer } = await import('../components/events.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const { state } = await import('../state.js');

    let roCb = null;
    const disconnect = vi.fn();
    const observe = vi.fn();
    vi.stubGlobal(
      'ResizeObserver',
      class {
        constructor(cb) {
          roCb = cb;
        }
        observe(...args) {
          observe(...args);
        }
        disconnect() {
          disconnect();
        }
      }
    );

    const rafQueue = [];
    const rafSpy = vi.fn((fn) => {
      rafQueue.push(fn);
      return rafQueue.length;
    });
    const cancelSpy = vi.fn();
    vi.stubGlobal('requestAnimationFrame', rafSpy);
    vi.stubGlobal('cancelAnimationFrame', cancelSpy);

    document.body.innerHTML = `<div id="box" style="overflow-y:auto"><div id="events-list"></div></div>`;
    const box = document.getElementById('box');
    const list = document.getElementById('events-list');
    Object.defineProperty(box, 'clientHeight', { configurable: true, value: 800 });
    Object.defineProperty(box, 'scrollTop', { configurable: true, value: 0 });
    Object.defineProperty(list, 'offsetParent', { configurable: true, value: box });
    box.getBoundingClientRect = () =>
      /** @type {any} */ ({ top: 40, bottom: 840, height: 800, left: 0, right: 0, width: 0, x: 0, y: 40 });
    list.getBoundingClientRect = () =>
      /** @type {any} */ ({ top: 140, bottom: 140, height: 0, left: 0, right: 0, width: 0, x: 0, y: 140 });

    const nowSec = Math.floor(Date.now() / 1000);
    state.latestStats = {
      events: [
        { id: 1, ts: nowSec, title: 'Backup done', message: 'Nightly archive ok', level: 'success' },
        { id: 2, ts: nowSec - 10, title: 'Drive warm', message: 'Disk temp elevated', level: 'warning' },
      ],
    };

    initEvents();
    renderEventLog(state.latestStats.events);
    expect(list.querySelectorAll('.history-entry')).toHaveLength(2);

    // Search input is debounced
    const search = /** @type {HTMLInputElement} */ (document.querySelector('.history-search'));
    search.value = 'backup';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    expect(list.querySelectorAll('.history-entry')).toHaveLength(2);
    vi.advanceTimersByTime(110);
    expect(list.querySelectorAll('.history-entry')).toHaveLength(1);

    // Clear restores immediately
    search.value = '';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    expect(list.querySelectorAll('.history-entry')).toHaveLength(2);

    // Multiple ResizeObserver fires coalesce into a single RAF callback
    expect(roCb).toBeTypeOf('function');
    rafSpy.mockClear();
    rafQueue.length = 0;
    roCb();
    roCb();
    roCb();
    expect(rafSpy).toHaveBeenCalledTimes(1);
    rafQueue.shift()();
    expect(list.style.maxHeight).toMatch(/^\d+px$/);

    // Closing the management window disconnects ResizeObserver
    KibotoEventBus.emit('window:state-changed', { id: 'management', action: 'close' });
    expect(disconnect).toHaveBeenCalledTimes(1);
    disconnectSizer();
  });

  it('debounces settings-search input and flushes immediately on Enter', async () => {
    const { attachSettingsSearch } = await import('../components/settings-search/settings-search.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    KibotoEventBus.emit('session:user', { username: 'ana', scopes: ['*'] });
    window.openManagementWindow = vi.fn();

    document.body.innerHTML = `<input id="ss-q"><div id="ss-h"></div>`;
    const input = /** @type {HTMLInputElement} */ (document.getElementById('ss-q'));
    const host = /** @type {HTMLElement} */ (document.getElementById('ss-h'));
    const shown = vi.fn();
    attachSettingsSearch(input, host, { onShow: shown });

    input.value = 'd';
    input.dispatchEvent(new Event('input'));
    input.value = 'do';
    input.dispatchEvent(new Event('input'));
    input.value = 'dock';
    input.dispatchEvent(new Event('input'));
    expect(shown).not.toHaveBeenCalled();

    vi.advanceTimersByTime(110);
    expect(shown).toHaveBeenCalledTimes(1);
    expect(shown).toHaveBeenLastCalledWith(true);

    // Empty query clears immediately
    input.value = '';
    input.dispatchEvent(new Event('input'));
    expect(shown).toHaveBeenLastCalledWith(false);

    // Enter flushes pending search immediately without waiting 100ms
    input.value = 'firewall';
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    expect(window.openManagementWindow).toHaveBeenCalled();
  });

  it('verifies editor-app uses dirty-only header updates, 8 KB threshold, debounced drafts, and passive RAF scroll', () => {
    const code = readSrc('components/editor-app/editor-app.js');
    expect(code).toMatch(/const LARGE_FILE_CHARS\s*=\s*8\s*\*\s*1024\s*;/);
    expect(code).toMatch(/const EDITOR_DRAFT_DEBOUNCE_MS\s*=\s*450\s*;/);
    expect(code).toMatch(/if\s*\(tab\.dirty\s*!==\s*wasDirty\)\s*\{\s*renderTabs\(\);\s*renderHeaderActions\(tab\);/);
    expect(code).toMatch(
      /ta\.addEventListener\(\s*'scroll'[\s\S]*?requestAnimationFrame[\s\S]*?\{\s*passive:\s*true\s*\}\s*\)/
    );
  });

  it('verifies docs-app find input performs a single computeFindMatches scan per sync', () => {
    const code = readSrc('components/docs-app/docs-app.js');
    expect(code).toMatch(/function updateFindCountDom\(precomputed = null\)/);
    expect(code).toMatch(
      /const syncFindUi = \(\) => \{\s*const matches = computeFindMatches\(\);\s*updateFindCountDom\(matches\);/
    );
  });
});
