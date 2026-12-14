// filescv-c: the Files Settings controls the board FilesSettings draws and the app lacked, each a
// real setting the app obeys: Look (photo folders as a grid, name endings, dates), Pictures of files
// (Always, a size limit, folder sizes), Safety (the ending warning, a drag onto another drive), and the
// Household's locked bin switch, who may make links, search's own switch with Choose folders, and the
// upload menus.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  initFileManager,
  openNewFileManagerWindow,
  closeAllFileManagerWindows,
  mostlyPictures,
} from '../components/file-manager.js';
import { DockManager } from '../components/dock/dock-manager.js';
import {
  filesChoices,
  wantsPicture,
  listName,
  endingOf,
  canMakeLinks,
  noteLinkRule,
  learnLinkRule,
} from '../components/fm-view-prefs.js';
import { dropAction, markDrop, settleDrop } from '../components/fm-drop.js';
import { openFilesSettings, readsSummary } from '../components/fm-settings.js';
import { shortDate } from '../components/fm-kinds.js';
import { api } from '../api.js';
import { showConfirmToast } from '../toast.js';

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

const NOW = new Date('2026-12-09T14:05:00Z');
const person = (files) => ({ role_id: 'adult', scopes: ['shares:read'], preferences: { files } });
const q = (s) => /** @type {any} */ (document.querySelector(s));
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};
function change(sel, value) {
  const el = q(sel);
  if (el.type === 'checkbox') el.checked = value;
  else el.value = String(value);
  el.dispatchEvent(new Event('change', { bubbles: true }));
}

afterEach(() => {
  delete (/** @type {any} */ (globalThis).kibotoUser);
  noteLinkRule('adults');
  document.body.innerHTML = '';
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe('the person’s new choices (fm-view-prefs.js)', () => {
  it('start as Files was, and take only what is offered', () => {
    expect(filesChoices(null)).toMatchObject({
      photo_grid: true,
      endings: true,
      dates: 'relative',
      thumb_max_mb: 0,
      folder_sizes: 'size',
      warn_ending: true,
      drag_other: 'copy',
    });
    const c = filesChoices({
      thumbs: 'always',
      thumb_max_mb: 100,
      dates: 'date',
      drag_other: 'ask',
      folder_sizes: 'x',
    });
    expect(c).toMatchObject({
      thumbs: 'always',
      thumb_max_mb: 100,
      dates: 'date',
      drag_other: 'ask',
      folder_sizes: 'size',
    });
    expect(filesChoices({ thumb_max_mb: 7 }).thumb_max_mb).toBe(0);
  });

  it('photo folders as a grid and the ending warning start on; an explicit off stays off', () => {
    for (const nothing of [null, {}, { view: 'list' }]) {
      expect(filesChoices(nothing)).toMatchObject({ photo_grid: true, warn_ending: true });
    }
    expect(filesChoices({ photo_grid: false, warn_ending: false })).toMatchObject({
      photo_grid: false,
      warn_ending: false,
    });
  });

  it('a picture is skipped over the size limit and when pictures are off', () => {
    const big = { name: 'a.jpg', size: 200 * 1024 * 1024 };
    expect(wantsPicture(big, filesChoices({}))).toBe(true);
    expect(wantsPicture(big, filesChoices({ thumb_max_mb: 100 }))).toBe(false);
    expect(wantsPicture({ name: 'a.jpg', size: 1024 }, filesChoices({ thumb_max_mb: 100 }))).toBe(true);
    expect(wantsPicture({ name: 'a.jpg' }, filesChoices({ thumb_max_mb: 20 }))).toBe(true); // no size known
    expect(wantsPicture({ name: 'a.jpg', size: 1 }, filesChoices({ thumbs: 'never' }))).toBe(false);
  });

  it('name endings hide in lists only, never on folders or hidden files', () => {
    const off = filesChoices({ endings: false });
    expect(listName({ name: 'IMG_2041.HEIC' }, off)).toBe('IMG_2041');
    expect(listName({ name: 'IMG_2041.HEIC' }, filesChoices({}))).toBe('IMG_2041.HEIC');
    expect(listName({ name: 'v1.2', is_dir: true }, off)).toBe('v1.2');
    expect(listName({ name: '.bashrc' }, off)).toBe('.bashrc');
    expect([endingOf('a.JPG'), endingOf('.env'), endingOf('plain'), endingOf('dot.')]).toEqual(['.jpg', '', '', '']);
  });

  it('with "Administrators" only they get the link buttons; kids and guests never', async () => {
    const adult = person({});
    const admin = { role_id: 'admin', scopes: ['*'], preferences: {} };
    expect(canMakeLinks(adult)).toBe(true);
    noteLinkRule('admins');
    expect(canMakeLinks(adult)).toBe(false);
    expect(canMakeLinks(admin)).toBe(true);
    noteLinkRule('everyone');
    expect(canMakeLinks({ role_id: 'kid', scopes: [] })).toBe(false);
    noteLinkRule('nonsense'); // ignored
    expect(canMakeLinks(adult)).toBe(true);
    vi.mocked(api.get).mockResolvedValue({ links: { who: 'admins' } });
    await learnLinkRule();
    expect(canMakeLinks(adult)).toBe(false);
  });
});

describe('a drag onto another drive (fm-drop.js)', () => {
  it('copies, moves or asks as the person chose; one drive always moves', () => {
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', {}, '', 'copy')).toBe('copy');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', {}, '', 'move')).toBe('move');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', {}, '', 'ask')).toBe('ask');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/user/Films/Old', {}, '', 'ask')).toBe('move');
    expect(dropAction(['/mnt/user/Films/a.mkv'], '/mnt/fast', { altKey: true }, '', 'move')).toBe('copy');
    globalThis.kibotoUser = person({ drag_other: 'ask' });
    const el = document.createElement('div');
    expect(markDrop(el, { paths: ['/mnt/user/Films/a.mkv'] }, '/mnt/fast', {})).toBe('copy'); // the pointer's effect
    expect(el.getAttribute('data-drop')).toBe('Move or copy?');
  });

  it('the question answers Move here, Copy here, or nothing when closed', async () => {
    expect(await settleDrop('copy', 2)).toBe('copy');
    const asked = settleDrop('ask', 2);
    await until(() => q('#fm-drop-ask [data-drop="move"]'));
    expect(q('#fm-drop-ask').textContent).toContain('Items: 2');
    q('#fm-drop-ask [data-drop="move"]').click();
    expect(await asked).toBe('move');
    const closed = settleDrop('ask', 1);
    await until(() => q('#fm-drop-ask .fm-clash-x'));
    q('#fm-drop-ask .fm-clash-x').click();
    expect(await closed).toBe(null);
  });
});

describe('in a window', () => {
  const entries = (path, names) =>
    names.map((n, i) => ({
      name: n,
      path: `${path}/${n}`,
      is_dir: !n.includes('.'),
      size: n.includes('.') ? 4096 : null,
      mtime: NOW.getTime() / 1000 - 86400 * (i + 3),
    }));
  const FOLDERS = {
    '/mnt/user/Photos': ['IMG_1.jpg', 'IMG_2.jpg', 'IMG_3.HEIC', 'clip.mov', 'notes.txt'],
    '/mnt/user/Docs': ['plan.txt', 'sub', 'budget.ods'],
  };
  let moved;

  beforeEach(() => {
    moved = [];
    document.body.innerHTML =
      '<div id="desktop"><div id="fm-desktop-icon"></div></div><div id="os-dock-container"><div id="os-dock"></div></div>';
    window.DockManager = DockManager;
    DockManager.windows = {};
    localStorage.clear();
    vi.mocked(api.get).mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/browse')) {
        const path = decodeURIComponent(u.match(/path=([^&]*)/)?.[1] || '/mnt/user/Docs');
        return { current: path, dirs: entries(path, FOLDERS[path] || []), roots: ['/mnt/user'], can_write: true };
      }
      return {};
    });
    vi.mocked(api.post).mockImplementation(async (url, body) => {
      if (String(url).includes('folder-sizes'))
        return { sizes: Object.fromEntries(body.paths.map((p) => [p, { state: 'ok', bytes: 2048, items: 7 }])) };
      if (String(url).includes('rename')) moved.push(body);
      return {};
    });
    vi.mocked(api.put).mockResolvedValue({});
    window._fmInitialized = false;
    delete document._fmDocKbBound;
    initFileManager();
  });

  afterEach(() => {
    closeAllFileManagerWindows();
    delete window.DockManager;
  });

  async function open(path) {
    const win = openNewFileManagerWindow(path);
    await until(() => win.fileList.length > 0 && win.list.children.length > 0);
    return win;
  }

  it('a folder of mostly pictures opens as a grid when chosen; the list comes back elsewhere, unsaved', async () => {
    expect(mostlyPictures(entries('/x', FOLDERS['/mnt/user/Photos']))).toBe(true);
    expect(mostlyPictures(entries('/x', ['a.jpg', 'b.jpg', 'c.txt', 'd.txt', 'e.txt']))).toBe(false);
    globalThis.kibotoUser = person({ view: 'list', photo_grid: true });
    const win = await open('/mnt/user/Photos');
    expect(win.viewMode).toBe('icon');
    expect(win.filesView().view).toBe('list'); // saved as the person's own view
    await win.loadPath('/mnt/user/Docs');
    expect(win.viewMode).toBe('list');
    globalThis.kibotoUser = person({ view: 'list', photo_grid: false });
    await win.loadPath('/mnt/user/Photos');
    expect(win.viewMode).toBe('list');
  });

  it('with nothing saved a photo folder opens as a grid and a rename asks before changing the ending', async () => {
    globalThis.kibotoUser = person({});
    const win = await open('/mnt/user/Photos');
    expect(win.viewMode).toBe('icon');
    vi.mocked(showConfirmToast).mockImplementationOnce((_t, _m, _ok, no) => no());
    await win.renameItem('/mnt/user/Photos/notes.txt', 'notes.md');
    expect(showConfirmToast).toHaveBeenCalledTimes(1);
    expect(moved).toEqual([]);
  });

  it('choosing a view in a photo folder makes it the person’s own', async () => {
    globalThis.kibotoUser = person({ view: 'list', photo_grid: true });
    const win = await open('/mnt/user/Photos');
    win.setViewMode('icon');
    expect(win._photoGrid).toBe(null);
    expect(globalThis.kibotoUser.preferences.files.view).toBe('icon');
  });

  it('rows follow name endings, dates and folder sizes', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(NOW);
    globalThis.kibotoUser = person({ endings: false, dates: 'date', folder_sizes: 'items' });
    const win = await open('/mnt/user/Docs');
    await until(() => win.list.querySelector('.fm-row[data-name="sub"] .fm-col-size')?.textContent);
    const text = (name, col) => win.list.querySelector(`.fm-row[data-name="${name}"] ${col}`)?.textContent.trim();
    expect(text('plan.txt', '.fm-name-text')).toBe('plan');
    expect(text('plan.txt', '.fm-col-mtime')).toBe(shortDate(entries('/x', FOLDERS['/mnt/user/Docs'])[0].mtime));
    expect(text('sub', '.fm-col-size')).toBe('7 items');
    globalThis.kibotoUser = person({ folder_sizes: 'off' });
    win.renderViewport();
    expect(text('sub', '.fm-col-size')).toBe('');
    expect(text('plan.txt', '.fm-name-text')).toBe('plan.txt');
  });

  it('a picture asks to wake its drive only with "Always"', async () => {
    globalThis.kibotoUser = person({ view: 'list', thumbs: 'always', photo_grid: false });
    const win = await open('/mnt/user/Photos');
    expect(win.list.querySelector('.fm-row-thumb')?.getAttribute('src')).toContain('wake=1');
    globalThis.kibotoUser = person({ view: 'list', photo_grid: false });
    win.renderViewport();
    win.list.querySelectorAll('.fm-row').forEach((r) => delete (/** @type {HTMLElement} */ (r).dataset.key));
    win.renderViewport();
    expect(win.list.querySelector('.fm-row-thumb')?.getAttribute('src')).not.toContain('wake=1');
  });

  it('a rename that changes the ending asks first when the person chose it', async () => {
    globalThis.kibotoUser = person({ warn_ending: true });
    const win = await open('/mnt/user/Docs');
    vi.mocked(showConfirmToast).mockImplementationOnce((_t, _m, _ok, no) => no());
    await win.renameItem('/mnt/user/Docs/plan.txt', 'plan.md');
    expect(moved).toEqual([]);
    expect(vi.mocked(showConfirmToast).mock.calls[0][1]).toContain('From .txt to .md');
    vi.mocked(showConfirmToast).mockImplementationOnce((_t, _m, ok) => ok());
    await win.renameItem('/mnt/user/Docs/plan.txt', 'plan.md');
    expect(moved).toEqual([{ path: '/mnt/user/Docs/plan.txt', new_name: 'plan.md' }]);
    await win.renameItem('/mnt/user/Docs/plan.txt', 'Plan.txt'); // the same ending: no question
    expect(showConfirmToast).toHaveBeenCalledTimes(2);
    expect(moved).toHaveLength(2);
  });

  it('a drop onto another drive asks, and nothing happens when the question is closed', async () => {
    globalThis.kibotoUser = person({ drag_other: 'ask' });
    const win = await open('/mnt/user/Docs');
    const payload = JSON.stringify({ paths: ['/mnt/fast/clip.mov'], at: Date.now() });
    const e = /** @type {any} */ ({
      dataTransfer: { types: ['application/json'], getData: () => payload },
      shiftKey: false,
      altKey: false,
    });
    const going = win.dropOnto(e, '/mnt/user/Docs');
    await until(() => q('#fm-drop-ask .fm-clash-x'));
    q('#fm-drop-ask .fm-clash-x').click();
    await going;
    expect(vi.mocked(api.post).mock.calls.some(([u]) => String(u).includes('transfer'))).toBe(false);
  });
});

describe('Files’ Settings (fm-settings.js)', () => {
  const HOUSEHOLD = {
    bin: { keep_days: 30, max_percent: 10 },
    links: { default_days: 7, allow_no_end: true, always_password: false, upload_mb: 5120, who: 'adults' },
    uploads: { max_file_gb: 0, unfinished_days: 3, server_gb: 64 },
    search: { inside: null, on: true },
    choices: {
      keep_days: [7, 14, 30, 60, 90],
      max_percent: [5, 10, 20, 30],
      link_days: [1, 7, 30],
      upload_mb: [1024, 5120],
      link_who: ['admins', 'adults', 'everyone'],
      max_file_gb: [0, 1, 5, 20, 64, 100],
      unfinished_days: [1, 3, 7, 14],
    },
    links_away: false,
    can_change: true,
  };
  const INDEX = {
    covered: true,
    can_add: true,
    index_all_homes: false,
    folders: [
      { name: 'Documents', path: '/mnt/user/Documents', reads: false },
      { name: 'Photos', path: '/mnt/user/Photos', reads: true },
    ],
  };

  beforeEach(() => {
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/fs/settings') return HOUSEHOLD;
      if (url === '/api/fs/content-index') return structuredClone(INDEX);
      throw new Error(url);
    });
    vi.mocked(api.put).mockResolvedValue({});
    vi.mocked(api.post).mockResolvedValue({});
    vi.mocked(api.delete).mockResolvedValue({});
  });

  it('For me draws the board’s controls and saves each with the account', async () => {
    vi.useFakeTimers({ toFake: ['Date', 'setTimeout', 'clearTimeout'] });
    vi.setSystemTime(NOW);
    globalThis.kibotoUser = person({});
    await openFilesSettings(null);
    expect(q('[data-cfg="photo_grid"]').checked).toBe(true); // on until the person turns it off
    expect(q('[data-cfg="endings"]').checked).toBe(true);
    expect(q('[data-cfg="dates"]').value).toBe('relative');
    expect(q('[data-ctl="dates"] [data-v="date"]').textContent).toBe(shortDate(NOW.getTime() / 1000));
    expect(q('[data-ctl="thumbs"] [data-v="always"]').textContent).toContain('May wake sleeping drives.');
    expect(q('[data-cfg="thumb_max_mb"]').value).toBe('0');
    expect(q('[data-cfg="folder_sizes"]').value).toBe('size');
    expect(q('[data-cfg="warn_ending"]').checked).toBe(true);
    expect(q('[data-cfg="drag_other"]').value).toBe('copy');
    change('[data-cfg="photo_grid"]', false);
    change('[data-cfg="endings"]', false);
    change('[data-cfg="thumb_max_mb"]', 100);
    change('[data-cfg="drag_other"]', 'ask');
    change('[data-cfg="warn_ending"]', false);
    vi.runOnlyPendingTimers(); // the debounced save
    expect(api.put).toHaveBeenCalledWith(
      '/api/auth/me/preferences',
      expect.objectContaining({
        files: expect.objectContaining({
          photo_grid: false,
          endings: false,
          thumb_max_mb: 100,
          drag_other: 'ask',
          warn_ending: false,
        }),
      })
    );
  });

  it('Household: a locked bin switch, who may make links, search’s switch and the upload menus', async () => {
    globalThis.kibotoUser = { role_id: 'admin', scopes: ['*'], preferences: {} };
    const kib = vi.fn();
    /** @type {any} */ (window).openKibWindow = kib;
    await openFilesSettings(null, 'household');
    const locked = q('#fm-cfg-household input[disabled]');
    expect(locked.checked && locked.title).toBeTruthy();
    expect(q('[data-cfg="links.who"]').value).toBe('adults');
    change('[data-cfg="links.who"]', 'admins');
    expect(api.put).toHaveBeenCalledWith('/api/fs/settings', { links: { who: 'admins' } });
    expect(q('[data-who-note]').textContent).toBe('Only administrators make links.');
    expect(canMakeLinks(person({}))).toBe(false);
    const head = q('.fm-cfg-card-head [data-cfg="search.inside"]');
    expect(head.checked).toBe(true);
    change('[data-cfg="search.inside"]', false);
    expect(api.put).toHaveBeenCalledWith('/api/fs/settings', { search: { inside: false } });
    expect(q('[data-reads]').hasAttribute('data-off')).toBe(true);
    expect(q('[data-reads-list]').textContent).toBe('Photos');
    change('[data-cfg="uploads.max_file_gb"]', 20);
    expect(api.put).toHaveBeenCalledWith('/api/fs/settings', { uploads: { max_file_gb: 20 } });
    change('[data-cfg="uploads.unfinished_days"]', 7);
    expect(api.put).toHaveBeenCalledWith('/api/fs/settings', { uploads: { unfinished_days: 7 } });
    expect(q('[data-ctl="uploads.max_file_gb"] .fm-pick-val').textContent).toBe('20 GB');
    q('[data-cfg-go="kib"]').click();
    expect(kib).toHaveBeenCalledWith('settings');
    delete (/** @type {any} */ (window).openKibWindow);
  });

  it('Choose folders… ticks a folder in and out of what search reads', async () => {
    globalThis.kibotoUser = { role_id: 'admin', scopes: ['*'], preferences: {} };
    await openFilesSettings(null, 'household');
    q('[data-cfg-go="folders"]').click();
    await until(() => q('#fm-cfg-folders [data-folder="/mnt/user/Documents"]'));
    const docs = q('#fm-cfg-folders [data-folder="/mnt/user/Documents"]');
    docs.checked = true;
    docs.dispatchEvent(new Event('change'));
    await until(() => vi.mocked(api.post).mock.calls.length);
    expect(api.post).toHaveBeenCalledWith('/api/fs/content-index', { path: '/mnt/user/Documents' });
    await until(() => q('[data-reads-list]').textContent === 'Household folders');
    const photos = q('#fm-cfg-folders [data-folder="/mnt/user/Photos"]');
    photos.checked = false;
    photos.dispatchEvent(new Event('change'));
    await until(() => vi.mocked(api.delete).mock.calls.length);
    expect(api.delete).toHaveBeenCalledWith('/api/fs/content-index?path=%2Fmnt%2Fuser%2FPhotos');
    await until(() => q('[data-reads-list]').textContent === 'Documents');
    vi.mocked(api.delete).mockRejectedValueOnce(new Error('no'));
    docs.checked = false;
    docs.dispatchEvent(new Event('change'));
    await until(() => docs.checked === true); // a refused change is put back
  });

  it('says which folders search reads in plain words', () => {
    expect(readsSummary([])).toBe('None yet');
    expect(readsSummary([{ name: 'A', reads: true }])).toBe('Household folders');
    expect(
      readsSummary([
        { name: 'A', reads: true },
        { name: 'B', reads: false },
      ])
    ).toBe('A');
  });
});
