// Null-safe DockManager stubs for lazy-stubbed minimized windows.

import { t } from '../../i18n.js';

/** @type {Map<string, Promise<any>>} */
const _inflight = new Map();

export const isLazyStub = (entry) => Boolean(entry && (entry.lazyStub || !entry.el));
export const clearInflightStub = (id) => {
  _inflight.delete(id);
};

const baseAppId = (id, appId = '') => appId || (typeof id === 'string' && /^fm-\d+$/.test(id) ? 'fm' : id);

export function registerStubEntry(dock, id, meta = {}, knownApps = {}) {
  if (!dock || !id) return null;
  const existing = dock.windows?.[id];
  if (existing?.el && !existing.closed) return existing;
  const baseId = baseAppId(id, meta.appId);
  const app = knownApps[id] || knownApps[baseId];
  const record = {
    id,
    lazyStub: true,
    el: null,
    icon: meta.icon || app?.icon || '#i-chip',
    title: meta.title || app?.getTitle?.() || id,
    customTitle: Boolean(meta.customTitle),
    hasUnsavedDraft: Boolean(meta.hasUnsavedDraft),
    minimized: true,
    closed: false,
    appId: baseId,
    state: meta.state ?? null,
    hydrate: typeof meta.hydrate === 'function' ? meta.hydrate : null,
    onConfirmDiscard: typeof meta.onConfirmDiscard === 'function' ? meta.onConfirmDiscard : null,
  };
  dock.windows[id] = record;
  dock.render?.();
  return record;
}

export function hydrateStubEntry(dock, id, knownApps = {}) {
  if (!dock || !id) return Promise.resolve(null);
  if (_inflight.has(id)) return _inflight.get(id);
  const stub = dock.windows?.[id];
  if (!stub || !stub.lazyStub) return Promise.resolve(stub?.el || null);

  const { hydrate, state: savedState, appId } = stub;
  const baseId = baseAppId(id, appId);
  const pending = (async () => {
    try {
      if (typeof hydrate === 'function') return await hydrate(id, savedState);
      if (savedState && typeof savedState === 'object' && savedState.v === 1) {
        const dm = /** @type {any} */ (dock);
        if (dm._appState?.queuePendingAppState) dm._appState.queuePendingAppState(id, savedState);
        else (dm._pending || (dm._pending = {}))[id] = savedState;
      }
      if (baseId === 'fm' && typeof window !== 'undefined' && typeof window.openNewFileManagerWindow === 'function') {
        return await window.openNewFileManagerWindow(
          savedState?.activePath || savedState?.path || savedState?.currentPath || null,
          { dockId: id, restoring: true, state: savedState }
        );
      }
      const app = knownApps[id] || knownApps[baseId];
      if (typeof app?.launch !== 'function') return null;
      let arg = savedState ?? undefined;
      if (savedState && typeof savedState === 'object') {
        if (baseId === 'management') {
          const pane = savedState.activePane ?? savedState.pane;
          arg = pane === 'hub' ? null : pane;
        } else if (savedState.containerData) arg = savedState.containerData;
        else if (savedState.vmData) arg = savedState.vmData;
        else if ('activePane' in savedState) arg = savedState.activePane;
        else if (savedState.v === 1) arg = undefined;
      }
      return await app.launch(arg);
    } finally {
      _inflight.delete(id);
    }
  })();

  _inflight.set(id, pending);
  return pending;
}

function dropStub(dock, id, stub, onClosed) {
  _inflight.delete(id);
  if (dock.isPinned?.(id)) {
    stub.minimized = true;
    stub.closed = true;
    stub.lazyStub = false;
  } else {
    delete dock.windows[id];
  }
  if (dock.activeId === id) dock.activeId = null;
  dock.render?.();
  onClosed?.();
}

export function closeStubEntry(dock, id, options = {}) {
  const stub = dock?.windows?.[id];
  if (!stub || !stub.lazyStub) return false;
  if (stub.hasUnsavedDraft && !options.force) {
    if (typeof stub.onConfirmDiscard === 'function') {
      const res = stub.onConfirmDiscard(id, stub);
      if (res && typeof res.then === 'function') {
        res.then((ok) => ok && dock.windows?.[id] === stub && dropStub(dock, id, stub, options.onClosed));
        return true;
      }
      if (!res) return true;
    } else if (typeof window !== 'undefined' && typeof window.confirm === 'function') {
      if (!window.confirm(t('vmd.discard_q', 'Close without saving? Your changes are lost.'))) return true;
    }
  }
  dropStub(dock, id, stub, options.onClosed);
  return true;
}

export function updateStubTitlesOnLangChange(windows, knownApps = {}) {
  if (!windows) return;
  for (const [id, rec] of Object.entries(windows)) {
    if (!rec || rec.customTitle || !rec.lazyStub) continue;
    const app = knownApps[id] || knownApps[baseAppId(id, rec.appId)];
    if (typeof app?.getTitle === 'function') rec.title = app.getTitle();
  }
}
