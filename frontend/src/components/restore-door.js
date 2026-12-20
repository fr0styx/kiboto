// The recovery center lists sources on demand. It only opens a version when asked. Local
// buttons, and the folder and day are picked right here on the page (no window over a window):
// "A file or folder" opens that day's files with "Restore a copy" first; "A whole folder as it was"
// is the safe rollback (how it is now is kept first); "Everything" is the restore window.
import { html, raw } from '../html.js';
import { uiButton } from '../ui/primitives.js';
import { api } from '../api.js';
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';
import { formatDateTime } from '../format.js';

/** The folder a snapshot belongs to: the part before "@" (Kiboto's naming), else its path's last part. */
export function folderOf(snap) {
  const name = String(snap.name || '');
  if (name.includes('@')) return name.slice(0, name.indexOf('@'));
  const path = String(snap.path || '').replace(/\/+$/, '');
  return path.slice(path.lastIndexOf('/') + 1) || name;
}

/** {folder: [snapshots newest first]}; a whole-folder rollback only takes Kiboto-named ones. */
export function groupSnapshots(snaps, wholeFolder = false) {
  /** @type {Record<string, any[]>} */
  const out = Object.create(null);
  for (const s of snaps || []) {
    if (wholeFolder && !String(s.name || '').includes('@')) continue;
    (out[folderOf(s)] ||= []).push(s);
  }
  for (const list of Object.values(out)) list.sort((a, b) => Number(b.created_at || 0) - Number(a.created_at || 0));
  return out;
}

export function doorHtml() {
  const b = (act, label, line) =>
    `<button type="button" class="rd-choice" data-rd="${act}"><span class="rd-choice-name">${escapeHtml(label)}</span><span class="rd-choice-line">${escapeHtml(line)}</span></button>`;
  return `<p class="rd-bin">${escapeHtml(t('rd.bin', 'Deleted it just now? Look in Trash first.'))} <button type="button" class="rd-link" data-rd="bin">${escapeHtml(t('rd.open_bin', 'Open Trash'))}</button></p>
    <div class="rd-choices">
      ${b('file', t('rd.file', 'A file or folder'), t('rd.file_d', 'Pick the folder and the day; a copy comes back next to the current one.'))}
      ${b('folder', t('rd.folder', 'A whole folder as it was'), t('rd.folder_d', 'The folder goes back to that day. How it is now is kept first.'))}
      ${b('copies', t('rd.copies', 'Files and apps from a backup'), t('rd.copies_d', 'Compare backups, then open a version to see what it holds.'))}
      ${b('all', t('rd.all', 'Everything, onto this Kiboto'), t('rd.all_d', 'From an off-site backup or a recovery kit, after a disk or the whole box was lost.'))}
    </div>
    <div class="rd-pick" data-rd-pick hidden></div>`;
}

/** Step 1: which folder. */
export function foldersHtml(groups, mode) {
  const names = Object.keys(groups).sort((a, b) => a.localeCompare(b));
  if (!names.length) {
    return `<p class="rd-none">${escapeHtml(mode === 'folder' ? t('rd.none_folder', 'No folder can go back to an earlier day yet: a folder needs scheduled earlier versions first (Backup › Earlier versions).') : t('rd.none', 'No earlier versions on this Kiboto yet.'))}</p>
      <p class="rd-none">${escapeHtml(t('rd.offsite_hint', 'An off-site backup can still bring files back: Browse on its row.'))} <button type="button" class="rd-link" data-rd="offsite">${escapeHtml(t('rd.to_offsite', 'Go to off-site backups'))}</button></p>`;
  }
  return `<p class="rd-step" id="rd-step-title">${escapeHtml(t('rd.which_folder', 'Which folder?'))}</p>
    <ul class="rd-list" aria-labelledby="rd-step-title">${names
      .map(
        (n) =>
          `<li><button type="button" class="rd-item" data-rd-folder="${escapeHtml(n)}">${escapeHtml(n)} <span class="rd-item-meta">${escapeHtml(t('rd.newest', 'newest {when}', { when: formatDateTime(groups[n][0].created_at) }))}</span></button></li>`
      )
      .join('')}</ul>`;
}

/** Step 2: which day. */
export function daysHtml(folder, snaps) {
  return `<p class="rd-step" id="rd-step-title"><button type="button" class="rd-link" data-rd-back>${escapeHtml(t('rd.back', 'Back'))}</button> ${escapeHtml(t('rd.which_day', '{folder}: which day?', { folder }))}</p>
    <ul class="rd-list" aria-labelledby="rd-step-title">${snaps
      .map(
        (s) =>
          `<li><button type="button" class="rd-item" data-rd-snap="${escapeHtml(s.name)}">${escapeHtml(formatDateTime(s.created_at))}</button></li>`
      )
      .join('')}</ul>`;
}

// A restore drill samples one file. It cannot establish that an app will start.
export function drillText(repo) {
  const result = repo.last_drill_result || '';
  const when = repo.last_drill ? formatDateTime(repo.last_drill * 1000) : '';
  if (when && result.startsWith('failed'))
    return t(
      'rd.test_fail',
      'A test file could not be restored correctly on {when}. Check the backup before using it.',
      { when }
    );
  if (when && result === 'ok') {
    if (repo.last_drill_verified === 'sha256')
      return t('rd.test_hash', 'One test file matched its original content on {when}.', { when });
    if (repo.last_drill_verified === 'size')
      return t('rd.test_size', 'One test file matched the expected size on {when}. Its contents weren’t checked.', {
        when,
      });
  }
  return t('rd.test_none', 'No confirmed file restore test yet.');
}

function copiesHtml(data, coverageMessages) {
  const manage = raw(uiButton({ label: t('rd.manage', 'Manage backups'), extra: { 'data-rd': 'offsite' } }));
  if (!data.available)
    return html`<p class="rd-none">${t('offsite.unavailable', 'This image has no restic; update Kiboto to use offsite backups.')}</p>`;
  if (!data.repos.length) return html`<p class="rd-none">${t('offsite.none', 'No offsite backup yet.')}</p>${manage}`;
  const when = (ts) => (ts ? formatDateTime(ts * 1000) : t('offsite.never', 'never'));
  const rows = data.repos.map(
    (r) => html`<li class="offsite-repo">
    <div class="offsite-repo-main">
      <strong>${r.name || r.id}</strong>
      <span class="offsite-meta">${t('offsite.last', 'Last backup {b} · last check {c}', { b: when(r.last_backup), c: when(r.last_check) })}</span>
      ${r.last_result?.startsWith('failed') ? html`<strong>${t('bk.i_failed', '{name}: the last backup failed.', { name: r.name })}</strong>` : ''}
      ${r.last_unreadable ? html`<strong>${t('offsite.unreadable', '{n} files could not be read', { n: r.last_unreadable })}</strong>` : ''}
      ${coverageMessages(r, { compact: true }).map((message) => html`<span class="rd-report">${message}</span>`)}
      ${r.initialized && !r.kit_saved_at ? html`<strong>${t('offsite.kit_missing', 'Recovery kit not saved')}</strong>` : ''}
      <span class="offsite-meta rd-drill">${drillText(r)}</span>
    </div>
    ${raw(uiButton({ label: t('offsite.versions', 'Versions'), extra: { 'data-rd-repo': r.id, 'aria-label': t('offsite.versions', 'Versions') + ' · ' + (r.name || r.id) } }))}
  </li>`
  );
  return html`<p class="rd-none">${t('rd.history', 'These results describe past checks. Open a version to see the files and apps available now.')}</p><ul class="offsite-list">${rows}</ul>${manage}`;
}

/** Fills the mount; returns the state for tests. */
export function installRestoreDoor(mount, deps = {}) {
  if (!mount) return null;
  const st = { mode: '', groups: /** @type {Record<string, any[]>} */ ({}) };
  mount.innerHTML = doorHtml();
  const pick = /** @type {HTMLElement} */ (mount.querySelector('[data-rd-pick]'));
  let request = 0;
  const offsite = deps.offsite || (() => import('./offsite-backup.js'));
  const open = async (mode) => {
    const current = ++request;
    st.mode = mode;
    mount
      .querySelectorAll('.rd-choice[data-rd]')
      .forEach((b) => b.setAttribute('aria-pressed', String(b.getAttribute('data-rd') === mode)));
    pick.hidden = false;
    pick.textContent =
      mode === 'copies' ? t('ui.loading', 'Loading…') : t('rd.looking', 'Looking for earlier versions…');
    try {
      if (mode === 'copies') {
        const [data, mod] = await Promise.all([api.get('/api/offsite'), offsite()]);
        if (current !== request) return;
        if (typeof data?.available !== 'boolean' || !Array.isArray(data.repos)) throw new Error('Invalid backup list');
        pick.innerHTML = copiesHtml(data, mod.coverageMessages);
      } else {
        const data = await api.get('/api/backup/snapshots');
        if (current !== request) return;
        if (!Array.isArray(data?.snapshots)) throw new Error('Invalid snapshot list');
        st.groups = groupSnapshots(data.snapshots, mode === 'folder');
        pick.innerHTML = foldersHtml(st.groups, mode);
      }
    } catch {
      if (current !== request) return;
      pick.innerHTML = html`<p class="rd-none">${t('rd.read_error', 'Kiboto couldn’t load this list. Try again or check another backup.')}</p>
      ${raw(uiButton({ label: t('ui.retry', 'Retry'), extra: { 'data-rd': mode } }))}
      ${raw(uiButton({ label: t('rd.manage', 'Manage backups'), extra: { 'data-rd': 'offsite' } }))}`;
    }
    /** @type {HTMLElement | null} */ (pick.querySelector('button'))?.focus();
  };
  mount.onclick = async (e) => {
    const el = /** @type {HTMLElement} */ (e.target).closest('button');
    if (!el) return;
    const act = el.getAttribute('data-rd');
    if (['bin', 'all', 'offsite'].includes(act || '')) {
      request++;
      pick.hidden = true;
      mount.querySelectorAll('.rd-choice').forEach((b) => b.removeAttribute('aria-pressed'));
    }
    if (el.dataset.rdRepo) {
      const mod = await offsite();
      await mod.openVersions(el.dataset.rdRepo);
    } else if (act === 'bin') (deps.openBin || /** @type {any} */ (window).openRecycleBin)?.();
    else if (act === 'all') {
      const m = await (deps.restoreBox || (() => import('./restore-box.js')))();
      m.openRestoreBox();
    } else if (act === 'offsite')
      // Backup › Copies elsewhere (setcv-e), at the copies
      /** @type {any} */ (window).openManagementSection?.('mgmt-sec-system-group', 'offsite-title');
    else if (act === 'file' || act === 'folder' || act === 'copies') await open(act);
    else if (el.hasAttribute('data-rd-back')) {
      pick.innerHTML = foldersHtml(st.groups, st.mode);
      /** @type {HTMLElement | null} */ (pick.querySelector('button'))?.focus();
    } else if (el.dataset.rdFolder) {
      pick.innerHTML = daysHtml(el.dataset.rdFolder, st.groups[el.dataset.rdFolder] || []);
      /** @type {HTMLElement | null} */ (pick.querySelector('[data-rd-snap]'))?.focus();
    } else if (el.dataset.rdSnap) {
      const mode = st.mode;
      const m = await (deps.snapshots || (() => import('./snapshot-browser.js')))();
      if (mode === 'folder') m.rollbackShare(el.dataset.rdSnap);
      else m.openSnapshotBrowser(el.dataset.rdSnap);
    }
  };
  return st;
}
