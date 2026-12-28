// The marks in the Dock: which window is on top, open behind it or minimised, in every look; and the next
// window becomes the one on top when the top one goes away.
import { describe, it, expect, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { installWindowFocus } from '../window-focus.js';

const read = (name) =>
  readFileSync(resolve(process.cwd(), 'frontend/src/styles', name), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
/** Every rule of a sheet as [selector, declarations], those inside @media and @layer too. */
const rules = (css) => [...css.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1].trim(), m[2]]);
/** Ids, then classes with attributes and pseudo-classes, then elements: enough to compare these selectors. */
const weight = (sel) => {
  const s = sel
    .replace(/::[\w-]+/g, ' x')
    .replace(/:(not|is)\(/g, ' ')
    .replace(/\)/g, ' ');
  const n = (re) => (s.match(re) || []).length;
  return n(/#[\w-]+/g) * 10000 + n(/\.[\w-]+|\[[^\]]+\]|:[\w-]+/g) * 100;
};

describe('the marks in the Dock', () => {
  const dock = rules(read('16-dock.css'));
  const find = (end) => dock.find(([sel]) => sel.startsWith('body:not(.mobile-mode) #os-dock') && sel.endsWith(end));

  it('on top is a tile and a bar, open behind a dot, minimised a ring with a dimmed icon', () => {
    const [, tile] = find('.dock-item.active-window::before');
    expect(tile).toMatch(/background:\s*color-mix\([^;]*var\(--dock-mark-top\)/);
    const [, bar] = find('.dock-item.active-window::after');
    expect(bar).toMatch(/width:\s*26px/);
    expect(bar).toMatch(/background:\s*var\(--dock-mark-top\)/);
    expect(find('.dock-item::after')[1]).toMatch(/width:\s*6px/);
    expect(find('.dock-item.minimized::after')[1]).toMatch(/inset 0 0 0 1\.75px/);
    expect(dock.some(([sel, d]) => sel.endsWith('.dock-item.minimized > svg') && /opacity:\s*0\.5/.test(d))).toBe(true);
    expect(find('.dock-item:not([data-window-id])::after')[1]).toMatch(/content:\s*none/);
  });

  it('nothing in the Dock moves for the window on top', () => {
    for (const [sel, d] of dock) {
      if (sel.includes('.active-window') && !sel.includes(':active') && !sel.includes('::'))
        expect(d).not.toContain('transform');
    }
  });

  it('the gap between the Dock and the little window belongs to the window, on every side', () => {
    const card = rules(read('17-dock-preview.css')).filter(([sel]) =>
      /\.is-app(\[data-dock-pos="\w+"\])?::before$/.test(sel)
    );
    expect(card.map(([, d]) => d.match(/inset:\s*([^;]+)/)?.[1])).toEqual([
      '100% 0 -17px',
      '-17px 0 100%',
      '0 100% 0 -17px',
    ]);
  });

  it("no other sheet's rule for a Dock item wins over the marks", () => {
    const marks = ['.dock-item.active-window::before', '.dock-item.active-window::after', '.dock-item::after'];
    for (const end of marks) {
      const own = weight(find(end)[0]);
      for (const file of ['clear-icons-lazy.css', '57-light-surfaces.css']) {
        for (const [sels, d] of rules(read(file))) {
          for (const sel of sels.split(/,(?![^(]*\))/)) {
            if (!/\.dock-item\b.*::(before|after)\s*$/.test(sel)) continue;
            expect(weight(sel), `${file}: ${sel}`).toBeLessThan(own);
            expect(d).not.toContain('!important');
          }
        }
      }
    }
  });
});

describe('the window on top goes away', () => {
  const tick = () => new Promise((r) => setTimeout(r, 40));
  let dock;
  beforeEach(() => {
    document.body.innerHTML =
      '<div id="a" class="os-window" style="z-index:10"><button>a</button></div><div id="b" class="os-window" style="z-index:20"><button>b</button></div>';
    dock = {
      windows: {},
      activeId: null,
      setActiveId(id) {
        this.activeId = id;
      },
      focusWindow(id) {
        this.setActiveId(id);
      },
      minimize(id) {
        this.windows[id].minimized = true;
        this.windows[id].el.style.display = 'none';
        if (this.activeId === id) this.activeId = null;
      },
      unregister(id) {
        this.windows[id].el.style.display = 'none';
        delete this.windows[id];
        if (this.activeId === id) this.activeId = null;
      },
    };
    installWindowFocus(dock);
    for (const id of ['a', 'b'])
      dock.windows[id] = { el: document.getElementById(id), minimized: false, closed: false };
    dock.activeId = 'b';
  });

  it.each(['minimize', 'unregister'])('%s: the next window is on top', async (how) => {
    dock[how]('b');
    await tick();
    expect(dock.activeId).toBe('a');
  });

  it('nothing changes when a window behind it goes, and none is on top when all are minimised', async () => {
    dock.minimize('a');
    await tick();
    expect(dock.activeId).toBe('b');
    dock.minimize('b');
    await tick();
    expect(dock.activeId).toBe(null);
  });
});
