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
      expect(css, `${rel} fallback missing contain: layout style`).toMatch(
        /contain:\s*layout\s+style(?:\s+paint)?\s*;/
      );
    }
  });

  it('never applies content-visibility: auto to position: fixed, protects timeline dots, focus rings, and open dropdown menus', () => {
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

    // notes-lazy.css: .nt-rev-card (not .nt-rev-item) gets content-visibility: auto so ::before timeline dot is never clipped
    const notesCss = readSrc('styles/notes-lazy.css');
    expect(notesCss).toMatch(/\.nt-rev-card\s*\{\s*content-visibility:\s*auto/);
    expect(notesCss).not.toMatch(/\.nt-rev-item\s*\{\s*content-visibility:\s*auto/);

    // notif-lazy.css: desktop .ncx-card as well as .ncx-card-wrap gets content-visibility: auto
    expect(readSrc('styles/notif-lazy.css')).toMatch(/\.ncx-card\s*\{\s*content-visibility:\s*auto/);

    // Rows/cards hosting absolute overflow menus opt back to content-visibility: visible while open AND omit paint containment in @supports fallback
    const fmSharedCss = readSrc('styles/fm-shared-lazy.css');
    expect(fmSharedCss).toMatch(/\.fmsb-row:has\(\.fmsb-menu\)\s*\{[^}]*content-visibility:\s*visible/);
    expect(fmSharedCss).toMatch(/\.fmsb-row\s*\{\s*contain:\s*layout\s+style\s*;/);

    const syncCss = readSrc('styles/sync-lazy.css');
    expect(syncCss).toMatch(/\.sy-pair-row:has\(details\[open\]\)\s*\{[^}]*content-visibility:\s*visible/);
    expect(syncCss).toMatch(/\.sy-pair-row\s*\{\s*contain:\s*layout\s+style\s*;/);

    const vmCss = readSrc('styles/vm-lazy.css');
    expect(vmCss).not.toMatch(/\.vmx-card\s*\{\s*content-visibility:\s*auto/);
    expect(vmCss).toMatch(/\.vmdi-row:has\(\.vmx-menu:not\(\[hidden\]\)\)[^}]*content-visibility:\s*visible/);
    expect(vmCss).toMatch(/\.vmdi-row,\s*\.vmba-row\s*\{\s*contain:\s*layout\s+style\s*;/);

    // Focus-ring & hover-lift exemptions on docs-lazy.css and papers-lazy.css
    const docsCss = readSrc('styles/docs-lazy.css');
    expect(docsCss).toMatch(/\.docapp-tile-card:focus-within[^}]*content-visibility:\s*visible/);
    expect(docsCss).toMatch(/\.docapp-tile-card,\s*\.docapp-recent-item\s*\{\s*contain:\s*layout\s+style\s*;/);

    const papersCss = readSrc('styles/papers-lazy.css');
    expect(papersCss).toMatch(/\.ppr-grid-item:focus-within[^}]*content-visibility:\s*visible/);
    expect(papersCss).toMatch(/\.ppr-grid-item,\s*\.ppr-saved-row\s*\{\s*contain:\s*layout\s+style\s*;/);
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

describe('UX Wave 2 Pod D: debounced app search/input, pagehide draft flush, and ResizeObserver lifecycle', () => {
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

  it('debounces history search, RAF-throttles ResizeObserver, disconnects on unregister/minimize, and re-attaches in renderEventLog()', async () => {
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

    // DockManager 'unregister' disconnects ResizeObserver
    KibotoEventBus.emit('window:state-changed', { id: 'management', action: 'unregister' });
    expect(disconnect).toHaveBeenCalledTimes(1);

    // Re-rendering the visible event log re-attaches ResizeObserver even when hash is unchanged
    const observeBefore = observe.mock.calls.length;
    renderEventLog(state.latestStats.events);
    expect(observe.mock.calls.length).toBeGreaterThan(observeBefore);

    // DockManager 'minimize' also disconnects ResizeObserver
    KibotoEventBus.emit('window:state-changed', { id: 'management', action: 'minimize' });
    expect(disconnect).toHaveBeenCalledTimes(2);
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

  it('keeps #ed-highlight synchronous for >8 KB files and flushes pending editor drafts immediately on pagehide', async () => {
    const { api } = await import('../api.js');
    const { KibotoEventBus } = await import('../event-bus.js');
    const edMod = await import('../components/editor-app/editor-app.js');
    KibotoEventBus.emit('session:user', { username: 'alice', scopes: ['*'] });
    edMod._resetEditorForTesting?.();
    window.sessionStorage.clear();

    const bigInitial = 'const line = 1;\n'.repeat(700); // ~11.2 KB (> 8 KB, < 128 KB)
    const filePath = '/shares/code/big.js';
    vi.spyOn(api, 'get').mockResolvedValueOnce({
      path: filePath,
      name: 'big.js',
      content: bigInitial,
      size: bigInitial.length,
      mtime_ns: 100,
      etag: 'etag-big-1',
      eol: 'lf',
      encoding: 'utf-8',
      writable: true,
    });

    await edMod.openEditorApp({ path: filePath });
    const ta = /** @type {HTMLTextAreaElement} */ (document.getElementById('ed-textarea'));
    const hl = /** @type {HTMLElement} */ (document.getElementById('ed-highlight'));
    expect(ta).toBeTruthy();
    expect(hl).toBeTruthy();

    // Typing into > 8 KB file MUST update #ed-highlight synchronously so text is never invisible
    const marker = '/* VISIBLE_IMMEDIATELY */';
    ta.value = `${bigInitial}\n${marker}`;
    ta.dispatchEvent(new Event('input', { bubbles: true }));
    expect(hl.textContent).toContain(marker);

    // Draft write is debounced (not yet persisted at t=0)
    const draftKey = `kiboto:editor:draft:alice:${filePath}`;
    expect(window.sessionStorage.getItem(draftKey)).toBeNull();

    // Dispatching pagehide flushes pending debounced drafts immediately before reload/unload
    window.dispatchEvent(new Event('pagehide'));
    const flushed = window.sessionStorage.getItem(draftKey);
    expect(flushed).toBeTruthy();
    expect(JSON.parse(flushed || '{}').content).toContain(marker);

    // Direct passive scroll sync updates #ed-highlight and #ed-gutter immediately with zero RAF lag
    ta.scrollTop = 120;
    ta.scrollLeft = 24;
    ta.dispatchEvent(new Event('scroll'));
    expect(hl.scrollTop).toBe(120);
    expect(hl.scrollLeft).toBe(24);
    expect(/** @type {HTMLElement} */ (document.getElementById('ed-gutter')).scrollTop).toBe(120);

    edMod._resetEditorForTesting?.();
  });

  it('verifies editor-app keeps 128 KB visual threshold, 8 KB non-visual threshold, dirty-only header rebuilds, and direct passive scroll sync', () => {
    const code = readSrc('components/editor-app/editor-app.js');
    expect(code).toMatch(/const HEAVY_DEBOUNCE_CHARS\s*=\s*8\s*\*\s*1024\s*;/);
    expect(code).toMatch(/const LARGE_FILE_CHARS\s*=\s*128\s*\*\s*1024\s*;/);
    expect(code).toMatch(/const EDITOR_DRAFT_DEBOUNCE_MS\s*=\s*450\s*;/);
    expect(code).toMatch(/if\s*\(tab\.dirty\s*!==\s*wasDirty\)\s*\{\s*renderTabs\(\);\s*renderHeaderActions\(tab\);/);
    expect(code).toMatch(/window\.addEventListener\(\s*'pagehide',\s*flushEditorDrafts\s*\)/);
    expect(code).toMatch(/ta\.addEventListener\(\s*'scroll',[\s\S]*?\{\s*passive:\s*true\s*\}\s*\)/);
    expect(code).not.toMatch(/ta\.addEventListener\(\s*'scroll'[\s\S]{0,200}requestAnimationFrame/);
  });

  it('verifies docs-app find input performs a single computeFindMatches scan per sync', () => {
    const code = readSrc('components/docs-app/docs-app.js');
    expect(code).toMatch(/function updateFindCountDom\(precomputed = null\)/);
    expect(code).toMatch(
      /function syncFindUi\(win\)\s*\{\s*const matches = computeFindMatches\(\);\s*updateFindCountDom\(matches\);/
    );
  });
});
