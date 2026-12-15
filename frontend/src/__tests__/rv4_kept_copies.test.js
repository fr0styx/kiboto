// Storage re-audit 4 Dec: the kept copies in Storage (ST-11), the folders an app restore refused
// (ST-1) and the shared folders an app backup leaves to the share backups (ST-6).
import { describe, it, expect, vi, afterEach } from 'vitest';
import { api } from '../api.js';
import * as toast from '../toast.js';
import { keptHtml, originSaid, renderKeptCopies, sizeSaid } from '../components/kept-copies.js';
import { restoredSaid } from '../components/management/app-restore-said.js';
import { skippedSaid } from '../components/app-backup-said.js';

const ROW = {
  id: 'a1b2c3d4e5f6',
  path: '/mnt/pool/Photos.before-rollback-20261204-101500',
  origin: 'rollback',
  label: 'Photos',
  made_at: 1764843300,
  size: 2_000_000_000,
  files: 12,
  age_days: 9,
};

describe('kept copies (ST-11)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
    document.body.innerHTML = '';
  });

  it('says where each copy came from and how big it is', () => {
    expect(originSaid(ROW)).toBe('Before rolling back Photos');
    expect(originSaid({ origin: 'app_restore', label: 'kuma' })).toBe('Before restoring the app kuma');
    expect(originSaid({ origin: 'subvolume', label: 'Docs' })).toBe('Before making Docs snapshot-ready');
    expect(originSaid({ origin: 'box_restore', label: 'appdata' })).toBe('Before the whole-box restore of appdata');
    expect(originSaid({ origin: 'vm_disks', label: 'Office PC' })).toBe(
      'Disk files the machine Office PC no longer uses'
    );
    expect(originSaid({ origin: 'odd', label: 'x' })).toBe('x');
    expect(sizeSaid({ size: null })).toBe('Counting…');
    expect(sizeSaid({ size: 5, deleting: true })).toBe('Deleting…');
    expect(sizeSaid(ROW)).toMatch(/GB/);
  });

  it('lists the copies with their age, what was left and the total', () => {
    const out = String(keptHtml({ copies: [ROW, { ...ROW, id: 'ffffffffffff', age_days: 1, left: 3 }], total: 4e9 }));
    expect(out).toContain('Kept copies');
    expect(out).toContain(ROW.path);
    expect(out).toContain('9 days old');
    expect(out).toContain('3 items could not be deleted');
    expect(out).toContain('Kiboto never deletes them by itself');
    expect(out.match(/data-kept-delete=/g)).toHaveLength(2);
  });

  it('stays hidden with nothing kept, or when the list cannot be read', async () => {
    document.body.innerHTML = '<section id="kept-copies-mount" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('kept-copies-mount'));
    vi.spyOn(api, 'get').mockResolvedValueOnce({ copies: [], total: 0 }).mockRejectedValueOnce(new Error('403'));
    await renderKeptCopies();
    expect(mount.hidden).toBe(true);
    expect(await renderKeptCopies(mount)).toBeNull();
    expect(mount.hidden).toBe(true);
    expect(await renderKeptCopies(null)).toBeNull();
  });

  it('deletes a copy after the confirmation and draws the list again', async () => {
    document.body.innerHTML = '<section id="kept-copies-mount" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('kept-copies-mount'));
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ copies: [ROW], total: ROW.size })
      .mockResolvedValue({ copies: [], total: 0 });
    const del = vi.spyOn(api, 'delete').mockResolvedValue({ status: 'started', job: 'j1' });
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await renderKeptCopies(mount);
    expect(mount.hidden).toBe(false);
    /** @type {HTMLButtonElement} */ (mount.querySelector('[data-kept-delete]')).click();
    await vi.waitFor(() => expect(get).toHaveBeenCalledTimes(2));
    expect(del).toHaveBeenCalledWith(`/api/kept-copies/${ROW.id}`);
    expect(said).toHaveBeenCalledWith('Deleting the copy. Jobs shows how far it is.', 'info');
    await vi.waitFor(() => expect(mount.hidden).toBe(true));
  });

  it('says why a delete failed, and nothing when the person said no', async () => {
    document.body.innerHTML = '<section id="kept-copies-mount" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('kept-copies-mount'));
    vi.spyOn(api, 'get').mockResolvedValue({ copies: [ROW], total: ROW.size });
    const del = vi
      .spyOn(api, 'delete')
      .mockRejectedValueOnce(Object.assign(new Error('Cancelled'), { error: 'cancelled' }))
      .mockRejectedValueOnce(new Error('Kiboto does not delete this folder'));
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => {});
    await renderKeptCopies(mount);
    /** @type {HTMLButtonElement} */ (mount.querySelector('[data-kept-delete]')).click();
    await vi.waitFor(() => expect(del).toHaveBeenCalledTimes(1));
    expect(said).not.toHaveBeenCalled();
    await renderKeptCopies(mount);
    /** @type {HTMLButtonElement} */ (mount.querySelector('[data-kept-delete]')).click();
    await vi.waitFor(() => expect(said).toHaveBeenCalledTimes(1));
    expect(said.mock.calls[0][0]).toBe('The copy was not deleted: Kiboto does not delete this folder');
    expect(said.mock.calls[0][1]).toBe('error');
  });

  it('looks again while a copy is counted or deleted', async () => {
    vi.useFakeTimers();
    document.body.innerHTML = '<section id="kept-copies-mount" hidden></section>';
    const mount = /** @type {HTMLElement} */ (document.getElementById('kept-copies-mount'));
    Object.defineProperty(mount, 'offsetParent', { get: () => document.body });
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce({ copies: [{ ...ROW, size: null }], total: 0 })
      .mockResolvedValue({ copies: [{ ...ROW, deleting: true }], total: ROW.size });
    await renderKeptCopies(mount);
    expect(mount.textContent).toContain('Counting…');
    await vi.advanceTimersByTimeAsync(4000);
    expect(get).toHaveBeenCalledTimes(2);
    expect(mount.textContent).toContain('Deleting…');
    expect(/** @type {HTMLButtonElement} */ (mount.querySelector('[data-kept-delete]')).disabled).toBe(true);
  });
});

describe('app restores and backups name what they left alone (ST-1, ST-6)', () => {
  it('names the folders a restore did not put back', () => {
    const [text, kind] = restoredSaid(
      {
        restored_mounts: ['/mnt/pool/appdata/kuma'],
        outcome: 'running_again',
        refused_mounts: [{ source: '/mnt/pool/Media', reason: 'shared_folder' }, {}],
      },
      'kuma'
    );
    expect(text).toBe(
      '"kuma" was restored (1 folder) and runs again. Not put back, because they are outside the apps\' folders: /mnt/pool/Media, ?.'
    );
    expect(kind).toBe('warn');
    expect(restoredSaid({ restored_mounts: ['/a'], outcome: 'running_again', refused_mounts: [] }, 'kuma')[1]).toBe(
      'success'
    );
  });

  it('says a shared folder is backed up with the shares', () => {
    expect(skippedSaid({ skipped: [{ source: '/mnt/pool/Photos', reason: 'shared_folder' }] })).toBe(
      'Not in this backup: /mnt/pool/Photos (a shared folder; it is backed up with the shares).'
    );
  });
});
