// The Bin's own page in Files (bincv-a, the board FilesBin and the owner's 13 Dec answers): items by
// the day they were deleted with where they were, who deleted them and when they go; Put back on every
// row; Delete for good on chosen items and Empty for administrators only, both asking first; the Empty
// question names how many, how big and whose, with no word to type; a sleeping drive's bin is named.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showActionToast: vi.fn(),
}));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}));
vi.mock('../components/fm-settings.js', () => ({ openFilesSettings: vi.fn() }));

const { showToast, showDangerConfirm, showActionToast } = await import('../toast.js');
const { api } = await import('../api.js');
const bin = await import('../components/fm-bin-view.js');

const DAY = 86400;
const NOW = Date.UTC(2026, 11, 13, 15, 0, 0) / 1000; // Sun 13 Dec 2026, 15:00 UTC
const POOL = '/mnt/user';
const item = (o) => ({
  id: o.name,
  path: `${POOL}/${o.root || 'Household'}/.RecycleBin/files/${o.name}`,
  root_path: `${POOL}/${o.root || 'Household'}`,
  is_dir: false,
  size: 1000,
  count: 0,
  deleted_by: '',
  deleted_by_name: '',
  mine: false,
  original_path: `${POOL}/${o.root || 'Household'}/Recipes/${o.name}`,
  ...o,
});
const DATA = () => ({
  items: [
    item({
      name: 'Beach.mov',
      size: 1_900_000_000,
      deleted_at: NOW - 3600,
      leaves_at: NOW + 30 * DAY - 3600,
      mine: true,
      deleted_by: 'sam',
      deleted_by_name: 'Sam',
    }),
    item({
      name: 'Lasagne.docx',
      size: 12_000_000,
      deleted_at: NOW - 7200,
      leaves_at: NOW + 30 * DAY - 7200,
      deleted_by: 'alex',
      deleted_by_name: 'Alex',
    }),
    item({
      name: 'Homework',
      is_dir: true,
      size: 0,
      count: 14,
      root: 'Documents',
      deleted_at: NOW - 6 * DAY,
      leaves_at: NOW + 24 * DAY,
      deleted_by: 'den',
      deleted_by_name: 'Den',
    }),
    item({
      name: 'Old letter.pdf',
      deleted_at: NOW - 29 * DAY,
      leaves_at: NOW + 1.5 * DAY,
      mine: true,
      deleted_by: 'sam',
      deleted_by_name: 'Sam',
    }),
    item({ name: 'Scan.pdf', original_path: '', deleted_at: NOW - 70 * DAY, leaves_at: NOW + 3 * DAY }),
  ],
  asleep: [{ root_path: `${POOL}/Backups`, items: 3 }],
  rules: { keep_days: 30, max_percent_of_disk: 10, min_days: 1, soon_days: 7 },
  others_private: { items: 2, bytes: 2_000_000 },
  meters: [
    { root_path: `${POOL}/Household`, bytes: 10, cap: 1000 },
    { root_path: `${POOL}/Media`, bytes: 400, cap: 1000 },
  ],
});

function fakeFm() {
  const windowEl = document.createElement('div');
  windowEl.innerHTML = `<div class="fm-head"><div class="fm-path-container"></div><label><input class="fm-search-input" /></label><button class="fm-settings-btn"></button></div>
    <div class="fm-main-pane"><div class="fm-viewport"></div></div>`;
  document.body.append(windowEl);
  return {
    windowEl,
    viewport: windowEl.querySelector('.fm-viewport'),
    searchInput: windowEl.querySelector('.fm-search-input'),
    sidebarTree: { render: vi.fn() },
    loadPath: vi.fn(),
    binChanged: vi.fn(),
    _inBin: true,
  };
}

const admin = { scopes: ['shares:*', 'storage:read'] };
const person = { scopes: ['shares:read', 'shares:user_write'] };
const page = (fm) => fm.windowEl.querySelector('.fmbin');
const rows = (fm) => [...fm.windowEl.querySelectorAll('.fmbin-row')].map((r) => r.dataset.binName);

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  vi.setSystemTime(NOW * 1000);
  api.get.mockResolvedValue(DATA());
  /** @type {any} */ (globalThis).kibotoUser = admin;
});
afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
});

describe('when an item goes, and which day it was deleted', () => {
  it('says days left, Tomorrow and within a day', () => {
    expect(bin.goesText({ leaves_at: NOW + 30 * DAY - 3600 }, NOW)).toBe('30 days left');
    expect(bin.goesText({ leaves_at: NOW + 3 * DAY }, NOW)).toBe('3 days left');
    expect(bin.goesText({ leaves_at: NOW + 1.5 * DAY }, NOW)).toBe('Tomorrow');
    expect(bin.goesText({ leaves_at: NOW + 600 }, NOW)).toBe('Goes within a day');
    expect(bin.goesText({ leaves_at: 0 }, NOW)).toBe('');
  });

  it('groups by today, earlier this month, last month and older', () => {
    expect(bin.dayGroup(NOW - 3600, NOW)).toBe('today');
    expect(bin.dayGroup(NOW - 6 * DAY, NOW)).toBe('month');
    expect(bin.dayGroup(NOW - 20 * DAY, NOW)).toBe('last');
    expect(bin.dayGroup(NOW - 60 * DAY, NOW)).toBe('older');
  });

  it('names who deleted what for the Empty question', () => {
    const items = DATA().items;
    expect(bin.whoseWords(items)).toMatch(/^you, Alex,? and Den$/);
    expect(bin.whoseWords([items[4]])).toBe('');
  });
});

describe('the page', () => {
  it('lists items by day with where they were, who deleted them and when they go', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    expect(fm.windowEl.querySelector('.fm-main-pane').classList.contains('fm-at-bin')).toBe(true);
    expect(rows(fm)).toEqual(['Beach.mov', 'Lasagne.docx', 'Homework', 'Old letter.pdf', 'Scan.pdf']);
    const days = [...page(fm).querySelectorAll('.fmbin-day')].map((h) => h.firstElementChild.textContent);
    expect(days).toEqual(['Today', 'Earlier this month', 'Last month', 'Older']);
    const beach = page(fm).querySelector('[data-bin-name="Beach.mov"]');
    expect(beach.querySelector('.fmbin-who').textContent).toContain('You');
    expect(beach.querySelector('.fmbin-goes').textContent).toBe('30 days left');
    expect(page(fm).querySelector('[data-bin-name="Homework"] .fmbin-sub').textContent).toBe('Folder · 14 items');
    expect(page(fm).querySelector('[data-bin-name="Scan.pdf"] .fmbin-who').textContent).toBe('Over the network');
    expect(page(fm).querySelector('[data-bin-name="Scan.pdf"] .fmbin-goes').classList.contains('is-soon')).toBe(true);
    // the head: "Bin" with how many and how big; Empty for an administrator
    expect(fm.windowEl.querySelector('.fmbin-headline').textContent).toContain('5 items');
    expect(fm.windowEl.querySelector('.fmbin-empty').hidden).toBe(false);
    expect(fm.searchInput.placeholder).toBe('Search the bin');
    // a sleeping drive's bin is named, never read
    expect(page(fm).querySelector('.fmbin-asleep').textContent).toContain('Backups');
    // the fullest bin's share of its drive
    expect(page(fm).querySelector('.fm-store-fill').dataset.pct).toBe('40');
    expect(bin.binMeta()).toBe('5 items');
    expect(fm.sidebarTree.render).toHaveBeenCalled();
  });

  it('the chips, the place, the sort and the search narrow the list', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    page(fm).querySelector('[data-bin-filter="mine"]').click();
    expect(rows(fm)).toEqual(['Beach.mov', 'Old letter.pdf']);
    page(fm).querySelector('[data-bin-filter="soon"]').click();
    expect(rows(fm)).toEqual(['Old letter.pdf', 'Scan.pdf']);
    page(fm).querySelector('[data-bin-filter="all"]').click();
    const from = page(fm).querySelector('[data-bin-from]');
    from.value = `${POOL}/Documents`;
    from.dispatchEvent(new Event('change', { bubbles: true }));
    expect(rows(fm)).toEqual(['Homework']);
    const back = page(fm).querySelector('[data-bin-from]');
    back.value = '';
    back.dispatchEvent(new Event('change', { bubbles: true }));
    const sort = page(fm).querySelector('[data-bin-sort]');
    sort.value = 'big';
    sort.dispatchEvent(new Event('change', { bubbles: true }));
    expect(rows(fm)[0]).toBe('Beach.mov');
    expect(page(fm).querySelector('.fmbin-day')).toBeNull(); // largest first: one list
    bin.binSearch(fm, 'lasagne');
    expect(rows(fm)).toEqual(['Lasagne.docx']);
    bin.binSearch(fm, 'nothing like it');
    expect(page(fm).querySelector('.fmbin-none').textContent).toBe('Nothing matches these filters.');
  });

  it('selecting shows the count and size, and Put back and Delete for good for an admin', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    const sel = () => page(fm).querySelector('.fmbin-sel');
    expect(sel().classList.contains('has-sel')).toBe(false);
    const box = page(fm).querySelector('[data-bin-check="Lasagne.docx"]');
    box.checked = true;
    box.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sel().classList.contains('has-sel')).toBe(true);
    expect(sel().textContent).toContain('1 selected');
    expect(page(fm).querySelector('[data-bin-all]').indeterminate).toBe(true); // some, not all
    expect(sel().querySelector('[data-bin-act="purge-sel"]')).not.toBeNull();
    const all = page(fm).querySelector('[data-bin-all]');
    all.checked = true;
    all.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sel().textContent).toContain('5 selected');
    const none = page(fm).querySelector('[data-bin-all]');
    none.checked = false;
    none.dispatchEvent(new Event('change', { bubbles: true }));
    expect(sel().classList.contains('has-sel')).toBe(false);
    page(fm).querySelector('[data-bin-check="Beach.mov"]').click();
    page(fm).querySelector('[data-bin-act="clear"]').click();
    expect(sel().classList.contains('has-sel')).toBe(false);
  });

  it('someone who is not an administrator gets Put back only', async () => {
    /** @type {any} */ (globalThis).kibotoUser = person;
    const fm = fakeFm();
    await bin.showBin(fm);
    page(fm).querySelector('[data-bin-check="Beach.mov"]').click();
    expect(page(fm).querySelector('[data-bin-act="purge-sel"]')).toBeNull();
    expect(fm.windowEl.querySelector('.fmbin-empty').hidden).toBe(true);
    page(fm).dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }));
    expect(showDangerConfirm).not.toHaveBeenCalled();
  });

  it('Put back says where the item went, with Open the folder', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    api.post.mockResolvedValueOnce({ status: 'ok', path: `${POOL}/Household/Recipes/Lasagne.docx` });
    page(fm).querySelector('[data-bin-name="Lasagne.docx"] [data-bin-act="restore"]').click();
    await vi.waitFor(() => expect(showActionToast).toHaveBeenCalled());
    expect(api.post).toHaveBeenCalledWith('/api/fs/trash/restore', { item_id: 'Lasagne.docx' });
    const [msg, action, open] = showActionToast.mock.calls[0];
    expect(msg).toBe('“Lasagne.docx” is back in Recipes');
    expect(action).toBe('Open the folder');
    open();
    expect(fm.loadPath).toHaveBeenCalledWith(`${POOL}/Household/Recipes`);
    expect(fm.binChanged).toHaveBeenCalledWith([`${POOL}/Household/Recipes/Lasagne.docx`]);
  });

  it('putting back several says how many; a refusal is said', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    api.post.mockResolvedValueOnce({ path: 'a' }).mockResolvedValueOnce({ path: 'b' });
    page(fm).querySelector('[data-bin-check="Beach.mov"]').click();
    page(fm).querySelector('[data-bin-check="Lasagne.docx"]').click();
    page(fm).querySelector('[data-bin-act="restore-sel"]').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Restored 2 items', 'success'));
    api.post.mockRejectedValueOnce(new Error('no room'));
    expect(await bin.putBack(fm, [DATA().items[0]])).toBe(0);
    expect(showToast).toHaveBeenCalledWith('Restore failed: no room', 'error');
  });

  it('Delete for good asks, then deletes the chosen items by their ids', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    page(fm).querySelector('[data-bin-check="Lasagne.docx"]').click();
    page(fm).dispatchEvent(new KeyboardEvent('keydown', { key: 'Delete', bubbles: true }));
    page(fm).querySelector('[data-bin-act="purge-sel"]').click();
    expect(showDangerConfirm).toHaveBeenCalledTimes(2);
    const [title, msg, ok, , opts] = showDangerConfirm.mock.calls[0];
    expect(title).toBe('Delete 1 item for good?');
    expect(msg).toBe('11.4 MB. This can’t be undone.');
    expect(opts).toMatchObject({ okText: 'Delete for good', cancelText: 'Keep them' });
    api.post.mockResolvedValueOnce({ results: [{ id: 'Lasagne.docx', ok: false, error: 'failed' }] });
    await ok();
    expect(api.post).toHaveBeenCalledWith('/api/fs/trash/purge', { item_ids: ['Lasagne.docx'] });
    expect(showToast).toHaveBeenCalledWith('Some items could not be deleted for good.', 'error');
    bin.askForGood(fm, []);
    expect(showDangerConfirm).toHaveBeenCalledTimes(2);
  });

  it('the Empty question names how many, how big and whose; a tick keeps it to mine', async () => {
    const fm = fakeFm();
    await bin.showBin(fm);
    fm.windowEl.querySelector('.fmbin-empty').click();
    const [title, msg, ok, , opts] = showDangerConfirm.mock.calls[0];
    expect(title).toBe('Delete 7 items for good?'); // five shown and two from people's own files
    expect(msg).toMatch(
      /deleted by you, Alex,? and Den\. This can’t be undone\. Also from people’s own files: 2 items \(1\.9 MB\)\.$/
    );
    expect(opts.tick.label).toBe('Only what I deleted (2 items)');
    expect(opts).not.toHaveProperty('typeToConfirm');
    api.post.mockResolvedValueOnce({ results: [] });
    await ok({ ticked: true });
    expect(api.post).toHaveBeenCalledWith('/api/fs/trash/purge', { item_ids: ['Beach.mov', 'Old letter.pdf'] });
    expect(api.delete).not.toHaveBeenCalled();
    api.delete.mockResolvedValueOnce({ purged_count: 7, skipped_asleep: 1 });
    await ok({ ticked: false });
    expect(api.delete).toHaveBeenCalledWith('/api/fs/trash/empty', { confirmed: true });
    expect(showToast).toHaveBeenCalledWith('Emptied. A bin on a sleeping drive is emptied once it wakes.', 'info');
    api.delete.mockResolvedValueOnce({ purged_count: 7 });
    await ok();
    expect(showToast).toHaveBeenCalledWith('Recycle Bin emptied. The space is free again.', 'success');
    api.delete.mockRejectedValueOnce(new Error('refused'));
    await ok();
    expect(showToast).toHaveBeenCalledWith('refused', 'error');
  });

  it('with nobody named, the question still says the size', async () => {
    api.get.mockResolvedValueOnce({ items: [DATA().items[4]] });
    const fm = fakeFm();
    await bin.showBin(fm);
    bin.askEmpty(fm);
    const [, msg, , , opts] = showDangerConfirm.mock.calls[0];
    expect(msg).toMatch(/^1,?000 B\. This can’t be undone\.$/);
    expect(opts.tick).toBeUndefined();
  });

  it('a bin that cannot be read says so; leaving takes the page and the head away', async () => {
    api.get.mockRejectedValueOnce(new Error('offline'));
    const fm = fakeFm();
    await bin.showBin(fm);
    expect(showToast).toHaveBeenCalledWith('offline', 'error');
    expect(page(fm).querySelector('.fmbin-none').textContent).toBe('The bin is empty.');
    page(fm).querySelector('[data-bin-act="settings"]').click();
    bin.leaveBin(fm);
    expect(page(fm)).toBeNull();
    expect(fm.windowEl.querySelector('.fmbin-headline, .fmbin-empty')).toBeNull();
    bin.leaveBin(fm); // twice is harmless
    const { openFilesSettings } = await import('../components/fm-settings.js');
    await vi.waitFor(() => expect(openFilesSettings).toHaveBeenCalled());
  });

  it('who may empty: the scopes the server checks', () => {
    expect(bin.mayEmpty(admin)).toBe(true);
    expect(bin.mayEmpty(person)).toBe(false);
    expect(bin.mayEmpty(null)).toBe(false);
  });
});
