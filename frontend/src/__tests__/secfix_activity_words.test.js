/** Activity audit: a row's stored fields are for administrators only, under "Technical details";
 *  the intro says how long entries are really kept; My activity names every role that reads it. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { api } from '../api.js';
import { entryRow, isAdmin } from '../components/activity-rows.js';
import { keptText, renderActivityLog } from '../components/activity-log.js';
import { renderMyActivity, readersText } from '../components/my-activity.js';
import { openActivityApp, WIN_ID } from '../components/activity-app.js';

const ADMIN = { scopes: ['*'] };
const KID = { scopes: ['shares:read', 'shares:user_write'] };
const ROW = {
  key: 'c:1',
  source: 'change',
  ts: 1_796_400_000,
  kind: 'change',
  category: 'settings',
  person: 'kai',
  trigger: 'person',
  result: 'ok',
  text: 'Changed the wallpaper',
  fields: { route: '/api/desktop/wallpaper', method: 'PUT', status: 200, correlation_id: 'abc123' },
};
const READERS = [
  { id: 'superadmin', name: 'Administrator' },
  { id: 'storage_admin', name: 'Storage admin' },
  { id: 'auditor', name: 'Auditor' },
  { id: 'night_watch', name: 'Night watch' },
];

beforeEach(() => {
  /** @type {any} */ (globalThis).kibotoUser = null;
});
afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
  /** @type {any} */ (globalThis).kibotoUser = null;
  delete (/** @type {any} */ (window).DockManager);
});

describe('a row’s stored fields', () => {
  it('only an administrator gets them, folded under "Technical details"', () => {
    const admin = entryRow(ROW, { admin: true });
    const fold = /** @type {HTMLDetailsElement} */ (admin.querySelector('details.actlog-tech'));
    expect(fold.open).toBe(false);
    expect(fold.querySelector('summary')?.textContent).toBe('Technical details');
    expect(fold.querySelector('.actlog-json')?.textContent).toContain('"correlation_id": "abc123"');
    const plain = entryRow(ROW, { mine: true, actions: false });
    expect(plain.querySelector('.actlog-json, .actlog-tech')).toBeNull();
    expect(plain.textContent).not.toContain('/api/desktop/wallpaper');
    expect(plain.querySelector('.actlog-facts')).not.toBeNull(); // the facts in words stay
    expect(isAdmin({ user: { scopes: ['system:config'] } })).toBe(true);
    expect(isAdmin(KID)).toBe(false);
  });

  it('a kid’s My activity has none, and it names every role that reads it; an administrator’s keeps them', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    vi.spyOn(api, 'get').mockResolvedValue({ items: [ROW], next: null, readers: READERS });
    /** @type {any} */ (globalThis).kibotoUser = KID;
    await renderMyActivity(host);
    expect(host.querySelector('.actlog-row')).not.toBeNull();
    expect(host.querySelector('.actlog-json')).toBeNull();
    expect(host.querySelector('[data-actlog-readers]')?.textContent).toBe(
      'Besides you, people with these roles see them: Administrator, Storage admin, Viewer, Night watch. Nobody can change or delete it, you included.'
    );
    /** @type {any} */ (globalThis).kibotoUser = ADMIN;
    await renderMyActivity(host);
    expect(host.querySelector('.actlog-tech .actlog-json')).not.toBeNull();
  });

  it('an empty list of readers says nothing rather than something untrue', () => {
    expect(readersText([])).toBe('');
    expect(readersText(undefined)).toBe('');
  });
});

describe('how long entries are kept', () => {
  it('follows the server’s numbers', () => {
    expect(keptText({ signins: 30, files: 90, events: 90 })).toBe(
      'Sign-ins and changes are kept for 30 days, file changes for 90 days and system events for 90 days.'
    );
    expect(keptText({ signins: 0, files: 90, events: 1 })).toBe(
      'Sign-ins and changes are kept until they are deleted, file changes for 90 days and system events for 1 day.'
    );
    expect(keptText(undefined)).toBe('');
  });

  it('the Activity window’s intro shows them once the timeline has loaded', async () => {
    /** @type {any} */ (globalThis).kibotoUser = ADMIN;
    const dock = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), unregister: vi.fn() };
    /** @type {any} */ (window).DockManager = dock;
    vi.spyOn(api, 'get').mockResolvedValue({
      items: [],
      next: null,
      retention: { signins: 400, files: 90, events: 90 },
    });
    openActivityApp({ view: 'all' });
    const intro = () => document.getElementById(WIN_ID)?.querySelector('[data-actlog-kept]')?.textContent || '';
    await vi.waitFor(() => expect(intro()).toContain('kept for 400 days'));
    expect(document.getElementById(WIN_ID)?.textContent).not.toContain('a year');
  });

  it('the timeline drawn on its own says them in its own intro', async () => {
    const host = document.createElement('div');
    document.body.append(host);
    vi.spyOn(api, 'get').mockResolvedValue({ items: [], next: null, retention: { signins: 0, files: 90, events: 90 } });
    await renderActivityLog(host);
    expect(/** @type {HTMLElement} */ (host.querySelector('[data-actlog-seen]')).hidden).toBe(true);
    expect(host.querySelector('[data-actlog-kept]')?.textContent).toContain('until they are deleted');
    vi.mocked(api.get).mockResolvedValue({ items: [], next: null, files_only: true });
    await renderActivityLog(host);
    expect(host.querySelector('[data-actlog-seen]')?.textContent).toContain('file changes in shared folders only');
  });
});
