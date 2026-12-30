/**
 * Mission Control: Backup tasks, pool snapshots, app backups.
 * Split out of management.js (ARCH-1); management.js re-exports everything here.
 */
import { api } from '../../api.js';
import { showToast, showConfirmToast } from '../../toast.js';
import { escapeHtml } from '../../utils.js';
import { t } from '../../i18n.js';
import { formatBytes, formatDate, formatDateTime } from '../../format.js';
import { emptyStateHtml } from '../empty-state.js';
import { openSnapshotBrowser, renderSnapshotSchedules } from '../snapshot-browser.js';
import { renderOffsite, offerRecoveryKit } from '../offsite-backup.js';
import { canOpen, currentUser } from '../../route-access.js';

// =========================================================================
// Backup jobs (3-2-1)
// =========================================================================

/** REL-9: a copy job becomes an off-site backup of the same folder on the same remote. */
export function migrateJob(jobId, onDone = null) {
  showConfirmToast(
    t('backup.migrate', 'Move to off-site backup'),
    t(
      'backup.migrate_confirm',
      'The folder will be backed up with versions and encryption to a new folder next to the copy on the same remote. The copy so far stays as it is; this copy job is turned off.'
    ),
    async () => {
      try {
        const res = await api.post(`/api/backup/schedule/${encodeURIComponent(jobId)}/migrate`, {});
        showToast(t('backup.migrated', 'Now an off-site backup. Save its recovery kit.'), 'success');
        if (onDone) onDone();
        await offerRecoveryKit(res.repo);
      } catch (err) {
        showToast(t('toast.backup_run_failed', 'Backup run failed: {error}', { error: err.message }), 'error');
      }
    }
  );
}

export async function fetchAndRenderBackupJobs(mountEl) {
  const mount = mountEl || document.getElementById('backup-jobs-mount');
  if (!mount) return;

  try {
    const data = await api.get('/api/backup/schedule');
    const jobs = (data && data.jobs) || [];

    if (jobs.length === 0) {
      mount.innerHTML = emptyStateHtml({
        icon: '🛡️',
        title: t('backup.none_settings_title', 'No settings backups scheduled'),
        body: t(
          'backup.none_settings_desc',
          'A settings backup keeps people, shared folders and apps, so a new Kiboto can start where this one was. Your files are copied by Add a copy.'
        ),
        action: {
          target: 'btn-open-create-backup-job',
          label: t('backup.add_settings_job', 'Back up the settings on a schedule'),
        },
      });
      return;
    }

    const rowsHtml = jobs
      .map((job) => {
        const isRemote = job.destination_type === 'remote';
        const isSettings = job.kind === 'config';
        const destBadge = isRemote
          ? `<span class="badge kb-tag kb-tag--info">☁️ ${escapeHtml(job.remote_name || 'Cloud')}:${escapeHtml(job.remote_path || '')}</span>`
          : job.destination_type === 'local_folder'
            ? `<span class="badge kb-tag kb-tag--ok">📁 ${escapeHtml(job.local_path || '')}</span>`
            : `<span class="badge kb-tag kb-tag--ok">📸 ${escapeHtml(t('backup.dest_snapshot', 'Snapshot on this server'))}</span>`;

        const schedBadge = `<span class="badge kb-tag kb-tag--plain">${escapeHtml(job.schedule || 'daily')}</span>`;

        let statusHtml;
        const paused = job.enabled === false && !job.migrated_to; // looked like an active job (Backup A11)
        if (job.enabled === false && job.migrated_to) {
          statusHtml = `<span class="kb-state kb-state--idle">${escapeHtml(t('backup.state_moved', 'Moved to an off-site backup'))}</span>`;
        } else if (paused) {
          statusHtml = `<span class="kb-state kb-state--idle"><span aria-hidden="true">⏸</span> ${escapeHtml(t('backup.state_paused', 'Paused'))}</span>`;
        } else if (job.last_status === 'running') {
          statusHtml = `<span class="kb-state kb-state--busy"><span class="spinner-inline kb-spinner-sm"></span> ${escapeHtml(t('backup.state_running', 'Running…'))}</span>`;
        } else if (job.last_status === 'success') {
          statusHtml = `<span class="kb-state kb-state--ok">${escapeHtml(t('backup.state_ok', '✓ Done'))}</span>`;
        } else if (job.last_status === 'skipped') {
          statusHtml = `<span class="backup-skipped" title="${escapeHtml(job.last_error || '')}">${escapeHtml(t('backup.skipped', 'Skipped'))}</span>`;
        } else if (job.last_status === 'error') {
          statusHtml = `<span class="kb-state kb-state--crit" title="${escapeHtml(job.last_error || '')}"><span aria-hidden="true">⚠</span> ${escapeHtml(t('backup.state_failed', 'Failed'))}</span>`;
        } else {
          statusHtml = `<span class="kb-state kb-state--idle">${escapeHtml(t('backup.state_idle', 'Not run yet'))}</span>`;
        }

        const lastRunStr = formatDateTime(job.last_run_at, undefined, t('common.never', 'Never'));

        return `
        <tr>
          <td class="is-strong">
            <div>${escapeHtml(job.name)}</div>
            <div class="kb-sub">${
              isSettings
                ? escapeHtml(t('backup.kind_config_source', 'Kiboto settings (encrypted)'))
                : `${escapeHtml(t('backup.source_folder', 'Folder:'))} <code>${escapeHtml(job.source_subvolume || '@shares')}</code>`
            }</div>
          </td>
          <td>${destBadge}</td>
          <td>
            <div class="kb-inline kb-inline--wrap">
              ${schedBadge}
              <span class="kb-sub">${escapeHtml(t('backup.keep_n', 'Keep {count}', { count: job.retention_count || 7 }))}</span>
            </div>
          </td>
          <td>
            <div>${statusHtml}</div>
            <div class="kb-sub">${lastRunStr}</div>
          </td>
          <td class="is-end">
            <div class="kb-actions">
              ${isRemote && !isSettings && !job.migrated_to ? `<button class="btn-rect btn-migrate-backup-job" data-job-id="${escapeHtml(job.id)}" title="${escapeHtml(t('backup.migrate_help', 'Make this an off-site backup: versions of every file, encrypted. The copy so far stays where it is.'))}" data-i18n-title="backup.migrate_help">${escapeHtml(t('backup.migrate', 'Move to off-site backup'))}</button>` : ''}
              ${paused ? `<button class="btn-rect btn-resume-backup-job" data-job-id="${escapeHtml(job.id)}">${escapeHtml(t('backup.resume', 'Switch on'))}</button>` : ''}
              <button class="btn-rect primary btn-run-backup-job" data-job-id="${escapeHtml(job.id)}" title="${t('ui.run_backup_job_now', 'Run backup job now')}" data-i18n-title="ui.run_backup_job_now">
                <span aria-hidden="true">▶</span> ${escapeHtml(t('backup.run', 'Run'))}
              </button>
              <button class="btn-rect danger btn-delete-backup-job" data-job-id="${escapeHtml(job.id)}" data-job-name="${escapeHtml(job.name || job.id)}" title="${t('ui.delete_backup_job', 'Delete backup job')}" data-i18n-title="ui.delete_backup_job">
                🗑️
              </button>
            </div>
          </td>
        </tr>
      `;
      })
      .join('');

    mount.innerHTML = `
      <div class="kb-datatable-wrap">
        <table class="kb-datatable">
          <thead>
            <tr>
              <th>${escapeHtml(t('backup.col_job', 'What'))}</th>
              <th>${escapeHtml(t('backup.col_where', 'Where to'))}</th>
              <th>${escapeHtml(t('backup.col_when', 'When and how many'))}</th>
              <th>${escapeHtml(t('backup.col_last', 'Last run'))}</th>
              <th class="is-end">${escapeHtml(t('backup.col_actions', 'Actions'))}</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;

    mount.querySelectorAll('.btn-run-backup-job').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const jobId = btn.dataset.jobId;
        const origText = btn.innerHTML;
        try {
          btn.disabled = true;
          btn.innerHTML = `<span class="spinner-inline kb-spinner-xs"></span>`;
          showToast(
            t('toast.triggering_backup_pipeline', 'Triggering backup pipeline {jobId}…', { jobId: jobId }),
            'info'
          );
          await api.post(`/api/backup/schedule/${jobId}/run`);
          showToast(
            t('toast.backup_started', 'The backup started. You will get a notification when it finishes.'),
            'success'
          );
          fetchAndRenderBackupJobs(mount);
        } catch (err) {
          showToast(t('toast.backup_run_failed', 'Backup run failed: {error}', { error: err.message }), 'error');
        } finally {
          btn.disabled = false;
          btn.innerHTML = origText;
        }
      });
    });

    mount.querySelectorAll('.btn-resume-backup-job').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const job = jobs.find((j) => j.id === btn.dataset.jobId);
        if (!job) return;
        try {
          await api.post('/api/backup/schedule', { ...job, enabled: true, encryption_password: null }); // an empty passphrase keeps the stored one
          showToast(
            t('backup.resumed', '"{name}" runs on its schedule again.', { name: job.name || job.id }),
            'success'
          );
          fetchAndRenderBackupJobs(mount);
        } catch (err) {
          showToast(/** @type {Error} */ (err).message, 'error');
        }
      });
    });

    mount.querySelectorAll('.btn-migrate-backup-job').forEach((btn) => {
      btn.addEventListener('click', () => migrateJob(btn.dataset.jobId, () => fetchAndRenderBackupJobs(mount)));
    });

    mount.querySelectorAll('.btn-delete-backup-job').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const jobId = btn.dataset.jobId;
        showConfirmToast(
          t('backup.delete_job_q', 'Delete the backup job "{name}"? Copies already made stay where they are.', {
            name: btn.dataset.jobName || jobId,
          }),
          async () => {
            try {
              await api.delete(`/api/backup/schedule/${jobId}`);
              showToast(t('toast.backup_task_removed', 'Backup task removed.'), 'success');
              fetchAndRenderBackupJobs(mount);
            } catch (err) {
              showToast(
                t('toast.failed_to_delete_job', 'Failed to delete job: {error}', { error: err.message }),
                'error'
              );
            }
          }
        );
      });
    });
  } catch (err) {
    mount.innerHTML = `<div class="kb-load-error">${escapeHtml(t('backup.jobs_failed', "The backup jobs couldn't be loaded: {error}", { error: err.message }))}</div>`;
  }
}

// =========================================================================
// Backup runs (E9): what each run of the scheduled backups did, newest first
// =========================================================================

/** How long a run took, in plain words: seconds under a minute, else minutes. */
export function runTook(run) {
  const start = Number(run && run.started_at);
  const end = Number(run && run.completed_at);
  if (!start || !end || end < start) return '';
  const secs = Math.round(end - start);
  if (secs < 60) return t('backup.took_s', '{count} s', { count: secs });
  return t('backup.took_min', '{count} min', { count: Math.round(secs / 60) });
}

function runResultHtml(run) {
  // the server's reason for a skip begins with "Skipped:", which the label already says
  const reason = String(run.error || '').replace(/^Skipped:\s*/i, '');
  const why = reason ? `<div class="kb-sub bk-run-why">${escapeHtml(reason)}</div>` : '';
  if (run.status === 'success')
    return `<span class="kb-state kb-state--ok">${escapeHtml(t('backup.state_ok', '✓ Done'))}</span>`;
  if (run.status === 'skipped')
    return `<span class="backup-skipped">${escapeHtml(t('backup.skipped', 'Skipped'))}</span>${why}`;
  if (run.status === 'error') {
    return `<span class="kb-state kb-state--crit"><span aria-hidden="true">⚠</span> ${escapeHtml(t('backup.state_failed', 'Failed'))}</span>${why}`;
  }
  return `<span class="kb-state kb-state--busy">${escapeHtml(t('backup.state_running', 'Running…'))}</span>`;
}

/** "Recent runs", folded under the settings backups' table; made here, not in the page's first HTML. */
export function runsFold(doc = document) {
  const existing = doc.getElementById('backup-history-mount');
  if (existing) return existing;
  const jobs = doc.getElementById('backup-jobs-mount');
  if (!jobs) return null;
  const fold = doc.createElement('details');
  fold.className = 'bk-all-versions bk-runs';
  const summary = doc.createElement('summary');
  summary.dataset.i18n = 'backup.history_title';
  summary.textContent = t('backup.history_title', 'Recent runs');
  const mount = doc.createElement('div');
  mount.id = 'backup-history-mount';
  mount.textContent = t('backup.history_loading', 'Loading the runs…');
  mount.className = 'bk-empty';
  fold.append(summary, mount);
  jobs.after(fold);
  return mount;
}

/** The last runs of the scheduled backups (GET /api/backup/history), as a table. */
export async function fetchAndRenderBackupHistory(mountEl) {
  const mount = mountEl || document.getElementById('backup-history-mount');
  if (!mount) return;
  let runs;
  try {
    const data = await api.get('/api/backup/history?limit=20');
    runs = (data && data.history) || [];
  } catch {
    mount.innerHTML = `<div class="bk-empty">${escapeHtml(t('backup.history_failed_load', "Couldn't load the runs."))}</div>`;
    return;
  }
  if (!runs.length) {
    mount.innerHTML = `<div class="bk-empty">${escapeHtml(t('backup.history_none', 'No runs yet.'))}</div>`;
    return;
  }

  mount.innerHTML = `<div class="kb-datatable-wrap"><table class="kb-datatable">
      <thead><tr>
        <th>${escapeHtml(t('backup.col_started', 'Started'))}</th>
        <th>${escapeHtml(t('backup.col_backup', 'Backup'))}</th>
        <th>${escapeHtml(t('backup.col_result', 'Result'))}</th>
        <th>${escapeHtml(t('backup.col_took', 'Took'))}</th>
      </tr></thead>
      <tbody>${runs
        .map(
          (run) => `<tr>
        <td>${escapeHtml(formatDateTime(run.started_at))}</td>
        <td class="is-strong">${escapeHtml(run.job_name || run.job_id || '')}</td>
        <td>${runResultHtml(run)}</td>
        <td class="bk-run-took">${escapeHtml(runTook(run))}</td>
      </tr>`
        )
        .join('')}</tbody>
    </table></div>`;
}

// =========================================================================
// Storage Pool Snapshots & Revert
// =========================================================================

/** What waits for its page to show, by the element it fills: one wait each. */
const waits = new WeakMap();
function stopWaiting(el) {
  if (!el) return;
  waits.get(el)?.disconnect();
  waits.delete(el);
}

/** Runs `load` when the folded group around `el` opens (now, if it is open or there is none), and
 *  only once the page that holds it shows (a part of Backup's pane hidden while another page is open,
 *  setcv-e). */
export function whenOpen(el, load) {
  const part = /** @type {HTMLElement | null} */ (el ? el.closest('.set-part') : null);
  if (part?.hidden) {
    if (!waits.has(el)) {
      const seen = new MutationObserver(() => {
        if (part.hidden) return;
        stopWaiting(el);
        whenOpen(el, load);
      });
      seen.observe(part, { attributes: true, attributeFilter: ['hidden'] });
      waits.set(el, seen);
    }
    return false;
  }
  stopWaiting(el); // shown and loaded now: a wait from before would load it twice
  const fold = /** @type {HTMLDetailsElement | null} */ (el ? el.closest('details') : null);
  if (!fold || fold.open) {
    load();
    return true;
  }
  if (!fold.dataset.lazyBound) {
    fold.dataset.lazyBound = '1';
    fold.addEventListener('toggle', () => {
      if (fold.open) load();
    });
  }
  return false;
}

/** Backup when it opens (SET-21, B13): what the open page shows now; each other page's lists when it is
 *  opened (setcv-e: what "More" folded is on its own pages), All earlier versions when unfolded. */
export function loadBackupPane(doc = document) {
  const jobs = doc.getElementById('backup-jobs-mount');
  whenOpen(jobs, () => {
    fetchAndRenderBackupJobs();
    const runs = runsFold(doc);
    if (runs) whenOpen(runs, () => fetchAndRenderBackupHistory(runs));
  });
  whenOpen(doc.getElementById('app-backups-mount'), () => fetchAndRenderAppBackups());
  const sync2 = doc.getElementById('two-way-sync-mount');
  whenOpen(sync2, () => import('../two-way-sync.js').then((m) => m.renderTwoWaySync(sync2)).catch(() => {})); // FEAT-06
  const prot = doc.getElementById('protection-jobs-mount');
  whenOpen(prot, () => import('./protection.js').then((p) => p.installProtectionJobs(prot)).catch(() => {}));
  const user = currentUser();
  const mac = doc.getElementById('shr-mac'); // Backup › Phones, Macs & PCs: Time Machine folders
  if (mac) {
    if (user && !canOpen('shares', user)) {
      mac.hidden = true;
    } else {
      whenOpen(mac, async () => {
        try {
          const [{ renderTimeMachine }, vis] = await Promise.all([
            import('../share-time-machine.js'),
            import('../chassis-visualizer.js'),
          ]);
          let host = '';
          try {
            const st = await api.get('/api/storage/shares');
            if (st?.can_manage_shares === false) host = vis.platformName(st.platform);
          } catch {
            // fall back to /api/storage/time-machine managed flag
          }
          await renderTimeMachine(mac, host, () =>
            vis.openCreateNetworkShareModal?.(() => renderTimeMachine(mac, host))
          );
        } catch {
          // ignore lazy load errors when dialog/pane closes mid-fetch
        }
      });
    }
  }
  const pcs = doc.getElementById('pc-backup-mount'); // Backup › Phones, Macs & PCs: UrBackup (mkt-f)
  const pcsWrap = doc.getElementById('bkp-computers');
  if (user && !canOpen('backup/computers', user)) {
    if (pcsWrap) pcsWrap.hidden = true;
  } else if (pcs) {
    whenOpen(pcs, () => import('../pc-backup.js').then((m) => m.renderPcBackup(pcs)).catch(() => {}));
  }
  fetchAndRenderSystemSnapshots(null, { lazy: true });
}

/** "Locked: can be deleted from 12 Jan 2027" for a snapshot whose lock still runs. */
export function lockedUntil(s) {
  return t('snlk.until', 'Locked: can be deleted from {date}', { date: formatDate(s.retention_until) });
}

export async function fetchAndRenderSystemSnapshots(mountEl, { lazy = false } = {}) {
  const mount = mountEl || document.getElementById('system-snapshots-mount');
  if (!mount) return;
  renderSnapshotSchedules(document.getElementById('snapshot-schedules-mount'));
  renderOffsite(document.getElementById('offsite-backup-mount'), () => import('../offsite-presets.js')); // mkt-e
  const sync2 = document.getElementById('two-way-sync-mount');
  if (sync2 && !lazy) import('../two-way-sync.js').then((m) => m.renderTwoWaySync(sync2)); // FEAT-06
  // the list of every earlier version reads the pool's folders: only once its fold is opened (B13)
  if (lazy && !whenOpen(mount, () => fetchAndRenderSystemSnapshots(mount))) return;

  try {
    const data = await api.get('/api/backup/snapshots');
    const snaps = (data && data.snapshots) || [];

    if (snaps.length === 0) {
      mount.innerHTML = emptyStateHtml({
        compact: true,
        title: t('backup.snap_none_title', 'No snapshots yet'),
        // no button: the one that was here pressed a button of the pool's window, which did nothing,
        // or, where that window had been opened for a pool, snapshotted that pool (SET-06)
        body: t(
          'backup.snap_none_desc',
          'A snapshot freezes a folder as it is now, in seconds, so you can go back to it later. Add a share under “Scheduled snapshots per share”; “Snapshot now” on its row takes one at once.'
        ),
      });
      return;
    }

    const rowsHtml = snaps
      .map((s) => {
        const createdDate = formatDateTime(s.created_at, undefined, 'N/A');
        const poolId = s.pool_id || 'default';
        // a locked snapshot (mkt-h): nobody deletes it through Kiboto before its date
        const until = s.is_immutable && s.worm_mode === 'compliance' ? lockedUntil(s) : '';
        return `
        <tr>
          <td class="is-strong">
            <span class="is-mono">📸 ${escapeHtml(s.name)}</span>${until ? `<br><span class="is-muted">🔒 ${escapeHtml(until)}</span>` : ''}
          </td>
          <td class="is-muted">
            ${escapeHtml(s.path || '')}
          </td>
          <td class="is-muted">
            ${createdDate}
          </td>
          <td class="is-end">
            <div class="kb-actions">
              <button class="btn-rect btn-sys-browse-snap" data-snap-name="${escapeHtml(s.name)}" title="${t('snap.browse', 'Browse and restore files')}" data-i18n-title="snap.browse">
                <svg class="ic" aria-hidden="true"><use href="#i-storage"/></svg> ${t('snap.browse_short', 'Files')}
              </button>
              <button class="btn-rect danger btn-sys-delete-snap" data-snap-name="${escapeHtml(s.name)}" data-pool-id="${escapeHtml(poolId)}" ${until ? `disabled title="${escapeHtml(until)}"` : `title="${t('ui.delete_snapshot', 'Delete snapshot')}" data-i18n-title="ui.delete_snapshot"`}>
                🗑️
              </button>
            </div>
          </td>
        </tr>
      `;
      })
      .join('');

    mount.innerHTML = `
      <div class="kb-datatable-wrap">
        <table class="kb-datatable kb-datatable--compact">
          <thead>
            <tr>
              <th>${escapeHtml(t('backup.col_snap', 'Snapshot'))}</th>
              <th>${escapeHtml(t('backup.col_path', 'Folder'))}</th>
              <th>${escapeHtml(t('backup.col_created', 'Made'))}</th>
              <th class="is-end">${escapeHtml(t('backup.col_actions', 'Actions'))}</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;

    mount.querySelectorAll('.btn-sys-browse-snap').forEach((btn) => {
      btn.addEventListener('click', () => openSnapshotBrowser(btn.dataset.snapName));
    });

    mount.querySelectorAll('.btn-sys-delete-snap').forEach((btn) => {
      btn.addEventListener('click', () => {
        const snapName = btn.dataset.snapName;
        const poolId = btn.dataset.poolId || 'default';
        showConfirmToast(t('backup.snap_delete_q', 'Delete snapshot "{name}"?', { name: snapName }), async () => {
          try {
            await api.delete(`/api/backup/snapshots/${encodeURIComponent(poolId)}/${encodeURIComponent(snapName)}`, {
              confirmed: true,
            });
            showToast(t('toast.snapshot_deleted', 'Snapshot "{snapName}" deleted.', { snapName: snapName }), 'success');
            fetchAndRenderSystemSnapshots(mount);
          } catch (err) {
            showToast(
              t('toast.failed_to_delete_snapshot', 'Failed to delete snapshot: {error}', { error: err.message }),
              'error'
            );
          }
        });
      });
    });
  } catch (err) {
    mount.innerHTML = `<div class="kb-load-error">${escapeHtml(t('backup.snaps_failed', "The snapshots couldn't be loaded: {error}", { error: err.message }))}</div>`;
  }
}

// =========================================================================
// Application Backups & Recovery (Per-App & Box-Wide)
// =========================================================================

export async function fetchAndRenderAppBackups(mountEl, filterApp = '') {
  const mount = mountEl || document.getElementById('app-backups-mount');
  if (!mount) return;

  try {
    const url = `/api/backup/apps${filterApp ? `?app_name=${encodeURIComponent(filterApp)}` : ''}`;
    const data = await api.get(url);
    const backups = Array.isArray(data) ? data : data?.backups || [];

    // Update filter dropdown options if element exists and not currently active
    const filterSelect = /** @type {HTMLSelectElement} */ (document.getElementById('app-backups-filter-app'));
    if (filterSelect && (!filterApp || filterSelect.options.length <= 1)) {
      const currentVal = filterSelect.value || filterApp;
      const allData = filterApp ? await api.get('/api/backup/apps') : data;
      const allBackups = Array.isArray(allData) ? allData : allData?.backups || [];
      const appNames = Array.from(new Set(allBackups.map((b) => b.container_name).filter(Boolean))).sort();

      filterSelect.innerHTML =
        `<option value="">${escapeHtml(t('backup.apps_all', 'All apps'))}</option>` +
        appNames
          .map(
            (name) =>
              `<option value="${escapeHtml(name)}" ${name === currentVal ? 'selected' : ''}>${escapeHtml(name)}</option>`
          )
          .join('');
    }

    if (backups.length === 0) {
      mount.innerHTML = emptyStateHtml({
        icon: '📦',
        title: t('backup.app_none_title', 'No app backups yet'),
        body: filterApp
          ? t('backup.app_none_for', 'No backups recorded for {app}.', { app: filterApp })
          : t(
              'backup.app_none_desc',
              'An app backup is made when you remove an app with "keep a backup" ticked, or from an app\'s details with Back up now.'
            ),
      });
      return;
    }

    const rowsHtml = backups
      .map((b) => {
        const isUninstall = b.reason === 'uninstall';
        const reasonBadge = isUninstall
          ? `<span class="badge kb-tag kb-tag--crit">⚠️ ${escapeHtml(t('backup.app_reason_uninstall', 'When removed'))}</span>`
          : `<span class="badge kb-tag kb-tag--warn">💾 ${escapeHtml(t('backup.app_reason_manual', 'By hand'))}</span>`;

        const createdDate = formatDateTime(b.created_at ?? b.created_at_iso, undefined, 'N/A');
        // the record's own fields: the table read names the server never sent, so the file column
        // showed the id, the size "--", and every download was called app_backup.tar.gz (SET-06)
        const fileName = b.filename || b.id;
        const sizeStr = b.size_human || b.size_formatted || (b.size_bytes ? formatBytes(b.size_bytes) : '--');
        const appName = b.container_name || b.vm_name || b.app_name || b.id;
        const missingHtml = b.missing
          ? `<div class="kb-sub is-spaced"><span class="kb-tag kb-tag--warn">${escapeHtml(t('backup.app_missing', 'The file is not there right now'))}</span></div>`
          : '';
        const stackHtml = b.stack
          ? `<span class="kb-sub" style="margin-left:6px;">(${escapeHtml(t('backup.app_stack', 'Stack:'))} <code>${escapeHtml(b.stack)}</code>)</span>`
          : '';
        const mountsCount = b.mounts_count || (b.mounts ? b.mounts.length : 0);

        return `
        <tr>
          <td class="is-strong">
            <div class="kb-inline">
              <span aria-hidden="true">📦</span>
              <strong>${escapeHtml(appName)}</strong>
              ${stackHtml}
            </div>
            <div class="kb-sub is-spaced">
              ${escapeHtml(t('backup.app_image', 'Image:'))} <code class="kb-sub" style="color:var(--kb-text-soft);">${escapeHtml(b.image || 'N/A')}</code>
            </div>
          </td>
          <td>${reasonBadge}</td>
          <td>
            <div class="is-mono kb-sub" style="color: var(--kb-text);">${escapeHtml(fileName)}</div>
            <div class="kb-sub is-spaced">
              ${escapeHtml(sizeStr)} • ${escapeHtml(t('backup.app_volumes', '{count, plural, one {# volume} other {# volumes}}', { count: mountsCount }))}
            </div>
            ${missingHtml}
          </td>
          <td class="is-muted">
            ${createdDate}
          </td>
          <td class="is-end">
            <div class="kb-actions">
              <button class="btn-rect btn-download-app-backup" data-backup-id="${escapeHtml(b.id)}" data-file="${escapeHtml(fileName)}"${b.missing ? ' disabled' : ''} title="${t('ui.download_archive_tar_gz', 'Download Archive (.tar.gz)')}" data-i18n-title="ui.download_archive_tar_gz">
                <span aria-hidden="true">⬇️</span> ${escapeHtml(t('backup.download', 'Download'))}
              </button>
              <button class="btn-rect btn-restore-app-backup" data-backup-id="${escapeHtml(b.id)}" data-app-name="${escapeHtml(b.stack || b.app_name || appName)}"${b.missing ? ' disabled' : ''} title="${t('ui.restore_configuration_data', 'Restore configuration & data')}" data-i18n-title="ui.restore_configuration_data">
                <span aria-hidden="true">🔄</span> ${escapeHtml(t('backup.restore', 'Restore'))}
              </button>
              <button class="btn-rect danger btn-delete-app-backup" data-backup-id="${escapeHtml(b.id)}" data-file="${escapeHtml(fileName)}" title="${t('ui.delete_backup_archive', 'Delete backup archive')}" data-i18n-title="ui.delete_backup_archive">
                🗑️
              </button>
            </div>
          </td>
        </tr>
      `;
      })
      .join('');

    mount.innerHTML = `
      <div class="kb-datatable-wrap">
        <table class="kb-datatable">
          <thead>
            <tr>
              <th>${escapeHtml(t('backup.col_app', 'App'))}</th>
              <th>${escapeHtml(t('backup.col_reason', 'Why'))}</th>
              <th>${escapeHtml(t('backup.col_file', 'File and size'))}</th>
              <th>${escapeHtml(t('backup.col_created', 'Made'))}</th>
              <th class="is-end">${escapeHtml(t('backup.col_actions', 'Actions'))}</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    `;

    // Download action
    mount.querySelectorAll('.btn-download-app-backup').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const backupId = btn.dataset.backupId;
        const filename = btn.dataset.file;
        try {
          btn.disabled = true;
          showToast(
            t('toast.downloading_backup', 'Downloading backup "{filename}"...', { filename: filename }),
            'info'
          );
          await api.downloadBlob(`/api/backup/apps/${encodeURIComponent(backupId)}/download`, filename);
        } catch (err) {
          showToast(t('toast.download_failed', 'Download failed: {error}', { error: err.message }), 'error');
        } finally {
          btn.disabled = false;
        }
      });
    });

    // Restore: every backup of the app, this one picked; as a copy or in its place (mkt-a)
    mount.querySelectorAll('.btn-restore-app-backup').forEach((btn) => {
      btn.addEventListener('click', () =>
        import('../app-restore-one.js').then((m) =>
          m.openAppRestoreOne(btn.dataset.appName || '', { source: `archive:${btn.dataset.backupId}` })
        )
      );
    });

    // Delete action
    mount.querySelectorAll('.btn-delete-app-backup').forEach((btn) => {
      btn.addEventListener('click', () => {
        const backupId = btn.dataset.backupId;
        const filename = btn.dataset.file;
        showConfirmToast(
          t('backup.app_delete_title', 'Delete this app backup?'),
          t('backup.app_delete_msg', '{file} is deleted for good.', { file: filename }),
          async () => {
            try {
              await api.delete(`/api/backup/apps/${encodeURIComponent(backupId)}`, { confirmed: true });
              showToast(t('toast.backup_deleted', 'Backup "{filename}" deleted.', { filename: filename }), 'success');
              fetchAndRenderAppBackups(
                mount,
                /** @type {HTMLSelectElement} */ (document.getElementById('app-backups-filter-app'))?.value || ''
              );
            } catch (err) {
              showToast(t('toast.delete_failed', 'Delete failed: {error}', { error: err.message }), 'error');
            }
          },
          null,
          { okText: t('backup.app_delete_ok', 'Delete'), cancelText: t('common.cancel', 'Cancel'), destructive: true }
        );
      });
    });
  } catch (err) {
    mount.innerHTML = `<div class="kb-load-error">${escapeHtml(t('backup.apps_failed', "The app backups couldn't be loaded: {error}", { error: err.message }))}</div>`;
  }
}
