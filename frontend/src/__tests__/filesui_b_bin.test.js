// Files (filesui-b): the Recycle Bin is a place in Files (not an app in Start), emptying it says
// which bins on sleeping drives were left, every kind of file has its icon, dates read as people
// say them, and the icon view has a size slider.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn((title, msg, ok) => ok()),
  showDangerConfirm: vi.fn(),
  showActionToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showPromptToast: vi.fn(),
}));
vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn(), put: vi.fn().mockResolvedValue({}), delete: vi.fn() },
  ApiError: class ApiError extends Error {},
}));

const { showToast } = await import('../toast.js');
const { api } = await import('../api.js');
const { APPS, APP_VIEWS, appById } = await import('../app-registry.js');
const { emptyAll } = await import('../components/fm-bin-view.js');
const { kindOf, kindIcon, relativeDate, absoluteDate, daysLeft } = await import('../components/fm-kinds.js');
const { applyIconSize, installSizeSlider } = await import('../components/fm-statusbar.js');

const NOW = Date.UTC(2026, 11, 9, 15, 0, 0) / 1000; // 9 Dec 2026, 15:00 (the tests run in UTC)

beforeEach(() => vi.clearAllMocks());
afterEach(() => {
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
});

describe('the Recycle Bin is a place in Files', () => {
  it('Start does not list it as an app; search finds it as a view that opens Files at the bin', () => {
    expect(appById('recycle')?.listed).toBe(false); // its desktop icon, links and pins still open it
    const view = APP_VIEWS.find((v) => v.id === 'bin');
    expect(view).toMatchObject({ app: 'fm', view: 'bin', route: 'bin' });
    expect(view?.title()).toBe('Recycle Bin');
    expect(APPS.filter((a) => a.listed !== false).map((a) => a.id)).not.toContain('recycle');
  });

  it('the view opens Files at the bin', async () => {
    const { APP_VIEW_OPENERS } = await import('../components/dock/apps.js');
    const w = /** @type {any} */ (window);
    w.openRecycleBin = vi.fn();
    APP_VIEW_OPENERS.fm.bin();
    expect(w.openRecycleBin).toHaveBeenCalled();
    delete w.openRecycleBin;
  });

  it('Empty all says how many bins on sleeping drives were left as they are', async () => {
    api.delete.mockResolvedValueOnce({ status: 'ok', purged_count: 3, skipped_asleep: 2 });
    const done = vi.fn();
    emptyAll(done);
    await vi.waitFor(() => expect(done).toHaveBeenCalled());
    expect(showToast).toHaveBeenCalledWith(
      'Emptied. 2 bins are on sleeping drives and were left as they are; they are emptied once the drives are up.',
      'info'
    );
    api.delete.mockResolvedValueOnce({ status: 'ok', purged_count: 3, skipped_asleep: 0 });
    emptyAll(done);
    await vi.waitFor(() => expect(done).toHaveBeenCalledTimes(2));
    expect(showToast).toHaveBeenLastCalledWith('Recycle Bin emptied. The space is free again.', 'success');
  });

  it('each item says how many days it has left', () => {
    expect(daysLeft({ leaves_at: NOW + 27 * 86400 + 5 }, NOW)).toBe('27 days left');
    expect(daysLeft({ leaves_at: NOW + 600 }, NOW)).toBe('Goes within a day');
    expect(daysLeft({ leaves_at: 0 }, NOW)).toBe('');
  });
});

describe('icons and dates', () => {
  it('knows the kind of each file and draws its icon', () => {
    const kinds = ['a.JPG', 'b.mkv', 'c.flac', 'd.pdf', 'e.xlsx', 'f.zip', 'g.py', 'h', 'i.weird'].map((name) =>
      kindOf({ name })
    );
    expect(kinds).toEqual(['picture', 'video', 'audio', 'document', 'sheet', 'archive', 'code', 'file', 'file']);
    expect(kindOf({ name: 'Photos', is_dir: true })).toBe('folder');
    expect(kindIcon('picture')).toContain('class="fm-ico fm-ico-picture"');
    expect(kindIcon('picture', 40)).toContain('width="40"');
    expect(kindIcon('nonsense')).toContain('fm-ico-file');
  });

  it('says dates the way people do, with the full date for the hover', () => {
    expect(relativeDate(NOW - 20, NOW)).toBe('Just now');
    expect(relativeDate(NOW - 5 * 60, NOW)).toBe('5 minutes ago');
    expect(relativeDate(NOW - 3 * 3600, NOW)).toMatch(/^Today, 12:00( PM)?$/);
    expect(relativeDate(NOW - 20 * 3600, NOW)).toMatch(/^Yesterday, (19:00|07:00 PM)$/);
    expect(relativeDate(NOW - 5 * 86400, NOW)).toBe('Dec 4');
    expect(relativeDate(NOW - 400 * 86400, NOW)).toBe('Nov 4, 2025');
    expect(relativeDate(NOW + 86400, NOW)).toBe(absoluteDate(NOW + 86400)); // a clock out of step
    expect(relativeDate(0, NOW)).toBe('');
    expect(absoluteDate(NOW)).toMatch(/^Dec 9, 2026.*(15:00|03:00 PM)$/);
  });
});

describe('the size slider', () => {
  /** A window with the status bar, as the template draws it. */
  function windowWith() {
    document.body.innerHTML =
      '<div class="file-manager-window"><div class="fm-statusbar"><input type="range" class="fm-size-slider" min="72" max="200" step="2" value="110"></div></div>';
    const fm = {
      windowEl: document.querySelector('.file-manager-window'),
      statusBar: document.querySelector('.fm-statusbar'),
      iconSize: 140,
      filesView: () => ({ view: 'icon', sort: 'name', sort_dir: 'asc', hidden: false }),
    };
    return fm;
  }

  it('sizes the tiles from the person’s saved size, and keeps a new size when let go', async () => {
    const fm = windowWith();
    /** @type {any} */ (globalThis).kibotoUser = { preferences: { files: {} } };
    installSizeSlider(fm);
    const slider = /** @type {HTMLInputElement} */ (document.querySelector('.fm-size-slider'));
    expect(slider.value).toBe('140');
    expect(fm.windowEl.style.getPropertyValue('--fm-icon-size')).toBe('140px');
    slider.value = '180';
    slider.dispatchEvent(new Event('input'));
    expect(fm.windowEl.style.getPropertyValue('--fm-icon-size')).toBe('180px');
    slider.dispatchEvent(new Event('change'));
    expect(/** @type {any} */ (globalThis).kibotoUser.preferences.files.icon_size).toBe(180);
    expect(applyIconSize(fm, 9999)).toBe(110); // out of range: the starting size
  });
});
