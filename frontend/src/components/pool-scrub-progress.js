/**
 * Storage: how far a pool's "Check for errors" (a scrub, or a rebuild) is, on the pool's own card.
 * The check showed nowhere once started; the Jobs centre lists it too (jobs_more._pool_checks),
 * and this reads the same jobs. It asks every few seconds only while a check runs.
 */
import { api } from '../api.js';
import { formatNumber } from '../format.js';
import { t } from '../i18n.js';

const EVERY_MS = 5000;
const PREFIX = 'storage:check:';
// Unraid's parity check is the array's check: it shows on the array's card
const OTHER_IDS = { 'storage:parity': 'unraid_array' };
let _checks = {};
let _timer = null;
let _root = null;
let _quiet = 0;
let _askedAt = 0;
const LOOK_AGAIN_MS = 30000;

/** The running pool checks in /api/jobs' answer, by pool: {percent, title, detail}. */
export function checksOf(data) {
  const out = {};
  for (const job of (data && data.active) || []) {
    if (typeof job.id !== 'string') continue;
    const pool = job.id.startsWith(PREFIX) ? job.id.slice(PREFIX.length) : OTHER_IDS[job.id];
    if (!pool) continue;
    out[pool] = {
      percent: typeof job.percent === 'number' ? Math.max(0, Math.min(100, job.percent)) : null,
      title: job.title_id ? t(job.title_id, job.title || '', job.title_params || {}) : job.title || '',
      detail: job.detail_id ? t(job.detail_id, job.detail || '', job.detail_params || {}) : job.detail || '',
    };
  }
  return out;
}

function _line(check) {
  const parts = [check.title];
  if (check.percent !== null)
    parts.push(t('jobs.percent', '{p}%', { p: formatNumber(check.percent, { maximumFractionDigits: 1 }) }));
  if (check.detail) parts.push(check.detail);
  return parts.join(' · ');
}

/** Draws each pool card's progress from what was last read (the cards are drawn again often). */
export function paint(root = _root) {
  if (!root) return;
  root.querySelectorAll('.pool-scrub-progress').forEach((node) => {
    const el = /** @type {HTMLElement} */ (node);
    const check = _checks[el.dataset.poolId || ''];
    if (!check) {
      el.hidden = true;
      el.replaceChildren();
      return;
    }
    el.hidden = false;
    const text = Object.assign(document.createElement('div'), {
      className: 'pool-scrub-text',
      textContent: _line(check),
    });
    const bar = document.createElement('div');
    bar.className = 'jobs-bar';
    bar.setAttribute('role', 'progressbar');
    bar.setAttribute('aria-label', check.title);
    bar.setAttribute('aria-valuemin', '0');
    bar.setAttribute('aria-valuemax', '100');
    const fill = document.createElement('span');
    fill.className = check.percent === null ? 'jobs-bar-fill is-indeterminate' : 'jobs-bar-fill';
    fill.style.width = `${check.percent === null ? 40 : check.percent}%`;
    if (check.percent !== null) bar.setAttribute('aria-valuenow', String(Math.round(check.percent)));
    bar.append(fill);
    el.replaceChildren(text, bar);
  });
}

async function _tick() {
  _askedAt = Date.now();
  let data;
  try {
    data = await api.get('/api/jobs');
  } catch {
    return;
  }
  _checks = checksOf(data);
  paint();
  _quiet = Object.keys(_checks).length ? 0 : _quiet + 1;
  if (_quiet >= 3 || !(_root && _root.isConnected)) stop(); // nothing runs (or the page went): asks no more
}

/** Starts reading the checks for the cards under `root`, at once and every few seconds while one runs. */
export function watch(root) {
  _root = root;
  paint(root);
  _quiet = 0;
  if (_timer) return;
  _tick();
  _timer = setInterval(_tick, EVERY_MS);
}

/** After the cards were drawn again: their progress at once, and a look for a running check now
 * and then (one started elsewhere, or before the page opened). */
export function refresh(root) {
  _root = root;
  paint(root);
  if (!_timer && Date.now() - _askedAt > LOOK_AGAIN_MS) watch(root);
}

export function stop() {
  if (_timer) clearInterval(_timer);
  _timer = null;
}
