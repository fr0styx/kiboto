/** NFEAT-3 / filescv-e: "Bring photos home", one dialog in three steps (the board FilesImport). */
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';

vi.mock('../toast.js', () => ({ showToast: vi.fn(), showConfirmToast: vi.fn(), showPromptToast: vi.fn() }));
const { api } = await import('../api.js');
const { showToast } = await import('../toast.js');
const pi = await import('../components/photo-import.js');

const q = (s) => /** @type {any} */ (document.querySelector(s));
const text = (s) => q(s)?.textContent.replace(/\s+/g, ' ').trim();
const ROOTS = {
  home: { path: '/mnt/user/homes/sam', space: { free: 162 * 1024 ** 3 } },
  array: { path: '/mnt/user', space: { free: 900 * 1024 ** 3 } },
  household: [{ path: '/mnt/user/family', name: 'family', space: { free: 4 * 1024 ** 3 } }],
};
const INFO = {
  kind: 'google',
  photos: 4812,
  videos: 230,
  bytes: 38 * 1024 ** 3,
  zip_parts: 4,
  destination: '/mnt/user/Downloads/Google Photos',
};

/** api.get answers by path; a function answers with what it returns. */
function serve(answers) {
  return vi.spyOn(api, 'get').mockImplementation(async (url) => {
    const a = answers[String(url).split('?')[0]];
    if (a instanceof Error) throw a;
    return typeof a === 'function' ? a(url) : a;
  });
}

describe('bring photos home (NFEAT-3, filescv-e)', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 6, 14, 12, 0, 0));
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    delete (/** @type {any} */ (window).openFolderBrowser);
    document.body.innerHTML = '';
  });

  it('names places in Files’ words and tells the space from the last reading', () => {
    expect(pi.placeWords('/mnt/user/homes/sam/Downloads', ROOTS)).toBe('My files › Downloads');
    expect(pi.placeWords('/mnt/user/homes/sam', ROOTS)).toBe('My files');
    expect(pi.placeWords('/elsewhere/x/', ROOTS)).toBe('/elsewhere/x');
    expect(pi.placeWords('/mnt/user/a', null)).toBe('/mnt/user/a');
    expect(pi.freeAt('/mnt/user/homes/sam/Photos', ROOTS)).toBe(162 * 1024 ** 3);
    expect(pi.freeAt('/mnt/user/family/2026', ROOTS)).toBe(4 * 1024 ** 3); // its own pool's reading first
    expect(pi.freeAt('/mnt/user/media', ROOTS)).toBe(900 * 1024 ** 3);
    expect(pi.freeAt('/srv', ROOTS)).toBeNull();
    expect(pi.spaceText(38 * 1024 ** 3, 162 * 1024 ** 3)).toBe('Needs about 38 GB. 162 GB free there.');
    expect(pi.spaceText(1024, null)).toBe('Needs about 1 KB.');
    expect(pi.spaceText(0, 2048)).toBe('2 KB free');
    expect(pi.spaceText(0, null)).toBe('');
  });

  it('right-click on an export: the check, then where to, and the job starts', async () => {
    serve({ '/api/fs/roots': ROOTS, '/api/media/photo-import/inspect': INFO });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ status: 'started', job_id: 'job:1' });
    await pi.openPhotoImport('/mnt/user/homes/sam/Downloads/takeout');
    expect(api.get).toHaveBeenCalledWith(
      '/api/media/photo-import/inspect?path=%2Fmnt%2Fuser%2Fhomes%2Fsam%2FDownloads%2Ftakeout'
    );
    expect(text('.phi-sub')).toBe('A Google Photos export');
    expect(text('.phi-sum')).toMatch(/^4,812 photos 230 videos 38 GB$/);
    expect([...document.querySelectorAll('.phi-step')].map((s) => s.className.split(' ')[1])).toEqual([
      'is-done',
      'is-done',
      'is-now',
    ]);
    expect(q('.phi-step.is-now').getAttribute('aria-current')).toBe('step');
    // an export in the person's own folder goes to My files › Photos (the board), by year and month
    expect(text('#phi-dest')).toBe('My files › Photos');
    expect(text('#phi-space')).toBe('Needs about 38 GB. 162 GB free there.');
    expect([...document.querySelectorAll('.phi-tree-row')].map((r) => r.textContent)).toEqual(['Photos', '2026', '07']);
    expect(document.querySelectorAll('.phi-promises li')).toHaveLength(3);
    expect(document.activeElement).toBe(q('#phi-start'));
    q('#phi-start').click();
    await vi.waitFor(() => expect(q('#modal-photo-import')).toBeNull());
    expect(post).toHaveBeenCalledWith('/api/media/photo-import', {
      source: '/mnt/user/homes/sam/Downloads/takeout',
      destination: '/mnt/user/homes/sam/Photos',
    });
    expect(showToast).toHaveBeenCalledWith('The import started. You can follow it in Tasks.', 'success');
  });

  it('an export outside My files goes beside it; another folder may be chosen; too little room is marked', async () => {
    serve({ '/api/fs/roots': ROOTS, '/api/media/photo-import/inspect': { ...INFO, kind: 'icloud' } });
    await pi.openPhotoImport('/mnt/user/Downloads/icloud.zip');
    expect(text('.phi-sub')).toBe('An iCloud Photos export');
    expect(text('#phi-dest')).toBe('Shared folders › Downloads › Google Photos');
    /** @type {any} */ (window).openFolderBrowser = vi.fn((start, cb) => {
      cb('');
      cb('/mnt/user/family');
    });
    q('#phi-browse').click();
    expect(window.openFolderBrowser).toHaveBeenCalledWith('/mnt/user/Downloads/Google Photos', expect.any(Function));
    expect(text('#phi-dest')).toBe('Shared folders › family');
    expect(q('#phi-space').classList.contains('is-warn')).toBe(true); // 38 GB into 4 GB
  });

  it('an empty export, a failed read and Back to the first step', async () => {
    serve({ '/api/fs/roots': null, '/api/media/photo-import/inspect': { kind: 'folder', photos: 0, videos: 0 } });
    await pi.openPhotoImport('/mnt/user/empty');
    expect(text('#phi-found')).toBe('There are no photos or videos in it.');
    expect(q('#phi-start')).toBeNull();
    q('#phi-back').click();
    expect(q('input[value="google"]').checked).toBe(true);
    expect(text('#phi-export')).toBe('empty');
    expect(text('.phi-group .phi-note')).toMatch(/^In \/mnt\/user\. Upload the \.zip files/);
    q('#phi-close').click();
    expect(q('#modal-photo-import')).toBeNull();

    serve({ '/api/media/photo-import/inspect': new Error('Path is outside the allowed storage folders.') });
    await pi.openPhotoImport('/etc');
    expect(text('#phi-found')).toBe('Path is outside the allowed storage folders.');
    q('#modal-photo-import').dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(q('#modal-photo-import')).toBeNull();
    serve({ '/api/media/photo-import/inspect': new Error('') });
    await pi.openPhotoImport('/x');
    expect(text('#phi-found')).toBe('The export could not be read.');
  });

  it('a reply that comes after the dialog closed is dropped', async () => {
    let answer = (_v) => {};
    serve({ '/api/fs/roots': ROOTS, '/api/media/photo-import/inspect': () => new Promise((r) => (answer = r)) });
    const open = pi.openPhotoImport('/mnt/user/takeout');
    await vi.waitFor(() => expect(text('#phi-found')).toBe('Looking at the export…'));
    q('#phi-close').click();
    answer(INFO);
    await open;
    expect(q('#modal-photo-import')).toBeNull();
  });

  it('keeps the dialog open when the start fails', async () => {
    serve({ '/api/fs/roots': ROOTS, '/api/media/photo-import/inspect': INFO });
    vi.spyOn(api, 'post').mockRejectedValue(new Error('Choose a destination outside the export.'));
    await pi.openPhotoImport('/mnt/user/takeout.zip');
    q('#phi-start').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('Choose a destination outside the export.', 'error'));
    expect(q('#phi-start').disabled).toBe(false);
    vi.spyOn(api, 'post').mockRejectedValue(new Error(''));
    q('#phi-start').click();
    await vi.waitFor(() => expect(showToast).toHaveBeenCalledWith('The import could not start.', 'error'));
  });

  it('Files › New and the empty Photos page start at step 1: the source, then the export', async () => {
    serve({ '/api/fs/roots': ROOTS, '/api/media/photo-import/inspect': INFO });
    await pi.openBringHome({ folder: '/mnt/user/homes/sam/Downloads' });
    expect(text('.phi-sub')).toBe('Copy your photos from Google or Apple onto this Kiboto');
    expect([...document.querySelectorAll('.phi-src b')].map((b) => b.textContent)).toEqual([
      'A Google Photos export',
      'An iCloud Photos export',
      'Straight from iCloud Photos',
    ]);
    expect(document.activeElement).toBe(q('input[value="google"]'));
    expect(q('#phi-next').disabled).toBe(true);
    expect(q('#phi-next').title).toBe('Choose the export first.');
    expect(q('#phi-export').classList.contains('is-muted')).toBe(true);
    /** @type {any} */ (window).openFolderBrowser = vi.fn((start, cb) => cb('/mnt/user/homes/sam/Downloads/takeout'));
    q('#phi-choose-export').click();
    expect(window.openFolderBrowser).toHaveBeenCalledWith('/mnt/user/homes/sam/Downloads', expect.any(Function));
    expect(text('#phi-export')).toBe('takeout');
    expect(text('.phi-group .phi-note')).toBe(
      'In My files › Downloads. Upload the .zip files to this Kiboto first, or pick the folder they unpack to.'
    );
    const direct = q('input[value="direct"]');
    direct.checked = true;
    direct.dispatchEvent(new Event('change'));
    expect(q('#phi-export')).toBeNull(); // straight from iCloud needs no export
    expect(text('.phi-step.is-next')).toContain('Sign in');
    const google = q('input[value="google"]');
    google.checked = true;
    google.dispatchEvent(new Event('change'));
    q('#phi-next').click();
    await vi.waitFor(() => expect(q('#phi-start')).not.toBeNull());
    q('#phi-back').click();
    expect(q('input[value="google"]').checked).toBe(true);
    q('#phi-cancel').click();
    expect(q('#modal-photo-import')).toBeNull();
    // at Files' Home (not a folder) and without the places, Choose… starts where the browser starts
    serve({ '/api/fs/roots': new Error('offline') });
    await pi.openBringHome({ folder: 'kiboto:home' });
    /** @type {any} */ (window).openFolderBrowser = vi.fn();
    q('#phi-choose-export').click();
    expect(window.openFolderBrowser).toHaveBeenCalledWith('', expect.any(Function));
  });
});
