/**
 * Restore one app from any backup that holds it (mkt-a): its own archives and the off-site versions
 * of its folder, newest first, with when, where and the size. As a copy (the default: a new stopped
 * app, its own folder and ports, nothing of the running app touched) or in its place (one plain
 * confirm naming the app and the backup's date). It runs as a job; a sleeping backup drive is woken
 * only when the person chooses Wake and restore. The server decides (/api/backup/app-restore/{app}).
 */
import '../styles/app-git-lazy.css';
import '../styles/app-restore-lazy.css';
import { api } from '../api.js';
import { html } from '../html.js';
import { t } from '../i18n.js';
import { showToast, showDangerConfirm } from '../toast.js';
import { serverSaid } from '../server-text.js';
import { formatBytes, formatDateTime } from '../format.js';
import { KibotoEventBus } from '../event-bus.js';
import { sheetHeadHtml, wireSheetX } from './sheet-head.js';

const ICON = 'M3 12a9 9 0 1 0 3-6.7 M3 4v5h5';
export const restoreUrl = (app, tail = '') => `/api/backup/app-restore/${encodeURIComponent(app)}${tail}`;

/** Where a backup is, in words. */
export function placeWords(place) {
  const name = place?.name || '';
  switch (place?.kind) {
    case 'here':
      return t('aro.p_here', 'This pool');
    case 'other_pool':
      return t('aro.p_pool', 'Pool {name}', { name });
    case 'usb':
      return t('aro.p_usb', 'USB disk {name}', { name });
    case 'network':
      return t('aro.p_network', 'Network share {name}', { name });
    case 'cloud':
      return t('aro.p_cloud', 'Cloud {name}', { name });
    default:
      return t('aro.p_server', 'Backup server {name}', { name });
  }
}

const dateOf = (s) => formatDateTime(new Date(s.when * 1000));
const sizeOf = (s) =>
  s.size_bytes == null ? t('aro.size_later', 'size shown once picked') : formatBytes(s.size_bytes);

/** One backup as a choice: date, where, size; one whose file is gone cannot be picked. */
export function sourceHtml(s, picked) {
  const why = s.missing ? t('aro.missing', 'Its file is not there right now') : '';
  return html`<label class="aro-src${s.missing ? ' is-off' : ''}" title="${why}">
    <input type="radio" name="aro-src" value="${s.id}"${s.id === picked ? ' checked' : ''}${s.missing ? ' disabled' : ''} />
    <span class="aro-src-words"><strong>${dateOf(s)}</strong>
      <span class="aro-meta">${placeWords(s.place)}${s.repo_name ? ` · ${s.repo_name}` : ''} · ${sizeOf(s)}</span>
      ${s.asleep ? html`<span class="aro-meta aro-sleep">${t('aro.asleep', 'The backup drive is asleep')}</span>` : ''}
      ${why ? html`<span class="aro-meta">${why}</span>` : ''}</span>
  </label>`;
}

/** Off-site backups not read now, and why; a sleeping one can be woken to look. */
export function heldHtml(held) {
  const words = {
    away: (name) => t('aro.h_away', '{name}: its disk is not connected', { name }),
    asleep: (name) => t('aro.h_asleep', '{name}: the backup drive is asleep', { name }),
    unreadable: (name) => t('aro.h_unreadable', '{name}: could not be read just now', { name }),
  };
  const sleeping = held.some((h) => h.why === 'asleep');
  return held.length
    ? html`<div class="aro-held">${held.map((h) => html`<p class="aro-meta">${(words[h.why] || words.unreadable)(h.name)}</p>`)}
        ${sleeping ? html`<button type="button" class="btn-pill-toggle is-small" id="aro-wake-look">${t('aro.wake_look', 'Wake and look')}</button>` : ''}</div>`
    : '';
}

/** The two ways back; replace is not offered for an off-site version where the system says so. */
export function howHtml(app, how, replaceOk) {
  const no = replaceOk
    ? ''
    : t('aro.replace_no', 'On this system an app comes back from an off-site backup as a copy.');
  return html`<fieldset class="ag-choices"><legend>${t('aro.how', 'How')}</legend>
    <label><input type="radio" name="aro-how" value="copy"${how === 'copy' ? ' checked' : ''} />
      <span class="ag-opt"><strong>${t('aro.copy', 'Restore as a copy')}</strong>
      <span class="aro-meta">${t('aro.copy_sub', 'A new app, stopped, with its own folder and ports. Nothing of {app} is touched.', { app })}</span></span></label>
    <label title="${no}"><input type="radio" name="aro-how" value="replace"${how === 'replace' ? ' checked' : ''}${no ? ' disabled' : ''} />
      <span class="ag-opt"><strong>${t('aro.replace', 'Replace this app')}</strong>
      <span class="aro-meta">${no || t('aro.replace_sub', '{app} is stopped and its data today is kept beside it; then the backup goes in its place.', { app })}</span></span></label>
  </fieldset>`;
}

/** What the picked backup takes: the room it needs and has, the copy's name; or why not. */
export function planHtml(plan) {
  const need = formatBytes(plan.need_bytes);
  const free = formatBytes(plan.free_bytes);
  if (!plan.fits)
    return html`<p class="ag-warn" role="alert">${t('aro.no_room', 'Not enough room: it needs {need} and {free} is free. Make room first.', { need, free })}</p>`;
  return html`<p class="aro-meta">${t('aro.room', 'Needs {need} of room (its size and a tenth more); {free} free.', { need, free })}</p>
    ${plan.copy_name ? html`<p class="aro-meta">${t('aro.copy_name', 'The copy will be called {name}.', { name: plan.copy_name })}</p>` : ''}`;
}

/** Why the server refused, in words, from its reason. */
export function refusedWords(err, app) {
  const body = err?.body || {};
  if (body.error === 'no_room')
    return t('aro.no_room', 'Not enough room: it needs {need} and {free} is free. Make room first.', {
      need: formatBytes(body.need),
      free: formatBytes(body.free),
    });
  if (body.error === 'not_in_backup') return t('aro.not_in', 'That backup does not hold {app}.', { app });
  if (body.error === 'busy') return t('aro.busy', '{app} is being restored already.', { app });
  if (body.error === 'asleep') return t('aro.asleep', 'The backup drive is asleep');
  return serverSaid(body, err instanceof Error ? err.message : String(err));
}

/**
 * Opens the sheet for one app (its Compose project name); `source` picks a backup to start with.
 * @param {string} app
 * @param {{ source?: string }} [opts]
 * @returns {Promise<HTMLDialogElement>}
 */
export async function openAppRestoreOne(app, opts = {}) {
  document.getElementById('app-restore-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'app-restore-dialog';
  dlg.className = 'ag-dialog aro-dialog kb-sheet';
  dlg.setAttribute('aria-labelledby', 'aro-title');
  const head = sheetHeadHtml({
    icon: ICON,
    id: 'aro-title',
    title: t('aro.title', 'Restore this app'),
    sub: t('aro.sub', '{app}, from any backup that holds it', { app }),
  });
  dlg.innerHTML = html`<form method="dialog" class="ag-form">${head}<p class="ag-help">${t('appaccess.loading', 'Reading…')}</p></form>`;
  document.body.appendChild(dlg);
  const form = /** @type {HTMLFormElement} */ (dlg.querySelector('form'));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.addEventListener('close', () => dlg.remove());
  wireSheetX(dlg, shut);
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  const q = (sel) => /** @type {any} */ (form.querySelector(sel));
  const st = { data: null, picked: opts.source || '', how: 'copy', plan: null, wake: false };
  // Each check belongs to a single selection, even if the person switches away and back.
  let generation = 0;
  const active = (id) => dlg.isConnected && dlg.open && generation === id;
  const src = () => (st.data?.sources || []).find((s) => s.id === st.picked);
  const say = (text) => {
    if (q('#aro-msg')) q('#aro-msg').textContent = text;
  };

  const drawGo = () => {
    const s = src();
    const go = q('#aro-go');
    if (!go) return;
    const asleep = !!s?.asleep && !st.wake;
    go.textContent = asleep ? t('aro.wake_restore', 'Wake and restore') : t('aro.go', 'Restore');
    go.disabled = !s || (!asleep && !st.plan?.fits);
    go.title = go.disabled ? t('aro.pick_first', 'Pick a backup that fits first') : '';
    q('#aro-plan').innerHTML = st.plan ? planHtml(st.plan) : '';
  };

  const check = async (wake = st.wake) => {
    const id = ++generation;
    st.plan = null;
    drawGo();
    const s = src();
    if (!s || s.missing || (s.asleep && !wake)) return null;
    say(t('appaccess.loading', 'Reading…'));
    try {
      const params = new URLSearchParams({ source: s.id, how: st.how, wake: String(!!wake) });
      const plan = await api.get(restoreUrl(app, `/check?${params}`));
      if (!active(id)) return null;
      if (plan?.source !== s.id || plan?.how !== st.how) {
        say(
          t(
            'aro.version_unavailable',
            'The selected backup version is unavailable. Reopen the version list and choose again.'
          )
        );
        return null;
      }
      st.plan = plan;
      say('');
    } catch (err) {
      if (!active(id)) return null;
      say(refusedWords(err, app));
    }
    drawGo();
    return st.plan;
  };

  const start = async (id, request) => {
    if (!active(id)) return;
    generation++;
    const controls = form.querySelectorAll('fieldset, #aro-go, #aro-wake-look');
    controls.forEach((el) => el.setAttribute('disabled', ''));
    try {
      const res = await api.post(restoreUrl(app), request);
      form.innerHTML = html`${head}
        <p class="ag-help" role="status">${t('aro.started', 'Restoring {app}. Follow it in Tasks; Cancel there leaves {app} as it was.', { app })}</p>
        ${res.copy_name ? html`<p class="aro-meta">${t('aro.copy_name', 'The copy will be called {name}.', { name: res.copy_name })}</p>` : ''}
        <div class="ag-actions kb-sheet-acts"><button type="button" class="btn-pill-toggle is-primary" id="aro-jobs">${t('aro.open_jobs', 'Open Tasks')}</button></div>`;
      q('#aro-jobs').addEventListener('click', () => {
        KibotoEventBus.emit('jobs:open', {});
        shut();
      });
    } catch (err) {
      controls.forEach((el) => el.removeAttribute('disabled'));
      const why = refusedWords(err, app);
      say(why);
      showToast(t('aro.failed', 'Not restored: {error}', { error: why }), 'error');
    }
  };

  const go = async () => {
    const s = src();
    if (!s) return;
    let plan = st.plan;
    if (s.asleep && !st.wake) {
      st.wake = true; // Wake and restore: reading it now wakes the drive
      plan = await check(true);
    }
    if (!plan?.fits || plan !== st.plan || q('#aro-go')?.disabled) return;
    const id = generation;
    const request = { source: plan.source, how: plan.how, wake: st.wake };
    if (request.how !== 'replace') return start(id, request);
    showDangerConfirm(
      t('aro.confirm_title', 'Replace {app}?', { app }),
      t(
        'aro.confirm_msg',
        '{app} is stopped and goes back to the backup of {date}. Its data today is kept beside it.',
        {
          app,
          date: dateOf(s),
        }
      ),
      () => start(id, request),
      null,
      { okText: t('aro.replace', 'Replace this app'), cancelText: t('common.cancel', 'Cancel') }
    );
  };

  const draw = () => {
    const d = st.data;
    form.onsubmit = null;
    if (st.picked && (!src() || src().missing)) {
      form.innerHTML = html`${head}<p class="ag-warn" role="alert">${t('aro.version_unavailable', 'The selected backup version is unavailable. Reopen the version list and choose again.')}</p>${heldHtml(d.held_back)}`;
    } else if (!d.sources.length) {
      form.innerHTML = html`${head}<p class="ag-help">${t('aro.none', 'No backup holds {app} yet. Back it up now, or let an off-site backup keep apps and their data.', { app })}</p>${heldHtml(d.held_back)}`;
    } else {
      if (!src()) st.picked = (d.sources.find((s) => !s.missing) || {}).id || '';
      const offsite = src()?.kind === 'offsite';
      if (offsite && !d.replace_offsite) st.how = 'copy';
      form.innerHTML = html`${head}
        <fieldset class="ag-choices aro-list"><legend>${t('aro.which', 'Which backup')}</legend>
          ${d.sources.map((s) => sourceHtml(s, st.picked))}</fieldset>
        ${heldHtml(d.held_back)}
        ${howHtml(app, st.how, !offsite || d.replace_offsite)}
        <div id="aro-plan"></div>
        <p class="ag-msg" id="aro-msg" role="status"></p>
        <div class="ag-actions kb-sheet-acts">
          <button type="button" class="btn-pill-toggle" data-sheet-x>${t('common.cancel', 'Cancel')}</button>
          <button type="submit" class="btn-pill-toggle is-primary" id="aro-go">${t('aro.go', 'Restore')}</button>
        </div>`;
      form.onchange = (e) => {
        const el = /** @type {HTMLInputElement} */ (e.target);
        if (el.name === 'aro-src') {
          st.picked = el.value;
          st.wake = false;
          return draw();
        }
        if (el.name === 'aro-how') {
          st.how = el.value;
          check();
        }
      };
      form.onsubmit = (e) => {
        e.preventDefault();
        go();
      };
      check();
    }
    q('#aro-wake-look')?.addEventListener('click', () => load(true));
  };

  const load = async (wake = false) => {
    const id = ++generation;
    st.plan = null;
    drawGo();
    try {
      const data = await api.get(restoreUrl(app, `/sources?wake=${wake}`));
      if (!active(id)) return;
      st.data = data;
      draw();
    } catch (err) {
      if (!active(id)) return;
      form.innerHTML = html`${head}<p class="ag-warn" role="alert">${refusedWords(err, app)}</p>`;
    }
  };
  await load();
  return dlg;
}
