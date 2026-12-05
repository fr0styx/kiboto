// OS9-UI-22: the installed app's worker refreshes icons and the manifest, and its cache of hashed
// /assets/ files stops growing.
import { describe, it, expect, vi } from 'vitest';
import fs from 'node:fs';

class FakeCache {
  constructor() {
    /** @type {Map<string, any>} */
    this.map = new Map();
  }
  async match(req) {
    return this.map.get(req.url);
  }
  async put(req, res) {
    this.map.set(req.url, res);
  }
  async keys() {
    return [...this.map.keys()].map((url) => ({ url }));
  }
  async delete(req) {
    return this.map.delete(req.url);
  }
}

function worker(fetchImpl) {
  const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
  const cache = new FakeCache();
  const caches = { open: async () => cache };
  const self = { addEventListener() {}, location: { origin: 'http://x' } };
  const api = new Function('self', 'fetch', 'caches', `${src}; return { fromShellCache, dropOldAssets };`)(
    self,
    fetchImpl,
    caches
  );
  return { ...api, cache };
}

const res = (body) => ({
  ok: true,
  body,
  clone() {
    return this;
  },
});

describe('the worker’s cache', () => {
  it('serves a cached icon at once and refreshes it for next time', async () => {
    const fetchImpl = vi.fn(async () => res('new'));
    const sw = worker(fetchImpl);
    sw.cache.map.set('http://x/img/icon-192.png', res('old'));
    const got = await sw.fromShellCache({ url: 'http://x/img/icon-192.png' }, '/img/icon-192.png');
    expect(got.body).toBe('old');
    await vi.waitFor(() => expect(sw.cache.map.get('http://x/img/icon-192.png').body).toBe('new'));
  });

  it('keeps a hashed asset cached without asking again, and drops the oldest beyond the limit', async () => {
    const fetchImpl = vi.fn(async () => res('a'));
    const sw = worker(fetchImpl);
    sw.cache.map.set('http://x/assets/a-1.js', res('kept'));
    expect((await sw.fromShellCache({ url: 'http://x/assets/a-1.js' }, '/assets/a-1.js')).body).toBe('kept');
    expect(fetchImpl).not.toHaveBeenCalled();
    for (let i = 2; i <= 5; i++) sw.cache.map.set(`http://x/assets/a-${i}.js`, res(i));
    sw.cache.map.set('http://x/manifest.json', res('m'));
    await sw.dropOldAssets(sw.cache, 2);
    expect([...sw.cache.map.keys()]).toEqual([
      'http://x/assets/a-4.js',
      'http://x/assets/a-5.js',
      'http://x/manifest.json',
    ]);
    const fresh = await sw.fromShellCache({ url: 'http://x/assets/new.js' }, '/assets/new.js');
    expect(fresh.body).toBe('a');
    expect(sw.cache.map.has('http://x/assets/new.js')).toBe(true);
  });
});
