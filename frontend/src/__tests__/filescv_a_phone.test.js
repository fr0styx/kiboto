// filescv-a, part 4 (the board FilesPhone): Home starts with the search and four kinds, Recent is a
// list of rows, and selecting puts ✕, the count and Select all over the header with the actions in
// one row at the bottom.
import { describe, it, expect, vi, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { homeHtml } from '../components/fm-home.js';
import { fmWindowHtml } from '../components/fm-window-template.js';
import { showFilterBar, noFilters } from '../components/fm-search-panel.js';
import { setPlaces } from '../components/fm-places.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn().mockResolvedValue({}), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));

const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');
const ROOTS = {
  home: { name: 'sam', path: '/mnt/user/homes/sam', asleep: false },
  special: [{ name: 'Downloads', path: '/mnt/user/downloads', icon: 'downloads', available: true }],
};

afterEach(() => {
  setPlaces(null);
  document.body.innerHTML = '';
});

describe('a phone (the board FilesPhone)', () => {
  it('Home starts with four kinds: a search of each from the index, and the Downloads folder; no made-up counts', () => {
    setPlaces(ROOTS);
    const box = document.createElement('div');
    box.innerHTML = homeHtml({ places: ROOTS, pinned: [], recent: [] });
    expect(box.firstElementChild?.classList.contains('fm-home-kinds')).toBe(true);
    const tiles = [...box.querySelectorAll('.fm-kind-tile')];
    expect(tiles.map((t) => t.textContent?.trim())).toEqual(['Photos', 'Videos', 'Documents', 'Downloads']);
    expect(tiles.slice(0, 3).map((t) => t.getAttribute('data-home-kind'))).toEqual(['photo', 'video', 'document']);
    expect(tiles[3].getAttribute('data-home-path')).toBe('/mnt/user/downloads');
    expect(box.querySelector('.fm-home-kinds')?.textContent).not.toMatch(/\d/);
    // no Downloads folder on this NAS: three tiles
    box.innerHTML = homeHtml({ places: { home: ROOTS.home }, pinned: [], recent: [] });
    expect(box.querySelectorAll('.fm-kind-tile').length).toBe(3);
    expect(BOARD).toContain('.fm-home > .fm-home-kinds { display: none; }'); // on a computer Home has no tiles
    expect(BOARD).toMatch(/body\.phone-shell \.fm-home \.fm-rec-grid \{ display: flex; flex-direction: column;/);
  });

  it('Home looking everywhere is not a filter: the chips stay away until the person searches', () => {
    const bar = document.createElement('div');
    const win = {
      filterBar: bar,
      searchInput: { value: '' },
      atHome: true,
      pane: { filters: { ...noFilters(), scope: 'everywhere' } },
    };
    expect(showFilterBar(win)).toBe(false);
    win.pane.filters.type = 'photo';
    expect(showFilterBar(win)).toBe(true);
    win.atHome = false;
    win.pane.filters = { ...noFilters(), scope: 'everywhere' };
    expect(showFilterBar(win)).toBe(true); // in a folder, looking everywhere was chosen
  });

  it('selecting: the actions sit in one row of their own at the bottom, with short words', () => {
    document.body.innerHTML = fmWindowHtml({ id: 'w', prefix: 'w-' });
    const acts = /** @type {HTMLElement} */ (document.querySelector('.fm-selection-bar > .fm-sel-acts'));
    expect(acts).not.toBeNull();
    const short = (id) => document.getElementById(id)?.querySelector('.fm-sel-short')?.textContent;
    expect(short('w-bulk-share-btn')).toBe('Share');
    expect(short('w-bulk-move-btn')).toBe('Move');
    expect(short('w-bulk-delete-btn')).toBe('Bin');
    expect(document.getElementById('w-bulk-share-btn')?.getAttribute('aria-label')).toBe('Share…'); // the full word stays for screen readers
    expect(document.querySelector('.fm-selection-bar > .fm-sel-clear')).not.toBeNull();
    expect(document.querySelector('.fm-selection-bar > .fm-sel-all-btn')).not.toBeNull();
    expect(BOARD).toContain('.fm-sel-acts { display: contents; }'); // a computer's bar is as before
    expect(BOARD).toMatch(
      /body\.phone-shell \.fm-subbar > \.fm-selection-bar \{[^}]*position: absolute; inset: 0;[^}]*align-content: space-between;/
    );
    expect(BOARD).toMatch(/body\.phone-shell \.fm-main-col \.fm-row \.fm-col-check \{ order: 99; \}/);
  });
});
