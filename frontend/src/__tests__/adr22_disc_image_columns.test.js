/** ADR 0022: a disc image opened as a read-only folder, and column view on desktops. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { api } from '../api.js';
import { showToast } from '../toast.js';
import { transferCenter } from '../components/transfer-center.js';
import * as iso from '../components/fm-disc-image.js';
import * as cols from '../components/fm-columns.js';
import { crumbParts, subfolders } from '../components/fm-breadcrumbs.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const IMG = '/mnt/user/Software/debian.iso';
const browse = {
  entries: [
    { name: 'install', inner: '/install', is_dir: true, size: 0, mtime: 1700000000, readable: true },
    { name: 'README.txt', inner: '/README.txt', is_dir: false, size: 12, mtime: 1700000000, readable: true },
    { name: 'tiny', inner: '/tiny', is_dir: false, size: 3, mtime: 0, readable: false },
  ],
  total: 3,
  inner: '/',
  label: 'DEBIAN',
  format: 'iso9660',
  hybrid: true,
  image: IMG,
  can_write: false,
};
const asleep = () => Object.assign(new Error('asleep'), { status: 428, error: 'cancelled' });

beforeEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  document.body.innerHTML = '';
  document.body.className = '';
  cols.forgetColumns();
  window._fmRoots = ['/mnt/user'];
});

describe('the location inside a disc image', () => {
  it('splits, joins and climbs locations', () => {
    expect(iso.isImageName('Win11.ISO')).toBe(true);
    expect(iso.isImageName('notes.txt')).toBe(false);
    expect(iso.splitImagePath(`${IMG}::/install/`)).toEqual({ image: IMG, inner: '/install' });
    expect(iso.splitImagePath(`${IMG}::`)).toEqual({ image: IMG, inner: '/' });
    expect(iso.splitImagePath('/mnt/user/a::b/c')).toBeNull();
    expect(iso.splitImagePath('/mnt/user/a::b/x.iso::/d')).toEqual({ image: '/mnt/user/a::b/x.iso', inner: '/d' });
    expect(iso.imagePath(IMG, 'install')).toBe(`${IMG}::/install`);
    expect(iso.imageParent(`${IMG}::/install/amd`)).toBe(`${IMG}::/install`);
    expect(iso.imageParent(`${IMG}::/install`)).toBe(`${IMG}::/`);
    expect(iso.imageParent(`${IMG}::/`)).toBe('/mnt/user/Software');
    expect(iso.imageParent('/mnt/user')).toBeNull();
    expect(iso.crumbName('debian.iso::')).toBe('debian.iso');
    expect(iso.crumbName('a::')).toBe('a::');
    expect(crumbParts(`${IMG}::/install`).map((p) => p.name)).toEqual([
      '/',
      'mnt',
      'user',
      'Software',
      'debian.iso',
      'install',
    ]);
  });

  it('lists a folder inside the image like any folder, read-only, without waking a disk in the background', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(browse);
    const res = await iso.imageListing(`${IMG}::/`, { background: true });
    expect(get.mock.calls[0][0]).toBe(`/api/fs/image/browse?image=${encodeURIComponent(IMG)}&inner=%2F&limit=5000`);
    expect(get.mock.calls[0][1]._confirmRetry).toBe(true);
    expect(res.can_write).toBe(false);
    expect(res.current).toBe(`${IMG}::/`);
    expect(res.dirs[0]).toMatchObject({ name: '..', path: '/mnt/user/Software' });
    expect(res.dirs[1]).toMatchObject({ name: 'install', path: `${IMG}::/install`, is_dir: true, in_image: true });
    expect(res.dirs[2]).toMatchObject({ ext: '.txt', mode: '0444', size: 12 });
    expect(res.disc_image).toMatchObject({ image: IMG, label: 'DEBIAN', hybrid: true, more: 0 });
    const dirsOnly = await iso.imageListing(`${IMG}::/`, { dirsOnly: true });
    expect(dirsOnly.dirs.map((d) => d.name)).toEqual(['install']);
    await expect(iso.imageListing('/mnt/user')).rejects.toThrow();
    const sub = await subfolders(`${IMG}::`);
    expect(sub.rows).toEqual([{ name: 'install', path: `${IMG}::/install` }]);
  });

  it('opens a file inside in a new tab or downloads it; one it cannot place is said so', () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    iso.openImageFile({ path: `${IMG}::/README.txt` });
    expect(open).toHaveBeenCalledWith(
      `/api/fs/image/file?image=${encodeURIComponent(IMG)}&inner=%2FREADME.txt`,
      '_blank',
      'noopener'
    );
    iso.openImageFile({ path: `${IMG}::/README.txt` }, true);
    expect(open.mock.calls[1][0]).toContain('&download=1');
    expect(iso.openImageFile({ path: `${IMG}::/tiny`, readable: false })).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining("can't be opened"), 'warning');
    expect(iso.imageFileUrl('/mnt/user/a.txt')).toBe('');
  });

  it('copies out as a transfer task, keeps both names, and refuses to paste into an image', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok', task_id: 't1', task: { id: 't1' } });
    const follow = vi.spyOn(transferCenter, 'followServerTask').mockImplementation(() => {});
    const res = await iso.copyOutOfImage([`${IMG}::/README.txt`, `${IMG}::/install`, `${IMG}::/`], '/mnt/user/Docs');
    expect(res).toEqual({ started: true });
    expect(post).toHaveBeenCalledWith('/api/fs/image/extract', {
      image: IMG,
      inner_paths: ['/README.txt', '/install'],
      destination_dir: '/mnt/user/Docs',
      on_conflict: 'keep_both',
    });
    expect(follow.mock.calls[0][1]).toMatchObject({ action: 'archive_extract' });
    expect(await iso.copyOutOfImage(['/mnt/user/a.txt'], `${IMG}::/install`)).toEqual({ started: false });
    post.mockRejectedValueOnce(new Error('no space'));
    expect(await iso.copyOutOfImage([`${IMG}::/README.txt`], '/mnt/user/Docs')).toEqual({ started: false });
    expect(showToast).toHaveBeenLastCalledWith(expect.stringContaining('no space'), 'error');
  });

  it('the strip says read-only, a hybrid image and what is not shown; reasons are in words', () => {
    const win = document.createElement('div');
    win.innerHTML = '<div class="fm-header-row"><span class="fm-col-mtime"></span></div>';
    document.body.append(win);
    const fm = { windowEl: win, colMtime: win.querySelector('.fm-col-mtime') };
    const bar = iso.imageBar(fm, { disc_image: { image: IMG, hybrid: true, more: 2 } });
    expect(bar?.textContent).toContain('Inside debian.iso. Read-only.');
    expect(bar?.textContent).toContain('startup disk');
    expect(bar?.textContent).toContain('2 more items are not shown.');
    iso.imageBar(fm, { dirs: [] });
    expect(bar?.hidden).toBe(true);
    expect(iso.imageBar({ windowEl: null }, { disc_image: {} })).toBeNull();
    expect(iso.imageFailReason({ error: 'too_complex' })).toContain('too many files');
    expect(iso.imageFailReason({ error: 'not_an_image' })).toContain("can't be opened as a disc image");
    expect(iso.imageFailReason({ error: 'no_reader' })).toContain("can't read disc images");
    expect(iso.imageFailReason({ error: 'busy' })).toContain('Try again in a minute');
    expect(iso.imageFailReason({ error: 'overclaimed' })).toContain('more space than the image holds');
    expect(iso.imageFailReason({ error: 'x' })).toBe('');
  });
});

describe('the File Explorer inside an image', () => {
  it('opens a .iso as a folder from the menu, read-only, and climbs out with Up', async () => {
    const { FileManagerWindow, executeTransferWithConflictCheck } = await import('../components/file-manager.js');
    vi.spyOn(api, 'get').mockImplementation(async (url) =>
      String(url).startsWith('/api/fs/image/browse')
        ? browse
        : { current: '/mnt/user/Software', dirs: [], roots: ['/mnt/user'] }
    );
    const fm = new FileManagerWindow('fm-iso', 'fm-iso', '/mnt/user/Software');
    await fm.loadPath(`${IMG}::/`);
    expect(fm.currentPath).toBe(`${IMG}::/`);
    expect(fm.canWrite).toBe(false);
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    fm.openListItem(fm.allEntries.find((f) => f.name === 'README.txt'));
    expect(open.mock.calls[0][0]).toContain('/api/fs/image/file?');
    await fm.handleAction('download', `${IMG}::/README.txt`, 'README.txt');
    expect(open.mock.calls[1][0]).toContain('download=1');
    await fm.handleAction('preview', `${IMG}::/README.txt`, 'README.txt');
    expect(open).toHaveBeenCalledTimes(3);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ task_id: 't2' });
    vi.spyOn(transferCenter, 'followServerTask').mockImplementation(() => {});
    await executeTransferWithConflictCheck([`${IMG}::/README.txt`], '/mnt/user/Docs', 'move');
    expect(post.mock.calls[0][0]).toBe('/api/fs/image/extract');
    const load = vi.spyOn(fm, 'loadPath').mockResolvedValue(undefined);
    fm.goUp();
    expect(load).toHaveBeenCalledWith('/mnt/user/Software');
  });

  it('a damaged image says why in words', async () => {
    const { FileManagerWindow } = await import('../components/file-manager.js');
    vi.spyOn(api, 'get').mockRejectedValue(Object.assign(new Error('x'), { status: 422, error: 'too_complex' }));
    const fm = new FileManagerWindow('fm-iso2', 'fm-iso2', '/mnt/user/Software');
    const failed = vi.spyOn(fm, 'showLoadFailed').mockImplementation(() => {});
    await fm.loadPath(`${IMG}::/`);
    expect(failed).toHaveBeenCalledWith(`${IMG}::/`, expect.stringContaining('too many files'));
  });

  it('right-click offers "Open as folder" on an image, and inside one only open, download and copy', async () => {
    const { FmContextMenu } = await import('../components/file-manager-helpers.js');
    const load = vi.fn();
    const fm = {
      canWrite: true,
      currentPath: '/mnt/user/Software',
      selectedPaths: new Set([IMG]),
      loadPath: load,
      uploadFolder: vi.fn(),
    };
    const menu = new FmContextMenu(fm);
    const ev = { preventDefault() {}, stopPropagation() {}, clientX: 5, clientY: 5 };
    menu.show(ev, { name: 'debian.iso', path: IMG, is_dir: false });
    const el = document.getElementById('fm-context-menu');
    expect(el.querySelector('[data-act="open-image"]')).not.toBeNull();
    menu.handleAction('open-image');
    expect(load).toHaveBeenCalledWith(`${IMG}::/`);
    fm.selectedPaths = new Set();
    menu.show(ev, null);
    expect(el.querySelector('[data-act="upload-folder"]')).not.toBeNull();
    menu.handleAction('upload-folder');
    expect(fm.uploadFolder).toHaveBeenCalled();
    fm.currentPath = `${IMG}::/`;
    fm.canWrite = false;
    fm.selectedPaths = new Set([`${IMG}::/README.txt`]);
    const inside = { name: 'README.txt', path: `${IMG}::/README.txt`, is_dir: false };
    menu.show(ev, inside);
    const acts = [...el.querySelectorAll('[data-act]')].map((b) => b.dataset.act);
    expect(acts).toEqual(['preview', 'image-download', 'copy']);
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    menu.handleAction('image-download');
    menu.handleAction('preview');
    expect(open).toHaveBeenCalledTimes(2);
  });
});

describe('column view', () => {
  const entry = (path, is_dir = true) => ({ name: path.split('/').pop(), path, is_dir, size: 5, mtime: 1700000000 });

  /** A File Explorer window as far as column view needs one. */
  function fakeFm(path, fileList) {
    const windowEl = document.createElement('div');
    const list = document.createElement('div');
    const spacer = document.createElement('div');
    windowEl.append(spacer, list);
    document.body.append(windowEl);
    return {
      windowEl,
      list,
      spacer,
      viewport: windowEl,
      currentPath: path,
      fileList,
      selectedPaths: new Set(),
      lastSelectedIndex: -1,
      showHidden: false,
      pane: { resetSelection: vi.fn() },
      loadPath: vi.fn().mockResolvedValue(undefined),
      openListItem: vi.fn(),
      updateRowSelectionUI() {
        cols.columnsSelectionChanged(this);
      },
      updateSelectionToolbar: vi.fn(),
      contextMenu: { show: vi.fn() },
    };
  }

  it('knows the folders on the way, within the server places', () => {
    expect(cols.parentOf('/mnt/user/Photos/2024')).toBe('/mnt/user/Photos');
    expect(cols.parentOf('/mnt')).toBe('/');
    expect(cols.parentOf('/')).toBeNull();
    expect(cols.parentOf(`${IMG}::/install`)).toBe(`${IMG}::/`);
    expect(cols.waysTo('/mnt/user/Photos/2024/05')).toEqual(['/mnt/user', '/mnt/user/Photos', '/mnt/user/Photos/2024']);
    expect(cols.waysTo(`${IMG}::/install`, ['/mnt/user'])).toEqual(['/mnt/user', '/mnt/user/Software', `${IMG}::/`]);
    expect(cols.waysTo('/a/b/c/d', [], 2)).toEqual(['/a/b', '/a/b/c']);
  });

  it('falls back to the list on a phone or in a narrow window', () => {
    const fm = fakeFm('/mnt/user', []);
    expect(cols.columnsFit(fm)).toBe(true);
    Object.defineProperty(fm.windowEl, 'clientWidth', { configurable: true, value: 500 });
    expect(cols.columnsFit(fm)).toBe(false);
    Object.defineProperty(fm.windowEl, 'clientWidth', { configurable: true, value: 900 });
    expect(cols.columnsFit(fm)).toBe(true);
    document.body.classList.add('mobile-mode');
    expect(cols.columnsFit(fm)).toBe(false);
  });

  it('lists each folder once for a while, three at most at a time, and an asleep one is not woken', async () => {
    let inFlight = 0;
    let most = 0;
    const get = vi.spyOn(api, 'get').mockImplementation(async (url, opts) => {
      inFlight++;
      most = Math.max(most, inFlight);
      await new Promise((r) => setTimeout(r, 5));
      inFlight--;
      if (String(url).includes('Sleepy') && opts?._confirmRetry) throw asleep();
      if (String(url).includes('Broken')) throw new Error('boom');
      return {
        dirs: [entry('/mnt/user/b'), entry('/mnt/user/a.txt', false), entry('/mnt/user/A'), { name: '..', path: '/' }],
      };
    });
    const got = await Promise.all(['/1', '/2', '/3', '/4', '/5'].map((p) => cols.listFolder(p)));
    expect(most).toBeLessThanOrEqual(3);
    expect(got[0].rows.map((r) => r.name)).toEqual(['A', 'b', 'a.txt']);
    const calls = get.mock.calls.length;
    await cols.listFolder('/1');
    expect(get.mock.calls.length).toBe(calls);
    expect((await cols.listFolder('/mnt/Sleepy')).state).toBe('asleep');
    expect((await cols.listFolder('/mnt/Broken')).state).toBe('failed');
    const woke = await cols.listFolder('/mnt/Sleepy', { wake: true });
    expect(woke.state).toBe('ok');
    expect(get.mock.calls.at(-1)[1]).toEqual({});
  });

  it('draws the way, the current folder and a preview; an asleep column shows "Show anyway"', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url, opts) => {
      if (String(url).includes(encodeURIComponent('/mnt/user/Photos')) && opts?._confirmRetry) throw asleep();
      return { dirs: [entry('/mnt/user/Photos'), entry('/mnt/user/Music'), entry('/mnt/user/.hidden')] };
    });
    const files = [
      { name: '..', path: '/mnt/user/Photos', is_dir: true },
      entry('/mnt/user/Photos/2024/a.jpg', false),
      entry('/mnt/user/Photos/2024/May'),
    ];
    const fm = fakeFm('/mnt/user/Photos/2024', files);
    const wrap = cols.renderColumns(fm);
    expect(wrap.getAttribute('role')).toBe('group');
    const columns = wrap.querySelectorAll('.fm-mcol[role="listbox"]');
    expect([...columns].map((c) => c.dataset.level)).toEqual(['1', '2', '3']);
    await vi.waitFor(() => expect(columns[0].querySelectorAll('.fm-mcol-row').length).toBe(2));
    const onPath = columns[0].querySelector('.fm-mcol-row.is-on-path');
    expect(onPath?.dataset.path).toBe('/mnt/user/Photos');
    await vi.waitFor(() => expect(columns[1].querySelector('.fm-mcol-wake')).not.toBeNull());
    expect(columns[1].textContent).toContain('Asleep.');
    /** @type {HTMLButtonElement} */ (columns[1].querySelector('.fm-mcol-wake')).click();
    await vi.waitFor(() => expect(columns[1].querySelectorAll('.fm-mcol-row').length).toBe(2));
    const current = wrap.querySelector('.fm-mcol-current');
    const rows = current.querySelectorAll('.fm-mcol-row');
    expect(rows.length).toBe(2);
    expect(wrap.querySelector('.fm-mcol-preview').hidden).toBe(true);
    rows[0].dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect([...fm.selectedPaths]).toEqual(['/mnt/user/Photos/2024/a.jpg']);
    const preview = wrap.querySelector('.fm-mcol-preview');
    expect(preview.hidden).toBe(false);
    expect(preview.textContent).toContain('a.jpg');
    /** @type {HTMLButtonElement} */ (preview.querySelector('.fm-mcol-open')).click();
    expect(fm.openListItem).toHaveBeenCalled();
    current
      .querySelectorAll('.fm-mcol-row')[1]
      .dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true }));
    expect(fm.selectedPaths.size).toBe(2);
    current
      .querySelectorAll('.fm-mcol-row')[1]
      .dispatchEvent(new MouseEvent('click', { bubbles: true, metaKey: true }));
    expect(fm.selectedPaths.size).toBe(1);
    current.querySelectorAll('.fm-mcol-row')[1].dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    expect(fm.openListItem).toHaveBeenCalledTimes(2);
    current.querySelectorAll('.fm-mcol-row')[1].dispatchEvent(new MouseEvent('contextmenu', { bubbles: true }));
    expect(fm.contextMenu.show).toHaveBeenCalled();
    columns[0].querySelector('.fm-mcol-row').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(fm.loadPath).toHaveBeenCalled();
    expect(cols.renderColumns(fm)).toBe(wrap); // the same folder: the columns stay
  });

  it('Left goes back a column with the folder selected, Right opens the selected folder', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ dirs: [] });
    const fm = fakeFm('/mnt/user/Photos', [entry('/mnt/user/Photos/May'), entry('/mnt/user/Photos/x.jpg', false)]);
    fm.loadPath = vi.fn(async (p) => {
      fm.currentPath = p;
      fm.fileList = [entry('/mnt/user/Photos')];
    });
    cols.renderColumns(fm);
    const key = (k, extra = {}) => ({ key: k, preventDefault: vi.fn(), stopPropagation: vi.fn(), ...extra });
    expect(cols.columnKey(fm, key('ArrowDown'))).toBe(false);
    expect(cols.columnKey(fm, key('ArrowLeft', { altKey: true }))).toBe(false);
    fm.selectedPaths.add('/mnt/user/Photos/May');
    expect(cols.columnKey(fm, key('ArrowRight'))).toBe(true);
    expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user/Photos/May');
    fm.loadPath.mockClear();
    fm.currentPath = '/mnt/user/Photos';
    expect(cols.columnKey(fm, key('ArrowLeft'))).toBe(true);
    await vi.waitFor(() => expect(fm.loadPath).toHaveBeenCalledWith('/mnt/user'));
    await vi.waitFor(() => expect([...fm.selectedPaths]).toEqual(['/mnt/user/Photos']));
    const empty = fakeFm('/mnt/user/Empty', []);
    expect(cols.renderColumns(empty).querySelector('.fm-mcol-current').textContent).toContain('This folder is empty.');
    expect(cols.columnKey(fakeFm('/x', []), key('ArrowLeft'))).toBe(false);
  });

  it('the File Explorer switches to columns and back, and remembers the choice', async () => {
    const fmMod = await import('../components/file-manager.js');
    const { startingView } = await import('../components/fm-view-prefs.js');
    expect(startingView({ view: 'column' }).view).toBe('column');
    vi.spyOn(api, 'get').mockResolvedValue({ current: '/mnt/user', dirs: [], roots: ['/mnt/user'] });
    vi.spyOn(api, 'put').mockResolvedValue({});
    localStorage.clear();
    document.body.innerHTML = '<div id="desktop"></div>';
    window._fmInitialized = false;
    delete document._fmDocKbBound;
    fmMod.initFileManager();
    const inst = fmMod.getActiveFmInstance();
    fmMod.setFmStateForTesting({
      fileList: [entry('/mnt/user/Photos'), entry('/mnt/user/a.txt', false)],
      selectedPaths: [],
    });
    inst.currentPath = '/mnt/user';
    expect(inst.windowEl.querySelector('.fm-btn-view-column')).not.toBeNull();
    inst.setViewMode('column');
    expect(inst.windowEl.classList.contains('fm-mode-column')).toBe(true);
    expect(inst.list.querySelector('.fm-mcols')).not.toBeNull();
    expect(localStorage.getItem('kiboto_fm_view_mode')).toBe('column');
    inst.selectedPaths.add('/mnt/user/a.txt');
    inst.lastSelectedIndex = 1;
    inst.updateRowSelectionUI();
    expect(inst.list.querySelector('.fm-mcol-preview').hidden).toBe(false);
    const ev = new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true });
    inst.handleKeydown(ev);
    inst.setViewMode('list');
    expect(inst.list.querySelector('.fm-mcols')).toBeNull();
    expect(inst.windowEl.classList.contains('fm-mode-column')).toBe(false);
  });
});
