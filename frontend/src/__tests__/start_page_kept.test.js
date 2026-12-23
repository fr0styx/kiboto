// later-sw: the start page kept by the browser. The worker keeps the start page only while the server's
// answer says so (an administrator's switch), serves it at once only with every file it starts with in the
// cache, checks it behind it (a changed page replaces it and the page hears a new version waits), shows the
// clear offline page when the device is offline, never keeps API answers, and drops the copy when the switch
// is off, at sign-out (api.js) and with ?nosw (pwa.js).
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import fs from 'node:fs';

/** A Cache Storage in memory: caches by name, entries by path. */
function memoryCaches() {
  const all = new Map();
  const key = (r) => (typeof r === 'string' ? r : new URL(r.url).pathname);
  const store = {
    all,
    async open(name) {
      if (!all.has(name)) all.set(name, new Map());
      const c = all.get(name);
      return {
        match: async (r) => c.get(key(r))?.clone(),
        put: async (r, res) => void c.set(key(r), res),
        keys: async () => [...c.keys()].map((u) => ({ url: `http://x${u}` })),
        delete: async (r) => c.delete(key(r)),
        addAll: async () => {},
      };
    },
    delete: async (name) => all.delete(name),
    keys: async () => [...all.keys()],
  };
  return store;
}

function page(etag, keep = true, files = ['/assets/index-a1.js', '/assets/index-b2.css']) {
  const headers = { 'Content-Type': 'text/html', ETag: etag, 'Content-Security-Policy': "script-src 'self'" };
  if (keep) headers['X-Kiboto-Keep-Start'] = keep === true ? '1' : keep;
  const body = `<!doctype html><script type="module" src="${files[0]}"></script><link rel="stylesheet" href="${files[1]}">`;
  return new Response(body, { status: 200, headers });
}

function worker({ fetchImpl, online = true, store = memoryCaches() }) {
  const src = fs.readFileSync('frontend/public/sw.js', 'utf8');
  const listeners = {};
  const self = {
    addEventListener: (type, fn) => (listeners[type] = fn),
    navigator: { language: 'en', onLine: online },
    location: { origin: 'http://x' },
    registration: {},
    clients: { claim: async () => {} },
  };
  const api = new Function(
    'self',
    'fetch',
    'caches',
    `${src}; return { startPage, keepOrDrop, isStartPage, START_CACHE, SHELL_CACHE, state: () => startState };`
  )(self, fetchImpl, store);
  return { ...api, listeners, store, self };
}

function navEvent(url = 'http://x/') {
  const waits = [];
  const request = new Request(url, { headers: { 'accept-language': 'de-DE' } });
  return { request, waits, waitUntil: (p) => waits.push(p), preloadResponse: Promise.resolve(undefined) };
}

async function seedShell(w, files = ['/assets/index-a1.js', '/assets/index-b2.css']) {
  const shell = await w.store.open(w.SHELL_CACHE);
  for (const f of files) await shell.put(f, new Response('x'));
}

describe('the start page kept by the browser (later-sw)', () => {
  it('is kept only while the server says so, and the switch off drops it', async () => {
    const w = worker({ fetchImpl: vi.fn() });
    expect(await w.keepOrDrop(page('"v1"'))).toBe(false); // first copy: nothing newer
    expect(await (await w.store.open(w.START_CACHE)).match('/')).toBeTruthy();
    expect(await w.keepOrDrop(page('"v2"'))).toBe(true); // a changed page replaces it
    // the offline page and failed answers change nothing
    expect(await w.keepOrDrop(new Response('offline', { status: 200 }))).toBe(false);
    expect(w.store.all.has(w.START_CACHE)).toBe(true);
    expect(await w.keepOrDrop(page('"v2"', false))).toBe(false);
    expect(w.store.all.has(w.START_CACHE)).toBe(false);
  });

  it('opens at once from a whole kept copy and checks behind it', async () => {
    let answer;
    const fetchImpl = vi.fn(() => new Promise((res) => (answer = res)));
    const w = worker({ fetchImpl });
    await w.keepOrDrop(page('"v1"'));
    await seedShell(w);
    const ev = navEvent();
    const res = await w.startPage(ev, ev.request);
    expect(res.headers.get('ETag')).toBe('"v1"');
    expect(res.headers.get('Content-Security-Policy')).toBe("script-src 'self'"); // its own page's rules
    await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalled());
    answer(page('"v2"'));
    expect(await w.state()).toEqual({ kept: true, keep: true, reached: true, newer: true });
    expect((await (await w.store.open(w.START_CACHE)).match('/')).headers.get('ETag')).toBe('"v2"');
  });

  it('drops the kept copy behind it when the server says 0, as Kiboto does with the switch off', async () => {
    // With the switch off Kiboto answers X-Kiboto-Keep-Start: 0 under a new ETag, so the browser gets
    // the whole page (or a 304 it merges, which says 0 too), never its old copy's 1.
    let answer;
    const fetchImpl = vi.fn(() => new Promise((res) => (answer = res)));
    const w = worker({ fetchImpl });
    await w.keepOrDrop(page('"v1-keep"'));
    await seedShell(w);
    const ev = navEvent();
    const res = await w.startPage(ev, ev.request);
    expect(res.headers.get('ETag')).toBe('"v1-keep"'); // this visit still opens at once
    await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalled());
    answer(page('"v1"', '0'));
    expect(await w.state()).toEqual({ kept: true, keep: false, reached: true, newer: false });
    expect(w.store.all.has(w.START_CACHE)).toBe(false); // the next visit goes to Kiboto
    // and a page that says 0 is never kept in the first place
    expect(await w.keepOrDrop(page('"v1"', '0'))).toBe(false);
    expect(w.store.all.has(w.START_CACHE)).toBe(false);
  });

  it('says when Kiboto did not answer behind the kept copy', async () => {
    const w = worker({ fetchImpl: vi.fn(() => Promise.reject(new TypeError('Failed to fetch'))) });
    await w.keepOrDrop(page('"v1"'));
    await seedShell(w);
    const ev = navEvent();
    expect((await w.startPage(ev, ev.request)).headers.get('ETag')).toBe('"v1"');
    expect(await w.state()).toEqual({ kept: true, keep: true, reached: false, newer: false });
    expect(w.store.all.has(w.START_CACHE)).toBe(true); // a failed check never drops it
  });

  it('never shows a copy whose files are gone, nor one when the device is offline', async () => {
    const fetchImpl = vi.fn(async () => page('"v3"'));
    const w = worker({ fetchImpl });
    await w.keepOrDrop(page('"v1"'));
    await seedShell(w, ['/assets/index-a1.js']); // the stylesheet was pruned
    const ev = navEvent();
    const res = await w.startPage(ev, ev.request);
    expect(res.headers.get('ETag')).toBe('"v3"'); // from the server
    await Promise.all(ev.waits);
    expect(await w.state()).toEqual({ kept: false, keep: true, reached: true, newer: true });

    const off = worker({ fetchImpl: vi.fn(), online: false });
    await off.keepOrDrop(page('"v1"'));
    await seedShell(off);
    const ev2 = navEvent();
    const shown = await off.startPage(ev2, ev2.request);
    expect(await shown.text()).toContain('Kiboto ist nicht erreichbar');
    expect(off.store.all.has(off.START_CACHE)).toBe(true);
  });

  it('is only the start page: not the LCD, not ?nosw, never an API answer', async () => {
    const w = worker({ fetchImpl: vi.fn() });
    expect(w.isStartPage(new URL('http://x/'))).toBe(true);
    expect(w.isStartPage(new URL('http://x/index.html?shared=2'))).toBe(true);
    expect(w.isStartPage(new URL('http://x/?mode=lcd'))).toBe(false);
    expect(w.isStartPage(new URL('http://x/?nosw'))).toBe(false);
    expect(w.isStartPage(new URL('http://x/api/auth/me'))).toBe(false);
    // the fetch handler leaves API calls to the network: it answers nothing for them
    const respondWith = vi.fn();
    w.listeners.fetch({ request: new Request('http://x/api/auth/me'), respondWith });
    expect(respondWith).not.toHaveBeenCalled();
  });

  it('tells the page how its start went, forgets when asked, and rejects cross-origin messages', async () => {
    const w = worker({ fetchImpl: vi.fn() });
    await w.keepOrDrop(page('"v1"'));
    const posted = [];
    const waits = [];
    const source = { url: 'http://x/', postMessage: (m) => posted.push(m) };

    // cross-origin and missing-origin messages are ignored
    w.listeners.message({
      origin: 'https://evil.example',
      data: { type: 'kiboto:start?' },
      source: { url: 'https://evil.example/', postMessage: (m) => posted.push(m) },
      waitUntil: (p) => waits.push(p),
    });
    w.listeners.message({
      origin: 'https://evil.example',
      data: { type: 'kiboto:forget-start' },
      waitUntil: (p) => waits.push(p),
    });
    w.listeners.message({
      origin: 'http://x',
      data: { type: 'kiboto:start?' },
      source: { url: 'http://x.evil.example/', postMessage: (m) => posted.push(m) },
      waitUntil: (p) => waits.push(p),
    });
    await Promise.all(waits);
    expect(posted).toEqual([]);
    expect(w.store.all.has(w.START_CACHE)).toBe(true);

    // same-origin messages succeed
    w.listeners.message({
      origin: 'http://x',
      data: { type: 'kiboto:start?' },
      source,
      waitUntil: (p) => waits.push(p),
    });
    await Promise.all(waits);
    expect(posted).toEqual([{ type: 'kiboto:start', kept: false, keep: false, reached: true, newer: false }]);
    w.listeners.message({
      origin: 'http://x',
      data: { type: 'kiboto:forget-start' },
      source,
      waitUntil: (p) => waits.push(p),
    });
    await Promise.all(waits);
    expect(w.store.all.has(w.START_CACHE)).toBe(false);
  });

  it('aborts the background check fetch and clears its timer on timeout', async () => {
    vi.useFakeTimers();
    try {
      let seenSignal = null;
      const fetchImpl = vi.fn((_req, init) => {
        seenSignal = init?.signal || null;
        return new Promise(() => {});
      });
      const w = worker({ fetchImpl });
      await w.keepOrDrop(page('"v1"'));
      await seedShell(w);
      const ev = navEvent();
      await w.startPage(ev, ev.request);
      await vi.waitFor(() => expect(fetchImpl).toHaveBeenCalled());
      expect(seenSignal).toBeTruthy();
      expect(seenSignal.aborted).toBe(false);
      await vi.advanceTimersByTimeAsync(6000);
      expect(seenSignal.aborted).toBe(true);
      expect(await w.state()).toEqual({ kept: true, keep: true, reached: false, newer: false });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the page side (pwa.js)', () => {
  beforeEach(() => {
    vi.resetModules();
  });
  afterEach(() => {
    vi.doUnmock('../start-offline.js');
    vi.doUnmock('../stale-build.js');
  });

  it('?nosw unregisters the worker and drops what it kept, the page key kept', async () => {
    const { dropWorker, WORKER_CACHES } = await import('../pwa.js');
    const unregister = vi.fn(async () => true);
    const nav = { serviceWorker: { getRegistrations: async () => [{ unregister }] } };
    const store = { delete: vi.fn(async () => true) };
    expect(await dropWorker(nav, store)).toBe(1);
    expect(unregister).toHaveBeenCalled();
    expect(store.delete.mock.calls.map((c) => c[0])).toEqual(WORKER_CACHES);
    expect(WORKER_CACHES).not.toContain('kiboto-page-key');
  });

  it('shows the clear page when Kiboto did not answer, and the update offer when a newer page waits', async () => {
    const showUnreachable = vi.fn();
    const offerReload = vi.fn();
    vi.doMock('../start-offline.js', () => ({ showUnreachable }));
    vi.doMock('../stale-build.js', () => ({ offerReload }));
    const { onStartState } = await import('../pwa.js');
    expect(onStartState({ type: 'kiboto:start', kept: false, reached: false })).toBe(false);
    expect(onStartState({ type: 'other' })).toBe(false);
    expect(onStartState({ type: 'kiboto:start', kept: true, reached: false, newer: false })).toBe(true);
    await vi.waitFor(() => expect(showUnreachable).toHaveBeenCalled());
    expect(onStartState({ type: 'kiboto:start', kept: true, reached: true, newer: true })).toBe(true);
    await vi.waitFor(() => expect(offerReload).toHaveBeenCalled());
  });

  it('asks the worker only when one controls the page, and registers none with ?nosw', async () => {
    vi.doMock('../start-offline.js', () => ({ showUnreachable: vi.fn() }));
    const { askStartState, initPwa } = await import('../pwa.js');
    expect(askStartState({ serviceWorker: {} })).toBe(false);
    const postMessage = vi.fn();
    const sw = { controller: { postMessage }, addEventListener: vi.fn() };
    expect(askStartState({ serviceWorker: sw })).toBe(true);
    expect(postMessage).toHaveBeenCalledWith({ type: 'kiboto:start?' });

    const register = vi.fn(() => Promise.resolve());
    const getRegistrations = vi.fn(async () => []);
    const win = {
      navigator: { serviceWorker: { register, getRegistrations, addEventListener: vi.fn() } },
      location: { protocol: 'http:', search: '?nosw', pathname: '/', hash: '' },
      history: { replaceState: vi.fn() },
    };
    initPwa(/** @type {any} */ (win));
    expect(register).not.toHaveBeenCalled();
    expect(getRegistrations).toHaveBeenCalled();
    initPwa(/** @type {any} */ ({ ...win, location: { ...win.location, search: '' } }));
    expect(register).toHaveBeenCalledWith('/sw.js');
  });

  it('pre-warms start-offline on first load when keep is true, ignores cross-origin SW messages, and shows inline fallback if chunk fails', async () => {
    let loaded = 0;
    vi.doMock('../start-offline.js', () => {
      loaded += 1;
      return { showUnreachable: vi.fn() };
    });
    const { onStartState, askStartState } = await import('../pwa.js');
    // First load after enabling keep-start: kept is false, keep is true, reached is true -> pre-warm
    expect(onStartState({ type: 'kiboto:start', kept: false, keep: true, reached: true, newer: false })).toBe(true);
    await vi.waitFor(() => expect(loaded).toBe(1));
    // keep-start disabled -> no pre-warm
    expect(onStartState({ type: 'kiboto:start', kept: false, keep: false, reached: true, newer: false })).toBe(false);

    // askStartState rejects cross-origin messages
    let onMsg = null;
    const sw = {
      controller: { postMessage: vi.fn() },
      addEventListener: vi.fn((_ev, fn) => (onMsg = fn)),
    };
    const fakeWin = {
      location: { origin: 'http://x', reload: vi.fn() },
      document,
    };
    askStartState({ serviceWorker: sw }, /** @type {any} */ (fakeWin));
    onMsg({
      origin: 'https://evil.example',
      data: { type: 'kiboto:start', kept: true, keep: true, reached: false, newer: false },
    });
    await new Promise((r) => setTimeout(r, 0));
    expect(document.getElementById('kb-unreachable')).toBeNull();

    // Cold-cache fallback when start-offline chunk fails to load
    document.getElementById('kb-unreachable')?.remove();
    expect(
      onStartState(
        { type: 'kiboto:start', kept: true, keep: true, reached: false, newer: false },
        /** @type {any} */ (fakeWin),
        () => Promise.reject(new Error('chunk unavailable'))
      )
    ).toBe(true);
    await vi.waitFor(() => expect(document.getElementById('kb-unreachable')).not.toBeNull());
    const fallback = /** @type {HTMLElement} */ (document.getElementById('kb-unreachable'));
    expect(fallback.getAttribute('role')).toBe('alert');
    /** @type {HTMLButtonElement} */ (fallback.querySelector('button')).click();
    expect(fakeWin.location.reload).toHaveBeenCalled();
    fallback.remove();
  });

  it('notifies the service worker to forget the kept start page on logout', async () => {
    const postMessage = vi.fn();
    const origNav = globalThis.navigator;
    Object.defineProperty(globalThis, 'navigator', {
      configurable: true,
      value: { serviceWorker: { controller: { postMessage } } },
    });
    try {
      const { keepPageKeyForWorker } = await import('../api.js');
      const store = memoryCaches();
      await keepPageKeyForWorker('', store);
      expect(postMessage).toHaveBeenCalledWith({ type: 'kiboto:forget-start' });
    } finally {
      Object.defineProperty(globalThis, 'navigator', { configurable: true, value: origNav });
    }
  });
});

describe('"This Kiboto can’t be reached" (start-offline.js)', () => {
  it('shows once, tries again, and loads Kiboto as soon as it answers', async () => {
    vi.useFakeTimers();
    try {
      const { showUnreachable, answers, AGAIN_MS } = await import('../start-offline.js');
      const reload = vi.fn();
      const win = {
        document,
        location: { reload },
        setInterval: (fn, ms) => setInterval(fn, ms),
        clearInterval: (id) => clearInterval(id),
        addEventListener: vi.fn(),
      };
      let up = false;
      const check = vi.fn(async () => up);
      const shown = showUnreachable(win, check);
      expect(shown?.textContent).toContain('This Kiboto can’t be reached');
      expect(showUnreachable(win, check)).toBeNull();
      /** @type {HTMLButtonElement} */ (document.querySelector('.kb-unreach-retry')).click();
      await vi.waitFor(() =>
        expect(document.querySelector('.kb-unreach-state')?.textContent).toContain('Still no answer')
      );
      up = true;
      await vi.advanceTimersByTimeAsync(AGAIN_MS);
      expect(reload).toHaveBeenCalled();
      expect(await answers(async () => ({ status: 503 }))).toBe(true);
      expect(await answers(async () => Promise.reject(new Error('x')))).toBe(false);
      document.getElementById('kb-unreachable')?.remove();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('Settings › Updates: the switch (start-keep.js)', () => {
  beforeEach(() => {
    vi.resetModules();
  });

  it('is off unless turned on, saves, and hides for anyone the server does not show it to', async () => {
    const calls = [];
    vi.doMock('../api.js', () => ({
      api: {
        get: vi.fn(async () => ({ keep: false })),
        put: vi.fn(async (url, body) => (calls.push([url, body]), { keep: body.keep })),
      },
    }));
    const { renderStartKeep } = await import('../components/start-keep.js');
    const mount = document.createElement('div');
    mount.hidden = true;
    expect(await renderStartKeep(mount)).toBe(false);
    expect(mount.hidden).toBe(false);
    const box = /** @type {HTMLInputElement} */ (mount.querySelector('#start-keep-toggle'));
    expect(box.checked).toBe(false);
    expect(mount.textContent).toContain('?nosw');
    box.checked = true;
    box.dispatchEvent(new Event('change'));
    await vi.waitFor(() => expect(calls).toEqual([['/api/system/start-page', { keep: true }]]));
    await vi.waitFor(() => expect(mount.querySelector('#start-keep-note')?.textContent).toMatch(/^On:/));
    vi.doUnmock('../api.js');
  });

  it('stays hidden when the server refuses', async () => {
    vi.doMock('../api.js', () => ({ api: { get: vi.fn(async () => Promise.reject(new Error('403'))) } }));
    const { renderStartKeep } = await import('../components/start-keep.js');
    const mount = document.createElement('div');
    expect(await renderStartKeep(mount)).toBeNull();
    expect(mount.hidden).toBe(true);
    expect(await renderStartKeep(null)).toBeNull();
    vi.doUnmock('../api.js');
  });
});
