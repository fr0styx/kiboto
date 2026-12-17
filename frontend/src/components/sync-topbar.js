/**
 * Subtle topbar active-sync indicator for the Sync app (Wave 3).
 * Loaded lazily after idle so first-load bundle stays untouched.
 * Visible ONLY while a sync is running or pending conflicts > 0 for authorized adult/admin users.
 */
import { api } from '../api.js';
import { KibotoEventBus } from '../event-bus.js';
import { t } from '../i18n.js';
import { canOpen, currentUser } from '../route-access.js';

const POLL_MS = 60_000;

/** @type {{ is_syncing: boolean, active_count: number, conflict_count: number }} */
let _last = { is_syncing: false, active_count: 0, conflict_count: 0 };
let _initialized = false;
/** @type {ReturnType<typeof setInterval> | null} */
let _timer = null;

/** @param {HTMLElement} pill */
function ensurePillClick(pill) {
  if (pill.dataset.syBound === '1') return;
  pill.dataset.syBound = '1';
  pill.addEventListener('click', () => {
    const tab = pill.dataset.syncTab === 'conflicts' ? 'conflicts' : 'overview';
    KibotoEventBus.emit?.('app:open', { id: 'sync', arg: { tab } });
  });
}

function stopPolling() {
  if (_timer) {
    clearInterval(_timer);
    _timer = null;
  }
  _last = { is_syncing: false, active_count: 0, conflict_count: 0 };
  const pill = document.getElementById('topbar-sync-pill');
  if (pill) {
    pill.classList.add('hidden');
    pill.classList.remove('is-warn', 'is-active');
    delete pill.dataset.syncTab;
  }
}

/** @param {any} user */
function allowedForSync(user) {
  if (!user) return false;
  const role = String(user.role_id || '').toLowerCase();
  if (role === 'kid' || role === 'guest') return false;
  return canOpen('sync', user);
}

/**
 * Update the topbar sync pill visibility, text, and state from overview counts.
 * @param {{ is_syncing?: boolean, active_count?: number, conflict_count?: number } | null | undefined} data
 */
export function updateSyncTopbar(data) {
  const pill = document.getElementById('topbar-sync-pill');
  const txt = document.getElementById('topbar-sync-text');
  const dot = document.getElementById('topbar-sync-dot');
  const active = Math.max(0, Number(data?.active_count || 0));
  const conflicts = Math.max(0, Number(data?.conflict_count || 0));
  const syncing = Boolean(data?.is_syncing) || active > 0;
  _last = { is_syncing: syncing, active_count: active, conflict_count: conflicts };

  if (!pill) return;
  ensurePillClick(pill);
  const user = currentUser();
  if (user && !allowedForSync(user)) {
    pill.classList.add('hidden');
    pill.classList.remove('is-warn', 'is-active');
    delete pill.dataset.syncTab;
    return;
  }

  const show = syncing || conflicts > 0;
  pill.classList.toggle('hidden', !show);
  if (!show) {
    pill.classList.remove('is-warn', 'is-active');
    delete pill.dataset.syncTab;
    return;
  }

  const isWarn = !syncing && conflicts > 0;
  pill.classList.toggle('is-warn', isWarn);
  pill.classList.toggle('is-active', syncing);
  if (dot) dot.classList.toggle('is-warn', isWarn);

  const label = syncing
    ? t('sy.tb_syncing', '{n, plural, one {Syncing #} other {Syncing #}}', { n: active || 1 })
    : t('sy.tb_conflicts', '{n, plural, one {# sync conflict} other {# sync conflicts}}', { n: conflicts });
  if (txt) txt.textContent = label;
  pill.setAttribute('aria-label', label);
  pill.title = label;
  pill.dataset.syncTab = isWarn ? 'conflicts' : 'overview';
}

async function pollOnce() {
  const user = currentUser();
  if (!allowedForSync(user) || document.hidden) return;
  try {
    const res = await api.get('/api/sync-hub/overview');
    if (res && typeof res === 'object' && allowedForSync(currentUser())) updateSyncTopbar(res);
  } catch {
    // quiet background poll: never toast on transient network error
  }
}

/** @param {any} user */
function syncPollingForUser(user) {
  if (!allowedForSync(user)) {
    stopPolling();
    return;
  }
  const pill = document.getElementById('topbar-sync-pill');
  if (pill) ensurePillClick(pill);
  void pollOnce();
  if (!_timer) _timer = setInterval(pollOnce, POLL_MS);
}

export function initSyncTopbar() {
  if (_initialized) return;
  _initialized = true;
  const pill = document.getElementById('topbar-sync-pill');
  if (pill) ensurePillClick(pill);
  KibotoEventBus.on?.('sync:status', (/** @type {any} */ d) => updateSyncTopbar(d));
  KibotoEventBus.on?.('auth:logout', () => stopPolling());
  KibotoEventBus.on?.('session:user', (/** @type {any} */ user) => syncPollingForUser(user));
  window.addEventListener('kiboto:lang-changed', () => updateSyncTopbar(_last));
  syncPollingForUser(currentUser());
}

export function _resetSyncTopbarForTests() {
  _initialized = false;
  stopPolling();
}
