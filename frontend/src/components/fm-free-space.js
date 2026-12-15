// File Explorer's Free up space (D3): files kept more than once, of every kind (videos, photos,
// music, documents, the rest), in every folder the person may read. Kiboto looks only when the
// person presses Find duplicates (a job in Jobs, with Stop); it reads every one of those folders,
// so the button says that sleeping drives wake up. The last result is kept for each person, the
// sets that free the most space first; a set keeps one copy and its others go to the Recycle Bin.
import { api } from '../api.js';
import { loadTexts, t } from '../i18n.js';
import { html } from '../html.js';
import { formatBytes, formatDateTime } from '../format.js';
import { showToast } from '../toast.js';
import { watchSideScroll } from '../side-scroll.js';
import { setHtml, keptIn, confirmMove, withoutMoved, pick } from './dup-sets.js';
// this window's words, before anything of it draws (langsplit-a; frontend/scripts/locale-parts.mjs)
await loadTexts('files');

const WIN_ID = 'fm-free-space';
const PAGE = 50;
const FLOORS = [64 * 1024, 1024 * 1024, 10 * 1024 * 1024, 100 * 1024 * 1024];
const S = { data: null, sets: [], timer: 0, floor: 1024 * 1024 };

function startHtml(running) {
  if (running) {
    return html`<div class="kb-row" data-fsp-running><span class="kb-muted">${t('fsp.running', 'Looking for copies… It carries on in Jobs if you close this.')}</span>
      <button type="button" class="btn-pill-toggle is-small" data-fsp-stop>${t('fsp.stop', 'Stop')}</button></div>`;
  }
  const options = FLOORS.map(
    (b) => html`<option value="${b}" ${b === S.floor ? 'selected' : ''}>${formatBytes(b)}</option>`
  );
  return html`<p class="kb-muted">${t('fsp.reads_all', 'Finding duplicates reads every folder you may open, so drives that sleep wake up. Nothing runs by itself.')}</p>
    <div class="kb-row"><button type="button" class="btn-pill-toggle is-primary" data-fsp-find>${S.data?.result ? t('fsp.find_again', 'Find duplicates again') : t('space.duplicates', 'Find duplicates')}</button>
      <label class="kb-muted">${t('fsp.floor', 'Leave out files under')} <select data-fsp-floor>${options}</select></label></div>`;
}

function summaryHtml(r) {
  const notes = [];
  if (r.complete === false)
    notes.push(t('fsp.partial', 'The search stopped before the end: only part of your folders was looked at.'));
  if (r.errors)
    notes.push(t('fsp.errors', 'Files that could not be read or changed during the search: {n}', { n: r.errors }));
  return html`<p>${t('dup.summary', '{groups, plural, one {# set of copies} other {# sets of copies}}; {size} could be freed.', { groups: r.total_sets, size: formatBytes(r.wasted_bytes) })}
    <span class="kb-muted">${t('fsp.when', 'Looked {when}', { when: formatDateTime((r.scanned_at || 0) * 1000) })}</span></p>
    ${notes.map((n) => html`<p class="kb-muted">${n}</p>`)}`;
}

/** The window's body: the button (or the search running), then the last result. */
export function bodyHtml(data, sets) {
  const r = data?.result;
  const parts = [startHtml(Boolean(data?.running))];
  if (!r) {
    parts.push(
      html`<p class="kb-muted">${t('fsp.intro', 'Finds files kept more than once in every folder you may open: videos, photos, music, documents and every other kind.')}</p>`
    );
    return html`${parts}`;
  }
  parts.push(summaryHtml(r));
  if (!sets.length) {
    parts.push(html`<p class="kb-muted">${t('fsp.none', 'No copies found.')}</p>`);
    return html`${parts}`;
  }
  if (sets.length > 1)
    parts.push(
      html`<div class="kb-row"><button type="button" class="btn-pill-toggle" data-fsp-all>${t('fsp.move_all', 'Move the other copies of every set shown to the recycle bin')}</button></div>`
    );
  parts.push(html`${sets.map((s) => setHtml(s))}`);
  if ((r.shown_sets || 0) > sets.length)
    parts.push(
      html`<button type="button" class="btn-pill-toggle" data-fsp-more>${t('fsp.more', 'Show more ({shown} of {total})', { shown: sets.length, total: r.shown_sets })}</button>`
    );
  return html`${parts}`;
}

const host = () => document.getElementById(WIN_ID);

function render() {
  const h = host();
  if (!h) return;
  h.querySelector('.dup-body').innerHTML = bodyHtml(S.data, S.sets);
  for (const row of h.querySelectorAll('.dup-strip')) watchSideScroll(/** @type {HTMLElement} */ (row)); // phones: a strip
}

async function load(offset = 0) {
  clearTimeout(S.timer);
  try {
    const data = await api.get(`/api/fs/duplicates?offset=${offset}&limit=${PAGE}`);
    S.sets = offset ? [...S.sets, ...(data.result?.sets || [])] : data.result?.sets || [];
    S.data = data;
  } catch (e) {
    const h = host();
    if (h)
      h.querySelector('.dup-body').innerHTML =
        html`<p class="kb-muted">${t('dup.load_failed', "Couldn't load the duplicates.")} ${e?.message || ''}</p>`;
    return;
  }
  render();
  if (S.data.running && host()?.classList.contains('open')) S.timer = window.setTimeout(() => load(0), 2000);
}

async function find() {
  try {
    await api.post('/api/fs/duplicates/scan', { min_size: S.floor });
  } catch (e) {
    showToast(t('space.failed', "Couldn't start: {error}", { error: e?.message || '' }), 'error');
    return;
  }
  S.data = { ...(S.data || {}), running: true };
  render();
  S.timer = window.setTimeout(() => load(0), 1500);
}

async function stop() {
  if (!S.data?.job_id) return;
  try {
    await api.post(`/api/jobs/${encodeURIComponent(S.data.job_id)}/cancel`, {});
  } catch (e) {
    showToast(e?.message || '', 'error');
  }
  load(0);
}

function close(h) {
  clearTimeout(S.timer);
  h.classList.remove('open');
}

function onClick(h, e) {
  const el = /** @type {HTMLElement} */ (e.target);
  if (el === h || el.closest('[data-close]')) return close(h);
  if (el.closest('[data-fsp-find]')) return find();
  if (el.closest('[data-fsp-stop]')) return stop();
  if (el.closest('[data-fsp-more]')) return load(S.sets.length);
  const picked = /** @type {HTMLElement|null} */ (el.closest('[data-dup-pick]'));
  if (picked) return pick(picked, S.sets);
  const one = el.closest('[data-dup-move]');
  const chosen = one
    ? S.sets.filter((s) => s.id === one.getAttribute('data-dup-move'))
    : el.closest('[data-fsp-all]')
      ? S.sets
      : null;
  if (!chosen) return;
  confirmMove(
    'files',
    chosen,
    keptIn(h, chosen),
    (results) => {
      const before = S.sets.length;
      S.sets = withoutMoved(S.sets, results);
      if (S.data?.result)
        S.data.result.shown_sets = Math.max(0, (S.data.result.shown_sets || 0) - (before - S.sets.length));
      render();
    },
    { restored: () => load(0) }
  );
}

function windowEl() {
  let h = host();
  if (h) return h;
  h = document.createElement('div');
  h.id = WIN_ID;
  h.className = 'smart-modal-backdrop';
  h.style.zIndex = '10020'; // above Mission Control, as File Explorer's other panels
  h.innerHTML = html`<div class="smart-modal-window dup-window" role="dialog" aria-modal="true" aria-labelledby="fm-free-space-title">
    <div class="smart-modal-header">
      <span class="smart-modal-title" id="fm-free-space-title"><span aria-hidden="true">🧹</span> ${t('fsp.title', 'Free up space')}</span>
      <div class="os-window-controls">
        <button type="button" class="win-btn close-btn" data-close title="${t('diagnostics.close_btn', 'Close')}" data-i18n-title="diagnostics.close_btn" aria-label="${t('diagnostics.close_btn', 'Close')}" data-i18n-aria-label="diagnostics.close_btn"></button>
      </div>
    </div>
    <div class="smart-modal-body dup-body" aria-live="polite"></div>
  </div>`;
  document.body.appendChild(h);
  h.addEventListener('click', (e) => onClick(h, e));
  h.addEventListener('change', (e) => {
    const sel = /** @type {HTMLSelectElement} */ (e.target);
    if (sel.matches?.('[data-fsp-floor]')) S.floor = Number(sel.value) || S.floor;
  });
  h.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') close(h);
  });
  return h;
}

/** Opens Free up space over File Explorer: the last result, or the button to look. */
export async function openFreeSpace() {
  const h = windowEl();
  h.querySelector('.dup-body').innerHTML = html`<p class="kb-muted">${t('dup.loading', 'Looking for copies…')}</p>`;
  h.classList.add('open');
  /** @type {HTMLElement} */ (h.querySelector('[data-close]')).focus();
  await load(0);
  return h;
}

export function _reset() {
  clearTimeout(S.timer);
  Object.assign(S, { data: null, sets: [], timer: 0, floor: 1024 * 1024 });
}
