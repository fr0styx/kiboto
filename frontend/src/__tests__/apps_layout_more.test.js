// The Apps rebuild (3 Dec), the person's own order: loading and saving the layout, folders made,
// renamed and removed from the folder bar, the folder sheet of one app, and reordering by dragging
// and with Alt + the arrow keys. Fixtures follow GET/PUT /api/docker/apps/layout.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { showToast, showPromptToast, showBottomSheet } from '../toast.js';
import {
  _setLayoutForTesting,
  appKey,
  normalizeLayout,
  loadLayout,
  layoutSupported,
  activeFolder,
  getLayout,
  isPinned,
  folderOf,
  togglePin,
  moveToFolder,
  removeFolder,
  renameFolder,
  inActiveFolder,
  layoutCompare,
  keysOf,
  moveBy,
  moveBefore,
  setOrder,
  renderFolderBar,
  askFolderName,
  chooseFolder,
  bindReorder,
  PINNED,
} from '../components/apps-layout.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showDangerConfirm: vi.fn(),
}));

const media = () => ({ folders: [{ name: 'Media', apps: ['plex', 'arr'] }], pinned: ['plex'], order: ['arr', 'b'] });

// saves wait 300 ms: fake timers, flushed after each test while the PUT is still mocked
beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  vi.spyOn(api, 'put').mockResolvedValue({});
  document.body.innerHTML = '';
});
afterEach(async () => {
  await vi.runOnlyPendingTimersAsync();
  vi.useRealTimers();
  vi.restoreAllMocks();
  _setLayoutForTesting({ folders: [], pinned: [], order: [] }, false);
});

describe('the layout as the server keeps it', () => {
  it('drops what is not a name, and folders without one', () => {
    expect(
      normalizeLayout({
        folders: [{ name: '  Media ', apps: ['plex', '', 3] }, { name: '   ' }, null, { apps: ['x'] }],
        pinned: 'plex',
        order: ['a', '', 'b'],
      })
    ).toEqual({ folders: [{ name: 'Media', apps: ['plex', '3'] }], pinned: [], order: ['a', 'b'] });
    expect(normalizeLayout(null)).toEqual({ folders: [], pinned: [], order: [] });
    expect(appKey({ __app: true, stack: 'arr', name: 'Arr' })).toBe('arr');
    expect(appKey({ name: 'sonarr', stack: 'arr' })).toBe('arr');
    expect(appKey({ name: 'plex' })).toBe('plex');
    expect(appKey(null)).toBe('');
    expect(keysOf([{ name: 'a' }, { name: 'b', stack: 'a' }, { name: '' }, { name: 'c' }])).toEqual(['a', 'c']);
  });

  it('loads it, and stays hidden on a server without the route', async () => {
    vi.spyOn(api, 'get').mockResolvedValueOnce(media());
    expect(await loadLayout()).toBe(true);
    expect(layoutSupported()).toBe(true);
    expect(getLayout().folders[0].name).toBe('Media');
    // a chosen folder that is gone falls back to every app
    _setLayoutForTesting(media(), true, 'Gone');
    vi.spyOn(api, 'get').mockResolvedValueOnce(media());
    await loadLayout();
    expect(activeFolder()).toBe('');
    // the pinned choice survives a reload
    _setLayoutForTesting(media(), true, PINNED);
    vi.spyOn(api, 'get').mockResolvedValueOnce(media());
    await loadLayout();
    expect(activeFolder()).toBe(PINNED);
    vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('404'));
    expect(await loadLayout()).toBe(false);
    expect(layoutSupported()).toBe(false);
  });

  it('saves once after a short wait, and says when it could not', async () => {
    _setLayoutForTesting(media(), true);
    const put = vi.mocked(api.put);
    const first = togglePin('arr');
    const second = togglePin('b');
    await vi.advanceTimersByTimeAsync(300);
    expect(await second).toBe(true);
    expect(put).toHaveBeenCalledTimes(1); // the first save was folded into the second
    expect(put).toHaveBeenCalledWith(
      '/api/docker/apps/layout',
      expect.objectContaining({ pinned: ['plex', 'arr', 'b'] })
    );
    expect(isPinned('b')).toBe(true);
    void first;
    put.mockRejectedValueOnce(new Error('disk full'));
    const failed = togglePin('b');
    await vi.advanceTimersByTimeAsync(300);
    expect(await failed).toBe(false);
    expect(isPinned('b')).toBe(false);
    expect(showToast).toHaveBeenCalledWith('Your order was not saved: disk full', 'error');
    // without the route nothing is sent
    _setLayoutForTesting(media(), false);
    expect(await togglePin('x')).toBe(false);
  });
});

describe('folders', () => {
  it('an app is in one folder at most; a new name makes the folder', () => {
    _setLayoutForTesting(media(), false);
    moveToFolder('arr', 'Downloads');
    expect(folderOf('arr')).toBe('Downloads');
    expect(getLayout().folders.find((f) => f.name === 'Media').apps).toEqual(['plex']);
    moveToFolder('b', ' Downloads ');
    expect(getLayout().folders.find((f) => f.name === 'Downloads').apps).toEqual(['arr', 'b']);
    moveToFolder('arr', '');
    expect(folderOf('arr')).toBe('');
    moveToFolder('arr', null);
    expect(folderOf('arr')).toBe('');
  });

  it('renames and removes, following the chosen folder', async () => {
    _setLayoutForTesting(media(), false, 'Media');
    expect(await renameFolder('Nope', 'X')).toBe(false);
    expect(await renameFolder('Media', '  ')).toBe(false);
    _setLayoutForTesting(
      {
        folders: [
          { name: 'Media', apps: [] },
          { name: 'Family', apps: [] },
        ],
      },
      false,
      'Media'
    );
    expect(await renameFolder('Media', 'Family')).toBe(false); // that name is taken
    await renameFolder('Media', ' Films ');
    expect(activeFolder()).toBe('Films');
    await renameFolder('Family', 'Kids');
    expect(activeFolder()).toBe('Films');
    await removeFolder('Kids');
    expect(activeFolder()).toBe('Films');
    await removeFolder('Films');
    expect(activeFolder()).toBe('');
    expect(getLayout().folders).toEqual([]);
  });

  it('shows every app without the route, and only the chosen folder with it', () => {
    _setLayoutForTesting(media(), false, 'Media');
    expect(inActiveFolder({ name: 'b' })).toBe(true);
    _setLayoutForTesting(media(), true, 'Missing');
    expect(inActiveFolder({ name: 'plex' })).toBe(false);
  });
});

describe('the own order', () => {
  it('sorts pinned first, then the own order, then the fallback', () => {
    _setLayoutForTesting(media(), true);
    const byName = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
    const rows = [{ name: 'z' }, { name: 'y' }, { name: 'b' }, { name: 'arr' }, { name: 'sonarr', stack: 'arr' }];
    rows.sort(layoutCompare(byName));
    expect(rows.map((r) => r.name)).toEqual(['arr', 'sonarr', 'b', 'y', 'z']);
  });

  it('moves within the shown apps, never past the edge or across the pinned ones', () => {
    _setLayoutForTesting(media(), true);
    expect(moveBy(['plex', 'arr', 'b'], 'b', 1)).toBeNull(); // already last
    expect(moveBy(['plex', 'arr', 'b'], 'gone', 1)).toBeNull();
    expect(moveBy(['plex', 'arr', 'b'], 'arr', 1)).toEqual(['plex', 'b', 'arr']);
    expect(moveBefore(['plex', 'arr', 'b'], 'b', 'b')).toBeNull();
    expect(moveBefore(['plex', 'arr', 'b'], 'x', 'b')).toBeNull();
    expect(moveBefore(['plex', 'arr', 'b'], 'b', 'x')).toBeNull();
    expect(moveBefore(['plex', 'arr', 'b'], 'b', 'plex')).toBeNull(); // pin it to move it up there
  });

  it('keeps the place of the apps that were not shown', () => {
    _setLayoutForTesting({ folders: [], pinned: [], order: ['a', 'hidden', 'b', 'c'] }, false);
    setOrder(['c', 'a']);
    expect(getLayout().order).toEqual(['c', 'a', 'hidden', 'b']);
  });
});

describe('the folder bar', () => {
  const rows = [{ name: 'plex' }, { name: 'arr' }, { name: 'b' }, { name: 'sonarr', stack: 'arr' }];
  const chips = (bar) =>
    [...bar.querySelectorAll('.cw-folder-chip')].map(
      (b) => `${b.childNodes[0].textContent}:${b.querySelector('.docker-count-badge').textContent}`
    );

  it('stays hidden without the route', () => {
    renderFolderBar(null, rows, vi.fn()); // no bar: nothing to do
    const bar = document.createElement('div');
    _setLayoutForTesting(media(), false);
    renderFolderBar(bar, rows, vi.fn());
    expect(bar.hidden).toBe(true);
    expect(bar.innerHTML).toBe('');
  });

  it('counts what the list shows when the chip is chosen: each row, so a stack with the Docker details is its containers', () => {
    // with the details the list has a row for each container: "All apps" stood at 29 beside the filter's "All 56"
    const bar = document.createElement('div');
    _setLayoutForTesting(media(), true);
    renderFolderBar(bar, rows, vi.fn());
    expect(chips(bar)).toEqual(['All apps:4', 'Pinned:1', 'Media:3']);
    // without them a stack is one row, and so one app
    const merged = [{ name: 'plex' }, { name: 'arr', stack: 'arr', __app: true }, { name: 'b' }];
    renderFolderBar(bar, merged, vi.fn());
    expect(chips(bar)).toEqual(['All apps:3', 'Pinned:1', 'Media:2']);
  });

  it('has All, Pinned and each folder with its count; Rename and Remove only for a chosen folder', () => {
    const bar = document.createElement('div');
    document.body.append(bar);
    const onChange = vi.fn();
    _setLayoutForTesting(media(), true);
    renderFolderBar(bar, rows, onChange);
    expect(bar.hidden).toBe(false);
    expect(chips(bar)).toEqual(['All apps:4', 'Pinned:1', 'Media:3']);
    expect(bar.querySelector('[data-folder-act="rename"]')).toBeNull();
    expect(bar.querySelector('.cw-folder-chip.active')?.getAttribute('data-folder')).toBe('');
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder="Media"]')).click();
    expect(activeFolder()).toBe('Media');
    expect(onChange).toHaveBeenCalledTimes(1);
    renderFolderBar(bar, rows, onChange); // drawn again: one click handler still
    expect(bar.querySelector('[data-folder="Media"]')?.getAttribute('aria-pressed')).toBe('true');
    expect(bar.querySelector('[data-folder-act="rename"]')).not.toBeNull();
    expect(bar.querySelector('[data-folder-act="remove"]')).not.toBeNull();
    bar.click(); // not on a button
    expect(onChange).toHaveBeenCalledTimes(1);
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder=""]')).click();
    expect(activeFolder()).toBe('');
    expect(onChange).toHaveBeenCalledTimes(2);
  });

  it('a Pinned chip shows while it is chosen, even with nothing pinned', () => {
    const bar = document.createElement('div');
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, true, PINNED);
    renderFolderBar(bar, rows, vi.fn());
    expect(chips(bar)).toEqual(['All apps:4', 'Pinned:0']);
    expect(bar.querySelector('[data-folder-act="remove"]')).toBeNull(); // Pinned is not a folder
    _setLayoutForTesting({ folders: [], pinned: [], order: [] }, true);
    renderFolderBar(bar, rows, vi.fn());
    expect(chips(bar)).toEqual(['All apps:4']);
  });

  it('makes, renames and removes a folder', async () => {
    const bar = document.createElement('div');
    const onChange = vi.fn();
    _setLayoutForTesting(media(), true);
    renderFolderBar(bar, rows, onChange);
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder-act="new"]')).click();
    const [title, , value, answer] = showPromptToast.mock.calls.at(-1);
    expect(title).toBe('New folder');
    expect(value).toBe('');
    answer('  Family  ');
    expect(activeFolder()).toBe('Family');
    expect(getLayout().folders.map((f) => f.name)).toEqual(['Media', 'Family']);
    expect(onChange).toHaveBeenCalledTimes(1);
    // the same name again only chooses it
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder-act="new"]')).click();
    showPromptToast.mock.calls.at(-1)[3]('Family');
    expect(getLayout().folders).toHaveLength(2);

    renderFolderBar(bar, rows, onChange);
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder-act="rename"]')).click();
    expect(showPromptToast.mock.calls.at(-1)[0]).toBe('Rename the folder');
    expect(showPromptToast.mock.calls.at(-1)[2]).toBe('Family');
    showPromptToast.mock.calls.at(-1)[3]('Kids');
    await vi.waitFor(() => expect(activeFolder()).toBe('Kids'));

    renderFolderBar(bar, rows, onChange);
    /** @type {HTMLElement} */ (bar.querySelector('[data-folder-act="remove"]')).click();
    expect(activeFolder()).toBe('');
    expect(getLayout().folders.map((f) => f.name)).toEqual(['Media']);
  });

  it('a name is trimmed to 40 letters, and an empty answer does nothing', () => {
    const done = vi.fn();
    askFolderName('', done);
    showPromptToast.mock.calls.at(-1)[3]('   ');
    showPromptToast.mock.calls.at(-1)[3](null);
    expect(done).not.toHaveBeenCalled();
    showPromptToast.mock.calls.at(-1)[3]('x'.repeat(50));
    expect(done).toHaveBeenCalledWith('x'.repeat(40));
  });
});

describe('the folder sheet of one app', () => {
  it('ticks its folder, offers a new one and "In no folder"', async () => {
    _setLayoutForTesting(
      {
        folders: [
          { name: 'Media', apps: ['plex'] },
          { name: 'Tools', apps: [] },
        ],
        pinned: [],
        order: [],
      },
      false
    );
    const onChange = vi.fn();
    chooseFolder('plex', 'Plex', onChange);
    const sheet = showBottomSheet.mock.calls.at(-1)[0];
    expect(sheet.title).toBe('Folder for Plex');
    expect(sheet.items.map((i) => `${i.icon} ${i.label}`)).toEqual([
      '✓ Media',
      '📁 Tools',
      '➕ New folder',
      '✕ In no folder',
    ]);
    await sheet.items[1].onClick();
    expect(folderOf('plex')).toBe('Tools');
    expect(onChange).toHaveBeenCalledTimes(1);
    sheet.items[2].onClick();
    showPromptToast.mock.calls.at(-1)[3]('Video');
    await vi.waitFor(() => expect(folderOf('plex')).toBe('Video'));
    await sheet.items[3].onClick();
    expect(folderOf('plex')).toBe('');
    // an app in no folder is not offered "In no folder"
    chooseFolder('plex', 'Plex', onChange);
    expect(showBottomSheet.mock.calls.at(-1)[0].items.map((i) => i.label)).not.toContain('In no folder');
  });
});

describe('reordering in the list', () => {
  /** @returns {{ root: HTMLElement, moved: any, ctx: any }} */
  function list(enabled = true) {
    const root = document.createElement('div');
    root.innerHTML = ['plex', 'arr', 'b', 'c']
      .map((k) => `<div data-drag-key="${k}" tabindex="0"><span class="inner">${k}</span></div>`)
      .join('');
    document.body.append(root);
    const moved = vi.fn();
    const ctx = { shown: () => ['plex', 'arr', 'b', 'c'], enabled: () => enabled, moved };
    bindReorder(root, ctx);
    bindReorder(root, ctx); // bound once
    return { root, moved, ctx };
  }
  const item = (root, k) => /** @type {HTMLElement} */ (root.querySelector(`[data-drag-key="${k}"]`));
  const drag = (el, type, dataTransfer = null) => {
    const e = new Event(type, { bubbles: true, cancelable: true });
    if (dataTransfer) Object.defineProperty(e, 'dataTransfer', { value: dataTransfer });
    el.dispatchEvent(e);
    return e;
  };

  beforeEach(() => {
    _setLayoutForTesting({ folders: [], pinned: ['plex'], order: [] }, true);
  });

  it('drops an app before another, and says its new place', () => {
    const { root, moved } = list();
    const dt = { setData: vi.fn(), effectAllowed: '' };
    drag(item(root, 'c').querySelector('.inner'), 'dragstart', dt);
    expect(dt.setData).toHaveBeenCalledWith('text/plain', 'c');
    expect(dt.effectAllowed).toBe('move');
    expect(item(root, 'c').classList.contains('is-dragging')).toBe(true);
    const over = drag(item(root, 'b'), 'dragover');
    expect(over.defaultPrevented).toBe(true);
    drag(item(root, 'arr'), 'dragover');
    expect(item(root, 'b').classList.contains('is-drop-target')).toBe(false);
    expect(item(root, 'arr').classList.contains('is-drop-target')).toBe(true);
    drag(root, 'dragover'); // between the items: nothing
    drag(item(root, 'arr'), 'drop');
    expect(moved).toHaveBeenCalledWith('c', 2);
    expect(getLayout().order).toEqual(['plex', 'c', 'arr', 'b']);
    expect(root.querySelector('.is-dragging, .is-drop-target')).toBeNull();
  });

  it('ignores a drop across the pinned apps, outside the items, or with no drag', () => {
    const { root, moved } = list();
    drag(item(root, 'b'), 'dragover'); // no drag going on
    expect(item(root, 'b').classList.contains('is-drop-target')).toBe(false);
    drag(item(root, 'b'), 'dragstart'); // a browser without dataTransfer
    drag(item(root, 'plex'), 'drop');
    drag(item(root, 'b'), 'dragstart');
    drag(root, 'drop');
    drag(item(root, 'b'), 'dragstart');
    drag(item(root, 'b'), 'dragend');
    expect(root.querySelector('.is-dragging')).toBeNull();
    drag(item(root, 'arr'), 'drop'); // the drag ended before
    drag(root, 'dragstart'); // not on an item
    expect(moved).not.toHaveBeenCalled();
  });

  it('does nothing while reordering is off', () => {
    const { root, moved } = list(false);
    drag(item(root, 'c'), 'dragstart', { setData: vi.fn() });
    drag(item(root, 'b'), 'drop');
    item(root, 'c').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
    expect(moved).not.toHaveBeenCalled();
    bindReorder(null, /** @type {any} */ ({})); // no list: nothing
  });

  it('moves the focused app with Alt and the arrow keys', () => {
    const { root, moved } = list();
    const key = (k, opts) => {
      const e = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...opts });
      item(root, k).dispatchEvent(e);
      return e;
    };
    expect(key('c', { key: 'ArrowUp' }).defaultPrevented).toBe(false); // no Alt
    expect(key('c', { key: 'Enter', altKey: true }).defaultPrevented).toBe(false);
    expect(key('c', { key: 'ArrowLeft', altKey: true }).defaultPrevented).toBe(true);
    expect(moved).toHaveBeenLastCalledWith('c', 3);
    key('b', { key: 'ArrowDown', altKey: true });
    expect(moved).toHaveBeenLastCalledWith('b', 4);
    key('arr', { key: 'ArrowUp', altKey: true }); // not above a pinned app
    key('c', { key: 'ArrowRight', altKey: true }); // already last of the shown order
    expect(moved).toHaveBeenCalledTimes(2);
    root.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
    expect(moved).toHaveBeenCalledTimes(2);
  });
});
