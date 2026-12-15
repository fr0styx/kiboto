// filescv-f (the boards FilesHome and FilesPhone): Home's recent files take ticks and a held finger
// and feed the selection bar as a folder's items do; a video's card shows its length where the server
// knew it; a phone's kind tiles say how many files of each kind the person may open.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { clockText, homeHtml, markChosen, showHome } from '../components/fm-home.js';
import { recentEntries } from '../components/fm-recent.js';
import { setPlaces } from '../components/fm-places.js';
import { api } from '../api.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const BOARD = readFileSync(path.join(process.cwd(), 'frontend/src/styles/27-file-explorer-board.css'), 'utf8');
const HOME = '/mnt/user/homes/sam';
const ROOTS = { home: { name: 'sam', path: HOME, asleep: false } };
vi.useFakeTimers({ toFake: ['Date'] });
vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));
const now = Date.now() / 1000;
const ITEMS = [
  { path: `${HOME}/Holidays/IMG_2043.HEIC`, action: 'uploaded', ts: now - 60, can_write: true },
  { path: `${HOME}/Holidays/Ferry.mov`, action: 'opened', ts: now - 120, can_write: true, secs: 48.2 },
  { path: '/mnt/user/Paperwork/Budget 2027.ods', action: 'changed', ts: now - 180, can_write: false },
];

async function until(fn, tries = 500) {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 5));
  }
  throw new Error(`gave up waiting for: ${fn}`);
}

/** A window's pane and the parts of a window Home and the selection touch. */
function fakeWindow() {
  document.body.innerHTML = '<div class="fm-main-pane"><div class="fm-viewport"></div></div>';
  const fm = /** @type {any} */ ({
    viewport: document.querySelector('.fm-viewport'),
    selectedPaths: new Set(),
    fileList: [],
    lastSelectedIndex: -1,
    pane: { visit: vi.fn(), resetSelection: () => fm.selectedPaths.clear(), filters: {} },
    showInFolder: vi.fn(),
    loadPath: vi.fn(),
  });
  fm.updateSelectionToolbar = vi.fn(() => markChosen(fm));
  return fm;
}

beforeEach(() => {
  setPlaces(ROOTS);
  vi.mocked(api.get).mockReset();
  vi.mocked(api.get).mockImplementation(async (url) => {
    if (String(url).startsWith('/api/fs/recent')) return { items: ITEMS };
    if (url === '/api/fs/kinds') return { photo: 12480, video: 1240, document: null };
    return {};
  });
});
afterEach(() => {
  setPlaces(null);
  document.body.className = '';
  document.body.innerHTML = '';
});

describe('a video’s length', () => {
  it('reads as a player shows it, and is empty when unknown', () => {
    expect([48.2, 754, 3725, 0, null, -3, 'x'].map(clockText)).toEqual(['0:48', '12:34', '1:02:05', '', '', '', '']);
  });

  it('a video card shows it on its picture, and on its line on a phone; other cards show none', () => {
    const recent = recentEntries(ITEMS);
    expect(recent.map((r) => [r.secs, r.can_write])).toEqual([
      [0, true],
      [48.2, true],
      [0, false],
    ]);
    const box = document.createElement('div');
    box.innerHTML = homeHtml({ places: ROOTS, pinned: [], recent });
    const cards = [...box.querySelectorAll('.fm-rec-card')];
    expect(cards[1].querySelector('.fm-rec-pic .fm-rec-len')?.textContent).toBe('0:48');
    expect(cards[1].querySelector('.fm-home-sub')?.textContent).toBe('2 minutes ago · Holidays · 0:48');
    expect(cards[0].querySelector('.fm-rec-len, .fm-rec-len-sub')).toBeNull();
    expect(BOARD).toContain('.fm-rec-len-sub { display: none; }');
    expect(BOARD).toMatch(/body\.phone-shell \.fm-rec-len \{ display: none; \}/);
  });
});

describe('the kind tiles on a phone', () => {
  it('say how many of each kind; a kind the server could not count shows no number', () => {
    const box = document.createElement('div');
    box.innerHTML = homeHtml({
      places: ROOTS,
      pinned: [],
      recent: [],
      kinds: { photo: 12480, video: 0, document: null },
    });
    const counts = [...box.querySelectorAll('.fm-kind-tile')].map(
      (t) => t.querySelector('.fm-kind-count')?.textContent ?? null
    );
    expect(counts).toEqual(['12,480', '0', null]);
  });

  it('Home asks for them on a phone only', async () => {
    const fm = fakeWindow();
    await showHome(fm);
    expect(vi.mocked(api.get).mock.calls.map((c) => c[0])).not.toContain('/api/fs/kinds');
    document.body.classList.add('phone-shell');
    const fm2 = fakeWindow();
    const box = await showHome(fm2);
    expect(vi.mocked(api.get).mock.calls.map((c) => c[0])).toContain('/api/fs/kinds');
    expect(box?.querySelector('[data-home-kind="video"] .fm-kind-count')?.textContent).toBe('1,240');
  });
});

describe('choosing recent files on Home', () => {
  it('each card has its tick beside it, never inside the card’s button', async () => {
    const fm = fakeWindow();
    const box = /** @type {HTMLElement} */ (await showHome(fm));
    const items = [...box.querySelectorAll('[data-rec-item]')];
    expect(items.length).toBe(3);
    for (const item of items) {
      const tick = item.querySelector('input.fm-rec-tick');
      expect(tick?.getAttribute('aria-label')).toMatch(/^Select /);
      expect(tick?.closest('button')).toBeNull();
    }
    expect(fm.fileList.map((f) => f.name)).toEqual(['IMG_2043.HEIC', 'Ferry.mov', 'Budget 2027.ods']);
    expect(BOARD).toMatch(/\.fm-rec-item:is\(:hover, :focus-within\) \.fm-rec-tick/); // on a computer: on hover or focus
  });

  it('a tick feeds the selection bar, and the bar offers changes only where every chosen file may change', async () => {
    const fm = fakeWindow();
    const box = /** @type {HTMLElement} */ (await showHome(fm));
    const tick = (i) => /** @type {HTMLInputElement} */ (box.querySelectorAll('.fm-rec-tick')[i]);
    tick(0).click();
    expect([...fm.selectedPaths]).toEqual([ITEMS[0].path]);
    expect(fm.canWrite).toBe(null);
    expect(box.classList.contains('fm-home-choosing')).toBe(true);
    expect(box.querySelector('[data-rec-item]')?.classList.contains('is-chosen')).toBe(true);
    tick(2).click(); // the Paperwork file may only be read
    expect(fm.canWrite).toBe(false);
    tick(2).click();
    expect(fm.canWrite).toBe(null);
    // the bar's ✕ (or Esc) clears it: the ticks follow
    fm.selectedPaths.clear();
    fm.updateSelectionToolbar();
    expect(tick(0).checked).toBe(false);
    expect(box.classList.contains('fm-home-choosing')).toBe(false);
  });

  it('a held finger chooses a file; then a tap adds or takes out, and a click with the mouse still opens', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    try {
      const fm = fakeWindow();
      const showing = showHome(fm);
      await vi.waitFor(() => expect(document.querySelectorAll('.fm-rec-card').length).toBe(3));
      await showing;
      const card = (i) => /** @type {HTMLElement} */ (document.querySelectorAll('.fm-rec-card')[i]);
      const press = (el, type, x = 10, y = 10) => {
        const ev = new MouseEvent(type, { bubbles: true, clientX: x, clientY: y });
        Object.defineProperty(ev, 'pointerType', { value: 'touch' });
        el.dispatchEvent(ev);
      };
      press(card(1), 'pointerdown');
      vi.advanceTimersByTime(600);
      press(card(1), 'pointerup');
      card(1).click(); // the click that ends the press neither opens nor undoes it
      expect([...fm.selectedPaths]).toEqual([ITEMS[1].path]);
      expect(fm.showInFolder).not.toHaveBeenCalled();
      press(card(0), 'pointerdown');
      press(card(0), 'pointerup');
      card(0).click(); // choosing: a tap adds
      expect(fm.selectedPaths.size).toBe(2);
      press(card(0), 'pointerdown');
      press(card(0), 'pointermove', 40, 40); // a finger that moves scrolls: nothing is chosen
      vi.advanceTimersByTime(600);
      press(card(0), 'pointercancel');
      card(0).click(); // and a tap takes it out
      expect([...fm.selectedPaths]).toEqual([ITEMS[1].path]);
      // the phone's own menu for a held finger stays away
      const menu = new MouseEvent('contextmenu', { bubbles: true, cancelable: true });
      card(2).dispatchEvent(menu);
      expect(menu.defaultPrevented).toBe(true);
      // the mouse: a click opens where the file is; Ctrl-click chooses
      const mouse = new MouseEvent('pointerdown', { bubbles: true });
      Object.defineProperty(mouse, 'pointerType', { value: 'mouse' });
      card(2).dispatchEvent(mouse);
      card(2).dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true }));
      expect(fm.selectedPaths.has(ITEMS[2].path)).toBe(true);
      card(2).click();
      expect(fm.showInFolder).toHaveBeenCalledWith({ path: ITEMS[2].path });
    } finally {
      vi.useFakeTimers({ toFake: ['Date'] });
      vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));
    }
  });

  it('a phone draws a round tick at each row’s end with a finger’s room', () => {
    expect(BOARD).toMatch(/body\.phone-shell \.fm-rec-tick-hit \{[^}]*width: 48px; height: 48px;/);
    expect(BOARD).toMatch(/body\.phone-shell \.fm-rec-item > \.fm-rec-card \{ padding-right: 56px; \}/);
  });
});

describe('the window’s selection bar from Home', () => {
  it('Move to… starts the folder picker where the first chosen file is', async () => {
    const { FileManagerWindow } = await import('../components/file-manager.js');
    const fm = /** @type {any} */ (Object.create(FileManagerWindow.prototype));
    fm.selectedPaths = new Set([ITEMS[1].path]);
    fm.atHome = true;
    fm.canWrite = null;
    const pick = vi.fn();
    /** @type {any} */ (window).openFolderBrowser = pick;
    try {
      fm.sendSelectedTo('copy');
      expect(pick.mock.calls[0][0]).toBe(`${HOME}/Holidays`);
      fm.atHome = false;
      fm.currentPath = '/mnt/user/Films';
      fm.sendSelectedTo('copy');
      expect(pick.mock.calls[1][0]).toBe('/mnt/user/Films');
    } finally {
      delete (/** @type {any} */ (window).openFolderBrowser);
    }
  });
});
