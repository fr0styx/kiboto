/**
 * Activity leftovers (actcv-c): many files deleted at once (the This week tile, the row's "Many at
 * once" tag and its actions: a copy, the folder, the alert, the file names), Ask for my password
 * first (the switch, and the household list asking the reader's own password), and the two new
 * alerts' words.
 */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api, ApiError } from '../api.js';
import * as toast from '../toast.js';
import { entryRow, folderPath, manyAtOnce, mergeRepeats, MANY_AT_ONCE } from '../components/activity-rows.js';
import { renderActivityLog, weekCardHtml, weekFigures } from '../components/activity-log.js';
import { alertLabel, renderActivitySettingsPage, whoSeesHtml } from '../components/activity-settings.js';
import { signinSentence } from '../components/history-signins.js';

const versions = vi.hoisted(() => ({ open: vi.fn() }));
vi.mock('../components/file-versions.js', () => ({ openPreviousVersions: versions.open }));

const NOW = 1_765_000_000;
const del = (i, extra = {}) => ({
  key: `f:${i}`,
  source: 'file',
  kind: 'delete_permanent',
  person: 'alex',
  device: 'Windows',
  address: '192.0.2.23',
  category: 'files',
  trigger: 'person',
  result: 'ok',
  ts: NOW - i,
  fields: { path: `/mnt/user/Shared/School/2025/f${i}.pdf`, target: '', items: null },
  ...extra,
});
const deletes = (n, extra = {}) => Array.from({ length: n }, (_, i) => del(i, extra));

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = { scopes: ['*'] };
});
afterEach(() => {
  vi.restoreAllMocks();
  versions.open.mockReset();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
  delete (/** @type {any} */ (window).openFileManager);
});

describe('many files at once', () => {
  it('is a tile of the week, amber when it happened; app changes made room for it', () => {
    const words = weekFigures({ signins: 46, many_at_once: 1, files: 312 }).map(([n, w, look]) => [n, w, look]);
    expect(words[3]).toEqual([1, 'many files at once', 'warn']);
    expect(words.map((w) => w[1])).not.toContain('app changes');
    const box = document.createElement('div');
    box.innerHTML = weekCardHtml({ files: 5 }, 'This week', true);
    expect([...box.querySelectorAll('li')].map((li) => li.textContent)).toEqual([
      '0 many files at once',
      '5 files changed',
    ]);
  });

  it('marks a merged delete of MANY_AT_ONCE files and counts what a folder held', () => {
    const [many] = mergeRepeats(deletes(MANY_AT_ONCE));
    expect(many.count).toBe(MANY_AT_ONCE);
    expect(manyAtOnce(many)).toBe(true);
    expect(manyAtOnce(mergeRepeats(deletes(MANY_AT_ONCE - 1))[0])).toBe(false);
    const folder = del(1, { fields: { path: '/mnt/user/Shared/Old', items: 40 } });
    expect(manyAtOnce(mergeRepeats([folder])[0])).toBe(true);
    expect(manyAtOnce(mergeRepeats(deletes(MANY_AT_ONCE, { kind: 'rename' }))[0])).toBe(false);
  });

  it('opens with a copy to restore from, the folder, the alert and the file names', () => {
    const [many] = mergeRepeats(deletes(25));
    const li = entryRow(many, { admin: true, faces: true });
    expect(li.querySelector('.kb-tag--warn')?.textContent).toBe('Many at once');
    const acts = [...li.querySelectorAll('[data-act]')].map((b) => /** @type {HTMLElement} */ (b).dataset.act);
    expect(acts).toEqual(['restore', 'person', 'folder', 'tell', 'address', 'block']);
    expect(li.querySelector('.actlog-names summary')?.textContent).toBe('25 file names');
    expect(li.querySelectorAll('.actlog-names li')).toHaveLength(25);
    // a Viewer: no alert to turn on
    const viewer = entryRow(many, { admin: false, faces: true });
    expect(viewer.querySelector('[data-act="tell"]')).toBeNull();
    expect(viewer.querySelector('[data-act="restore"]')).not.toBeNull();
  });

  it('offers the folder only for a real one, never inside a private home', () => {
    expect(folderPath(del(1))).toBe('/mnt/user/Shared/School/2025');
    expect(folderPath(del(1, { fields: { path: '/mnt/user/homes/sam/…' } }))).toBe('');
    expect(folderPath({ source: 'change', fields: { path: '/x/y' } })).toBe('');
    const one = entryRow(mergeRepeats([del(1)])[0], { admin: true });
    expect(one.querySelector('[data-act="folder"]')).not.toBeNull();
    expect(one.querySelector('[data-act="restore"], .kb-tag--warn, .actlog-names')).toBeNull();
  });

  it('acts from the household list: Files, earlier versions, the alert', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/activity/groups')) return { groups: [] };
      if (u.startsWith('/api/activity/summary')) return { counts: { many_at_once: 1 } };
      if (u.startsWith('/api/activity/options')) return { readers: [] };
      if (u.startsWith('/api/storage/shares')) return { shares: [] };
      return { items: deletes(22), next: null };
    });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    const said = vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const files = vi.fn();
    /** @type {any} */ (window).openFileManager = files;
    await renderActivityLog(host, { now: () => NOW });
    const press = (act) => /** @type {HTMLElement} */ (host.querySelector(`[data-act="${act}"]`)).click();
    press('folder');
    expect(files).toHaveBeenCalledWith('/mnt/user/Shared/School/2025');
    press('restore');
    await vi.waitFor(() => expect(versions.open).toHaveBeenCalledWith('/mnt/user/Shared/School/2025', '2025'));
    press('tell');
    await vi.waitFor(() => expect(said).toHaveBeenCalledWith('Activity alerts saved', 'success'));
    expect(put).toHaveBeenCalledWith('/api/activity/alerts', { alerts: { many_deletes: true } });
    put.mockRejectedValueOnce(new Error('no'));
    press('tell');
    await vi.waitFor(() => expect(said).toHaveBeenLastCalledWith("Couldn't save: no", 'error'));
  });
});

describe('Ask for my password first', () => {
  it('is a switch under who sees it, off by default, for administrators to change', () => {
    const box = document.createElement('div');
    box.innerHTML = whoSeesHtml([], {}, true);
    const sw = /** @type {HTMLInputElement} */ (box.querySelector('[name="ask_password"]'));
    expect(sw.checked).toBe(false);
    expect(sw.disabled).toBe(false);
    expect(box.textContent).toContain('Before showing everyone');
    box.innerHTML = whoSeesHtml([], { ask_password: true }, false);
    const off = /** @type {HTMLInputElement} */ (box.querySelector('[name="ask_password"]'));
    expect(off.checked).toBe(true);
    expect(off.disabled).toBe(true);
  });

  it('saves itself from Activity → Settings', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u === '/api/activity/options')
        return { retention: {}, choices: { signins: [], files: [] }, readers: [], ask_password: false };
      if (u === '/api/activity/settings') return Promise.reject(new Error('later'));
      return { shares: [] };
    });
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    vi.spyOn(toast, 'showToast').mockImplementation(() => /** @type {any} */ (undefined));
    const host = document.createElement('div');
    document.body.append(host);
    await renderActivitySettingsPage(host);
    const sw = /** @type {HTMLInputElement} */ (host.querySelector('[name="ask_password"]'));
    sw.checked = true;
    sw.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(put).toHaveBeenCalledWith('/api/activity/options', { ask_password: true }));
  });

  it('asks the reader for their own password before the household list shows', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    let open = false;
    vi.spyOn(api, 'get').mockImplementation(async (url) => {
      const u = String(url);
      if (u.startsWith('/api/activity/options') || u.startsWith('/api/storage/shares')) return { readers: [] };
      if (!open)
        throw new ApiError("Enter your password to see the household's activity.", {
          status: 403,
          error: 'activity_password',
        });
      if (u.startsWith('/api/activity/groups')) return { groups: [] };
      if (u.startsWith('/api/activity/summary')) return { counts: {} };
      return { items: deletes(1), next: null };
    });
    const post = vi.spyOn(api, 'post').mockImplementation(async (_url, body) => {
      if (body.current_password !== 'GoodPass123!') throw new Error("That password isn't right.");
      open = true;
      return { minutes: 15 };
    });
    await renderActivityLog(host, { now: () => NOW });
    const form = /** @type {HTMLFormElement} */ (host.querySelector('form.actlog-locked'));
    expect(form.textContent).toContain("Enter your password to see the household's activity.");
    expect(host.querySelectorAll('.actlog-row')).toHaveLength(0);
    const input = /** @type {HTMLInputElement} */ (form.querySelector('input[type="password"]'));
    input.value = 'nope';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() =>
      expect(form.querySelector('.actlog-locked-why')?.textContent).toBe("That password isn't right.")
    );
    expect(input.value).toBe('');
    input.value = 'GoodPass123!';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(host.querySelectorAll('.actlog-row')).toHaveLength(1));
    expect(post).toHaveBeenLastCalledWith('/api/activity/unlock', { current_password: 'GoodPass123!' });
    expect(host.querySelector('form.actlog-locked')).toBeNull();
  });
});

describe('the words', () => {
  it('names the two new alerts and the password entries in the security log', () => {
    expect(alertLabel('many_deletes')).toBe('Many files were deleted at once');
    expect(alertLabel('weekly_summary')).toBe("The week's activity");
    expect(signinSentence({ event_type: 'activity.unlocked', actor_username: 'vic' })).toBe(
      "vic gave their password to see the household's activity"
    );
    expect(signinSentence({ event_type: 'activity.unlock_refused', actor_username: 'vic' })).toBe(
      "vic gave a wrong password to see the household's activity"
    );
  });
});
