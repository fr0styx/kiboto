/**
 * appupd: App Center → Updates after an update. The copy an update keeps as the way back
 * ("dozzle.backup.<seconds>", under the app's old id) is never listed with an Update button, and
 * the list follows the server while and after an update runs, without Check now.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

vi.mock('../toast.js', async (orig) => ({
  ...(await orig()),
  showToast: vi.fn(),
  showBottomSheet: vi.fn(),
  // Update all's question is answered yes at once; its last word is only looked at
  showConfirmToast: vi.fn((title, msg, ok) => (typeof ok === 'function' ? ok() : undefined)),
}));

const { api } = await import('../api.js');
const { DockManager } = await import('../components/dock.js');
const cm = await import('../components/containers-manager.js');
const store = await import('../components/apps-store.js');
const { isKeptCopy, appUpdateInfo } = await import('../components/app-rows.js');

const KEPT = 'dozzle.backup.1797276840';
const DOZZLE = { name: 'dozzle', has_update: true, status: 'update_available' };
let containers = [];
let updates = {};
const job = [];
const $ = (sel) => /** @type {HTMLElement} */ (document.querySelector(sel));
const listed = () => [...document.querySelectorAll('#aps-upd-list .aps-upd-name')].map((e) => e.textContent);

beforeEach(() => {
  document.body.innerHTML = '<div id="os-dock-container"><div id="os-dock"></div></div>';
  window._containersManagerInitialized = false;
  window.DockManager = DockManager;
  DockManager.windows = {};
  window.location.hash = '';
  // after an update: the new dozzle (new id) and the kept copy (the old id, stopped)
  containers = [
    { id: 'bbbbbbbbbbbb', name: 'dozzle', image: 'amir20/dozzle', state: 'running', kiboto_app: true },
    { id: 'aaaaaaaaaaaa', name: KEPT, image: 'amir20/dozzle', state: 'exited', kiboto_app: true },
  ];
  updates = {
    checked_at: 1765000000,
    updates_available_count: 1,
    containers: { dozzle: DOZZLE, aaaaaaaaaaaa: DOZZLE },
  };
  job.length = 0;
  cm._resetCwAutoRefreshForTesting();
  store._resetStoreForTesting();
  vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const u = String(url);
    if (u === '/api/docker/catalog') return { templates: [] };
    if (u.startsWith('/api/docker/containers')) return containers;
    if (u.startsWith('/api/docker/updates/status')) return updates;
    if (u.startsWith('/api/docker/updates/jobs/')) return job.length > 1 ? job.shift() : job[0];
    if (u.startsWith('/api/docker/status')) return { available: true, answering: true };
    if (u === '/api/docker/updates/policies') return { default: 'notify' };
    if (u === '/api/docker/apps/layout') throw new Error('no layout');
    return [];
  });
});

afterEach(() => {
  cm.stopCwAutoRefresh();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

async function openUpdates() {
  cm.initContainersManager();
  cm.openContainersManager({ view: 'updates' });
  await vi.waitFor(() => expect(listed().length).toBeGreaterThan(0));
}

describe('the kept copy', () => {
  it('is never listed, even when its old id still has the app’s entry', async () => {
    await openUpdates();
    expect(listed()).toEqual(['dozzle']);
    expect($('[data-upd-all]').textContent).toBe('Update all 1');
    expect($('#aps-upd-said').textContent).toMatch(/^1 app has a new version\./);
  });

  it('is known by its name, and has no update as a part of an app', () => {
    expect(isKeptCopy(KEPT)).toBe(true);
    expect(isKeptCopy(`/${KEPT}`)).toBe(true);
    expect(isKeptCopy('dozzle')).toBe(false);
    expect(isKeptCopy('photos.backup.daily')).toBe(false);
    expect(isKeptCopy(null)).toBe(false);
    const app = { parts: [{ id: 'aaaaaaaaaaaa', name: KEPT }] };
    expect(appUpdateInfo(app, updates)).toEqual({ has_update: false });
  });
});

describe('Updates follows the server', () => {
  it('when the check’s answer is read again: an updated app leaves the list without Check now', async () => {
    await openUpdates();
    updates = { checked_at: 1765000100, updates_available_count: 0, containers: { dozzle: { name: 'dozzle' } } };
    await cm.refreshCwUpdatesStatus();
    expect(listed()).toEqual([]);
    expect($('.aps-upd-empty')).not.toBeNull();
  });

  it('while Update all runs, each app that ends leaves the list, and the rest at its end', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    containers.push({ id: 'cccccccccccc', name: 'kuma', image: 'louislam/uptime-kuma', state: 'running' });
    const kuma = { name: 'kuma', has_update: true };
    updates = { checked_at: 1765000000, updates_available_count: 2, containers: { dozzle: DOZZLE, kuma } };
    await openUpdates();
    expect(listed()).toEqual(['dozzle', 'kuma']);
    const waiting = (app) => ({ app, status: 'waiting' });
    const done = (app) => ({ app, status: 'updated', text_key: 'apc.upd.updated', params: { app } });
    job.push(
      { job_id: 'job:1', finished: false, apps: [waiting('dozzle'), waiting('kuma')] },
      { job_id: 'job:1', finished: false, apps: [done('dozzle'), waiting('kuma')] },
      { job_id: 'job:1', finished: true, apps: [done('dozzle'), done('kuma')] }
    );
    const post = vi
      .spyOn(api, 'post')
      .mockResolvedValue({ status: 'started', job_id: 'job:1', apps: ['dozzle', 'kuma'] });
    $('[data-upd-all]').click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledWith('/api/docker/updates/apply-all'));
    // dozzle is done: the server's answer has it up to date, and the list follows at once
    updates = { checked_at: 1765000000, updates_available_count: 1, containers: { dozzle: { name: 'dozzle' }, kuma } };
    await vi.advanceTimersByTimeAsync(2100);
    await vi.waitFor(() => expect(listed()).toEqual(['kuma']));
    expect($('[data-upd-all]').textContent).toBe('Update all 1');
    updates = { checked_at: 1765000000, updates_available_count: 0, containers: {} };
    await vi.advanceTimersByTimeAsync(2100);
    await vi.waitFor(() => expect(listed()).toEqual([]));
  });

  it('after a failed Update all as well', async () => {
    await openUpdates();
    vi.spyOn(api, 'post').mockRejectedValue(new Error('The server did not answer within 300 s.'));
    updates = { checked_at: 1765000100, updates_available_count: 0, containers: {} };
    $('[data-upd-all]').click();
    await vi.waitFor(() => expect(listed()).toEqual([]));
  });
});
