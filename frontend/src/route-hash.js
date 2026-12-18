/**
 * Tier-1-only (sessionStorage) per-window hash mirroring.
 * Loaded lazily by mirroring windows (Settings, App Center) so mirror/clear logic stays off the first-load bundle.
 */

const TAB_SESSION_KEY = 'kiboto_tab_session_v3'; // gitleaks:allow
const MIRROR_KEY = 'kiboto_mirrored_hashes_v1'; // gitleaks:allow
const WIN_PREFIX = { management: '#/settings', containers: '#/apps', fm: '#/files' };

function tabStore() {
  try {
    return globalThis.sessionStorage || null;
  } catch {
    return null;
  }
}

function readSessionObj(s) {
  try {
    const raw = s?.getItem(TAB_SESSION_KEY);
    const obj = raw ? JSON.parse(raw) : null;
    return obj && typeof obj === 'object' ? obj : null;
  } catch {
    return null;
  }
}

/** Per-window mirrored hashes kept strictly in Tier-1 sessionStorage (never localStorage). */
export function getMirroredHashes() {
  const s = tabStore();
  if (!s) return {};
  const sess = readSessionObj(s);
  let src = sess?.mirroredHashes;
  if (!src || typeof src !== 'object') {
    try {
      src = JSON.parse(s.getItem(MIRROR_KEY) || 'null');
    } catch {
      src = null;
    }
  }
  /** @type {Record<string, string>} */
  const out = {};
  if (src && typeof src === 'object') {
    for (const [k, v] of Object.entries(src)) if (typeof v === 'string' && v) out[k] = v;
  }
  return out;
}

function writeMirroredHashes(map) {
  const s = tabStore();
  if (!s) return;
  try {
    const sess = readSessionObj(s);
    if (sess) {
      sess.mirroredHashes = map;
      s.setItem(TAB_SESSION_KEY, JSON.stringify(sess));
      s.removeItem(MIRROR_KEY);
    } else if (Object.keys(map).length) {
      s.setItem(MIRROR_KEY, JSON.stringify(map));
    } else {
      s.removeItem(MIRROR_KEY);
    }
  } catch {
    /* storage blocked */
  }
}

/** Mirrors a window's active view hash into Tier-1 sessionStorage and replaces URL without pushing history. */
export function mirrorRouteHash(winId, hash, win = window) {
  if (!winId || typeof hash !== 'string' || !hash.startsWith('#')) return false;
  const map = getMirroredHashes();
  map[winId] = hash;
  writeMirroredHashes(map);
  /** @type {any} */ (win)?.DockManager?.windowSession?.setMirroredHash?.(winId, hash);
  const loc = win?.location;
  if (!loc || loc.hash === hash) return false;
  const ws = /** @type {any} */ (win)?.DockManager?.windowSession;
  if (ws?.phase === 'HYDRATING' && loc.hash && !hashMatchesWin(winId, loc.hash, map[winId] || '', win.history?.state)) {
    return false;
  }
  const prev = win.history?.state && typeof win.history.state === 'object' ? win.history.state : null;
  const next = prev ? { ...prev, kbWinId: winId, kbHash: hash } : { kbWinId: winId, kbHash: hash };
  win.history?.replaceState?.(next, '', hash);
  return true;
}

function hashMatchesWin(winId, hash, prevHash, histState) {
  if (!hash) return false;
  if (prevHash && (hash === prevHash || hash.startsWith(`${prevHash}/`) || hash.startsWith(`${prevHash}?`)))
    return true;
  if (histState?.kbWinId === winId) return true;
  const pre = WIN_PREFIX[winId];
  return Boolean(pre && (hash === pre || hash.startsWith(`${pre}/`) || hash.startsWith(`${pre}?`)));
}

function pickTopMirrorWin(winId, map, win) {
  const sess = readSessionObj(tabStore());
  const zOrder = Array.isArray(sess?.zOrder) ? sess.zOrder : null;
  const dm = /** @type {any} */ (win)?.DockManager;
  const wins = dm?.windows && typeof dm.windows === 'object' ? dm.windows : null;
  const isOpen = (id) => {
    if (id === winId || !map[id]) return false;
    if (wins) return Boolean(wins[id] && !wins[id].minimized && !wins[id].closed);
    return !sess?.windows?.[id]?.minimized;
  };
  if (zOrder) {
    for (let i = zOrder.length - 1; i >= 0; i--) if (isOpen(zOrder[i])) return zOrder[i];
  }
  if (wins) {
    let best = '';
    let bestZ = -1;
    for (const [id, w] of Object.entries(wins)) {
      if (!isOpen(id)) continue;
      const z = id === dm.activeId ? Infinity : Number(w?.el?.style?.zIndex) || 0;
      if (z >= bestZ) {
        bestZ = z;
        best = id;
      }
    }
    if (best) return best;
  }
  return '';
}

/** Clears a window's mirrored hash on close/minimize, handing the URL off to remainingTopWinId or clearing it. */
export function clearWindowRouteHash(winId, remainingTopWinId = undefined, win = window) {
  if (!winId) return false;
  const map = getMirroredHashes();
  const prevHash = map[winId] || '';
  delete map[winId];
  writeMirroredHashes(map);
  /** @type {any} */ (win)?.DockManager?.windowSession?.setMirroredHash?.(winId, '');
  const loc = win?.location;
  if (!loc || !hashMatchesWin(winId, loc.hash, prevHash, win.history?.state)) return false;
  const prev = win.history?.state && typeof win.history.state === 'object' ? win.history.state : null;
  const nextId = remainingTopWinId === undefined ? pickTopMirrorWin(winId, map, win) : remainingTopWinId || '';
  const nextHash = nextId && map[nextId] ? map[nextId] : '';
  if (nextHash) {
    const next = prev ? { ...prev, kbWinId: nextId, kbHash: nextHash } : { kbWinId: nextId, kbHash: nextHash };
    win.history?.replaceState?.(next, '', nextHash);
  } else {
    let cleanState = null;
    if (prev) {
      const { kbWinId: _w, kbHash: _h, ...rest } = prev;
      if (Object.keys(rest).length) cleanState = rest;
    }
    win.history?.replaceState?.(cleanState, '', (loc.pathname || '/') + (loc.search || ''));
  }
  return true;
}
