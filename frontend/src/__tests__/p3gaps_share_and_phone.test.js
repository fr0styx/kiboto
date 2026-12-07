// A8: after an install, "Share with people or groups" (nothing shared by itself).
// F19: the phone's share sheet sends files through upload sessions into Phone uploads.
import { describe, it, expect, vi } from 'vitest';
import fs from 'node:fs';

const { offerSharing, maySetWho, whoMode } = await import('../components/app-share-after.js');

const ADMINS = { name: 'wiki', mode: 'home', who: { mode: 'admins', people: [], groups: [] }, look_after: {} };

describe('the share step after an install (A8)', () => {
  it('offers the app’s own sharing dialog for a new, admins-only app; Not now leaves it', async () => {
    const box = document.createElement('div');
    const get = vi.fn(async () => ADMINS);
    const open = vi.fn();
    expect(await offerSharing(box, 'wiki', { get, open, user: { scopes: ['*'] } })).toBe(true);
    expect(get).toHaveBeenCalledWith('/api/docker/apps/wiki/access');
    expect(box.hidden).toBe(false);
    expect(box.textContent).toContain('Only administrators can open wiki for now');
    expect(open).not.toHaveBeenCalled(); // nothing is shared or opened by itself
    /** @type {HTMLElement} */ (box.querySelector('[data-share-open]')).click();
    expect(open).toHaveBeenCalledWith('wiki');
    /** @type {HTMLElement} */ (box.querySelector('[data-share-skip]')).click();
    expect(box.hidden).toBe(true);
  });

  it('is not offered when it is shared already, by an older server, or to someone who cannot share', async () => {
    const box = document.createElement('div');
    const some = { ...ADMINS, who: { mode: 'some', people: [3], groups: [] } };
    expect(await offerSharing(box, 'wiki', { get: async () => some, user: null })).toBe(false);
    expect(await offerSharing(box, 'wiki', { get: async () => ({ name: 'wiki', who: 'admins' }), user: null })).toBe(
      false
    );
    const get = vi.fn(async () => ADMINS);
    expect(await offerSharing(box, 'wiki', { get, user: { scopes: ['containers:manage'] } })).toBe(false);
    expect(get).not.toHaveBeenCalled();
    const gone = async () => {
      throw new Error('404');
    };
    expect(await offerSharing(box, 'wiki', { get: gone, user: null })).toBe(false);
    expect(box.hidden).toBe(true);
    expect(await offerSharing(null, 'wiki')).toBe(false);
    expect(await offerSharing(box, '')).toBe(false);
  });

  it('reads the account and the access answer as the server keeps them', () => {
    expect(maySetWho(null)).toBe(true); // unknown: the server decides
    expect(maySetWho({ scopes: ['system:config'] })).toBe(true);
    expect(maySetWho({ user: { scopes: ['system:*'] } })).toBe(true);
    expect(maySetWho({ scopes: ['containers:manage'] })).toBe(false);
    expect(whoMode({ who: 'everyone' })).toBe('everyone');
    expect(whoMode({})).toBe('admins');
  });

  it('opens the page’s own dialog when no opener is given', async () => {
    const box = document.createElement('div');
    const fn = vi.fn();
    /** @type {any} */ (globalThis).openAppAccess = fn;
    await offerSharing(box, 'wiki', { get: async () => ADMINS, user: null });
    /** @type {HTMLElement} */ (box.querySelector('[data-share-open]')).click();
    expect(fn).toHaveBeenCalledWith('wiki');
    delete (/** @type {any} */ (globalThis).openAppAccess);
  });
});

// ---- the service worker's share target ----

function worker(fetchImpl, crypto, caches) {
  const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
  const self = {
    addEventListener() {},
    navigator: { language: 'en' },
    location: { origin: 'http://x' },
    crypto,
    caches,
  };
  const FakeResponse = { redirect: (url, status) => ({ url, status }) };
  return new Function('self', 'fetch', 'Response', `${src}; return { receiveShare, PIECE };`)(
    self,
    fetchImpl,
    FakeResponse
  );
}

const answer = (status, body = {}) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => body,
  clone() {
    return this;
  },
});

/** A file of `size` bytes the worker can slice and read. */
function fakeFile(name, size) {
  const part = (a, b) => ({ size: b - a, arrayBuffer: async () => new ArrayBuffer(b - a), slice: part });
  return { name, size, type: 'video/mp4', lastModified: 1700000000000, slice: part };
}

const share = (files, text = {}) => ({
  formData: async () => ({ getAll: () => files, get: (k) => text[k] || null }),
});

function server(over = {}) {
  const calls = [];
  const f = vi.fn(async (url, init = {}) => {
    calls.push([url, init.method || 'GET', init]);
    for (const [part, res] of Object.entries(over))
      if (url.includes(part)) return typeof res === 'function' ? res() : res;
    if (url === '/api/fs/phone-uploads') return answer(200, { path: '/mnt/user/homes/ann/Phone uploads' });
    if (url === '/api/fs/upload/init') return answer(200, { status: 'ok', upload_id: 'u1' });
    return answer(200, { status: 'ok' });
  });
  return { f, calls };
}

describe('the share sheet (F19)', () => {
  it('sends a shared file in pieces through an upload session into Phone uploads', async () => {
    const { f, calls } = server();
    const subtle = { digest: vi.fn(async () => new Uint8Array([1, 171]).buffer) };
    const sw = worker(f, { subtle });
    const size = sw.PIECE * 2 + 5;
    const back = await sw.receiveShare(share([fakeFile('clip.mp4', size)]));
    expect(back).toEqual({ url: '/?shared=1&failed=0', status: 303 });
    const urls = calls.map(([u]) => u);
    expect(urls[0]).toBe('/api/fs/phone-uploads');
    expect(urls[1]).toBe('/api/fs/upload/init');
    const init = JSON.parse(calls[1][2].body);
    expect(init).toMatchObject({ path: '/mnt/user/homes/ann/Phone uploads', filename: 'clip.mp4', total_size: size });
    expect(init).toMatchObject({ total_chunks: 3, chunk_size: sw.PIECE, on_conflict: 'keep_both' });
    expect(urls.slice(2, 5)).toEqual([0, 1, 2].map((i) => `/api/fs/upload/chunk?upload_id=u1&chunk_index=${i}`));
    expect(calls[2][2].headers['X-Chunk-SHA256']).toBe('01ab');
    expect(urls[5]).toBe('/api/fs/upload/complete');
    expect(calls[5][2].headers['X-Kiboto-Source']).toBe('share'); // scanned as shared from a phone
    expect(urls.some((u) => u.includes('/api/fs/inbox'))).toBe(false);
  });

  it('sends a piece again after a blip, and gives up on a refusal with the session cancelled', async () => {
    let blips = 1;
    const { f, calls } = server({
      'chunk_index=0': () => (blips-- > 0 ? Promise.reject(new Error('offline')) : answer(200)),
      'chunk_index=1': answer(507),
    });
    const sw = worker(f, undefined);
    const back = await sw.receiveShare(share([fakeFile('big.mov', sw.PIECE + 1)]));
    expect(back).toEqual({ url: '/?shared=0&failed=1', status: 303 });
    expect(calls.filter(([u]) => u.includes('chunk_index=0'))).toHaveLength(2);
    expect(calls.some(([u, m]) => u === '/api/fs/upload/u1' && m === 'DELETE')).toBe(true);
    expect(calls.map(([u]) => u)).not.toContain('/api/fs/upload/complete');
  });

  it('a file that is there already is not sent again', async () => {
    const { f, calls } = server({ '/api/fs/upload/init': answer(200, { status: 'already_there', path: '/p' }) });
    const back = await worker(f).receiveShare(share([fakeFile('same.jpg', 10)]));
    expect(back.url).toBe('/?shared=1&failed=0');
    expect(calls.some(([u]) => u.includes('/chunk'))).toBe(false);
  });

  it('an older NAS, an empty file or a shared note take the whole-file route; signed out asks to sign in', async () => {
    const old = server({ '/api/fs/phone-uploads': answer(404) });
    await worker(old.f).receiveShare(share([fakeFile('a.jpg', 3)]));
    expect(old.calls[1][0]).toBe('/api/fs/inbox?filename=a.jpg');

    const empty = server();
    await worker(empty.f).receiveShare(share([fakeFile('empty.txt', 0)]));
    expect(empty.calls[1][0]).toBe('/api/fs/inbox?filename=empty.txt');

    const out = server({ '/api/fs/phone-uploads': answer(401) });
    expect(await worker(out.f).receiveShare(share([fakeFile('a.jpg', 3)]))).toEqual({
      url: '/?shared=login',
      status: 303,
    });

    // a locked session (OS9-UI-15): asked to unlock, for the folder and for a file
    const locked = server({ '/api/fs/phone-uploads': answer(423) });
    expect((await worker(locked.f).receiveShare(share([fakeFile('a.jpg', 3)]))).url).toBe('/?shared=locked');
    const lockedLater = server({ '/api/fs/upload/init': answer(423) });
    expect((await worker(lockedLater.f).receiveShare(share([fakeFile('a.jpg', 3)]))).url).toBe('/?shared=locked');

    const note = server();
    const back = await worker(note.f).receiveShare(share([], { text: 'look at this' }));
    expect(back.url).toBe('/?shared=1&failed=0');
    expect(note.calls[1][0]).toBe('/api/fs/upload/init');
    expect(JSON.parse(note.calls[1][2].body).filename).toMatch(/^Shared note .*\.txt$/);
  });
});

describe('the share sheet and the page key (ADR 0025)', () => {
  const kept = (key) => ({
    open: async (name) => ({
      match: async (url) =>
        name === 'kiboto-page-key' && url === '/__kiboto_page_key' && key ? { text: async () => key } : null,
    }),
  });

  it('sends the page key the page kept for it with every call, reads included (step 2)', async () => {
    const { f, calls } = server();
    const back = await worker(f, undefined, kept('pk1')).receiveShare(share([fakeFile('a.jpg', 3)]));
    expect(back).toEqual({ url: '/?shared=1&failed=0', status: 303 });
    const writes = calls.filter(([, method]) => method !== 'GET');
    expect(writes.length).toBeGreaterThan(0);
    for (const [, , init] of writes) expect(init.headers['X-Kiboto-Page']).toBe('pk1');
    const reads = calls.filter(([, method]) => method === 'GET');
    expect(reads.map(([u]) => u)).toEqual(['/api/fs/phone-uploads']);
    expect(reads[0][2].headers['X-Kiboto-Page']).toBe('pk1');
  });

  it('a refused read of the Phone uploads folder asks for a sign-in', async () => {
    const refused = {
      ...answer(403, { error: 'page_key_missing' }),
      headers: { get: (h) => (h === 'X-Kiboto-Page-Refused' ? 'missing' : null) },
    };
    const { f } = server({ '/api/fs/phone-uploads': refused });
    const back = await worker(f, undefined, kept('')).receiveShare(share([fakeFile('a.jpg', 3)]));
    expect(back).toEqual({ url: '/?shared=login', status: 303 });
  });

  it('without a kept key it sends none, and a refusal for it asks for a sign-in', async () => {
    const refused = {
      ...answer(403, { error: 'page_key_missing' }),
      headers: { get: (h) => (h === 'X-Kiboto-Page-Refused' ? 'missing' : null) },
    };
    const { f, calls } = server({ '/api/fs/upload/init': refused });
    const back = await worker(f, undefined, kept('')).receiveShare(share([fakeFile('a.jpg', 3)]));
    expect(back).toEqual({ url: '/?shared=login', status: 303 });
    expect(calls.find(([u]) => u === '/api/fs/upload/init')[2].headers['X-Kiboto-Page']).toBeUndefined();
    const broken = {
      open: async () => {
        throw new Error('no cache storage');
      },
    };
    const plain = server();
    expect((await worker(plain.f, undefined, broken).receiveShare(share([fakeFile('b.jpg', 3)]))).url).toBe(
      '/?shared=1&failed=0'
    );
  });
});
