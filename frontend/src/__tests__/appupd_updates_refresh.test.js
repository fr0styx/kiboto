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
    if (u === '/api/docker/catalog' || u === '/api/docker/catalog?view=summary') return { templates: [] };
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
    expect($('[data-upd-all]').hidden).toBe(true);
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

  it('Update all keeps completed rows in place until Check now', async () => {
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
    // The first result remains while the server drops it from the update list.
    updates = { checked_at: 1765000000, updates_available_count: 1, containers: { dozzle: { name: 'dozzle' }, kuma } };
    await vi.advanceTimersByTimeAsync(2100);
    await vi.waitFor(() => expect($('[data-status=updated] .aps-upd-name')?.textContent).toBe('dozzle'));
    expect(listed()).toEqual(['dozzle', 'kuma']);
    expect($('[data-upd-all]').disabled).toBe(true);
    updates = { checked_at: 1765000000, updates_available_count: 0, containers: {} };
    await vi.advanceTimersByTimeAsync(2100);
    await vi.waitFor(() => expect(document.querySelectorAll('[data-status=updated]')).toHaveLength(2));
    expect(listed()).toEqual(['dozzle', 'kuma']);
    expect($('[data-upd-check]').hidden).toBe(false);
  });

  it('shows a rejected batch in the affected rows', async () => {
    containers.push({ id: 'cccccccccccc', name: 'kuma', image: 'louislam/uptime-kuma', state: 'running' });
    updates.containers.kuma = { name: 'kuma', has_update: true };
    await openUpdates();
    vi.spyOn(api, 'post').mockRejectedValue(new Error('No space'));
    $('[data-upd-all]').click();
    await vi.waitFor(() => expect(document.querySelectorAll('[data-status=failed]')).toHaveLength(2));
    expect($('.aps-upd-line').textContent).toContain('No space');
    await vi.waitFor(() => expect($('#aps-upd-said').textContent).toContain('Review the results'));
    expect($('[data-upd-all]').hidden).toBe(true);
    expect($('[data-upd-check]').disabled).toBe(false);
  });
});

describe('inline progress on the pending request', () => {
  it('keeps the same row through refresh, shows real bytes and cannot submit twice', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    await openUpdates();
    const original = $('.aps-upd-row');
    const button = $('[data-upd-one]');
    const active = {
      id: 'job:1',
      title_params: { name: 'dozzle' },
      kind: 'app_update',
      status: 'running',
      detail_id: 'jobs.d.app_copy_of',
      detail_params: { done_bytes: 512, total_bytes: 1024 },
    };
    const read = api.get.getMockImplementation();
    api.get.mockImplementation((url) => (url === '/api/jobs' ? Promise.resolve({ active: [active] }) : read(url)));
    let resolve;
    const post = vi.spyOn(api, 'post').mockImplementation(
      () =>
        new Promise((ok) => {
          resolve = ok;
        })
    );
    button.click();
    await vi.waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(button.hidden).toBe(true);
    expect(button.disabled).toBe(true);
    await cm.refreshCwUpdatesStatus();
    expect($('.aps-upd-row')).toBe(original);
    expect($('[data-upd-one]')).toBe(button);
    button.click();
    expect(post).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(500);
    expect($('.aps-progress-note').textContent).toBe('512 B of 1 KB copied');
    expect($('.aps-stages i').style.getPropertyValue('--copied')).toBe('0.5');
    expect($('.aps-upd-line').getAttribute('role')).toBe('status');
    const progress = $('.aps-stages');
    active.detail_id = 'jobs.d.apply_getting';
    updates = { checked_at: 1765000200, updates_available_count: 0, containers: {} };
    await cm.refreshCwUpdatesStatus();
    await vi.advanceTimersByTimeAsync(1300);
    expect($('.aps-stages')).toBe(progress);
    expect($('.aps-upd-tag').textContent).toBe('Step 2 of 4');
    expect($('.aps-upd-line').textContent).toBe('Downloading the update…');
    expect($('.aps-stages .current').classList.contains('indefinite')).toBe(true);
    resolve({ outcome: 'updated', was_running: true });
    await vi.waitFor(() => expect(original.dataset.status).toBe('updated'));
    expect($('.aps-upd-row')).toBe(original);
    expect($('.aps-upd-tag').textContent).toBe('Updated');
    expect($('[data-upd-check]').hidden).toBe(false);
    post.mockResolvedValue(updates);
    $('[data-upd-check]').click();
    await vi.waitFor(() => expect($('.aps-upd-empty')).not.toBeNull());
  });
  it('can stop at the password prompt without leaving a failed row', async () => {
    await openUpdates();
    vi.spyOn(api, 'post').mockRejectedValue({ error: 'cancelled' });
    $('[data-upd-one]').click();
    await vi.waitFor(() => expect($('[data-upd-one]').disabled).toBe(false));
    expect($('.aps-upd-row').dataset.status).toBe('ready');
  });
  it('follows the returned job for a multi-container app', async () => {
    containers = [
      { id: 'aaaaaaaaaaac', name: 'web', stack: 'shop', state: 'running' },
      { id: 'aaaaaaaaaaad', name: 'db', stack: 'shop', state: 'running' },
    ];
    updates.containers = { web: { name: 'web', has_update: true } };
    await openUpdates();
    expect(listed()).toEqual(['shop']);
    const post = vi.spyOn(api, 'post').mockResolvedValue({ job: 'job:shop' });
    const read = api.get.getMockImplementation();
    api.get.mockImplementation((url) =>
      url === '/api/jobs' ? Promise.resolve({ history: [{ id: 'job:shop', status: 'done' }] }) : read(url)
    );
    $('[data-upd-one]').click();
    await vi.waitFor(() => expect($('.aps-upd-row').dataset.status).toBe('updated'));
    expect(post).toHaveBeenCalledWith('/api/docker/stacks/shop/update');
  });
});
