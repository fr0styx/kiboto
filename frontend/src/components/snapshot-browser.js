/**
 * Snapshot schedules per share, and browsing and restoring files from a snapshot (Batch 6).
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { loadTexts, t } from '../i18n.js';
import { showToast, showConfirmToast } from '../toast.js';
import { formatBytes, formatDateTime } from '../format.js';
import { lockChoice, lockOptions } from './snapshot-locks.js';

await loadTexts('snapbr');

const EVERY = () => ({
  hourly: t('snap.every_hourly', 'Every hour'),
  daily: t('snap.every_daily', 'Every day'),
  weekly: t('snap.every_weekly', 'Every week'),
});

export function schedulesHtml(schedules, shares, convertible = []) {
  const every = EVERY();
  const rows = schedules.length
    ? schedules
        .map(
          (s) => `<li class="snap-sched-row">
      <span class="snap-sched-what"><span class="snap-sched-share">${escapeHtml(s.share === 'homes' ? t('snap.homes_name', "Private folders (each person's own)") : s.share)}</span>
      <span class="snap-sched-sub">${escapeHtml(every[s.every] || s.every)} · ${escapeHtml(t('snap.keep_n', 'keep {n}', { n: s.keep }))}${
        s.keep_daily
          ? ` · ${escapeHtml(t('snap.keep_daily_n', '{n, plural, one {plus one a day for # day} other {plus one a day for # days}}', { n: s.keep_daily }))}`
          : ''
      }${lockNote(s)}</span></span>
      <span class="snap-sched-last">${s.last_run ? escapeHtml(formatDateTime(s.last_run * 1000)) : escapeHtml(t('snap.not_yet', 'not run yet'))}${
        s.last_result && s.last_result !== 'ok' ? ` · ${escapeHtml(s.last_result)}` : ''
      }</span>
      ${
        convertible.includes(s.share)
          ? `<span class="snap-sched-warn">${escapeHtml(t('snap.convert_why', "Its snapshots can't work yet: it is a plain folder."))}</span>
      <button type="button" class="btn-pill-toggle is-small is-primary" data-snap-convert="${escapeHtml(s.share)}">${escapeHtml(t('snap.convert', 'Make it snapshot-ready'))}</button>`
          : ''
      }
      <button type="button" class="btn-pill-toggle is-small" data-snap-run="${escapeHtml(s.share)}">${escapeHtml(t('snap.run_now', 'Snapshot now'))}</button>
      <button type="button" class="btn-pill-toggle is-small is-danger" data-snap-unschedule="${escapeHtml(s.share)}">${escapeHtml(t('snap.remove', 'Remove'))}</button>
    </li>`
        )
        .join('')
    : `<li class="snap-sched-empty">${escapeHtml(t('snap.no_schedules', 'No share is snapshotted on a schedule yet.'))}</li>`;
  const options = shares.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join('');
  // one card (the SettingsBackupVersions board): the folders' rows, then the form as its last row, each
  // field its name over it and apart from the next
  const field = (words, input, help = '', helpKey = '') =>
    `<label class="snap-sched-field"${help ? ` title="${escapeHtml(help)}" data-i18n-title="${helpKey}"` : ''}><span class="snap-sched-label">${escapeHtml(words)}</span>${input}</label>`;
  return `<div class="snap-sched-card"><ul class="snap-sched-list">${rows}</ul>
    <form class="snap-sched-form" data-snap-form>
      ${field(t('snap.folder', 'Shared folder'), `<select name="share" required>${options}</select>`)}
      ${field(
        t('snap.how_often', 'How often'),
        `<select name="every">${Object.entries(every)
          .map(([k, v]) => `<option value="${k}"${k === 'daily' ? ' selected' : ''}>${escapeHtml(v)}</option>`)
          .join('')}</select>`
      )}
      ${field(t('snap.keep', 'Keep'), '<input name="keep" type="number" min="1" max="1000" value="14">')}
      ${field(
        t('snap.keep_daily', 'One a day for days'),
        '<input name="keep_daily" type="number" min="0" max="3650" value="0">',
        t(
          'snap.keep_daily_help',
          'Besides the ones above, one snapshot a day is kept for this many days. 0 keeps none.'
        ),
        'snap.keep_daily_help'
      )}
      ${field(
        t('snlk.lock_new', 'Lock new snapshots for'),
        `<select name="time_lock_days">${lockOptions(0)}</select>`,
        t(
          'snlk.folder_help',
          "New snapshots of this folder can't be deleted for this long by anyone using Kiboto, administrators included. Its pool's lock counts too: the longer one applies. Only an administrator changes it."
        ),
        'snlk.folder_help'
      )}
      <button type="submit" class="btn-pill-toggle is-primary">${escapeHtml(t('snap.add_schedule', 'Keep versions of this folder'))}</button>
    </form></div>`;
}

/**
 * Puts the chosen share's schedule into the form; a share without one gets the form's defaults.
 * @param {HTMLFormElement | null} form
 * @param {any[]} schedules
 */
export function fillScheduleForm(form, schedules) {
  if (!form) return;
  const field = (name) => /** @type {HTMLInputElement | HTMLSelectElement | null} */ (form.elements.namedItem(name));
  const s = schedules.find((x) => x.share === field('share')?.value) || {
    every: 'daily',
    keep: 14,
    keep_daily: 0,
  };
  for (const name of ['every', 'keep', 'keep_daily']) {
    const el = field(name);
    if (el) el.value = String(s[name] ?? 0);
  }
  // an older lock (days, lifted by an administrator with a reason) stays until a choice replaces it
  const lock = /** @type {HTMLSelectElement | null} */ (field('time_lock_days'));
  if (!lock) return;
  lock.querySelector('option[value=""]')?.remove();
  if (olderLock(s)) {
    lock.prepend(new Option(olderText(s), ''));
    lock.value = '';
  } else {
    lock.value = String(lockChoice(s.time_lock_days));
  }
}

/** Days of a lock set before the Off / 7 / 30 / 90 choices, while no choice has replaced it. */
export function olderLock(s) {
  return s && s.time_lock_days == null ? Number(s.immutable_days) || 0 : 0;
}

function olderText(s) {
  const days = t('actlog.days', '{n, plural, one {# day} other {# days}}', { n: olderLock(s) });
  return t('snlk.older', 'Older lock: {days} (administrators can delete with a reason)', { days });
}

/** The row's note: its time lock, or its older lock as it is. */
function lockNote(s) {
  const shield = '<svg class="ic" aria-hidden="true"><use href="#i-shield"/></svg>';
  if (olderLock(s)) return ` · ${shield} ${escapeHtml(olderText(s))}`;
  const days = lockChoice(s.time_lock_days);
  return days ? ` · ${shield} ${escapeHtml(t('snap.locked_days', 'locked {n} days', { n: days }))}` : '';
}

export async function renderSnapshotSchedules(mount) {
  if (!mount) return;
  let schedules;
  let shares;
  let convertible;
  try {
    const [s, sh] = await Promise.all([
      api.get('/api/snapshots/schedules'),
      api.get('/api/storage/shares').catch(() => ({ shares: [] })),
    ]);
    schedules = s.schedules || [];
    convertible = s.convertible || [];
    shares = (sh.shares || []).map((x) => x.name).filter(Boolean);
    if (s.available === false) {
      // REL-4: no schedule is offered where snapshots can't be taken
      mount.textContent = t(
        'snap.unavailable',
        "Snapshots aren't available on this host: the btrfs and ZFS tools are missing."
      );
      return;
    }
  } catch (e) {
    mount.textContent = t('snap.load_failed', 'Snapshot schedules could not be loaded.');
    return;
  }
  mount.innerHTML = schedulesHtml(schedules, shares, convertible);
  mount
    .querySelectorAll('[data-snap-convert]')
    .forEach((b) =>
      b.addEventListener('click', () => convertShare(b.dataset.snapConvert, () => renderSnapshotSchedules(mount)))
    );
  const form = /** @type {HTMLFormElement | null} */ (mount.querySelector('[data-snap-form]'));
  // a share that has a schedule shows it in the form, so a save changes what you changed (SET-06)
  const fill = () => fillScheduleForm(form, schedules);
  form?.querySelector('[name="share"]')?.addEventListener('change', fill);
  fill();
  form?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(/** @type {HTMLFormElement} */ (e.target));
    try {
      await api.put('/api/snapshots/schedules', {
        share: f.get('share'),
        every: f.get('every'),
        keep: Number(f.get('keep')),
        keep_daily: Number(f.get('keep_daily')),
        // left as the older lock: not sent, so it stays; a choice replaces it
        ...(f.get('time_lock_days') === '' ? {} : { time_lock_days: Number(f.get('time_lock_days')) }),
      });
      showToast(t('snap.saved', 'Snapshots scheduled.'), 'success');
      renderSnapshotSchedules(mount);
    } catch (err) {
      showToast(err.message || String(err), 'error');
    }
  });
  mount.querySelectorAll('[data-snap-run]').forEach((b) =>
    b.addEventListener('click', async () => {
      const res = await runSnapshotNow(b.dataset.snapRun);
      showToast(
        res.ok ? takenText(res) : t('snap.failed', 'The snapshot failed: {why}', { why: res.detail || '' }),
        res.ok ? 'success' : 'error'
      );
      renderSnapshotSchedules(mount);
    })
  );
  mount.querySelectorAll('[data-snap-unschedule]').forEach((b) =>
    b.addEventListener('click', async () => {
      await api.delete(`/api/snapshots/schedules/${encodeURIComponent(b.dataset.snapUnschedule)}`);
      renderSnapshotSchedules(mount);
    })
  );
}

/** The toast after "Snapshot now": the private folders take one snapshot per person and name none. */
export function takenText(res) {
  if (Array.isArray(res.taken)) return t('snap.taken_homes', 'Snapshots taken: {n}', { n: res.taken.length });
  return t('snap.taken', 'Snapshot {name} taken.', { name: res.name });
}

/** "Snapshot now": {ok, name, detail}. A snapshot not taken is an error answer whose detail says why. */
export async function runSnapshotNow(share) {
  try {
    return await api.post(`/api/snapshots/schedules/${encodeURIComponent(share)}/run`, {});
  } catch (err) {
    // the explained message (the reader's language, what to do next), not the server's raw sentence (OS10-UI-17c)
    return { ok: false, name: '', detail: err?.message || err?.body?.detail || '' };
  }
}

export function entriesHtml(listing) {
  const up = listing.path
    ? `<li><button type="button" class="snap-entry is-dir" data-snap-open="${escapeHtml(listing.path.split('/').slice(0, -1).join('/'))}">↩ ${escapeHtml(t('snap.up', 'Up one folder'))}</button></li>`
    : '';
  const rows = listing.entries
    .map((e) => {
      const rel = (listing.path ? `${listing.path}/` : '') + e.name;
      return `<li class="snap-entry-row">
        ${
          e.is_dir
            ? `<button type="button" class="snap-entry is-dir" data-snap-open="${escapeHtml(rel)}"><svg class="ic" aria-hidden="true"><use href="#i-storage"/></svg> ${escapeHtml(e.name)}</button>`
            : `<span class="snap-entry">${escapeHtml(e.name)} <span class="snap-entry-meta">${escapeHtml(formatBytes(e.size))}</span></span>`
        }
        <button type="button" class="btn-pill-toggle is-small" data-snap-restore="${escapeHtml(rel)}">${escapeHtml(t('snap.restore_copy', 'Restore a copy'))}</button>
        <button type="button" class="btn-pill-toggle is-small is-danger" data-snap-replace="${escapeHtml(rel)}">${escapeHtml(t('snap.replace', 'Replace current'))}</button>
      </li>`;
    })
    .join('');
  return `<p class="snap-path">/${escapeHtml(listing.path || '')}</p><ul class="snap-entries">${up}${rows}</ul>`;
}

/** A plain-folder share becomes a subvolume so its snapshots work (NREL-5); the server asks to confirm (428). */
export async function convertShare(share, after = null) {
  try {
    await api.post(`/api/snapshots/shares/${encodeURIComponent(share)}/convert`, {});
    showToast(t('snap.converting', 'Making {share} snapshot-ready; Tasks shows how far it is.', { share }), 'success');
    if (after) after();
  } catch (err) {
    if (err?.error !== 'cancelled') showToast(err.message || String(err), 'error');
  }
}

/** The whole share as it was in this snapshot (FEAT-02); the server asks to confirm (428). */
export async function rollbackShare(name, after = null) {
  try {
    const res = await api.post(`/api/snapshots/${encodeURIComponent(name)}/rollback`, {});
    if (res.job_id)
      showToast(
        t('snap.rolling_back', 'Rolling back; Tasks shows how far it is. How it was before is kept as {safety}.', {
          safety: res.safety_snapshot,
        }),
        'success'
      );
    else
      showToast(
        t('snap.rolled_back', 'Rolled back. How it was before is kept as {safety}.', { safety: res.safety_snapshot }),
        'success'
      );
    if (after) after();
  } catch (err) {
    if (err?.error !== 'cancelled') showToast(err.message || String(err), 'error');
  }
}

/** The one dialog the snapshot lists open in. A modal dialog to the phone's Back, which closes it
 *  as it closes any dialog (with the Escape it sends); on a phone it is a sheet from the bottom
 *  (55-snapshots.css). */
function snapDialog() {
  let dlg = /** @type {HTMLDialogElement | null} */ (document.getElementById('snapshot-browser'));
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.id = 'snapshot-browser';
    dlg.className = 'snapshot-browser';
    dlg.setAttribute('role', 'dialog');
    dlg.setAttribute('aria-modal', 'true');
    dlg.setAttribute('aria-labelledby', 'snapshot-browser-title');
    const shut = /** @type {HTMLDialogElement} */ (dlg);
    dlg.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape' || !shut.hasAttribute('open')) return;
      shut.close?.();
      shut.removeAttribute('open'); // one opened without showModal (an older browser) closes too
    });
    document.body.appendChild(dlg);
  }
  return dlg;
}

/** The days a person's own private folder was kept (E3), as buttons that open each; `folder`
 *  false: the person has no private folder here. */
export function ownDaysHtml(list, folder = true) {
  if (!folder)
    return `<p class="snap-help">${escapeHtml(t('snap.own_no_folder', 'You have no private folder here. To get an earlier version of a file or folder back, right-click it in Files and choose Earlier versions…'))}</p>`;
  const elsewhere = `<p class="snap-help">${escapeHtml(t('snap.own_elsewhere', 'Something in a shared folder? Right-click it in Files and choose Earlier versions…'))}</p>`;
  if (!list.length)
    return `<p class="snap-help">${escapeHtml(t('snap.own_none', 'No earlier versions of your folder are kept yet.'))}</p>${elsewhere}`;
  return `<ul class="snap-own-days">${list
    .map((s) => {
      const when = s.created_at ? formatDateTime(Number(s.created_at) * 1000) : s.name.slice(s.name.indexOf('@') + 1);
      return `<li><button type="button" class="btn-pill-toggle is-small" data-snap-own="${escapeHtml(s.name)}">${escapeHtml(when)}</button></li>`;
    })
    .join('')}</ul>${elsewhere}`;
}

/**
 * Start's Earlier versions (D4): File Explorer at the person's own private folder (as it was, for
 * someone without one), with that folder's earlier versions open over it.
 * @param {(path: string | null) => any} openFiles File Explorer's opener (dock/apps.js)
 */
export async function openOwnVersionsInFiles(openFiles) {
  // not answered: File Explorer opens as it was, and openOwnVersions asks again and says what went wrong
  const mine = await api.get('/api/snapshots/mine').catch(() => null);
  openFiles(mine?.path || null);
  return openOwnVersions(mine);
}

/** A person's own private folder's earlier versions (E3): pick a day, then its files. `known`: the
 *  answer of GET /api/snapshots/mine, when the caller has it already. */
export async function openOwnVersions(known = null) {
  let mine = known;
  try {
    mine ||= await api.get('/api/snapshots/mine');
  } catch (e) {
    showToast(e.message || String(e), 'error');
    return;
  }
  const list = mine?.snapshots || [];
  const dlg = snapDialog();
  dlg.innerHTML = `<header class="snap-head"><h2 id="snapshot-browser-title">${escapeHtml(t('snap.own_title', 'Earlier versions of your folder'))}</h2>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-snap-close>${escapeHtml(t('diagnostics.close_btn', 'Close'))}</button></header>
    <div class="snap-body">${ownDaysHtml(list, mine?.folder !== '')}</div>`;
  dlg.onclick = (e) => {
    const day = /** @type {HTMLElement} */ (e.target).closest('[data-snap-own]');
    if (/** @type {HTMLElement} */ (e.target).closest('[data-snap-close]')) dlg.close();
    else if (day) openSnapshotBrowser(day.dataset.snapOwn || '', { mine: true });
  };
  if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
  else dlg.setAttribute('open', '');
}

/**
 * @param {string} name
 * @param {{ mine?: boolean }} [opts] mine: one of the person's own folder's snapshots (E3), read
 *   through their own routes, with no whole-share rollback
 */
export async function openSnapshotBrowser(name, opts = {}) {
  const base = `/api/snapshots/${opts.mine ? 'mine/' : ''}${encodeURIComponent(name)}`;
  const dlg = snapDialog();
  const body = () => dlg.querySelector('.snap-body');
  dlg.innerHTML = `<header class="snap-head"><h2 id="snapshot-browser-title">${escapeHtml(t('snap.browse_title', 'Files in {name}', { name }))}</h2>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-snap-close>${escapeHtml(t('diagnostics.close_btn', 'Close'))}</button></header>
    <p class="snap-help">${escapeHtml(t('snap.browse_help', 'Restore a copy puts the old version next to the current one; nothing is overwritten.'))}</p>
    ${name.includes('@') && !opts.mine ? `<p class="snap-help"><button type="button" class="btn-pill-toggle is-small is-danger" data-snap-rollback>${escapeHtml(t('snap.rollback', 'Roll the whole share back to this'))}</button></p>` : ''}
    <div class="snap-body"></div>`;
  const show = async (path) => {
    try {
      body().innerHTML = entriesHtml(await api.get(`${base}/browse?path=${encodeURIComponent(path || '')}`));
    } catch (e) {
      body().textContent = e.message || String(e);
    }
  };
  dlg.onclick = async (e) => {
    const open = /** @type {HTMLElement} */ (e.target).closest('[data-snap-open]');
    const restore = /** @type {HTMLElement} */ (e.target).closest('[data-snap-restore]');
    const replace = /** @type {HTMLElement} */ (e.target).closest('[data-snap-replace]');
    if (/** @type {HTMLElement} */ (e.target).closest('[data-snap-close]')) dlg.close();
    else if (/** @type {HTMLElement} */ (e.target).closest('[data-snap-rollback]')) rollbackShare(name, () => show(''));
    else if (open) show(open.dataset.snapOpen);
    else if (restore || replace) {
      const rel = (restore || replace).dataset[restore ? 'snapRestore' : 'snapReplace'];
      const go = async () => {
        try {
          const res = await api.post(`${base}/restore`, {
            path: rel,
            overwrite: Boolean(replace),
          });
          showToast(t('snap.restored', 'Restored as {path}', { path: res.restored }), 'success');
        } catch (err) {
          showToast(err.message || String(err), 'error');
        }
      };
      if (replace)
        showConfirmToast(
          t('snap.replace_confirm', 'Replace the current {path} with the version from this snapshot?', { path: rel }),
          go
        );
      else go();
    }
  };
  if (typeof dlg.showModal === 'function' && !dlg.open) dlg.showModal();
  else dlg.setAttribute('open', '');
  show('');
}
