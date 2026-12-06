// File Explorer phase 2, its parts: search filters, Recent, Rename several, Properties, the
// preview pane, the share sheet's links and QR code, and the clash dialog's two columns.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showActionToast } from '../toast.js';
import {
  TYPES,
  noFilters,
  narrowing,
  filtersOn,
  sinceSeconds,
  sizeRange,
  searchUrl,
  renderFilterBar,
  showFilterBar,
} from '../components/fm-search-panel.js';
import { actionWord, recentEntries, loadRecent, placeNote } from '../components/fm-recent.js';
import {
  splitName,
  replaced,
  numberedNames,
  dateStamp,
  datedNames,
  planNames,
  takenDates,
  openBatchRename,
  undoBatch,
} from '../components/fm-batch-rename.js';
import { lastUndo, rememberUndo, undoLast, forgetUndo } from '../components/fm-undo.js';
import {
  isAdmin,
  parentOf,
  sizeWords,
  shareOf,
  groupWords,
  modeWords,
  openProperties,
} from '../components/fm-properties.js';
import { openFmDialog, infoRow } from '../components/fm-dialog.js';
import { previewWanted, previewKind, PreviewPane } from '../components/fm-preview-pane.js';
import { linkUrl, linkToken, linkWords, drawQr, qrToggle, showLinkList } from '../components/fm-share-sheet.js';
import { askConflicts, compareSides } from '../components/fm-conflict-dialog.js';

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

vi.mock('../components/remote-access.js', () => ({
  qrSvg: vi.fn(async (text) => `<svg xmlns="http://www.w3.org/2000/svg" data-text="${text}"><rect/></svg>`),
}));

const flush = () => new Promise((r) => setTimeout(r, 0));
// waits up to 5 s (a busy test machine draws slowly) and fails with what it waited for, never silently
const until = async (fn, tries = 500) => {
  for (let i = 0; i < tries; i++) {
    if (fn()) return;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`gave up waiting for: ${fn}`);
};

beforeEach(() => {
  document.body.innerHTML = '';
  localStorage.clear();
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.delete).mockReset();
  forgetUndo();
});

afterEach(() => {
  vi.useRealTimers();
  delete (/** @type {any} */ (globalThis).kibotoUser);
  vi.clearAllMocks();
});

describe('search filters', () => {
  it('build the server question: words, kind, changed since, size, where', () => {
    const now = new Date(2026, 5, 15, 12, 0, 0).getTime();
    expect(searchUrl({ path: '/mnt/user/a b', q: 'cat', filters: noFilters(), now })).toBe(
      '/api/fs/search?path=%2Fmnt%2Fuser%2Fa%20b&q=cat&limit=200&offset=0'
    );
    const url = searchUrl({
      path: '/x',
      q: '',
      filters: { type: 'photo', when: 'week', size: 'large', scope: 'everywhere' },
      offset: 200,
      limit: 50,
      now,
    });
    expect(url).toContain('scope=everywhere');
    expect(url).toContain('type=photo');
    expect(url).toContain(`modified_after=${Math.floor(now / 1000) - 7 * 86400}`);
    expect(url).toContain(`size_min=${100 * 1024 * 1024}&size_max=${1024 * 1024 * 1024}`);
    expect(url).toContain('offset=200');
    expect(searchUrl({ path: '/x', q: 'a', filters: { type: 'nonsense' } })).not.toContain('type=');
    expect(searchUrl({ path: '', q: '' })).toBe('/api/fs/search?path=&q=&limit=200&offset=0');
  });

  it('know the dates and sizes', () => {
    const now = new Date(2026, 5, 15, 12, 0, 0).getTime();
    expect(sinceSeconds('today', now)).toBe(new Date(2026, 5, 15).getTime() / 1000);
    expect(sinceSeconds('month', now)).toBe(Math.floor(now / 1000) - 30 * 86400);
    expect(sinceSeconds('year', now)).toBe(new Date(2026, 0, 1).getTime() / 1000);
    expect(sinceSeconds('', now)).toBeNull();
    expect(sizeRange('small')).toEqual({ max: 1024 * 1024 });
    expect(sizeRange('medium')).toEqual({ min: 1024 * 1024, max: 100 * 1024 * 1024 });
    expect(sizeRange('huge')).toEqual({ min: 1024 * 1024 * 1024 });
    expect(sizeRange('')).toEqual({});
    expect(narrowing({ type: '', when: '', size: '' })).toBe(false);
    expect(narrowing({ size: 'small' })).toBe(true);
    expect(filtersOn({ ...noFilters(), scope: 'everywhere' })).toBe(true);
    expect(filtersOn(null)).toBe(false);
    expect(TYPES).toContain('folder');
  });

  it('draw chips that change the pane filters, show while searching and clear', () => {
    const bar = document.createElement('div');
    bar.hidden = true;
    const input = document.createElement('input');
    document.body.append(input, bar);
    const onChange = vi.fn();
    const win = {
      filterBar: bar,
      searchInput: input,
      pane: { filters: noFilters() },
      prefix: 'fm-',
      _onFilters: onChange,
    };
    expect(showFilterBar(win)).toBe(false);
    expect(showFilterBar(win, true)).toBe(true); // the search box has the focus
    expect(bar.hidden).toBe(false);
    const kind = /** @type {HTMLSelectElement} */ (bar.querySelector('select[data-filter="type"]'));
    expect(kind.id).toBe('fm-filter-type');
    expect(bar.querySelector('label[for="fm-filter-type"]')).toBeTruthy();
    kind.value = 'video';
    kind.dispatchEvent(new Event('change'));
    expect(win.pane.filters.type).toBe('video');
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ type: 'video' }));
    expect(bar.querySelector('.fm-chip.is-on')).toBeTruthy();
    /** @type {HTMLElement} */ (bar.querySelector('[data-scope="everywhere"]')).click();
    expect(win.pane.filters.scope).toBe('everywhere');
    expect(bar.querySelector('[data-scope="everywhere"]').getAttribute('aria-pressed')).toBe('true');
    expect(showFilterBar(win)).toBe(true); // a filter keeps it shown
    const clear = /** @type {HTMLElement} */ (bar.querySelector('.fm-chip-clear'));
    expect(clear.hidden).toBe(false);
    clear.click();
    expect(win.pane.filters).toEqual(noFilters());
    expect(showFilterBar(win)).toBe(false);
    input.value = 'x';
    expect(showFilterBar(win)).toBe(true); // words typed
    expect(showFilterBar({ ...win, aiSearchMode: true }, true)).toBe(false); // not for find by meaning
    expect(showFilterBar({})).toBe(false);
    expect(renderFilterBar({})).toBeNull();
  });
});

describe('Recent', () => {
  it('turns the server items into rows that say what was done', async () => {
    const rows = recentEntries([
      { path: '/mnt/user/a/x.jpg', name: 'x.jpg', action: 'opened', ts: 100, is_dir: false },
      { path: '/mnt/user/new', action: 'created', ts: 90, is_dir: true },
      { path: '/mnt/user/moved', name: 'moved', action: 'moved', ts: 80 },
      { name: 'no path' },
      null,
    ]);
    expect(rows.map((r) => [r.name, r.is_dir, r._dirKnown, r._recent, r.mtime])).toEqual([
      ['x.jpg', false, true, 'opened', 100],
      ['new', true, true, 'created', 90],
      ['moved', false, false, 'moved', 80],
    ]);
    expect(rows[0]).toMatchObject({ size: null, _found: true });
    expect(recentEntries(undefined)).toEqual([]);
    expect(actionWord('uploaded')).toBe('Uploaded');
    expect(actionWord('created')).toBe('Made');
    expect(actionWord('weird')).toBe('');
    const get = vi.fn().mockResolvedValue({ items: [{ path: '/a/b', action: 'changed', ts: 1 }] });
    expect((await loadRecent(get, { signal: null }, 20))[0].name).toBe('b');
    expect(get).toHaveBeenCalledWith('/api/fs/recent?limit=20', { signal: null });
  });

  it('puts a line above the list with a way back, and takes it away', () => {
    document.body.innerHTML = '<div class="fm-main-pane"><div class="fm-viewport"></div></div>';
    const back = vi.fn();
    const win = { viewport: document.querySelector('.fm-viewport'), currentPath: '/mnt/user/Photos' };
    const note = placeNote(win, back);
    expect(note.textContent).toContain('Recent');
    note.querySelector('button').click();
    expect(back).toHaveBeenCalled();
    expect(note.querySelector('button').textContent).toBe('Back to Photos');
    placeNote(win, null);
    expect(document.querySelector('.fm-place-note')).toBeNull();
    expect(placeNote({ viewport: null }, back)).toBeNull();
  });
});

describe('Rename several', () => {
  const items = [
    { path: '/p/IMG_1.JPG', name: 'IMG_1.JPG', is_dir: false, mtime: 1700000000 },
    { path: '/p/IMG_2.JPG', name: 'IMG_2.JPG', is_dir: false, mtime: 1700000060 },
    { path: '/p/Trip', name: 'Trip', is_dir: true, mtime: 1700000120 },
  ];

  it('works the names out: find and replace, numbers, dates taken', () => {
    expect(splitName('a.tar.gz')).toEqual({ stem: 'a.tar', ext: '.gz' });
    expect(splitName('.env')).toEqual({ stem: '.env', ext: '' });
    expect(splitName('v1.2', true)).toEqual({ stem: 'v1.2', ext: '' });
    expect(replaced('IMG_1.JPG', false, { find: 'img_', replace: 'Holiday ' })).toBe('Holiday 1.JPG');
    expect(replaced('IMG_1.JPG', false, { find: 'img_', replace: 'x', matchCase: true })).toBe('IMG_1.JPG');
    expect(replaced('a.jpg', false, { find: '.jpg', replace: '.png', keepExt: false })).toBe('a.png');
    expect(replaced('a.jpg', false, { find: '' })).toBe('a.jpg');
    expect(replaced('a(1).jpg', false, { find: '(1)', replace: '' })).toBe('a.jpg'); // no pattern, plain text
    expect(numberedNames(items, { base: 'Holiday', start: 9 })).toEqual([
      'Holiday 09.JPG',
      'Holiday 10.JPG',
      'Holiday 11',
    ]);
    expect(numberedNames(items.slice(0, 1), { base: '', start: 'x', keepExt: false })).toEqual(['IMG_1 01']);
    expect(dateStamp('2024-07-14T15:32:10')).toBe('2024-07-14 15.32.10');
    expect(dateStamp('nonsense')).toBe('');
    expect(dateStamp(0)).toMatch(/^19(69|70)-/);
    const dates = { '/p/IMG_1.JPG': '2024-07-14T15:32:10', '/p/IMG_2.JPG': '2024-07-14T15:32:10' };
    expect(datedNames(items.slice(0, 2), dates)).toEqual(['2024-07-14 15.32.10.JPG', '2024-07-14 15.32.10 (2).JPG']);
    expect(datedNames(items.slice(0, 1), dates, { keepName: true })).toEqual(['2024-07-14 15.32.10 IMG_1.JPG']);
    expect(datedNames([{ path: '/x', name: 'x', mtime: 'bad' }], {})).toEqual(['x']);
    expect(planNames(items, { mode: 'number', base: 'A' })[0]).toBe('A 01.JPG');
    expect(planNames(items, { mode: 'date' }, dates)[0]).toBe('2024-07-14 15.32.10.JPG');
    expect(planNames(items, { mode: 'replace', find: 'Trip', replace: 'Walk' })[2]).toBe('Walk');
  });

  it('reads the dates taken per folder from the photo index, at most five folders', async () => {
    const get = vi.fn(async (url) => {
      if (url.includes('bad')) throw new Error('no');
      return {
        days: [
          {
            items: [
              { path: '/p/IMG_1.JPG', taken_at: '2024-01-02T03:04:05', source: 'exif' },
              { path: '/p/IMG_2.JPG', taken_at: '2024-01-02T03:04:06', source: 'mtime' },
            ],
          },
        ],
      };
    });
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const many = ['/p', '/bad', '/c', '/d', '/e', '/f'].map((d) => ({ path: `${d}/x.jpg`, name: 'x.jpg' }));
    const dates = await takenDates([...items, ...many], get);
    expect(dates).toEqual({ '/p/IMG_1.JPG': '2024-01-02T03:04:05' }); // a file date is not a date taken
    expect(get).toHaveBeenCalledTimes(5);
    expect(warn).toHaveBeenCalled();
  });

  it('previews through the server trial run, renames with Undo, and says what cannot be used', async () => {
    vi.mocked(api.post).mockImplementation(async (url, body) => {
      if (url.endsWith('/undo')) return { ok: true, dirs: ['/p'] };
      if (body.dry_run) {
        const bad = body.items.find((i) => i.new_name.startsWith('bad'));
        return bad
          ? { ok: false, results: [{ path: bad.path, ok: false, text: 'Already taken' }] }
          : { ok: true, results: body.items.map((i) => ({ ...i, ok: true })) };
      }
      return { ok: true, renamed: body.items.length, undo_token: 'tok', dirs: ['/p'] };
    });
    const done = vi.fn();
    expect(openBatchRename(items.slice(0, 1))).toBeNull(); // one item: the plain rename
    const dlg = openBatchRename(items, done);
    const box = dlg.box;
    expect(box.getAttribute('role')).toBe('dialog');
    expect(box.querySelector('h3').textContent).toBe('Rename 3 items');
    expect([...box.querySelectorAll('[data-mode]')].map((b) => b.dataset.mode)).toEqual(['replace', 'number', 'date']); // photos: date taken too
    const go = [...box.querySelectorAll('button')].find((b) => b.textContent.startsWith('Rename'));
    expect(go.disabled).toBe(true);
    const find = /** @type {HTMLInputElement} */ (box.querySelector('#fm-br-find'));
    const repl = /** @type {HTMLInputElement} */ (box.querySelector('#fm-br-repl'));
    find.value = 'IMG_';
    find.dispatchEvent(new Event('input'));
    repl.value = 'bad';
    repl.dispatchEvent(new Event('input'));
    expect(box.querySelector('tbody tr td:nth-child(2)').textContent).toBe('bad1.JPG'); // at once
    await until(() => box.querySelector('tr.is-bad'));
    expect(box.querySelector('tr.is-bad td:last-child').textContent).toBe('Already taken');
    expect(box.querySelector('.fm-br-note').textContent).toContain('1 name can’t be used');
    expect(go.disabled).toBe(true);
    repl.value = 'Holiday ';
    repl.dispatchEvent(new Event('change'));
    await until(() => !go.disabled);
    expect(go.textContent).toBe('Rename 2 items');
    expect(box.querySelector('tr.is-same td:last-child').textContent).toBe('No change');
    const trial = vi.mocked(api.post).mock.calls.at(-1);
    expect(trial[1]).toEqual({
      items: [
        { path: '/p/IMG_1.JPG', new_name: 'Holiday 1.JPG' },
        { path: '/p/IMG_2.JPG', new_name: 'Holiday 2.JPG' },
      ],
      dry_run: true,
    });
    go.click();
    await until(() => done.mock.calls.length);
    expect(done).toHaveBeenCalledWith(['/p']);
    expect(document.getElementById('fm-batch-rename')).toBeNull();
    expect(lastUndo()).toEqual({ kind: 'batch', token: 'tok', dirs: ['/p'] });
    const [, label, onUndo] = vi.mocked(showActionToast).mock.calls.at(-1);
    expect(label).toBe('Undo');
    await onUndo();
    expect(api.post).toHaveBeenLastCalledWith('/api/fs/rename-batch/undo', { token: 'tok' });
    expect(lastUndo()).toBeNull(); // Ctrl+Z won't ask again
    expect(showToast).toHaveBeenLastCalledWith('The old names are back.', 'success');
  });

  it('numbers or dates photos, and keeps the dialog open when the rename fails', async () => {
    const photos = [
      { path: '/p/a.jpg', name: 'a.jpg', is_dir: false, mtime: 1 },
      { path: '/p/b.jpg', name: 'b.jpg', is_dir: false, mtime: 2 },
    ];
    vi.mocked(api.get).mockResolvedValue({
      days: [{ items: [{ path: '/p/a.jpg', taken_at: '2023-05-06T07:08:09' }] }],
    });
    vi.mocked(api.post).mockImplementation(async (url, body) =>
      body.dry_run
        ? { ok: true, results: [] }
        : { ok: false, results: [{ path: '/p/a.jpg', ok: false, detail: 'gone' }] }
    );
    const dlg = openBatchRename(photos);
    const box = dlg.box;
    /** @type {HTMLElement} */ (box.querySelector('[data-mode="number"]')).click();
    await flush();
    const base = /** @type {HTMLInputElement} */ (box.querySelector('#fm-br-base'));
    base.value = 'Beach';
    base.dispatchEvent(new Event('input'));
    expect(box.querySelector('tbody td:nth-child(2)').textContent).toBe('Beach 01.jpg');
    /** @type {HTMLElement} */ (box.querySelector('[data-mode="date"]')).click();
    await until(() => box.querySelector('.fm-br-note').textContent.includes('no date taken'));
    expect(box.querySelector('[data-mode="date"]').getAttribute('aria-checked')).toBe('true');
    expect(box.querySelector('tbody td:nth-child(2)').textContent).toBe('2023-05-06 07.08.09.jpg');
    const go = [...box.querySelectorAll('button')].find((b) => b.textContent.startsWith('Rename'));
    await until(() => !go.disabled);
    go.click();
    await until(() => box.querySelector('tr.is-bad'));
    expect(document.getElementById('fm-batch-rename')).toBeTruthy();
    vi.mocked(api.post).mockRejectedValue(new Error('offline'));
    const keep = /** @type {HTMLInputElement} */ (box.querySelector('#fm-br-keep'));
    keep.checked = true;
    keep.dispatchEvent(new Event('change'));
    await until(() => box.querySelector('.fm-br-note').textContent.includes('offline'));
    dlg.close();
  });

  it('undo through Ctrl+Z asks the server; a failed undo says so', async () => {
    vi.mocked(api.post).mockResolvedValue({ ok: true, dirs: ['/q'] });
    rememberUndo({ kind: 'batch', token: 'abc' });
    const res = await undoLast();
    expect(res).toEqual({ ok: true, text: 'The old names are back.', dirs: ['/q'] });
    vi.mocked(api.post).mockResolvedValue({ ok: false });
    await undoBatch('zz');
    expect(showToast).toHaveBeenLastCalledWith('Some items could not get their old names back.', 'warning');
    vi.mocked(api.post).mockRejectedValue(new Error('down'));
    expect(await undoBatch('zz')).toBeNull();
    expect(showToast).toHaveBeenLastCalledWith('down', 'error');
  });
});

describe('Properties', () => {
  it('says sizes, shares, groups and permissions in words', () => {
    expect(isAdmin({ scopes: ['shares:manage'] })).toBe(true);
    expect(isAdmin({ user: { scopes: ['*'] } })).toBe(true);
    expect(isAdmin({ scopes: ['files:read'] })).toBe(false);
    expect(isAdmin(null)).toBe(false);
    expect(parentOf('/mnt/user/a/b.txt')).toBe('/mnt/user/a');
    expect(parentOf('/top')).toBe('/');
    expect(sizeWords(null)).toBe('Counting…');
    expect(sizeWords({ state: 'ok', bytes: 2048, items: 3 })).toBe('2 KB · 3 items');
    expect(sizeWords({ state: 'too_big', bytes: 1024, items: 1 })).toBe('At least 1 KB · 1 item');
    expect(sizeWords({ state: 'asleep' })).toContain('asleep');
    expect(sizeWords({ state: 'denied' })).toContain("can't see everything");
    expect(sizeWords({ state: 'pending' })).toBe('Counting…');
    const shares = [
      { name: 'media', path: '/mnt/user/media' },
      { name: 'films', path: '/mnt/user/media/films/' },
    ];
    expect(shareOf(shares, '/mnt/user/media/films/x.mkv').name).toBe('films');
    expect(shareOf(shares, '/mnt/user/media').name).toBe('media');
    expect(shareOf(shares, '/mnt/user/mediaX')).toBeNull();
    expect(shareOf(null, '/x')).toBeNull();
    expect(groupWords({ family: 'write', guests: 'read', none: 'none' })).toBe(
      'Group family can change it. Group guests can view it.'
    );
    expect(modeWords('-rw-r-----', 'ann', 'users')).toBe(
      'Owner ann: read + change · Group users: read · Everyone else: nothing'
    );
    expect(modeWords('short')).toBe('');
  });

  it('shows a file: its kind, size, date and place; the person sees their own access', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { username: 'bob', scopes: ['files:read'] };
    const shown = vi.fn();
    const dlg = openProperties(
      { path: '/mnt/user/docs/report.pdf', name: 'report.pdf', is_dir: false, size: 123456, mtime: 1700000000 },
      { canWrite: false, onShowFolder: shown }
    );
    const text = dlg.box.textContent;
    expect(dlg.title.textContent).toBe('Properties of report.pdf');
    expect(text).toContain('120.56 KB (123,456 bytes)');
    expect(text).toContain('You can open and download it, but not change it.');
    expect(text).not.toContain('Linux permissions');
    expect(api.get).not.toHaveBeenCalled(); // nothing asked of the server for a person's own view
    const folderBtn = [...dlg.box.querySelectorAll('button')].find((b) => b.textContent === '/mnt/user/docs');
    folderBtn.click();
    expect(shown).toHaveBeenCalledWith('/mnt/user/docs', '/mnt/user/docs/report.pdf');
    expect(document.getElementById('fm-properties')).toBeNull();
    expect(openProperties(null)).toBeNull();
  });

  it('for an administrator: a folder counted until done, who can open it, and the Linux permissions', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    /** @type {any} */ (globalThis).kibotoUser = { username: 'admin', scopes: ['*'] };
    vi.mocked(api.post)
      .mockResolvedValueOnce({ sizes: { '/mnt/user/media/films': { state: 'pending' } } })
      .mockResolvedValueOnce({ sizes: { '/mnt/user/media/films': { state: 'ok', bytes: 1024, items: 2 } } });
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url === '/api/storage/share-access')
        return { shares: [{ name: 'media', path: '/mnt/user/media', groups: { family: 'read' } }] };
      if (url === '/api/storage/share-access/who')
        return { host: '', shares: [{ name: 'media', people: [{ username: 'ann', name: 'Ann', level: 'write' }] }] };
      return { mode_octal: '0755', mode_human: 'drwxr-xr-x', owner: 'nobody', group: 'users' };
    });
    const edit = vi.fn();
    const dlg = openProperties(
      { path: '/mnt/user/media/films', name: 'films', is_dir: true, mtime: 0 },
      { onEditPermissions: edit }
    );
    await vi.advanceTimersByTimeAsync(0);
    expect(dlg.box.textContent).toContain('Counting…');
    await vi.advanceTimersByTimeAsync(2600);
    vi.useRealTimers();
    await until(
      () =>
        dlg.box.textContent.includes('Ann can change it.') &&
        dlg.box.textContent.includes('In the shared folder media.') &&
        dlg.box.textContent.includes('0755')
    );
    const text = dlg.box.textContent;
    expect(text).toContain('1 KB · 2 items');
    expect(text).toContain('In the shared folder media.');
    expect(text).toContain('Group family can view it.');
    expect(text).toContain('0755 (drwxr-xr-x)');
    expect(text).toContain('Owner nobody: read + change');
    [...dlg.box.querySelectorAll('button')].find((b) => b.textContent === 'Change permissions').click();
    expect(edit).toHaveBeenCalled();
  });

  it('says when an item is in no shared folder, and when the server could not say', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { scopes: ['shares:manage'] };
    vi.mocked(api.get).mockImplementation(async (url) => {
      if (url.startsWith('/api/storage/share-access')) return { shares: [] };
      throw new Error('no perms');
    });
    const dlg = openProperties({ path: '/boot/x', name: 'x', is_dir: false, size: 10 });
    await until(
      () => dlg.box.textContent.includes('not in a shared folder') && dlg.box.textContent.includes('no perms')
    );
    dlg.close();
    vi.mocked(api.get).mockRejectedValue(new Error('down'));
    vi.mocked(api.post).mockRejectedValue(new Error('size failed'));
    const two = openProperties({ path: '/mnt/user/a', name: 'a', is_dir: true });
    await until(
      () => two.box.textContent.includes("couldn't be read: down") && two.box.textContent.includes('size failed')
    );
    two.close();
  });

  it('its dialog keeps the keyboard inside, closes on Escape or outside, and gives the focus back', () => {
    const before = document.createElement('button');
    document.body.append(before);
    before.focus();
    const closed = vi.fn();
    const dlg = openFmDialog({ id: 'fm-x', title: 'X', onClose: closed });
    const a = document.createElement('button');
    const b = document.createElement('button');
    dlg.actions.append(a, b);
    b.focus();
    const tab = (shiftKey) => new KeyboardEvent('keydown', { key: 'Tab', shiftKey, bubbles: true, cancelable: true });
    b.dispatchEvent(tab(false));
    expect(document.activeElement).toBe(dlg.box.querySelector('.fm-clash-x'));
    document.activeElement.dispatchEvent(tab(true));
    expect(document.activeElement).toBe(b);
    dlg.host.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(closed).toHaveBeenCalled();
    expect(document.activeElement).toBe(before);
    const two = openFmDialog({ id: 'fm-x', title: 'Y', wide: true });
    expect(two.box.classList.contains('fm-dlg-wide')).toBe(true);
    two.host.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(two.isOpen()).toBe(false);
    two.close(); // twice is fine
    expect(infoRow('k', null).textContent).toBe('k');
  });
});

describe('the preview pane', () => {
  it('knows what it can show', () => {
    expect(previewKind({ name: 'a.JPG' })).toBe('picture');
    expect(previewKind({ name: 'a.svg' })).toBe('picture');
    expect(previewKind({ name: 'a.mkv' })).toBe('poster');
    expect(previewKind({ name: 'a.pdf' })).toBe('pdf');
    expect(previewKind({ name: 'notes.md', size: 10 })).toBe('text');
    expect(previewKind({ name: 'big.log', size: 5 * 1024 * 1024 })).toBe('facts');
    expect(previewKind({ name: 'a.bin' })).toBe('facts');
    expect(previewKind({ name: 'dir', is_dir: true })).toBe('facts');
    expect(previewKind(null)).toBe('facts');
  });

  it('is off until turned on, remembers it, and shows the selected item', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    document.body.innerHTML =
      '<div id="w"><div class="fm-toolbar"><button class="fm-preview-btn"></button></div><aside hidden></aside></div>';
    const files = [
      { path: '/p/a.jpg', name: 'a.jpg', size: 2048, mtime: 1700000000 },
      { path: '/p/b.txt', name: 'b.txt', size: 10, mtime: 1 },
      { path: '/p/c.pdf', name: 'c.pdf', size: 10, mtime: 1 },
      { path: '/p/d.mp4', name: 'd.mp4', size: 10, mtime: 1 },
      { path: '/p/e.bin', name: 'e.bin', size: 10, mtime: 1 },
      { path: '/p/sub', name: 'sub', is_dir: true, mtime: 1 },
      { path: '/p/f.svg', name: 'f.svg', size: 10, mtime: 1 },
    ];
    const win = { windowEl: document.getElementById('w'), selectedPaths: new Set(), fileList: files };
    const el = /** @type {HTMLElement} */ (document.querySelector('aside'));
    const pane = new PreviewPane(win, el);
    expect(previewWanted()).toBe(false);
    pane.show(win); // off: nothing
    expect(pane.toggle()).toBe(true);
    expect(previewWanted()).toBe(true);
    expect(el.hidden).toBe(false);
    expect(document.querySelector('.fm-preview-btn').getAttribute('aria-pressed')).toBe('true');
    await vi.advanceTimersByTimeAsync(150);
    expect(el.textContent).toBe('Select a file to see it here.');
    const pick = async (...paths) => {
      win.selectedPaths = new Set(paths);
      pane.show(win);
      await vi.advanceTimersByTimeAsync(150);
    };
    await pick('/p/a.jpg', '/p/b.txt');
    expect(el.textContent).toBe('2 items selected');
    await pick('/p/a.jpg');
    expect(el.querySelector('img').getAttribute('src')).toContain('a.jpg');
    expect(el.textContent).toContain('2 KB');
    el.querySelector('img').dispatchEvent(new Event('error'));
    expect(el.querySelector('img')).toBeNull();
    await pick('/p/a.jpg'); // the same item: not drawn again
    vi.mocked(api.get).mockResolvedValueOnce({ type: 'text', content: 'hello <b>' });
    await pick('/p/b.txt');
    vi.useRealTimers();
    await until(() => el.querySelector('pre')?.textContent === 'hello <b>');
    expect(el.querySelector('pre b')).toBeNull(); // text, never markup
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    await pick('/p/c.pdf');
    expect(el.querySelector('iframe').getAttribute('src')).toContain('#page=1');
    await pick('/p/d.mp4');
    expect(el.querySelector('.fm-prev-play')).toBeTruthy();
    await pick('/p/e.bin');
    expect(el.querySelector('.fm-prev-icon').textContent).toBe('📄');
    await pick('/p/sub');
    expect(el.textContent).toContain('Folder');
    await pick('/p/f.svg');
    expect(el.querySelector('img').getAttribute('src')).toContain('/api/fs/download?path=%2Fp%2Ff.svg');
    vi.mocked(api.get).mockRejectedValueOnce(new Error('unreadable'));
    win.fileList.push({ path: '/p/g.txt', name: 'g.txt', size: 1 });
    await pick('/p/g.txt');
    vi.useRealTimers();
    await until(() => el.querySelector('pre')?.textContent === 'unreadable');
    expect(pane.toggle()).toBe(false);
    expect(el.hidden).toBe(true);
    expect(previewWanted()).toBe(false);
  });
});

describe('the share sheet', () => {
  it('says a link in words, with its address and token', () => {
    expect(linkUrl({ public_url: 'https://x.example/s/1' })).toBe('https://x.example/s/1');
    expect(linkUrl({ url: '/s/abc' }, 'http://nas')).toBe('http://nas/s/abc');
    expect(linkToken({ token: 't1' })).toBe('t1');
    expect(linkToken({ url: '/s/abc' })).toBe('abc');
    expect(linkWords({ kind: 'upload', received_count: 2, has_password: true })).toBe(
      'Asks for files · no end date · 2 files received · Password protected'
    );
    expect(linkWords({ kind: 'download', download_count: 1, expires_at: '2026-01-01T00:00:00Z' })).toMatch(
      /^Download link · until .+ · used once$/
    );
  });

  it('draws a QR code from the qrcode library, parsed and named, or says it could not', async () => {
    const box = document.createElement('div');
    expect(
      await drawQr(box, 'http://nas/s/1', async () => '<svg xmlns="http://www.w3.org/2000/svg"><rect/></svg>')
    ).toBe(true);
    expect(box.querySelector('svg rect')).toBeTruthy();
    expect(box.getAttribute('role')).toBe('img');
    expect(await drawQr(box, 'x', async () => '')).toBe(false);
    expect(box.textContent).toContain('copy the link');
    const qrBox = document.createElement('div');
    qrBox.hidden = true;
    const btn = qrToggle(qrBox, 'http://nas/s/2');
    btn.click();
    await until(() => qrBox.querySelector('svg'));
    expect(qrBox.querySelector('svg').getAttribute('data-text')).toBe('http://nas/s/2'); // the app's own qrSvg
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    btn.click();
    expect(qrBox.hidden).toBe(true);
  });

  it('lists the links still working for the item, with Copy, QR and Stop', async () => {
    vi.mocked(api.get).mockResolvedValue([
      { token: 'a', path: '/p/f', kind: 'download', url: '/s/a', is_active: true, download_count: 3 },
      { token: 'b', path: '/p/f', kind: 'upload', url: '/s/b', is_active: false },
      { token: 'c', path: '/p/other', kind: 'download', url: '/s/c' },
    ]);
    const box = document.createElement('div');
    document.body.append(box);
    const links = await showLinkList(box, '/p/f');
    expect(links.map((l) => l.token)).toEqual(['a']);
    expect(box.querySelector('.fm-share-links-title').textContent).toBe('Links already made for it');
    expect(box.querySelector('.fm-share-link-text').textContent).toBe('Download link · no end date · used 3 times');
    const btns = [...box.querySelectorAll('.fm-share-link button')];
    expect(btns.map((b) => b.textContent)).toEqual(['Copy', 'QR code', 'Stop']);
    btns[0].click();
    expect(showToast).toHaveBeenCalledWith('Link copied to clipboard!', 'success');
    vi.mocked(api.delete).mockRejectedValueOnce(new Error('nope'));
    btns[2].click();
    await until(() => !btns[2].disabled);
    expect(showToast).toHaveBeenLastCalledWith('nope', 'error');
    vi.mocked(api.delete).mockResolvedValueOnce({});
    vi.mocked(api.get).mockResolvedValue([]);
    btns[2].click();
    await until(() => !box.firstChild);
    expect(api.delete).toHaveBeenLastCalledWith('/api/fs/share-links/a');
    expect(await showLinkList(null, '/p')).toEqual([]);
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    vi.mocked(api.get).mockRejectedValue(new Error('off'));
    expect(await showLinkList(box, '/p')).toEqual([]);
    expect(warn).toHaveBeenCalled();
  });
});

describe('the clash dialog', () => {
  it('shows both items side by side with size and date, and which is newer or larger', async () => {
    expect(compareSides({ size: 1, mtime: 5 }, { size: 2, mtime: 9 })).toEqual({
      newer: 'incoming',
      larger: 'incoming',
    });
    expect(compareSides({ size: 3, mtime: 9 }, { size: 3, mtime: 0 })).toEqual({ newer: '', larger: '' });
    expect(compareSides({ isDir: true, size: 9, mtime: 2 }, { isDir: true, size: 1, mtime: 1 })).toEqual({
      newer: 'here',
      larger: '',
    });
    const answer = askConflicts({
      conflicts: [
        { name: 'a.txt', dest_info: { size: 2048, mtime: 1700000000 }, source_info: { size: 10, mtime: 1800000000 } },
      ],
    });
    await flush();
    const sides = [...document.querySelectorAll('.fm-clash-sides .fm-clash-side')];
    expect(sides.length).toBe(2);
    expect(sides[0].querySelector('.fm-clash-side-head').textContent).toBe('Already here');
    expect(sides[0].textContent).toContain('2 KB');
    expect(sides[0].querySelector('.fm-clash-mark').textContent).toBe('Larger');
    expect(sides[1].querySelector('.fm-clash-side-head').textContent).toBe('Incoming');
    expect(sides[1].querySelector('.fm-clash-mark').textContent).toBe('Newer');
    document
      .querySelector('#modal-fm-collision')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await answer;
  });
});
