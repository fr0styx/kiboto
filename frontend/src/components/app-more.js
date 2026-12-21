/**
 * What every app offers beyond start and stop, in the row's "···" menu, the cards and the details
 * window: the update dialog (what changes, a new major version, a pinned tag), what new versions
 * do and the way back for every app (it was only in the simple view's app rows), restore from a
 * backup, dismissing an unexpected stop, per-app notes and the per-app access slot.
 */
import { api } from '../api.js';
import { t } from '../i18n.js';
import { html } from '../html.js';
import { scrollMotion } from '../utils.js';
import { showToast, showConfirmToast } from '../toast.js';
import { conditionOf, condInfo, needsLook, isDismissed } from './app-condition.js';
import { chooseUpdates, askGoBack, updateChoiceWord } from './app-rows.js';

const NEEDS_LOOK_STOP = ['crashed', 'dead', 'restarting', 'unhealthy'];

/** The server's update facts for an app ({from_tag, to_tag, major_jump, changelog_url, pinned}), from
 *  the container itself or the update check; an app row takes its first part that has one. */
export function updateFacts(c, cache) {
  const of = (x) => x?.update || cache?.containers?.[x?.name]?.update || cache?.containers?.[x?.id]?.update || null;
  if (c && c.__app) return (c.parts || []).map(of).find(Boolean) || null;
  return of(c);
}

/** The update question as HTML (every value escaped): from and to, a major version, a pinned tag, what changed. */
export function updateQuestionHtml(name, facts, wholeApp = false) {
  const keeps = wholeApp
    ? t(
        'approw.update_msg',
        'Each part with a newer version is updated, one after the other; folders and settings stay as they are.'
      )
    : t('cw.update_keeps', 'Volumes, folders and environment settings stay as they are.');
  const plan = t(
    'uf.plan',
    'Kiboto protects the app’s data before downloading the update. If the app was running, Kiboto restarts it and checks it.'
  );
  if (!facts) {
    if (wholeApp) return html`<p class="cw-upd-line">${plan}</p><p class="cw-upd-line">${keeps}</p>`;
    // the server says nothing more: the sentence it always had, with the app's name in bold
    const lead = t('cw.update_one_msg', 'This pulls the latest image and updates {name} to its newest release.', {
      name,
    });
    const bold = lead.split(name).map((part) => html`${part}`);
    return html`<p class="cw-upd-line">${bold.flatMap((p, i) => (i ? [html`<strong>${name}</strong>`, p] : [p]))}</p>
      <p class="cw-upd-line">${plan}</p><p class="cw-upd-line cw-upd-muted">${keeps}</p>`;
  }
  const from = facts.from_version || facts.from_tag || '?';
  const to = facts.to_version || facts.to_tag || '?';
  const link = /^https:\/\//i.test(facts.changelog_url || '')
    ? html`<p class="cw-upd-line"><a class="cw-upd-link" href="${facts.changelog_url}" target="_blank" rel="noopener noreferrer">${t('apv.upd_changelog', 'Read what changed')} ↗</a></p>`
    : html`<p class="cw-upd-line cw-upd-muted">${t('apv.upd_no_changelog', 'The app does not say what changed.')}</p>`;
  const change =
    from === to || from === '?' || to === '?'
      ? t('uf.build', 'A newer build is available.')
      : t('apv.upd_from_to', '{name}: from {from} to {to}.', { name, from, to });
  return html`<p class="cw-upd-line">${change}</p>
    ${facts.major_jump ? html`<p class="cw-upd-line cw-upd-warn" role="note">⚠ ${t('apv.upd_major', 'This is a new major version. It can change how the app works or need steps of its own; read what changed first. A copy is made before the update, and you can go back to the version before.')}</p>` : ''}
    ${facts.pinned ? html`<p class="cw-upd-line cw-upd-muted">${t('apv.upd_pinned', 'This app is held at {tag}: it only gets newer builds of that version.', { tag: facts.pinned === true ? from : facts.pinned })}</p>` : ''}
    ${link}
    <p class="cw-upd-line">${plan}</p><p class="cw-upd-line cw-upd-muted">${keeps}</p>`;
}

/**
 * Asks before an update with what the server knows about it, then runs `go`.
 * @param {string} name
 * @param {any} facts updateFacts(...)
 * @param {() => unknown} go
 * @param {boolean} [wholeApp]
 */
export function askUpdate(name, facts, go, wholeApp = false) {
  showConfirmToast(
    t('cw.update_one_title', 'Update “{name}”?', { name }),
    String(updateQuestionHtml(name, facts, wholeApp)),
    go,
    null,
    {
      okText: `⬆️ ${t('cw.update_now', 'Update now')}`,
      cancelText: t('common.cancel', 'Cancel'),
      isUpdate: true,
      allowHtml: true,
    }
  );
}

/** A single container as the app helpers want it: its own name for the policy and the way back. */
export const asApp = (c) => (c && c.__app ? c : { name: c.name, stack: c.name, parts: [c], condition: conditionOf(c) });

/** What new versions of this app do now, from the update check (any part "off" wins, all "auto" is auto). */
export function choiceOf(c, cache) {
  const known = cache?.containers || {};
  const parts = c && c.__app ? c.parts : [c];
  const chosen = parts.map((p) => (known[p.name] || known[p.id])?.update_policy || 'notify');
  if (chosen.includes('off')) return 'off';
  return chosen.length && chosen.every((x) => x === 'auto') ? 'auto' : 'notify';
}

/** The update items every app gets: what new versions do, and going back when the last update can be undone. */
export function updateItems(c, cache, wayBack, reload) {
  const app = asApp(c);
  const items = [
    {
      icon: '🔔',
      label: t('appmenu.updates', 'New versions: {choice}', { choice: updateChoiceWord(choiceOf(c, cache)) }),
      onClick: () => chooseUpdates(app, reload),
    },
  ];
  if (wayBack && wayBack[app.stack]) {
    items.push({
      icon: '↩️',
      label: t('appmenu.go_back', 'Go back to the version before'),
      onClick: () => askGoBack(app, reload),
    });
    items.push({
      icon: '↩️',
      label: t('apv.go_back_data', 'Go back, with its folders as they were'),
      onClick: () => askGoBack(app, reload, true),
    });
  }
  return items;
}

/** One app: every backup that holds it, as a copy or in its place (mkt-a). No app: Backup's App
 *  backups, where each archive is listed. */
export function openAppRestore(name = '') {
  if (name) {
    import('./app-restore-one.js').then((m) => m.openAppRestoreOne(name));
    return true;
  }
  const w = /** @type {any} */ (window);
  if (typeof w.openManagementSection !== 'function') {
    showToast(t('apv.restore_where', 'App backups are under Settings, Backup.'), 'info');
    return false;
  }
  w.openManagementSection('settings/backup/restore'); // Backup › Get something back holds them (setcv-e)
  setTimeout(() => {
    const pick = document.getElementById('app-backups-filter-app');
    pick?.closest('.kb-card, section, .mgmt-card, div')?.scrollIntoView({ block: 'start', behavior: scrollMotion() });
  }, 400);
  return true;
}

/** Marks an unexpected stop as fine (or brings the warning back). */
export async function setDismissed(id, on, name, reload) {
  try {
    await api.post(`/api/docker/containers/${encodeURIComponent(id)}/condition/${on ? 'dismiss' : 'undismiss'}`);
    showToast(
      on
        ? t('apv.dismissed', '{name}: this stop is no longer counted above the list.', { name })
        : t('apv.undismissed', '{name}: this stop is counted again.', { name }),
      'success'
    );
    await reload?.();
    return true;
  } catch (err) {
    showToast(t('approw.failed', '{name}: {error}', { name, error: /** @type {Error} */ (err).message }), 'error');
    return false;
  }
}

/** The containers behind a row whose stop can be dismissed (or brought back). */
function stopParts(c) {
  const parts = c && c.__app ? c.parts : [c];
  return parts.filter((p) => NEEDS_LOOK_STOP.includes(conditionOf(p)) && condInfo(p).kind);
}

/** "It is fine" for an unexpected stop, and "Count it again" for one dismissed before. */
export function dismissItems(c, reload) {
  const parts = stopParts(c);
  if (!parts.length) return [];
  const name = c.name;
  if (parts.some((p) => needsLook(p)))
    return [
      {
        icon: '✓',
        label: t('apv.dismiss', 'Dismiss: this stop is fine'),
        onClick: async () => {
          for (const p of parts.filter((x) => needsLook(x))) await setDismissed(p.id, true, p.name || name);
          await reload?.();
        },
      },
    ];
  if (parts.some((p) => isDismissed(p)))
    return [
      {
        icon: '🔔',
        label: t('apv.undismiss', 'Count this stop again'),
        onClick: async () => {
          for (const p of parts) await setDismissed(p.id, false, p.name || name);
          await reload?.();
        },
      },
    ];
  return [];
}

/** Whether this account may change who can open an app (the save needs system:config). */
export function mayChangeAccess(user = /** @type {any} */ (globalThis).kibotoUser) {
  const scopes = (user && (user.scopes || user.user?.scopes)) || [];
  return ['*', 'system:*', 'system:config'].some((s) => scopes.includes(s));
}

/**
 * The per-app access item (built elsewhere): only when that dialog exists on this page, and only to
 * someone whose save the server takes (a reader of apps was shown it and then refused).
 */
export function accessItems(name, user = /** @type {any} */ (globalThis).kibotoUser) {
  const open = /** @type {any} */ (window).openAppAccess;
  if (typeof open !== 'function' || !mayChangeAccess(user)) return [];
  return [{ icon: '🔐', label: t('apv.access', 'Who can open it'), onClick: () => open(name) }];
}

// notes: kept per app on the server; one fetch per app while the page is open
const _notes = new Map();
let _notesOn = null;

export const notesKnown = (name) => _notes.get(name);
export const notesSupported = () => _notesOn === true;
export function _resetNotesForTesting(on = null) {
  _notes.clear();
  _notesOn = on;
}
/** The layout route answering means this server keeps notes too (same rebuild). */
export function setNotesSupported(on) {
  _notesOn = Boolean(on);
}

export async function loadNotes(name) {
  if (_notes.has(name)) return _notes.get(name);
  const res = await api.get(`/api/docker/apps/${encodeURIComponent(name)}/notes`);
  const text = String(res?.text ?? res?.notes ?? '');
  _notes.set(name, text);
  return text;
}

/**
 * The notes of one app in a small dialog: what you wrote about it (a password hint, where its files
 * are, why it is set up the way it is). Saved for everyone who manages apps here.
 * @param {string} name
 * @param {() => unknown} [changed]
 */
export async function openNotes(name, changed) {
  document.getElementById('app-notes-dialog')?.remove();
  const dlg = document.createElement('dialog');
  dlg.id = 'app-notes-dialog';
  dlg.className = 'own-app-dialog app-notes-dialog';
  dlg.setAttribute('aria-labelledby', 'app-notes-title');
  dlg.innerHTML = html`<form method="dialog" class="own-app-form">
      <h2 id="app-notes-title" class="own-app-title">${t('apv.notes_title', 'Notes for {name}', { name })}</h2>
      <p class="own-app-help">${t('apv.notes_help', 'Anything worth remembering about this app. Everyone who manages apps here can read it; keep passwords out.')}</p>
      <textarea id="app-notes-text" class="app-notes-text" rows="8" maxlength="4000" aria-label="${t('apv.notes_title', 'Notes for {name}', { name })}"></textarea>
      <p class="own-app-msg" id="app-notes-msg" role="status" aria-live="polite"></p>
      <div class="own-app-actions">
        <button type="button" class="btn-pill-toggle" id="app-notes-cancel">${t('common.cancel', 'Cancel')}</button>
        <button type="submit" class="btn-pill-toggle is-primary" id="app-notes-save">${t('apv.notes_save', 'Save notes')}</button>
      </div>
    </form>`;
  document.body.appendChild(dlg);
  const box = /** @type {HTMLTextAreaElement} */ (dlg.querySelector('#app-notes-text'));
  const msg = /** @type {HTMLElement} */ (dlg.querySelector('#app-notes-msg'));
  const shut = () => {
    if (typeof dlg.close === 'function' && dlg.open) dlg.close();
    dlg.remove();
  };
  dlg.querySelector('#app-notes-cancel')?.addEventListener('click', shut);
  dlg.addEventListener('close', () => dlg.remove());
  dlg.querySelector('form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api.put(`/api/docker/apps/${encodeURIComponent(name)}/notes`, { text: box.value });
      _notes.set(name, box.value);
      showToast(t('apv.notes_saved', 'Notes for {name} saved.', { name }), 'success');
      shut();
      changed?.();
    } catch (err) {
      msg.textContent = /** @type {Error} */ (err).message;
    }
  });
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  box.disabled = true;
  msg.textContent = t('state.loading', 'Loading…');
  try {
    box.value = await loadNotes(name);
    msg.textContent = '';
  } catch (err) {
    msg.textContent = t('apv.notes_failed', 'The notes could not be read: {error}', {
      error: /** @type {Error} */ (err).message,
    });
  }
  box.disabled = false;
  box.focus();
  return dlg;
}

// ---- live load: a short history per app for the cards' sparkline ----
const HISTORY_POINTS = 30;
const _history = new Map();

/** Adds this tick's load of each app; a server that sends its own history (cpu_history) wins. */
export function recordLoad(list) {
  for (const c of list || []) {
    if (!c || !c.id || c.state !== 'running') continue;
    const h = _history.get(c.id) || { cpu: [], mem: [] };
    h.cpu.push(Number(c.cpu_pct) || 0);
    h.mem.push(Number(c.mem_used) || 0);
    if (h.cpu.length > HISTORY_POINTS) h.cpu.shift();
    if (h.mem.length > HISTORY_POINTS) h.mem.shift();
    _history.set(c.id, h);
  }
}

/** The recent CPU (percent) and memory (bytes) of a container or an app row's parts, summed. */
export function loadHistory(c) {
  const parts = c && c.__app ? c.parts : [c];
  const of = (p) => {
    const own = Array.isArray(p.cpu_history) ? { cpu: p.cpu_history, mem: p.mem_history || p.ram_history || [] } : null;
    return own || _history.get(p.id) || { cpu: [], mem: [] };
  };
  const all = parts.map(of);
  const len = Math.max(0, ...all.map((h) => h.cpu.length));
  const sum = (field) =>
    Array.from({ length: len }, (_, i) =>
      all.reduce((acc, h) => acc + (Number(h[field][h[field].length - len + i]) || 0), 0)
    );
  return { cpu: sum('cpu'), mem: sum('mem') };
}

/** The points of a sparkline of `values` in a w × h box ('' with fewer than two). */
export function sparkPoints(values, w = 96, h = 24) {
  const v = (values || []).filter((x) => Number.isFinite(x));
  if (v.length < 2) return '';
  const max = Math.max(...v, 1);
  const step = w / (v.length - 1);
  const r1 = (n) => Math.round(n * 10) / 10; // SVG coordinates, not numbers people read
  return v.map((x, i) => `${r1(i * step)},${r1(h - 1 - (x / max) * (h - 2))}`).join(' ');
}

// ---- update jobs: Update all (and any update run as a job), line by line ----
const UPDATE_LINE = {
  waiting: ['apv.upd_waiting', '{app}: waiting'],
  updated: ['apv.upd_updated', '{app}: updated'],
  rolled_back: ['apv.upd_rolled_back', '{app}: put back on the version before ({reason})'],
  failed: ['apv.upd_failed', '{app}: not updated ({reason})'],
  skipped: ['apv.upd_skipped', '{app}: skipped ({reason})'],
};

/** One app's line of an update job, in words (the server's text_key when this page has it). */
export function updateLineText(line) {
  const [key, english] = UPDATE_LINE[line?.status] || UPDATE_LINE.failed;
  const params = { app: line?.app || '', reason: line?.reason || '', ...(line?.params || {}) };
  const fallback = t(key, english, params);
  return line?.text_key ? t(line.text_key, fallback, params) : fallback;
}

/**
 * Follows an update job (GET /api/docker/updates/jobs/{id}) until it is finished; `progress` gets
 * each report on the way. Resolves the last report, or null when the job could not be read.
 * @param {string} id
 * @param {{ progress?: (r: any) => void, wait?: (ms: number) => Promise<unknown>, tries?: number }} [opts]
 */
export async function followUpdateJob(id, opts = {}) {
  const wait = opts.wait || ((ms) => new Promise((r) => setTimeout(r, ms)));
  let last = null;
  for (let i = 0; i < (opts.tries || 900); i += 1) {
    try {
      last = await api.get(`/api/docker/updates/jobs/${encodeURIComponent(id)}`);
    } catch {
      last = last || null;
    }
    if (last) opts.progress?.(last);
    if (last && last.finished) return last;
    await wait(2000);
  }
  return last;
}

/** What a finished update job says: [summary, tone, lines]. */
export function updateJobSaid(report) {
  const apps = Array.isArray(report?.apps) ? report.apps : [];
  const n = (status) => apps.filter((a) => a.status === status).length;
  const bad = n('rolled_back') + n('failed');
  const summary = t('apv.upd_summary', '{updated} updated, {back} put back, {failed} not updated, {skipped} skipped.', {
    updated: n('updated'),
    back: n('rolled_back'),
    failed: n('failed'),
    skipped: n('skipped'),
  });
  return [summary, bad ? 'warn' : 'success', apps.map(updateLineText)];
}

/** An update that did not hold up was put back: what that says, with the end of its log. */
export function rolledBackSaid(err, name) {
  const body = /** @type {any} */ (err)?.body || {};
  const reason = body.reason || /** @type {Error} */ (err)?.message || '';
  const said = t('apv.upd_put_back', '{app} was put back on the version it ran before: {reason}', {
    app: name,
    reason,
  });
  const tail = String(body.log_tail || '')
    .trim()
    .split('\n')
    .slice(-3)
    .join(' ⏎ ');
  return tail ? `${said} ${t('apv.upd_log_tail', 'The end of its log: {log}', { log: tail })}` : said;
}
