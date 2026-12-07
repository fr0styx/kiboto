// @vitest-environment jsdom
// ADR 0025 step 2: addresses the browser loads by itself are signed with the page key; a refused
// read asks the person to sign in again, as a refused change does.
import { describe, it, expect, vi, afterEach, beforeEach } from 'vitest';
import { api, auth, signedUrl, noteServerDate, SHORT_URL_SECS, URL_SIGN_PARAM } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { hmacSha256Hex, sha256 } from '../sha256.js';
import { thumbUrl, previewUrl } from '../components/viewer-kit.js';
import { originalUrl, editedDownloadUrl, imageUrl } from '../components/image-viewer/photo-api.js';
import { coverUrl } from '../components/photos-app/api.js';

const KEY = 'a1'.repeat(32);
const AT = 1767225000; // seconds; ten minutes before 2026-01-01 00:00 UTC
const json = (body, status = 200, headers = {}) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json', ...headers } });
const kv = (url) => new URL(url, window.location.href).searchParams.get(URL_SIGN_PARAM);

describe('SHA-256 and HMAC', () => {
  const hex = (u) => Array.from(u, (b) => b.toString(16).padStart(2, '0')).join('');
  it('match the published vectors', () => {
    const enc = (s) => new TextEncoder().encode(s);
    expect(hex(sha256(enc('')))).toBe('e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
    expect(hex(sha256(enc('abc')))).toBe('ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
    expect(hex(sha256(enc('a'.repeat(1000))))).toBe('41edece42d63e8d9bf515a9ba6932e1c20cbc9f5a5d134645adb5db1b9737ea3');
    // RFC 4231 test cases 2 and 6 (a key longer than a block)
    expect(hmacSha256Hex('Jefe', 'what do ya want for nothing?')).toBe(
      '5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843'
    );
    expect(hmacSha256Hex('\xaa'.repeat(131), 'Test Using Larger Than Block-Size Key - Hash Key First')).not.toBe('');
  });
});

describe('signed addresses', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(AT * 1000);
    noteServerDate(new Date(0).toUTCString(), 0); // no difference between the clocks
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    noteServerDate(new Date(0).toUTCString(), 0);
    auth.clearToken();
  });

  it('leave addresses alone while the page holds no key (a session from before, the LCD screen)', () => {
    expect(signedUrl('/api/fs/download?path=%2Fa')).toBe('/api/fs/download?path=%2Fa');
  });

  it('sign as the server checks (the vectors of tests/test_appsvm1_page_key_reads.py)', () => {
    auth.setToken('zks_s', { pageKey: KEY });
    const film = `/api/fs/download?path=${encodeURIComponent('/mnt/user/Film (1999).mkv')}`;
    expect(signedUrl(film, SHORT_URL_SECS)).toBe(`${film}&kv=1767225600.a01f74a02133dd2759a7a7070061351b`);
    // a picture: the decoded path, signed to the next half day so its address stays the same that long
    const pic = `/api/wallpapers/mine/${encodeURIComponent('Strand Café.jpg')}`;
    expect(signedUrl(pic)).toBe(`${pic}?kv=1767268800.3f9768f81b0b26829b65aa834f7b611e`);
    vi.setSystemTime((AT + 500) * 1000); // still the same half day
    expect(signedUrl(pic)).toBe(`${pic}?kv=1767268800.3f9768f81b0b26829b65aa834f7b611e`);
  });

  it('replace an old signature, keep the fragment and the origin given', () => {
    auth.setToken('zks_s', { pageKey: KEY });
    const once = signedUrl('/api/fs/download?path=%2Fa.pdf#page=1');
    expect(once).toMatch(/^\/api\/fs\/download\?path=%2Fa\.pdf&kv=\d+\.[0-9a-f]{32}#page=1$/);
    expect(signedUrl(once)).toBe(once);
    const abs = signedUrl(`${window.location.origin}/api/fs/download?path=%2Fa`);
    expect(abs.startsWith(`${window.location.origin}/api/fs/download?path=%2Fa&kv=`)).toBe(true);
  });

  it("only for this server's own /api addresses", () => {
    auth.setToken('zks_s', { pageKey: KEY });
    for (const url of ['https://elsewhere.example/api/x', '/img/icon.png', 'blob:abc', '', 'http://[bad']) {
      expect(signedUrl(url)).toBe(url);
    }
    expect(signedUrl(null)).toBe(null);
  });

  it("follow the server's clock, from the Date of its answers", async () => {
    auth.setToken('zks_s', { pageKey: KEY });
    vi.spyOn(window, 'fetch').mockResolvedValue(
      json({ ok: true }, 200, { Date: new Date((AT + 7200) * 1000).toUTCString() })
    );
    await api.get('/api/things');
    expect(kv(signedUrl('/api/x', SHORT_URL_SECS))).toMatch(new RegExp(`^${AT + 7200 + SHORT_URL_SECS}\\.`));
  });

  it("the viewers' and Photos' picture addresses come signed", () => {
    auth.setToken('zks_s', { pageKey: KEY });
    for (const url of [
      thumbUrl('/mnt/a.jpg', 5),
      previewUrl('/mnt/a.jpg'),
      originalUrl('/mnt/a.jpg'),
      imageUrl({ path: '/mnt/a.jpg' }, 'screen'),
      coverUrl(7),
    ])
      expect(kv(url)).toMatch(/^\d+\.[0-9a-f]{32}$/);
    // a download of the edited picture signs its whole address, &download=1 included
    const dl = editedDownloadUrl({ path: '/mnt/a.jpg' });
    expect(dl).toMatch(/&edited=1&download=1&kv=\d+\.[0-9a-f]{32}$/);
  });
});

describe('a refused read', () => {
  afterEach(() => {
    vi.restoreAllMocks();
    auth.clearToken();
  });

  it('opens the sign-in screen and is not sent again', async () => {
    auth.setToken('zks_session', { pageKey: 'gone' });
    const spy = vi.spyOn(window, 'fetch').mockResolvedValue(json({ error: 'page_key_missing', detail: 'x' }, 403));
    const asked = vi.fn();
    const off = KibotoEventBus.on('auth:required', asked);
    const err = await api.get('/api/auth/me').catch((e) => e);
    if (typeof off === 'function') off();
    expect(err.status).toBe(401);
    expect(asked.mock.calls[0][0]).toEqual({ url: '/api/auth/me' });
    expect(spy).toHaveBeenCalledTimes(1);
    expect(auth.getPageKey()).toBe('');
    expect(document.documentElement.classList.contains('auth-required')).toBe(true);
  });
});
