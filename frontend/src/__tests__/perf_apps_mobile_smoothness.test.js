/**
 * Regression suite for Batch 3 App & Mobile Smoothness optimizations:
 * - Photos timeline passive RAF scroll coalescing, DocumentFragment batching, tabStop caching
 * - Photos scrubber ResizeObserver railHeight caching, translate3d positioning, year-skip, RAF pointermove
 * - Mobile bottom sheet single getBoundingClientRect + RAF style writes
 * - Mobile A-Z touch scrub rail geometry caching + RAF pointermove coalescing
 * - Phone shell MutationObserver subtree filtering & no querySelector on attributes
 * - File Manager icon-view card recycling by dataset.key, >500-entry search debounce, optimistic nav feedback
 * - Management sidebar delegated lazy-section prefetch & deferred stripPadding
 * - Videos bindRows Read-then-Write pass ordering
 * - CSS GPU memory, nested blur removal, and content-visibility: auto + fallback rules
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { mountScrubber } from '../components/photos-app/scrubber.js';
import { attachSheetSwipe } from '../mobile-sheet.js';
import { attachTouchScrubRail } from '../ui/mobile-primitives.js';
import { isRelevantDomChange } from '../components/phone-shell.js';
import { bindRows } from '../components/videos/videos-rows.js';
import { watchSubnavScroll } from '../components/management.js';

const ROOT = resolve(process.cwd(), 'frontend/src/styles');

describe('Photos scrubber GPU transform, ResizeObserver cache & RAF coalescing', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('positions thumb and bubble with translate3d, skips redundant year queries, and coalesces pointermove via RAF', () => {
    const host = document.createElement('div');
    document.body.appendChild(host);
    const ac = new AbortController();
    const jump = vi.fn();
    const months = [
      { key: '2025-06', top: 0, height: 500 },
      { key: '2025-05', top: 500, height: 500 },
      { key: '2024-12', top: 1000, height: 500 },
    ];
    const scrub = mountScrubber(host, {
      months: () => months,
      total: () => 1500,
      title: (k) => k,
      jump,
      toMonth: vi.fn(),
      signal: ac.signal,
    });
    const rail = /** @type {HTMLElement} */ (host.querySelector('[data-pa-rail]'));
    const years = /** @type {HTMLElement} */ (host.querySelector('[data-pa-years]'));
    const thumb = /** @type {HTMLElement} */ (host.querySelector('[data-pa-thumb]'));
    const bubble = /** @type {HTMLElement} */ (host.querySelector('[data-pa-bubble]'));

    Object.defineProperty(rail, 'clientHeight', {
      value: 300,
      configurable: true,
    });
    rail.getBoundingClientRect = () => /** @type {any} */ ({ top: 0, height: 300 });

    scrub.marks();
    const qsSpy = vi.spyOn(years, 'querySelectorAll');
    scrub.at(0, 0);
    expect(qsSpy).toHaveBeenCalledTimes(1);
    expect(thumb.style.transform).toBe('translate3d(0, 0px, 0)');

    // Same year (2025-05) skips years.querySelectorAll
    scrub.at(1, 500);
    expect(qsSpy).toHaveBeenCalledTimes(1);
    expect(thumb.style.transform).toBe('translate3d(0, 100px, 0)');

    // New year (2024-12) updates year highlight
    scrub.at(2, 1000);
    expect(qsSpy).toHaveBeenCalledTimes(2);
    expect(thumb.style.transform).toBe('translate3d(0, 200px, 0)');

    // Pointer drag + rapid pointermove coalesced to a single RAF jump
    rail.dispatchEvent(new MouseEvent('pointerdown', { clientY: 50, bubbles: true }));
    expect(jump).toHaveBeenCalledTimes(1);
    rail.dispatchEvent(new MouseEvent('pointermove', { clientY: 120, bubbles: true }));
    rail.dispatchEvent(new MouseEvent('pointermove', { clientY: 180, bubbles: true }));
    rail.dispatchEvent(new MouseEvent('pointermove', { clientY: 240, bubbles: true }));
    expect(jump).toHaveBeenCalledTimes(1);

    vi.advanceTimersByTime(16);
    expect(jump).toHaveBeenCalledTimes(2);
    expect(bubble.style.transform).toBe('translate3d(0, 240px, 0) translateY(-50%)');
    ac.abort();
  });
});

describe('Mobile sheet & A-Z rail zero-layout-thrash pointermove', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('attachSheetSwipe reads getBoundingClientRect once in pointerdown and coalesces pointermove writes in RAF', () => {
    const sheet = document.createElement('div');
    const backdrop = document.createElement('div');
    const rectSpy = vi.fn(() => /** @type {any} */ ({ height: 400 }));
    sheet.getBoundingClientRect = rectSpy;
    document.body.append(backdrop, sheet);

    const detach = attachSheetSwipe(sheet, vi.fn(), { backdrop });
    const mk = (type, clientY, timeStamp) => {
      const e = new Event(type, { bubbles: true });
      Object.defineProperty(e, 'timeStamp', { value: timeStamp, configurable: true });
      Object.assign(e, { clientY, button: 0, pointerId: 1 });
      return e;
    };

    sheet.dispatchEvent(mk('pointerdown', 100, 1000));
    expect(rectSpy).toHaveBeenCalledTimes(1);

    sheet.dispatchEvent(mk('pointermove', 120, 1010));
    sheet.dispatchEvent(mk('pointermove', 140, 1020));
    sheet.dispatchEvent(mk('pointermove', 180, 1030));
    expect(rectSpy).toHaveBeenCalledTimes(1);
    expect(sheet.style.transform).toBe('');

    vi.advanceTimersByTime(16);
    expect(rectSpy).toHaveBeenCalledTimes(1);
    expect(sheet.style.transform).toBe('translate3d(0, 80px, 0)');

    sheet.dispatchEvent(mk('pointerup', 180, 1040));
    expect(rectSpy).toHaveBeenCalledTimes(1);
    detach();
  });

  it('attachTouchScrubRail caches item and rail rects in pointerdown and coalesces pointermove via RAF', () => {
    const rail = document.createElement('div');
    rail.innerHTML =
      '<button class="az" data-az="A">A</button><button class="az" data-az="B">B</button><button class="az" data-az="C">C</button>';
    document.body.appendChild(rail);
    const btns = [...rail.querySelectorAll('.az')];
    const railRectSpy = vi.fn(() => /** @type {any} */ ({ top: 0, bottom: 90, height: 90 }));
    rail.getBoundingClientRect = railRectSpy;
    const itemRectSpies = btns.map((b, idx) => {
      const fn = vi.fn(
        () =>
          /** @type {any} */ ({
            top: idx * 30,
            bottom: (idx + 1) * 30,
            height: 30,
          })
      );
      b.getBoundingClientRect = fn;
      return fn;
    });

    const selected = [];
    const stop = attachTouchScrubRail(rail, {
      itemSelector: '.az',
      letterAttr: 'data-az',
      onSelect: (l) => selected.push(l),
    });
    const mk = (type, clientY) => {
      const e = new Event(type, { bubbles: true });
      Object.assign(e, { clientY, button: 0, pointerId: 3 });
      return e;
    };

    btns[0].dispatchEvent(mk('pointerdown', 10));
    expect(railRectSpy).toHaveBeenCalledTimes(1);
    itemRectSpies.forEach((s) => expect(s).toHaveBeenCalledTimes(1));
    expect(selected).toEqual(['A']);

    // Multiple pointermove events in same frame -> zero layout reads, single RAF dispatch for latest Y
    rail.dispatchEvent(mk('pointermove', 45));
    rail.dispatchEvent(mk('pointermove', 75));
    expect(railRectSpy).toHaveBeenCalledTimes(1);
    itemRectSpies.forEach((s) => expect(s).toHaveBeenCalledTimes(1));
    expect(selected).toEqual(['A']);

    vi.advanceTimersByTime(16);
    expect(selected).toEqual(['A', 'C']);
    expect(railRectSpy).toHaveBeenCalledTimes(1);
    itemRectSpies.forEach((s) => expect(s).toHaveBeenCalledTimes(1));

    rail.dispatchEvent(mk('pointerup', 75));
    stop();
  });
});

describe('Phone shell MutationObserver fast filtering', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
  });

  it('ignores inner scroll/list subtrees and skips querySelector on attribute mutations', () => {
    document.body.innerHTML = `
      <div class="fm-viewport"><div id="fm-row-1"></div></div>
      <div class="pa-main"><div id="pa-tile-1"></div></div>
      <div id="mon-panel-root"><div id="mon-row-1"></div></div>
      <div class="kib-chat-messages"><div id="chat-msg-1"></div></div>
      <div id="wrapper"><div id="child-non-dialog"></div></div>
    `;
    const fmRow = document.getElementById('fm-row-1');
    const paTile = document.getElementById('pa-tile-1');
    const monRow = document.getElementById('mon-row-1');
    const chatMsg = document.getElementById('chat-msg-1');
    const wrapper = /** @type {HTMLElement} */ (document.getElementById('wrapper'));
    const qsSpy = vi.spyOn(wrapper, 'querySelector');

    expect(
      isRelevantDomChange([
        { type: 'attributes', target: fmRow, attributeName: 'class' },
        { type: 'attributes', target: paTile, attributeName: 'style' },
        { type: 'attributes', target: monRow, attributeName: 'class' },
        { type: 'attributes', target: chatMsg, attributeName: 'class' },
        {
          type: 'childList',
          target: document.querySelector('.fm-viewport'),
          addedNodes: [fmRow],
          removedNodes: [],
        },
        { type: 'attributes', target: wrapper, attributeName: 'class' },
      ])
    ).toBe(false);
    expect(qsSpy).not.toHaveBeenCalled();
  });
});

describe('Videos bindRows read-then-write separation & Management deferred stripPadding', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('bindRows completes all rove() getClientRects reads across rows before watchSideScroll writes', () => {
    const root = document.createElement('div');
    root.innerHTML = `
      <ul class="vapp-row"><li class="vapp-item"><button class="vapp-card">A</button></li></ul>
      <ul class="vapp-row"><li class="vapp-item"><button class="vapp-card">B</button></li></ul>
    `;
    document.body.appendChild(root);
    const events = [];
    root.querySelectorAll('.vapp-card').forEach((card, idx) => {
      card.getClientRects = () => {
        events.push(`read:${idx}`);
        return /** @type {any} */ ([{ width: 100, height: 150 }]);
      };
    });
    root.querySelectorAll('.vapp-row').forEach((row, idx) => {
      Object.defineProperty(row, 'scrollWidth', {
        value: 900,
        configurable: true,
      });
      Object.defineProperty(row, 'clientWidth', {
        value: 300,
        configurable: true,
      });
      const origSetAttr = row.setAttribute.bind(row);
      row.setAttribute = (name, val) => {
        if (name === 'data-more') events.push(`write:${idx}`);
        return origSetAttr(name, val);
      };
    });

    const unbind = bindRows(root);
    const firstWrite = events.findIndex((e) => e.startsWith('write:'));
    const lastRead = events.map((e) => e.startsWith('read:')).lastIndexOf(true);
    expect(lastRead).toBeGreaterThanOrEqual(1);
    if (firstWrite !== -1) expect(lastRead).toBeLessThan(firstWrite);
    unbind();
  });

  it('watchSubnavScroll defers stripPadding offsetHeight read to requestAnimationFrame', () => {
    const pane = document.createElement('div');
    const strip = document.createElement('div');
    strip.className = 'mgmt-sticky-subnav';
    let reads = 0;
    Object.defineProperty(strip, 'offsetHeight', {
      get() {
        reads += 1;
        return 44;
      },
    });
    pane.appendChild(strip);
    document.body.appendChild(pane);

    watchSubnavScroll(pane);
    expect(reads).toBe(0);
    expect(pane.style.scrollPaddingTop).toBe('');

    vi.advanceTimersByTime(16);
    expect(reads).toBeGreaterThan(0);
    expect(pane.style.scrollPaddingTop).toBe('52px');
  });
});

describe('CSS GPU memory, nested blur removal, and content-visibility: auto', () => {
  it('removes permanent will-change: filter on #desktop-wallpaper', () => {
    const css = readFileSync(resolve(ROOT, '35-glass-context-menu.css'), 'utf8');
    const block = css.match(/#desktop-wallpaper\s*\{[^}]*\}/)?.[0] || '';
    expect(block).toBeTruthy();
    expect(block).not.toMatch(/will-change:\s*filter/);
  });

  it('removes nested backdrop-filter blur(20px) on .vset-head and .vapp-dialog-card', () => {
    const css = readFileSync(resolve(ROOT, 'videos-lazy.css'), 'utf8');
    const vsetHead = css.match(/\.vset-head\s*\{[^}]*\}/)?.[0] || '';
    const dlgCard = css.match(/\.vapp-dialog-card\s*\{[^}]*\}/)?.[0] || '';
    expect(vsetHead).toBeTruthy();
    expect(dlgCard).toBeTruthy();
    expect(vsetHead).not.toContain('backdrop-filter');
    expect(dlgCard).not.toContain('backdrop-filter');
  });

  it.each(['apps-store-lazy.css', 'videos-lazy.css', 'activity-lazy.css', 'security-lazy.css', 'monitor-lazy.css'])(
    '%s uses content-visibility: auto paired with contain-intrinsic-size and @supports fallback',
    (file) => {
      const css = readFileSync(resolve(ROOT, file), 'utf8');
      expect(css).toContain('content-visibility: auto');
      expect(css).toMatch(/contain-intrinsic-size:\s*auto\s+\d+px/);
      expect(css).toContain('@supports not (content-visibility: auto)');
      expect(css).toContain('contain: layout style paint');
    }
  );
});
