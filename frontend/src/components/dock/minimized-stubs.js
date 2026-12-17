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
      if (baseId === 'fm' && typeof window !== 'undefined' && typeof window.openNewFileManagerWindow === 'function') {
        return await window.openNewFileManagerWindow(savedState?.path || savedState?.currentPath || null, {
          dockId: id,
          restoring: true,
          state: savedState,
        });
      }
      const app = knownApps[id] || knownApps[baseId];
      return typeof app?.launch === 'function' ? await app.launch(savedState ?? undefined) : null;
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

const mk = (tag, cls, txt) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (txt) n.textContent = txt;
  return n;
};

export function buildStubHoverPreview(id, stub, onRestore) {
  const ns = 'http://www.w3.org/2000/svg';
  const el = mk('div', 'dock-preview-app-splash dock-preview-stub');
  const ring = mk('div', 'dock-splash-icon-ring');
  const svg = document.createElementNS(ns, 'svg');
  const use = document.createElementNS(ns, 'use');
  use.setAttribute('href', stub?.icon || '#i-chip');
  svg.appendChild(use);
  ring.appendChild(svg);
  const chip = mk('div', 'dock-preview-action-chip dkp-chip-gap');
  chip.appendChild(mk('span', '', `↩ ${t('dock.click_to_restore', 'Click to restore')}`));
  el.append(ring, mk('div', 'dock-splash-title', stub?.title || id), chip);
  el.addEventListener('click', (e) => {
    e.stopPropagation();
    onRestore(id);
  });
  return el;
}

export function updateStubTitlesOnLangChange(windows, knownApps = {}) {
  if (!windows) return;
  for (const [id, rec] of Object.entries(windows)) {
    if (!rec || rec.customTitle || !rec.lazyStub) continue;
    const app = knownApps[id] || knownApps[baseAppId(id, rec.appId)];
    if (typeof app?.getTitle === 'function') rec.title = app.getTitle();
  }
}
