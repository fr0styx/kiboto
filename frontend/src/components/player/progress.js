/**
 * Where the person stopped: saved on the NAS (/api/media/progress) so it follows them to every device,
 * with this browser's copy (viewer-kit resume) as the fallback when the server has no such route.
 */
import { getResume, setResume } from '../viewer-kit.js';
import { KibotoEventBus } from '../../event-bus.js';

const progressUrl = (path) => `/api/media/progress?path=${encodeURIComponent(path)}`;
let _serverWorks = true;

/** {position, duration, finished} or null. */
export async function loadProgress(path, apiGet, waitMs = 1500) {
  if (_serverWorks && typeof apiGet === 'function') {
    try {
      const r = await Promise.race([
        apiGet(progressUrl(path)),
        new Promise((resolve) => setTimeout(() => resolve(undefined), waitMs)),
      ]);
      if (r && Number.isFinite(Number(r.position))) {
        return { position: Number(r.position), duration: Number(r.duration) || 0, finished: Boolean(r.finished) };
      }
      if (r === null || (r && typeof r === 'object')) return localProgress(path);
    } catch (e) {
      if (e && (e.status === 404 || e.status === 405)) _serverWorks = false;
    }
  }
  return localProgress(path);
}

function localProgress(path) {
  const at = getResume(path, 0);
  return at ? { position: at, duration: 0, finished: false } : null;
}

/** The second to offer "Resume from", or 0: not in the first 15 s, not in the last 15 s or 5 %, not when finished. */
export function resumePoint(p, duration = 0) {
  if (!p || p.finished) return 0;
  const len = duration || p.duration || 0;
  const at = Number(p.position) || 0;
  if (at < 15) return 0;
  if (len && (at > len - 15 || at > len * 0.95)) return 0;
  return at;
}

export function isFinished(position, duration) {
  return Boolean(duration) && (position >= duration - 15 || position >= duration * 0.95);
}

/**
 * Saves every `everyMs` while playing and on flush (pause, end, close).
 * getState() -> {position, duration}; returns {tick(), flush(finished?, keepalive?), stop()}.
 */
export function createProgressSaver(path, getState, apiPut, everyMs = 10000, now = () => Date.now()) {
  let last = -Infinity;
  let lastPos = -1;
  let stopped = false;
  function save(finished = false, keepalive = false) {
    if (stopped) return;
    const { position, duration } = getState();
    if (!Number.isFinite(position) || (position < 1 && !finished)) return;
    const done = finished || isFinished(position, duration);
    if (Math.abs(position - lastPos) < 0.5 && !finished) return;
    last = now();
    lastPos = position;
    setResume(path, done ? 0 : position, duration);
    const body = {
      position: Math.round(position * 10) / 10,
      duration: Math.round((duration || 0) * 10) / 10,
      finished: done,
    };
    KibotoEventBus.emit('media:progress', { path, ...body });
    if (_serverWorks && typeof apiPut === 'function') {
      Promise.resolve(apiPut(progressUrl(path), body, keepalive ? { keepalive: true } : {})).catch((e) => {
        if (e && (e.status === 404 || e.status === 405)) _serverWorks = false;
      });
    }
  }
  return {
    tick() {
      if (now() - last >= everyMs) save();
    },
    flush(finished = false, keepalive = false) {
      save(finished, keepalive);
    },
    stop() {
      stopped = true;
    },
  };
}

/** The next file to play after this one: the server's pick (next episode) or the next one of the same kind in the folder. */
export async function nextItem(path, gallery, index, isSameKind, apiGet) {
  if (_serverWorks && typeof apiGet === 'function') {
    try {
      const r = await apiGet(`/api/media/next?path=${encodeURIComponent(path)}`);
      const n = r && (r.next || r);
      if (n && typeof n.path === 'string' && n.path && n.path !== path) {
        const title = n.title || (n.details && n.details.title) || '';
        return { path: n.path, name: n.name || n.path.split('/').pop(), title };
      }
      if (r && typeof r === 'object' && ('next' in r || 'path' in r)) return null; // the server says: nothing next
    } catch {
      // no such route on this server: use the folder
    }
  }
  for (let i = index + 1; i < (gallery || []).length; i++) {
    if (isSameKind(gallery[i].name)) return { path: gallery[i].path, name: gallery[i].name, title: '' };
  }
  return null;
}

export const _test = {
  reset() {
    _serverWorks = true;
  },
};
