/**
 * The VM window keeps itself current while it is open (VM rebuild): the light list is read every
 * ten seconds (or at once when the server sends "vms:changed"), each running machine's screen picture
 * every fifteen seconds while its card is on screen, and the last ten minutes of load are kept per
 * machine for the live graphs. Nothing runs while the window is closed or the page is hidden.
 */
import { KibotoEventBus } from '../../event-bus.js';
import { signedUrl } from '../../signed-url.js';

export const LIST_EVERY_MS = 10_000;
export const SHOT_EVERY_MS = 15_000;
export const HISTORY_POINTS = 60; // ten minutes of 10-second samples

/** @type {Map<string, {cpu: number[], ram: number[]}>} */
const history = new Map();

/** Adds one sample per running machine with measured load. */
export function recordHistory(vms) {
  for (const vm of vms || []) {
    const s = vm?.stats;
    const cpu = s && typeof s.cpu_pct === 'number' ? s.cpu_pct : vm?.cpu_usage_pct;
    const ram = s && typeof s.ram_pct === 'number' ? s.ram_pct : vm?.ram_usage_pct;
    if (vm?.state !== 'running' || typeof cpu !== 'number' || typeof ram !== 'number') continue;
    const h = history.get(vm.id) || { cpu: [], ram: [] };
    h.cpu.push(cpu);
    h.ram.push(ram);
    if (h.cpu.length > HISTORY_POINTS) h.cpu.shift();
    if (h.ram.length > HISTORY_POINTS) h.ram.shift();
    history.set(vm.id, h);
  }
}

/** The samples kept for one machine. */
export function historyOf(id) {
  return history.get(id) || { cpu: [], ram: [] };
}

/** Lays the server's own last readings (GET /api/vms/{id}: stats_history, kept while no window was
 *  open) under what this window measured, so a machine's page draws its graphs at once (VM redesign). */
export function seedHistory(id, server) {
  const cpu = Array.isArray(server?.cpu) ? server.cpu.filter((n) => typeof n === 'number') : [];
  const ram = Array.isArray(server?.ram) ? server.ram.filter((n) => typeof n === 'number') : [];
  const mine = historyOf(id);
  if (cpu.length <= mine.cpu.length || cpu.length !== ram.length) return mine;
  const h = { cpu: cpu.slice(-HISTORY_POINTS), ram: ram.slice(-HISTORY_POINTS) };
  history.set(id, h);
  return h;
}

export function clearHistoryForTesting() {
  history.clear();
}

let _listTimer = null;
let _shotTimer = null;
let _offChanged = null;
let _observer = null;
const _visible = new Set();

const isOpen = (win) => !!win && win.style.display !== 'none' && document.body.contains(win);

/**
 * Starts the refreshes for an open window.
 * @param {HTMLElement} win the VM window
 * @param {() => Promise<unknown>} refresh reads the light list and redraws
 */
export function startLive(win, refresh) {
  stopLive();
  const tick = async () => {
    _listTimer = null;
    if (!isOpen(win)) return stopLive();
    if (!document.hidden) {
      try {
        await refresh();
      } catch {
        // the next tick tries again; the window says nothing for one missed read
      }
    }
    _listTimer = setTimeout(tick, LIST_EVERY_MS);
  };
  _listTimer = setTimeout(tick, LIST_EVERY_MS);
  _offChanged = KibotoEventBus.on('vms:changed', () => {
    if (isOpen(win)) refresh().catch(() => {});
  });
  const shots = () => {
    _shotTimer = null;
    if (!isOpen(win)) return;
    if (!document.hidden) refreshShots(win);
    _shotTimer = setTimeout(shots, SHOT_EVERY_MS);
  };
  _shotTimer = setTimeout(shots, 0);
}

export function stopLive() {
  if (_listTimer) clearTimeout(_listTimer);
  if (_shotTimer) clearTimeout(_shotTimer);
  _listTimer = null;
  _shotTimer = null;
  if (typeof _offChanged === 'function') _offChanged();
  _offChanged = null;
}

/** True while the refreshes run (for tests). */
export const liveRunning = () => !!_listTimer || !!_shotTimer;

/** Watches which screen pictures are on screen, so hidden cards are not asked for one. */
export function watchThumbs(grid) {
  if (typeof IntersectionObserver === 'undefined' || !grid) return;
  if (!_observer) {
    _observer = new IntersectionObserver((entries) => {
      for (const e of entries) {
        const id = /** @type {HTMLElement} */ (e.target).dataset.vmThumb || '';
        if (e.isIntersecting) _visible.add(id);
        else _visible.delete(id);
      }
    });
  }
  grid.querySelectorAll('img[data-vm-thumb]').forEach((img) => {
    if (/** @type {HTMLElement} */ (img).dataset.watched) return;
    /** @type {HTMLElement} */ (img).dataset.watched = '1';
    _observer.observe(img);
  });
}

/** Asks for a fresh picture for every visible running card. A failed picture hides itself. */
export function refreshShots(root) {
  const canSee = typeof IntersectionObserver !== 'undefined';
  root.querySelectorAll('img[data-vm-thumb]').forEach((node) => {
    const img = /** @type {HTMLImageElement} */ (node);
    const id = img.dataset.vmThumb || '';
    const first = !img.dataset.wired; // the first picture loads at once; later ones only when on screen
    if (!first && canSee && img.dataset.watched && !_visible.has(id)) return;
    if (first) {
      img.dataset.wired = '1';
      img.addEventListener('load', () => {
        img.hidden = false;
      });
      img.addEventListener('error', () => {
        img.hidden = true;
      });
    }
    img.src = signedUrl(`/api/vms/${encodeURIComponent(id)}/screenshot?w=480&fmt=webp&t=${Date.now()}`);
  });
}
