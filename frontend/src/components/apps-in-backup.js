/**
 * "Apps and their data" in the off-site backups (ADR 0008): the entry of a new backup's folder
 * list, the line of a backup that holds the apps (or the one-time offer to add them), and the
 * per-app "stop while backing up" switches.
 */
import { escapeHtml } from '../utils.js';
import { t } from '../i18n.js';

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
    return `<span class="offsite-meta">${escapeHtml([t('offsite.apps_in', 'With apps and their data'), ...out].join(' · '))}</span>`;
  }
  if (!apps || !apps.count || r.apps_offered) return '';
  return `<span class="offsite-meta"><strong>${escapeHtml(t('offsite.apps_offer', 'Your apps and their data are not in this copy.'))}</strong>
    <button type="button" class="btn-pill-toggle is-small" data-off="apps-add" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.apps_add', 'Add your apps to this copy'))}</button>
    <button type="button" class="btn-pill-toggle is-small is-ghost" data-off="apps-no" data-id="${escapeHtml(r.id)}">${escapeHtml(t('offsite.kit_later', 'Not now'))}</button></span>`;
}

/** The entry of a new backup's folder list: ticked when apps are installed. */
export function appsEntryHtml(apps) {
  if (!apps || !apps.count) return '';
  return `<label class="offsite-check"><input type="checkbox" name="apps" checked> ${escapeHtml(t('offsite.apps_entry', 'Apps and their data'))}
    <span class="offsite-meta">${escapeHtml(t('offsite.apps_entry_help', '{n, plural, one {# app} other {# apps}} with their settings and databases. Databases are saved with a dump first.', { n: apps.count }))}</span></label>`;
}

/** Per app, "stop while backing up": off until a person ticks it. */
export function appsStopHtml(apps) {
  if (!apps || !apps.count) return '';
  const stop = new Set(apps.stop || []);
  return `<details class="offsite-apps-stop" data-off-stop><summary>${escapeHtml(t('offsite.apps_stop_title', 'Apps while backing up'))}</summary>
    <p class="offsite-meta">${escapeHtml(t('offsite.apps_stop_help', 'Databases are saved with a dump before each copy. Tick an app only if it has no other way to make a clean copy: it stops for the copy, a few seconds to minutes, then starts again.'))}</p>
    ${(apps.names || [])
      .map(
        (n) =>
          `<label class="offsite-check"><input type="checkbox" data-app-stop="${escapeHtml(n)}"${stop.has(n) ? ' checked' : ''}> ${escapeHtml(t('offsite.apps_stop_label', 'Stop {app} while backing up', { app: n }))}</label>`
      )
      .join('')}
  </details>`;
}
