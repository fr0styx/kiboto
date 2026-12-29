/**
 * The files a pool error damaged (mkt-b): "These files were damaged", each with where it is, its
 * size and when the check found it, and "Put back an earlier version", "Open folder" and "Mark as
 * handled". Opened from Drive Health's checks, the Overview's alert and the alert's notification
 * (#/drives/damaged). Loaded on demand.
 *
 * Who sees what and who may do what is the server's (backend/api/damaged_files.py): the page draws
 * only the actions each file's answer allows. Put back takes the newest copy that reads back whole
 * (snapshots, then Kiboto's backups, newest first) and lays it beside the file as
 * "<name> (restored)"; "Replace the damaged file" asks once, and the damaged file goes to the
 * Recycle Bin. It runs as a job (Jobs); the row says how it went.
 */
import '../styles/drive-tools-lazy.css';
import { api } from '../api.js';
import { isSwrSame, readSwr, writeSwr } from '../app-swr.js';
import { KibotoEventBus } from '../event-bus.js';
import { html, raw } from '../html.js';
import { loadTexts, t } from '../i18n.js';
import { checkWarning } from './damaged-checks.js';
import { formatBytes, formatDate } from '../format.js';
import { showConfirmToast } from '../toast.js';

await loadTexts('dmgfiles');

const LIST_URL = '/api/storage/damaged-files/list';
const POLL_MS = 2000;
const NO_FILE = ['metadata', 'object', 'snapshot_copy', 'unreachable'];
const TICK =
  '<svg class="dmf-tick" viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M5 12l5 5 9-10"/></svg>';

const dayOf = (ts) => formatDate(Number(ts), { day: 'numeric', month: 'short' });

/** The checks' last date, the newest of the pools'. */
function lastCheck(data) {
  return Number(data?.checked_at) || 0;
}

/** What the list says when there is nothing to list, or above it. */
export function summaryText(data) {
  const warning = checkWarning(data);
  if (warning) return warning;
  const at = lastCheck(data);
  const n = (data?.items || []).filter((i) => !i.handled).length;
  if (n)
    return at
      ? t('dmf.some_on', 'Damaged files found in the last check, {date}: {n}', { date: dayOf(at), n })
      : t('dmf.some', 'Damaged files found: {n}', { n });
  if (!(data?.checks || []).some((c) => c.state)) return '';
  return at
    ? t('dmf.none_on', 'No damaged files found in the last check, {date}.', { date: dayOf(at) })
    : t('dmf.none_yet', 'No check of the pools has run yet.');
}

/** Where a file is, in the household's words: "Photos › 2024", "Sam’s private folder › Tax". */
export function whereText(item) {
  const w = item?.where || {};
  let top = '';
  if (w.kind === 'home') top = t('dmf.home_of', 'Private folder of {name}', { name: w.name });
  else if (w.kind === 'share') top = w.name;
  return [top, ...(w.folders || [])].filter(Boolean).join(' › ');
}

/** The row's name: the file's, or what the damaged thing is when it has none. */
export function nameText(item) {
  if (item.kind === 'metadata') return t('dmf.k_metadata', 'Pool metadata');
  if (item.kind === 'object') return t('dmf.k_object', 'A file without a name');
  return item.name || item.raw || t('dmf.k_unknown', 'A damaged file');
}

/** Why a row offers nothing to put back, or ''. */
export function noteText(item) {
  switch (item.kind) {
    case 'metadata':
      return t('dmf.n_metadata', 'Pool metadata, no file to put back. Run the check again after your next backup.');
    case 'object':
      return t('dmf.n_object', 'Deleted since, or named by ZFS only by a number: no file to put back.');
    case 'snapshot_copy':
      return t('dmf.n_snapshot', 'Only its copy in the snapshot {snap} is damaged. The file itself reads fine.', {
        snap: item.snapshot || '',
      });
    case 'unreachable':
      return t('dmf.n_unreachable', 'In a part of the pool Kiboto can’t open, so it can’t be put back here.');
    default:
      break;
  }
  if (item.where?.kind === 'other')
    return t('dmf.n_outside', 'Outside the shared folders, so it can’t be put back here.');
  if (item.gone) return t('dmf.n_gone', 'Not there any more. Putting it back brings an earlier version to its place.');
  return '';
}

/** Size, when found and the pool, as one line. */
export function metaText(item) {
  const parts = [];
  if (item.size != null) parts.push(formatBytes(item.size));
  if (item.found_at) parts.push(t('dmf.found_on', 'found {date}', { date: dayOf(item.found_at) }));
  if (item.pool) parts.push(t('dmf.pool', 'pool {name}', { name: item.pool }));
  return parts.join(' · ');
}

const ERRORS = {
  no_copy: () => t('dmf.e_no_copy', 'Nothing was put back: no snapshot or backup keeps a copy of this file.'),
  no_good_copy: () =>
    t('dmf.e_no_good_copy', 'Nothing was put back: every kept copy of this file is damaged too or can’t be read.'),
  no_room: () => t('dmf.e_no_room', 'Nothing was put back: there is not enough free space.'),
  no_bin: () =>
    t(
      'dmf.e_no_bin',
      'Nothing was replaced: this drive has no Trash for the damaged file. Put it back beside it instead.'
    ),
  too_many: () => t('dmf.e_too_many', 'Nothing was put back: too many restored copies are there already.'),
  broken: () => t('dmf.e_broken', 'Nothing was put back: something went wrong. Try again.'),
};

/** How the last Put back of this file went, in words, or ''. */
export function putBackText(p) {
  if (!p) return '';
  if (p.state === 'running') return t('dmf.p_running', 'Looking for a good copy…');
  if (p.state === 'failed') return (ERRORS[p.error] || ERRORS.broken)();
  const src = p.source || {};
  const date = src.when ? dayOf(src.when) : '';
  const name = String(p.to || '')
    .split('/')
    .pop();
  const from =
    src.kind === 'backup'
      ? t('dmf.p_from_backup', 'the backup “{name}” of {date}', { name: src.name || '', date })
      : t('dmf.p_from_snapshot', 'the snapshot of {date}', { date });
  return p.replaced
    ? t('dmf.p_replaced', 'Put back in its place from {from}. The damaged file is in Trash.', { from })
    : t('dmf.p_beside', 'Put back from {from} as “{name}”.', { from, name });
}

/** The name a copy beside the file gets, as the server gives it (a file's name is the same in
 *  every language, as "(version …)" of an earlier version is). */
export function besideName(item) {
  const name = String(item.name || '');
  const dot = name.lastIndexOf('.');
  const [stem, ext] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, ''];
  return `${stem} (restored)${ext}`;
}

function choiceHtml(item) {
  if (item.gone)
    return html`<div class="dmf-choice" role="group" aria-label="${t('dmf.put_back', 'Put back an earlier version')}" data-i18n-aria-label="dmf.put_back">
      <button type="button" class="btn-pill-toggle is-primary" data-dmf-go="beside" data-dmf-id="${item.id}">
        ${t('dmf.go_place', 'Put it back in its place')}
      </button>
    </div>`;
  return html`<div class="dmf-choice" role="group" aria-label="${t('dmf.put_back', 'Put back an earlier version')}" data-i18n-aria-label="dmf.put_back">
    <p class="dmf-hint">${t('dmf.choice_hint', 'The newest copy that reads back whole is used.')}</p>
    <button type="button" class="btn-pill-toggle is-primary" data-dmf-go="beside" data-dmf-id="${item.id}">
      ${t('dmf.go_beside', 'Put it beside, as “{name}”', { name: besideName(item) })}
    </button>
    ${
      item.can_replace
        ? html`<button type="button" class="btn-pill-toggle" data-dmf-go="replace" data-dmf-id="${item.id}">
          ${t('dmf.go_replace', 'Replace the damaged file')}
        </button>`
        : ''
    }
  </div>`;
}

/** One damaged file: its name, where, size and when found, what can be done, how a put back went.
 *  `mark`: whether this person may mark files as handled (the list's can_mark). */
export function itemHtml(item, opened = '', mark = true) {
  const note = noteText(item);
  const said = putBackText(item.put_back);
  const running = item.put_back?.state === 'running';
  // a file already put back offers no second Put back; the line above its buttons says where it went
  const done = item.put_back?.state === 'done';
  const folder = item.path ? item.path.slice(0, item.path.lastIndexOf('/')) || '/' : '';
  return html`<li class="dmf-item${item.handled ? ' is-handled' : ''}" data-dmf-row="${item.id}">
    <div class="dmf-what">
      <span class="dmf-name" translate="no">${nameText(item)}</span>
      ${whereText(item) ? html`<span class="dmf-where" translate="no">${whereText(item)}</span>` : ''}
      <span class="dmf-meta">${metaText(item)}</span>
      ${note ? html`<span class="dmf-note">${note}</span>` : ''}
    </div>
    ${said ? html`<p class="dmf-said${item.put_back?.state === 'failed' ? ' is-bad' : ''}${done ? ' is-done' : ''}" role="status">${done ? raw(TICK) : ''}<span>${said}</span></p>` : ''}
    <div class="dmf-acts">
      ${
        item.can_copy && !done && !NO_FILE.includes(item.kind)
          ? html`<button type="button" class="btn-pill-toggle is-primary" data-dmf-put="${item.id}" aria-expanded="${opened === item.id ? 'true' : 'false'}" title="${running ? t('dmf.p_running', 'Looking for a good copy…') : ''}" ${running ? 'disabled' : ''}>
            ${t('dmf.put_back', 'Put back an earlier version')}
          </button>`
          : ''
      }
      ${
        folder && !item.gone
          ? html`<button type="button" class="btn-pill-toggle" data-dmf-open="${folder}">${t('dmf.open_folder', 'Open folder')}</button>`
          : ''
      }
      ${
        mark
          ? html`<button type="button" class="btn-pill-toggle" data-dmf-handled="${item.id}" data-dmf-on="${item.handled ? '0' : '1'}">
            ${item.handled ? t('dmf.not_handled', 'Not handled yet') : t('dmf.handled', 'Mark as handled')}
          </button>`
          : ''
      }
    </div>
    ${opened === item.id && !running && !done ? choiceHtml(item) : ''}
  </li>`;
}

/** The whole dialog's body. `state`: {opened, showHandled, error}. */

/** Classifies a damaged item for filter pills: "handled", "recoverable", or "needs_backup". */
export function classifyDamagedItem(item) {
  if (!item) return 'needs_backup';
  if (item.handled) return 'handled';
  if (item.can_copy && !NO_FILE.includes(item.kind) && item.put_back?.state !== 'done') return 'recoverable';
  return 'needs_backup';
}

export function listHtml(data, state = {}) {
  const allItems = data?.items || [];
  const filter = state.filter || 'all';
  const recoverable = allItems.filter((i) => classifyDamagedItem(i) === 'recoverable');
  const needsBackup = allItems.filter((i) => classifyDamagedItem(i) === 'needs_backup');
  const handledItems = allItems.filter((i) => i.handled);
  const handledCount = Math.max(handledItems.length, Number(data?.handled || 0));
  const counts = {
    all: allItems.filter((i) => state.showHandled || !i.handled).length,
    recoverable: recoverable.length,
    needs_backup: needsBackup.length,
    handled: handledCount,
  };

  let items;
  if (filter === 'recoverable') items = recoverable;
  else if (filter === 'needs_backup') items = needsBackup;
  else if (filter === 'handled') items = handledItems;
  else items = allItems.filter((i) => state.showHandled || !i.handled);

  const summary = summaryText(data);
  const more = Number(data?.more) || 0;
  const bulk = state.bulk || { running: false, total: 0, done: 0, failed: 0, cancelled: false };
  const bulkDisabled = bulk.running || recoverable.length === 0;
  const bulkTip = bulk.running
    ? t('dmf.bulk_running_tip', 'Restoring recoverable files…')
    : recoverable.length === 0
      ? t('dmf.bulk_none_tip', 'No recoverable files are available to restore right now')
      : t('dmf.bulk_tip', 'Put back a restored copy beside each recoverable file without overwriting originals');

  const filterBar =
    allItems.length || handledCount
      ? html`<div class="dmf-toolbar">
          <div class="dmf-filters" role="group" aria-label="${t('dmf.filter_label', 'Filter damaged files')}">
            ${[
              ['all', t('dmf.f_all', 'All'), counts.all],
              ['recoverable', t('dmf.f_recoverable', 'Recoverable'), counts.recoverable],
              ['needs_backup', t('dmf.f_needs_backup', 'Needs backup'), counts.needs_backup],
              ['handled', t('dmf.f_handled', 'Handled'), counts.handled],
            ].map(
              ([id, label, count]) =>
                html`<button
                  type="button"
                  class="dmf-filter-pill${filter === id ? ' is-active' : ''}"
                  data-dmf-filter="${id}"
                  aria-pressed="${filter === id ? 'true' : 'false'}"
                >
                  <span>${label}</span>
                  <span class="dmf-filter-count">${count}</span>
                </button>`
            )}
          </div>
          <div class="dmf-bulk-acts">
            <button
              type="button"
              class="btn-pill-toggle is-primary is-small"
              data-dmf-bulk-restore
              title="${bulkTip}"
              ${bulkDisabled ? raw('disabled') : raw('')}
            >
              ${t('dmf.bulk_restore', 'Put back all recoverable')}
            </button>
            ${
              bulk.running
                ? html`<button type="button" class="btn-pill-toggle is-small" data-dmf-bulk-cancel>
                    ${t('common.cancel', 'Cancel')}
                  </button>`
                : ''
            }
          </div>
        </div>`
      : '';

  const bulkStatus =
    bulk.running || bulk.done > 0 || bulk.failed > 0
      ? html`<p class="dmf-bulk-status" role="status" data-dmf-bulk-status>
          ${
            bulk.running
              ? t(
                  'dmf.bulk_progress',
                  'Putting back {done} of {total, plural, one {# recoverable file} other {# recoverable files}} beside originals…',
                  { done: bulk.done, total: bulk.total }
                )
              : bulk.cancelled
                ? t(
                    'dmf.bulk_cancelled',
                    'Stopped after restoring {done} of {total, plural, one {# file} other {# files}}.',
                    { done: bulk.done, total: bulk.total }
                  )
                : bulk.failed > 0
                  ? t(
                      'dmf.bulk_partial',
                      'Restored {done} of {total, plural, one {# file} other {# files}} ({failed} failed).',
                      { done: bulk.done, total: bulk.total, failed: bulk.failed }
                    )
                  : t(
                      'dmf.bulk_done',
                      'Put back {done, plural, one {# recoverable file} other {# recoverable files}} beside originals.',
                      { done: bulk.done }
                    )
          }
        </p>`
      : '';

  return html`<h2 id="dmf-title" class="drive-guide-title">${t('dmf.title', 'These files were damaged')}</h2>
    <p class="drive-guide-who">${t('dmf.lead', 'A check of the pools found these files damaged: they can’t be read back as they were. Put back an earlier version from a snapshot or a backup.')}</p>
    ${filterBar}
    ${bulkStatus}
    ${
      filter !== 'all' && !items.length
        ? html`<p class="dmf-empty" role="status">${t('dmf.none_in_filter', 'No files match this filter.')}</p>`
        : summary && (!items.length || checkWarning(data))
          ? html`<p class="dmf-empty" role="status">${summary}</p>`
          : ''
    }
    ${data?.asleep && items.length ? html`<p class="dh-hint">${t('dmf.asleep', 'Some drives are asleep. Their files show here once the drives are awake.')}</p>` : ''}
    ${items.length ? html`<ul class="dmf-list" aria-labelledby="dmf-title">${items.map((i) => itemHtml(i, state.opened || '', data.can_mark !== false))}</ul>` : ''}
    ${more ? html`<p class="dh-hint">${t('dmf.more', 'More damaged files that ZFS does not list here: {n}', { n: more })}</p>` : ''}
    <p class="dmf-error" role="alert" ${state.error ? '' : 'hidden'}>${state.error || ''}</p>
    <div class="drive-guide-actions dmf-foot">
      ${
        data?.handled
          ? html`<button type="button" class="dmf-link" data-dmf-show-handled aria-pressed="${state.showHandled ? 'true' : 'false'}">
            ${
              state.showHandled
                ? t('dmf.hide_handled', 'Hide the ones marked as handled')
                : t('dmf.show_handled', 'Show the ones marked as handled: {n}', { n: data.handled })
            }
          </button>`
          : ''
      }
      <button type="button" class="btn-pill-toggle" data-dmf-close>${t('dg.close', 'Close')}</button>
    </div>`;
}

let _dlg = null;
let _data = null;
let _timer = 0;
let _loadSeq = 0;
/** @type {any} */
let _lastDrawn = null;
const _state = {
  opened: '',
  showHandled: false,
  filter: 'all',
  error: '',
  bulk: { running: false, total: 0, done: 0, failed: 0, cancelled: false },
};
let _bulkAbort = false;
let _bulkRunId = 0;

function draw() {
  if (!_dlg) return;
  _lastDrawn = { data: _data, state: { ..._state } };
  _dlg.innerHTML = listHtml(_data, _state);
}

async function load({ fromAction = false } = {}) {
  const seq = ++_loadSeq;
  const dlg = _dlg;
  let changed = true;
  try {
    const next = await api.get(`${LIST_URL}${_state.showHandled ? '?handled=1' : ''}`);
    if (seq !== _loadSeq || _dlg !== dlg) return;
    if (!_state.showHandled) writeSwr('drives:damaged', next);
    _data = next;
    if (!fromAction) _state.error = '';
    changed = !_lastDrawn || !isSwrSame(_lastDrawn, { data: _data, state: _state });
  } catch (e) {
    if (seq !== _loadSeq || _dlg !== dlg) return;
    const status = Number(/** @type {any} */ (e)?.status || 0);
    if (status === 401 || status === 403) _data = null;
    _state.error = e instanceof Error ? e.message : String(e);
  }
  if (changed) draw();
  clearTimeout(_timer);
  if ((_data?.items || []).some((i) => i.put_back?.state === 'running'))
    _timer = window.setTimeout(() => _dlg && load(), POLL_MS);
}

async function go(id, how, button) {
  button.disabled = true;
  _state.error = '';
  try {
    await api.post('/api/storage/damaged-files/put-back', { id, how });
    _state.opened = '';
  } catch (e) {
    _state.error = e instanceof Error ? e.message : String(e);
  }
  await load({ fromAction: true });
}

function replace(id, button) {
  const item = (_data?.items || []).find((i) => i.id === id);
  showConfirmToast(
    t('dmf.replace_title', 'Replace the damaged file?'),
    t('dmf.replace_msg', 'The newest good copy of {name} takes its place. The damaged file goes to Trash.', {
      name: item?.name || '',
    }),
    () => go(id, 'replace', button),
    null,
    { okText: t('dmf.replace_ok', 'Replace') }
  );
}

async function handled(id, on) {
  _state.error = '';
  try {
    await api.post('/api/storage/damaged-files/handled', { id, handled: on });
  } catch (e) {
    _state.error = e instanceof Error ? e.message : String(e);
  }
  await load({ fromAction: true });
}

function close() {
  _bulkAbort = true;
  _bulkRunId += 1;
  _state.bulk.running = false;
  clearTimeout(_timer);
  if (_dlg && typeof _dlg.close === 'function' && _dlg.open) _dlg.close();
  _dlg?.remove();
  _dlg = null;
}

async function runBulkRestore() {
  if (_state.bulk.running) return;
  const targets = (_data?.items || []).filter((i) => classifyDamagedItem(i) === 'recoverable');
  if (!targets.length) return;
  const runId = ++_bulkRunId;
  const myDlg = _dlg;
  _bulkAbort = false;
  _state.error = '';
  _state.bulk = { running: true, total: targets.length, done: 0, failed: 0, cancelled: false };
  draw();
  for (const item of targets) {
    if (_bulkAbort || _bulkRunId !== runId || _dlg !== myDlg) {
      if (_bulkRunId === runId && _dlg === myDlg) _state.bulk.cancelled = true;
      break;
    }
    try {
      await api.post('/api/storage/damaged-files/put-back', { id: item.id, how: 'beside' });
      if (_bulkRunId !== runId || _dlg !== myDlg) return;
      _state.bulk.done += 1;
    } catch (e) {
      if (_bulkRunId !== runId || _dlg !== myDlg) return;
      _state.bulk.failed += 1;
      _state.error = e instanceof Error ? e.message : String(e);
    }
    if (_bulkAbort || _bulkRunId !== runId || _dlg !== myDlg) {
      if (_bulkRunId === runId && _dlg === myDlg) _state.bulk.cancelled = true;
      break;
    }
    draw();
  }
  if (_bulkRunId !== runId || _dlg !== myDlg) return;
  _state.bulk.running = false;
  await load({ fromAction: true });
}

function onClick(e) {
  const target = /** @type {HTMLElement} */ (e.target);
  const button = /** @type {HTMLButtonElement | null} */ (target.closest('button'));
  if (!button) return;
  const d = button.dataset;
  if (d.dmfClose !== undefined) return void close();
  if (d.dmfPut) {
    _state.opened = _state.opened === d.dmfPut ? '' : d.dmfPut;
    return void draw();
  }
  if (d.dmfGo === 'beside') return void go(d.dmfId || '', 'beside', button);
  if (d.dmfGo === 'replace') return void replace(d.dmfId || '', button);
  if (d.dmfOpen) {
    KibotoEventBus.emit('window:open', { id: 'file-manager-window', path: d.dmfOpen });
    return void close();
  }
  if (d.dmfHandled) return void handled(d.dmfHandled, d.dmfOn === '1');
  if (d.dmfFilter) {
    _state.filter = d.dmfFilter;
    if (d.dmfFilter === 'handled' && !_state.showHandled) {
      _state.showHandled = true;
      return void load();
    }
    return void draw();
  }
  if (d.dmfBulkRestore !== undefined) return void runBulkRestore();
  if (d.dmfBulkCancel !== undefined) {
    _bulkAbort = true;
    _state.bulk.cancelled = true;
    return void draw();
  }
  if (d.dmfShowHandled !== undefined) {
    _state.showHandled = !_state.showHandled;
    _state.error = '';
    return void load();
  }
}

/** Opens the list (a dialog over the page; a full sheet on a phone). Returns the dialog. */
export async function openDamagedFiles() {
  close();
  Object.assign(_state, {
    opened: '',
    showHandled: false,
    filter: 'all',
    error: '',
    bulk: { running: false, total: 0, done: 0, failed: 0, cancelled: false },
  });
  _bulkAbort = false;
  const dlg = document.createElement('dialog');
  dlg.id = 'damaged-files-dialog';
  dlg.className = 'drive-guide dt-dialog dmf-dialog';
  dlg.setAttribute('aria-labelledby', 'dmf-title');
  dlg.addEventListener('click', onClick);
  dlg.addEventListener('cancel', (e) => {
    e.preventDefault();
    close();
  });
  _dlg = dlg;
  _lastDrawn = null;
  _data = readSwr('drives:damaged')?.data || null;
  document.body.append(dlg);
  draw();
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  await load();
  return dlg;
}
