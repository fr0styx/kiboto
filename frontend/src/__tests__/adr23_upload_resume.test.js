/** ADR 0023: uploads that carry on after the phone sleeps, "Add photos" and the camera backup guide. */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { webcrypto } from 'node:crypto';
import { api, ApiError } from '../api.js';
import { showToast, showActionToast } from '../toast.js';
import { transferCenter } from '../components/transfer-center.js';
import * as resume from '../components/fm-upload-resume.js';
import { sendOne, withRetries, uploadAll, pickFolder, pieceSize, CHUNK_SIZE } from '../components/fm-upload.js';
import * as phone from '../components/fm-phone-upload.js';

vi.mock('../toast.js', () => ({
  showToast: vi.fn(),
  showConfirmToast: vi.fn(),
  showDangerConfirm: vi.fn(),
  showPromptToast: vi.fn(),
  showBottomSheet: vi.fn(),
  showActionToast: vi.fn(),
}));

if (!globalThis.crypto?.subtle) Object.defineProperty(globalThis, 'crypto', { configurable: true, value: webcrypto });

const DIR = '/mnt/user/Photos';
const ok = { ok: true };
const refused = (status, error) => ({
  ok: false,
  status,
  statusText: '',
  json: async () => ({ error, detail: error }),
});
const setHidden = (hidden) =>
  Object.defineProperty(document, 'visibilityState', {
    configurable: true,
    get: () => (hidden ? 'hidden' : 'visible'),
  });

beforeEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
  localStorage.clear();
  document.body.innerHTML = '';
  setHidden(false);
  vi.spyOn(resume.timing, 'sleep').mockResolvedValue(undefined);
  globalThis.kibotoUser = { username: 'Ana', preferences: {} };
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete globalThis.kibotoUser;
});

describe('what the page keeps (fm-upload-resume)', () => {
  it('fingerprints a file the same way as the server: size, first and last MiB', async () => {
    const small = new File(['hello'], 'a.jpg');
    const fp = await resume.fingerprint(small);
    // sha256("5:hello")
    expect(fp).toBe('f1:' + (await sha('5:hello')));
    const big = new File([new Uint8Array(resume.FINGERPRINT_SPAN + 10).fill(1)], 'b.mov');
    expect(await resume.fingerprint(big)).toMatch(/^f1:[0-9a-f]{64}$/);
    expect(await resume.fingerprint(null)).toBe('');
    expect(await resume.pieceSha(new Blob(['abc']))).toBe(await sha('abc'));
    expect(await resume.pieceSha({})).toBe('');
  });

  it('remembers unfinished uploads (never their contents), forgets them, and drops old ones', () => {
    const e = { id: 'u1', name: 'a.jpg', size: 5, lastModified: 1, dir: DIR, fingerprint: 'f1:x' };
    resume.remember(e);
    resume.remember({ ...e, id: 'u2' });
    expect(resume.remembered().map((r) => r.id)).toEqual(['u1', 'u2']);
    resume.forgetUpload('u1');
    expect(resume.remembered().map((r) => r.id)).toEqual(['u2']);
    localStorage.setItem('kb.uploads', JSON.stringify([{ ...e, at: Date.now() - 73 * 3600 * 1000 }]));
    expect(resume.remembered()).toEqual([]);
    localStorage.setItem('kb.uploads', '{broken');
    expect(resume.remembered()).toEqual([]);
    resume.forgetUpload('none');
    expect(localStorage.getItem('kb.uploads')).toBeNull();
  });

  it('tries again only when the network or a busy server failed', () => {
    expect(resume.retryable(new TypeError('Failed to fetch'))).toBe(true);
    expect(resume.retryable({ name: 'AbortError' })).toBe(true);
    expect(resume.retryable({ error: 'chunk_checksum', status: 422 })).toBe(true);
    expect(resume.retryable({ status: 503 })).toBe(true);
    expect(resume.retryable({ status: 429 })).toBe(true);
    expect(resume.retryable({ status: 507 })).toBe(false);
    expect(resume.retryable({ status: 403 })).toBe(false);
    expect(resume.retryable(null)).toBe(false);
  });

  it('sends one piece at a time on a slow or metered connection', () => {
    expect(resume.lanes()).toBe(2);
    Object.defineProperty(navigator, 'connection', { configurable: true, value: { effectiveType: '3g' } });
    expect(resume.lanes()).toBe(1);
    Object.defineProperty(navigator, 'connection', { configurable: true, value: { saveData: true } });
    expect(resume.lanes()).toBe(1);
    delete navigator.connection;
  });

  it('waits for the page to come back', async () => {
    setHidden(true);
    let done = false;
    const p = resume.whenVisible().then(() => (done = true));
    await Promise.resolve();
    expect(done).toBe(false);
    setHidden(false);
    document.dispatchEvent(new Event('visibilitychange'));
    await p;
    expect(done).toBe(true);
  });

  it('keeps the screen on while uploading, with a way to let it turn off', async () => {
    const release = vi.fn();
    const request = vi.fn().mockResolvedValue({ release });
    Object.defineProperty(navigator, 'wakeLock', { configurable: true, value: { request } });
    const keeper = new resume.ScreenKeeper();
    keeper.start();
    await vi.waitFor(() => expect(keeper.lock).not.toBeNull());
    expect(request).toHaveBeenCalledWith('screen');
    const bar = document.querySelector('.fm-wake-bar');
    expect(bar?.getAttribute('role')).toBe('status');
    document.dispatchEvent(new Event('visibilitychange')); // back in front: asked again
    await vi.waitFor(() => expect(request).toHaveBeenCalledTimes(2));
    /** @type {HTMLButtonElement} */ (bar.querySelector('button')).click();
    expect(release).toHaveBeenCalled();
    expect(document.querySelector('.fm-wake-bar')).toBeNull();
    keeper.stop();
    request.mockRejectedValueOnce(new Error('low battery'));
    const other = new resume.ScreenKeeper();
    await other.request();
    expect(other.lock).toBeNull();
    delete navigator.wakeLock;
    const none = new resume.ScreenKeeper();
    none.start();
    expect(none.on).toBe(false);
  });
});

describe('pieces that survive (sendOne)', () => {
  it('counts only this account’s unfinished transfers and excludes live requests', async () => {
    localStorage.setItem('kb.uploads', JSON.stringify([{ id: 'legacy', at: Date.now() }]));
    globalThis.kibotoUser.username = 'Other';
    resume.remember({ id: 'other', name: 'b.jpg', size: 1, lastModified: 0, dir: DIR, fingerprint: '' });
    globalThis.kibotoUser.username = 'Ana';
    vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url.endsWith('/find')) return null;
      if (url.endsWith('/init')) return { upload_id: 'mine' };
      expect(url).toBe('/api/fs/upload/complete');
      expect(resume.remembered().length).toBe(3);
      expect(resume.unfinishedCount()).toBe(0);
      throw new Error('offline');
    });
    await expect(sendOne(new File(['12345'], 'a.jpg'), DIR, 'ask', vi.fn(), () => false, { piece: 4 })).rejects.toThrow(
      'offline'
    );
    expect(resume.unfinishedCount()).toBe(1);
    globalThis.kibotoUser.username = 'Third';
    expect(resume.unfinishedCount()).toBe(0);
    delete globalThis.kibotoUser;
    expect(resume.unfinishedCount()).toBe(0);
  });

  it('sends the pieces with their SHA-256, completes, and forgets the upload', async () => {
    const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url === '/api/fs/upload/find') return null;
      if (url === '/api/fs/upload/init') return { upload_id: 'u1', chunk_size: 4, total_chunks: 3 };
      return { status: 'ok' };
    });
    const postRaw = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    const progress = vi.fn();
    const res = await sendOne(new File(['0123456789'], 'clip.mov'), DIR, 'ask', progress, () => false, {
      piece: 4,
      sortByDate: true,
    });
    expect(res).toEqual({ already: false });
    const init = post.mock.calls.find((c) => c[0] === '/api/fs/upload/init')[1];
    expect(init).toMatchObject({ total_chunks: 3, chunk_size: 4, sort_by_date: true, on_conflict: 'ask' });
    expect(init.fingerprint).toMatch(/^f1:/);
    expect(postRaw).toHaveBeenCalledTimes(3);
    const headers = postRaw.mock.calls[0][2].headers;
    expect(headers['X-Chunk-SHA256']).toMatch(/^[0-9a-f]{64}$/);
    expect(post).toHaveBeenCalledWith('/api/fs/upload/complete', { upload_id: 'u1' });
    expect(progress).toHaveBeenLastCalledWith(10);
    expect(resume.remembered()).toEqual([]);
  });

  const canClaimUpload = () => vi.stubGlobal('navigator', { locks: { request: (name, opts, fn) => fn({ name }) } });

  it('carries on from the last piece when the same file is chosen again', async () => {
    canClaimUpload();
    vi.spyOn(api, 'post').mockImplementation(async (url) =>
      url === '/api/fs/upload/find'
        ? { upload_id: 'u9', total_chunks: 3, chunk_size: 4, on_conflict: 'ask', sort_by_date: false, received: [0, 1] }
        : { status: 'ok' }
    );
    const postRaw = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    await sendOne(new File(['0123456789'], 'clip.mov'), DIR, 'ask', vi.fn(), () => false, { piece: 4 });
    expect(postRaw).toHaveBeenCalledTimes(1);
    expect(postRaw.mock.calls[0][0]).toContain('upload_id=u9&chunk_index=2');
  });

  it('never takes over or cancels a transfer another tab holds, then resumes after it closes', async () => {
    const found = {
      upload_id: 'shared',
      total_chunks: 3,
      chunk_size: 4,
      on_conflict: 'ask',
      sort_by_date: false,
      received: [0, 1],
    };
    const post = vi
      .spyOn(api, 'post')
      .mockImplementation(async (url) => (url.endsWith('/find') ? found : { status: 'ok' }));
    const send = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    const remove = vi.spyOn(api, 'delete').mockResolvedValue({});
    let held = [{ name: 'kb.upload:shared' }];
    const locks = {
      query: async () => ({ held }),
      request: (name, opts, fn) => fn(held.some((lock) => lock.name === name) && opts.ifAvailable ? null : { name }),
    };
    vi.stubGlobal('navigator', { locks });
    resume.remember({ id: 'shared', name: 'film', size: 10, dir: DIR, lastModified: 1, fingerprint: 'f1:x' });
    expect(await resume.pendingUploadCount()).toBe(0);
    const file = new File(['0123456789'], 'film');
    await expect(sendOne(file, DIR, 'ask', vi.fn(), () => true, { piece: 4 })).rejects.toThrow('already running');
    expect(send).not.toHaveBeenCalled();
    expect(remove).not.toHaveBeenCalled();
    expect(post).toHaveBeenCalledTimes(1);
    held = [];
    expect(await resume.pendingUploadCount()).toBe(1);
    await sendOne(file, DIR, 'ask', vi.fn(), () => false, { piece: 4 });
    expect(send).toHaveBeenCalledTimes(1);
    expect(await resume.pendingUploadCount()).toBe(0);
  });

  it.each([{ on_conflict: 'replace' }, { sort_by_date: true }, { chunk_size: 5 }])(
    'does not silently resume an incompatible transfer: %j',
    async (changed) => {
      canClaimUpload();
      const found = {
        upload_id: 'old',
        total_chunks: 3,
        chunk_size: 4,
        on_conflict: 'ask',
        sort_by_date: false,
        received: [0, 1],
        ...changed,
      };
      const post = vi.spyOn(api, 'post').mockImplementation(async (url) => {
        if (url.endsWith('/find')) return found;
        if (url.endsWith('/init')) return { upload_id: 'new' };
        return { status: 'ok' };
      });
      const send = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
      await sendOne(new File(['0123456789'], 'film'), DIR, 'ask', vi.fn(), () => false, { piece: 4 });
      expect(send).toHaveBeenCalledTimes(3);
      expect(post).toHaveBeenCalledWith('/api/fs/upload/complete', { upload_id: 'new' });
    }
  );

  it('cancels only a fresh transfer when the browser cannot coordinate tabs', async () => {
    vi.stubGlobal('navigator', {});
    const post = vi.spyOn(api, 'post').mockResolvedValue({ upload_id: 'fresh' });
    const remove = vi.spyOn(api, 'delete').mockResolvedValue({});
    await expect(
      sendOne(new File(['0123456789'], 'film'), DIR, 'ask', vi.fn(), () => true, { piece: 4 })
    ).rejects.toThrow();
    expect(post.mock.calls.map(([url]) => url)).toEqual(['/api/fs/upload/init']);
    expect(remove).toHaveBeenCalledWith('/api/fs/upload/fresh');
  });

  it('skips a file that is there already', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url) =>
      url === '/api/fs/upload/init' ? { status: 'already_there', path: `${DIR}/clip.mov` } : null
    );
    const postRaw = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    expect(await sendOne(new File(['0123456789'], 'clip.mov'), DIR, 'ask', vi.fn(), () => false, { piece: 4 })).toEqual(
      { already: true }
    );
    expect(postRaw).not.toHaveBeenCalled();
  });

  it('sends a damaged or lost piece again, and asks whether a piece arrived after all', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url) =>
      url === '/api/fs/upload/init' ? { upload_id: 'u2' } : url === '/api/fs/upload/find' ? null : { status: 'ok' }
    );
    const get = vi.spyOn(api, 'get').mockResolvedValue({ received: [] });
    const postRaw = vi
      .spyOn(api, 'postRaw')
      .mockResolvedValueOnce(refused(422, 'chunk_checksum'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockResolvedValue(ok);
    Object.defineProperty(navigator, 'connection', { configurable: true, value: { saveData: true } });
    await sendOne(new File(['01234567'], 'clip.mov'), DIR, 'ask', vi.fn(), () => false, { piece: 4 });
    delete navigator.connection;
    expect(postRaw).toHaveBeenCalledTimes(4);
    expect(get).toHaveBeenCalledWith('/api/fs/upload/u2', { dedupe: false });
    expect(resume.timing.sleep).toHaveBeenCalledWith(2000);
    expect(resume.timing.sleep).toHaveBeenCalledWith(5000);
  });

  it('cancelling ends the upload on the server too', async () => {
    vi.spyOn(api, 'post').mockImplementation(async (url) =>
      url === '/api/fs/upload/init' ? { upload_id: 'u3' } : null
    );
    const del = vi.spyOn(api, 'delete').mockResolvedValue({});
    vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    let n = 0;
    await expect(
      sendOne(new File(['0123456789'], 'clip.mov'), DIR, 'ask', vi.fn(), () => ++n > 1, { piece: 4 })
    ).rejects.toThrow('cancelled');
    expect(del).toHaveBeenCalledWith('/api/fs/upload/u3');
    expect(resume.remembered()).toEqual([]);
  });

  it('gives up after the last wait, and never retries a refusal', async () => {
    const send = vi.fn().mockResolvedValue(refused(503, 'busy'));
    await expect(withRetries(send, () => false)).rejects.toBeInstanceOf(ApiError);
    expect(send).toHaveBeenCalledTimes(5);
    const refusal = vi.fn().mockResolvedValue(refused(507, 'no_space'));
    await expect(withRetries(refusal, () => false)).rejects.toMatchObject({ status: 507 });
    expect(refusal).toHaveBeenCalledTimes(1);
    const late = vi.fn().mockRejectedValueOnce(new TypeError('x'));
    expect(
      await withRetries(
        late,
        () => false,
        async () => true
      )
    ).toEqual({ ok: true });
  });

  it('pauses while the desktop is locked and carries on by itself after unlocking (UI-14)', async () => {
    const root = document.documentElement;
    const send = vi
      .fn()
      .mockImplementationOnce(async () => {
        root.classList.add('is-desktop-locked'); // the auto-lock came while this piece was on its way
        return refused(423, 'session_locked');
      })
      .mockResolvedValue(ok);
    const already = vi.fn(async () => false);
    const done = withRetries(send, () => false, already);
    await vi.waitFor(() => expect(send).toHaveBeenCalledTimes(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(send).toHaveBeenCalledTimes(1); // nothing is sent while the lock screen shows
    root.classList.remove('is-desktop-locked');
    expect(await done).toBe(ok);
    expect(send).toHaveBeenCalledTimes(2);
    expect(already).toHaveBeenCalledTimes(1); // it asks whether the piece arrived after all
    expect(resume.timing.sleep).not.toHaveBeenCalled(); // the lock is not counted as a failure
  });

  it('a locked desktop starts nothing, and the last steps wait for the unlock too', async () => {
    const root = document.documentElement;
    root.classList.add('is-desktop-locked');
    let completes = 0;
    vi.spyOn(api, 'post').mockImplementation(async (url) => {
      if (url === '/api/fs/upload/find') return null;
      if (url === '/api/fs/upload/init') return { upload_id: 'u7' };
      if (url === '/api/fs/upload/complete' && ++completes === 1) {
        root.classList.add('is-desktop-locked');
        throw new ApiError('locked', { status: 423, error: 'session_locked' });
      }
      return { status: 'ok' };
    });
    const postRaw = vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    const done = sendOne(new File(['0123456789'], 'clip.mov'), DIR, 'ask', vi.fn(), () => false, { piece: 4 });
    await new Promise((r) => setTimeout(r, 0));
    expect(postRaw).not.toHaveBeenCalled();
    root.classList.remove('is-desktop-locked');
    await vi.waitFor(() => expect(completes).toBe(1));
    expect(resume.desktopLocked()).toBe(true);
    root.classList.remove('is-desktop-locked');
    expect(await done).toEqual({ already: false });
    expect(completes).toBe(2);
    expect(postRaw).toHaveBeenCalledTimes(3);
  });

  it('a 423 without the lock screen counts as a failed try', async () => {
    const send = vi.fn().mockResolvedValue(refused(423, 'session_locked'));
    await expect(withRetries(send, () => false)).rejects.toMatchObject({ status: 423 });
    expect(send).toHaveBeenCalledTimes(1);
    await expect(resume.whileUnlocked(() => Promise.reject(new ApiError('x', { status: 423 })))).rejects.toMatchObject({
      status: 423,
    });
  });

  it('phones send 4 MB pieces', async () => {
    expect(pieceSize()).toBe(CHUNK_SIZE);
    document.body.classList.add('mobile-mode');
    expect(pieceSize()).toBe(4 * 1024 * 1024);
    document.body.classList.remove('mobile-mode');
  });

  it('says how many files were there already, and that a hidden page is paused', async () => {
    const job = { progress: vi.fn(), finish: vi.fn() };
    vi.spyOn(transferCenter, 'startLocal').mockReturnValue(job);
    vi.spyOn(api, 'postRaw').mockResolvedValue(ok);
    // a sorted upload goes piece by piece whatever its size: only that way sorts (UI-12)
    vi.spyOn(api, 'post').mockImplementation(async (url) => (url === '/api/fs/upload/init' ? { upload_id: 'u9' } : {}));
    document.body.classList.add('mobile-mode');
    const p = uploadAll([{ file: new File(['0123456789'.repeat(1)], 'a.mov'), dir: DIR }], { sortByDate: true });
    setHidden(true);
    document.dispatchEvent(new Event('visibilitychange'));
    setHidden(false);
    document.body.classList.remove('mobile-mode');
    const big = await p;
    expect(big.already + big.uploaded).toBe(1);
    expect(job.progress.mock.calls.some((c) => String(c[0].current).startsWith('Paused'))).toBe(true);
  });

  it('a folder picked on a desktop goes as a drop of that folder', () => {
    const got = vi.fn();
    const click = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {});
    const input = pickFolder(got);
    expect(input.hasAttribute('webkitdirectory')).toBe(true);
    const f = new File(['x'], 'a.txt');
    Object.defineProperty(f, 'webkitRelativePath', { value: 'Trip/a.txt' });
    Object.defineProperty(input, 'files', { value: [f] });
    input.dispatchEvent(new Event('change'));
    expect(got).toHaveBeenCalledWith([{ file: f, relPath: 'Trip/a.txt' }]);
    expect(input.isConnected).toBe(false);
    click.mockRestore();
  });
});

describe('"Add photos" on a phone (fm-phone-upload)', () => {
  const fm = (over = {}) => ({
    currentPath: '/mnt/user/Shared',
    canWrite: true,
    uploadFiles: vi.fn().mockResolvedValue({ uploaded: 2 }),
    ...over,
  });

  it('remembers the destination per person on this device and the date sorting in the account', async () => {
    expect(phone.savedDestination(DIR)).toBe('phone');
    phone.saveDestination('here', DIR);
    expect(phone.savedDestination(DIR)).toBe('here');
    expect(phone.savedDestination('/mnt/user/Shared')).toBe('phone');
    expect(phone.sortsByDate()).toBe(false);
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    expect(await phone.saveSortByDate(true)).toBe(true);
    expect(put).toHaveBeenCalledWith('/api/auth/me/preferences', { uploads: { sort_by_date: true } });
    expect(phone.sortsByDate()).toBe(true);
    put.mockRejectedValueOnce(new Error('offline'));
    expect(await phone.saveSortByDate(false)).toBe(false);
    expect(showToast).toHaveBeenCalled();
  });

  it('sends chosen photos to Phone uploads by default, and names uploads that stopped', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ path: '/mnt/user/home/ana/Phone uploads', name: 'Phone uploads' });
    resume.remember({ id: 'u1', name: 'a.jpg', size: 1, lastModified: 0, dir: DIR, fingerprint: '' });
    const click = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {});
    const w = fm();
    const dlg = await phone.openPhoneUpload(w);
    expect(dlg.querySelector('.fph-resume')?.textContent).toContain(
      '1 unfinished upload. If a transfer stopped, choose the same files and folder to continue.'
    );
    const radios = /** @type {NodeListOf<HTMLInputElement>} */ (dlg.querySelectorAll('input[type=radio]'));
    expect(radios[0].checked).toBe(true);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('.fph-photos')).click();
    const input = /** @type {HTMLInputElement} */ (document.querySelector('input.fph-input'));
    expect(input.accept).toBe('image/*,video/*');
    const f = new File(['x'], 'IMG_1.jpg');
    Object.defineProperty(input, 'files', { value: [f] });
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(w.uploadFiles).toHaveBeenCalledWith([f], '/mnt/user/home/ana/Phone uploads', { sortByDate: false })
    );
    expect(dlg.isConnected).toBe(false);
    click.mockRestore();
  });

  it('"This folder" and "Choose from Files" send the originals into the open folder', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ path: '/mnt/user/home/ana/Phone uploads' });
    phone.saveDestination('here', fm().currentPath);
    const click = vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(() => {});
    const w = fm();
    const dlg = await phone.openPhoneUpload(w);
    const sort = /** @type {HTMLInputElement} */ (dlg.querySelector('.fph-check input'));
    vi.spyOn(api, 'put').mockResolvedValue({});
    sort.checked = true;
    sort.dispatchEvent(new Event('change'));
    /** @type {HTMLButtonElement} */ (dlg.querySelector('.fph-files')).click();
    const input = /** @type {HTMLInputElement} */ (document.querySelector('input.fph-input'));
    expect(input.accept).toBe('');
    Object.defineProperty(input, 'files', { value: [new File(['x'], 'a.heic')] });
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(w.uploadFiles).toHaveBeenCalled());
    expect(w.uploadFiles.mock.calls[0][1]).toBe('/mnt/user/Shared');
    expect(w.uploadFiles.mock.calls[0][2]).toEqual({ sortByDate: true });
    click.mockRestore();
  });

  it.each([
    [{ uploaded: 1, already: 1, failed: 1 }, 2],
    [{ uploaded: 1, skipped: 1, cancelled: true }, 1],
    [{ uploaded: 1, already: 2 }, 3],
  ])('shows confirmed files for %j, with recovery in this window only', async (result, count) => {
    vi.spyOn(api, 'get').mockResolvedValue({ path: DIR });
    const w = fm({ uploadFiles: vi.fn().mockResolvedValue(result), loadPath: vi.fn() });
    const dlg = await phone.openPhoneUpload(w);
    dlg.querySelector('.fph-photos').click();
    const input = document.querySelector('input.fph-input');
    Object.defineProperty(input, 'files', { value: [1, 2, 3].map((i) => new File(['x'], i + '.jpg')) });
    input.dispatchEvent(new Event('change'));
    await vi.waitFor(() =>
      expect(showActionToast).toHaveBeenCalledWith(
        expect.stringContaining(count + ' of 3 confirmed'),
        'Open folder',
        expect.any(Function)
      )
    );
    const again = await phone.openPhoneUpload(w);
    expect(again.textContent).toContain(count + ' of 3 confirmed');
    expect(again.textContent.includes('missing files')).toBe(count < 3);
    expect(w.loadPath).not.toHaveBeenCalled();
    again.querySelector('.fph-review').click();
    expect(w.loadPath).toHaveBeenCalledWith(DIR);
    globalThis.kibotoUser.username = 'Other';
    expect((await phone.openPhoneUpload(w)).querySelector('.fph-review')).toBeNull();
  });

  it('requires an explicit choice before sending to a shared folder when home is unavailable', async () => {
    phone.saveDestination('here', fm().currentPath);
    vi.spyOn(api, 'get').mockResolvedValue({});
    const dlg = await phone.openPhoneUpload(fm());
    expect(dlg.querySelector(':checked')).toBeNull();
    expect(dlg.querySelector('.fph-photos').disabled).toBe(true);
    expect(dlg.querySelector('.fph-files').disabled).toBe(true);
    dlg.querySelector('input[value="here"]').click();
    expect(dlg.querySelector('.fph-photos').disabled).toBe(false);
  });

  it('a read-only folder is not offered when the personal folder is unavailable', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('no home'));
    const dlg = await phone.openPhoneUpload(fm({ canWrite: false }));
    const radios = /** @type {NodeListOf<HTMLInputElement>} */ (dlg.querySelectorAll('input[type=radio]'));
    expect(radios[0].disabled).toBe(true);
    expect(radios[1].disabled).toBe(true);
    expect(dlg.querySelector('.fph-files').disabled).toBe(true);
    /** @type {HTMLButtonElement} */ (dlg.querySelector('.fph-close')).click();
    expect(dlg.isConnected).toBe(false);
  });

  it('the guide names WebDAV, Immich and a Shortcut with a folder-limited token, all set up by the person', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ path: '/mnt/user/home/ana/Phone uploads' });
    const dlg = await phone.openPhoneUpload(fm());
    /** @type {HTMLButtonElement} */ (dlg.querySelector('.fph-guide-btn')).click();
    const guide = document.querySelector('.fph-guide');
    const text = guide?.textContent || '';
    expect(text).toContain('PhotoSync');
    expect(text).toContain('Immich');
    expect(text).toContain('Shortcut');
    expect(guide?.querySelector('.fph-code')?.textContent).toContain(
      '/api/fs/upload?path=%2Fmnt%2Fuser%2Fhome%2Fana%2FPhone%20uploads&filename='
    );
    const a = phone.guideAddresses('', { protocol: 'https:', hostname: 'nas.local', origin: 'https://nas.local' });
    expect(a.webdavServer).toBe('https://nas.local:8084/');
    expect(a.webdavPath).toBe('https://nas.local/webdav');
    expect(a.folder).toBe('your Phone uploads folder');
    /** @type {HTMLButtonElement} */ (guide.querySelector('.fph-close')).click();
    expect(document.querySelector('.fph-guide')).toBeNull();
  });
});

async function sha(text) {
  const h = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(h)].map((b) => b.toString(16).padStart(2, '0')).join('');
}
