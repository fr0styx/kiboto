// File Explorer fixes from the 4 Dec re-audit (UI-2, UI-4, UI-6, UI-12, UI-14, UI-20, UI-24): each test
// failed before its fix.
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { executeTransferWithConflictCheck, isFmModalBlocking } from '../components/file-manager.js';
import { movedUnderOwnName, clashesWithFolder, deletePaths, DELETE_BATCH } from '../components/fm-actions.js';
import { askConflicts, replacedText } from '../components/fm-conflict-dialog.js';
import { transferCenter } from '../components/transfer-center.js';
import { lastUndo, rememberUndo, forgetUndo } from '../components/fm-undo.js';
import { binBar } from '../components/fm-bin-view.js';
import { imageBar } from '../components/fm-disc-image.js';
import { contentBar } from '../components/fm-content-search.js';
import { liveBar } from '../components/fm-live.js';
import { partBar } from '../components/fm-part-bar.js';
import { ownVersionsBar } from '../components/fm-own-versions.js';
import { sendOne } from '../components/fm-upload.js';
import { renderColumns, listSignature } from '../components/fm-columns.js';
import { renderFilterBar } from '../components/fm-search-panel.js';
import { openBatchRename, RENAME_MAX } from '../components/fm-batch-rename.js';
import { confirmTextFor } from '../confirm-text.js';
import { api } from '../api.js';
import { showToast } from '../toast.js';

vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn(), postRaw: vi.fn() },
  auth: { getToken: vi.fn().mockReturnValue('t') },
  ApiError: class ApiError extends Error {
    static async from(res) {
      return Object.assign(new Error('refused'), { status: res.status });
    }
  },
}));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const HERE = path.dirname(fileURLToPath(import.meta.url));

beforeEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  forgetUndo();
});

describe('UI-2: Ctrl+Z after a merge moves back only what the move brought', () => {
  it('leaves out items merged into a folder that was there, keeps whole moves and replaced items', () => {
    const into = (s) => s === '/s/photos';
    expect(movedUnderOwnName(['/s/photos', '/s/a.txt', '/s/new'], 'merge', {}, into)).toEqual(['/s/a.txt', '/s/new']);
    // overwrite replaces the folder whole: what is there now is all the move's
    expect(movedUnderOwnName(['/s/photos'], 'overwrite', {}, into)).toEqual(['/s/photos']);
    expect(movedUnderOwnName(['/s/photos', '/s/b'], 'merge', { b: 'keep_both' }, into)).toEqual([]);
    expect(movedUnderOwnName(['/s/x'], 'merge')).toEqual(['/s/x']); // no clash at all
  });

  it('reads the folder clash from dest_info, or the flat is_dir of an older server', () => {
    const conflicts = [
      { name: 'photos', source: '/s/photos', dest_info: { is_dir: true } },
      { name: 'a.txt', source: '/s/a.txt', dest_info: { is_dir: false }, is_dir: true },
      { name: 'old', is_dir: true },
    ];
    expect(clashesWithFolder(conflicts, '/s/photos')).toBe(true);
    expect(clashesWithFolder(conflicts, '/s/a.txt')).toBe(false);
    expect(clashesWithFolder(conflicts, '/elsewhere/old/')).toBe(true);
    expect(clashesWithFolder(conflicts, '/s/none')).toBe(false);
    expect(clashesWithFolder(undefined, '/s/none')).toBe(false);
  });

  it('a finished merge move remembers only the items that moved whole', async () => {
    const done = [];
    vi.spyOn(transferCenter, 'startTransfer').mockImplementation(async (opts) => {
      done.push(opts.onDone);
      return /** @type {any} */ ({});
    });
    vi.mocked(api.post).mockResolvedValue({
      has_conflict: true,
      conflicts: [
        {
          name: 'photos',
          source: '/s/photos',
          source_info: { is_dir: true },
          dest_info: { is_dir: true },
          replaced: { files: ['a.jpg'], more: false },
        },
      ],
    });
    const run = executeTransferWithConflictCheck(['/s/photos', '/s/notes.txt'], '/d', 'move');
    await vi.waitFor(() => expect(document.getElementById('fm-collision-merge')).not.toBeNull());
    document.getElementById('fm-collision-merge').click();
    await run;
    done[0]({ status: 'completed' });
    expect(lastUndo()).toEqual({ kind: 'move', items: [{ from: '/s/notes.txt', to: '/d/notes.txt' }] });
  });

  it('when nothing can be moved back, Ctrl+Z forgets the older action instead of undoing it', async () => {
    rememberUndo({ kind: 'rename', from: '/x/a', to: '/x/b' });
    const done = [];
    vi.spyOn(transferCenter, 'startTransfer').mockImplementation(async (opts) => {
      done.push(opts.onDone);
      return /** @type {any} */ ({});
    });
    vi.mocked(api.post).mockResolvedValue({
      has_conflict: true,
      conflicts: [{ name: 'photos', source: '/s/photos', source_info: { is_dir: true }, dest_info: { is_dir: true } }],
    });
    const run = executeTransferWithConflictCheck(['/s/photos'], '/d', 'move');
    await vi.waitFor(() => expect(document.getElementById('fm-collision-merge')).not.toBeNull());
    document.getElementById('fm-collision-merge').click();
    await run;
    done[0]({ status: 'completed' });
    expect(lastUndo()).toBeNull();
  });
});

describe('UI-6: Merge says that it replaces same-named files, and names them', () => {
  it('words for what a merge replaces', () => {
    expect(replacedText({ replaced: { files: ['a.jpg', 'sub/b.txt'], more: false } })).toBe(
      'Merge replaces: a.jpg, sub/b.txt'
    );
    expect(replacedText({ replaced: { files: ['a.jpg'], more: true } })).toBe('Merge replaces these and more: a.jpg');
    expect(replacedText({ replaced: { files: [], more: true } })).toContain('may replace');
    expect(replacedText({ replaced: { files: [], more: false } })).toBe('No file inside has the same name.');
    expect(replacedText({})).toBe(''); // an older server says nothing
  });

  it('the dialog shows the note and the list, and Merge is no longer the primary button', async () => {
    const asked = askConflicts({
      conflicts: [
        {
          name: 'photos',
          source_info: { is_dir: true },
          dest_info: { is_dir: true },
          replaced: { files: ['IMG_1.jpg'], more: false },
        },
      ],
      action: 'move',
    });
    const merge = /** @type {HTMLElement} */ (document.getElementById('fm-collision-merge'));
    expect(merge.classList.contains('is-primary')).toBe(false);
    expect(merge.title).toContain('replaced');
    expect(document.querySelector('.fm-clash-merge-note').textContent).toContain('replaced');
    expect(document.querySelector('.fm-clash-replaced').textContent).toBe('Merge replaces: IMG_1.jpg');
    merge.click();
    expect(await asked).toEqual({ policy: 'merge', policies: { photos: 'merge' }, forRest: false });
  });
});

/** A pane as the strips need one: its list header inside `box`. */
function pane(box) {
  const header = document.createElement('div');
  header.className = 'fm-header-row';
  const col = document.createElement('div');
  col.className = 'fm-col-mtime';
  header.append(col);
  box.append(header);
  return { windowEl: box, colMtime: col, currentPath: '/mnt/user/a', refresh: vi.fn() };
}

describe('UI-4: each strip keeps its own class, looked for in its own pane', () => {
  it('the Recycle Bin opens after a disc image, live or text-search strip was shown', async () => {
    const fm = pane(document.createElement('div'));
    document.body.append(fm.windowEl);
    imageBar(fm, { disc_image: { label: 'DEBIAN', format: 'iso9660' } });
    liveBar(fm, true);
    partBar(fm, { whole_folder: { path: '/mnt/user/v', on: 'cache' } }, vi.fn());
    ownVersionsBar(fm, { own_folder: true }, vi.fn());
    contentBar(fm, { text_index: { state: 'none', covered: false } }, null);
    const bin = binBar(fm, true, vi.fn(), {});
    expect(bin.classList.contains('fm-bin-bar')).toBe(true);
    expect(bin.querySelector('.fm-bin-note').textContent).toContain('days');
    expect(fm.windowEl.querySelectorAll('.fm-bin-bar')).toHaveLength(1);
    // outside the bin the bar hides only itself
    binBar(fm, false, vi.fn());
    expect(bin.hidden).toBe(true);
    for (const cls of ['fm-image-bar', 'fm-live-bar', 'fm-part-bar', 'fm-own-versions']) {
      const strip = fm.windowEl.querySelector(`.${cls}`);
      expect(strip.classList.contains('fm-strip')).toBe(true);
      expect(strip.hidden).toBe(false);
    }
    await bin.ready;
  });

  it('in split view one pane never finds or hides the other pane’s strip', () => {
    const win = document.createElement('div');
    const mainBox = document.createElement('div');
    const sideBox = document.createElement('div');
    win.append(mainBox, sideBox);
    document.body.append(win);
    const main = pane(mainBox);
    main.windowEl = win; // the main window holds the side pane inside it
    const side = pane(sideBox);
    const sideBar = liveBar(side, true);
    const mainBar = liveBar(main, true);
    expect(mainBar).not.toBe(sideBar);
    expect(mainBar.parentElement).toBe(mainBox);
    liveBar(main, false);
    expect(sideBar.hidden).toBe(false);
    expect(liveBar({}, false)).toBeNull(); // a pane without a list header
  });
});

describe('UI-12: sorted uploads go the way that sorts, whatever their size', () => {
  it('a small photo with "Sort into year and month folders" goes through init with sort_by_date', async () => {
    vi.mocked(api.post).mockImplementation(async (url) => (url === '/api/fs/upload/init' ? { upload_id: 'u1' } : {}));
    vi.mocked(api.postRaw).mockResolvedValue(/** @type {any} */ ({ ok: true }));
    const file = new File(['abc'], 'IMG_0001.HEIC', { lastModified: 1600000000000 });
    await sendOne(file, '/mnt/user/Phone', 'ask', vi.fn(), () => false, { sortByDate: true, piece: 1024 });
    const init = vi.mocked(api.post).mock.calls.find((c) => c[0] === '/api/fs/upload/init');
    expect(init[1]).toMatchObject({ sort_by_date: true, total_chunks: 1, last_modified: 1600000000000 });
    expect(vi.mocked(api.post)).toHaveBeenCalledWith('/api/fs/upload/complete', { upload_id: 'u1' });
    expect(String(vi.mocked(api.postRaw).mock.calls[0][0])).toContain('/api/fs/upload/chunk');
  });

  it('without sorting a small file still goes in one request', async () => {
    vi.mocked(api.postRaw).mockResolvedValue(/** @type {any} */ ({ ok: true }));
    await sendOne(new File(['abc'], 'a.jpg'), '/mnt/user/x', 'ask', vi.fn(), () => false, { piece: 1024 });
    expect(String(vi.mocked(api.postRaw).mock.calls[0][0])).toContain('/api/fs/upload?path=');
    expect(api.post).not.toHaveBeenCalled();
  });
});

describe('UI-14: column view draws again when an item changes but the count stays', () => {
  const entry = (p, isDir = true) => ({ name: p.split('/').pop(), path: p, is_dir: isDir, size: 1, mtime: 1 });
  function fakeFm(fileList) {
    const windowEl = document.createElement('div');
    const list = document.createElement('div');
    windowEl.append(list);
    document.body.append(windowEl);
    return {
      windowEl,
      list,
      viewport: windowEl,
      currentPath: '/mnt/user/Photos',
      fileList,
      selectedPaths: new Set(),
      lastSelectedIndex: -1,
      showHidden: false,
      pane: { resetSelection: vi.fn() },
      loadPath: vi.fn(),
      openListItem: vi.fn(),
      updateRowSelectionUI: vi.fn(),
      updateSelectionToolbar: vi.fn(),
      contextMenu: { show: vi.fn() },
    };
  }

  it('a rename redraws the current column; the same list keeps it', () => {
    vi.mocked(api.get).mockResolvedValue({ dirs: [] });
    const fm = fakeFm([entry('/mnt/user/Photos/old.jpg', false)]);
    const first = renderColumns(fm);
    expect(renderColumns(fm)).toBe(first);
    fm.fileList = [entry('/mnt/user/Photos/new.jpg', false)];
    const second = renderColumns(fm);
    expect(second).not.toBe(first);
    expect(second.querySelector('.fm-mcol-current').textContent).toContain('new.jpg');
    expect(listSignature([])).toBe(listSignature(undefined));
  });
});

describe('UI-20: dialogs keep the keyboard', () => {
  it('an open native dialog ("Add photos") stops the File Explorer keys behind it', () => {
    expect(isFmModalBlocking()).toBe(false);
    const dlg = document.createElement('dialog');
    dlg.setAttribute('open', '');
    document.body.append(dlg);
    expect(isFmModalBlocking()).toBe(true);
    dlg.removeAttribute('open');
    expect(isFmModalBlocking()).toBe(false);
  });

  it('a hidden modal found first no longer hides an open one', () => {
    const hidden = document.createElement('div');
    hidden.className = 'quicklook-modal-overlay';
    hidden.style.display = 'none';
    document.body.append(hidden);
    expect(isFmModalBlocking()).toBe(false);
    const dlg = document.createElement('dialog');
    dlg.setAttribute('open', '');
    document.body.append(dlg);
    expect(isFmModalBlocking()).toBe(true);
  });

  it('the search filter chips keep the focus when they are drawn again', () => {
    const bar = document.createElement('div');
    document.body.append(bar);
    const win = { filterBar: bar, prefix: 'fm-', pane: { filters: { type: '', when: '', size: '', scope: 'here' } } };
    const onChange = vi.fn();
    renderFilterBar(win, onChange);
    const kind = /** @type {HTMLSelectElement} */ (bar.querySelector('select[data-filter="type"]'));
    kind.focus();
    kind.value = kind.options[1].value;
    kind.dispatchEvent(new Event('change'));
    expect(onChange).toHaveBeenCalled();
    const again = bar.querySelector('select[data-filter="type"]');
    expect(again).not.toBe(kind); // drawn anew
    expect(document.activeElement).toBe(again);
    const everywhere = /** @type {HTMLElement} */ (bar.querySelector('[data-scope="everywhere"]'));
    everywhere.focus();
    everywhere.click();
    expect(document.activeElement).toBe(bar.querySelector('[data-scope="everywhere"]'));
    // "Clear filters" hides itself: the focus goes to the first chip
    const clear = /** @type {HTMLElement} */ (bar.querySelector('.fm-chip-clear'));
    clear.focus();
    clear.click();
    expect(document.activeElement).toBe(bar.querySelector('[data-scope="here"]'));
  });
});

describe('UI-24: selections over a thousand, older undo toasts, and words', () => {
  it('a delete of more than a thousand goes in requests of a thousand, not one by one', async () => {
    const paths = Array.from({ length: DELETE_BATCH * 2 + 1 }, (_, i) => `/mnt/user/x/${i}`);
    vi.mocked(api.post).mockImplementation(async (url, body) => ({
      results: body.paths.map((p) => ({ path: p, ok: true, trash_id: `t-${p}` })),
    }));
    const seen = [];
    const out = await deletePaths(paths, { onEach: (n) => seen.push(n) });
    expect(vi.mocked(api.post).mock.calls.map((c) => c[1].paths.length)).toEqual([1000, 1000, 1]);
    expect(out).toHaveLength(paths.length);
    expect(out.every((r) => r.ok)).toBe(true);
    expect(seen).toEqual([1000, 2000, 2001]);
  });

  it('a later request that fails keeps what the earlier ones did (R5-3)', async () => {
    const paths = Array.from({ length: 2500 }, (_, i) => `/mnt/user/x/${i}`);
    let n = 0;
    vi.mocked(api.post).mockImplementation(async (url, body) => {
      if (++n === 3) throw Object.assign(new Error('Request timed out'), { status: 504 });
      return { results: body.paths.map((p) => ({ path: p, ok: true, trash_id: `t-${p}` })) };
    });
    const seen = [];
    const out = await deletePaths(paths, { onEach: (k) => seen.push(k) });
    expect(out).toHaveLength(2500);
    expect(out.slice(0, 2000).every((r) => r.ok && r.trashId)).toBe(true);
    expect(out.slice(2000).every((r) => !r.ok && r.message === 'Request timed out')).toBe(true);
    expect(seen).toEqual([1000, 2000, 2500]);
  });

  it('an older server that takes one path at a time still gets them one by one', async () => {
    vi.mocked(api.post).mockImplementation(async (url, body) => {
      if (body.paths) throw Object.assign(new Error('x'), { status: 422 });
      return { trash_id: `t-${body.path}` };
    });
    const seen = [];
    const out = await deletePaths(['/a', '/b'], { onEach: (n) => seen.push(n) });
    expect(out.map((r) => r.trashId)).toEqual(['t-/a', 't-/b']);
    expect(seen).toEqual([1, 2]);
  });

  it('renaming more than the server takes says so plainly, with no dialog', () => {
    const items = Array.from({ length: RENAME_MAX + 1 }, (_, i) => ({ name: `f${i}`, path: `/x/f${i}` }));
    expect(openBatchRename(items)).toBeNull();
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('1,000'), 'warning');
    expect(document.getElementById('fm-batch-rename')).toBeNull();
  });

  it('every server confirmation has its words in German, Chinese, Spanish and French', async () => {
    const src = readFileSync(path.join(HERE, '../confirm-text.js'), 'utf8');
    const actions = [...src.matchAll(/^ {2}'([a-z0-9_.]+)': \[/gm)].map((m) => m[1]);
    expect(actions).toContain('ha.takeover');
    const key = (a) => a.replace(/[^a-z0-9]+/gi, '_');
    for (const lang of ['de', 'zh', 'es', 'fr']) {
      const { default: words } = await import(`../locales/${lang}.js`);
      const missing = actions.filter((a) => !words[`confirm.${key(a)}.title`] || !words[`confirm.${key(a)}.msg`]);
      expect({ lang, missing }).toEqual({ lang, missing: [] });
    }
    const { default: de } = await import('../locales/de.js');
    expect(de['fmiso.copying']).toBe('Wird aus {name} kopiert…');
    expect(confirmTextFor({ action: 'ha.take_back' }).title).toBe('Take the name back');
  });
});
