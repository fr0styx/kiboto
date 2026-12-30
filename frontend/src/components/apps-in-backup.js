/**
 * "Apps and their data" in the off-site backups (ADR 0008): the entry of a new backup's folder
 * list, the line of a backup that holds the apps (or the one-time offer to add them), and the
 * per-app "stop while backing up" switches.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

/** Use the same database outcomes on the backup and the matching restore step. */
export function databaseMessages(exports = []) {
  return exports.map(({ name, ok }) =>
    ok
      ? t('offsite.db_saved', 'Database export saved for {name}.', { name })
      : t('offsite.db_failed', 'Database export failed for {name}. Check its data before starting the app.', { name })
  );
}

/** Group the last backup's exclusions by volume. Other Docker projects may also use it. */
function volumeGuide(exclusions) {
  const users = new Map();
  for (const { app, volumes } of exclusions) {
    for (const name of volumes || []) {
      if (!name) continue;
      if (!users.has(name)) users.set(name, new Set());
      users.get(name).add(app);
    }
  }
  if (!users.size) return '';
  const rows = [...users].map(
    ([volume, apps]) =>
      `<li>${escapeHtml(t('offsite.move_users', '{volume} is used by {apps}.', { volume, apps: [...apps].join(', ') }))}</li>`
  );
  return `<details class="offsite-meta offsite-move"><summary>${escapeHtml(t('offsite.move_title', 'How to move missing app data'))}</summary>
    <ul>${rows.join('')}</ul><ol>
    <li>${escapeHtml(t('offsite.move_check', 'Check which apps use the volume in Docker. If this backup already covers its folder, run it again and check the result. Otherwise, you can create a separate backup. Select the shared folder that contains it and “Apps and their data”.'))}</li>
    <li>${escapeHtml(t('offsite.move_stop', 'Follow the remaining steps only if you need to move the data. Pause new writes. Save each app’s settings and export its databases. Stop every app using the volume. Keep the original.'))}</li>
    <li>${escapeHtml(t('offsite.move_copy', 'Copy each volume to its own empty folder in this backup. Preserve ownership and permissions. Point each app at the copy using the same path inside the app.'))}</li>
    <li>${escapeHtml(t('offsite.move_test', 'Restart and check the data before allowing writes. If anything is missing, stop the apps and transfer any new changes back to the original before switching back. Run a new backup and test a restore before removing the original.'))}</li>
    </ol></details>`;
}

/** "Apps and their data" in one backup: that it holds them and what it leaves out, or the
 * one-time offer to add them to a backup made before. */
export function appsLine(r, apps) {
  if (r.apps) {
    const out = (r.apps_outside || []).map((o) =>
      t('offsite.apps_outside', 'Not in this copy: {app} uses {where}', {
        app: o.app,
        where: [...(o.folders || []), ...(o.volumes || [])].join(', '),
      })
    );
    return `<span class="offsite-meta">${escapeHtml([t('offsite.apps_in', 'With apps and their data'), ...out].join(' · '))}</span>${volumeGuide(r.apps_outside || [])}`;
  }
  if (!apps || !apps.count || r.apps_offered) return '';
  return `<span class="offsite-meta"><strong>${escapeHtml(t('offsite.apps_offer', 'Your apps and their data are not in this copy.'))}</strong>
    <button type="button" class="btn-pill-toggle is-small" data-off="apps-add" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.apps_add', 'Add your apps to this copy'))}</button>
    <button type="button" class="btn-pill-toggle is-small is-ghost" data-off="apps-no" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.kit_later', 'Not now'))}</button></span>`;
}

/** The entry of a new backup's folder list: ticked when apps are installed. */
export function appsEntryHtml(apps) {
  if (!apps || !apps.count) return '';
  return `<label class="protect-folder-row offsite-folder-row offsite-apps-row"><span class="protect-folder-info"><span class="protect-folder-name">${escapeHtml(t('offsite.apps_entry', 'Apps and their data'))}</span><span class="offsite-meta">${escapeHtml(t('offsite.apps_entry_help', '{n, plural, one {# app} other {# apps}} with their settings and databases. Check the result for any missing data.', { n: apps.count }))}</span></span><input type="checkbox" role="switch" class="sth-switch" name="apps" checked></label>`;
}

/** Per app, "stop while backing up": off until a person ticks it. */
export function appsStopHtml(apps) {
  if (!apps || !apps.count) return '';
  const stop = new Set(apps.stop || []);
  return `<details class="offsite-apps-stop" data-off-stop><summary>${escapeHtml(t('offsite.apps_stop_title', 'Apps while backing up'))}</summary>
    <p class="offsite-meta">${escapeHtml(t('offsite.apps_stop_help', 'Kiboto tries to export supported databases first. If an app needs to stop for a consistent copy, select it here. It restarts after the backup.'))}</p>
    ${(apps.names || [])
      .map(
        (n) =>
          `<label class="offsite-check"><input type="checkbox" data-app-stop="${escapeHtml(n)}"${stop.has(n) ? ' checked' : ''}> ${escapeHtml(t('offsite.apps_stop_label', 'Stop {app} while backing up', { app: n }))}</label>`
      )
      .join('')}
  </details>`;
}
