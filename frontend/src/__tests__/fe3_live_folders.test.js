/** Live folders (ADR 0019): a window follows its folder, renews, gives it back; changes reload or offer Refresh. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../api.js', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
vi.mock('../components/transfer-center.js', () => ({ transferCenter: { connect: vi.fn() } }));

import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { transferCenter } from '../components/transfer-center.js';
import { menuItems, installToolbarMenus } from '../components/fm-toolbar-menus.js';
import {
  RENEW_MS,
  _resetLive,
  followFolder,
  installLiveToggle,
  liveBar,
  liveEnabled,
  onDirChanged,
  renewAll,
  saveLiveEnabled,
  stopFollowing,
  toggleLive,
  trackWindow,
  untrackWindow,
  windowKey,
} from '../components/fm-live.js';

const post = /** @type {any} */ (api.post);
const put = /** @type {any} */ (api.put);

function explorer(path = '/mnt/user/family', id = 'file-manager-window-2') {
  const windowEl = document.createElement('div');
  windowEl.id = id;
  windowEl.innerHTML =
    '<div class="fm-toolbar"><div class="fm-path-container"></div><button class="fm-new-folder-btn"></button><button class="fm-upload-btn"></button></div><div class="fm-header-row"><span class="col-mtime"></span></div>';
  document.body.append(windowEl);
  return {
    windowEl,
    colMtime: windowEl.querySelector('.col-mtime'),
    currentPath: path,
    _inBin: false,
    refresh: vi.fn(),
  };
}

describe('live folders', () => {
  beforeEach(() => {
    _resetLive();
    document.body.innerHTML = '';
    localStorage.clear();
    /** @type {any} */ (globalThis).kibotoUser = { username: 'ann', scopes: ['shares:read'], preferences: {} };
    post.mockReset();
    put.mockReset();
    put.mockResolvedValue({});
    post.mockResolvedValue({ live: true, reason: null, note: null, lease: 90 });
  });
  afterEach(() => {
    vi.useRealTimers();
    /** @type {any} */ (globalThis).kibotoUser = null;
  });

  it('is on unless the person turned it off, in their account or this browser', () => {
    expect(liveEnabled()).toBe(true);
    expect(liveEnabled({ preferences: { files_live: false } })).toBe(false);
    expect(liveEnabled({ user: { preferences: { files_live: false } } })).toBe(false);
    localStorage.setItem('kiboto_fm_live', '0');
    expect(liveEnabled(null)).toBe(false);
  });

  it('saves the switch in the account', async () => {
    await saveLiveEnabled(false);
    expect(put).toHaveBeenCalledWith('/api/auth/me/preferences', { files_live: false });
    expect(/** @type {any} */ (globalThis).kibotoUser.preferences.files_live).toBe(false);
    expect(localStorage.getItem('kiboto_fm_live')).toBe('0');
    /** @type {any} */ (globalThis).kibotoUser = null;
    expect(await saveLiveEnabled(true)).toBeNull();
  });

  it('follows the folder after a listing, on the stream the changes come by', async () => {
    const fm = explorer();
    const res = await followFolder(fm);
    expect(post).toHaveBeenCalledWith('/api/fs/live/watch', { path: '/mnt/user/family', window: windowKey(fm) });
    expect(transferCenter.connect).toHaveBeenCalled();
    expect(res.live).toBe(true);
    expect(windowKey(fm)).toMatch(/^[A-Za-z0-9_.:-]{8,80}$/);
  });

  it('does not follow the Recycle Bin, or anything with the switch off', async () => {
    const fm = explorer();
    fm._inBin = true;
    expect(await followFolder(fm)).toBeNull();
    fm._inBin = false;
    /** @type {any} */ (globalThis).kibotoUser.preferences.files_live = false;
    expect(await followFolder(fm)).toBeNull();
    expect(post).not.toHaveBeenCalled();
  });

  it('gives the watch back when the window closes', async () => {
    const fm = explorer();
    await followFolder(fm);
    stopFollowing(fm);
    expect(post).toHaveBeenLastCalledWith('/api/fs/live/unwatch', { window: windowKey(fm) });
    post.mockClear();
    expect(stopFollowing(fm)).toBeNull(); // nothing followed any more
    expect(post).not.toHaveBeenCalled();
  });

  it('renews every 30 seconds while the window is open, and forgets closed windows', async () => {
    vi.useFakeTimers();
    const fm = explorer();
    await followFolder(fm);
    post.mockClear();
    vi.advanceTimersByTime(RENEW_MS);
    expect(post).toHaveBeenCalledWith('/api/fs/live/watch', expect.objectContaining({ path: '/mnt/user/family' }));
    fm.windowEl.remove();
    post.mockClear();
    renewAll();
    expect(post).not.toHaveBeenCalledWith('/api/fs/live/watch', expect.anything());
  });

  it('stops asking once the server cannot follow folders', async () => {
    post.mockResolvedValue({ live: false, reason: 'unsupported' });
    const fm = explorer();
    installLiveToggle(fm);
    await followFolder(fm);
    post.mockClear();
    expect(await followFolder(fm)).toBeNull();
    expect(post).not.toHaveBeenCalled();
    expect(/** @type {any} */ (fm).btnLive.dataset.note).toContain("can't follow");
  });

  it('a failed request leaves the window as it was', async () => {
    post.mockRejectedValue(new Error('offline'));
    const fm = explorer();
    expect(await followFolder(fm)).toEqual({ path: '/mnt/user/family', live: false, reason: 'failed' });
  });

  it('a window that moved on while it asked keeps its new folder', async () => {
    const fm = explorer();
    const pending = followFolder(fm);
    fm.currentPath = '/mnt/user/other';
    await pending;
    expect(/** @type {any} */ (fm)._live).toBeUndefined();
  });

  it('the folder menu has the switch, with the Unraid note and the reason it is not followed', async () => {
    post.mockResolvedValue({ live: true, note: 'unraid_mover' });
    const fm = explorer();
    const btn = /** @type {HTMLElement} */ (installLiveToggle(fm));
    expect(installLiveToggle(fm)).toBeNull(); // once
    expect(btn.classList.contains('active')).toBe(true);
    expect(menuItems('view').map((i) => i.sel)).toContain('.fm-btn-live');
    await followFolder(fm);
    expect(btn.dataset.note).toContain('mover');
    const menus = /** @type {any} */ (installToolbarMenus(fm.windowEl));
    menus.folder.click();
    const item = [...fm.windowEl.querySelectorAll('.fm-menu-item')].find((i) => i.textContent?.includes('Live'));
    expect(item?.getAttribute('aria-checked')).toBe('true');
    expect(item?.querySelector('.fm-menu-note')?.textContent).toContain('mover');
    post.mockResolvedValue({ live: false, reason: 'asleep' });
    await followFolder(fm);
    expect(btn.dataset.note).toContain('asleep');
    post.mockResolvedValue({ live: false, reason: 'person_cap' });
    await followFolder(fm);
    expect(btn.dataset.note).toContain('Too many');
    post.mockResolvedValue({ live: false, reason: 'remote', note: null });
    await followFolder(fm);
    expect(btn.dataset.note).toContain('Cloud folders and other servers');
  });

  it('turning it off stops every window; on starts them again', async () => {
    const a = explorer('/a', 'w-a');
    const b = explorer('/b', 'w-b');
    installLiveToggle(a);
    trackWindow(a);
    trackWindow(b);
    await followFolder(a);
    await followFolder(b);
    post.mockClear();
    expect(toggleLive()).toBe(false);
    expect(post.mock.calls.filter((c) => c[0] === '/api/fs/live/unwatch').length).toBe(2);
    expect(/** @type {any} */ (a).btnLive.classList.contains('active')).toBe(false);
    post.mockClear();
    expect(toggleLive()).toBe(true);
    expect(post.mock.calls.filter((c) => c[0] === '/api/fs/live/watch').length).toBe(2);
    untrackWindow(b);
  });

  it('a change on an awake disk reloads the windows showing it, every time', async () => {
    const here = explorer('/mnt/user/family', 'w-here');
    const other = explorer('/mnt/user/other', 'w-other');
    await followFolder(here);
    await followFolder(other);
    onDirChanged({ dirs: ['/mnt/user/family/'], asleep: false });
    onDirChanged({ dirs: ['/mnt/user/family'], asleep: false }); // a second change soon after
    expect(here.refresh).toHaveBeenCalledTimes(2);
    expect(here.refresh).toHaveBeenCalledWith({ background: true });
    expect(other.refresh).not.toHaveBeenCalled();
    onDirChanged({ dirs: [] });
    onDirChanged(null);
    expect(here.refresh).toHaveBeenCalledTimes(2);
  });

  it('a change while the disk sleeps offers Refresh, which the person presses', async () => {
    const fm = explorer();
    await followFolder(fm);
    KibotoEventBus.emit('fm:live', { dirs: ['/mnt/user/family'], asleep: true });
    const bar = /** @type {HTMLElement} */ (fm.windowEl.querySelector('.fm-live-bar'));
    expect(bar.hidden).toBe(false);
    expect(bar.textContent).toContain('This folder changed.');
    expect(bar.nextElementSibling?.classList.contains('fm-header-row')).toBe(true);
    /** @type {HTMLElement} */ (bar.querySelector('.fm-live-refresh')).click();
    expect(fm.refresh).toHaveBeenCalled();
    expect(bar.hidden).toBe(true);
    liveBar(fm, true);
    renewAll(); // a renewal leaves the bar
    expect(bar.hidden).toBe(false);
    await followFolder(fm); // the next listing hides it
    expect(bar.hidden).toBe(true);
    expect(liveBar({ windowEl: document.createElement('div') }, true)).toBeNull();
  });
});
