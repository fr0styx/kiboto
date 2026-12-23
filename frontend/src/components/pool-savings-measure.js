/**
 * Measure savings on a btrfs pool (later-compression), loaded on the first click: it asks first (a
 * measurement reads every file on the pool and wakes sleeping drives), starts it, shows it under way
 * and asks again every few seconds until it ends; Cancel ends it. The pool's item is drawn with what
 * the page gave (withDrawing), so this imports only modules that are chunks of their own.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { showConfirmToast, showToast } from '../toast.js';

const EVERY_MS = 5000;
/** @type {(pool: any) => string} */
let draw = () => '';
const names = new Map(); // pool id -> its name, for the item drawn again
const running = new Set(); // pools measured now, asked about every few seconds
let timer = null;

const url = (id) => `/api/storage/pools/${encodeURIComponent(id)}/compress-savings`;

function items(id) {
  return [...document.querySelectorAll('.pool-measure')].filter(
    (el) => /** @type {HTMLElement} */ (el).dataset.poolId === id
  );
}

/** Draws the pool's item again from what the server said about it. */
export function paint(id, state) {
  const markup = draw({ id, name: names.get(id) || id, compress_savings: { shown: false, ...state } });
  for (const el of items(id)) {
    const tpl = document.createElement('template');
    tpl.innerHTML = markup;
    const fresh = tpl.content.firstElementChild;
    if (fresh) el.replaceWith(fresh);
  }
  if (state?.measuring) running.add(id);
  else running.delete(id);
}

async function tick() {
  for (const id of [...running]) {
    if (!items(id).length) {
      running.delete(id); // the page went
      continue;
    }
    try {
      paint(id, await api.get(url(id)));
    } catch {
      // asked again at the next tick
    }
  }
  if (!running.size) stop();
}

/** Follows the measurements under way in the items under `root` (the page drawn while one runs). */
export function watch(root = document) {
  root.querySelectorAll('.pool-measure').forEach((node) => {
    const el = /** @type {HTMLElement} */ (node);
    const id = el.dataset.poolId || '';
    const named = /** @type {HTMLElement | null} */ (el.querySelector('[data-pool-name]'));
    if (id && named?.dataset.poolName) names.set(id, named.dataset.poolName);
    if (id && el.querySelector('.jobs-bar')) running.add(id);
  });
  if (running.size && !timer) timer = setInterval(tick, EVERY_MS);
}

export function stop() {
  if (timer) clearInterval(timer);
  timer = null;
}

function measure(id, pool) {
  showConfirmToast(
    t('psave.ask_title', 'Measure savings on “{pool}”', { pool }),
    t('psave.ask', 'This reads every file on the pool. It can take a long time and wakes sleeping drives.'),
    async () => {
      try {
        paint(id, await api.post(`${url(id)}/measure`, {}));
        watch();
        showToast(t('psave.started', 'Measuring “{pool}”. The result shows here when it is done.', { pool }), 'info');
      } catch (err) {
        showToast(
          t('psave.start_failed', 'The measurement of “{pool}” was not started: {error}', {
            pool,
            error: err?.message || '',
          }),
          'error'
        );
      }
    },
    null,
    { okText: t('psave.measure', 'Measure savings') }
  );
}

async function cancel(id, pool) {
  try {
    paint(id, await api.post(`${url(id)}/cancel`, {}));
    watch();
  } catch (err) {
    showToast(
      t('psave.cancel_failed', 'The measurement of “{pool}” was not stopped: {error}', {
        pool,
        error: err?.message || '',
      }),
      'error'
    );
  }
}

/** A click on Measure savings, Measure again or Cancel in a pool's details. */
export function onClick(btn) {
  const id = btn.dataset.poolId || '';
  const pool = btn.dataset.poolName || id;
  if (!id) return;
  names.set(id, pool);
  if (btn.classList.contains('btn-pool-measure-cancel')) cancel(id, pool);
  else measure(id, pool);
}

/** This module's actions, drawing pool items with `fn` (pool-savings.js' savingsHtml). */
export function withDrawing(fn) {
  draw = fn;
  return { onClick, watch, paint, stop };
}
