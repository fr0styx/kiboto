// Lazy-loaded window session hydration, Web Locks tabId dedup, and lossless v1/v2 -> v3 migration.

import { KibotoEventBus } from './event-bus.js';
import { canOpen, currentUser, getAuthProfileReady, refetchAuthProfile } from './route-access.js';

const DATA_BOUND = {
  'container-inspector': 'containerData',
  'vm-console': 'vmData',
  'vm-rdp': 'vmData',
};
const SKIP_RESTORE_IDS = new Set(['smart', 'diagnostics']);

let _recoveryWired = false;
/** @type {Array<() => void>} */
let _recoveryCleanups = [];

function clearRecoveryListeners() {
  _recoveryCleanups.forEach((fn) => {
    try {
      fn();
    } catch {
      /* ignore */
    }
  });
  _recoveryCleanups = [];
  _recoveryWired = false;
}

function armRecoveryListeners(ctx) {
  if (_recoveryWired) return;
  _recoveryWired = true;
  const trigger = () => {
    clearRecoveryListeners();
    ctx.restoreOpenWindowsState();
  };
  const onOnline = () => {
    clearRecoveryListeners();
    refetchAuthProfile();
    ctx.restoreOpenWindowsState();
  };
  if (typeof window !== 'undefined') {
    window.addEventListener('online', onOnline, { once: true });
    _recoveryCleanups.push(() => window.removeEventListener('online', onOnline));
  }
  const offUnlocked = KibotoEventBus.on?.('auth:unlocked', trigger);
  if (typeof offUnlocked === 'function') _recoveryCleanups.push(offUnlocked);
  // main.js already triggers restoreOpenWindowsState() on auth:login; disarm recovery listeners here.
  const offLogin = KibotoEventBus.on?.('auth:login', clearRecoveryListeners);
  if (typeof offLogin === 'function') _recoveryCleanups.push(offLogin);
}

function makeTabId() {
  return `tab-${
    typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID().slice(0, 12)
      : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`
  }`;
}

/**
 * Deduplicates `tabId` across Duplicate Tab via Web Locks (`navigator.locks`).
 * If another open tab already holds `kiboto-tab:<tabId>`, mints a fresh `tabId`.
 */
export function claimTabLock(
  initialTabId,
  { locksApi = null, onClaim = null, onReleaser = null, lockedTabId = '', onReleaseExisting = null, ws = null } = {}
) {
  const locks = locksApi || (typeof navigator !== 'undefined' ? navigator.locks : null);
  const candidate = initialTabId || ws?.tabId || makeTabId();
  onClaim?.(candidate);
  if (lockedTabId && candidate === lockedTabId) return Promise.resolve(candidate);
  if (lockedTabId && candidate !== lockedTabId) onReleaseExisting?.();
  if (!locks || typeof locks.request !== 'function') return Promise.resolve(candidate);

  const acquire = (id, resolve) =>
    locks
      .request(`kiboto-tab:${id}`, { ifAvailable: true }, (lock) => {
        if (lock) {
          onClaim?.(id);
          resolve?.(id);
          return new Promise((release) => {
            onReleaser?.(release, id);
          });
        }
        const fresh = makeTabId();
        onClaim?.(fresh);
        if (ws) {
          const cur = ws.readTabSession();
          if (cur) {
            cur.tabId = fresh;
            ws.writeTabSession(cur);
          }
        }
        resolve?.(fresh);
        acquire(fresh, null).catch(() => {});
        return undefined;
      })
      .catch(() => resolve?.(candidate));

  return new Promise((resolve) => {
    acquire(candidate, resolve);
  });
}

function roundRect(src) {
  if (!src || typeof src !== 'object') return null;
  const out = {};
  for (const k of ['left', 'top', 'width', 'height']) {
    if (src[k] != null && Number.isFinite(Number(src[k]))) out[k] = Math.round(Number(src[k]));
  }
  return Object.keys(out).length ? out : null;
}

/**
 * Lossless one-time migration from legacy v1 open-windows + v2 bounds into TabSessionV3.
 */
export function migrateLegacySession({
  legacyOpen,
  legacyBounds = {},
  geomAll = {},
  ownerId = '',
  who = '',
  tabId = '',
  viewport = { w: 1440, h: 900 },
  canonicalIdFn = (id) => String(id || ''),
  appIdFn = (id) => String(id || ''),
}) {
  if (!legacyOpen || typeof legacyOpen !== 'object' || !legacyOpen.windows || typeof legacyOpen.windows !== 'object') {
    return null;
  }

  const now = Date.now();
  const windows = {};
  const openApps = [];
  const zOrder = [];

  for (const [rawId, entry] of Object.entries(legacyOpen.windows)) {
    if (!entry || !entry.open) continue;
    const cid = canonicalIdFn(rawId);
    if (!cid || SKIP_RESTORE_IDS.has(cid)) continue;

    const geomRec = geomAll[cid] || null;
    const b = legacyBounds[cid] || legacyBounds[rawId] || null;
    const snapped = String(geomRec?.snapped || b?.snapped || entry.snapped || '');
    const maximized = Boolean(geomRec?.maximized || snapped === 'maximize' || entry.maximized);
    const preferredRect = geomRec?.preferredRect ? roundRect(geomRec.preferredRect) : roundRect(b);

    const stateObj =
      entry.state && typeof entry.state === 'object' && !Array.isArray(entry.state) ? { ...entry.state } : {};
    if (entry.activePane !== undefined) stateObj.activePane = entry.activePane;
    if (entry.activePath !== undefined) stateObj.activePath = entry.activePath;
    if (entry.vmData !== undefined) stateObj.vmData = entry.vmData;
    if (entry.containerData !== undefined) stateObj.containerData = entry.containerData;

    windows[cid] = {
      id: cid,
      appId: appIdFn(cid),
      title: String(entry.title || ''),
      icon: String(entry.icon || ''),
      chrome: cid === 'management' ? 'mgmt' : 'std',
      preferredRect,
      snapped,
      maximized,
      minimized: Boolean(entry.minimized),
      state: Object.keys(stateObj).length ? stateObj : undefined,
      updatedAt: Number(geomRec?.updatedAt || b?.updatedAt || now),
    };
    if (!openApps.includes(cid)) openApps.push(cid);
    if (cid !== 'notif' && !zOrder.includes(cid)) zOrder.push(cid);
  }

  if (openApps.length === 0) return null;

  const focusedId = legacyOpen.activeId ? canonicalIdFn(legacyOpen.activeId) : null;
  if (focusedId && focusedId !== 'notif' && zOrder.includes(focusedId)) {
    zOrder.splice(zOrder.indexOf(focusedId), 1);
    zOrder.push(focusedId);
  }

  return {
    v: 3,
    tabId: tabId || makeTabId(),
    whoId: String(ownerId || legacyOpen.whoId || ''),
    who: String(legacyOpen.who || who || ''),
    viewport: { w: Number(viewport?.w) || 1440, h: Number(viewport?.h) || 900 },
    openApps,
    zOrder,
    focusedId,
    mirroredHashes: {},
    windows,
    updatedAt: now,
  };
}

function readCandidateSession(ctx) {
  const { ws } = ctx;
  const fromTab = ws.readTabSession();
  if (fromTab && Object.keys(fromTab.windows || {}).length > 0) return { session: fromTab, source: 'tier1' };

  const fromSeed = ws.readWinSeed();
  if (fromSeed && Object.keys(fromSeed.windows || {}).length > 0) {
    return { session: { ...fromSeed, mirroredHashes: {} }, source: 'tier2' };
  }

  let legacyOpen;
  try {
    legacyOpen = JSON.parse(localStorage.getItem(ctx.OPEN_WINDOWS_KEY) || 'null');
  } catch {
    legacyOpen = null;
  }
  if (!legacyOpen) return { session: null, source: 'none' };

  const migrated = migrateLegacySession({
    legacyOpen,
    legacyBounds: ctx.loadSavedWindowBounds(),
    geomAll: ws.readWinGeom(),
    ownerId: ws.currentOwnerId(),
    who: ctx.ownerName(),
    viewport: {
      w: typeof window !== 'undefined' ? window.innerWidth : 1440,
      h: typeof window !== 'undefined' ? window.innerHeight : 900,
    },
    canonicalIdFn: ws.canonicalWindowId,
    appIdFn: ws.appIdOf,
  });
  return { session: migrated, source: migrated ? 'migrated' : 'none' };
}

function removeShellFor(id, ws = null) {
  if (typeof document === 'undefined') return;
  ws?.removeShell?.(id);
  document
    .querySelectorAll(`[data-kb-shell="1"][data-window-id="${id}"], .kb-window-shell[data-window-id="${id}"]`)
    .forEach((el) => el.remove());
}

function restoreFmWindow(id, winRec, ctx) {
  const activePath = winRec?.state?.activePath || winRec?.state?.path || winRec?.activePath || null;
  const opts = { dockId: id, minimized: Boolean(winRec?.minimized), restoring: true, state: winRec?.state || null };
  if (typeof window.openNewFileManagerWindow === 'function') {
    return window.openNewFileManagerWindow(activePath, opts);
  }
  if (id === 'fm' && ctx.KNOWN_APPS['fm']?.launch) {
    return ctx.KNOWN_APPS['fm'].launch(activePath);
  }
  return undefined;
}

function queueAppStateForRestore(dock, id, state) {
  if (!dock || !id || !state || typeof state !== 'object' || Array.isArray(state)) return;
  if (!Object.keys(state).length) return;
  const dm = /** @type {any} */ (dock);
  if (dm._appState?.queuePendingAppState) dm._appState.queuePendingAppState(id, state);
  else (dm._pending || (dm._pending = {}))[id] = state;
}

function launchWindowRecord(id, winRec, ctx, zMeta = null, pendingLaunches = null) {
  const track = (res) => {
    if (res && typeof res.then === 'function' && pendingLaunches) pendingLaunches.push(res);
  };
  const state = winRec?.state || {};
  if (SKIP_RESTORE_IDS.has(id)) return false;
  if (DATA_BOUND[id] && !state[DATA_BOUND[id]]) return false;

  queueAppStateForRestore(ctx.DockManager, id, state);

  // Seam C: minimized windows register as null-safe lazy stubs (zero flash, zero background chunk load).
  if (winRec?.minimized && id !== 'notif' && typeof ctx.DockManager?.registerStub === 'function') {
    ctx.DockManager.registerStub(id, {
      appId: winRec.appId || ctx.ws.appIdOf(id),
      title: winRec.title || '',
      icon: winRec.icon || '',
      customTitle: Boolean(winRec.customTitle),
      hasUnsavedDraft: Boolean(winRec.hasUnsavedDraft),
      state: Object.keys(state).length ? state : null,
    });
    return true;
  }

  const legacyEntry = { open: true, minimized: Boolean(winRec?.minimized), ...state };

  if (id === 'notif') {
    const notifPanel = document.getElementById('notif-center-panel');
    if (notifPanel && (notifPanel.style.display === 'none' || notifPanel.style.display === '')) {
      if (window.toggleNotificationCenter) track(window.toggleNotificationCenter());
    }
    return true;
  }
  if (id === 'management') {
    ctx.holdRestore(id, legacyEntry, !!legacyEntry.minimized, zMeta);
    const rawPane = state.activePane ?? state.pane;
    const pane = rawPane === 'hub' ? null : rawPane;
    if (ctx.KNOWN_APPS['management']?.launch) track(ctx.KNOWN_APPS['management'].launch(pane));
    else if (typeof window.openManagementWindow === 'function') track(window.openManagementWindow(pane));
    return true;
  }
  if (ctx.ws.isFmWindowId(id)) {
    ctx.holdRestore(id, legacyEntry, false, zMeta);
    track(restoreFmWindow(id, winRec, ctx));
    return true;
  }
  if (id === 'console') {
    ctx.holdRestore(id, legacyEntry, !!legacyEntry.minimized, zMeta);
    if (ctx.KNOWN_APPS['console']?.launch) track(ctx.KNOWN_APPS['console'].launch());
    else track(ctx.openConsoleWindow());
    return true;
  }
  if (DATA_BOUND[id]) {
    const payload = state[DATA_BOUND[id]];
    ctx.holdRestore(id, legacyEntry, !!legacyEntry.minimized, zMeta);
    track(ctx.KNOWN_APPS[id]?.launch?.(payload));
    return true;
  }
  if (ctx.KNOWN_APPS[id] && typeof ctx.KNOWN_APPS[id].launch === 'function') {
    ctx.holdRestore(id, legacyEntry, !!legacyEntry.minimized, zMeta);
    track(ctx.KNOWN_APPS[id].launch(state.activePane));
    return true;
  }
  return false;
}

const isFmWindowId = (id) => id === 'fm' || /^fm-\d+$/.test(String(id));
function unpackCtx(raw) {
  if (raw.DockManager) return raw;
  const [
    openConsoleWindow,
    bringToFront,
    prefetchKnownApp,
    prefetchWindow,
    isMine,
    ownerName,
    loadSavedWindowBounds,
    holdRestore,
    dropPending,
    setWindowRestorationComplete,
    restoreOpenWindowsState,
    setState,
    routeForApp,
    currentOwnerId,
    applyDeterministicZIndex,
    syncActiveWindowZIndex,
  ] = raw.fns;
  const appIdOf = (id) => {
    const c = raw.ws.canonicalWindowId(id);
    return isFmWindowId(c) ? 'fm' : c;
  };
  return {
    DockManager: raw.dock,
    KNOWN_APPS: raw.apps,
    OPEN_WINDOWS_KEY: 'kiboto_open_windows_v1',
    openConsoleWindow,
    bringToFront,
    applyDeterministicZIndex,
    syncActiveWindowZIndex,
    prefetchKnownApp,
    prefetchWindow,
    isMine,
    ownerName,
    loadSavedWindowBounds,
    holdRestore,
    dropPending,
    setWindowRestorationComplete,
    restoreOpenWindowsState,
    setHashes: (v) => setState('h', v),
    setTabId: (v) => setState('t', v),
    setLockRel: (rel, id) => setState('r', rel ? { rel, id } : null),
    getLockedTabId: () => String(setState('l') || ''),
    releaseLock: () => setState('r', null),
    isCurrentGen: () => (raw.gen == null ? true : Boolean(setState('g', raw.gen))),
    ws: {
      ...raw.ws,
      appIdOf,
      isFmWindowId,
      routeForApp,
      currentOwnerId,
      scrubDrafts: () => raw.ws.clear({ includeSeed: true, scrub: true }),
    },
  };
}

export async function hydrateWindowSession(rawCtx) {
  clearRecoveryListeners();
  const ctx = unpackCtx(rawCtx);
  const { ws } = ctx;

  const { session, source } = readCandidateSession(ctx);
  if (!session || !session.windows || Object.keys(session.windows).length === 0) {
    try {
      const legacy = JSON.parse(localStorage.getItem(ctx.OPEN_WINDOWS_KEY) || 'null');
      if (legacy && !ctx.isMine(legacy)) localStorage.removeItem(ctx.OPEN_WINDOWS_KEY);
    } catch {
      /* ignore */
    }
    await claimTabLock(ws.tabId, {
      onClaim: ctx.setTabId,
      onReleaser: ctx.setLockRel,
      lockedTabId: ctx.getLockedTabId?.() || '',
      onReleaseExisting: ctx.releaseLock,
      ws,
    });
    if (ctx.isCurrentGen && !ctx.isCurrentGen()) return { status: 'superseded', restoredIds: [], prunedIds: [] };
    ws.teardownShells();
    ctx.setWindowRestorationComplete(true);
    return { status: 'empty', restoredIds: [], prunedIds: [] };
  }

  const visibleIds = (session.openApps || Object.keys(session.windows)).filter((id) => {
    const rec = session.windows[id];
    return rec && !rec.minimized && !SKIP_RESTORE_IDS.has(id);
  });

  const chunkPrefetches = visibleIds.map((id) => {
    const appId = ws.appIdOf(id);
    const p1 = ctx.prefetchKnownApp(appId);
    const p2 = !p1 ? ctx.prefetchWindow?.(appId) : null;
    return Promise.resolve(p1 || p2).catch(() => {});
  });

  const trackedPromise = getAuthProfileReady();
  const authTracked = Boolean(trackedPromise);
  const authPromise = trackedPromise || Promise.resolve(currentUser());
  const lockPromise = claimTabLock(session.tabId, {
    onClaim: ctx.setTabId,
    onReleaser: ctx.setLockRel,
    lockedTabId: ctx.getLockedTabId?.() || '',
    onReleaseExisting: ctx.releaseLock,
    ws,
  });

  const [profile, claimedTabId] = await Promise.all([authPromise, lockPromise, ...chunkPrefetches]);
  if (ctx.isCurrentGen && !ctx.isCurrentGen()) return { status: 'superseded', restoredIds: [], prunedIds: [] };
  session.tabId = claimedTabId;

  const locked =
    Boolean(profile?.session_locked) ||
    (typeof document !== 'undefined' && document.documentElement?.classList?.contains('is-desktop-locked'));
  if (authTracked && (!profile || locked)) {
    ws.teardownShells();
    armRecoveryListeners(ctx);
    return {
      status: 'deferred',
      reason: locked ? 'locked' : 'auth-unavailable',
      restoredIds: [],
      prunedIds: [],
      tabId: claimedTabId,
    };
  }

  const user = profile || currentUser();
  const userId = user?.id != null ? String(user.id) : '';
  const idMismatch = Boolean(session.whoId && userId && String(session.whoId) !== userId);
  const nameMismatch = !ctx.isMine({ who: session.who });
  if (idMismatch || nameMismatch) {
    ctx.dropPending();
    ws.teardownShells();
    ws.scrubDrafts();
    ws.clear({ includeSeed: true });
    ctx.setWindowRestorationComplete(true);
    return { status: 'mismatch', restoredIds: [], prunedIds: [], tabId: claimedTabId };
  }

  ctx.setHashes(source === 'tier1' ? session.mirroredHashes || {} : {});

  const seen = new Set();
  const orderedIds = [];
  for (const id of [...(session.zOrder || []), ...(session.openApps || []), ...Object.keys(session.windows)]) {
    const cid = ws.canonicalWindowId(id);
    if (!cid || seen.has(cid) || !session.windows[id]) continue;
    seen.add(cid);
    orderedIds.push(id);
  }

  const restoredIds = [];
  const prunedIds = [];
  const focusedCid = session.focusedId ? ws.canonicalWindowId(session.focusedId) : '';
  const zOrderCanon = orderedIds.map((x) => ws.canonicalWindowId(x)).filter((x) => x && x !== 'notif');
  if (focusedCid && focusedCid !== 'notif' && zOrderCanon.includes(focusedCid)) {
    zOrderCanon.splice(zOrderCanon.indexOf(focusedCid), 1);
    zOrderCanon.push(focusedCid);
  }
  const targetZMap = new Map();
  zOrderCanon.forEach((cid, idx) => targetZMap.set(cid, 1000 + idx));
  if (zOrderCanon.length) ctx.syncActiveWindowZIndex?.(1000 + zOrderCanon.length - 1);

  const pendingLaunches = [];
  /** @type {Array<[string, Promise<unknown>]>} the windows whose launch is still loading, by id */
  const launching = [];
  /** @type {Set<string>} */
  const launched = new Set();
  for (const id of orderedIds) {
    const winRec = session.windows[id];
    if (!winRec) continue;
    const cid = ws.canonicalWindowId(id);
    if (SKIP_RESTORE_IDS.has(cid)) continue;

    const route =
      ws.routeForApp(cid) ||
      (['security-hub', 'notes', 'papers', 'docs', 'terminal', 'contacts', 'monitor', 'sync'].includes(ws.appIdOf(cid))
        ? ws.appIdOf(cid)
        : '');
    if (user && route && !canOpen(route, user)) {
      removeShellFor(cid, ws);
      delete session.windows[id];
      prunedIds.push(cid);
      continue;
    }

    const zMeta =
      cid === 'notif'
        ? null
        : {
            targetZ: targetZMap.get(cid) ?? 1000,
            isFocused: Boolean(focusedCid && cid === focusedCid && !winRec.minimized),
            focusedId: focusedCid,
          };
    const before = pendingLaunches.length;
    if (launchWindowRecord(cid, winRec, ctx, zMeta, pendingLaunches)) restoredIds.push(cid);
    for (const p of pendingLaunches.slice(before)) {
      launching.push([cid, Promise.resolve(p)]);
      Promise.resolve(p).then(
        () => launched.add(cid),
        () => launched.add(cid)
      );
    }
  }

  if (userId) session.whoId = userId;
  if (user?.username) session.who = user.username;
  session.openApps = restoredIds.slice();
  session.zOrder = zOrderCanon.filter((id) => restoredIds.includes(id));
  ws.writeTabSession(session);

  if (pendingLaunches.length) {
    let capTimer;
    await Promise.race([
      Promise.allSettled(pendingLaunches),
      new Promise((resolve) => {
        capTimer = setTimeout(resolve, 2500);
      }),
    ]).finally(() => clearTimeout(capTimer));
    if (ctx.isCurrentGen && !ctx.isCurrentGen()) return { status: 'superseded', restoredIds: [], prunedIds: [] };
  }

  const syncZAndFocus = () => {
    if (ctx.isCurrentGen && !ctx.isCurrentGen()) return;
    if (!focusedCid || !restoredIds.includes(focusedCid)) return;
    // a window opened since (by the address, or by the person) keeps the front
    const nowActive = ctx.DockManager.activeId ? ws.canonicalWindowId(ctx.DockManager.activeId) : '';
    if (nowActive && !targetZMap.has(nowActive)) return;
    const focusId = focusedCid;
    const innerSel =
      '.smart-modal-window, .chassis-front-panel, .os-window, .file-manager-window, .mgmt-app-window, .container-inspector-window';
    const innerOf = (el) => (el?.matches?.(innerSel) ? el : el?.querySelector?.(innerSel) || el);
    for (const [cid, z] of targetZMap.entries()) {
      const w = ctx.DockManager.windows[cid];
      if (w?.el && !w.minimized) {
        const we = innerOf(w.el);
        if (we) {
          ctx.applyDeterministicZIndex?.(we, z);
          if (cid !== focusId) we.classList.remove('active-window');
        }
      }
    }
    const activeWin = ctx.DockManager.windows[focusId];
    if (activeWin && activeWin.el && !activeWin.minimized) {
      const winEl = innerOf(activeWin.el);
      const focusZ = targetZMap.get(focusId);
      if (ctx.applyDeterministicZIndex && focusZ != null) {
        ctx.applyDeterministicZIndex(winEl, focusZ);
        winEl.classList.add('active-window');
      } else {
        ctx.bringToFront(winEl);
      }
      ctx.DockManager.activeId = focusId;
      ctx.DockManager.render();
    }
  };

  if (focusedCid && restoredIds.includes(focusedCid)) {
    syncZAndFocus();
    setTimeout(syncZAndFocus, 120);
  }

  // a window still loading after the wait keeps its shell and its place in the dock until it is up: its
  // place was empty and the dock a button short, then both came back (a slow machine, a refresh)
  const waiting = [...new Set(launching.filter(([cid]) => !launched.has(cid)).map(([cid]) => cid))];
  const kept = ws.teardownShells(waiting) || [];
  for (const [cid, p] of launching) {
    if (!kept.includes(cid)) continue;
    // a launch that ends without its window (it failed) takes its shell away too
    const gone = () => {
      if (ctx.isCurrentGen && !ctx.isCurrentGen()) return;
      removeShellFor(cid, ws);
      ctx.DockManager?.render?.();
      // it came up in front of the others (opening brings a window to the front): back to its place
      syncZAndFocus();
      setTimeout(syncZAndFocus, 120);
    };
    p.then(gone, gone);
  }
  ctx.setWindowRestorationComplete(true);

  setTimeout(() => {
    if (ctx.isCurrentGen && !ctx.isCurrentGen()) return;
    ws.flush({ passive: true });
  }, 200);

  return { status: 'settled', source, restoredIds, prunedIds, tabId: claimedTabId };
}
