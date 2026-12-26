// A row that scrolls sideways says so: buttons hidden beyond the edge had no sign of them.
import { describe, it, expect, afterEach } from 'vitest';
import { sidesWithMore, watchSideScroll, watchSideScrollIn, SIDE_SCROLLERS } from '../side-scroll.js';

function row(scrollWidth, clientWidth, scrollLeft = 0) {
  const el = document.createElement('div');
  let left = scrollLeft;
  Object.defineProperty(el, 'scrollWidth', { configurable: true, get: () => el._w ?? scrollWidth });
  Object.defineProperty(el, 'clientWidth', { configurable: true, get: () => clientWidth });
  Object.defineProperty(el, 'scrollLeft', { configurable: true, get: () => left, set: (v) => (left = v) });
  document.body.append(el);
  return el;
}
const flush = () => new Promise((r) => setTimeout(r, 0));

describe('a row that scrolls sideways', () => {
  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('knows on which side more is hidden', () => {
    expect(sidesWithMore(row(400, 400))).toBe(''); // everything fits
    expect(sidesWithMore(row(403, 400))).toBe(''); // a pixel or two is not "more"
    expect(sidesWithMore(row(700, 400))).toBe('end');
    expect(sidesWithMore(row(700, 400, 150))).toBe('both');
    expect(sidesWithMore(row(700, 400, 300))).toBe('start'); // at the end
  });

  it('marks the row, and keeps the mark current while it scrolls', async () => {
    const nextFrame = () => new Promise((r) => requestAnimationFrame(() => r(undefined)));
    const el = row(700, 400);
    const stop = watchSideScroll(el);
    expect(el.dataset.more).toBe('end');
    el.scrollLeft = 120;
    el.dispatchEvent(new Event('scroll'));
    await nextFrame();
    expect(el.dataset.more).toBe('both');
    el.scrollLeft = 300;
    el.dispatchEvent(new Event('scroll'));
    await nextFrame();
    expect(el.dataset.more).toBe('start');
    expect(watchSideScroll(el)()).toBeUndefined(); // watched once: a second call changes nothing
    stop();
    expect(el.dataset.more).toBeUndefined();
    el.scrollLeft = 0;
    el.dispatchEvent(new Event('scroll'));
    await nextFrame();
    expect(el.dataset.more).toBeUndefined(); // no longer watched
    expect(watchSideScroll(null)()).toBeUndefined();
  });

  it('notices when a button comes or goes', async () => {
    const el = row(400, 400);
    watchSideScroll(el);
    expect(el.dataset.more).toBe('');
    el._w = 640; // a hidden button was shown
    el.append(document.createElement('button'));
    await flush();
    expect(el.dataset.more).toBe('end');
  });

  it('works where the browser has no ResizeObserver', () => {
    const had = globalThis.ResizeObserver;
    delete globalThis.ResizeObserver;
    try {
      const el = row(700, 400);
      const stop = watchSideScroll(el);
      expect(el.dataset.more).toBe('end');
      stop();
    } finally {
      globalThis.ResizeObserver = had;
    }
  });

  it('is watched with one where the browser has it', async () => {
    const had = globalThis.ResizeObserver;
    const seen = [];
    globalThis.ResizeObserver = class {
      constructor(fn) {
        this.fn = fn;
      }
      observe(el) {
        seen.push(el);
      }
      disconnect() {
        seen.push('stopped');
      }
    };
    try {
      const el = row(700, 400);
      const button = document.createElement('button');
      el.append(button);
      const stop = watchSideScroll(el);
      expect(seen).toEqual([el, button]); // the row and what is in it: a button shown later changes size
      const later = document.createElement('button');
      el.append(later);
      await flush();
      expect(seen).toContain(later);
      stop();
      expect(seen.at(-1)).toBe('stopped');
    } finally {
      globalThis.ResizeObserver = had;
    }
  });
  it('tells a row of buttons from a box with a wide table', () => {
    const buttons = row(700, 400);
    buttons.style.display = 'flex';
    const box = row(700, 400);
    const stop = watchSideScroll(buttons);
    const stopBox = watchSideScroll(box);
    expect(buttons.dataset.moreBlock).toBeUndefined();
    expect(box.dataset.moreBlock).toBe('1');
    stop();
    stopBox();
    expect(box.dataset.moreBlock).toBeUndefined();
  });

  it('watches the rows in a window, also those drawn later', async () => {
    const win = document.createElement('div');
    document.body.append(win);
    const tabs = row(700, 400);
    tabs.className = 'mgmt-inner-tabs';
    const plain = row(700, 400);
    win.append(tabs, plain);
    const stop = watchSideScrollIn(win);
    expect(tabs.dataset.more).toBe('end');
    expect(plain.dataset.more).toBeUndefined(); // not one of the rows that scroll
    const table = row(900, 400);
    table.className = 'srep-box';
    win.append(table);
    await flush();
    expect(table.dataset.more).toBe('end');
    stop();
    const late = row(900, 400);
    late.dataset.sideScroll = '';
    win.append(late);
    await flush();
    expect(late.dataset.more).toBeUndefined(); // no longer looking
    expect(watchSideScrollIn(null)()).toBeUndefined();
    expect(SIDE_SCROLLERS).toContain('[data-side-scroll]');
    const other = row(700, 400);
    other.className = 'mine';
    win.append(other);
    watchSideScrollIn(win, '.mine')();
    expect(other.dataset.more).toBe('end');
  });
});

describe('wide tables say they go on (U7)', () => {
  it('the table boxes of Settings are watched like the rows of buttons', async () => {
    const { SIDE_SCROLLERS, watchSideScrollIn } = await import('../side-scroll.js');
    expect(SIDE_SCROLLERS).toContain('.kb-datatable-wrap');
    expect(SIDE_SCROLLERS).toContain('.users-table-wrap');
    document.body.innerHTML =
      '<div id="root"><div class="kb-datatable-wrap"><table></table></div><div class="users-table-wrap"></div></div>';
    watchSideScrollIn(document.getElementById('root'));
    expect(document.querySelector('.kb-datatable-wrap')?.getAttribute('data-side-watch')).toBe('1');
    expect(document.querySelector('.users-table-wrap')?.getAttribute('data-side-watch')).toBe('1');
  });
});

describe('the arrow never sits on a word', () => {
  it('a row of buttons fades out before the badge, the badge stays whole, and an end row shows its last button whole', async () => {
    const fs = await import('fs');
    const path = await import('path');
    const touch = fs.readFileSync(path.resolve(__dirname, '../styles/61-touch.css'), 'utf8');
    const rule = (sel) => touch.match(new RegExp(`${sel} \\{([^}]*)\\}`))?.[1] || '';
    // measured in the content box, where the badge is centred (the rows have padding below)
    expect(rule('\\[data-more\\]:not\\(\\[data-more-block\\]\\)')).toContain('mask-origin: content-box;');
    const end = rule("\\[data-more='end'\\]:not\\(\\[data-more-block\\]\\)");
    // a hole the size of the badge (30 px, 2 px from the edge) and a fade before it; no colour of what is behind
    expect(end).toContain(
      'mask-image: radial-gradient(circle at calc(100% - 17px) 50%, currentColor 15.5px, transparent 16px), linear-gradient(to left, transparent 34px, currentColor 64px);'
    );
    expect(end).toContain('-webkit-mask-image:');
    expect(rule("\\[data-more='start'\\]:not\\(\\[data-more-block\\]\\)")).toContain('circle at 17px 50%');
    const both = rule("\\[data-more='both'\\]:not\\(\\[data-more-block\\]\\)");
    expect(both).toContain('circle at 17px 50%');
    expect(both).toContain('circle at calc(100% - 17px) 50%');
    // scrolled to the end the row is marked "start" (no fade at the end), or "" when all of it fits
    expect(sidesWithMore(row(700, 400, 300))).toBe('start');
    // the badge itself: 30 px, 2 px in from the edge (the hole above is drawn for that)
    expect(touch).toMatch(/content: '\\203A';\s*right: 2px;\s*margin-left: -30px;/);
  });
});
