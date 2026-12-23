// Kib › Paperwork (later-paperwork, the KibPaperwork board): the bills, receipts, contracts and
// statements Kib recognised in the files the person may read, with the date and total it found in each,
// a folder to file it in ("Paperwork › 2026 › Utilities") that the person moves it to or changes first,
// the kinds and the year as filters, and the totals per month beside them (a month filters too). Nothing
// is ever moved by itself: Move is the person's own choice, done through Files' routes with their rights.
// Kids look but don't file. Off until the person turns it on in Kib's settings, where this module
// also draws its switch. Words of their own ("kibpaper").
import { api } from '../../api.js';
import { KibotoEventBus } from '../../event-bus.js';
import { t, loadTexts } from '../../i18n.js';
import { escapeHtml } from '../../utils.js';
import { showToast } from '../../toast.js';
import { formatDate, formatNumber } from '../../format.js';
import { ki } from '../kib-icons.js';
import '../../styles/kib-paperwork.css';

await loadTexts('kibpaper');

const esc = (s) => escapeHtml(String(s ?? ''));
export const PANE = 'kib-pane-paper';
const TAB = 'kib-tab-paper';
export const PHONE_BTN = 'kib-phone-paper';
export const KINDS = ['bill', 'statement', 'contract'];

/** What the person chose: the kind, the year and the month; the last answer. */
const S = { kind: '', year: '', month: '', /** @type {any} */ last: null };

const kindWord = (k) =>
  ({
    bill: t('kpw.kind_bill', 'Bills and receipts'),
    statement: t('kpw.kind_statement', 'Statements'),
    contract: t('kpw.kind_contract', 'Contracts'),
  })[k] || t('kpw.kind_all', 'All');

/** The words of a subject, for the folder offered. */
export function subjectWord(cat) {
  return (
    {
      tax: t('kpw.cat_tax', 'Tax'),
      utilities: t('kpw.cat_utilities', 'Utilities'),
      insurance: t('kpw.cat_insurance', 'Insurance'),
      medical: t('kpw.cat_medical', 'Medical'),
      banking: t('kpw.cat_banking', 'Banking'),
      housing: t('kpw.cat_housing', 'Housing'),
      receipts: t('kpw.cat_receipts', 'Receipts'),
      legal: t('kpw.cat_legal', 'Legal'),
      warranty: t('kpw.cat_warranty', 'Warranty'),
      education: t('kpw.cat_education', 'Education'),
      travel: t('kpw.cat_travel', 'Travel'),
      identity: t('kpw.cat_identity', 'Identity'),
    }[cat] || t('kpw.cat_general', 'Other')
  );
}

/** The folder offered for a document, inside its shared or own folder: Paperwork/2026/Utilities. */
export function suggestedFolder(it, now = new Date()) {
  const year = it.year || String(now.getFullYear());
  return [t('kpw.folder', 'Paperwork'), year, subjectWord(it.category)].join('/');
}

/** A folder the person typed, made safe: no empty parts, no "." or "..", no leading slash. */
export function cleanFolder(text) {
  const parts = String(text || '')
    .split('/')
    .map((p) => p.trim())
    .filter(Boolean);
  if (!parts.length || parts.some((p) => p === '.' || p === '..' || p.length > 120)) return '';
  return parts.slice(0, 6).join('/');
}

const sameFolder = (a, b) => a.toLowerCase() === b.toLowerCase();

/** "84,20 €" in the reader's language; the plain number when the currency is unknown. */
export function money(amount, currency) {
  if (amount === null || amount === undefined) return '';
  try {
    return currency
      ? formatNumber(amount, { style: 'currency', currency })
      : formatNumber(amount, { minimumFractionDigits: 2 });
  } catch {
    return `${formatNumber(amount, { minimumFractionDigits: 2 })} ${currency}`;
  }
}

/** "14 Mar 2026" from 2026-03-14, as a local day (never a day off by the time zone). */
export function dayWords(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || '');
  return m ? formatDate(new Date(+m[1], +m[2] - 1, +m[3])) : t('kpw.no_date', 'No date found');
}

export function monthWords(ym) {
  const m = /^(\d{4})-(\d{2})$/.exec(ym || '');
  return m ? formatDate(new Date(+m[1], +m[2] - 1, 1), { month: 'long', year: 'numeric' }) : ym;
}

const totalsWords = (totals) =>
  (totals || []).map((x) => money(x.amount, x.currency === '?' ? '' : x.currency)).join(' · ');

function chipsHtml(counts) {
  const all = KINDS.reduce((n, k) => n + (counts?.[k] || 0), 0);
  const chip = (k, n) =>
    `<button type="button" class="kpw-chip${S.kind === k ? ' active' : ''}" data-kpw-kind="${k}" aria-pressed="${S.kind === k}">${esc(kindWord(k))} <span class="kpw-n">${n}</span></button>`;
  return chip('', all) + KINDS.map((k) => chip(k, counts?.[k] || 0)).join('');
}

function yearHtml(years) {
  const opt = (v, words) => `<option value="${esc(v)}"${S.year === v ? ' selected' : ''}>${esc(words)}</option>`;
  return `<select class="kpw-year" data-kpw="year" aria-label="${esc(t('kpw.year', 'Year'))}">${opt('', t('kpw.all_years', 'All years'))}${(years || []).map((y) => opt(y, y)).join('')}</select>`;
}

function rowHtml(it, mayMove) {
  const offer = suggestedFolder(it);
  const filed = it.folder && sameFolder(it.folder, offer);
  const where = it.folder ? it.folder.split('/').join(' › ') : t('kpw.top', 'the top of the folder');
  const meta = [it.sender, dayWords(it.date)].filter(Boolean).join(' · ');
  let file = `<span class="kpw-where">${esc(t('kpw.in', 'In: {folder}', { folder: where }))}</span>`;
  if (filed)
    file = `<span class="kpw-where is-filed">${ki('check', 14)}${esc(t('kpw.filed', 'Filed in {folder}', { folder: offer.split('/').join(' › ') }))}</span>`;
  else if (mayMove)
    file = `<span class="kpw-where">${esc(t('kpw.offer', 'Suggested: {folder}', { folder: offer.split('/').join(' › ') }))}</span>
      <span class="kpw-acts">
        <button type="button" class="btn-pill-toggle is-small is-primary" data-kpw-move="${it.id}">${esc(t('kpw.move', 'Move there'))}</button>
        <button type="button" class="btn-pill-toggle is-small" data-kpw-change="${it.id}">${esc(t('kpw.change', 'Change…'))}</button>
      </span>`;
  return `<li class="kpw-row" data-kpw-id="${it.id}">
      <span class="kpw-ico" aria-hidden="true">${ki('doc', 18)}</span>
      <span class="kpw-main">
        <button type="button" class="kpw-name" data-kpw-open="${it.id}">${esc(it.name)}</button>
        <span class="kpw-meta">${esc(kindWord(it.kind))} · ${esc(meta)}</span>
        <span class="kpw-file">${file}</span>
      </span>
      <span class="kpw-amount">${esc(money(it.amount, it.currency))}</span>
    </li>`;
}

function monthsHtml(months) {
  if (!months?.length) return `<p class="kpw-note">${esc(t('kpw.no_months', 'No dates found yet.'))}</p>`;
  return `<ul class="kpw-months">${months
    .map(
      (
        m
      ) => `<li><button type="button" class="kpw-month${S.month === m.month ? ' active' : ''}" data-kpw-month="${esc(m.month)}" aria-pressed="${S.month === m.month}">
        <span class="kpw-month-name">${esc(monthWords(m.month))}</span>
        <span class="kpw-month-n">${esc(t('kpw.docs', 'Documents: {count}', { count: m.count }))}</span>
        <span class="kpw-month-sum">${esc(totalsWords(m.totals) || '—')}</span>
      </button></li>`
    )
    .join('')}</ul>`;
}

/** The whole view from an answer of GET /api/ai/paperwork. */
export function paperHtml(res) {
  const items = res?.items || [];
  const list = items.length
    ? `<ul class="kpw-list">${items.map((it) => rowHtml(it, res.may_move)).join('')}</ul>`
    : `<p class="kpw-empty">${esc(
        S.kind || S.year || S.month
          ? t('kpw.none_here', 'Nothing of that kind here. Try another filter.')
          : t('kpw.none', 'Kib has not found bills, receipts, contracts or statements in your files yet.')
      )}</p>`;
  const month = S.month
    ? `<button type="button" class="kpw-chip active" data-kpw-month="${esc(S.month)}" aria-pressed="true">${esc(monthWords(S.month))} ${ki('close', 12)}</button>`
    : '';
  return `<div class="kpw-head">
      <div class="kpw-chips" role="group" aria-label="${esc(t('kpw.kinds', 'Kinds'))}">${chipsHtml(res?.counts)}${month}</div>
      ${yearHtml(res?.years)}
    </div>
    <p class="kpw-note">${esc(
      res?.may_move
        ? t('kpw.lead', 'From the files Kib has read that you may open. Nothing moves until you choose Move there.')
        : t('kpw.lead_look', 'From the files Kib has read that you may open.')
    )}</p>
    <div class="kpw-body">
      <section class="kpw-docs" aria-label="${esc(t('kpw.title', 'Paperwork'))}">${list}</section>
      <aside class="kpw-side" aria-labelledby="kpw-months-h">
        <h3 class="kpw-h" id="kpw-months-h">${esc(t('kpw.per_month', 'Totals per month'))}</h3>
        ${monthsHtml(res?.months)}
      </aside>
    </div>`;
}

/** The line shown when the paperwork could not be read. */
function failedHtml(err) {
  return `<p class="kpw-empty is-error" role="alert">${esc(t('kpw.failed', 'The paperwork could not be read: {why}', { why: err?.message || '' }))}</p>`;
}

/** Draws the view again from the server, with the filters chosen. */
export async function drawPaperwork(pane = document.getElementById(PANE)) {
  if (!pane) return null;
  const q = new URLSearchParams();
  if (S.kind) q.set('kind', S.kind);
  if (S.year) q.set('year', S.year);
  if (S.month) q.set('month', S.month);
  let res;
  try {
    res = await api.get(`/api/ai/paperwork${q.toString() ? `?${q}` : ''}`);
  } catch (err) {
    pane.innerHTML = failedHtml(err);
    return null;
  }
  S.last = res;
  pane.innerHTML = res?.on
    ? paperHtml(res)
    : `<p class="kpw-empty">${esc(t('kpw.off', 'Paperwork is off. Turn it on in Kib’s settings.'))}</p>`;
  return res;
}

/** Makes each folder of `rel` inside `root` (one at a time: Files makes one level per call). */
async function makeFolders(root, rel) {
  let at = root;
  for (const part of rel.split('/')) {
    at = `${at}/${part}`;
    try {
      await api.post('/api/mkdir', { path: at });
    } catch (err) {
      if (!/exist/i.test(String(err?.message || ''))) throw err;
    }
  }
  return at;
}

/** Moves one document into `rel` inside its root, through Files' own route and the person's rights. */
export async function moveTo(it, rel) {
  const dest = await makeFolders(it.root, rel);
  const res = await api.post('/api/fs/transfer', {
    sources: [it.path],
    destination_dir: dest,
    action: 'move',
    collision_policy: 'keep_both',
  });
  const landed = res?.destinations && typeof res.destinations[it.path] === 'string' ? res.destinations[it.path] : '';
  return landed || `${dest}/${it.name}`;
}

async function move(pane, it, rel) {
  const clean = cleanFolder(rel);
  if (!clean) {
    showToast(t('kpw.bad_folder', 'Type a folder like Paperwork/2026/Utilities.'), 'warn');
    return false;
  }
  let landedPath = `${it.root}/${clean}/${it.name}`;
  try {
    const out = await moveTo(it, clean);
    if (out) landedPath = out;
  } catch (err) {
    showToast(t('kpw.not_moved', '{name} was not moved: {why}', { name: it.name, why: err?.message || '' }), 'error');
    return false;
  }
  const landedName = landedPath.split('/').pop() || it.name;
  showToast(
    t('kpw.moved', '{name} moved to {folder}.', { name: landedName, folder: clean.split('/').join(' › ') }),
    'success'
  );
  it.path = landedPath;
  it.name = landedName;
  it.folder = clean;
  const row = pane.querySelector(`[data-kpw-id="${it.id}"]`);
  if (row) row.outerHTML = rowHtml({ ...it, folder: clean }, S.last?.may_move);
  return true;
}

/** Change…: the folder to move to, inside the same shared or own folder, with Move and Cancel. */
function changeHtml(it, id) {
  return `<label class="kpw-to-label" for="${esc(id)}">${esc(t('kpw.to', 'Move to (inside {root})', { root: it.root.split('/').pop() || '/' }))}</label>
    <span class="kpw-to">
      <input type="text" class="kpw-to-in" id="${esc(id)}" value="${esc(suggestedFolder(it))}" spellcheck="false" autocomplete="off">
      <button type="button" class="btn-pill-toggle is-small is-primary" data-kpw-move-to="${esc(it.id)}">${esc(t('kpw.move_short', 'Move'))}</button>
      <button type="button" class="btn-pill-toggle is-small" data-kpw-cancel="${esc(it.id)}">${esc(t('kpw.cancel', 'Cancel'))}</button>
    </span>`;
}

function openChange(pane, it) {
  const file = pane.querySelector(`[data-kpw-id="${it.id}"] .kpw-file`);
  if (!file) return;
  const id = `kpw-to-${it.id}`;
  file.innerHTML = changeHtml(it, id);
  /** @type {HTMLInputElement | null} */ (file.querySelector('input'))?.focus();
}

/** The pane's clicks and the year (once per pane). */
export function bindPaperwork(pane) {
  if (!pane || pane.dataset.kpwBound) return;
  pane.dataset.kpwBound = '1';
  const item = (id) => (S.last?.items || []).find((x) => String(x.id) === String(id));
  pane.addEventListener('click', (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest('button');
    if (!el) return;
    const d = el.dataset;
    if (d.kpwKind !== undefined) {
      S.kind = d.kpwKind;
      drawPaperwork(pane);
    } else if (d.kpwMonth !== undefined) {
      S.month = S.month === d.kpwMonth ? '' : d.kpwMonth;
      drawPaperwork(pane);
    } else if (d.kpwMove) {
      const it = item(d.kpwMove);
      if (it) move(pane, it, suggestedFolder(it));
    } else if (d.kpwChange) {
      const it = item(d.kpwChange);
      if (it) openChange(pane, it);
    } else if (d.kpwMoveTo) {
      const it = item(d.kpwMoveTo);
      const box = /** @type {HTMLInputElement | null} */ (pane.querySelector(`#kpw-to-${d.kpwMoveTo}`));
      if (it && box) move(pane, it, box.value);
    } else if (d.kpwCancel) {
      const it = item(d.kpwCancel);
      const row = pane.querySelector(`[data-kpw-id="${d.kpwCancel}"]`);
      if (it && row) row.outerHTML = rowHtml(it, S.last?.may_move);
    } else if (d.kpwOpen) {
      const it = item(d.kpwOpen);
      if (it)
        /** @type {any} */ (window).openFilePreviewModal?.(it.path, it.name, { standbySafe: true, fileId: it.id });
    }
  });
  pane.addEventListener('change', (e) => {
    const el = /** @type {HTMLSelectElement} */ (e.target);
    if (el.dataset.kpw === 'year') {
      S.year = el.value;
      S.month = '';
      drawPaperwork(pane);
    }
  });
}

/** Whether the person turned Paperwork on (their own setting, off unless they did). */
export function paperworkOn() {
  return /** @type {any} */ (globalThis).kibotoUser?.preferences?.kib?.paperwork === true;
}

/** The Paperwork tab of the window's tab row. */
const tabHtml = () =>
  `<button type="button" class="kibw-tab" role="tab" aria-selected="false" tabindex="-1" id="${esc(TAB)}" data-kib-tab="${esc(PANE)}" aria-controls="${esc(PANE)}">${esc(t('kpw.title', 'Paperwork'))}</button>`;

/** The Paperwork pane, hidden until its tab is chosen. */
const paneHtml = () => `<div id="${esc(PANE)}" class="kpw-pane" role="tabpanel" aria-labelledby="${esc(TAB)}"></div>`;

/**
 * Puts the Paperwork tab and pane in the Kib window when the person turned it on, or takes them out.
 * @param {HTMLElement} win the Kib window
 * @param {(pane: string) => void} show the window's own pane switch
 */
export function syncPaperTab(win, show) {
  const tabs = win.querySelector('.kibw-tabs');
  const body = win.querySelector('.kib-window-body');
  let tab = /** @type {HTMLElement | null} */ (win.querySelector(`#${TAB}`));
  let pane = document.getElementById(PANE);
  let phoneBtn = /** @type {HTMLElement | null} */ (win.querySelector(`#${PHONE_BTN}`));
  if (!paperworkOn()) {
    const wasOpen = tab?.getAttribute('aria-selected') === 'true';
    tab?.remove();
    pane?.remove();
    phoneBtn?.remove();
    if (wasOpen) show('mgmt-pane-ai-chat');
    return false;
  }
  if (!tab && tabs) {
    tabs.insertAdjacentHTML('beforeend', tabHtml());
    tab = /** @type {HTMLElement} */ (win.querySelector(`#${TAB}`));
    tab.addEventListener('click', () => show(PANE));
  }
  // a phone has no tab row (KibPaperworkPhone board): Paperwork is a button in its own row, beside the settings
  const phoneTop = win.querySelector('.kibw-phone-top');
  if (!phoneBtn && phoneTop) {
    const words = esc(t('kpw.title', 'Paperwork'));
    const btn = `<button type="button" class="kibw-ico" id="${PHONE_BTN}" aria-pressed="false" aria-label="${words}" title="${words}">${ki('doc', 20)}</button>`;
    const gear = phoneTop.querySelector('[data-kibw="phone-settings"]');
    if (gear) gear.insertAdjacentHTML('beforebegin', btn);
    else phoneTop.insertAdjacentHTML('beforeend', btn);
    phoneBtn = /** @type {HTMLElement} */ (win.querySelector(`#${PHONE_BTN}`));
    phoneBtn.addEventListener('click', () =>
      show(phoneBtn?.getAttribute('aria-pressed') === 'true' ? 'mgmt-pane-ai-chat' : PANE)
    );
  }
  if (!pane && body) {
    body.insertAdjacentHTML('beforeend', paneHtml());
    pane = document.getElementById(PANE);
    if (pane) pane.style.display = 'none'; // markTabs shows it
  }
  bindPaperwork(/** @type {HTMLElement} */ (pane));
  return true;
}

/** Kib's settings › My files: the Paperwork switch (off unless the person turns it on). */
export function paperSwitchHtml(on) {
  return `<label class="kibs-row" for="kibs-paper">
      <span class="kibs-row-words"><b>${esc(t('kpw.switch', 'Paperwork view'))}</b><span>${esc(t('kpw.switch_2', 'A Paperwork tab with the bills, receipts, contracts and statements Kib found, their dates and totals.'))}</span></span>
      <input class="kibc-switch" type="checkbox" role="switch" id="kibs-paper"${on ? ' checked' : ''}>
    </label>`;
}

/**
 * Puts the switch in Kib's settings and saves it; the window's tab follows.
 * @param {HTMLElement} box Kib's settings
 * @param {(change: object) => Promise<any>} save saves the person's Kib settings
 * @param {() => void} [after] after a change was saved
 */
export function mountPaperSwitch(box, save, after = () => {}) {
  const spot = box.querySelector('[data-kibs-paper]');
  if (!spot) return false;
  spot.innerHTML = paperSwitchHtml(paperworkOn());
  const input = /** @type {HTMLInputElement} */ (spot.querySelector('#kibs-paper'));
  input.addEventListener('change', async () => {
    try {
      await save({ paperwork: input.checked });
      after();
    } catch (err) {
      input.checked = !input.checked;
      showToast(t('kpw.not_saved', 'Not saved: {why}', { why: err?.message || '' }), 'error');
    }
  });
  return true;
}

/** Clears cached paperwork filters and results on sign-out. */
export function reset() {
  Object.assign(S, { kind: '', year: '', month: '', last: null });
}

KibotoEventBus.on?.('auth:logout', reset);

export function _resetForTesting() {
  reset();
}
