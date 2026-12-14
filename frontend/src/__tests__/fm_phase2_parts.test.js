// File Explorer phase 2, its parts: search filters, Recent, Rename several, the dialog frame, the
// share sheet's links and QR code, and the clash dialog's two columns. (Properties and the preview
// pane became the details panel: filesui_b_details.test.js.)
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
import { openFmDialog } from '../components/fm-dialog.js';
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
    kind.value = 'audio'; // Photos, Videos and Documents are chips of their own (filescv-a)
    kind.dispatchEvent(new Event('change'));
    expect(win.pane.filters.type).toBe('audio');
    expect(onChange).toHaveBeenLastCalledWith(expect.objectContaining({ type: 'audio' }));
    expect(bar.querySelector('.fm-chip.is-on')).toBeTruthy();
    const scope = /** @type {HTMLSelectElement} */ (bar.querySelector('select[data-filter="scope"]'));
    scope.value = 'everywhere';
    scope.dispatchEvent(new Event('change'));
    expect(win.pane.filters.scope).toBe('everywhere');
    expect(bar.querySelector('.fm-chip-scope-pick')?.classList.contains('is-on')).toBe(true);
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

describe('the dialog frame', () => {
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
    expect(sides[0].querySelector('.fm-clash-side-head').textContent).toBe('Keep the one in /');
    expect(sides[0].textContent).toContain('2 KB');
    expect(sides[0].querySelector('.fm-clash-mark').textContent).toBe('Larger');
    expect(sides[1].querySelector('.fm-clash-side-head').textContent).toBe('Keep the new one');
    expect(sides[1].querySelector('.fm-clash-mark').textContent).toBe('Newer');
    document
      .querySelector('#modal-fm-collision')
      ?.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await answer;
  });
});
