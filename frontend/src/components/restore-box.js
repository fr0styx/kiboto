import '../styles/55-snapshots.css';
/**
 * Bring back a whole Kiboto from its off-site backup's recovery kit (RES-7): connect the backup,
 * bring back the settings (Kiboto restarts to apply them), then put the files back where they were,
 * the apps' folders first, then start the apps again (ADR 0008, restore-box-apps.js).
 */
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { showToast } from '../toast.js';
import { formatDateTime } from '../format.js';
import { postWithOwnPassword } from './admin-password.js';
import { appsStepHtml, loadApps, restoreFiles, startApps, summaryHtml, waitForApps } from './restore-box-apps.js';

/** The kit step: paste it or pick the file. */
export function kitHtml() {
  return `<p class="snap-help">${escapeHtml(t('restorebox.kit_help', 'Paste the recovery kit of your off-site backup, or choose the file you saved. Kiboto only reads the backup; it changes nothing in it.'))}</p>
    <label class="setup-label" for="restorebox-kit">${escapeHtml(t('restorebox.kit_label', 'Recovery kit'))}</label>
    <textarea id="restorebox-kit" class="input-text restorebox-kit" rows="8" spellcheck="false" autocomplete="off"></textarea>
    <div class="restorebox-row">
      <input type="file" id="restorebox-file" accept=".txt,text/plain" aria-label="${escapeHtml(t('restorebox.kit_file', 'Recovery kit file'))}" data-i18n-aria-label="restorebox.kit_file">
      <button type="button" class="btn-pill-toggle is-primary" data-rb="connect">${escapeHtml(t('restorebox.connect', 'Connect the backup'))}</button>
    </div>`;
}

/** Pick the latest matching pair, or the files pinned when these settings came back. */
export function restorePair({ repo, versions = [], settings = [], flow = null }) {
  const recovering = flow?.state && flow.state !== 'none';
  const pinned = recovering && flow.files_id;
  const elsewhere = recovering && flow.repo !== undefined && flow.repo !== repo?.id;
  if (elsewhere || (!pinned && (flow?.state === 'done' || flow?.interrupted_at))) {
    return { blocked: true, elsewhere, snapshot: '' };
  }
  const byFiles = new Map();
  for (const s of settings) {
    if (s.files_id) byFiles.set(s.files_id, byFiles.has(s.files_id) ? null : s);
  }
  const match = versions.find((v) => (pinned ? v.full_id === pinned : byFiles.get(v.full_id)));
  const newest = pinned ? match : match || versions[0];
  const copy = byFiles.get(pinned || match?.full_id) || (pinned ? undefined : settings[0]);
  return {
    newest,
    copy,
    matched: Boolean(match && byFiles.get(match.full_id)),
    snapshot: pinned || newest?.full_id || newest?.id || '',
    blocked: Boolean(pinned && !match),
    elsewhere: false,
  };
}

/** What is in the backup, and the steps: settings first, then files, then apps. */
export function planHtml(state) {
  const { repo, versions = [], apps = null, flow = null } = state;
  const { newest, copy, matched, blocked, elsewhere } = restorePair(state);
  const missing = t(
    'restorebox.pair_missing',
    'The original backup version is unavailable. Reconnect it or finish this restore before choosing another version.'
  );
  if (blocked) {
    const reason = elsewhere
      ? t(
          'restorebox.other_backup',
          'This restore uses a different backup. Open that backup to continue or finish this restore to start another.'
        )
      : missing;
    return `<p class="snap-help" role="alert">${escapeHtml(reason)}</p>${summaryHtml({ ...flow, results: {} })}`;
  }
  const missingList = flow?.files_id && !matched;
  const notice = missingList
    ? missing
    : matched && newest !== versions[0]
      ? flow?.files_id
        ? t(
            'restorebox.pinned',
            'This restore still uses the version you chose. Finish the restore to choose another version.'
          )
        : t(
            'restorebox.matched_notice',
            'Showing the latest matching files and settings. Newer files can be restored separately.'
          )
      : !matched && newest && copy
        ? t(
            'restorebox.unpaired_notice',
            'These files and settings could not be matched. Check the dates before restoring them separately.'
          )
        : '';
  const settingsLine = copy
    ? t('restorebox.settings_from', 'Settings saved {when}', { when: formatDateTime(copy.time) })
    : t(
        'restorebox.no_settings',
        'This backup holds no copy of the settings. Restore an uploaded settings backup instead, or set people and shares up again.'
      );
  const filesLine = newest
    ? t('restorebox.files_from', 'Files backed up {when}: {paths}', {
        when: formatDateTime(newest.time),
        paths: (newest.paths || []).join(', '),
      })
    : t('restorebox.no_versions', 'This backup has no versions yet.');
  return `<p class="restorebox-name"><strong>${escapeHtml(repo.name || repo.id)}</strong> <span class="offsite-meta">${escapeHtml(repo.location || '')}</span></p>
    ${notice ? `<p class="snap-help">${escapeHtml(notice)}</p>` : ''}
    <ol class="restorebox-steps">
      <li><p>${escapeHtml(settingsLine)}</p>
        <p class="snap-help">${escapeHtml(t('restorebox.settings_help', 'People, passwords, shares, apps and backups come back as they were. Kiboto restarts to apply them; then sign in with your old password.'))}</p>
        <button type="button" class="btn-pill-toggle is-primary" data-rb="settings"${copy ? '' : ' disabled'}>${escapeHtml(t('restorebox.settings_btn', 'Bring back the settings'))}</button></li>
      <li><p>${escapeHtml(filesLine)}</p>
        <p class="snap-help">${escapeHtml(t('restorebox.files_help', 'Every folder goes back where it was. Files that are already there stay as they are, so this can run again if it stops.'))}</p>
        <button type="button" class="btn-pill-toggle" data-rb="files"${newest ? '' : ' disabled'}>${escapeHtml(t('restorebox.files_btn', 'Bring back the files'))}</button></li>
      ${newest && !missingList ? appsStepHtml(apps, flow) : ''}
    </ol>${summaryHtml(missingList ? { ...flow, results: {} } : flow)}`;
}

/**
 * Posts "bring back the settings". Kiboto OS: your own password, so the root service takes the
 * restored administrators; and when the copy holds its machine's data key, that machine's recovery
 * key (a field appears for it the first time the server asks). null when nothing was sent through.
 * @param {HTMLElement} dlg
 * @param {string} id the backup's id, encoded for the URL
 * @param {string} snapshot the settings copy shown in the plan
 */
export async function bringBackSettings(dlg, id, snapshot = 'latest') {
  const field = /** @type {HTMLInputElement | null} */ (dlg.querySelector('#restorebox-reckey'));
  const key = field?.value.trim() || '';
  try {
    return await postWithOwnPassword(`/api/offsite/repos/${id}/restore-settings`, {
      snapshot,
      ...(key ? { recovery_key: key } : {}),
    });
  } catch (err) {
    if (/** @type {any} */ (err)?.error !== 'recovery_key_needed') throw err;
    if (!field) {
      const label = Object.assign(document.createElement('label'), {
        className: 'setup-label',
        htmlFor: 'restorebox-reckey',
        textContent: t('restorebox.recovery_field', 'Recovery key of the machine these settings come from'),
      });
      const input = Object.assign(document.createElement('input'), {
        type: 'text',
        id: 'restorebox-reckey',
        className: 'input-text',
        autocomplete: 'off',
        spellcheck: false,
      });
      dlg.querySelector('[data-rb="settings"]')?.before(label, input);
    }
    /** @type {HTMLInputElement | null} */ (dlg.querySelector('#restorebox-reckey'))?.focus();
    showToast(
      t(
        'restorebox.recovery_asked',
        "These settings hold the data key of the machine they come from. Type that machine's recovery key, from its recovery sheet, then bring back the settings again."
      ),
      'warn'
    );
    return null;
  }
}

/** Waits for Kiboto to go down and come back after the restart, then reloads the page. */
export async function waitForRestart({
  fetchImpl = fetch,
  reload = () => window.location.reload(),
  sleep = (ms) => new Promise((r) => setTimeout(r, ms)),
  tries = 90,
} = {}) {
  let wentDown = false;
  for (let i = 0; i < tries; i += 1) {
    await sleep(2000);
    let up;
    try {
      up = (await fetchImpl('/api/health', { cache: 'no-store' })).ok;
    } catch {
      up = false;
    }
    if (!up) wentDown = true;
    else if (wentDown) {
      reload();
      return true;
    }
  }
  return false;
}

/** Closes the dialog (an open attribute where showModal is missing). */
export function closeDialog(dlg) {
  if (typeof dlg.close === 'function') dlg.close();
  else dlg.removeAttribute('open');
}

function dialog() {
  let dlg = /** @type {HTMLDialogElement | null} */ (document.getElementById('restore-box'));
  if (!dlg) {
    dlg = document.createElement('dialog');
    dlg.id = 'restore-box';
    dlg.className = 'snapshot-browser restorebox';
    document.body.appendChild(dlg);
  }
  return dlg;
}

/** Opens the restore. With a repo id the backup is already connected (Backup → Off-site). */
export async function openRestoreBox(repoId = null, onDone = null) {
  const dlg = dialog();
  /** @type {{repo: any, versions: any[], settings: any[], apps?: any, flow?: any}} */
  let state = { repo: null, versions: [], settings: [] };
  dlg.innerHTML = `<header class="snap-head"><h2>${escapeHtml(t('restorebox.title', 'Restore from a recovery kit'))}</h2>
    <button type="button" class="btn-pill-toggle is-ghost is-small" data-close>${escapeHtml(t('diagnostics.close_btn', 'Close'))}</button></header>
    <div class="snap-body">${repoId ? escapeHtml(t('ui.loading', 'Loading…')) : kitHtml()}</div>`;
  // Capture this panel. An earlier request must never redraw a newly opened recovery.
  const body = /** @type {HTMLElement} */ (dlg.querySelector('.snap-body'));
  const show = () => {
    body.innerHTML = planHtml(state);
  };
  const refresh = async () => {
    body.textContent = t('ui.loading', 'Loading…');
    const flow = await api.get('/api/offsite/restore-state');
    const { snapshot, blocked } = restorePair({ ...state, flow });
    const apps = !blocked && snapshot ? await loadApps(state.repo.id, snapshot) : null;
    state = { ...state, apps, flow };
    show();
  };
  const afterApps = async (r) => {
    showToast(
      t('restorebox.apps_started', 'Starting {n, plural, one {# app} other {# apps}}; it shows in Tasks.', {
        n: (r.apps || []).length,
      }),
      'info'
    );
    const { snapshot } = restorePair(state);
    state = { ...state, flow: { state: 'apps_running', repo: state.repo.id, files_id: snapshot } };
    show();
    const flow = await waitForApps();
    if (flow.state === 'apps_running') return;
    await refresh();
  };
  dlg.onchange = async (e) => {
    const input = /** @type {HTMLInputElement} */ (e.target);
    if (input.id !== 'restorebox-file' || !input.files?.[0]) return;
    const area = /** @type {HTMLTextAreaElement | null} */ (dlg.querySelector('#restorebox-kit'));
    if (area) area.value = await input.files[0].text();
  };
  dlg.onclick = async (e) => {
    const el = /** @type {Element} */ (e.target);
    if (el.closest('[data-close]')) {
      closeDialog(dlg);
      return;
    }
    const btn = /** @type {HTMLButtonElement | null} */ (el.closest('[data-rb]'));
    if (!btn) return;
    const act = btn.getAttribute('data-rb');
    btn.disabled = true;
    try {
      if (act === 'connect') {
        const kit = /** @type {HTMLTextAreaElement} */ (dlg.querySelector('#restorebox-kit')).value;
        state = await api.post('/api/offsite/connect-kit', { kit });
        if (onDone) onDone();
        await refresh();
        return;
      }
      const id = encodeURIComponent(state.repo.id);
      const { snapshot, copy } = restorePair(state);
      if (act === 'settings') {
        const r = await bringBackSettings(dlg, id, copy?.full_id || copy?.id);
        if (!r) return;
        body.innerHTML = `<p>${escapeHtml(
          r.restarting
            ? t(
                'restorebox.restarting',
                'The settings are back. Kiboto is restarting to apply them; this page reloads by itself. Then sign in with your old password and open Backup › Copies elsewhere → Bring back everything for the files.'
              )
            : t(
                'restorebox.restart_needed',
                'The settings are back. Restart the Kiboto container to apply them, then sign in with your old password and open Backup › Copies elsewhere → Bring back everything for the files.'
              )
        )}</p>`;
        if (r.restarting) waitForRestart();
      } else if (act === 'apps') {
        const names = [...dlg.querySelectorAll('input[name="rb-app"]:checked')].map(
          (b) => /** @type {HTMLInputElement} */ (b).value
        );
        if (!names.length) throw new Error(t('restorebox.apps_pick', 'Tick at least one app.'));
        await afterApps(await startApps(state.repo.id, names, [], snapshot));
      } else if (act === 'tag') {
        const app = btn.getAttribute('data-app') || '';
        await afterApps(await startApps(state.repo.id, [app], [btn.getAttribute('data-image') || ''], snapshot));
      } else if (act === 'close') {
        await api.delete('/api/offsite/restore-state');
        await refresh();
      } else if (act === 'files') {
        const r = await restoreFiles(state.repo.id, undefined, snapshot);
        if (!r) return;
        showToast(
          t(
            'restorebox.files_started',
            'Bringing back {n, plural, one {# folder} other {# folders}}; it shows in Tasks.',
            { n: (r.paths || []).length }
          ),
          'info'
        );
        closeDialog(dlg);
      }
    } catch (err) {
      showToast(err.message || String(err), 'error');
    } finally {
      btn.disabled = false;
    }
  };
  if (typeof dlg.showModal === 'function') dlg.showModal();
  else dlg.setAttribute('open', '');
  if (repoId) {
    try {
      const id = encodeURIComponent(repoId);
      const [{ repos = [] }, { snapshots = [] }, { copies = [] }] = await Promise.all([
        api.get('/api/offsite'),
        api.get(`/api/offsite/repos/${id}/snapshots`),
        api.get(`/api/offsite/repos/${id}/settings-copies`),
      ]);
      state = { repo: repos.find((r) => r.id === repoId) || { id: repoId }, versions: snapshots, settings: copies };
      await refresh();
    } catch (err) {
      body.textContent = err.message || String(err);
    }
  }
  return dlg;
}
