/**
 * secfix-6: a cloud sync pair whose folder on this Kiboto was moved, replaced or made a link stops, and its
 * card says why in the reader's language (the server's own words stay for every other reason).
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const apiGet = vi.fn();

vi.mock('../api.js', () => ({
  api: { get: apiGet, post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showDangerConfirm: vi.fn() }));
vi.mock('../components/dock.js', () => ({
  applyWindowSnap: vi.fn(),
  bringToFront: vi.fn(),
  makeDraggable: vi.fn(),
  restoreWindowSnap: vi.fn(),
}));
vi.mock('../route-access.js', async (importOriginal) => {
  const actual = await importOriginal();
  const user = { username: 'admin', role_id: 'admin', scopes: ['*'] };
  return { ...actual, currentUser: () => user, canOpen: (route, u) => actual.canOpen(route, u ?? user) };
});

const pair = (id, name, extra) => ({
  id,
  name,
  provider: 'Google Drive',
  remote_type: 'drive',
  local_path: `/mnt/storage/${name}`,
  remote_path: `gdrive:${name}`,
  direction: 'two-way',
  every_hours: 6,
  last_sync: 1700000000,
  ignore_filters: [],
  status: 'error',
  state: 'new',
  paused: false,
  running: false,
  can_run: false,
  ...extra,
});

const OVERVIEW = {
  active_count: 0,
  is_syncing: false,
  conflict_count: 0,
  resolved_count: 0,
  spindown_safe: true,
  cloud_pairs: [
    pair('photos', 'Photos', { last_result: 'server words', last_result_code: 'folder_moved' }),
    pair('docs', 'Documents', { last_result: 'Writes are frozen by the ransomware guard', last_result_code: '' }),
  ],
  configured_remotes: [],
  devices: { syncthing: { installed: false, computers: [], folders: [] }, webdav: { enabled: false } },
  conflicts: [],
  capabilities: { can_manage_cloud: true, can_manage_devices: true, can_resolve_conflicts: true, is_admin: true },
};

describe('a sync pair whose folder moved', () => {
  let mod;

  beforeEach(async () => {
    apiGet.mockReset();
    window.DockManager = { windows: {}, register: vi.fn(), restore: vi.fn(), minimize: vi.fn(), unregister: vi.fn() };
    mod = await import('../components/sync-app/sync-app.js');
  });

  afterEach(() => {
    mod?.closeSyncApp?.();
    delete window.DockManager;
    vi.restoreAllMocks();
  });

  it('says why it stopped in Sync Hub’s own words, and other reasons as the server gave them', async () => {
    apiGet.mockResolvedValue(OVERVIEW);
    await mod.openSyncApp();
    const win = document.getElementById(mod.WIN_ID);
    win.querySelector('#sy-tab-cloud').click();
    const lines = [...win.querySelectorAll('.sy-inline-warn')].map((p) => p.textContent.trim());
    expect(lines).toContain(
      'The folder on this Kiboto was moved, replaced or made a link, so this sync stopped. Put the folder back or choose it again, then preview it again.'
    );
    expect(lines).toContain('Writes are frozen by the ransomware guard');
    expect(lines).not.toContain('server words');
  });
});
