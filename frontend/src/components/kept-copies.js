/**
 * Storage, Pools: the kept copies (storage re-audit ST-11). An app restore, a rollback, making a
 * share snapshot-ready and a whole-box restore keep the folders as they were, beside them on the
 * same pool. Each is a full copy, and a few of them can fill a pool without anyone seeing why.
 * This lists them with their size and age; Delete asks first (the server's confirmation) and runs
 * as a job. Nothing is deleted by Kiboto itself. Hidden when there are none.
 */
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { formatBytes, formatDateTime } from '../format.js';
import { showToast } from '../toast.js';

const POLL_MS = 4000;
// at most this many looks in a row (about three minutes): an open page never keeps asking, and so
// never keeps the pools' drives awake (R5-SECSTORE-3); opening Storage again looks again
const POLL_MAX = 45;
let timer = 0;

/** Where a kept copy came from, in words. */
export function originSaid(row) {
  const what = row?.label || '';
  switch (row?.origin) {
    case 'app_restore':
      return t('kept.from_app', 'Before restoring the app {what}', { what });
    case 'rollback':
      return t('kept.from_rollback', 'Before rolling back {what}', { what });
    case 'subvolume':
      return t('kept.from_subvolume', 'Before making {what} snapshot-ready', { what });
    case 'box_restore':
      return t('kept.from_box', 'Before the whole-box restore of {what}', { what });
    case 'vm_disks': // a machine's disk files a restore or a cut-off move left (vm_leftovers)
      return t('kept.from_vm', 'Disk files the machine {what} no longer uses', { what });
    default:
      return what;
  }
}

/** The size column: counted, still being counted, or partly left after a delete. */
export function sizeSaid(row) {
  if (row?.away) return t('kept.away', 'Pool not available');
  if (row?.deleting) return t('kept.deleting', 'Deleting…');
  if (row?.size === null || row?.size === undefined) return t('kept.counting', 'Counting…');
  return formatBytes(row.size);
}

function rowHtml(row) {
  const old = (row.age_days || 0) >= 7;
  return html`<tr data-kept-id="${row.id}">
    <td data-label="${t('kept.col_folder', 'Folder')}"><code>${row.path}</code></td>
    <td data-label="${t('kept.col_from', 'Kept')}">${originSaid(row)}<div class="nsv-xs-muted">${formatDateTime(
      new Date((row.made_at || 0) * 1000)
    )}${old ? html` · ${t('kept.age', '{n, plural, one {# day old} other {# days old}}', { n: row.age_days })}` : ''}</div>${
      row.left
        ? html`<div class="nsv-xs-muted" role="note">${t(
            'kept.left',
            '{n, plural, one {# item} other {# items}} could not be deleted: Kiboto may not remove them.',
            { n: row.left }
          )}</div>`
        : ''
    }</td>
    <td data-label="${t('kept.col_size', 'Size')}">${sizeSaid(row)}</td>
    <td><button type="button" class="btn-pill-toggle" data-kept-delete="${row.id}"${row.deleting || row.away ? ' disabled' : ''} aria-label="${t('kept.delete_named', 'Delete the copy {path}', { path: row.path })}">${t('kept.delete', 'Delete copy')}</button></td>
  </tr>`;
}

/** The section's markup for the server's answer ({copies, total}). */
export function keptHtml(data) {
  const copies = data?.copies || [];
  return html`<div class="mgmt-card-intro">
      <div class="mgmt-card-intro-title" id="kept-copies-title">${t('kept.title', 'Kept copies')}</div>
      <div class="mgmt-card-intro-desc">${t(
        'kept.desc',
        'Restores and rollbacks keep the folders as they were before, on the same pool. They take up {size}. Check them, then delete those you no longer need. Kiboto never deletes them by itself.',
        { size: formatBytes(data?.total || 0) }
      )}</div>
    </div>
    <div class="kb-box" tabindex="0" role="region" aria-labelledby="kept-copies-title">
      <table class="copy-history-table responsive-cards">
        <thead>
          <tr>
            <th>${t('kept.col_folder', 'Folder')}</th>
            <th>${t('kept.col_from', 'Kept')}</th>
            <th>${t('kept.col_size', 'Size')}</th>
            <th><span class="sr-only">${t('kept.col_actions', 'Actions')}</span></th>
          </tr>
        </thead>
        <tbody>
          ${copies.map(rowHtml)}
        </tbody>
      </table>
    </div>`;
}

async function remove(mount, id) {
  try {
    await api.delete(`/api/kept-copies/${encodeURIComponent(id)}`);
    showToast(t('kept.started', 'Deleting the copy. Tasks shows how far it is.'), 'info');
  } catch (e) {
    if (/** @type {any} */ (e)?.error === 'cancelled') return; // the person said no
    showToast(
      t('kept.failed', 'The copy was not deleted: {error}', { error: e instanceof Error ? e.message : String(e) }),
      'error'
    );
  }
  await renderKeptCopies(mount);
  // the pressed button was drawn anew: focus goes to it again, or (while it deletes) to the list
  const again = [...mount.querySelectorAll('[data-kept-delete]')].find(
    (b) => /** @type {HTMLElement} */ (b).dataset.keptDelete === id && !(/** @type {HTMLButtonElement} */ (b).disabled)
  );
  /** @type {HTMLElement | null} */ (again || mount.querySelector('.kb-box'))?.focus();
}

/**
 * Draws the section into mount (hidden when nothing is kept); polls while a copy is counted or
 * deleted, at most POLL_MAX times in a row (`polls` is how many looks came before this one).
 */
export async function renderKeptCopies(mount = document.getElementById('kept-copies-mount'), polls = 0) {
  if (!mount) return null;
  clearTimeout(timer);
  let data;
  try {
    data = await api.get('/api/kept-copies');
  } catch {
    mount.hidden = true; // a person without the storage scope, or an older server
    return null;
  }
  const copies = data?.copies || [];
  mount.hidden = !copies.length;
  mount.innerHTML = copies.length ? keptHtml(data) : '';
  mount.querySelectorAll('[data-kept-delete]').forEach((b) => {
    b.addEventListener('click', () => remove(mount, /** @type {HTMLElement} */ (b).dataset.keptDelete || ''));
  });
  const busy = copies.some((r) => !r.away && (r.deleting || r.size === null || r.size === undefined));
  if (busy && polls < POLL_MAX) {
    timer = window.setTimeout(() => {
      if (mount.isConnected && !mount.hidden && mount.offsetParent !== null) renderKeptCopies(mount, polls + 1);
    }, POLL_MS);
  }
  return data;
}
