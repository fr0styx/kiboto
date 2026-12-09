/** SET-05: rename works; one delete, one question; the menu opens on empty space. */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { FmContextMenu } from '../components/file-manager-helpers.js';
import { FileManagerWindow, renameBody, shownName, allInBin, binConfirmText } from '../components/file-manager.js';
import { showConfirmToast, showDangerConfirm } from '../toast.js';
import { api } from '../api.js';

// the earlier-versions window loads on demand; here only its opening is checked
vi.mock('../components/file-versions.js', () => ({ openPreviousVersions: vi.fn() }));

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

const src = (p) => readFileSync(resolve(__dirname, '..', p), 'utf8');
const BIN = '/mnt/user/Docs/.RecycleBin/files/1794349636_budget.csv';

describe('rename (SET-05)', () => {
  it('sends what the server takes: the item and its new name', () => {
    expect(renameBody('/mnt/user/Docs/old.txt', ' new.txt ')).toEqual({
      path: '/mnt/user/Docs/old.txt',
      new_name: 'new.txt',
    });
  });

  it('no rename request carries the old field names', () => {
    const page = src('components/file-manager.js');
    expect(page).not.toContain('old_path');
    // one rename for the prompt and the inline box (renameItem), one for Ctrl+Z renaming back
    expect(page.match(/api\.post\('\/api\/fs\/rename', renameBody\(/g)).toHaveLength(1);
    expect(src('components/fm-undo.js').match(/api\.post\('\/api\/fs\/rename', renameBody\(/g)).toHaveLength(1);
  });
});

describe('one delete, one question (SET-05)', () => {
  let fm;
  beforeEach(() => {
    vi.clearAllMocks();
    fm = Object.create(FileManagerWindow.prototype);
    Object.assign(fm, { selectedPaths: new Set(), fileList: [], clearSelection: vi.fn(), deleteWithProgress: vi.fn() });
  });

  it('outside the bin it moves to the Recycle Bin at once, with Undo (filesui-b)', async () => {
    /** @type {any} */ (globalThis).kibotoUser = null; // no choice made: no question
    fm.selectedPaths = new Set(['/mnt/user/Docs/letter.txt']);
    fm.bulkDelete();
    expect(showConfirmToast).not.toHaveBeenCalled();
    expect(showDangerConfirm).not.toHaveBeenCalled();
    expect(fm.deleteWithProgress).toHaveBeenCalledWith(['/mnt/user/Docs/letter.txt'], { permanent: false });
  });

  it('outside the bin it asks first, by name, when the person chose "Ask before moving to the bin"', async () => {
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { files: { ask_bin: true } } };
    fm.selectedPaths = new Set(['/mnt/user/Docs/letter.txt']);
    fm.bulkDelete();
    /** @type {any} */ (globalThis).kibotoUser = null;
    expect(showDangerConfirm).not.toHaveBeenCalled();
    const [title, msg, run, , options] = showConfirmToast.mock.calls[0];
    expect(title).toBe('Delete 1 item?');
    expect(msg).toBe('Move “letter.txt” to the Recycle Bin?');
    expect(options).toEqual({ okText: 'Move to Recycle Bin', destructive: false }); // it can be undone
    await run();
    expect(fm.deleteWithProgress).toHaveBeenCalledWith(['/mnt/user/Docs/letter.txt'], { permanent: false });
  });

  it('in the bin it is red, says "for good", and shows the name the file had', async () => {
    fm.fileList = [
      { path: BIN, name: '1794349636_budget.csv', trash_id: 't1', original_path: '/mnt/user/Docs/budget.csv' },
    ];
    fm.askDelete([BIN]);
    expect(showConfirmToast).not.toHaveBeenCalled();
    const [title, msg, run, , options] = showDangerConfirm.mock.calls[0];
    expect(title).toBe('Delete 1 item for good?');
    expect(msg).toBe("“budget.csv” will be deleted for good. This can't be undone.");
    expect(options.okText).toBe('Delete for good');
    await run();
    expect(fm.deleteWithProgress).toHaveBeenCalledWith([BIN], { permanent: true });
  });

  it('the name is found without the list too', () => {
    expect(shownName(BIN)).toBe('budget.csv');
    expect(shownName('/mnt/user/Docs/2024_report.pdf')).toBe('2024_report.pdf'); // not in a bin: untouched
    expect(allInBin([BIN, '/mnt/user/a'])).toBe(false);
    expect(binConfirmText([BIN, BIN])).toContain('2 items will be deleted for good');
  });

  it('the row button and the Delete key ask the same question', () => {
    const page = src('components/file-manager.js');
    expect(page).not.toContain("t('common.confirm', 'Confirm action'), confirmMsg");
    expect(page).toContain("this.bulkDeleteBtn?.addEventListener('click', () => this.bulkDelete());");
    expect(page).toContain('this.askDelete([path]);');
  });

  it('the request carries no "permanent" field the server never had', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'ok' });
    const real = Object.create(FileManagerWindow.prototype);
    Object.assign(real, { currentPath: '/mnt/user', loadPath: vi.fn(), offerUndo: vi.fn() });
    await real.deleteWithProgress([BIN], { permanent: true });
    expect(post).toHaveBeenCalledWith('/api/fs/delete', { path: BIN });
    post.mockRestore();
  });
});

describe('the right-click menu (SET-05)', () => {
  const open = (fm, item = null) => {
    document.body.innerHTML = '';
    const menu = new FmContextMenu({
      currentPath: '/mnt/user/Docs',
      currentSortBy: 'name',
      currentSortDir: 'asc',
      ...fm,
    });
    menu.show(new MouseEvent('contextmenu', { clientX: 5, clientY: 5 }), item);
    return document.getElementById('fm-context-menu');
  };
  const acts = (el) => [...el.querySelectorAll('[data-act]')].map((r) => r.dataset.act);

  it('has no "Delete permanently" and no Shift+Delete', () => {
    const el = open(
      { selectedPaths: new Set(['/mnt/user/Docs/a.txt']) },
      { name: 'a.txt', path: '/mnt/user/Docs/a.txt', is_dir: false }
    );
    expect(acts(el)).toContain('trash');
    expect(acts(el)).not.toContain('delete-perm');
    expect(el.querySelector('[data-act="trash"]').getAttribute('aria-label')).toBe('Move to bin');
    expect(el.textContent).not.toMatch(/permanently|Shift\+Delete/);
  });

  it('opens on empty space while one item is selected', () => {
    const el = open({ selectedPaths: new Set(['/mnt/user/Docs/a.txt']) });
    expect(el.style.display).toBe('block');
    expect(acts(el)).toEqual(expect.arrayContaining(['new-window', 'paste', 'fav-toggle-here']));
    // nothing about "the" item: none was clicked (the folder's menu, filesui-b: no delete of the selection)
    for (const act of ['rename', 'info', 'share', 'checksum', 'versions', 'ask-kib', 'trash'])
      expect(acts(el)).not.toContain(act);
  });

  it('has "Earlier versions…" in More from the start; nothing joins the menu after it opens', async () => {
    const get = vi.spyOn(api, 'get');
    const el = open(
      { selectedPaths: new Set(['/mnt/user/Docs/kept.txt']) },
      { name: 'kept.txt', path: '/mnt/user/Docs/kept.txt', mtime: 7 }
    );
    const before = acts(el);
    expect(before).toContain('versions');
    expect(el.querySelector('[data-act="versions"]').closest('.fm-ctx-more').hidden).toBe(true);
    await new Promise((r) => setTimeout(r, 0));
    expect(acts(el)).toEqual(before);
    expect(get).not.toHaveBeenCalled();
    el.querySelector('[data-act="more-toggle"]').click(); // More opens in place; the menu stays
    expect(el.style.display).toBe('block');
    expect(el.querySelector('.fm-ctx-more').hidden).toBe(false);
    el.querySelector('[data-act="versions"]').click(); // opens the earlier versions of that file
    expect(el.style.display).toBe('none');
    const versions = await import('../components/file-versions.js');
    await vi.waitFor(() =>
      expect(versions.openPreviousVersions).toHaveBeenCalledWith(
        '/mnt/user/Docs/kept.txt',
        'kept.txt',
        expect.any(Function)
      )
    );
    get.mockRestore();
  });

  it('a file on a sleeping disk is asked about again next time', async () => {
    const { hasVersions } = await import('../components/fm-actions.js');
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ available: false, count: 0, state: 'asleep' })
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ available: true, count: 1, state: 'ok' });
    expect(await hasVersions('/mnt/disk1/z.txt', 3)).toBe(false);
    expect(await hasVersions('/mnt/disk1/z.txt', 3)).toBe(false);
    expect(await hasVersions('/mnt/disk1/z.txt', 3)).toBe(true);
    expect(await hasVersions('/mnt/disk1/z.txt', 3)).toBe(true); // known now: not asked again
    expect(get).toHaveBeenCalledTimes(3);
    get.mockRestore();
  });

  it('in the bin the delete row says what it does', () => {
    const el = open(
      { selectedPaths: new Set([BIN]), _inBin: true },
      { name: '1794349636_budget.csv', path: BIN, is_dir: false, trash_id: 't1' }
    );
    expect(el.querySelector('[data-act="trash"]').getAttribute('aria-label')).toBe('Delete for good');
    expect(el.innerHTML).not.toContain('Move to bin');
  });
});
