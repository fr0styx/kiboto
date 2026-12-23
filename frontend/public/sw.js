/* Kiboto service worker (M1): makes the app installable, shows an offline notice,
 * and receives files from the phone's share sheet into the person's "Phone uploads" folder.
 * It never caches API responses or files. When an administrator turns it on (later-sw), it also keeps
 * the start page, which is the same for everyone, so Kiboto opens at once. */
// The page shown when Kiboto doesn't answer, in the browser's language (COMP-02): it tries again
// every few seconds and when the device comes back online, and opens Kiboto as soon as it answers.
const OFFLINE_TEXT = {
  en: [
    'Kiboto is not reachable',
    'Check that this device is on your home network, or connected through Tailscale. Kiboto opens again by itself as soon as it answers.',
    'Try again',
  ],
  de: [
    'Kiboto ist nicht erreichbar',
    'Prüfen Sie, ob dieses Gerät im Heimnetz oder über Tailscale verbunden ist. Kiboto öffnet sich von selbst wieder, sobald es antwortet.',
    'Erneut versuchen',
  ],
  fr: [
    'Kiboto est injoignable',
    "Vérifiez que cet appareil est sur votre réseau domestique ou connecté via Tailscale. Kiboto se rouvre tout seul dès qu'il répond.",
    'Réessayer',
  ],
  es: [
    'No se puede conectar con Kiboto',
    'Comprueba que este dispositivo está en tu red de casa o conectado por Tailscale. Kiboto se abrirá solo en cuanto responda.',
    'Reintentar',
  ],
  zh: ['无法连接 Kiboto', '请确认此设备在你的家庭网络中，或已通过 Tailscale 连接。Kiboto 一有响应就会自动重新打开。', '重试'],
};
const MARK =
  '<svg aria-hidden="true" viewBox="6 6 52 52" width="56" height="56"><path fill-rule="evenodd" fill="currentColor" d="M19 6H45A13 13 0 0 1 58 19V37.5A2.5 2.5 0 0 1 55.5 40H8.5A2.5 2.5 0 0 1 6 37.5V19A13 13 0 0 1 19 6ZM8.5 42.5H55.5A2.5 2.5 0 0 1 58 45V45A13 13 0 0 1 45 58H19A13 13 0 0 1 6 45V45A2.5 2.5 0 0 1 8.5 42.5ZM19 13H45A6.5 6.5 0 0 1 51.5 19.5V27A6.5 6.5 0 0 1 45 33.5H19A6.5 6.5 0 0 1 12.5 27V19.5A6.5 6.5 0 0 1 19 13ZM46.05 50.25A3.2 3.2 0 1 0 52.45 50.25A3.2 3.2 0 1 0 46.05 50.25ZM24.75 17.75A3.25 3.25 0 0 1 28 21V25.5A3.25 3.25 0 0 1 21.5 25.5V21A3.25 3.25 0 0 1 24.75 17.75ZM39.25 17.75A3.25 3.25 0 0 1 42.5 21V25.5A3.25 3.25 0 0 1 36 25.5V21A3.25 3.25 0 0 1 39.25 17.75Z"/></svg>';

/** The offline page for an Accept-Language header (or a language tag): English when none is known. */
function offlinePage(languages) {
  const wanted = String(languages || '')
    .split(',')
    .map((part) => part.trim().slice(0, 2).toLowerCase());
  const lang = wanted.find((code) => OFFLINE_TEXT[code]) || 'en';
  const [title, body, retry] = OFFLINE_TEXT[lang];
  return (
    `<!doctype html><html lang="${lang}"><head><meta charset="utf-8">` +
    '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><meta name="color-scheme" content="dark light">' +
    `<title>${title}</title><style>` +
    ':root{--bg:#0a0a0a;--ink:#e8eef0;--muted:#9fb0b4;--brand:#2fbfae;--on-brand:#04201d}' +
    '@media (prefers-color-scheme: light){:root{--bg:#f7fbfa;--ink:#152220;--muted:#4b5956;--brand:#0e7f71;--on-brand:#fff}}' +
    'body{margin:0;min-height:100dvh;box-sizing:border-box;padding:env(safe-area-inset-top,0px) env(safe-area-inset-right,0px) env(safe-area-inset-bottom,0px) env(safe-area-inset-left,0px);display:grid;place-items:center;background:var(--bg);color:var(--ink);' +
    'font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}' +
    'main{max-width:30rem;padding:24px;text-align:center}svg{color:var(--brand)}' +
    'h1{font-size:1.4rem;margin:16px 0 8px}p{color:var(--muted);margin:0 0 24px}' +
    'button{font:inherit;font-weight:600;padding:10px 22px;min-height:44px;border-radius:10px;border:0;' +
    'background:var(--brand);color:var(--on-brand);cursor:pointer}button:focus-visible{outline:3px solid var(--ink);outline-offset:3px}' +
    `</style></head><body><main>${MARK}<h1>${title}</h1><p>${body}</p>` +
    `<button id="retry" type="button">${retry}</button></main><script>` +
    "const again=()=>fetch('/',{method:'HEAD',cache:'no-store'}).then((r)=>{if(r.ok)location.reload();}).catch(()=>{});" +
    "document.getElementById('retry').addEventListener('click',again);addEventListener('online',again);setInterval(again,5000);" +
    '</script></body></html>'
  );
}

const SHELL_CACHE = 'kiboto-shell-v1';
const SHELL_PRECACHE = ['/manifest.json', '/img/icon-192.png', '/zi-sprite.svg'];
// hashed /assets/ files of every release piled up in the cache, and a phone that evicts the site drops
// the worker with it (push, the share sheet): the oldest go once there are more (OS9-UI-22)
const ASSETS_KEPT = 300;
const WALLPAPERS_KEPT = 6;
const NAV_TIMEOUT_MS = 6000;
const PRUNE_EVERY_MS = 30 * 1000;
const PRUNE_EVERY_PUTS = 20;
let _lastPruneAt = Date.now();
let _putsSincePrune = 0;
let _pruneInFlight = null;

function isImmutableStaticAsset(pathname) {
  return (
    pathname.startsWith('/assets/') ||
    pathname.startsWith('/img/') ||
    pathname === '/manifest.json' ||
    pathname === '/zi-sprite.svg'
  );
}

function isBundledWallpaper(pathname) {
  return pathname.startsWith('/wallpapers/');
}

async function dropOldWallpapers(cache, keep = WALLPAPERS_KEPT) {
  const items = (await cache.keys()).filter((r) => new URL(r.url).pathname.startsWith('/wallpapers/'));
  await Promise.all(items.slice(0, Math.max(0, items.length - keep)).map((r) => cache.delete(r)));
}

/** Cache-first bundled wallpapers with a bounded LRU cap so multi-MB backgrounds stay fast without bloating storage. */
async function fromWallpaperCache(req) {
  const cache = await caches.open(SHELL_CACHE);
  const hit = await cache.match(req);
  if (hit) {
    // refresh LRU position by re-inserting at the tail of cache.keys()
    cache
      .delete(req)
      .then(() => cache.put(req, hit.clone()))
      .catch(() => {});
    return hit;
  }
  const res = await fetch(req);
  if (res && res.ok) {
    await cache.put(req, res.clone()).catch(() => {});
    await dropOldWallpapers(cache).catch(() => {});
  }
  return res;
}

/** Icons, the sprite, and the manifest change without a new address: served from cache, then refreshed. */
function revalidates(pathname) {
  return pathname.startsWith('/img/') || pathname === '/manifest.json' || pathname === '/zi-sprite.svg';
}

async function dropOldAssets(cache, keep = ASSETS_KEPT) {
  const assets = (await cache.keys()).filter((r) => new URL(r.url).pathname.startsWith('/assets/'));
  await Promise.all(assets.slice(0, Math.max(0, assets.length - keep)).map((r) => cache.delete(r)));
}

/** Debounced cache pruning: at most once per 30 s or every 20 asset puts (plus once on activate), never concurrent. */
async function maybeDropOldAssets(cache, now = Date.now()) {
  _putsSincePrune += 1;
  if (_pruneInFlight) return false;
  if (_putsSincePrune < PRUNE_EVERY_PUTS && now - _lastPruneAt < PRUNE_EVERY_MS) return false;
  _putsSincePrune = 0;
  _lastPruneAt = now;
  _pruneInFlight = dropOldAssets(cache).finally(() => {
    _pruneInFlight = null;
  });
  await _pruneInFlight;
  return true;
}

/** The cached copy at once when there is one; the network's copy replaces it for next time. */
async function fromShellCache(event, req, pathname) {
  const cache = await caches.open(SHELL_CACHE);
  const hit = await cache.match(req);
  if (hit && !revalidates(pathname)) return hit;
  const fresh = fetch(req).then(async (res) => {
    if (res && res.ok) {
      await cache.put(req, res.clone()).catch(() => {});
      if (pathname.startsWith('/assets/')) await maybeDropOldAssets(cache).catch(() => {});
    }
    return res;
  });
  if (hit) {
    const bg = fresh.catch(() => {}); // offline: the cached copy stands
    if (event && event.waitUntil) event.waitUntil(bg);
    return hit;
  }
  return fresh;
}

/** Navigation with Navigation Preload raced against a 6 s timeout before falling back to the offline page. */
async function navigateWithTimeout(event, req, timeoutMs = NAV_TIMEOUT_MS) {
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  let onReqAbort = null;
  if (ctrl && req && req.signal) {
    if (req.signal.aborted) ctrl.abort();
    else {
      onReqAbort = () => ctrl.abort();
      req.signal.addEventListener('abort', onReqAbort, { once: true });
    }
  }
  let timer = null;
  const timedOut = new Promise((_, reject) => {
    timer = setTimeout(() => {
      if (ctrl) ctrl.abort();
      reject(new Error('navigation timeout'));
    }, timeoutMs);
  });
  try {
    if (event && event.preloadResponse) {
      try {
        const preloaded = await Promise.race([event.preloadResponse, timedOut]);
        if (preloaded) return preloaded;
      } catch (e) {
        if (ctrl && ctrl.signal.aborted) throw e;
        /* preload unavailable: fall through to fetch */
      }
    }
    if (ctrl && ctrl.signal.aborted) throw new Error('navigation aborted');
    return await Promise.race([fetch(req, ctrl ? { signal: ctrl.signal } : undefined), timedOut]);
  } catch (e) {
    return new Response(offlinePage(req.headers.get('accept-language') || self.navigator?.language), {
      headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
    });
  } finally {
    if (timer) clearTimeout(timer);
    if (onReqAbort && req && req.signal) req.signal.removeEventListener('abort', onReqAbort);
  }
}

// The start page kept for an instant open (later-sw), only while the server's answer says 1 in KEEP_HEADER
// (an administrator's switch, off unless turned on): with 0 or none the copy goes, so the switch is the kill
// switch (the switch is in the page's ETag too, so a browser never merges a 304 into a copy that says 1). Only the page itself is kept here; its scripts, styles and words are the hashed files above.
// It is served only when every file it starts with is in the cache too, so a copy older than the
// server's files is never shown; the page is fetched again behind it each time, a changed one replaces
// it, and the page then hears that a new version waits (Kiboto's "Kiboto was updated" offer). A device
// that says it is offline gets the clear page above at once. Dropped on sign-out (the page asks), when a
// new worker takes over (activate) and with ?nosw.
const START_CACHE = 'kiboto-start-v1';
const START_URL = '/';
const KEEP_HEADER = 'X-Kiboto-Keep-Start';
let startState = null; // the last start page's check behind the kept copy: { kept, reached, newer }

/** The start page as a browser opens it: not the LCD's own, not with the kill switch. */
function isStartPage(url) {
  return (
    (url.pathname === '/' || url.pathname === '/index.html') &&
    !url.searchParams.has('mode') &&
    !url.searchParams.has('nosw')
  );
}

/** Keeps a fresh start page when the server says to, else drops the kept one; true when it changed. */
async function keepOrDrop(res) {
  if (!res || !res.ok || res.redirected || !res.headers.get('ETag')) return false; // not the server's page
  if (res.headers.get(KEEP_HEADER) !== '1') {
    await caches.delete(START_CACHE);
    return false;
  }
  const cache = await caches.open(START_CACHE);
  const old = await cache.match(START_URL);
  await cache.put(START_URL, res);
  return Boolean(old && old.headers.get('ETag') !== res.headers.get('ETag'));
}

/** Whether every script and style the kept page starts with is in the shell cache. */
async function shellComplete(kept) {
  const html = await kept.clone().text();
  const files = [...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((m) => m[1]);
  if (!files.length) return false;
  const cache = await caches.open(SHELL_CACHE);
  const found = await Promise.all(files.map((f) => cache.match(f)));
  return found.every(Boolean);
}

function offlineAnswer(req) {
  return new Response(offlinePage(req.headers.get('accept-language') || self.navigator?.language), {
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
  });
}

function willKeepStart(res) {
  return Boolean(res && res.ok && !res.redirected && res.headers.get('ETag') && res.headers.get(KEEP_HEADER) === '1');
}

/** The start page: the kept copy at once when there is a whole one, checked behind it; else as before. */
async function startPage(event, req) {
  const kept = await caches
    .open(START_CACHE)
    .then((c) => c.match(START_URL))
    .catch(() => null);
  if (kept && self.navigator && self.navigator.onLine === false) return offlineAnswer(req);
  if (!kept || !(await shellComplete(kept).catch(() => false))) {
    const res = await navigateWithTimeout(event, req);
    const copy = res.clone();
    const keep = willKeepStart(res);
    const done = keepOrDrop(copy)
      .then((newer) => ({ ok: true, newer }))
      .catch(() => ({ ok: false, newer: false }));
    startState = done.then(({ ok, newer }) => ({
      kept: false,
      keep: ok && keep,
      reached: Boolean(res.headers.get('ETag')),
      newer,
    }));
    if (event.waitUntil) event.waitUntil(done);
    return res;
  }
  const ctrl = typeof AbortController === 'function' ? new AbortController() : null;
  let timer = null;
  const preload = Promise.resolve(event.preloadResponse).catch(() => null);
  const fresh = preload.then(
    (r) => r || fetch(req, ctrl ? { cache: 'no-cache', signal: ctrl.signal } : { cache: 'no-cache' })
  );
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      if (ctrl) ctrl.abort();
      reject(new Error('timeout'));
    }, NAV_TIMEOUT_MS);
  });
  startState = Promise.race([fresh, timeout])
    .then(
      async (res) => {
        const keep = willKeepStart(res);
        let newer = false;
        let ok = true;
        try {
          newer = await keepOrDrop(res);
        } catch {
          ok = false;
        }
        return { kept: true, keep: ok && keep, reached: Boolean(res && res.ok), newer };
      },
      () => ({ kept: true, keep: true, reached: false, newer: false })
    )
    .finally(() => {
      if (timer) clearTimeout(timer);
    });
  if (event.waitUntil) event.waitUntil(startState);
  return kept;
}

// The page asks how its start went (pwa.js): kept, keep, reached, and whether a newer page waits.
self.addEventListener('message', (event) => {
  if (event.origin !== self.location.origin) return;
  const srcUrl = event.source && typeof event.source.url === 'string' ? event.source.url : '';
  if (srcUrl && srcUrl !== self.location.origin && !srcUrl.startsWith(`${self.location.origin}/`)) return;
  const d = event.data || {};
  if (d.type === 'kiboto:start?' && event.source) {
    const state = Promise.resolve(startState || { kept: false, keep: false, reached: true, newer: false });
    event.waitUntil(state.then((s) => event.source.postMessage({ type: 'kiboto:start', ...s })));
  } else if (d.type === 'kiboto:forget-start') {
    startState = null;
    event.waitUntil(caches.delete(START_CACHE));
  }
});

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL_CACHE)
      .then((cache) => cache.addAll(SHELL_PRECACHE).catch(() => {}))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== SHELL_CACHE && k !== PAGE_KEY_CACHE).map((k) => caches.delete(k)))
      )
      .then(() => caches.open(SHELL_CACHE).then((cache) => dropOldAssets(cache)))
      .then(() => self.registration?.navigationPreload?.enable?.())
      .catch(() => {})
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (req.method === 'POST' && url.pathname === '/share-target') {
    event.respondWith(receiveShare(req));
    return;
  }
  if (req.method === 'GET' && isImmutableStaticAsset(url.pathname)) {
    event.respondWith(fromShellCache(event, req, url.pathname));
    return;
  }
  if (req.method === 'GET' && isBundledWallpaper(url.pathname)) {
    event.respondWith(fromWallpaperCache(req));
    return;
  }
  if (req.mode === 'navigate') {
    if (event.waitUntil) event.waitUntil(checkIn().catch(() => 0)); // the app opens: anything waiting?
    event.respondWith(isStartPage(url) && req.method === 'GET' ? startPage(event, req) : navigateWithTimeout(event, req));
  }
});

// Shared files go where the web uploader puts a phone's photos (ADR 0023, F19): the person's
// "Phone uploads" folder, in 4 MB pieces through the resumable upload sessions, each piece with its
// SHA-256 and sent again after a network blip. When the folder can't be had (an older NAS), or for
// an empty file, the file goes whole to POST /api/fs/inbox, which lands in Phone uploads too.
const PIECE = 4 * 1024 * 1024;
const PIECE_TRIES = 3;
// The page key (ADR 0025): the sign-in cookie alone changes nothing. Kiboto's page keeps a copy in
// this origin's cache storage, where this worker reads it; a program at another port can't.
const PAGE_KEY_CACHE = 'kiboto-page-key';
const PAGE_KEY_URL = '/__kiboto_page_key';
let keyHeaders = {};

async function readPageKey() {
  try {
    const store = self.caches && (await self.caches.open(PAGE_KEY_CACHE));
    const res = store && (await store.match(PAGE_KEY_URL));
    const key = res ? (await res.text()).trim() : '';
    return key ? { 'X-Kiboto-Page': key } : {};
  } catch (e) {
    return {};
  }
}

function post(url, body, type, more = {}) {
  const headers = { 'Content-Type': type, ...keyHeaders, ...more };
  return fetch(url, { method: 'POST', body, credentials: 'same-origin', headers });
}

function postJson(url, data, more = {}) {
  return post(url, JSON.stringify(data), 'application/json', more);
}

/** Where to send the person when the NAS refused them: signed out (401) or a locked session (423,
 * OS9-UI-15: the files were counted as failed and lost); '' otherwise. */
function refusedTo(res) {
  if (!res) return '';
  if (res.status === 401) return '/?shared=login';
  if (res.status === 403 && res.headers && res.headers.get('X-Kiboto-Page-Refused')) return '/?shared=login';
  return res.status === 423 ? '/?shared=locked' : '';
}

/** The person's Phone uploads folder ('' when the NAS has none), or the 401/423 answer to pass on. */
async function phoneFolder() {
  const res = await fetch('/api/fs/phone-uploads', { credentials: 'same-origin', headers: keyHeaders }).catch(() => null);
  if (refusedTo(res)) return res;
  if (!res || !res.ok) return '';
  const body = await res.json().catch(() => ({}));
  return typeof body.path === 'string' ? body.path : '';
}

async function pieceSha(blob) {
  const subtle = self.crypto && self.crypto.subtle;
  if (!subtle) return '';
  const sum = await subtle.digest('SHA-256', await blob.arrayBuffer());
  return Array.from(new Uint8Array(sum), (b) => b.toString(16).padStart(2, '0')).join('');
}

async function sendPiece(id, index, blob) {
  const headers = { 'Content-Type': 'application/octet-stream', ...keyHeaders };
  const sha = await pieceSha(blob);
  if (sha) headers['X-Chunk-SHA256'] = sha;
  const url = `/api/fs/upload/chunk?upload_id=${encodeURIComponent(id)}&chunk_index=${index}`;
  let res = null;
  for (let tries = 0; tries < PIECE_TRIES; tries++) {
    res = await fetch(url, { method: 'POST', body: blob, credentials: 'same-origin', headers }).catch(() => null);
    if (res && (res.ok || (res.status < 500 && res.status !== 422))) return res; // 422: arrived damaged
  }
  return res;
}

/** One file through an upload session into `folder`; the last answer (ok, or what refused it). */
async function sendInPieces(folder, name, body) {
  const total = Math.max(1, Math.ceil(body.size / PIECE));
  const started = await postJson('/api/fs/upload/init', {
    path: folder,
    filename: name,
    total_size: body.size,
    chunk_size: PIECE,
    total_chunks: total,
    on_conflict: 'keep_both',
    last_modified: body.lastModified || undefined,
  });
  if (!started.ok) return started;
  const init = await started.clone().json().catch(() => ({}));
  if (init.status === 'already_there' || !init.upload_id) return started;
  for (let i = 0; i < total; i++) {
    const res = await sendPiece(init.upload_id, i, body.slice(i * PIECE, Math.min(body.size, (i + 1) * PIECE)));
    if (!res || !res.ok) {
      const gone = `/api/fs/upload/${encodeURIComponent(init.upload_id)}`;
      fetch(gone, { method: 'DELETE', credentials: 'same-origin', headers: keyHeaders }).catch(() => {}); // its pieces and quota go
      return res;
    }
  }
  // scanned as "files shared from a phone", as the whole-file route is (MALWARE_SCAN.md)
  return postJson('/api/fs/upload/complete', { upload_id: init.upload_id }, { 'X-Kiboto-Source': 'share' });
}

async function upload(folder, name, body, type) {
  if (folder && body.size > 0) return sendInPieces(folder, name, body);
  return post(`/api/fs/inbox?filename=${encodeURIComponent(name)}`, body, type || 'application/octet-stream');
}

async function receiveShare(request) {
  let form;
  try {
    form = await request.formData();
  } catch (e) {
    return Response.redirect('/?shared=error', 303);
  }
  const files = form.getAll('files').filter((f) => f && typeof f === 'object' && f.name);
  const text = ['title', 'text', 'url'].map((k) => form.get(k)).filter(Boolean).join('\n');
  let saved = 0;
  let failed = 0;
  const items = files.map((f) => [f.name, f, f.type]);
  if (!items.length && text) {
    const stamp = new Date().toISOString().slice(0, 19).replace(/[T:]/g, '-');
    items.push([`Shared note ${stamp}.txt`, new Blob([text], { type: 'text/plain' }), 'text/plain']);
  }
  keyHeaders = await readPageKey();
  const folder = items.length ? await phoneFolder() : '';
  if (folder && typeof folder !== 'string') return Response.redirect(refusedTo(folder), 303);
  for (const [name, body, type] of items) {
    const res = await upload(folder, name, body, type).catch(() => null);
    if (refusedTo(res)) return Response.redirect(refusedTo(res), 303);
    if (res && res.ok) saved += 1;
    else failed += 1;
  }
  return Response.redirect(`/?shared=${saved}&failed=${failed}`, 303);
}

function showPush(msg) {
  return self.registration.showNotification(msg.title || 'Kiboto', {
    body: msg.body || '',
    icon: '/img/icon-192.png',
    badge: '/img/icon-192.png',
    tag: msg.tag || msg.id || undefined,
    requireInteraction: msg.level === 'critical',
    data: { url: msg.url || '/' },
  });
}

// Pushes this phone's push service did not take wait on the NAS (notifcv-b): the app checks in when
// it opens (at most once a minute) and after every push, and shows what waited.
const CHECK_IN_EVERY = 60 * 1000;
let lastCheckIn = 0;

/** The id the NAS gives this device: the first 16 hex digits of its push address's SHA-256. */
async function deviceId(endpoint) {
  const sum = await self.crypto.subtle.digest('SHA-256', new TextEncoder().encode(endpoint));
  return Array.from(new Uint8Array(sum), (b) => b.toString(16).padStart(2, '0'))
    .join('')
    .slice(0, 16);
}

/** Asks the NAS for what waits for this device and shows it; how many there were. */
async function checkIn(force = false, now = Date.now()) {
  if (!force && now - lastCheckIn < CHECK_IN_EVERY) return 0;
  lastCheckIn = now;
  const manager = self.registration && self.registration.pushManager;
  const sub = manager ? await manager.getSubscription().catch(() => null) : null;
  if (!sub || !self.crypto || !self.crypto.subtle) return 0;
  keyHeaders = await readPageKey();
  const res = await postJson('/api/push/check-in', { device: await deviceId(sub.endpoint) }).catch(() => null);
  if (!res || !res.ok) return 0;
  const body = await res.json().catch(() => ({}));
  const waiting = Array.isArray(body.messages) ? body.messages : [];
  for (const msg of waiting) await showPush(msg);
  return waiting.length;
}

// Alerts from the NAS (M1): the server encrypts them for this browser
self.addEventListener('push', (event) => {
  let msg;
  try {
    msg = event.data ? event.data.json() : {};
  } catch (e) {
    msg = { title: 'Kiboto', body: event.data ? event.data.text() : '' };
  }
  event.waitUntil(showPush(msg).then(() => checkIn(true).catch(() => 0)));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((wins) => {
      const open = wins.find((w) => new URL(w.url).origin === self.location.origin);
      if (!open) return self.clients.openWindow(url);
      // the page that is open shows where the notification leads (a reminder: Calendar on its day)
      open.postMessage({ type: 'kiboto:open', url });
      return open.focus();
    })
  );
});
