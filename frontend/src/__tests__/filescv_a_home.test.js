// filescv-a, part 2 (the boards FilesHome and FilesFolder): Home's pinned tiles, recent cards and
// storage column, the sidebar's household folders, and the details of several items.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { homeHtml } from '../components/fm-home.js';
import { setPlaces, asleepAt } from '../components/fm-places.js';
import { fillDetails, detailsTarget, kindsWords, DetailsPanel } from '../components/fm-details.js';
import { KibotoEventBus } from '../event-bus.js';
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
const TB = 1024 ** 4;
const ROOTS = {
  home: { name: 'sam', path: '/mnt/user/homes/sam', asleep: false, space: { free: TB, total: 4 * TB } },
  array: { name: 'Main pool', path: '/mnt/user', asleep: false, space: { free: 2 * TB, total: 8 * TB } },
  pools: [
    { name: 'Backups', path: '/mnt/backups', asleep: true, space: { free: TB, total: 2 * TB } },
    { name: 'stick', path: '/mnt/disks/stick', type: 'disk', asleep: false, space: null },
  ],
  remotes: [{ name: 'Cloud', path: '/mnt/remotes/cloud', state: 'connected' }],
  shared: [{ name: 'House projects', path: '/mnt/user/projects', level: 'write' }],
  household: [
    { name: 'Photos', path: '/mnt/user/Photos', level: 'write', asleep: false, space: null },
    { name: 'Archive', path: '/mnt/user/Archive', level: 'read', asleep: true, space: null },
  ],
};
// the clock stands still: the cards' "1 minute ago" and the changed range never cross a second
vi.useFakeTimers({ toFake: ['Date'] });
vi.setSystemTime(new Date('2026-12-09T12:00:00Z'));
const now = Date.now() / 1000;
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

beforeEach(() => {
  document.body.innerHTML = '';
  setPlaces(ROOTS);
  vi.mocked(api.get).mockReset();
  vi.mocked(api.get).mockResolvedValue({});
  vi.mocked(api.post).mockResolvedValue({});
});
afterEach(() => {
  setPlaces(null);
  delete (/** @type {any} */ (globalThis).kibotoUser);
});

function home(extra = {}) {
  const box = document.createElement('div');
  box.innerHTML = homeHtml({
    places: ROOTS,
    pinned: [{ name: 'Holidays', path: '/mnt/user/homes/sam/Holidays' }],
    recent: [
      { name: 'beach.jpg', path: '/mnt/user/homes/sam/Holidays/beach.jpg', mtime: now - 60 },
      { name: 'scan.jpg', path: '/mnt/user/Archive/scan.jpg', mtime: now - 60 },
      { name: 'Tickets.pdf', path: '/mnt/user/homes/sam/Holidays/Tickets.pdf', mtime: now - 60 },
    ],
    ...extra,
  });
  return box;
}

describe('Home as the board FilesHome', () => {
  it('pins are tiles with where they are, the hint beside the title and Edit with a remove mark', () => {
    const box = home();
    const pinned = /** @type {HTMLElement} */ (box.querySelector('.fm-home-pinned'));
    expect(pinned.querySelector('.fm-home-title-note')?.textContent).toBe('Drag a folder here, or right-click › Pin');
    expect(pinned.querySelector('[data-pins-edit]')?.textContent).toBe('Edit');
    const tile = /** @type {HTMLElement} */ (pinned.querySelector('.fm-pin-tile'));
    expect(tile.querySelector('.fm-home-name')?.textContent).toBe('Holidays');
    expect(tile.querySelector('.fm-home-sub')?.textContent).toBe('My files');
    // the ✕ is its own button beside the tile, never inside it (A11-UX-21)
    expect(tile.querySelector('[data-pin-remove]')).toBeNull();
    expect(tile.parentElement?.querySelector(':scope > button[data-pin-remove]')?.getAttribute('data-pin-remove')).toBe(
      '/mnt/user/homes/sam/Holidays'
    );
    expect(BOARD).toContain('.fm-pins-editing .fm-pin-remove { display: grid; }');
  });

  it('recent files are cards: a picture only from an awake drive, else the kind, and the folder they are in', () => {
    const box = home();
    const cards = [...box.querySelectorAll('.fm-rec-card')];
    expect(cards.length).toBe(3);
    expect(cards[0].querySelector('img.fm-rec-img')).not.toBeNull(); // awake: the cached picture
    expect(cards[0].querySelector('.fm-home-sub')?.textContent).toBe('1 minute ago · Holidays');
    expect(cards[1].querySelector('img')).toBeNull(); // its drive sleeps: no picture asked for
    expect(cards[1].textContent).toContain('Picture comes when its drive wakes');
    expect(cards[2].querySelector('img')).toBeNull(); // a PDF has no picture: its kind
    expect(cards[2].querySelector('.fm-rec-kind svg')).not.toBeNull();
    expect(box.querySelector('.fm-home-recent [data-recent-all]')?.textContent).toBe('See all');
    expect(asleepAt('/mnt/user/Archive/scan.jpg')).toBe(true); // the household folder's own mark
    expect(asleepAt('/mnt/user/Photos/x.jpg')).toBe(false);
  });

  it('storage is a card per place with its state and a bar, from the last reading', () => {
    const box = home();
    const cards = [...box.querySelectorAll('.fm-home-storage .fm-store-card')];
    const by = (name) => cards.find((c) => c.querySelector('.fm-home-name')?.textContent === name);
    expect(cards.map((c) => c.querySelector('.fm-home-name')?.textContent)).toEqual([
      'My files',
      'Shared folders',
      'Backups',
      'stick',
      'Cloud',
    ]);
    expect(by('My files')?.querySelector('.fm-store-state')?.textContent).toBe('Awake');
    expect(by('My files')?.querySelector('.fm-store-fill')?.getAttribute('data-pct')).toBe('75');
    expect(by('My files')?.querySelector('.fm-home-sub')?.textContent).toBe('1 TB free of 4 TB');
    expect(by('Backups')?.querySelector('.fm-store-state')?.textContent).toBe('Asleep');
    expect(by('Backups')?.textContent).toContain('opens in a few seconds');
    expect(by('stick')?.querySelector('.fm-store-state')?.textContent).toBe('Plugged in');
    expect(by('stick')?.querySelector('.fm-store-bar')).toBeNull(); // never read: no bar is made up
    expect(by('stick')?.textContent).toContain('Free space not read yet');
    expect(by('Cloud')?.querySelector('.fm-store-state')?.textContent).toBe('Online');
    expect(box.querySelector('.fm-home-storage .fm-home-title-note')?.textContent).toBe(
      'Free space from the last reading'
    );
    expect(BOARD).toContain('.fm-store-fill[data-pct="75"] { width: 75%; }');
    expect(BOARD).toMatch(/\.fm-main-pane > \.fm-home \{[^}]*grid-template-columns: minmax\(0, 1fr\) 330px/);
  });

  it('a folder shared with the person says what they may do there', () => {
    const row = home().querySelector('.fm-home-shared .fm-shared-row');
    expect(row?.querySelector('.fm-shared-avatar')?.textContent).toBe('H');
    expect(row?.querySelector('.fm-shared-level')?.textContent).toBe('Can change');
  });
});

describe('the details of several items (the board FilesFolder)', () => {
  const items = [
    { path: '/mnt/user/homes/sam/Holidays/a.jpg', name: 'a.jpg', size: 1024, mtime: now - 3 * 86400 },
    { path: '/mnt/user/homes/sam/Holidays/b.jpg', name: 'b.jpg', size: 1024, mtime: now - 60 },
    { path: '/mnt/user/homes/sam/Holidays/c.mp4', name: 'c.mp4', size: 2048, mtime: now - 60 },
  ];
  const side = () => ({
    currentPath: '/mnt/user/homes/sam/Holidays',
    selectedPaths: new Set(items.map((i) => i.path)),
    fileList: items,
    total: 3,
  });

  it('a stack of their pictures, what they are, the changed range, where, who and links', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'user', scopes: ['files:write'] };
    vi.mocked(api.get).mockImplementation(async (url) =>
      url === '/api/fs/share-links' ? [{ path: items[0].path, kind: 'download', is_active: true, expires_at: 0 }] : {}
    );
    const box = document.createElement('div');
    document.body.append(box);
    const share = vi.fn();
    fillDetails(box, side(), detailsTarget(side()), { onShare: share });
    expect(box.querySelectorAll('.fm-det-stack .fm-det-stack-card').length).toBe(3);
    expect(box.querySelector('.fm-det-name')?.textContent).toBe('3 items');
    expect(kindsWords(items)).toBe('2 photos and 1 video');
    expect(box.textContent).toContain('4 KB together');
    expect(box.textContent).toMatch(/Changed.* to /);
    expect(box.textContent).toContain('My files › Holidays');
    await until(() => box.querySelector('.fm-det-avatar') && box.textContent.includes('Never ends'));
    expect([...box.querySelectorAll('.fm-det-who-words')].map((r) => r.textContent)).toEqual([
      'YouCan change and delete',
      'Everyone else at homeCan’t see these',
    ]);
    [...box.querySelectorAll('button')].find((b) => b.textContent === 'Share…')?.click();
    expect(share).toHaveBeenCalledWith(items); // Share for all three
  });

  it('the panel shows a new link at once (it waited for another selection before)', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'sam', role_id: 'user', scopes: ['files:write'] };
    let links = [];
    vi.mocked(api.get).mockImplementation(async (url) => (url === '/api/fs/share-links' ? links : {}));
    const aside = document.createElement('aside');
    document.body.append(aside);
    const one = { ...side(), selectedPaths: new Set([items[0].path]) };
    const win = {
      windowEl: document.body,
      selectedPaths: one.selectedPaths,
      fileList: items,
      currentPath: one.currentPath,
    };
    const panel = new DetailsPanel(win, aside);
    panel.toggle(true);
    await until(() => aside.textContent.includes('No link for this yet.'));
    links = [{ path: items[0].path, kind: 'download', is_active: true, expires_at: 0 }];
    KibotoEventBus.emit('fm:links', { path: items[0].path });
    await until(() => aside.textContent.includes('Never ends'));
    panel.toggle(false);
  });
});
