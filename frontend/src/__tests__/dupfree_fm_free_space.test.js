import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// D3: File Explorer's Free up space: identical files of every kind, found when the person asks
vi.mock('../api.js', () => ({
  api: { get: vi.fn(), post: vi.fn() },
  auth: { getToken: () => 'test-token' },
  pageHeaders: () => ({}),
  ApiError: class ApiError extends Error {},
}));
vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showActionToast: vi.fn() }));
const { api } = await import('../api.js');
const toast = await import('../toast.js');
const fsp = await import('../components/fm-free-space.js');
const sets = await import('../components/dup-sets.js');

const file = (path, mtime, extra = {}) => ({
  path,
  name: path.split('/').pop(),
  dir: path.slice(0, path.lastIndexOf('/')),
  mtime,
  newest: false,
  oldest: false,
  ...extra,
});
const FILM = {
  id: 'f1',
  size: 4_000_000_000,
  kind: 'video',
  wasted: 8_000_000_000,
  files: [
    file('/mnt/user/films/film.mkv', 300, { newest: true }),
    file('/mnt/user/backup/film.mkv', 100, { oldest: true }),
    file('/mnt/user/old/film.mkv', 200),
  ],
};
const SONG = {
  id: 's1',
  size: 9_000_000,
  kind: 'audio',
  wasted: 9_000_000,
  files: [
    file('/mnt/user/music/song.flac', 5, { oldest: true }),
    file('/mnt/user/inbox/song.flac', 6, { newest: true }),
  ],
};
const result = (extra = {}) => ({
  running: false,
  job_id: null,
  result: {
    scanned_at: 1_700_000_000,
    complete: true,
    total_sets: 2,
    wasted_bytes: 8_009_000_000,
    shown_sets: 2,
    errors: 0,
    sets: [FILM, SONG],
    ...extra,
  },
});
// the question waits for the Bin's own rule (how many days it keeps things, A11-UX-7)
const asked = () => vi.waitFor(() => expect(toast.showConfirmToast).toHaveBeenCalled());
const confirmed = async () => {
  await asked();
  return toast.showConfirmToast.mock.calls.at(-1)[2]();
};

describe('Free up space in File Explorer', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    fsp._reset();
    document.body.innerHTML = '';
  });
  afterEach(() => fsp._reset());

  it('before the first search says it reads every folder, and the button starts the job', async () => {
    api.get.mockResolvedValue({ running: false, job_id: null, result: null });
    const host = await fsp.openFreeSpace();
    expect(host.querySelector('[data-close]')).not.toBeNull();
    expect(host.textContent).toContain('drives that sleep wake up');
    expect(host.textContent).toContain('videos, photos, music, documents');
    const floor = /** @type {HTMLSelectElement} */ (host.querySelector('[data-fsp-floor]'));
    floor.value = String(10 * 1024 * 1024);
    floor.dispatchEvent(new Event('change', { bubbles: true }));
    api.post.mockResolvedValue({ job_id: 'job:1' });
    /** @type {HTMLElement} */ (host.querySelector('[data-fsp-find]')).click();
    await vi.waitFor(() => expect(host.querySelector('[data-fsp-stop]')).not.toBeNull());
    expect(api.post).toHaveBeenCalledWith('/api/fs/duplicates/scan', { min_size: 10 * 1024 * 1024 });
  });

  it('while the search runs, Stop cancels its job', async () => {
    api.get.mockResolvedValue({ running: true, job_id: 'job:7', result: null });
    const host = await fsp.openFreeSpace();
    api.post.mockResolvedValue({ status: 'cancelled' });
    /** @type {HTMLElement} */ (host.querySelector('[data-fsp-stop]')).click();
    await vi.waitFor(() => expect(api.post).toHaveBeenCalledWith('/api/jobs/job%3A7/cancel', {}));
  });

  it('lists every kind of file as cards, each copy with its folder, date and mark, the oldest kept', async () => {
    api.get.mockResolvedValue(result());
    const host = await fsp.openFreeSpace();
    expect(host.textContent).toContain('2 sets of copies');
    expect(host.textContent).toContain('Videos');
    expect(host.textContent).toContain('Music and audio');
    const folder = /** @type {HTMLElement} */ (host.querySelector('.dup-folder[title="/mnt/user/backup"]'));
    expect(folder.textContent).toBe('user/backup'); // the last two parts, the whole path as its title
    expect(host.textContent).toContain('Newest');
    expect(host.textContent).toContain('Oldest');
    expect(host.querySelectorAll('.dup-card .dup-pic.is-icon').length).toBe(5); // no picture of a film or song
    const kept = /** @type {HTMLElement} */ (host.querySelector('[data-dup-pick="f1"][aria-pressed="true"]'));
    expect(kept.dataset.path).toBe('/mnt/user/backup/film.mkv');
    expect(kept.closest('.dup-item').classList.contains('is-keep')).toBe(true);
    expect(host.querySelector('[data-dup-notalike]')).toBeNull(); // Photos' own buttons stay in Photos
  });

  it('moves the other copies of a set to the recycle bin, keeping the one chosen', async () => {
    api.get.mockResolvedValue(result());
    const host = await fsp.openFreeSpace();
    const pick = /** @type {HTMLElement} */ (
      host.querySelector('[data-dup-pick="f1"][data-path="/mnt/user/films/film.mkv"]')
    );
    pick.click();
    expect(pick.getAttribute('aria-pressed')).toBe('true');
    expect(host.querySelectorAll('[data-dup-pick="f1"][aria-pressed="true"]').length).toBe(1);
    /** @type {HTMLElement} */ (host.querySelector('[data-dup-move="f1"]')).click();
    await asked();
    expect(toast.showConfirmToast.mock.calls.at(-1)[0]).toBe('Move to the Bin?');
    expect(toast.showConfirmToast.mock.calls.at(-1)[1]).toContain('Copies to move to the Bin: 2 (7.5 GB)');
    expect(toast.showConfirmToast.mock.calls.at(-1)[1]).toContain('30 days, or less if it gets full');
    api.post.mockResolvedValue({
      status: 'partial',
      moved: 1,
      freed_bytes: 4_000_000_000,
      results: [
        { path: '/mnt/user/backup/film.mkv', ok: true, trash_id: 'bin:1' },
        { path: '/mnt/user/old/film.mkv', ok: false, error: 'changed', detail: 'x' },
      ],
    });
    await confirmed();
    expect(api.post).toHaveBeenCalledWith('/api/fs/duplicates/bin', {
      source: 'files',
      sets: [{ keep: '/mnt/user/films/film.mkv', move: ['/mnt/user/backup/film.mkv', '/mnt/user/old/film.mkv'] }],
    });
    const [said, undo] = toast.showActionToast.mock.calls.at(-1);
    expect(said).toContain('freed');
    expect(undo).toBe('Undo');
    const words = toast.showToast.mock.calls.map((c) => c[0]).join(' | ');
    expect(words).toContain('This changed since the search');
    expect(host.querySelector('.dup-folder[title="/mnt/user/backup"]')).toBeNull();
    expect(host.querySelector('.dup-folder[title="/mnt/user/old"]')).not.toBeNull(); // the copy that stayed is still listed
    // Undo puts the moved copy back and reads the result again
    api.post.mockResolvedValue({ ok: true });
    api.get.mockClear();
    await toast.showActionToast.mock.calls.at(-1)[2]();
    expect(api.post).toHaveBeenLastCalledWith('/api/fs/trash/restore', { item_id: 'bin:1' });
    expect(api.get).toHaveBeenCalledWith('/api/fs/duplicates?offset=0&limit=50');
  });

  it('can do every set shown at once, and pages through more', async () => {
    api.get.mockResolvedValue(result({ shown_sets: 60, total_sets: 60 }));
    const host = await fsp.openFreeSpace();
    /** @type {HTMLElement} */ (host.querySelector('[data-fsp-all]')).click();
    api.post.mockResolvedValue({ status: 'ok', moved: 3, freed_bytes: 1, results: [] });
    await confirmed();
    expect(api.post.mock.calls.at(-1)[1].sets.map((s) => s.keep)).toEqual([
      '/mnt/user/backup/film.mkv',
      '/mnt/user/music/song.flac',
    ]);
    api.get.mockResolvedValue(result({ sets: [{ ...SONG, id: 's2' }] }));
    /** @type {HTMLElement} */ (host.querySelector('[data-fsp-more]')).click();
    await vi.waitFor(() => expect(api.get).toHaveBeenLastCalledWith('/api/fs/duplicates?offset=2&limit=50'));
  });

  it('says when the last search stopped early, and when nothing was found', () => {
    const r = result({ complete: false, errors: 3 });
    expect(String(fsp.bodyHtml(r, r.result.sets))).toContain('stopped before the end');
    expect(String(fsp.bodyHtml(r, r.result.sets))).toContain('3');
    expect(String(fsp.bodyHtml(result({ sets: [], total_sets: 0 }), []))).toContain('No copies found');
  });

  it('a set left with one copy is done; a reason the server named is said in words', () => {
    const left = sets.withoutMoved([FILM, SONG], [{ path: '/mnt/user/inbox/song.flac', ok: true }]);
    expect(left.map((s) => s.id)).toEqual(['f1']);
    expect(sets.reasonText({ error: 'keep_changed' })).toContain('The copy you keep changed');
    expect(sets.reasonText({ error: 'refused', text: 'Read-only here' })).toBe('Read-only here');
  });
});

describe("File Explorer's side panel", () => {
  it('has Free up space for people who may move copies to the recycle bin, not for guests', async () => {
    const { FmSidebarTree } = await import('../components/file-manager-helpers.js');
    const panel = (scopes) => {
      /** @type {any} */ (globalThis).kibotoUser = scopes && { id: 'u', role_id: 'x', scopes };
      document.body.innerHTML = '<div id="tree"><div class="fm-tree-scroll"></div></div>';
      new FmSidebarTree({ currentPath: '/', loadPath: vi.fn() }, document.getElementById('tree')).render();
      return document.querySelector('[data-free-space]');
    };
    expect(panel(['shares:read'])).toBeNull();
    expect(panel(['shares:read', 'shares:user_write'])).not.toBeNull();
    api.get.mockResolvedValue({ running: false, result: null });
    /** @type {HTMLElement} */ (panel(['*'])).click();
    await vi.waitFor(() => expect(document.getElementById('fm-free-space')?.classList.contains('open')).toBe(true));
    delete (/** @type {any} */ (globalThis).kibotoUser);
  });
});
